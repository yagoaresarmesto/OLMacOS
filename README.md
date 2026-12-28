# OLMacOS

A macOS macro for Orbital Lift in MuMu. It watches the player's HP, pauses
on a confirmed 0%, checks the retry menu and waits for a new battle.
Optional OCR records the enemy's remaining HP.

## First launch

Install Python 3.13, Tesseract with English data and MuMuPlayer Pro on your
Mac. With Homebrew, run `brew install python@3.13 tesseract`. Allow screen
recording for Terminal or PyCharm. Use the English in-game interface.
The default Android package is `com.kakaogames.gdtskr`.

1. Extract the versioned ZIP into a writable folder. Open a fight in MuMu.
2. To check the setup before sending input, open Terminal in the folder
   and run `zsh Orbital.command --check`. The launcher installs pinned
   dependencies into the local `.venv` on first use or after an update.
   The diagnostic reads the database and one game view. It never switches
   teams, sends input, migrates history or writes a report.
3. Double-click **Orbital.command** to start the macro. In PyCharm, run
   **main.py** with the project interpreter. Both start the same program.
   Stop with **Ctrl+C** in Terminal or **Stop** in PyCharm.

The first normal start creates `config.toml` from `config.example.toml`.
You can copy it yourself before the first start. Edit only `config.toml`
and restart to apply changes. A partial file inherits all other defaults.
The optional `PRESET` label is kept in SQLite and the startup log only.
Excel reports omit it from both sheets.

Each launch checks screen access, patterns, input mode and OCR. The
normal connection and calibration steps check the game and window.
During upgrades, close Excel and stop the previous macro first. Local
settings, data and logs are ignored by Git. Keep these folders when
replacing program files. Do not run two project copies on the same game.

## Running overnight

1. Plug the Mac into power, leave the lid open and keep macOS awake and
   unlocked. The macro does not change system sleep settings.
2. Open the desired floor in MuMu. Use a 16:9 game area at least 800
   macOS points wide, in a window or full screen. Leave the game running.
3. Run **main** in PyCharm using this project's `.venv/bin/python`, or run
   `.venv/bin/python main.py` from the project directory.
4. Start the fight or leave it paused with both HP bars visible. Look for
   **Calibrated MuMu** in the log. Resume manually if paused with HP remaining.
   Check the first automatic retry for **New battle verified** in the log.
5. Stop with **Ctrl+C** or PyCharm **Stop**. Normal shutdown also exports
   the latest results. The mouse-corner failsafe is disabled in foreground mode.

A second copy in this project exits without sending input. The macro
never brings the game forward or relaunches the emulator.

## Choosing the input mode

Set `BACKGROUND_MODE` in `config.toml` and restart the macro to change modes.

- **True (default)** lets you work in another Mac app. The log shows
  **Background mode** and the selected device number. Quartz captures the
  MuMu window by ID even on another Space. The macro sends taps directly
  to Android through MuMu's CLI. It never uses the Mac keyboard or mouse.
  Switching Mac apps does not stop the macro. Stop it before playing or
  navigating Guardian Tales manually.
- **False** restores the original foreground mode. Bring MuMu to the front
  during the countdown and keep it unobstructed on one monitor. Check that
  `P` opens Pause and `R` selects Retry. It waits when another app has focus.

Background mode uses the existing MuMu installation at `MUMU_CLI`.
`MUMU_DEVICE_INDEX = 0` selects the emulator instance independently of
monitor numbering. Use the MuMu CLI's `info all` command to identify another
instance. Keep `GAME_PACKAGE` set to the Android package of your game.
The macro checks the window ID and process and verifies the Android app
and display size before taps. If these checks fail, it waits and retries.
It never switches to foreground input automatically.

Keep the emulator rendering and the Mac awake. Minimizing the window or
letting Android suspend the game may stop frame updates. The CLI runs
when connecting and sending taps. Routine combat checks use small Quartz
captures without starting a command for each frame.

## Automatic calibration

Background mode always calibrates. In foreground mode enable it with
`AUTO_CALIBRATE = true`. The macro measures the outlines and spacing
of both HP bars to locate the game inside MuMu. Window controls and black
margins are excluded. Starting on the map or during loading waits for the
bars without sending input. The first fight must be started manually.

The macro checks window position and size once a second and immediately
before input. It recalibrates after a move, resize or capture restart, and
when foreground mode regains focus. If the game resizes within the same
window and combat cues disappear, it looks again after 10 seconds, then
every 30 seconds while needed.

During verified re-entry the macro uses the last calibration and validates
each menu as usual. Keep MuMu in place until combat resumes.
Moving or resizing it during re-entry can cancel the sequence. In that case
start the fight manually so the macro can find the bars again.

During battle only the required crops are sampled. A 1512 × 850 game area
uses the original pixels directly. Other sizes rescale the crops. Targets
map to Android coordinates in background mode and desktop coordinates in
foreground mode. On scaled displays an empty bar can fall between pixel
rows. After verifying the zero and empty interior, the detector can refine
vertical alignment by up to half a pixel within the same capture. It keeps
the original match threshold. Small text may be harder to read in smaller windows.
A different aspect ratio or a redesigned HUD may
require new reference coordinates.

## Project layout

Run `main.py` from PyCharm or the project root. Keep `config.example.toml`
and `patrones.npz` next to it. All paths are relative to the
project, including when PyCharm uses another working directory.

| Area | Files | Responsibility |
| --- | --- | --- |
| Startup | `main.py`, `orbital/startup.py`, `orbital/app.py` | Checks, migration, single instance, capture loop and shutdown |
| Attempts | `orbital/session.py` | Connect observations to actions and record each loss once |
| Decisions | `orbital/battle.py`, `orbital/recovery.py` | Pause, retry, cooldown and verified return to the same floor |
| Screen | `orbital/vision/calibration.py`, `capture.py`, `hud.py`, `timer.py`, `floors.py` | Game area, coordinates, HP bars, countdown, floor labels and menu validation |
| Patterns | `orbital/vision/patterns.py`, `patrones.npz` | Load and validate the player bar and percent sign |
| OCR | `orbital/vision/ocr.py` | Tesseract setup and preprocessing |
| macOS | `orbital/macos.py` | Process focus, lock, input and window capture |
| Background | `orbital/background.py` | MuMu instance selection, window crops and Android taps |
| History | `orbital/storage.py`, `orbital/excel.py` | SQLite transactions, queued writes and Excel import/export |
| Diagnostics | `orbital/diagnostics.py` | Statistics, rotating logs, HP evidence and incident screenshots |
| Orbital Lift Bug Tracker | `orbital/bug_tracker/` | Optional local game exceptions and macro events |
| Verification | `tests/`, `tests/fixtures/` | Offline tests and small crops from MuMu |

Screen readers never send input. The session requests an action after a
state check and the selected input adapter verifies the target again before dispatch.
When capture is interrupted the session discards old menu evidence and
keeps the pending attempt and key limits.

## Recovery

- At reference scale OpenCV checks the player's bar and zero in a 648 × 54 pixel
  region, searching up to 8 pixels on each side. With HP logging enabled
  the strip includes the clock (786 × 54). With both floor recovery and
  HP logging enabled it extends to the enemy bar (1472 × 54).
  There is no extra screen grab or OCR per frame.
- A bright 0% triggers Pause. A dimmed 0% with all three pause buttons
  triggers Retry. Pausing with life remaining will not cause a retry.
- A missed key can be repeated after another screen check. After three
  tries on the same step, the macro waits 30 seconds before allowing
  another verified sequence. Two consecutive bright, green HP frames
  confirm a new fight. Loading frames cannot reset the attempt counter.
- Capture failures reopen the capture session with a delay of 1–30 seconds.
  OCR failures leave the reading blank and allow the retry to continue.
- If time runs out or the game shows a defeat before the pause shortcut
  works, the macro can return through the map as described below.
- After three minutes without progress, the watchdog records the current
  scene, checks how long the HP area has been unchanged, and refreshes
  capture. It can flag English victory, network, defeat or pause text.
  These diagnostic hints never trigger input. An unknown dialog, a disconnected game
  or a frozen emulator may require manual intervention.

## Returning after a timeout

`ENABLE_FLOOR_RECOVERY = true` enables re-entry after a loss. This
feature uses Tesseract and the English Orbital Lift interface even when
enemy HP logging is disabled. Start in combat. Starting on the map alone
never authorizes a click.

The macro keeps a small crop of the current floor badge in memory. It
checks the result banner when combat disappears. On defeat, it waits for
the map, matches the centered floor number to the badge, and selects it.
It checks the number again on the details panel before clicking **Enter**.
If the badge or preview is unreadable, it retries OCR once on the same crop
with a lower threshold. A readable but different number blocks entry.
It clicks **Confirm** only after that step and leaves the formation unchanged.
Two live HP frames confirm the next fight.

On a timeout the game hides both HP bars. The macro keeps the latest
visible enemy percentage and five rows of the enemy bar in memory. It runs percentage
OCR only after a loss, using a crop at most one second old when
the bars disappeared. This records the last visible value, which may
miss damage after the last sample. Ordinary 0% retries use the paused image.

The grayscale and binary readings must agree. Occasionally Tesseract splits
a digit in the binary image and returns impossible HP such as 712% for 72%.
If only the middle digit is extra and the crop has two distinct digit shapes,
the reader checks the same binary pixels once more in single-word mode.
It accepts the result only if this confirms the complete grayscale percentage.
Two different valid values still leave the cell blank. This check is disabled
when the FPS counter obscures the percent sign.

The macro checks the percentage against the red fill from the same frame,
even with `DEBUG_HP` off. It allows for rounding, scaling and the digits
covering the right end. If two matching readings disagree with a clear
bar, it reads the digits alone in single-word mode using the green channel.
It accepts a corrected tens digit only when the units digit stays the same
and the new reading fits the bar. Otherwise HP stays blank. This catches
cases such as 90% read as 30% without estimating exact HP from bar length.
The check runs only when recording a result or running `--check`.

If the banner was missed, a second route requires at least 85 seconds
of observed combat at the default speed and the same unfinished floor
on the map. Set `DIRECT_MAP_AFTER = 0` to require the result banner.
Recognized victory, loss of focus in foreground mode or a 60-second recovery deadline cancels
the sequence. Unreadable or different floor numbers block the next click.
Each step allows up to three verified clicks spaced at least 1.5 seconds
apart. A changed layout, a different language or an unexpected popup may
need manual intervention. Use Ctrl+C before navigating the map manually.

## Results and diagnostics

With `ENABLE_ENEMY_HP_LOGGING = true`, each attempt is committed to
`data/results.sqlite3`. Excel is a generated report at `data/results.xlsx`.
The first start moves earlier results from the project root to `data/`
under the single-instance lock. Conflicting histories are left untouched.
The database upgrade preserves previous rows with missing details left blank.
When only a spreadsheet exists, the macro imports it once and keeps a copy
in `data/results.pre-sqlite.xlsx`.
If the original cannot be imported, it is left intact and new results go
to a separate `results.recovered.xlsx` report.

**Attempts** includes the observed floor and session start.
Floor reporting reuses the badge already sampled during recovery tracking.
After a loss it reuses a reading when only the background or edge
brightness changed slightly. New lettering triggers another OCR pass.
The floor stays blank if the badge is missing or unreadable, including
very short attempts and runs with floor recovery disabled. These reporting
values never select a floor or authorize input.

**Time remaining (s)** in column H of **Attempts** shows the same whole
seconds as the game clock. A normal loss uses
the first frame with 0% player HP and falls back to the paused clock.
If the game goes straight to the map, the macro can use the last visible
clock within one second of the bars disappearing. Confirmed timeouts
are recorded as `0`. Unreadable clocks and older attempts without a
recorded time stay blank. The clock comes from the same capture as the HP
bars and is read only when recording a loss. It never controls input.
SQLite stores whole seconds in `remaining_seconds`.

To include the enemy lineup in the **Attempts** sheet, set
`EXCEL_ENEMY_PORTRAITS = true` in `config.toml`, keep HP logging enabled
and restart. At the first detection of 0% player HP, the macro captures
the row of enemy portraits and individual HP bars once, before requesting
Pause. It uses the calibrated game area. It adds no polling or OCR.
After the first successful capture, column I shows the thumbnails.
The attempt number, date and enemy HP stay visible when scrolling right.
A timeout or map return without a detected 0% leaves the picture blank.

SQLite stores each 424 × 56 JPEG with its attempt ID. The image is
embedded in the report, so the Excel file can be shared on its own.
Turning the option off stops new captures and keeps previous pictures.
This setting defaults to off and works independently of `DEBUG_HP` and
the Unity tracker.

**Sessions** lists runs with recorded attempts, newest first. It shows
the last attempt time, attempt and timeout counts, best and average
enemy HP among readable attempts, and the share with a valid HP reading.
Legacy attempts without a session stay on the Attempts sheet.

The filterable **Result** column highlights **Timeout** in amber for an
explicit time limit message, including **TIME OVER** below **DEFEAT**.
**Defeat** covers normal 0% retries and losses with an elapsed-time clock.
**Unknown** means the cause was not recorded or could not be verified,
including map-only recovery. The **Reading status** column describes HP
only. Upgrading an older database preserves attempts and assigns Unknown
to rows without a recorded cause.

The report is sorted by remaining HP, lowest first, with unreadable entries
last. It is refreshed every 10 minutes when dirty and on normal exit.
With portraits enabled, periodic exports can wait up to 90 extra seconds
for a gap between attempts. SQLite still commits each result immediately.
Keep the workbook closed during use. A failed export is retried after one minute.
If SQLite is unavailable, up to 256 unsaved attempts are held in memory
and retried every 30 seconds. Queued rows can be lost on termination.
Committed rows survive a forced stop even when Excel is behind.

To start a new history, stop the macro and move **both** the database and
the report to an archive folder. Removing only the spreadsheet will cause
it to be regenerated from SQLite.

To discard the history permanently, stop the macro, close Excel and run
`python main.py --clean` in the project terminal with the virtual environment
active. The command displays file counts and waits for confirmation.

- Type `CLEAN` to remove generated Excel and SQLite results, HP screenshots,
  diagnostic screenshots and macro logs. The next session starts at attempt 1.
- Type `ALL` to also delete Bug Tracker sessions, incident evidence and
  original pre-SQLite Excel backups.
- Press Enter to cancel. Both cleanup options leave configuration, reference
  images and unrelated files alone. The command refuses to run during a session.

Console and `logs/macro.log` show session totals, attempts per hour, best HP,
OCR acceptance, time since the last attempt, recoveries, errors, pending
writes, peak memory and search latency. The first summary appears after
30 seconds and subsequent summaries every 10 minutes. Two old log files
are kept, around 500 KB each. During stalls or repeated key failures the
macro keeps up to four local JPEGs of the MuMu window in `logs/incidents/`,
at most one every three minutes. Set `INCIDENT_LIMIT = 0` to disable saving
these images. Normal attempts do not save screenshots by default.

### Checking enemy HP readings

Set `DEBUG_HP = true` in your local `config.toml`, keep
`ENABLE_ENEMY_HP_LOGGING = true` and restart the macro. In `data/debug_hp/`,
look for the **Attempt** number from Excel at the start of the PNG filename.
For example, `0071_90pct_Defeat_20261227-162328.png` is attempt 71.
The percentage in the name is the logged value. Compare it with the enemy
bar and the enlarged, unfiltered OCR input in the picture.

The macro captures the bar just before Retry. For timeouts it reuses the
last fresh bar from combat. This adds no screen grabs or OCR passes.
Rejected readings are saved as `unreadable` when pixels are available.
If the frame is missing or saving fails, the log explains why the attempt
has no image. A delayed database write delays the PNG until the attempt
has its final number.

Set `DEBUG_HP = false` and restart to stop saving images. The files are
local, excluded from Git and the distribution ZIP, and independent of
`INCIDENT_LIMIT`. You can remove them without changing SQLite or Excel.
They remain on disk until you remove them.

### Orbital Lift Bug Tracker

Set `BUG_TRACKER = true` in `config.toml` and restart the macro. Set it back
to `false` and restart to switch it off. It defaults to off. In that state
the tracker creates no files, threads or ADB processes. It works independently
of `DEBUG_HP`, Excel, SQLite, the monitor, the selected team and the floor.
It never changes the retry strategy, pauses the macro or records video.

The worker uses the running MuMu instance selected by `MUMU_DEVICE_INDEX`
and an existing local ADB connection. It checks the package, process and
Android user ID before following the game's Unity messages at every level
and AndroidRuntime errors for Guardian Tales KR or Global. It retries if
the device or process changes.
An ambiguous device, missing logs or disconnected ADB leaves the macro
running. The tracker records observation gaps. It never clears Android logs.

While the macro is running, use another terminal in the project directory.
The first command shows the current session, stream status and counters.
The second marks an incident immediately, even without an exception.

```bash
.venv/bin/python main.py --tracker-status
.venv/bin/python main.py --save-incident
```

`waiting_for_unity` means the stream opened with no new Unity lines yet.
`receiving` means a Unity line arrived within 30 seconds. After that
the state changes to `silent`. An unavailable stream is retried in the
background. A production client may omit exceptions or stack frames.
Silence cannot rule out a bug.

#### Reviewing a full session

Each enabled session has a local `logs/bug_tracker/<session>/unity.jsonl.gz`.
It contains one JSON record per received Unity line, including verbose,
debug, informational and warning messages, even when no incident occurs.
The reader requests messages from the start of this session, including the
time spent connecting. After a disconnect it tries to resume from the last
device timestamp for the same process. Android's finite log buffer, a silent
client or a process restart can still leave gaps.

The worker filters sensitive text in memory before compression. Recognized
credentials, account identifiers, URLs, network addresses, emails and local
paths are replaced with `[redacted]`. A sensitive message can be hidden in
full while preserving its line number, severity, times and attempt. Filtering
is heuristic. Treat these files as private and review them before sharing.

Gzip blocks are finished every five seconds, at about 64 KiB of buffered
text, on an incident and on normal shutdown. Completed blocks remain readable
if the macro stops unexpectedly. The current unfinished batch may be lost.
The status command shows the actual compressed size and, after one minute
with data, an eight-hour projection at the session's average rate. This
estimate excludes other diagnostics, screenshots and result files.

From the session folder, read the whole stream without extracting it to disk.

```bash
gzip -dc unity.jsonl.gz | less
```

Open `logs/bug_tracker/<session>/incidents/<number>/report.md` first.
Each incident includes a JSON summary and a timeline with up to 60 seconds
of preceding context (4 MiB ring) and 20 seconds after the last related
event, unless the stream or session ends sooner. Repeated matches extend
one incident. The report distinguishes a suspicious exception, repeated
matching stacks and a sustained log match. These are technical indicators
only. Manual markers do not assert that a particular bug occurred.

The session folder also contains `session.json`, `events.jsonl` and
`attempts.jsonl`. Each line in a JSONL file is a JSON object. Use
`attempt` within a session and `result_id` for the Excel number when known.
The first fight can already be in progress. Scene changes and verified
retries describe what the macro observed. They do not measure engine load
times. Log lines include device time in microseconds, estimated Mac time,
receipt time and a monotonic timestamp. Each connection records its clock
offset and estimated uncertainty. Stack frames share a trace number within
that connection. The `unity_line` field links a detected exception or frame
to the corresponding `line` in the compressed session log. Full messages
stay out of the incident reports. The tracker captures no images or audio.

`BUG_TRACKER_MAX_MB = 128` sets the total local budget in MiB across sessions.
When the budget runs out, only the tracker stops. It never deletes earlier
evidence. With the macro stopped, move old session folders elsewhere or
increase the budget. The next enabled start flags interrupted reports.
The tracker directory is excluded from Git and the release ZIP.

## Manual installation for PyCharm

Use macOS, Python 3.13 and MuMu Player. From the project directory run

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python main.py --check
```

For enemy percentage OCR and floor recovery, install Tesseract with
`brew install tesseract`.
Allow PyCharm or Terminal to record the screen under
**System Settings → Privacy & Security**. Foreground mode also needs
Accessibility permission for desktop input. Restart the app if required.

## Tuning and tests

Use `config.toml` for the MuMu bundle ID, key bindings, timing, retry limits
and reporting intervals. The macro reads two grayscale crops from
`patrones.npz` once at startup. The 632 × 38 player bar confirms 0% HP.
The 22 × 10 fragment of the percent sign helps verify enemy HP when
MuMu's FPS counter covers part of the text. No full screenshot is needed.
Leave the patterns and reference coordinates unchanged when resizing
MuMu. `ZERO_DIGIT_BOX` is relative to the player bar.
To restore the original fixed coordinates, set both `BACKGROUND_MODE`
and `AUTO_CALIBRATE` to `false` and use the original 1512 × 982 monitor
layout on `MONITOR_INDEX`.

The extra wait between searches is 0.2 seconds. Avoid very short polling
intervals when recording with OBS. Earlier tests at 0.01 seconds coincided
with OBS freezes on the development Mac.

The small images in `tests/fixtures/` are only used by the offline
tests. They cover floor numbers, defeat and timeout messages, the final
enemy HP bar, a dimmed 72% example and a percentage covered by the FPS counter.
Run the tests without sending keys or writing to real results files.

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Builds

Run `python3.13 main.py --version` for the version. See [CHANGELOG.md](CHANGELOG.md)
for changes. From a Git checkout, `python3.13 scripts/package.py` builds
the distribution in `dist/`. The ZIP excludes personal settings, history,
logs, screenshots, test fixtures and the virtual environment.

GitHub Actions runs the offline tests on macOS and builds a ZIP on pushes
to `main` and pull requests. A matching version tag such as `v1.0.0`
publishes a release after those tests pass.
