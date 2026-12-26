import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import read_legacy, retire_legacy
from .migrations import SCHEMA_VERSION, has_time_column, upgrade


@contextmanager
def write(db: sqlite3.Connection):
    # Lock before reading IDs or validating siblings, including on Python 3.10.
    db.execute("BEGIN IMMEDIATE")
    with db:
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
        retire_legacy(config_path, config)
        return db, saved
    except Exception:
        db.close()
        raise


def current_list(db) -> str:
    return db.execute("SELECT name FROM task_lists WHERE selected=1").fetchone()[0]


def list_names(db) -> list[str]:
    return [r[0] for r in db.execute("SELECT name FROM task_lists ORDER BY id")]


def list_id(db, name: str) -> int:
    row = db.execute("SELECT id FROM task_lists WHERE name=?", (name,)).fetchone()
    if not row:
        raise ValueError("Table does not exist.")
    return row[0]


def change_list(db, action: str, name: str, new_name: str | None = None):
    with write(db):
        if action == "add":
            db.execute("INSERT INTO task_lists(name) VALUES(?)", (name,))
            return
        target = list_id(db, name)
        if action == "select":
            db.execute("UPDATE task_lists SET selected=0 WHERE selected=1")
            db.execute("UPDATE task_lists SET selected=1 WHERE id=?", (target,))
        elif action == "rename":
            db.execute("UPDATE task_lists SET name=? WHERE id=?", (new_name, target))
        elif action == "delete":
            if not db.execute(
                "DELETE FROM task_lists WHERE id=? AND selected=0", (target,)
            ).rowcount:
                raise ValueError("Cannot delete the selected list.")
        else:
            raise ValueError("Unknown list action.")
