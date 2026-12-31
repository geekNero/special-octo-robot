"""Local, rolling task activity. The caller owns the task transaction."""

import json
from datetime import date, timedelta

from . import journal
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
            db.execute(
                """DELETE FROM sync_metadata WHERE key GLOB 'plan:*'
                       AND substr(key,6,10) NOT BETWEEN ? AND ?""",
                bounds,
            )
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


def selected_tasks(db, day):
    return {
        row[0]
        for row in db.execute(
            "SELECT task_uuid FROM daily_activity WHERE date=? AND selected=1",
            (day.isoformat(),),
        )
    }


def apply_selection(db, entity, day, selected, op=None):
    """Each task has an independent last-write-wins selection on each local day."""
    today = date.today()
    if not first_day(today) <= day <= today:
        return
    if op is not None:
        # Plan clocks expire with activity and stay out of snapshot field clocks.
        key = f"plan:{day}:{entity}"
        stamp = journal.stamp(op)
        if stamp <= json.loads(journal.metadata(db, key, "[]")):
            return
        journal.put(db, key, json.dumps(stamp))
    db.execute(
        """INSERT INTO daily_activity(date,task_uuid,selected) VALUES(?,?,?)
           ON CONFLICT(date,task_uuid) DO UPDATE SET selected=excluded.selected""",
        (day.isoformat(), entity, selected),
    )


def set_selected(db, entity, selected, action_ns):
    """Commit one toggle inside the caller's task transaction."""
    day = date.fromtimestamp(action_ns // 1_000_000_000)
    today = date.today()
    if not first_day(today) <= day <= today:
        raise ValueError("This plan has expired. Undo the selection.")
    current = db.execute(
        "SELECT selected FROM daily_activity WHERE date=? AND task_uuid=?",
        (day.isoformat(), entity),
    ).fetchone()
    if bool(current and current[0]) == selected:
        raise ValueError("Plan changed in another window. Undo the conflicting edit.")
    # A 3.0 peer accepts a zero delta and retains the extended payload. An
    # unknown operation kind would instead block all subsequent sequences.
    op = journal.record(
        db,
        "task.time_adjust",
        entity,
        action_ns=action_ns,
        minutes=0,
        plan_selected=selected,
    )
    apply_selection(db, entity, day, selected, op)
