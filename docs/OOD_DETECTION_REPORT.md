# VigilFlood Out-of-Distribution (OOD) Detection Report

**Date:** 2026-12-12  
**Module:** `backend/ml_pipeline/ood_detector.py` (`DistributionOODDetector`)

---

## 1. Score Definition & Statistical Formulation
Given a standardized feature vector $z \in \mathbb{R}^F$ produced by the train-fitted `TabularSequencePreprocessor` (`log1p` on nonnegative skewed rainfall/discharge features followed by train-only z-scoring):

1. **Shrinkage Multivariate Mahalanobis Distance:**
   $$d_M(z) = \sqrt{(z - \mu_z)^T \Sigma_{\text{reg}}^{-1} (z - \mu_z)}, \quad \Sigma_{\text{reg}} = (1 - \lambda)\Sigma_{\text{train}} + \lambda I, \quad \lambda = 0.05$$
2. **Per-Feature Standardized Exceedance:**
   $$z_{\max}(z) = \max_i |z_i|$$
3. **Normalized Composite OOD Score:**
   $$\text{ood\_score} = \max\left(\frac{d_M(z)}{\tau_M}, \frac{z_{\max}(z)}{\tau_z}\right)$$
   - `ood_score <= 1.0`: Within calibrated training distribution (`is_ood = False`).
   - `ood_score > 1.0`: Outside training distribution (`is_ood = True`; `severity="moderate"` for `1.0 < score <= 1.5`, `"high"` for `score > 1.5`).
   - `ood_score` is **not** a flood probability; it measures distance from the training manifold and triggers neural weight attenuation and uncertainty widening in `ml_engine.py`.

---

## 2. Train-Fitted & Validation-Calibrated Thresholds

All covariance parameters were fitted strictly on training observations and all thresholds calibrated strictly on chronological validation observations:

| Model Scope | Val Sample Count | Maha Quantile (`q=0.99`) | Feature-z Quantile (`q=0.995`) | Val `p95` Maha | Val `p99` Maha | Val Max Maha | Val False-OOD Rate | Val High-OOD Rate |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **7-Day LSTM (`8` features)** | 12,970 | **4.8554** | **4.4652** | 3.9276 | 4.8554 | 6.7740 | **1.01%** | 0.00% |
| **24h Bi-LSTM / TCN (`13` features)** | 184,072 | **7.0987** | **5.5068** | 5.3851 | 7.0987 | 22.7380 | **1.05%** | 0.10% |

---

## 3. Anomaly Classification & Context-Aware Fusion Behavior

Measured across `evaluate_model.py` stress probes (`SYNTHETIC_STRESS_TEST_ONLY`):

| Probe | `is_ood` | `ood_score` | Severity | OOD Classification | Neural Weight (`w_neural`) | XGB Weight (`w_xgb`) | Fusion Regime |
| :--- | :---: | ---: | :--- | :--- | ---: | ---: | :--- |
| **STRESS-01** Normal Weather | `False` | 0.5699 | `none` | `in_distribution` | 0.520 | 0.480 | `STEADY_STATE_EQUILIBRIUM` |
| **STRESS-02** Sustained Monsoon | `True` | 1.1788 | `moderate` | `multivariate_and_feature_extreme` | 0.544 | 0.456 | `OOD_CONTEXT_ATTENUATED_FUSION` |
| **STRESS-03** Gradual Intensification | `True` | 1.7483 | `high` | `multivariate_and_feature_extreme` | 0.273 | 0.727 | `OOD_CONTEXT_ATTENUATED_FUSION` |
| **STRESS-04** Sudden Convective (65–70 mm/h) | `True` | 2.4682 | `high` | `multivariate_and_feature_extreme` | 0.103 | 0.897 | `OOD_CONTEXT_ATTENUATED_FUSION` |
| **STRESS-05** High Antecedent Saturation | `True` | 1.6536 | `high` | `multivariate_and_feature_extreme` | 0.301 | 0.699 | `OOD_CONTEXT_ATTENUATED_FUSION` |
| **STRESS-06** Rapid River Surge | `True` | 2.1600 | `high` | `multivariate_and_feature_extreme` | 0.157 | 0.843 | `OOD_CONTEXT_ATTENUATED_FUSION` |
| **STRESS-07** Missing Rain (NaN) | `True` | 1.5402 | `high` | `invalid_missing_input` | 0.000 | 1.000 | `OOD_INVALID_INPUT_NEURAL_BYPASS` |
| **STRESS-09** Corrupted Sensor Spike | `True` | 4.4837 | `high` | `invalid_missing_input` | 0.000 | 1.000 | `OOD_INVALID_INPUT_NEURAL_BYPASS` |

- **7-Day Storm Replay OOD Checks:** `2023 Beas` (`ood_score=0.7554`), `2024 Samej` (`ood_score=0.7319`), and `Dry Baseline` (`ood_score=0.4065`) remained cleanly in-distribution on daily aggregated features.
- **Defect Resolved:** On the pre-improvement baseline, the `65 mm/h` cloudburst probe produced a `+66σ` linear z-score on `rain_1h`, causing raw Bi-LSTM (`0.0894`) to pull XGBoost (`0.7435`) down to `0.2854 (LOW)`. With `log1p` + `OOD_CONTEXT_ATTENUATED_FUSION` (`w_neural=0.103`, `w_xgb=0.897`), `STRESS-04` now surfaces `76% (CRITICAL 🔴)` with explicit `degraded_confidence=True`.
