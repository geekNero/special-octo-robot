import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from . import activity, journal
from .config import read_legacy, retire_legacy
from .migrations import SCHEMA_VERSION, has_time_column, upgrade


class RemoteChange(ValueError):
    """An incoming sync committed after the user saw the task."""


@contextmanager
def read(db):
    """Keep related reads on one SQLite snapshot, never across user input."""
    if db.in_transaction:
        yield
        return
    db.execute("BEGIN")
    with db:
        yield


@contextmanager
def write(db: sqlite3.Connection, *, expected=None):
    # Lock before reading IDs or validating siblings, including on Python 3.10.
    db.execute("BEGIN IMMEDIATE")
    with db:
        if expected is not None and journal.remote_checkpoint(db) != expected:
            raise RemoteChange("Tasks changed during sync. Please retry the edit.")
        yield


def connect(path: Path, config_path: Path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        config = read_legacy(config_path)
        saved = None
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION or not has_time_column(db):
            with write(db):
                saved = upgrade(db, path, config.get("current_table", "tasks"))
        activity.rollover(db)
        retire_legacy(config_path, config)
        return db, saved
    except Exception:
        db.close()
        raise


def current_list(db) -> str:
    return db.execute("SELECT name FROM task_lists WHERE selected=1").fetchone()[0]


def list_names(db) -> list[str]:
    return [r[0] for r in db.execute("SELECT name FROM task_lists ORDER BY id")]


def list_uuid(db, name):
    row = db.execute("SELECT uuid FROM task_lists WHERE name=?", (name,)).fetchone()
    if not row:
        raise ValueError("Table does not exist.")
    return row[0]


def list_name(db, uuid):
    row = db.execute("SELECT name FROM task_lists WHERE uuid=?", (uuid,)).fetchone()
    return row[0] if row else None


def list_id(db, name: str) -> int:
    row = db.execute("SELECT id FROM task_lists WHERE name=?", (name,)).fetchone()
    if not row:
        raise ValueError("Table does not exist.")
    return row[0]


def change_list(db, action: str, name: str, new_name: str | None = None):
    with write(db):
        if action == "add":
            entity = str(uuid4())
            db.execute("INSERT INTO task_lists(name,uuid) VALUES(?,?)", (name, entity))
            journal.record(db, "list.create", entity, name=name)
            return
        target = list_id(db, name)
        entity, old_name = db.execute(
            "SELECT uuid,name FROM task_lists WHERE id=?", (target,)
        ).fetchone()
        if action == "select":
            db.execute("UPDATE task_lists SET selected=0 WHERE selected=1")
            db.execute("UPDATE task_lists SET selected=1 WHERE id=?", (target,))
        elif action == "rename":
            db.execute("UPDATE task_lists SET name=? WHERE id=?", (new_name, target))
            if new_name != old_name:
                journal.record(
                    db, "list.rename", entity, before=old_name, after=new_name
                )
        elif action == "delete":
            if journal.device_id(db):
                journal.record(
                    db,
                    "list.delete",
                    entity,
                    name=old_name,
                    guard=journal.deletion_guard(journal.task_rows(db, target)),
                )
            if not db.execute(
                "DELETE FROM task_lists WHERE id=? AND selected=0", (target,)
            ).rowcount:
                raise ValueError("Cannot delete the selected list.")
        else:
            raise ValueError("Unknown list action.")
