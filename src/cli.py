"""CLI for CyclingCoach. READ-ONLY against Strava — never writes, updates, or
deletes your activities. All operations are local aside from GET calls to
Strava."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import click

from .config import ATHLETE_YAML, load_athlete, primary_goal
from .fetch import fetch_all
from .insights import build_findings
from .plan import build_plan, plan_to_markdown
from .progression import build_ride_frame, ctl_atl_tsb, daily_tss, summarize
from .report import build_report
from .strava_auth import main as run_auth
from .strava_client import load_cached_activities
from .workouts import classify_all, ftp_from_work_laps


@click.group()
def cli():
    """CyclingCoach — analyze Strava rides and plan training. READ-ONLY."""


@cli.command()
def auth():
    """Run the Strava OAuth flow (read-only scope) to populate config/.env."""
    run_auth()


@cli.command()
@click.option("--since", default="2025-01-01", show_default=True,
              help="ISO date. Fetch activities after this date.")
@click.option("--force", is_flag=True, help="Re-download streams and laps even if cached.")
@click.option("--max", "max_items", type=int, default=None,
              help="Limit number of items to download this run (for testing).")
def fetch(since: str, force: bool, max_items: int | None):
    """Fetch activities, streams, and laps from Strava into data/ (read-only)."""
    since_dt = datetime.fromisoformat(since)
    result = fetch_all(since=since_dt, force=force, max_items=max_items)
    click.echo(json.dumps(result, indent=2))


@cli.command("estimate-ftp")
def estimate_ftp():
    """Re-estimate FTP from cached rides (best work-lap + mean-max-power)."""
    cfg = load_athlete()
    activities = load_cached_activities()
    workouts = classify_all(activities, cfg.ftp)
    from_laps = ftp_from_work_laps(workouts)
    summary = summarize(cfg)
    from_mmp = summary.get("ftp_estimate", {})
    click.echo("\nFTP estimates:")
    click.echo(f"  Current (athlete.yaml): {int(cfg.ftp)} W "
               f"({cfg.ftp / cfg.weight_kg:.2f} W/kg)")
    click.echo(f"  From best work-lap:     {from_laps.get('ftp')} W "
               f"({from_laps.get('method')})")
    click.echo(f"  From mean-max-power:    {from_mmp.get('ftp')} W "
               f"({from_mmp.get('method')})")
    click.echo("\nIf these diverge from athlete.yaml by >5%, update `ftp_watts` in that file.")


@cli.command()
def analyze():
    """Print a one-shot summary of the cached data."""
    cfg = load_athlete()
    s = summarize(cfg)
    if not s.get("rides"):
        click.echo("No rides found in cache. Run `coach fetch` first.")
        return
    click.echo(f"\nRides: {s['rides']} ({s['date_range'][0]} → {s['date_range'][1]})\n")
    for y, vals in sorted(s["per_year"].items()):
        click.echo(f"  {y}: {vals['rides']} rides, {vals['hours']:.0f}h, "
                   f"{vals['km']:.0f}km, {vals['elev_m']:.0f}m elev, TSS {vals['TSS']:.0f}")
    click.echo("")
    click.echo(f"Season MMP: {s['mmp_season']}")
    click.echo(f"FTP estimate from MMP: {s['ftp_estimate']}")


@cli.command()
def insights():
    """Print a narrative assessment — what's going well, what's not, YoY compare."""
    import pandas as pd
    from datetime import date as _date
    cfg = load_athlete()
    rides_df, _ = build_ride_frame(cfg)
    if rides_df.empty:
        click.echo("No rides in cache. Run `coach fetch` first.")
        return
    start = rides_df["date"].min()
    end = pd.Timestamp(_date.today())
    daily = daily_tss(rides_df, start, end)
    load = ctl_atl_tsb(daily)
    workouts_df = classify_all(load_cached_activities(), cfg.ftp)
    findings = build_findings(cfg, rides_df, load, workouts_df)
    badge = {"good": "✓", "meh": "~", "bad": "!", "info": "·"}
    for f in findings:
        click.echo(f"{badge[f.severity]} [{f.severity.upper():4s}] {f.headline}")
        if f.evidence:
            for line in f.evidence.split("  ·  "):
                click.echo(f"            {line}")
        click.echo("")


@cli.command()
def report():
    """Build the full HTML progression report at data/report/progression.html."""
    cfg = load_athlete()
    path = build_report(cfg)
    click.echo(f"Report written: {path}")


@cli.command()
@click.option("--out", "out_path", default="training_plan.md", show_default=True)
def plan(out_path: str):
    """Generate a week-by-week training plan to training_plan.md."""
    cfg = load_athlete()
    goal = primary_goal(cfg)
    if goal is None:
        click.echo("No goal found in athlete.yaml — add one under `goals:`")
        return
    weeks = build_plan(cfg)
    md = plan_to_markdown(weeks, cfg)
    Path(out_path).write_text(md)
    click.echo(f"Plan written: {out_path}  ({len(weeks)} weeks up to {goal.date})")


@cli.command()
@click.option("--since", default="2025-01-01", show_default=True)
def all(since: str):
    """Run fetch, insights (stdout), and report end-to-end (no plan)."""
    ctx = click.get_current_context()
    ctx.invoke(fetch, since=since, force=False, max_items=None)
    ctx.invoke(insights)
    ctx.invoke(report)


if __name__ == "__main__":
    cli()
