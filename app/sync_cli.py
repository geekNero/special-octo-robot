"""Sync commands. Credentials never go into SQLite or command arguments."""

import json
import os
import sys
from datetime import datetime

import click

from . import database, journal, mail_sync, service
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
    try:
        import keyring
        from keyring.errors import KeyringError
    except ImportError:
        raise click.ClickException(
            "Install the sync extra to use the OS keyring."
        ) from None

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
    # An ordinary command in another shell can arrive during the first upload.
    with service.ownership() as owner:
        if os.name == "posix" and owner is None:
            raise click.ClickException(
                "Sync is already active. Check devcord sync status."
            )
        configure(db, account, remember)


def configure(db, account, remember):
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


def access(db, *, interactive):
    account = journal.metadata(db, "gmail")
    if not account:
        raise click.ClickException("Run devcord sync setup first.")
    password = os.getenv("DEVCORD_GMAIL_APP_PASSWORD")
    key = os.getenv("DEVCORD_SYNC_KEY")
    if journal.metadata(db, "keyring") and not (password and key):
        saved = credentials(account)
        password = password or saved.get("password")
        key = key or saved.get("key")
    if interactive:
        password = password or secret("Google app password")
        key = key or secret("Devcord recovery key")
    if not password or not key:
        raise click.ClickException("Background credentials unavailable.")
    return account, password, key


def run(db, force_snapshot=False):
    # A manual request uses the listener's session if it already owns sync.
    with service.ownership() as owner:
        if os.name == "posix" and owner is None:
            if not service.running():
                raise click.ClickException(
                    "Another sync is in progress. Retry shortly."
                )
            return report(service.request("snapshot" if force_snapshot else "sync"))
        account, password, key = access(db, interactive=True)
        gmail = transport()
        gmail.cipher(key)
        with gmail.connect(account, password) as box:
            report(mail_sync.exchange(db, box, key, force_snapshot=force_snapshot))


def start(db):
    if os.name != "posix":
        raise click.ClickException("Background sync requires Linux or macOS.")
    if not journal.metadata(db, "gmail"):
        raise click.ClickException("Run devcord sync setup first.")
    transport()
    if not service.available(db):
        raise click.ClickException(
            "Background sync needs saved credentials or both DEVCORD_GMAIL_APP_PASSWORD and DEVCORD_SYNC_KEY."
        )
    with database.write(db):
        journal.put(db, "auto_sync", "1")
    if service.launch():
        click.echo(
            "Starting background sync. Check devcord sync status for connection details."
        )
    elif service.running():
        click.echo("Background sync is already running.")
    else:
        raise click.ClickException("Another sync is in progress. Retry shortly.")


def stop(db, disable=False):
    if disable:
        with database.write(db):
            journal.put(db, "auto_sync", "0")
    if service.running():
        message = service.request("stop")
        click.echo(message)
    else:
        click.echo("Background sync is stopped.")
    if disable:
        click.echo("Automatic startup disabled. Manual sync remains available.")


def log(db):
    events = json.loads(journal.metadata(db, "service_log", "[]"))
    if not events:
        click.echo("No background activity yet.")
    for when, message in events:
        click.echo(f"{datetime.fromtimestamp(when).isoformat(sep=' ')}  {message}")


def report(result):
    received, sent, removed = result
    click.echo(
        f"Applied {received} operations. Uploaded {sent}. Moved {removed} old messages to Trash."
    )


def status(db, as_json=False):
    account = journal.metadata(db, "gmail")
    active = bool(account and service.running())
    state = journal.metadata(db, "service_state", "starting") if active else "stopped"
    if active and state == "stopped":
        state = "starting"
    timestamp = journal.metadata(db, "last_sync")
    pending = db.execute(
        "SELECT count(*) FROM sync_operations WHERE state='pending'"
    ).fetchone()[0]
    auto = service.automatic(db)
    if as_json:
        click.echo(
            json.dumps(
                dict(
                    account=account,
                    service=state,
                    running=active,
                    automatic=auto,
                    pending=pending,
                    last_sync=int(timestamp) if timestamp else None,
                )
            )
        )
        return
    if not account:
        click.echo("Sync is not configured.")
        return
    last = (
        datetime.fromtimestamp(int(timestamp)).isoformat(sep=" ")
        if timestamp
        else "Never"
    )
    click.echo(
        f"Gmail   {account}\nService   {state}\nAutomatic startup   {'on' if auto else 'off'}"
        f"\nPending operations   {pending}\nLast sync   {last}"
    )
