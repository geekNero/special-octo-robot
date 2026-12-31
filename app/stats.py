"""Read-only seven-day activity and per-day task details."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import zip_longest

from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import HSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl

from . import activity, database
from .models import Status
from .terminal import TaskScreen, fit, line
from .views import ACCENT, duration


@dataclass(frozen=True)
class Entry:
    uuid: str
    title: str | None
    list_name: str | None
    parent: str | None
    minutes: int
    completed: bool


@dataclass
class Day:
    date: date
    entries: list[Entry] = field(default_factory=list)
    minutes: int = 0
    completed: int = 0


@dataclass
class Week:
    days: list[Day]
    by_list: list[tuple[str | None, int]]

    @property
    def minutes(self):
        return sum(day.minutes for day in self.days)

    @property
    def completed(self):
        return sum(day.completed for day in self.days)


def read_week(db, today):
    """One consistent query, using daily values even if the task is gone."""
    first = activity.first_day(today)
    days = {}
    for offset in range((today - first).days + 1):
        day = today - timedelta(days=offset)
        days[day.isoformat()] = Day(day)
    totals = Counter()
    rows = db.execute(
        """SELECT a.date, a.task_uuid, t.title, l.name, p.title AS parent,
                  a.time_spent, a.completed
           FROM daily_activity a
           LEFT JOIN tasks t ON t.uuid=a.task_uuid
           LEFT JOIN task_lists l ON l.id=t.list_id
           LEFT JOIN tasks p ON p.list_id=t.list_id AND p.id=t.parent_id
           WHERE a.date BETWEEN ? AND ? AND (a.time_spent != 0 OR a.completed=1)
           ORDER BY a.time_spent DESC, a.completed DESC, l.name, t.title, a.task_uuid""",
        (first.isoformat(), today.isoformat()),
    )
    for stamp, entity, title, name, parent, minutes, completed in rows:
        day = days[stamp]
        day.entries.append(Entry(entity, title, name, parent, minutes, bool(completed)))
        day.minutes += minutes
        day.completed += completed
        totals[name] += minutes
    return Week(list(days.values()), totals.most_common())


def bar(minutes, peak, width):
    """Keep a positive minute visible and an empty or negative day unfilled."""
    filled = max(1, round(width * minutes / peak)) if width and minutes > 0 else 0
    return "━" * filled, "─" * (width - filled)


class Stats(TaskScreen):
    def __init__(self, db):
        self.db = db
        self.index = self.task_index = self.list_start = 0
        self.details = False
        self.load()
        listing = Window(
            FormattedTextControl(self.rows, focusable=True), always_hide_cursor=True
        )
        body = HSplit(
            [
                line(self.header, "class:heading"),
                line(self.summary),
                listing,
                line(self.footer, "class:keys"),
            ]
        )
        super().__init__(body, listing)

    def load(self):
        with database.read(self.db):
            version = self.db.execute("PRAGMA data_version").fetchone()[0]
            self.week = read_week(self.db, date.today())
            self.version = version

    @property
    def day(self):
        return self.week.days[self.index]

    def check_sync(self):
        # Also pick up saved Focus minutes and local edits from another terminal.
        version = self.db.execute("PRAGMA data_version").fetchone()[0]
        if self.week.days[0].date == date.today() and self.version == version:
            return False
        selected = self.day.date
        entries = self.day.entries
        entity = entries[self.task_index].uuid if self.details and entries else None
        self.load()
        dates = [d.date for d in self.week.days]
        if selected not in dates:
            self.index = 0
            self.details = False
        elif self.details or self.index:
            self.index = dates.index(selected)
        self.task_index = next(
            (i for i, item in enumerate(self.day.entries) if item.uuid == entity), 0
        )
        self.error = ""
        self.app.invalidate()
        return False

    def bindings(self):
        kb = KeyBindings()
        for key in ("up", "down", "pageup", "pagedown", "enter", "q", "c-c"):
            kb.add(key)(self.handle)
        kb.add("escape", eager=True)(self.handle)
        return kb

    def press(self, key):
        if key == Keys.Escape and self.details:
            self.details = False
        elif key in (Keys.Escape, Keys.ControlC, "q"):
            self.app.exit()
        elif key == Keys.Enter and not self.details:
            self.details = True
            self.task_index = 0
        elif key in (Keys.Up, Keys.Down, Keys.PageUp, Keys.PageDown):
            delta = 1 if key in (Keys.Down, Keys.PageDown) else -1
            page = key in (Keys.PageUp, Keys.PageDown)
            if self.details:
                step = self.capacity if page else 1
                self.task_index = max(
                    0, min(len(self.day.entries) - 1, self.task_index + step * delta)
                )
            elif page:
                self.list_start = max(
                    0, min(self.last_start, self.list_start + self.list_height * delta)
                )
            else:
                self.index = (self.index + delta) % len(self.week.days)

    @property
    def available(self):
        return max(1, self.app.output.get_size().rows - 3)

    @property
    def capacity(self):
        return max(1, (self.available + 1) // 3)

    @property
    def side_by_side(self):
        return self.width >= 84

    @property
    def list_height(self):
        reserved = 0 if self.side_by_side else len(self.week.days)
        return max(1, self.available - reserved - 1)

    @property
    def last_start(self):
        return max(0, len(self.week.by_list) - self.list_height)

    def header(self):
        if self.details:
            title = f" Activity  ·  {self.day.date:%a %d %b %Y}"
            if len(self.day.entries) > self.capacity:
                position = f"  {self.task_index + 1}/{len(self.day.entries)} "
                return fit(title, self.width - len(position)) + position
            return title
        days = self.week.days
        return f" Statistics  ·  {days[-1].date:%d %b} – {days[0].date:%d %b}"

    def summary(self):
        total = self.day if self.details else self.week
        label = "Day" if self.details else "7 days"
        return [
            ("bold", f" {label}   "),
            ("class:accent", duration(total.minutes)),
            ("class:muted", "  ·  "),
            (ACCENT[Status.DONE], f"{total.completed} completed"),
        ]

    def footer(self):
        if self.error:
            return fit(" " + self.error, self.width)
        if self.details:
            return " ↑↓ Tasks   Esc Back   q Quit"
        if self.last_start:
            return " ↑↓ Day  Enter View  PgUp/Dn Lists  q"
        return " ↑↓ Day   Enter Details   q Quit"

    def rows(self):
        lines = self.task_rows() if self.details else self.week_rows()
        result = []
        for row in lines:
            if result:
                result.append(("", "\n"))
            result.extend(row)
        return result

    def week_rows(self):
        if not self.side_by_side:
            yield from self.day_rows(self.width, max(1, self.available - 2))
            yield from self.list_rows(self.width)
            return
        right = min(self.width // 3, 42)
        left = self.width - right - 3
        for day, group in zip_longest(
            self.day_rows(left, self.available), self.list_rows(right)
        ):
            yield (day or [("", " " * left)]) + [("#526c7c", " │ ")] + (group or [])

    def day_rows(self, width, height):
        days = self.week.days
        peak = max(day.minutes for day in days)
        times = [duration(day.minutes) for day in days]
        time_width = max(5, max(map(len, times)))
        count_width = max(2, max(len(str(day.completed)) for day in days))
        room = min(len(days), height)
        first = max(0, min(self.index - room // 2, len(days) - room))
        for i in range(first, first + room):
            day = days[i]
            active = i == self.index
            base = "class:selected " if active else ""
            label = day.date.strftime("%a %d %b" if width >= 52 else "%a %d")
            prefix = (
                (" › " if active else "   ")
                + fit("Today" if i == 0 else label, 10 if width >= 52 else 6)
                + "  "
            )
            spent = f"  {times[i]:>{time_width}}"
            count = f"  ✓ {day.completed:>{count_width}} "
            filled, empty = bar(
                day.minutes, peak, max(0, width - len(prefix + spent + count))
            )
            yield [
                (base + "bold", prefix),
                (base + "class:accent", filled),
                (base + "#526c7c", empty),
                (base + ("#ffbf75" if day.minutes < 0 else ""), spent),
                (base + ACCENT[Status.DONE], count),
            ]

    def list_rows(self, width):
        if not self.week.by_list:
            yield [("class:muted", " No activity in seven days")]
            return
        start = min(self.list_start, self.last_start)
        end = min(len(self.week.by_list), start + self.list_height)
        page = (
            f"   {start + 1}–{end} of {len(self.week.by_list)}"
            if self.last_start
            else ""
        )
        yield [("class:accent", fit(" Time by list" + page, width))]
        for name, minutes in self.week.by_list[start:end]:
            spent = "  " + duration(minutes) + " "
            yield [
                (
                    "class:muted" if name is None else "",
                    fit("   " + (name or "Deleted tasks"), width - len(spent)),
                ),
                ("bold", spent),
            ]

    def task_rows(self):
        items = self.day.entries
        if not items:
            yield [("class:muted", " No activity on this day")]
            return
        start = max(
            0, min(self.task_index - self.capacity // 2, len(items) - self.capacity)
        )
        for i in range(start, min(len(items), start + self.capacity)):
            if i > start:
                yield [("#526c7c", " " + "─" * max(0, self.width - 2))]
            item = items[i]
            active = i == self.task_index
            base = "class:selected " if active else ""
            prefix = " › " if active else "   "
            spent = "  " + duration(item.minutes) + " "
            yield [
                (
                    base + "bold",
                    fit(
                        prefix + (item.title or "Deleted task"), self.width - len(spent)
                    ),
                ),
                (base + "class:accent", spent),
            ]
            path = " › ".join(filter(None, (item.list_name, item.parent)))
            state = "  ✓ Completed " if item.completed else "  — "
            yield [
                (base + "class:muted", fit("   " + path, self.width - len(state))),
                (
                    base + ACCENT[Status.DONE]
                    if item.completed
                    else base + "class:muted",
                    state,
                ),
            ]
