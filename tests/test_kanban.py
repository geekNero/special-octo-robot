import json
from datetime import date, datetime, time, timedelta

import pytest
from rich.cells import cell_len

from app import application
from app.kanban import Board, board_rows
from app.models import Status


def records(run, table="tasks"):
    data = run("list", "-tb", table, "-st", "-pd", "-i", "-c", "--json")
    return {row["title"]: row for row in json.loads(data.output)}


def test_command(run):
    assert "requires a terminal" in run("kanban", code=1).output
    assert "Shift+Left/Right" in run("kanban", "-h").output


@pytest.mark.parametrize("right,left", [("L", "H"), ("\x1b[1;2C", "\x1b[1;2D")])
def test_move_and_follow_card(run, picker, right, left):
    run("add", "First")
    run("add", "Second")
    run("add", "Active", "-i", "-p", "5")
    picker("\x1b[B" + left + right * 3 + left + "t65\rq")
    run("kanban")
    tasks = records(run)
    assert tasks["First"]["status"] == "Pending"
    assert tasks["Second"]["status"] == "In Progress"
    assert tasks["Second"]["time_spent"] == 65
    assert tasks["Active"]["time_spent"] == 0


def test_edit_dialogs_search_and_status(run, picker):
    run("add", "Alpha")
    run("add", "Beta", "-i")
    run("add", "Gamma", "-c")
    picker("\x1b[C\x1b[D/bta\r  ??n 2\rdtoday\reText\rr4bwork\rt10\r\rq")
    run("kanban")
    task = records(run)["Beta 2"]
    assert task["deadline"] == date.today().strftime("%d-%m-%Y")
    assert task["description"] == "Text"
    assert task["label"] == "work"
    assert task["priority"] == 4
    assert task["time_spent"] == 10
    assert task["status"] == "Completed"
    picker("/beta\r\rq")
    run("kanban")
    assert records(run)["Beta 2"]["status"] == "Pending"


def test_create_nested_tasks_and_return(run, picker):
    picker("aRoot\rAChild\tr4\rsaLeaf\r\x7f\x7fcq")
    run("kanban")
    tasks = records(run)
    assert tasks["Child"]["parent_id"] == tasks["Root"]["id"]
    assert tasks["Child"]["priority"] == 4
    assert tasks["Leaf"]["parent_id"] == tasks["Child"]["id"]
    assert all(t["status"] == "Completed" for t in tasks.values())
    picker("sxnxys\x7f\rq")
    run("kanban")
    assert list(records(run)) == ["Root"]
    assert records(run)["Root"]["status"] == "Pending"


def test_switch_lists_and_add_form_destination(run, picker):
    run("lists", "create", "Lab")
    run("add", "Original")
    run("add", "Same ID", "-tb", "Lab")
    picker("\tLab\ri\tmissing\r\x1bAElsewhere\tLtasks\r\rt4\rq")
    run("kanban")
    tasks = records(run)
    assert tasks["Original"]["status"] == "Pending"
    assert tasks["Elsewhere"]["time_spent"] == 4
    assert tasks["Elsewhere"]["parent_id"] is None
    assert records(run, "Lab")["Same ID"]["status"] == "In Progress"
    assert "-> tasks" in run("lists").output


def test_cancel_and_rapid_entry(run, picker):
    run("lists", "create", "Lab")
    run("add", "Original", "-tb", "Lab")
    picker("aOne\x0eTwo\x0eUnsaved\x1b/missing\x1bt3\rq")
    run("kanban", "-tb", "Lab")
    tasks = records(run, "Lab")
    assert set(tasks) == {"One", "Two", "Original"}
    assert tasks["Original"]["time_spent"] == 3
    assert not records(run)


def test_completed_window_and_nested_history(db):
    root = application.add_task(db, "tasks", "Project")
    for i, parent in [(6, None), (7, None), (8, root)]:
        day = date.today() - timedelta(days=i)
        key = application.add_task(
            db, "tasks", str(i), parent_id=parent, status=Status.DONE
        )
        with db:
            db.execute(
                "UPDATE tasks SET completed_at=? WHERE id=?",
                (int(datetime.combine(day, time(12)).timestamp()), key),
            )
    b = Board(db, "tasks")
    assert [t.title for t in b.columns[Status.DONE]] == ["6"]
    b.toggle_archive()
    assert [t.title for t in b.columns[Status.DONE]] == ["7", "6"]
    b.toggle_archive()
    b.descend()
    assert b.current.title == "8"
    b.ascend()
    assert b.current.id == root


@pytest.mark.parametrize("width", [32, 69, 70, 80, 99, 100, 118])
def test_responsive_board_and_scrolling(db, width):
    for n in range(10):
        key = application.add_task(
            db,
            "tasks",
            f"Card {n} 設計",
            priority=5,
            label="work",
            deadline=date.today(),
        )
    application.add_task(db, "tasks", "Child", parent_id=key)
    application.add_task(db, "tasks", "Started", status=Status.ACTIVE)
    application.edit_task(db, "tasks", key, minutes=75)
    b = Board(db, "tasks")
    b.move(-1)
    rows = board_rows(b, width, 10)
    text = "".join(s for _, s in rows)
    assert len(text.splitlines()) <= 10
    assert all(cell_len(line) <= width for line in text.splitlines())
    assert "Card 9" in text and "Card 0" not in text
    assert ("Started" in text) == (width >= 70)
    assert "Child" not in text
    assert "0/1" in text and "╔" in text
    if width >= 100:
        assert "▱▱▱▱▱" in text and "1h 15m" in text and "#work" in text


def test_archive_toggle_and_reopen_conflict(run, picker, db):
    run("add", "Repeat", "-c")
    run("add", "Repeat")
    with db:
        db.execute("UPDATE tasks SET completed_at=1 WHERE id=1")
    picker("vllHn old\rHt12\rq")
    run("kanban")
    tasks = records(run)
    assert tasks["Repeat"]["status"] == "Pending"
    assert tasks["Repeat old"]["status"] == "In Progress"
    assert tasks["Repeat old"]["time_spent"] == 12


def test_search_cancel_and_reorder_keep_focus(run, picker):
    run("add", "First")
    run("add", "Second")
    run("add", "Active", "-i")
    picker("jr5lht7\r/active\x1bn selected\rq")
    run("kanban")
    tasks = records(run)
    assert tasks["Second selected"]["time_spent"] == 7
    assert tasks["Second selected"]["priority"] == 5
    assert tasks["Active"]["status"] == "In Progress"


def test_tab_arrows_and_empty_board(run, picker):
    run("lists", "create", "Lab")
    picker("\t\x1b[B\raLesson\rsaPractice\r\x7fit5\rq")
    run("kanban")
    assert records(run) == {}
    tasks = records(run, "Lab")
    assert tasks["Lesson"]["status"] == "In Progress"
    assert tasks["Lesson"]["time_spent"] == 5
    assert tasks["Practice"]["parent_id"] == tasks["Lesson"]["id"]


def test_selected_card_colors_are_readable():
    from app.console_helper import get_priority_color
    from app.terminal import STYLE
    from app.views import ACCENT

    def luminance(rgb):
        # WCAG relative luminance of an sRGB color.
        channels = [c / 255 for c in bytes.fromhex(rgb)]
        linear = [
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in channels
        ]
        return sum(c * weight for c, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

    priorities = [get_priority_color(i) for i in range(1, 6)]
    colors = set()
    for style in [*ACCENT.values(), *priorities]:
        attrs = STYLE.get_attrs_for_style_str("class:selected " + style)
        ratio = (luminance(attrs.color) + 0.05) / (luminance(attrs.bgcolor) + 0.05)
        assert ratio >= 4.5, style
        colors.add(attrs.color)
    assert len(colors) == len(Status) + len(priorities)
