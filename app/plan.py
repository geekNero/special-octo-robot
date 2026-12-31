"""Today's cross-list task picker and editor."""

from datetime import date

from prompt_toolkit.keys import Keys
from rich.cells import cell_len

from . import database, journal
from .console_helper import get_priority_color
from .models import Status
from .picker import Browser, load_tasks
from .terminal import EDIT_KEYS, Picker, fit
from .views import ACCENT, SYMBOL, due, duration

TODAY = "Today"
DUE = "Due today"
DONE = "Completed today"

HELP = f"""↑ ↓  or  k j    Move between tasks
a    Find an open task in any list, then Enter to add
/    Search this view by task, list or parent
F    Save and focus on a selected open task
Space    View task details
Enter    Start → complete → reopen

{EDIT_KEYS}

u Undo     Ctrl+R Redo     Ctrl+S Save
Save after 15s idle, 5 minutes of edits or on exit.
Incoming sync discards unsaved changes.
q or Esc    Close the plan"""


class PlanBrowser(Browser):
    """Keep the full hierarchy for editing, and flatten only the visible rows."""

    def __init__(self, db):
        self.adding = False
        super().__init__(load_tasks(db, None), None, db=db)

    def _filter(self, tasks):
        groups = {TODAY: [], DUE: [], DONE: []}
        for task in tasks:
            if task.status == Status.DONE:
                if (
                    task.completed_at is not None
                    and date.fromtimestamp(task.completed_at) == self.day
                ):
                    groups[DONE].append(task)
            elif task.selected:
                groups[TODAY].append(task)
            elif task.deadline == self.day:
                groups[DUE].append(task)
        self.groups = groups
        self.tasks = {t.id: t for group in groups.values() for t in group}
        self.children = {None: list(self.tasks.values())}

    def level(self, task):
        return None

    def path(self, task):
        parent = super().path(task)
        return task.table_name + (" › " + parent if parent else "")

    def searchable(self):
        if self.adding:
            return (
                t
                for t in self.ordered_tasks()
                if t.status != Status.DONE and not t.selected
            )
        return self.tasks.values()

    def search_text(self, task):
        return f"{task.title}  {self.path(task)}"


def highlighted(value, width, style, hits, offset=0):
    """Match positions refer to the title and path joined by two spaces."""
    text = fit(value, width)
    # A path match must never underline the title's padding or ellipsis.
    visible = min(len(value), len(text) - int(text.endswith("…")))
    last = 0
    for hit in hits:
        i = hit - offset
        if 0 <= i < visible:
            yield style, text[last:i]
            yield style + " class:match", text[i]
            last = i + 1
    yield style, text[last:]


def plan_row(b, task, width, *, expanded=False):
    active = task == b.current
    base = "class:selected " if active else ""
    prefix = (" › " if active else "   ") + SYMBOL[task.status] + " "
    if width < 16:
        return [(base, fit(prefix + task.title, width))]
    result = [(base + ACCENT[task.status], prefix)]
    hits = b.matches[task.id] if b.matches is not None else ()
    path = b.path(task)
    offset = len(task.title) + 2
    priority = f"P{task.priority}" if task.priority else ""
    color = get_priority_color(task.priority)
    deadline = due(task, b.day, short=True).plain
    spent = duration(task.time_spent) if task.time_spent else ""

    if expanded:
        room = width - cell_len(prefix) - 1
        badge = "  " + priority if priority and width >= 24 else ""
        result.extend(highlighted(task.title, room - len(badge), base + "bold", hits))
        result.append((base + color, badge + " "))
        result.append(("", "\n"))
        result.append((base, " " * cell_len(prefix)))
        # Keep at least half the line for the list and parent path.
        timing = "  ·  ".join(filter(None, (deadline, spent)))
        budget = room // 2 - 2
        if cell_len(timing) > budget:
            timing = deadline or spent
        suffix = "  " + timing if timing and cell_len(timing) <= budget else ""
        result.extend(
            highlighted(path, room - cell_len(suffix), base + "#a7bdcc", hits, offset)
        )
        result.append((base + "class:muted", suffix + " "))
        return result

    right = ""
    if width >= 58:
        right += fit(deadline.rjust(10), 10)
    if width >= 72:
        right += fit(spent.rjust(9), 9)
    room = width - cell_len(prefix + right) - 1
    if width >= 42:
        result.append((base + color, priority.ljust(3)))
        room -= 3
    path_width = max(4, room * 2 // 5)
    result.extend(highlighted(task.title, room - path_width - 2, base, hits))
    result.append((base, "  "))
    result.extend(highlighted(path, path_width, base + "class:muted", hits, offset))
    result.append((base, right + " "))
    return result


def picker_rows(b, width, height):
    """Fit as many search results as possible, including their dividers."""
    expanded = height >= 6 and width >= 16
    capacity = (height + 1) // (3 if expanded else 2)
    first = max(0, min(b.index - capacity // 2, len(b.rows) - capacity))
    rule = ("─" * max(1, width - 2)).center(width)
    result = []
    for task in b.rows[first : first + capacity]:
        if result:
            result.append(("#526c7c", f"\n{rule}\n"))
        result.extend(plan_row(b, task, width, expanded=expanded))
    return result


class Plan(Picker):
    help_text = HELP

    def header(self):
        b = self.browser
        if b.adding:
            title = "Add to today  /  All lists"
        elif self.searching:
            title = "Search today"
        else:
            title = f"Daily plan  ·  {b.day:%a, %d %b}"
        count = f"  {b.index + 1 if b.rows else 0}/{len(b.rows)} "
        return fit(" " + title, self.width - len(count)) + count

    def rows(self):
        b = self.browser
        size = self.app.output.get_size()
        height = max(1, size.rows - 3 - int(self.searching))
        if self.searching:
            if not b.rows:
                return "  No matches" if self.search.text else "  No more open tasks"
            return picker_rows(b, size.columns, height)
        lines = []
        cursor = 0
        for label, group in b.groups.items():
            if not group and label != TODAY:
                continue
            lines.append(f" {label}  ·  {len(group)}")
            if not group:
                lines.append("   Press a to choose tasks from any list.")
            if b.current in group:
                cursor = len(lines) + group.index(b.current)
            lines.extend(group)
        first = max(0, min(cursor - height // 2, len(lines) - height))
        lines = lines[first : first + height]
        result = []
        for item in lines:
            if result:
                result.append(("", "\n"))
            if isinstance(item, str):
                result.append(
                    (
                        "class:muted"
                        if item.startswith("   ")
                        else "class:accent bold",
                        fit(item, size.columns),
                    )
                )
            else:
                result.extend(plan_row(b, item, size.columns))
        return result

    def footer(self):
        if self.browser.adding:
            return " Enter Add  ↑↓ Move  Esc Cancel"
        if self.searching:
            return " Enter Select  ↑↓ Move  Esc Cancel"
        task = self.browser.current
        hints = ["a Add"]
        room = self.width
        if task:
            if task.selected:
                hints.append("T Remove")
                if task.status != Status.DONE:
                    hints.append("F Focus")
                    room -= 9
            elif task.status != Status.DONE:
                hints.append("T Plan")
            hints.append("/ Find")
            if room >= 56:
                hints.append("Space Details")
        hints.append("? Keys  q Quit" if room >= 40 else "?  q")
        return " " + "  ".join(hints)

    def cancel(self):
        super().cancel()
        self.browser.adding = False

    def press(self, key):
        b = self.browser
        if not self.popup and not self.searching and key == "F":
            from .focus import Focus, FocusBrowser

            task = b.current
            if not task or not task.selected or task.status == Status.DONE:
                self.notice = "Select an unfinished task in today's plan first."
            elif self.flush():
                with database.read(self.db):
                    self.focus_screen = Focus(
                        FocusBrowser(self.db), entity=task.uuid, host=self
                    )
                    self.popup = "focus"
            return
        if not self.popup and not self.searching and key == "a":
            b.adding = True
            return self.begin_search()
        if not self.popup and b.adding and key == Keys.Enter:
            task = b.current
            if task:
                self.cancel()
                self.toggle_plan(task)
            return
        super().press(key)

    def reload(self):
        b = self.browser
        previous = b.current
        super().reload()
        if b.adding and previous and b.current != previous:
            self.synced_notice(
                "The search result changed. Review the task before adding it."
            )

    def return_from_focus(self, entity):
        with database.read(self.db):
            self.browser.reload("")
            self.remote = journal.remote_checkpoint(self.db)
        if entity in self.browser.tasks:
            self.browser.focus(self.browser.tasks[entity])
        self.close_popup()
        self.app.layout.focus(self.listing)
        self.focus_screen = None
        self.notice = "Returned from Focus"

    def on_interrupt(self):
        if self.popup == "focus":
            self.focus_screen.on_interrupt()

    def check_sync(self):
        if self.popup == "focus":
            return self.focus_screen.check_sync()
        if super().check_sync():
            return True
        b = self.browser
        if b.day == date.today():
            return False
        if not self.refresh_day():
            return False
        if self.popup:
            self.synced_notice("A new day has started. Review today's tasks.")
        self.notice = "New day · Today's plan refreshed"
        self.app.invalidate()
        return True
