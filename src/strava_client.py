"""Strava API client — READ-ONLY.

All calls are HTTP GET. No writes, updates, or deletes are made
to your Strava account. The OAuth scope used is `activity:read_all`
which does not permit write operations.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import requests
from dotenv import load_dotenv


STRAVA_BASE = "https://www.strava.com/api/v3"
STRAVA_TOKEN_URL = "https://www.strava.com/oauth/token"
STREAM_KEYS = "time,distance,altitude,heartrate,cadence,watts,velocity_smooth,grade_smooth,temp,moving"

DATA_DIR = Path("data")
ACTIVITIES_JSON = DATA_DIR / "activities.json"
STREAMS_DIR = DATA_DIR / "streams"
LAPS_DIR = DATA_DIR / "laps"


class StravaClient:
    def __init__(self, env_path: Path = Path("config/.env")):
        load_dotenv(env_path)
        self.client_id = os.getenv("STRAVA_CLIENT_ID")
        self.client_secret = os.getenv("STRAVA_CLIENT_SECRET")
        self.refresh_token = os.getenv("STRAVA_REFRESH_TOKEN")
        self.env_path = env_path
        if not self.client_id or not self.client_secret:
            raise RuntimeError(
                f"Missing STRAVA_CLIENT_ID/SECRET in {env_path}. Run `coach auth` first."
            )
        if not self.refresh_token:
            raise RuntimeError(
                f"No STRAVA_REFRESH_TOKEN in {env_path}. Run `coach auth` to complete OAuth."
            )
        self.access_token = self._refresh_access_token()

    def _refresh_access_token(self) -> str:
        r = requests.post(
            STRAVA_TOKEN_URL,
            data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": self.refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=20,
        )
        r.raise_for_status()
        payload = r.json()
        new_refresh = payload.get("refresh_token")
        if new_refresh and new_refresh != self.refresh_token:
            self.refresh_token = new_refresh
            self._persist_refresh_token(new_refresh)
        return payload["access_token"]

    def _persist_refresh_token(self, token: str) -> None:
        lines = []
        if self.env_path.exists():
            lines = self.env_path.read_text().splitlines()
        out, replaced = [], False
        for line in lines:
            if line.startswith("STRAVA_REFRESH_TOKEN="):
                out.append(f"STRAVA_REFRESH_TOKEN={token}")
                replaced = True
            else:
                out.append(line)
        if not replaced:
            out.append(f"STRAVA_REFRESH_TOKEN={token}")
        self.env_path.write_text("\n".join(out) + "\n")

    # ---------- GET helpers ----------
    def _get(self, path: str, params: dict | None = None) -> Any:
        url = f"{STRAVA_BASE}{path}"
        headers = {"Authorization": f"Bearer {self.access_token}"}
        for attempt in range(4):
            r = requests.get(url, headers=headers, params=params, timeout=30)
            if r.status_code == 429:
                # Rate limited. Wait and retry.
                wait = int(r.headers.get("Retry-After", 60))
                time.sleep(wait)
                continue
            if r.status_code == 401 and attempt == 0:
                self.access_token = self._refresh_access_token()
                headers["Authorization"] = f"Bearer {self.access_token}"
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"GET {path} failed after retries")

    # ---------- high-level ----------
    def list_activities(self, since: datetime, until: datetime | None = None) -> list[dict]:
        """Paginate through /athlete/activities. Both arguments are UTC."""
        params_base = {"after": int(since.replace(tzinfo=timezone.utc).timestamp()), "per_page": 200}
        if until is not None:
            params_base["before"] = int(until.replace(tzinfo=timezone.utc).timestamp())
        out: list[dict] = []
        page = 1
        while True:
            params = dict(params_base, page=page)
            batch = self._get("/athlete/activities", params=params)
            if not batch:
                break
            out.extend(batch)
            if len(batch) < params["per_page"]:
                break
            page += 1
        return out

    def streams(self, activity_id: int) -> dict:
        """Fetch streams keyed by type for a single activity."""
        return self._get(
            f"/activities/{activity_id}/streams",
            params={"keys": STREAM_KEYS, "key_by_type": "true"},
        )

    def laps(self, activity_id: int) -> list[dict]:
        """Fetch laps for one activity. Laps are how the user structured the
        workout on the bike computer (work / rest / active recovery)."""
        return self._get(f"/activities/{activity_id}/laps")


# ---------- filesystem cache ----------
def cache_activities(activities: list[dict]) -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ACTIVITIES_JSON.write_text(json.dumps(activities, indent=2, default=str))
    return ACTIVITIES_JSON


def load_cached_activities() -> list[dict]:
    if not ACTIVITIES_JSON.exists():
        return []
    return json.loads(ACTIVITIES_JSON.read_text())


def stream_path(activity_id: int) -> Path:
    return STREAMS_DIR / f"{activity_id}.json"


def cache_streams(activity_id: int, streams: dict) -> Path:
    STREAMS_DIR.mkdir(parents=True, exist_ok=True)
    p = stream_path(activity_id)
    p.write_text(json.dumps(streams))
    return p


def has_cached_streams(activity_id: int) -> bool:
    return stream_path(activity_id).exists()


def load_cached_streams(activity_id: int) -> dict | None:
    p = stream_path(activity_id)
    if not p.exists():
        return None
    return json.loads(p.read_text())


def lap_path(activity_id: int) -> Path:
    return LAPS_DIR / f"{activity_id}.json"


def cache_laps(activity_id: int, laps: list[dict]) -> Path:
    LAPS_DIR.mkdir(parents=True, exist_ok=True)
    p = lap_path(activity_id)
    p.write_text(json.dumps(laps))
    return p


def has_cached_laps(activity_id: int) -> bool:
    return lap_path(activity_id).exists()


def load_cached_laps(activity_id: int) -> list[dict] | None:
    p = lap_path(activity_id)
    if not p.exists():
        return None
    return json.loads(p.read_text())
