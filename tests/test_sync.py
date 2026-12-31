"""Two independent offline devices, starting from the same pre-setup database."""

import json
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta
from uuid import UUID

import pytest

from app import activity, application, database, journal, mail_sync, snapshots, sync
from app.config import data_paths
from app.migrations import SCHEMA
from app.models import Status


@pytest.fixture
def peer(db, tmp_path):
    # Phase 2 will provision this shared baseline from an encrypted snapshot.
    other, _ = database.connect(tmp_path / "peer.db", tmp_path / "other.json")
    with closing(other):
        db.backup(other)
        assert sync.enable(db) != sync.enable(other)
        yield other


def deliver(source, destination):
    ops = json.loads(json.dumps(sync.pending(source)))
    assert sync.replay(destination, ops) == len(ops)
    assert sync.replay(destination, ops) == 0
    sync.acknowledge(source, ops)
    assert sync.pending(source) == []
    return ops


def test_upgrade_preserves_data_and_makes_one_backup():
    path, config = data_paths()
    with closing(sqlite3.connect(path)) as old, old:
        for statement in SCHEMA:
            old.execute(statement)
        old.execute("PRAGMA user_version=1")
        old.execute("INSERT INTO task_lists(name,selected,next_id) VALUES('Lab',1,32)")
        old.execute("""INSERT INTO tasks(list_id,id,title,status,time_spent)
                       VALUES(1,14,'Study','In Progress',109)""")
    db, backup = database.connect(path, config)
    with closing(db):
        ids = [
            UUID(r[0])
            for r in db.execute(
                "SELECT uuid FROM tasks UNION ALL SELECT uuid FROM task_lists"
            )
        ]
        assert len(set(ids)) == 2
        assert database.current_list(db) == "Lab"
        assert application.get_task(db, 1, 14).time_spent == 109
        assert application.add_task(db, "Lab", "Next") == 32
        assert journal.device_id(db) is None
        assert sync.pending(db) == []
    with closing(sqlite3.connect(backup)) as original:
        assert original.execute("PRAGMA user_version").fetchone()[0] == 1
        assert original.execute("SELECT time_spent FROM tasks").fetchall() == [(109,)]
    db, saved = database.connect(path, config)
    with closing(db):
        assert saved is None
        assert (
            UUID(db.execute("SELECT uuid FROM tasks WHERE id=14").fetchone()[0])
            == ids[0]
        )


def test_all_lists_interactive_and_script_changes(db, peer, run, picker):
    run("lists", "create", "Lab")
    run("lists", "use", "Lab")
    picker("aProject\rAWrite tests\r\x7fLq")
    run("kanban")
    run("task", "-id", "2", "-tm", "60")
    run("add", "Independent", "-tb", "tasks")
    run("lists", "rename", "Lab", "Work")
    ops = deliver(db, peer)
    assert [op["kind"] for op in ops] == [
        "list.create",
        "task.create",
        "task.create",
        "task.status",
        "task.time_adjust",
        "task.create",
        "list.rename",
    ]
    assert database.current_list(peer) == "tasks"
    assert database.current_list(db) == "Work"
    assert database.list_names(peer) == ["tasks", "Work"]
    assert application.get_task(peer, 1, 1).title == "Independent"
    child = application.get_task(peer, 2, 2)
    assert child.parent_id == 1 and child.time_spent == 60
    assert application.get_task(peer, 2, 1).status == Status.ACTIVE
    assert sync.pending(peer) == []
    result = json.loads(run("list", "-st", "--json").output)
    assert not any("uuid" in row for row in result)


def test_restart_and_acknowledge_only_uploaded_operations(db, peer):
    device = journal.device_id(db)
    application.add_task(db, "tasks", "A")
    first = sync.pending(db)
    reopened, _ = database.connect(*data_paths())
    with closing(reopened):
        assert sync.enable(reopened) == device
        assert sync.pending(reopened) == first
        application.edit_task(reopened, "tasks", 1, minutes=10)
    assert sync.replay(peer, first) == 1
    assert sync.replay(db, first) == 0
    sync.acknowledge(db, first)
    sync.acknowledge(db, first)
    assert [op["sequence"] for op in sync.pending(db)] == [2]
    deliver(db, peer)
    assert application.get_task(peer, 1, 1).time_spent == 10
    assert sync.pending(peer) == []


def test_independent_edits_and_time_deltas(db, peer):
    application.add_task(db, "tasks", "Shared", deadline=date(2030, 10, 1))
    deliver(db, peer)
    application.edit_task(db, "tasks", 1, minutes=60, description="Desktop", priority=5)
    application.edit_task(
        peer, "tasks", 1, minutes=-5, clear_deadline=True, label="work"
    )
    deliver(db, peer)
    deliver(peer, db)
    task = application.get_task(peer, 1, 1)
    assert task == application.get_task(db, 1, 1)
    assert task.deadline is None and task.time_spent == 55
    assert task.priority == 5 and task.description == "Desktop" and task.label == "work"


def test_colliding_local_ids_and_cascades(db, peer):
    application.add_task(db, "tasks", "Root")
    application.add_task(db, "tasks", "Child", parent_id=1)
    application.add_task(peer, "tasks", "Other")
    deliver(db, peer)
    deliver(peer, db)
    assert application.get_task(peer, 1, 3).parent_id == 2
    application.edit_task(db, "tasks", 1, status=Status.DONE)
    deliver(db, peer)

    def completed(conn):
        return [
            tuple(r)
            for r in conn.execute(
                "SELECT uuid,completed_at FROM tasks WHERE status='Completed' ORDER BY uuid"
            )
        ]

    assert len(completed(peer)) == 2
    assert completed(db) == completed(peer)
    application.edit_task(peer, "tasks", 2, status=Status.PENDING)
    deliver(peer, db)
    assert application.get_task(db, 1, 1).status == Status.PENDING
    application.edit_task(db, "tasks", 1, delete=True)
    deliver(db, peer)
    assert [r[0] for r in peer.execute("SELECT title FROM tasks")] == ["Other"]


def test_delete_selected_list_chooses_local_fallback(db, peer):
    database.change_list(db, "add", "Second")
    database.change_list(db, "select", "Second")
    deliver(db, peer)
    database.change_list(db, "delete", "tasks")
    deliver(db, peer)
    assert database.current_list(peer) == "Second"


@pytest.mark.parametrize("delete", ["task", "list"])
def test_conflicting_batch_preserves_local_edits_and_rolls_back(db, peer, delete):
    database.change_list(db, "add", "Lab")
    application.add_task(db, "Lab", "Shared")
    deliver(db, peer)
    application.edit_task(peer, "Lab", 1, title="Local")
    application.add_task(db, "tasks", "Also rolled back")
    if delete == "list":
        database.change_list(db, "delete", "Lab")
    else:
        application.edit_task(db, "Lab", 1, delete=True)
    with pytest.raises(sync.Conflict):
        sync.replay(peer, sync.pending(db))
    assert application.list_tasks(peer, "tasks") == []
    assert application.get_task(peer, 2, 1).title == "Local"
    assert len(sync.pending(peer)) == 1
    assert len(sync.pending(db)) == 2


def test_reject_gaps_collisions_and_unknown_fields(db, peer):
    application.add_task(db, "tasks", "A")
    application.edit_task(db, "tasks", 1, priority=1)
    first, second = sync.pending(db)
    with pytest.raises(sync.Conflict):
        sync.replay(peer, [second])
    with pytest.raises(ValueError):
        sync.replay(
            peer,
            [first, dict(second, payload={"before": {"id": 1}, "after": {"id": 3}})],
        )
    assert application.list_tasks(peer, "tasks") == []
    deliver(db, peer)
    with pytest.raises(sync.Conflict):
        sync.replay(peer, [dict(first, created_at=0)])


def test_journal_failure_rolls_back_task_and_sequence(db, peer):
    db.execute("""CREATE TRIGGER fail BEFORE INSERT ON sync_operations
                  BEGIN SELECT RAISE(ABORT,'full'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        application.add_task(db, "tasks", "Lost")
    db.execute("DROP TRIGGER fail")
    assert application.add_task(db, "tasks", "Valid") == 1
    application.edit_task(db, "tasks", 1, priority=0)
    assert [op["sequence"] for op in sync.pending(db)] == [1]
    deliver(db, peer)


def test_checkpoint_resumes_without_historical_operations(db, tmp_path):
    source = sync.enable(db)
    application.add_task(db, "tasks", "Session")
    application.edit_task(db, "tasks", 1, minutes=60)
    baseline = sync.checkpoint(db)
    assert baseline == {source: 2}
    # Simulate a new installation with only the shared data and checkpoint.
    restored, _ = database.connect(tmp_path / "restored.db", tmp_path / "other.json")
    with closing(restored):
        db.backup(restored)
        with restored:
            restored.execute("DELETE FROM sync_operations")
            restored.execute("DELETE FROM sync_metadata")
        sync.enable(restored, baseline=baseline)
        application.edit_task(db, "tasks", 1, minutes=12)
        assert sync.replay(restored, sync.pending(db)) == 1
        assert application.get_task(restored, 1, 1).time_spent == 72
        assert sync.checkpoint(restored)[source] == 3
        with pytest.raises(ValueError):
            sync.enable(restored, baseline=baseline)


def test_latest_write_wins_per_field_and_time_is_additive(db, peer, monkeypatch):
    application.add_task(db, "tasks", "Shared")
    deliver(db, peer)
    ticks = iter(range(2_000_000_000_000_000_000, 2_000_000_000_000_000_100))
    monkeypatch.setattr(journal.time, "time_ns", lambda: next(ticks))
    application.edit_task(
        db, "tasks", 1, title="First", label="keep", minutes=60, status=Status.ACTIVE
    )
    application.edit_task(peer, "tasks", 1, title="Last", minutes=5, status=Status.DONE)
    deliver(peer, db)
    deliver(db, peer)
    for conn in (db, peer):
        item = application.get_task(conn, 1, 1)
        assert (item.title, item.label, item.time_spent, item.status) == (
            "Last",
            "keep",
            65,
            Status.DONE,
        )
        assert conn.execute("SELECT completed_at FROM tasks").fetchone()[0]
    # Even a clock that jumps backwards must not lose a subsequent local edit.
    monkeypatch.setattr(journal.time, "time_ns", lambda: 1)
    application.edit_task(db, "tasks", 1, title="New", status=Status.PENDING)
    deliver(db, peer)
    assert application.get_task(peer, 1, 1).title == "New"
    assert peer.execute("SELECT completed_at FROM tasks").fetchone()[0] is None


def test_ties_converge_independent_of_delivery_order(db, peer, monkeypatch):
    monkeypatch.setattr(journal.time, "time_ns", lambda: 2000000000000000000)
    database.change_list(db, "rename", "tasks", "Desktop")
    database.change_list(peer, "rename", "tasks", "Laptop")
    deliver(db, peer)
    deliver(peer, db)
    assert database.current_list(db) == database.current_list(peer)


def test_membership_sync_roundtrip_and_expiry(db, peer, monkeypatch):

    today = date.today()
    application.add_task(db, "tasks", "First")
    application.edit_task(db, "tasks", 1, minutes=25)
    entity = deliver(db, peer)[0]["entity_uuid"]
    stamp = int(datetime.combine(today, datetime.min.time()).timestamp()) * 10**9
    with database.write(db):
        activity.set_selected(db, entity, True, stamp + 1)
    batch = deliver(db, peer)
    assert len(batch) == 1
    assert batch[0]["payload"] == {"minutes": 0, "plan_selected": True}
    for conn in (db, peer):
        assert activity.selected_tasks(conn, today) == {entity}
        assert application.get_task(conn, 1, 1).time_spent == 25
        assert tuple(
            conn.execute("SELECT selected,time_spent FROM daily_activity").fetchone()
        ) == (1, 25)
    snapshot = mail_sync.snapshot(db)
    assert not any(key.startswith("plan:") for key in snapshot["data"]["clocks"])
    assert "selected" not in snapshot["data"]["lists"][0]["tasks"][0]
    snapshots.verify(snapshot)
    with database.write(peer):
        activity.set_selected(peer, entity, False, stamp + 2)
    deliver(peer, db)
    assert not activity.selected_tasks(db, today)

    class Later(date):
        @classmethod
        def today(cls):
            return today + timedelta(days=7)

    monkeypatch.setattr(activity, "date", Later)
    activity.rollover(db, today)
    assert not db.execute(
        "SELECT key FROM sync_metadata WHERE key GLOB 'plan:*'"
    ).fetchone()
    assert not sync.pending(db)


def test_membership_converges_for_stale_concurrent_toggles(db, peer):

    application.add_task(db, "tasks", "Shared")
    entity = deliver(db, peer)[0]["entity_uuid"]
    now = time.time_ns()
    with database.write(db):
        activity.set_selected(db, entity, True, now)
    with database.write(peer):
        activity.set_selected(peer, entity, True, now)
        activity.set_selected(peer, entity, False, now + 10)
    deliver(peer, db)
    deliver(db, peer)
    assert not activity.selected_tasks(db, date.today())
    assert not activity.selected_tasks(peer, date.today())


def test_late_selection_cannot_resurrect_task_or_block_later_edits(db, peer):

    application.add_task(db, "tasks", "Old")
    application.add_task(db, "tasks", "Keep")
    entity = deliver(db, peer)[0]["entity_uuid"]
    with database.write(db):
        activity.set_selected(db, entity, True, time.time_ns())
    application.edit_task(db, "tasks", 2, title="New")
    application.edit_task(peer, "tasks", 1, delete=True)
    deliver(db, peer)
    assert not activity.selected_tasks(peer, date.today())
    assert application.get_task(peer, 1, 2).title == "New"
    deliver(peer, db)
    assert not db.execute("SELECT 1 FROM tasks WHERE uuid=?", (entity,)).fetchone()
