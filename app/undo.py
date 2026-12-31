"""Session-local edits. Only a successful batch reaches the sync journal."""

from dataclasses import dataclass, replace
from datetime import date
from math import ceil
from time import monotonic, time_ns

from . import activity, application, database
from .models import Status, Task

IDLE_SECONDS = 15
MAX_SECONDS = 300


@dataclass(frozen=True)
class EditableTask(Task):
    """Extra fields for local validation and ordering, outside the CLI JSON model."""

    id: int | str
    parent_id: int | str | None
    uuid: str
    completed_at: int | None
    table_name: str
    local_id: int
    selected: bool = False

    @classmethod
    def read(cls, row, across_lists, selected=False):
        data = dict(row)
        data["local_id"] = data["id"]
        parent_uuid = data.pop("parent_uuid")
        if across_lists:
            # Browser keys must be unique across lists, including parent links.
            data.update(id=data["uuid"], parent_id=parent_uuid)
        return cls.from_row({**data, "selected": selected})


ALL_TASKS = f"""SELECT {application.FIELDS}, t.uuid, t.completed_at,
                l.name AS table_name, p.uuid AS parent_uuid
             FROM tasks t JOIN task_lists l ON l.id=t.list_id
             LEFT JOIN tasks p ON p.list_id=t.list_id AND p.id=t.parent_id"""
SELECT = ALL_TASKS + " WHERE t.list_id=?"


def load_tasks(db, table):
    selected = activity.selected_tasks(db, date.today())
    if table is None:
        rows = db.execute(ALL_TASKS)
    else:
        rows = db.execute(SELECT, (database.list_id(db, table),))
    return [
        EditableTask.read(row, table is None, row["uuid"] in selected) for row in rows
    ]


def subtree(task, children):
    stack = [task]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(children.get(item.id, ()))


@dataclass
class Action:
    task_id: int | str
    changes: dict
    previous: dict[int | str, EditableTask]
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
        task = self.previous[self.task_id]
        across_lists = table is None
        if across_lists:
            table = task.table_name
            target = database.list_id(db, table)
        # Under BEGIN IMMEDIATE, validate against the state *after* preceding
        # actions. Direct child counts also catch newly added descendants.
        cascade = (
            self.changes.get("delete") or self.changes.get("status") == Status.DONE
        )
        for before in self.previous.values():
            row = db.execute(
                SELECT + " AND t.id=?", (target, before.local_id)
            ).fetchone()
            if row is not None and not cascade:
                # A concurrent child edit does not affect a single-task edit.
                before = replace(before, subtasks=row["subtasks"])
            # Selection is validated separately for its original action day.
            if (
                row is None
                or EditableTask.read(row, across_lists, before.selected) != before
            ):
                raise ValueError(
                    "Task changed in another window. Undo the conflicting edit."
                )
        if "selected" in self.changes:
            activity.set_selected(
                db, task.uuid, self.changes["selected"], self.timestamp
            )
        else:
            application.edit_task_in_transaction(
                db, table, task.local_id, action_ns=self.timestamp, **self.changes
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
                t.table_name == task.table_name
                and t.id != task.id
                and t.status != Status.DONE
                and t.title == title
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
            target = None
            if self.table is not None:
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
