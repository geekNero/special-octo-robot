"""Work on one unfinished item from today's plan, identified by task UUID."""

import sqlite3
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import DynamicContainer, HSplit, VSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.widgets import Frame, TextArea

from . import application, database
from .models import Status
from .plan import PlanBrowser, picker_rows
from .terminal import TaskScreen, fit, line
from .views import ACCENT, SYMBOL, duration

SECOND = 1_000_000_000
MINUTE = 60 * SECOND
EMPTY = "No unfinished tasks in today's plan. Use devcord plan to add one."


@dataclass
class Timer:
    """Keep sub-minute time on this task until the Focus screen closes."""

    day: date
    elapsed: int = 0
    saved: int = 0
    started: int | None = None
    midnight: int = 0
    timestamp: int = 0

    @property
    def running(self):
        return self.started is not None

    @property
    def pending(self):
        return self.elapsed // MINUTE - self.saved

    def start(self):
        self.started = time.monotonic_ns()
        self.timestamp = time.time_ns()
        tomorrow = datetime.combine(self.day + timedelta(days=1), datetime.min.time())
        self.midnight = int(tomorrow.timestamp()) * SECOND

    def sample(self, *, pause=False):
        if not self.running:
            return
        now = time.monotonic_ns()
        wall = time.time_ns()
        delta = now - self.started
        if wall >= self.midnight:
            # A delayed wake-up must not count time in the next, unplanned day.
            delta = min(delta, max(0, self.midnight - self.timestamp))
            wall = self.midnight - 1
            pause = True
        self.elapsed += delta
        self.timestamp = wall
        self.started = None if pause else now


def save_work(db, entity, timer, *, description=None, original=None, complete=False):
    """Resolve the live task under the write lock and credit each minute once."""
    minutes = timer.pending
    with database.write(db):
        row = db.execute(
            """SELECT l.name,t.id,t.description,t.status,a.selected
               FROM tasks t JOIN task_lists l ON l.id=t.list_id
               LEFT JOIN daily_activity a ON a.task_uuid=t.uuid AND a.date=?
               WHERE t.uuid=?""",
            (date.today().isoformat(), entity),
        ).fetchone()
        if row is None:
            raise ValueError("Task deleted. Time cannot be saved.")
        if description is not None or complete:
            if (
                not row["selected"]
                or row["status"] == Status.DONE
                or timer.day != date.today()
            ):
                raise ValueError("Task is no longer in today's open plan.")
            if description is not None and (row["description"] or "") != original:
                raise ValueError("Description changed. Esc loads the latest text.")
        application.edit_task_in_transaction(
            db,
            row["name"],
            row["id"],
            minutes=minutes,
            action_ns=timer.timestamp if minutes else None,
            description=description,
            status=Status.DONE if complete else None,
        )
    # Only acknowledge after SQLite commits. Retrying a rolled-back write is safe.
    timer.saved += minutes


class FocusBrowser(PlanBrowser):
    def _filter(self, tasks):
        self.tasks = {
            t.uuid: t for t in tasks if t.selected and t.status != Status.DONE
        }
        self.children = {None: list(self.tasks.values())}


class Focus(TaskScreen):
    dialog_title = "Focus"
    dialog_width = 104
    dialog_height = 20

    def __init__(self, browser, *, entity=None, host=None):
        self.db = browser.db
        self.version = self.data_version()
        self.browser = browser
        self.browser.search("")
        self.timers = {}
        self.timer = self.task = None
        self.choosing = entity is None
        self.editing = False
        self.interrupted = ""
        self.review = False
        self.query = TextArea(multiline=False, prompt=" / ", style="class:field")
        self.query.buffer.on_text_changed += lambda buffer: self.browser.search(
            buffer.text
        )
        self.editor = TextArea(multiline=True, wrap_lines=True, style="class:field")
        self.summary = Window(
            FormattedTextControl(self.info, focusable=True),
            always_hide_cursor=True,
            wrap_lines=False,
            width=lambda: self.width // 2 - 1 if self.width >= 72 else None,
            height=lambda: (4 if self.short else 7) if self.width < 72 else None,
        )
        notes = Frame(self.editor, title="Description")
        wide = VSplit([self.summary, notes], padding=1)
        narrow = HSplit([self.summary, notes])
        choices = HSplit(
            [
                self.query,
                Window(FormattedTextControl(self.rows), always_hide_cursor=True),
            ]
        )

        def content():
            if self.choosing:
                return choices
            return wide if hasattr(self, "app") and self.width >= 72 else narrow

        body = HSplit(
            [
                line(self.header, "class:heading"),
                DynamicContainer(content),
                line(self.message),
                line(self.footer, "class:keys"),
            ]
        )
        if entity is not None:
            if entity not in self.browser.tasks:
                raise ValueError("Choose an unfinished task from today's plan.")
            self.select(self.browser.tasks[entity])
        super().__init__(body, self.query if self.choosing else self.summary, host)

    def data_version(self):
        return self.db.execute("PRAGMA data_version").fetchone()[0]

    def read_totals(self):
        row = self.db.execute(
            "SELECT time_spent FROM daily_activity WHERE date=? AND task_uuid=?",
            (self.browser.day.isoformat(), self.task.uuid),
        ).fetchone()
        self.today_minutes = row[0] if row else 0

    def load_description(self):
        self.original = self.task.description or ""
        self.editor.buffer.reset(Document(self.original, len(self.original)))

    def select(self, task):
        self.task = task
        self.timer = self.timers.setdefault(
            (self.browser.day, task.uuid), Timer(self.browser.day)
        )
        self.interrupted = ""
        self.choosing = False
        self.load_description()
        self.read_totals()
        self.timer.start()

    def reload(self):
        b = self.browser
        previous = b.current
        with database.read(self.db):
            self.version = self.data_version()
            b.reload(self.query.text)
            if self.task:
                task = b.all.get(self.task.uuid)
                if task:
                    self.task = task
                self.read_totals()
        if (
            self.choosing
            and previous
            and (not b.current or previous.uuid != b.current.uuid)
        ):
            self.review = True
        if not self.task:
            return
        if self.timer.day != b.day:
            self.interrupted = "New day. Choose from today's plan."
        elif not task:
            self.interrupted = "Task deleted. Timer stopped."
        elif task.status == Status.DONE:
            self.interrupted = "Task completed elsewhere."
        elif not task.selected:
            self.interrupted = "Removed from today's plan."
        if self.interrupted:
            self.timer.sample(pause=True)
        if not self.editing:
            self.load_description()

    def flush(self, *, pause=False, description=None, complete=False):
        timer = self.timer
        if timer is None:
            return True
        timer.sample(pause=pause)
        if self.task.uuid not in self.browser.all:
            # A deleted task cannot receive further adjustments.
            return description is None and not complete
        if not timer.pending and description is None and not complete:
            return True
        try:
            save_work(
                self.db,
                self.task.uuid,
                timer,
                description=description,
                original=self.original,
                complete=complete,
            )
        except (sqlite3.Error, ValueError, OverflowError) as exc:
            timer.sample(pause=True)
            self.error = f"Save failed · {exc}"
            return False
        if not complete:
            self.reload()
        return True

    def check_sync(self):
        # Observe both incoming operations and local CLI changes without polling Gmail.
        if self.version != self.data_version() or self.browser.day != date.today():
            self.reload()
            self.app.invalidate()
        if self.timer and self.timer.running:
            self.timer.sample()
            self.app.invalidate()
        if self.timer and self.timer.pending and (self.timer.running or not self.error):
            self.flush()
        return False

    def on_interrupt(self):
        if not self.flush(pause=True):
            raise ValueError(self.error)

    def finish(self):
        if self.host:
            self.host.return_from_focus(self.task.uuid)
        else:
            self.app.exit()

    def bindings(self):
        kb = KeyBindings()
        browsing = Condition(lambda: not self.choosing and not self.editing)
        choosing = Condition(lambda: self.choosing)
        for key in ("up", "down", "enter"):
            kb.add(key, filter=choosing)(self.handle)
        for key in (" ", "s", "c", "q"):
            kb.add(key, filter=browsing)(self.handle)
        for key in ("tab", "c-s"):
            kb.add(key, filter=~choosing)(self.handle)
        kb.add("escape", eager=True)(self.handle)
        kb.add("c-c")(self.handle)
        return kb

    def press(self, key):
        cancel = key in (Keys.Escape, Keys.ControlC)
        if self.choosing:
            if cancel:
                if not self.task:
                    return self.finish()
                self.choosing = False
                self.app.layout.update_parents_relations()
                self.app.layout.focus(self.summary)
            elif key in ("up", "down"):
                self.browser.move(1 if key == "down" else -1)
                self.review = False
            elif key == Keys.Enter and self.browser.current:
                if self.review:
                    self.review = False
                    self.notice = "Selection changed. Enter to confirm."
                    return
                self.select(self.browser.current)
                self.app.layout.update_parents_relations()
                self.app.layout.focus(self.summary)
            return
        if self.editing:
            if not cancel and self.interrupted:
                return
            if not cancel and self.editor.text != self.original:
                if not self.flush(description=self.editor.text):
                    return
                self.notice = "Description saved"
            self.load_description()
            self.editing = False
            self.app.layout.focus(self.summary)
            return
        if cancel or key == "q":
            if self.flush(pause=True):
                self.finish()
        elif key == "s":
            if self.flush(pause=True):
                self.query.buffer.reset()
                self.browser.search("")
                self.choosing = True
                self.review = False
                self.app.layout.update_parents_relations()
                self.app.layout.focus(self.query)
        elif key == Keys.ControlS:
            if self.flush():
                self.notice = "Time saved"
        elif not self.interrupted:
            if key == Keys.Tab:
                self.editing = True
                self.app.layout.focus(self.editor)
            elif key == " ":
                if self.timer.running:
                    self.flush(pause=True)
                elif self.flush():
                    self.timer.start()
            elif key == "c" and self.flush(pause=True, complete=True):
                self.finish()

    def header(self):
        if self.choosing:
            return " Focus  ·  Today's plan"
        return fit(" Focus  ·  " + self.browser.path(self.task), self.width)

    def rows(self):
        if not self.browser.rows:
            return (
                " No matches" if self.query.text else " Empty · Add with devcord plan"
            )
        return picker_rows(self.browser, self.width, max(1, self.height - 4))

    @property
    def short(self):
        return self.width < 72 and self.height < 14

    def info(self):
        t = self.task
        done, count = self.browser.progress.get(t.uuid, (0, 0))
        width = self.width if self.width < 72 else self.width // 2 - 1
        progress = f"   ·   {done}/{count} subtasks" if count else ""
        state = "Running" if self.timer.running else "Paused"
        seconds = self.timer.elapsed // SECOND
        clock = f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
        if self.short:
            return [
                ("bold", fit(" " + t.title, width) + "\n"),
                (ACCENT[t.status], f" {SYMBOL[t.status]} {t.status.value}{progress}\n"),
                ("class:accent bold", f" {clock}   {state}\n"),
                (
                    "",
                    f" Today {duration(self.today_minutes)}  Lifetime {duration(t.time_spent)}",
                ),
            ]
        return [
            ("bold", fit(" " + t.title, width) + "\n"),
            (
                ACCENT[t.status],
                f" {SYMBOL[t.status]} {t.status.value}{progress}\n\n",
            ),
            ("class:accent bold", f" {clock}   {state}\n\n"),
            ("", f" Today      {duration(self.today_minutes)}\n"),
            ("", f" Lifetime   {duration(t.time_spent)}"),
        ]

    def message(self):
        conflict = self.editing and (self.task.description or "") != self.original
        text = (
            self.error
            or self.interrupted
            or ("Description changed. Esc to reload." if conflict else self.notice)
        )
        if not text and not self.choosing and self.width < 64:
            if self.editing:
                text = "Enter for a new line"
            else:
                text = "Space Pause" if self.timer.running else "Space Resume"
                text += "   Tab Edit description"
        return [
            (
                "class:error" if self.error or conflict else "class:accent",
                fit(" " + text, self.width),
            )
        ]

    def footer(self):
        if self.choosing:
            return " ↑↓ Move   Enter Focus   Esc Back"
        if self.editing:
            if self.interrupted or (self.task.description or "") != self.original:
                return " Esc Discard draft"
            if self.width < 64:
                return " Tab / Ctrl+S Save   Esc Cancel"
            return " Tab / Ctrl+S Save   Esc Cancel   Enter New line"
        if self.interrupted:
            return " s Switch   q Exit"
        if self.width < 64:
            return " s Switch   c Complete   q Exit"
        return " Space Pause/resume   Tab Edit   s Switch   c Complete   q Exit"
