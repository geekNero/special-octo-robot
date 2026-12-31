"""Statistics use the local activity window, never lifetime task totals."""

import time
from datetime import date, datetime, timedelta

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.keys import Keys
from rich.cells import cell_len

from app import activity, application, database, stats, sync
from app.models import Status
from app.stats import Stats, bar, read_week


def stamp(day):
    noon = datetime.combine(day, datetime.min.time()).replace(hour=12)
    return int(noon.timestamp()) * 10**9


@pytest.fixture
def calendar(monkeypatch):
    class Calendar(date):
        current = date(2026, 1, 3)

        @classmethod
        def today(cls):
            return cls.current

    monkeypatch.setattr(activity, "date", Calendar)
    monkeypatch.setattr(stats, "date", Calendar)
    monkeypatch.setattr(time, "time_ns", lambda: stamp(Calendar.today()))
    return Calendar


def plain(fragments):
    return "".join(value for _, value in fragments)


def test_empty_week_includes_every_date_even_across_year_boundary(db, picker, calendar):
    today = calendar.today()
    application.add_task(db, "tasks", "Plan only")
    with database.write(db):
        entity = db.execute("SELECT uuid FROM tasks").fetchone()[0]
        activity.set_selected(db, entity, True, stamp(today))
    db.execute("PRAGMA query_only=ON")
    ui = Stats(db)
    assert [d.date for d in ui.week.days] == [
        today - timedelta(days=i) for i in range(7)
    ]
    assert (ui.week.minutes, ui.week.completed, ui.week.by_list) == (0, 0, [])
    rows = plain(ui.rows())
    assert "No activity" in rows and "Plan only" not in rows
    assert "━" not in rows and rows.count("0m") == 7
    ui.press(Keys.Up)
    assert ui.day.date == date(2025, 12, 28)
    ui.press(Keys.Enter)
    assert ui.details and "No activity" in plain(ui.rows())
    ui.press(Keys.Escape)
    ui.press(Keys.Down)
    assert not ui.details and ui.day.date == today


@pytest.mark.parametrize(
    "minutes,peak,filled",
    [(0, 0, 0), (-30, 0, 0), (1, 1000, 1), (15, 30, 5), (30, 30, 10)],
)
def test_bars_show_positive_time_relative_to_longest_day(minutes, peak, filled):
    assert bar(minutes, peak, 10) == ("━" * filled, "─" * (10 - filled))


def test_task_completion_is_per_day_and_signed_minutes_are_preserved(
    db, picker, calendar
):
    today = calendar.today()
    yesterday = today - timedelta(days=1)
    application.add_task(db, "tasks", "Parent")
    application.add_task(db, "tasks", "Child", parent_id=1)
    application.edit_task(
        db, "tasks", 1, minutes=63, status=Status.DONE, action_ns=stamp(yesterday)
    )
    application.edit_task(db, "tasks", 1, status=Status.PENDING)
    application.edit_task(db, "tasks", 1, status=Status.DONE)
    application.edit_task(db, "tasks", 1, status=Status.DONE)
    application.edit_task(db, "tasks", 1, status=Status.PENDING, minutes=-4)
    application.edit_task(db, "tasks", 1, title="Updated")
    ui = Stats(db)
    assert (ui.week.minutes, ui.week.completed) == (59, 2)
    assert ui.week.by_list == [("tasks", 59)]
    assert (ui.day.minutes, ui.day.completed) == (-4, 0)
    assert "-4m" in plain(ui.rows()).splitlines()[0]
    ui.press(Keys.Down)
    ui.press(Keys.Enter)
    assert ui.day.date == yesterday
    assert (ui.day.minutes, ui.day.completed) == (63, 2)
    rows = plain(ui.rows())
    assert "tasks › Updated" in rows and rows.count("✓ Completed") == 2
    assert "1h 3m" in rows and "0m" in rows
    assert not activity.selected_tasks(db, today)


def test_cross_list_ids_renames_and_deletions_keep_daily_contributions(
    db, picker, calendar
):
    database.change_list(db, "add", "Lab")
    for name, minutes in (("tasks", 11), ("Lab", 21)):
        application.add_task(db, name, "Same")
        application.edit_task(db, name, 1, minutes=minutes, status=Status.DONE)
    database.change_list(db, "rename", "Lab", "Research")
    week = read_week(db, calendar.today())
    assert week.by_list == [("Research", 21), ("tasks", 11)]
    assert len({e.uuid for e in week.days[0].entries}) == 2
    database.change_list(db, "delete", "Research")
    database.change_list(db, "add", "Research")
    application.add_task(db, "Research", "Replacement")
    ui = Stats(db)
    assert ui.week.by_list == [(None, 21), ("tasks", 11)]
    ui.press(Keys.Enter)
    assert "Deleted task" in plain(ui.rows()) and "Replacement" not in plain(ui.rows())
    application.edit_task(db, "tasks", 1, delete=True)
    week = read_week(db, calendar.today())
    assert week.by_list == [(None, 32)] and week.completed == 2


def test_activity_window_rolls_while_open_then_expires_after_absence(
    db, picker, calendar
):
    today = calendar.today()
    application.add_task(db, "tasks", "Task")
    application.edit_task(db, "tasks", 1, minutes=9)
    application.edit_task(
        db, "tasks", 1, minutes=5, action_ns=stamp(today - timedelta(days=6))
    )
    ui = Stats(db)
    assert ui.week.minutes == 14
    ui.press(Keys.Enter)
    calendar.current += timedelta(days=1)
    ui.check_sync()
    assert ui.details and ui.day.date == today and ui.week.minutes == 9
    calendar.current += timedelta(days=8)
    ui.check_sync()
    assert not ui.details and ui.day.date == calendar.today()
    assert not ui.week.minutes and not ui.week.by_list
    assert application.get_task(db, 1, 1).time_spent == 14


@pytest.mark.parametrize("width,height", [(40, 14), (100, 16)])
def test_scrolling_many_lists_and_tasks_keeps_selection_visible(
    db, picker, calendar, monkeypatch, width, height
):
    for i in range(18):
        name = f"List{i:02d}"
        database.change_list(db, "add", name)
        application.add_task(db, name, f"{i:02d} " + "测试 title " * 20)
        application.edit_task(db, name, 1, minutes=18 - i)
    ui = Stats(db)
    monkeypatch.setattr(ui.app.output, "get_size", lambda: Size(height, width))

    def visible():
        rows = plain(ui.rows())
        assert len(rows.splitlines()) <= height - 3
        for text in [*rows.splitlines(), ui.header(), plain(ui.summary()), ui.footer()]:
            assert cell_len(text) <= width
        return rows

    assert "List00" in visible() and "List17" not in visible()
    for _ in range(18):
        ui.press(Keys.PageDown)
    assert "List17" in visible() and ui.index == 0
    ui.press(Keys.Enter)
    assert "› 00" in visible()
    for _ in range(18):
        ui.press(Keys.Down)
    assert "› 17" in visible() and "18/18" in ui.header()
    ui.press(Keys.PageUp)
    assert ui.task_index == 17 - ui.capacity


def test_real_keys_are_read_only_with_sync_and_direct_edits(db, run, picker):
    sync.enable(db)
    run("add", "First")
    run("task", "-id", "1", "-tm", "25")
    before = run("list", "--json").output
    pending = sync.pending(db)
    assert "seven" in run("stats", "-h").output
    picker("\x1b[B\r\x1b\x1b[A\rcxT\x1bq")
    run("stats")
    assert run("list", "--json").output == before
    assert sync.pending(db) == pending and not activity.selected_tasks(db, date.today())


def test_stats_requires_terminal(run):
    assert "requires a terminal" in run("stats", code=1).output
