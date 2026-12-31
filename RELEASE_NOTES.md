# Devcord 3.1.0

- `devcord stats` shows seven days of time bars and completion counts,
  weekly totals and time by list. Select a day with ↑ or ↓ and press
  Enter to review individual tasks. Esc returns to the week. Deleted
  tasks still count until their activity expires.
- Start `devcord focus` or press `F` in Plan to time an unfinished task
  selected for today. Space pauses, Tab edits the task description,
  `s` switches tasks and `c` completes the task and its subtasks. Focus
  saves whole minutes and stops at local midnight.
- `devcord plan` brings together selected work, other tasks due today and
  today's completions across all lists. Press `a` to find open tasks or
  subtasks. Press `T` in Plan, Edit or Kanban to toggle a selection.
  Selections start fresh each local day and leave deadlines unchanged.
- Saved selections sync between upgraded devices. Snapshots omit them, so
  a new device can miss selections from before its starting snapshot.
- Devcord records seven local calendar days of task completions and signed
  time adjustments. Only saved changes count. Tracking starts at upgrade
  and preserves existing lifetime totals.
- The first database command creates a verified backup before upgrading
  existing databases to schema 3. Close open screens and stop a running
  sync listener before upgrading. Restart it afterward. Earlier releases
  cannot open schema 3.
- Sync uses existing task events for activity. Gmail snapshots exclude
  daily history, so a newly joined device can have incomplete daily totals.
- Plan, Kanban and interactive Edit support undo (`u`), redo (Ctrl+R) and manual
  save (Ctrl+S). One undo restores an entire deleted or completed subtree,
  including hidden tasks. Undo also works in the completed archive.
- All three screens save after 15 seconds without edits, after five minutes of
  continuous editing or on exit. Creating a task or switching lists in
  Kanban also saves. Each save clears undo and redo.
- Incoming sync discards unsaved edits in Plan, Kanban and Edit. Other commands and devices see
  saved changes only. Standalone Add, single-action pickers and direct
  CLI edits still save immediately.

# Devcord 3.0.0

Devcord can now sync all your task lists through Gmail. You can finish
work on one computer, shut it down after uploading, and pick up on another.
Sync is optional. Local use still works offline without an account.

## What's new

- **Encrypted sync.** Devcord sends changes through a dedicated Gmail
  label using IMAP. It keeps verified snapshots for new devices and moves
  obsolete messages to Trash when safe. No separate server is required.
- **Offline editing.** Saved changes queue locally and retry on reconnect.
  The latest edit wins per field. Time adjustments accumulate. A conflicting
  deletion stops the sync to protect independent edits.
- **Background sync on Linux and macOS.** The listener receives changes
  through IMAP IDLE. Direct edits and closing a changed session request
  an upload. Long sessions check for unsent edits every five minutes.
- **Live refresh.** Kanban, Edit, Add and task pickers update in place.
  Devcord keeps searches and Add drafts where possible. It cancels open
  delete confirmations and discards unsaved edits to tasks that changed.
- **Service controls.** Use `devcord sync status`, `devcord sync log` and
  `devcord sync status --json` to monitor sync. Use `devcord sync disable`
  for manual sync and `devcord sync start` to turn the listener back on.

## Upgrade notes

- **Database upgrade.** Opening a 2.x database upgrades it to schema 2
  even with sync off. Keep the verified `~/.devcord/data.db.pre-sync-*.bak`
  backup. Older releases cannot open schema 2. A backup only contains
  changes saved before the upgrade.
- For local use, run `python -m pip install --upgrade special-octo-robot`.
  For sync, run `python -m pip install --upgrade 'special-octo-robot[sync]'`.
  If you already set up sync on the development branch, stop the listener
  before upgrading and restart it afterward. Your existing setup carries over.
- **First setup.** Run `devcord sync setup --remember` on the device with
  the lists you want to share. Save its recovery key. Joining on another
  device backs up and replaces that device’s lists. Read the
  [Gmail sync guide](docs/email-sync.md) before joining.
- Direct task-ID commands and JSON fields, including `time_spent` in minutes,
  remain compatible. Use the ID returned on each device because local IDs
  can differ.

# Devcord 2.2.1

- Pending now uses lavender, In Progress sky blue and Completed mint.
  A darker selection background improves contrast on highlighted cards.
- Priorities progress from cool gray (P1) and teal (P2) to gold (P3),
  orange (P4) and bold coral (P5). Run `devcord legend` to see the colors
  in your terminal.

# Devcord 2.2.0

- Open `devcord kanban` to browse tasks by status. Move a card with
  Shift+Left/Right or H/L. Press `a` to create a task, `A` to add a subtask,
  `s` to open a nested board or Tab to switch lists. The board shares the
  editor's shortcuts and the add form. Press `?` for all controls.
- The board shows seven days of completed tasks at the top level. Press
  `v` for the full history. Narrow terminals show one column at a time.
- Task trees now show status icons, priority colors, relative deadlines and
  progress on direct subtasks. A separate Σ total includes time on all
  descendants, even those hidden by filters. JSON keeps each task's own minutes.
- Command help distinguishes filters from edits. `list -t` filters by date,
  and the description option `-d` is only available on commands that can
  add or edit a task.

# Devcord 2.0.0

Devcord 2.0 brings task selection and editing into one keyboard-driven screen.
Search across subtasks, update several tasks in a row, and see where your time
went. Everything runs locally with Python 3.10+ and SQLite.

## Breaking changes

- Removed the Jira integration, including the `jira` command, sync and credential
  setup.
- Removed Linux session tracking, the `session` command, application monitoring
  and session tables. Historical session records remain in the pre-upgrade
  database backup. Recorded minutes on individual tasks are preserved.
- Human-readable task lists now group tasks by status and omit task IDs.
  Use `devcord list --table` for the table layout or `devcord list --json`
  for IDs and other machine-readable fields.

## Create tasks from the keyboard

Run `devcord add`, type a title and press Enter. For more detail, press Tab
to set a deadline, priority, label, description or initial status. Choose a
parent with `s`, change the destination list with `L` or preview with Space.

Ctrl-N saves a task and starts a fresh draft under the same parent in the same
list. Esc discards only the current draft. Options such as `--today -p 4`
prefill the form. Supplying a title still skips the form for scripts and quick
commands.

## Edit tasks from one screen

Run `devcord edit` and use the arrow keys to move between tasks, enter a
subtask list or return to its parent. Changes save immediately. The highlight
follows the selected task when an edit changes its position.

| Key | Action |
|---|---|
| `/` | Search titles across all levels with fuzzy matching and parent paths |
| Space | Inspect the full title, description, status, deadline, label, priority, time and subtask progress |
| Enter | Start a pending task or complete an active one |
| `i`, `c`, `p` | Set in progress, completed or pending directly |
| `n`, `e`, `b` | Edit the title, description or label in a popup |
| `d` | Preview a deadline before saving, or leave it blank to clear it |
| `r`, `t` | Set priority or adjust time spent in minutes |
| `x` | Review how many subtasks will be deleted and confirm |
| `?`, `q` | Show shortcuts or quit |

In search results, Enter focuses a task without changing its status. Esc
restores the previous selection. The deadline popup accepts dates, signed
offsets such as `+3`, and words such as `today`, `tomorrow` and `Friday`.

Completing or deleting a task also affects its descendants. To reopen a task,
run `devcord edit --archive` and press Enter. Its subtasks keep their statuses.

## Choose a view

- `devcord list` shows in-progress tasks first, followed by pending tasks.
- `--compact` fits more tasks in a narrow terminal. `--agenda` groups work by
  deadline. `--table` shows the traditional columns.
- `--subtasks` displays a tree with a separate line for each task's details.
  A badge such as `2/5` in the list counts completed direct subtasks.
- List headers summarize the displayed tasks and their recorded time.
  Narrow windows hide secondary columns to keep titles readable.
- Set `DEVCORD_VIEW` to `grouped`, `compact`, `agenda` or `table` to choose a
  default. The same layouts work with `devcord list --today` and `devcord list --week`.

## Commands and automation

- Use `add`, `list` and `edit` for everyday work. Use `lists` to create,
  select, rename and remove lists.
- Commands such as `devcord edit -p 3` and `devcord edit -c` let you pick a task
  once and exit. Supply an ID to skip selection.
- The original `task`, `tasks` and `tables` commands remain available.
  Scripts can still use `-tb`, `-id` and `-tm`. Positive and negative minute
  adjustments apply only to the targeted task.
- JSON output keeps list-local task IDs, parent IDs and integer `time_spent`
  values in minutes, independent of the selected display layout.
  Plain-text and file exports are also available.

## Storage and reliability

- Task lists, the selected list and tasks now live in a shared SQLite schema.
  Task IDs remain stable within each list, even when lists share the same IDs.
- Automatic upgrades verify a backup before replacing existing tables,
  preserve task relationships and recorded minutes, and roll back on invalid
  references. A recovery utility can restore missing minutes from backups
  made by early development builds.
- Completing or deleting a task tree runs in one transaction. File exports
  protect Devcord's database and configuration files from accidental overwrite.
- Runtime dependencies are now Click, Rich and prompt_toolkit. CI builds and
  tests the installed wheel on Python 3.10, 3.12 and 3.14.
