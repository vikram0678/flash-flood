# VigilFlood Event-Level Flood Detection Evaluation

**Date:** 2026-12-12  
**Module:** `backend/ml_pipeline/event_evaluation.py`

---

## 1. Episode Grouping & Matching Configuration
To prevent treating correlated consecutive flood hours as independent events:
- **Hourly Models (`XGBoost`, `24h Bi-LSTM`, `24h CausalTCN`):**
  - `max_gap_steps = 2` hours (merges transient 1–2h sub-threshold dips inside one storm)
  - `min_separation_steps = 6` hours (separates distinct flood episodes)
  - `lead_lookback_steps = 6` hours (attributes early warning up to 6h before episode onset)
  - `steps_per_year = 8760`
- **Daily Model (`7-Day LSTM`):**
  - `max_gap_steps = 1` day, `min_separation_steps = 3` days, `lead_lookback_steps = 2` days, `steps_per_year = 365`

---

## 2. Held-Out Test Event-Level Comparison

| Model | Threshold | Monitoring Steps | Actual Events | Detected | Missed | Pred. Episodes | Duplicate Detections | False Alarm Episodes | Event Recall | Event Precision | FA / 1000 Steps | FA / Basin-Year | Mean Lead Time |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **XGBoost (Full)** | 0.49 | 184,072 | 259 | **234** | **25** | 526 | 22 | 272 | **0.9035** | **0.4829** | 1.4777 | 12.94 | 0.53 h (`p90=2.0h`, `64` early) |
| **XGBoost (Fallback)** | 0.42 | 184,072 | 259 | 222 | 37 | 672 | 25 | 431 | 0.8571 | 0.3586 | 2.3415 | 20.51 | 2.00 h (`p90=4.0h`, `72` early) |
| **24h Bi-LSTM** | 0.50 | 183,400 | 259 | 147 | 112 | 407 | 15 | **250** | 0.5676 | 0.3857 | **1.3631** | **11.94** | 1.23 h (`p90=4.0h`, `76` early) |
| **24h CausalTCN** | 0.50 | 183,400 | 259 | 163 | 96 | 460 | **9** | 289 | 0.6293 | 0.3717 | 1.5758 | 13.80 | 0.69 h (`p90=3.0h`, `71` early) |
| **7-Day LSTM** | 0.46 | 12,620 | 155 | 47 | 108 | 96 | 13 | 46 | 0.3032 | 0.5208 | 3.6450 | 1.33 | 6.34 d (`p90=31.0d`, `22` early) |

---

## 3. Key Takeaways & Operational Interpretation
1. **Row vs. Episode Recall Gap:** Row-level hourly recall (`0.37–0.43`) understates episode detection; at the episode level, `XGBoost (Full)` catches **90.35% (`234/259`)**, `CausalTCN` catches **62.93% (`163/259`)**, and `Bi-LSTM` catches **56.76% (`147/259`)** of actual flood episodes.
2. **CausalTCN vs. Bi-LSTM:** `CausalTCN` detects `+16` more episodes (`163` vs `147`) with fewer duplicate detections (`9` vs `15`), at a modest increase in false-alarm episodes (`289` vs `250`, `+2.0 FA/basin-year`).
3. **Fallback Resilience:** Even without live water-level sensors, `XGBoost (Fallback)` maintains **85.71% (`222/259`)** event recall, though false-alarm rate rises to `20.51/basin-year`.
4. **Remaining Gaps:** Mean lead time on hourly reanalysis is short (`0.53–2.00 h`) because ERA5-Land hourly precipitation smooths sub-hourly convective onset and local gauge lag; real-time IMD/CWC/Doppler radar ingestion is still required before autonomous public alerting.
