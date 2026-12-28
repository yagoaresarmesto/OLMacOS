# Changelog

## Unreleased

- Check enemy HP against the red fill before recording it. Recheck a
  contradictory reading such as 30% on a nearly full bar with debug on or off.
- Remove Preset from both Excel sheets. Older reports still import with
  their remaining time and enemy portraits intact.
- Optionally embed an enemy lineup with individual HP bars in each Excel
  attempt when the player reaches 0% HP. Images follow the attempt ID.
- Save filtered Unity messages at every log level in a compressed, local
  session file when the tracker is enabled. Show an eight-hour size estimate.
- Add `--clean` with confirmation, a running-session lock and a separate
  choice for deleting Bug Tracker evidence and original workbook backups.
- Add an optional local Orbital Lift Bug Tracker with filtered Unity traces,
  battle events, manual incident markers and bounded storage. Disabled by default.
- Record whole seconds remaining at each loss in SQLite and the Excel Attempts
  sheet. Keep older results intact and leave missing readings blank.
- Add opt-in per-attempt PNGs with the enemy bar and enlarged OCR crop.
  Filenames start with the committed Excel attempt number, including timeouts.
- Align scaled HP bar outlines between pixel rows when the empty bar on a
  2560 × 1440 display falls just below the match threshold.
- Verify an extra digit in out-of-range enemy HP with a single-word OCR pass
  on the same binary crop. Conflicting valid percentages still stay blank.

## 1.0.0

- Store local settings in `config.toml` and keep technical reference coordinates in code.
- Add a double-click launcher, automatic startup checks and a read-only `--check` command.
- Record the observed floor, optional preset label and session start for new attempts.
- Add a Sessions worksheet with attempt and timeout counts, enemy HP and OCR statistics.
- Move previous results into `data/` and diagnostics into `logs/` under the project lock. Upgrade older SQLite histories without guessing missing details.
- Pin Python dependencies, test on macOS and package a versioned ZIP without local data.

The combat decisions, retry keys, menu checks, calibration and timing defaults are unchanged.
