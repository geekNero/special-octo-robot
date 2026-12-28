"""Human-readable task views. The CLI serializes JSON separately."""

from collections import Counter, defaultdict
from datetime import date

from rich.console import Console
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from .console_helper import get_priority_color
from .dates import week_bounds
from .models import Status, Task

SYMBOL = {Status.ACTIVE: "▶", Status.PENDING: "○", Status.DONE: "✓"}
ACCENT = {
    Status.PENDING: "#d7afff",
    Status.ACTIVE: "#87d7ff",
    Status.DONE: "#80e3ac",
}


def duration(minutes: int) -> str:
    hours, rest = divmod(abs(minutes), 60)
    parts = [f"{hours}h"] if hours else []
    if rest or not hours:
        parts.append(f"{rest}m")
    return ("-" if minutes < 0 else "") + " ".join(parts)


def due(task: Task, today: date, short=False) -> Text:
    if not task.deadline:
        return Text()
    days = (task.deadline - today).days
    if days == 0:
        return Text("Today", "bold")
    if days == 1:
        return Text("+1d" if short else "Tomorrow")
    if days < 0 and task.status != Status.DONE:
        if short or days < -999:
            return Text(f"{-days}d ago", "bold red")
        return Text("Yesterday" if days == -1 else f"{-days} days ago", "bold red")
    if short and task.deadline.year != today.year:
        return Text(task.deadline.strftime("%d/%m/%y"))
    fmt = "%b" if task.deadline.year == today.year else "%b %Y"
    return Text(f"{task.deadline.day} {task.deadline.strftime(fmt)}")


def properties(task, progress):
    parts = []
    if task.description:
        parts.append("►")
    if task.id in progress:
        done, total = progress[task.id]
        parts.append(f"{done}/{total}")
    return " ".join(parts)


def agenda_section(task: Task, today: date) -> str:
    if task.status == Status.DONE:
        return "Completed"
    if not task.deadline:
        return "Unscheduled"
    days = (task.deadline - today).days
    if days < 0:
        return "Overdue"
    if days == 0:
        return "Today"
    if days == 1:
        return "Tomorrow"
    if task.deadline <= week_bounds(today)[1]:
        return "This week"
    return "Later"


def sections(tasks, view, today):
    if view == "compact":
        yield None, tasks
    elif view == "agenda":
        groups = {
            name: []
            for name in (
                "Overdue",
                "Today",
                "Tomorrow",
                "This week",
                "Later",
                "Unscheduled",
                "Completed",
            )
        }
        for task in sorted(tasks, key=lambda t: (t.deadline or date.max, -t.priority)):
            groups[agenda_section(task, today)].append(task)
        for name, items in groups.items():
            if items:
                yield (
                    Text(name.upper(), "bold red" if name == "Overdue" else "bold"),
                    items,
                )
    else:
        for status in (Status.ACTIVE, Status.PENDING, Status.DONE):
            items = [t for t in tasks if t.status == status]
            if items:
                yield (
                    Text(
                        f"{SYMBOL[status]} {status.value.upper()}",
                        f"bold {ACCENT[status]}",
                    ),
                    items,
                )


def print_header(console, tasks, name, view):
    header = Table.grid(expand=True, padding=(0, 1))
    header.add_column(ratio=1, overflow="ellipsis", no_wrap=True)
    header.add_column(justify="right")
    count = len(tasks)
    total = sum(t.time_spent for t in tasks)
    summary = f"{count} task{'s' if count != 1 else ''}"
    if view == "compact" and console.width >= 64:
        counts = Counter(task.status for task in tasks)
        summary = " · ".join(
            f"{counts[status]} {status.value.lower()}"
            for status in (Status.ACTIVE, Status.PENDING, Status.DONE)
            if counts[status]
        )
    if total and console.width >= 32:
        summary += f" · {duration(total)}"
    if len(summary) > console.width - 12:
        summary = f"{count} task{'s' if count != 1 else ''}"
    header.add_row(Text(name, "bold cyan"), Text(summary, "dim"))
    console.print(header)


def print_list(console, tasks, name, view, progress, today):
    print_header(console, tasks, name, view)
    # Reserve identical column widths across groups. Keep the title readable
    # when the terminal shares the screen with another i3 pane.
    short = console.width < 60
    show_labels = console.width >= 64 and any(t.label for t in tasks)
    show_dates = console.width >= 40 and any(t.deadline for t in tasks)
    show_times = console.width >= 30 and any(t.time_spent for t in tasks)
    for heading, items in sections(tasks, view, today):
        if heading:
            console.print()
            console.print(Rule(heading, align="left", style="dim"))
        grid = Table.grid(expand=True, padding=(0, 1))
        grid.add_column(width=1)
        grid.add_column(
            ratio=1,
            no_wrap=view == "compact",
            overflow="ellipsis" if view == "compact" else "fold",
        )
        if show_labels:
            grid.add_column(
                width=min(18, console.width // 5), no_wrap=True, style="dim cyan"
            )
        if show_dates:
            grid.add_column(width=8 if short else 12, no_wrap=True)
        if show_times:
            grid.add_column(width=7 if short else 8, justify="right", no_wrap=True)
        for task in items:
            icon = "●" if view == "grouped" else SYMBOL[task.status]
            title = Text(task.title)
            details = properties(task, progress)
            if details:
                title.append(f"  {details}", style="dim")
            row = [Text(icon, get_priority_color(task.priority)), title]
            if show_labels:
                row.append(Text(f"#{task.label}" if task.label else ""))
            if show_dates:
                row.append(due(task, today, short))
            if show_times:
                row.append(
                    Text(
                        duration(task.time_spent) if task.time_spent else "",
                        style="dim",
                    )
                )
            grid.add_row(*row)
        console.print(grid)


def traditional_table(tasks, name, progress, today, width):
    table = Table(
        title=Text(name, "bold"), leading=True, padding=(0, 0 if width < 88 else 1)
    )
    detailed = width >= 76
    table.add_column("Priority" if detailed else "P", justify="center")
    table.add_column("Task", overflow="fold")
    if detailed:
        table.add_column("Status", justify="center")
    if width >= 40:
        table.add_column("Deadline" if detailed else "Due", justify="center")
    if width >= 60:
        table.add_column("Label", justify="center")
    if width >= 30:
        table.add_column("Time Spent" if detailed else "Time", justify="center")
    if detailed:
        table.add_column("Properties", justify="center")
    dash = Text("—", "dim")
    for task in tasks:
        title = Text()
        if not detailed:
            title.append(SYMBOL[task.status] + " ", ACCENT[task.status])
        title.append(task.title)
        row = [Text(str(task.priority), get_priority_color(task.priority)), title]
        if detailed:
            row.append(Text(task.status.value, ACCENT[task.status]))
        if width >= 40:
            row.append(due(task, today, not detailed) or dash)
        if width >= 60:
            row.append(Text(task.label) if task.label else dash)
        if width >= 30:
            row.append(duration(task.time_spent) if task.time_spent else dash)
        details = properties(task, progress)
        if detailed:
            row.append(details or dash)
        elif details:
            title.append("  " + details, "dim")
        table.add_row(*row)
    return table


def tree_deadline(task, today):
    days = (task.deadline - today).days
    if days < 0 and task.status != Status.DONE:
        return Text(f"{-days} day{'s' if days != -1 else ''} overdue", "bold red")
    if days in (0, 1):
        return Text("Today" if days == 0 else "Tomorrow")
    if 1 < days <= 7:
        return Text(task.deadline.strftime("%A"))
    fmt = "%d %b" if task.deadline.year == today.year else "%d %b %Y"
    return Text(task.deadline.strftime(fmt).lstrip("0"))


def tree_details(task, today, total):
    parts = []
    if task.deadline:
        parts.append(tree_deadline(task, today))
    if task.label:
        parts.append(Text(f"#{task.label}"))
    if task.time_spent:
        parts.append(Text(duration(task.time_spent)))
    if total != task.time_spent:
        parts.append(Text(f"Σ {duration(total)}"))
    return parts


def tree_badge(progress, width):
    if not progress:
        return Text()
    done, count = progress
    badge = Text(f"{done}/{count}", "dim")
    if width >= 30:
        filled = round(5 * done / count)
        # Reserve empty and full bars for untouched and finished projects.
        if 0 < done < count:
            filled = min(4, max(1, filled))
        badge.append("  ")
        badge.append("▰" * filled, ACCENT[Status.DONE])
        badge.append("▱" * (5 - filled))
    return badge


def tree_rows(tasks, width):
    """Yield visible tasks in tree order without recursion or unbounded indentation."""
    # A parent may follow its children in date order or be hidden by a filter.
    ids = {t.id for t in tasks}
    children = defaultdict(list)
    for t in tasks:
        children[t.parent_id if t.parent_id in ids else None].append(t)

    stack = [(t, "", "", "") for t in reversed(children[None])]
    # Leave room for titles in a narrow pane. Keep the nearest branch guides.
    max_indent = max(0, (width - 18) // 4) * 4
    while stack:
        task, indent, branch, guide = stack.pop()
        prefix = indent + guide
        subs = children.get(task.id, [])
        yield task, indent, branch, prefix, bool(subs)
        if len(prefix) > max_indent:
            prefix = prefix[-max_indent:] if max_indent else ""
        for i in range(len(subs) - 1, -1, -1):
            last = i == len(subs) - 1
            stack.append(
                (
                    subs[i],
                    prefix,
                    "└── " if last else "├── ",
                    "    " if last else "│   ",
                )
            )


def detail_lines(console, parts, width):
    # Break between fields before splitting a date or a duration across lines.
    line = Text()
    for part in parts:
        if line and line.cell_len + 3 + part.cell_len > width:
            yield from line.wrap(console, width)
            line = Text()
        if line:
            line.append(" · ")
        line.append(part)
    if line:
        yield from line.wrap(console, width)


def print_tree(console, tasks, today, progress, totals):
    rows = tree_rows(tasks, console.width)
    for index, (task, indent, branch, prefix, has_children) in enumerate(rows):
        if index:
            console.print(Text(indent + ("│" if branch else ""), "dim"))
        width = max(1, console.width - len(prefix) - 2)
        badge = tree_badge(progress.get(task.id), width)
        inline = bool(badge) and width >= badge.cell_len + 10
        title_width = width - badge.cell_len - 2 if inline else width
        finished = task.status == Status.DONE
        color = get_priority_color(task.priority) if task.priority else "default"
        icon = Text(
            SYMBOL[task.status] + " ", ACCENT[Status.DONE] if finished else color
        )
        title = Text(task.title, "dim" if finished else "bold")
        for i, part in enumerate(title.wrap(console, title_width)):
            part.rstrip()
            if i == 0:
                line = Text.assemble((indent + branch, "dim"), icon, part)
                if inline:
                    line.append(" " * (width - part.cell_len - badge.cell_len)).append(
                        badge
                    )
            else:
                line = Text.assemble((prefix + "  ", "dim"), part)
            console.print(line)

        parts = tree_details(task, today, totals.get(task.id, task.time_spent))
        if badge and not inline:
            parts.append(badge)
        lead = prefix + ("│ " if has_children else "  ")
        for part in detail_lines(console, parts, width):
            console.print(Text(lead, "dim").append(part))


def print_tasks(
    tasks: list[Task], file, name: str, view: str, progress, root_id=None, totals=None
):
    console = Console(file=file)
    today = date.today()
    if view == "tree":
        if root_id is None:
            print_header(console, tasks, name, view)
            console.print(Rule(style="dim"))
            console.print()
        print_tree(console, tasks, today, progress, totals or {})
    elif view == "table":
        console.print(traditional_table(tasks, name, progress, today, console.width))
    else:
        print_list(console, tasks, name, view, progress, today)
