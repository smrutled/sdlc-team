# DEMO-41 Restore light collection and undo in Tideglass

Two independent regressions affect the sailing rules and move history. Assign separate bug fixes for the two source files. Keep the existing charts, controls, and public API intact.

## Acceptance criteria

- Sailing collects every light crossed, including intermediate tiles, without counting the same light twice. All three charts can be completed at par.
- Undo rolls back exactly one successful glide, restoring the vessel, lights and move count. Invalid moves add no history and restart clears it.
