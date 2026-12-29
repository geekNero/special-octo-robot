"""Manual sync commands. Credentials never go into SQLite or command arguments."""

import json
import os
import sys
from datetime import datetime

import click

from . import database, journal, mail_sync
from .config import data_paths


def transport():
    try:
        from . import gmail

        return gmail
    except ImportError:
        raise click.ClickException(
            "Install the sync extra with pip install 'special-octo-robot[sync]'."
        ) from None


def secret(prompt):
    if not sys.stdin.isatty():
        raise click.ClickException(
            "Use a terminal to enter sync credentials or set the sync environment variables."
        )
    return click.prompt(prompt, hide_input=True)


def credentials(account, save=None):
    import keyring
    from keyring.errors import KeyringError

    try:
        if save:
            keyring.set_password("devcord-sync", account, json.dumps(save))
        else:
            return json.loads(keyring.get_password("devcord-sync", account) or "{}")
    except (KeyringError, RuntimeError):
        raise click.ClickException(
            "OS keyring unavailable. Use environment variables or retry without --remember."
        ) from None


def setup(db, account, remember):
    if journal.device_id(db):
        raise click.ClickException("Already configured. Run devcord sync.")
    gmail = transport()
    version = db.execute("PRAGMA data_version").fetchone()[0]
    account = account or click.prompt("Gmail address")
    password = os.getenv("DEVCORD_GMAIL_APP_PASSWORD") or secret("Google app password")
    key = os.getenv("DEVCORD_SYNC_KEY")
    with gmail.connect(account, password, setup=True) as box:
        ids = box.ids()
        if ids:
            key = key or secret("Devcord recovery key")
            mail = mail_sync.download(box, ids, key)
            latest = next(
                msg for msg in reversed(mail.values()) if msg["kind"] == "snapshot"
            )
            lists = latest["data"]["lists"]
            local = db.execute("SELECT count(*) FROM tasks").fetchone()[0]
            click.echo(
                f"Remote snapshot has {len(lists)} lists and {sum(len(item['tasks']) for item in lists)} tasks. Later edits will also be applied."
            )
            if local or [r[0] for r in db.execute("SELECT name FROM task_lists")] != [
                "tasks"
            ]:
                click.confirm(
                    f"Back up and replace ALL local lists ({local} tasks) with this workspace?",
                    default=False,
                    abort=True,
                )
            saved = mail_sync.join(db, data_paths()[0], account, mail, version)
            click.echo(f"Saved pre-join database to {saved}")
        else:
            if not key:
                if not sys.stdout.isatty() or not sys.stdin.isatty():
                    raise click.ClickException(
                        "Use an interactive terminal to generate and save the recovery key."
                    )
                key = gmail.new_key()
                click.echo(
                    "Save this recovery key securely. You need it to connect another device."
                )
                click.echo(key)
                click.confirm("Have you saved the key?", default=False, abort=True)
            gmail.cipher(key)
            mail_sync.start(db, account)
        report(mail_sync.exchange(db, box, key))
        if remember:
            credentials(account, {"password": password, "key": key})
            with database.write(db):
                journal.put(db, "keyring", "1")


def run(db, force_snapshot=False):
    account = journal.metadata(db, "gmail")
    if not account:
        raise click.ClickException("Run devcord sync setup first.")
    gmail = transport()
    saved = credentials(account) if journal.metadata(db, "keyring") else {}
    password = (
        os.getenv("DEVCORD_GMAIL_APP_PASSWORD")
        or saved.get("password")
        or secret("Google app password")
    )
    key = (
        os.getenv("DEVCORD_SYNC_KEY")
        or saved.get("key")
        or secret("Devcord recovery key")
    )
    gmail.cipher(key)
    with gmail.connect(account, password) as box:
        report(mail_sync.exchange(db, box, key, force_snapshot=force_snapshot))


def report(result):
    received, sent, removed = result
    click.echo(
        f"Applied {received} operations. Uploaded {sent}. Moved {removed} old messages to Trash."
    )


def status(db):
    account = journal.metadata(db, "gmail")
    if not account:
        click.echo("Sync is not configured.")
        return
    timestamp = journal.metadata(db, "last_sync")
    last = (
        datetime.fromtimestamp(int(timestamp)).isoformat(sep=" ")
        if timestamp
        else "Never"
    )
    pending = db.execute(
        "SELECT count(*) FROM sync_operations WHERE state='pending'"
    ).fetchone()[0]
    click.echo(f"Gmail   {account}\nPending operations   {pending}\nLast sync   {last}")
