import json
from datetime import date, timedelta

import pytest

from app import application, views
from app.models import Status


@pytest.fixture(autouse=True)
def fixed_display(monkeypatch):
    class Monday(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 28)

    monkeypatch.setattr(views, "date", Monday)
    monkeypatch.setenv("COLUMNS", "90")
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    return Monday.today()


def test_grouped_view_and_visible_totals(run, db, fixed_display):
    day = fixed_display
    application.add_task(db, "tasks", "Pending work", deadline=day + timedelta(days=1))
    application.add_task(
        db,
        "tasks",
        "Write [bold]literal[/bold]",
        deadline=day,
        status=Status.ACTIVE,
        description="Notes",
        label="docs",
    )
    application.add_task(db, "tasks", "Check links", parent_id=2, status=Status.DONE)
    application.add_task(db, "tasks", "Publish", parent_id=2)
    application.edit_task(db, "tasks", 2, minutes=135)
    application.edit_task(db, "tasks", 3, minutes=20)
    application.edit_task(db, "tasks", 1, minutes=45)
    out = run("list").output
    assert "2 tasks · 3h" in out
    assert (
        out.index("IN PROGRESS")
        < out.index("Write [bold]literal[/bold]")
        < out.index("PENDING")
        < out.index("Pending work")
    )
    assert "► 1/2" in out and "#docs" in out and "2h 15m" in out
    assert "Today" in out and "Tomorrow" in out
    assert "None" not in out and "Check links" not in out
    filtered = run("list", "-i").output
    assert "1 task · 2h 15m" in filtered
    assert "PENDING" not in filtered
    assert run("tasks", "-l").output == out


def test_agenda_rollover_and_completed_tasks(run, db, fixed_display):
    for title, delta in [
        ("No deadline", None),
        ("New Year", 4),
        ("Future", 7),
        ("Old", -3),
        ("Yesterday item", -1),
        ("Start", 0),
        ("Next day", 1),
    ]:
        when = fixed_display + timedelta(days=delta) if delta is not None else None
        application.add_task(db, "tasks", title, deadline=when)
    application.add_task(
        db,
        "tasks",
        "Finished",
        status=Status.DONE,
        deadline=fixed_display - timedelta(days=5),
    )
    agenda = run("list", "--agenda", "-c", "-pd").output
    labels = [
        "OVERDUE",
        "Old",
        "Yesterday item",
        "TODAY",
        "Start",
        "TOMORROW",
        "Next day",
        "THIS WEEK",
        "New Year",
        "LATER",
        "Future",
        "UNSCHEDULED",
        "No deadline",
        "COMPLETED",
        "Finished",
    ]
    positions = [agenda.index(label) for label in labels]
    assert positions == sorted(positions)
    assert "3 days ago" in agenda and "1 Jan 2027" in agenda
    assert "5 days ago" not in agenda


def test_table_name_and_view_are_distinct(run):
    run("lists", "create", "Lab")
    run("tasks", "-a", "Review", "--table", "Lab")
    assert "IN PROGRESS" not in run("list", "--table", "Lab").output
    assert "PENDING" in run("list", "--table", "Lab").output
    table = run("list", "--table", "-tb", "Lab").output
    assert "Time Spent" in table and "Review" in table and "Lab" in table
    assert table == run("list", "--table=Lab", "-o", "table").output
    assert table == run("tasks", "-l", "-tb", "Lab", "--table").output
    assert "No tasks found" in run("list", "--table").output
    run("list", "--agenda", "--compact", code=2)


def test_compact_tiled_terminal_and_default(run, monkeypatch, tmp_path):
    run("add", "A title that is much too long for a narrow pane", "-lb", "work")
    run("add", "Next")
    monkeypatch.setenv("DEVCORD_VIEW", "compact")
    monkeypatch.setenv("COLUMNS", "32")
    compact = run("list").output
    assert "PENDING" not in compact and "#work" not in compact
    assert len(compact.splitlines()) == 3
    assert "Next" in compact and "A title" in compact
    assert max(map(len, compact.splitlines())) <= 32
    assert "PENDING" in run("list", "--grouped").output
    assert "UNSCHEDULED" in run("list", "--agenda").output
    assert "Priority" not in run("list", "--table").output
    dest = tmp_path / "compact.txt"
    run("list", "--compact", "--path", str(dest))
    assert dest.read_text() == compact


def test_i3_json_ignores_view_and_keeps_raw_values(run, monkeypatch, tmp_path):
    run("lists", "create", "Lab")
    run("add", "Parent", "-tb", "Lab")
    run(
        "add",
        "Child ☕",
        "-tb",
        "Lab",
        "--parent-id",
        "1",
        "-i",
        "-p",
        "5",
        "-dt",
        "2026-12-28",
    )
    run("task", "--table", "Lab", "-id", "2", "-tm", "135")
    expected = [
        {
            "id": 2,
            "title": "Child ☕",
            "parent_id": 1,
            "description": None,
            "status": "In Progress",
            "deadline": "28-12-2026",
            "priority": 5,
            "label": None,
            "subtasks": 0,
            "time_spent": 135,
        }
    ]
    raw = json.dumps(expected, ensure_ascii=False, indent=2) + "\n"
    monkeypatch.setenv("DEVCORD_VIEW", "agenda")
    monkeypatch.setenv("COLUMNS", "24")
    assert run("tasks", "-l", "-st", "-i", "--table", "Lab", "-o", "json").output == raw
    for flag in ["--compact", "--table", "--agenda", "--grouped"]:
        assert run("list", flag, "--json", "-st", "-i", "-tb", "Lab").output == raw
    dest = tmp_path / "polybar.json"
    run("list", "-i", "-st", "--json", "-tb", "Lab", "--path", str(dest))
    assert dest.read_text() == raw
    assert run("list", "--json").output == "[]\n"
