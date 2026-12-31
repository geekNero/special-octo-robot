"""Upgrade legacy and current Devcord databases in one SQLite transaction."""

import os
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from tempfile import mkstemp
from uuid import uuid4

from .dates import parse_date

SCHEMA_VERSION = 3
SCHEMA = (
    """CREATE TABLE task_lists (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        selected INTEGER NOT NULL DEFAULT 0 CHECK(selected IN (0,1)),
        next_id INTEGER NOT NULL DEFAULT 1
    )""",
    "CREATE UNIQUE INDEX current_list ON task_lists(selected) WHERE selected=1",
    """CREATE TABLE tasks (
        list_id INTEGER NOT NULL REFERENCES task_lists(id) ON DELETE CASCADE,
        id INTEGER NOT NULL,
        title TEXT NOT NULL,
        parent_id INTEGER,
        description TEXT,
        status TEXT NOT NULL CHECK(status IN ('Pending','In Progress','Completed')),
        deadline TEXT,
        priority INTEGER NOT NULL DEFAULT 0,
        label TEXT,
        time_spent INTEGER NOT NULL DEFAULT 0,
        completed_at INTEGER,
        created_at INTEGER DEFAULT (CAST(strftime('%s','now') AS INTEGER)),
        updated_at INTEGER DEFAULT (CAST(strftime('%s','now') AS INTEGER)),
        PRIMARY KEY(list_id,id),
        FOREIGN KEY(list_id,parent_id) REFERENCES tasks(list_id,id)
            ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED
    )""",
    "CREATE INDEX children ON tasks(list_id,parent_id,title)",
    "CREATE INDEX by_status ON tasks(list_id,status,deadline)",
)


def backup(path: Path, tag: str = "pre-v2") -> Path:
    fd, name = mkstemp(prefix=f"{path.name}.{tag}-", suffix=".bak", dir=path.parent)
    os.close(fd)
    # Use a separate reader while the caller holds the reserved write lock.
    with closing(sqlite3.connect(path)) as src, closing(sqlite3.connect(name)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Backup verification failed.")
    return Path(name)


def legacy_date(value):
    if value in (None, 0, "0", "", "None"):
        return None
    if isinstance(value, int):
        return date.fromtimestamp(value).isoformat()
    return parse_date(value, date.today()).isoformat()


def import_list(db, name, rows, sequence, selected):
    next_id = max(sequence, max((r["id"] for r in rows), default=0)) + 1
    list_id = db.execute(
        "INSERT INTO task_lists(name,selected,next_id) VALUES(?,?,?)",
        (name, selected, next_id),
    ).lastrowid
    for row in rows:
        done = row["completed"] if row["status"] == "Completed" else None
        if done in (0, "0", "None", ""):
            done = None
        if isinstance(done, str):
            done = int(datetime.fromisoformat(legacy_date(done)).timestamp())
        db.execute(
            """INSERT INTO tasks(list_id,id,title,parent_id,description,status,
            deadline,priority,label,time_spent,completed_at,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL,NULL)""",
            (
                list_id,
                row["id"],
                row["title"],
                None if row["parent_id"] == "NULL" else row["parent_id"],
                None
                if row["description"] in ("None", "No given description")
                else row["description"],
                row["status"],
                legacy_date(row["deadline"]),
                row["priority"] or 0,
                None if row["label"] == "None" else row["label"],
                row["time_spent"] or 0,
                done,
            ),
        )
    reachable = db.execute(
        """WITH RECURSIVE tree(id) AS (
        SELECT id FROM tasks WHERE list_id=? AND parent_id IS NULL
        UNION ALL SELECT t.id FROM tasks t JOIN tree ON t.parent_id=tree.id WHERE list_id=?
    ) SELECT count(*) FROM tree""",
        (list_id, list_id),
    ).fetchone()[0]
    if reachable != len(rows):
        raise ValueError(
            f"Broken parent relationships in list {name}. Upgrade cancelled."
        )


def read_tasks(db, name, identifier, columns):
    """Project older task schemas onto the fields used by import_list."""
    required = {"id", "title", "parent_id", "status", "deadline", "priority"}
    optional = {"description", "label", "completed", "time_spent"}
    # Both spellings were used in 0.0.8. Counts are derived from parent_id in v2.
    extra = columns - required - optional - {"subtask", "subtasks"}
    missing = required - columns
    if missing or extra:
        details = []
        if missing:
            details.append("missing columns: " + ", ".join(sorted(missing)))
        if extra:
            details.append("unexpected columns: " + ", ".join(sorted(extra)))
        raise ValueError(
            f"Unrecognized table {name} ({'; '.join(details)}). Upgrade cancelled."
        )
    fields = [
        key if key in columns else f"NULL AS {key}"
        for key in sorted(required | optional)
    ]
    return db.execute(f"SELECT {', '.join(fields)} FROM {identifier}").fetchall()


def has_time_column(db: sqlite3.Connection) -> bool:
    sql = "SELECT 1 FROM pragma_table_info('tasks') WHERE name='time_spent'"
    return db.execute(sql).fetchone() is not None


def add_sync_schema(db):
    # One migration path for fresh installs, imported lists and schema 1.
    for table in ("task_lists", "tasks"):
        db.execute(f"ALTER TABLE {table} ADD COLUMN uuid TEXT NOT NULL DEFAULT ''")
        rows = db.execute(f"SELECT rowid FROM {table}").fetchall()
        db.executemany(
            f"UPDATE {table} SET uuid=? WHERE rowid=?",
            ((str(uuid4()), row[0]) for row in rows),
        )
        db.execute(f"CREATE UNIQUE INDEX {table}_uuid ON {table}(uuid)")
    db.execute("""CREATE TABLE sync_metadata (
        key TEXT PRIMARY KEY NOT NULL,
        value TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE sync_operations (
        device_id TEXT NOT NULL,
        sequence INTEGER NOT NULL CHECK(sequence > 0),
        kind TEXT NOT NULL,
        entity_uuid TEXT NOT NULL,
        payload TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending','uploaded','received')),
        PRIMARY KEY(device_id,sequence)
    )""")
    db.execute("""CREATE INDEX sync_pending ON sync_operations(sequence)
        WHERE state='pending'""")


def add_activity_schema(db):
    # Deleted tasks retain their contributions until the local window expires.
    db.execute("""CREATE TABLE daily_activity (
        date TEXT NOT NULL,
        task_uuid TEXT NOT NULL,
        selected INTEGER NOT NULL DEFAULT 0 CHECK(selected IN (0,1)),
        completed INTEGER NOT NULL DEFAULT 0 CHECK(completed IN (0,1)),
        time_spent INTEGER NOT NULL DEFAULT 0 CHECK(typeof(time_spent)='integer'),
        PRIMARY KEY(date,task_uuid)
    ) WITHOUT ROWID""")


def upgrade(db: sqlite3.Connection, path: Path, current: str) -> Path | None:
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= SCHEMA_VERSION:
        raise ValueError(f"Unsupported database version {version}.")
    saved = None
    if version == 0:
        saved = import_legacy(db, path, current)
    elif not has_time_column(db):
        saved = backup(path, "pre-time")
        db.execute("ALTER TABLE tasks ADD COLUMN time_spent INTEGER NOT NULL DEFAULT 0")
    elif version == 1:
        saved = backup(path, "pre-sync")
    elif version == 2:
        saved = backup(path, "pre-activity")
    if version < 2:
        add_sync_schema(db)
    if version < 3:
        add_activity_schema(db)
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    return saved


def import_legacy(db, path, current):
    tables = [
        r[0]
        for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'"
        )
    ]
    sequences = {}
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'"
    ).fetchone():
        sequences = dict(db.execute("SELECT name,seq FROM sqlite_sequence"))
    lists = {}
    # Read before dropping any table. Legacy list names can collide with new schema names.
    for name in tables:
        identifier = '"' + name.replace('"', '""') + '"'
        cursor = db.execute(f"SELECT * FROM {identifier} LIMIT 0")
        columns = {c[0].lower() for c in cursor.description}
        if (
            name == "sessions"
            and {
                "session_id",
                "task_id",
                "table_name",
                "start_datetime",
                "end_datetime",
            }
            == columns
        ):
            continue
        if (
            name == "session_data"
            and {"id", "session_id", "application_name", "duration"} == columns
        ):
            continue
        lists[name] = read_tasks(db, name, identifier, columns)
    # An incompatible schema should not generate another backup on every retry.
    saved = backup(path) if tables else None
    for name in sorted(tables, key=lambda n: n != "session_data"):
        db.execute('DROP TABLE "' + name.replace('"', '""') + '"')
    for statement in SCHEMA:
        db.execute(statement)
    if not lists:
        lists["tasks"] = []
    if current not in lists:
        current = "tasks" if "tasks" in lists else next(iter(lists))
    for name, rows in lists.items():
        import_list(db, name, rows, sequences.get(name, 0), name == current)
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Invalid task references. Upgrade cancelled.")
    return saved
