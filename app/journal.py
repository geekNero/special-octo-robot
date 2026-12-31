"""Record local changes inside the caller's SQLite write transaction."""

import hashlib
import json
import time

FIELDS = ("title", "description", "deadline", "priority", "label")
STATUS_FIELDS = ("status", "completed_at")


def device_id(db):
    return metadata(db, "device_id")


def metadata(db, key, default=None):
    row = db.execute("SELECT value FROM sync_metadata WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def put(db, key, value):
    db.execute(
        """INSERT INTO sync_metadata(key,value) VALUES(?,?)
                  ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
        (key, value),
    )


def checkpoint(db):
    """Highest contiguous sequence per source. Read alongside data in one snapshot."""
    return {
        key.removeprefix("through:"): int(value)
        for key, value in db.execute(
            "SELECT key,value FROM sync_metadata WHERE key GLOB 'through:*'"
        )
    }


def remote_checkpoint(db):
    """Only committed incoming operations should interrupt a terminal session."""
    device = device_id(db)
    if not device:
        return None
    sources = checkpoint(db)
    sources.pop(device, None)
    return sources


def stamp(op):
    return [op["created_at"], op["device_id"], op["sequence"]]


def field_key(entity, field):
    return f"field:{entity}:{field}"


def newer(db, op, field):
    key = field_key(op["entity_uuid"], field)
    return stamp(op) > json.loads(metadata(db, key, "[]"))


def remember(db, op):
    # A local edit must sort after every edit already observed on this device.
    if op["created_at"] > int(metadata(db, "clock", "0")):
        put(db, "clock", op["created_at"])
    fields = {"list.rename": ["name"], "task.status": ["status"]}.get(op["kind"], ())
    if op["kind"] == "task.update":
        fields = op["payload"]["after"]
    for field in fields:
        if newer(db, op, field):
            put(db, field_key(op["entity_uuid"], field), json.dumps(stamp(op)))


def store(db, operation, state):
    remember(db, operation)
    db.execute(
        """INSERT INTO sync_operations
        (device_id,sequence,kind,entity_uuid,payload,created_at,state)
        VALUES (:device_id,:sequence,:kind,:entity_uuid,:payload,:created_at,:state)""",
        {
            **operation,
            "state": state,
            "payload": json.dumps(operation["payload"], sort_keys=True),
        },
    )


def record(db, kind, entity_uuid, *, action_ns=None, **payload):
    device = device_id(db)
    if not device:
        return
    key = f"through:{device}"
    db.execute("UPDATE sync_metadata SET value=value+1 WHERE key=?", (key,))
    sequence = db.execute(
        "SELECT value FROM sync_metadata WHERE key=?", (key,)
    ).fetchone()[0]
    store(
        db,
        dict(
            device_id=device,
            sequence=int(sequence),
            kind=kind,
            entity_uuid=entity_uuid,
            payload=payload,
            created_at=max(
                time.time_ns() if action_ns is None else action_ns,
                int(metadata(db, "clock", "0")) + 1,
            ),
        ),
        "pending",
    )


def created_task(db, target, task_id, *, action_ns):
    if not device_id(db):
        return
    row = db.execute(
        """SELECT t.uuid, l.uuid AS list_uuid, p.uuid AS parent_uuid,
                  t.id, t.title, t.description, t.deadline, t.priority, t.label,
                  t.status, t.completed_at, t.created_at
           FROM tasks t JOIN task_lists l ON l.id=t.list_id
           LEFT JOIN tasks p ON p.list_id=t.list_id AND p.id=t.parent_id
           WHERE t.list_id=? AND t.id=?""",
        (target, task_id),
    ).fetchone()
    data = dict(row)
    entity = data.pop("uuid")
    record(db, "task.create", entity, action_ns=action_ns, **data)


def task_rows(db, target, task_id=None, subtree=False):
    """Read the affected rows for activity, sync or both."""
    clause = "id=?"
    params = [target, task_id]
    if task_id is None:
        clause, params = "1", [target]
    elif subtree:
        clause = """id IN (WITH RECURSIVE tree(id) AS (
            SELECT ? UNION ALL SELECT t.id FROM tasks t JOIN tree ON t.parent_id=tree.id
            WHERE t.list_id=?
        ) SELECT id FROM tree)"""
        params.append(target)
    rows = db.execute(f"SELECT * FROM tasks WHERE list_id=? AND {clause}", params)
    return {r["uuid"]: r for r in rows}


def deletion_guard(rows):
    """Compare shared content without sending deleted tasks or local integer IDs."""
    fields = (*FIELDS, *STATUS_FIELDS, "time_spent")
    parents = {row["id"]: entity for entity, row in rows.items()}
    content = [
        [entity, parents.get(row["parent_id"]), *(row[k] for k in fields)]
        for entity, row in sorted(rows.items())
    ]
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()


def edited_tasks(db, target, task_id, before, subtree, *, action_ns=None):
    if not before:
        return
    after = task_rows(db, target, task_id, subtree)
    for entity, old in before.items():
        new = after[entity]
        for kind, fields in (("task.update", FIELDS), ("task.status", STATUS_FIELDS)):
            changed = [k for k in fields if old[k] != new[k]]
            if changed:
                if kind == "task.status":
                    # A status and its completion date are one logical value.
                    changed = STATUS_FIELDS
                record(
                    db,
                    kind,
                    entity,
                    action_ns=action_ns,
                    before={k: old[k] for k in changed},
                    after={k: new[k] for k in changed},
                )
        minutes = new["time_spent"] - old["time_spent"]
        if minutes:
            record(db, "task.time_adjust", entity, action_ns=action_ns, minutes=minutes)
