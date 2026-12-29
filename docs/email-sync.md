# Gmail sync

Devcord can exchange encrypted changes across devices using the same Gmail
account. It syncs **every task list**. Each device keeps its own active list.
Tasks and lists have internal UUIDs, so a task can have a different local
integer ID on another device. Existing JSON and direct-ID commands are unchanged.

Sync is opt-in. Local task commands do not wait for Gmail. On Linux and macOS,
the listener starts automatically on the next database-using task or list
command if credentials are available without prompting. This includes
existing setups that used `--remember`. You can also start it immediately
with `devcord sync start`. No shell startup script or systemd unit is needed.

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
4. Run `devcord sync start` on each device and check `devcord sync status`.
   With prompt-only credentials, use `devcord sync` manually on each device.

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

## Background service

| Command | Behavior |
|---|---|
| `devcord sync start` | Start one listener for this database and enable automatic startup |
| `devcord sync status` | Show the service state, queue length and last successful exchange locally |
| `devcord sync status --json` | Print status for scripts and Polybar, with the last sync in Unix seconds |
| `devcord sync log` | Show the last 30 activity and retry messages without task text or secrets |
| `devcord sync` | Wait for an immediate exchange, using the listener when running |
| `devcord sync snapshot` | Sync and publish a verified snapshot |
| `devcord sync stop` | Try to flush pending changes and stop until the next regular command |
| `devcord sync disable` | Stop the listener and keep startup disabled until `sync start` |

Disabling the listener preserves credentials, manual sync and the outgoing
queue. To stay manual after upgrading an existing setup, run
`devcord sync disable` before your first regular task command. Status and
log commands never launch the service. After updating an installed version,
stop the old listener and start the new one.

The service exchanges changes on startup, listens for Gmail IMAP IDLE
notifications and renews IDLE every 25 minutes. It checks SQLite every five
minutes for unsent work, including edits in long-running Kanban, Add and Edit
sessions. Direct edits and exiting a changed interactive session request
an immediate upload. **Only saved edits sync.** A manual sync or incoming
change can also flush the queue early.
If you need to know an upload has finished before switching devices, run
`devcord sync` and confirm the pending count is zero.

The service retries failures with exponential backoff from two seconds to five
minutes. Check `devcord sync log` if status stays at `retrying`. Work saved
offline or during an interrupted shutdown stays queued. A private Unix socket
carries local requests, and a file lock prevents duplicate workers. Both live
under `~/.devcord/run` or a private per-user directory in `/tmp` for long paths.
The process exits on shutdown and can restart on the next regular command.
Other platforms can continue to use manual sync.

## Live refresh

On a configured device, Kanban, Edit, Add and the single-action pickers
check SQLite every half second for newly applied remote operations. This
works with both the listener and a manual sync in another terminal.
The screens make no Gmail requests. Local saves, upload acknowledgements
and listener status updates do not interrupt typing.

- A card follows its task to a new column. Searches, subtask levels and
  selection stay in place when possible. A renamed list stays open. If a
  list is removed, the screen falls back to the local active list.
- An edit to a task that changed or disappeared is cancelled. Incoming
  changes also cancel any open delete confirmation. Press Enter or Esc to
  dismiss the notice, then review the refreshed task before editing again.
- Add keeps your draft, including when opened from Kanban. If the parent
  or destination list disappears, Devcord clears the parent and shows a
  notice. Check the destination before creating the task.
- If a sync arrives just as you submit a change, Devcord skips the stale
  action. Review the refreshed screen and repeat the action if needed.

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
generic headers. The listener caches authenticated messages only for the current IMAP connection. An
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

Run `python -m pytest -q tests/test_sync.py tests/test_mail_sync.py tests/test_listener.py tests/test_live_sync.py` to exercise
the offline and simulated Gmail workflows without a real mailbox.
