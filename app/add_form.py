"""Draft a task interactively when devcord add is called without a title."""

from dataclasses import asdict, dataclass, replace
from datetime import date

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
from .picker import Browser, load_tasks
from .terminal import STATES, TaskScreen, fit, line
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
    dialog_title = "Add"
    dialog_height = 22
    dialog_width = 84

    def __init__(self, db, table, draft, *, subtask=False, desc=False, host=None):
        self.db = db
        self.table = table
        self.list_uuid = database.list_uuid(db, table)
        self.draft = draft
        self.subtask = subtask
        self.parent = ""
        if draft.parent_id is not None:
            items = host.browser.tasks.values() if host else load_tasks(db, table)
            tasks = Browser(items, table, task_id=draft.parent_id)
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
                DynamicContainer(lambda: framed if self.height >= 14 else title_row),
                self.fields,
                line(self.message),
                line(self.footer, "class:keys"),
            ]
        )
        super().__init__(body, self.title, host)
        self.prompt_description = desc
        if subtask and draft.parent_id is None:
            self.select("s")
        elif desc:
            self.start_description()

    def reload(self):
        name = database.list_name(self.db, self.list_uuid)
        self.notice = "Synced"
        self.error = ""
        if name is None:
            self.table = database.current_list(self.db)
            self.list_uuid = database.list_uuid(self.db, self.table)
            self.parent = ""
            self.draft.parent_id = None
            self.synced_notice(
                f"List removed. Review the new destination ({self.table}) before creating."
            )
            return
        self.table = name
        if self.draft.parent_id is not None:
            tasks = Browser(load_tasks(self.db, self.table), self.table)
            if self.draft.parent_id not in tasks.tasks:
                self.parent = ""
                self.draft.parent_id = None
                self.synced_notice(
                    "Parent removed. Review the destination before creating."
                )
                return
            tasks.focus(tasks.tasks[self.draft.parent_id])
            self.set_parent(tasks)
        if self.popup == " ":
            self.field.text = self.preview()
        else:
            self.reload_choices()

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
        if self.height >= 13:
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
            if self.height < 11:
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
        self.finish(None)

    def finish(self, created):
        if self.host:
            if self.options:
                self.toggle_options()
            self.host.close_popup()
            self.host.finish_add(created)
        else:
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
        if self.host:
            task_id = self.host.create_task(self, title, asdict(self.draft))
        else:
            task_id = application.add_task(
                self.db, self.table, title, expected=self.remote, **asdict(self.draft)
            )
        if not again:
            self.finish((self.table, task_id))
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
        if key == "L":
            return self.select_list(self.db, self.table, "Destination list")
        if self.host and self.table == self.host.browser.table:
            choices = Browser(self.host.browser.ordered_tasks(), self.table, db=self.db)
        else:
            choices = Browser(load_tasks(self.db, self.table), self.table, db=self.db)
        if self.draft.parent_id in choices.tasks:
            choices.focus(choices.tasks[self.draft.parent_id])
        self.show_choices(key, "Select parent", choices)

    def choice_hint(self):
        if self.popup == "L" or self.query.text:
            return super().choice_hint()
        clear = (
            "Del Clear   "
            if self.draft.parent_id is not None and not self.subtask
            else ""
        )
        if self.choices.parent is not None:
            return clear + "← " + self.choices.path(self.choices.current)
        return clear + "↵ Select  ←→ Levels  Esc Cancel"

    def choose(self, key):
        if key == "left":
            self.choices.ascend()
        elif key == "right":
            self.choices.descend()
        elif key == "delete" and self.popup == "s" and not self.subtask:
            self.draft.parent_id = None
            self.parent = ""
            self.close_popup()
        else:
            super().choose(key)
            if (
                not self.popup
                and self.prompt_description
                and self.draft.parent_id is not None
            ):
                self.start_description()

    def accept_choice(self, browser):
        if self.popup == "s":
            self.set_parent(browser)
        elif browser.current.title != self.table:
            self.table = browser.current.title
            self.list_uuid = browser.current.id
            self.draft.parent_id = None
            self.parent = ""

    def bindings(self):
        kb = super().bindings()
        main = Condition(lambda: self.popup is None)
        for key in ("tab", "c-n"):
            kb.add(key, filter=main)(self.handle)
        kb.add("<any>", filter=main & Condition(lambda: self.options))(self.handle)
        return kb

    def press(self, key):
        if self.popup:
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
