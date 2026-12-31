"""Keyboard-driven status board for one task list and hierarchy level."""

from datetime import date, timedelta

from prompt_toolkit.filters import Condition
from prompt_toolkit.keys import Keys
from rich.cells import cell_len

from . import application, database
from .add_form import AddForm, Draft
from .console_helper import get_priority_color
from .models import Status
from .picker import NEXT, Browser, load_tasks
from .terminal import EDIT_KEYS, Picker, fit
from .views import ACCENT, SYMBOL, due, duration, tree_badge

COLUMNS = tuple(Status)

HELP = f"""↑ ↓  or  k j    Navigate cards
← →  or  h l    Change column
Shift+← →  or  H L    Move card and follow it
Enter    Start → complete → reopen
Space    View details
/    Search this level across columns
s    Open subtasks     Backspace    Go up
a    Add here          A    Add under selected task
Tab  Switch lists for this board
v    Recent / all completed (top level)

{EDIT_KEYS}

u Undo     Ctrl+R Redo     Ctrl+S Save
Save after 15s idle, on exit, list switch or creation.
Incoming sync discards unsaved changes.
Completing a card completes its subtasks.
q or Esc    Close the board"""


class Board(Browser):
    """Keep the picker selection in sync with the focused status column."""

    def __init__(self, db, table):
        super().__init__(load_tasks(db, table), table, db=db)
        self.set_level(None)

    def _filter(self, tasks):
        self.tasks = self.all
        self.children = self.all_children
        today = date.today()
        earliest = today - timedelta(days=6)
        self.recent = {
            task.id
            for task in tasks
            if task.status == Status.DONE
            and task.completed_at is not None
            and earliest <= date.fromtimestamp(task.completed_at) <= today
        }

    def set_level(self, parent):
        self.parent = parent
        self.positions = dict.fromkeys(COLUMNS, 0)
        self.offsets = dict.fromkeys(COLUMNS, 0)
        self.populate()
        self.column = next((s for s in COLUMNS if self.columns[s]), Status.PENDING)
        self.index = 0

    def populate(self):
        self.columns = {status: [] for status in COLUMNS}
        for task in self.children[self.parent]:
            if (
                self.parent is None
                and task.status == Status.DONE
                and not self.archive
                and task.id not in self.recent
            ):
                continue
            self.columns[task.status].append(task)
        for status, tasks in self.columns.items():
            last = max(0, len(tasks) - 1)
            self.positions[status] = min(self.positions[status], last)
            self.offsets[status] = min(self.offsets[status], last)

    @property
    def rows(self):
        return self.results if self.matches is not None else self.columns[self.column]

    def searchable(self):
        return (task for column in self.columns.values() for task in column)

    def neighbor(self, delta):
        index = COLUMNS.index(self.column) + delta
        if 0 <= index < len(COLUMNS):
            return COLUMNS[index]

    def switch(self, column):
        self.positions[self.column] = self.index
        self.column = column
        self.index = self.positions[column]

    def focus(self, task):
        # An older completion can fall out of the seven-day window on reload.
        if (
            task.parent_id is None
            and task.status == Status.DONE
            and task.id not in self.recent
            and not self.archive
        ):
            self.archive = True
            self.populate()
        if task.parent_id != self.parent:
            self.set_level(task.parent_id)
        self.switch(task.status)
        self.index = self.rows.index(task)

    def descend(self):
        if self.current:
            self.set_level(self.current.id)

    def toggle_archive(self):
        if self.parent is None:
            task = self.current
            self.archive = not self.archive
            self.populate()
            self.index = self.rows.index(task) if task in self.rows else 0

    def _position(self, task_id):
        self.positions[self.column] = self.index
        if self.parent is not None and self.parent not in self.tasks:
            self.set_level(None)
        else:
            self.populate()
            self.index = self.positions[self.column]
        if task_id in self.tasks:
            self.focus(self.tasks[task_id])


def card(task, selected, progress, today, width, detailed, height):
    """Return styled lines, each exactly one column wide."""
    base = (
        "class:selected "
        if selected
        else ("class:muted " if task.status == Status.DONE else "")
    )
    border = base + (ACCENT[task.status] if selected else "class:muted")
    tl, tr, bl, br, h, v = "╔╗╚╝═║" if selected else "┌┐└┘─│"
    if height < 3 or width < 8:
        return [[(base, fit(("› " if selected else "  ") + task.title, width))]]

    room = width - 4
    priority = f"P{task.priority} " if task.priority else ""
    color = get_priority_color(task.priority) if priority else ""
    title = [(base + color, priority), (base, fit(task.title, room - len(priority)))]
    lines = [title]
    meta = []
    if task.deadline:
        overdue = task.deadline < today and task.status != Status.DONE
        meta.append(
            (
                base + ("class:error" if overdue else ""),
                due(task, today, short=not detailed).plain,
            )
        )
    if task.time_spent:
        meta.append((base + "class:muted", duration(task.time_spent)))
    if task.label:
        meta.append((base + "class:accent", "#" + task.label))
    if progress:
        badge = tree_badge(progress, width if detailed else 0).plain
        if detailed:
            lines.append([(base + ACCENT[Status.DONE], badge)])
        else:
            meta.insert(0, (base + ACCENT[Status.DONE], badge))

    if meta:
        info = []
        left = room
        for style, value in meta:
            if info:
                if left < 3 + min(4, cell_len(value)):
                    break
                info.append((base + "class:muted", " · "))
                left -= 3
            value = fit(value, min(left, cell_len(value)))
            info.append((style, value))
            left -= cell_len(value)
        lines.append(info)

    result = [[(border, tl + h * (width - 2) + tr)]]
    for row in lines[: height - 2]:
        pad = room - sum(cell_len(text) for _, text in row)
        result.append([(border, v + " "), *row, (border, " " * (pad + 1) + v)])
    result.append([(border, bl + h * (width - 2) + br)])
    return result


def column_lines(board, status, width, height, detailed, today):
    tasks = board.columns[status]
    if not tasks:
        return [[("class:muted", fit("  No tasks", width))]]
    active = board.column == status
    index = board.index if active else board.positions[status]

    def render(i):
        task = tasks[i]
        return card(
            task,
            active and i == index,
            board.progress.get(task.id),
            today,
            width,
            detailed,
            height,
        )

    # Work outwards from the cursor so tall cards never push it off screen.
    first = index
    rows = render(index)
    while first > board.offsets[status]:
        previous = render(first - 1)
        if len(previous) + len(rows) > height:
            break
        first -= 1
        rows = previous + rows
    board.offsets[status] = first
    for i in range(index + 1, len(tasks)):
        following = render(i)
        if len(rows) + len(following) > height:
            break
        rows.extend(following)
    return rows


def board_rows(board, width, height):
    narrow = width < 70
    statuses = [board.column] if narrow else COLUMNS
    size = max(1, (width - len(statuses) + 1) // len(statuses))
    today = date.today()
    result = []
    tab_width = max(1, (width - 2) // 3)
    for status in COLUMNS:
        active = board.column == status
        count = len(board.columns[status])
        prefix = "› " if active else "  "
        name = status.value.upper()
        if narrow:
            name = {
                Status.PENDING: "Pending",
                Status.ACTIVE: "Active",
                Status.DONE: "Done",
            }[status]
        label = f"{prefix}{SYMBOL[status]} {name} {count}"
        if cell_len(label) > tab_width:
            label = f"{prefix}{SYMBOL[status]} {count}"
        style = ("class:selected " if active else "bold ") + ACCENT[status]
        result.append((style, fit(label, tab_width)))
        if status != Status.DONE:
            result.append(("", " "))
    if height < 2:
        return result
    columns = [
        column_lines(board, s, size, height - 1, width >= 100, today) for s in statuses
    ]
    for row in range(max(map(len, columns))):
        result.append(("", "\n"))
        for i, column in enumerate(columns):
            if i:
                result.append(("", " "))
            result.extend(column[row] if row < len(column) else [("", " " * size)])
    return result


class Kanban(Picker):
    help_text = HELP

    def header(self):
        b = self.browser
        path = b.table
        if b.parent is not None:
            task = b.tasks[b.parent]
            path = " › ".join(filter(None, (path, b.path(task), task.title)))
            done, total = b.progress.get(b.parent, (0, 0))
            summary = f"{done}/{total} completed"
        else:
            summary = "All completed" if b.archive else "Completed · 7 days"
        if self.searching:
            summary = f"Search  {b.index + 1 if b.rows else 0}/{len(b.rows)}"
        room = self.width - len(summary) - 2
        if b.parent is not None and cell_len(path) >= room:
            path = "… › " + b.tasks[b.parent].title
        return fit(" " + path, room) + f" {summary} "

    def rows(self):
        if self.searching:
            return super().rows()
        return board_rows(self.browser, self.width, self.app.output.get_size().rows - 3)

    def task_context(self):
        b = self.browser
        if self.searching:
            return super().task_context()
        if b.current:
            planned = (
                "Planned today  ·  "
                if b.current.selected and b.day == date.today()
                else ""
            )
            return fit(
                f" {b.index + 1}/{len(b.rows)}  ·  {planned}{b.current.title}",
                self.width,
            )
        return fit(" No cards here. Press a to add a task.", self.width)

    def footer(self):
        if self.searching:
            return super().footer()
        b = self.browser
        hints = []
        if b.current:
            action = NEXT[b.current.status][0]
            if b.current.status == Status.ACTIVE and b.current.subtasks:
                action += " tree"
            hints.append(f"↵ {action}")
        hints.append("a Add")
        if b.parent is not None:
            hints.append("⌫ Up")
        if b.current:
            hints.append("⇧←→ Move")
        hints.extend(["/ Find", "Tab List", "s Subtasks", "Space Details"])
        if b.parent is None:
            hints.append("v Recent" if b.archive else "v All")
        end = "? Keys  q Quit"
        while hints and cell_len("  ".join([*hints, end])) >= self.width:
            hints.pop()
        return " " + "  ".join([*hints, end])

    def bindings(self):
        kb = super().bindings()
        browsing = Condition(lambda: not self.popup and not self.searching)
        for key in ("s-left", "s-right", "tab", "backspace"):
            kb.add(key, filter=browsing)(self.handle)
        return kb

    def replacement(self, table):
        return Board(self.db, table)

    def accept_choice(self, browser):
        name = browser.current.title
        if name != self.browser.table and self.flush():
            self.browser = Board(self.browser.db, name)

    def create_task(self, form, title, values):
        b = self.browser

        def create():
            if database.list_uuid(self.db, form.table) != form.list_uuid:
                raise ValueError("The destination list changed.")
            return application.add_task_in_transaction(
                self.db, form.table, title, **values
            )

        # Refresh even for Ctrl+N so another draft sees the newly created parent.
        saved, task_id = b.history.commit(self.remote, create=create)
        b.refresh(b.current.id if b.current else None, saved)
        return task_id

    def finish_add(self, created):
        b = self.browser
        if created:
            table, task_id = created
            if table != b.table:
                self.browser = b = Board(b.db, table)
            b.focus(b.tasks[task_id])
            self.notice = f"Created  ·  {b.current.title}"

    def press(self, key):
        if self.popup or self.searching:
            return super().press(key)
        b = self.browser
        if key in ("left", "h", "right", "l"):
            target = b.neighbor(-1 if key in ("left", "h") else 1)
            if target:
                b.switch(target)
        elif key in (Keys.ShiftLeft, "H", Keys.ShiftRight, "L"):
            target = b.neighbor(-1 if key in (Keys.ShiftLeft, "H") else 1)
            if target and b.current:
                self.save(status=target)
        elif key == "s":
            b.descend()
        elif key == Keys.Backspace:
            b.ascend()
        elif key == "v":
            b.toggle_archive()
        elif key == Keys.Tab:
            self.select_list(b.db, b.table, "Switch list")
        elif key == "a" or (key == "A" and b.current):
            parent = b.parent if key == "a" else b.current.id
            self.form = AddForm(b.db, b.table, Draft(parent_id=parent), host=self)
            self.popup = "add"
        else:
            super().press(key)
