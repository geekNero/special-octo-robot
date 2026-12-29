"""Local controller for the optional background listener (Linux and macOS)."""

import hashlib
import json
import os
import socket
import subprocess
import sys
from contextlib import contextmanager, suppress
from pathlib import Path

from . import journal
from .config import data_paths


def available(db):
    return bool(
        journal.metadata(db, "keyring")
        or (os.getenv("DEVCORD_GMAIL_APP_PASSWORD") and os.getenv("DEVCORD_SYNC_KEY"))
    )


def automatic(db):
    return (
        os.name == "posix"
        and bool(journal.metadata(db, "gmail"))
        and journal.metadata(db, "auto_sync") != "0"
        and available(db)
    )


def endpoint():
    path = data_paths()[0].resolve()
    # Keep socket names below the macOS sockaddr_un limit, including for long homes.
    directory = path.parent / "run"
    if len(os.fsencode(directory)) > 75:
        directory = Path("/tmp") / f"devcord-{os.getuid()}"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if directory.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("Devcord needs a private runtime directory.")
    name = hashlib.sha256(os.fsencode(path)).hexdigest()[:16]
    return directory / (name + ".sock")


@contextmanager
def ownership():
    """One exchange owner per database. The worker inherits this open file."""
    if os.name != "posix":
        yield None
        return
    import fcntl

    with endpoint().with_suffix(".lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield None
        else:
            yield handle


def running():
    if os.name != "posix":
        return False
    with ownership() as handle:
        return handle is None and endpoint().exists()


def launch():
    """Bind before spawning so even the first short-lived CLI can signal us."""
    with ownership() as lock:
        if lock is None:
            return False
        from importlib.util import find_spec

        if not find_spec("imapclient") or not find_spec("cryptography"):
            raise OSError("Install the sync extra for background sync.")
        path = endpoint()
        path.unlink(missing_ok=True)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(path))
            server.listen(32)
            fds = (lock.fileno(), server.fileno())
            try:
                subprocess.Popen(
                    [sys.executable, "-m", "app.listener", *map(str, fds)],
                    cwd=Path(__file__).resolve().parent.parent,
                    pass_fds=fds,
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                path.unlink(missing_ok=True)
                raise
        return True


def request(action, *, wait=True):
    """Only fixed command names cross the socket. Secrets stay in the worker."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(1 if wait else 0.02)
        client.connect(str(endpoint()))
        client.sendall(action.encode("ascii") + b"\n")
        if not wait:
            return
        client.settimeout(90)
        with client.makefile("rb") as stream:
            reply = stream.readline(2048)
        if not reply:
            raise ValueError("Sync service disconnected. Check devcord sync status.")
        result = json.loads(reply)
        if "error" in result:
            raise ValueError(result["error"])
        return result["result"]


def notify(action):
    # A missed signal is harmless. The periodic queue check also covers crashes.
    with suppress(OSError):
        request(action, wait=False)


def on_command(ctx, db):
    """Regular CLI commands never wait for the network or unlock a keyring."""
    if (
        os.name != "posix"
        or not journal.metadata(db, "gmail")
        or journal.metadata(db, "auto_sync") == "0"
    ):
        return
    with suppress(OSError):
        if available(db):
            launch()
    initial = db.total_changes

    def finished():
        if db.total_changes != initial:
            notify("flush")

    ctx.call_on_close(finished)


def has_pending(db):
    return (
        db.execute(
            "SELECT 1 FROM sync_operations WHERE state='pending' LIMIT 1"
        ).fetchone()
        is not None
    )
