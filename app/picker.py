"""Task navigation shared by the editor and single-action pickers."""

import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, timedelta

import click

from . import application, database
from .models import Status, Task
from .undo import History, load_tasks, subtree

NEXT = {
    Status.PENDING: ("Start", Status.ACTIVE),
    Status.ACTIVE: ("Complete", Status.DONE),
    Status.DONE: ("Reopen", Status.PENDING),
}


def deadline(value: str, today: date) -> date:
    from .dates import parse_date

    value = value.strip().lower()
    if value == "today":
        return today
    if value == "tomorrow":
        return today + timedelta(days=1)
    weekdays = "monday tuesday wednesday thursday friday saturday sunday".split()
    if value in weekdays:
        return today + timedelta(
            days=(weekdays.index(value) - today.weekday()) % 7 or 7
        )
    return parse_date(value, today)


def match(title, query):
    """Return matching character offsets, preferring a contiguous phrase."""
    title = title.lower()
    start = title.find(query)
    if start >= 0:
        return list(range(start, start + len(query)))
    positions = []
    for char in query:
        start = title.find(char, positions[-1] + 1 if positions else 0)
        if start < 0:
            return None
        positions.append(start)
    return positions


@dataclass(frozen=True)
class ListChoice:
    """A flat row for the same searchable browser used for parent tasks."""

    id: str
    title: str
    parent_id: None = None


def loaded_progress(tasks) -> dict[int, tuple[int, int]]:
    """Count all direct children before applying the picker's status filter."""
    counts, done = Counter(), Counter()
    for task in tasks:
        if task.parent_id is not None:
            counts[task.parent_id] += 1
            if task.status == Status.DONE:
                done[task.parent_id] += 1
    return {key: (done[key], n) for key, n in counts.items()}


class Browser:
    def __init__(self, tasks, table, *, db=None, task_id=None, archive=False):
        self.table = table
        self.db = db
        self.list_uuid = (
            database.list_uuid(db, table)
            if db is not None and table is not None
            else None
        )
        self.archive = archive
        self.parent = None
        self.index = 0
        self.matches = None
        self._load(tasks)
        if task_id is not None:
            if task_id not in self.tasks:
                raise ValueError("Task does not exist.")
            self.focus(self.tasks[task_id])

    def _load(self, tasks):
        self.day = date.today()
        self.all = {t.id: t for t in tasks}
        if self.db is None:
            self.progress = {}
            self._filter(self.all.values())
            return
        self.history = History(self.db, self.table, self.list_uuid)
        self._index()

    def _index(self):
        # Cascades, duplicate checks and progress always use the real hierarchy.
        # A filtered picker may hide a child or display it above a hidden parent.
        self.progress = loaded_progress(self.all.values())
        for key, task in self.all.items():
            count = self.progress.get(key, (0, 0))[1]
            if task.subtasks != count:
                self.all[key] = replace(task, subtasks=count)
        ordered = self.ordered_tasks()
        self.all_children = defaultdict(list)
        for task in ordered:
            self.all_children[task.parent_id].append(task)
        self._filter(ordered)

    def ordered_tasks(self):
        def order(task):
            day = task.deadline
            if task.status == Status.DONE:
                day = (
                    date.fromtimestamp(task.completed_at)
                    if task.completed_at is not None
                    else None
                )
            return (
                task.status.value,
                day is None,
                day,
                -task.priority,
                task.table_name,
                task.local_id,
            )

        return sorted(self.all.values(), key=order)

    def _filter(self, tasks):
        self.tasks = {t.id: t for t in tasks if self.visible(t)}
        self.children = defaultdict(list)
        for task in self.tasks.values():
            self.children[self.level(task)].append(task)

    def visible(self, task):
        return self.db is None or (task.status == Status.DONE) == self.archive

    def level(self, task):
        return task.parent_id if task.parent_id in self.tasks else None

    def path(self, task):
        names = []
        while task.parent_id in self.all:
            task = self.all[task.parent_id]
            names.append(task.title)
        return " › ".join(reversed(names))

    @property
    def rows(self):
        return self.results if self.matches is not None else self.children[self.parent]

    @property
    def current(self) -> Task | ListChoice | None:
        return self.rows[self.index] if self.rows else None

    def move(self, delta):
        if self.rows:
            self.index = (self.index + delta) % len(self.rows)

    def focus(self, task):
        self.parent = self.level(task)
        self.index = self.rows.index(task)

    def descend(self):
        if self.current and self.children.get(self.current.id):
            self.parent = self.current.id
            self.index = 0

    def ascend(self):
        if self.parent is not None:
            self.focus(self.tasks[self.parent])

    def searchable(self):
        return self.tasks.values()

    def search_text(self, task):
        return task.title

    def search(self, query):
        if self.matches is None:
            self.previous = self.index
        self.matches = {}
        self.results = []
        query = query.strip().lower()
        for task in self.searchable():
            positions = match(self.search_text(task), query)
            if positions is not None:
                self.matches[task.id] = positions
                self.results.append(task)

        def rank(task):
            hits = self.matches[task.id]
            return hits[-1] - hits[0], hits[0]

        if query:
            self.results.sort(key=rank)
        self.index = 0

    def end_search(self, accept):
        task = self.current
        self.matches = None
        self.index = self.previous
        if accept and task:
            self.focus(task)

    def reload(self, query, *, items=None):
        """Rebuild the underlying level before reapplying a live search."""
        searching = self.matches is not None
        selected = self.current.id if self.current else None
        if searching:
            self.end_search(False)
        previous = self.current.id if self.current else None
        if self.db is None:
            self._load(items)
            self.index = next(
                (i for i, row in enumerate(self.rows) if row.id == previous), 0
            )
        else:
            self.refresh(previous, items)
        if searching:
            self.search(query)
            self.index = next(
                (i for i, row in enumerate(self.rows) if row.id == selected), 0
            )

    def descendant_count(self):
        return sum(1 for _ in subtree(self.current, self.all_children)) - 1

    def update(self, **changes):
        return self.edit(self.current, **changes)

    def edit(self, task, **changes):
        if self.history.edit(task, self.all, self.all_children, changes):
            self._index()
            self._position(task.id)
            return True
        return False

    def step(self, redo=False):
        if redo and self.history.undone:
            target = self.history.undone[-1].task_id
            if target in self.tasks:
                self.focus(self.tasks[target])
        key = self.history.redo(self.all) if redo else self.history.undo(self.all)
        if key is not None:
            self._index()
            self._position(key)
            return True
        return False

    def refresh(self, task_id, items=None):
        self._load(load_tasks(self.db, self.table) if items is None else items)
        self._position(task_id)

    def _position(self, task_id):
        # Edits can reorder siblings or remove the last visible child.
        if task_id in self.tasks:
            self.focus(self.tasks[task_id])
        elif self.rows:
            self.index = min(self.index, len(self.rows) - 1)
        elif self.parent in self.tasks:
            self.ascend()
        else:
            self.parent, self.index = None, 0


def list_choices(db):
    return [
        ListChoice(*row)
        for row in db.execute("SELECT uuid,name FROM task_lists ORDER BY id")
    ]


def run_picker(db, table, *, editing, task_id=None, archive=False):
    from .terminal import Picker

    with database.read(db):
        tasks = load_tasks(db, table)
        if task_id is not None:
            archive = any(t.id == task_id and t.status == Status.DONE for t in tasks)
        browser = Browser(tasks, table, db=db, task_id=task_id, archive=archive)
        if not browser.tasks:
            raise click.ClickException(
                "No completed tasks." if browser.archive else "No open tasks."
            )
        require_terminal("supply the action and task ID")
        ui = Picker(browser, editing=editing)
    selected = ui.run()
    if not editing:
        if selected is None:
            raise click.exceptions.Exit()
        return ui.browser.table, selected, ui.remote


def choose(db, table, archive=False):
    return run_picker(db, table, editing=False, archive=archive)


def edit_tasks(db, table, task_id=None, archive=False):
    run_picker(db, table, editing=True, task_id=task_id, archive=archive)


def require_terminal(instruction):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise click.ClickException(
            f"Interactive selection requires a terminal. In scripts, {instruction}."
        )


def add_tasks(db, table, subtask, desc, **values):
    require_terminal('supply a title, e.g. devcord add "Read"')
    from .add_form import AddForm, Draft

    with database.read(db):
        target = database.list_id(db, table)
        if values["parent_id"] is not None:
            application.get_task(db, target, values["parent_id"])
        form = AddForm(db, table, Draft(**values), subtask=subtask, desc=desc)
    form.run()
