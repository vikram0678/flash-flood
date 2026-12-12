"""
VIGIL-FLOOD: Physically Consistent Synthetic Stress-Test Suite (Step 8)
Generates 9 deterministic 24-hour scenarios with verified mass/accumulation conservation
and hydrograph stage/rate consistency.

LIMITATIONS:
  - Scenarios operate at 1-hour temporal resolution and CANNOT resolve sub-hourly (<15 min)
    convective cloudburst dynamics.
  - These are controlled synthetic stress tests ONLY and never enter real test sets.
"""

from typing import Dict, Any, List, Optional
import numpy as np

from backend.app.core.ml_engine import FULL_FEATURES


def _build_consistent_sequence(
    rain_1h_series: List[float],
    soil_moisture_series: List[float],
    base_water_level_m: float,
    rise_rate_series: List[float],
    forecast_rain_3h_series: Optional[List[float]] = None,
    slope_deg: float = 32.0,
    elevation_m: float = 920.0,
    dist_stream_m: float = 45.0,
    hist_flood: int = 4,
    hist_slide: int = 5,
    prior_rain_padding: float = 0.0,
) -> np.ndarray:
    """
    Constructs a [T, 13] sequence where:
      - rain_3h, rain_6h, rain_24h equal exact rolling sums of rain_1h (with prior_rain_padding before t=0)
      - water_level_m[t] == water_level_m[t-1] + rise_rate[t] (when finite)
    """
    t_len = len(rain_1h_series)
    seq = np.zeros((t_len, len(FULL_FEATURES)), dtype=np.float32)
    padded_rain = [float(prior_rain_padding)] * 24 + [float(x) for x in rain_1h_series]

    cur_lvl = float(base_water_level_m)
    for t in range(t_len):
        p_idx = 24 + t
        r1 = float(rain_1h_series[t])
        if np.isfinite(r1):
            # Rolling accumulations ignoring NaNs only if finite, or propagating NaN at missing step
            r3 = float(sum(padded_rain[p_idx - 2 : p_idx + 1])) if all(np.isfinite(padded_rain[p_idx - 2 : p_idx + 1])) else np.nan
            r6 = float(sum(padded_rain[p_idx - 5 : p_idx + 1])) if all(np.isfinite(padded_rain[p_idx - 5 : p_idx + 1])) else np.nan
            r24 = float(sum(padded_rain[p_idx - 23 : p_idx + 1])) if all(np.isfinite(padded_rain[p_idx - 23 : p_idx + 1])) else np.nan
        else:
            r3, r6, r24 = np.nan, np.nan, np.nan

        if forecast_rain_3h_series is not None:
            f3 = float(forecast_rain_3h_series[t])
        else:
            # Physically aligned forward expectation
            f3 = float(sum(padded_rain[p_idx + 1 : min(len(padded_rain), p_idx + 4)])) if p_idx + 1 < len(padded_rain) else (r1 * 2.0 if np.isfinite(r1) else 0.0)

        rr = float(rise_rate_series[t])
        if np.isfinite(rr):
            cur_lvl = cur_lvl + rr
            lvl_val = cur_lvl
        else:
            lvl_val = np.nan

        seq[t] = [
            r1,
            r3,
            r6,
            r24,
            f3,
            float(soil_moisture_series[t]),
            lvl_val,
            rr,
            slope_deg,
            elevation_m,
            dist_stream_m,
            float(hist_flood),
            float(hist_slide),
        ]
    return seq


def verify_sequence_physical_consistency(seq: np.ndarray, tol: float = 1e-3) -> Dict[str, bool]:
    """Asserts mathematical consistency of rolling rainfall sums and stage-rate updates."""
    rain_ok = True
    stage_ok = True

    r1 = seq[:, 0]
    r3 = seq[:, 1]
    r6 = seq[:, 2]
    lvl = seq[:, 6]
    rate = seq[:, 7]

    for t in range(2, len(seq)):
        if np.all(np.isfinite(r1[t - 2 : t + 1])) and np.isfinite(r3[t]):
            if abs(float(np.sum(r1[t - 2 : t + 1])) - float(r3[t])) > tol:
                rain_ok = False
    for t in range(5, len(seq)):
        if np.all(np.isfinite(r1[t - 5 : t + 1])) and np.isfinite(r6[t]):
            if abs(float(np.sum(r1[t - 5 : t + 1])) - float(r6[t])) > tol:
                rain_ok = False
    for t in range(1, len(seq)):
        if np.isfinite(lvl[t]) and np.isfinite(lvl[t - 1]) and np.isfinite(rate[t]):
            if abs((float(lvl[t]) - float(lvl[t - 1])) - float(rate[t])) > tol:
                stage_ok = False

    return {"rainfall_consistency": rain_ok, "stage_rate_consistency": stage_ok}


def build_physically_consistent_hourly_scenarios() -> List[Dict[str, Any]]:
    """Returns 9 physically consistent 24-hour stress-test scenarios (synthetic only)."""
    t = 24
    scenarios: List[Dict[str, Any]] = []

    # 1. Normal dry / light rainfall
    r1_1 = [0.0] * 18 + [0.2, 0.4, 0.3, 0.1, 0.0, 0.0]
    sm_1 = [34.0] * 24
    rr_1 = [0.0] * 24
    s1 = _build_consistent_sequence(r1_1, sm_1, 1.05, rr_1, forecast_rain_3h_series=[0.5] * 24)
    scenarios.append({
        "id": "STRESS-01",
        "name": "Normal Weather",
        "category": "SYNTHETIC_STRESS_TEST_ONLY",
        "water_sensor_online": True,
        "expected_behavior": "LOW risk (<30%), no OOD, no false alarm",
        "sequence": s1,
    })

    # 2. Sustained monsoon (steady 7-11 mm/h across 24h)
    r1_2 = [7.5 + 3.0 * np.sin(i / 4.0) for i in range(t)]
    sm_2 = [min(94.0, 68.0 + i * 1.1) for i in range(t)]
    rr_2 = [0.04] * 12 + [0.06] * 12
    s2 = _build_consistent_sequence(r1_2, sm_2, 1.3, rr_2, forecast_rain_3h_series=[25.0] * 24)
    scenarios.append({
        "id": "STRESS-02",
        "name": "Sustained Monsoon",
        "category": "SYNTHETIC_STRESS_TEST_ONLY",
        "water_sensor_online": True,
        "expected_behavior": "MODERATE/HIGH rising wetness awareness",
        "sequence": s2,
    })

    # 3. Gradually intensifying rainfall (0 -> 42 mm/h)
    r1_3 = [round(0.2 * (1.25 ** i), 2) for i in range(t)]
    r1_3 = [min(42.0, x) for x in r1_3]
    sm_3 = [min(95.0, 55.0 + i * 1.6) for i in range(t)]
    rr_3 = [0.01 if i < 12 else (0.08 if i < 18 else 0.22) for i in range(t)]
    s3 = _build_consistent_sequence(r1_3, sm_3, 1.2, rr_3, forecast_rain_3h_series=[75.0] * 24)
    scenarios.append({
        "id": "STRESS-03",
        "name": "Gradually Intensifying Rainfall",
        "category": "SYNTHETIC_STRESS_TEST_ONLY",
        "water_sensor_online": True,
        "expected_behavior": "HIGH/CRITICAL escalation without OOD downgrade",
        "sequence": s3,
    })

    # 4. Sudden convective rainfall (dry 18h -> rapid burst to 70 mm/h)
    r1_4 = [0.0] * 18 + [2.0, 8.0, 22.0, 45.0, 62.0, 70.0]
    sm_4 = [48.0] * 18 + [55.0, 64.0, 74.0, 82.0, 88.0, 93.0]
    rr_4 = [0.0] * 18 + [0.05, 0.18, 0.38, 0.65, 0.85, 0.95]
    s4 = _build_consistent_sequence(r1_4, sm_4, 1.15, rr_4, forecast_rain_3h_series=[10.0] * 18 + [95.0] * 6)
    scenarios.append({
        "id": "STRESS-04",
        "name": "Sudden Convective Rainfall (65-70 mm/h Crest)",
        "category": "SYNTHETIC_STRESS_TEST_ONLY",
        "water_sensor_online": True,
        "expected_behavior": "OOD detected on neural branch -> context fusion trusts XGBoost -> CRITICAL",
        "sequence": s4,
    })

    # 5. High antecedent rainfall (160mm prior 24h padding + secondary 28 mm/h pulse)
    r1_5 = [2.0] * 16 + [6.0, 12.0, 18.0, 24.0, 28.0, 26.0, 22.0, 18.0]
    sm_5 = [88.0] * 16 + [90.0, 92.0, 93.0, 95.0, 96.0, 96.0, 96.0, 96.0]
    rr_5 = [0.02] * 16 + [0.10, 0.16, 0.22, 0.28, 0.25, 0.18, 0.12, 0.08]
    s5 = _build_consistent_sequence(r1_5, sm_5, 1.6, rr_5, prior_rain_padding=6.5, forecast_rain_3h_series=[45.0] * 24)
    scenarios.append({
        "id": "STRESS-05",
        "name": "High Antecedent Saturation",
        "category": "SYNTHETIC_STRESS_TEST_ONLY",
        "water_sensor_online": True,
        "expected_behavior": "High flood + landslide awareness from saturated soil",
        "sequence": s5,
    })

    # 6. Rising river levels (upstream wave / dam release, light local rain)
    r1_6 = [2.0] * 24
    sm_6 = [62.0] * 24
    rr_6 = [0.01] * 16 + [0.15, 0.28, 0.42, 0.55, 0.62, 0.50, 0.35, 0.25]
    s6 = _build_consistent_sequence(r1_6, sm_6, 1.3, rr_6, forecast_rain_3h_series=[6.0] * 24)
    scenarios.append({
        "id": "STRESS-06",
        "name": "Rapidly Rising River Levels (Upstream Surge)",
        "category": "SYNTHETIC_STRESS_TEST_ONLY",
        "water_sensor_online": True,
        "expected_behavior": "Elevated hydrodynamic risk despite low local rain",
        "sequence": s6,
    })

    # 7. Missing rainfall observations (NaN at recent steps)
    r1_7 = [12.0] * 20 + [np.nan, np.nan, np.nan, np.nan]
    sm_7 = [78.0] * 24
    rr_7 = [0.08] * 24
    s7 = _build_consistent_sequence(r1_7, sm_7, 1.5, rr_7, forecast_rain_3h_series=[15.0] * 24)
    scenarios.append({
        "id": "STRESS-07",
        "name": "Missing Rainfall Observations (NaN Safe)",
        "category": "SYNTHETIC_STRESS_TEST_ONLY",
        "water_sensor_online": True,
        "expected_behavior": "OOD flags invalid_missing_input without crashing",
        "sequence": s7,
    })

    # 8. Missing river observations (sensor outage fallback)
    r1_8 = [10.0] * 18 + [28.0, 42.0, 58.0, 75.0, 88.0, 95.0]
    sm_8 = [76.0] * 18 + [82.0, 86.0, 90.0, 92.0, 94.0, 95.0]
    rr_8 = [0.05] * 20 + [np.nan, np.nan, np.nan, np.nan]
    s8 = _build_consistent_sequence(r1_8, sm_8, 1.8, rr_8, forecast_rain_3h_series=[70.0] * 24)
    s8[20:, 6] = np.nan  # water_level_m missing
    scenarios.append({
        "id": "STRESS-08",
        "name": "Missing River Gauge Observations (Fallback Mode)",
        "category": "SYNTHETIC_STRESS_TEST_ONLY",
        "water_sensor_online": False,
        "expected_behavior": "FALLBACK_ML_MODEL activates cleanly & preserves CRITICAL alert",
        "sequence": s8,
    })

    # 9. Sensor anomaly (impossible negative rain & 500% soil spike)
    r1_9 = [5.0] * 23 + [-50.0]
    sm_9 = [55.0] * 23 + [500.0]
    rr_9 = [0.02] * 24
    s9 = _build_consistent_sequence(r1_9, sm_9, 1.2, rr_9, forecast_rain_3h_series=[5.0] * 24)
    scenarios.append({
        "id": "STRESS-09",
        "name": "Corrupted Sensor Spike Anomaly",
        "category": "SYNTHETIC_STRESS_TEST_ONLY",
        "water_sensor_online": True,
        "expected_behavior": "OOD flags invalid input safely; probabilities remain bounded [0, 1]",
        "sequence": s9,
    })

    return scenarios
