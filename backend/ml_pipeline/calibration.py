"""
VIGIL-FLOOD: Probability Calibration & Reliability Evaluation Module (Step 6)
Implements:
  - Brier score
  - Expected Calibration Error (ECE) & reliability bin diagrams
  - Validation-fitted Platt scaling and Isotonic regression (never fitted on test!)
"""

from typing import Dict, Any, List, Optional, Tuple
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import brier_score_loss

from backend.ml_pipeline.pipeline_utils import compute_regression_and_event_metrics


def compute_brier_score(y_true_bin: np.ndarray, y_prob: np.ndarray) -> float:
    """Computes Brier score mean((y - p)^2); lower is better."""
    y_b = np.asarray(y_true_bin, dtype=int).ravel()
    y_p = np.clip(np.asarray(y_prob, dtype=np.float64).ravel(), 0.0, 1.0)
    if len(y_b) == 0:
        return 0.0
    return round(float(brier_score_loss(y_b, y_p)), 6)


def compute_ece_and_reliability_bins(
    y_true_bin: np.ndarray,
    y_prob: np.ndarray,
    n_bins: int = 10,
) -> Dict[str, Any]:
    """
    Computes Expected Calibration Error (ECE), Maximum Calibration Error (MCE),
    and per-bin reliability diagram statistics.
    """
    y_b = np.asarray(y_true_bin, dtype=np.float64).ravel()
    y_p = np.clip(np.asarray(y_prob, dtype=np.float64).ravel(), 0.0, 1.0)
    n = len(y_b)
    if n == 0:
        return {"ece": 0.0, "mce": 0.0, "bins": []}

    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    mce = 0.0
    bins_out: List[Dict[str, Any]] = []

    for i in range(n_bins):
        lo, hi = float(edges[i]), float(edges[i + 1])
        if i == n_bins - 1:
            mask = (y_p >= lo) & (y_p <= hi)
        else:
            mask = (y_p >= lo) & (y_p < hi)
        cnt = int(np.sum(mask))
        if cnt > 0:
            mean_pred = float(np.mean(y_p[mask]))
            emp_freq = float(np.mean(y_b[mask]))
            gap = abs(mean_pred - emp_freq)
            ece += (cnt / n) * gap
            mce = max(mce, gap)
        else:
            mean_pred = round((lo + hi) / 2.0, 3)
            emp_freq = 0.0
            gap = 0.0

        bins_out.append({
            "bin_lower": round(lo, 2),
            "bin_upper": round(hi, 2),
            "count": cnt,
            "mean_predicted": round(mean_pred, 4),
            "empirical_frequency": round(emp_freq, 4),
            "calibration_gap": round(gap, 4),
        })

    return {
        "ece": round(float(ece), 6),
        "mce": round(float(mce), 6),
        "bins": bins_out,
    }


class ProbabilityCalibrator:
    """Fits Platt scaling or Isotonic regression strictly on validation probabilities."""

    def __init__(self, method: str = "platt"):
        if method not in ("platt", "isotonic"):
            raise ValueError(f"Unsupported calibration method '{method}'. Choose 'platt' or 'isotonic'.")
        self.method = method
        self._platt: Optional[LogisticRegression] = None
        self._iso: Optional[IsotonicRegression] = None
        self.is_fitted = False

    def fit(self, val_prob: np.ndarray, val_y_bin: np.ndarray) -> "ProbabilityCalibrator":
        y_b = np.asarray(val_y_bin, dtype=int).ravel()
        p = np.clip(np.asarray(val_prob, dtype=np.float64).ravel(), 1e-5, 1.0 - 1e-5)
        if len(np.unique(y_b)) < 2:
            self.is_fitted = False
            return self

        if self.method == "platt":
            logits = np.log(p / (1.0 - p)).reshape(-1, 1)
            self._platt = LogisticRegression(C=1.0, solver="lbfgs")
            self._platt.fit(logits, y_b)
        else:
            self._iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
            self._iso.fit(p, y_b)
        self.is_fitted = True
        return self

    def transform(self, prob: np.ndarray) -> np.ndarray:
        p = np.clip(np.asarray(prob, dtype=np.float64).ravel(), 1e-5, 1.0 - 1e-5)
        if not self.is_fitted:
            return p
        if self.method == "platt" and self._platt is not None:
            logits = np.log(p / (1.0 - p)).reshape(-1, 1)
            return np.clip(self._platt.predict_proba(logits)[:, 1], 0.0, 1.0)
        if self.method == "isotonic" and self._iso is not None:
            return np.clip(self._iso.predict(p), 0.0, 1.0)
        return p


def evaluate_calibration_suite(
    val_y_bin: np.ndarray,
    val_prob: np.ndarray,
    test_y_bin: np.ndarray,
    test_prob: np.ndarray,
    threshold: float = 0.50,
    n_bins: int = 10,
) -> Dict[str, Any]:
    """
    Fits Platt and Isotonic calibrators strictly on validation data,
    then evaluates raw vs. calibrated probabilities on the held-out test split.
    """
    val_y = np.asarray(val_y_bin, dtype=int).ravel()
    val_p = np.clip(np.asarray(val_prob, dtype=np.float64).ravel(), 0.0, 1.0)
    test_y = np.asarray(test_y_bin, dtype=int).ravel()
    test_p = np.clip(np.asarray(test_prob, dtype=np.float64).ravel(), 0.0, 1.0)

    def _eval_mode(probs: np.ndarray, mode_name: str) -> Dict[str, Any]:
        cls_m = compute_regression_and_event_metrics(test_y.astype(float), probs, threshold=threshold, y_true_bin=test_y)
        rel = compute_ece_and_reliability_bins(test_y, probs, n_bins=n_bins)
        return {
            "mode": mode_name,
            "brier_score": compute_brier_score(test_y, probs),
            "ece": rel["ece"],
            "mce": rel["mce"],
            "roc_auc": cls_m["roc_auc"],
            "pr_auc": cls_m["pr_auc"],
            "recall": cls_m["recall"],
            "precision": cls_m["precision"],
            "f1": cls_m["f1"],
            "false_alarm_rate": cls_m["false_alarm_rate"],
            "reliability_bins": rel["bins"],
        }

    raw_report = _eval_mode(test_p, "uncalibrated_raw")

    platt_cal = ProbabilityCalibrator("platt").fit(val_p, val_y)
    platt_test_p = platt_cal.transform(test_p)
    platt_report = _eval_mode(platt_test_p, "platt_val_fitted")

    iso_cal = ProbabilityCalibrator("isotonic").fit(val_p, val_y)
    iso_test_p = iso_cal.transform(test_p)
    iso_report = _eval_mode(iso_test_p, "isotonic_val_fitted")

    # Select recommended calibration only if it improves Brier/ECE without severely hurting recall
    raw_rec = raw_report["recall"]
    candidates = [raw_report, platt_report, iso_report]
    viable = [c for c in candidates if c["recall"] >= max(0.25, raw_rec - 0.10)]
    if not viable:
        viable = [raw_report]
    best = min(viable, key=lambda c: (c["brier_score"], c["ece"]))

    return {
        "calibration_sample_size": int(len(val_y)),
        "val_positive_count": int(np.sum(val_y)),
        "test_sample_size": int(len(test_y)),
        "test_positive_count": int(np.sum(test_y)),
        "decision_threshold": float(threshold),
        "raw": raw_report,
        "platt": platt_report,
        "isotonic": iso_report,
        "recommended_mode": best["mode"],
        "calibration_note": (
            "Calibrators fitted strictly on chronological validation split; "
            "held-out calibration indicates relative ranking/Brier improvement, not an operational guarantee."
        ),
    }
