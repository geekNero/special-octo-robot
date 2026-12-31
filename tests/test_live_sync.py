"""Incoming operations while an interactive command is still running."""

import asyncio
from contextlib import closing

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import DummyInput, create_pipe_input
from prompt_toolkit.keys import Keys
from prompt_toolkit.output import DummyOutput

from app import application, database, journal, sync
from app.add_form import AddForm, Draft
from app.config import data_paths
from app.kanban import Board, Kanban
from app.models import Status
from app.picker import Browser, load_tasks
from app.terminal import Picker


@pytest.fixture
def devices(db, tmp_path):
    application.add_task(db, "tasks", "First")
    application.add_task(db, "tasks", "Second")
    application.add_task(db, "tasks", "Child", parent_id=1)
    database.change_list(db, "add", "Lab")
    application.add_task(db, "Lab", "Experiment")
    peer, _ = database.connect(tmp_path / "peer.db", tmp_path / "peer.json")
    listener, _ = database.connect(*data_paths())
    with (
        closing(peer),
        closing(listener),
        create_app_session(input=DummyInput(), output=DummyOutput()),
    ):
        db.backup(peer)
        sync.enable(peer)
        sync.enable(db)
        yield peer, listener


def receive(devices):
    peer, listener = devices
    return sync.replay(listener, sync.pending(peer))


def editor(db):
    return Picker(Browser(load_tasks(db, "tasks"), "tasks", db=db))


def board(db):
    return Kanban(Board(db, "tasks"))


def test_idle_board_follows_remote_card_without_a_keypress(db, devices, monkeypatch):
    peer, _ = devices
    ui = Kanban(Board(db, "tasks"))
    monkeypatch.setattr("app.terminal.REFRESH_INTERVAL", 0.01)

    async def incoming():
        await asyncio.sleep(0.01)
        application.edit_task(peer, "tasks", 1, status=Status.ACTIVE, minutes=15)
        receive(devices)

    def start():
        ui.app.create_background_task(incoming())
        asyncio.get_running_loop().call_later(2, lambda: ui.app.exit(result="timeout"))

    def rendered(app):
        if ui.browser.column == Status.ACTIVE and not app.is_done:
            app.exit(result=ui.browser.current)

    with create_pipe_input() as pipe:
        ui.app.input = pipe
        ui.app.pre_run_callables.append(start)
        ui.app.after_render += rendered
        task = ui.run()
    assert task != "timeout"
    assert task.id == 1 and task.time_spent == 15
    assert not db.in_transaction
    assert not sync.pending(db)


def test_search_restores_valid_level_after_remote_deletion(db, devices):
    peer, _ = devices
    ui = editor(db)
    ui.press("l")
    ui.begin_search("se")
    application.edit_task(peer, "tasks", 1, delete=True)
    application.add_task(peer, "tasks", "Seven", priority=5)
    receive(devices)
    assert ui.check_sync()
    assert ui.search.text == "se" and len(ui.browser.rows) == 2
    assert ui.browser.current.title == "Second"
    ui.cancel()
    assert ui.browser.parent is None and ui.browser.current
    assert not ui.check_sync()


def test_edit_dialog_only_invalidated_by_relevant_change(db, devices):
    peer, listener = devices
    ui = editor(db)
    ui.press("n")
    ui.field.text = "Unfinished"
    with listener:
        journal.put(listener, "last_sync", "123")
    application.edit_task(db, "tasks", 2, minutes=9)
    sync.acknowledge(db, sync.pending(db))
    assert not ui.check_sync()
    application.add_task(peer, "Lab", "Elsewhere")
    receive(devices)
    assert ui.check_sync()
    assert ui.popup == "n" and ui.field.text == "Unfinished"
    application.edit_task(peer, "tasks", 1, title="New name")
    receive(devices)
    assert ui.check_sync() and ui.popup == "sync"
    ui.press("c")
    ui.press(Keys.Enter)
    assert ui.popup is None
    assert ui.browser.current.title == "New name"
    assert not sync.pending(db)
    ui.press(" ")
    application.edit_task(peer, "tasks", 1, description="Updated")
    receive(devices)
    assert ui.check_sync() and "Updated" in ui.field.text


def test_remote_delete_cancels_confirmation_and_clamps_board(db, devices):
    peer, _ = devices
    ui = Kanban(Board(db, "tasks"))
    ui.press("s")
    ui.press("x")
    application.edit_task(peer, "tasks", 1, delete=True)
    receive(devices)
    assert ui.check_sync() and ui.popup == "sync"
    ui.press("y")
    assert ui.browser.parent is None
    assert ui.browser.current.title == "Second"
    assert not sync.pending(db)


def test_nested_form_tracks_renames_and_removed_parent(db, devices):
    peer, _ = devices
    ui = Kanban(Board(db, "tasks"))
    ui.press("A")
    form = ui.form
    form.title.text = "New child"
    form.press(Keys.Tab)
    form.press("s")
    form.query.text = "Revised"
    database.change_list(peer, "rename", "tasks", "Work")
    application.edit_task(peer, "Work", 1, title="Revised")
    receive(devices)
    assert ui.check_sync()
    assert form.table == ui.browser.table == "Work"
    assert form.parent == form.choices.current.title == "Revised"
    form.press(Keys.Enter)
    application.edit_task(peer, "Work", 1, delete=True)
    receive(devices)
    assert ui.check_sync()
    assert form.popup == "sync" and form.draft.parent_id is None
    assert form.title.text == "New child"
    form.press(Keys.Enter)
    form.press("s")
    form.press(Keys.Enter)
    form.press(Keys.Enter)
    assert ui.browser.current.title == "New child"
    assert ui.browser.parent == 2


def test_list_picker_refreshes_and_tracks_identity_on_replacement(db, devices):
    peer, _ = devices
    ui = AddForm(db, "Lab", Draft(parent_id=1))
    ui.title.text = "Study"
    ui.press(Keys.Tab)
    ui.press("L")
    ui.query.text = "Tests"
    database.change_list(peer, "add", "Tests")
    receive(devices)
    assert ui.check_sync() and ui.choices.current.title == "Tests"
    database.change_list(peer, "delete", "Lab")
    database.change_list(peer, "add", "Lab")
    receive(devices)
    assert ui.check_sync()
    assert ui.table == "tasks" and ui.draft.parent_id is None
    assert ui.popup == "sync" and ui.title.text == "Study"
    assert not sync.pending(db)


def test_deleted_board_list_with_same_task_id_cannot_retarget_edit(db, devices):
    peer, _ = devices
    ui = Kanban(Board(db, "Lab"))
    ui.press("n")
    database.change_list(peer, "delete", "Lab")
    receive(devices)
    assert ui.check_sync()
    assert ui.browser.table == "tasks" and ui.popup == "sync"
    ui.press(Keys.Enter)
    assert ui.browser.current.title == "First"
    assert not sync.pending(db)


def test_remote_commit_between_key_and_write_rejects_stale_action(db, devices):
    peer, _ = devices
    ui = editor(db)
    form = AddForm(db, "tasks", Draft(parent_id=1))
    form.title.text = "Not yet"
    ui.save(title="Stale")
    assert application.get_task(db, 1, 1).title == "First"
    application.edit_task(peer, "tasks", 1, title="Remote")
    receive(devices)
    assert not ui.flush()
    assert "Discarded 1 unsaved change" in ui.notice
    assert ui.browser.current.title == "Remote"
    assert not ui.browser.history.pending
    with pytest.raises(database.RemoteChange):
        form.create(False)
    assert not sync.pending(db) and not db.in_transaction
    assert receive(devices) == 0 and not ui.check_sync()


def test_interrupted_typing_is_not_a_shortcut_on_the_next_task(
    db, devices, monkeypatch
):
    peer, _ = devices
    ui = editor(db)
    monkeypatch.setattr("app.terminal.REFRESH_INTERVAL", 0.01)
    stages = []

    def rendered(app):
        if app.is_done:
            return
        if not stages and ui.popup == "n":
            stages.append("input")
            application.edit_task(peer, "tasks", 1, delete=True)
            receive(devices)
        elif stages == ["input"] and ui.popup == "sync":
            stages.append("reloaded")
            # Remaining text includes status and delete shortcuts. Enter only
            # dismisses the notice. Then use a real time edit to verify focus.
            pipe.send_text("icxy\rt12\rq")

    def start():
        asyncio.get_running_loop().call_later(2, lambda: ui.app.exit(result="timeout"))

    with create_pipe_input() as pipe:
        ui.app.input = pipe
        ui.app.pre_run_callables.append(start)
        ui.app.after_render += rendered
        pipe.send_text("nDraft")
        assert ui.run() is None
    assert stages == ["input", "reloaded"]
    assert ui.browser.current.title == "Second"
    assert ui.browser.current.time_spent == 12
    assert [op["kind"] for op in sync.pending(db)] == ["task.time_adjust"]


def test_single_action_picker_updates_before_selection(db, devices):
    peer, _ = devices
    ui = Picker(Browser(load_tasks(db, "tasks"), "tasks", db=db), editing=False)
    ui.begin_search("First")
    database.change_list(peer, "rename", "tasks", "Home")
    application.edit_task(peer, "Home", 1, status=Status.DONE)
    application.add_task(peer, "Home", "First aid")
    receive(devices)
    assert ui.check_sync() and ui.popup == "sync"
    ui.press(Keys.Enter)
    assert ui.browser.table == "Home"
    assert ui.browser.current.title == "First aid"
    assert not ui.popup and ui.searching


@pytest.mark.parametrize("on_save", [False, True])
@pytest.mark.parametrize("screen", [board, editor])
def test_sync_discards_only_unsaved_actions_even_at_commit(
    db, devices, on_save, screen
):
    peer, listener = devices
    ui = screen(db)
    ui.press("i")
    ui.save(title="Temporary")
    ui.press("u")
    with listener:
        journal.put(listener, "last_sync", "1234")
    assert not ui.check_sync()
    assert ui.browser.history.pending and ui.browser.history.undone
    application.edit_task(peer, "tasks", 1, title="Remote")
    assert receive(devices) == 1
    if on_save:
        assert not ui.flush()
    else:
        assert ui.check_sync()
    assert not ui.browser.history.pending and not ui.browser.history.undone
    assert "Discarded 1 unsaved change" in ui.notice
    ui.press(Keys.ControlR)
    assert ui.browser.current.title == "Remote"
    assert ui.browser.current.status == Status.PENDING
    assert not sync.pending(db)


@pytest.mark.parametrize("screen", [board, editor])
def test_undo_has_no_sync_side_effects_and_commit_preserves_time(
    db, devices, monkeypatch, screen
):
    peer, _ = devices
    ui = screen(db)
    stamp = 1_800_000_000_000_000_000
    monkeypatch.setattr("app.undo.time_ns", lambda: stamp)
    ui.press("x")
    ui.press("y")
    ui.press("u")
    ui.press("c")
    ui.save(minutes=30)
    ui.press("u")
    assert sync.pending(db) == []
    assert ui.flush()
    ops = sync.pending(db)
    assert [op["sequence"] for op in ops] == [1, 2]
    assert [op["created_at"] for op in ops] == [stamp, stamp + 1]
    assert all(op["kind"] == "task.status" for op in ops)
    assert all(op["payload"]["after"]["completed_at"] == stamp // 10**9 for op in ops)
    assert sync.replay(peer, ops) == 2 and sync.replay(peer, ops) == 0
    assert Board(peer, "tasks").tasks == ui.browser.all


@pytest.mark.parametrize("screen", [board, editor])
def test_autosaves_without_keypress_or_listener(db, monkeypatch, screen):
    application.add_task(db, "tasks", "Local")
    monkeypatch.setattr("app.undo.IDLE_SECONDS", 0.01)
    with create_app_session(input=DummyInput(), output=DummyOutput()):
        ui = screen(db)

        def start():
            asyncio.get_running_loop().call_later(
                4, lambda: ui.app.exit(result="timeout")
            )

        def rendered(app):
            if not app.is_done and ui.notice.startswith("Saved "):
                app.exit(result="saved")

        with create_pipe_input() as pipe:
            ui.app.input = pipe
            ui.app.pre_run_callables.append(start)
            ui.app.after_render += rendered
            pipe.send_text("i")
            assert ui.run() == "saved"
        assert application.get_task(db, 1, 1).status == Status.ACTIVE


def test_plan_remote_changes_refresh_cross_list_picker(db, devices):
    from app.plan import Plan, PlanBrowser

    peer, _ = devices
    ui = Plan(PlanBrowser(db))
    ui.press("a")
    ui.search.text = "experiment"
    ui.press(Keys.Enter)
    assert ui.browser.current.table_name == "Lab"
    ui.press("a")
    ui.search.text = "fi"
    assert ui.browser.current.title == "First"
    application.edit_task(peer, "tasks", 1, delete=True)
    application.add_task(peer, "Lab", "Finally")
    receive(devices)
    assert ui.check_sync()
    assert ui.popup == "sync" and ui.browser.adding
    assert "Discarded 1 unsaved change" in ui.notice
    ui.press(Keys.Enter)
    assert ui.search.text == "fi" and ui.browser.current.title == "Finally"
    assert not ui.browser.history.pending
    ui.press(Keys.Enter)
    assert ui.flush()
    assert [op["payload"] for op in sync.pending(db)] == [
        {"minutes": 0, "plan_selected": True}
    ]
    database.change_list(peer, "delete", "Lab")
    receive(devices)
    assert ui.check_sync() and not ui.browser.rows
    assert database.current_list(db) == "tasks"


def plan_on_peer(devices):
    import time

    from app import activity

    peer, _ = devices
    with database.write(peer):
        for row in peer.execute(
            "SELECT uuid FROM tasks WHERE title IN ('First','Second')"
        ):
            activity.set_selected(peer, row[0], True, time.time_ns())
    receive(devices)


@pytest.mark.parametrize("change", ["remove", "complete", "delete"])
def test_focus_never_retargets_running_timer_or_draft(db, devices, change):
    import time

    from app import activity
    from app.focus import MINUTE
    from app.plan import Plan, PlanBrowser

    plan_on_peer(devices)
    peer, _ = devices
    plan = Plan(PlanBrowser(db))
    plan.press("F")
    ui = plan.focus_screen
    assert ui.task.title == "First"
    ui.press(Keys.Tab)
    ui.editor.text = "Draft"
    ui.timer.elapsed = MINUTE
    if change == "remove":
        with database.write(peer):
            activity.set_selected(peer, ui.task.uuid, False, time.time_ns())
    elif change == "complete":
        application.edit_task(peer, "tasks", 1, status=Status.DONE)
    else:
        application.edit_task(peer, "tasks", 1, delete=True)
    receive(devices)
    plan.check_sync()
    assert ui.interrupted and not ui.timer.running and ui.task.title == "First"
    assert ui.editor.text == "Draft" and ui.editing
    ui.press(Keys.ControlS)
    assert ui.editing
    ui.press(Keys.Escape)
    ui.press("s")
    ui.press(Keys.Enter)
    assert ui.task.title == "Second" and not ui.editor.text and not ui.task.time_spent
    ui.press("q")
    assert not plan.popup and plan.browser.current.title == "Second"
    if change != "delete":
        assert application.get_task(db, 1, 1).time_spent == 1
        assert not application.get_task(db, 1, 1).description


def test_focus_protects_concurrent_description_and_syncs_edits(db, devices):
    from app.focus import Focus, FocusBrowser

    plan_on_peer(devices)
    peer, _ = devices
    ui = Focus(FocusBrowser(db))
    ui.press(Keys.Enter)
    ui.press(Keys.Tab)
    ui.editor.text = "Local"
    application.edit_task(peer, "tasks", 1, description="Remote", minutes=5)
    receive(devices)
    ui.check_sync()
    assert ui.task.time_spent == 5 and ui.editor.text == "Local"
    ui.press(Keys.Tab)
    assert ui.editing and "changed" in ui.error
    assert application.get_task(db, 1, 1).description == "Remote"
    ui.press(Keys.Escape)
    assert ui.editor.text == "Remote"
    ui.press(Keys.Tab)
    ui.editor.text += "\nLocal"
    ui.press(Keys.Tab)
    sync.replay(peer, sync.pending(db))
    assert application.get_task(peer, 1, 1).description == "Remote\nLocal"


def test_focus_review_required_when_highlighted_task_disappears(db, devices):
    from app.focus import Focus, FocusBrowser

    plan_on_peer(devices)
    ui = Focus(FocusBrowser(db))
    application.edit_task(devices[0], "tasks", 1, delete=True)
    receive(devices)
    ui.check_sync()
    ui.press(Keys.Enter)
    assert ui.choosing and ui.timer is None
    ui.press(Keys.Enter)
    assert ui.task.title == "Second"


def test_stats_follows_task_across_sync_reordering_and_deletion(db, devices):
    from app.stats import Stats

    peer, listener = devices
    application.edit_task(peer, "tasks", 1, minutes=15)
    receive(devices)
    ui = Stats(db)
    ui.press(Keys.Enter)
    application.edit_task(peer, "tasks", 2, minutes=20, status=Status.DONE)
    receive(devices)
    receive(devices)
    ui.check_sync()
    assert (ui.week.minutes, ui.week.completed) == (35, 1)
    assert ui.day.entries[ui.task_index].title == "First"
    application.edit_task(peer, "tasks", 1, delete=True)
    receive(devices)
    ui.check_sync()
    assert ui.day.entries[ui.task_index].title is None and ui.day.minutes == 35
    assert not sync.pending(db)
    application.edit_task(listener, "tasks", 2, minutes=1)
    ui.check_sync()
    assert ui.day.minutes == 36
