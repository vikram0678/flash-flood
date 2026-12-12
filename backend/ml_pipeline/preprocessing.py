"""
VIGIL-FLOOD: Shared Hydrological Preprocessing & Feature Transformation Module (Step 3)
Provides a single canonical implementation shared between training and production inference:
  - Selective log1p(max(x, 0)) transformation for heavily skewed nonnegative features
    (rainfall accumulations & river discharge), leaving signed rates & bounded indices linear.
  - Train-only StandardScaler fitting with numerical stability guards.
  - Persistent JSON serialization with explicit transform_spec & backward compatibility.
"""

import json
import math
from pathlib import Path
from typing import Dict, Any, List, Optional, Sequence, Tuple, Union
import numpy as np
import pandas as pd

# Nonnegative, heavily right-skewed features justified for log1p compression:
# Hourly model (13 features): rain_1h..24h, forecast_rain_3h (skew 5.04 to 7.80).
# Signed water_level_rise_rate (skew 0.68), bounded soil_moisture (skew -1.06),
# linear water_level_m (skew 1.30), and static terrain/counts remain untransformed.
HOURLY_LOG1P_FEATURES: Tuple[str, ...] = (
    "rain_1h",
    "rain_3h",
    "rain_6h",
    "rain_24h",
    "forecast_rain_3h",
)

# Daily 7-day LSTM (8 features): precipitation_mm, rain_3d_sum_mm, rain_7d_sum_mm,
# river_discharge_m3s (skew 3.96 to 6.28). Signed temperature_c & bounded humidity/soil remain linear.
DAILY_LOG1P_FEATURES: Tuple[str, ...] = (
    "precipitation_mm",
    "rain_3d_sum_mm",
    "rain_7d_sum_mm",
    "river_discharge_m3s",
)


class TabularSequencePreprocessor:
    """
    Canonical feature preprocessor ensuring identical log1p + z-score normalization
    across training scripts and live production inference.
    """

    def __init__(
        self,
        feature_names: Sequence[str],
        log1p_features: Sequence[str] = (),
        seq_len: int = 24,
        schema_version: str = "2.0",
    ):
        self.feature_names: List[str] = list(feature_names)
        self.log1p_features: List[str] = [f for f in log1p_features if f in self.feature_names]
        self.log1p_indices: List[int] = [self.feature_names.index(f) for f in self.log1p_features]
        self.seq_len: int = int(seq_len)
        self.schema_version: str = schema_version

        self.mean_: Optional[np.ndarray] = None
        self.scale_: Optional[np.ndarray] = None
        self.is_fitted: bool = False
        self.legacy_mode: bool = False
        self.fit_scope: str = "unfitted"

    def _to_array(self, data: Union[pd.DataFrame, np.ndarray, Sequence[float]]) -> np.ndarray:
        """Converts DataFrame or array-like into a contiguous float64 NumPy array."""
        if isinstance(data, pd.DataFrame):
            arr = data[self.feature_names].to_numpy(dtype=np.float64)
        else:
            arr = np.asarray(data, dtype=np.float64)
        if arr.shape[-1] != len(self.feature_names):
            raise ValueError(
                f"Expected trailing feature dimension {len(self.feature_names)}, got {arr.shape[-1]}"
            )
        return arr

    def transform_raw_features(self, data: Union[pd.DataFrame, np.ndarray, Sequence[float]]) -> np.ndarray:
        """
        Applies selective log1p(max(x, 0)) strictly on designated nonnegative skewed features.
        Handles NaN/Inf safely by replacing non-finite values with safe training medians/zeros
        only after logging or finite checks, without clipping valid extreme magnitudes.
        """
        arr = self._to_array(data).copy()

        # Preserve NaN positions if we need fallback imputation
        non_finite_mask = ~np.isfinite(arr)
        if non_finite_mask.any():
            fallback_vals = self.mean_ if (self.mean_ is not None) else np.zeros(len(self.feature_names), dtype=np.float64)
            # For log1p features, replace non-finite raw input with 0.0 prior to log1p (or fallback in transformed space)
            arr[non_finite_mask] = 0.0

        if self.log1p_indices:
            for idx in self.log1p_indices:
                vals = arr[..., idx]
                vals = np.where(vals < 0.0, 0.0, vals)
                arr[..., idx] = np.log1p(vals)

        if non_finite_mask.any() and self.mean_ is not None:
            b_mean = np.broadcast_to(self.mean_, arr.shape)
            arr[non_finite_mask] = b_mean[non_finite_mask]

        return arr

    def fit(self, train_data: Union[pd.DataFrame, np.ndarray], fit_scope: str = "train_split_only") -> "TabularSequencePreprocessor":
        """Fits mean and standard deviation strictly on finite training observations after log1p."""
        raw_arr = self._to_array(train_data).reshape(-1, len(self.feature_names))
        finite_rows = np.all(np.isfinite(raw_arr), axis=1)
        raw_clean = raw_arr[finite_rows]
        if len(raw_clean) == 0:
            raise ValueError("Cannot fit preprocessor on empty or all-NaN training array.")

        transformed = self.transform_raw_features(raw_clean)
        self.mean_ = np.mean(transformed, axis=0).astype(np.float64)
        raw_std = np.std(transformed, axis=0).astype(np.float64)
        # Guard against zero variance or sub-epsilon numerical collapse
        self.scale_ = np.where(raw_std < 1e-8, 1.0, raw_std)
        self.is_fitted = True
        self.legacy_mode = False
        self.fit_scope = fit_scope
        return self

    def transform(self, data: Union[pd.DataFrame, np.ndarray, Sequence[float]]) -> np.ndarray:
        """Applies selective log1p and standardizes using fitted training mean & scale."""
        if not self.is_fitted or self.mean_ is None or self.scale_ is None:
            raise RuntimeError("TabularSequencePreprocessor must be fitted or loaded before calling transform().")

        t_arr = self.transform_raw_features(data)
        z = (t_arr - self.mean_) / self.scale_
        # Numerical safety guard against extreme overflow/NaN
        if not np.all(np.isfinite(z)):
            z = np.nan_to_num(z, nan=0.0, posinf=50.0, neginf=-50.0)
        return z.astype(np.float32)

    def fit_transform(self, train_data: Union[pd.DataFrame, np.ndarray], fit_scope: str = "train_split_only") -> np.ndarray:
        return self.fit(train_data, fit_scope=fit_scope).transform(train_data)

    def to_metadata_dict(self) -> Dict[str, Any]:
        if not self.is_fitted or self.mean_ is None or self.scale_ is None:
            raise RuntimeError("Cannot serialize unfitted preprocessor.")
        return {
            "schema_version": self.schema_version,
            "features": self.feature_names,
            "log1p_features": self.log1p_features,
            "transform_spec": {f: ("log1p_zscore" if f in self.log1p_features else "linear_zscore") for f in self.feature_names},
            "mean": [round(float(x), 8) for x in self.mean_],
            "scale": [round(float(x), 8) for x in self.scale_],
            "seq_len": self.seq_len,
            "fit_scope": self.fit_scope,
            "legacy_mode": self.legacy_mode,
        }

    def save_json(self, path: Union[str, Path]) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(self.to_metadata_dict(), f, indent=2)
        return p

    @classmethod
    def from_json(cls, path: Union[str, Path]) -> "TabularSequencePreprocessor":
        p = Path(path)
        with open(p, "r", encoding="utf-8") as f:
            payload = json.load(f)

        features = list(payload["features"])
        has_transform_spec = "log1p_features" in payload or "transform_spec" in payload
        if has_transform_spec:
            log1p_feats = list(payload.get("log1p_features", []))
            legacy_mode = False
        else:
            # Backward compatibility for pre-Step-3 linear scaler JSON files
            log1p_feats = []
            legacy_mode = True

        inst = cls(
            feature_names=features,
            log1p_features=log1p_feats,
            seq_len=int(payload.get("seq_len", 24)),
            schema_version=str(payload.get("schema_version", "1.0-legacy" if legacy_mode else "2.0")),
        )
        inst.mean_ = np.asarray(payload["mean"], dtype=np.float64)
        raw_scale = np.asarray(payload["scale"], dtype=np.float64)
        inst.scale_ = np.where(np.abs(raw_scale) < 1e-8, 1.0, raw_scale)
        inst.is_fitted = True
        inst.legacy_mode = legacy_mode
        inst.fit_scope = str(payload.get("fit_scope", "unknown"))
        return inst
