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
  application. The backup retains old activity data, including the per-task
  `time_spent` column from 1.1.0. Protect it and
  remove it when you are satisfied with the upgrade. Devcord no longer accesses
  the OS keyring. Any existing API token there must be removed separately.
- Unexpected tables, invalid references or unsupported database versions stop
  the upgrade. The database transaction rolls back. Keep the backup if this happens.
- To roll back, stop Devcord, save the new database elsewhere, restore the
  backup as `data.db` in a clean Devcord data directory, and reinstall 1.x.
  Restore a personal copy of the old config if you need integration settings.
  Changes after the upgrade are absent from the backup. Never use 1.x against
  the upgraded database.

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

### Dates and filters

- Use `--date 31/12/2026`, `--deadline 2026-12-31` or a signed offset like `-dt +3`.
- When adding or editing, `--today` and `--week` set the deadline to today or Sunday.
  When listing, weeks run Monday through Sunday.
- Filter by `-lb LABEL`, `-p PRIORITY`, `-i` (in progress), `-pd` (pending)
  and `-c` (completed). Date filters use the completion date for completed
  tasks and the deadline for open tasks.
- Use `-st` to include subtasks or `devcord task -st` to pick a task and view its subtree.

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
