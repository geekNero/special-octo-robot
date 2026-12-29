# Manual Gmail sync

Devcord can exchange encrypted changes across devices using the same Gmail
account. It syncs **every task list**. Each device keeps its own active list.
Tasks and lists have internal UUIDs, so a task can have a different local
integer ID on another device. Existing JSON and direct-ID commands are unchanged.

Sync is opt-in. Normal commands only touch the local database. Run
`devcord sync` before leaving a device and again when you start using the next
one. The sending device can be offline after its upload completes. This version
has no automatic listener, five-minute timer or live UI refresh.

## Setup

1. Install from this branch with `python -m pip install '.[sync]'`. Use a
   Google account that allows [app passwords](https://support.google.com/accounts/answer/185833)
   and Gmail IMAP. Enable 2-Step Verification and generate an app password.
   Some managed accounts and Advanced Protection accounts restrict these.
2. On the device with the data you want to share, run
   `devcord sync setup --account you@gmail.com`. Enter the Google app password
   at the hidden prompt. Devcord creates the **Devcord** Gmail label and
   generates a recovery key. Store the key in a password manager before
   confirming. Anyone with the mailbox and key can read and change your data.
3. Wait for setup to finish. Run the same command on your other device, using
   the same Gmail account and recovery key. Use a separate app password for
   each device. **Joining replaces the local lists** with the shared workspace.
   If you have local tasks or custom lists, Devcord asks for confirmation
   before replacing them. It backs up the previous database to
   `~/.devcord/data.db.pre-join-*.bak`. There is no automatic merge of two
   pre-existing databases. Cancel if you need to keep them separate.
4. Run `devcord sync status` to see pending operations and the last successful
   sync without opening a connection. Close any open interactive editor
   before syncing, so it won't keep displaying stale task data.

Add `--remember` to setup to store both secrets in the system keyring. Check
that your OS has a secure keyring backend configured. Otherwise, Devcord
prompts on each invocation. For automation, supply `DEVCORD_GMAIL_APP_PASSWORD`
and `DEVCORD_SYNC_KEY` via a secret manager. The key must be a URL-safe base64
encoding of 32 random bytes. Never use the normal Google account password.
Do not share a recovery key in chat or commit it to a repository.

Opening a schema 1 database creates a verified `data.db.pre-sync-*.bak`
backup before upgrading to schema 2, even if sync is disabled. Older versions
can't open schema 2. The local SQLite database, its change history and backups
contain unencrypted task data. Protect the device accordingly.

## Conflicts and retries

Every local edit and its queued operations commit together. The combination
of a device UUID and sequence number identifies each operation. Devcord checks
for missing operations, skips repeated deliveries, and acknowledges only the
batch verified after upload. If a connection drops, run `devcord sync` again.
If initial upload failed after local registration, retry with the original key.

- The latest edit wins separately for each changed field and list name.
  Device clocks matter when working offline. Keep both system clocks
  synchronized. Devcord advances its logical timestamp beyond edits it has
  already seen, and breaks exact ties by device UUID and sequence number.
- Status and completion date move together. Time adjustments add together,
  including negative minutes. They are never double-counted on retries.
- A deletion that would remove independently edited content, missing history
  or a duplicate sibling name can block replay. The incoming transaction rolls
  back and pending local changes are retained. Back up both databases before
  attempting recovery. There is no interactive conflict resolver yet.

## Storage and recovery

Devcord compresses JSON and encrypts it with AES-256-GCM using a fresh nonce.
IMAP over TLS appends the encrypted message directly to the label. No SMTP
or recipient is involved. Gmail can still see message timestamps, sizes and
generic headers. Each manual sync reads the retained Devcord messages. An
individual message is limited to 20 MiB on the wire and 64 MiB before compression.

The first setup creates a snapshot. Devcord creates another after 50 change
batches, or on `devcord sync snapshot`. Each includes all lists, task data,
field timestamps and each device's highest continuous operation sequence.
It excludes credentials, local selection and device identity settings.

Devcord verifies uploads by reading them back and tests restoring snapshots
in memory. Cleanup keeps the two newest verified snapshots, the latest
acknowledgement per device and any operations needed by either snapshot or
an offline device. Older covered messages move to Gmail Trash only when
they carry just the Devcord label and the server supports IMAP MOVE.
Devcord never empties Trash. Offline devices, extra labels and Gmail's Trash
retention can increase storage. Local operation history is retained.

Run `python -m pytest -q tests/test_sync.py tests/test_mail_sync.py` to exercise
the offline and simulated Gmail workflows without a real mailbox.
