import json
from datetime import date, timedelta

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import DummyInput
from prompt_toolkit.keys import Keys
from prompt_toolkit.output import DummyOutput

from app import application
from app.models import Status
from app.picker import Browser, deadline, load_tasks
from app.terminal import Picker


def tasks(run):
    return {t["title"]: t for t in json.loads(run("list", "-st", "--json").output)}


def test_status_focus_and_reopen(run, picker):
    run("add", "First")
    run("add", "Second")
    picker("\x1b[B\rt12\rq")
    run("edit")
    rows = tasks(run)
    assert rows["First"]["status"] == "Pending"
    assert rows["Second"]["status"] == "In Progress"
    assert rows["Second"]["time_spent"] == 12
    picker("\rq")
    run("edit")
    assert list(tasks(run)) == ["First"]
    picker("\rq")
    run("edit", "-ar")
    assert tasks(run)["Second"]["status"] == "Pending"


def test_combined_edits_and_multiline_input(run, picker):
    run("add", "First")
    run("add", "Other")
    picker("jr4n\x15Release xqip/\rbwork\reone\ntwo\rdtomorrow\rit15\rt-2\rq")
    run("edit")
    rows = tasks(run)
    task = rows["Release xqip/"]
    assert task["description"] == "one\ntwo"
    assert task["priority"] == 4
    assert task["label"] == "work"
    assert task["time_spent"] == 13
    assert task["deadline"] == (date.today() + timedelta(days=1)).strftime("%d-%m-%Y")
    assert task["status"] == "In Progress"
    assert rows["First"]["priority"] == 0
    picker("pd\rr0q")
    run("edit", "2")
    task = tasks(run)["Release xqip/"]
    assert task["status"] == "Pending"
    assert task["deadline"] is None
    assert task["priority"] == 0


def test_search_nested_and_restore_parent(run, picker):
    run("add", "First")
    run("add", "Release")
    run("add", "Write checks", "--parent-id", "2")
    run("add", "Ship", "--parent-id", "3")
    picker("/wtck\rt8\r\x1b[Cihhbrc\rq")
    run("edit")
    rows = tasks(run)
    assert rows["Write checks"]["time_spent"] == 8
    assert rows["Write checks"]["status"] == "Pending"
    assert rows["Ship"]["status"] == "In Progress"
    assert rows["Release"]["label"] == "rc"


@pytest.mark.parametrize(
    "keys", ["\x1b", "nChanged\x1bq", "xnq", "x\rq\x1bq", "  ??q", "/missing\r\x1bq"]
)
def test_cancel_and_read_only_views(run, picker, keys):
    run("add", "Keep")
    before = tasks(run)
    picker(keys)
    run("edit")
    assert tasks(run) == before


def test_search_cancel_restores_nested_selection(run, picker):
    run("add", "First")
    run("add", "Release")
    run("add", "Child", "--parent-id", "2")
    picker("jl/first\x1biq")
    run("edit")
    assert tasks(run)["Child"]["status"] == "In Progress"


def test_validation_and_correction(run, picker):
    run("add", "First")
    run("add", "Second")
    picker("n\x15Second\r!\rd31/02/2026\r\x15+3\rtbad\r\x159\rq")
    run("edit")
    task = tasks(run)["Second!"]
    assert task["time_spent"] == 9
    assert task["deadline"] == (date.today() + timedelta(days=3)).strftime("%d-%m-%Y")


def test_delete_with_confirmation_and_last_child(run, picker):
    run("add", "First")
    run("add", "Child", "--parent-id", "1")
    run("add", "Leaf", "--parent-id", "2")
    picker("lxyiq")
    run("edit")
    assert list(tasks(run)) == ["First"]
    assert tasks(run)["First"]["status"] == "In Progress"
    picker("xyq")
    run("edit")
    assert tasks(run) == {}


def test_quick_picker_navigation_and_cancel(run, picker):
    run("add", "Root")
    run("add", "Child", "--parent-id", "1")
    run("add", "Second")
    picker("\x1b[C\r")
    run("edit", "-i")
    picker("\x1b[C\x1b[DSec\r")
    run("edit", "-p", "3")
    picker("\x1b")
    run("task", "-dl")
    rows = tasks(run)
    assert rows["Second"]["priority"] == 3
    assert rows["Child"]["status"] == "In Progress"
    assert rows["Root"]["status"] == "Pending"


def test_picker_requires_terminal(run):
    run("add", "Keep")
    assert "requires a terminal" in run("edit", code=1).output
    assert "No completed tasks" in run("edit", "-ar", code=1).output
    assert "Task does not exist" in run("edit", "12", code=1).output


def test_details_progress_and_paths(db):
    application.add_task(db, "tasks", "Root", label="office", description="More info")
    application.add_task(db, "tasks", "Child", parent_id=1)
    application.add_task(db, "tasks", "Leaf", parent_id=2)
    application.edit_task(db, "tasks", 1, minutes=75)
    with create_app_session(input=DummyInput(), output=DummyOutput()):
        b = Browser(load_tasks(db, "tasks"), "tasks", db=db)
        ui = Picker(b)
        assert b.descendant_count() == 2
        ui.press(" ")
        assert ui.popup == " "
        for value in ["Root", "office", "More info", "1h 15m", "0/1 completed"]:
            assert value in ui.field.text
        ui.press(" ")
        ui.press("l")
        assert "tasks › Root" in ui.header()
        ui.press("/")
        b.search("lf")
        assert "Root › Child" in "".join(text for _, text in ui.rows())
        assert any("class:match" in style for style, _ in ui.rows())


def test_weekdays_and_date_preview():
    friday = date(2026, 1, 2)
    assert deadline("Friday", friday) == date(2026, 1, 9)
    assert deadline("today", friday) == friday
    assert deadline("-2", friday) == date(2025, 12, 31)
    assert deadline("31/12/2026", friday) == date(2026, 12, 31)


def test_completion_and_deletion_include_hidden_descendants(db, picker):

    application.add_task(db, "tasks", "Parent")
    application.add_task(db, "tasks", "Hidden", parent_id=1, status=Status.DONE)
    application.add_task(db, "tasks", "Leaf", parent_id=2)
    b = Browser(load_tasks(db, "tasks"), "tasks", db=db)
    ui = Picker(b)
    original = b.all.copy()
    assert set(b.tasks) == {1, 3}
    ui.press("c")
    assert not b.rows and len(b.history.pending) == 1
    assert b.progress == {1: (1, 1), 2: (1, 1)}
    assert application.get_task(db, 1, 3).status == Status.PENDING
    ui.press("u")
    assert b.all == original and b.current.id == 1
    assert b.progress == {1: (1, 1), 2: (0, 1)}
    ui.press("x")
    assert "2 subtasks" in ui.field.text
    ui.press("y")
    assert not b.all
    ui.press("u")
    assert b.all == original and b.current.id == 1
    ui.press(Keys.ControlR)
    assert ui.flush() and not load_tasks(db, "tasks")


def test_last_visible_child_returns_to_searchable_level_on_undo(db, picker):

    application.add_task(db, "tasks", "Parent")
    application.add_task(db, "tasks", "Child", parent_id=1)
    b = Browser(load_tasks(db, "tasks"), "tasks", db=db)
    ui = Picker(b)
    ui.begin_search("chd")
    ui.press(Keys.Enter)
    ui.press("c")
    assert b.parent is None and b.current.id == 1
    ui.press("u")
    assert b.parent == 1 and b.current.id == 2
    ui.begin_search("chd")
    assert b.current.id == 2
    ui.cancel()
    ui.press(Keys.ControlR)
    assert b.parent is None and b.current.id == 1
    assert ui.flush() and b.progress[1] == (1, 1)


def test_archive_reopen_checks_hidden_siblings_and_keeps_children(db, picker):

    application.add_task(db, "tasks", "Old", status=Status.DONE)
    application.add_task(db, "tasks", "Child", parent_id=1, status=Status.DONE)
    application.add_task(db, "tasks", "Old")
    b = Browser(load_tasks(db, "tasks"), "tasks", db=db, archive=True)
    ui = Picker(b)
    with pytest.raises(ValueError, match="same name"):
        ui.press(Keys.Enter)
    assert not b.history.pending
    ui.save(title="Unique")
    ui.press(Keys.Enter)
    assert b.current.id == 2 and b.parent is None
    ui.press("u")
    assert b.current.title == "Unique" and b.children[1] == [b.tasks[2]]
    ui.press(Keys.ControlR)
    assert ui.flush() and b.current.id == 2
    assert application.get_task(db, 1, 1).status == Status.PENDING
    assert application.get_task(db, 1, 2).status == Status.DONE


def test_edit_keyboard_history_and_single_action_search(run, picker):
    run("add", "First")
    run("add", "Unique")
    picker("it5\ru\x12\x13u/unique\reu update\r\x1b")
    run("edit")
    rows = tasks(run)
    assert rows["First"]["time_spent"] == 5
    assert rows["First"]["status"] == "In Progress"
    assert rows["Unique"]["description"] == "u update"
    picker("u\r")
    run("edit", "-tm", "3")
    assert tasks(run)["Unique"]["time_spent"] == 3


@pytest.mark.parametrize("args", [("-ar",), ("2",)])
def test_archive_and_specific_task_undo_last_reopen(run, picker, args):
    run("add", "Open")
    run("add", "Finished")
    run("edit", "2", "-c")
    picker("\rut9\rq")
    run("edit", *args)
    assert list(tasks(run)) == ["Open"]
    picker("\ru\x12q")
    run("edit", *args)
    assert tasks(run)["Finished"]["time_spent"] == 9
