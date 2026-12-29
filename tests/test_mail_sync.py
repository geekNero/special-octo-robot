import sqlite3
from contextlib import closing
from email.parser import BytesParser

import pytest

from app import gmail, mail_sync, sync
from app.config import data_paths


class Gmail:
    """Fake the IMAP server below encryption, MIME parsing and CLI setup."""

    def __init__(self):
        self.uid = 0
        self.mail = {}
        self.folder = False
        self.corrupt = False
        self.extra_labels = set()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def login(self, account, password):
        assert account == "example@gmail.com" and password == "password"

    def folder_exists(self, name):
        return self.folder

    def create_folder(self, name):
        assert name == "Devcord"
        self.folder = True

    def select_folder(self, name):
        assert self.folder and name == "Devcord"

    def search(self, criteria):
        _, header, value = criteria
        return [
            uid
            for uid, wire in self.mail.items()
            if BytesParser().parsebytes(wire)[header] == value
        ]

    def append(self, folder, wire, flags):
        assert folder == "Devcord"
        self.uid += 1
        if self.corrupt:
            raise OSError("Connection lost")
        self.mail[self.uid] = wire

    def fetch(self, uids, fields):
        return {
            u: {
                b"RFC822.SIZE": len(self.mail[u]),
                b"BODY[]": self.mail[u],
                b"X-GM-LABELS": (b"Devcord", b"Work")
                if u in self.extra_labels
                else (b"Devcord",),
            }
            for u in uids
        }

    def list_folders(self):
        return [((b"\\Trash",), "/", "Trash")]

    def has_capability(self, cap):
        return cap == "MOVE"

    def move(self, uids, name):
        assert name == "Trash"
        for uid in uids:
            del self.mail[uid]


@pytest.fixture
def provider(monkeypatch, tmp_path):
    (tmp_path / "laptop").mkdir()
    (tmp_path / "second").mkdir()
    # Manual transport tests must not spawn a real Gmail client.
    monkeypatch.setattr("app.service.on_command", lambda ctx, db: None)
    server = Gmail()

    def connect(host, **options):
        assert host == "imap.gmail.com"
        assert options["ssl"] and options["ssl_context"].check_hostname
        return server

    monkeypatch.setattr(gmail, "IMAPClient", connect)
    server.key = gmail.new_key()
    monkeypatch.setenv("DEVCORD_SYNC_KEY", server.key)
    monkeypatch.setenv("DEVCORD_GMAIL_APP_PASSWORD", "password")
    return server


def setup(run, **kwargs):
    return run("sync", "setup", "--account", "example@gmail.com", **kwargs)


def test_encryption_and_integrity():
    key = gmail.new_key()
    payload = {"private": "my private title"}
    _, wire = gmail.encode(payload, key)
    assert b"my private title" not in wire
    assert gmail.decode(wire, key) == payload
    with pytest.raises(ValueError, match="Wrong recovery key"):
        gmail.decode(wire, gmail.new_key())
    header, body = wire.split(b"\r\n\r\n", 1)
    damaged = b"A" if body[:1] != b"A" else b"B"
    with pytest.raises(ValueError):
        gmail.decode(header + b"\r\n\r\n" + damaged + body[1:], key)


def test_gmail_roundtrip_across_two_homes(run, provider, tmp_path, monkeypatch):
    desktop = str(tmp_path)
    laptop = str(tmp_path / "laptop")
    run("lists", "create", "Lab")
    run("lists", "use", "Lab")
    run("add", "Private parent")
    setup(run)
    run("add", "Child", "--parent-id", "1")
    run("task", "-id", "2", "-tm", "60")
    assert "Pending operations   2" in run("sync", "status").output
    run("sync")
    assert len(provider.mail) == 2
    assert all(b"Private parent" not in wire for wire in provider.mail.values())
    monkeypatch.setenv("HOME", laptop)
    setup(run)
    assert "-> tasks" in run("lists").output
    assert "Child" in run("list", "-st", "-tb", "Lab").output
    run("edit", "2", "-tb", "Lab", "-tm", "10")
    run("sync")
    monkeypatch.setenv("HOME", desktop)
    assert "Applied 1" in run("sync").output
    assert "Applied 0" in run("sync").output
    assert '"time_spent": 70' in run("list", "-st", "--json").output
    assert "-> Lab" in run("lists").output
    with closing(sqlite3.connect(data_paths()[0])) as db:
        assert provider.key not in str(list(db.iterdump()))
        assert "password" not in str(list(db.iterdump()))


def test_join_protects_local_data(run, provider, tmp_path, monkeypatch):
    run("add", "Remote")
    setup(run)
    monkeypatch.setenv("HOME", str(tmp_path / "second"))
    run("add", "Keep")
    monkeypatch.setenv("DEVCORD_SYNC_KEY", gmail.new_key())
    assert "Wrong recovery key" in setup(run, code=1).output
    monkeypatch.setenv("DEVCORD_SYNC_KEY", provider.key)
    setup(run, input="n\n", code=1)
    assert "Keep" in run("list").output
    setup(run, input="y\n")
    assert "Remote" in run("list").output
    (saved,) = data_paths()[0].parent.glob("data.db.pre-join-*.bak")
    with closing(sqlite3.connect(saved)) as backup:
        assert backup.execute("SELECT title FROM tasks").fetchone() == ("Keep",)


def test_failure_and_retry(db, run, provider):
    setup(run)
    run("add", "Pending")
    provider.corrupt = True
    assert "Gmail IMAP failed" in run("sync", code=1).output
    assert len(sync.pending(db)) == 1
    provider.corrupt = False
    run("sync")
    assert sync.pending(db) == []
    assert "Pending" in run("list").output


def test_retention_waits_for_offline_device_and_keeps_fallback(
    run, provider, monkeypatch, tmp_path
):
    setup(run)
    monkeypatch.setenv("HOME", str(tmp_path / "second"))
    setup(run)
    monkeypatch.setenv("HOME", str(tmp_path))
    run("add", "New")
    run("sync", "snapshot")
    run("sync", "snapshot")

    def kinds():
        return [
            gmail.decode(wire, provider.key)["kind"] for wire in provider.mail.values()
        ]

    assert "batch" in kinds() and kinds().count("snapshot") == 2
    monkeypatch.setenv("HOME", str(tmp_path / "second"))
    run("sync")
    assert "New" in run("list").output
    assert "batch" not in kinds() and kinds().count("snapshot") == 2


def test_auto_snapshot_and_unrelated_mail(run, provider, monkeypatch):
    monkeypatch.setattr(mail_sync, "SNAPSHOT_INTERVAL", 1)
    provider.mail[0] = b"Subject: Devcord Sync\r\n\r\nunrelated"
    setup(run)
    provider.extra_labels.add(1)
    run("add", "Task")
    run("sync")
    assert len(provider.mail) == 4
    run("sync", "snapshot")
    assert 0 in provider.mail and 1 in provider.mail
    assert all(b"Subject: Task" not in msg for msg in provider.mail.values())


def test_ambiguous_append_retry_preserves_minutes(run, provider, monkeypatch, tmp_path):
    run("add", "Timed")
    setup(run)
    monkeypatch.setenv("HOME", str(tmp_path / "second"))
    setup(run)
    monkeypatch.setenv("HOME", str(tmp_path))
    run("edit", "1", "-tm", "60")
    original = provider.append

    def interrupted(*args, **kwargs):
        original(*args, **kwargs)
        raise OSError("lost reply")

    monkeypatch.setattr(provider, "append", interrupted)
    run("sync", code=1)
    monkeypatch.setattr(provider, "append", original)
    run("sync")
    monkeypatch.setenv("HOME", str(tmp_path / "second"))
    run("sync")
    assert '"time_spent": 60' in run("list", "--json").output


def test_later_local_writes_wait_for_next_snapshot(
    run, provider, monkeypatch, tmp_path
):
    setup(run)
    run("add", "First")
    original = provider.append

    def concurrent(folder, wire, flags):
        if gmail.decode(wire, provider.key)["kind"] == "batch":
            from app import application, database

            other, _ = database.connect(*data_paths())
            with closing(other):
                application.add_task(other, "tasks", "Second")
        original(folder, wire, flags)

    monkeypatch.setattr(provider, "append", concurrent)
    run("sync", "snapshot")
    assert "Pending operations   1" in run("sync", "status").output
    monkeypatch.setenv("HOME", str(tmp_path / "second"))
    setup(run)
    tasks = run("list").output
    assert "First" in tasks and "Second" not in tasks


def test_keyring_opt_in(run, provider, monkeypatch):
    import keyring

    secrets = {}
    monkeypatch.setattr(
        keyring,
        "set_password",
        lambda service, user, value: secrets.update({(service, user): value}),
    )
    monkeypatch.setattr(
        keyring, "get_password", lambda service, user: secrets[(service, user)]
    )
    run("sync", "setup", "--account", "example@gmail.com", "--remember")
    monkeypatch.delenv("DEVCORD_SYNC_KEY")
    monkeypatch.delenv("DEVCORD_GMAIL_APP_PASSWORD")
    assert provider.key not in run("sync").output
    assert "password" not in run("sync", "status").output


def test_wrong_key_does_not_acknowledge_or_prune(run, provider, monkeypatch):
    setup(run)
    run("add", "Local")
    monkeypatch.setenv("DEVCORD_SYNC_KEY", gmail.new_key())
    assert "Wrong recovery key" in run("sync", "snapshot", code=1).output
    assert "Pending operations   1" in run("sync", "status").output
    assert len(provider.mail) == 1
