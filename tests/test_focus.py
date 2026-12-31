"""Focus is limited to today's open selections, even across lists and reloads."""

import time
from datetime import date, datetime, timedelta

import pytest
from prompt_toolkit.keys import Keys

from app import activity, application, database, focus, sync
from app.focus import SECOND, Focus, FocusBrowser
from app.models import Status
from app.plan import Plan, PlanBrowser


def select(db, title, day=None):
    entity = db.execute("SELECT uuid FROM tasks WHERE title=?", (title,)).fetchone()[0]
    stamp = (
        time.time_ns()
        if day is None
        else int(datetime.combine(day, datetime.min.time()).timestamp()) * SECOND
    )
    with database.write(db):
        activity.set_selected(db, entity, True, stamp)
    return entity


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        elapsed = 0
        start = (
            int(datetime.now().replace(hour=12, minute=0, second=0).timestamp())
            * SECOND
        )

        def time_ns(self):
            return self.start + self.monotonic_ns()

        def monotonic_ns(self):
            return self.elapsed * SECOND

    fake = Clock()
    monkeypatch.setattr(focus, "time", fake)
    return fake


def test_empty_due_done_and_previous_day_are_excluded(db, run, picker):
    today = date.today()
    application.add_task(db, "tasks", "Due", deadline=today)
    application.add_task(db, "tasks", "Old")
    select(db, "Old", today - timedelta(days=1))
    application.add_task(db, "tasks", "Done", status=Status.DONE)
    select(db, "Done")
    assert "devcord plan" in run("focus").output
    assert "whole minutes" in run("focus", "-h").output
    ui = Plan(PlanBrowser(db))
    for i in range(2):
        ui.press("F")
        assert not ui.popup and "unfinished" in ui.notice
        ui.press("down")


def test_real_focus_keys_save_and_discard_multiline_text(db, run, picker):
    application.add_task(db, "tasks", "First", description="Notes")
    select(db, "First")
    picker("fir\r\t\rqs cF\t\tDiscard\x1bq")
    run("focus")
    task = application.get_task(db, 1, 1)
    assert task.description == "Notes\nqs cF"
    assert task.status == Status.PENDING


def test_plan_saves_first_and_returns_after_completion(db, picker, run):
    application.add_task(db, "tasks", "Parent")
    application.add_task(db, "tasks", "Child", parent_id=1)
    picker("aparent\rt10\rF\tProgress\x13cq")
    run("plan")
    task = application.get_task(db, 1, 1)
    assert task.description == "Progress" and task.time_spent == 10
    assert task.status == application.get_task(db, 1, 2).status == Status.DONE


def test_focus_preserves_fraction_per_task_and_adds_external_time(
    db, picker, clock, run
):
    database.change_list(db, "add", "Lab")
    application.add_task(db, "tasks", "First")
    application.add_task(db, "Lab", "Second")
    first = select(db, "First")
    select(db, "Second")
    ui = Focus(FocusBrowser(db), entity=first)
    clock.elapsed = 44
    ui.press(" ")
    clock.elapsed = 200
    ui.press(" ")
    clock.elapsed = 219
    ui.check_sync()
    assert ui.today_minutes == ui.task.time_spent == 1
    clock.elapsed = 251
    ui.press("s")
    ui.query.text = "Lab"
    ui.press(Keys.Enter)
    assert ui.task.title == "Second"
    clock.elapsed = 330
    ui.press("s")
    ui.query.text = "First"
    ui.press(Keys.Enter)
    assert ui.task.uuid == first
    run("task", "-id", "1", "-tm", "7", "-tb", "tasks")
    clock.elapsed = 355
    ui.press(" ")
    assert ui.timer.elapsed == 120 * SECOND
    assert ui.today_minutes == ui.task.time_spent == 9
    assert application.get_task(db, 2, 1).time_spent == 1


def test_failed_minute_retries_once_and_keeps_editor_draft(db, picker, clock):
    sync.enable(db)
    application.add_task(db, "tasks", "First")
    first = select(db, "First")
    ui = Focus(FocusBrowser(db), entity=first)
    ui.press(Keys.Tab)
    ui.editor.text = "Draft"
    db.execute("""CREATE TEMP TRIGGER fail BEFORE UPDATE ON tasks
                  BEGIN SELECT RAISE(ABORT,'blocked'); END""")
    clock.elapsed = 73
    ui.check_sync()
    assert "blocked" in ui.error and ui.timer.pending == 1 and not ui.timer.running
    assert not application.get_task(db, 1, 1).time_spent
    db.execute("DROP TRIGGER fail")
    clock.elapsed = 187
    ui.press(Keys.ControlS)
    ui.check_sync()
    assert ui.timer.pending == 0
    assert ui.today_minutes == ui.task.time_spent == 1
    assert ui.task.description == "Draft"
    assert sum(op["payload"].get("minutes", 0) for op in sync.pending(db)) == 1


def test_late_tick_caps_time_at_midnight_and_requires_new_selection(
    db, picker, clock, monkeypatch
):
    today = date.today()
    yesterday = today - timedelta(days=1)

    class Day(date):
        current = yesterday

        @classmethod
        def today(cls):
            return cls.current

    for module in ("app.focus", "app.picker", "app.undo"):
        monkeypatch.setattr(module + ".date", Day)
    clock.start = (
        int(datetime.combine(today, datetime.min.time()).timestamp()) - 90
    ) * SECOND
    application.add_task(db, "tasks", "Yesterday")
    first = select(db, "Yesterday", yesterday)
    application.add_task(db, "tasks", "New")
    select(db, "New")
    ui = Focus(FocusBrowser(db), entity=first)
    ui.press(Keys.Tab)
    ui.editor.text = "Yesterday's work"
    Day.current = today
    clock.elapsed = 300
    ui.check_sync()
    assert ui.interrupted and not ui.timer.running and ui.timer.elapsed == 90 * SECOND
    assert ui.today_minutes == 0 and ui.task.time_spent == 1
    assert (
        db.execute("SELECT date FROM daily_activity WHERE time_spent=1").fetchone()[0]
        == yesterday.isoformat()
    )
    ui.press(Keys.Tab)
    assert ui.editing and not ui.task.description
    ui.press(Keys.Escape)
    ui.press(" ")
    assert not ui.timer.running
    ui.press("s")
    assert [t.title for t in ui.browser.rows] == ["New"]
    ui.press(Keys.Enter)
    assert ui.task.title == "New" and ui.timer.running and not ui.timer.elapsed


def test_switch_with_real_keys_and_search_by_parent(db, picker, run):
    application.add_task(db, "tasks", "First")
    application.add_task(db, "tasks", "Branch")
    application.add_task(db, "tasks", "Leaf", parent_id=2)
    select(db, "First")
    select(db, "Leaf")
    picker("first\rs\x1b sbranch\r\tOn Leaf\tq")
    run("focus")
    assert not application.get_task(db, 1, 1).description
    assert application.get_task(db, 1, 3).description == "On Leaf"


def test_terminal_interruption_in_plan_flushes_only_time(
    db, picker, clock, monkeypatch
):
    application.add_task(db, "tasks", "Task")
    select(db, "Task")
    plan = Plan(PlanBrowser(db))
    plan.press("F")
    ui = plan.focus_screen
    ui.press(Keys.Tab)
    ui.editor.text = "Draft"
    clock.elapsed = 79

    def disconnect(**kwargs):
        raise EOFError()

    monkeypatch.setattr(plan.app, "run", disconnect)
    plan.run()
    task = application.get_task(db, 1, 1)
    assert task.time_spent == 1 and not task.description


@pytest.mark.parametrize("rows, columns", [(14, 40), (18, 40), (24, 100)])
def test_plan_focus_layout_keeps_timer_editor_and_shortcuts_visible(
    db, picker, monkeypatch, rows, columns
):
    from prompt_toolkit.data_structures import Size
    from rich.cells import cell_len

    application.add_task(db, "tasks", "Parent")
    application.add_task(db, "tasks", "Child", parent_id=1, status=Status.DONE)
    select(db, "Parent")
    plan = Plan(PlanBrowser(db))
    monkeypatch.setattr("app.terminal.get_app", lambda: plan.app)
    monkeypatch.setattr(plan.app.output, "get_size", lambda: Size(rows, columns))
    plan.press("F")
    ui = plan.focus_screen
    lines = "".join(text for _, text in ui.info()).splitlines()
    if columns == 40:
        assert len(lines) + 6 <= ui.height
    for key in ("1/1 subtasks", "Running", "Today", "Lifetime"):
        assert any(key in line for line in lines)
    hints = ui.message()[0][1] + ui.footer()
    for key in ("Space", "Tab", "s Switch", "c Complete", "q Exit"):
        assert key in hints
    assert all(cell_len(line) <= ui.width for line in [*lines, ui.footer()])
    ui.press(Keys.Tab)
    assert cell_len(ui.footer()) <= ui.width
