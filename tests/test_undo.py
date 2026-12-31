"""Interactive edits stay local to the session until a save boundary."""

import json
from contextlib import closing
from datetime import date, timedelta

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import DummyInput
from prompt_toolkit.keys import Keys
from prompt_toolkit.output import DummyOutput

from app import application, database, sync, undo
from app.config import data_paths
from app.kanban import Board, Kanban
from app.models import Status
from app.picker import Browser
from app.terminal import Picker


@pytest.fixture
def hierarchy(db):
    application.add_task(db, "tasks", "Root")
    application.add_task(db, "tasks", "Other")
    application.add_task(db, "tasks", "Done", parent_id=1, status=Status.DONE)
    application.add_task(db, "tasks", "Active", parent_id=1, status=Status.ACTIVE)
    application.add_task(db, "tasks", "Leaf", parent_id=4)
    with db:
        db.execute("UPDATE tasks SET completed_at=1 WHERE id=3")
    with create_app_session(input=DummyInput(), output=DummyOutput()):
        yield


@pytest.fixture
def board(db, hierarchy):
    return Kanban(Board(db, "tasks"))


@pytest.fixture(params=["edit", "kanban"])
def screen(db, hierarchy, request):
    if request.param == "edit":
        return Picker(Browser(undo.load_tasks(db, "tasks"), "tasks", db=db))
    return Kanban(Board(db, "tasks"))


def test_completion_is_one_action_and_restores_exact_state(board, db):
    b = board.browser
    original = b.tasks.copy()
    board.press("c")
    assert len(b.history.pending) == 1
    assert b.progress == {1: (2, 2), 4: (1, 1)}
    assert b.tasks[3].completed_at == 1
    assert b.column == Status.DONE
    assert application.get_task(db, 1, 1).status == Status.PENDING
    assert not db.in_transaction
    board.press("u")
    assert b.tasks == original
    assert b.column == Status.PENDING and b.current.id == 1
    assert b.progress == {1: (1, 2), 4: (0, 1)}
    board.press(Keys.ControlR)
    board.press("p")
    assert b.tasks[4].status == Status.DONE
    board.press("u")
    board.press("u")
    assert b.tasks == original
    assert board.flush()
    assert not b.history.undone


def test_subtree_delete_and_undo_across_levels(board):
    b = board.browser
    board.press("s")
    board.press("x")
    assert "1 subtask" in board.field.text
    board.press("y")
    assert b.current is None and set(b.tasks) == {1, 2, 3}
    assert b.progress == {1: (1, 1)}
    assert b.tasks[1].subtasks == 1
    board.press(Keys.Backspace)
    board.press("u")
    assert b.parent == 1 and b.current.id == 4
    assert b.descendant_count() == 1 and b.tasks[1].subtasks == 2
    board.press(Keys.ControlR)
    board.press(Keys.Backspace)
    board.press("x")
    assert "1 subtask" in board.field.text
    board.press("y")
    assert board.flush()
    assert set(b.tasks) == {2}


def test_invalid_and_unchanged_edits_do_not_consume_undo_or_redo(board):
    b = board.browser
    board.save(title="New")
    board.press("j")
    with pytest.raises(ValueError, match="same name"):
        board.save(title="New")
    assert len(b.history.pending) == 1
    board.press("u")
    board.press("p")
    board.save(minutes=0)
    assert not b.history.pending and b.history.undone
    board.press(Keys.ControlR)
    assert b.current.title == "New"
    board.press("u")
    board.save(minutes=15)
    assert not b.history.undone
    assert b.current.title == "Root" and b.current.time_spent == 15


def test_no_queries_during_edits_one_commit_and_one_reload(screen, db):
    queries = []
    db.set_trace_callback(queries.append)
    for _ in range(10):
        screen.save(minutes=1)
    screen.press("x")
    screen.press("n")
    screen.press("u")
    screen.press(Keys.ControlR)
    assert queries == []
    screen.press(Keys.ControlS)
    assert queries.count("COMMIT") == 1
    assert queries.count(undo.SELECT.replace("?", "1")) == 1
    assert application.get_task(db, 1, 1).time_spent == 10
    assert not screen.browser.history.pending


def test_fake_clock_autosave_preserves_unsubmitted_field(screen, db, monkeypatch):
    now = 0
    monkeypatch.setattr(undo, "monotonic", lambda: now)
    screen.press("i")
    now = 10
    screen.save(priority=4)
    now = 20
    screen.press("n")
    screen.field.text = "Draft"
    screen.tick()
    assert application.get_task(db, 1, 1).status == Status.PENDING
    assert "5s" in screen.context()[0][1]
    now = 25
    screen.tick()
    assert screen.field.text == "Draft" and screen.popup == "n"
    saved = application.get_task(db, 1, 1)
    assert (
        saved.title == "Root" and saved.status == Status.ACTIVE and saved.priority == 4
    )
    screen.press(Keys.Enter)
    screen.press("u")
    assert screen.browser.current.title == "Root"
    assert not screen.browser.history.pending


def test_timer_caps_continuous_edits_and_preserves_search(screen, db, monkeypatch):
    now = 0
    monkeypatch.setattr(undo, "monotonic", lambda: now)
    for now in range(0, 300, 10):
        screen.save(minutes=1)
    screen.begin_search("Other")
    now = 300
    screen.tick()
    assert application.get_task(db, 1, 1).time_spent == 30
    assert screen.searching and screen.browser.current.title == "Other"
    screen.cancel()
    assert screen.browser.current.title == "Root"


def test_task_creation_is_atomic_with_edits_even_across_lists(board, db):
    database.change_list(db, "add", "Lab")
    application.add_task(db, "Lab", "Duplicate")
    board.press("i")
    board.press("a")
    form = board.form
    form.select("L")
    form.choices.move(1)
    form.choose(Keys.Enter)
    form.title.text = "Duplicate"
    with pytest.raises(ValueError, match="same name"):
        form.create(True)
    assert form.title.text == "Duplicate" and board.browser.history.pending
    assert application.get_task(db, 1, 1).status == Status.PENDING
    form.title.text = "New"
    form.create(True)
    assert not board.browser.history.pending
    assert application.get_task(db, 1, 1).status == Status.ACTIVE
    assert application.get_task(db, 2, 2).title == "New"
    form.cancel()
    board.press("u")
    assert board.browser.current.status == Status.ACTIVE


def test_add_uses_pending_parent_and_cancel_preserves_undo(board):
    board.save(title="Renamed")
    board.press("A")
    assert board.form.parent == "Renamed"
    board.form.cancel()
    board.press("x")
    board.press("y")
    board.press("a")
    board.form.select("s")
    assert [t.title for t in board.form.choices.rows] == ["Other"]
    board.form.close_popup()
    board.form.cancel()
    board.press("u")
    assert board.browser.current.title == "Renamed"


@pytest.mark.parametrize("command", ["edit", "kanban"])
def test_save_error_rolls_back_whole_batch_and_allows_retry(
    db, picker, monkeypatch, run, command
):
    application.add_task(db, "tasks", "One")
    sync.enable(db)
    db.execute("""CREATE TRIGGER reject BEFORE UPDATE ON tasks WHEN new.priority=3
        BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
    pending = []
    original = Picker.flush

    def flush(ui):
        result = original(ui)
        if not result:
            pending.append(len(ui.browser.history.pending))
            assert "interrupted" in ui.notice
            assert not sync.pending(db)
            assert application.get_task(db, 1, 1).status == Status.PENDING
        return result

    monkeypatch.setattr(Picker, "flush", flush)
    picker("ir3quq")
    run(command)
    assert pending == [2]
    assert [op["kind"] for op in sync.pending(db)] == ["task.status"]


@pytest.mark.parametrize("conflict", ["title", "child", "deleted"])
def test_another_terminal_cannot_lose_changes(board, db, conflict):
    board.save(priority=4)
    board.press("x")
    board.press("y")
    with closing(database.connect(*data_paths())[0]) as other:
        if conflict == "child":
            application.add_task(other, "tasks", "Extra", parent_id=4)
        elif conflict == "title":
            application.edit_task(other, "tasks", 5, title="Changed")
        else:
            application.edit_task(other, "tasks", 4, delete=True)
    assert not board.flush()
    assert "changed" in board.notice
    assert len(board.browser.history.pending) == 2
    assert application.get_task(db, 1, 1).priority == 0
    board.press("u")
    assert board.flush()
    assert application.get_task(db, 1, 1).priority == 4


@pytest.mark.parametrize("end", ["q", "\x1b", "\x03"])
def test_real_keybindings_undo_redo_save_and_exit(run, picker, end):
    run("add", "First")
    run("add", "Second")
    picker("xyu\x12uLu\x12\x13un update\r" + end)
    run("kanban")
    assert application_status(run) == [
        ("First update", "In Progress"),
        ("Second", "Pending"),
    ]


def application_status(run):
    return [(r["title"], r["status"]) for r in json.loads(run("list", "--json").output)]


def test_undo_last_card_and_switch_boundary(run, picker):
    run("add", "Only")
    run("lists", "create", "Lab")
    picker("xyuL\tLab\r\ttasks\ruq")
    run("kanban")
    assert application_status(run) == [("Only", "In Progress")]


def test_accepted_changes_match_reloaded_data(board):
    b = board.browser
    board.save(deadline=date.today() + timedelta(days=1))
    board.save(description="Description")
    board.save(label="work")
    board.save(priority=5)
    board.save(minutes=80)
    board.save(minutes=-30)
    board.save(clear_deadline=True)
    board.save(status=Status.DONE)
    before = b.tasks.copy()
    assert board.flush() and before == b.tasks
