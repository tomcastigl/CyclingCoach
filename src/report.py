"""Build an HTML progression report from cached data."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .config import AthleteConfig
from .insights import build_findings, findings_to_html
from .progression import summarize, monthly_mmp
from .strava_client import load_cached_activities
from .workouts import classify_all, ftp_from_work_laps
from .metrics import STANDARD_DURATIONS_S, estimate_ftp_from_mmp


REPORT_DIR = Path("data/report")


def _fitness_plot(load: pd.DataFrame) -> go.Figure:
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(go.Bar(x=load.index, y=load["TSS"], name="Daily TSS",
                         marker_color="rgba(150,150,150,0.5)"), secondary_y=False)
    fig.add_trace(go.Scatter(x=load.index, y=load["CTL"], name="CTL (fitness)",
                             line=dict(color="#1f77b4", width=2)), secondary_y=True)
    fig.add_trace(go.Scatter(x=load.index, y=load["ATL"], name="ATL (fatigue)",
                             line=dict(color="#d62728", width=1.5)), secondary_y=True)
    fig.add_trace(go.Scatter(x=load.index, y=load["TSB"], name="TSB (form)",
                             line=dict(color="#2ca02c", width=1.2, dash="dot")), secondary_y=True)
    fig.update_layout(title="Fitness / Fatigue / Form (CTL / ATL / TSB)",
                      hovermode="x unified", height=380,
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=1, xanchor="right"))
    fig.update_yaxes(title_text="TSS/day", secondary_y=False)
    fig.update_yaxes(title_text="CTL / ATL / TSB", secondary_y=True)
    return fig


def _weekly_volume_plot(weekly: pd.DataFrame) -> go.Figure:
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(go.Bar(x=weekly["week"], y=weekly["hours"], name="Hours",
                         marker_color="#4c78a8"), secondary_y=False)
    fig.add_trace(go.Scatter(x=weekly["week"], y=weekly["TSS"], name="TSS",
                             line=dict(color="#f58518", width=2)), secondary_y=True)
    fig.update_layout(title="Weekly volume", height=340,
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=1, xanchor="right"))
    fig.update_yaxes(title_text="Hours", secondary_y=False)
    fig.update_yaxes(title_text="TSS", secondary_y=True)
    return fig


def _power_curve_plot(monthly: pd.DataFrame) -> go.Figure | None:
    if monthly.empty:
        return None
    fig = go.Figure()
    cols = [f"mmp_{d}" for d in STANDARD_DURATIONS_S]
    for _, row in monthly.iterrows():
        y = [row[c] if c in row and pd.notna(row[c]) else None for c in cols]
        fig.add_trace(go.Scatter(
            x=STANDARD_DURATIONS_S, y=y, mode="lines+markers", name=row["month"]))
    fig.update_xaxes(type="log", title_text="Duration (s)")
    fig.update_yaxes(title_text="Best average power (W)")
    fig.update_layout(title="Mean-max power curve — month by month", height=420,
                      legend=dict(title="Month"))
    return fig


def _zone_distribution(rides_df: pd.DataFrame) -> go.Figure | None:
    hr_cols = [c for c in rides_df.columns if c.startswith("hz_")]
    pz_cols = [c for c in rides_df.columns if c.startswith("pz_")]
    fig = make_subplots(rows=1, cols=2, subplot_titles=("HR zones (hours)", "Power zones (hours)"))
    if hr_cols:
        totals = rides_df[hr_cols].sum() / 3600
        fig.add_trace(go.Bar(x=[c.split("_")[1] for c in hr_cols], y=totals.values,
                             marker_color="#e45756", name="HR"), row=1, col=1)
    if pz_cols:
        totals = rides_df[pz_cols].sum() / 3600
        fig.add_trace(go.Bar(x=[c.split("_")[1] for c in pz_cols], y=totals.values,
                             marker_color="#4c78a8", name="Power"), row=1, col=2)
    fig.update_layout(title="Time in zones (all rides)", height=330, showlegend=False)
    return fig


def _workout_type_plot(workouts_df: pd.DataFrame) -> go.Figure | None:
    if workouts_df.empty:
        return None
    df = workouts_df.copy()
    df["month"] = df["date"].dt.to_period("M").astype(str)
    pivot = df.pivot_table(index="month", columns="workout_type",
                           values="activity_id", aggfunc="count", fill_value=0)
    fig = go.Figure()
    for col in pivot.columns:
        fig.add_trace(go.Bar(name=col, x=pivot.index, y=pivot[col]))
    fig.update_layout(barmode="stack", title="Workout types per month",
                      height=340,
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=1, xanchor="right"))
    return fig


def build_report(cfg: AthleteConfig) -> Path:
    s = summarize(cfg)
    if not s.get("rides"):
        raise RuntimeError("No rides in cache. Run `coach fetch` first.")
    rides_df = s["rides_df"]
    weekly = s["weekly"]
    load = s["load"]

    activities = load_cached_activities()
    workouts_df = classify_all(activities, cfg.ftp)
    ftp_from_laps = ftp_from_work_laps(workouts_df)
    ftp_from_mmp = s["ftp_estimate"]

    monthly = monthly_mmp(activities, cfg)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    figs = []
    figs.append(_fitness_plot(load))
    figs.append(_weekly_volume_plot(weekly))
    pc = _power_curve_plot(monthly)
    if pc:
        figs.append(pc)
    wt = _workout_type_plot(workouts_df)
    if wt:
        figs.append(wt)
    figs.append(_zone_distribution(rides_df))

    # Header summary
    per_year = s["per_year"]
    year_rows = []
    for y, vals in sorted(per_year.items()):
        year_rows.append(
            f"<tr><td>{y}</td>"
            f"<td>{vals['rides']}</td>"
            f"<td>{vals['hours']:.1f}</td>"
            f"<td>{vals['km']:.0f}</td>"
            f"<td>{vals['elev_m']:.0f}</td>"
            f"<td>{vals['TSS']:.0f}</td></tr>"
        )
    years_table = (
        "<table><thead><tr><th>Year</th><th>Rides</th><th>Hours</th>"
        "<th>km</th><th>Elevation (m)</th><th>TSS</th></tr></thead>"
        f"<tbody>{''.join(year_rows)}</tbody></table>"
    )

    ftp_block = (
        f"<h3>FTP estimates</h3>"
        f"<ul>"
        f"<li>From best work-lap: <b>{ftp_from_laps.get('ftp')}</b> W "
        f"  ({ftp_from_laps.get('method')}) — detail: {ftp_from_laps.get('detail')}</li>"
        f"<li>From mean-max-power curve: <b>{ftp_from_mmp.get('ftp')}</b> W "
        f"  ({ftp_from_mmp.get('method')}) — detail: {ftp_from_mmp.get('detail')}</li>"
        f"<li>In <code>athlete.yaml</code>: <b>{int(cfg.ftp)}</b> W "
        f"  ({cfg.ftp / cfg.weight_kg:.2f} W/kg)</li>"
        f"</ul>"
    )

    workouts_summary = workouts_df["workout_type"].value_counts().to_dict()
    wt_rows = "".join(
        f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in workouts_summary.items()
    )
    wt_table = (
        "<table><thead><tr><th>Workout type</th><th>Count</th></tr></thead>"
        f"<tbody>{wt_rows}</tbody></table>"
    )

    # Season best MMP table
    mmp = s["mmp_season"]
    mmp_rows = "".join(
        f"<tr><td>{_dur_label(d)}</td><td>{int(p)} W</td><td>{p / cfg.weight_kg:.2f}</td></tr>"
        for d, p in sorted(mmp.items())
    )
    mmp_table = (
        "<table><thead><tr><th>Duration</th><th>Best avg power</th><th>W/kg</th></tr></thead>"
        f"<tbody>{mmp_rows}</tbody></table>"
    )

    html_parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>CyclingCoach — Progression</title>",
        "<style>"
        "body{font-family:system-ui,-apple-system,sans-serif;max-width:1100px;margin:24px auto;padding:0 18px;color:#222}"
        "h1,h2,h3{color:#1a1a1a} "
        "table{border-collapse:collapse;margin:10px 0} "
        "th,td{border:1px solid #ddd;padding:6px 10px;text-align:left} "
        "th{background:#f4f4f4} "
        ".fig{margin:24px 0}"
        "</style></head><body>",
        f"<h1>CyclingCoach — progression for {cfg.name}</h1>",
        f"<p>Date range: {s['date_range'][0]} → {s['date_range'][1]} · "
        f"{s['rides']} rides total. Generated {date.today().isoformat()}.</p>",
        "<h2>What's going well &amp; what's not</h2>",
        findings_to_html(build_findings(cfg, rides_df, load, workouts_df)),
        "<h2>Totals by year</h2>",
        years_table,
        ftp_block,
        "<h2>Season-best mean-max power</h2>",
        mmp_table,
        "<h2>Workout mix</h2>",
        wt_table,
        "<h2>Charts</h2>",
    ]
    for fig in figs:
        html_parts.append(f"<div class='fig'>{fig.to_html(full_html=False, include_plotlyjs='cdn')}</div>")
    html_parts.append("</body></html>")

    out = REPORT_DIR / "progression.html"
    out.write_text("\n".join(html_parts))
    # also save workout df + weekly + load as CSVs for inspection
    weekly.to_csv(REPORT_DIR / "weekly.csv", index=False)
    load.to_csv(REPORT_DIR / "load.csv")
    workouts_df.to_csv(REPORT_DIR / "workouts.csv", index=False)
    rides_df.to_csv(REPORT_DIR / "rides.csv", index=False)
    monthly.to_csv(REPORT_DIR / "monthly_mmp.csv", index=False)
    return out


def _dur_label(s: int) -> str:
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}min"
    return f"{s // 3600}h"
