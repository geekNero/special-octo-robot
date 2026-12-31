"""Today's cross-list task picker and editor."""

from datetime import date

from prompt_toolkit.keys import Keys
from rich.cells import cell_len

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


def plan_row(b, task, width):
    active = task == b.current
    base = "class:selected " if active else ""
    prefix = (" › " if active else "   ") + SYMBOL[task.status] + " "
    if width < 16:
        return [(base, fit(prefix + task.title, width))]
    result = [(base + ACCENT[task.status], prefix)]
    right = ""
    if width >= 58:
        right += fit(due(task, b.day, short=True).plain.rjust(10), 10)
    if width >= 72:
        right += fit((duration(task.time_spent) if task.time_spent else "").rjust(9), 9)
    room = width - cell_len(prefix + right) - 1
    if width >= 42:
        result.append(
            (
                base + get_priority_color(task.priority),
                f"P{task.priority} " if task.priority else "   ",
            )
        )
        room -= 3
    path_width = max(4, room * 2 // 5)
    title = fit(task.title, room - path_width - 2)
    path = fit(b.path(task), path_width)
    hits = b.matches[task.id] if b.matches is not None else ()
    for text, style, offset in (
        (title, base, 0),
        (path, base + "class:muted", len(task.title) + 2),
    ):
        if offset:
            result.append((base, "  "))
        last = 0
        for hit in hits:
            i = hit - offset
            if 0 <= i < len(text):
                result.extend([(style, text[last:i]), (base + "class:match", text[i])])
                last = i + 1
        result.append((style, text[last:]))
    result.append((base, right + " "))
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
        height = max(1, self.app.output.get_size().rows - 3 - int(self.searching))
        if self.searching:
            if not b.rows:
                return "  No matches" if self.search.text else "  No more open tasks"
            first = b.index // height * height
            lines = b.rows[first : first + height]
        else:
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
                        fit(item, self.width),
                    )
                )
            else:
                result.extend(plan_row(b, item, self.width))
        return result

    def footer(self):
        if self.browser.adding:
            return " Enter Add  ↑↓ Move  Esc Cancel"
        if self.searching:
            return " Enter Select  ↑↓ Move  Esc Cancel"
        task = self.browser.current
        hints = ["a Add"]
        if task:
            if task.selected:
                hints.append("T Remove")
            elif task.status != Status.DONE:
                hints.append("T Plan")
            hints.append("/ Find")
            if self.width >= 56:
                hints.append("Space Details")
        hints.append("? Keys  q Quit" if self.width >= 40 else "?  q")
        return " " + "  ".join(hints)

    def cancel(self):
        super().cancel()
        self.browser.adding = False

    def press(self, key):
        b = self.browser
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

    def check_sync(self):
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
