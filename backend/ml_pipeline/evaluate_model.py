"""
VIGIL-FLOOD (Step 8): Physically Consistent Stress-Test & Benchmark Evaluator
Runs:
  1. 9 physically consistent synthetic 24-hour stress scenarios (clearly labeled synthetic-only
     with 1h temporal resolution limitations).
  2. Live model & end-to-end pipeline latency checks (XGBoost, 7d LSTM, 24h Bi-LSTM, Causal TCN).
  3. Saved held-out test metrics comparison summary.
"""

import sys
import json
import time
from pathlib import Path
import torch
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

from backend.app.core.ml_engine import ml_engine, FULL_FEATURES
from backend.ml_pipeline.stress_tests import (
    build_physically_consistent_hourly_scenarios,
    verify_sequence_physical_consistency,
)
from backend.ml_pipeline.tcn_model import CausalTCN

MODEL_DIR = PROJECT_ROOT / "backend" / "saved_models"


class VigilFloodLSTM(torch.nn.Module):
    """Exported for backward-compatible import by compare_models.py."""
    def __init__(self, input_dim=8, hidden_dim=64, num_layers=2, output_dim=2):
        super(VigilFloodLSTM, self).__init__()
        self.lstm = torch.nn.LSTM(
            input_size=input_dim,
            hidden_size=hidden_dim,
            num_layers=num_layers,
            batch_first=True,
            dropout=0.2 if num_layers > 1 else 0.0,
        )
        self.fc = torch.nn.Sequential(
            torch.nn.Linear(hidden_dim, 32),
            torch.nn.ReLU(),
            torch.nn.Dropout(0.2),
            torch.nn.Linear(32, output_dim),
            torch.nn.Sigmoid(),
        )

    def forward(self, x):
        lstm_out, _ = self.lstm(x)
        last_step = lstm_out[:, -1, :]
        return self.fc(last_step)


def _seq_last_step_to_dict(seq: np.ndarray) -> dict:
    last = seq[-1]
    out = {}
    for idx, feat in enumerate(FULL_FEATURES):
        val = float(last[idx])
        if feat in ("historical_flood_count", "historical_landslide_count"):
            out[feat] = int(round(val)) if np.isfinite(val) else 1
        elif feat in ("water_level_m", "water_level_rise_rate"):
            out[feat] = val if np.isfinite(val) else None
        else:
            out[feat] = val if np.isfinite(val) else 0.0
    return out


def run_evaluation():
    print("=" * 78)
    print("[*] VIGIL-FLOOD: PHYSICALLY CONSISTENT STRESS SUITE & BENCHMARK VERIFICATION")
    print("=" * 78)
    print("NOTE: Stress tests operate at 1h resolution (cannot resolve <15m cloudburst bursts)")
    print("      and are SYNTHETIC_STRESS_TEST_ONLY (separate from real held-out metrics).\n")

    scenarios = build_physically_consistent_hourly_scenarios()
    for sc in scenarios:
        seq = sc["sequence"]
        cons = verify_sequence_physical_consistency(seq)
        tel = _seq_last_step_to_dict(seq)
        res = ml_engine.predict_risk(
            tel,
            water_sensor_online=sc["water_sensor_online"],
            village_id="VIL-01",
            sequence_hourly=seq,
        )
        ood = res.get("ood_assessment", {})
        bma = res.get("bayesian_model_averaging", {})
        print(
            f"[{sc['id']}] {sc['name']} ({sc['category']})\n"
            f"   Consistency -> RainSums={cons['rainfall_consistency']}, StageRate={cons['stage_rate_consistency']}\n"
            f"   Prediction  -> Risk={res['risk_percentage']}% ({res['risk_level']} {res['risk_badge']}) "
            f"| Model={res['model_type']} ({res['temporal_engine']}) | Degraded={res['degraded_confidence']}\n"
            f"   OOD Check   -> is_ood={ood.get('is_ood')} (score={ood.get('ood_score')}, sev={ood.get('severity')}, type={ood.get('ood_type')})\n"
            f"   Fusion      -> w_neural={bma.get('lstm_weight')}, w_xgb={bma.get('gbdt_weight')}, regime={bma.get('regime')}"
        )

    # Latency benchmark (isolated vs end-to-end)
    print("\n" + "-" * 78)
    print("[*] LATENCY BENCHMARK (Representative Production Shapes, 35 timed runs)")
    sample_sc = scenarios[3]
    tel_4 = _seq_last_step_to_dict(sample_sc["sequence"])
    df_4 = pd.DataFrame([tel_4])[FULL_FEATURES]
    t_xgb, t_e2e_bi, t_bi = [], [], []
    x_24 = torch.randn(1, 24, len(FULL_FEATURES), dtype=torch.float32)

    for i in range(40):
        t0 = time.perf_counter()
        _ = ml_engine.full_flood_model.predict(df_4)
        t1 = time.perf_counter()
        if i >= 5:
            t_xgb.append((t1 - t0) * 1000.0)

        if ml_engine.bilstm_model is not None:
            with torch.no_grad():
                t0 = time.perf_counter()
                _ = ml_engine.bilstm_model(x_24)
                t1 = time.perf_counter()
                if i >= 5:
                    t_bi.append((t1 - t0) * 1000.0)

        t0 = time.perf_counter()
        _ = ml_engine.predict_risk(tel_4, water_sensor_online=True, village_id="VIL-01", sequence_hourly=sample_sc["sequence"])
        t1 = time.perf_counter()
        if i >= 5:
            t_e2e_bi.append((t1 - t0) * 1000.0)

    print(f"  • Isolated XGBoost (1x13):       {np.mean(t_xgb):.2f} ms")
    if t_bi:
        print(f"  • Isolated 24h Bi-LSTM (1x24x13):{np.mean(t_bi):.2f} ms")
    print(f"  • End-to-End predict_risk (24h): {np.mean(t_e2e_bi):.2f} ms (incl. OOD + Batched 30x MC + TreeSHAP + Soil)")

    # Print saved real held-out metrics summary if available
    for label, fname in [
        ("XGBoost", "xgb_training_metrics.json"),
        ("7d-LSTM", "lstm_training_metrics.json"),
        ("24h-BiLSTM", "bilstm_training_metrics.json"),
        ("24h-CausalTCN", "tcn_training_metrics.json"),
    ]:
        p = MODEL_DIR / fname
        if p.exists():
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            fm = data.get("flood_test_metrics", data.get("full_flood", {}))
            cal = data.get("calibration", {})
            ev = data.get("event_level_test", {})
            print(
                f"  • {label:14s} -> ROC-AUC={fm.get('roc_auc')} | PR-AUC={fm.get('pr_auc')} "
                f"| Brier={cal.get('raw_brier', 'N/A')} | ECE={cal.get('raw_ece', 'N/A')} "
                f"| EventRec={ev.get('event_recall', 'N/A')}"
            )
    print("=" * 78)


if __name__ == "__main__":
    run_evaluation()
