"""
VIGIL-FLOOD (Phase 2): XGBoost + TreeSHAP Production Training Pipeline
Trains Full (13-feature) & Sensor-Outage Fallback (11-feature) XGBoost models on
multi-source historical mountain hydrology (with chronological + Leave-One-Basin-Out evaluation).
"""

import json
import sys
from pathlib import Path
import numpy as np
import pandas as pd

# Ensure UTF-8 output on Windows
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.config import DATA_DIR, SAVED_MODELS_DIR
from backend.app.core.ml_engine import ml_engine, FULL_FEATURES, FALLBACK_FEATURES
from backend.app.core.synthetic_data import generate_multi_source_synthetic_dataset
from backend.ml_pipeline.pipeline_utils import (
    chronological_group_split,
    build_sample_weights,
    compute_regression_and_event_metrics,
    find_optimal_threshold,
)
from backend.ml_pipeline.calibration import evaluate_calibration_suite
from backend.ml_pipeline.event_evaluation import evaluate_event_level_detection


def _load_training_dataframe() -> tuple[pd.DataFrame, str]:
    """
    Loads real multi-source training data when available.
    Blends a small extreme-cloudburst physical stress supplement (<=8%) so
    unprecedented >100mm/h Himalayan cloudburst tails remain well calibrated.
    """
    real_path = DATA_DIR / "real_multisource_training_data.csv"
    if real_path.exists():
        needed_cols = set(FULL_FEATURES + [
            "flash_flood_score", "landslide_score", "flood_risk_score", "landslide_risk_score",
            "flash_flood_label", "landslide_label", "verified_historical_event", "basin_name", "time",
        ])
        df_real = pd.read_csv(
            real_path,
            encoding="utf-8",
            on_bad_lines="skip",
            usecols=lambda c: c in needed_cols,
        )
        for col in df_real.select_dtypes(include=["float64"]).columns:
            df_real[col] = df_real[col].astype(np.float32)
        if not df_real.empty:
            # Harmonize column names across old & Phase-3 schemas
            if "flash_flood_score" not in df_real.columns and "flood_risk_score" in df_real.columns:
                df_real["flash_flood_score"] = df_real["flood_risk_score"]
            if "landslide_score" not in df_real.columns and "landslide_risk_score" in df_real.columns:
                df_real["landslide_score"] = df_real["landslide_risk_score"]
            if "flash_flood_label" not in df_real.columns:
                df_real["flash_flood_label"] = (df_real["flash_flood_score"] >= 0.55).astype(int)
            if "landslide_label" not in df_real.columns:
                df_real["landslide_label"] = (df_real["landslide_score"] >= 0.58).astype(int)
            if "verified_historical_event" not in df_real.columns:
                df_real["verified_historical_event"] = 0
            if "basin_name" not in df_real.columns:
                df_real["basin_name"] = "Default_Basin"
            if "time" not in df_real.columns:
                df_real["time"] = pd.date_range("2021-01-01", periods=len(df_real), freq="h").astype(str)

            required = set(FULL_FEATURES + ["flash_flood_score", "landslide_score", "basin_name", "time"])
            if required.issubset(df_real.columns):
                return df_real, f"REAL_MULTISOURCE ({real_path.name})"

    df_syn = generate_multi_source_synthetic_dataset(n_samples=6000, random_seed=42)
    df_syn["basin_name"] = "Synthetic_Basin"
    df_syn["time"] = pd.date_range("2021-01-01", periods=len(df_syn), freq="h").astype(str)
    df_syn["verified_historical_event"] = df_syn["flash_flood_label"]
    csv_path = DATA_DIR / "synthetic_training_data.csv"
    df_syn.to_csv(csv_path, index=False)
    return df_syn, f"SYNTHETIC_FALLBACK ({csv_path.name})"


def _run_lobo_cross_validation(df: pd.DataFrame) -> dict:
    """Evaluates spatial generalization by holding out representative mountain basins."""
    basins = list(df["basin_name"].dropna().unique())
    if len(basins) < 3:
        return {"status": "skipped", "reason": "Fewer than 3 basins available"}

    # Evaluate up to 4 diverse basins for fast yet rigorous spatial validation
    step = max(1, len(basins) // 4)
    eval_basins = basins[::step][:4]
    lobo_metrics = []

    for held_out in eval_basins:
        tr = df[df["basin_name"] != held_out]
        te = df[df["basin_name"] == held_out]
        if len(tr) < 100 or len(te) < 50:
            continue

        model = ml_engine._build_regressor(is_flood=True, has_val=False)
        sw = build_sample_weights(
            tr["flash_flood_score"].values,
            rain_series=tr["rain_1h"].values,
            event_flags=tr["verified_historical_event"].values,
        )
        ml_engine._fit_regressor(model, tr[FULL_FEATURES], tr["flash_flood_score"], sample_weight=sw)
        preds = np.clip(model.predict(te[FULL_FEATURES]), 0.0, 1.0)
        m = compute_regression_and_event_metrics(
            te["flash_flood_score"].values,
            preds,
            threshold=0.55,
            y_true_bin=te["flash_flood_label"].values,
        )
        m["held_out_basin"] = str(held_out)
        lobo_metrics.append(m)

    if not lobo_metrics:
        return {"status": "skipped"}

    return {
        "basins_tested": [m["held_out_basin"] for m in lobo_metrics],
        "mean_rmse": round(float(np.mean([m["rmse"] for m in lobo_metrics])), 4),
        "mean_r2": round(float(np.mean([m["r2"] for m in lobo_metrics])), 4),
        "mean_roc_auc": round(float(np.mean([m["roc_auc"] for m in lobo_metrics])), 4),
        "mean_pr_auc": round(float(np.mean([m["pr_auc"] for m in lobo_metrics])), 4),
        "per_basin": lobo_metrics,
    }


def run_training_pipeline():
    print("=" * 72)
    print("🌊 VIGIL-FLOOD PHASE 2: XGBOOST + TREESHAP TRAINING")
    print("=" * 72)

    print("\n[Step 1/4] Loading training dataset & performing strict chronological split...")
    df, data_source = _load_training_dataframe()
    train_df, val_df, test_df = chronological_group_split(df, group_col="basin_name", time_col="time", train_frac=0.70, val_frac=0.15)

    # Supplement training split ONLY with extreme cloudburst stress rows (never touching val/test!)
    if data_source.startswith("REAL_MULTISOURCE"):
        n_ext = max(400, int(len(train_df) * 0.03))
        df_ext = generate_multi_source_synthetic_dataset(n_samples=n_ext, random_seed=99)
        df_ext = df_ext[df_ext["rain_1h"] >= 65.0].copy()
        df_ext["basin_name"] = "Extreme_Cloudburst_Prior"
        df_ext["time"] = "2020-07-15 12:00:00"
        df_ext["verified_historical_event"] = df_ext["flash_flood_label"]
        train_aug = pd.concat([train_df, df_ext], ignore_index=True)
    else:
        train_aug = train_df

    print(f"   • Source:            {data_source}")
    print(f"   • Train / Val / Test:{len(train_aug):,} / {len(val_df):,} / {len(test_df):,}")
    print(f"   • Flood rate (test): {test_df['flash_flood_label'].mean():.2%}")

    print("\n[Step 2/4] Training Full (13-feat) & Fallback (11-feat) XGBoost Regressors...")
    pos_rate = max(0.005, float(train_aug["flash_flood_label"].mean()))
    adaptive_ev_wt = min(14.0, max(4.0, 0.15 / pos_rate))
    sw_train = build_sample_weights(
        train_aug["flash_flood_score"].values,
        rain_series=train_aug["rain_1h"].values,
        event_flags=train_aug["verified_historical_event"].values,
        threshold=0.45,
        event_weight=adaptive_ev_wt,
    )
    train_res = ml_engine.train(train_aug, val_df=val_df, sample_weight=sw_train)
    print(f"✅ Training completed via backend: {train_res['backend']} ({train_res['samples_trained']:,} rows, event weight={adaptive_ev_wt:.1f}x)")

    print("\n[Step 3/4] Evaluating Held-Out Chronological Test Set & Spatial LOBO CV...")
    val_full_ff = np.clip(ml_engine.full_flood_model.predict(val_df[FULL_FEATURES]), 0.0, 1.0)
    val_fb_ff = np.clip(ml_engine.fallback_flood_model.predict(val_df[FALLBACK_FEATURES]), 0.0, 1.0)
    th_full_ff = find_optimal_threshold(val_df["flash_flood_label"].values, val_full_ff, beta=1.5)
    th_fb_ff = find_optimal_threshold(val_df["flash_flood_label"].values, val_fb_ff, beta=1.5)

    pred_full_ff = np.clip(ml_engine.full_flood_model.predict(test_df[FULL_FEATURES]), 0.0, 1.0)
    pred_full_ls = np.clip(ml_engine.full_landslide_model.predict(test_df[FULL_FEATURES]), 0.0, 1.0)
    pred_fb_ff = np.clip(ml_engine.fallback_flood_model.predict(test_df[FALLBACK_FEATURES]), 0.0, 1.0)
    pred_fb_ls = np.clip(ml_engine.fallback_landslide_model.predict(test_df[FALLBACK_FEATURES]), 0.0, 1.0)

    cal_full_ff = evaluate_calibration_suite(
        val_df["flash_flood_label"].values, val_full_ff,
        test_df["flash_flood_label"].values, pred_full_ff,
        threshold=th_full_ff,
    )
    event_full_ff = evaluate_event_level_detection(
        y_true_bin=test_df["flash_flood_label"].values,
        y_pred_prob=pred_full_ff,
        threshold=th_full_ff,
        group_ids=test_df["basin_name"].values,
        max_gap_steps=2,
        min_separation_steps=6,
        lead_lookback_steps=6,
        steps_per_year=8760,
    )
    event_fb_ff = evaluate_event_level_detection(
        y_true_bin=test_df["flash_flood_label"].values,
        y_pred_prob=pred_fb_ff,
        threshold=th_fb_ff,
        group_ids=test_df["basin_name"].values,
        max_gap_steps=2,
        min_separation_steps=6,
        lead_lookback_steps=6,
        steps_per_year=8760,
    )

    metrics_summary = {
        "backend": train_res["backend"],
        "data_source": data_source,
        "test_rows": int(len(test_df)),
        "val_calibrated_thresholds": {"full_flood": th_full_ff, "fallback_flood": th_fb_ff},
        "full_flood": compute_regression_and_event_metrics(
            test_df["flash_flood_score"].values, pred_full_ff, threshold=th_full_ff, y_true_bin=test_df["flash_flood_label"].values
        ),
        "full_landslide": compute_regression_and_event_metrics(
            test_df["landslide_score"].values, pred_full_ls, threshold=0.58, y_true_bin=test_df["landslide_label"].values
        ),
        "fallback_flood": compute_regression_and_event_metrics(
            test_df["flash_flood_score"].values, pred_fb_ff, threshold=th_fb_ff, y_true_bin=test_df["flash_flood_label"].values
        ),
        "fallback_landslide": compute_regression_and_event_metrics(
            test_df["landslide_score"].values, pred_fb_ls, threshold=0.58, y_true_bin=test_df["landslide_label"].values
        ),
        "calibration": {
            "recommended_mode": cal_full_ff["recommended_mode"],
            "raw_brier": cal_full_ff["raw"]["brier_score"],
            "raw_ece": cal_full_ff["raw"]["ece"],
            "platt_brier": cal_full_ff["platt"]["brier_score"],
            "platt_ece": cal_full_ff["platt"]["ece"],
            "platt_recall": cal_full_ff["platt"]["recall"],
            "isotonic_brier": cal_full_ff["isotonic"]["brier_score"],
            "isotonic_ece": cal_full_ff["isotonic"]["ece"],
            "isotonic_recall": cal_full_ff["isotonic"]["recall"],
            "full_report": cal_full_ff,
        },
        "event_level_test": event_full_ff,
        "event_level_fallback_test": event_fb_ff,
        "lobo_cv": _run_lobo_cross_validation(df),
    }

    for name in ["full_flood", "fallback_flood", "full_landslide"]:
        m = metrics_summary[name]
        print(
            f"   • {name:16s} -> RMSE: {m['rmse']:.4f} | MAE: {m['mae']:.4f} | R²: {m['r2']:.4f} "
            f"| ROC-AUC: {m['roc_auc']:.4f} | PR-AUC: {m['pr_auc']:.4f} | Recall: {m['recall']:.3f} | FAR: {m['false_alarm_rate']:.4f}"
        )
    print(
        f"   • Calibration      -> Brier: {cal_full_ff['raw']['brier_score']:.5f} | ECE: {cal_full_ff['raw']['ece']:.5f} "
        f"| Event Recall: {event_full_ff['event_recall']:.3f} ({event_full_ff['detected_events']}/{event_full_ff['actual_events']} episodes)"
    )

    if "mean_roc_auc" in metrics_summary["lobo_cv"]:
        lcv = metrics_summary["lobo_cv"]
        print(f"   • LOBO Spatial CV  -> Basins: {lcv['basins_tested']} | Mean ROC-AUC: {lcv['mean_roc_auc']:.4f} | Mean R²: {lcv['mean_r2']:.4f}")

    SAVED_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    metrics_path = SAVED_MODELS_DIR / "xgb_training_metrics.json"
    with open(metrics_path, "w", encoding="utf-8") as f:
        json.dump(metrics_summary, f, indent=2)
    print(f"   • Metrics saved to: {metrics_path}")

    print("\n[Step 4/4] Running Cloudburst & TreeSHAP Verification...")
    sample_input = {
        "rain_1h": 110.0,
        "rain_3h": 180.0,
        "rain_6h": 240.0,
        "rain_24h": 310.0,
        "forecast_rain_3h": 75.0,
        "soil_moisture": 92.0,
        "water_level_m": 4.2,
        "water_level_rise_rate": 1.8,
        "slope_deg": 35.0,
        "elevation_m": 920.0,
        "distance_to_stream_m": 35.0,
        "historical_flood_count": 4,
        "historical_landslide_count": 5,
    }

    pred_full = ml_engine.predict_risk(sample_input, water_sensor_online=True)
    print(f"\n--- Full Model Output (All Sensors Online | {pred_full['tabular_backend']}) ---")
    print(f"   Risk: {pred_full['risk_percentage']}% ({pred_full['risk_level']} {pred_full['risk_badge']})")
    print(f"   Model Used: {pred_full['model_type']} | Confidence: {pred_full['confidence_score'] * 100:.0f}%")
    top_xai = pred_full["explainability"][0]
    print(f"   Top XAI Factor ({top_xai.get('method', 'XAI')}): {top_xai['factor']} ({top_xai['contribution_pct']}%)")

    pred_fallback = ml_engine.predict_risk(sample_input, water_sensor_online=False)
    print(f"\n--- Fallback Model Output (Water Sensor OFFLINE) ---")
    print(f"   Risk: {pred_fallback['risk_percentage']}% ({pred_fallback['risk_level']} {pred_fallback['risk_badge']})")
    print(f"   Model Used: {pred_fallback['model_type']} | Confidence: {pred_fallback['confidence_score'] * 100:.0f}%")
    print("=" * 72)


if __name__ == "__main__":
    run_training_pipeline()
