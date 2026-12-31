"""Plan uses one edit history across lists and one selection per task and day."""

from datetime import date, datetime, timedelta

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.keys import Keys
from rich.cells import cell_len

from app import activity, application, database, sync
from app.models import Status
from app.plan import DONE, DUE, TODAY, Plan, PlanBrowser, plan_row


def selected(db, day=None):
    return activity.selected_tasks(db, day or date.today())


def choose(ui, query):
    ui.press("a")
    ui.search.text = query
    task = ui.browser.current
    assert task
    ui.press(Keys.Enter)
    assert ui.browser.current.uuid == task.uuid
    return task.uuid


def test_plan_help_and_offline_empty_state(db, picker, run):
    assert "all task lists" in run("plan", "--help").output
    ui = Plan(PlanBrowser(db))
    assert "Press a" in "".join(text for _, text in ui.rows())
    picker("a\x1b?\x1bq")
    run("plan")
    assert not selected(db)


def test_requires_terminal(run):
    assert "requires a terminal" in run("plan", code=1).output


def test_plan_real_keys_do_not_switch_list_or_modify_deadline(db, picker, run):
    run("add", "Same")
    run("lists", "create", "Lab")
    run("add", "Same", "-tb", "Lab")
    picker("alab\rt15\rin Revised\r\x13ueT\x1bq")
    run("plan")
    assert database.current_list(db) == "tasks"
    assert application.get_task(db, 1, 1).title == "Same"
    task = application.get_task(db, 2, 1)
    assert task.title == "Same Revised" and task.time_spent == 15
    assert task.status == Status.ACTIVE and task.deadline is None
    assert len(selected(db)) == 1


def test_cross_list_hierarchy_undo_and_atomic_edits(db, picker):
    database.change_list(db, "add", "Lab")
    for table in ("tasks", "Lab"):
        application.add_task(db, table, "Parent")
        application.add_task(db, table, "Leaf", parent_id=1)
    ui = Plan(PlanBrowser(db))
    b = ui.browser
    first = choose(ui, "Leaf  tasks")
    assert b.path(b.current) == "tasks › Parent"
    ui.save(minutes=7)
    other = choose(ui, "Parent  Lab")
    ui.save(title="Leaf")
    ui.press("c")
    assert len(b.groups[DONE]) == 2
    assert b.progress[other] == (1, 1)
    assert b.all[first].status == Status.PENDING
    ui.press("u")
    assert b.progress[other] == (0, 1)
    ui.press(Keys.ControlR)
    assert not selected(db)
    assert ui.flush()
    assert selected(db) == {first, other}
    assert application.get_task(db, 1, 2).time_spent == 7
    assert application.get_task(db, 2, 2).status == Status.DONE
    assert application.get_task(db, 1, 1).status == Status.PENDING
    assert application.get_task(db, 2, 1).title == "Leaf"


def test_selection_history_removal_deletion_and_search(db, picker):
    sync.enable(db)
    application.add_task(db, "tasks", "Only")
    ui = Plan(PlanBrowser(db))
    b = ui.browser
    entity = choose(ui, "only")
    ui.press("u")
    assert not b.rows
    ui.press(Keys.ControlR)
    assert b.current.uuid == entity
    ui.press("T")
    assert not b.rows
    ui.press("u")
    ui.press("x")
    ui.press("y")
    assert not b.all
    ui.press("u")
    ui.begin_search("only")
    assert ui.flush()
    assert b.current.uuid == entity and ui.searching
    ui.cancel()
    ui.press("T")
    assert ui.flush()
    assert not selected(db) and application.get_task(db, 1, 1).title == "Only"
    assert [op["payload"]["plan_selected"] for op in sync.pending(db)[1:]] == [
        True,
        False,
    ]


def test_today_groups_are_distinct_and_views_fit(db, picker):
    today = date.today()
    application.add_task(db, "tasks", "Today", deadline=today)
    application.add_task(db, "tasks", "Old", deadline=today - timedelta(days=1))
    application.add_task(db, "tasks", "Finished", status=Status.DONE, deadline=today)
    application.add_task(db, "tasks", "Tomorrow", deadline=today + timedelta(days=1))
    ui = Plan(PlanBrowser(db))
    b = ui.browser
    assert [t.title for t in b.rows] == ["Today", "Finished"]
    assert not b.groups[TODAY] and b.groups[DUE] and b.groups[DONE]
    ui.press("T")
    assert len(b.rows) == 2 and b.groups[TODAY] and not b.groups[DUE]
    ui.press("c")
    assert len(b.groups[DONE]) == 2 and not b.groups[TODAY]
    ui.press(Keys.Enter)
    assert b.current.title == "Today" and b.current.selected
    choose(ui, "old")
    ui.press(" ")
    assert "tasks › Old" in ui.field.text
    ui.press(" ")
    for width in (12, 20, 36, 56, 72, 100):
        for t in b.rows:
            text = "".join(s for _, s in plan_row(b, t, width))
            assert cell_len(text) == width and t.uuid not in text


def test_local_conflict_keeps_whole_plan_batch(db, picker):
    database.change_list(db, "add", "Lab")
    application.add_task(db, "tasks", "First")
    application.add_task(db, "Lab", "Second")
    ui = Plan(PlanBrowser(db))
    choose(ui, "First")
    ui.save(minutes=2)
    choose(ui, "Second")
    database.change_list(db, "delete", "Lab")
    database.change_list(db, "add", "Lab")
    application.add_task(db, "Lab", "Replacement")
    assert not ui.flush()
    assert not selected(db) and application.get_task(db, 1, 1).time_spent == 0
    ui.press("u")
    assert ui.flush()
    assert len(selected(db)) == 1


def test_midnight_saves_original_day_and_resets_view(db, picker, monkeypatch):
    today = date.today()
    yesterday = today - timedelta(days=1)

    class Calendar(date):
        @classmethod
        def today(cls):
            return yesterday

    monkeypatch.setattr("app.plan.date", Calendar)
    monkeypatch.setattr("app.picker.date", Calendar)
    monkeypatch.setattr("app.terminal.date", Calendar)
    monkeypatch.setattr("app.undo.date", Calendar)
    stamp = int(datetime.combine(today, datetime.min.time()).timestamp()) * 10**9
    monkeypatch.setattr("app.undo.time_ns", lambda: stamp - 1)
    application.add_task(db, "tasks", "Previous")
    application.add_task(db, "tasks", "New", deadline=today)
    ui = Plan(PlanBrowser(db))
    entity = choose(ui, "previous")
    monkeypatch.setattr(Calendar, "today", lambda: today)
    assert ui.check_sync()
    assert selected(db, yesterday) == {entity}
    assert not selected(db)
    assert [t.title for t in ui.browser.rows] == ["New"]
    assert not ui.browser.history.pending and not ui.browser.history.undone
    assert choose(ui, "Previous") == entity


@pytest.mark.parametrize("command", ["edit", "kanban"])
def test_plan_shortcut_only_while_browsing(db, picker, run, command):
    run("add", "Target")
    picker("/T\rnTest\rTu\x12\x13uq")
    run(command)
    ui = Plan(PlanBrowser(db))
    assert ui.browser.current.title == "TargetTest"
    assert len(selected(db)) == 1
    picker("Tuq")
    run(command)
    assert len(selected(db)) == 1
    picker("Tq")
    run(command)
    assert not selected(db)
    picker("T\r")
    run("edit", "-tm", "5")
    assert not selected(db)
    assert application.get_task(db, 1, 1).time_spent == 5


@pytest.mark.parametrize("key", ["a", "/"])
def test_picker_separates_title_and_path_and_highlights_matches(
    db, picker, monkeypatch, key
):
    title = "Review changes to the sync listener"
    application.add_task(db, "tasks", "Release")
    application.add_task(
        db, "tasks", title, parent_id=1, priority=4, deadline=date.today()
    )
    application.edit_task(db, "tasks", 2, minutes=75)
    ui = Plan(PlanBrowser(db))
    monkeypatch.setattr(ui.app.output, "get_size", lambda: Size(rows=14, columns=48))
    original = ui.rows()
    ui.press(key)
    ui.search.text = "tasks › release"
    fragments = ui.rows()
    first, second = "".join(text for _, text in fragments).splitlines()
    assert title in first and first.endswith("P4 ")
    assert "tasks › Release" in second and "Today  ·  1h 15m" in second
    highlights = "".join(text for style, text in fragments if "class:match" in style)
    assert highlights == "tasks › Release"
    assert cell_len(first) == cell_len(second) == 48
    ui.search.text = "review"
    assert (
        "".join(text for style, text in ui.rows() if "class:match" in style) == "Review"
    )
    ui.cancel()
    assert ui.rows() == original


@pytest.mark.parametrize("key", ["a", "/"])
def test_picker_scroll_and_resize_keep_selected_result_visible(
    db, picker, monkeypatch, key
):
    for i in range(12):
        application.add_task(
            db, "tasks", f"Item {i:02d} 長いタスク名", deadline=date.today()
        )
    ui = Plan(PlanBrowser(db))
    assert "─" not in "".join(text for _, text in ui.rows())
    ui.press(key)
    for height, width, lines_per_task, count in [
        (11, 36, 2, 2),
        (9, 48, 1, 3),
        (14, 80, 2, 3),
        (12, 48, 2, 3),
        (5, 48, 1, 1),
    ]:
        monkeypatch.setattr(
            ui.app.output, "get_size", lambda: Size(rows=height, columns=width)
        )
        for _ in range(12):
            ui.press("down")
            rendered = "".join(text for _, text in ui.rows()).splitlines()
            stride = lines_per_task + 1
            assert len(rendered) == count * stride - 1 <= height - 4
            assert all(cell_len(line) == width for line in rendered)
            assert [i for i, line in enumerate(rendered) if "─" in line] == [
                i * stride - 1 for i in range(1, count)
            ]
            assert any(ui.browser.current.title in line for line in rendered[::stride])
    ui.press("up")
    ui.press(Keys.Enter)
    assert ui.browser.current.title.startswith("Item 11")
