"""One detached IMAP IDLE listener per local Devcord database."""

import json
import os
import select
import signal
import socket
import sqlite3
import sys
import time
from contextlib import closing, suppress
from datetime import date

import click

from . import activity, database, journal, mail_sync, service, sync, sync_cli
from .config import data_paths

FLUSH_INTERVAL = 300
RENEW_INTERVAL = 25 * 60
MAX_RETRY = 300


def reply(client, **data):
    if client is not None:
        with client, suppress(OSError):
            client.sendall(json.dumps(data).encode() + b"\n")


def accept(server):
    client, _ = server.accept()
    client.settimeout(1)
    with suppress(OSError):
        with client.makefile("rb") as stream:
            command = stream.readline(32).strip()
        if command in (b"sync", b"snapshot", b"stop"):
            return command.decode(), client
        if command in (b"flush", b"window"):
            client.close()
            return command.decode(), None
    client.close()
    return None, None


class Listener:
    def __init__(self, db, server):
        self.db = db
        self.server = server
        self.stopping = False
        self.day = date.today()
        self.waiting = None
        self.delay = 2
        self.check_at = time.monotonic() + FLUSH_INTERVAL

    def record(self, state, message=None):
        with database.write(self.db):
            journal.put(self.db, "service_state", state)
            if message:
                events = json.loads(journal.metadata(self.db, "service_log", "[]"))
                events.append([int(time.time()), message])
                journal.put(self.db, "service_log", json.dumps(events[-30:]))

    def finish(self, **data):
        reply(self.waiting, **data)
        self.waiting = None

    def stop(self, *_):
        self.stopping = True

    def wait(self, client=None, retry_at=None):
        """Multiplex the local socket and Gmail. Only inspect SQLite on a timer."""
        end = retry_at or time.monotonic() + RENEW_INTERVAL
        sources = [self.server]
        if client is not None:
            sources.append(client.socket())
        clock_offset = time.time() - time.monotonic()
        while not self.stopping:
            # A busy database can wait until the next wake-up, even during retry.
            with suppress(sqlite3.OperationalError):
                self.day = activity.rollover(self.db, self.day)
            now = time.monotonic()
            if now >= end or abs(time.time() - now - clock_offset) > 10:
                return "renew"
            if client is not None and now >= self.check_at:
                self.check_at = now + FLUSH_INTERVAL
                if service.has_pending(self.db):
                    return "flush"
            until = min(end, self.check_at) if client is not None else end
            # Bound the wait for signals and detect suspend on systems where
            # monotonic time stops during sleep. No network polling here.
            ready, _, _ = select.select(sources, [], [], min(2, until - now))
            if self.server in ready:
                action, self.waiting = accept(self.server)
                if action == "stop":
                    self.stop()
                    return "stop"
                if action in ("sync", "snapshot"):
                    return action
                if action == "window" and not service.has_pending(self.db):
                    # Start a fresh interval without delaying an older draft's edits.
                    self.check_at = now + FLUSH_INTERVAL
                if (
                    action == "flush"
                    and client is not None
                    and service.has_pending(self.db)
                ):
                    return action
            if client is not None and sources[1] in ready:
                return "remote"
        return "stop"

    def exchange(self, box, key, action):
        self.record("syncing")
        result = mail_sync.exchange(
            self.db, box, key, force_snapshot=action == "snapshot"
        )
        received, sent, removed = result
        self.record(
            "connected",
            f"Applied {received}, uploaded {sent}, moved {removed} to Trash.",
        )
        if not self.stopping:
            self.finish(result=result)

    def session(self, box, key, action):
        client = box.client
        connected_at = time.monotonic()
        while not self.stopping:
            # Ignore flag notifications and our own APPEND notifications.
            if action != "remote" or box.changed():
                self.exchange(box, key, action)
                # Catch mail arriving between the initial SEARCH and APPEND.
                if box.changed():
                    action = "remote"
                    continue
            client.idle()
            try:
                self.record("listening")
                action = self.wait(client)
            finally:
                # DONE consumes queued notifications before any other command.
                client.idle_done()
            if time.monotonic() - connected_at >= 30:
                self.delay = 2
            if action == "stop" and service.has_pending(self.db):
                self.exchange(box, key, "flush")

    def run(self):
        action = "startup"
        while not self.stopping:
            self.record("connecting")
            try:
                gmail = sync_cli.transport()
                account, password, key = sync_cli.access(self.db, interactive=False)
                gmail.cipher(key)
                with gmail.connect(account, password) as box:
                    self.session(box, key, action)
            except (ValueError, OSError, sqlite3.Error, click.ClickException) as exc:
                if self.stopping:
                    break
                if isinstance(exc, sync.Conflict):
                    problem = "Sync conflict. Check the local and remote changes."
                elif isinstance(exc, click.ClickException):
                    problem = "Check sync dependencies and background credentials."
                else:
                    problem = (
                        "Sync failed. Check Gmail connectivity, key and credentials."
                    )
                self.finish(error=problem)
                self.record("retrying", f"{problem} Retrying in {self.delay}s.")
                retry_at = time.monotonic() + self.delay
                self.delay = min(self.delay * 2, MAX_RETRY)
                action = self.wait(retry_at=retry_at)
        message = (
            "Stopped. Unsent changes remain queued."
            if service.has_pending(self.db)
            else "Background sync stopped."
        )
        self.record("stopped", message)
        self.finish(result=message)


def main():
    lock_fd, server_fd = map(int, sys.argv[1:])
    os.umask(0o077)
    with os.fdopen(lock_fd, "a"), socket.socket(fileno=server_fd) as server:
        path = server.getsockname()
        try:
            db, _ = database.connect(*data_paths())
            with closing(db):
                if not service.automatic(db):
                    return
                listener = Listener(db, server)
                signal.signal(signal.SIGTERM, listener.stop)
                signal.signal(signal.SIGINT, listener.stop)
                listener.run()
        finally:
            with suppress(FileNotFoundError):
                os.unlink(path)


if __name__ == "__main__":
    main()
