import sqlite3
from datetime import date

import pytest

from app.application import add_task, edit_task, get_task, list_tasks
from app.database import change_list, current_list, list_id, list_names
from app.models import Status


def test_filters_and_order(db):
    today = date(2026, 1, 2)
    add_task(db, "tasks", "first", deadline=today, priority=2)
    add_task(db, "tasks", "urgent", deadline=today, priority=5, label="ops")
    add_task(db, "tasks", "later", priority=3)
    add_task(db, "tasks", "active", status=Status.ACTIVE)
    add_task(db, "tasks", "done", status=Status.DONE)

    def ids(**kwargs):
        return [item.id for item in list_tasks(db, "tasks", **kwargs)]

    assert ids() == [4, 2, 1, 3]
    assert ids(priority=0) == [4]
    assert ids(label="ops") == [2]
    assert ids(dates=(today, today)) == [2, 1]
    assert ids(dates=(today, today), priority=2) == [1]
    assert ids(statuses=[Status.DONE, Status.ACTIVE]) == [5, 4]


def test_hierarchy(db):
    add_task(db, "tasks", "main")
    add_task(db, "tasks", "child", parent_id=1)
    add_task(db, "tasks", "grandchild", parent_id=2)
    assert get_task(db, 1, 1).subtasks == 1
    assert [t.id for t in list_tasks(db, "tasks", root=2)] == [2, 3]
    edit_task(db, "tasks", 1, status=Status.DONE)
    assert all(t.status == Status.DONE for t in list_tasks(db, "tasks", root=1))
    edit_task(db, "tasks", 2, delete=True)
    assert get_task(db, 1, 1).subtasks == 0
    assert len(list_tasks(db, "tasks", root=1)) == 1
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_invalid_parent_and_duplicate(db):
    with pytest.raises(ValueError):
        add_task(db, "tasks", "child", parent_id=42)
    assert add_task(db, "tasks", "main") == 1
    with pytest.raises(ValueError):
        add_task(db, "tasks", "main")
    add_task(db, "tasks", "main", parent_id=1)
    add_task(db, "tasks", "other")
    with pytest.raises(ValueError):
        edit_task(db, "tasks", 3, title="main")
    assert get_task(db, 1, 3).title == "other"


def test_atomic_completion(db):
    add_task(db, "tasks", "parent")
    add_task(db, "tasks", "child", parent_id=1)
    db.execute("""CREATE TRIGGER reject BEFORE UPDATE ON tasks WHEN old.id=2
        BEGIN SELECT RAISE(ABORT,'interrupted'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        edit_task(db, "tasks", 1, status=Status.DONE, title="new")
    parent = get_task(db, 1, 1)
    assert parent.status == Status.PENDING and parent.title == "parent"


def test_independent_lists(db):
    change_list(db, "add", "other")
    assert add_task(db, "tasks", "one") == add_task(db, "other", "two") == 1
    add_task(db, "other", "child", parent_id=1)
    with pytest.raises(sqlite3.IntegrityError):
        with db:
            db.execute("UPDATE tasks SET parent_id=2 WHERE list_id=1")
    change_list(db, "select", "other")
    change_list(db, "rename", "other", "work")
    assert current_list(db) == "work"
    with pytest.raises(ValueError):
        change_list(db, "delete", "work")
    change_list(db, "select", "tasks")
    change_list(db, "delete", "work")
    assert list_names(db) == ["tasks"]
    assert get_task(db, list_id(db, "tasks"), 1).title == "one"
    assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 1


def test_completion_independent_of_deadline(db, monkeypatch):
    monkeypatch.setattr("app.application.time.time_ns", lambda: 12345_000_000_000)
    add_task(db, "tasks", "task", deadline=date(2030, 1, 1))

    def fields():
        return tuple(db.execute("SELECT deadline,completed_at FROM tasks").fetchone())

    assert fields() == ("2030-01-01", None)
    edit_task(db, "tasks", 1, status=Status.DONE)
    edit_task(db, "tasks", 1, priority=4)
    assert fields() == ("2030-01-01", 12345)
    edit_task(db, "tasks", 1, status=Status.PENDING)
    assert fields() == ("2030-01-01", None)
