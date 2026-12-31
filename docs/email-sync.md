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

## Install or upgrade

Use Python 3.10 or newer on each device. Install the sync extra in the
environment that runs `devcord`.

```sh
python -m pip install --upgrade 'special-octo-robot[sync]'
devcord --version
```

For a source checkout, use `python -m pip install --upgrade '.[sync]'`
from the repository root instead.

**Already configured on the development branch?** Close any open Devcord
screens. Run `devcord sync` and check `devcord sync status` before upgrading.
If the listener is running, use `devcord sync stop` before installation
and `devcord sync start` afterward. Keep the same OS user, home directory
and keyring. No new setup, app password or recovery key is needed.

The first database command upgrades older databases to schema 3 after
verifying a backup, even with sync disabled. Devcord 3.0.0 databases
(schema 2) get a `~/.devcord/data.db.pre-activity-*.bak` backup. Schema 1
databases from 2.x get a `~/.devcord/data.db.pre-sync-*.bak` backup.
Existing UUIDs, pending operations and sync checkpoints are preserved.
Older releases cannot open schema 3. The database, operation history and
backups contain unencrypted task data. Protect them and keep your backups.

## Connect two devices

Use a single Gmail account with IMAP and Google 2-Step Verification.
Create a separate [Google app password](https://support.google.com/accounts/answer/185833)
for each device so you can revoke one independently. Some managed accounts
and Advanced Protection accounts restrict app passwords.

### 1. Start with the device that has your tasks

Replace the example address with your Gmail address.

```sh
devcord sync setup --account you@gmail.com --remember
```

Enter that device's **Google app password** at the hidden prompt. Devcord
creates the **Devcord** label in Gmail. Save the generated **Devcord
recovery key** in a password manager before confirming. This key decrypts
the shared workspace. Keep it separate from your mailbox. Never use your
normal Google password or paste secrets into command arguments.

Wait for the first upload to finish. A report of `Applied 0 operations.
Uploaded 0.` is normal when the first snapshot already contains all of your
tasks. The counters measure changes, excluding snapshots. You do not need
to run `devcord sync snapshot` to connect the second device.

### 2. Join on the other device

**Joining replaces all local lists on this device.** Devcord saves a
verified `~/.devcord/data.db.pre-join-*.bak` first. If the device has tasks
or custom lists, you must confirm replacement. Cancel if you need to keep
both workspaces separate. Devcord cannot merge two existing databases.

```sh
devcord sync setup --account you@gmail.com --remember
```

Use the **same Gmail address**, the second device's **own app password**
and the **same recovery key** you saved on the first device. Hidden prompts
display no characters as you type. If you are offered a newly generated
key, cancel and check the account and first upload. After joining,
`devcord lists` should show the shared lists.

### 3. Check the connection

On Linux and macOS, run these commands on each device.

```sh
devcord sync start
devcord sync status
```

Look for `Service   listening`, zero pending operations and a recent last
sync. If the service is still starting, check again in a few seconds.
For a quick test, open `devcord kanban` on one device, then add a task
to the same list on the other and run `devcord sync`. The board should
refresh without being reopened. If the devices are online at different
times, the change arrives when the receiving device next syncs.

### Manual sync and credentials

`--remember` saves both secrets in the OS keyring. If you prefer to
enter them at each sync, omit `--remember` during setup. Run `devcord sync`
on the sending device before shutting it down and on the receiving device
before you start working. This also works on platforms without a listener.

For automation, supply `DEVCORD_GMAIL_APP_PASSWORD` and `DEVCORD_SYNC_KEY`
through a secret manager. The recovery key is a URL-safe base64 encoding
of 32 random bytes. Both variables must be available to the process that
starts the listener if you are using them in place of the keyring.
If setup reports a keyring error, check `devcord sync status` first.
Registration can finish before credential storage fails. If the account
is already configured, use manual sync or the environment variables.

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
log commands never launch the service.

The service exchanges changes on startup, listens for Gmail IMAP IDLE
notifications and renews IDLE every 25 minutes. It checks SQLite every five
minutes for unsent work, including edits in long-running Plan, Focus, Kanban, Add and Edit
sessions. Direct edits and exiting a changed interactive session request
an immediate upload. **Only saved edits sync.** A manual sync or incoming
change can also flush the queue early.

Plan, Kanban and interactive Edit keep changes available for undo until the next
save. Press Ctrl+S while browsing before running `devcord sync` in another
terminal. The listener can only upload edits already saved to SQLite.
All three screens save after 15 seconds without edits, after five minutes of
continuous editing or on normal exit. Creating a task or switching lists
in Kanban also saves pending changes. Single-action commands save immediately.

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

On a configured device, Plan, Focus, Kanban, Edit, Add and the single-action pickers
check SQLite every half second for newly applied remote operations. This
works with both the listener and a manual sync in another terminal.
The screens make no Gmail requests. Local saves, upload acknowledgements
and listener status updates do not interrupt typing.

- When new remote operations arrive, Plan, Kanban and interactive Edit discard
  unsaved changes and redo history, reload and report the number of discarded
  edits. This also applies to changes received for a different list.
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

## Focus

The running timer and unsaved description stay on this device. Each full
minute uses the existing additive time adjustment, so manual corrections
and minutes from another device still count. Pause before switching devices
to avoid timing the same work twice. Save the description with Tab or
Ctrl+S in the editor before syncing.

Focus follows the task across renames. If another device updates its
description during editing, Focus keeps the draft visible and blocks a
conflicting save. Copy your draft before pressing Esc to reload the saved
text. Completion, removal from today's plan or deletion stops the timer.
Whole minutes can still be credited to a removed or completed task. Deletion
prevents further time adjustments. Select another task explicitly with `s`.

## Daily Plan

Upgrade each device and restart its listener to share today's selections.
Press Ctrl+S in Plan, Edit or Kanban before switching devices. The latest
selection or removal wins for each task and calendar day. Each device
interprets the event timestamp in its own time zone. Yesterday's selection
never automatically becomes today's work.

A plan change uses a zero-minute time adjustment with an additional
`plan_selected` flag. Devcord 3.0 can acknowledge this event and continue
processing later edits with unchanged time totals. Older clients have no
plan view and cannot apply selections retroactively after upgrading.
As with other task edits, an older client that independently deleted the
same task may report a missing-task conflict. Upgraded clients ignore
selections for deleted tasks.

Snapshots omit both plan selections and their conflict timestamps. A new
device sees selection events after its starting snapshot. To share a
missing selection again, remove and re-add it on the original device,
then save and sync.

## Statistics

`devcord stats` reads the last seven local calendar days across all lists.
The screen refreshes when another terminal saves work or a sync applies
changes. Viewing a day does not create events or change today's plan.

Each device builds its own history from saved changes and accepted events.
Snapshots omit daily activity, so devices can agree on lifetime totals
while showing different daily totals. Time zone differences can also put
the same event on different dates. Deleting a task or list preserves its
contribution to Statistics until the local seven-day window expires.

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
generic headers. The listener caches authenticated messages only for the
current IMAP connection. An individual message is limited to 20 MiB on
the wire and 64 MiB before compression.

The first setup creates a snapshot. Devcord creates another after 50 change
batches, or on `devcord sync snapshot`. Each includes all lists, task data,
field timestamps and each device's highest continuous operation sequence.
It excludes credentials, local selection, device identity settings and the
seven-day activity table.

When a device joins, the snapshot replaces the local workspace and clears
its previous daily history. Later operations count toward activity on the
receiver's local calendar date for the event. Duplicate deliveries and
superseded status changes add no activity. Changes from outside the seven-day
window still update tasks and sync checkpoints. Devices can have different
daily histories, especially after joining or changing time zones. Expiry is
local and leaves backups and the operation log alone.

Devcord verifies uploads by reading them back and tests restoring snapshots
in memory. Cleanup keeps the two newest verified snapshots, the latest
acknowledgement per device and any operations needed by either snapshot or
an offline device. Older covered messages move to Gmail Trash only when
they carry just the Devcord label and the server supports IMAP MOVE.
Devcord never empties Trash. Offline devices, extra labels and Gmail's Trash
retention can increase storage. Local operation history is retained.

Run `python -m pytest -q tests/test_sync.py tests/test_mail_sync.py tests/test_listener.py tests/test_live_sync.py` to exercise
the offline and simulated Gmail workflows without a real mailbox.
