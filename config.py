"""Load user preferences once. Keep the coordinate system separate."""

import math
import tomllib
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
PATTERNS = PROJECT_DIR / "patrones.npz"
RESULTS_FILE = PROJECT_DIR / "data" / "results.xlsx"
DATABASE_FILE = PROJECT_DIR / "data" / "results.sqlite3"
LOG_FILE = PROJECT_DIR / "logs" / "macro.log"
INCIDENT_DIR = PROJECT_DIR / "logs" / "incidents"


def load_settings(root=PROJECT_DIR):
    with (root / "config.example.toml").open("rb") as f:
        settings = tomllib.load(f)
    local = root / "config.toml"
    if not local.exists():
        return settings
    with local.open("rb") as f:
        try:
            overrides = tomllib.load(f)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"{local.name}: {exc}") from exc
    allow_zero = {"START_DELAY", "MUMU_DEVICE_INDEX", "DIRECT_MAP_AFTER",
                  "PERFORMANCE_LOG_INTERVAL", "INCIDENT_LIMIT"}
    for key, value in overrides.items():
        if key not in settings:
            raise ValueError(f"Unknown option in config.toml: {key}")
        kind = type(settings[key])
        if kind is float and type(value) is int:
            value = float(value)
        if type(value) is not kind:
            raise ValueError(f"config.toml: {key} must be {kind.__name__}")
        if kind in (float, int):
            if not math.isfinite(value) or value < 0 or (value == 0 and key not in allow_zero):
                raise ValueError(f"config.toml: invalid interval or count for {key}")
        if kind is str:
            value = value.strip()
            if (not value and key != "PRESET") or not value.isprintable() or len(value) > 1024:
                raise ValueError(f"config.toml: invalid text for {key}")
        settings[key] = value
    return settings


_settings = load_settings()
PRESET = _settings["PRESET"] or None
MUMU_BUNDLE_ID = _settings["MUMU_BUNDLE_ID"]
BACKGROUND_MODE = _settings["BACKGROUND_MODE"]
MUMU_DEVICE_INDEX = _settings["MUMU_DEVICE_INDEX"]
MUMU_CLI = Path(_settings["MUMU_CLI"]).expanduser()
GAME_PACKAGE = _settings["GAME_PACKAGE"]
MONITOR_INDEX = _settings["MONITOR_INDEX"]
AUTO_CALIBRATE = _settings["AUTO_CALIBRATE"]
WINDOW_CHECK_INTERVAL = _settings["WINDOW_CHECK_INTERVAL"]
START_DELAY = _settings["START_DELAY"]
SEARCH_INTERVAL = _settings["SEARCH_INTERVAL"]
PAUSE_KEY = _settings["PAUSE_KEY"]
RETRY_KEY = _settings["RETRY_KEY"]
RETRY_DELAY = _settings["RETRY_DELAY"]
POST_RETRY_DELAY = _settings["POST_RETRY_DELAY"]
MAX_KEY_ATTEMPTS = _settings["MAX_KEY_ATTEMPTS"]
RECOVERY_COOLDOWN = _settings["RECOVERY_COOLDOWN"]
ENABLE_FLOOR_RECOVERY = _settings["ENABLE_FLOOR_RECOVERY"]
FLOOR_RECOVERY_WINDOW = _settings["FLOOR_RECOVERY_WINDOW"]
DIRECT_MAP_AFTER = _settings["DIRECT_MAP_AFTER"]
MENU_CLICK_DELAY = _settings["MENU_CLICK_DELAY"]
ENABLE_ENEMY_HP_LOGGING = _settings["ENABLE_ENEMY_HP_LOGGING"]
DEBUG_HP = _settings["DEBUG_HP"]
EXCEL_ENEMY_PORTRAITS = _settings["EXCEL_ENEMY_PORTRAITS"]
EXPORT_INTERVAL = _settings["EXPORT_INTERVAL"]
PERFORMANCE_LOG_INTERVAL = _settings["PERFORMANCE_LOG_INTERVAL"]
WATCHDOG_INTERVAL = _settings["WATCHDOG_INTERVAL"]
INCIDENT_LIMIT = _settings["INCIDENT_LIMIT"]
BUG_TRACKER = _settings["BUG_TRACKER"]
BUG_TRACKER_MAX_MB = _settings["BUG_TRACKER_MAX_MB"]
BUG_TRACKER_DIR = PROJECT_DIR / "logs" / "bug_tracker"

# Calibration at the original monitor scale. Boxes are (left, top, right, bottom).
REFERENCE_SIZE = (1512, 982)
GAME_BOX = (0, 81, 1512, 931)  # Game within the original monitor layout, excluding black bars.
BAR_BOX = (28, 110, 660, 148)
BAR_SEARCH_MARGIN = 8
ZERO_DIGIT_BOX = (8, 5, 31, 31)  # Relative to the top left of BAR_BOX.
PAUSE_BUTTONS_BOX = (400, 752, 1112, 772)
ENEMY_PERCENT_BOX = (1408, 115, 1476, 141)
ENEMY_PORTRAITS_BOX = (856, 154, 1492, 238)  # Full row under the enemy bar, including individual HP.
ENEMY_PORTRAITS_SIZE = (424, 56)
CONF_HP = 0.97
CONF_ZERO = 0.90
