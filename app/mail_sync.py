"""Manual and background synchronization. Never hold a database lock during network I/O."""

import time
from uuid import uuid4

from . import database, journal, migrations, snapshots, sync

SNAPSHOT_INTERVAL = 50


def covers(through, required):
    return all(through.get(source, 0) >= seq for source, seq in required.items())


def envelope(db, kind):
    return dict(
        kind=kind,
        workspace=journal.metadata(db, "workspace"),
        device=journal.device_id(db),
        through=sync.checkpoint(db),
    )


def snapshot(db):
    return {**envelope(db, "snapshot"), "data": snapshots.capture(db)}


def download(box, ids, key, expected=None):
    mail = box.read(ids, key)
    if not mail or not any(msg["kind"] == "snapshot" for msg in mail.values()):
        raise ValueError(
            "No Devcord snapshot found. Check the Gmail account and label."
        )
    workspaces = {msg["workspace"] for msg in mail.values()}
    if len(workspaces) != 1 or (expected and expected not in workspaces):
        raise ValueError("Unexpected Devcord workspace. No data was changed.")
    for msg in mail.values():
        if msg["kind"] not in ("batch", "receipt", "snapshot"):
            raise ValueError("Unsupported message type.")
    return mail


def receive(db, mail):
    count = 0
    for msg in mail.values():
        if msg["kind"] == "batch":
            count += sync.replay_in_transaction(db, msg["operations"])
    through = sync.checkpoint(db)
    if any(not covers(through, msg["through"]) for msg in mail.values()):
        raise sync.Conflict("Incomplete Gmail history. Local data was preserved.")
    return count


def join(db, path, account, mail, version):
    """Restore and replay atomically, after confirming the local replacement."""
    latest = next(m for m in reversed(mail.values()) if m["kind"] == "snapshot")
    with database.write(db):
        if db.execute("PRAGMA data_version").fetchone()[0] != version:
            raise ValueError("Local data changed during setup. Retry setup.")
        saved = migrations.backup(path, "pre-join")
        snapshots.restore(db, latest)
        journal.put(db, "gmail", account)
        journal.put(db, "workspace", latest["workspace"])
        receive(db, mail)
    return saved


def start(db, account):
    with database.write(db):
        if journal.device_id(db):
            raise ValueError("Sync is already configured.")
        sync.register(db)
        journal.put(db, "gmail", account)
        journal.put(db, "workspace", str(uuid4()))
        journal.put(db, "initial_upload", "1")


def publish_snapshot(msg, box, key, mail):
    snapshots.verify(msg)
    uid = box.append(msg, key)
    mail[uid] = msg


def obsolete(mail):
    """Retain two restorable baselines and each device's latest acknowledgement."""
    snapshots_by_uid = [uid for uid, m in mail.items() if m["kind"] == "snapshot"]
    if len(snapshots_by_uid) < 2:
        return []
    keep = snapshots_by_uid[-2:]
    for uid in keep:
        snapshots.verify(mail[uid])
    latest = {m["device"]: uid for uid, m in mail.items()}
    protected = set(keep) | set(latest.values())
    if any(source not in latest for m in mail.values() for source in m["through"]):
        return []
    obsolete_uids = []
    for uid, msg in mail.items():
        if uid in protected:
            continue
        if msg["kind"] == "receipt":
            obsolete_uids.append(uid)
        elif msg["kind"] == "snapshot":
            if all(covers(mail[s]["through"], msg["through"]) for s in keep):
                obsolete_uids.append(uid)
        else:
            if all(covers(mail[s]["through"], msg["through"]) for s in protected):
                obsolete_uids.append(uid)
    return obsolete_uids


def exchange(db, box, key, *, force_snapshot=False):
    ids = box.ids()
    initial = journal.metadata(db, "initial_upload")
    if initial and not ids:
        mail = {}
        with database.write(db):
            initial_snapshot = snapshot(db)
        publish_snapshot(initial_snapshot, box, key, mail)
    else:
        mail = download(box, ids, key, journal.metadata(db, "workspace"))
    last = max(uid for uid, msg in mail.items() if msg["kind"] == "snapshot")
    batches = sum(m["kind"] == "batch" and uid > last for uid, m in mail.items())
    with database.write(db):
        received = receive(db, mail)
        db.execute("DELETE FROM sync_metadata WHERE key='initial_upload'")
        pending = sync.pending(db)
        outgoing = envelope(db, "batch" if pending else "receipt")
        # Take the snapshot in the same transaction as the outgoing batch.
        # New writes during upload must wait for the next exchange.
        due = force_snapshot or batches + bool(pending) >= SNAPSHOT_INTERVAL
        baseline = snapshot(db) if due else None
    latest = next(
        (m for m in reversed(mail.values()) if m["device"] == outgoing["device"]), None
    )
    if pending:
        outgoing["operations"] = pending
    if pending or latest is None or latest["through"] != outgoing["through"]:
        uid = box.append(outgoing, key)
        mail[uid] = outgoing
        sync.acknowledge(db, pending)
    if baseline:
        publish_snapshot(baseline, box, key, mail)
    removed = box.prune(obsolete(mail))
    with database.write(db):
        journal.put(db, "last_sync", int(time.time()))
    return received, len(pending), removed
