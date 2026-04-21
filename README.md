# CyclingCoach

Analyze your Strava rides and assess your training — read-only, local, no data leaves your machine other than Strava GETs.

**Scope of Strava access:** `activity:read_all` only. The code never creates, updates, or deletes anything on your Strava account.

## What it does

1. Pulls every ride since a chosen date (defaults to Jan 1 2025) with streams (HR/power/cadence/GPS) and laps (interval structure).
2. Computes per-ride metrics: NP, IF, TSS, mean-max power curve, zone time, and classifies each ride into a workout type (threshold / VO2 / sweet-spot / endurance / mixed / etc.) from your lap structure.
3. Builds progression: weekly volume + TSS, CTL / ATL / TSB (fitness / fatigue / form), month-by-month power curve.
4. Writes a narrative **insights** report — what's going well, what's not, year-over-year comparison, consistency assessment (dark weeks count).
5. (Optional) Generates a week-by-week training plan to a target race date.

## Quickstart

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install -e .

# 1. Create config/.env with your Strava app credentials:
#    STRAVA_CLIENT_ID=...
#    STRAVA_CLIENT_SECRET=...
# then run OAuth (read-only scope):
coach auth

# 2. Edit config/athlete.yaml with FTP, max HR, weight, goals.

# 3. Fetch + analyze
coach fetch --since 2025-01-01
coach insights          # narrative assessment to stdout
coach report            # HTML dashboard at data/report/progression.html

# Optional: re-estimate FTP from your work-laps
coach estimate-ftp

# Optional: generate a rule-based training plan to training_plan.md
coach plan
```

## Commands

| Command | Purpose |
|---|---|
| `coach auth` | Strava OAuth flow, writes `config/.env` |
| `coach fetch --since YYYY-MM-DD` | Pull activities + streams + laps into `data/` |
| `coach analyze` | One-shot summary of cached data |
| `coach insights` | Narrative findings (what's going well / not) |
| `coach report` | Build HTML report at `data/report/progression.html` |
| `coach estimate-ftp` | Re-estimate FTP from best work-lap + MMP |
| `coach plan` | Deterministic rule-based training plan |
| `coach all --since YYYY-MM-DD` | fetch → insights → report |

## Files

| Path | Purpose |
|---|---|
| `config/athlete.yaml` | FTP, max HR, weight, goals, availability — edit this |
| `config/.env` | Strava credentials (gitignored) |
| `data/activities.json` | Cached activity metadata |
| `data/streams/<id>.json` | Cached per-ride streams |
| `data/laps/<id>.json` | Cached per-ride laps (interval structure) |
| `data/report/progression.html` | Full dashboard |
| `data/report/{weekly,load,workouts,rides,monthly_mmp}.csv` | Tabular outputs |
| `training_plan.md` | Generated plan (if `coach plan` is run) |

## How the plan generator works

Deterministic Python (see `src/plan.py`), not an LLM. Session templates (sweet-spot, threshold, over-unders, VO2, climb-specific, etc.) are picked by phase (`build → build2 → peak → taper → race`) based on weeks-to-race and rotation index. Wattage targets come from your FTP. Pros: reproducible, free. Cons: doesn't know context that a coach would. Treat it as a starting structure you edit, not gospel.
