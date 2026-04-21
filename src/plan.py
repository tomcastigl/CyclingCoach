"""Generate a week-by-week training plan from now to the A-race.

Tailored to: 50 km mixed climb/flat race + 30-min steep climb PR.
Respects: weekday ≤ 60 min, long ride on Saturday, 4-6 h/week.

Periodization: build -> peak -> taper, with each week alternating:
  Tue: quality session #1 (threshold / sweet-spot / VO2 — rotating)
  Thu: quality session #2 (different system from Tue)
  Sat: long endurance (with race-specific efforts in later weeks)
  Wed/Sun optional easy spin if time allows

The plan is deterministic for a given athlete config and run date.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable

from .config import AthleteConfig, Goal, primary_goal


@dataclass
class Session:
    day: date
    day_name: str
    title: str
    duration_min: int
    intensity: str       # 'rest'|'easy'|'endurance'|'tempo'|'sweet_spot'|'threshold'|'vo2'|'race'
    description: str
    tss_target: int


@dataclass
class Week:
    index: int            # 0 = current week
    start: date
    phase: str            # 'build'|'build2'|'peak'|'taper'|'race'
    weekly_hours: float
    weekly_tss: int
    sessions: list[Session]
    focus: str


# ---------- session templates ----------
def _pct(ftp: float, lo: float, hi: float) -> str:
    return f"{int(round(ftp * lo))}-{int(round(ftp * hi))}W"


def sst_session(d: date, ftp: float, minutes: int = 60) -> Session:
    work = max(20, min(40, minutes - 20))
    desc = (
        f"Warm-up 10 min easy, then 2 × {work // 2}min Sweet Spot "
        f"@ {_pct(ftp, 0.88, 0.93)} w/ 5 min easy between, "
        f"cool-down 5 min."
    )
    return Session(d, d.strftime("%A"), "Sweet Spot 2×", minutes, "sweet_spot", desc,
                   tss_target=int(minutes * 1.0))


def threshold_session(d: date, ftp: float, minutes: int = 60) -> Session:
    if minutes >= 75:
        desc = (f"Warm-up 12 min, 3 × 12 min @ {_pct(ftp, 0.96, 1.00)} (Z4 threshold), "
                f"5 min easy between. Cool-down 7 min.")
    else:
        desc = (f"Warm-up 10 min, 2 × 15-20 min @ {_pct(ftp, 0.96, 1.00)} (Z4 threshold), "
                f"5 min easy between. Cool-down 5 min.")
    return Session(d, d.strftime("%A"), "Threshold 2-3×", minutes, "threshold", desc,
                   tss_target=int(minutes * 1.1))


def vo2_session(d: date, ftp: float, minutes: int = 60) -> Session:
    desc = (
        f"Warm-up 15 min (build to Z3 last 3 min). "
        f"6 × 3 min @ {_pct(ftp, 1.10, 1.20)} (VO2max), 3 min easy between. "
        f"Cool-down 9 min. Aim to finish last interval at the same power as the first."
    )
    return Session(d, d.strftime("%A"), "VO2max 6×3", minutes, "vo2", desc,
                   tss_target=int(minutes * 1.15))


def vo2_short_session(d: date, ftp: float, minutes: int = 60) -> Session:
    desc = (
        f"Warm-up 15 min. 8 × 90 s @ {_pct(ftp, 1.15, 1.25)} with 90 s easy between. "
        f"Then 5 min tempo @ {_pct(ftp, 0.80, 0.88)}. Cool-down 10 min."
    )
    return Session(d, d.strftime("%A"), "VO2 short 8×90s", minutes, "vo2", desc,
                   tss_target=int(minutes * 1.1))


def over_under_session(d: date, ftp: float, minutes: int = 60) -> Session:
    desc = (
        f"Warm-up 12 min. 2 × 12 min over/under: 2 min @ {_pct(ftp, 0.95, 0.98)} then "
        f"1 min @ {_pct(ftp, 1.05, 1.08)}, repeated 4 times per block. 6 min easy between blocks. "
        f"Cool-down 6 min. Best for threshold-above resilience — critical for the climb PR."
    )
    return Session(d, d.strftime("%A"), "Over-Unders 2×12", minutes, "threshold", desc,
                   tss_target=int(minutes * 1.15))


def climb_specific_session(d: date, ftp: float, minutes: int = 60) -> Session:
    desc = (
        f"Warm-up 10 min. 3 × 8 min steady climb @ {_pct(ftp, 0.95, 1.02)} in a harder gear "
        f"(60-70 rpm to mimic steep gradient), 4 min easy spin between. Cool-down 6 min."
    )
    return Session(d, d.strftime("%A"), "Climb-specific 3×8", minutes, "threshold", desc,
                   tss_target=int(minutes * 1.05))


def endurance_long(d: date, ftp: float, minutes: int, with_efforts: str | None = None) -> Session:
    if with_efforts == "tempo":
        desc = (f"Z2 endurance @ {_pct(ftp, 0.60, 0.75)} with 2 × 15 min tempo "
                f"@ {_pct(ftp, 0.80, 0.90)} in the second half.")
        title = "Long w/ tempo"
        intensity = "tempo"
        tss_per_min = 0.9
    elif with_efforts == "threshold":
        desc = (f"Z2 @ {_pct(ftp, 0.60, 0.75)} with 3 × 8 min threshold "
                f"@ {_pct(ftp, 0.95, 1.00)} on climbs if possible.")
        title = "Long w/ threshold climbs"
        intensity = "threshold"
        tss_per_min = 0.95
    elif with_efforts == "race_sim":
        desc = (f"Race simulation: Z2 warm-up 30 min, then target race pace "
                f"for ~45 min (IF 0.80-0.85), with one 5 min max effort to practice climb. "
                f"Finish Z2.")
        title = "Race simulation"
        intensity = "tempo"
        tss_per_min = 1.0
    else:
        desc = f"Steady Z2 endurance @ {_pct(ftp, 0.60, 0.75)}. HR cap: LTHR − 20."
        title = "Long Z2"
        intensity = "endurance"
        tss_per_min = 0.55
    return Session(d, d.strftime("%A"), title, minutes, intensity, desc,
                   tss_target=int(minutes * tss_per_min))


def easy_spin(d: date, minutes: int = 45) -> Session:
    return Session(d, d.strftime("%A"), "Easy spin", minutes, "easy",
                   "Recovery spin, cadence 90+, power well below Z2. Optional — skip if tired.",
                   tss_target=int(minutes * 0.35))


def rest(d: date) -> Session:
    return Session(d, d.strftime("%A"), "Rest", 0, "rest", "Full rest day.", tss_target=0)


def climb_pr_attempt(d: date, ftp: float) -> Session:
    desc = (
        f"CLIMB PR DAY. Warm-up 25 min (build 15 min Z1→Z3 + 3 × 30 s openers). "
        f"Then 30 min all-out climb, pacing target: first 5 min at {_pct(ftp, 1.00, 1.03)}, "
        f"settle into {_pct(ftp, 0.98, 1.02)} for 15 min, finish hard last 10 min. "
        f"Cool-down 15 min easy."
    )
    return Session(d, d.strftime("%A"), "30-min Climb PR attempt", 75, "race", desc,
                   tss_target=95)


def race_day(d: date, goal: Goal) -> Session:
    dist = goal.raw.get("distance_km", 50)
    return Session(d, d.strftime("%A"), f"RACE: {goal.name}",
                   duration_min=int(dist * 2.2), intensity="race",
                   description=(
                       "Race day. Warm-up 20 min with openers. Pace by feel and power — "
                       "don't redline on the first climb. Fuel 60-90 g carbs/h."),
                   tss_target=int(dist * 2.2))


# ---------- plan logic ----------
def _phase_for(weeks_to_race: int) -> str:
    if weeks_to_race <= 0:
        return "race"
    if weeks_to_race == 1:
        return "taper"
    if weeks_to_race <= 3:
        return "peak"
    if weeks_to_race <= 7:
        return "build2"
    return "build"


def _weekly_volume_h(phase: str, target_hours: float) -> float:
    mult = {
        "build":  0.95,
        "build2": 1.05,
        "peak":   1.00,
        "taper":  0.60,
        "race":   0.75,
    }[phase]
    return round(target_hours * mult, 1)


def _session_picker(phase: str, ftp: float, day: date, slot: str,
                    minutes: int, week_index_in_phase: int,
                    weeks_to_race: int) -> Session:
    """Choose the quality session for a given slot based on phase + rotation.

    slot in {'tue', 'thu'}.
    """
    if phase == "build":
        if slot == "tue":
            # SST / threshold alternation
            return sst_session(day, ftp, minutes) if week_index_in_phase % 2 == 0 \
                else threshold_session(day, ftp, minutes)
        else:
            return vo2_short_session(day, ftp, minutes) if week_index_in_phase % 2 == 0 \
                else over_under_session(day, ftp, minutes)

    if phase == "build2":
        if slot == "tue":
            return threshold_session(day, ftp, minutes) if week_index_in_phase % 2 == 0 \
                else over_under_session(day, ftp, minutes)
        else:
            return vo2_session(day, ftp, minutes)

    if phase == "peak":
        # Heavy race-specific: VO2 + climb-specific threshold
        if slot == "tue":
            return vo2_session(day, ftp, minutes)
        else:
            return climb_specific_session(day, ftp, minutes)

    if phase == "taper":
        if slot == "tue":
            return threshold_session(day, ftp, max(45, minutes - 15))
        else:
            # openers
            s = vo2_short_session(day, ftp, 45)
            s.title = "Openers"
            s.description = ("Warm-up 15 min. 4 × 1 min fast @ VO2 with 2 min easy, "
                             "then 3 × 20 s sprint efforts. Cool-down 10 min.")
            return s

    return easy_spin(day, minutes)


def _long_ride_minutes(phase: str, weekly_hours: float) -> int:
    # Long ride is typically 35-50% of weekly volume, bounded.
    h = weekly_hours
    mapping = {
        "build": (0.40, 90, 150),
        "build2": (0.45, 105, 180),
        "peak":  (0.45, 90, 165),
        "taper": (0.35, 60, 90),
        "race":  (0.00, 30, 40),
    }
    frac, lo, hi = mapping[phase]
    target = int(round(h * 60 * frac))
    return max(lo, min(hi, target))


def _long_ride_efforts(phase: str, weeks_to_race: int) -> str | None:
    if phase == "build":
        return None
    if phase == "build2":
        return "tempo"
    if phase == "peak":
        return "threshold" if weeks_to_race > 2 else "race_sim"
    return None


def build_plan(cfg: AthleteConfig, today: date | None = None) -> list[Week]:
    today = today or date.today()
    goal = primary_goal(cfg)
    if goal is None:
        raise ValueError("No goal found in athlete.yaml")

    climb_pr_goal = next((g for g in cfg.goals if g.kind == "climb_pr"), None)

    # Plan spans from the current week's Monday to the race week.
    start_monday = today - timedelta(days=today.weekday())
    race_monday = goal.date - timedelta(days=goal.date.weekday())
    n_weeks = max(1, ((race_monday - start_monday).days // 7) + 1)

    weeks: list[Week] = []
    phase_week_counter = {"build": 0, "build2": 0, "peak": 0, "taper": 0, "race": 0}
    for i in range(n_weeks):
        wstart = start_monday + timedelta(weeks=i)
        weeks_to_race = (race_monday - wstart).days // 7
        phase = _phase_for(weeks_to_race)
        phase_week_counter[phase] += 1
        phase_idx = phase_week_counter[phase] - 1
        weekly_h = _weekly_volume_h(phase, cfg.weekly_hours)

        # Build one session per day Mon-Sun.
        week_days = [wstart + timedelta(days=d) for d in range(7)]
        # Default: everything is rest; then overwrite the specific days we use.
        sessions: list[Session] = [rest(d) for d in week_days]

        # Tuesday quality
        tue_min = min(cfg.weekday_max_min, 60)
        sessions[1] = _session_picker(phase, cfg.ftp, week_days[1], "tue", tue_min,
                                      phase_idx, weeks_to_race)
        # Wednesday: easy spin if we have the volume budget
        if weekly_h >= 5 and phase not in ("taper", "race"):
            sessions[2] = easy_spin(week_days[2], 40)
        # Thursday quality
        thu_min = min(cfg.weekday_max_min, 60)
        sessions[3] = _session_picker(phase, cfg.ftp, week_days[3], "thu", thu_min,
                                      phase_idx, weeks_to_race)
        # Friday rest (default)

        # Weekend: default long ride Saturday, optional easy Sunday.
        long_min = _long_ride_minutes(phase, weekly_h)
        efforts = _long_ride_efforts(phase, weeks_to_race)
        sessions[5] = endurance_long(week_days[5], cfg.ftp, long_min, with_efforts=efforts)
        if weekly_h >= 5.5 and phase not in ("taper",):
            easy = endurance_long(week_days[6], cfg.ftp, 60, None)
            easy.title = "Easy Z2"
            sessions[6] = easy

        # Race week overrides — put the race on its actual weekday.
        race_in_week = wstart <= goal.date <= wstart + timedelta(days=6)
        climb_in_week = (climb_pr_goal is not None
                         and wstart <= climb_pr_goal.date <= wstart + timedelta(days=6))
        if race_in_week:
            race_idx = goal.date.weekday()
            # Everything after Tuesday becomes rest or very easy, except Thursday openers.
            sessions[5] = rest(week_days[5])
            sessions[6] = rest(week_days[6])
            # Day before race: very short openers.
            prev_idx = race_idx - 1 if race_idx > 0 else None
            if prev_idx is not None and prev_idx >= 2:
                openers = vo2_short_session(week_days[prev_idx], cfg.ftp, 30)
                openers.title = "Pre-race openers"
                openers.description = (
                    "15 min easy, 3 × 1 min at race effort with 2 min easy, "
                    "5 × 10 s sprints with 50 s easy. 5 min easy spin.")
                openers.duration_min = 30
                openers.tss_target = 25
                sessions[prev_idx] = openers
            sessions[race_idx] = race_day(goal.date, goal)
        elif climb_in_week:
            idx = climb_pr_goal.date.weekday()
            # Move climb PR to its actual day, clear other weekend workload.
            sessions[5] = rest(week_days[5])
            sessions[6] = rest(week_days[6])
            if idx >= 2:
                sessions[idx - 1] = easy_spin(week_days[idx - 1], 30)
            sessions[idx] = climb_pr_attempt(climb_pr_goal.date, cfg.ftp)

        focus = {
            "build":  "Aerobic base + sweet-spot/threshold introduction",
            "build2": "Threshold volume + VO2 introduction, long-ride tempo",
            "peak":   "Race-specific: VO2 + climb-specific threshold, race-sim Saturdays",
            "taper":  "Sharpen: short quality + openers, cut volume ~40%",
            "race":   "Openers, rest, race",
        }[phase]

        total_tss = sum(s.tss_target for s in sessions)

        weeks.append(Week(
            index=i,
            start=wstart,
            phase=phase,
            weekly_hours=weekly_h,
            weekly_tss=total_tss,
            sessions=sessions,
            focus=focus,
        ))
    return weeks


def plan_to_markdown(weeks: list[Week], cfg: AthleteConfig) -> str:
    out = []
    goal = primary_goal(cfg)
    out.append(f"# Training plan — {cfg.name}")
    out.append("")
    out.append(f"**Primary goal:** {goal.name} on {goal.date}")
    climb = next((g for g in cfg.goals if g.kind == 'climb_pr'), None)
    if climb:
        out.append(f"**Secondary goal:** {climb.name} on {climb.date}")
    out.append(f"**FTP:** {int(cfg.ftp)} W — **LTHR:** {int(cfg.lthr)} bpm — "
               f"**Weight:** {cfg.weight_kg} kg  (W/kg FTP: {cfg.ftp/cfg.weight_kg:.2f})")
    out.append(f"**Weekly target:** ~{cfg.weekly_hours}h  —  weekday cap {cfg.weekday_max_min} min")
    out.append("")
    out.append("Phases: **build** (base + SST/threshold) → **build2** (threshold volume + VO2) → "
               "**peak** (race-specific) → **taper** → **race**.")
    out.append("")
    for w in weeks:
        out.append(f"## Week {w.index + 1} — {w.start.isoformat()}  ·  "
                   f"{w.phase.upper()}  ·  {w.weekly_hours:.1f}h  ·  TSS≈{w.weekly_tss}")
        out.append(f"_Focus:_ {w.focus}")
        out.append("")
        out.append("| Day | Session | Duration | Target |")
        out.append("|---|---|---|---|")
        for s in w.sessions:
            if s.intensity == "rest":
                dur = "—"
            else:
                dur = f"{s.duration_min} min"
            out.append(f"| {s.day_name[:3]} {s.day.strftime('%b %d')} | "
                       f"**{s.title}** | {dur} | {s.description} |")
        out.append("")
    out.append("")
    out.append("## Notes on execution")
    out.append("- **HR cap on long rides:** keep average below LTHR − 20 bpm "
               f"(~{int(cfg.lthr - 20)} bpm) unless the session calls for efforts.")
    out.append("- **Fueling over 2h:** 60-90 g carbs/h, sip consistently.")
    out.append("- **If you miss a day:** skip the easy spin before skipping the Saturday long.")
    out.append("- **If legs are dead on quality day:** swap to easy spin, don't grind.")
    out.append(f"- **Re-estimate FTP every 3 weeks** from the data: `coach estimate-ftp`.")
    return "\n".join(out)
