"""Local, rolling task activity. The caller owns the task transaction."""

from datetime import date, timedelta

from .models import Status


def first_day(today):
    return today - timedelta(days=6)


def rollover(db, previous=None):
    """Check on open and across midnight, outside any user transaction."""
    today = date.today()
    if today == previous:
        return today
    bounds = (first_day(today).isoformat(), today.isoformat())
    stale = "date < ? OR date > ?"
    # Opening a normal read-only view should not take a write lock.
    if db.execute(
        f"SELECT 1 FROM daily_activity WHERE {stale} LIMIT 1", bounds
    ).fetchone():
        with db:
            db.execute(f"DELETE FROM daily_activity WHERE {stale}", bounds)
    return today


def record(db, entity, timestamp, *, before=None, status=None, minutes=0):
    """Attribute effective transitions and signed adjustments to the action day."""
    completed = status == Status.DONE and before != Status.DONE
    reopened = before == Status.DONE and status is not None and status != Status.DONE
    if not (completed or reopened or minutes):
        return
    day = date.fromtimestamp(timestamp)
    today = date.today()
    if not first_day(today) <= day <= today:
        return

    key = (day.isoformat(), entity)
    if reopened:
        # A later day's reopen must leave earlier completions intact.
        db.execute(
            "UPDATE daily_activity SET completed=0 WHERE date=? AND task_uuid=?", key
        )
    if completed or minutes:
        db.execute(
            """INSERT INTO daily_activity(date,task_uuid,completed,time_spent)
               VALUES(?,?,?,?) ON CONFLICT(date,task_uuid) DO UPDATE SET
               completed=max(completed,excluded.completed),
               time_spent=time_spent+excluded.time_spent""",
            (*key, completed, minutes),
        )
