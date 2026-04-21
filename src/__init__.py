"""CyclingCoach — Strava analysis and training planning.

READ-ONLY: this package only reads activity data from Strava.
It never creates, updates, or deletes activities. The OAuth scope
requested is `activity:read_all` — Strava does not allow write
operations with that scope.
"""

__version__ = "0.2.0"
