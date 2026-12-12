# VigilFlood ML Engineering Improvements Summary

**Date:** 2026-12-12  
**Scope:** Improvements A–H implemented across training, preprocessing, inference fusion, evaluation, and regression testing while preserving all existing FastAPI, WebSocket, and React UI response contracts.

---

## 1. Improvement A — Shared `log1p` Preprocessing & Feature Parity
- **Module:** `backend/ml_pipeline/preprocessing.py` (`TabularSequencePreprocessor`)
- **Nonnegative Skewed Features Transformed via `log1p(max(x, 0))`:**
  - **Hourly (24h models):** `rain_1h`, `rain_3h`, `rain_6h`, `rain_24h`, `forecast_rain_3h`
  - **Daily (7d LSTM):** `precipitation_mm`, `rain_3d_sum_mm`, `rain_7d_sum_mm`, `river_discharge_m3s`
- **Untransformed Features:** Signed/bounded variables (`water_level_rise_rate`, `soil_moisture`, terrain `slope_deg`/`elevation_m`, `temperature_c`, `relative_humidity_pct`) remain untransformed before z-score normalization.
- **Guarantees:**
  - Scalers are fitted strictly on training data and serialized with transformation metadata (`log1p_features`, `mean`, `scale`, `schema_version`).
  - Zero silent clipping of extreme rainfall/discharge observations.
  - Identical `TabularSequencePreprocessor.transform()` path shared between training (`hourly_trainer.py`, `train_lstm.py`) and live inference (`ml_engine.py`, `compare_models.py`), with automatic legacy JSON fallback.
- **Live Hydrological Parity Fixes:**
  - `soil_lithology_engine.py`: added `get_porosity_reference()` and `volumetric_to_saturation_pct()` so live Open-Meteo `m³/m³` soil moisture converts cleanly to `0–100%` saturation matching HSG A–D porosity across `live_weather_engine.py` and `multi_basin_manager.py`.
  - `live_weather_engine.py`: aligned `now_dt` to `ZoneInfo("Asia/Kolkata")` (IST) instead of system local time.

---

## 2. Improvement B — Training-Distribution-Aware OOD Detection
- **Module:** `backend/ml_pipeline/ood_detector.py` (`DistributionOODDetector`)
- **Method:** Shrinkage-regularized multivariate Mahalanobis distance ($\Sigma_{\text{reg}} = (1 - \lambda)\Sigma + \lambda I$, $\lambda = 0.05$) combined with per-feature standardized exceedance (`max(|z_i|)`), fitted strictly on training standardized features.
- **Threshold Calibration:** `mahalanobis_threshold` (`q=0.99`) and `feature_z_threshold` (`q=0.995`) calibrated on held-out chronological validation data only (`Val False-OOD Rate: 1.01%` for 7d LSTM; `1.05%` for 24h hourly models).
- **Distinctions:** Explicitly separates `invalid_input` (NaN/Inf or physically impossible values), `extreme_weather_ood` (high rainfall/discharge exceedance), and `multivariate_ood` (unusual feature correlation), supporting both `[F]` observations and `[T, F]` sequences.
- See `docs/OOD_DETECTION_REPORT.md` for threshold tables and validation checks.

---

## 3. Improvement C — Context-Aware Bayesian Fusion & Vectorized MC Dropout
- **Module:** `backend/app/core/ml_engine.py`
- **OOD-Aware Model Weighting:** `_compute_bayesian_model_weights()` applies exponential reliability decay $\exp(-\alpha \cdot \max(\text{ood\_score} - 1.0, 0.0))$ (`ML_OOD_DECAY_ALPHA = 1.35`) to the neural branch when inputs are OOD, preventing an extrapolating sequence model from diluting XGBoost and physical hazard signals.
- **Uncertainty & Diagnostics:**
  - `_predict_mc_dropout()` vectorized into a single `[n_samples, T, F]` batch forward pass.
  - `_calculate_uncertainty_bounds()` widens uncertainty bands under OOD inputs or inter-model disagreement.
  - Added non-breaking `ood_assessment`, `observed_hazard_indicators`, and `degraded_confidence` diagnostics alongside preserved `model_type` (`FALLBACK_ML_MODEL`, `FULL_ML_MODEL`, `HYBRID_LSTM_GBDT_ENSEMBLE`), 5 UI factor names, and official alert thresholds (`0.30 / 0.55 / 0.75`).
- **Native TreeSHAP Stability:** Switched XGBoost attribution in `_calculate_explainability()` to native C++ `pred_contribs=True` (resolving XGBoost `"[1.7863812E-1]"` `base_score` parsing failures in `shap.TreeExplainer`).

---

## 4. Improvement D — Strictly Causal Temporal Convolutional Network (`CausalTCN`)
- **Modules:** `backend/ml_pipeline/tcn_model.py`, `backend/ml_pipeline/train_tcn.py`, `backend/ml_pipeline/hourly_trainer.py`
- **Architecture:** `CausalConv1d` (left-only padding `(kernel_size - 1) * dilation`) + 3 residual dilated blocks (`channels=(64, 64, 64)`, `dilations=(1, 2, 4)`, 29-step causal receptive field).
- **Causality Defect Caught & Fixed:** Initial unit testing (`test_tcn_shapes_and_strict_causality`) detected subtle temporal leakage (`2.26e-6`) from `nn.GroupNorm(1, C)` normalizing across `(C, T)` (including future timesteps). Replaced `GroupNorm(1)` with `ChannelLayerNorm1d` (normalizing strictly across channels per timestep `t`), eliminating future leakage (`< 1e-6` even under large non-uniform future perturbations).
- **Production Default Policy:** `FloodBiLSTM` remains the default hourly neural engine unless `CausalTCN` proves reproducibly superior across held-out metrics (`VIGIL_HOURLY_NEURAL_ENGINE=tcn` available for experimental switching).

---

## 5. Improvements E, F, G — Calibration, Event Evaluation & Stress Testing
- **Calibration (`backend/ml_pipeline/calibration.py`):** Implemented Brier score, Expected Calibration Error (ECE), 10-bin reliability diagrams, and validation-fitted Platt & Isotonic calibration. Highlighted the rare-event threshold interaction (`0.86%` base rate): calibration lowers Brier/ECE dramatically but reduces raw recall if paired with an unadjusted threshold (`0.49`–`0.50`).
- **Event-Level Evaluation (`backend/ml_pipeline/event_evaluation.py`):** Groups consecutive positive observations into episodes (`max_gap_steps`, `min_separation_steps`), computing event-level recall, precision, duplicate detections, false alarms per 1000 steps/year, and detection lead time.
- **Physically Consistent Stress Suite (`backend/ml_pipeline/stress_tests.py`, `evaluate_model.py`):** Replaced the contradictory flat `75 mm/h × 24h` probe with 9 physically consistent scenarios (`normal_dry`, `sustained_monsoon`, `gradual_intensification`, `sudden_convective_burst`, `high_antecedent_wetness`, `rising_river_level`, `missing_rainfall_sensor`, `missing_river_sensor`, `sensor_spike_anomaly`), explicitly labeled `SYNTHETIC_STRESS_TEST_ONLY` and noting 1-hour temporal resolution limits.

---

## 6. Pipeline Memory & Verification Summary
- **Memory Optimization:** Replaced DataFrame slicing in `pipeline_utils.chronological_group_split()` with index-only slicing, pruned CSV reads with `usecols`/`float32`, and introduced lazy `IndexedSequenceDataset` to avoid Windows CPU OOM on 1.22M hourly rows.
- **Verification:** `37/37` unit and regression tests pass across `test_pipeline.py`, `test_aapda_mitra.py`, `test_earth_engine_routing.py`, and `test_ml_improvements.py` (`Ran 37 tests in 28.097s — OK`).
