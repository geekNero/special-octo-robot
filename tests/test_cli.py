import json
import sqlite3
from contextlib import closing
from datetime import date

import pytest

from app.config import data_paths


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
