"""Daily activity is a local projection of committed task changes."""

import asyncio
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

import pytest

from app import activity, application, database, mail_sync, snapshots, sync
from app.config import data_paths
from app.models import Status
from app.picker import Browser, load_tasks
from app.terminal import Picker


def rows(db):
    return {
        (day, task): (selected, completed, minutes)
        for day, task, selected, completed, minutes in db.execute(
            "SELECT date,task_uuid,selected,completed,time_spent FROM daily_activity"
        )
    }


def entity(db, task_id=1, target=1):
    return db.execute(
        "SELECT uuid FROM tasks WHERE list_id=? AND id=?", (target, task_id)
    ).fetchone()[0]


def stamp(day, hour=12):
    return (
        int(datetime.combine(day, datetime.min.time()).replace(hour=hour).timestamp())
        * 10**9
    )


@pytest.fixture
def today(monkeypatch):
    # Keep tests deterministic even when the suite itself straddles midnight.
    class Calendar(date):
        @classmethod
        def today(cls):
            return date(2026, 1, 3)

    monkeypatch.setattr(activity, "date", Calendar)
    monkeypatch.setattr(time, "time_ns", lambda: stamp(Calendar.today()))
    monkeypatch.setattr("app.undo.time_ns", time.time_ns)
    return Calendar.today()


def test_direct_cli_minutes_and_completion_across_lists(db, run, today):
    run("add", "First")
    run("lists", "create", "Lab")
    run("add", "Second", "-tb", "Lab")
    assert rows(db) == {}
    run("task", "-id", "1", "-tm", "20")
    run("edit", "1", "-tm", "-7", "-c")
    run("edit", "1", "-tb", "Lab", "-tm", "5")
    first = (today.isoformat(), entity(db))
    second = (today.isoformat(), entity(db, target=2))
    assert rows(db) == {first: (0, 1, 13), second: (0, 0, 5)}
    assert application.get_task(db, 1, 1).time_spent == 13
    assert not sync.pending(db)
    run("lists", "delete", "Lab")
    assert rows(db)[second] == (0, 0, 5)


@pytest.mark.parametrize("enabled", [False, True])
def test_tree_transitions_and_signed_corrections(db, today, enabled):
    if enabled:
        sync.enable(db)
    yesterday = today - timedelta(days=1)
    application.add_task(db, "tasks", "Parent")
    application.add_task(db, "tasks", "Child", parent_id=1)
    application.add_task(db, "tasks", "Leaf", parent_id=2)
    application.edit_task(
        db, "tasks", 2, status=Status.DONE, minutes=12, action_ns=stamp(yesterday)
    )
    application.edit_task(db, "tasks", 3, status=Status.PENDING)
    parent, child, leaf = (entity(db, i) for i in range(1, 4))
    day = today.isoformat()
    with db:
        db.execute(
            "INSERT INTO daily_activity(date,task_uuid,selected) VALUES(?,?,1)",
            (day, parent),
        )
    application.edit_task(db, "tasks", 1, status=Status.DONE, minutes=9)
    application.edit_task(db, "tasks", 1, status=Status.DONE)
    assert rows(db) == {
        (yesterday.isoformat(), child): (0, 1, 12),
        (yesterday.isoformat(), leaf): (0, 1, 0),
        (day, parent): (1, 1, 9),
        (day, leaf): (0, 1, 0),
    }
    application.edit_task(db, "tasks", 1, status=Status.ACTIVE, minutes=-4)
    application.edit_task(db, "tasks", 2, status=Status.PENDING, minutes=-2)
    assert rows(db)[day, parent] == (1, 0, 5)
    assert rows(db)[day, child] == (0, 0, -2)
    assert rows(db)[yesterday.isoformat(), child] == (0, 1, 12)
    application.edit_task(db, "tasks", 1, status=Status.DONE)
    saved = rows(db)
    assert saved[day, parent] == (1, 1, 5)
    assert saved[day, child] == (0, 1, -2)
    application.edit_task(db, "tasks", 1, delete=True)
    assert rows(db) == saved


def test_deferred_edits_use_action_time_and_undo_leaves_no_activity(
    db, picker, today, monkeypatch
):
    application.add_task(db, "tasks", "Work")
    task = entity(db)
    yesterday = today - timedelta(days=1)
    midnight = stamp(today, 0)
    ticks = iter([midnight - 1, midnight, midnight + 1])
    monkeypatch.setattr("app.undo.time_ns", lambda: next(ticks))
    ui = Picker(Browser(load_tasks(db, "tasks"), "tasks", db=db))
    ui.save(minutes=8)
    ui.save(minutes=4)
    ui.press("c")
    ui.press("u")
    assert rows(db) == {}
    assert ui.flush()
    assert rows(db) == {
        (yesterday.isoformat(), task): (0, 0, 8),
        (today.isoformat(), task): (0, 0, 4),
    }


def test_failed_batch_rolls_back_activity_and_sync(db, picker, today):
    application.add_task(db, "tasks", "Work")
    sync.enable(db)
    ui = Picker(Browser(load_tasks(db, "tasks"), "tasks", db=db))
    ui.save(minutes=3)
    ui.press("c")
    db.execute("""CREATE TRIGGER reject BEFORE UPDATE ON daily_activity
                  BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
    assert not ui.flush()
    assert rows(db) == {} and not sync.pending(db)
    assert application.get_task(db, 1, 1).time_spent == 0
    db.execute("DROP TRIGGER reject")
    assert ui.flush()
    assert rows(db) == {(today.isoformat(), entity(db)): (0, 1, 3)}
    assert len(sync.pending(db)) == 2


def test_expiry_keeps_seven_dates_and_survives_long_absence(db, today, monkeypatch):
    application.add_task(db, "tasks", "Work")
    for i in range(10):
        day = today - timedelta(days=i)
        application.edit_task(db, "tasks", 1, minutes=1, action_ns=stamp(day))
    assert len(rows(db)) == 7
    assert application.get_task(db, 1, 1).time_spent == 10
    application.add_task(db, "tasks", "Another", status=Status.DONE)
    assert len(rows(db)) == 8
    monkeypatch.setattr(activity.date, "today", lambda: today + timedelta(days=1))
    reopened, saved = database.connect(*data_paths())
    with closing(reopened):
        assert saved is None
        assert len(rows(reopened)) == 7
        assert min(rows(reopened))[0] == (today - timedelta(days=5)).isoformat()
    monkeypatch.setattr(activity.date, "today", lambda: today + timedelta(days=10))
    reopened, _ = database.connect(*data_paths())
    with closing(reopened):
        assert rows(reopened) == {}
        assert application.get_task(reopened, 1, 1).time_spent == 10


def test_idle_offline_editor_expires_old_activity_at_midnight(
    db, today, picker, monkeypatch
):
    application.add_task(db, "tasks", "Work")
    application.edit_task(
        db, "tasks", 1, minutes=13, action_ns=stamp(today - timedelta(days=6))
    )
    ui = Picker(Browser(load_tasks(db, "tasks"), "tasks", db=db))
    ui.save(minutes=2)
    monkeypatch.setattr("app.terminal.date", activity.date)

    async def cross_midnight(delay):
        if activity.date.today() != today:
            raise asyncio.CancelledError
        monkeypatch.setattr(activity.date, "today", lambda: today + timedelta(days=1))

    monkeypatch.setattr(asyncio, "sleep", cross_midnight)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(ui.watch_changes())
    assert not rows(db) and len(ui.browser.history.pending) == 1
    assert ui.flush()
    assert rows(db) == {(today.isoformat(), entity(db)): (0, 0, 2)}


@pytest.fixture
def peer(db, tmp_path):
    other, _ = database.connect(tmp_path / "other.db", tmp_path / "other.json")
    with closing(other):
        db.backup(other)
        sync.enable(db)
        sync.enable(other)
        yield other


def test_remote_replay_counts_effective_changes_once_and_skips_expired_activity(
    db, peer, today
):
    application.add_task(db, "tasks", "Old")
    application.edit_task(db, "tasks", 1, minutes=50, status=Status.DONE)
    ops = sync.pending(db)
    old = stamp(today - timedelta(days=7))
    for i, op in enumerate(ops):
        op["created_at"] = old + i
    assert sync.replay(peer, ops) == 3
    assert not rows(peer)
    task = application.get_task(peer, 1, 1)
    assert task.status == Status.DONE and task.time_spent == 50
    assert sync.checkpoint(peer)[ops[0]["device_id"]] == 3
    application.add_task(db, "tasks", "New", status=Status.DONE)
    application.edit_task(db, "tasks", 2, minutes=15)
    application.edit_task(db, "tasks", 2, status=Status.ACTIVE, minutes=-3)
    recent = sync.pending(db)[3:]
    assert sync.replay(peer, recent[:1]) == 1
    assert rows(peer) == {(today.isoformat(), entity(db, 2)): (0, 1, 0)}
    assert sync.replay(peer, recent) == 3
    assert sync.replay(peer, ops + recent) == 0
    assert rows(peer) == {(today.isoformat(), entity(db, 2)): (0, 0, 12)}


def test_stale_remote_completion_and_failed_batch_leave_no_activity(db, peer, today):
    application.add_task(db, "tasks", "Shared")
    sync.replay(peer, sync.pending(db))
    application.edit_task(
        peer, "tasks", 1, status=Status.ACTIVE, action_ns=stamp(today, 15)
    )
    application.edit_task(
        db, "tasks", 1, status=Status.DONE, action_ns=stamp(today, 14)
    )
    assert sync.replay(peer, sync.pending(db)) == 1
    assert not rows(peer)
    assert application.get_task(peer, 1, 1).status == Status.ACTIVE
    application.edit_task(db, "tasks", 1, minutes=10)
    op = sync.pending(db)[-1]
    with pytest.raises(sync.Conflict):
        sync.replay(peer, [op, {**op, "sequence": op["sequence"] + 2}])
    assert not rows(peer)
    assert application.get_task(peer, 1, 1).time_spent == 0


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="POSIX time zones")
def test_remote_event_uses_receivers_local_date(db, peer, today, monkeypatch):
    application.add_task(db, "tasks", "Work")
    application.edit_task(db, "tasks", 1, minutes=4)
    ops = sync.pending(db)
    utc = datetime(2026, 1, 3, 1, tzinfo=timezone.utc)
    ops[-1]["created_at"] = int(utc.timestamp()) * 10**9
    try:
        with monkeypatch.context() as zone:
            zone.setenv("TZ", "UTC+8")
            time.tzset()
            sync.replay(peer, ops)
    finally:
        time.tzset()
    assert rows(peer) == {("2026-01-02", entity(db)): (0, 0, 4)}


def test_snapshot_omits_activity_and_restore_clears_old_workspace(db, today, tmp_path):
    sync.enable(db)
    application.add_task(db, "tasks", "Shared", status=Status.DONE)
    application.edit_task(db, "tasks", 1, minutes=30)
    baseline = mail_sync.snapshot(db)
    assert set(baseline["data"]) == {"lists", "clocks"}
    snapshots.verify(baseline)
    other, _ = database.connect(tmp_path / "other.db", tmp_path / "other.json")
    with closing(other):
        application.add_task(other, "tasks", "Local", status=Status.DONE)
        assert rows(other)
        with database.write(other):
            snapshots.restore(other, baseline)
        assert not rows(other)
        assert application.get_task(other, 1, 1).time_spent == 30
        assert sync.replay(other, sync.pending(db)) == 0
        assert not rows(other)
        application.edit_task(db, "tasks", 1, minutes=5)
        assert sync.replay(other, sync.pending(db)) == 1
        assert rows(other) == {(today.isoformat(), entity(db)): (0, 0, 5)}
