# Devcord implementation plan · Undo, Plan, Focus and Statistics

**Status — All six phases implemented.** Seven-day Statistics and the
read-only day view are ready for user testing.

**Starting point** — `feature/daily-workflow` from
[`master` at 872521d](https://github.com/geekNero/special-octo-robot/commit/872521d5d83948b21442ec9d4f09853772d74ad1)
(Devcord 3.0.0, SQLite schema 2). Read [AGENTS.md](../AGENTS.md) and
[the sync guide](email-sync.md) before changing behavior.

## Delivery order

| Step | Deliverable | Checkpoint before moving on |
| --- | --- | --- |
| [x] 1 | Kanban undo, redo and deferred saves | Verify real key sequences, cascades, responsiveness and sync races |
| [x] 2 | Reuse the same editing session in Edit | Verify nested tasks, archive, search and immediate CLI actions |
| [x] 3 | Rolling seven-day activity | Verify upgrade, local recording, incoming events and expiry |
| [x] 4 | Daily Plan across lists | Verify selection, switching days and compatibility with existing sync |
| [x] 5 | Focus from today's plan | Verify timing, description editing and interruption handling |
| [x] 6 | Seven-day Statistics | Verify daily totals and read-only day details |

Keep releases, version bumps and unrelated features outside this plan.
Recurring tasks, an all-tasks Focus picker, separate progress notes, Linux
session tracking and permanent undo history are out of scope.

## 1. Kanban first

### Implementation record

[Phase 1 code](https://github.com/geekNero/special-octo-robot/commit/c05ae0da1bdb4be1cfd975221377d32a8b19c86e)
uses `app/undo.py` for action history and `app/kanban.py` for board state,
timing and keyboard controls. Redo transfers the same action between stacks
and reapplies it. There is no second task snapshot. A new edit clears redo.

- The five-minute maximum is enabled. Ctrl+C follows Esc, closing a dialog
  or search first, then saving and exiting from the board. Ctrl+S worked
  with flow control disabled by prompt-toolkit in a Linux pseudo-terminal.
- A local write conflict keeps the batch for correction. Changes to child
  membership invalidate a pending subtree deletion or completion, but an
  independent priority edit on the parent can still save.
- The installed wheel passed 200 tests on Linux, including real key sequences,
  fake-clock deadlines, transaction rollback and simulated incoming sync.
  The ten-edit trace in [test_undo.py](../tests/test_undo.py) recorded no
  SQL during the edits, then one commit and one board reload at save.
- A local, sync-disabled benchmark timed ten one-minute adjustments including
  the final save. Median of seven runs after warm-up, excluding screen rendering,
  was 133 ms before and 12 ms after at 150 tasks, and 352 ms before and 50 ms
  after at 1,500 tasks. These figures are specific to the test machine.

### Option A — one action with the previous state of affected tasks

The board already loads immutable task objects. Keep one working collection
and a stack of pending user actions. Each action stores the intended
operation, list and task identity, arguments, action time, references to
the previous versions of affected tasks, and enough selection state to
restore focus. Retain deleted descendants and any changed parent metadata.
Keep a redo stack. Avoid copying the full board for each edit, creating a
temporary SQLite database or writing a recovery file.

1. Validate against the visible working state, including earlier pending
   changes. A rejected edit or a no-op creates no history entry.
2. Apply the edit to the loaded objects. Record one action per user gesture.
   Moving a card, editing fields, adjusting time, completing a tree and
   confirming a deletion are all undoable.
3. Rebuild derived views from the collection. Preserve search, hierarchy,
   column, scroll and selection where possible. Fall back to a visible
   sibling or parent when a row disappears.
4. `u` restores the affected objects and moves the action to redo.
   `Ctrl+R` reapplies it. A new edit clears redo. Neither action touches
   SQLite. Keep shortcuts inactive while typing in fields or searches.
5. At a save boundary, replay the remaining actions in order in one short
   SQLite transaction. Clear history and reload once after success.

**Example.** A parent has a completed child, an active child and a pending
child. Completing the parent adds one undo entry. Undo restores all three
original statuses and completion times. If saved, the existing recursive
database update still produces one sync status event per changed task.
Replaying a remote parent event must never complete a new child independently
added on another device. Deletion retains the existing subtree content guard.

### Save and discard rules

| Trigger | Expected behavior |
| --- | --- |
| 15 seconds since the last mutation | Save the pending batch. Navigation, search and viewing details do not extend the timer. |
| `Ctrl+S` or normal exit via `q` or Esc | Save outstanding actions. Esc inside a dialog still cancels that dialog. |
| Switch task lists | Save before switching. Navigating within a hierarchy keeps undo available. |
| Create a task or subtask, including Ctrl+N | Commit earlier actions and the creation together. Successful creation ends undo history. |
| Open or cancel Add | No creation and no forced save. The existing inactivity timer still applies. |
| Incoming remote changes | Discard unsaved actions and redo, reload, and show how many actions were lost. |
| Local validation error, lock or failed commit | Roll back the batch, keep the working state and history, show the error and allow retry. Do not exit or switch lists on failure. |
| Process crash | Unsaved edits can be lost. No recovery journal. |

Show pending count, undo, save and countdown in the existing status area.
Show confirmation after saving. Check `Ctrl+S` in terminals with flow control.
A timer may commit accepted changes while a dialog is open. Never submit
unfinished text on a timer. Do not hold a write transaction across user input.

### Implementation notes and boundaries

- **Session ownership.** `app/undo.py` owns the two stacks
  and save rules. Use a monotonic clock for timers. Keep the actual action
  time separately for completion dates, activity and conflict resolution.
- **Display.** Inspect `app/models.py`, `application.list_tasks`,
  `Browser._load` and `Board._load`. Load stable identities and completion
  timestamps internally. Derive child counts, progress, descendants, paths,
  search, sorting and the seven-day Completed column locally. Preserve
  existing JSON fields. Normal edits should cause zero task reloads.
- **Transactions.** Split transaction ownership from mutation in
  `app/application.py`. Keep direct callers' immediate writes. A batch
  holds one `database.write` lock and invokes the same validated mutation
  logic without nested commits. Check task/list identities, affected rows
  and subtree membership against the original state under the lock. Reject
  conflicting edits from another local terminal without overwriting them.
- **Sync.** Pending actions are session-local. Run `journal.record` only
  during a real save with sync enabled. Preserve timestamp ordering and
  allocate contiguous device sequences at commit. An undone action must
  leave no durable operation, activity entry or sequence gap. No Gmail
  transport change is needed for undo.
- **Live refresh.** Reuse `TaskScreen.check_sync`, the remote checkpoint
  and its check inside `database.write`. Handle a remote commit between
  keypress and save just like an incoming refresh. Ignore acknowledgements,
  service logs, local saves and duplicate deliveries. Keep the existing
  protection against stale dialog input becoming shortcuts.
- **Creation.** Route nested `AddForm.create` through the session, including
  rapid entry and creation in another list. Preserve the draft if creation
  fails. No temporary task IDs. Standalone Add still creates immediately.

**Acceptance check.** Drive the real key bindings with a fake clock. Test
undo/redo of mixed-status trees, deletion of the final card, time edits,
undo to empty, invalid edits, failed creation, explicit save, timeout, exit,
list switch and concurrent local and remote writes. Count commits and task
queries over ten edits inside one window. Compare the saved view and sync
operations with the same sequence of immediate edits. Measure a typical
board of about 150 tasks and a larger board before claiming a speedup.

## 2. Extend the session to Edit

### Implementation record

[Phase 2 code](https://github.com/geekNero/special-octo-robot/commit/be2fda22ef0ef0b418ebd1147da095b2af6af399)
moves the shared key bindings, timer, save and sync handling into `Picker`
in `app/terminal.py`. Each interactive session has its own `History`.
`Browser` in `app/picker.py` keeps all tasks for validation, progress and
subtree edits, then builds the visible rows for open tasks or the archive.

- `devcord edit`, `devcord edit ID` and `devcord edit -ar` share the save
  rules above. Undo restores the affected task and its level. Reopening a
  parent leaves its descendants unchanged.
- Single-action pickers, explicit edits such as `devcord edit ID -tm 5`
  and standalone Add still save immediately. The CLI and JSON formats,
  database schema and sync protocol are unchanged.
- All 214 tests passed against both the working tree and the installed wheel.
  The Linux terminal check confirmed that edits stay pending until save
  and that undo, redo and Ctrl+S work with Edit still open. The SQL trace
  for ten local edits showed one commit and one reload at save in each
  screen. Incoming changes were tested with simulated peer operations.

## 3. Seven calendar days of activity

### Implementation record

[Phase 3 code](https://github.com/geekNero/special-octo-robot/commit/df8b1165409eddc253c97566d97f8080c937f3f6)
adds `daily_activity` as a SQLite `WITHOUT ROWID` table keyed by
`(date, task_uuid)`. The `selected` flag defaults to zero and is reserved
for Phase 4. No new commands or sync operation types were added.

| Column | Meaning |
| --- | --- |
| `date` | Local calendar day in YYYY-MM-DD form |
| `task_uuid` | Existing task UUID, unique across lists and devices |
| `selected` | Boolean membership in that day's plan |
| `completed` | Boolean indicating completion on that day |
| `time_spent` | Integer minutes attributed to that day |

- `app/activity.py` records changes in the task transaction. A completion
  counts once per task per day, including newly completed descendants.
  Reopening clears that day's flag only. Signed time corrections apply on
  the day of the adjustment and can leave a negative daily balance. A
  recovered lifetime total carries a `recovered` flag on its time event
  so peers skip daily credit.
- Local actions use the action timestamp, including deferred edits saved
  after midnight. Replay uses the event timestamp in the receiving device's
  time zone. Only accepted changes count. Events outside the window still
  update the task and checkpoint.
- Opening the database, running a terminal session across midnight or
  leaving the listener running expires old rows locally. The window covers
  today and six previous calendar dates. Deleted tasks retain their history
  until expiry. Backups and journal entries have separate retention rules.
- Gmail snapshots omit the table. Replacing a workspace clears its old
  activity and replay adds only operations after the snapshot checkpoint.
  Do not infer past activity from task totals.
- All 227 tests passed from source and from an installed wheel on Linux
  (UTC and Asia/Kolkata respectively), including simulated peer replay,
  rollback, midnight, time zones and expiry. A separate upgrade from the
  Phase 2 checkout preserved UUIDs and pending operations, verified one
  schema 2 backup and counted only newly logged minutes.

## 4. Daily Plan

### Implementation record

[Phase 4 code](https://github.com/geekNero/special-octo-robot/commit/e4a0bb0b662a7e80c369f9e393336b73e9ab8a36)
adds `devcord plan` in `app/plan.py`. Today shows selected open tasks,
Due today suggests other tasks due today and Completed today shows tasks
finished today. No overdue backlog or previous selection carries over.
An open Plan saves pending actions on the original date at local midnight.

- Press `a` to search open tasks in all lists by title, list or parent path.
  Enter adds a match. Within the plan, `/` searches the visible sections.
  Press `T` in Plan, Edit or Kanban to change membership. The deadline and
  active list stay unchanged. Deletion remains a separate confirmed action.
- The cross-list browser keys tasks and parent links by UUID. Each task
  retains its list name and local ID for save-time validation. Plan uses
  the same pending edits, undo, redo and SQLite transaction as Edit.
- Selection and removal use the existing task UUID and event timestamp.
  A zero-minute `task.time_adjust` with a boolean `plan_selected` can pass
  through Devcord 3.0 without blocking the next sequence. New clients
  handle the selection separately from time. The latest event wins per
  local day and task. Plan clocks expire with activity. Snapshots omit
  both, so a join can miss selections before the starting snapshot.
- All 241 tests passed from source and an installed wheel on Linux.
  A pseudo-terminal check exercised cross-list selection, undo, redo,
  Ctrl+S and removal without deleting the task. A separate two-database
  check with the actual 3.0.0 checkout at 872521d verified duplicate
  replay, later edits and time adjustments in both directions.

## 5. Focus

[Phase 5 code](https://github.com/geekNero/special-octo-robot/commit/8051ed785bbc866711728aeb74aaa328cf4a8bc2)
adds `devcord focus` and `F` in Plan. Both require an unfinished task
selected for the current local day. Plan saves pending changes before
opening Focus. Enter in Plan still changes status.

- Choosing a task starts its timer and preserves status. Space pauses or
  resumes, `s` switches, `c` completes the subtree and `q` exits. Tab opens
  the existing description. Tab or Ctrl+S saves it and Esc discards the
  draft. The editor moves below the timer on narrow screens.
- Each full minute uses the existing additive task adjustment. A monotonic
  timer retains remaining seconds per task across pauses and switches
  within the screen. Only committed minutes are acknowledged. At midnight
  cap the interval at the local day boundary and require a new selection.
  Partial minutes expire on exit or at midnight.
- SQLite changes refresh task data by UUID. Remote completion, removal
  or deletion stops timing. Preserve an open draft and block conflicting
  saves. Focus uses existing task events and daily activity columns.
- All 261 tests passed from source and an installed wheel on Linux. Tests
  cover two-database sync, midnight, terminal interruption, manual time
  adjustments and failed writes. Linux pseudo-terminals exercised the wheel
  at 40×14, 40×18 and 100×24. One real minute saved while the description
  remained a draft. Saving it and exiting left exactly one minute on disk.

## 6. Statistics

[Phase 6 code](https://github.com/geekNero/special-octo-robot/commit/e9a91f35e350b76113ffa800ae30838b4f3407c5)
adds `devcord stats` in `app/stats.py`. The overview pairs each day's
duration bar with its completion count, including days with no activity.
The longest positive day sets the scale. Negative adjustments remain
visible in the numbers. The screen shows totals for seven local dates
and time by list, beside the chart on wide terminals and below it on
narrow terminals.

- Use ↑ and ↓ to select a day, Enter to view its tasks, Esc to return
  and `q` to quit. Page Up and Page Down scroll through lists or tasks.
- The query reads saved time and completions from `daily_activity`.
  A task selected for Plan alone has no effect. Current names come from
  a left join on the task UUID. Missing tasks retain their contributions
  under “Deleted tasks” until the local window expires.
- The screen refreshes after a local or synced change and at midnight.
  An open day stays selected until it expires. Reviewing history leaves
  Plan untouched. There are no new tables, snapshot fields or sync events.
- All 275 tests passed from source and an installed wheel on Linux. Checks
  covered calendar boundaries, expiry, signed corrections, completion and
  reopening, list deletion, duplicate replay and read-only navigation.
  Pseudo-terminal checks at 40×14 and 100×24 exercised the installed command.
  A separate CLI time adjustment refreshed weekly and daily totals live.

## Verification for each implementation step

Use disposable homes and test databases. Extend the existing picker, board,
CLI, migration and two-device sync tests. Exercise both sync-disabled and
configured installations. Run `python -m pytest -q`, `ruff check .` and
`ruff format --check .`. Before release, repeat the installed-wheel checks
in CI and test Linux and macOS terminals. Update the README, command help,
sync documentation and release notes with the behavior actually shipped.
