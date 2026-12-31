"""Session-local edits. Only a successful batch reaches the sync journal."""

from dataclasses import dataclass, replace
from math import ceil
from time import monotonic, time_ns

from . import application, database
from .models import Status, Task

IDLE_SECONDS = 15
MAX_SECONDS = 300


@dataclass(frozen=True)
class EditableTask(Task):
    """Extra fields for local validation and ordering, outside the CLI JSON model."""

    uuid: str
    completed_at: int | None


SELECT = f"""SELECT {application.FIELDS}, t.uuid, t.completed_at
             FROM tasks t WHERE t.list_id=?"""


def load_tasks(db, table):
    target = database.list_id(db, table)
    return [EditableTask.from_row(row) for row in db.execute(SELECT, (target,))]


def subtree(task, children):
    stack = [task]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(children.get(item.id, ()))


@dataclass
class Action:
    task_id: int
    changes: dict
    previous: dict[int, EditableTask]
    timestamp: int

    def apply(self, tasks):
        """Project this gesture, including a whole subtree, without database I/O."""
        if self.changes.get("delete"):
            for key in self.previous:
                del tasks[key]
            return True

        fields = self.changes.copy()
        if fields.pop("clear_deadline", False):
            fields["deadline"] = None
        if "minutes" in fields:
            minutes = fields.pop("minutes")
            total = self.previous[self.task_id].time_spent + minutes
            if not all(-(2**63) <= value < 2**63 for value in (minutes, total)):
                raise ValueError("Minutes outside SQLite integer range.")
            fields["time_spent"] = total
        status = fields.get("status")
        changed = False
        for key, task in self.previous.items():
            values = fields.copy() if key == self.task_id else {"status": status}
            if status == Status.DONE:
                if task.completed_at is None:
                    values["completed_at"] = self.timestamp // 1_000_000_000
            elif status:
                values["completed_at"] = None
            updated = replace(task, **values)
            if updated != task:
                tasks[key] = updated
                changed = True
        return changed

    def persist(self, db, table, target):
        # Under BEGIN IMMEDIATE, validate against the state *after* preceding
        # actions. Direct child counts also catch newly added descendants.
        cascade = (
            self.changes.get("delete") or self.changes.get("status") == Status.DONE
        )
        for key, before in self.previous.items():
            row = db.execute(SELECT + " AND t.id=?", (target, key)).fetchone()
            if row is not None and not cascade:
                # A concurrent child edit does not affect a single-task edit.
                before = replace(before, subtasks=row["subtasks"])
            if row is None or EditableTask.from_row(row) != before:
                raise ValueError(
                    "Task changed in another window. Undo the conflicting edit."
                )
        application.edit_task_in_transaction(
            db, table, self.task_id, action_ns=self.timestamp, **self.changes
        )


class History:
    def __init__(self, db, table, list_uuid):
        self.db = db
        self.table = table
        self.list_uuid = list_uuid
        self.pending = []
        self.undone = []
        self.started = self.due = None

    def _reset_timer(self):
        if not self.pending:
            self.started = self.due = None
            return
        now = monotonic()
        if self.started is None:
            self.started = now
        self.due = min(now + IDLE_SECONDS, self.started + MAX_SECONDS)

    @property
    def remaining(self):
        return None if self.due is None else max(0, ceil(self.due - monotonic()))

    def edit(self, task, tasks, children, changes):
        reopening = task.status == Status.DONE and changes.get("status") in (
            Status.PENDING,
            Status.ACTIVE,
        )
        if "title" in changes or reopening:
            title = changes.get("title", task.title)
            if not title.strip():
                raise ValueError("Title cannot be blank.")
            if any(
                t.id != task.id and t.status != Status.DONE and t.title == title
                for t in children[task.parent_id]
            ):
                raise ValueError("Task with same name already exists on this level.")

        cascade = changes.get("delete") or changes.get("status") == Status.DONE
        affected = subtree(task, children) if cascade else (task,)
        action = Action(task.id, changes, {t.id: t for t in affected}, time_ns())
        if not action.apply(tasks):
            return False
        self.pending.append(action)
        self.undone.clear()
        self._reset_timer()
        return True

    def undo(self, tasks):
        if self.pending:
            action = self.pending.pop()
            tasks.update(action.previous)
            self.undone.append(action)
            self._reset_timer()
            return action.task_id

    def redo(self, tasks):
        if self.undone:
            action = self.undone.pop()
            action.apply(tasks)
            self.pending.append(action)
            self._reset_timer()
            return action.task_id

    def commit(self, expected, *, create=None):
        """Save and read the updated tasks under the same lock. Keep history on failure."""
        with database.write(self.db, expected=expected):
            if database.list_uuid(self.db, self.table) != self.list_uuid:
                raise ValueError("The original list no longer exists.")
            target = database.list_id(self.db, self.table)
            for action in self.pending:
                action.persist(self.db, self.table, target)
            task_id = create() if create else None
            saved = load_tasks(self.db, self.table)
        self.pending.clear()
        self.undone.clear()
        self._reset_timer()
        return saved, task_id
