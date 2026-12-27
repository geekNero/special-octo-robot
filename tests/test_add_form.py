import json
from datetime import date, timedelta

import pytest


def records(run, table="tasks"):
    result = run("list", "-tb", table, "-st", "-pd", "-i", "-c", "--json")
    return {row["title"]: row for row in json.loads(result.output)}


def test_quick_create_prefills_and_literal_keys(run, picker):
    picker("Résumé / n d r b e s L ? café\r")
    run("add", "--today", "-p", "4", "-lb", "lab", "-i")
    task = records(run)["Résumé / n d r b e s L ? café"]
    assert task["deadline"] == date.today().strftime("%d-%m-%Y")
    assert task["priority"] == 4
    assert task["status"] == "In Progress"
    assert task["label"] == "lab"
    assert task["parent_id"] is None


def test_shortcuts_and_popups(run, picker):
    picker("Read\tn book\tdtomorrow\rr5bwork\reLine 1\nLine 2\ri  ??\r")
    run("add")
    task = records(run)["Read book"]
    assert task["status"] == "In Progress"
    assert task["priority"] == 5
    assert task["label"] == "work"
    assert task["description"] == "Line 1\nLine 2"
    assert task["deadline"] == (date.today() + timedelta(days=1)).strftime("%d-%m-%Y")


def test_rapid_entry_resets_fields_and_keeps_destination(run, picker):
    run("lists", "create", "Lab")
    run("add", "Release", "-tb", "Lab")
    run("add", "Write tests", "--parent-id", "1", "-tb", "Lab")
    picker("First\tLLab\rs/wt\reHello\r\x0eSecond\x0eDiscard\x1b")
    run("add", "-p", "3", "--today", "-lb", "work", "-c")
    assert records(run) == {}
    tasks = records(run, "Lab")
    assert set(tasks) == {"Release", "Write tests", "First", "Second"}
    assert tasks["First"]["parent_id"] == tasks["Second"]["parent_id"] == 2
    assert tasks["First"]["description"] == "Hello"
    assert tasks["First"]["status"] == "Completed"
    second = tasks["Second"]
    assert second["status"] == "Pending"
    assert second["priority"] == 0
    assert second["deadline"] is second["description"] is second["label"] is None
    assert "-> tasks" in run("lists").output


def test_change_list_never_reuses_parent_id(run, picker):
    run("add", "Root")
    run("lists", "create", "Other")
    run("add", "Different", "-tb", "Other")
    picker("Draft\tL\x1b[B\r\r")
    run("add", "--parent-id", "1")
    assert records(run, "Other")["Draft"]["parent_id"] is None
    assert "Draft" not in records(run)


def test_browse_parent_and_cancel_new_selection(run, picker):
    run("add", "Release")
    run("add", "Review", "--parent-id", "1")
    picker("\x1b[C\rChild\tsmissing\r\x1b\r")
    run("add", "-st")
    assert records(run)["Child"]["parent_id"] == 2


def test_clear_fields_and_parent(run, picker):
    run("add", "Root")
    picker("Separate\ts\x1b[3~d\rr0ip\r")
    run("add", "--parent-id", "1", "--week", "-p", "4")
    task = records(run)["Separate"]
    assert task["parent_id"] is task["deadline"] is None
    assert task["priority"] == 0 and task["status"] == "Pending"


def test_failed_validation_preserves_draft(run, picker):
    run("add", "Taken")
    picker("\rTaken\td31/02/2026\r\x15+3\rr4\rn again\r")
    run("add")
    tasks = records(run)
    assert set(tasks) == {"Taken", "Taken again"}
    assert tasks["Taken again"]["priority"] == 4
    assert tasks["Taken again"]["deadline"] == (
        date.today() + timedelta(days=3)
    ).strftime("%d-%m-%Y")


@pytest.mark.parametrize(
    "keys", ["\x1b", "Draft\tr5i  \x1b", "Draft\tbtag\rehello\r\x1b"]
)
def test_cancel_does_not_create_anything(run, picker, keys):
    picker(keys)
    run("add")
    assert records(run) == {}


def test_description_and_parent_flags(run, picker):
    run("add", "Parent")
    picker("Notes\rChild\r")
    run("add", "-d", "--parent-id", "1")
    task = records(run)["Child"]
    assert task["parent_id"] == 1 and task["description"] == "Notes"


def test_requires_terminal_and_valid_options(run):
    assert "supply a title" in run("add", code=1).output
    run("add", "-i", "-c", code=2)
    run("add", "-w", "-t", code=2)
    run("add", "-p", "8", code=2)
    run("tasks", code=2)
    assert not records(run)


def test_direct_add_skips_form(run, monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("Direct add opened a terminal form")

    monkeypatch.setattr("app.picker.add_tasks", fail)
    run("add", "Parent")
    run("add", "Child", "--parent-id", "1", "--today")
    run("tasks", "-a", "Legacy")
    assert records(run)["Child"]["parent_id"] == 1


def test_subtask_then_description_and_correct_cancelled_input(run, picker):
    run("add", "Parent")
    picker("Par\rNotes\rChild\td+3\x1b\r")
    run("add", "-st", "-d", "--today")
    child = records(run)["Child"]
    assert child["parent_id"] == 1 and child["description"] == "Notes"
    assert child["deadline"] == date.today().strftime("%d-%m-%Y")


def test_no_matching_parent_never_creates_top_level_task(run, picker):
    picker("\r\x1bDraft\r\x1b\x1b")
    run("add", "-st")
    assert records(run) == {}


def test_parent_must_exist_in_selected_list(run, picker):
    run("add", "Parent")
    run("lists", "create", "Other")
    assert (
        "Task does not exist"
        in run("add", "-tb", "Other", "--parent-id", "1", code=1).output
    )
    assert records(run, "Other") == {}
