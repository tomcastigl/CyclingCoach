"""Per-ride metrics: TSS, IF, NP, mean-max power curve, zone time."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np
import pandas as pd

from .config import Zone


STANDARD_DURATIONS_S = [5, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600]


def streams_to_frame(streams: dict) -> pd.DataFrame | None:
    """Strava returns {'watts': {'data': [...], 'series_type': 'time'}, ...}.
    Flatten to a DataFrame indexed by second (from the time stream).
    """
    if not streams or "time" not in streams:
        return None
    data: dict[str, list] = {}
    for key, v in streams.items():
        if isinstance(v, dict) and "data" in v:
            data[key] = v["data"]
    lengths = {k: len(v) for k, v in data.items()}
    n = min(lengths.values())
    df = pd.DataFrame({k: v[:n] for k, v in data.items()})
    return df


def normalized_power(watts: pd.Series) -> float | None:
    """Coggan NP: rolling-30s average, ^4, mean, ^(1/4)."""
    w = watts.dropna()
    if len(w) < 30:
        return None
    rolled = w.rolling(window=30, min_periods=30).mean().dropna()
    return float((rolled.pow(4).mean()) ** 0.25)


def intensity_factor(np_w: float | None, ftp: float) -> float | None:
    if np_w is None or ftp <= 0:
        return None
    return np_w / ftp


def tss(duration_s: int, np_w: float | None, ftp: float) -> float | None:
    if np_w is None or ftp <= 0 or duration_s <= 0:
        return None
    IF = np_w / ftp
    return 100.0 * (duration_s / 3600.0) * (IF ** 2)


def hrtss(hr: pd.Series, duration_s: int, lthr: float, resting_hr: float) -> float | None:
    """HR-based TSS fallback when no power. Uses TRIMP-ish %HRR and scales so
    an hour at LTHR ≈ 100.
    """
    h = hr.dropna()
    if h.empty or lthr <= resting_hr:
        return None
    hrr = ((h - resting_hr) / (lthr - resting_hr)).clip(lower=0)
    # weight exponentially (Banister-style) so higher HR counts more
    weighted = (hrr * np.exp(1.92 * hrr)).mean()
    # calibrate: 1 hour at LTHR -> hrr=1 -> weighted = exp(1.92) ≈ 6.82
    scale = 100.0 / (np.exp(1.92) * 3600.0)
    return float(weighted * duration_s * scale)


def mean_max_power(watts: pd.Series, durations_s: Iterable[int] = STANDARD_DURATIONS_S) -> dict[int, float]:
    """For each duration, max rolling mean of watts."""
    w = watts.dropna()
    out: dict[int, float] = {}
    if w.empty:
        return out
    for d in durations_s:
        if len(w) < d:
            continue
        out[d] = float(w.rolling(window=d, min_periods=d).mean().max())
    return out


def zone_time_seconds(series: pd.Series, zones: list[Zone]) -> dict[str, int]:
    """Bucket each 1-second sample into the matching zone."""
    s = series.dropna()
    out = {z.name: 0 for z in zones}
    if s.empty:
        return out
    # lower bound only (zones are ordered, contiguous-ish)
    edges = [z.low for z in zones] + [float("inf")]
    idx = np.clip(np.searchsorted(edges, s.values, side="right") - 1, 0, len(zones) - 1)
    for i, count in zip(*np.unique(idx, return_counts=True)):
        out[zones[i].name] = int(count)
    return out


def cp_wprime_from_mmp(mmp: dict[int, float]) -> tuple[float, float] | None:
    """2-parameter CP model fit on MMP durations 2–15 min.

    P(t) = CP + W' / t  (linear in 1/t).
    """
    pts = [(d, p) for d, p in mmp.items() if 120 <= d <= 900 and p > 0]
    if len(pts) < 2:
        return None
    durations = np.array([d for d, _ in pts], dtype=float)
    powers = np.array([p for _, p in pts], dtype=float)
    x = 1.0 / durations
    # power = CP + W' * x
    slope, intercept = np.polyfit(x, powers, 1)
    cp = float(intercept)
    w_prime = float(slope)
    if cp <= 0 or w_prime <= 0:
        return None
    return cp, w_prime


def estimate_ftp_from_mmp(mmp: dict[int, float]) -> dict:
    """Best-effort FTP estimation from the aggregated MMP curve.

    Preference order:
      1. 0.95 * best 20-min power
      2. CP from 2–15 min fit
      3. 0.88 * best 5-min power  (rough)
    """
    out = {"ftp": None, "method": None, "detail": {}}
    if 1200 in mmp:
        ftp20 = 0.95 * mmp[1200]
        out["ftp"] = round(ftp20)
        out["method"] = "0.95 × 20-min MMP"
        out["detail"] = {"mmp_1200s": mmp[1200]}
        return out
    cp_fit = cp_wprime_from_mmp(mmp)
    if cp_fit:
        cp, wp = cp_fit
        out["ftp"] = round(cp * 0.97)  # CP slightly above FTP; small haircut
        out["method"] = "0.97 × CP (2-15min fit)"
        out["detail"] = {"cp": round(cp, 1), "w_prime_J": round(wp)}
        return out
    if 300 in mmp:
        out["ftp"] = round(0.88 * mmp[300])
        out["method"] = "0.88 × 5-min MMP (rough)"
        out["detail"] = {"mmp_300s": mmp[300]}
    return out


@dataclass
class RideMetrics:
    activity_id: int
    start: pd.Timestamp
    duration_s: int
    distance_m: float
    elevation_m: float
    has_power: bool
    has_hr: bool
    avg_power: float | None
    np: float | None
    IF: float | None
    tss: float | None
    avg_hr: float | None
    max_hr: float | None
    mmp: dict[int, float]
    power_zone_seconds: dict[str, int]
    hr_zone_seconds: dict[str, int]


def compute_ride_metrics(
    activity: dict,
    streams: dict | None,
    ftp: float,
    lthr: float,
    resting_hr: float,
    power_zones,
    hr_zones,
) -> RideMetrics:
    start = pd.to_datetime(activity.get("start_date_local"))
    duration_s = int(activity.get("moving_time") or activity.get("elapsed_time") or 0)
    df = streams_to_frame(streams) if streams else None
    watts = df["watts"] if df is not None and "watts" in df else pd.Series(dtype=float)
    hr = df["heartrate"] if df is not None and "heartrate" in df else pd.Series(dtype=float)
    has_power = bool(watts.dropna().size) and bool(activity.get("device_watts", False))
    # Fall back to estimated watts for TSS but still report hrTSS separately.
    np_w = normalized_power(watts) if has_power else None
    tss_w = tss(duration_s, np_w, ftp) if has_power else None
    tss_final = tss_w if tss_w is not None else hrtss(hr, duration_s, lthr, resting_hr)
    mmp = mean_max_power(watts) if has_power else {}
    power_zone_seconds = zone_time_seconds(watts, power_zones) if has_power else {z.name: 0 for z in power_zones}
    hr_zone_seconds = zone_time_seconds(hr, hr_zones) if not hr.empty else {z.name: 0 for z in hr_zones}

    return RideMetrics(
        activity_id=int(activity["id"]),
        start=start,
        duration_s=duration_s,
        distance_m=float(activity.get("distance") or 0),
        elevation_m=float(activity.get("total_elevation_gain") or 0),
        has_power=has_power,
        has_hr=bool(hr.dropna().size),
        avg_power=float(watts.mean()) if has_power else None,
        np=np_w,
        IF=intensity_factor(np_w, ftp),
        tss=tss_final,
        avg_hr=float(hr.mean()) if hr.dropna().size else None,
        max_hr=float(hr.max()) if hr.dropna().size else None,
        mmp=mmp,
        power_zone_seconds=power_zone_seconds,
        hr_zone_seconds=hr_zone_seconds,
    )


def aggregate_mmp(per_ride: list[dict[int, float]]) -> dict[int, float]:
    out: dict[int, float] = {}
    for mmp in per_ride:
        for d, p in mmp.items():
            if d not in out or p > out[d]:
                out[d] = p
    return out
