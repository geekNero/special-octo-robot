"""Recover minutes omitted by early development builds without restoring whole tasks."""

import sqlite3
from contextlib import closing
from pathlib import Path

from . import journal
from .database import write
from .migrations import SCHEMA_VERSION, backup, upgrade


def read_minutes(source: Path) -> list[tuple[str, int, int]]:
    rows = []
    found = False
    with closing(
        sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] != 0:
            raise ValueError("Choose a pre-v2 backup from Devcord 1.1.0.")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Backup failed the SQLite integrity check.")
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            identifier = '"' + name.replace('"', '""') + '"'
            columns = {
                r[1].lower() for r in db.execute(f"PRAGMA table_info({identifier})")
            }
            if not {"id", "title", "status", "parent_id", "time_spent"} <= columns:
                continue
            found = True
            for task_id, minutes in db.execute(
                f"SELECT id, time_spent FROM {identifier} WHERE time_spent != 0"
            ):
                if not isinstance(task_id, int) or not isinstance(minutes, int):
                    raise ValueError(f"Invalid task ID or minutes in {name}.")
                rows.append((name, task_id, minutes))
    if not found:
        raise ValueError("No legacy task lists with time_spent found in this backup.")
    return rows


def restore_time(path: Path, source: Path) -> tuple[Path, int, int]:
    """Copy only nonzero totals into matching imported tasks, in one transaction."""
    rows = read_minutes(source)
    with (
        closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db,
        write(db),
    ):
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if not 1 <= version <= SCHEMA_VERSION:
            raise ValueError("Recovery requires an already upgraded Devcord database.")
        saved = upgrade(db, path, "tasks") or backup(path, "pre-time-restore")
        # Imported tasks have no creation timestamp. A new task in a recreated
        # list can share a legacy ID but must never inherit the old minutes.
        restored = 0
        for name, task_id, minutes in rows:
            result = db.execute(
                """UPDATE tasks SET time_spent=?
                   WHERE list_id=(SELECT id FROM task_lists WHERE name=?) AND id=?
                     AND created_at IS NULL AND time_spent=0""",
                (minutes, name, task_id),
            )
            if result.rowcount:
                restored += 1
                if journal.device_id(db):
                    entity = db.execute(
                        """SELECT t.uuid FROM tasks t JOIN task_lists l ON l.id=t.list_id
                           WHERE l.name=? AND t.id=?""",
                        (name, task_id),
                    ).fetchone()[0]
                    journal.record(
                        db, "task.time_adjust", entity, minutes=minutes, recovered=True
                    )
        return saved, restored, len(rows) - restored


if __name__ == "__main__":
    import argparse

    from .config import data_paths

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path, help="Original data.db.pre-v2-*.bak file")
    args = parser.parse_args()
    try:
        saved, restored, skipped = restore_time(data_paths()[0], args.backup)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"Recovery failed: {error}\n")
    print(f"Saved the previous database to {saved}")
    print(
        f"Restored minutes for {restored} tasks. Skipped {skipped} unmatched or already timed tasks."
    )
