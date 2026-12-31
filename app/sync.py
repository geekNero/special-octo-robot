"""Offline queue and transactional replay for devices sharing a common baseline.

The transport owns delivery. It must acknowledge exactly the operations it sent,
and retry an unacknowledged batch unchanged. No connection to Gmail is needed.
"""

import json
from datetime import date
from uuid import UUID, uuid4

from . import activity, application, database, journal
from .journal import checkpoint
from .models import Status


class Conflict(ValueError):
    """The batch cannot safely be applied to the current local state."""


def enable(db, *, baseline=None):
    """Start journaling on a new device after restoring a shared baseline."""
    with database.write(db):
        return register(db, baseline)


def register(db, baseline=None):
    """Register inside an existing setup transaction."""
    device = journal.device_id(db)
    if device:
        if baseline is not None:
            raise ValueError("Cannot replace the checkpoint of an active device.")
        return device
    device = str(uuid4())
    db.execute("INSERT INTO sync_metadata(key,value) VALUES('device_id',?)", (device,))
    for source, sequence in {**(baseline or {}), device: 0}.items():
        UUID(source)
        if type(sequence) is not int or sequence < 0:
            raise ValueError("Invalid snapshot checkpoint.")
        set_checkpoint(db, source, sequence)
    return device


def set_checkpoint(db, source, sequence):
    journal.put(db, f"through:{source}", sequence)


def unpack(row):
    return {**dict(row), "payload": json.loads(row["payload"])}


COLUMNS = "device_id,sequence,kind,entity_uuid,payload,created_at"


def pending(db):
    rows = db.execute(
        f"SELECT {COLUMNS} FROM sync_operations WHERE state='pending' ORDER BY sequence"
    )
    return [unpack(row) for row in rows]


def acknowledge(db, batch):
    """New edits can arrive while an earlier upload is in flight."""
    with database.write(db):
        device = journal.device_id(db)
        for op in batch:
            if op["device_id"] != device or existing(db, op) != op:
                raise ValueError("Unknown local operation.")
            db.execute(
                """UPDATE sync_operations SET state='uploaded'
                          WHERE device_id=? AND sequence=? AND state='pending'""",
                (device, op["sequence"]),
            )


def existing(db, op):
    row = db.execute(
        f"""SELECT {COLUMNS} FROM sync_operations
                         WHERE device_id=? AND sequence=?""",
        (op["device_id"], op["sequence"]),
    ).fetchone()
    return unpack(row) if row else None


def replay(db, batch):
    """Apply an ordered batch once, or leave the entire batch unapplied."""
    with database.write(db):
        return replay_in_transaction(db, batch)


def replay_in_transaction(db, batch):
    applied = 0
    device = journal.device_id(db)
    if not device:
        raise ValueError("Sync is disabled.")
    through = checkpoint(db)
    for op in batch:
        source = op["device_id"]
        UUID(source)
        UUID(op["entity_uuid"])
        if (
            type(op["sequence"]) is not int
            or op["sequence"] <= 0
            or type(op["created_at"]) is not int
        ):
            raise ValueError("Invalid sequence or timestamp.")
        previous = existing(db, op)
        if previous:
            if previous != op:
                raise Conflict("Operation ID reused with different data.")
            continue
        last = through.get(source, 0)
        if op["sequence"] <= last:
            # The baseline covers this operation even if its log was pruned.
            continue
        if source == device:
            raise Conflict("Unknown operation from this device.")
        if op["sequence"] != last + 1:
            raise Conflict("Missing earlier operations. Retry in sequence.")
        apply(db, op)
        journal.store(db, op, "received")
        through[source] = op["sequence"]
        set_checkpoint(db, source, op["sequence"])
        applied += 1
    return applied


def lookup(db, table, entity):
    row = db.execute(f"SELECT * FROM {table} WHERE uuid=?", (entity,)).fetchone()
    if row is None:
        raise Conflict("Missing referenced list or task.")
    return row


def change_list(db, op):
    kind, entity, data = op["kind"], op["entity_uuid"], op["payload"]
    if kind == "list.create":
        db.execute(
            "INSERT INTO task_lists(name,uuid) VALUES(?,?)", (data["name"], entity)
        )
        return
    row = lookup(db, "task_lists", entity)
    if kind == "list.rename":
        if not journal.newer(db, op, "name"):
            return
        db.execute("UPDATE task_lists SET name=? WHERE uuid=?", (data["after"], entity))
    elif kind == "list.delete":
        rows = journal.task_rows(db, row["id"])
        if row["name"] != data["name"] or journal.deletion_guard(rows) != data["guard"]:
            raise Conflict("List contents changed before deletion.")
        db.execute("DELETE FROM task_lists WHERE uuid=?", (entity,))
        if row["selected"]:
            if not db.execute(
                "UPDATE task_lists SET selected=1 WHERE id=(SELECT min(id) FROM task_lists)"
            ).rowcount:
                raise Conflict("Cannot delete the only remaining list.")
    else:
        raise ValueError("Unknown list operation.")


def validate_fields(data):
    if "title" in data and not data["title"].strip():
        raise ValueError("Title cannot be blank.")
    if data.get("deadline") is not None:
        date.fromisoformat(data["deadline"])
    if "priority" in data and not 0 <= data["priority"] <= 5:
        raise ValueError("Invalid priority.")
    if "status" in data:
        Status(data["status"])


def create_task(db, entity, data):
    validate_fields(data)
    table = lookup(db, "task_lists", data["list_uuid"])
    target = table["id"]
    parent_id = None
    if data["parent_uuid"] is not None:
        parent = lookup(db, "tasks", data["parent_uuid"])
        if parent["list_id"] != target:
            raise Conflict("Parent belongs to a different list.")
        parent_id = parent["id"]
    application.check_title(db, target, parent_id, data["title"])
    # Never recycle a local ID, including one already used by an offline edit.
    local_id = max(table["next_id"], data["id"])
    db.execute("UPDATE task_lists SET next_id=? WHERE id=?", (local_id + 1, target))
    db.execute(
        """INSERT INTO tasks(uuid,list_id,id,parent_id,title,description,
                status,deadline,priority,label,completed_at,created_at,updated_at)
                VALUES(:uuid,:target,:local_id,:parent_id,:title,:description,
                :status,:deadline,:priority,:label,:completed_at,:created_at,:created_at)""",
        {
            **data,
            "uuid": entity,
            "target": target,
            "local_id": local_id,
            "parent_id": parent_id,
        },
    )


def change_fields(db, task, op, timestamp):
    kind, data = op["kind"], op["payload"]
    before, after = data["before"], data["after"]
    fields = journal.STATUS_FIELDS if kind == "task.status" else journal.FIELDS
    if not after or before.keys() != after.keys() or not after.keys() <= set(fields):
        raise ValueError("Invalid task fields.")
    validate_fields(after)
    if kind == "task.status":
        if set(after) != set(journal.STATUS_FIELDS):
            raise ValueError("Incomplete status change.")
        if not journal.newer(db, op, "status"):
            return
    else:
        after = {k: v for k, v in after.items() if journal.newer(db, op, k)}
        if not after:
            return
    if "title" in after or ("status" in after and after["status"] != Status.DONE):
        application.check_title(
            db,
            task["list_id"],
            task["parent_id"],
            after.get("title", task["title"]),
            task["id"],
        )
    # Completion cascades are recorded per affected task on the source device.
    assignments = ",".join(f"{key}=?" for key in after)
    db.execute(
        f"UPDATE tasks SET {assignments}, updated_at=? WHERE uuid=?",
        (*after.values(), timestamp, task["uuid"]),
    )

    if kind == "task.status":
        activity.record(
            db, task["uuid"], timestamp, before=task["status"], status=after["status"]
        )


def apply(db, op):
    kind, entity, data = op["kind"], op["entity_uuid"], op["payload"]
    if kind.startswith("list."):
        return change_list(db, op)
    timestamp = op["created_at"] // 1_000_000_000
    if kind == "task.create":
        create_task(db, entity, data)
        activity.record(db, entity, timestamp, status=data["status"])
        return
    if kind == "task.time_adjust" and "plan_selected" in data:
        if (
            type(data["plan_selected"]) is not bool
            or type(data["minutes"]) is not int
            or data["minutes"] != 0
        ):
            raise ValueError("Invalid plan selection.")
        # A concurrent deletion wins without blocking later operations.
        if db.execute("SELECT 1 FROM tasks WHERE uuid=?", (entity,)).fetchone():
            activity.apply_selection(
                db, entity, date.fromtimestamp(timestamp), data["plan_selected"], op
            )
        return
    task = lookup(db, "tasks", entity)
    if kind in ("task.update", "task.status"):
        change_fields(db, task, op, timestamp)
    elif kind == "task.time_adjust":
        if type(data["minutes"]) is not int:
            raise ValueError("Expected a whole number of minutes.")
        db.execute(
            "UPDATE tasks SET time_spent=time_spent+?,updated_at=? WHERE uuid=?",
            (data["minutes"], timestamp, entity),
        )
        # Recovery imports a lifetime total with no known day of work.
        if not data.get("recovered"):
            activity.record(db, entity, timestamp, minutes=data["minutes"])
    elif kind == "task.delete":
        members = journal.task_rows(db, task["list_id"], task["id"], True)
        if journal.deletion_guard(members) != data["guard"]:
            raise Conflict("Task or subtasks changed before deletion.")
        db.execute("DELETE FROM tasks WHERE uuid=?", (entity,))
    else:
        raise ValueError("Unknown task operation.")
