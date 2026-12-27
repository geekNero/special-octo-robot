"""Draft a task interactively when devcord add is called without a title."""

from dataclasses import asdict, dataclass, replace
from datetime import date

from prompt_toolkit.application import get_app
from prompt_toolkit.filters import Condition
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import (
    DynamicContainer,
    FormattedTextControl,
    HSplit,
    VSplit,
    Window,
)
from prompt_toolkit.widgets import Frame, TextArea

from . import application, database
from .console_helper import get_priority_color
from .models import Status
from .picker import Browser, ListChoice, load_tasks
from .terminal import STATES, TaskScreen, fit, line, task_rows
from .views import SYMBOL, due

HELP = """Enter   Create and exit
Ctrl-N  Create another in the same list and parent
Tab     Switch between title and options
Esc     Cancel the popup or discard the current draft

n   Return to the title
d   Set or clear deadline
r   Set priority (0–5)
b   Edit label
e   Edit description
s   Choose a parent task
L   Change the destination list and clear the parent
i   In progress     p   Pending     c   Completed
Space   Preview this draft

In a popup, Enter applies the field to the draft.
Only Create and Ctrl-N write a task."""


@dataclass
class Draft:
    parent_id: int | None = None
    priority: int = 0
    label: str | None = None
    deadline: date | None = None
    status: Status = Status.PENDING
    description: str | None = None


class AddForm(TaskScreen):
    def __init__(self, db, table, draft, *, subtask=False, desc=False):
        self.db = db
        self.table = table
        self.draft = draft
        self.subtask = subtask
        self.parent = ""
        if draft.parent_id is not None:
            tasks = Browser(load_tasks(db, table), table, task_id=draft.parent_id)
            self.set_parent(tasks)
        self.options = False
        self.title = TextArea(multiline=False, style="class:field")
        self.title.buffer.on_text_changed += self.title_changed
        caption = Window(
            FormattedTextControl(lambda: " [n] Title" if self.options else "  Title"),
            width=11,
            style="class:accent",
        )
        title_row = VSplit([caption, self.title], height=1)
        framed = Frame(title_row, height=3)
        self.fields = Window(
            FormattedTextControl(self.summary, focusable=True), always_hide_cursor=True
        )
        body = HSplit(
            [
                line(self.header, "class:heading"),
                DynamicContainer(
                    lambda: (
                        framed if get_app().output.get_size().rows >= 14 else title_row
                    )
                ),
                self.fields,
                line(self.message),
                line(self.footer, "class:keys"),
            ]
        )
        super().__init__(body, self.title)
        self.prompt_description = desc
        if subtask and draft.parent_id is None:
            self.select("s")
        elif desc:
            self.start_description()

    def start_description(self):
        self.prompt_description = False
        self.open_field("e", self.draft)

    def header(self):
        path = self.table + (" › " + self.parent if self.parent else "")
        return fit(" " + path, self.width - 12) + "   New task "

    def title_changed(self, _):
        self.notice = self.error = ""

    def summary(self):
        item = self.draft
        day = due(item, date.today()).plain or "No deadline"
        result = []
        if self.app.output.get_size().rows >= 13:
            result.append(("", "\n"))
        if self.options:
            rows = [
                ("d", "Deadline", day),
                ("r", "Priority", str(item.priority)),
                ("b", "Label", item.label),
                ("e", "Description", item.description),
                ("s", "Parent", self.parent),
                ("L", "List", self.table),
            ]
            if self.app.output.get_size().rows < 11:
                return (
                    f"  {SYMBOL[item.status]} {item.status.value}   P{item.priority}   {day}\n"
                    "  d Due   r Priority   b Label\n"
                    "  e Notes   s Parent   L List\n"
                    "  i Start   p Pending   c Done"
                )
        else:
            result.extend(
                [
                    (
                        "class:accent",
                        f"  {SYMBOL[item.status]} {item.status.value}    ",
                    ),
                    (
                        get_priority_color(item.priority) if item.priority else "",
                        f"P{item.priority}",
                    ),
                    ("", f"    {day}\n"),
                ]
            )
            rows = [
                ("s", "Parent", self.parent),
                ("b", "Label", item.label),
                ("e", "Description", item.description),
            ]
        for key, label, value in rows:
            if self.options:
                result.append(("class:accent", f"  [{key}]"))
            result.append(("class:muted", f"  {label:<13}"))
            result.append(
                (
                    "",
                    fit(value or "—", self.width - (20 if self.options else 15)) + "\n",
                )
            )
        if self.options:
            for key, status in STATES.items():
                style = "class:selected" if item.status == status else ""
                name = (
                    status.value
                    if self.width >= 44
                    else {"i": "Active", "p": "Pending", "c": "Done"}[key]
                )
                result.append((style, f" [{key}] {name} "))
        return result

    def message(self):
        if self.notice:
            return [
                (
                    "class:error" if self.error else "class:accent",
                    fit(" " + self.notice, self.width),
                )
            ]
        if self.options:
            return " n Title   Space Preview   ? Keys"
        return " Ctrl-N Create & next" if self.width < 66 else ""

    def footer(self):
        mode = "Title" if self.options else "Options"
        if self.width < 66:
            return f" ↵ Create  Tab {mode}  Esc Cancel"
        return f" Enter Create    Tab {mode}    Ctrl-N Create & next    Esc Cancel"

    def preview(self):
        d = self.draft
        path = self.table + (" › " + self.parent if self.parent else "")
        return (
            f"{path}\n\n{self.title.text or 'Untitled'}\n\n"
            f"{d.status.value}  ·  Priority {d.priority}\n"
            f"Deadline   {d.deadline or '—'}\n"
            f"Label      {d.label or '—'}\n\n"
            f"{d.description or 'No description'}"
        )

    def toggle_options(self):
        if self.options:
            self.app.layout.focus_last()
        else:
            self.app.layout.focus(self.fields)
        self.options = not self.options

    def cancel(self):
        self.app.exit()

    def save(self, **changes):
        """Apply a dialog to the draft only."""
        if changes.pop("clear_deadline", False):
            changes["deadline"] = None
        self.draft = replace(self.draft, **changes)
        self.close_popup()

    def create(self, again):
        if self.subtask and self.draft.parent_id is None:
            self.select("s")
            return
        title = self.title.text
        application.add_task(self.db, self.table, title, **asdict(self.draft))
        if not again:
            self.app.exit()
            return
        self.draft = Draft(parent_id=self.draft.parent_id)
        self.title.buffer.reset()
        if self.options:
            self.toggle_options()
        self.notice = f"✓ Created “{title}”"

    def set_parent(self, browser):
        task = browser.current
        self.parent = " › ".join(filter(None, [browser.path(task), task.title]))
        self.draft.parent_id = task.id

    def select(self, key):
        if key == "s":
            title = "Select parent"
            self.choices = Browser(
                load_tasks(self.db, self.table), self.table, db=self.db
            )
            if self.draft.parent_id in self.choices.tasks:
                self.choices.focus(self.choices.tasks[self.draft.parent_id])
        else:
            title = "Destination list"
            names = database.list_names(self.db)
            self.choices = Browser(
                [ListChoice(i, name) for i, name in enumerate(names)], self.table
            )
            if self.table in names:
                self.choices.index = names.index(self.table)
        self.popup = key
        self.query = TextArea(multiline=False, prompt=" / ", style="class:field")
        self.query.buffer.on_text_changed += self.filter_choices
        body = HSplit(
            [
                self.query,
                Window(FormattedTextControl(self.choice_rows), always_hide_cursor=True),
                line(self.choice_hint, "class:accent"),
            ]
        )
        self.show_float(body, title, 14, self.query)

    def filter_choices(self, buffer):
        if buffer.text:
            self.choices.search(buffer.text)
        elif self.choices.matches is not None:
            self.choices.end_search(False)

    def choice_rows(self):
        b = self.choices
        width = min(self.width - 4, 60)
        height = max(1, min(self.app.output.get_size().rows - 6, 10))
        if not b.rows:
            return " No matches" if self.query.text else " No open tasks in this list"
        if self.popup == "s":
            return task_rows(b, width, height)
        first = b.index // height * height
        rows = []
        for i, item in enumerate(b.rows[first : first + height], first):
            selected = i == b.index
            prefix = " › " if selected else "   "
            rows.append(
                (
                    "class:selected" if selected else "",
                    fit(prefix + item.title, width) + "\n",
                )
            )
        return rows

    def choice_hint(self):
        if self.popup == "L" or self.query.text:
            return "↵ Select   ↑↓ Move   Esc Cancel"
        clear = (
            "Del Clear   "
            if self.draft.parent_id is not None and not self.subtask
            else ""
        )
        if self.choices.parent is not None:
            return clear + "← " + self.choices.path(self.choices.current)
        return clear + "↵ Select  ←→ Levels  Esc Cancel"

    def choose(self, key):
        b = self.choices
        if key in ("up", "down"):
            b.move(-1 if key == "up" else 1)
        elif key == "left":
            b.ascend()
        elif key == "right":
            b.descend()
        elif key == "delete" and self.popup == "s" and not self.subtask:
            self.draft.parent_id = None
            self.parent = ""
            self.close_popup()
        elif key == Keys.Enter and b.current:
            if self.popup == "s":
                self.set_parent(b)
            elif b.current.title != self.table:
                self.table = b.current.title
                self.draft.parent_id = None
                self.parent = ""
            self.close_popup()
            if self.prompt_description and self.draft.parent_id is not None:
                self.start_description()

    def bindings(self):
        kb = super().bindings()
        main = Condition(lambda: self.popup is None)
        choosing = Condition(lambda: self.popup in ("s", "L"))
        for key in ("tab", "c-n"):
            kb.add(key, filter=main)(self.handle)
        kb.add("<any>", filter=main & Condition(lambda: self.options))(self.handle)
        for key in ("up", "down"):
            kb.add(key, filter=choosing)(self.handle)
        for key in ("left", "right", "delete", "/"):
            kb.add(key, filter=choosing & Condition(lambda: not self.query.text))(
                self.handle
            )
        return kb

    def press(self, key):
        if self.popup in ("s", "L"):
            self.choose(key)
        elif self.popup:
            self.popup_key(key)
        elif key in (Keys.Enter, Keys.ControlN):
            self.create(again=key == Keys.ControlN)
        elif key == Keys.Tab or key == "n":
            self.toggle_options()
        elif key in STATES:
            self.draft.status = STATES[key]
        elif key in ("d", "e", "r", "b"):
            self.open_field(key, self.draft)
        elif key in ("s", "L"):
            self.select(key)
        elif key == "?":
            self.show_popup(key, "Shortcuts", HELP)
        elif key == " ":
            self.show_popup(key, "Preview", self.preview())
