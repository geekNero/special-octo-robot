# Unreleased

- On Linux and macOS, configured devices with saved or environment credentials
  now start a Gmail listener on the next regular command. It receives changes
  through IMAP IDLE, uploads saved edits every five minutes while working,
  and flushes on exit. Use `devcord sync disable` for manual-only sync.
- Added `sync start`, `sync stop`, `sync log` and `sync status --json`.
- Kanban, Edit, Add and task pickers now refresh as remote changes arrive.
  Searches and Add drafts stay open. Devcord cancels stale edits and
  pending delete confirmations before they can affect another task.
- Optional Gmail sync shares all lists using encrypted messages.
  Run `devcord sync setup` to begin. See [the setup guide](docs/email-sync.md)
  for backup, recovery key and device enrollment instructions.
- Offline edits to the same field use the latest timestamp. Time adjustments
  accumulate. Conflicting deletions stop replay to protect local edits.
- The database upgrades to schema 2 with a verified backup. Earlier releases
  cannot open the upgraded database.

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
