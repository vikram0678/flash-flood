"""
VIGIL-FLOOD: Shared ML Pipeline Utilities
Provides standardized chronological splitting, imbalance-aware sample weighting,
historical disaster event indexing, and hydrological/classification evaluation metrics.
"""

import os
import csv
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
import numpy as np
import pandas as pd
from sklearn.metrics import (
    mean_squared_error,
    mean_absolute_error,
    r2_score,
    roc_auc_score,
    average_precision_score,
    precision_recall_fscore_support,
    confusion_matrix,
)

try:
    import torch
    import torch.nn as nn
    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False


# District coordinate priors for Uttarakhand historical disaster cross-matching
UTTARAKHAND_DISTRICT_COORDS: Dict[str, Tuple[float, float, float]] = {
    "chamoli": (30.4076, 79.3242, 1650.0),
    "rudraprayag": (30.2844, 78.9811, 1450.0),
    "uttarkashi": (30.7268, 78.4354, 1550.0),
    "pithoragarh": (29.8467, 80.5369, 1620.0),
    "tehri garhwal": (30.3800, 78.4800, 1350.0),
    "tehri": (30.3800, 78.4800, 1350.0),
    "pauri garhwal": (30.1500, 78.7800, 1200.0),
    "pauri": (30.1500, 78.7800, 1200.0),
    "bageshwar": (29.8398, 79.7711, 1280.0),
    "almora": (29.5971, 79.6591, 1600.0),
    "nainital": (29.3803, 79.4636, 1500.0),
    "dehradun": (30.3165, 78.0322, 680.0),
    "haridwar": (29.9457, 78.1642, 315.0),
    "champawat": (29.3360, 80.0910, 1615.0),
    "udham singh nagar": (28.9800, 79.4000, 220.0),
}

# Verified major historical Himalayan & Western Ghats flash-flood/landslide events (2018-2025)
VERIFIED_PILOT_DISASTER_EVENTS: List[Dict[str, Any]] = [
    {"start": "2018-08-13", "end": "2018-08-18", "states": ["Kerala", "Himachal Pradesh"], "type": "compound"},
    {"start": "2019-08-08", "end": "2019-08-12", "states": ["Kerala", "Maharashtra", "Karnataka"], "type": "compound"},
    {"start": "2021-02-07", "end": "2021-02-08", "states": ["Uttarakhand"], "type": "flash_flood"},
    {"start": "2021-10-17", "end": "2021-10-20", "states": ["Uttarakhand", "Kerala"], "type": "compound"},
    {"start": "2022-08-19", "end": "2022-08-21", "states": ["Himachal Pradesh", "Uttarakhand"], "type": "compound"},
    {"start": "2023-07-08", "end": "2023-07-12", "states": ["Himachal Pradesh", "Uttarakhand"], "type": "flash_flood"},
    {"start": "2023-08-13", "end": "2023-08-15", "states": ["Himachal Pradesh", "Uttarakhand"], "type": "compound"},
    {"start": "2023-10-03", "end": "2023-10-05", "states": ["Sikkim"], "type": "flash_flood"},
    {"start": "2024-07-29", "end": "2024-08-02", "states": ["Kerala", "Himachal Pradesh", "Uttarakhand"], "type": "compound"},
    {"start": "2025-07-01", "end": "2025-08-25", "states": ["Himachal Pradesh", "Uttarakhand"], "type": "compound"},
]

# State-level terrain elevation priors (meters ASL) for Indian records lacking a DEM lookup
STATE_ELEVATION_PRIORS_M: Dict[str, float] = {
    "himachal pradesh": 1450.0,
    "uttarakhand": 1520.0,
    "jammu and kashmir": 1750.0,
    "jammu & kashmir": 1750.0,
    "ladakh": 3400.0,
    "sikkim": 1850.0,
    "arunachal pradesh": 1350.0,
    "meghalaya": 1150.0,
    "nagaland": 1100.0,
    "manipur": 950.0,
    "mizoram": 850.0,
    "kerala": 420.0,
    "assam": 180.0,
    "west bengal": 310.0,
    "maharashtra": 560.0,
    "karnataka": 640.0,
    "tamil nadu": 480.0,
}

HILLY_PRIORITY_STATES = {
    "himachal pradesh", "uttarakhand", "jammu and kashmir", "jammu & kashmir",
    "sikkim", "arunachal pradesh", "meghalaya", "nagaland", "manipur",
    "mizoram", "kerala", "assam", "west bengal", "maharashtra", "karnataka", "tamil nadu"
}


def get_optimal_device():
    """Returns CUDA device if available, otherwise CPU."""
    if not TORCH_AVAILABLE:
        return "cpu"
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


def estimate_state_elevation_m(state_name: str, district_name: str = "") -> float:
    """Returns a physically plausible elevation prior (m ASL) for Indian regions."""
    dist_key = str(district_name).strip().lower()
    if dist_key in UTTARAKHAND_DISTRICT_COORDS:
        return UTTARAKHAND_DISTRICT_COORDS[dist_key][2]
    state_key = str(state_name).strip().lower()
    return STATE_ELEVATION_PRIORS_M.get(state_key, 350.0)


def load_historical_disaster_events(project_root: Optional[Path] = None) -> pd.DataFrame:
    """
    Loads and normalizes real historical disaster dates & coordinates from:
      1. kaggle/dataset/Uttarakhand_floods_1970_2025.csv
      2. kaggle/dataset/catalog.csv (NASA Global Landslide Catalog - India/Himalaya)
      3. VERIFIED_PILOT_DISASTER_EVENTS (2018-2025 documented events)
    """
    root = project_root or Path(__file__).resolve().parent.parent.parent
    events: List[Dict[str, Any]] = []

    # 1. Uttarakhand historical cloudburst & flash-flood events
    uk_path = root / "kaggle" / "dataset" / "Uttarakhand_floods_1970_2025.csv"
    if uk_path.exists():
        df_uk = pd.read_csv(uk_path, encoding="utf-8", on_bad_lines="skip")
        df_uk.columns = [c.replace("\ufeff", "").strip() for c in df_uk.columns]
        for _, row in df_uk.iterrows():
            dt = pd.to_datetime(str(row.get("Date", "")).strip(), dayfirst=True, errors="coerce")
            if pd.isna(dt):
                continue
            dist = str(row.get("Location(District)", "")).strip().lower()
            lat, lng, _ = UTTARAKHAND_DISTRICT_COORDS.get(dist, (30.3165, 78.9811, 1400.0))
            deaths = pd.to_numeric(row.get("Deaths(Numbers)", 0), errors="coerce")
            events.append({
                "date": dt.normalize(),
                "lat": lat,
                "lng": lng,
                "state": "Uttarakhand",
                "hazard": "flash_flood",
                "severity": min(1.0, 0.78 + (0.02 * min(10.0, float(deaths if pd.notna(deaths) else 1.0)))),
            })

    # 2. NASA Global Landslide Catalog (India & Himalayan region)
    glc_path = root / "kaggle" / "dataset" / "catalog.csv"
    if glc_path.exists():
        df_glc = pd.read_csv(glc_path, encoding="utf-8", on_bad_lines="skip")
        df_glc.columns = [c.replace("\ufeff", "").strip() for c in df_glc.columns]
        country_mask = df_glc.get("country_name", pd.Series("", index=df_glc.index)).astype(str).str.lower().isin(["india", "nepal", "bhutan"])
        df_sub = df_glc[country_mask]
        for _, row in df_sub.iterrows():
            dt = pd.to_datetime(row.get("date"), errors="coerce")
            lat = pd.to_numeric(row.get("latitude"), errors="coerce")
            lng = pd.to_numeric(row.get("longitude"), errors="coerce")
            if pd.isna(dt) or pd.isna(lat) or pd.isna(lng):
                continue
            events.append({
                "date": dt.normalize(),
                "lat": float(lat),
                "lng": float(lng),
                "state": str(row.get("state/province", "")).strip(),
                "hazard": "landslide",
                "severity": 0.86,
            })

    # 3. Documented multi-basin disaster windows (2018-2025)
    for ev in VERIFIED_PILOT_DISASTER_EVENTS:
        for dt in pd.date_range(ev["start"], ev["end"], freq="D"):
            for st in ev["states"]:
                events.append({
                    "date": dt.normalize(),
                    "lat": np.nan,
                    "lng": np.nan,
                    "state": st,
                    "hazard": ev["type"],
                    "severity": 0.90,
                })

    if not events:
        return pd.DataFrame(columns=["date", "lat", "lng", "state", "hazard", "severity"])
    return pd.DataFrame(events)


def match_historical_event_flags(
    dates: pd.Series,
    lat: float,
    lng: float,
    state_name: str,
    events_df: pd.DataFrame,
    spatial_deg_tol: float = 0.65,
    temporal_days_tol: int = 1,
) -> np.ndarray:
    """Returns binary array marking timestamps coinciding with verified historical disasters."""
    if events_df.empty:
        return np.zeros(len(dates), dtype=int)

    norm_dates = pd.Series(pd.to_datetime(dates, errors="coerce")).dt.normalize()
    state_low = str(state_name).strip().lower()

    # Filter events near coordinates OR matching state when lat/lng is NaN
    has_coords = events_df["lat"].notna() & events_df["lng"].notna()
    coord_match = (
        has_coords
        & ((events_df["lat"] - lat).abs() <= spatial_deg_tol)
        & ((events_df["lng"] - lng).abs() <= spatial_deg_tol)
    )
    state_match = (~has_coords) & (events_df["state"].astype(str).str.lower() == state_low)
    relevant_dates = events_df.loc[coord_match | state_match, "date"].dropna().unique()

    if len(relevant_dates) == 0:
        return np.zeros(len(dates), dtype=int)

    matched_set = set()
    for d in relevant_dates:
        d_ts = pd.Timestamp(d)
        for offset in range(-temporal_days_tol, temporal_days_tol + 1):
            matched_set.add(d_ts + pd.Timedelta(days=offset))

    return norm_dates.isin(matched_set).astype(int).values


def chronological_group_split(
    df: pd.DataFrame,
    group_col: str,
    time_col: str,
    train_frac: float = 0.70,
    val_frac: float = 0.15,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Splits each group (basin/station) strictly chronologically into train / val / test.
    Uses index-only grouping to avoid deep-copying large multi-million-row DataFrames.
    """
    meta = pd.DataFrame({
        "_grp": df[group_col].to_numpy(),
        "_ts": pd.to_datetime(df[time_col], errors="coerce").to_numpy(),
        "_pos": np.arange(len(df), dtype=np.int64),
    }).dropna(subset=["_ts"])

    tr_idx: List[np.ndarray] = []
    va_idx: List[np.ndarray] = []
    te_idx: List[np.ndarray] = []

    for _, grp in meta.groupby("_grp", sort=False):
        grp_sorted = grp.sort_values("_ts", kind="mergesort")
        pos = grp_sorted["_pos"].to_numpy()
        n = len(pos)
        if n < 10:
            tr_idx.append(pos)
            continue
        i1 = max(1, int(n * train_frac))
        i2 = max(i1 + 1, int(n * (train_frac + val_frac)))
        i2 = min(i2, n - 1) if n >= 3 else i2
        tr_idx.append(pos[:i1])
        va_idx.append(pos[i1:i2])
        te_idx.append(pos[i2:])

    tr_all = np.concatenate(tr_idx) if tr_idx else np.empty((0,), dtype=np.int64)
    va_all = np.concatenate(va_idx) if va_idx else np.empty((0,), dtype=np.int64)
    te_all = np.concatenate(te_idx) if te_idx else np.empty((0,), dtype=np.int64)

    return (
        df.iloc[tr_all].reset_index(drop=True),
        df.iloc[va_all].reset_index(drop=True),
        df.iloc[te_all].reset_index(drop=True),
    )


def build_sample_weights(
    y_scores: np.ndarray,
    rain_series: Optional[np.ndarray] = None,
    event_flags: Optional[np.ndarray] = None,
    threshold: float = 0.50,
    event_weight: float = 3.5,
) -> np.ndarray:
    """Upweights rare flood/landslide events and severe storm periods to counter class imbalance."""
    y_arr = np.asarray(y_scores, dtype=np.float32)
    weights = np.ones(len(y_arr), dtype=np.float32)
    weights[y_arr >= threshold] = event_weight
    weights[y_arr >= 0.75] = event_weight * 1.4

    if rain_series is not None:
        r_arr = np.asarray(rain_series, dtype=np.float32)
        weights[r_arr >= 25.0] = np.maximum(weights[r_arr >= 25.0], 2.5)
    if event_flags is not None:
        ev_arr = np.asarray(event_flags, dtype=np.float32)
        weights[ev_arr > 0.5] = np.maximum(weights[ev_arr > 0.5], event_weight * 1.5)
    return weights


def find_optimal_threshold(
    y_true_bin: np.ndarray,
    y_pred: np.ndarray,
    beta: float = 1.5,
    min_th: float = 0.25,
    max_th: float = 0.65,
) -> float:
    """Selects recall-tilted F-beta optimal threshold strictly on a validation split."""
    y_b = np.asarray(y_true_bin, dtype=int).ravel()
    y_p = np.asarray(y_pred, dtype=np.float64).ravel()
    if len(np.unique(y_b)) < 2:
        return 0.50
    best_th = 0.50
    best_score = -1.0
    b2 = beta ** 2
    for th in np.linspace(min_th, max_th, 41):
        pred_b = (y_p >= th).astype(int)
        prec, rec, _, _ = precision_recall_fscore_support(y_b, pred_b, average="binary", zero_division=0)
        denom = b2 * prec + rec
        f_beta = ((1.0 + b2) * prec * rec / denom) if denom > 0 else 0.0
        if f_beta > best_score:
            best_score = f_beta
            best_th = float(th)
    return round(best_th, 3)


def compute_regression_and_event_metrics(
    y_true_cont: np.ndarray,
    y_pred_cont: np.ndarray,
    threshold: float = 0.50,
    y_true_bin: Optional[np.ndarray] = None,
) -> Dict[str, float]:
    """
    Computes continuous regression metrics (RMSE, MAE, R2) alongside
    imbalance-aware disaster detection metrics (ROC-AUC, PR-AUC, Recall, Precision, F1, FAR).
    """
    y_true = np.asarray(y_true_cont, dtype=np.float64).ravel()
    y_pred = np.clip(np.asarray(y_pred_cont, dtype=np.float64).ravel(), 0.0, 1.0)

    rmse = float(np.sqrt(mean_squared_error(y_true, y_pred)))
    mae = float(mean_absolute_error(y_true, y_pred))
    r2 = float(r2_score(y_true, y_pred)) if np.var(y_true) > 1e-12 else 0.0

    y_bin = (
        np.asarray(y_true_bin, dtype=int).ravel()
        if y_true_bin is not None
        else (y_true >= threshold).astype(int)
    )
    pred_bin = (y_pred >= threshold).astype(int)

    precision, recall, f1, _ = precision_recall_fscore_support(
        y_bin, pred_bin, average="binary", zero_division=0
    )
    acc = float(np.mean(y_bin == pred_bin))

    # False Alarm Rate: FP / (FP + TN)
    far = 0.0
    if len(np.unique(y_bin)) > 1:
        tn, fp, fn, tp = confusion_matrix(y_bin, pred_bin, labels=[0, 1]).ravel()
        far = float(fp / max(1, fp + tn))
        roc_auc = float(roc_auc_score(y_bin, y_pred))
        pr_auc = float(average_precision_score(y_bin, y_pred))
    else:
        roc_auc = 0.0
        pr_auc = 0.0

    return {
        "rmse": round(rmse, 4),
        "mae": round(mae, 4),
        "r2": round(r2, 4),
        "roc_auc": round(roc_auc, 4),
        "pr_auc": round(pr_auc, 4),
        "precision": round(float(precision), 4),
        "recall": round(float(recall), 4),
        "f1": round(float(f1), 4),
        "false_alarm_rate": round(far, 4),
        "accuracy": round(acc, 4),
        "positive_rate": round(float(np.mean(y_bin)), 4),
    }


if TORCH_AVAILABLE:
    class WeightedHuberMSELoss(nn.Module):
        """
        Imbalance-aware loss combining SmoothL1 (Huber) and MSE,
        with per-sample weighting to penalize missed rare extreme storms.
        """
        def __init__(self, beta: float = 0.08, mse_alpha: float = 0.35):
            super().__init__()
            self.huber = nn.SmoothL1Loss(reduction="none", beta=beta)
            self.mse_alpha = mse_alpha

        def forward(
            self,
            preds: torch.Tensor,
            targets: torch.Tensor,
            sample_weights: Optional[torch.Tensor] = None,
        ) -> torch.Tensor:
            huber_elem = self.huber(preds, targets)
            mse_elem = (preds - targets) ** 2
            per_elem = (1.0 - self.mse_alpha) * huber_elem + self.mse_alpha * mse_elem
            per_sample = per_elem.mean(dim=-1)
            if sample_weights is not None:
                return (per_sample * sample_weights.view(-1)).mean()
            return per_sample.mean()
