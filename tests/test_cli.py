import json
import sqlite3
from contextlib import closing
from datetime import date

import pytest

from app.config import data_paths


@pytest.mark.parametrize("command", ["task", "tasks"])
def test_backward_compatibility_help(run, command):
    entries = run("--help").output.splitlines()
    entry = next(line for line in entries if line.split()[:1] == [command])
    assert "kept for backward compatibility" in entry
    assert "kept for backward compatibility" in run(command, "--help").output


def test_fresh_install(run):
    db, config = data_paths()
    run("--help")
    assert not db.exists()
    run("init", "--migrate")
    assert db.exists() and not config.exists()
    assert json.loads(run("list", "--json").output) == []
    assert "No tasks found" in run("tasks", "-l").output
    with closing(sqlite3.connect(db)) as conn:
        assert {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        } == {"tasks", "task_lists"}


def test_old_and_new_commands(run, tmp_path):
    run("tasks", "-a", "Dan's [work]", "-t", "-p", "5", "-lb", "ops")
    run("add", "child", "--parent-id", "1")
    assert "Dan's [work]" in run("tasks", "-l").output
    assert "child" in run("task", "-id", "1", "-st").output
    assert len(json.loads(run("week", "--json").output)) == 1
    task = json.loads(run("today", "-o", "json", "-lb", "ops").output)[0]
    assert task["subtasks"] == 1 and task["priority"] == 5
    assert task["deadline"] == date.today().strftime("%d-%m-%Y")
    run("start", "1")
    run("edit", "1", "--name", "review", "-p", "0")
    assert (
        "review" in run("tasks", "--list", "-i", "--priority", "0", "-o", "text").output
    )
    run("task", "--task-id", "1", "--completed")
    dest = tmp_path / "output.json"
    run("list", "-st", "-c", "--path", str(dest), "--json")
    assert {t["title"] for t in json.loads(dest.read_text())} == {"review", "child"}
    run("delete", "1")
    assert json.loads(run("list", "-st", "-c", "--json").output) == []


def test_lists(run):
    run("tables", "-a", "work items")
    run("lists", "use", "work_items")
    run("add", "only here")
    run("tables", "-n", "work_items", input="renamed\n")
    assert "-> renamed" in run("lists").output
    assert "only here" in run("list", "--json").output
    assert "only here" not in run("list", "-tb", "tasks", "--json").output
    run("lists", "rename", "renamed", "projects")
    run("tables", "-sl", "tasks")
    run("lists", "delete", "projects")
    assert "projects" not in run("tables", "--list").output


def test_description(run, monkeypatch):
    monkeypatch.setattr("click.edit", lambda *args: "It's ready!")
    run("add", "Plan", "--desc")
    assert "It's ready!" in run("list", "-o", "text").output


@pytest.mark.parametrize(
    "args",
    [
        ["task", "-id", "999", "-c"],
        ["lists", "delete", "tasks"],
        ["list", "-tb", "missing"],
        ["add", "missing", "--parent-id", "9"],
        ["add", "bad", "--due", "31/2/2024"],
    ],
)
def test_errors(run, args):
    assert "Error:" in run(*args, code=1).output


@pytest.mark.parametrize("command", ["session", "jira"])
def test_retired_commands(run, command):
    assert command not in run("--help").output
    run(command, code=2)


def test_protect_storage_from_exports(run):
    run("add", "Keep this")
    path, _ = data_paths()
    run("list", "--json", "--path", str(path), code=2)
    assert json.loads(run("list", "--json").output)[0]["title"] == "Keep this"


def test_picker_navigation(db, monkeypatch):
    curses = pytest.importorskip("curses")
    from unittest.mock import Mock

    from app.application import add_task, list_tasks
    from app.helper import menu

    monkeypatch.setattr(curses, "curs_set", lambda _: None)
    add_task(db, "tasks", "root")
    add_task(db, "tasks", "child", parent_id=1)
    add_task(db, "tasks", "second")
    tasks = list_tasks(db, "tasks", subtasks=True)
    screen = Mock()
    screen.getmaxyx.return_value = (20, 70)
    screen.getch.side_effect = [curses.KEY_RIGHT, 10]
    assert menu(screen, tasks, "tasks") == 2
    screen.getch.side_effect = [curses.KEY_RIGHT, curses.KEY_LEFT, ord("s"), 10]
    assert menu(screen, tasks, "tasks") == 3
    screen.getch.side_effect = [27]
    assert menu(screen, tasks, "tasks") is None


def test_reopening_and_relative_dates(run):
    run("add", "Test", "--date", "+0")
    run("done", "1")
    assert len(json.loads(run("today", "-c", "--json").output)) == 1
    run("edit", "1", "--pending", "--date", "+1")
    assert json.loads(run("today", "--json").output) == []
    assert len(json.loads(run("list", "--date", "+1", "--json").output)) == 1


def test_edit_menu_order_and_values(run, monkeypatch):
    run("add", "First")
    run("add", "Second")
    menus = []

    def pick(items, title):
        menus.append(title)
        if title == "Edit action":
            return next(i.id for i in items if i.title == "Set priority")
        return next(i.id for i in items if i.title == "Second")

    monkeypatch.setattr("app.helper.choose", pick)
    run("edit", input="4\n")
    assert menus == ["Edit action", "tasks"]
    items = json.loads(run("list", "--json").output)
    assert {t["title"]: t["priority"] for t in items} == {"First": 0, "Second": 4}
    menus.clear()
    run("edit", "--priority", "0")
    run("task", "-n", "Renamed")
    assert menus == ["tasks", "tasks"]
    assert json.loads(run("list", "--json").output)[1]["title"] == "Renamed"


@pytest.mark.parametrize("command", ["start", "done", "delete"])
def test_short_actions_pick_by_title(run, monkeypatch, command):
    run("add", "Primary")
    run("add", "Other")
    monkeypatch.setattr("app.helper.choose", lambda items, title: items[1].id)
    run(command)
    items = json.loads(run("list", "--json").output)
    assert any(t["title"] == "Primary" and t["status"] == "Pending" for t in items)
    if command == "start":
        assert items[0]["title"] == "Other" and items[0]["status"] == "In Progress"
    else:
        assert len(items) == 1


@pytest.mark.parametrize("cancel_at", ["Edit action", "tasks"])
def test_edit_cancel_does_not_modify_data(run, monkeypatch, cancel_at):
    import click

    run("add", "Keep")

    def pick(items, title):
        if title == cancel_at:
            raise click.exceptions.Exit()
        return next(i.id for i in items if i.title == "Mark completed")

    monkeypatch.setattr("app.helper.choose", pick)
    run("edit")
    assert json.loads(run("list", "--json").output)[0]["title"] == "Keep"


def test_subtask_tree_layout(run):
    run("add", "Parent")
    run("add", "Child", "--parent-id", "1", "--priority", "5", "--label", "work")
    run("add", "Leaf", "--parent-id", "2")
    full = run("list", "--subtasks").output
    assert full == run("tasks", "-l", "-st").output
    assert (
        full.index("tasks")
        < full.index("Parent")
        < full.index("Child")
        < full.index("Leaf")
    )
    assert "Priority: 5 | Pending | work" in full
    assert "None" not in full and "0m" not in full
    assert "#" not in full
    lines = full.splitlines()
    assert all(
        "Pending" in lines[i + 1]
        for i, line in enumerate(lines)
        if line.endswith(("Parent", "Child", "Leaf"))
    )
    subtree = run("task", "-id", "2", "-st").output
    assert subtree.strip().startswith("Child\nPriority: 5")
    assert "Parent" not in subtree and "tasks" not in subtree
    assert "Leaf" in subtree


def test_polybar_time_and_human_output(run, monkeypatch):
    def no_picker(*_):
        pytest.fail("Headless calls must not open the picker")

    monkeypatch.setattr("app.helper.choose", no_picker)
    run("add", "Primary")
    run("lists", "create", "Lab")
    run("add", "Review", "-tb", "Lab")
    assert run("task", "-tb", "Lab", "-id", "1", "-tm", "15").output == ""
    run("task", "--table", "Lab", "--task-id", "1", "--time", "10", "-i")
    run("edit", "1", "-tb", "Lab", "--time", "-2")
    run("edit", "1", "-tb", "Lab", "--priority", "4")
    assert json.loads(run("list", "--json").output)[0]["time_spent"] == 0
    row = json.loads(run("tasks", "-l", "-o", "json", "-tb", "Lab", "-i").output)[0]
    assert (row["id"], row["time_spent"], row["priority"]) == (1, 23, 4)
    table = run("list", "-tb", "Lab", "--table").output
    assert "ID" not in table and "Time Spent" in table and "23m" in table
    assert "23m" in run("list", "-tb", "Lab", "-st").output
    assert "Time Spent: 23m" in run("list", "-tb", "Lab", "-o", "text").output


def test_picker_time_updates_child_only(run, monkeypatch):
    run("add", "Parent")
    run("add", "Child", "--parent-id", "1")

    def pick(items, title):
        target = "Add time spent" if title == "Edit action" else "Child"
        return next(item.id for item in items if item.title == target)

    monkeypatch.setattr("app.helper.choose", pick)
    run("edit", input="7\n")
    run("task", "-tm", "3")
    run("edit", "--time", "0")
    result = json.loads(run("list", "-st", "--json").output)
    assert {row["title"]: row["time_spent"] for row in result} == {
        "Parent": 0,
        "Child": 10,
    }
