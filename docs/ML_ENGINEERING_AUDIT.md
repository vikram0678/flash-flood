# VigilFlood — Principal ML Engineering & Hydrological System Audit

> **Audit Scope:** End-to-end inspection of data ingestion, feature pipelines, ML/DL training, production inference, hydrological coupling, evaluation metrics, and API/dashboard contracts across `backend/` and `frontend_react/`.  
> **Audit Rule Compliance:** Baseline established **prior to modifying any source code** (`0` `.py`/`.ts` source files edited during Step 1–2).

---

## 1. Repository Inspection Inventory

### 1.1 Core Files Inspected
1. `backend/train_bilstm.py` (349 lines) — 24h hourly Bi-LSTM training on `real_multisource_training_data.csv`
2. `backend/ml_pipeline/evaluate_model.py` (167 lines) — 7-day LSTM & 24h Bi-LSTM scenario/latency check
3. `backend/app/core/ml_engine.py` (~870 lines) — Production XGBoost, native C++ TreeSHAP, 7d LSTM, 24h Bi-LSTM, BMA fusion, MC Dropout, conformal bounds, temperature scaling, physics guardrail
4. `backend/app/core/multi_basin_manager.py` (492 lines) — 4-basin / 26-village runtime orchestrator
5. `backend/train_models.py` (189 lines) — XGBoost Full (13-feat) + Fallback (11-feat) training & LOBO CV
6. `backend/ml_pipeline/train_lstm.py` (340 lines) — 7-day daily LSTM training & storm replay
7. `backend/app/core/sensor_health.py` (121 lines) — Plausibility bounds & sensor outage manager
8. `backend/app/core/live_weather_engine.py` (280 lines) — Bulk 240h Open-Meteo + GloFAS fetcher & sequence builder
9. `backend/app/core/earth_engine_connector.py` (469 lines) — GEE WorldPop 100m, Copernicus 30m DEM, Sentinel-1 SAR
10. `backend/app/core/soil_lithology_engine.py` (82 lines) — USDA/NRCS HSG A–D & Horton infiltration
11. `backend/app/core/river_cascade_engine.py` (119 lines) — Directed river graph & Manning-Seddon celerity routing
12. Supporting production/test files: `backend/app/api/routes.py`, `backend/app/api/websocket.py`, `backend/app/core/sanitizers.py`, `backend/app/core/simulation.py`, `backend/app/core/lead_time_engine.py`, `backend/app/core/action_engine.py`, `backend/ml_pipeline/pipeline_utils.py`, `backend/ml_pipeline/build_master_dataset.py`, `backend/scripts/fetch_real_data.py`, `backend/tests/test_pipeline.py`, `backend/tests/test_aapda_mitra.py`, `backend/tests/test_earth_engine_routing.py`, and `frontend_react/src/components/analysis/DeepDiveAnalysis.tsx`.

---

## 2. Production Inference Flow Trace

```text
[1] Ingestion
    Live: Open-Meteo Forecast (past 7d + 3d hourly) + Open-Meteo GloFAS Flood API
      -> live_weather_engine.fetch_live_telemetry() (15-min TTL cache across 26 villages)
    Fallback / Sandbox: multi_basin_manager.basin_states / simulation_engine.village_states
         │
         ▼
[2] Sensor Validation & Sanitization
    sensor_health_manager.get_village_sensor_summary() -> water_sensor_usable, data_health_pct
    sanitize_and_log_telemetry() -> Pydantic WeatherTelemetryInput clamping + audit JSON log
         │
         ▼
[3] Feature & Sequence Construction
    Tabular vector: ml_input (13 FULL_FEATURES or 11 FALLBACK_FEATURES)
    Daily sequence: sequence_7d_matrix [7, 8] (Open-Meteo daily + GloFAS)
    Hourly sequence: sequence_hourly_24h [24, 13] (Open-Meteo hourly + village static terrain)
         │
         ▼
[4] Upstream Cascade Routing
    river_cascade_engine.evaluate_cascade_effects(live_data_map) -> village_cascade_alert
         │
         ▼
[5] Model Selection & Dual Inference (ml_engine.predict_risk)
    ├─ Tabular branch: XGBRegressor Full (13-feat) if water_sensor_online else Fallback (11-feat)
    └─ Neural branch:  24h FloodBiLSTM (if can_use_full & sequence_hourly) else 7d VigilFloodLSTM (if sequence_7d)
                       + 30-pass MC Dropout (epistemic std)
         │
         ▼
[6] BMA Fusion & Hydrological Adjustments
    _compute_bayesian_model_weights(rain_1h, forecast_rain_3h, rise_rate)
      -> w_lstm in [0.52, 0.75], w_gbdt = 1 - w_lstm (NO OOD check currently!)
    + Soil Lithology adjustment (soil_lithology_engine)
    + River Cascade surge injection (+0.18 * impact_factor)
         │
         ▼
[7] Calibration & Physics Guardrails
    _calibrate_probability(raw, T=1.18) (fixed ad-hoc temperature, not validation-fitted)
    _evaluate_physics_guardrail():
      - MASS_CONSERVATION_DAMPENING (rain < 4mm/h & soil < 40% & no cascade)
      - KINEMATIC_CLOUDBURST_FLOOR (rain >= 85mm/h & soil >= 75% & slope >= 22deg -> >= 0.82)
    _calculate_uncertainty_bounds() -> 95% CI + conformal slack (+/-0.048)
         │
         ▼
[8] Risk Classification, XAI & Tactical Action
    Thresholds: LOW (<0.30), MODERATE (<0.55), HIGH (<0.75), CRITICAL (>=0.75)
    _calculate_explainability() -> XGBoost native C++ TreeSHAP (pred_contribs=True) -> 5 UI factor groups
    lead_time_engine.calculate_lead_time() -> Gamma-Seddon percentiles
    action_engine.generate_action_plan() -> WorldPop 100m exposure + Copernicus 30m DEM route clearance
         │
         ▼
[9] API / WebSocket / Dashboard
    REST: /api/villages/{id}, /api/all-live-status, /api/basins/{id}/villages/{id}
    WS:   /ws and /ws/telemetry (60s pulse from simulation_engine)
```

---

## 3. Component Status Matrix (Already Implemented vs. Gaps)

| Capability | Status in Repository | Audit Finding |
|---|---|---|
| Chronological per-group splitting & LOBO CV | **Implemented** | `pipeline_utils.chronological_group_split`, `train_models.py`, `train_lstm.py`, `train_bilstm.py` |
| XGBoost + native C++ TreeSHAP | **Implemented** | Working in `ml_engine.py` (`pred_contribs=True`) & `train_models.py` |
| Sensor-outage 11-feature fallback & range checks | **Implemented** | Working in `sensor_health.py` & `ml_engine.py` |
| Physics guardrails, HSG soil lithology, river cascade | **Implemented** | Working in `soil_lithology_engine.py`, `river_cascade_engine.py`, `ml_engine.py` |
| Monte Carlo Dropout & Conformal interval | **Implemented (slow)** | Runs 30 sequential single-item forward passes (`~95 ms` on 24h Bi-LSTM) instead of vectorized batch `[30, T, F]` |
| `log1p` skewed feature transform | **Missing** | Raw linear `StandardScaler` causes `+66σ`–`+76σ` explosions during cloudbursts |
| Live soil-moisture porosity normalization parity | **Defect Found** | `fetch_real_data.py` normalizes `soil_moisture_raw / porosity (~0.45) * 100` (train mean `81.5%`), whereas `live_weather_engine.py` & `multi_basin_manager.py` multiply raw `m³/m³ * 100` (`~35%`), causing a ~2x train/inference shift |
| Timezone alignment in `live_weather_engine.py` | **Defect Found** | `datetime.datetime.now()` (local/container TZ) matched against `Asia/Kolkata` Open-Meteo timestamps |
| Training-distribution OOD detection | **Missing** | No OOD detector (`Mahalanobis` / standardized distance / feature exceedance); neural model blindly receives `60–75%` BMA weight on unseen inputs |
| OOD-aware / context-aware fusion | **Missing** | `_compute_bayesian_model_weights` ignores OOD severity and input quality; `65 mm/h` storm dropped from `0.7435` (XGBoost) to `0.2854` (`LOW`!) when fused with `24h Bi-LSTM` (`0.0894`) |
| Causal TCN benchmark | **Missing** | Only Bi-LSTM (`bidirectional=True`) and 7-day LSTM exist |
| Brier score, ECE, reliability curves, validation calibration | **Missing** | Fixed `T=1.18` temperature scaling is unvalidated; no Brier/ECE metrics computed |
| Event-level flood detection evaluation | **Missing** | Metrics only evaluate independent hour/day rows; no episode grouping, event recall/precision, false alarms/period, or lead-time gain |
| Physically consistent synthetic stress suite | **Defect Found** | `evaluate_model.py` uses a contradictory flat tile (`75 mm/h × 24h`, `rain_24h=320`, `rise_rate=+1.6` with flat `4.4 m` level) |

---

## 4. Baseline Metrics, Skewness & Latency Measurements (Pre-Modification)

### 4.1 Baseline Unit Tests
* Command: `python -m unittest backend/tests/test_pipeline.py backend/tests/test_aapda_mitra.py backend/tests/test_earth_engine_routing.py -v`
* **Result:** **18/18 PASSED** (`24.770s`, `OK`)

### 4.2 Baseline Model Performance & Saved Artifacts
| Model | Artifact Size | Split (`Train / Val / Test`) | RMSE | MAE | $R^2$ | ROC-AUC | PR-AUC | Recall | FAR |
|---|---|---|---|---|---|---|---|---|---|
| **XGBoost Full (13-feat)** | `894 KB` (flood) / `784 KB` (slide) | `802k / 171k / 184k` | `0.0631` | `0.0408` | `0.7430` | `0.9594` | `0.3673` | `0.4346` | `0.0071` |
| **XGBoost Fallback (11-feat)** | `319 KB` (flood) / `318 KB` (slide) | `802k / 171k / 184k` | `0.0774` | `0.0548` | `0.6130` | `0.9686` | `0.3225` | `0.4491` | `0.0114` |
| **7-Day PyTorch LSTM** | `222 KB` | `60.1k / 12.6k / 12.6k` | `0.0929` | `0.0534` | `0.6956` | `0.8992` | `0.4607` | `0.5225` | `0.0350` |
| **24h PyTorch Bi-LSTM** | `611 KB` | `160k / 183.4k / 183.4k` | `0.1021` | `0.0672` | `0.3275` | `0.9423` | `0.2526` | `0.4887` | `0.0180` |

### 4.3 Baseline Latency & OOD Failure Proof (`65 mm/h` Intense Storm Probe, `water_level=3.6 m`, `rise_rate=1.1 m/h`, `soil=88%`)
* **Isolated inference latencies (mean over 35 timed runs after 5 warmup runs on CPU):**
  * `XGBoost` single prediction: **`4.238 ms`**
  * `7-Day LSTM` forward pass `[1, 7, 8]`: **`1.114 ms`**
  * `24h Bi-LSTM` forward pass `[1, 24, 13]`: **`2.643 ms`**
  * End-to-end `ml_engine.predict_risk` (`7d LSTM + XGBoost + TreeSHAP + 30x MC Dropout`): **`44.446 ms`**
  * End-to-end `ml_engine.predict_risk` (`24h Bi-LSTM + XGBoost + TreeSHAP + 30x MC Dropout`): **`94.981 ms`**
* **Live OOD Blind-Spot Failure Observed on `65 mm/h` Probe:**
  * `XGBoost`: **`0.7435`** (`HIGH`)
  * `24h Bi-LSTM` (unbounded raw `StandardScaler` -> `+66σ` input): **`0.0894`** (`8.94%`)
  * Current BMA fused output: **`0.2854`** (`LOW` 🟢) — **unacceptable false-negative downgrade**

### 4.4 Empirical Training Distribution Skewness (Justification for `log1p`)
* **`real_multisource_training_data.csv` ($N = 1,139,424$ hourly rows):**
  * Transform (`log1p`): `rain_1h` (skew `7.80`, p99 `4.7`, max `37.1`), `rain_3h` (skew `7.00`, max `91.4`), `rain_6h` (skew `6.30`, max `148.9`), `rain_24h` (skew `5.04`, max `263.9`), `forecast_rain_3h` (skew `7.00`, max `91.4`), `river_discharge_m3s` (skew `3.56`, max `1060.7`).
  * Keep linear (signed / bounded): `water_level_rise_rate` (`[-1.5, +1.85]`, skew `0.68`), `soil_moisture` (`[10.4, 100.0]`, skew `-1.06`), `water_level_m` (`[0.79, 5.29]`, skew `1.30`), static terrain/counts.
* **`himalayan_timeseries_master.csv` ($N = 82,766$ daily rows):**
  * Transform (`log1p`): `precipitation_mm` (skew `5.44`, max `343.7`), `rain_3d_sum_mm` (skew `4.64`, max `602.1`), `rain_7d_sum_mm` (skew `3.96`, max `1001.3`), `river_discharge_m3s` (skew `6.28`, max `3175.9`).
  * Keep linear: `soil_moisture` (`[0.02, 0.76]`, skew `0.42`), `relative_humidity_pct`, `temperature_c` (signed), `elevation_m`.

---

## 5. Proposed Modifications, Risks & Validation Plan

### Mod 1: Shared `log1p` + `StandardScaler` Preprocessing Module (`backend/ml_pipeline/preprocessing.py`)
* **Existing:** Raw `StandardScaler` duplicated in `train_lstm.py` and `train_bilstm.py`; manual mean/scale division duplicated in `ml_engine.py`.
* **Problem:** Extreme rainfall z-scores reach `+66σ`–`+76σ`; training and inference preprocessing can drift.
* **Proposed Change:** Single reusable `TabularSequencePreprocessor` applying `np.log1p(np.maximum(x, 0.0))` strictly to verified nonnegative skewed features (leaving signed `water_level_rise_rate` and bounded `soil_moisture` untouched), fitted only on `train`, persisted in JSON metadata (`transform_spec`), and shared identically by `train_bilstm.py`, `train_tcn.py`, `train_lstm.py`, and `ml_engine.py`. Old `.json` scalers without `transform_spec` are explicitly detected and handled with backward-compatible identity transform + logged warning.
* **Expected Benefit:** Smooth bounded neural inputs across `0–150+ mm/h` without silent clipping.
* **Regression Risk:** Retraining required so checkpoints match `log1p`-scaled inputs (mitigated by backing up existing `backend/saved_models/` first and storing `transform_spec` in checkpoint/scaler JSON).
* **Validation:** Unit tests on `0`, negative, `NaN`, normal, and extreme values; parity test ensuring train and inference transforms are bit-for-bit identical.

### Mod 2: Fix Live Soil-Moisture Porosity Parity & TZ Alignment (`live_weather_engine.py`, `multi_basin_manager.py`)
* **Existing:** `live_weather_engine.py` multiplies volumetric `m³/m³ * 100` (`~35%`) instead of normalizing by soil porosity (`~0.45`, matching `fetch_real_data.py`'s `~78–81%` scale), and uses naive `datetime.datetime.now()`.
* **Problem:** Live telemetry understates soil saturation by ~2x relative to trained models, and non-IST servers misalign `closest_idx` by 5.5h.
* **Proposed Change:** Normalize volumetric moisture by village HSG porosity (`soil_lithology_engine`) consistently in `live_weather_engine.py` and `multi_basin_manager.py` (when raw `soil_moisture_m3` is converted), and align `now_dt` to `ZoneInfo("Asia/Kolkata")`.
* **Expected Benefit:** Consistent feature scale between historical training and live API inference.
* **Regression Risk:** Increases baseline `soil_moisture` on live API villages from `~30–40%` to physically accurate `~65–85%`; check `test_pipeline.py` & `test_earth_engine_routing.py` to confirm no breakage.
* **Validation:** Unit tests verifying porosity conversion and timezone index matching.

### Mod 3: Training-Distribution-Aware OOD Detector (`backend/ml_pipeline/ood_detector.py`)
* **Existing:** No OOD detection.
* **Problem:** Unseen extremes (`>37.1 mm/h` reanalysis cap) are silently treated as in-distribution by neural models.
* **Proposed Change:** Implement `DistributionOODDetector` fitted strictly on training split (using `log1p`-transformed feature space): combines regularized multivariate **Mahalanobis distance** (covariance + Ledoit-Wolf / shrinkage ridge) with **per-feature robust standardized z-scores** (reporting individual affected features + multivariate OOD score, with thresholds calibrated from validation percentiles `p99` / `p99.5` — distinguishing extreme physical events from invalid/corrupted inputs). Supports both `[F]` observations and `[T, F]` sequences (evaluating peak/final/mean sequence drift). Persists detector parameters in `backend/saved_models/*_ood.json`.
* **Expected Benefit:** Explicit structured `ood_assessment` (`is_ood`, `ood_score`, `severity`, `affected_features`, `reason`, `is_extreme_weather_ood`).
* **Regression Risk:** Overly tight threshold flagging normal monsoon days as OOD; mitigated by tuning thresholds on held-out validation `p99`/`p99.5` and validating false-OOD rate.
* **Validation:** Unit tests on normal, extreme, multivariate anomaly, missing/NaN, and sequence inputs.

### Mod 4: Context-Aware OOD-Resilient Model Fusion & Batched MC Dropout (`ml_engine.py`)
* **Existing:** `_compute_bayesian_model_weights()` assigns `w_lstm` up to `0.75` purely from volatility; `_predict_mc_dropout()` loops 30 times sequentially (`~95 ms` total).
* **Problem:** OOD neural under-prediction drags risk down (`0.2854` vs `0.7435`), and 30 sequential loops exceed 50ms.
* **Proposed Change:**
  1. Context-aware fusion policy incorporating neural `ood_assessment`, `data_quality` (sensor health), and `model_disagreement`: when neural branch is OOD (`severity == "high"` or `"moderate"`), dynamically attenuate `w_neural` using a documented reliability decay factor (`reliability = exp(-alpha * excess_ood)`), shift posterior weight toward `XGBoost` (and physics evidence), widen epistemic uncertainty bounds, and expose `degraded_confidence` / `ood_assessment` / `observed_hazard_indicators` separately from predicted flood probability in `predict_risk()`.
  2. Vectorize `_predict_mc_dropout` into a single `[n_samples, T, F]` batch forward pass so latency drops cleanly below `50 ms`!
* **Expected Benefit:** Prevents neural OOD false negatives without inventing arbitrary fixed `0.85 * XGBoost` rules, while preserving all existing API keys (`model_type`, `bayesian_model_averaging`, `physics_guardrail`, `explainability`).
* **Regression Risk:** Altered BMA weights when OOD fires; mitigated by keeping weights untouched on in-distribution inputs and testing all existing contracts.
* **Validation:** Unit tests for normal, neural OOD, XGBoost unavailable, sensor fallback, disagreement, and latency checks.

### Mod 5: Brier Score, ECE, Reliability Diagrams & Validation Calibration (`backend/ml_pipeline/calibration.py`)
* **Existing:** Hardcoded `_calibrate_probability(..., T=1.18)`; no Brier/ECE evaluation.
* **Problem:** Unverified probability calibration.
* **Proposed Change:** Add `calibration.py` computing Brier score, Expected Calibration Error (ECE), reliability bin tables, and fitting Platt scaling & Isotonic regression **strictly on validation data** (comparing uncalibrated vs. Platt vs. Isotonic without degrading rare-event recall).
* **Expected Benefit:** Quantified probability reliability and evidence-based selection of calibration mode.
* **Regression Risk:** Isotonic regression can overfit sparse positives (`0.36%`), hurting recall; mitigated by comparing against Platt scaling and uncalibrated probabilities on validation before applying.
* **Validation:** Synthetic + held-out validation checks reporting sample size, positive count, raw vs. calibrated Brier/ECE/PR-AUC/Recall.

### Mod 6: Event-Level Flood Detection Evaluation (`backend/ml_pipeline/event_evaluation.py`)
* **Existing:** Only row-wise hourly/daily metrics.
* **Problem:** Consecutive hours of one flood inflate metrics and hide missed storm episodes or lead-time gain.
* **Proposed Change:** Episode grouping with configurable separation gap (e.g., `6h` for hourly, `2d` for daily), short-gap bridging, matching predicted vs. observed episodes, reporting event-level recall, event-level precision, missed events, duplicate detections, false alarms per 1,000 monitoring hours / per basin-year, and onset detection lead time. Outputs JSON + `docs/EVENT_LEVEL_EVALUATION.md`.
* **Expected Benefit:** True operational alarm evaluation aligned with disaster response.
* **Regression Risk:** None to serving path (evaluation module).
* **Validation:** Deterministic unit tests for episode grouping, gap bridging, duplicate detections, missed episodes, and lead time.

### Mod 7: Physically Consistent Stress-Test Suite (`backend/ml_pipeline/stress_tests.py` + `evaluate_model.py`)
* **Existing:** `evaluate_model.py` has a contradictory flat `75 mm/h × 24h` probe.
* **Problem:** Contradictory accumulations/stage rates distort neural behavior and mislead diagnostics.
* **Proposed Change:** Replace/extend `evaluate_model.py` with 9 physically consistent hourly synthetic scenarios (normal, sustained monsoon, gradual intensification, sudden convective ramp, high antecedent wetness, rising river level, missing rainfall, missing river gauge, sensor anomaly) where `rain_3h/6h/24h` equal rolling sums of `rain_1h` and `water_level_m[t] == water_level_m[t-1] + rise_rate[t]` — clearly labeled as synthetic stress tests with explicit hourly-resolution caveats.
* **Expected Benefit:** Trustworthy diagnostic verification separate from real-world test metrics.
* **Regression Risk:** None to serving path.
* **Validation:** Assertions checking mass/accumulation consistency in every stress sequence.

### Mod 8: Causal TCN Experimental Benchmark (`backend/ml_pipeline/train_tcn.py`)
* **Existing:** `FloodBiLSTM` (`[24, 13]` -> `[2]`) and `VigilFloodLSTM` (`[7, 8]` -> `[2]`).
* **Problem:** Bi-LSTM backward pass has weak utility at final timestep `t` and lacks a causal convolutional baseline.
* **Proposed Change:** Implement `CausalTCN` (strict left-padded causal dilated 1D convolutions, residual blocks, LayerNorm/WeightNorm, Dropout, configurable channels/kernel size) using the **exact same** chronological splits, `log1p` preprocessor, weighted loss, early stopping, and seed as `train_bilstm.py`. Benchmark head-to-head against retrained `log1p` Bi-LSTM across PR-AUC, ROC-AUC, Recall, Precision, F1, FAR, Brier, ECE, Event-Level Recall, CPU latency, and checkpoint size. Keep Bi-LSTM as production default unless TCN proves reproducibly superior.
* **Expected Benefit:** Evidence-based temporal model selection with strict causality.
* **Regression Risk:** Training extra checkpoint (`tcn_temporal_model.pt`) without overwriting Bi-LSTM (`bilstm_temporal_model.pt`).
* **Validation:** Causality invariance test (changing future inputs outside causal receptive window cannot affect earlier timesteps), shape tests, checkpoint load test, benchmark report `docs/MODEL_BENCHMARK_REPORT.md`.

---

## 6. Incremental Execution Roadmap (Steps 3–13)

1. **Backup** existing `backend/saved_models/` artifacts before any retraining.
2. **Step 3:** Implement shared preprocessing (`log1p` + `StandardScaler`) & fix live soil-moisture/TZ mismatch + unit tests.
3. **Step 4:** Implement training-distribution OOD detector (`Mahalanobis` + robust per-feature z-scores) + unit tests.
4. **Step 5:** Integrate OOD-aware fusion + batched MC Dropout in `ml_engine.py` + unit tests.
5. **Step 6–7:** Implement calibration (`Brier`/`ECE`/`Platt`/`Isotonic`) & event-level evaluation (`event_evaluation.py`) + unit tests.
6. **Step 8:** Implement physically consistent stress test suite (`evaluate_model.py`).
7. **Step 9–10:** Retrain `log1p` Bi-LSTM + train Causal TCN on identical splits, benchmark both fairly (no premature replacement).
8. **Step 11–13:** Run full regression + new unit tests, measure end-to-end vs. isolated latencies, generate final reports (`docs/ML_IMPROVEMENTS.md`, `docs/MODEL_BENCHMARK_REPORT.md`, `docs/OOD_DETECTION_REPORT.md`, `docs/EVENT_LEVEL_EVALUATION.md`).
