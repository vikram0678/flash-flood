"""
VIGIL-FLOOD (Steps 3-7): Enterprise PyTorch 7-Day LSTM Training Pipeline
Upgrades:
  - Shared TabularSequencePreprocessor with selective log1p on skewed precipitation & discharge
  - Strict per-station chronological splitting (zero window/future leakage)
  - Train-only scaler & OOD detector fitting + validation threshold calibration (lstm_ood.json)
  - Imbalance-aware Weighted Huber+MSE Loss, AdamW, ReduceLROnPlateau, Early Stopping
  - Brier score, ECE, Platt/Isotonic calibration evaluation & daily episode event-level evaluation
"""

import os
import sys
import json
import time
from pathlib import Path
from typing import Dict, Any, List, Tuple
import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader
import numpy as np
import pandas as pd

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.ml_pipeline.pipeline_utils import (
    get_optimal_device,
    chronological_group_split,
    build_sample_weights,
    compute_regression_and_event_metrics,
    find_optimal_threshold,
    WeightedHuberMSELoss,
)
from backend.ml_pipeline.preprocessing import TabularSequencePreprocessor, DAILY_LOG1P_FEATURES
from backend.ml_pipeline.ood_detector import DistributionOODDetector
from backend.ml_pipeline.calibration import evaluate_calibration_suite
from backend.ml_pipeline.event_evaluation import evaluate_event_level_detection

# Hyperparameters
SEQ_LEN = 7
INPUT_FEATURES = [
    "precipitation_mm",
    "rain_3d_sum_mm",
    "rain_7d_sum_mm",
    "soil_moisture",
    "river_discharge_m3s",
    "elevation_m",
    "relative_humidity_pct",
    "temperature_c",
]
TARGET_COLUMNS = ["flood_risk_score", "landslide_risk_score"]

BATCH_SIZE = 128
EPOCHS = 30
EARLY_STOP_PATIENCE = 7
LEARNING_RATE = 0.0015
HIDDEN_DIM = 64
NUM_LAYERS = 2

DATA_PATH = PROJECT_ROOT / "backend" / "data" / "himalayan_timeseries_master.csv"
MODEL_DIR = PROJECT_ROOT / "backend" / "saved_models"
MODEL_PATH = MODEL_DIR / "vigil_flood_lstm.pt"
SCALER_PATH = MODEL_DIR / "lstm_scaler.json"
OOD_PATH = MODEL_DIR / "lstm_ood.json"
METRICS_PATH = MODEL_DIR / "lstm_training_metrics.json"


class VigilFloodLSTM(nn.Module):
    def __init__(self, input_dim=8, hidden_dim=64, num_layers=2, output_dim=2):
        super(VigilFloodLSTM, self).__init__()
        self.hidden_dim = hidden_dim
        self.num_layers = num_layers
        self.lstm = nn.LSTM(
            input_size=input_dim,
            hidden_size=hidden_dim,
            num_layers=num_layers,
            batch_first=True,
            dropout=0.2 if num_layers > 1 else 0.0,
        )
        self.fc = nn.Sequential(
            nn.Linear(hidden_dim, 32),
            nn.ReLU(),
            nn.Dropout(0.2),
            nn.Linear(32, output_dim),
            nn.Sigmoid(),
        )

    def forward(self, x):
        lstm_out, _ = self.lstm(x)
        last_step = lstm_out[:, -1, :]
        return self.fc(last_step)


class FloodSequenceDataset(Dataset):
    def __init__(self, sequences: np.ndarray, targets: np.ndarray, weights: np.ndarray):
        self.sequences = torch.tensor(sequences, dtype=torch.float32)
        self.targets = torch.tensor(targets, dtype=torch.float32)
        self.weights = torch.tensor(weights, dtype=torch.float32)

    def __len__(self):
        return len(self.sequences)

    def __getitem__(self, idx):
        return self.sequences[idx], self.targets[idx], self.weights[idx]


def build_split_windows(
    df_split: pd.DataFrame,
    preprocessor: TabularSequencePreprocessor,
    seq_len: int = 7,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Builds sliding windows strictly inside each station without crossing boundaries."""
    if df_split.empty:
        return (
            np.empty((0, seq_len, len(INPUT_FEATURES)), dtype=np.float32),
            np.empty((0, len(TARGET_COLUMNS)), dtype=np.float32),
            np.empty((0,), dtype=np.float32),
            np.empty((0,), dtype=int),
            np.empty((0,), dtype=np.float32),
            np.empty((0,), dtype=object),
        )

    scaled_feats = preprocessor.transform(df_split)
    df_work = pd.DataFrame(scaled_feats, columns=INPUT_FEATURES, index=df_split.index)
    df_work["station_id"] = df_split["station_id"].values
    df_work["timestamp"] = df_split["timestamp"].values
    df_work["flood_risk_score"] = df_split["flood_risk_score"].values
    df_work["landslide_risk_score"] = df_split["landslide_risk_score"].values
    df_work["flood_label"] = df_split["flood_label"].values if "flood_label" in df_split.columns else (df_split["flood_risk_score"] >= 0.50).astype(int)
    df_work["precip_raw"] = df_split["precipitation_mm"].values

    seqs, targs, label_arr, rain_arr, station_arr = [], [], [], [], []
    for st_id, grp in df_work.groupby("station_id", sort=False):
        grp = grp.sort_values("timestamp")
        feat_vals = grp[INPUT_FEATURES].values
        targ_vals = grp[TARGET_COLUMNS].values
        lbl_vals = grp["flood_label"].values
        pr_vals = grp["precip_raw"].values

        if len(feat_vals) <= seq_len:
            continue
        for i in range(len(feat_vals) - seq_len):
            seqs.append(feat_vals[i : i + seq_len])
            targs.append(targ_vals[i + seq_len])
            label_arr.append(int(lbl_vals[i + seq_len]))
            rain_arr.append(float(pr_vals[i + seq_len]))
            station_arr.append(str(st_id))

    X = np.array(seqs, dtype=np.float32)
    y = np.array(targs, dtype=np.float32)
    labels = np.array(label_arr, dtype=int)
    rains = np.array(rain_arr, dtype=np.float32)
    stations = np.array(station_arr, dtype=object)
    weights = build_sample_weights(y[:, 0], rain_series=rains, event_flags=labels, threshold=0.50, event_weight=3.5)
    return X, y, weights, labels, rains, stations


def _run_real_storm_backtest(
    model: nn.Module,
    preprocessor: TabularSequencePreprocessor,
    ood_detector: DistributionOODDetector,
    device,
) -> Dict[str, Any]:
    """Runs PyTorch LSTM inference via the shared log1p preprocessor on storm trajectories."""
    def _infer(seq: np.ndarray) -> Tuple[float, float, Dict[str, Any]]:
        norm = preprocessor.transform(seq)
        ood = ood_detector.assess_sequence(norm, seq_raw=seq)
        tensor_in = torch.tensor(norm, dtype=torch.float32).unsqueeze(0).to(device)
        with torch.no_grad():
            out = model(tensor_in).cpu().numpy()[0]
        return float(out[0]), float(out[1]), ood

    beas_2023 = np.array([
        [18.0, 25.0, 40.0, 0.28, 6.0, 920.0, 78.0, 21.0],
        [32.0, 55.0, 72.0, 0.33, 11.0, 920.0, 84.0, 20.0],
        [45.0, 95.0, 117.0, 0.38, 17.0, 920.0, 88.0, 19.0],
        [68.0, 145.0, 185.0, 0.41, 24.0, 920.0, 92.0, 18.0],
        [110.0, 223.0, 295.0, 0.44, 34.0, 920.0, 95.0, 17.0],
        [135.0, 313.0, 430.0, 0.46, 44.0, 920.0, 97.0, 16.0],
        [145.0, 390.0, 575.0, 0.47, 52.0, 920.0, 98.0, 15.0],
    ], dtype=np.float32)

    samej_2024 = np.array([
        [22.0, 40.0, 65.0, 0.34, 8.0, 1450.0, 82.0, 18.0],
        [28.0, 65.0, 93.0, 0.36, 10.5, 1450.0, 85.0, 17.5],
        [35.0, 85.0, 128.0, 0.39, 13.0, 1450.0, 88.0, 17.0],
        [40.0, 103.0, 168.0, 0.41, 16.0, 1450.0, 90.0, 16.5],
        [30.0, 105.0, 198.0, 0.42, 18.0, 1450.0, 91.0, 16.5],
        [52.0, 122.0, 250.0, 0.44, 24.0, 1450.0, 94.0, 15.5],
        [128.0, 210.0, 378.0, 0.46, 39.0, 1450.0, 97.0, 14.5],
    ], dtype=np.float32)

    dry_baseline = np.array([[0.0, 0.0, 0.0, 0.19, 1.1, 1100.0, 48.0, 23.0]] * 7, dtype=np.float32)

    b_ff, b_ls, b_ood = _infer(beas_2023)
    s_ff, s_ls, s_ood = _infer(samej_2024)
    d_ff, d_ls, d_ood = _infer(dry_baseline)

    return {
        "beas_2023_flood_risk": round(b_ff, 4),
        "beas_2023_landslide_risk": round(b_ls, 4),
        "beas_2023_ood_score": b_ood["ood_score"],
        "samej_2024_flood_risk": round(s_ff, 4),
        "samej_2024_landslide_risk": round(s_ls, 4),
        "samej_2024_ood_score": s_ood["ood_score"],
        "dry_baseline_flood_risk": round(d_ff, 4),
        "dry_baseline_landslide_risk": round(d_ls, 4),
        "dry_baseline_ood_score": d_ood["ood_score"],
    }


def train_model():
    print("=" * 72)
    print("[*] VIGIL-FLOOD (STEPS 3-7): PYTORCH 7-DAY LSTM TRAINING (log1p + OOD)")
    print("=" * 72)

    if not DATA_PATH.exists():
        raise FileNotFoundError(f"Master dataset not found at {DATA_PATH}. Run build_master_dataset.py first!")

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    device = get_optimal_device()
    print(f"[*] Compute Device: {device}")

    df = pd.read_csv(DATA_PATH, encoding="utf-8", on_bad_lines="skip")
    print(f"[*] Loaded master dataset: {len(df):,} rows across {df['station_id'].nunique()} stations.")

    # 1. Strict chronological split per station (BEFORE preprocessing!)
    train_df, val_df, test_df = chronological_group_split(df, group_col="station_id", time_col="timestamp", train_frac=0.70, val_frac=0.15)

    # 2. Fit shared log1p + StandardScaler strictly on train_df
    preprocessor = TabularSequencePreprocessor(
        feature_names=INPUT_FEATURES,
        log1p_features=DAILY_LOG1P_FEATURES,
        seq_len=SEQ_LEN,
    ).fit(train_df, fit_scope="train_split_only")
    preprocessor.save_json(SCALER_PATH)
    print(f"[*] Saved shared log1p preprocessor metadata to: {SCALER_PATH}")

    # 3. Fit OOD detector strictly on train_z & calibrate thresholds on val_z
    tr_z_flat = preprocessor.transform(train_df)
    va_z_flat = preprocessor.transform(val_df)
    ood_detector = DistributionOODDetector(feature_names=INPUT_FEATURES, shrinkage=0.05)
    ood_detector.fit(tr_z_flat, train_raw=train_df[INPUT_FEATURES].to_numpy(dtype=np.float64))
    ood_cal = ood_detector.calibrate_thresholds(va_z_flat, maha_quantile=0.99, feature_z_quantile=0.995)
    ood_detector.save_json(OOD_PATH)
    print(f"[*] OOD calibrated on Val ({ood_cal['val_sample_count']:,} rows) | Val False-OOD Rate: {ood_cal['val_false_ood_rate']:.2%}")

    # 4. Build sliding windows per split
    X_train, y_train, w_train, _, _, _ = build_split_windows(train_df, preprocessor, SEQ_LEN)
    X_val, y_val, w_val, y_val_lbl, _, _ = build_split_windows(val_df, preprocessor, SEQ_LEN)
    X_test, y_test, w_test, y_test_lbl, _, test_stations = build_split_windows(test_df, preprocessor, SEQ_LEN)

    if len(X_train) == 0 or len(X_val) == 0 or len(X_test) == 0:
        raise ValueError(f"Insufficient sequence windows after split: train={len(X_train)}, val={len(X_val)}, test={len(X_test)}")

    print(f"[+] Windows -> Train: {len(X_train):,} | Val: {len(X_val):,} | Test: {len(X_test):,} | Shape: {X_train.shape}")

    train_loader = DataLoader(FloodSequenceDataset(X_train, y_train, w_train), batch_size=BATCH_SIZE, shuffle=True)
    val_loader = DataLoader(FloodSequenceDataset(X_val, y_val, w_val), batch_size=256, shuffle=False)
    test_loader = DataLoader(FloodSequenceDataset(X_test, y_test, w_test), batch_size=256, shuffle=False)

    torch.manual_seed(42)
    np.random.seed(42)
    model = VigilFloodLSTM(input_dim=len(INPUT_FEATURES), hidden_dim=HIDDEN_DIM, num_layers=NUM_LAYERS, output_dim=len(TARGET_COLUMNS)).to(device)
    criterion = WeightedHuberMSELoss(beta=0.08, mse_alpha=0.35)
    optimizer = torch.optim.AdamW(model.parameters(), lr=LEARNING_RATE, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer, mode="min", factor=0.5, patience=3)

    best_val_loss = float("inf")
    epochs_no_improve = 0
    t_start = time.time()

    print("\n[*] Training PyTorch LSTM with log1p features & Early Stopping...")
    for epoch in range(1, EPOCHS + 1):
        model.train()
        train_loss = 0.0
        for bx, by, bw in train_loader:
            bx, by, bw = bx.to(device), by.to(device), bw.to(device)
            optimizer.zero_grad()
            preds = model(bx)
            loss = criterion(preds, by, bw)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
            optimizer.step()
            train_loss += loss.item() * len(bx)
        train_loss /= max(1, len(X_train))

        model.eval()
        val_loss = 0.0
        with torch.no_grad():
            for bx, by, bw in val_loader:
                bx, by, bw = bx.to(device), by.to(device), bw.to(device)
                val_loss += criterion(model(bx), by, bw).item() * len(bx)
        val_loss /= max(1, len(X_val))
        scheduler.step(val_loss)

        if val_loss < best_val_loss - 1e-5:
            best_val_loss = val_loss
            epochs_no_improve = 0
            torch.save(model.state_dict(), MODEL_PATH)
        else:
            epochs_no_improve += 1

        if epoch == 1 or epoch % 3 == 0 or epochs_no_improve >= EARLY_STOP_PATIENCE:
            lr_now = optimizer.param_groups[0]["lr"]
            print(f"    Epoch [{epoch:02d}/{EPOCHS:02d}] | LR: {lr_now:.5f} | Train Loss: {train_loss:.5f} | Val Loss: {val_loss:.5f}")

        if epochs_no_improve >= EARLY_STOP_PATIENCE:
            print(f"    [*] Early stopping triggered at Epoch {epoch} (Best Val Loss: {best_val_loss:.5f})")
            break

    train_secs = round(time.time() - t_start, 2)
    print(f"\n[+] Best checkpoint saved to: {MODEL_PATH} ({train_secs}s)")

    # 5. Calibrate & evaluate on held-out chronological test set
    model.load_state_dict(torch.load(MODEL_PATH, map_location=device))
    model.eval()

    val_preds_list = []
    with torch.no_grad():
        for bx, _, _ in val_loader:
            val_preds_list.append(model(bx.to(device)).cpu().numpy())
    val_preds_arr = np.vstack(val_preds_list)
    th_flood = find_optimal_threshold(y_val_lbl, val_preds_arr[:, 0], beta=1.5)

    test_preds, test_actuals = [], []
    with torch.no_grad():
        for bx, by, _ in test_loader:
            test_preds.append(model(bx.to(device)).cpu().numpy())
            test_actuals.append(by.numpy())

    all_preds = np.vstack(test_preds)
    all_actuals = np.vstack(test_actuals)

    flood_metrics = compute_regression_and_event_metrics(
        all_actuals[:, 0], all_preds[:, 0], threshold=th_flood, y_true_bin=y_test_lbl
    )
    slide_metrics = compute_regression_and_event_metrics(
        all_actuals[:, 1], all_preds[:, 1], threshold=0.50
    )
    cal_report = evaluate_calibration_suite(y_val_lbl, val_preds_arr[:, 0], y_test_lbl, all_preds[:, 0], threshold=th_flood)
    event_report = evaluate_event_level_detection(
        y_true_bin=y_test_lbl,
        y_pred_prob=all_preds[:, 0],
        threshold=th_flood,
        group_ids=test_stations,
        max_gap_steps=1,
        min_separation_steps=3,
        lead_lookback_steps=2,
        steps_per_year=365,
    )

    pos_mask = y_test_lbl == 1
    event_recall_mean = float(np.mean(all_preds[pos_mask, 0])) if pos_mask.any() else 0.0
    storm_replay = _run_real_storm_backtest(model, preprocessor, ood_detector, device)

    cpu_model = model.to(torch.device("cpu"))
    dummy_batch = torch.randn(26, SEQ_LEN, len(INPUT_FEATURES), dtype=torch.float32)
    lat_ms = []
    with torch.no_grad():
        for _ in range(50):
            t0 = time.perf_counter()
            _ = cpu_model(dummy_batch)
            lat_ms.append((time.perf_counter() - t0) * 1000.0)
    batch_ms = round(float(np.mean(lat_ms[5:])), 3)

    summary = {
        "device": str(device),
        "preprocessing": "log1p(precip, rain_3d, rain_7d, discharge) + StandardScaler (train-only)",
        "train_seconds": train_secs,
        "model_size_kb": round(MODEL_PATH.stat().st_size / 1024.0, 2),
        "best_val_loss": round(float(best_val_loss), 5),
        "val_calibrated_flood_threshold": th_flood,
        "splits": {"train_windows": int(len(X_train)), "val_windows": int(len(X_val)), "test_windows": int(len(X_test))},
        "ood_calibration": ood_cal,
        "flood_test_metrics": flood_metrics,
        "landslide_test_metrics": slide_metrics,
        "calibration": {
            "recommended_mode": cal_report["recommended_mode"],
            "raw_brier": cal_report["raw"]["brier_score"],
            "raw_ece": cal_report["raw"]["ece"],
            "platt_brier": cal_report["platt"]["brier_score"],
            "platt_ece": cal_report["platt"]["ece"],
            "platt_recall": cal_report["platt"]["recall"],
            "isotonic_brier": cal_report["isotonic"]["brier_score"],
            "isotonic_ece": cal_report["isotonic"]["ece"],
            "isotonic_recall": cal_report["isotonic"]["recall"],
            "full_report": cal_report,
        },
        "event_level_test": event_report,
        "heldout_flood_event_mean_pred": round(event_recall_mean, 4),
        "historical_storm_replay": storm_replay,
        "cpu_batch_26_villages_ms": batch_ms,
    }
    with open(METRICS_PATH, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print("\n" + "=" * 72)
    print("[*] HELD-OUT CHRONOLOGICAL TEST BENCHMARK (ZERO LEAKAGE)")
    print("=" * 72)
    print(
        f"  • Flood (row)    -> RMSE: {flood_metrics['rmse']:.4f} | R²: {flood_metrics['r2']:.4f} "
        f"| ROC-AUC: {flood_metrics['roc_auc']:.4f} | PR-AUC: {flood_metrics['pr_auc']:.4f} | Recall: {flood_metrics['recall']:.3f}"
    )
    print(
        f"  • Calibration    -> Brier: {cal_report['raw']['brier_score']:.5f} | ECE: {cal_report['raw']['ece']:.5f} "
        f"(Platt Brier: {cal_report['platt']['brier_score']:.5f}, Rec: {cal_report['platt']['recall']:.3f})"
    )
    print(
        f"  • Event-Level    -> Events: {event_report['detected_events']}/{event_report['actual_events']} "
        f"(Recall: {event_report['event_recall']:.3f} | Prec: {event_report['event_precision']:.3f} | MeanLead: {event_report['lead_time_steps']['mean']}d)"
    )
    print(
        f"  • Storm Replay   -> 2023 Beas: {storm_replay['beas_2023_flood_risk']*100:.1f}% | "
        f"2024 Samej: {storm_replay['samej_2024_flood_risk']*100:.1f}% | Dry: {storm_replay['dry_baseline_flood_risk']*100:.1f}%"
    )
    print(f"  • CPU 26-Village Batch Latency: {batch_ms:.2f} ms")
    print("=" * 72)


if __name__ == "__main__":
    train_model()
