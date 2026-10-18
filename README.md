# OLMacOS

## Requirements

- macOS
- Python 3.13
- MuMu Player
- Homebrew, if using enemy HP logging

The current configuration expects a 1512 × 982 display and the same
MuMu window position and size used in `reference.png`.

## Installation

Clone the repository:

```bash
git clone https://github.com/yagoaresarmesto/OLMacOS.git
cd OLMacOS
```

Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install the Python dependencies:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If enemy HP logging is enabled, also install Tesseract:

```bash
brew install tesseract
```

## macOS permissions

In **System Settings → Privacy & Security**, allow the application
used to run the macro, such as Terminal or PyCharm, to:

- Record the screen.
- Control the computer through Accessibility.

Restart the application if required after granting permissions.

## Configuration

Edit `config.py`:

```python
START_DELAY = 5
SEARCH_INTERVAL = 0.1
CONF_HP = 0.97

ENABLE_ENEMY_HP_LOGGING = False
```

- `START_DELAY`: seconds available to bring MuMu to the foreground.
- `SEARCH_INTERVAL`: additional delay between searches.
- `CONF_HP`: image matching threshold.
- `ENABLE_ENEMY_HP_LOGGING`: enables enemy HP OCR and Excel logging.

Keep `reference.png` beside the Python files. If your display resolution,
game scale, or MuMu position differs, update the reference image and
capture coordinates in `config.py`.

## Run

From the project folder:

```bash
.venv/bin/python main.py
```

Bring MuMu to the foreground during the startup delay. The game must
receive the configured `P` and `R` keys.

Stop the macro with **Ctrl+C** in Terminal or **Stop** in PyCharm.
The mouse-corner FAILSAFE is disabled.

## Optional Excel logging

Set:

```python
ENABLE_ENEMY_HP_LOGGING = True
```

Results are saved to `results.xlsx`. Attempt numbering continues across
runs, and results are sorted by remaining enemy HP, lowest first.
Unreadable percentages are left blank.

Keep the Excel file closed while the macro is running.
No screenshots are saved.

## Performance

The macro captures only the player HP bar. Search timing is printed
after the first 30 seconds and then every 10 minutes by default.

`SEARCH_INTERVAL = 0.1` is the current tested setting. A previous
`0.01` setting coincided with OBS capture freezes on the development
machine; increasing the interval improved stability in subsequent tests.