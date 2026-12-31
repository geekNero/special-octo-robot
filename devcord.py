import json
import os
import sqlite3
from dataclasses import asdict
from datetime import date
from pathlib import Path

import click

from app import application, database
from app.__version__ import VERSION
from app.config import data_paths
from app.dates import parse_date, week_bounds
from app.models import Status


class Commands(click.Group):
    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except (ValueError, OSError, sqlite3.Error, OverflowError) as error:
            raise click.ClickException(str(error)) from error


@click.group(cls=Commands, context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(version=VERSION)
def cli():
    """Manage local tasks and lists offline."""


def connection():
    ctx = click.get_current_context().find_root()
    if ctx.obj is None:
        db, backup = database.connect(*data_paths())
        ctx.call_on_close(db.close)
        ctx.obj = db
        if ctx.invoked_subcommand != "sync":
            from app import service

            service.on_command(ctx, db)
        if backup:
            click.echo(f"Saved pre-upgrade database to {backup}", err=True)
    return ctx.obj


def list_name(value):
    if not value.strip() or any(not (c.isalnum() or c in "_ ") for c in value):
        raise click.BadParameter(
            "Use letters, numbers, underscores or spaces for list names."
        )
    return value.replace(" ", "_")


def selected(db, table):
    return list_name(table) if table is not None else database.current_list(db)


def filters(today, week, when):
    if sum((today, week, when is not None)) > 1:
        raise click.UsageError("Choose one date option.")
    now = date.today()
    if week:
        return week_bounds(now)
    if today or when is not None:
        day = now if today else parse_date(when, now)
        return day, day
    return None


def statuses(inprogress, completed, pending):
    return [
        s
        for s, enabled in (
            (Status.ACTIVE, inprogress),
            (Status.DONE, completed),
            (Status.PENDING, pending),
        )
        if enabled
    ]


def output_tasks(tasks, table, output, path, tree, root_id=None):
    if path is not None and path.name != "-":
        destination = Path(path.name).resolve()
        directory = data_paths()[0].parent.resolve()
        if destination.parent == directory and (
            destination.name in ("config.json", "test_config.json")
            or destination.name.startswith(("data.db", "test.db"))
        ):
            raise click.UsageError(
                "Choose an export path outside Devcord's data files."
            )
    # Keep the JSON contract independent of presentation, including the
    # database order, list-local IDs, absolute dates and integer minutes.
    if output == "json":
        records = []
        for task in tasks:
            item = asdict(task)
            item["status"] = task.status.value
            item["deadline"] = (
                task.deadline.strftime("%d-%m-%Y") if task.deadline else None
            )
            records.append(item)
        click.echo(json.dumps(records, ensure_ascii=False, indent=2), file=path)
        return
    if not tasks:
        click.echo("Info: No tasks found.", file=path)
        return
    if output == "text" and not tree:
        for task in tasks:
            deadline = task.deadline.strftime("%d-%m-%Y") if task.deadline else None
            click.echo(
                f"Title: {task.title}\n- Description: {task.description}\n"
                f"- Deadline: {deadline}\n- Time Spent: {task.time_spent}m",
                file=path,
            )
        return
    from app.views import print_tasks

    view = "tree" if tree else output or os.getenv("DEVCORD_VIEW") or "grouped"
    if not tree and view not in ("grouped", "compact", "table", "agenda"):
        raise click.UsageError(
            "DEVCORD_VIEW must be grouped, compact, table or agenda."
        )
    progress, totals = {}, {}
    if any(t.subtasks for t in tasks):
        if tree:
            progress, totals = application.tree_stats(connection(), table)
        else:
            progress = application.child_progress(connection(), table)
    print_tasks(tasks, path, table, view, progress, root_id=root_id, totals=totals)


target_option = click.option("-tb", "--table", help="Use a specific list.")


def task_options(mode):
    """Share flag spellings while describing what each command does with them."""
    if mode == "list":
        verb, status = "Filter by", "Include"
        today, week = (
            "Due today, or completed today with -c.",
            "Filter to this week (Monday through Sunday).",
        )
    elif mode == "tasks":
        verb, status = "Set or filter by", "Set or include"
        today = "Filter to today or set the deadline to today."
        week = "Filter to this week or set the deadline to Sunday."
    else:
        verb, status = "Set", "Mark"
        today, week = "Set the deadline to today.", "Set the deadline to Sunday."

    def status_help(name):
        if mode == "write":
            return f"{status} {name}."
        return f"{status} {name.replace(' ', '-')} tasks."

    def decorate(func):
        for option in (
            click.option(
                "-p",
                "--priority",
                type=click.IntRange(0, 5),
                help=f"{verb} priority (0 means no priority).",
            ),
            click.option("-lb", "--label", help=f"{verb} label."),
            click.option("-t", "--today", is_flag=True, help=today),
            click.option("-w", "--week", is_flag=True, help=week),
            click.option(
                "-dt",
                "-dd",
                "--date",
                "--deadline",
                "--due",
                "when",
                metavar="DATE",
                help=f"{verb} {'deadline' if mode == 'write' else 'date'}. Use DD/MM/YYYY, YYYY-MM-DD or +3.",
            ),
            click.option(
                "-i", "--inprogress", is_flag=True, help=status_help("in progress")
            ),
            click.option(
                "-c", "--completed", is_flag=True, help=status_help("completed")
            ),
            click.option("-pd", "--pending", is_flag=True, help=status_help("pending")),
        ):
            func = option(func)
        return func

    return decorate


def listing_options(func):
    # Keep the existing --table NAME for scripts. A bare --table selects
    # the layout, so -tb NAME can still target another list in that view.
    func = click.option("-tb", "table", metavar="NAME", help="Use a specific list.")(
        func
    )
    func = click.option(
        "--table",
        "table_arg",
        is_flag=False,
        flag_value="",
        default=None,
        metavar="[NAME]",
        help="Show the table view, or select list NAME if given.",
    )(func)
    func = click.option(
        "--grouped", is_flag=True, help="Group tasks by status (default)."
    )(func)
    func = click.option(
        "--compact", is_flag=True, help="Show a flat, borderless list."
    )(func)
    func = click.option("--agenda", is_flag=True, help="Group tasks by deadline.")(func)
    func = click.option(
        "-o",
        "--output",
        type=click.Choice(["text", "json", "table"]),
        help="Choose the output format.",
    )(func)
    func = click.option(
        "--json", "as_json", is_flag=True, help="Export JSON with task IDs and minutes."
    )(func)
    func = click.option(
        "--path",
        help="Write output to a file.",
        type=click.File("w", encoding="utf-8", atomic=True),
    )(func)
    return func


# Keep the original tasks and task commands for backward compatibility with
# scripts and Polybar. The newer commands also invoke these handlers directly.
@cli.command()
@click.option("-l", "--list", "listing", is_flag=True, help="List tasks.")
@click.option("-a", "--add", help="Create a task with this title.")
@click.option(
    "-st",
    "--subtask",
    "--subtasks",
    is_flag=True,
    help="Include subtasks when listing or pick a parent when adding.",
)
@click.option("--parent-id", type=int, help="Set the parent when adding a task.")
@click.option(
    "-d", "--desc", is_flag=True, help="Edit the description when adding a task."
)
@listing_options
@task_options("tasks")
def tasks(
    listing,
    add,
    subtask,
    parent_id,
    output,
    as_json,
    path,
    table,
    table_arg,
    grouped,
    compact,
    agenda,
    desc,
    priority,
    label,
    today,
    week,
    when,
    inprogress,
    completed,
    pending,
    interactive_add=False,
):
    """Add or list tasks (kept for backward compatibility).

    For new workflows, use devcord add or devcord list.
    Choose --list or --add TITLE. Output and view options apply to --list.
    Date filters use deadlines for open tasks and completion dates for completed tasks.
    """
    if listing == (add is not None or interactive_add):
        raise click.UsageError("Specify either --list or --add.")
    dates = filters(today, week, when)
    states = statuses(inprogress, completed, pending)
    db = connection()
    table = selected(db, table_arg or table)
    if as_json or output == "json":
        output = "json"
    else:
        choices = {
            view
            for view, enabled in (
                ("table", table_arg == ""),
                ("compact", compact),
                ("agenda", agenda),
                ("grouped", grouped),
            )
            if enabled
        }
        if output:
            choices.add(output)
        if len(choices) > 1:
            raise click.UsageError("Choose one task list view.")
        output = next(iter(choices), None)
    if listing:
        if parent_id is not None or desc:
            raise click.UsageError("--parent-id and --desc require --add.")
        items = application.list_tasks(
            db,
            table,
            priority=priority,
            label=label,
            dates=dates,
            statuses=states,
            subtasks=subtask,
        )
        output_tasks(items, table, output, path, subtask)
        return
    if len(states) > 1 or output or path:
        raise click.UsageError("Add takes a single status and no output options.")
    values = dict(
        parent_id=parent_id,
        priority=priority or 0,
        label=label,
        deadline=dates[1] if dates else None,
        status=states[0] if states else Status.PENDING,
    )
    if interactive_add:
        from app.picker import add_tasks

        return add_tasks(db, table, subtask, desc, **values)
    if subtask and parent_id is None:
        from app.picker import choose

        table, values["parent_id"], values["expected"] = choose(db, table)
    application.add_task(
        db, table, add, description=click.edit() if desc else None, **values
    )


@cli.command()
@click.option(
    "-id", "--task-id", type=int, help="Select a task by ID and skip the picker."
)
@click.option("-n", "--name", help="Rename the task.")
@click.option("-tm", "--time", "minutes", type=int, help="Add minutes to time spent.")
@click.option("-ar", "--archive", is_flag=True, help="Pick from completed tasks.")
@click.option(
    "-dl", "--delete", is_flag=True, help="Delete the task and its descendants."
)
@click.option(
    "-st",
    "--subtasks",
    is_flag=True,
    help="Show the task and all descendants as a tree.",
)
@target_option
@click.option("-d", "--desc", is_flag=True, help="Edit the task description.")
@task_options("write")
def task(
    task_id,
    name,
    minutes,
    archive,
    delete,
    subtasks,
    table,
    desc,
    priority,
    label,
    today,
    week,
    when,
    inprogress,
    completed,
    pending,
):
    """Edit a task (kept for backward compatibility).

    Use devcord edit for the interactive edit menu. Choose one or more edits,
    --delete alone or --subtasks alone. Only one status and one date may be set.
    """
    dates = filters(today, week, when)
    states = statuses(inprogress, completed, pending)
    editing = bool(
        states
        or dates
        or desc
        or any(x is not None for x in (name, priority, label, minutes))
    )
    if sum((editing, delete, subtasks)) != 1 or len(states) > 1:
        raise click.UsageError(
            "Choose edits, --delete or --subtasks, with at most one status."
        )
    db = connection()
    table = selected(db, table)
    expected = None
    if task_id is None:
        from app.picker import choose

        table, task_id, expected = choose(db, table, archive)
    if subtasks:
        items = application.list_tasks(db, table, root=task_id)
        if not items:
            raise ValueError("Task does not exist.")
        output_tasks(items, table, None, None, True, root_id=task_id)
        return
    description = None
    if desc:
        current = application.get_task(db, database.list_id(db, table), task_id)
        description = click.edit(current.description or "")
    application.edit_task(
        db,
        table,
        task_id,
        title=name,
        description=description,
        priority=priority,
        label=label,
        deadline=dates[1] if dates else None,
        status=states[0] if states else None,
        minutes=minutes or 0,
        delete=delete,
        expected=expected,
    )


@cli.command()
@click.option("-l", "--list", "listing", is_flag=True, help="Show all lists.")
@click.option("-a", "--add", help="Create a list.")
@click.option("-sl", "--select", help="Select the active list.")
@click.option("-dl", "--delete", help="Delete an inactive list and its tasks.")
@click.option("-n", "--name", help="Choose a list to rename.")
@click.option("--new-name", help="Provide the new name with --name.")
def tables(listing, add, select, delete, name, new_name):
    """Manage task lists."""
    actions = {"add": add, "select": select, "delete": delete, "rename": name}
    chosen = [(k, v) for k, v in actions.items() if v is not None]
    if len(chosen) + listing != 1 or (new_name is not None and name is None):
        raise click.UsageError("Choose one list action.")
    db = connection()
    if listing:
        from app.console import print_tables

        print_tables(database.list_names(db), database.current_list(db))
        return
    action, value = chosen[0]
    value = list_name(value)
    if action == "rename":
        if new_name is None:
            new_name = click.prompt("Enter new name for the table", default=value)
        new_name = list_name(new_name)
    database.change_list(db, action, value, new_name)
    messages = {
        "add": "stored as",
        "select": "selected",
        "delete": "deleted",
        "rename": "renamed to",
    }
    click.echo(f"Success: Table {messages[action]} {new_name or value}")


@cli.command()
def legend():
    """Show the priority and property legend."""
    from app.console import print_legend

    print_legend()


@cli.command()
@click.option(
    "--migrate",
    is_flag=True,
    help="Accepted for compatibility. Upgrades are automatic.",
)
def init(migrate):
    """Initialize or upgrade the database."""
    connection()


@cli.command()
@click.argument("title", required=False)
@click.option("--parent-id", type=int, help="Add under this task ID.")
@click.option("-st", "--subtask", is_flag=True, help="Choose a parent task.")
@target_option
@click.option("-d", "--desc", is_flag=True, help="Edit the task description.")
@task_options("write")
@click.pass_context
def add(ctx, title, **options):
    """Create a task or open the interactive form if TITLE is omitted.

    Type a title and press Enter to create, Tab for options or Ctrl-N to
    create and continue. Flags prefill the form. Choose at most one status
    and one deadline.
    """
    ctx.invoke(tasks, add=title, interactive_add=title is None, **options)


@cli.command(name="list")
@task_options("list")
@listing_options
@click.option(
    "-st",
    "--subtask",
    "--subtasks",
    is_flag=True,
    help="Show a tree or include subtasks in JSON.",
)
@click.pass_context
def list_tasks(ctx, **options):
    """List open tasks by default. Combine status flags to choose which tasks to show.

    Date filters use deadlines for open tasks and completion dates for completed
    tasks. Choose one date filter. --subtasks takes precedence over flat views.
    """
    ctx.invoke(tasks, listing=True, **options)


@cli.command()
@click.argument("task_id", type=int, required=False)
@click.option("-n", "--name", help="Rename the task.")
@click.option("-tm", "--time", "minutes", type=int, help="Add minutes to time spent.")
@click.option("-ar", "--archive", is_flag=True, help="Pick from completed tasks.")
@target_option
@click.option("-d", "--desc", is_flag=True, help="Edit the task description.")
@task_options("write")
@click.pass_context
def edit(ctx, task_id, table, archive, **options):
    """Browse and edit tasks with keyboard shortcuts.

    Use / to search, Space for details and ? for all shortcuts. Enter starts,
    completes or reopens the highlighted task. Use --archive to reopen tasks.

    Press T to add or remove the task from today's plan.
    In the editor, use u to undo, Ctrl+R to redo and Ctrl+S to save. Edits
    save after 15 seconds without changes, after five minutes of continuous
    editing or on exit. Incoming sync discards unsaved edits.

    Explicit edits such as edit 12 -p 3 or edit -i save immediately. Choose
    at most one status and one deadline.
    """
    if not any(
        ctx.get_parameter_source(key) == click.core.ParameterSource.COMMANDLINE
        for key in options
    ):
        from app.picker import edit_tasks

        db = connection()
        return edit_tasks(db, selected(db, table), task_id, archive)
    ctx.invoke(task, task_id=task_id, table=table, archive=archive, **options)


@cli.command()
def plan():
    """Plan today across all task lists.

    Press a to find open tasks by title, list or parent. Enter adds the
    highlighted task. T removes it from today's plan without deleting it.
    Use / to search this view, Space for details and ? for shortcuts.
    F saves changes and starts Focus on a selected unfinished task.

    Use u to undo, Ctrl+R to redo and Ctrl+S to save. The plan starts fresh
    each local day. Incoming sync discards unsaved changes.
    """
    from app.picker import require_terminal

    require_terminal("use devcord list --json to read tasks")
    from app.plan import Plan, PlanBrowser

    db = connection()
    with database.read(db):
        screen = Plan(PlanBrowser(db))
    screen.run()


@cli.command()
def focus():
    """Time an unfinished task from today's plan.

    Type to search and press Enter to start. Space pauses or resumes.
    Tab opens the description. Tab or Ctrl+S saves it and Esc cancels.
    Use s to switch tasks, c to complete or q to exit. Time saves in
    whole minutes. Use devcord plan to choose tasks for today.
    """
    from app.focus import EMPTY, Focus, FocusBrowser
    from app.picker import require_terminal

    db = connection()
    with database.read(db):
        browser = FocusBrowser(db)
        if not browser.rows:
            click.echo(EMPTY)
            return
        require_terminal("use devcord plan in a terminal to choose a task")
        screen = Focus(browser)
    screen.run()


@cli.command()
def stats():
    """Explore time and completions for the last seven local days.

    Use Up and Down to select a day. Enter shows its read-only task
    breakdown. Esc returns to the week and q exits. Use Page Up and
    Page Down to scroll through lists. Only saved activity counts.
    """
    from app.picker import require_terminal

    require_terminal("use devcord list --json for task totals")
    from app.stats import Stats

    Stats(connection()).run()


@cli.command()
@target_option
def kanban(table):
    """Open an interactive board for the current or specified list.

    Navigate with arrows. Shift+Left/Right or H/L moves a card. Use a to
    add, s for subtasks, Tab to switch lists, / to search and ? for shortcuts.
    Press T to add or remove a card from today's plan.
    At the top level, v toggles between recent completions and the full archive.

    Use u to undo, Ctrl+R to redo and Ctrl+S to save. Edits save after
    15 seconds of inactivity, on creation, list switch or exit. Incoming
    sync discards unsaved edits.
    """
    from app.picker import require_terminal

    require_terminal("use devcord list --json or devcord edit with a task ID")
    from app.kanban import Board, Kanban

    db = connection()
    with database.read(db):
        board = Kanban(Board(db, selected(db, table)))
    board.run()


@cli.group(invoke_without_command=True)
@click.pass_context
def lists(ctx):
    """Show or manage task lists."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(tables, listing=True)


def list_command(command, flag, help_text):
    @lists.command(name=command, help=help_text)
    @click.argument("value")
    @click.pass_context
    def change(ctx, value):
        ctx.invoke(tables, **{flag: value})


list_command("create", "add", "Create a list.")
list_command("use", "select", "Select the active list.")
list_command("delete", "delete", "Delete an inactive list and its tasks.")


@lists.command()
@click.argument("name")
@click.argument("new_name")
@click.pass_context
def rename(ctx, name, new_name):
    """Rename a list."""
    ctx.invoke(tables, name=name, new_name=new_name)


@cli.group(name="sync", invoke_without_command=True)
@click.pass_context
def sync_command(ctx):
    """Exchange encrypted changes with Gmail and manage background sync.

    Run setup on each device first. With no subcommand, download remote
    changes and upload pending operations. Requires the sync extra.
    """
    if ctx.invoked_subcommand is None:
        from app import sync_cli

        sync_cli.run(connection())


@sync_command.command("setup")
@click.option("--account", help="Gmail address to use for synchronization.")
@click.option("--remember", is_flag=True, help="Store credentials in the OS keyring.")
def sync_setup(account, remember):
    """Initialize or join the encrypted workspace in Gmail's Devcord label."""
    from app import sync_cli

    sync_cli.setup(connection(), account, remember)


@sync_command.command("status")
@click.option("--json", "as_json", is_flag=True, help="Print machine-readable status.")
def sync_status(as_json):
    """Show local configuration and pending operations without contacting Gmail."""
    from app import sync_cli

    sync_cli.status(connection(), as_json)


@sync_command.command("snapshot")
def sync_snapshot():
    """Sync and publish a verified snapshot, retaining a fallback."""
    from app import sync_cli

    sync_cli.run(connection(), force_snapshot=True)


@sync_command.command("start")
def sync_start():
    """Start the listener and enable automatic startup on this device."""
    from app import sync_cli

    sync_cli.start(connection())


@sync_command.command("stop")
def sync_stop():
    """Flush and stop until the next regular Devcord command."""
    from app import sync_cli

    sync_cli.stop(connection())


@sync_command.command("disable")
def sync_disable():
    """Stop background sync and keep manual sync and queued changes."""
    from app import sync_cli

    sync_cli.stop(connection(), disable=True)


@sync_command.command("log")
def sync_log():
    """Show recent background activity without task contents or credentials."""
    from app import sync_cli

    sync_cli.log(connection())
