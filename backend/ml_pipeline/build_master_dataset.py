"""
VIGIL-FLOOD: Master Dataset Harmonizer (Phase 3 Upgrade)
Merges:
  1. Himalayan hydrology & weather (CORRECTED_2023_2026_NEPAL_FLOOD_WEATHER_KAGGLE.csv)
  2. Full-scan Indian ground-truth flood labels (rainfall_with_correct_flood_labels.csv)
     with true contiguous 3d/7d rolling windows and state/district terrain elevation priors
  3. Verified historical Uttarakhand flood & NASA Global Landslide Catalog event matches
  4. Daily aggregated 26-village Open-Meteo + GloFAS records (if available)
"""

import os
import sys
import json
from pathlib import Path
from typing import Dict, Any, List
import pandas as pd
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.ml_pipeline.pipeline_utils import (
    HILLY_PRIORITY_STATES,
    estimate_state_elevation_m,
    load_historical_disaster_events,
    match_historical_event_flags,
)


def _process_himalayan_dhm(nepal_csv: Path) -> List[Dict[str, Any]]:
    """Extracts sequential Himalayan river-basin records from Nepal DHM dataset."""
    if not nepal_csv.exists():
        return []

    print(f"[*] Processing Himalayan time-series from: {nepal_csv}")
    df = pd.read_csv(nepal_csv, encoding="utf-8", on_bad_lines="skip")
    df.columns = [c.replace("\ufeff", "").strip() for c in df.columns]
    df["timestamp"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["timestamp"]).sort_values("timestamp")

    out_records: List[Dict[str, Any]] = []
    for loc, grp in df.groupby("location"):
        grp = grp.sort_values("timestamp").reset_index(drop=True)
        grp["rain_rolling_3d"] = grp["precipitation_mm"].rolling(3, min_periods=1).sum()
        grp["rain_rolling_7d"] = grp["precipitation_mm"].rolling(7, min_periods=1).sum()

        q85 = float(grp["river_discharge_m3s"].quantile(0.85))
        q95 = max(1.0, float(grp["river_discharge_m3s"].quantile(0.95)))

        grp["flood_label"] = (
            (grp["river_discharge_m3s"] >= q85)
            & (
                (grp["precipitation_mm"] > 22.0)
                | (grp["rain_rolling_3d"] > 55.0)
                | (grp["soil_moisture_0_100cm_m3m3"] > 0.32)
            )
        ).astype(int)

        norm_q = np.clip(grp["river_discharge_m3s"] / (q95 + 1e-5), 0.0, 1.0)
        norm_r = np.clip(grp["rain_rolling_3d"] / 150.0, 0.0, 1.0)
        norm_s = np.clip(grp["soil_moisture_0_100cm_m3m3"] / 0.45, 0.0, 1.0)
        elev_norm = np.clip(grp["elevation_m"] / 3000.0, 0.0, 1.0)

        grp["flood_risk_score"] = np.clip(0.45 * norm_q + 0.35 * norm_r + 0.20 * norm_s, 0.0, 1.0)
        grp["landslide_risk_score"] = np.clip(0.40 * norm_r + 0.35 * norm_s + 0.25 * elev_norm, 0.0, 1.0)

        for _, r in grp.iterrows():
            out_records.append({
                "timestamp": r["timestamp"].strftime("%Y-%m-%d %H:%M:%S"),
                "station_id": str(loc),
                "basin_name": str(r.get("basin", "Himalayan_Basin")),
                "elevation_m": float(r.get("elevation_m", 1500.0)),
                "precipitation_mm": float(r.get("precipitation_mm", 0.0)),
                "rain_3d_sum_mm": float(r.get("rain_rolling_3d", 0.0)),
                "rain_7d_sum_mm": float(r.get("rain_rolling_7d", 0.0)),
                "soil_moisture": float(r.get("soil_moisture_0_100cm_m3m3", 0.25)),
                "relative_humidity_pct": float(r.get("relative_humidity_mean_pct", 70.0)),
                "temperature_c": float(r.get("temperature_mean_c", 15.0)),
                "river_discharge_m3s": float(r.get("river_discharge_m3s", 1.0)),
                "flood_label": int(r["flood_label"]),
                "flood_risk_score": round(float(r["flood_risk_score"]), 4),
                "landslide_risk_score": round(float(r["landslide_risk_score"]), 4),
                "source": "HIMALAYAN_DHM_SERIES",
            })

    print(f"    [+] Extracted {len(out_records):,} Himalayan sequential records.")
    return out_records


def _process_indian_ground_truth_contiguous(labels_csv: Path, events_df: pd.DataFrame) -> List[Dict[str, Any]]:
    """
    Scans the full 1.62M Indian flood label dataset without early Kerala-only truncation.
    Extracts contiguous multi-day sequences for hilly priority states & flood-affected districts
    so 3d/7d rolling rainfall and Antecedent Precipitation Index (API) are genuinely sequential.
    """
    if not labels_csv.exists():
        return []

    print(f"[*] Full-scanning Indian ground-truth labels from: {labels_csv}...")
    hilly_chunks: List[pd.DataFrame] = []
    other_flood_stations: set = set()

    # Pass 1: Read hilly/monsoon-priority states completely + identify flood-heavy districts elsewhere
    for chunk in pd.read_csv(labels_csv, chunksize=200000, encoding="utf-8", on_bad_lines="skip"):
        chunk.columns = [c.strip() for c in chunk.columns]
        state_low = chunk["STATE"].astype(str).str.strip().str.lower()
        hilly_mask = state_low.isin(HILLY_PRIORITY_STATES)
        if hilly_mask.any():
            hilly_chunks.append(chunk[hilly_mask])

        f_rows = chunk[(~hilly_mask) & (chunk["FLOOD"] == 1)]
        if not f_rows.empty:
            for d, s in zip(f_rows["DISTRICT"].astype(str), f_rows["STATE"].astype(str)):
                if len(other_flood_stations) < 35:
                    other_flood_stations.add((d.strip(), s.strip()))

    # Pass 2: Pull recent multi-year windows (2000+) for sampled national flood-prone stations
    national_chunks: List[pd.DataFrame] = []
    if other_flood_stations:
        for chunk in pd.read_csv(labels_csv, chunksize=200000, encoding="utf-8", on_bad_lines="skip"):
            chunk.columns = [c.strip() for c in chunk.columns]
            pairs = list(zip(chunk["DISTRICT"].astype(str).str.strip(), chunk["STATE"].astype(str).str.strip()))
            mask = pd.Series([p in other_flood_stations for p in pairs], index=chunk.index)
            if mask.any():
                sub = chunk[mask]
                sub = sub[sub["TIME"].astype(str) >= "2000-01-01"]
                if not sub.empty:
                    national_chunks.append(sub)

    df_all = pd.concat(hilly_chunks + national_chunks, ignore_index=True) if (hilly_chunks or national_chunks) else pd.DataFrame()
    if df_all.empty:
        return []

    df_all["ts"] = pd.to_datetime(df_all["TIME"], errors="coerce")
    for col in ("RAINFALL", "FLOOD", "LATITUDE", "LONGITUDE"):
        df_all[col] = pd.to_numeric(df_all[col], errors="coerce")
    df_all = df_all.dropna(subset=["ts", "RAINFALL", "FLOOD", "LATITUDE", "LONGITUDE"])
    # Retain post-1995 records for balanced modern climatology and manageable sequence volume
    df_all = df_all[df_all["ts"] >= "1995-01-01"].copy()

    # Representative spatial grid per (DISTRICT, STATE): keep median/nearest grid point per district
    df_all["station_id"] = df_all["DISTRICT"].astype(str).str.strip() + "_" + df_all["STATE"].astype(str).str.strip()
    df_daily = (
        df_all.groupby(["station_id", "DISTRICT", "STATE", "ts"], as_index=False)
        .agg({"RAINFALL": "mean", "FLOOD": "max", "LATITUDE": "mean", "LONGITUDE": "mean"})
    )

    # Keep districts that experienced at least 1 flood event OR are in core Himalayan states (HP/UK/Sikkim/J&K/Kerala)
    core_mountain_states = {"himachal pradesh", "uttarakhand", "jammu and kashmir", "jammu & kashmir", "sikkim", "kerala"}
    station_stats = df_daily.groupby("station_id")["FLOOD"].sum()
    valid_stations = set(station_stats[station_stats > 0].index)
    for st_id, grp in df_daily.groupby("station_id"):
        if str(grp["STATE"].iloc[0]).strip().lower() in core_mountain_states:
            valid_stations.add(st_id)

    df_daily = df_daily[df_daily["station_id"].isin(valid_stations)].copy()

    station_dfs: List[pd.DataFrame] = []
    # Keep top 45 flood-active / core-mountain districts for rich regional diversity & fast CPU training
    station_rank = (
        df_daily.groupby("station_id")
        .agg(floods=("FLOOD", "sum"), state=("STATE", "first"))
        .reset_index()
    )
    station_rank["is_core"] = station_rank["state"].astype(str).str.strip().str.lower().isin(core_mountain_states).astype(int)
    station_rank = station_rank.sort_values(by=["is_core", "floods"], ascending=[False, False]).head(45)
    selected_stations = set(station_rank["station_id"])
    df_daily = df_daily[df_daily["station_id"].isin(selected_stations)].copy()

    for st_id, grp in df_daily.groupby("station_id"):
        grp = grp.sort_values("ts").reset_index(drop=True)
        # Keep recent 5-year contiguous span (~1825 days) per district so sequences remain dense and fast
        if len(grp) > 1825:
            grp = grp.tail(1825).reset_index(drop=True)

        dist = str(grp["DISTRICT"].iloc[0]).strip()
        state = str(grp["STATE"].iloc[0]).strip()
        lat = float(grp["LATITUDE"].iloc[0])
        lng = float(grp["LONGITUDE"].iloc[0])
        elev_m = float(estimate_state_elevation_m(state, dist))

        rain = grp["RAINFALL"].astype(float).clip(lower=0.0).to_numpy()
        rain_s = pd.Series(rain)
        rain_3d = rain_s.rolling(3, min_periods=1).sum().to_numpy()
        rain_7d = rain_s.rolling(7, min_periods=1).sum().to_numpy()

        # Exponentially decayed Antecedent Precipitation Index (API) -> realistic soil moisture proxy
        api = rain_s.ewm(alpha=0.22, adjust=False).mean().to_numpy()
        soil_m3 = np.clip(0.16 + (api / 65.0) * 0.30, 0.14, 0.48)

        # Match historical Uttarakhand/NASA landslide catalog events
        hist_flags = match_historical_event_flags(
            dates=grp["ts"], lat=lat, lng=lng, state_name=state, events_df=events_df
        )
        flood_flag = np.maximum(grp["FLOOD"].astype(int).to_numpy(), ((hist_flags == 1) & (rain_3d > 30.0)).astype(int))

        relief_factor = float(np.clip(elev_m / 2500.0, 0.15, 1.0))
        discharge = np.clip(1.0 + (rain_3d / 18.0) * (2.5 + 3.0 * relief_factor) + soil_m3 * 4.0, 0.5, 85.0)
        humidity = np.clip(52.0 + (rain_3d / 80.0) * 42.0, 40.0, 98.0)
        temp_c = np.clip(24.0 - (elev_m / 1000.0) * 5.2 - np.where(rain > 10.0, 2.5, 0.0), 2.0, 34.0)

        norm_r3 = np.clip(rain_3d / 160.0, 0.0, 1.0)
        norm_r7 = np.clip(rain_7d / 280.0, 0.0, 1.0)
        norm_soil = np.clip((soil_m3 - 0.15) / 0.33, 0.0, 1.0)

        continuous_ff = np.clip(0.35 * norm_r3 + 0.25 * norm_soil + 0.15 * norm_r7 + 0.25 * flood_flag, 0.01, 0.98)
        continuous_ff = np.where(flood_flag == 1, np.maximum(continuous_ff, 0.72), np.minimum(continuous_ff, 0.58))
        continuous_ls = np.clip(0.35 * norm_r3 + 0.35 * norm_soil + 0.20 * relief_factor + 0.10 * hist_flags, 0.01, 0.98)

        station_dfs.append(pd.DataFrame({
            "timestamp": grp["ts"].dt.strftime("%Y-%m-%d %H:%M:%S"),
            "station_id": st_id,
            "basin_name": f"{state}_Catchment",
            "elevation_m": round(elev_m, 1),
            "precipitation_mm": np.round(rain, 2),
            "rain_3d_sum_mm": np.round(rain_3d, 2),
            "rain_7d_sum_mm": np.round(rain_7d, 2),
            "soil_moisture": np.round(soil_m3, 4),
            "relative_humidity_pct": np.round(humidity, 1),
            "temperature_c": np.round(temp_c, 1),
            "river_discharge_m3s": np.round(discharge, 2),
            "flood_label": flood_flag.astype(int),
            "flood_risk_score": np.round(continuous_ff, 4),
            "landslide_risk_score": np.round(continuous_ls, 4),
            "source": "INDIAN_CONTIGUOUS_GROUND_TRUTH",
        }))

    if not station_dfs:
        return []

    df_out = pd.concat(station_dfs, ignore_index=True)
    print(f"    [+] Extracted {len(df_out):,} contiguous Indian daily records across {df_out['station_id'].nunique()} districts.")
    return df_out.to_dict("records")


def _process_pilot_daily_from_hourly(hourly_csv: Path) -> List[Dict[str, Any]]:
    """Aggregates real 26-village hourly Open-Meteo + GloFAS data into daily sequences."""
    if not hourly_csv.exists():
        return []

    print(f"[*] Integrating daily pilot catchment telemetry from: {hourly_csv}")
    df = pd.read_csv(hourly_csv, encoding="utf-8", on_bad_lines="skip")
    if df.empty or "time" not in df.columns:
        return []

    df["ts"] = pd.to_datetime(df["time"], errors="coerce").dt.normalize()
    df = df.dropna(subset=["ts"])
    q_col = "river_discharge_m3s" if "river_discharge_m3s" in df.columns else "water_level_m"
    ff_score_col = "flash_flood_score" if "flash_flood_score" in df.columns else "flood_risk_score"
    ls_score_col = "landslide_score" if "landslide_score" in df.columns else "landslide_risk_score"
    if "flash_flood_label" not in df.columns:
        df["flash_flood_label"] = (pd.to_numeric(df[ff_score_col], errors="coerce").fillna(0.0) >= 0.55).astype(int)

    daily = (
        df.groupby(["basin_name", "ts"], as_index=False)
        .agg({
            "elevation_m": "first",
            "precipitation": "sum",
            "soil_moisture_raw": "mean",
            "relative_humidity": "mean",
            "temperature_2m": "mean",
            q_col: "max",
            "flash_flood_label": "max",
            ff_score_col: "max",
            ls_score_col: "max",
        })
    )

    out_records: List[Dict[str, Any]] = []
    for basin, grp in daily.groupby("basin_name"):
        grp = grp.sort_values("ts").reset_index(drop=True)
        r3 = grp["precipitation"].rolling(3, min_periods=1).sum()
        r7 = grp["precipitation"].rolling(7, min_periods=1).sum()
        for i, row in grp.iterrows():
            out_records.append({
                "timestamp": row["ts"].strftime("%Y-%m-%d %H:%M:%S"),
                "station_id": f"PILOT_{basin}",
                "basin_name": str(basin),
                "elevation_m": round(float(row["elevation_m"]), 1),
                "precipitation_mm": round(float(row["precipitation"]), 2),
                "rain_3d_sum_mm": round(float(r3.iloc[i]), 2),
                "rain_7d_sum_mm": round(float(r7.iloc[i]), 2),
                "soil_moisture": round(float(row["soil_moisture_raw"]), 4),
                "relative_humidity_pct": round(float(row["relative_humidity"]), 1),
                "temperature_c": round(float(row["temperature_2m"]), 1),
                "river_discharge_m3s": round(float(row[q_col]), 2),
                "flood_label": int(row["flash_flood_label"]),
                "flood_risk_score": round(float(row[ff_score_col]), 4),
                "landslide_risk_score": round(float(row[ls_score_col]), 4),
                "source": "PILOT_OPENMETEO_GLOFAS_DAILY",
            })

    print(f"    [+] Integrated {len(out_records):,} daily pilot records across {daily['basin_name'].nunique()} basins.")
    return out_records


def build_master_dataset() -> Path:
    print("=" * 72)
    print("[*] VIGIL-FLOOD (PHASE 3): BUILDING UNIFIED HIMALAYAN MASTER DATASET")
    print("=" * 72)

    nepal_csv = PROJECT_ROOT / "kaggle" / "dataset" / "CORRECTED_2023_2026_NEPAL_FLOOD_WEATHER_KAGGLE.csv"
    if not nepal_csv.exists():
        nepal_csv = PROJECT_ROOT / "kaggle" / "dataset" / "nepal_flood_weather_dataset_kaggle_2023_2026.csv"

    labels_csv = PROJECT_ROOT / "kaggle" / "dataset" / "rainfall_with_correct_flood_labels.csv"
    hourly_pilot_csv = PROJECT_ROOT / "backend" / "data" / "real_multisource_training_data.csv"

    output_dir = PROJECT_ROOT / "backend" / "data"
    output_dir.mkdir(parents=True, exist_ok=True)
    master_output_path = output_dir / "himalayan_timeseries_master.csv"

    events_df = load_historical_disaster_events(PROJECT_ROOT)
    print(f"[*] Historical event registry loaded: {len(events_df):,} records.")

    records: List[Dict[str, Any]] = []
    records.extend(_process_himalayan_dhm(nepal_csv))
    records.extend(_process_indian_ground_truth_contiguous(labels_csv, events_df))
    records.extend(_process_pilot_daily_from_hourly(hourly_pilot_csv))

    master_df = pd.DataFrame(records).dropna()
    master_df = master_df.sort_values(by=["station_id", "timestamp"]).reset_index(drop=True)
    master_df.to_csv(master_output_path, index=False)

    manifest = {
        "total_rows": int(len(master_df)),
        "unique_stations": int(master_df["station_id"].nunique()),
        "unique_basins": int(master_df["basin_name"].nunique()),
        "flood_events": int(master_df["flood_label"].sum()),
        "flood_event_rate": round(float(master_df["flood_label"].mean()), 4),
        "sources": {k: int(v) for k, v in master_df["source"].value_counts().to_dict().items()},
        "date_range": [str(master_df["timestamp"].min()), str(master_df["timestamp"].max())],
    }
    manifest_path = output_dir / "dataset_manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    print(f"\n[SUCCESS] Master Dataset saved to: {master_output_path}")
    print(f"   • Total Rows:         {manifest['total_rows']:,}")
    print(f"   • Unique Stations:    {manifest['unique_stations']:,}")
    print(f"   • Total Flood Events: {manifest['flood_events']:,} ({manifest['flood_event_rate']:.2%})")
    print(f"   • Sources Breakdown:  {manifest['sources']}")
    print(f"   • Manifest Saved:     {manifest_path}")
    print("=" * 72)
    return master_output_path


if __name__ == "__main__":
    build_master_dataset()
