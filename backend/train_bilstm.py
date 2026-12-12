"""
VIGIL-FLOOD: PyTorch 24-Hour Hourly Bi-LSTM Training Entrypoint
Delegates to canonical hourly_trainer.py (shared log1p preprocessor, OOD detector,
Brier/ECE calibration, and event-level evaluation).
"""

import sys
from pathlib import Path
import torch
import torch.nn as nn

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.ml_pipeline.hourly_trainer import FEATURES, train_and_evaluate_hourly_model

SEQ_LEN = 24
DATA_PATH = PROJECT_ROOT / "backend" / "data" / "real_multisource_training_data.csv"
MODEL_DIR = PROJECT_ROOT / "backend" / "saved_models"
MODEL_PATH = MODEL_DIR / "bilstm_temporal_model.pt"
SCALER_PKL_PATH = MODEL_DIR / "bilstm_scaler.pkl"
SCALER_JSON_PATH = MODEL_DIR / "bilstm_scaler.json"
OOD_JSON_PATH = MODEL_DIR / "bilstm_ood.json"
METRICS_PATH = MODEL_DIR / "bilstm_training_metrics.json"


class FloodBiLSTM(nn.Module):
    def __init__(self, input_dim=13, hidden_dim=64, num_layers=2, output_dim=2):
        super(FloodBiLSTM, self).__init__()
        self.hidden_dim = hidden_dim
        self.num_layers = num_layers
        self.input_norm = nn.LayerNorm(input_dim)
        self.lstm = nn.LSTM(
            input_size=input_dim,
            hidden_size=hidden_dim,
            num_layers=num_layers,
            batch_first=True,
            bidirectional=True,
            dropout=0.25 if num_layers > 1 else 0.0,
        )
        self.head_norm = nn.LayerNorm(hidden_dim * 2)
        self.fc = nn.Sequential(
            nn.Linear(hidden_dim * 2, 64),
            nn.GELU(),
            nn.Dropout(0.25),
            nn.Linear(64, 32),
            nn.GELU(),
            nn.Linear(32, output_dim),
            nn.Sigmoid(),
        )

    def forward(self, x):
        x_norm = self.input_norm(x)
        lstm_out, _ = self.lstm(x_norm)
        last_step = self.head_norm(lstm_out[:, -1, :])
        return self.fc(last_step)


def main():
    train_and_evaluate_hourly_model(
        model_name="PyTorch_24h_BiLSTM",
        model_builder=lambda: FloodBiLSTM(input_dim=len(FEATURES), hidden_dim=64, num_layers=2, output_dim=2),
        ckpt_metadata={"input_dim": len(FEATURES), "hidden_dim": 64, "num_layers": 2, "output_dim": 2, "seq_len": SEQ_LEN},
        data_path=DATA_PATH,
        model_path=MODEL_PATH,
        scaler_json_path=SCALER_JSON_PATH,
        ood_json_path=OOD_JSON_PATH,
        metrics_json_path=METRICS_PATH,
        scaler_pkl_path=SCALER_PKL_PATH,
        seq_len=SEQ_LEN,
        batch_size=256,
        epochs=16,
        early_stop_patience=4,
        learning_rate=0.0018,
        seed=42,
    )


if __name__ == "__main__":
    main()
