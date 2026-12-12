"""
VIGIL-FLOOD: Training-Distribution-Aware Out-of-Distribution (OOD) Detector (Step 4)
Monitors incoming observations and temporal sequences against the training distribution
in preprocessed (log1p + standardized) space.

Mathematical Definition:
  1. Regularized Multivariate Mahalanobis Distance:
     Sigma_reg = (1 - shrinkage) * Cov(Z_train) + shrinkage * I
     D_M(z) = sqrt((z - mu_train)^T * pinv(Sigma_reg) * (z - mu_train))
  2. Per-Feature Standardized Distance:
     max_feature_z = max_i |z_i|
  3. Normalized Scalar OOD Score:
     ood_score = max(D_M(z) / mahalanobis_threshold, max_feature_z / feature_z_threshold)
     where mahalanobis_threshold and feature_z_threshold are calibrated on held-out
     validation data (default p99 / p99.5). ood_score >= 1.0 signals OOD.
"""

import json
from pathlib import Path
from typing import Dict, Any, List, Optional, Sequence, Union
import numpy as np


OOD_SCORE_DEFINITION = (
    "max(D_M / val_p99_mahalanobis, max|z_i| / val_p995_feature_z) in log1p-standardized space; "
    "ood_score >= 1.0 indicates out-of-distribution relative to validation operating baseline."
)


class DistributionOODDetector:
    """
    Training-distribution OOD detector combining regularized Mahalanobis distance
    with per-feature standardized exceedance checks.
    """

    def __init__(
        self,
        feature_names: Sequence[str],
        shrinkage: float = 0.05,
        default_maha_quantile: float = 0.99,
        default_feat_quantile: float = 0.995,
    ):
        self.feature_names: List[str] = list(feature_names)
        self.shrinkage: float = float(shrinkage)
        self.default_maha_quantile: float = float(default_maha_quantile)
        self.default_feat_quantile: float = float(default_feat_quantile)

        self.mean_z: Optional[np.ndarray] = None
        self.inv_cov_: Optional[np.ndarray] = None
        self.train_min_raw_: Optional[np.ndarray] = None
        self.train_max_raw_: Optional[np.ndarray] = None

        self.mahalanobis_threshold: float = 6.0
        self.feature_z_threshold: float = 4.5
        self.calibration_stats: Dict[str, Any] = {}
        self.is_fitted: bool = False

    def fit(
        self,
        train_z: np.ndarray,
        train_raw: Optional[np.ndarray] = None,
    ) -> "DistributionOODDetector":
        """
        Fits mean and regularized inverse covariance strictly on finite training z-vectors.
        Never call on test or production data.
        """
        Z = np.asarray(train_z, dtype=np.float64)
        if Z.ndim == 3:
            Z = Z.reshape(-1, Z.shape[-1])
        if Z.ndim != 2 or Z.shape[1] != len(self.feature_names):
            raise ValueError(f"Expected train_z shape [N, {len(self.feature_names)}], got {Z.shape}")

        finite_mask = np.all(np.isfinite(Z), axis=1)
        Z = Z[finite_mask]
        if len(Z) < 10:
            raise ValueError("Insufficient finite training rows to fit OOD detector.")

        # Subsample deterministically if huge (>250k) for fast covariance estimation
        if len(Z) > 250000:
            rng = np.random.default_rng(42)
            idx = rng.choice(len(Z), size=250000, replace=False)
            Z_cov = Z[idx]
        else:
            Z_cov = Z

        self.mean_z = np.mean(Z_cov, axis=0)
        cov = np.cov(Z_cov, rowvar=False)
        if cov.ndim == 0:
            cov = np.array([[float(cov)]])
        dim = len(self.feature_names)
        sigma_reg = (1.0 - self.shrinkage) * cov + self.shrinkage * np.eye(dim, dtype=np.float64)
        self.inv_cov_ = np.linalg.pinv(sigma_reg)

        if train_raw is not None:
            R = np.asarray(train_raw, dtype=np.float64)
            if R.ndim == 3:
                R = R.reshape(-1, R.shape[-1])
            R = R[np.all(np.isfinite(R), axis=1)]
            if len(R) > 0:
                self.train_min_raw_ = np.min(R, axis=0)
                self.train_max_raw_ = np.max(R, axis=0)

        # Provisional thresholds before validation calibration
        maha_tr = self._mahalanobis_batch(Z_cov)
        feat_tr = np.max(np.abs(Z_cov - self.mean_z), axis=1)
        self.mahalanobis_threshold = float(max(3.5, np.quantile(maha_tr, self.default_maha_quantile)))
        self.feature_z_threshold = float(max(3.5, np.quantile(feat_tr, self.default_feat_quantile)))
        self.is_fitted = True
        return self

    def calibrate_thresholds(
        self,
        val_z: np.ndarray,
        maha_quantile: float = 0.99,
        feature_z_quantile: float = 0.995,
    ) -> Dict[str, Any]:
        """Calibrates operating OOD thresholds strictly on held-out validation data."""
        if not self.is_fitted:
            raise RuntimeError("Fit OOD detector on training data before calibrating on validation data.")

        Z = np.asarray(val_z, dtype=np.float64)
        if Z.ndim == 3:
            Z = Z.reshape(-1, Z.shape[-1])
        Z = Z[np.all(np.isfinite(Z), axis=1)]
        if len(Z) == 0:
            raise ValueError("Empty validation array for OOD calibration.")

        maha_val = self._mahalanobis_batch(Z)
        feat_val = np.max(np.abs(Z - self.mean_z), axis=1)

        self.mahalanobis_threshold = float(max(3.5, np.quantile(maha_val, maha_quantile)))
        self.feature_z_threshold = float(max(3.5, np.quantile(feat_val, feature_z_quantile)))

        ood_scores = np.maximum(maha_val / self.mahalanobis_threshold, feat_val / self.feature_z_threshold)
        self.calibration_stats = {
            "val_sample_count": int(len(Z)),
            "maha_quantile": float(maha_quantile),
            "feature_z_quantile": float(feature_z_quantile),
            "mahalanobis_threshold": round(self.mahalanobis_threshold, 4),
            "feature_z_threshold": round(self.feature_z_threshold, 4),
            "val_maha_p95": round(float(np.quantile(maha_val, 0.95)), 4),
            "val_maha_p99": round(float(np.quantile(maha_val, 0.99)), 4),
            "val_maha_max": round(float(np.max(maha_val)), 4),
            "val_false_ood_rate": round(float(np.mean(ood_scores >= 1.0)), 4),
            "val_high_ood_rate": round(float(np.mean(ood_scores >= 1.5)), 4),
        }
        return self.calibration_stats

    def _mahalanobis_batch(self, Z: np.ndarray) -> np.ndarray:
        """Computes regularized Mahalanobis distance for [N, F] matrix."""
        diff = Z - self.mean_z
        quad = np.einsum("ni,ij,nj->n", diff, self.inv_cov_, diff)
        return np.sqrt(np.maximum(0.0, quad))

    def _check_physical_validity(self, raw_vec: Optional[np.ndarray]) -> Dict[str, Any]:
        """Distinguishes physically plausible extreme weather from invalid/corrupted inputs."""
        if raw_vec is None:
            return {"has_invalid_inputs": False, "invalid_features": [], "has_missing": False}

        arr = np.asarray(raw_vec, dtype=np.float64).ravel()
        invalid_features: List[str] = []
        has_missing = False
        for name, val in zip(self.feature_names, arr):
            if not np.isfinite(val):
                has_missing = True
                invalid_features.append(name)
                continue
            if ("rain" in name or "precip" in name or "discharge" in name or "water_level_m" == name or "elevation" in name or "slope" in name or "distance" in name or "count" in name):
                if val < 0.0:
                    invalid_features.append(name)
            if name == "soil_moisture" and (val < 0.0 or val > 100.0):
                invalid_features.append(name)

        return {
            "has_invalid_inputs": len(invalid_features) > 0,
            "invalid_features": invalid_features,
            "has_missing": has_missing,
        }

    def assess_observation(
        self,
        z_vec: np.ndarray,
        raw_vec: Optional[np.ndarray] = None,
    ) -> Dict[str, Any]:
        """Evaluates OOD status for a single preprocessed observation [F]."""
        if not self.is_fitted or self.mean_z is None or self.inv_cov_ is None:
            return {
                "is_ood": False,
                "ood_score": 0.0,
                "mahalanobis_distance": 0.0,
                "max_feature_z": 0.0,
                "severity": "none",
                "ood_type": "detector_uninitialized",
                "is_extreme_weather_ood": False,
                "affected_features": [],
                "reason": "OOD detector not initialized",
                "definition": OOD_SCORE_DEFINITION,
            }

        z = np.asarray(z_vec, dtype=np.float64).ravel()
        if z.shape[0] != len(self.feature_names):
            return {
                "is_ood": True,
                "ood_score": 2.0,
                "mahalanobis_distance": 0.0,
                "max_feature_z": 0.0,
                "severity": "high",
                "ood_type": "invalid_shape",
                "is_extreme_weather_ood": False,
                "affected_features": [],
                "reason": f"Expected feature length {len(self.feature_names)}, got {z.shape[0]}",
                "definition": OOD_SCORE_DEFINITION,
            }

        phys_check = self._check_physical_validity(raw_vec)
        z_nonfinite = [self.feature_names[i] for i in range(len(z)) if not np.isfinite(z[i])]
        if z_nonfinite or phys_check["has_invalid_inputs"]:
            z_clean = np.nan_to_num(z, nan=0.0, posinf=10.0, neginf=-10.0)
        else:
            z_clean = z

        maha = float(self._mahalanobis_batch(z_clean.reshape(1, -1))[0])
        abs_z = np.abs(z_clean - self.mean_z)
        max_feat_z = float(np.max(abs_z))

        maha_ratio = maha / max(1e-6, self.mahalanobis_threshold)
        feat_ratio = max_feat_z / max(1e-6, self.feature_z_threshold)
        ood_score = float(max(maha_ratio, feat_ratio))

        affected: List[str] = []
        for idx, name in enumerate(self.feature_names):
            if abs_z[idx] >= self.feature_z_threshold:
                affected.append(name)
        for inv_f in phys_check["invalid_features"]:
            if inv_f not in affected:
                affected.append(inv_f)

        # If multivariate OOD triggered without single-feature exceedance, identify top contributors
        if maha_ratio >= 1.0 and not affected:
            top_idx = np.argsort(abs_z)[::-1][:3]
            affected = [self.feature_names[i] for i in top_idx if abs_z[i] >= 1.5]

        has_invalid = bool(z_nonfinite or phys_check["has_invalid_inputs"])
        is_maha_ood = maha_ratio >= 1.0
        is_feat_ood = feat_ratio >= 1.0
        is_ood = bool(is_maha_ood or is_feat_ood or has_invalid)

        if not is_ood:
            severity = "none"
            ood_type = "in_distribution"
            reason = "Observation lies within validation operating envelope"
        else:
            if has_invalid:
                severity = "high"
                ood_type = "invalid_missing_input"
                reason = f"Invalid/missing values detected in: {', '.join(affected)}"
            elif is_maha_ood and is_feat_ood:
                severity = "high" if ood_score >= 1.5 else "moderate"
                ood_type = "multivariate_and_feature_extreme"
                reason = (
                    f"Extreme feature shift & multivariate departure from training distribution "
                    f"(score={ood_score:.2f}, D_M={maha:.2f}, max|z|={max_feat_z:.2f})"
                )
            elif is_maha_ood:
                severity = "high" if ood_score >= 1.5 else "moderate"
                ood_type = "multivariate_correlation_shift"
                reason = (
                    f"Multivariate feature combination outside training covariance "
                    f"(D_M={maha:.2f} > thr={self.mahalanobis_threshold:.2f})"
                )
            else:
                severity = "high" if ood_score >= 1.5 else "moderate"
                ood_type = "univariate_extreme"
                reason = (
                    f"Feature magnitude exceeds training validation envelope "
                    f"(max|z|={max_feat_z:.2f} > thr={self.feature_z_threshold:.2f})"
                )

        is_extreme_weather_ood = bool(is_ood and not has_invalid)
        return {
            "is_ood": is_ood,
            "ood_score": round(ood_score, 4),
            "mahalanobis_distance": round(maha, 4),
            "max_feature_z": round(max_feat_z, 4),
            "severity": severity,
            "ood_type": ood_type,
            "is_extreme_weather_ood": is_extreme_weather_ood,
            "affected_features": affected,
            "reason": reason,
            "definition": OOD_SCORE_DEFINITION,
        }

    def assess_sequence(
        self,
        seq_z: np.ndarray,
        seq_raw: Optional[np.ndarray] = None,
    ) -> Dict[str, Any]:
        """
        Evaluates OOD across a temporal sequence [T, F].
        Examines the final prediction step (t) and peak step across the window,
        returning the most severe OOD assessment along with sequence drift summary.
        """
        Z = np.asarray(seq_z, dtype=np.float64)
        if Z.ndim == 1:
            return self.assess_observation(Z, raw_vec=seq_raw)
        if Z.ndim != 2 or Z.shape[0] == 0:
            return self.assess_observation(np.zeros(len(self.feature_names)), raw_vec=None)

        last_raw = seq_raw[-1] if (seq_raw is not None and np.asarray(seq_raw).ndim == 2) else None
        last_res = self.assess_observation(Z[-1], raw_vec=last_raw)

        # Check all steps to catch anomalies/extremes earlier inside the lookback window
        step_scores = []
        worst_res = last_res
        for t in range(len(Z)):
            r_t = seq_raw[t] if (seq_raw is not None and np.asarray(seq_raw).ndim == 2) else None
            res_t = self.assess_observation(Z[t], raw_vec=r_t)
            step_scores.append(res_t["ood_score"])
            if res_t["ood_score"] > worst_res["ood_score"]:
                worst_res = res_t

        out = dict(worst_res)
        out["last_step_ood_score"] = last_res["ood_score"]
        out["window_peak_ood_score"] = round(float(max(step_scores)), 4)
        out["window_mean_ood_score"] = round(float(np.mean(step_scores)), 4)
        out["ood_steps_count"] = int(sum(1 for s in step_scores if s >= 1.0))
        return out

    def to_metadata_dict(self) -> Dict[str, Any]:
        if not self.is_fitted or self.mean_z is None or self.inv_cov_ is None:
            raise RuntimeError("Cannot serialize unfitted DistributionOODDetector.")
        return {
            "feature_names": self.feature_names,
            "shrinkage": self.shrinkage,
            "mean_z": [round(float(x), 8) for x in self.mean_z],
            "inv_cov": [[round(float(v), 8) for v in row] for row in self.inv_cov_],
            "mahalanobis_threshold": round(self.mahalanobis_threshold, 6),
            "feature_z_threshold": round(self.feature_z_threshold, 6),
            "train_min_raw": [round(float(x), 6) for x in self.train_min_raw_] if self.train_min_raw_ is not None else None,
            "train_max_raw": [round(float(x), 6) for x in self.train_max_raw_] if self.train_max_raw_ is not None else None,
            "calibration_stats": self.calibration_stats,
            "definition": OOD_SCORE_DEFINITION,
        }

    def save_json(self, path: Union[str, Path]) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(self.to_metadata_dict(), f, indent=2)
        return p

    @classmethod
    def from_json(cls, path: Union[str, Path]) -> "DistributionOODDetector":
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        inst = cls(feature_names=payload["feature_names"], shrinkage=float(payload.get("shrinkage", 0.05)))
        inst.mean_z = np.asarray(payload["mean_z"], dtype=np.float64)
        inst.inv_cov_ = np.asarray(payload["inv_cov"], dtype=np.float64)
        inst.mahalanobis_threshold = float(payload["mahalanobis_threshold"])
        inst.feature_z_threshold = float(payload["feature_z_threshold"])
        if payload.get("train_min_raw") is not None:
            inst.train_min_raw_ = np.asarray(payload["train_min_raw"], dtype=np.float64)
        if payload.get("train_max_raw") is not None:
            inst.train_max_raw_ = np.asarray(payload["train_max_raw"], dtype=np.float64)
        inst.calibration_stats = payload.get("calibration_stats", {})
        inst.is_fitted = True
        return inst
