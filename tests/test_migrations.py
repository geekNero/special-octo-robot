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
