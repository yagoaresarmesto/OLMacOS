# Changelog

## Unreleased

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
