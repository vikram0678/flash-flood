"""
VIGIL-FLOOD: Shared Hourly Sequence Trainer & Evaluator (Steps 3-10)
Used identically by train_bilstm.py and train_tcn.py so Bi-LSTM and Causal TCN
are trained and benchmarked on exact identical chronological splits, log1p preprocessing,
OOD calibration, Brier/ECE probability calibration, and event-level evaluation.
"""

import gc
import json
import time
import pickle
from pathlib import Path
from typing import Callable, Dict, Any, List, Optional, Tuple
import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader

from backend.ml_pipeline.pipeline_utils import (
    get_optimal_device,
    chronological_group_split,
    build_sample_weights,
    compute_regression_and_event_metrics,
    find_optimal_threshold,
    WeightedHuberMSELoss,
)
from backend.ml_pipeline.preprocessing import TabularSequencePreprocessor, HOURLY_LOG1P_FEATURES
from backend.ml_pipeline.ood_detector import DistributionOODDetector
from backend.ml_pipeline.calibration import evaluate_calibration_suite
from backend.ml_pipeline.event_evaluation import evaluate_event_level_detection


FEATURES: List[str] = [
    "rain_1h", "rain_3h", "rain_6h", "rain_24h", "forecast_rain_3h",
    "soil_moisture", "water_level_m", "water_level_rise_rate",
    "slope_deg", "elevation_m", "distance_to_stream_m",
    "historical_flood_count", "historical_landslide_count",
]


class IndexedSequenceDataset(Dataset):
    """Zero-copy sliding window dataset slicing directly from flat [N, F] tensor."""

    def __init__(
        self,
        flat_features: np.ndarray,
        start_indices: np.ndarray,
        targets: np.ndarray,
        weights: np.ndarray,
        seq_len: int = 24,
    ):
        self.flat_features = torch.from_numpy(np.ascontiguousarray(flat_features, dtype=np.float32))
        self.start_indices = start_indices
        self.targets = torch.from_numpy(np.ascontiguousarray(targets, dtype=np.float32))
        self.weights = torch.from_numpy(np.ascontiguousarray(weights, dtype=np.float32))
        self.seq_len = seq_len

    def __len__(self):
        return len(self.start_indices)

    def __getitem__(self, idx):
        s = int(self.start_indices[idx])
        return self.flat_features[s : s + self.seq_len], self.targets[idx], self.weights[idx]


def prepare_split_index(
    df_split: pd.DataFrame,
    preprocessor: TabularSequencePreprocessor,
    seq_len: int = 24,
    max_train_windows: int = 0,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    Prepares compact flat float32 preprocessed features, raw features (for OOD checks),
    valid per-basin start indices, targets, weights, labels, and target basin IDs.
    """
    ff_col = "flash_flood_score" if "flash_flood_score" in df_split.columns else "flood_risk_score"
    ls_col = "landslide_score" if "landslide_score" in df_split.columns else "landslide_risk_score"

    work = df_split.copy()
    work["_ts"] = pd.to_datetime(work["time"], errors="coerce")
    work = work.dropna(subset=["_ts"]).sort_values(["basin_name", "_ts"]).reset_index(drop=True)

    raw_features = work[FEATURES].to_numpy(dtype=np.float64)
    flat_features = preprocessor.transform(work).astype(np.float32)
    targs_all = work[[ff_col, ls_col]].to_numpy(dtype=np.float32)
    lbl_all = (
        work["flash_flood_label"].to_numpy(dtype=int)
        if "flash_flood_label" in work.columns
        else (targs_all[:, 0] >= 0.55).astype(int)
    )
    rain_all = work["rain_1h"].to_numpy(dtype=np.float32)
    ev_all = (
        work["verified_historical_event"].to_numpy(dtype=int)
        if "verified_historical_event" in work.columns
        else np.zeros(len(work), dtype=int)
    )
    basin_codes = work["basin_name"].to_numpy()

    starts_list: List[np.ndarray] = []
    start_row = 0
    n_total = len(work)
    while start_row < n_total:
        end_row = start_row + 1
        b_name = basin_codes[start_row]
        while end_row < n_total and basin_codes[end_row] == b_name:
            end_row += 1
        if end_row - start_row > seq_len:
            starts_list.append(np.arange(start_row, end_row - seq_len, dtype=np.int64))
        start_row = end_row

    if not starts_list:
        return (
            flat_features,
            raw_features,
            np.empty((0,), dtype=np.int64),
            np.empty((0, 2), dtype=np.float32),
            np.empty((0,), dtype=np.float32),
            np.empty((0,), dtype=int),
            np.empty((0,), dtype=object),
        )

    start_indices = np.concatenate(starts_list)
    target_indices = start_indices + seq_len

    y_targets = targs_all[target_indices]
    y_labels = lbl_all[target_indices]
    rains = rain_all[target_indices]
    evs = ev_all[target_indices]
    target_basins = basin_codes[target_indices]

    if max_train_windows > 0 and len(start_indices) > max_train_windows:
        pos_mask = (y_labels == 1) | (y_targets[:, 0] >= 0.45) | (evs > 0)
        high_rain_mask = (~pos_mask) & ((rains >= 5.0) | (y_targets[:, 1] >= 0.55))
        dry_mask = ~(pos_mask | high_rain_mask)

        pos_idx = np.where(pos_mask)[0]
        hr_idx = np.where(high_rain_mask)[0]
        dry_idx = np.where(dry_mask)[0]

        rng = np.random.default_rng(42)
        rem = max(40000, max_train_windows - len(pos_idx))
        n_hr = min(len(hr_idx), rem // 2)
        n_dry = min(len(dry_idx), max(20000, rem - n_hr))
        if len(hr_idx) > n_hr:
            hr_idx = rng.choice(hr_idx, size=n_hr, replace=False)
        if len(dry_idx) > n_dry:
            dry_idx = rng.choice(dry_idx, size=n_dry, replace=False)

        sel = np.sort(np.concatenate([pos_idx, hr_idx, dry_idx]))
        start_indices = start_indices[sel]
        y_targets = y_targets[sel]
        y_labels = y_labels[sel]
        rains = rains[sel]
        evs = evs[sel]
        target_basins = target_basins[sel]

    weights = build_sample_weights(
        y_targets[:, 0],
        rain_series=rains,
        event_flags=evs,
        threshold=0.50,
        event_weight=6.0,
    )
    return flat_features, raw_features, start_indices, y_targets, weights, y_labels, target_basins


def train_and_evaluate_hourly_model(
    model_name: str,
    model_builder: Callable[[], nn.Module],
    ckpt_metadata: Dict[str, Any],
    data_path: Path,
    model_path: Path,
    scaler_json_path: Path,
    ood_json_path: Path,
    metrics_json_path: Path,
    scaler_pkl_path: Optional[Path] = None,
    seq_len: int = 24,
    batch_size: int = 256,
    epochs: int = 16,
    early_stop_patience: int = 4,
    learning_rate: float = 0.0018,
    seed: int = 42,
) -> Dict[str, Any]:
    """Canonical training & full evaluation pipeline for hourly sequence models."""
    print("=" * 72)
    print(f"VIGIL-FLOOD: TRAINING {model_name} (log1p + OOD + Calibration + Event Eval)")
    print("=" * 72)

    if not data_path.exists():
        raise FileNotFoundError(f"Dataset not found at {data_path}.")

    model_path.parent.mkdir(parents=True, exist_ok=True)
    device = get_optimal_device()
    print(f"[*] Device: {device} | Seed: {seed} | Seq Len: {seq_len}h")

    needed_cols = set(FEATURES + [
        "flash_flood_score", "landslide_score", "flood_risk_score", "landslide_risk_score",
        "flash_flood_label", "landslide_label", "verified_historical_event", "basin_name", "time",
    ])
    df = pd.read_csv(
        data_path,
        encoding="utf-8",
        on_bad_lines="skip",
        usecols=lambda c: c in needed_cols,
    )
    for col in df.select_dtypes(include=["float64"]).columns:
        df[col] = df[col].astype(np.float32)
    if "time" not in df.columns:
        df["time"] = pd.date_range("2021-01-01", periods=len(df), freq="h").astype(str)
    if "basin_name" not in df.columns:
        df["basin_name"] = "Default_Basin"
    print(f"[*] Loaded {len(df):,} hourly records across {df['basin_name'].nunique()} catchments.")

    # 1. Strict per-basin chronological split
    train_df, val_df, test_df = chronological_group_split(df, group_col="basin_name", time_col="time", train_frac=0.70, val_frac=0.15)
    del df
    gc.collect()

    # 2. Fit shared log1p + zscore preprocessor strictly on train split
    preprocessor = TabularSequencePreprocessor(
        feature_names=FEATURES,
        log1p_features=HOURLY_LOG1P_FEATURES,
        seq_len=seq_len,
    ).fit(train_df, fit_scope="train_split_only")
    preprocessor.save_json(scaler_json_path)

    if scaler_pkl_path is not None:
        with open(scaler_pkl_path, "wb") as f:
            pickle.dump(preprocessor, f)

    # 3. Prepare indexed datasets
    tr_flat, tr_raw, tr_starts, y_train, w_train, _, _ = prepare_split_index(
        train_df, preprocessor, seq_len=seq_len, max_train_windows=160000
    )
    del train_df
    va_flat, _, va_starts, y_val, w_val, y_val_lbl, _ = prepare_split_index(
        val_df, preprocessor, seq_len=seq_len, max_train_windows=0
    )
    del val_df
    te_flat, te_raw, te_starts, y_test, w_test, y_test_lbl, test_basins = prepare_split_index(
        test_df, preprocessor, seq_len=seq_len, max_train_windows=0
    )
    del test_df
    gc.collect()

    if len(tr_starts) == 0 or len(va_starts) == 0 or len(te_starts) == 0:
        raise ValueError(f"Insufficient hourly sequences after split: {len(tr_starts)}/{len(va_starts)}/{len(te_starts)}")

    # 4. Fit OOD detector strictly on train_z, calibrate thresholds strictly on val_z
    ood_detector = DistributionOODDetector(feature_names=FEATURES, shrinkage=0.05)
    ood_detector.fit(tr_flat, train_raw=tr_raw)
    ood_cal_stats = ood_detector.calibrate_thresholds(va_flat, maha_quantile=0.99, feature_z_quantile=0.995)
    ood_detector.save_json(ood_json_path)
    del tr_raw, te_raw
    gc.collect()
    print(f"[*] OOD calibrated on Val ({ood_cal_stats['val_sample_count']:,} rows) | Val False-OOD Rate: {ood_cal_stats['val_false_ood_rate']:.2%}")

    print(f"[+] {seq_len}h Sequences -> Train: {len(tr_starts):,} | Val: {len(va_starts):,} | Test: {len(te_starts):,}")

    torch.manual_seed(seed)
    np.random.seed(seed)
    train_loader = DataLoader(IndexedSequenceDataset(tr_flat, tr_starts, y_train, w_train, seq_len), batch_size=batch_size, shuffle=True)
    val_loader = DataLoader(IndexedSequenceDataset(va_flat, va_starts, y_val, w_val, seq_len), batch_size=512, shuffle=False)
    test_loader = DataLoader(IndexedSequenceDataset(te_flat, te_starts, y_test, w_test, seq_len), batch_size=512, shuffle=False)

    model = model_builder().to(device)
    criterion = WeightedHuberMSELoss(beta=0.06, mse_alpha=0.35)
    optimizer = torch.optim.AdamW(model.parameters(), lr=learning_rate, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer, mode="min", factor=0.5, patience=2)

    best_val_loss = float("inf")
    patience_ctr = 0
    start_t = time.time()

    for epoch in range(1, epochs + 1):
        model.train()
        train_loss = 0.0
        for bx, by, bw in train_loader:
            bx, by, bw = bx.to(device), by.to(device), bw.to(device)
            optimizer.zero_grad()
            loss = criterion(model(bx), by, bw)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
            optimizer.step()
            train_loss += loss.item() * len(bx)
        train_loss /= max(1, len(tr_starts))

        model.eval()
        val_loss = 0.0
        with torch.no_grad():
            for bx, by, bw in val_loader:
                bx, by, bw = bx.to(device), by.to(device), bw.to(device)
                val_loss += criterion(model(bx), by, bw).item() * len(bx)
        val_loss /= max(1, len(va_starts))
        scheduler.step(val_loss)

        saved_flag = ""
        if val_loss < best_val_loss - 1e-5:
            best_val_loss = val_loss
            patience_ctr = 0
            payload = {"model_state_dict": model.state_dict(), **ckpt_metadata}
            torch.save(payload, model_path)
            saved_flag = " [BEST SAVED]"
        else:
            patience_ctr += 1

        lr_now = optimizer.param_groups[0]["lr"]
        print(f"    Epoch [{epoch:02d}/{epochs:02d}] | LR: {lr_now:.5f} | Train: {train_loss:.5f} | Val: {val_loss:.5f}{saved_flag}", flush=True)

        if patience_ctr >= early_stop_patience:
            print(f"    [*] Early stopping triggered at Epoch {epoch} (Best Val Loss: {best_val_loss:.5f})")
            break

    train_duration = round(time.time() - start_t, 2)
    ckpt = torch.load(model_path, map_location=device)
    model.load_state_dict(ckpt["model_state_dict"])
    model.eval()

    # 5. Validation threshold & calibration fitting
    val_preds_list = []
    with torch.no_grad():
        for bx, _, _ in val_loader:
            val_preds_list.append(model(bx.to(device)).cpu().numpy())
    val_preds = np.vstack(val_preds_list)
    th_flood = find_optimal_threshold(y_val_lbl, val_preds[:, 0], beta=1.5)

    test_preds_list, test_trues_list = [], []
    with torch.no_grad():
        for bx, by, _ in test_loader:
            test_preds_list.append(model(bx.to(device)).cpu().numpy())
            test_trues_list.append(by.numpy())
    all_preds = np.vstack(test_preds_list)
    all_trues = np.vstack(test_trues_list)

    flood_m = compute_regression_and_event_metrics(all_trues[:, 0], all_preds[:, 0], threshold=th_flood, y_true_bin=y_test_lbl)
    slide_m = compute_regression_and_event_metrics(all_trues[:, 1], all_preds[:, 1], threshold=0.58)
    cal_report = evaluate_calibration_suite(y_val_lbl, val_preds[:, 0], y_test_lbl, all_preds[:, 0], threshold=th_flood)
    event_report = evaluate_event_level_detection(
        y_true_bin=y_test_lbl,
        y_pred_prob=all_preds[:, 0],
        threshold=th_flood,
        group_ids=test_basins,
        max_gap_steps=2,
        min_separation_steps=6,
        lead_lookback_steps=6,
        steps_per_year=8760,
    )

    # 6. CPU inference latency benchmark (single observation & 26-village batch)
    cpu_model = model.to(torch.device("cpu"))
    single_x = torch.randn(1, seq_len, len(FEATURES), dtype=torch.float32)
    batch_x = torch.randn(26, seq_len, len(FEATURES), dtype=torch.float32)
    s_times, b_times = [], []
    with torch.no_grad():
        for i in range(45):
            t0 = time.perf_counter()
            _ = cpu_model(single_x)
            t1 = time.perf_counter()
            if i >= 5:
                s_times.append((t1 - t0) * 1000.0)
            t0 = time.perf_counter()
            _ = cpu_model(batch_x)
            t1 = time.perf_counter()
            if i >= 5:
                b_times.append((t1 - t0) * 1000.0)

    model_size_kb = round(model_path.stat().st_size / 1024.0, 2)
    summary = {
        "model_name": model_name,
        "device": str(device),
        "seq_len_hours": seq_len,
        "preprocessing": "log1p(rainfall) + StandardScaler (train-only)",
        "train_seconds": train_duration,
        "model_size_kb": model_size_kb,
        "best_val_loss": round(float(best_val_loss), 5),
        "val_calibrated_flood_threshold": th_flood,
        "splits": {"train": int(len(tr_starts)), "val": int(len(va_starts)), "test": int(len(te_starts))},
        "ood_calibration": ood_cal_stats,
        "flood_test_metrics": flood_m,
        "landslide_test_metrics": slide_m,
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
        "cpu_latency_single_ms": round(float(np.mean(s_times)), 3),
        "cpu_latency_batch26_ms": round(float(np.mean(b_times)), 3),
    }

    with open(metrics_json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print("\n" + "=" * 72)
    print(f"[{model_name}] HELD-OUT TEST BENCHMARK")
    print("=" * 72)
    print(
        f"  • Flood (row)   -> ROC-AUC: {flood_m['roc_auc']:.4f} | PR-AUC: {flood_m['pr_auc']:.4f} | Recall: {flood_m['recall']:.3f} | FAR: {flood_m['false_alarm_rate']:.4f}"
    )
    print(
        f"  • Calibration   -> Brier: {cal_report['raw']['brier_score']:.5f} | ECE: {cal_report['raw']['ece']:.5f} "
        f"(Platt Brier: {cal_report['platt']['brier_score']:.5f}, Rec: {cal_report['platt']['recall']:.3f})"
    )
    print(
        f"  • Event-Level   -> Events: {event_report['detected_events']}/{event_report['actual_events']} "
        f"(Recall: {event_report['event_recall']:.3f} | Prec: {event_report['event_precision']:.3f} | FA/1000h: {event_report['false_alarms_per_1000_steps']:.2f})"
    )
    print(f"  • Footprint     -> Size: {model_size_kb:.1f} KB | 1x Latency: {summary['cpu_latency_single_ms']:.2f} ms | 26x Batch: {summary['cpu_latency_batch26_ms']:.2f} ms")
    print("=" * 72)
    return summary
