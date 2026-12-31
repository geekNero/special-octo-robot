import sqlite3
import time
from collections import Counter
from datetime import date
from uuid import uuid4

from . import activity, journal
from .database import list_id, write
from .models import Status, Task

FIELDS = """t.id, t.title, t.parent_id, t.description, t.status, t.deadline,
    t.priority, t.label, t.time_spent, (SELECT count(*) FROM tasks child
    WHERE child.list_id=t.list_id AND child.parent_id=t.id) AS subtasks"""


def list_tasks(
    db: sqlite3.Connection,
    table: str,
    *,
    statuses=(),
    subtasks=False,
    priority=None,
    label=None,
    dates: tuple[date, date] | None = None,
    root: int | None = None,
) -> list[Task]:
    target = list_id(db, table)
    clauses = ["t.list_id=?"]
    params = [target]
    if root is not None:
        clauses.append("""t.id IN (WITH RECURSIVE tree(id) AS (
            SELECT ? UNION ALL SELECT p.id FROM tasks p
            JOIN tree ON p.parent_id=tree.id WHERE p.list_id=?
        ) SELECT id FROM tree)""")
        params.extend((root, target))
    else:
        if not subtasks:
            clauses.append("t.parent_id IS NULL")
        allowed = statuses or (Status.PENDING, Status.ACTIVE)
        clauses.append("t.status IN (" + ",".join("?" for _ in allowed) + ")")
        params.extend(s.value for s in allowed)
    if priority is not None:
        clauses.append("t.priority=?")
        params.append(priority)
    if label is not None:
        clauses.append("t.label=?")
        params.append(label)
    # Keep the archive's completion-date filter separate from open-task deadlines.
    effective = """CASE WHEN t.status='Completed'
        THEN date(t.completed_at,'unixepoch','localtime') ELSE t.deadline END"""
    if dates:
        clauses.append(f"({effective}) BETWEEN ? AND ?")
        params.extend(d.isoformat() for d in dates)
    rows = db.execute(
        f"""SELECT {FIELDS}, {effective} AS sort_date FROM tasks t
        WHERE {" AND ".join(clauses)}
        ORDER BY t.status, sort_date IS NULL, sort_date, t.priority DESC, t.id""",
        params,
    )
    return [Task.from_row(row) for row in rows]


def child_progress(db: sqlite3.Connection, table: str) -> dict[int, tuple[int, int]]:
    """Count direct children across all statuses, including filtered-out tasks."""
    rows = db.execute(
        """SELECT parent_id, sum(status='Completed'), count(*)
           FROM tasks WHERE list_id=? AND parent_id IS NOT NULL GROUP BY parent_id""",
        (list_id(db, table),),
    )
    return {parent: (done, total) for parent, done, total in rows}


def tree_stats(db: sqlite3.Connection, table: str):
    """Count direct children and sum entire subtrees, including filtered tasks."""
    rows = db.execute(
        "SELECT id, parent_id, status, time_spent FROM tasks WHERE list_id=?",
        (list_id(db, table),),
    )
    parents, minutes = {}, {}
    children, completed = Counter(), Counter()
    for key, parent, status, spent in rows:
        parents[key] = parent
        minutes[key] = spent
        if parent is not None:
            children[parent] += 1
            if status == Status.DONE.value:
                completed[parent] += 1

    # Roll up each edge exactly once, even for deeply nested or unordered tasks.
    remaining = children.copy()
    ready = [key for key in parents if key not in children]
    while ready:
        key = ready.pop()
        parent = parents[key]
        if parent is not None:
            minutes[parent] += minutes[key]
            remaining[parent] -= 1
            if not remaining[parent]:
                ready.append(parent)

    progress = {key: (completed[key], count) for key, count in children.items()}
    return progress, minutes


def get_task(db, target: int, task_id: int) -> Task:
    row = db.execute(
        f"SELECT {FIELDS} FROM tasks t WHERE t.list_id=? AND t.id=?", (target, task_id)
    ).fetchone()
    if row is None:
        raise ValueError("Task does not exist.")
    return Task.from_row(row)


def check_title(db, target, parent, title, exclude=None):
    if not title.strip():
        raise ValueError("Title cannot be blank.")
    if db.execute(
        """SELECT 1 FROM tasks WHERE list_id=? AND parent_id IS ?
        AND title=? AND id IS NOT ? AND status!='Completed'""",
        (target, parent, title, exclude),
    ).fetchone():
        raise ValueError("Task with same name already exists on this level.")


def add_task(db, table, title, *, expected=None, **values):
    with write(db, expected=expected):
        return add_task_in_transaction(db, table, title, **values)


def add_task_in_transaction(
    db,
    table: str,
    title: str,
    *,
    parent_id=None,
    description=None,
    status=Status.PENDING,
    deadline=None,
    priority=0,
    label=None,
) -> int:
    target = list_id(db, table)
    if parent_id is not None:
        get_task(db, target, parent_id)
    check_title(db, target, parent_id, title)
    task_id = db.execute(
        "SELECT next_id FROM task_lists WHERE id=?", (target,)
    ).fetchone()[0]
    db.execute("UPDATE task_lists SET next_id=next_id+1 WHERE id=?", (target,))
    entity = str(uuid4())
    action_ns = time.time_ns()
    now = action_ns // 1_000_000_000
    db.execute(
        """INSERT INTO tasks(list_id,id,title,parent_id,description,status,
        deadline,priority,label,completed_at,uuid) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (
            target,
            task_id,
            title,
            parent_id,
            description,
            status.value,
            deadline.isoformat() if deadline else None,
            priority,
            label,
            now if status == Status.DONE else None,
            entity,
        ),
    )
    activity.record(db, entity, now, status=status)
    journal.created_task(db, target, task_id, action_ns=action_ns)
    return task_id


def edit_task(db, table, task_id, *, expected=None, **values):
    with write(db, expected=expected):
        return edit_task_in_transaction(db, table, task_id, **values)


def edit_task_in_transaction(
    db,
    table: str,
    task_id: int,
    *,
    title=None,
    description=None,
    status=None,
    deadline=None,
    priority=None,
    label=None,
    clear_deadline=False,
    minutes: int = 0,
    delete=False,
    action_ns=None,
):
    target = list_id(db, table)
    task = get_task(db, target, task_id)
    subtree = delete or status == Status.DONE
    syncing = journal.device_id(db)
    # Even a completed parent can have newly added open descendants.
    track = not delete and (
        minutes != 0
        or status == Status.DONE
        or (status is not None and task.status == Status.DONE)
    )
    before = journal.task_rows(db, target, task_id, subtree) if syncing or track else {}
    if delete:
        if before:
            entity = next(key for key, row in before.items() if row["id"] == task_id)
            journal.record(
                db,
                "task.delete",
                entity,
                action_ns=action_ns,
                guard=journal.deletion_guard(before),
            )
        db.execute("DELETE FROM tasks WHERE list_id=? AND id=?", (target, task_id))
        return
    if title is not None or (
        task.status == Status.DONE and status in (Status.ACTIVE, Status.PENDING)
    ):
        check_title(
            db,
            target,
            task.parent_id,
            title if title is not None else task.title,
            task_id,
        )
    if action_ns is None:
        action_ns = time.time_ns()
    now = action_ns // 1_000_000_000
    db.execute(
        """UPDATE tasks SET title=coalesce(?,title),description=coalesce(?,description),
        deadline=CASE WHEN ? THEN NULL ELSE coalesce(?,deadline) END,
        priority=coalesce(?,priority),label=coalesce(?,label),
        time_spent=time_spent+?, updated_at=? WHERE list_id=? AND id=?""",
        (
            title,
            description,
            clear_deadline,
            deadline.isoformat() if deadline else None,
            priority,
            label,
            minutes,
            now,
            target,
            task_id,
        ),
    )
    if status == Status.DONE:
        db.execute(
            """WITH RECURSIVE tree(id) AS (
            SELECT ? UNION ALL SELECT t.id FROM tasks t JOIN tree ON t.parent_id=tree.id
            WHERE t.list_id=?
        ) UPDATE tasks SET status='Completed',completed_at=coalesce(completed_at,?), updated_at=?
          WHERE list_id=? AND id IN (SELECT id FROM tree)""",
            (task_id, target, now, now, target),
        )
    elif status:
        db.execute(
            "UPDATE tasks SET status=?,completed_at=NULL WHERE list_id=? AND id=?",
            (status.value, target, task_id),
        )
    if track:
        for entity, row in before.items():
            activity.record(
                db,
                entity,
                now,
                before=row["status"],
                status=status,
                minutes=minutes if row["id"] == task_id else 0,
            )
    if syncing:
        journal.edited_tasks(db, target, task_id, before, subtree, action_ns=action_ns)
