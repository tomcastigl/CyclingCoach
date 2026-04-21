"""Workout-structure detection from Strava laps.

Laps on Tom's bike computer are the intended workout structure: work intervals
are manually triggered, rest/recovery laps between. This module classifies each
ride into one of: endurance, tempo, sweet_spot, threshold, vo2max, anaerobic,
mixed_intervals, or other — based on the lap IFs and durations.

Crucially, WORK laps are also the best source for FTP estimation (they
represent intentional sustained efforts), often cleaner than the mean-max-power
curve over raw continuous data.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

import numpy as np
import pandas as pd

from .strava_client import load_cached_laps


MIN_WORK_IF = 0.80          # below this a lap is "easy"
MIN_WORK_SECONDS = 60       # ignore sprint bumps shorter than this for structure
SPRINT_MAX_SECONDS = 45     # <=45s high IF counts as sprint/anaerobic
VO2_RANGE = (1.06, 1.20)
THRESHOLD_RANGE = (0.91, 1.05)
SWEET_SPOT_RANGE = (0.84, 0.94)
TEMPO_RANGE = (0.76, 0.90)


@dataclass
class Interval:
    index: int
    duration_s: int
    avg_power: float | None
    max_avg_power: float | None
    avg_hr: float | None
    IF: float | None     # vs FTP
    kind: str            # 'work' | 'rest' | 'warmup' | 'cooldown' | 'other'
    label: str           # 'vo2', 'threshold', 'sweet_spot', 'tempo', 'sprint', 'rest', 'endurance'


@dataclass
class WorkoutSummary:
    activity_id: int
    n_laps: int
    work_intervals: list[Interval] = field(default_factory=list)
    rest_intervals: list[Interval] = field(default_factory=list)
    total_work_seconds: int = 0
    workout_type: str = "unstructured"   # see module docstring
    # Best single work-lap (for FTP-ish reads).
    best_20min_work_w: float | None = None
    best_5min_work_w: float | None = None
    notes: str = ""


def _label(if_: float | None, duration_s: int) -> tuple[str, str]:
    """Return (kind, label) for a lap."""
    if if_ is None:
        return "other", "unknown"
    if if_ < MIN_WORK_IF:
        return "rest", "rest" if duration_s > 30 else "transition"
    if duration_s <= SPRINT_MAX_SECONDS and if_ > 1.30:
        return "work", "sprint"
    if VO2_RANGE[0] <= if_ <= VO2_RANGE[1] * 1.05:
        return "work", "vo2"
    if THRESHOLD_RANGE[0] <= if_ < VO2_RANGE[0]:
        return "work", "threshold"
    if SWEET_SPOT_RANGE[0] <= if_ < THRESHOLD_RANGE[0]:
        return "work", "sweet_spot"
    if TEMPO_RANGE[0] <= if_ < SWEET_SPOT_RANGE[0]:
        return "work", "tempo"
    if if_ > VO2_RANGE[1] * 1.05:
        return "work", "anaerobic"
    return "work", "tempo"


def classify_ride(activity_id: int, ftp: float) -> WorkoutSummary | None:
    laps = load_cached_laps(activity_id)
    if not laps:
        return None
    n = len(laps)
    work, rest = [], []
    for i, lap in enumerate(laps):
        dur = int(lap.get("moving_time") or lap.get("elapsed_time") or 0)
        avg_w = lap.get("average_watts")
        max_avg_w = lap.get("max_average_watts")
        avg_hr = lap.get("average_heartrate")
        if_ = (avg_w / ftp) if (avg_w and ftp > 0) else None
        kind, label = _label(if_, dur)
        # Heuristic: first lap of a session is often a warmup, last often a cooldown.
        if i == 0 and kind == "rest" and dur > 300:
            kind, label = "warmup", "warmup"
        if i == n - 1 and kind == "rest" and dur > 300:
            kind, label = "cooldown", "cooldown"
        iv = Interval(
            index=i,
            duration_s=dur,
            avg_power=float(avg_w) if avg_w is not None else None,
            max_avg_power=float(max_avg_w) if max_avg_w is not None else None,
            avg_hr=float(avg_hr) if avg_hr is not None else None,
            IF=if_,
            kind=kind,
            label=label,
        )
        if kind == "work":
            work.append(iv)
        elif kind == "rest":
            rest.append(iv)

    work = [w for w in work if w.duration_s >= MIN_WORK_SECONDS]
    total_work = sum(w.duration_s for w in work)

    # Best work-lap powers at target durations (for FTP / CP reads).
    def best_above(duration_s: int) -> float | None:
        pool = [w.avg_power for w in work if w.duration_s >= duration_s and w.avg_power]
        return max(pool) if pool else None

    summary = WorkoutSummary(
        activity_id=activity_id,
        n_laps=n,
        work_intervals=work,
        rest_intervals=rest,
        total_work_seconds=total_work,
        best_20min_work_w=best_above(1100),   # 18+ min counts as "20-ish"
        best_5min_work_w=best_above(270),
    )
    summary.workout_type = _workout_type(summary)
    return summary


def _workout_type(s: WorkoutSummary) -> str:
    if not s.work_intervals:
        return "endurance"
    labels = [w.label for w in s.work_intervals]
    # Majority label among work intervals
    label_counts = {l: labels.count(l) for l in set(labels)}
    top_label = max(label_counts, key=label_counts.get)
    total = len(labels)
    fraction = label_counts[top_label] / total
    if fraction < 0.55:
        return "mixed_intervals"
    mapping = {
        "vo2": "vo2max",
        "threshold": "threshold",
        "sweet_spot": "sweet_spot",
        "tempo": "tempo",
        "sprint": "anaerobic",
        "anaerobic": "anaerobic",
    }
    return mapping.get(top_label, "other")


def classify_all(activities: list[dict], ftp: float) -> pd.DataFrame:
    """Classify every cached ride. Returns one row per ride with workout info."""
    rows = []
    for a in activities:
        if a.get("type") not in {"Ride", "VirtualRide", "GravelRide", "MountainBikeRide"}:
            continue
        summary = classify_ride(int(a["id"]), ftp)
        if summary is None:
            rows.append({
                "activity_id": int(a["id"]),
                "name": a.get("name"),
                "date": pd.to_datetime(a.get("start_date_local")),
                "workout_type": "unknown_no_laps",
                "n_work_intervals": 0,
                "total_work_min": 0.0,
                "best_20min_work_w": None,
                "best_5min_work_w": None,
                "interval_labels": "",
            })
            continue
        rows.append({
            "activity_id": summary.activity_id,
            "name": a.get("name"),
            "date": pd.to_datetime(a.get("start_date_local")),
            "workout_type": summary.workout_type,
            "n_work_intervals": len(summary.work_intervals),
            "total_work_min": summary.total_work_seconds / 60.0,
            "best_20min_work_w": summary.best_20min_work_w,
            "best_5min_work_w": summary.best_5min_work_w,
            "interval_labels": ",".join(w.label for w in summary.work_intervals),
        })
    return pd.DataFrame(rows).sort_values("date").reset_index(drop=True)


def ftp_from_work_laps(workouts_df: pd.DataFrame) -> dict:
    """Estimate FTP from the best ~20 min work-lap in the dataset."""
    out = {"ftp": None, "method": None, "detail": {}}
    best_20 = workouts_df["best_20min_work_w"].dropna()
    best_5 = workouts_df["best_5min_work_w"].dropna()
    if not best_20.empty:
        b = float(best_20.max())
        out["ftp"] = round(b * 0.95)
        out["method"] = "0.95 × best 18+ min work-lap"
        out["detail"] = {"best_work_lap_w": round(b, 1)}
        return out
    if not best_5.empty:
        b = float(best_5.max())
        out["ftp"] = round(b * 0.88)
        out["method"] = "0.88 × best 5-min work-lap (rough)"
        out["detail"] = {"best_5min_work_w": round(b, 1)}
    return out
