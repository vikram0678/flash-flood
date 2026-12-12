# VigilFlood Model Benchmark & Calibration Report

**Date:** 2026-12-12  
**Evaluation Basis:** Chronological train/validation/test splits with zero temporal leakage (`train_only` scaling & OOD fitting; validation-only threshold & calibrator fitting). Synthetic stress scenarios are reported separately and never mixed into real held-out test metrics.

---

## 1. Held-Out Test Comparison Across All Models

| Model | Horizon / Scope | Test Samples | ROC-AUC | PR-AUC | Recall | Precision | F1 | FAR | Size (KB) | Train Time |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **XGBoost (Full)** | Hourly (`1x13`) | 184,072 | **0.9594** | **0.3673** | 0.4346 | **0.3474** | **0.3861** | **0.0071** | — | — |
| **XGBoost (Fallback)** | Hourly (`1x12`, no gauge) | 184,072 | 0.9686 | 0.3225 | **0.4491** | 0.2550 | 0.3253 | 0.0114 | — | — |
| **7-Day LSTM** | Daily (`7x8`) | 12,620 | 0.9040 | **0.5123** | 0.4940 | 0.5366 | 0.5144 | 0.0238 | 217.09 | 93.26 s |
| **24h Bi-LSTM (Default)** | Hourly (`24x13`) | 183,400 | 0.9298 | 0.2521 | 0.3667 | 0.2660 | 0.3083 | 0.0088 | 596.65 | 299.11 s |
| **24h CausalTCN (Exp.)** | Hourly (`24x13`) | 183,400 | 0.9391 | 0.2626 | 0.3730 | 0.2577 | 0.3048 | 0.0094 | 278.10 | 352.97 s |

- **XGBoost Landslide Metrics:** `RMSE=0.0507`, `R²=0.8947`, `ROC-AUC=0.9041`, `PR-AUC=0.6933`, `Recall=0.7035`.
- **XGBoost LOBO CV (4 held-out basins: Pandoh, Kotropi, Paturi / Oath, Chooralmala):** `Mean ROC-AUC=0.9731`, `Mean R²=0.6766`.
- **7-Day LSTM Landslide Metrics:** `RMSE=0.0587`, `R²=0.9127`, `ROC-AUC=0.9635`, `PR-AUC=0.9069`, `Recall=0.8010`.

---

## 2. 24h Bi-LSTM vs. CausalTCN Head-to-Head (Identical Splits: 160k / 183.4k / 183.4k)

| Metric | 24h Bi-LSTM | 24h CausalTCN | Winner / Observation |
| :--- | ---: | ---: | :--- |
| **Flood RMSE / R²** | 0.0910 / 0.4652 | **0.0895 / 0.4827** | CausalTCN |
| **Flood ROC-AUC** | 0.9298 | **0.9391** | CausalTCN (`+0.0093`) |
| **Flood PR-AUC** | 0.2521 | **0.2626** | CausalTCN (`+0.0105`) |
| **Flood Row Recall / FAR** | 0.3667 / **0.0088** | **0.3730** / 0.0094 | Trade-off |
| **Event-Level Recall** | 0.5676 (`147/259`) | **0.6293** (`163/259`) | CausalTCN (`+16` events) |
| **Event FA / 1000h** | **1.3631** | 1.5758 | Bi-LSTM (`-13.5%` fewer FAs) |
| **Landslide ROC-AUC / PR-AUC** | 0.9392 / 0.6649 | **0.9491 / 0.6992** | CausalTCN |
| **Model Size (KB)** | 596.65 | **278.10** | CausalTCN (`-53.4%`) |
| **1x CPU Latency** | **0.917 ms** | 1.49 ms | Bi-LSTM |
| **26-Village Batch Latency** | **2.068 ms** | 2.51 ms | Bi-LSTM |
| **Strict Future-Leakage Free** | Bidirectional on window | **Strict Causal (`< 1e-6`)** | CausalTCN |

**Production Selection Decision:**  
Per engineering policy, **`PyTorch_24h_BiLSTM` remains the production default** until multi-seed reproducibility and shadow-replay checks confirm CausalTCN's false-alarm trade-off. `CausalTCN` is available immediately via `VIGIL_HOURLY_NEURAL_ENGINE=tcn`.

---

## 3. Brier Score, ECE & Validation-Fitted Probability Calibration

| Model | Val Positive / Total | Decision Th. | Raw Brier | Raw ECE | Platt Brier | Platt ECE | Platt Recall | Isotonic Brier | Isotonic ECE | Isotonic Recall | Recommended Mode |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **XGBoost (Full)** | 753 / 184,072 | 0.49 | 0.057771 | 0.196812 | 0.007334 | 0.003452 | 0.0057 | 0.007051 | 0.001565 | 0.0126 | `uncalibrated_raw` |
| **7-Day LSTM** | 453 / 12,620 | 0.46 | 0.060623 | 0.140740 | 0.035061 | 0.011576 | 0.3533 | 0.035403 | 0.016229 | 0.4072 | `isotonic_val_fitted` |
| **24h Bi-LSTM** | 753 / 183,400 | 0.50 | 0.071318 | 0.215342 | 0.008131 | 0.001561 | 0.0000 | 0.007518 | 0.001187 | 0.0057 | `uncalibrated_raw` |
| **24h CausalTCN** | 753 / 183,400 | 0.50 | 0.071373 | 0.218082 | 0.007986 | 0.001614 | 0.0000 | 0.007452 | 0.001571 | 0.0000 | `uncalibrated_raw` |

**Key Calibration Finding:**  
Because the hourly flood base rate is very low (`0.41%` validation, `0.86%–0.87%` test), class-weighted models produce higher raw risk scores (`0.20–0.60`), yielding strong recall (`0.37–0.43`) but elevated raw ECE (`0.197–0.218`). Applying Platt or Isotonic scaling pulls probabilities toward the true `~0.008` base rate (dropping Brier to `~0.007–0.008` and ECE to `~0.0015`), which **collapses recall to near `0.00`** if paired with a fixed `0.49–0.50` warning threshold. Therefore, raw risk scores are retained for thresholded warning until operational threshold re-indexing is validated.

---

## 4. CPU Inference Latency Benchmark (Representative Production Shapes)

| Path | Baseline (Before) | Post-Change (After) | Notes |
| :--- | ---: | ---: | :--- |
| **Isolated XGBoost (`1x13`)** | 4.238 ms | **2.00 ms** | 35-run mean |
| **Isolated 7d LSTM (`1x7x8` / `26x7x8`)** | 1.114 ms (1x) | **0.565 ms** (26x batch) | — |
| **Isolated 24h Bi-LSTM (`1x24x13`)** | 2.643 ms | **0.917 ms** (train bench) / **2.62 ms** (eval) | — |
| **End-to-End `predict_risk` (24h)** | 44.446 ms / 94.981 ms | **26.38 ms** | Includes OOD check + batched 30x MC Dropout + native TreeSHAP + Soil engine |

---

## 5. Synthetic Stress Suite (`SYNTHETIC_STRESS_TEST_ONLY`, 1h Resolution)

> [!NOTE]
> All scenarios below operate at 1-hour temporal resolution (cannot resolve `<15 min` sub-hourly cloudburst peaks) and are **synthetic stress probes only**.

| ID | Scenario | RainSums / StageRate Consistent | Predicted Risk | Model Regime | Degraded Confidence |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **STRESS-01** | Normal Weather | Yes | 17% (LOW) | `STEADY_STATE_EQUILIBRIUM` | False |
| **STRESS-02** | Sustained Monsoon | Yes | 76% (CRITICAL) | `OOD_CONTEXT_ATTENUATED_FUSION` | True |
| **STRESS-03** | Gradually Intensifying Rain | Yes | 71% (HIGH) | `OOD_CONTEXT_ATTENUATED_FUSION` | True |
| **STRESS-04** | Sudden Convective Burst (65–70 mm/h) | Yes | 76% (CRITICAL) | `OOD_CONTEXT_ATTENUATED_FUSION` | True |
| **STRESS-05** | High Antecedent Saturation | Yes | 75% (HIGH) | `OOD_CONTEXT_ATTENUATED_FUSION` | True |
| **STRESS-06** | Rapidly Rising River (Upstream Surge) | Yes | 34% (MODERATE) | `OOD_CONTEXT_ATTENUATED_FUSION` | True |
| **STRESS-07** | Missing Rainfall (NaN Safe) | Yes | 40% (MODERATE) | `OOD_INVALID_INPUT_NEURAL_BYPASS` | True |
| **STRESS-08** | Missing River Gauge (Fallback) | Yes | 90% (CRITICAL) | `FALLBACK_ML_MODEL` (`STANDALONE_XGBOOST`) | True |
| **STRESS-09** | Corrupted Sensor Spike Anomaly | Yes | 75% (HIGH) | `OOD_INVALID_INPUT_NEURAL_BYPASS` | True |
