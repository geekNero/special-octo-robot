# Email sync development

## Phase 1 — Offline operations

The CLI remains local. This branch has no Gmail connection, background
process or sync command. Opening a schema 1 database creates a verified
`data.db.pre-sync-*.bak` backup before upgrading to schema 2. Use a copy
of your data for testing since older releases cannot open schema 2.

All lists and tasks have internal UUIDs. Integer task IDs remain local to
each list, including in JSON and the commands used by Polybar. The selected
list stays local unless a remote deletion removes it. In that case the first
remaining list becomes active.

The Python API in `app.sync` is for the upcoming transport and its tests.

1. Start from the same task and list data, including UUIDs. Call `enable`
   separately on each device. For a restored snapshot, supply the snapshot's
   checkpoint as `baseline`. Device credentials, device identity, selection
   and local queue must never be cloned from another active device.
2. Each successful edit records its operations in the same SQLite write
   transaction. Recording is off until enabled. A device UUID and an increasing
   sequence number identify each operation.
3. Read `pending` in sequence order. Send that batch and call `acknowledge`
   with the same operations only after successful delivery. Later edits
   remain pending. A failed delivery can be retried.
4. Pass an authenticated, ordered batch to `replay`. Replays are atomic.
   Received operations do not enter the outgoing queue. Repeated operations
   are skipped. Missing sequences, conflicting edits or integrity errors
   roll back the batch. Keep the original batch for retry or review.

Time changes are signed minute deltas. Changes to independent fields merge.
An incompatible change to the same field blocks replay. Deletion compares
the affected content, including subtasks, before removing anything. An
interactive conflict resolver is outside this phase.

Run `python -m pytest -q tests/test_sync.py` to simulate two devices without
network access.

## Planned Gmail retention

Use a dedicated Gmail label and encrypted messages uploaded through IMAP
APPEND. A snapshot must include all shared lists, task data and the per-device
sequence numbers returned by `checkpoint`, read in the same SQLite transaction.

After upload, download, authenticate and verify the new snapshot. Keep a
previous verified snapshot for recovery. Retain the operations needed to replay
from either snapshot and any operations still needed by offline devices.
Only prune a batch if every operation in it is covered. Never remove pending
local edits. Before replacing an offline device's state from a snapshot,
preserve and reconcile its unsent work.

This policy limits normal history without a hard storage cap. Unacknowledged
devices can extend retention. Removing a Gmail label alone may leave messages
in All Mail. Cleanup must target only verified Devcord messages and account
for Gmail's deletion and Trash behavior. Phase 1 deletes no Gmail data.
