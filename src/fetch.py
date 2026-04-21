"""Fetch rides + streams + laps from Strava into the local cache. Read-only."""
from __future__ import annotations

from datetime import datetime

import click

from .strava_client import (
    StravaClient,
    cache_activities,
    cache_laps,
    cache_streams,
    has_cached_laps,
    has_cached_streams,
)


RIDE_TYPES = {"Ride", "VirtualRide", "GravelRide", "MountainBikeRide", "EBikeRide"}


def fetch_all(since: datetime, force: bool = False, max_items: int | None = None) -> dict:
    """Fetch activity list since `since`, plus streams and laps for each ride.

    Strava activity metadata is re-fetched every run (cheap, paginated).
    Streams and laps are cached per-activity and reused unless `force=True`.
    """
    client = StravaClient()

    click.echo(f"Listing activities since {since.date()}...")
    activities = client.list_activities(since=since)
    rides = [a for a in activities if a.get("type") in RIDE_TYPES]
    click.echo(f"  -> {len(activities)} activities, {len(rides)} rides")

    cache_activities(activities)

    stream_targets = [r for r in rides if force or not has_cached_streams(r["id"])]
    lap_targets = [r for r in rides if force or not has_cached_laps(r["id"])]
    if max_items:
        stream_targets = stream_targets[:max_items]
        lap_targets = lap_targets[:max_items]

    click.echo(
        f"Downloading streams for {len(stream_targets)} rides "
        f"(cached: {len(rides) - len(stream_targets)})"
    )
    s_errors = 0
    for i, r in enumerate(stream_targets, 1):
        try:
            cache_streams(r["id"], client.streams(r["id"]))
        except Exception as exc:  # noqa: BLE001
            s_errors += 1
            click.echo(f"  ! stream fetch failed for {r['id']}: {exc}")
        if i % 10 == 0 or i == len(stream_targets):
            click.echo(f"  streams {i}/{len(stream_targets)}")

    click.echo(
        f"Downloading laps for {len(lap_targets)} rides "
        f"(cached: {len(rides) - len(lap_targets)})"
    )
    l_errors = 0
    for i, r in enumerate(lap_targets, 1):
        try:
            cache_laps(r["id"], client.laps(r["id"]))
        except Exception as exc:  # noqa: BLE001
            l_errors += 1
            click.echo(f"  ! lap fetch failed for {r['id']}: {exc}")
        if i % 20 == 0 or i == len(lap_targets):
            click.echo(f"  laps {i}/{len(lap_targets)}")

    return {
        "activities_total": len(activities),
        "rides_total": len(rides),
        "streams_downloaded": len(stream_targets) - s_errors,
        "laps_downloaded": len(lap_targets) - l_errors,
        "stream_errors": s_errors,
        "lap_errors": l_errors,
    }
