"""Narrative analysis: what's going well, what's not, and how 2026 compares to 2025.

This module reads the cached data and produces a list of human-readable
findings. All findings are generated deterministically from the numbers — no
LLM involved, no made-up claims.

Design: every finding returns a severity ('good' | 'meh' | 'bad' | 'info'),
a headline, and an evidence string you can verify in the tables/plots.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

import numpy as np
import pandas as pd

from .config import AthleteConfig


Severity = Literal["good", "meh", "bad", "info"]


@dataclass
class Finding:
    severity: Severity
    headline: str
    evidence: str


def _to_period(df: pd.DataFrame, year: int, end_month: int, end_day: int) -> pd.DataFrame:
    """Slice rides from Jan 1 of `year` to `year-end_month-end_day` inclusive."""
    start = pd.Timestamp(year=year, month=1, day=1)
    end = pd.Timestamp(year=year, month=end_month, day=end_day) + pd.Timedelta(days=1)
    return df[(df["date"] >= start) & (df["date"] < end)]


def _weekly_consistency(rides: pd.DataFrame) -> dict:
    """How many calendar weeks in the range had ≥1 ride, ≥2 rides, ≥3 rides.
    Also count 'dark' weeks (0 rides) and longest streak of 0-ride weeks.
    """
    if rides.empty:
        return {
            "total_weeks": 0, "weeks_with_rides": 0, "weeks_ge_2": 0,
            "weeks_ge_3": 0, "dark_weeks": 0, "longest_dark_streak": 0,
        }
    start = rides["date"].min().normalize()
    end = rides["date"].max().normalize()
    weeks = pd.date_range(start - pd.to_timedelta(start.weekday(), unit="D"),
                          end, freq="W-MON")
    r = rides.copy()
    r["week"] = r["date"].dt.to_period("W-MON").dt.start_time
    per_week = r.groupby("week").size()
    per_week = per_week.reindex(weeks, fill_value=0)
    dark = (per_week == 0).astype(int)
    longest_streak = 0
    cur = 0
    for v in dark.values:
        if v:
            cur += 1
            longest_streak = max(longest_streak, cur)
        else:
            cur = 0
    return {
        "total_weeks": int(len(per_week)),
        "weeks_with_rides": int((per_week >= 1).sum()),
        "weeks_ge_2": int((per_week >= 2).sum()),
        "weeks_ge_3": int((per_week >= 3).sum()),
        "dark_weeks": int(dark.sum()),
        "longest_dark_streak": int(longest_streak),
        "avg_rides_per_active_week": float(per_week[per_week > 0].mean()) if (per_week > 0).any() else 0.0,
    }


def _percentile(series: pd.Series, q: float) -> float | None:
    s = series.dropna()
    return float(s.quantile(q)) if not s.empty else None


def _best_power_at(rides: pd.DataFrame, duration_s: int) -> float | None:
    col = f"mmp_{duration_s}"
    if col not in rides:
        return None
    v = rides[col].max(skipna=True)
    return float(v) if pd.notna(v) else None


def yoy_compare(rides: pd.DataFrame, today: date | None = None) -> tuple[dict, dict]:
    today = today or date.today()
    # Compare year-to-today across 2026 vs 2025 (same calendar window).
    tm, td = today.month, today.day
    y_this = _to_period(rides, today.year, tm, td)
    y_last = _to_period(rides, today.year - 1, tm, td)
    def stats(df):
        return {
            "rides": int(len(df)),
            "hours": float(df["duration_h"].sum()),
            "km": float(df["distance_km"].sum()),
            "elev_m": float(df["elevation_m"].sum()),
            "TSS": float(df["TSS"].fillna(0).sum()),
            "consistency": _weekly_consistency(df),
            "best_5min": _best_power_at(df, 300),
            "best_20min": _best_power_at(df, 1200),
            "best_60min": _best_power_at(df, 3600),
            "median_ride_h": _percentile(df["duration_h"], 0.5),
            "median_IF_power_rides": _percentile(df.loc[df["has_power"] == True, "IF"], 0.5),
            "weekly_hours_avg": (float(df["duration_h"].sum()) / max(1, _weekly_consistency(df)["total_weeks"])),
        }
    return stats(y_this), stats(y_last)


def _pct_change(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or b == 0:
        return None
    return (a - b) / b * 100.0


def _intensity_mix(rides: pd.DataFrame) -> dict:
    """Fraction of time spent at each power zone (from cached pz_* columns)."""
    pz_cols = [c for c in rides.columns if c.startswith("pz_")]
    hz_cols = [c for c in rides.columns if c.startswith("hz_")]
    out = {}
    if pz_cols:
        tot = rides[pz_cols].sum()
        s = float(tot.sum())
        out["power"] = {c.split("_")[1]: (float(v) / s if s else 0.0) for c, v in tot.items()}
    if hz_cols:
        tot = rides[hz_cols].sum()
        s = float(tot.sum())
        out["hr"] = {c.split("_")[1]: (float(v) / s if s else 0.0) for c, v in tot.items()}
    return out


def build_findings(cfg: AthleteConfig, rides: pd.DataFrame,
                   load: pd.DataFrame, workouts_df: pd.DataFrame,
                   today: date | None = None) -> list[Finding]:
    today = today or date.today()
    findings: list[Finding] = []
    if rides.empty:
        return [Finding("bad", "No rides in cache", "Run `coach fetch` first.")]

    this_yr, last_yr = yoy_compare(rides, today)

    # --- Volume YoY ---
    h_delta = _pct_change(this_yr["hours"], last_yr["hours"])
    km_delta = _pct_change(this_yr["km"], last_yr["km"])
    if last_yr["hours"] > 0 and h_delta is not None:
        sev: Severity = "good" if h_delta >= -5 else ("meh" if h_delta >= -20 else "bad")
        findings.append(Finding(
            sev,
            f"Volume YTD: {this_yr['hours']:.0f}h vs {last_yr['hours']:.0f}h last year ({h_delta:+.0f}%)",
            f"{this_yr['rides']} rides / {this_yr['km']:.0f} km / {this_yr['elev_m']:.0f} m elev  ·  "
            f"2025 YTD: {last_yr['rides']} rides / {last_yr['km']:.0f} km / {last_yr['elev_m']:.0f} m."
        ))

    # --- Consistency (the travel problem) ---
    cc = this_yr["consistency"]
    if cc["total_weeks"] > 0:
        rides_active_wk = cc["avg_rides_per_active_week"]
        dark_pct = cc["dark_weeks"] / cc["total_weeks"] * 100
        sev = "good" if dark_pct <= 10 else ("meh" if dark_pct <= 25 else "bad")
        findings.append(Finding(
            sev,
            f"Consistency: {cc['weeks_with_rides']}/{cc['total_weeks']} weeks with rides "
            f"({100 - dark_pct:.0f}% active), {cc['dark_weeks']} dark weeks",
            f"Longest dark streak: {cc['longest_dark_streak']} weeks. "
            f"Average {rides_active_wk:.1f} rides per active week. "
            "Dark weeks = likely travel — the plan should account for this, not pretend it doesn't happen."
        ))

    # --- Compare consistency to last year ---
    lc = last_yr["consistency"]
    if lc["total_weeks"] > 0:
        this_active = cc["weeks_with_rides"] / max(1, cc["total_weeks"])
        last_active = lc["weeks_with_rides"] / max(1, lc["total_weeks"])
        delta = (this_active - last_active) * 100
        sev = "good" if delta >= -3 else ("meh" if delta >= -10 else "bad")
        findings.append(Finding(
            sev,
            f"Active-week rate: {this_active*100:.0f}% this year vs {last_active*100:.0f}% last year ({delta:+.0f}pp)",
            f"Dark streaks: {cc['longest_dark_streak']} wk this year vs {lc['longest_dark_streak']} wk last year."
        ))

    # --- Intensity mix (pyramidal vs polarized) ---
    mix = _intensity_mix(rides[rides["date"] >= pd.Timestamp(year=today.year, month=1, day=1)])
    pm = mix.get("power") or {}
    # Group into easy (Z1+Z2), moderate (Z3), hard (Z4+)
    easy = pm.get("Z1", 0) + pm.get("Z2", 0)
    mod = pm.get("Z3", 0)
    hard = pm.get("Z4", 0) + pm.get("Z5", 0) + pm.get("Z6", 0) + pm.get("Z7", 0)
    if easy + mod + hard > 0:
        # A "good" distribution for a time-crunched rider: >=65% easy, <=15% moderate, ~15-20% hard.
        if easy >= 0.65 and mod <= 0.20 and 0.10 <= hard <= 0.25:
            sev = "good"
            hl = "Intensity mix is well-balanced (polarized-ish)"
        elif mod > 0.25:
            sev = "meh"
            hl = "Too much tempo (Z3) — 'grey zone' trap"
        elif hard > 0.25:
            sev = "meh"
            hl = "Intensity very high — may be under-recovering"
        elif easy < 0.55:
            sev = "meh"
            hl = "Not enough easy riding (Z1+Z2)"
        else:
            sev = "info"
            hl = "Intensity mix looks OK"
        findings.append(Finding(
            sev, hl,
            f"Power time split — easy {easy*100:.0f}% / tempo {mod*100:.0f}% / hard {hard*100:.0f}% "
            f"(ideal for 4-6h/wk: ~70 / ~10 / ~20)."
        ))

    # --- Power progression ---
    rides_this = rides[rides["date"] >= pd.Timestamp(year=today.year, month=1, day=1)]
    rides_last = rides[(rides["date"] >= pd.Timestamp(year=today.year - 1, month=1, day=1))
                       & (rides["date"] < pd.Timestamp(year=today.year, month=1, day=1))]
    for dur_s, label in [(300, "5-min"), (1200, "20-min"), (3600, "60-min")]:
        a = _best_power_at(rides_this, dur_s)
        b = _best_power_at(rides_last, dur_s)
        if a is None and b is None:
            continue
        if b is None:
            findings.append(Finding("info",
                                    f"Best {label} power this year: {a:.0f} W",
                                    "No 2025 equivalent (power meter added mid-year)."))
            continue
        if a is None:
            findings.append(Finding("meh",
                                    f"No {label} best yet this year",
                                    f"2025 best was {b:.0f} W. Opportunity: do a {label} effort soon."))
            continue
        delta = (a - b) / b * 100
        sev = "good" if delta >= 2 else ("meh" if delta >= -3 else "bad")
        findings.append(Finding(
            sev,
            f"Best {label} power: {a:.0f} W (2026) vs {b:.0f} W (2025) — {delta:+.1f}%",
            f"W/kg: {a/cfg.weight_kg:.2f} vs {b/cfg.weight_kg:.2f}."
        ))

    # --- CTL trend (fitness direction, last 30 days) ---
    if not load.empty:
        last_day = load.index[-1]
        ctl_now = float(load["CTL"].iloc[-1])
        ctl_30d_ago = float(load["CTL"].iloc[-31]) if len(load) > 31 else None
        ctl_90d_ago = float(load["CTL"].iloc[-91]) if len(load) > 91 else None
        if ctl_30d_ago is not None:
            delta = ctl_now - ctl_30d_ago
            sev = "good" if delta >= 3 else ("info" if abs(delta) < 3 else ("meh" if delta > -5 else "bad"))
            findings.append(Finding(
                sev,
                f"Fitness (CTL) last 30 days: {ctl_30d_ago:.0f} → {ctl_now:.0f} ({delta:+.1f})",
                "CTL is rolling 42-day avg of daily TSS. Rising = getting fitter. "
                "Losing >5 points in 4 weeks typically means missed training."
            ))
        if ctl_90d_ago is not None:
            delta = ctl_now - ctl_90d_ago
            sev = "good" if delta >= 5 else ("info" if abs(delta) < 5 else "meh")
            findings.append(Finding(
                sev,
                f"Fitness (CTL) last 90 days: {ctl_90d_ago:.0f} → {ctl_now:.0f} ({delta:+.1f})",
                ""
            ))
        # Form now
        tsb_now = float(load["TSB"].iloc[-1])
        if tsb_now >= 10:
            findings.append(Finding("info",
                                    f"Form (TSB) = {tsb_now:+.0f} — fresh / peaked",
                                    "Good window for a hard test or race — don't waste it on Z2."))
        elif tsb_now >= -5:
            findings.append(Finding("info",
                                    f"Form (TSB) = {tsb_now:+.0f} — neutral",
                                    "Normal training state."))
        elif tsb_now >= -20:
            findings.append(Finding("meh",
                                    f"Form (TSB) = {tsb_now:+.0f} — fatigued",
                                    "Productive fatigue if CTL is rising; otherwise consider an easy week."))
        else:
            findings.append(Finding("bad",
                                    f"Form (TSB) = {tsb_now:+.0f} — deep fatigue",
                                    "Back off this week. Easy rides only."))

    # --- Workout type mix ---
    if not workouts_df.empty:
        wt = workouts_df[workouts_df["date"] >= pd.Timestamp(year=today.year, month=1, day=1)]
        if not wt.empty:
            counts = wt["workout_type"].value_counts(normalize=True).to_dict()
            thr = counts.get("threshold", 0) + counts.get("sweet_spot", 0) + counts.get("over_unders", 0)
            vo2 = counts.get("vo2max", 0)
            endur = counts.get("endurance", 0) + counts.get("unknown_no_laps", 0)
            mixed = counts.get("mixed_intervals", 0)
            if endur >= 0.5 and (thr + vo2) >= 0.20:
                sev = "good"
                hl = "Healthy mix of endurance and quality workouts"
            elif (thr + vo2) < 0.10:
                sev = "meh"
                hl = "Low share of structured intervals"
            elif vo2 == 0:
                sev = "meh"
                hl = "No VO2max sessions — needed for the climb PR"
            else:
                sev = "info"
                hl = "Workout mix summary"
            findings.append(Finding(
                sev, hl,
                f"YTD: endurance {endur*100:.0f}%, threshold/SST {thr*100:.0f}%, "
                f"VO2 {vo2*100:.0f}%, mixed {mixed*100:.0f}%. "
                f"Total rides with structure detected: {(wt['workout_type'] != 'unknown_no_laps').sum()}."
            ))

    # --- Long-ride presence ---
    long_rides_this = rides_this[rides_this["duration_h"] >= 2.0]
    if len(long_rides_this) >= 6:
        sev = "good"
        hl = f"{len(long_rides_this)} long rides (≥2h) this year"
    elif len(long_rides_this) >= 3:
        sev = "meh"
        hl = f"Only {len(long_rides_this)} long rides (≥2h) this year"
    else:
        sev = "bad"
        hl = f"Very few long rides (≥2h) this year: {len(long_rides_this)}"
    findings.append(Finding(
        sev, hl,
        "The 50 km race is probably 1.5-2 h; doing ≥1 ride that length per 2-3 weeks "
        "is key race preparation."
    ))

    return findings


def findings_to_html(findings: list[Finding]) -> str:
    badge = {
        "good": "#2ca02c",
        "meh":  "#d49300",
        "bad":  "#d62728",
        "info": "#6c7683",
    }
    parts = ["<div class='findings'>"]
    for f in findings:
        parts.append(
            f"<div class='finding' style='border-left:4px solid {badge[f.severity]};"
            f"padding:8px 12px;margin:8px 0;background:#fafafa'>"
            f"<div style='font-weight:600;color:{badge[f.severity]}'>[{f.severity.upper()}] {f.headline}</div>"
            f"<div style='color:#444;font-size:0.95em'>{f.evidence}</div>"
            f"</div>"
        )
    parts.append("</div>")
    return "\n".join(parts)


def findings_to_markdown(findings: list[Finding]) -> str:
    icon = {"good": "✓", "meh": "~", "bad": "!", "info": "·"}
    out = []
    for f in findings:
        out.append(f"- **[{f.severity.upper()}]** {f.headline}")
        if f.evidence:
            out.append(f"  > {f.evidence}")
    return "\n".join(out)
