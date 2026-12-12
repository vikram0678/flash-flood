"""
VIGIL-FLOOD: Comprehensive ML Engineering Test Suite (Step 11)
Covers:
  A. Shared log1p + StandardScaler preprocessing & porosity parity
  B. Training-distribution OOD detection (normal, extreme, multivariate, invalid, sequences)
  C. Context-aware OOD-resilient fusion, disagreement, sensor fallback, bounds
  D. CausalTCN shapes, strict causality invariance, and checkpoint persistence
  E. Calibration (Brier, ECE, Platt/Isotonic) and event-level episode matching
  F. Regression checks on core API schemas and WebSocket payload structure
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
import torch

from backend.app.core.ml_engine import ml_engine, MLEngine, FULL_FEATURES
from backend.app.core.simulation import simulation_engine
from backend.app.core.soil_lithology_engine import soil_lithology_engine
from backend.ml_pipeline.preprocessing import TabularSequencePreprocessor, HOURLY_LOG1P_FEATURES
from backend.ml_pipeline.ood_detector import DistributionOODDetector
from backend.ml_pipeline.tcn_model import CausalTCN
from backend.ml_pipeline.calibration import (
    compute_brier_score,
    compute_ece_and_reliability_bins,
    evaluate_calibration_suite,
)
from backend.ml_pipeline.event_evaluation import extract_episodes, evaluate_event_level_detection
from backend.ml_pipeline.stress_tests import (
    build_physically_consistent_hourly_scenarios,
    verify_sequence_physical_consistency,
)


class TestPreprocessing(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        n = 500
        self.train_df = pd.DataFrame({
            "rain_1h": rng.exponential(1.2, n),
            "rain_3h": rng.exponential(3.0, n),
            "rain_6h": rng.exponential(5.0, n),
            "rain_24h": rng.exponential(12.0, n),
            "forecast_rain_3h": rng.exponential(2.8, n),
            "soil_moisture": rng.uniform(35.0, 95.0, n),
            "water_level_m": rng.uniform(0.9, 2.2, n),
            "water_level_rise_rate": rng.normal(0.0, 0.08, n),
            "slope_deg": rng.uniform(15.0, 40.0, n),
            "elevation_m": rng.uniform(800.0, 2100.0, n),
            "distance_to_stream_m": rng.uniform(25.0, 200.0, n),
            "historical_flood_count": rng.integers(1, 7, n),
            "historical_landslide_count": rng.integers(1, 9, n),
        })

    def test_selective_log1p_and_signed_features(self):
        prep = TabularSequencePreprocessor(FULL_FEATURES, HOURLY_LOG1P_FEATURES, seq_len=24).fit(self.train_df)
        raw_neg = np.zeros((1, len(FULL_FEATURES)), dtype=np.float64)
        raw_neg[0, FULL_FEATURES.index("rain_1h")] = -15.0
        raw_neg[0, FULL_FEATURES.index("water_level_rise_rate")] = -1.25

        t_raw = prep.transform_raw_features(raw_neg)
        # Negative rainfall clamped at 0 -> log1p(0) == 0; signed rise rate kept negative
        self.assertAlmostEqual(float(t_raw[0, FULL_FEATURES.index("rain_1h")]), 0.0, places=6)
        self.assertAlmostEqual(float(t_raw[0, FULL_FEATURES.index("water_level_rise_rate")]), -1.25, places=6)

    def test_nan_and_extreme_preservation(self):
        prep = TabularSequencePreprocessor(FULL_FEATURES, HOURLY_LOG1P_FEATURES, seq_len=24).fit(self.train_df)
        arr = self.train_df.iloc[:3].to_numpy(dtype=np.float64)
        arr[0, 0] = np.nan
        arr[1, 0] = 100.0
        arr[2, 0] = 300.0
        z = prep.transform(arr)
        self.assertTrue(np.all(np.isfinite(z)))
        # NaN row imputed cleanly to neutral 0.0; extreme 300mm/h > 100mm/h (not silently clipped)
        self.assertAlmostEqual(float(z[0, 0]), 0.0, places=4)
        self.assertGreater(float(z[2, 0]), float(z[1, 0]))

    def test_train_inference_serialization_parity(self):
        prep = TabularSequencePreprocessor(FULL_FEATURES, HOURLY_LOG1P_FEATURES, seq_len=24).fit(self.train_df)
        z_orig = prep.transform(self.train_df.iloc[:15])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "scaler.json"
            prep.save_json(p)
            loaded = TabularSequencePreprocessor.from_json(p)
            self.assertFalse(loaded.legacy_mode)
            z_loaded = loaded.transform(self.train_df.iloc[:15])
            np.testing.assert_allclose(z_orig, z_loaded, atol=1e-5)

    def test_legacy_scaler_backward_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "legacy.json"
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"features": FULL_FEATURES, "mean": [0.0]*13, "scale": [1.0]*13, "seq_len": 24}, f)
            loaded = TabularSequencePreprocessor.from_json(p)
            self.assertTrue(loaded.legacy_mode)
            self.assertEqual(loaded.log1p_features, [])

    def test_soil_porosity_normalization_parity(self):
        sat = soil_lithology_engine.volumetric_to_saturation_pct("VIL-01", 0.36)
        self.assertGreater(sat, 75.0)
        self.assertLessEqual(sat, 100.0)


class TestOODDetector(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(11)
        n = 1500
        # Correlated realistic training block: rain_3h ~= 2.5 * rain_1h, rain_24h ~= 6 * rain_1h
        r1 = rng.exponential(1.2, n)
        r3 = r1 * 2.5 + rng.uniform(0.0, 0.5, n)
        r6 = r3 * 1.8 + rng.uniform(0.0, 1.0, n)
        r24 = r6 * 2.0 + rng.uniform(0.0, 2.0, n)
        f3 = r1 * 2.0 + rng.uniform(0.0, 0.8, n)
        self.train_df = pd.DataFrame({
            "rain_1h": r1, "rain_3h": r3, "rain_6h": r6, "rain_24h": r24, "forecast_rain_3h": f3,
            "soil_moisture": rng.uniform(45.0, 90.0, n),
            "water_level_m": 1.1 + 0.04 * r3 + rng.normal(0, 0.05, n),
            "water_level_rise_rate": 0.02 * r1 + rng.normal(0, 0.03, n),
            "slope_deg": rng.uniform(18.0, 38.0, n),
            "elevation_m": rng.uniform(850.0, 1800.0, n),
            "distance_to_stream_m": rng.uniform(30.0, 160.0, n),
            "historical_flood_count": rng.integers(1, 6, n),
            "historical_landslide_count": rng.integers(1, 8, n),
        })
        self.prep = TabularSequencePreprocessor(FULL_FEATURES, HOURLY_LOG1P_FEATURES, seq_len=24).fit(self.train_df[:1000])
        tr_z = self.prep.transform(self.train_df[:1000])
        va_z = self.prep.transform(self.train_df[1000:])
        self.ood = DistributionOODDetector(FULL_FEATURES).fit(tr_z, self.train_df[:1000].to_numpy())
        self.ood.calibrate_thresholds(va_z)

    def test_normal_observation_in_distribution(self):
        row = self.train_df.iloc[1005].to_numpy()
        res = self.ood.assess_observation(self.prep.transform(row), raw_vec=row)
        self.assertFalse(res["is_ood"])
        self.assertEqual(res["severity"], "none")
        self.assertLess(res["ood_score"], 1.0)

    def test_extreme_cloudburst_ood(self):
        row = self.train_df.iloc[1005].to_numpy().copy()
        row[0] = 95.0  # Extreme 95mm/h rain
        row[1] = 190.0
        row[2] = 280.0
        res = self.ood.assess_observation(self.prep.transform(row), raw_vec=row)
        self.assertTrue(res["is_ood"])
        self.assertTrue(res["is_extreme_weather_ood"])
        self.assertIn("rain_1h", res["affected_features"])

    def test_multivariate_correlation_anomaly(self):
        row = self.train_df.iloc[1005].to_numpy().copy()
        # Physically impossible combination: 20 mm/h current rain while 3h, 6h, 24h accumulations are 0
        row[0] = 20.0
        row[1] = 0.0
        row[2] = 0.0
        row[3] = 0.0
        res = self.ood.assess_observation(self.prep.transform(row), raw_vec=row)
        self.assertTrue(res["is_ood"])
        self.assertIn("multivariate", res["ood_type"])

    def test_invalid_and_missing_input(self):
        row = self.train_df.iloc[1005].to_numpy().copy()
        row[0] = -25.0
        row[5] = np.nan
        res = self.ood.assess_observation(self.prep.transform(row), raw_vec=row)
        self.assertTrue(res["is_ood"])
        self.assertEqual(res["severity"], "high")
        self.assertEqual(res["ood_type"], "invalid_missing_input")
        self.assertFalse(res["is_extreme_weather_ood"])

    def test_sequence_ood_assessment(self):
        seq = self.train_df.iloc[1000:1024].to_numpy().copy()
        seq[-1, 0] = 88.0
        seq_z = self.prep.transform(seq)
        res = self.ood.assess_sequence(seq_z, seq_raw=seq)
        self.assertTrue(res["is_ood"])
        self.assertGreaterEqual(res["ood_steps_count"], 1)


class TestContextAwareFusion(unittest.TestCase):
    def test_ood_attenuation_weights(self):
        w_normal = ml_engine._compute_bayesian_model_weights(
            rain_1h=15.0, forecast_rain_3h=40.0, water_level_rise_rate=0.25,
            ood_assessment={"is_ood": False, "ood_score": 0.4, "ood_type": "in_distribution"},
        )
        w_ood = ml_engine._compute_bayesian_model_weights(
            rain_1h=70.0, forecast_rain_3h=90.0, water_level_rise_rate=0.90,
            ood_assessment={"is_ood": True, "ood_score": 2.6, "ood_type": "multivariate_and_feature_extreme"},
        )
        w_inv = ml_engine._compute_bayesian_model_weights(
            rain_1h=70.0, forecast_rain_3h=90.0, water_level_rise_rate=0.90,
            ood_assessment={"is_ood": True, "ood_score": 2.6, "ood_type": "invalid_missing_input"},
        )
        self.assertEqual(w_normal["neural_reliability"], 1.0)
        self.assertFalse(w_normal["ood_attenuation_applied"])
        self.assertTrue(w_ood["ood_attenuation_applied"])
        self.assertTrue(w_ood["degraded_confidence"])
        self.assertLess(w_ood["lstm_weight"], w_normal["lstm_weight"])
        self.assertGreater(w_ood["gbdt_weight"], w_normal["gbdt_weight"])
        self.assertEqual(w_inv["lstm_weight"], 0.0)
        self.assertAlmostEqual(w_ood["lstm_weight"] + w_ood["gbdt_weight"], 1.0, places=3)

    def test_disagreement_widens_uncertainty(self):
        u_agree = ml_engine._calculate_uncertainty_bounds(0.60, None, 0.90, {"is_ood": False}, model_disagreement=0.02)
        u_disagree = ml_engine._calculate_uncertainty_bounds(0.60, None, 0.90, {"is_ood": True, "ood_score": 2.0}, model_disagreement=0.55)
        self.assertGreater(u_disagree["epistemic_uncertainty"], u_agree["epistemic_uncertainty"])

    def test_fallback_when_xgboost_unavailable_and_sensor_offline(self):
        sample = {"rain_1h": 95.0, "rain_3h": 170.0, "rain_6h": 240.0, "soil_moisture": 92.0, "slope_deg": 34.0, "elevation_m": 920.0}
        res_off = ml_engine.predict_risk(sample, water_sensor_online=False, village_id="VIL-01")
        self.assertEqual(res_off["model_type"], "FALLBACK_ML_MODEL")
        self.assertGreaterEqual(res_off["flash_flood_risk"], 0.80)
        self.assertLessEqual(res_off["flash_flood_risk"], 1.0)

        with patch.object(ml_engine, "fallback_flood_model", None), patch.object(ml_engine, "fallback_landslide_model", None):
            res_no_xgb = ml_engine.predict_risk(sample, water_sensor_online=False, village_id="VIL-01")
            self.assertGreaterEqual(res_no_xgb["combined_risk"], 0.0)
            self.assertLessEqual(res_no_xgb["combined_risk"], 1.0)


class TestCausalTCN(unittest.TestCase):
    def test_tcn_shapes_and_strict_causality(self):
        model = CausalTCN(input_dim=13, num_channels=(32, 32, 32), kernel_size=3, dropout=0.0, output_dim=2)
        model.eval()
        torch.manual_seed(0)
        x1 = torch.randn(2, 24, 13)
        x2 = x1.clone()
        # Non-uniform perturbation on strictly future timesteps t = 11..23 (resists shift-invariance)
        x2[:, 11:, ::2] += 50.0
        x2[:, 11:, 1::2] -= 25.0

        with torch.no_grad():
            out1 = model(x1)
            out2 = model(x2)
            seq1 = model.forward_sequence(x1)
            seq2 = model.forward_sequence(x2)

        self.assertEqual(tuple(out1.shape), (2, 2))
        self.assertTrue(torch.all((out1 >= 0.0) & (out1 <= 1.0)))
        # Outputs up to t=10 MUST be identical regardless of future perturbation
        max_causal_diff = float(torch.max(torch.abs(seq1[:, :11, :] - seq2[:, :11, :])))
        self.assertLess(max_causal_diff, 1e-6)
        # Final step t=23 MUST differ after perturbing t=11..23
        self.assertGreater(float(torch.max(torch.abs(out1 - out2))), 1e-4)

    def test_tcn_checkpoint_persistence(self):
        model = CausalTCN(input_dim=13, num_channels=(32, 32, 32), kernel_size=3, dropout=0.1)
        model.eval()
        x = torch.randn(1, 24, 13)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "tcn.pt"
            torch.save({"model_state_dict": model.state_dict()}, p)
            reloaded = CausalTCN(input_dim=13, num_channels=(32, 32, 32), kernel_size=3, dropout=0.1)
            reloaded.load_state_dict(torch.load(p, map_location="cpu")["model_state_dict"])
            reloaded.eval()
            with torch.no_grad():
                np.testing.assert_allclose(model(x).numpy(), reloaded(x).numpy(), atol=1e-6)


class TestCalibrationAndEventEval(unittest.TestCase):
    def test_brier_and_ece(self):
        y = np.array([0, 0, 1, 1])
        p_perfect = np.array([0.0, 0.0, 1.0, 1.0])
        p_half = np.array([0.5, 0.5, 0.5, 0.5])
        self.assertAlmostEqual(compute_brier_score(y, p_perfect), 0.0, places=6)
        self.assertAlmostEqual(compute_brier_score(y, p_half), 0.25, places=6)
        ece_res = compute_ece_and_reliability_bins(y, p_half, n_bins=5)
        self.assertAlmostEqual(ece_res["ece"], 0.0, places=6)

        cal_suite = evaluate_calibration_suite(y, np.array([0.1, 0.2, 0.8, 0.9]), y, np.array([0.1, 0.2, 0.8, 0.9]))
        self.assertIn("raw", cal_suite)
        self.assertIn("platt", cal_suite)
        self.assertIn("isotonic", cal_suite)

    def test_event_grouping_and_matching(self):
        # Two true episodes: [10..12] and [30..32] (separated by 17 steps > min_separation=6)
        y_true = np.zeros(50, dtype=int)
        y_true[10:13] = 1
        y_true[30:33] = 1

        # Predictions: early warning at [8..11] (lead=+2), missed second event, 1 false alarm at [44..45]
        y_prob = np.zeros(50, dtype=float)
        y_prob[8:12] = 0.80
        y_prob[44:46] = 0.80

        eps = extract_episodes([0, 1, 0, 1, 0, 0, 0, 0, 0, 0, 1], max_gap_steps=1, min_separation_steps=3)
        self.assertEqual(eps, [(1, 3), (10, 10)])

        ev = evaluate_event_level_detection(y_true, y_prob, threshold=0.5, max_gap_steps=1, min_separation_steps=6, lead_lookback_steps=4)
        self.assertEqual(ev["actual_events"], 2)
        self.assertEqual(ev["detected_events"], 1)
        self.assertEqual(ev["missed_events"], 1)
        self.assertEqual(ev["false_alarm_episodes"], 1)
        self.assertAlmostEqual(ev["event_recall"], 0.5, places=4)
        self.assertAlmostEqual(ev["lead_time_steps"]["mean"], 2.0, places=2)


class TestStressAndRegression(unittest.TestCase):
    def test_stress_scenarios_physical_consistency(self):
        scenarios = build_physically_consistent_hourly_scenarios()
        self.assertEqual(len(scenarios), 9)
        for sc in scenarios:
            cons = verify_sequence_physical_consistency(sc["sequence"])
            self.assertTrue(cons["rainfall_consistency"], f"Rain inconsistency in {sc['id']}")
            self.assertTrue(cons["stage_rate_consistency"], f"Stage inconsistency in {sc['id']}")

    def test_existing_simulation_and_api_schema_preserved(self):
        analysis = simulation_engine.get_village_full_analysis("VIL-01")
        self.assertIn("risk_analysis", analysis)
        risk = analysis["risk_analysis"]
        for key in (
            "flash_flood_risk", "landslide_risk", "combined_risk", "risk_percentage",
            "risk_level", "risk_badge", "model_type", "explainability",
            "uncertainty_quantification", "physics_guardrail", "bayesian_model_averaging",
            "ood_assessment", "observed_hazard_indicators",
        ):
            self.assertIn(key, risk)

    def test_dry_weather_hydrological_cap_and_honest_sms(self):
        from backend.app.core.action_engine import ActionEngine

        dry_saturated = {
            "rain_1h": 0.30, "rain_3h": 0.50, "rain_6h": 0.80, "rain_24h": 2.0, "forecast_rain_3h": 0.0,
            "soil_moisture": 100.0, "water_level_m": 1.01, "water_level_rise_rate": 0.0,
            "slope_deg": 39.6, "elevation_m": 2180.0, "distance_to_stream_m": 67.0,
            "historical_flood_count": 4, "historical_landslide_count": 7,
        }
        pred = ml_engine.predict_risk(dry_saturated, water_sensor_online=True, village_id="VIL-01")
        self.assertLessEqual(pred["flash_flood_risk"], 0.30)

        plan = ActionEngine.generate_action_plan(
            village_data={"id": "VIL-01", "name": "Okhimath", "elevation_m": 2180.0, "safe_shelters": [], "evacuation_routes": []},
            risk_data={"risk_level": "HIGH", "risk_percentage": 70, "flash_flood_risk": 0.18, "landslide_risk": 0.70},
            lead_time_data={"lead_time_min": 30},
            telemetry_data={"rain_1h": 0.30, "water_level_m": 1.01},
        )
        self.assertNotIn("Heavy rainfall & flood surge", plan["citizen_sms_broadcast"])
        self.assertIn("Saturated slope / landslide watch", plan["citizen_sms_broadcast"])


if __name__ == "__main__":
    unittest.main()
