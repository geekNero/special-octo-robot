"""Exercise IDLE and the local service without making any network connections."""

import json
import os
import socket
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from app import (
    application,
    database,
    gmail,
    journal,
    listener,
    mail_sync,
    service,
    sync,
)

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX listener")


def test_unconfigured_commands_stay_local(run, monkeypatch):
    monkeypatch.setattr(service, "launch", lambda: pytest.fail("unexpected listener"))
    run("add", "Offline")
    assert json.loads(run("sync", "status", "--json").output)["running"] is False
    assert "setup" in run("sync", "start", code=1).output
    assert "Offline" in run("list", "--json").output


def test_noninteractive_credentials_required(run, db, monkeypatch):
    mail_sync.start(db, "someone@example.com")
    for name in ("DEVCORD_SYNC_KEY", "DEVCORD_GMAIL_APP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(service, "launch", lambda: pytest.fail("unexpected listener"))
    run("add", "No prompts")
    assert "saved credentials" in run("sync", "start", code=1).output


def test_command_signals_only_after_writes(db, run, picker, monkeypatch):
    mail_sync.start(db, "someone@example.com")
    with database.write(db):
        journal.put(db, "keyring", "1")
    events = []
    monkeypatch.setattr(service, "launch", lambda: events.append("start"))
    monkeypatch.setattr(
        service, "request", lambda name, wait: events.append((name, wait))
    )
    assert json.loads(run("list", "--json").output) == []
    assert events == ["start"]
    events.clear()
    picker("aRead\rLt45\rq")
    run("kanban")
    assert events == ["start", ("window", False), ("flush", False)]
    events.clear()
    run("task", "-id", "1", "-tm", "15")
    assert events == ["start", ("flush", False)]
    assert json.loads(run("list", "--json").output)[0]["time_spent"] == 60


def test_timed_flush_is_local_and_skips_empty_queue(db, monkeypatch):
    sync.enable(db)
    worker = listener.Listener(db, object())
    now = [1000]
    monkeypatch.setattr(listener.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(listener.time, "time", lambda: now[0])
    worker.check_at = now[0] + listener.FLUSH_INTERVAL

    def advance(*args):
        if now[0] == 1300:
            application.add_task(db, "tasks", "New")
        now[0] += args[3]
        return [], [], []

    monkeypatch.setattr(listener.select, "select", advance)
    with closing(socket.socket()) as sock:
        client = type("Idle", (), {"socket": lambda self: sock})()
        assert worker.wait(client) == "flush"
        assert now[0] == 1600
        assert worker.wait(client, retry_at=1601) == "renew"


def test_failed_sync_backs_off_and_keeps_queue(db, monkeypatch):
    mail_sync.start(db, "someone@example.com")
    application.add_task(db, "tasks", "Private title")
    worker = listener.Listener(db, object())
    monkeypatch.setattr(
        "app.sync_cli.access", lambda *a, **k: ("account", "secret", gmail.new_key())
    )
    attempts = []

    def failure(*args):
        raise OSError("secret")

    def retry(retry_at):
        attempts.append(round(retry_at - time.monotonic()))
        if len(attempts) == 10:
            worker.stop()
        return "renew"

    monkeypatch.setattr(gmail, "connect", failure)
    monkeypatch.setattr(worker, "wait", retry)
    worker.run()
    assert attempts == [2, 4, 8, 16, 32, 64, 128, 256, 300, 300]
    assert service.has_pending(db)
    log = journal.metadata(db, "service_log")
    assert "secret" not in log and "Private title" not in log


def test_idle_push_and_flush_on_shutdown(db, tmp_path, monkeypatch):
    account = "example@gmail.com"
    key = gmail.new_key()
    # Establish a second device and queue an encrypted remote operation.
    peer, _ = database.connect(tmp_path / "other.db", tmp_path / "config")
    with closing(peer):
        db.backup(peer)
        sync.enable(peer)
        mail_sync.start(db, account)
        with database.write(peer):
            journal.put(peer, "workspace", journal.metadata(db, "workspace"))
        application.add_task(peer, "tasks", "Remote")
        notification = {
            **mail_sync.envelope(peer, "batch"),
            "operations": sync.pending(peer),
        }
    from tests.test_mail_sync import Gmail

    server = Gmail()
    server.idling = False
    box = gmail.Mailbox(server)
    worker = listener.Listener(db, object())
    calls = []

    def idle():
        assert not server.idling
        server.idling = True
        calls.append("idle")

    def done():
        assert server.idling
        server.idling = False
        calls.append("done")

    original = server.search

    def search(criteria):
        assert not server.idling
        return original(criteria)

    server.search = search
    server.idle = idle
    server.idle_done = done

    def wait(client):
        assert client.idling
        if len(calls) == 1:
            server.append("Devcord", gmail.encode(notification, key)[1], [])
            return "remote"
        assert application.get_task(db, 1, 1).title == "Remote"
        application.edit_task(db, "tasks", 1, minutes=15)
        worker.stop()
        return "stop"

    monkeypatch.setattr(worker, "wait", wait)
    worker.session(box, key, "startup")
    assert calls == ["idle", "done", "idle", "done"]
    assert not service.has_pending(db)
    assert any(
        m["kind"] == "batch" and m["device"] == journal.device_id(db)
        for m in box.messages.values()
    )


def test_detached_service_lifecycle(db, run, monkeypatch):
    # Run the real detached process, replacing only the external provider.
    fixture = Path(__file__).with_name("test_mail_sync.py")
    bootstrap = f"""
import runpy, socket
from app import gmail, listener
server=runpy.run_path({str(fixture)!r})["Gmail"]()
server.folder=True
a,b=socket.socketpair()
server.socket=lambda:a
server.idle=lambda:None
server.idle_done=lambda:None
gmail.IMAPClient=lambda *args,**kwargs:server
listener.main()
"""
    spawned = []
    popen = subprocess.Popen

    def launch(command, **kwargs):
        assert command[:3] == [sys.executable, "-m", "app.listener"]
        assert "password" not in str(command)
        child = popen([sys.executable, "-c", bootstrap, *command[3:]], **kwargs)
        spawned.append(child)
        return child

    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setenv("DEVCORD_GMAIL_APP_PASSWORD", "password")
    monkeypatch.setenv("DEVCORD_SYNC_KEY", gmail.new_key())
    mail_sync.start(db, "example@gmail.com")

    def settled():
        end = time.monotonic() + 12
        while time.monotonic() < end:
            assert spawned[0].poll() is None
            if journal.metadata(
                db, "service_state"
            ) == "listening" and not service.has_pending(db):
                return
            time.sleep(0.05)
        pytest.fail(journal.metadata(db, "service_log"))

    try:
        run("add", "Private")
        settled()
        assert "already running" in run("sync", "start").output
        state = json.loads(run("sync", "status", "--json").output)
        assert (
            state["service"] == "listening" and state["automatic"] and state["running"]
        )
        assert "Private" not in run("sync", "log").output
        run("task", "-id", "1", "-tm", "60")
        settled()
        assert "Uploaded 0" in run("sync").output
        assert "Uploaded 0" in run("sync", "snapshot").output
        assert len(spawned) == 1
        run("sync", "disable")
        assert spawned[0].wait(timeout=5) == 0
        assert not service.running()
        run("add", "Still local")
        assert service.has_pending(db)
        assert len(spawned) == 1
        state = json.loads(run("sync", "status", "--json").output)
        assert not state["automatic"] and not state["running"]
    finally:
        for child in spawned:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=8)
