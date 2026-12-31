"""Interactive task picker. Imported only for terminal sessions."""

import asyncio
import sqlite3
from datetime import date

from prompt_toolkit import Application
from prompt_toolkit.application import get_app
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import (
    ConditionalContainer,
    Float,
    FloatContainer,
    FormattedTextControl,
    HSplit,
    Layout,
    Window,
)
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import Frame, TextArea
from rich.cells import cell_len, set_cell_size

from . import activity, database, journal
from .console_helper import get_priority_color
from .models import Status
from .picker import NEXT, Browser, deadline, list_choices, load_tasks
from .views import SYMBOL, due, duration

REFRESH_INTERVAL = 0.5

FIELDS = {
    "n": ("Rename", "title"),
    "e": ("Description", "description"),
    "d": ("Deadline", "deadline"),
    "r": ("Priority", "priority"),
    "b": ("Label", "label"),
    "t": ("Add minutes", "minutes"),
}
STATES = {"i": Status.ACTIVE, "c": Status.DONE, "p": Status.PENDING}
EDIT_KEYS = """i    Mark in progress
c    Complete with all subtasks
p    Mark pending
n    Rename
d    Set or clear deadline
e    Edit description
r    Set priority (0–5)
b    Set label
t    Add minutes (negative to subtract)
T    Add to / remove from today's plan
x    Delete with confirmation"""
HELP = f"""↑ ↓  or  k j    Move between tasks
← →  or  h l    Parent / subtasks
/    Search titles at every level
Space    View task details
Enter    Start → complete → reopen

{EDIT_KEYS}

u Undo     Ctrl+R Redo     Ctrl+S Save
Save after 15s idle, 5 minutes of edits or on exit.
Incoming sync discards unsaved changes.
Use devcord edit -ar to reopen completed tasks.
q or Esc    Close the picker"""

STYLE = Style.from_dict(
    {
        "heading": "bg:#183449 #a1edf0 bold",
        "selected": "bg:#20384e #ffffff bold",
        "match": "#ffcf66 bold underline",
        "muted": "#879baa",
        "accent": "#44c9cc bold",
        "error": "#ff756f bold",
        "keys": "bg:#183449 #d2ebf3",
        "frame": "bg:#172934 #edf6ff",
        "frame.border": "#5fadb6",
        "frame.label": "#a1edf0 bold",
        "field": "bg:#274458 #ffffff",
    }
)


def fit(text, width):
    text = " ".join(text.splitlines()).expandtabs(2)
    if width <= 0:
        return ""
    if cell_len(text) > width:
        return set_cell_size(text, width - 1) + "…"
    return set_cell_size(text, width)


def line(content, style=""):
    return Window(
        FormattedTextControl(content), height=1, style=style, wrap_lines=False
    )


def task_rows(b, width, height):
    first = b.index // height * height
    result = []
    today = date.today()
    for index, task in enumerate(b.rows[first : first + height], first):
        if result:
            result.append(("", "\n"))
        result.extend(task_row(b, task, index == b.index, today, width))
    return result


def task_row(b, task, selected, today, width):
    base = "class:selected " if selected else ""
    prefix = " › " if selected else "   "
    color = get_priority_color(task.priority) if task.priority else ""
    yield base, prefix
    yield base + color, SYMBOL[task.status] + " "
    suffix = ""
    if task.id in b.progress and width >= 32:
        done, total = b.progress[task.id]
        suffix += f" {done}/{total}"
    if b.children.get(task.id):
        suffix += " ›"
    room = width - 6 - (10 if width >= 46 else 0) - (10 if width >= 58 else 0)
    if b.matches is not None and task.parent_id is not None:
        path = b.path(task)
        if path and room >= 16:
            suffix += "  ‹ " + fit(path, min(room // 2, cell_len(path)))
    title = fit(task.title, room - cell_len(suffix))
    hits = b.matches[task.id] if b.matches is not None else ()
    last = 0
    for i in hits:
        if i >= len(title):
            break
        yield base, title[last:i]
        yield base + "class:match", title[i]
        last = i + 1
    yield base, title[last:]
    yield base + "class:muted", suffix
    if width >= 46:
        overdue = task.deadline and task.deadline < today and task.status != Status.DONE
        day = due(task, today, short=True).plain
        yield base + ("class:error" if overdue else ""), fit(day.rjust(10), 10)
    if width >= 58:
        time = duration(task.time_spent) if task.time_spent else ""
        yield base + "class:muted", fit(time.rjust(10), 10)
    yield base, " "


class TaskScreen:
    """Shared terminal lifecycle, key handling and task field dialogs."""

    def __init__(self, body, focus, host=None):
        self.popup = None
        self.notice = ""
        self.error = ""
        # Scope keys to this screen so typing in a nested form cannot edit a card.
        self.container = FloatContainer(
            body, floats=[], modal=True, key_bindings=self.bindings()
        )
        self.host = host
        if host:
            self.app = host.app
            host.show_float(
                self.container,
                self.dialog_title,
                self.dialog_height,
                focus,
                width=self.dialog_width,
            )
            return
        self.remote = (
            journal.remote_checkpoint(self.db) if self.db is not None else None
        )
        self.app = Application(
            layout=Layout(self.container, focused_element=focus),
            style=STYLE,
            full_screen=True,
        )
        self.app.ttimeoutlen = 0.05

    def run(self):
        if self.db is not None:
            from . import service

            if service.automatic(self.db):
                service.notify("window")
            self.app.pre_run_callables.append(
                lambda: self.app.create_background_task(self.watch_changes())
            )
        try:
            return self.app.run(set_exception_handler=False)
        except (EOFError, KeyboardInterrupt):
            self.on_interrupt()
            return None

    def on_interrupt(self):
        """Allow a running timer to stop even if the terminal disconnects."""

    async def watch_changes(self):
        # Run on the input loop so a reload never interrupts a key handler.
        day = date.today()
        while True:
            await asyncio.sleep(REFRESH_INTERVAL if self.remote is not None else 1)
            try:
                day = activity.rollover(self.db, day)
                self.check_sync()
            except sqlite3.OperationalError as error:
                # Keep the last view usable and retry on the next tick.
                self.error = self.notice = f"Refresh delayed · {error}"
                self.app.invalidate()

    def check_sync(self):
        if self.remote is None:
            return False
        with database.read(self.db):
            latest = journal.remote_checkpoint(self.db)
            if latest == self.remote:
                return False
            self.reload()
            self.remote = latest
        self.app.invalidate()
        return True

    def synced_notice(self, message):
        # Capture typing until dismissal. Leftover field input must never turn
        # into shortcuts on the next selected task.
        if self.popup:
            self.close_popup()
        self.show_popup("sync", "Synced", message)

    def reload_choices(self):
        if self.popup == "L":
            self.choices.reload(self.query.text, items=list_choices(self.db))
        elif self.popup == "s":
            self.choices.table = self.table
            self.choices.reload(self.query.text)

    @property
    def width(self):
        if self.host:
            return max(1, min(self.dialog_width - 2, self.host.width - 4))
        return self.app.output.get_size().columns

    @property
    def height(self):
        if self.host:
            return max(1, min(self.dialog_height - 2, self.host.height - 4))
        return get_app().output.get_size().rows

    def close_popup(self):
        self.app.layout.focus_last()
        self.container.floats.clear()
        self.popup = None
        self.error = ""

    def open_field(self, key, task):
        title, field = FIELDS[key]
        text = str(getattr(task, field, None) or "")
        if key == "d" and task.deadline:
            title += f" · {task.deadline}"
            text = ""
        if key == "r":
            text = f"Current priority  {task.priority}    Choose 0–5"
        if key == "t":
            title += f" · {duration(task.time_spent)} spent"
        self.show_popup(key, title, text)

    def show_popup(self, key, title, text):
        readonly = key in (" ", "?", "x", "r", "sync")
        self.popup = key
        self.error = ""
        multiline = readonly or key == "e"
        self.field = TextArea(
            text=text,
            read_only=readonly,
            multiline=multiline,
            wrap_lines=multiline,
            style="" if readonly else "class:field",
        )
        self.field.window.always_hide_cursor = Condition(lambda: readonly)
        if not readonly:
            self.field.buffer.cursor_position = len(text)
            self.field.buffer.on_text_changed += self.clear_error
        body = HSplit([self.field, line(self.hint, "class:accent")])
        height = {"sync": 6, " ": 16, "?": 23, "x": 7, "r": 5, "e": 10}.get(key, 4)
        self.show_float(body, title, height, self.field)

    def show_float(self, body, title, height, focus, width=62):
        frame = Frame(body, title=title)
        self.container.floats.append(
            Float(
                content=frame,
                width=lambda: min(width, max(1, self.width - 2)),
                height=lambda: min(height, max(1, self.height - 2)),
            )
        )
        self.app.layout.update_parents_relations()
        self.app.layout.focus(focus)

    def select_list(self, db, table, title):
        choices = Browser(list_choices(db), table)
        choices.focus(choices.tasks[database.list_uuid(db, table)])
        self.show_choices("L", title, choices)

    def show_choices(self, key, title, choices):
        self.choices = choices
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
        height = max(1, min(self.height - 6, 10))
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
        return "↵ Select   ↑↓ Move   Esc Cancel"

    def choose(self, key):
        if key in ("up", "down"):
            self.choices.move(-1 if key == "up" else 1)
        elif key == Keys.Enter and self.choices.current:
            self.accept_choice(self.choices)
            self.close_popup()

    def clear_error(self, _):
        self.error = ""

    def hint(self):
        if self.error:
            return [("class:error", self.error)]
        if self.popup == "sync":
            return "Enter or Esc to continue"
        if self.popup in (" ", "?"):
            return "↑↓ Scroll   Esc Close"
        if self.popup == "x":
            return "y Delete   n / Esc Cancel"
        if self.popup == "r":
            return "0 Clear   1–5 Set priority   Esc Cancel"
        if self.popup == "d":
            if not self.field.text.strip():
                return "Enter Clear   today, +3, Friday or DD/MM/YYYY"
            try:
                day = deadline(self.field.text, date.today())
                return day.strftime("%a, %d %b %Y") + "   Enter Apply   Esc Cancel"
            except (ValueError, OverflowError):
                return "Try tomorrow, +3, Friday or DD/MM/YYYY"
        return "Enter Apply   Esc Cancel" + (
            "   Ctrl-J New line" if self.popup == "e" else ""
        )

    def submit(self):
        key = self.popup
        text = self.field.text
        if key == "d":
            if text.strip():
                self.save(deadline=deadline(text, date.today()))
            else:
                self.save(clear_deadline=True)
        elif key == "t":
            try:
                minutes = int(text)
            except ValueError:
                raise ValueError("Enter a whole number of minutes.") from None
            self.save(minutes=minutes)
        else:
            self.save(**{FIELDS[key][1]: text})

    def bindings(self):
        kb = KeyBindings()
        reading = Condition(lambda: self.popup in ("?", " ", "r", "x"))

        @kb.add("c-c")
        @kb.add("escape", eager=True)
        def cancel(event):
            if self.popup:
                self.close_popup()
            else:
                self.cancel()

        @kb.add("c-j", filter=Condition(lambda: self.popup == "e"))
        def newline(event):
            event.current_buffer.newline()

        choosing = Condition(lambda: self.popup in ("s", "L"))
        for key in ("up", "down"):
            kb.add(key, filter=choosing)(self.handle)
        for key in ("left", "right", "delete", "/"):
            kb.add(key, filter=choosing & Condition(lambda: not self.query.text))(
                self.handle
            )
        kb.add("enter")(self.handle)
        for key in "ynq ?012345":
            kb.add(key, filter=reading)(self.handle)
        return kb

    def handle(self, event):
        key = event.key_sequence[-1].key
        root = self.host or self
        try:
            if root.check_sync():
                # This key targeted the previous view. Don't send it to the
                # replacement row or dismiss a newly opened sync notice.
                if not self.popup:
                    self.notice = (
                        self.notice or "Synced"
                    ) + " · Action skipped, please retry"
                elif self.popup in FIELDS:
                    self.error = "Synced · Review and try again"
                return
            self.notice = self.error = ""
            self.press(key)
        except database.RemoteChange:
            root.check_sync()
        except (ValueError, OverflowError, sqlite3.Error) as error:
            self.error = str(error)
            if not self.popup:
                self.notice = self.error

    def popup_key(self, key):
        if self.popup == "sync" and key == Keys.Enter:
            self.close_popup()
        elif self.popup in ("s", "L"):
            self.choose(key)
        elif self.popup == "x" and key == "y":
            self.save(delete=True)
        elif self.popup == "x" and key == "n":
            self.close_popup()
        elif self.popup == "r" and key in "012345":
            self.save(priority=int(key))
        elif self.popup in (" ", "?") and key in (" ", "?", "q", Keys.Enter):
            self.close_popup()
        elif self.popup in FIELDS and self.popup != "r" and key == Keys.Enter:
            self.submit()


class Picker(TaskScreen):
    help_text = HELP

    def __init__(self, browser: Browser, *, editing=True):
        self.browser = browser
        self.db = browser.db
        self.editing = editing and browser.db is not None
        self.search = TextArea(multiline=False, prompt=" / ", style="class:field")
        self.search.buffer.on_text_changed += self.filter
        self.listing = Window(
            FormattedTextControl(self.rows, focusable=True), always_hide_cursor=True
        )
        body = HSplit(
            [
                line(self.header, "class:heading"),
                ConditionalContainer(self.search, Condition(lambda: self.searching)),
                self.listing,
                line(self.context),
                line(self.footer, "class:keys"),
            ]
        )
        super().__init__(body, self.listing)
        if self.editing:
            self.app.pre_run_callables.append(
                lambda: self.app.create_background_task(self.watch_pending())
            )

    def replacement(self, table):
        return Browser(
            load_tasks(self.db, table), table, db=self.db, archive=self.browser.archive
        )

    def reload(self):
        b = self.browser
        previous = b.current
        count = len(b.history.pending) if self.editing else 0
        table = database.list_name(self.db, b.list_uuid) if b.list_uuid else None
        if b.list_uuid and table is None:
            searching = self.searching
            self.browser = b = self.replacement(database.current_list(self.db))
            if searching:
                b.search(self.search.text)
            self.notice = f"List removed · Showing {b.table}"
        else:
            b.table = table
            b.reload(self.search.text)
            self.notice = "Synced"
        if count:
            self.notice += (
                f" · Discarded {count} unsaved change{'s' if count != 1 else ''}"
            )
        self.error = ""
        lost_selection = previous and (not b.current or b.current.uuid != previous.uuid)
        if self.popup == "add":
            self.form.reload()
        elif self.popup == "L":
            self.reload_choices()
        elif self.popup == "x":
            self.synced_notice("Tasks changed. Delete cancelled.")
        elif not self.popup and not self.editing and lost_selection:
            self.synced_notice("Selection changed. Review the task before selecting.")
        elif self.popup in FIELDS or self.popup == " ":
            if lost_selection:
                self.synced_notice("The task is no longer in this view.")
            elif self.popup == " ":
                self.field.text = self.details(b.current)
            elif b.current != previous:
                self.synced_notice("Task changed. Unsaved edit discarded.")

    @property
    def searching(self):
        return self.browser.matches is not None

    def header(self):
        b = self.browser
        title = b.table + (" · Completed" if b.archive else "")
        if self.searching:
            title += "  /  Search"
        elif b.parent is not None:
            title += " › " + b.path(b.current)
        count = f"  {b.index + 1 if b.rows else 0}/{len(b.rows)} "
        return fit(" " + title, self.width - len(count)) + count

    def rows(self):
        b = self.browser
        if not b.rows:
            if self.searching:
                return "  No matches"
            return "  No completed tasks" if b.archive else "  No open tasks"
        height = max(1, self.app.output.get_size().rows - 3 - int(self.searching))
        return task_rows(b, self.width, height)

    def context(self):
        if self.editing and not self.searching and not self.error:
            pending = self.pending_status()
            if pending:
                return [("class:accent", fit(" " + pending, self.width))]
        if self.notice:
            return [
                (
                    "class:error" if self.error else "class:accent",
                    fit(" " + self.notice, self.width),
                )
            ]
        return self.task_context()

    def pending_status(self):
        h = self.browser.history
        if h.pending or h.undone:
            remaining = h.remaining
            timer = f" · {remaining}s" if remaining is not None else ""
            hints = []
            if h.pending:
                hints.append(f"{len(h.pending)} unsaved{timer}")
                hints.append("u Undo")
            if h.undone:
                hints.append("Ctrl+R Redo")
            if h.pending:
                hints.append("Ctrl+S Save")
            summary = "   ".join(hints)
            if self.notice:
                summary += "   " + self.notice
            return summary

    def task_context(self):
        task = self.browser.current
        if not task:
            return ""
        parts = [task.status.value, f"P{task.priority}"]
        if self.editing and task.selected and self.browser.day == date.today():
            parts.insert(0, "Planned today")
        if task.label:
            parts.append("#" + task.label)
        if task.deadline:
            parts.append(task.deadline.strftime("%d %b %Y"))
        if task.time_spent:
            parts.append(duration(task.time_spent))
        if self.searching and task.parent_id:
            parts.insert(0, self.browser.path(task))
        return fit(" " + "  ·  ".join(parts), self.width)

    def footer(self):
        task = self.browser.current
        if self.searching:
            action = "Focus" if self.editing else "Select"
            return f" Enter {action}  ↑↓ Move  Esc Cancel"
        if not self.editing:
            if self.width < 64:
                return " ↵ Select  / Search  Esc Cancel"
            return " Enter Select  ↑↓ Move  ←→ Levels  Type to search  Esc Cancel"
        if not task:
            return " ? Keys  q Quit"
        action = NEXT[task.status][0]
        if task.status == Status.ACTIVE and task.subtasks:
            action += " tree"
        if self.width < 44:
            return f" ↵ {action}  / Find  ? Keys  q"
        hints = [
            f"Enter {action}",
            "/ Search",
            "Space Details",
            "n Rename",
            "d Due",
            "↑↓ Move",
            "←→ Levels",
        ]
        end = "  ? Keys  q Quit"
        while len("  ".join(hints) + end) >= self.width:
            hints.pop()
        return " " + "  ".join(hints) + end

    def filter(self, buffer):
        if self.searching:
            self.browser.search(buffer.text)

    def begin_search(self, text=""):
        self.search.buffer.reset(Document(text, len(text)))
        self.browser.search(text)
        self.app.layout.focus(self.search)

    def details(self, task):
        path = self.browser.path(task)
        progress = self.browser.progress.get(task.id)
        count = (
            f"{progress[0]}/{progress[1]} completed" if progress else str(task.subtasks)
        )
        return (
            f"{path + ' › ' if path else ''}{task.title}\n\n"
            f"{task.status.value}  ·  Priority {task.priority}\n"
            f"Deadline   {task.deadline or '—'}\n"
            f"Label      {task.label or '—'}\n"
            f"Time       {duration(task.time_spent)}\n"
            f"Subtasks   {count}\n\n"
            f"{task.description or 'No description'}"
        )

    def open_popup(self, key):
        b = self.browser
        task = b.current
        if key == " ":
            title, text = "Task details", self.details(task)
        elif key == "?":
            title, text = "Shortcuts", self.help_text
        elif key == "x":
            count = b.descendant_count()
            title = "Delete task?"
            scope = f" and {count} subtask{'s' if count != 1 else ''}" if count else ""
            text = f"Delete this task{scope}?\n{task.title}"
        else:
            return self.open_field(key, task)
        self.show_popup(key, title, text)

    async def watch_pending(self):
        # Tick on the input loop, including offline sessions without a listener.
        while True:
            await asyncio.sleep(1)
            self.tick()

    def tick(self):
        remaining = self.browser.history.remaining
        if remaining is not None:
            if remaining == 0:
                self.flush()
            self.app.invalidate()

    def save(self, **changes):
        """Accept a field or shortcut into this session's undo history."""
        task = self.browser.current
        changed = self.browser.update(**changes)
        if self.popup:
            self.close_popup()
        if changed:
            action = "Deleted" if changes.get("delete") else "Edited"
            if "status" in changes:
                action = changes["status"].value
            self.notice = f"{action} · {changes.get('title', task.title)}"

    def refresh_day(self):
        """Finish yesterday's actions on their original day before reloading."""
        b = self.browser
        if b.history.pending and not self.flush():
            return False
        if b.day != date.today():
            with database.read(self.db):
                b.reload(self.search.text)
        return True

    def toggle_plan(self, task):
        b = self.browser
        if b.day != date.today():
            if not self.refresh_day():
                return
            if not b.current or b.current.uuid != task.uuid:
                self.notice = "Selection changed. Review today's tasks."
                return
            task = b.current
        if task.status == Status.DONE and not task.selected:
            self.notice = "Reopen the task before adding it to today."
            return
        self.browser.edit(task, selected=not task.selected)
        action = "Removed from today" if task.selected else "Added to today"
        self.notice = f"{action} · {task.title}"

    def flush(self):
        b = self.browser
        history = b.history
        count = len(history.pending)
        if not count:
            history.undone.clear()
            return True
        try:
            saved, _ = history.commit(self.remote)
        except database.RemoteChange:
            self.check_sync()
            return False
        except (ValueError, OverflowError, sqlite3.Error) as error:
            # Don't repeatedly try a failing write on every timer tick.
            history.due = None
            self.error = self.notice = f"Save failed · {error}"
            return False
        self.error = ""
        self.notice = f"Saved {count} change{'s' if count != 1 else ''}"
        previous = b.current
        b.reload(self.search.text, items=saved)
        if (self.popup in FIELDS or self.popup == "x") and previous != b.current:
            self.synced_notice("Selection changed. Review the task before editing.")
        return True

    def cancel(self):
        if self.searching and self.editing:
            self.browser.end_search(False)
            self.app.layout.focus_last()
        elif not self.editing or self.flush():
            self.app.exit()

    def bindings(self):
        kb = super().bindings()
        browsing = Condition(lambda: not self.popup and not self.searching)
        navigating = Condition(lambda: not self.popup)
        for key in ("up", "down"):
            kb.add(key, filter=navigating)(self.handle)
        for key in ("left", "right", "<any>"):
            kb.add(key, filter=browsing)(self.handle)
        if self.editing:
            for key in ("c-r", "c-s"):
                kb.add(key, filter=browsing)(self.handle)
        return kb

    def press(self, key):
        b = self.browser
        task = b.current
        if self.popup:
            return self.popup_key(key)
        if key in ("up", "down"):
            b.move(-1 if key == "up" else 1)
        elif key == Keys.Enter and task:
            if not self.editing:
                self.app.exit(result=task.id)
            elif self.searching:
                b.end_search(True)
                self.app.layout.focus_last()
            else:
                self.save(status=NEXT[task.status][1])
        elif key == "left" or (self.editing and key == "h"):
            b.ascend()
        elif key == "right" or (self.editing and key == "l"):
            b.descend()
        elif key == "/":
            self.begin_search()
        elif key == " " and task:
            self.open_popup(key)
        elif not self.editing:
            if len(key) == 1 and key.isprintable():
                self.begin_search(key)
        elif key == "q":
            self.cancel()
        elif key == "T" and task and not self.searching:
            self.toggle_plan(task)
        elif key == Keys.ControlS:
            self.flush()
        elif key in ("u", Keys.ControlR):
            redo = key == Keys.ControlR
            if b.step(redo):
                self.notice = "Redone" if redo else "Undone"
            else:
                self.notice = "Nothing to redo" if redo else "Nothing to undo"
        elif key in ("j", "k"):
            b.move(1 if key == "j" else -1)
        elif key == "?" or task and (key in FIELDS or key == "x"):
            self.open_popup(key)
        elif task and key in STATES:
            self.save(status=STATES[key])
