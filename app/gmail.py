"""Encrypted messages in one Gmail label. Imported only for manual sync."""

import base64
import json
import os
import ssl
import zlib
from contextlib import contextmanager
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from imapclient import IMAPClient
from imapclient.exceptions import IMAPClientError

FOLDER = "Devcord"
VERSION = "devcord-sync-v1"
MAX_MESSAGE = 20 * 1024 * 1024
MAX_DATA = 64 * 1024 * 1024


def new_key():
    return base64.urlsafe_b64encode(AESGCM.generate_key(bit_length=256)).decode()


def cipher(key):
    try:
        raw = base64.b64decode(key, altchars=b"-_", validate=True)
        if len(raw) != 32:
            raise ValueError
        return AESGCM(raw)
    except ValueError:
        raise ValueError("Invalid Devcord recovery key.") from None


def encode(data, key):
    raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_DATA:
        raise ValueError("Sync data exceeds the 64 MiB limit.")
    nonce = os.urandom(12)
    message_id = str(uuid4())
    aad = f"{VERSION}:{message_id}".encode()
    body = nonce + cipher(key).encrypt(nonce, zlib.compress(raw), aad)
    mail = EmailMessage(policy=policy.SMTP)
    mail["Subject"] = "Devcord Sync"
    mail["Message-ID"] = f"<{message_id}@devcord.invalid>"
    mail["Date"] = formatdate(usegmt=True)
    mail["X-Devcord-Sync"] = VERSION
    mail["X-Devcord-ID"] = message_id
    mail.set_content(body, maintype="application", subtype="octet-stream")
    wire = mail.as_bytes()
    if len(wire) > MAX_MESSAGE:
        raise ValueError("Encrypted sync message exceeds the 20 MiB limit.")
    return message_id, wire


def decode(wire, key):
    mail = BytesParser(policy=policy.default).parsebytes(wire)
    if mail["X-Devcord-Sync"] != VERSION or not mail["X-Devcord-ID"]:
        raise ValueError("Unrecognized Devcord sync message.")
    body = mail.get_payload(decode=True)
    if not body or len(body) < 28:
        raise ValueError("Incomplete Devcord sync message.")
    aad = f"{VERSION}:{mail['X-Devcord-ID']}".encode()
    try:
        compressed = cipher(key).decrypt(body[:12], body[12:], aad)
        stream = zlib.decompressobj()
        raw = stream.decompress(compressed, MAX_DATA + 1)
        if not stream.eof or stream.unused_data or len(raw) > MAX_DATA:
            raise ValueError("Invalid sync message size.")
        return json.loads(raw)
    except InvalidTag:
        raise ValueError("Wrong recovery key or damaged sync message.") from None
    except (zlib.error, json.JSONDecodeError):
        raise ValueError("Invalid sync data.") from None


class Mailbox:
    """Use UIDs only within one selected IMAP session."""

    def __init__(self, client):
        self.client = client
        # IMAP bodies are immutable for the lifetime of a selected session.
        # Never reuse the cache across reconnects (UIDVALIDITY can change).
        self.messages = {}

    def ids(self):
        ids = sorted(self.client.search(["HEADER", "X-Devcord-Sync", VERSION]))
        for uid in self.messages.keys() - set(ids):
            del self.messages[uid]
        return ids

    def changed(self):
        return set(self.ids()) != self.messages.keys()

    def read(self, uids, key):
        missing = [uid for uid in uids if uid not in self.messages]
        self.messages.update(self._download(missing, key))
        return {uid: self.messages[uid] for uid in uids}

    def _download(self, uids, key):
        result = {}
        for i in range(0, len(uids), 25):
            group = uids[i : i + 25]
            sizes = self.client.fetch(group, ["RFC822.SIZE"])
            # Keep the common case to two round trips per group, while
            # fetching large snapshots separately to bound response sizes.
            pending = []
            total = 0
            for uid in group:
                size = sizes.get(uid, {}).get(b"RFC822.SIZE")
                if size is None:
                    raise ValueError("Gmail history changed during sync. Retry.")
                if size > MAX_MESSAGE:
                    raise ValueError("Oversized Devcord message.")
                if total + size > MAX_MESSAGE:
                    result.update(self._fetch(pending, key))
                    pending, total = [], 0
                pending.append(uid)
                total += size
            result.update(self._fetch(pending, key))
        return result

    def _fetch(self, group, key):
        rows = self.client.fetch(group, ["BODY.PEEK[]"])
        result = {}
        for uid in group:
            if uid not in rows or b"BODY[]" not in rows[uid]:
                raise ValueError("Gmail history changed during sync. Retry.")
            row = rows[uid]
            result[uid] = decode(row[b"BODY[]"], key)
        return result

    def append(self, data, key):
        message_id, wire = encode(data, key)
        self.client.append(FOLDER, wire, flags=[b"\\Seen"])
        ids = self.client.search(["HEADER", "X-Devcord-ID", message_id])
        if len(ids) != 1 or self.read(ids, key)[ids[0]] != data:
            raise ValueError("Cannot verify upload. Run devcord sync to retry.")
        return ids[0]

    def prune(self, uids):
        # Never expunge a mailbox or touch messages with other Gmail labels.
        targets = sorted(self.messages.keys() & set(uids))
        if not targets or not self.client.has_capability("MOVE"):
            return 0
        # Labels can change while IDLE, even on a previously verified body.
        rows = self.client.fetch(targets, ["X-GM-LABELS"])
        targets = [
            uid
            for uid in targets
            if set(rows.get(uid, {}).get(b"X-GM-LABELS", ()))
            in ({FOLDER}, {FOLDER.encode()})
        ]
        if not targets:
            return 0
        for flags, _, name in self.client.list_folders():
            if b"\\Trash" in flags:
                self.client.move(targets, name)
                for uid in targets:
                    self.messages.pop(uid)
                return len(targets)
        return 0


@contextmanager
def connect(account, password, setup=False):
    try:
        with IMAPClient(
            "imap.gmail.com",
            port=993,
            ssl=True,
            ssl_context=ssl.create_default_context(),
            timeout=30,
            use_uid=True,
        ) as client:
            client.login(account, password.replace(" ", ""))
            if setup and not client.folder_exists(FOLDER):
                client.create_folder(FOLDER)
            client.select_folder(FOLDER)
            yield Mailbox(client)
    except (IMAPClientError, OSError, EOFError):
        raise ValueError(
            "Gmail IMAP failed. Check connectivity, account and Google app password, then retry."
        ) from None
