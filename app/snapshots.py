"""Logical snapshots contain only shared data and replay checkpoints."""

import sqlite3
from contextlib import closing
from uuid import UUID

from . import database, journal, migrations, sync

TASK_FIELDS = """uuid,id,title,parent_id,description,status,deadline,priority,label,
                 time_spent,completed_at,created_at,updated_at"""


def capture(db):
    lists = []
    for row in db.execute("SELECT id,uuid,name,next_id FROM task_lists ORDER BY id"):
        tasks = db.execute(
            f"SELECT {TASK_FIELDS} FROM tasks WHERE list_id=? ORDER BY id", (row["id"],)
        )
        lists.append(
            dict(
                uuid=row["uuid"],
                name=row["name"],
                next_id=row["next_id"],
                tasks=[dict(task) for task in tasks],
            )
        )
    clocks = dict(
        db.execute(
            "SELECT key,value FROM sync_metadata WHERE key='clock' OR key GLOB 'field:*'"
        )
    )
    return {"lists": lists, "clocks": clocks}


def restore(db, snapshot):
    """Replace an unregistered device's baseline inside a caller-owned transaction."""
    if journal.device_id(db):
        raise ValueError("Refusing to overwrite an active sync device.")
    selected = database.current_list(db)
    lists = snapshot["data"]["lists"]
    names = [item["name"] for item in lists]
    if not names:
        raise ValueError("Empty snapshot.")
    if selected not in names:
        selected = names[0]
    db.execute("DELETE FROM daily_activity")
    db.execute("DELETE FROM sync_metadata WHERE key GLOB 'plan:*'")
    db.execute("DELETE FROM task_lists")
    for item in lists:
        UUID(item["uuid"])
        if item["next_id"] <= max((t["id"] for t in item["tasks"]), default=0):
            raise ValueError("Invalid snapshot task sequence.")
        target = db.execute(
            """INSERT INTO task_lists(name,uuid,selected,next_id)
                              VALUES(?,?,?,?)""",
            (item["name"], item["uuid"], item["name"] == selected, item["next_id"]),
        ).lastrowid
        for task in item["tasks"]:
            UUID(task["uuid"])
            sync.validate_fields(task)
            db.execute(
                f"""INSERT INTO tasks(list_id,{TASK_FIELDS}) VALUES(
                :target,:uuid,:id,:title,:parent_id,:description,:status,:deadline,
                :priority,:label,:time_spent,:completed_at,:created_at,:updated_at)""",
                {**task, "target": target},
            )
    count = db.execute("""WITH RECURSIVE tree(list_id,id) AS (
            SELECT list_id,id FROM tasks WHERE parent_id IS NULL
            UNION ALL SELECT t.list_id,t.id FROM tasks t JOIN tree
            ON t.list_id=tree.list_id AND t.parent_id=tree.id
        ) SELECT count(*) FROM tree""").fetchone()[0]
    if count != sum(len(item["tasks"]) for item in lists):
        raise ValueError("Invalid snapshot hierarchy.")
    for key, value in snapshot["data"]["clocks"].items():
        if key != "clock" and not key.startswith("field:"):
            raise ValueError("Invalid snapshot metadata.")
        journal.put(db, key, value)
    sync.register(db, snapshot["through"])


def verify(snapshot):
    """Exercise the actual restore path before trusting a snapshot for retention."""
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with database.write(db):
            for statement in migrations.SCHEMA:
                db.execute(statement)
            migrations.add_sync_schema(db)
            migrations.add_activity_schema(db)
            db.execute(
                "INSERT INTO task_lists(name,selected,uuid) VALUES('tasks',1,'temp')"
            )
            restore(db, snapshot)
