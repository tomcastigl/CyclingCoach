"""Load athlete config and derive zones.

All functions here are read-only with respect to your Strava account.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml


CONFIG_DIR = Path("config")
ATHLETE_YAML = CONFIG_DIR / "athlete.yaml"


@dataclass
class Zone:
    name: str
    low: float
    high: float  # inclusive upper bound; use math.inf for open-ended

    def contains(self, x: float) -> bool:
        return self.low <= x <= self.high


@dataclass
class Goal:
    name: str
    kind: str
    date: date
    priority: str
    raw: dict


@dataclass
class AthleteConfig:
    name: str
    weight_kg: float
    ftp: float
    max_hr: float
    lthr: float
    resting_hr: float
    weekly_hours: float
    weekday_max_min: int
    rest_days: list[str]
    preferred_quality_days: list[str]
    goals: list[Goal]
    power_zones: list[Zone]
    hr_zones: list[Zone]
    raw: dict


def load_athlete(path: Path = ATHLETE_YAML) -> AthleteConfig:
    if not path.exists():
        raise FileNotFoundError(
            f"Athlete config not found at {path}. "
            f"Copy config/athlete.yaml from the repo and edit it."
        )
    raw = yaml.safe_load(path.read_text())
    a = raw["athlete"]
    ftp = float(a["ftp_watts"])
    max_hr = float(a["max_hr"])
    lthr = float(a.get("lthr", max_hr * 0.92))
    resting_hr = float(a.get("resting_hr", 50))
    weight = float(a["weight_kg"])

    av = raw.get("availability", {})
    goals = [
        Goal(
            name=g["name"],
            kind=g["kind"],
            date=g["date"] if isinstance(g["date"], date) else date.fromisoformat(str(g["date"])),
            priority=g.get("priority", "B"),
            raw=g,
        )
        for g in raw.get("goals", [])
    ]

    return AthleteConfig(
        name=a.get("name", "athlete"),
        weight_kg=weight,
        ftp=ftp,
        max_hr=max_hr,
        lthr=lthr,
        resting_hr=resting_hr,
        weekly_hours=float(av.get("weekly_hours_target", 5)),
        weekday_max_min=int(av.get("weekday_max_minutes", 60)),
        rest_days=av.get("rest_days", ["Monday"]),
        preferred_quality_days=av.get("preferred_quality_days", ["Tuesday", "Thursday"]),
        goals=goals,
        power_zones=coggan_power_zones(ftp),
        hr_zones=coggan_hr_zones(lthr),
        raw=raw,
    )


def coggan_power_zones(ftp: float) -> list[Zone]:
    """Coggan 7-zone power model, as % of FTP."""
    inf = float("inf")
    # (name, low_pct, high_pct)
    spec = [
        ("Z1 Active Recovery", 0.00, 0.55),
        ("Z2 Endurance",       0.56, 0.75),
        ("Z3 Tempo",           0.76, 0.90),
        ("Z4 Threshold",       0.91, 1.05),
        ("Z5 VO2max",          1.06, 1.20),
        ("Z6 Anaerobic",       1.21, 1.50),
        ("Z7 Neuromuscular",   1.51, 10.0),
    ]
    zones = []
    for i, (name, lo, hi) in enumerate(spec):
        low_w = round(ftp * lo)
        high_w = round(ftp * hi) if i < len(spec) - 1 else inf
        zones.append(Zone(name=name, low=low_w, high=high_w))
    return zones


def coggan_hr_zones(lthr: float) -> list[Zone]:
    """Coggan 5-zone HR model, as % of LTHR."""
    inf = float("inf")
    spec = [
        ("Z1 Active Recovery", 0.00, 0.68),
        ("Z2 Endurance",       0.69, 0.83),
        ("Z3 Tempo",           0.84, 0.94),
        ("Z4 Threshold",       0.95, 1.05),
        ("Z5 VO2max+",         1.06, 10.0),
    ]
    zones = []
    for i, (name, lo, hi) in enumerate(spec):
        low_bpm = round(lthr * lo)
        high_bpm = round(lthr * hi) if i < len(spec) - 1 else inf
        zones.append(Zone(name=name, low=low_bpm, high=high_bpm))
    return zones


def primary_goal(cfg: AthleteConfig) -> Goal | None:
    """Return the A-priority goal with the earliest date, else earliest goal."""
    if not cfg.goals:
        return None
    a_goals = [g for g in cfg.goals if g.priority == "A"]
    pool = a_goals if a_goals else cfg.goals
    return min(pool, key=lambda g: g.date)
