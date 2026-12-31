# Devcord

Devcord is an offline task manager for Python 3.10+. It stores tasks in SQLite
under `~/.devcord/data.db`. Local use needs no account, network access or
background service. Optional Gmail sync exchanges encrypted edits across
devices.

## Install

The PyPI package is `special-octo-robot`. It installs the `devcord` command.
Choose one installation in your Python environment.

| Use | Command |
|---|---|
| Local tasks only | `python -m pip install --upgrade special-octo-robot` |
| Local tasks and Gmail sync | `python -m pip install --upgrade 'special-octo-robot[sync]'` |

**Upgrading from Devcord 3.0.0 or 2.x?** Close open task screens. If you
use sync, run `devcord sync` and `devcord sync stop` before installing.
The first command that opens the database creates a verified backup and
upgrades it to schema 3. Older releases cannot open the upgraded database.
Run `devcord sync start` afterward to resume a previously running listener.
Your existing sync setup still works.

## Quick start

```sh
devcord add "Prepare release" --today -p 4 --label work
devcord list
devcord add "Run tests" --subtask
devcord list --subtasks
devcord plan
devcord focus
devcord stats
devcord kanban
devcord edit
devcord edit -i
devcord edit --deadline +2
devcord edit -c
devcord list --completed --json
```

Run `devcord add` without a title to open the creation form. Type a title
and press Enter, or press Tab to choose options before creating the task.

Run `devcord edit` to browse open tasks. Highlight a task and press Space to
inspect it, Enter to start it, or `?` to see the shortcuts. Use
`devcord edit --archive` to find a completed task and press Enter to reopen it.

## Daily Plan

Run `devcord plan` to choose work across all lists. Press `a`, type part
of a task title, list name or parent path, then press Enter to add it.
Use ↑ and ↓ to choose between matches. The picker includes open subtasks.
Adding a task leaves its deadline and the active list alone.

- **Today** contains your selected open tasks. Start a new day with an
  empty selection. You can always find unfinished work again with `a`.
- **Due today** suggests other open tasks with today's deadline. Press
  `T` to move one into Today. Removing it returns it to the suggestions.
- **Completed today** shows tasks finished today across all lists. Press
  Enter to reopen one. Each task appears in just one section.

| Key | Action |
|---|---|
| `a` | Search all lists for an open task to add |
| `T` | Toggle today's selection in Plan, Edit or Kanban |
| `/` | Search the tasks currently shown in Plan |
| `F` | Save the plan and start Focus on the highlighted task in Today |
| Space | View details, including the list and full task path |
| Enter | Start, complete or reopen the highlighted task |
| `n` `d` `e` `r` `b` `t` | Edit title, deadline, description, priority, label or minutes |
| `u` / Ctrl+R / Ctrl+S | Undo, redo or save |
| `?` / Esc / `q` | Show shortcuts, cancel input or quit |

**Use T to remove a task from the plan.** The `x` shortcut deletes the
task and its subtasks after confirmation. Plan shares Edit's 15-second
idle save, five-minute maximum and save on exit. At local midnight an
open Plan saves accepted changes against their original day and refreshes.

## Focus

Press `F` on an unfinished task in **Today** or run `devcord focus` and
type part of its title, list or parent path. Use ↑ and ↓ to pick a result
and Enter to start timing. If the picker is empty, open `devcord plan` and
press `a` to choose a task. A deadline alone doesn't put a task in Focus.

The timer starts immediately and leaves the task's status unchanged. The
screen shows elapsed time, today's total, lifetime total and progress on
direct subtasks. The description sits beside the timer or below it on
narrow terminals.

| Key | Action |
|---|---|
| Space | Pause or resume timing |
| Tab | Edit the existing description. Enter inserts a new line |
| Tab or Ctrl+S in the editor | Save the description and return to the timer |
| Esc in the editor | Discard the draft and reload the saved description |
| `s` | Pause and choose another planned task. Esc returns to the paused task |
| `c` | Complete the task and its subtasks immediately and leave Focus |
| `q` or Esc | Leave Focus and return to Plan or the shell |

Devcord adds each full minute to the task. Leftover seconds stay with
each task across pauses and switches until you leave Focus or the local
day ends. At midnight the timer stops. Choose a task from the new day's
plan to start again. Focus saves directly, outside Plan's undo history.

If another device completes, removes or deletes the task, the timer
stops and any description draft stays on screen. A conflicting description
edit also blocks saving. Copy any text you want to keep before pressing
Esc to load the latest version.

## Optional Gmail sync

Use one Gmail account for all devices. Each device can work offline.
Changes to **all lists** travel through the Devcord label in Gmail, so the
devices can be online at different times. Each keeps its own selected list.

1. Install the sync extra above on both devices. Enable Google 2-Step
   Verification and create an [app password](https://support.google.com/accounts/answer/185833)
   for each device.
2. Start on the device whose lists you want to share. Run
   `devcord sync setup --remember`, enter your Gmail address and app password,
   and save the generated recovery key in a password manager. Wait for setup
   to finish.
3. **Joining replaces the other device’s local lists after backup.** There
   is no automatic merge. On that device, run the same setup command with
   the same Gmail address and recovery key, using its own app password.
4. On Linux and macOS, run `devcord sync start` on both devices, then
   `devcord sync status`. Look for `listening`. The listener also starts
   with the next regular task or list command when credentials are saved.

Press Ctrl+S in Plan, Kanban or Edit before running `devcord sync` to wait for
pending uploads. Plan, Focus, Kanban, Edit, Add and task pickers refresh when new changes
arrive. **Incoming sync discards unsaved edits in Plan, Kanban and Edit**, even
when the remote change affects a different list.

Upgrade both devices to share plan selections. Selections travel as saved
changes and are excluded from snapshots. A newly joined device can miss
selections made before its starting snapshot.

Already using sync? Keep your existing setup. See the
[setup and recovery guide](https://github.com/geekNero/special-octo-robot/blob/master/docs/email-sync.md) for upgrades, manual sync,
credential storage and troubleshooting.

## Seven-day statistics

Run `devcord stats` to review today and the six preceding local dates
across all lists. Each row pairs a time bar with the number of tasks
completed that day. The longest positive day fills the bar. Zero and
negative totals leave it empty. The summary shows total time and
completions for all seven days. **Time by list** appears beside the chart
on wide screens and below it on narrow screens.

| Key | Action |
|---|---|
| ↑ / ↓ | Select a day or move through its tasks |
| Enter | Open the selected day's read-only breakdown |
| Page Up / Page Down | Scroll through lists or a long day of tasks |
| Esc | Return to the week or close the overview |
| `q` | Quit Statistics |

The day view shows tasks with a completion or a nonzero time total for
that date. A check mark means the task was completed that day, even if
you reopened it later. A dash means no completion was recorded that day.
Adding a task to Plan alone leaves it out of Statistics.

History starts when you upgrade. Existing lifetime totals stay intact.
Only saved changes count.

- Each task counts once per day, including subtasks completed with a parent.
  Reopening clears the completion for that day only.
- A correction such as `devcord edit 12 -tm -5` subtracts five minutes from
  today's activity and the lifetime total. Today's minutes can be negative.
- In Plan, Kanban and Edit, the action time determines the day, even when you save
  after midnight. Undoing an unsaved change leaves no activity.
- Renamed tasks and lists use their current names. Deleting a task or
  list leaves its contributions under **Deleted tasks** until they expire.
  Each device expires old activity locally. Gmail snapshots omit this history,
  so a newly joined device can have less activity than the original.

## Command reference

| Action | Short form | Original syntax |
|---|---|---|
| Add | `devcord add "Read"` | `devcord tasks -a "Read"` |
| Show open tasks | `devcord list` | `devcord tasks -l` |
| Filter by date | `devcord list -t`, `devcord list -w` | `devcord tasks -l -t`, `devcord tasks -l -w` |
| Start | `devcord edit -i` | `devcord task -i` |
| Complete | `devcord edit -c` | `devcord task -c` |
| Delete | `devcord edit` then `x` and `y` | `devcord task -dl` |
| Rename | `devcord edit -n "Write"` | `devcord task -n "Write"` |
| Show lists | `devcord lists` | `devcord tables -l` |
| Create list | `devcord lists create work` | `devcord tables -a work` |
| Select list | `devcord lists use work` | `devcord tables -sl work` |
| Rename list | `devcord lists rename work office` | `devcord tables -n work` |
| Remove inactive list and its tasks | `devcord lists delete office` | `devcord tables -dl office` |

Pass `-tb NAME` to work in another list without selecting it. Spaces in new
list names become underscores. On `add` and `edit`, `-d` edits a description.
Use `-p 0` to clear a priority, or choose 1 through 5. See `devcord legend`.

### Interactive Kanban board

Run `devcord kanban` to open the current list or `devcord kanban -tb Lab`
to open Lab. The board starts with top-level tasks in Pending, In Progress
and Completed. Completed shows the last seven calendar days, including today.
Press `v` to see the entire archive. Subtask boards always show all completions.

| Key | Action |
|---|---|
| ↑ ↓ or `k` `j` | Select a card in the current column |
| ← → or `h` `l` | Browse columns without changing tasks |
| Shift+← Shift+→ or `H` `L` | Move the card one column and follow it |
| Enter | Start a pending task, complete an active task or reopen a completed task as pending |
| `p` `i` `c` | Set pending, in progress or completed directly |
| `s` / Backspace | Open a card's subtasks or return to its parent board |
| `a` / `A` | Open the add form at this level or under the selected card |
| `T` | Add to or remove from today’s plan |
| Tab | Search and switch lists for this board only |
| `/` | Search across the visible columns at this level. Enter focuses a match |
| Space | View task details |
| `n` `d` `e` `r` `b` `t` | Edit title, deadline, description, priority, label or minutes |
| `x` | Confirm deletion of a task and its subtasks |
| `u` / Ctrl+R | Undo or redo the last unsaved action |
| Ctrl+S | Save all pending changes and clear undo history |
| `?` / Esc / `q` | Show shortcuts, cancel a dialog or quit the board |

**Kanban saves after 15 seconds without edits**, or after five minutes of
continuous editing. The status line shows the pending count and countdown.
Navigation and search do not reset the timer. Press Ctrl+S while browsing to
save now. Creating a task, switching lists or quitting the board also saves
pending edits. Each successful save clears undo and redo. A failed save
leaves the edits available for correction and retry.

Moving into Completed completes the entire subtree. Press `u` once to undo
a completion or deletion, including its subtasks. Reopening a task with a
status shortcut affects only that card. Use `H` and `L` if your terminal
intercepts Shift+Arrow.

**Incoming sync discards pending board edits.** Save before manually syncing
or switching devices. Other terminals see changes only after a save. A crash
can lose unsaved edits. Standalone Add and single actions save immediately.

The add form uses the same shortcuts as `devcord add`, including Tab for
options and Ctrl-N to create another task. New drafts start pending.
After Enter, the board follows the new card to its list and level.

At 100 columns or more, cards show detailed metadata and progress bars.
From 70 to 99 columns, the board condenses the cards. Narrower panes show
one column at a time with tabs for all three statuses.

### Task list views

| Command | Layout |
|---|---|
| `devcord list` | Group by status, with in-progress tasks first |
| `devcord list --compact` | One line per task, with long titles shortened to fit a narrow terminal |
| `devcord list --agenda` | Group by deadline, from overdue through unscheduled |
| `devcord list --table` | Traditional table with priority, status, deadline and time |
| `devcord list -st` | Task tree, omitting empty metadata |
| `devcord list --json` | Flat array for i3, Polybar and scripts |

All views work with `list --today`, `list --week` and `tasks -l`. A bare `--table` shows
the table layout. The existing `--table Lab` still selects the Lab list.
Combine them with `devcord list -tb Lab --table` or `devcord list --table Lab -o table`.

The header counts the displayed tasks and sums their own recorded minutes once.
A badge such as `1/3` counts completed direct subtasks out of all direct
subtasks, including those hidden by filters. Use `devcord legend` for the
symbols and priority colors. Narrow terminals leave more room for titles.

To change your default, set `DEVCORD_VIEW` to `grouped`, `compact`, `table` or
`agenda` in your shell. For example, use `export DEVCORD_VIEW=compact` in an i3
terminal. A view flag overrides that setting. Use `--grouped` to return to
status groups for one command. `-st` selects the tree for human-readable
output. JSON always preserves the original order, IDs, dates and minutes,
regardless of view or terminal width.

### Task trees

Run `devcord list -st` for the current list, or `devcord task -st` to pick
one task and show its entire subtree. The status icon marks pending (`○`),
in progress (`▶`) or completed (`✓`). Open tasks use the priority color.
Completed tasks have a green checkmark and a dimmed title.

```text
▶ Release                              1/2  ▰▰▱▱▱
│ Today · #work · 15m · Σ 1h
│
└── ○ Review notes
      Tomorrow · 25m
```

Here the parent has 15 minutes of its own. The **Σ** total includes those
minutes, the 25 minutes on Review notes and 20 minutes on a completed child
hidden by the filter. This total appears only when it differs from the task's
own time. It never changes the stored minutes or the JSON export.

The tree shows overdue days, Today, Tomorrow and weekday names for the next
seven days. Later deadlines include the year when needed. Narrow panes keep
the fraction when the progress bar won't fit. `--compact` applies to flat lists.

### Dates and filters

- `devcord list -t` shows open tasks due today. `devcord list -t -c` shows
  tasks completed today, regardless of their deadlines.

- Use `--date 31/12/2026`, `--deadline 2026-12-31` or a signed offset like `-dt +3`.
- When adding or editing, `--today` and `--week` set the deadline to today or Sunday.
  When listing, weeks run Monday through Sunday.
- Filter by `-lb LABEL`, `-p PRIORITY`, `-i` (in progress), `-pd` (pending)
  and `-c` (completed). Date filters use the completion date for completed
  tasks and the deadline for open tasks.
- Use `-st` to include subtasks or `devcord task -st` to pick a task and view its subtree.

### Time spent

Press `t` in `devcord edit` or run `devcord task -tm 5` and pick
a task. Minutes accumulate. Use a negative number to correct an entry.
No background session tracker runs. The human-readable list shows minutes
without task IDs.

Polybar and agents can use JSON output and task IDs to skip the picker.

```sh
devcord tasks -l -i -st -tb Lab -o json
devcord task -tb Lab -id 42 -tm 5
```

The JSON includes the list-local `id` and integer `time_spent` in minutes.
The second command adds five minutes to task 42 in Lab. The equivalent long
options are `--table Lab --task-id 42 --time 5`.

### Interactive creation

Run `devcord add` to start a draft. You can prefill it with flags such as
`devcord add -tb Lab -p 4 --today`. The cursor starts in the title, where
letters, spaces and punctuation are ordinary text.

| Key | Action |
|---|---|
| Enter | Create the task and exit |
| Ctrl-N | Create the task and start another with the same list and parent |
| Tab | Switch between the title and options |
| Esc | Cancel the open popup or discard the current draft |

In options, press `n` to return to the title, `d` for the deadline, `r` for
priority, `b` for a label or `e` for a description. Use `i`, `p` or `c` to set
the initial status. Space previews the draft and `?` shows all shortcuts.
In a popup, Enter applies the field to the draft. Ctrl-J inserts a new line
in a description.

- Press `s` to choose a parent. Type to search across levels or navigate with
  the arrows. Enter selects the highlighted parent. With an empty search,
  Delete clears the parent unless you requested a subtask with `-st`.
- Press uppercase `L` to choose another destination list. Changing lists clears
  the parent. Your default list stays the same.
- `devcord add -st` opens the parent picker first. `--parent-id` preselects a
  parent, and `-d` opens the description popup.
- Ctrl-N resets the title, status, deadline, priority, description and label.
  Esc discards only the unfinished draft. Tasks already created remain saved.

Passing a title, as in `devcord add "Read" -p 3`, skips the form. Existing
commands with a title still use the parent picker for `-st` without a parent ID
and your text editor for `-d`.

### Interactive editing

`devcord edit` keeps the picker open as you work. Use `devcord edit 12` to
start on a specific task or `devcord edit -ar` to browse completed tasks.
Completing or deleting a task affects **all its descendants**, including
hidden ones. One undo restores the entire tree. Reopening affects only the
selected task.

The status line counts down to a save after **15 seconds without edits**.
Search and navigation do not reset the timer. Edit also saves after five
minutes of continuous editing or when you quit. Each save clears undo and
redo. **Incoming sync discards unsaved changes.** Press Ctrl+S while
browsing to save before syncing or switching devices.

| Key | Action |
|---|---|
| ↑ ↓ or `k` `j` | Move between tasks |
| → ← or `l` `h` | Open subtasks or return to the parent |
| `/` | Search titles across all levels, including partial matches such as `wt` for “Write tests” |
| Space | Open or close scrollable task details |
| Enter | Start a pending task, complete an active task, or reopen a completed task as pending |
| `i`, `c`, `p` | Set in progress, completed, or pending directly |
| `n`, `e`, `b` | Edit title, description, or label |
| `d` | Preview and set a deadline, or leave blank to clear it |
| `r` then `0`–`5` | Set priority |
| `t` | Add or subtract minutes |
| `T` | Add to or remove from today’s plan |
| `x` | Review deletion and confirm with `y` or cancel with `n` |
| `u` / Ctrl+R | Undo / redo an edit since the last save |
| Ctrl+S | Save all pending edits |
| `?` | Show shortcuts |
| Esc | Cancel the current input, close a popup, or leave the picker |
| `q` | Quit while browsing |

In search, use ↑ ↓ to highlight a result. Enter focuses it without changing
its status. Esc restores your previous position. While typing in a popup,
press Enter to apply, Esc to cancel, or Ctrl-J for a new line in a description.
Ctrl-U clears the text before the cursor on the current line.

The deadline popup accepts the usual dates and offsets plus `today`, `tomorrow`
and weekday names. A weekday means its next occurrence, even if today is
that weekday.

### Single actions and scripts

Commands such as `devcord edit -p 3`, `devcord task -d`, `devcord edit -i` and
`devcord add "Child" -st` let you pick once, save immediately and exit. Type a title to
search, press Enter to select, or Esc to cancel. Use `-ar` with `edit` or
`task` to pick from completed tasks.

For scripts, pass a list-local ID to skip the picker, for example
`devcord edit 1 -p 3`, `devcord task -id 1 -c` or `devcord add "Child" --parent-id 1`.

Use `devcord list --json` or `devcord tasks -l -o json` for a flat array with
parent IDs, nulls for missing values and dates in DD-MM-YYYY format. Empty lists
return `[]`. Use `-o text` for plain text and `--path FILE` to write an export.
Errors go to standard error with a nonzero exit code.

## License

Devcord is distributed under the [GNU General Public License, version 3](https://github.com/geekNero/special-octo-robot/blob/master/LICENSE).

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
