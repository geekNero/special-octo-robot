# Devcord UX

Ask the user for approval before changing how people interact with Devcord.
Preserve existing command behavior, interactive pickers, and display layouts
during refactoring unless the user explicitly requests a change.

Serve both people and automation. Keep human-facing tables and trees free of
task IDs, with interactive, searchable pickers for choosing tasks and actions.
Preserve direct, non-interactive access by list and task ID for Polybar, scripts
and agents. Keep IDs and time_spent (integer minutes) in JSON, and keep the
-id/--task-id and -tm/--time flags compatible. Test both workflows.
