"""Searchable terminal menus for tasks and edit actions."""

import os
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

import click

from .models import Task


@dataclass(frozen=True)
class MenuItem:
    id: int
    title: str
    parent_id: int | None = None


def choose_action(actions: dict[str, str]) -> str:
    items = [MenuItem(i, title) for i, title in enumerate(actions.values())]
    index = choose(items, "Edit action")
    return list(actions)[index]


def choose(tasks: Sequence[Task | MenuItem], table: str) -> int:
    if not tasks:
        raise click.ClickException("Task does not exist.")
    if not sys.stdin.isatty():
        raise click.ClickException(
            "Interactive selection requires a terminal. In scripts, supply the action and task ID."
        )
    os.environ.setdefault("ESCDELAY", "25")
    try:
        import curses
    except ImportError as exc:
        raise click.ClickException(
            "The interactive picker requires Python curses support."
        ) from exc

    try:
        selected = curses.wrapper(menu, tasks, table)
    except curses.error as exc:
        raise click.ClickException(
            "Cannot open the interactive picker in this terminal."
        ) from exc
    if selected is None:
        raise click.exceptions.Exit()
    return selected


def menu(screen, tasks: Sequence[Task | MenuItem], table: str) -> int | None:
    import curses

    try:
        curses.curs_set(0)
    except curses.error:
        pass  # Some terminals cannot hide the cursor.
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
        if height < 7 or width < 12:
            raise click.ClickException("Enlarge the terminal to open the task picker.")
        options = children[parent.id if parent else None]
        item = options[selected]
        title = parent.title if parent else table
        if len(title) > 30:
            title = title[:30] + "..."
        screen.addnstr(1, 1, f"{title}:", width - 2)
        if stack:
            screen.addnstr(2, 2, "<<-- prev", width - 3)
        if item.id in children and width > 17:
            screen.addnstr(2, 16, "next -->>", width - 17)
        screen.addnstr(3, 1, f"Search: {search}", width - 2, curses.A_BOLD)
        page = height - 6
        first = selected // page * page
        for index in range(first, min(len(options), first + page)):
            title = options[index].title
            if len(title) > width - 3:
                title = title[: width - 6] + "..."
            screen.addnstr(
                5 + index - first,
                2,
                title,
                width - 3,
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
