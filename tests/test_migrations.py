import json
import sqlite3
from contextlib import closing
from datetime import datetime

import pytest

from app.config import data_paths


def legacy_database():
    path, config = data_paths()
    config.write_text(
        json.dumps(
            {
                "version": "1.0.2",
                "current_table": "jira",
                "session_data": {"pid": 7},
                "jira": {"email": "old"},
                "theme": "light",
            }
        )
    )
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE sessions(session_id INTEGER PRIMARY KEY,task_id,table_name,start_datetime,end_datetime);
            CREATE TABLE session_data(id,session_id REFERENCES sessions(session_id),application_name,duration);
            INSERT INTO sessions VALUES (1,1,'tasks',100,200);
            INSERT INTO session_data VALUES (1,1,'Editor',100);
        """)
        for name in ("tasks", "jira", "task_lists"):
            db.execute(f"""CREATE TABLE {name}(id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT,parent_id INTEGER,description TEXT,status TEXT,deadline INTEGER,
                priority INTEGER,label TEXT,completed INTEGER,subtasks INTEGER)""")
            db.execute(
                f"INSERT INTO {name} VALUES (1,?,NULL,'None','Pending',0,3,'None',0,0)",
                (name,),
            )
        db.execute(
            "INSERT INTO jira VALUES(5,'child',1,'body','Pending',?,0,'work',100,0)",
            (int(datetime(2024, 8, 31, 23, 59).timestamp()),),
        )
        db.execute("INSERT INTO jira(id,title) VALUES(6,'removed')")
        db.execute("DELETE FROM jira WHERE id=6")
    return path, config


def test_migrates_once_and_backs_up(run):
    path, config = legacy_database()
    run("init")
    (backup,) = path.parent.glob("*.bak")
    with closing(sqlite3.connect(backup)) as db:
        assert db.execute("SELECT application_name FROM session_data").fetchone() == (
            "Editor",
        )
    assert json.loads(config.read_text()) == {"theme": "light"}
    tasks = json.loads(run("list", "-st", "--json").output)
    by_id = {t["id"]: t for t in tasks}
    assert by_id[1]["title"] == "jira" and by_id[1]["subtasks"] == 1
    assert by_id[5]["parent_id"] == 1 and by_id[5]["deadline"] == "31-08-2024"
    run("add", "next")
    assert 7 in {t["id"] for t in json.loads(run("list", "--json").output)}
    for name in ("tasks", "task_lists"):
        assert json.loads(run("list", "--json", "-tb", name).output)[0]["title"] == name
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        assert db.execute(
            "SELECT count(*) FROM sqlite_master WHERE name IN ('sessions','session_data','jira')"
        ).fetchone() == (0,)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert list(path.parent.glob("*.bak")) == [backup]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE jira SET parent_id=999 WHERE id=5",
        "UPDATE jira SET parent_id=5 WHERE id=1",
        "CREATE TABLE unknown(data)",
        "PRAGMA user_version=99",
    ],
)
def test_rollback(run, statement):
    path, config = legacy_database()
    original = config.read_bytes()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(statement)
    run("init", code=1)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM jira").fetchone() == (2,)
        assert db.execute("SELECT count(*) FROM sessions").fetchone() == (1,)
    assert config.read_bytes() == original


@pytest.mark.parametrize(
    "extra",
    [
        "",
        ", completed DATE",
        ", description TEXT, label TEXT, completed DATE, subtask INTEGER",
        ", DESCRIPTION TEXT, Label TEXT, Completed DATE, Subtasks INTEGER",
        ", description TEXT, label TEXT, completed DATE, subtask INTEGER, subtasks INTEGER",
    ],
)
def test_older_lists_and_mixed_schemas(run, extra):
    path, config = data_paths()
    config.write_text(json.dumps({"current_table": "Lab"}))
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(f"""
            CREATE TABLE Devcord (
              ID INTEGER PRIMARY KEY, Title TEXT, parent_id INTEGER,
              status TEXT, deadline DATE, priority INTEGER {extra}
            );
            INSERT INTO Devcord(id,title,parent_id,status,deadline,priority)
              VALUES (1,'Release',NULL,'Pending','2024-08-31',3),
                     (2,'Verify',1,'In Progress',NULL,1);
            CREATE TABLE Lab (
              id INTEGER PRIMARY KEY, title TEXT, parent_id INTEGER, description TEXT,
              status TEXT, deadline INTEGER, priority INTEGER, label TEXT,
              completed INTEGER, subtasks INTEGER
            );
            INSERT INTO Lab VALUES (1,'Experiment',NULL,'details','Pending',0,4,'work',0,0);
        """)
        if "description" in extra.lower():
            db.execute(
                "UPDATE Devcord SET description='notes', label='test' WHERE id=1"
            )
    listing = run("lists").output
    assert "Devcord" in listing and "-> Lab" in listing
    assert json.loads(run("list", "--json").output)[0]["title"] == "Experiment"
    items = json.loads(run("list", "--table", "Devcord", "-st", "--json").output)
    rows = {r["id"]: r for r in items}
    assert rows[1]["deadline"] == "31-08-2024"
    assert rows[1]["subtasks"] == 1
    assert rows[2]["parent_id"] == 1
    if "description" in extra.lower():
        assert rows[1]["description"] == "notes" and rows[1]["label"] == "test"
    else:
        assert rows[1]["description"] is None and rows[1]["label"] is None


def test_unknown_columns_are_reported_without_exposing_records(run):
    path, config = legacy_database()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("ALTER TABLE tasks ADD COLUMN custom TEXT")
        db.execute("UPDATE tasks SET custom='private content'")
    result = run("lists", code=1)
    assert "custom" in result.output and "private content" not in result.output
    assert not list(path.parent.glob("*.bak"))
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT custom FROM tasks").fetchone()[0] == "private content"


def test_published_1_1_0_time_spent_is_retained_only_in_backup(run):
    path, config = legacy_database()
    config.write_text(json.dumps({"current_table": "Lab", "version": "1.1.0"}))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("ALTER TABLE tasks RENAME TO Devcord")
        db.execute("ALTER TABLE jira RENAME TO Lab")
        db.execute("DROP TABLE task_lists")
        for name in ("Devcord", "Lab"):
            db.execute(f"ALTER TABLE {name} ADD COLUMN time_spent INTEGER DEFAULT 0")
            db.execute(f"UPDATE {name} SET time_spent=600 WHERE id=1")

    output = run("lists").output
    assert "-> Lab" in output and "Devcord" in output
    assert json.loads(run("list", "--json").output)[0]["title"] == "jira"
    assert (
        json.loads(run("list", "--json", "--table", "Devcord").output)[0]["title"]
        == "tasks"
    )
    with closing(sqlite3.connect(path)) as db:
        assert "time_spent" not in {
            row[1] for row in db.execute("PRAGMA table_info(tasks)")
        }
    (backup,) = path.parent.glob("*.bak")
    with closing(sqlite3.connect(backup)) as db:
        assert db.execute("SELECT time_spent FROM Devcord WHERE id=1").fetchone() == (
            600,
        )
        assert db.execute("SELECT time_spent FROM Lab WHERE id=1").fetchone() == (600,)
