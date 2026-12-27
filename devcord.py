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


def choose(db, table, archive=False):
    from app.helper import choose as picker

    tasks = application.list_tasks(
        db, table, subtasks=True, statuses=[Status.DONE] if archive else ()
    )
    return picker(tasks, table)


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
    progress = {}
    if not tree and any(t.subtasks for t in tasks):
        progress = application.child_progress(connection(), table)
    print_tasks(tasks, path, table, view, progress, root_id)


target_option = click.option("-tb", "--table", help="Use a specific list.")


def task_options(func):
    for option in (
        click.option("-d", "--desc", is_flag=True, help="Edit description."),
        click.option("-p", "--priority", type=click.IntRange(0, 5)),
        click.option("-lb", "--label"),
        click.option("-t", "--today", is_flag=True),
        click.option("-w", "--week", is_flag=True),
        click.option(
            "-dt", "-dd", "--date", "--deadline", "--due", "when", metavar="DATE"
        ),
        click.option("-i", "--inprogress", is_flag=True),
        click.option("-c", "--completed", is_flag=True),
        click.option("-pd", "--pending", is_flag=True),
    ):
        func = option(func)
    return func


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
    func = click.option("--compact", is_flag=True, help="Show a borderless list.")(func)
    func = click.option("--agenda", is_flag=True, help="Group tasks by deadline.")(func)
    func = click.option("-o", "--output", type=click.Choice(["text", "json", "table"]))(
        func
    )
    func = click.option("--json", "as_json", is_flag=True)(func)
    func = click.option("--path", type=click.File("w", encoding="utf-8", atomic=True))(
        func
    )
    return func


# Keep the original tasks and task commands for backward compatibility with
# scripts and Polybar. The newer commands also invoke these handlers directly.
@cli.command()
@click.option("-l", "--list", "listing", is_flag=True)
@click.option("-a", "--add")
@click.option("-st", "--subtask", "--subtasks", is_flag=True)
@click.option("--parent-id", type=int)
@listing_options
@task_options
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
):
    """Add or list tasks (kept for backward compatibility).

    For new workflows, use devcord add or devcord list.
    Dates accept DD/MM/YYYY, ISO dates and offsets like +3.
    """
    if listing == (add is not None):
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
    if subtask and parent_id is None:
        parent_id = choose(db, table)
    application.add_task(
        db,
        table,
        add,
        parent_id=parent_id,
        description=click.edit() if desc else None,
        priority=priority or 0,
        label=label,
        deadline=dates[1] if dates else None,
        status=states[0] if states else Status.PENDING,
    )


@cli.command()
@click.option("-id", "--task-id", type=int)
@click.option("-n", "--name")
@click.option("-tm", "--time", "minutes", type=int, help="Add minutes to time spent.")
@click.option("-ar", "--archive", is_flag=True, help="Pick from completed tasks.")
@click.option("-dl", "--delete", is_flag=True)
@click.option("-st", "--subtasks", is_flag=True)
@target_option
@task_options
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

    Use devcord edit for the interactive edit menu.
    This command lets you pick a task or pass --task-id to skip the picker.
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
    if task_id is None:
        task_id = choose(db, table, archive)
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
    )


@cli.command()
@click.option("-l", "--list", "listing", is_flag=True)
@click.option("-a", "--add")
@click.option("-sl", "--select")
@click.option("-dl", "--delete")
@click.option("-n", "--name")
@click.option("--new-name")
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
@click.argument("title")
@click.option("--parent-id", type=int)
@click.option("-st", "--subtask", is_flag=True)
@target_option
@task_options
@click.pass_context
def add(ctx, title, **options):
    """Create a task."""
    ctx.invoke(tasks, add=title, **options)


def listing_command(command):
    @cli.command(
        name=command, help=f"List {command if command != 'list' else 'open'} tasks."
    )
    @task_options
    @listing_options
    @click.option("-st", "--subtask", "--subtasks", is_flag=True)
    @click.pass_context
    def show(ctx, **options):
        if command != "list":
            options[command] = True
        ctx.invoke(tasks, listing=True, **options)


for command in ("list", "today", "week"):
    listing_command(command)


def edit_menu(db, table, task_id, archive):
    from app.helper import choose_action

    actions = {
        "name": "Rename",
        "desc": "Edit description",
        "priority": "Set priority",
        "label": "Set label",
        "when": "Set deadline",
        "minutes": "Add time spent",
        "inprogress": "Mark in progress",
        "completed": "Mark completed",
        "pending": "Mark pending",
        "subtasks": "View subtasks",
        "delete": "Delete",
    }
    if task_id is None and not archive:
        actions["reopen"] = "Reopen completed task"
    action = choose_action(actions)
    if task_id is None:
        task_id = choose(db, table, archive or action == "reopen")
    current = application.get_task(db, database.list_id(db, table), task_id)
    if action == "reopen":
        action = "pending"
    value = True
    if action == "name":
        value = click.prompt("New title", default=current.title)
    elif action == "priority":
        value = click.prompt(
            "Priority (0–5)", type=click.IntRange(0, 5), default=current.priority
        )
    elif action == "label":
        value = click.prompt("Label", default=current.label or "")
    elif action == "minutes":
        value = click.prompt(
            f"Minutes to add (currently {current.time_spent}m)", type=int
        )
    elif action == "when":
        value = click.prompt("Deadline (DD/MM/YYYY or +days)")
    elif action == "delete":
        if not click.confirm(f'Delete "{current.title}" and its subtasks?'):
            raise click.exceptions.Exit()
    return task_id, {action: value}


@cli.command()
@click.argument("task_id", type=int, required=False)
@click.option("-n", "--name")
@click.option("-tm", "--time", "minutes", type=int, help="Add minutes to time spent.")
@click.option("-ar", "--archive", is_flag=True, help="Pick from completed tasks.")
@target_option
@task_options
@click.pass_context
def edit(ctx, task_id, table, archive, **options):
    """Choose an edit action, then a task. Explicit options skip the action menu."""
    if not any(
        ctx.get_parameter_source(key) == click.core.ParameterSource.COMMANDLINE
        for key in options
    ):
        db = connection()
        table = selected(db, table)
        task_id, options = edit_menu(db, table, task_id, archive)
    ctx.invoke(task, task_id=task_id, table=table, archive=archive, **options)


def action_command(command, flag):
    @cli.command(name=command, help=f"Pick a task to {command}, or supply its ID.")
    @click.argument("task_id", type=int, required=False)
    @click.option("-tb", "--table")
    @click.pass_context
    def apply(ctx, task_id, table):
        ctx.invoke(task, task_id=task_id, table=table, **{flag: True})


for command, flag in (
    ("done", "completed"),
    ("start", "inprogress"),
    ("delete", "delete"),
):
    action_command(command, flag)


@cli.group(invoke_without_command=True)
@click.pass_context
def lists(ctx):
    """Show or manage task lists."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(tables, listing=True)


def list_command(command, flag):
    @lists.command(name=command)
    @click.argument("value")
    @click.pass_context
    def change(ctx, value):
        ctx.invoke(tables, **{flag: value})


for command, flag in (("create", "add"), ("use", "select"), ("delete", "delete")):
    list_command(command, flag)


@lists.command()
@click.argument("name")
@click.argument("new_name")
@click.pass_context
def rename(ctx, name, new_name):
    ctx.invoke(tables, name=name, new_name=new_name)
