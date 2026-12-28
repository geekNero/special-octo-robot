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


def test_tree_rolls_up_hidden_descendants_without_changing_minutes(run, db):
    application.add_task(db, "tasks", "Release", label="work")
    application.add_task(db, "tasks", "Write tests", parent_id=1, status=Status.ACTIVE)
    application.add_task(db, "tasks", "Review", parent_id=1)
    application.add_task(db, "tasks", "Check links", parent_id=3)
    application.edit_task(db, "tasks", 1, minutes=15)
    application.edit_task(db, "tasks", 2, minutes=10)
    application.edit_task(db, "tasks", 3, minutes=5, status=Status.DONE)
    application.edit_task(db, "tasks", 4, minutes=45)
    run("lists", "create", "Other")
    run("add", "Different root", "-tb", "Other")
    run("add", "Different child", "-tb", "Other", "--parent-id", "1")
    run("edit", "2", "-tb", "Other", "-tm", "91")

    before = run("list", "-st", "--json").output
    out = run("list", "-st").output
    assert "2 tasks · 25m" in out
    assert "○ Release" in out and "1/2" in out
    assert "│ #work · 15m · Σ 1h 15m" in out
    assert "└── ▶ Write tests" in out
    assert "Review" not in out and "Check links" not in out
    assert run("list", "-st", "--json").output == before
    assert {t["title"]: t["time_spent"] for t in json.loads(before)} == {
        "Release": 15,
        "Write tests": 10,
    }
    subtree = run("task", "-id", "3", "-st").output
    assert "✓ Review" in subtree and "1/1  ▰▰▰▰▰" in subtree
    assert "5m · Σ 50m" in subtree and "└── ✓ Check links" in subtree
    assert "Release" not in subtree
    all_tasks = run("list", "-st", "-pd", "-i", "-c").output
    assert "4 tasks · 1h 15m" in all_tasks
    assert "├── ✓ Review" in all_tasks
    assert all_tasks.count("Σ") == 2


def test_tree_deadline_labels_and_filtered_roots(run, db, fixed_display):
    application.add_task(db, "tasks", "Hidden parent")
    for delta, expected in [
        (-3, "3 days overdue"),
        (-1, "1 day overdue"),
        (0, "Today"),
        (1, "Tomorrow"),
        (2, "Wednesday"),
        (6, "Sunday"),
        (10, "7 Jan 2027"),
    ]:
        application.add_task(
            db,
            "tasks",
            f"Item {delta}",
            label="docs",
            parent_id=1,
            deadline=fixed_display + timedelta(days=delta),
        )
        rendered = run("list", "-st", "-lb", "docs").output
        assert expected + " · #docs" in rendered
        assert "Hidden parent" not in rendered and "└" not in rendered
    application.add_task(
        db,
        "tasks",
        "Finished",
        status=Status.DONE,
        deadline=fixed_display - timedelta(days=8),
    )
    finished = run("list", "-st", "-c").output
    assert "✓ Finished" in finished and "20 Dec" in finished
    assert "overdue" not in finished


def test_tree_width_spacing_and_no_compact_layout(run, db, monkeypatch, tmp_path):
    from rich.cells import cell_len

    application.add_task(
        db, "tasks", "Root [bold]文字", label="personal", deadline=date.today()
    )
    application.add_task(db, "tasks", "Nested", parent_id=1)
    application.add_task(db, "tasks", "Leaf", parent_id=2)
    application.edit_task(db, "tasks", 1, minutes=150)
    application.edit_task(db, "tasks", 3, minutes=90)
    full = run("list", "-st").output
    assert "Root [bold]文字" in full
    badges = [line for line in full.splitlines() if "0/1" in line]
    assert len(badges) == 2 and all(cell_len(line) == 90 for line in badges)
    assert all(line.endswith("▱▱▱▱▱") for line in badges)
    assert run("list", "-st", "--compact").output == full
    monkeypatch.setenv("DEVCORD_VIEW", "compact")
    assert run("list", "-st").output == full
    for width in (24, 32, 46):
        monkeypatch.setenv("COLUMNS", str(width))
        out = run("list", "-st").output
        assert "Σ 4h" in out and "Σ 1h 30m" in out
        assert max(map(cell_len, out.splitlines())) <= width
        assert "Leaf" in out and "0/1" in out
    dest = tmp_path / "tree.txt"
    run("list", "-st", "--path", str(dest))
    assert dest.read_text() == out


def test_tree_omits_unchanged_totals(run):
    run("add", "Parent")
    run("add", "Child", "--parent-id", "1")
    run("edit", "1", "-tm", "20")
    text = run("list", "-st").output
    assert "│ 20m" in text and "Σ" not in text
    assert text.rstrip().endswith("└── ○ Child")


def test_partial_progress_never_looks_empty_or_finished():
    assert views.tree_badge((1, 100), 64).plain.endswith("▰▱▱▱▱")
    assert views.tree_badge((99, 100), 64).plain.endswith("▰▰▰▰▱")
