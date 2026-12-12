"""
VIGIL-FLOOD: Event-Level Flood Detection Evaluation Module (Step 7)
Groups consecutive positive observations into discrete storm/flood episodes rather than
treating correlated hourly observations as independent events.

Metrics reported:
  - Actual episodes, Detected episodes, Missed episodes
  - Event-level Recall & Event-level Precision
  - Duplicate detections (multiple alarm bursts on one true episode)
  - False alarm episodes & False alarms per 1,000 monitoring steps (and per basin-year)
  - Pre-onset / onset detection lead time statistics (steps)
"""

import json
from pathlib import Path
from typing import Dict, Any, List, Optional, Sequence, Tuple
import numpy as np


def extract_episodes(
    binary_mask: Sequence[int],
    max_gap_steps: int = 1,
    min_separation_steps: int = 6,
) -> List[Tuple[int, int]]:
    """
    Groups binary positive flags into discrete contiguous episodes [start_idx, end_idx].
    Bridges transient gaps <= max_gap_steps (or separation < min_separation_steps)
    inside the same physical storm sequence.
    """
    mask = np.asarray(binary_mask, dtype=int).ravel()
    pos_indices = np.where(mask == 1)[0]
    if len(pos_indices) == 0:
        return []

    gap_limit = max(int(max_gap_steps), int(min_separation_steps) - 1)
    episodes: List[Tuple[int, int]] = []
    cur_start = int(pos_indices[0])
    cur_end = int(pos_indices[0])

    for idx in pos_indices[1:]:
        idx_i = int(idx)
        if idx_i - cur_end - 1 <= gap_limit:
            cur_end = idx_i
        else:
            episodes.append((cur_start, cur_end))
            cur_start = idx_i
            cur_end = idx_i
    episodes.append((cur_start, cur_end))
    return episodes


def evaluate_event_level_detection(
    y_true_bin: Sequence[int],
    y_pred_prob: Sequence[float],
    threshold: float = 0.50,
    group_ids: Optional[Sequence[Any]] = None,
    max_gap_steps: int = 1,
    min_separation_steps: int = 6,
    lead_lookback_steps: int = 6,
    steps_per_year: int = 8760,
) -> Dict[str, Any]:
    """
    Evaluates episode-level flood detection within each basin/station independently
    to avoid merging episodes across separate catchments.
    """
    y_true = np.asarray(y_true_bin, dtype=int).ravel()
    y_prob = np.asarray(y_pred_prob, dtype=np.float64).ravel()
    y_pred = (y_prob >= threshold).astype(int)
    n_total = len(y_true)

    if n_total == 0:
        return {
            "actual_events": 0,
            "detected_events": 0,
            "missed_events": 0,
            "event_recall": 0.0,
            "event_precision": 0.0,
            "duplicate_detections": 0,
            "false_alarm_episodes": 0,
            "false_alarms_per_1000_steps": 0.0,
            "false_alarms_per_basin_year": 0.0,
            "lead_time_steps": {"count": 0, "mean": 0.0, "median": 0.0, "p90": 0.0},
            "per_group": [],
        }

    if group_ids is None:
        groups = np.array(["ALL"] * n_total)
    else:
        groups = np.asarray(group_ids)

    total_actual = 0
    total_detected = 0
    total_missed = 0
    total_pred_episodes = 0
    total_duplicates = 0
    total_false_alarms = 0
    lead_times: List[int] = []
    per_group_summary: List[Dict[str, Any]] = []

    # Preserve group order deterministically
    unique_groups = list(dict.fromkeys(groups.tolist()))
    for gid in unique_groups:
        g_idx = np.where(groups == gid)[0]
        gt = y_true[g_idx]
        gp = y_pred[g_idx]

        true_eps = extract_episodes(gt, max_gap_steps=max_gap_steps, min_separation_steps=min_separation_steps)
        pred_eps = extract_episodes(gp, max_gap_steps=max_gap_steps, min_separation_steps=max(1, min_separation_steps // 2))

        matched_true = set()
        matched_pred = set()
        group_dups = 0
        group_leads: List[int] = []

        for t_i, (ts, te) in enumerate(true_eps):
            search_start = max(0, ts - lead_lookback_steps)
            matching_preds = [
                (p_i, ps, pe)
                for p_i, (ps, pe) in enumerate(pred_eps)
                if pe >= search_start and ps <= te
            ]
            if matching_preds:
                matched_true.add(t_i)
                # Earliest matching alarm onset defines detection lead time
                first_ps = min(ps for _, ps, _ in matching_preds)
                # Clamp negative lead to 0? No: keep exact offset (positive=pre-onset early warning, negative=after onset)
                lead = int(ts - first_ps)
                group_leads.append(lead)
                lead_times.append(lead)
                if len(matching_preds) > 1:
                    group_dups += len(matching_preds) - 1
                for p_i, _, _ in matching_preds:
                    matched_pred.add(p_i)

        false_alarms = len(pred_eps) - len(matched_pred)
        missed = len(true_eps) - len(matched_true)

        total_actual += len(true_eps)
        total_detected += len(matched_true)
        total_missed += missed
        total_pred_episodes += len(pred_eps)
        total_duplicates += group_dups
        total_false_alarms += false_alarms

        per_group_summary.append({
            "group": str(gid),
            "steps": int(len(g_idx)),
            "actual_events": int(len(true_eps)),
            "detected_events": int(len(matched_true)),
            "missed_events": int(missed),
            "false_alarm_episodes": int(false_alarms),
            "duplicate_detections": int(group_dups),
        })

    event_recall = float(total_detected / max(1, total_actual)) if total_actual > 0 else 0.0
    matched_pred_total = total_pred_episodes - total_false_alarms
    event_precision = float(matched_pred_total / max(1, total_pred_episodes)) if total_pred_episodes > 0 else 0.0
    fa_per_1000 = float(total_false_alarms / max(1, n_total) * 1000.0)
    fa_per_year = float(total_false_alarms / max(1e-6, n_total / float(steps_per_year)))

    if lead_times:
        lt_arr = np.asarray(lead_times, dtype=np.float64)
        lt_stats = {
            "count": int(len(lt_arr)),
            "mean": round(float(np.mean(lt_arr)), 2),
            "median": round(float(np.median(lt_arr)), 2),
            "p90": round(float(np.quantile(lt_arr, 0.90)), 2),
            "early_onset_count": int(np.sum(lt_arr > 0)),
        }
    else:
        lt_stats = {"count": 0, "mean": 0.0, "median": 0.0, "p90": 0.0, "early_onset_count": 0}

    return {
        "threshold": float(threshold),
        "config": {
            "max_gap_steps": int(max_gap_steps),
            "min_separation_steps": int(min_separation_steps),
            "lead_lookback_steps": int(lead_lookback_steps),
            "steps_per_year": int(steps_per_year),
        },
        "total_monitoring_steps": int(n_total),
        "actual_events": int(total_actual),
        "detected_events": int(total_detected),
        "missed_events": int(total_missed),
        "predicted_episodes": int(total_pred_episodes),
        "duplicate_detections": int(total_duplicates),
        "false_alarm_episodes": int(total_false_alarms),
        "event_recall": round(event_recall, 4),
        "event_precision": round(event_precision, 4),
        "false_alarms_per_1000_steps": round(fa_per_1000, 4),
        "false_alarms_per_basin_year": round(fa_per_year, 2),
        "lead_time_steps": lt_stats,
        "per_group": per_group_summary,
    }


def write_event_evaluation_report(
    reports: Dict[str, Dict[str, Any]],
    json_path: Path,
    md_path: Path,
) -> None:
    """Persists event-level evaluation summaries in JSON and Markdown formats."""
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(reports, f, indent=2)

    lines = [
        "# VigilFlood — Event-Level Flood Detection Evaluation Report",
        "",
        "> **Methodology:** Consecutive positive flood hours/days are grouped per catchment into discrete episodes (preventing correlated sequence hours from inflating detection counts).",
        "",
        "| Model | Threshold | Actual Events | Detected | Missed | Event Recall | Event Precision | Duplicate Bursts | False Alarm Episodes | FA / 1000 Steps | Mean Lead (Steps) |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, r in reports.items():
        lt = r.get("lead_time_steps", {})
        lines.append(
            f"| {name} | {r.get('threshold', 0.5):.2f} | {r.get('actual_events', 0)} | {r.get('detected_events', 0)} "
            f"| {r.get('missed_events', 0)} | {r.get('event_recall', 0):.3f} | {r.get('event_precision', 0):.3f} "
            f"| {r.get('duplicate_detections', 0)} | {r.get('false_alarm_episodes', 0)} "
            f"| {r.get('false_alarms_per_1000_steps', 0):.2f} | {lt.get('mean', 0.0):.2f} |"
        )
    lines.append("")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
