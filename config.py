"""User settings for Orbital Lift. All delays and intervals are in seconds."""

from pathlib import Path

# Startup and monitoring
MUMU_BUNDLE_ID = "com.netease.mumu.nemux-global.emulator"
BACKGROUND_MODE = True  # False restores foreground MSS capture and macOS keys/clicks.
MUMU_DEVICE_INDEX = 0  # MuMu instance number, independent of the monitor.
MUMU_CLI = Path("/Applications/MuMuPlayer Pro.app/Contents/MacOS/mumu-cli")
GAME_PACKAGE = "com.kakaogames.gdtskr"
MONITOR_INDEX = 1
AUTO_CALIBRATE = True  # False uses the original fixed monitor coordinates.
WINDOW_CHECK_INTERVAL = 1.0
START_DELAY = 5
SEARCH_INTERVAL = 0.2

# Battle controls
PAUSE_KEY = "p"
RETRY_KEY = "r"
RETRY_DELAY = 0.3
POST_RETRY_DELAY = 2
MAX_KEY_ATTEMPTS = 3
RECOVERY_COOLDOWN = 30

# Floor selection after defeat or timeout (requires Tesseract)
ENABLE_FLOOR_RECOVERY = True
FLOOR_RECOVERY_WINDOW = 60
DIRECT_MAP_AFTER = 85  # Observed combat at x1. Set to 0 to require a result banner.
MENU_CLICK_DELAY = 1.5

# Results and diagnostics
ENABLE_ENEMY_HP_LOGGING = True
EXPORT_INTERVAL = 600
PERFORMANCE_LOG_INTERVAL = 600
WATCHDOG_INTERVAL = 180
INCIDENT_LIMIT = 4  # Set to 0 to disable local diagnostic screenshots.

# Paths are anchored to the project even when launched from another directory.
PROJECT_DIR = Path(__file__).resolve().parent
PATTERNS = PROJECT_DIR / "patrones.npz"
RESULTS_FILE = PROJECT_DIR / "results.xlsx"
DATABASE_FILE = PROJECT_DIR / "results.sqlite3"
LOG_FILE = PROJECT_DIR / "macro.log"
INCIDENT_DIR = PROJECT_DIR / "incidents"

# Calibration at the original monitor scale. Boxes are (left, top, right, bottom).
REFERENCE_SIZE = (1512, 982)
GAME_BOX = (0, 81, 1512, 931)  # Game within the original monitor layout, excluding black bars.
BAR_BOX = (28, 110, 660, 148)
BAR_SEARCH_MARGIN = 8
ZERO_DIGIT_BOX = (8, 5, 31, 31)  # Relative to the top left of BAR_BOX.
PAUSE_BUTTONS_BOX = (400, 752, 1112, 772)
ENEMY_PERCENT_BOX = (1408, 115, 1476, 141)
CONF_HP = 0.97
CONF_ZERO = 0.90
