"""Interactive task selection, loaded only for commands without an explicit ID."""

import os
import sys
from collections import defaultdict

import click

from .models import Task


def choose(tasks: list[Task], table: str) -> int:
    if not tasks:
        raise click.ClickException("Task does not exist.")
    if not sys.stdin.isatty():
        raise click.ClickException(
            "Specify --task-id or --parent-id outside a terminal."
        )
    try:
        import curses
    except ImportError:
        for task in tasks:
            click.echo(f"{task.id}: {task.title}")
        return int(
            click.prompt("Task ID", type=click.Choice([str(t.id) for t in tasks]))
        )

    os.environ.setdefault("ESCDELAY", "25")
    try:
        selected = curses.wrapper(menu, tasks, table)
    except curses.error as exc:
        raise click.ClickException(
            "Cannot open the task picker. Use --task-id or --parent-id."
        ) from exc
    if selected is None:
        raise click.exceptions.Exit()
    return selected


def menu(screen, tasks: list[Task], table: str) -> int | None:
    import curses

    curses.curs_set(0)
    screen.keypad(True)
    ids = {t.id for t in tasks}
    children = defaultdict(list)
    for task in tasks:
        # A status filter can exclude the parent of a visible task.
        children[task.parent_id if task.parent_id in ids else None].append(task)

    stack = []
    parent, selected, search = None, 0, ""
    while True:
        screen.clear()
        height, width = screen.getmaxyx()
        if height < 6 or width < 12:
            raise click.ClickException("Enlarge the terminal or use --task-id.")
        options = children[parent.id if parent else None]
        item = options[selected]
        screen.addnstr(0, 0, parent.title if parent else table, width - 1)
        screen.addnstr(1, 0, "Arrows: navigate  Enter: choose  Esc: cancel", width - 1)
        screen.addnstr(2, 0, f"Search: {search}", width - 1)
        page = height - 4
        first = selected // page * page
        for index in range(first, min(len(options), first + page)):
            task = options[index]
            marker = "> " if task.id in children else "  "
            screen.addnstr(
                3 + index - first,
                0,
                f"{marker}{task.id}  {task.title}",
                width - 1,
                curses.A_REVERSE if index == selected else 0,
            )
        key = screen.getch()
        if key == curses.KEY_UP:
            selected = (selected - 1) % len(options)
        elif key == curses.KEY_DOWN:
            selected = (selected + 1) % len(options)
        elif key == curses.KEY_RIGHT and item.id in children:
            stack.append((parent, selected, search))
            parent, selected, search = item, 0, ""
        elif key == curses.KEY_LEFT and stack:
            parent, selected, search = stack.pop()
        elif key in (curses.KEY_ENTER, 10, 13):
            return item.id
        elif key == 27:
            return None
        elif key in (curses.KEY_BACKSPACE, 127, 8) or 32 <= key <= 126:
            search = search + chr(key) if 32 <= key <= 126 else search[:-1]
            if search:
                selected = next(
                    (
                        i
                        for i, t in enumerate(options)
                        if search.casefold() in t.title.casefold()
                    ),
                    selected,
                )
