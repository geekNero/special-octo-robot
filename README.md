# Devcord

Devcord is an offline task manager for Python 3.10+. It stores tasks in SQLite
under `~/.devcord/data.db`. It needs no account, network access or background service.

## Install this branch

From the checkout in a virtual environment, run `python -m pip install .`.
Run `devcord --help` for commands or `devcord task --help` for editing options.

## Upgrading from 1.x

Stop any running tracker with the **old** version before upgrading. Close other
Devcord processes. Use the same local time zone you used when saving deadlines.
Run `devcord init --migrate` to upgrade explicitly. The first command that uses
the database also upgrades it automatically.

- The upgrade creates a verified SQLite backup alongside the original database,
  named `data.db.pre-v2-*.bak`. Its location is printed on standard error.
- Task lists, list-local IDs, parent relationships and imported Jira tasks are
  kept. The selected list now lives in the database. Old integration settings
  are removed from the JSON configuration.
- Session tracking, activity history and Jira sync are removed from the live
  application. Per-task minutes from 1.1.0 are kept independently of session
  history. Protect the backup because it still contains the old activity data.
  Devcord no longer accesses
  the OS keyring. Any existing API token there must be removed separately.
- Unexpected tables, invalid references or unsupported database versions stop
  the upgrade. The database transaction rolls back. Keep the backup if this happens.
- To roll back, stop Devcord, save the new database elsewhere, restore the
  backup as `data.db` in a clean Devcord data directory, and reinstall 1.x.
  Restore a personal copy of the old config if you need integration settings.
  Changes after the upgrade are absent from the backup. Never use 1.x against
  the upgraded database.

### Recover minutes from an earlier development build

Skip this section if you are upgrading directly from 1.x with the fixed code.
Earlier builds on this branch omitted `time_spent` when importing 1.1.0 tasks.
Updating the code alone cannot reconstruct those totals. Before starting
Polybar again, close Devcord and find the original backup.

```sh
ls -lt ~/.devcord/data.db.pre-v2-*.bak
```

From the updated checkout, use the backup created by the successful 1.x upgrade.
Replace `EXAMPLE` with its actual suffix. Never copy the old database over the live one.

```sh
python -m app.recovery "$HOME/.devcord/data.db.pre-v2-EXAMPLE.bak"
devcord list --subtasks
```

The helper opens the source read-only and makes a separate snapshot of your
current database before writing. It matches imported tasks by original list
name and task ID, even if a task title changed. It copies only nonzero minute
totals into tasks with zero minutes and reports skipped rows. It leaves new
tasks and existing nonzero totals alone. Check skipped rows manually if you
renamed lists or logged time since upgrading. Keep both backups until verified.

## Quick start

```sh
devcord add "Prepare release" --today -p 4 --label work
devcord list
devcord add "Run tests" --subtask
devcord list --subtasks
devcord edit
devcord start
devcord edit --deadline +2
devcord done
devcord list --completed --json
```

Run `devcord edit` to choose an action first, then choose a task by title.
`start` marks a task in progress. Completing or deleting a task also affects
all its descendants. To reopen a task, choose **Reopen completed task** in the edit menu.

## Command reference

| Action | Short form | Original syntax |
|---|---|---|
| Add | `devcord add "Read"` | `devcord tasks -a "Read"` |
| Show open tasks | `devcord list` | `devcord tasks -l` |
| Filter by date | `devcord today`, `devcord week` | `devcord tasks -l -t`, `devcord tasks -l -w` |
| Start | `devcord start` | `devcord task -i` |
| Complete | `devcord done` | `devcord task -c` |
| Delete | `devcord delete` | `devcord task -dl` |
| Rename | `devcord edit -n "Write"` | `devcord task -n "Write"` |
| Show lists | `devcord lists` | `devcord tables -l` |
| Create list | `devcord lists create work` | `devcord tables -a work` |
| Select list | `devcord lists use work` | `devcord tables -sl work` |
| Rename list | `devcord lists rename work office` | `devcord tables -n work` |
| Remove inactive list and its tasks | `devcord lists delete office` | `devcord tables -dl office` |

Pass `-tb NAME` to work in another list without selecting it. Spaces in new
list names become underscores. Use `-d` to edit a description in your editor.
Use `-p 0` to clear a priority, or choose 1 through 5. See `devcord legend`.

### Task list views

| Command | Layout |
|---|---|
| `devcord list` | Group by status, with in-progress tasks first |
| `devcord list --compact` | One line per task, with long titles shortened to fit a narrow terminal |
| `devcord list --agenda` | Group by deadline, from overdue through unscheduled |
| `devcord list --table` | Traditional table with priority, status, deadline and time |
| `devcord list -st` | Task tree, omitting empty metadata |
| `devcord list --json` | Flat array for i3, Polybar and scripts |

Use the same views with `today`, `week` and `tasks -l`. A bare `--table` shows
the table layout. The existing `--table Lab` still selects the Lab list.
Combine them with `devcord list -tb Lab --table` or `devcord list --table Lab -o table`.

The header counts the displayed tasks and their recorded time. Child tasks
do not contribute to parent time. A badge such as `1/3` counts completed
direct subtasks out of all direct subtasks, including those hidden by filters.
The priority color and description marker are explained in `devcord legend`.
Narrow terminals hide less important columns to leave room for titles.

To change your default, set `DEVCORD_VIEW` to `grouped`, `compact`, `table` or
`agenda` in your shell. For example, use `export DEVCORD_VIEW=compact` in an i3
terminal. A view flag overrides that setting. Use `--grouped` to return to
status groups for one command. `-st` selects the tree for human-readable
output. JSON always preserves the original order, IDs, dates and minutes,
regardless of view or terminal width.

### Dates and filters

- Use `--date 31/12/2026`, `--deadline 2026-12-31` or a signed offset like `-dt +3`.
- When adding or editing, `--today` and `--week` set the deadline to today or Sunday.
  When listing, weeks run Monday through Sunday.
- Filter by `-lb LABEL`, `-p PRIORITY`, `-i` (in progress), `-pd` (pending)
  and `-c` (completed). Date filters use the completion date for completed
  tasks and the deadline for open tasks.
- Use `-st` to include subtasks or `devcord task -st` to pick a task and view its subtree.

### Time spent

Use **Add time spent** in `devcord edit` or run `devcord task -tm 5` and pick
a task. Minutes accumulate. Use a negative number to correct an entry.
No background session tracker runs. The human-readable list shows minutes
without task IDs.

Polybar and agents can use the same commands as in 1.1.0, without a picker.

```sh
devcord tasks -l -i -st -tb Lab -o json
devcord task -tb Lab -id 42 -tm 5
```

The JSON includes the list-local `id` and integer `time_spent` in minutes.
The second command adds five minutes to task 42 in Lab. The equivalent long
options are `--table Lab --task-id 42 --time 5`.

### Interactive use and scripting

Run `devcord edit` to pick an action and then a task. For changes such as
renaming or setting a deadline, enter the new value after selecting the task.
Supplying an action directly, as in `devcord edit -p 3` or `devcord task -d`,
opens the task picker immediately. Use `-ar` to pick from completed tasks.

- Move up and down with the arrow keys or type to search by title.
- Press Right to open subtasks and Left to return to the parent list.
- Press Enter to select or Esc to cancel either menu.
- Use `devcord add "Child" -st` to pick a parent interactively.

For scripts, pass a list-local ID to skip the picker, for example
`devcord edit 1 -p 3`, `devcord task -id 1 -c` or `devcord add "Child" --parent-id 1`.

Use `devcord list --json` or `devcord tasks -l -o json` for a flat array with
parent IDs, nulls for missing values and dates in DD-MM-YYYY format. Empty lists
return `[]`. Use `-o text` for plain text and `--path FILE` to write an export.
Errors go to standard error with a nonzero exit code.

## Development

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r dev-requirements.txt
python -m pytest -q
ruff check .
ruff format --check .
```

Tests use disposable home directories. To manually try commands without
touching the normal database, set `DEBUG=True` to use `~/.devcord/test.db`.
CI also builds and tests the installed wheel outside the checkout.
