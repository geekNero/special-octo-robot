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
        } == {
            "tasks",
            "task_lists",
            "sync_metadata",
            "sync_operations",
            "daily_activity",
        }


def test_old_and_new_commands(run, tmp_path):
    run("tasks", "-a", "Dan's [work]", "-t", "-p", "5", "-lb", "ops")
    run("add", "child", "--parent-id", "1")
    assert "Dan's [work]" in run("tasks", "-l").output
    assert "child" in run("task", "-id", "1", "-st").output
    assert len(json.loads(run("list", "--week", "--json").output)) == 1
    task = json.loads(run("list", "--today", "-o", "json", "-lb", "ops").output)[0]
    assert task["subtasks"] == 1 and task["priority"] == 5
    assert task["deadline"] == date.today().strftime("%d-%m-%Y")
    run("edit", "1", "-i")
    run("edit", "1", "--name", "review", "-p", "0")
    assert (
        "review" in run("tasks", "--list", "-i", "--priority", "0", "-o", "text").output
    )
    run("task", "--task-id", "1", "--completed")
    dest = tmp_path / "output.json"
    run("list", "-st", "-c", "--path", str(dest), "--json")
    assert {t["title"] for t in json.loads(dest.read_text())} == {"review", "child"}
    run("task", "-id", "1", "-dl")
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


@pytest.mark.parametrize(
    "command", ["session", "jira", "today", "week", "start", "delete", "done"]
)
def test_retired_commands(run, command):
    entries = run("--help").output.splitlines()
    assert all(line.split()[:1] != [command] for line in entries)
    assert "No such command" in run(command, code=2).output


def test_protect_storage_from_exports(run):
    run("add", "Keep this")
    path, _ = data_paths()
    run("list", "--json", "--path", str(path), code=2)
    assert json.loads(run("list", "--json").output)[0]["title"] == "Keep this"


def test_reopening_and_relative_dates(run):
    run("add", "Test", "--date", "+0")
    run("edit", "1", "-c")
    assert len(json.loads(run("list", "--today", "-c", "--json").output)) == 1
    run("edit", "1", "--pending", "--date", "+1")
    assert json.loads(run("list", "--today", "--json").output) == []
    assert len(json.loads(run("list", "--date", "+1", "--json").output)) == 1


def test_explicit_actions_pick_only_once(run, monkeypatch, picker):
    from app.picker import choose

    run("add", "First")
    run("add", "Second")
    menus = []

    def pick(db, title, archive):
        menus.append(title)
        return choose(db, title, archive)

    monkeypatch.setattr("app.picker.choose", pick)
    picker("Sec\r")
    run("edit", "--priority", "0")
    run("task", "-n", "Renamed")
    assert menus == ["tasks", "tasks"]
    assert json.loads(run("list", "--json").output)[1]["title"] == "Renamed"


@pytest.mark.parametrize(
    "command, flag, expected",
    [("edit", "-i", "In Progress"), ("edit", "-c", "Completed"), ("task", "-dl", None)],
)
def test_pick_action_by_title(run, picker, command, flag, expected):
    run("add", "Primary")
    run("add", "Other")
    picker("Other\r")
    run(command, flag)
    rows = json.loads(run("list", "-i", "-c", "-pd", "--json").output)
    statuses = {row["title"]: row["status"] for row in rows}
    assert statuses["Primary"] == "Pending"
    assert statuses.get("Other") == expected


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
    assert "○ Parent" in full and "└── ○ Child" in full
    assert "    └── ○ Leaf" in full and "│ #work" in full
    assert full.count("0/1") == 2
    assert "Pending" not in full and "None" not in full and "0m" not in full
    subtree = run("task", "-id", "2", "-st").output
    assert subtree.startswith("○ Child")
    assert "Parent" not in subtree and "tasks" not in subtree
    assert "Leaf" in subtree


def test_polybar_time_and_human_output(run, monkeypatch):
    def no_picker(*_):
        pytest.fail("Headless calls must not open the picker")

    monkeypatch.setattr("app.picker.choose", no_picker)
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


def test_picker_time_updates_child_only(run, picker):
    run("add", "Parent")
    run("add", "Child", "--parent-id", "1")

    picker("lt7\rq")
    run("edit")
    picker("Child\r")
    run("task", "-tm", "3")
    picker("Child\r")
    run("edit", "--time", "0")
    result = json.loads(run("list", "-st", "--json").output)
    assert {row["title"]: row["time_spent"] for row in result} == {
        "Parent": 0,
        "Child": 10,
    }


def test_list_help_only_advertises_valid_options(run):
    help_text = " ".join(run("list", "-h").output.split())
    assert "completion dates" in help_text and "deadlines" in help_text
    assert "-t, --today Due today" in help_text
    assert "--week Filter to this week" in help_text
    assert "--desc" not in help_text and "--parent-id" not in help_text
    for flag in ("-d", "--desc"):
        error = run("list", flag, code=2).output
        assert "No such option" in error and "require --add" not in error
    for cmd in ("task", "edit", "add"):
        help_text = " ".join(run(cmd, "-h").output.split())
        assert "-d, --desc" in help_text
        assert "--today Set the deadline to today" in help_text
    legacy = " ".join(run("tasks", "-h").output.split())
    assert "description when adding" in legacy


def test_today_and_week_filter_open_and_completed(run):
    run("add", "Due today", "--today")
    run("add", "Later", "--date", "+9")
    run("add", "No deadline")
    run("edit", "2", "-c")

    def titles(*flags):
        return [t["title"] for t in json.loads(run("list", *flags, "--json").output)]

    assert titles("-t") == ["Due today"]
    assert titles("-w") == ["Due today"]
    assert titles("-t", "-c") == ["Later"]
    assert set(titles("--today", "-c", "-pd")) == {"Due today", "Later"}
