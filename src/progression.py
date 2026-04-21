"""Aggregate per-ride metrics into progression series (weekly + CTL/ATL/TSB)."""
from __future__ import annotations

from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

from .config import AthleteConfig
from .metrics import (
    RideMetrics,
    STANDARD_DURATIONS_S,
    aggregate_mmp,
    compute_ride_metrics,
    estimate_ftp_from_mmp,
)
from .strava_client import (
    load_cached_activities,
    load_cached_streams,
)


RIDE_TYPES = {"Ride", "VirtualRide", "GravelRide", "MountainBikeRide", "EBikeRide"}


def build_ride_frame(cfg: AthleteConfig) -> tuple[pd.DataFrame, list[RideMetrics]]:
    """Compute RideMetrics for every cached ride and return a DataFrame."""
    activities = load_cached_activities()
    rides = [a for a in activities if a.get("type") in RIDE_TYPES]
    per_ride: list[RideMetrics] = []
    for a in rides:
        streams = load_cached_streams(int(a["id"]))
        m = compute_ride_metrics(
            a, streams,
            ftp=cfg.ftp, lthr=cfg.lthr, resting_hr=cfg.resting_hr,
            power_zones=cfg.power_zones, hr_zones=cfg.hr_zones,
        )
        per_ride.append(m)

    if not per_ride:
        return pd.DataFrame(), per_ride

    rows = []
    for m in per_ride:
        row = {
            "activity_id": m.activity_id,
            "date": pd.to_datetime(m.start).normalize(),
            "datetime": m.start,
            "duration_s": m.duration_s,
            "duration_h": m.duration_s / 3600.0,
            "distance_km": m.distance_m / 1000.0,
            "elevation_m": m.elevation_m,
            "has_power": m.has_power,
            "has_hr": m.has_hr,
            "avg_power": m.avg_power,
            "NP": m.np,
            "IF": m.IF,
            "TSS": m.tss,
            "avg_hr": m.avg_hr,
            "max_hr": m.max_hr,
        }
        for d in STANDARD_DURATIONS_S:
            row[f"mmp_{d}"] = m.mmp.get(d)
        for k, v in m.power_zone_seconds.items():
            row[f"pz_{k.split()[0]}_s"] = v
        for k, v in m.hr_zone_seconds.items():
            row[f"hz_{k.split()[0]}_s"] = v
        rows.append(row)
    df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
    return df, per_ride


def weekly_summary(rides: pd.DataFrame) -> pd.DataFrame:
    if rides.empty:
        return rides
    r = rides.copy()
    r["week"] = r["date"].dt.to_period("W-MON").dt.start_time
    g = r.groupby("week").agg(
        rides=("activity_id", "count"),
        hours=("duration_h", "sum"),
        km=("distance_km", "sum"),
        elev_m=("elevation_m", "sum"),
        TSS=("TSS", "sum"),
        avg_IF=("IF", "mean"),
        avg_hr=("avg_hr", "mean"),
    ).reset_index()
    return g


def daily_tss(rides: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
    idx = pd.date_range(start=start.normalize(), end=end.normalize(), freq="D")
    if rides.empty:
        return pd.Series(0.0, index=idx, name="TSS")
    grouped = rides.groupby(rides["date"].dt.normalize())["TSS"].sum().fillna(0.0)
    return grouped.reindex(idx, fill_value=0.0).rename("TSS")


def ctl_atl_tsb(daily: pd.Series, ctl_days: int = 42, atl_days: int = 7) -> pd.DataFrame:
    """Exponentially-weighted CTL (fitness), ATL (fatigue), TSB (form)."""
    ctl = daily.ewm(alpha=1 / ctl_days, adjust=False).mean()
    atl = daily.ewm(alpha=1 / atl_days, adjust=False).mean()
    tsb = ctl.shift(1).fillna(0) - atl.shift(1).fillna(0)
    return pd.DataFrame({"TSS": daily, "CTL": ctl, "ATL": atl, "TSB": tsb})


def monthly_mmp(rides_raw: list[dict], cfg: AthleteConfig) -> pd.DataFrame:
    """Aggregate the MMP curve per calendar month from cached streams."""
    by_month: dict[str, list[dict[int, float]]] = {}
    for a in rides_raw:
        if a.get("type") not in RIDE_TYPES:
            continue
        streams = load_cached_streams(int(a["id"]))
        m = compute_ride_metrics(
            a, streams, ftp=cfg.ftp, lthr=cfg.lthr, resting_hr=cfg.resting_hr,
            power_zones=cfg.power_zones, hr_zones=cfg.hr_zones,
        )
        if not m.mmp:
            continue
        key = pd.to_datetime(a["start_date_local"]).strftime("%Y-%m")
        by_month.setdefault(key, []).append(m.mmp)
    rows = []
    for month, lst in sorted(by_month.items()):
        agg = aggregate_mmp(lst)
        row = {"month": month}
        for d in STANDARD_DURATIONS_S:
            row[f"mmp_{d}"] = agg.get(d)
        rows.append(row)
    return pd.DataFrame(rows)


def season_mmp(rides_df: pd.DataFrame) -> dict[int, float]:
    """Best MMP across all rides, from per-ride columns."""
    if rides_df.empty:
        return {}
    out = {}
    for d in STANDARD_DURATIONS_S:
        col = f"mmp_{d}"
        if col in rides_df:
            v = rides_df[col].max(skipna=True)
            if pd.notna(v):
                out[d] = float(v)
    return out


def summarize(cfg: AthleteConfig) -> dict:
    rides_df, per_ride = build_ride_frame(cfg)
    if rides_df.empty:
        return {"rides": 0}
    start = rides_df["date"].min()
    end = pd.Timestamp(date.today())
    daily = daily_tss(rides_df, start, end)
    load = ctl_atl_tsb(daily)
    weekly = weekly_summary(rides_df)
    mmp_all = season_mmp(rides_df)
    ftp_est = estimate_ftp_from_mmp(mmp_all)

    # year splits for 2025 / 2026
    rides_df["year"] = rides_df["date"].dt.year
    per_year = rides_df.groupby("year").agg(
        rides=("activity_id", "count"),
        hours=("duration_h", "sum"),
        km=("distance_km", "sum"),
        elev_m=("elevation_m", "sum"),
        TSS=("TSS", "sum"),
    ).to_dict(orient="index")

    return {
        "rides": len(rides_df),
        "date_range": (str(start.date()), str(end.date())),
        "per_year": per_year,
        "rides_df": rides_df,
        "weekly": weekly,
        "load": load,
        "mmp_season": mmp_all,
        "ftp_estimate": ftp_est,
    }
