"""
Experimental Causal Temporal Convolutional Network (TCN) Training
Benchmarked strictly on identical chronological splits, log1p preprocessor, OOD calibration,
loss, and random seed as train_bilstm.py.
"""

import sys
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.ml_pipeline.tcn_model import CausalTCN
from backend.ml_pipeline.hourly_trainer import FEATURES, train_and_evaluate_hourly_model

SEQ_LEN = 24
DATA_PATH = PROJECT_ROOT / "backend" / "data" / "real_multisource_training_data.csv"
MODEL_DIR = PROJECT_ROOT / "backend" / "saved_models"
MODEL_PATH = MODEL_DIR / "tcn_temporal_model.pt"
SCALER_JSON_PATH = MODEL_DIR / "tcn_scaler.json"
OOD_JSON_PATH = MODEL_DIR / "tcn_ood.json"
METRICS_PATH = MODEL_DIR / "tcn_training_metrics.json"


def main():
    channels = [64, 64, 64]
    kernel_size = 3
    dropout = 0.2
    train_and_evaluate_hourly_model(
        model_name="PyTorch_24h_CausalTCN",
        model_builder=lambda: CausalTCN(
            input_dim=len(FEATURES),
            num_channels=channels,
            kernel_size=kernel_size,
            dropout=dropout,
            output_dim=2,
        ),
        ckpt_metadata={
            "input_dim": len(FEATURES),
            "num_channels": channels,
            "kernel_size": kernel_size,
            "dropout": dropout,
            "output_dim": 2,
            "seq_len": SEQ_LEN,
        },
        data_path=DATA_PATH,
        model_path=MODEL_PATH,
        scaler_json_path=SCALER_JSON_PATH,
        ood_json_path=OOD_JSON_PATH,
        metrics_json_path=METRICS_PATH,
        scaler_pkl_path=None,
        seq_len=SEQ_LEN,
        batch_size=256,
        epochs=16,
        early_stop_patience=4,
        learning_rate=0.0018,
        seed=42,
    )


if __name__ == "__main__":
    main()
