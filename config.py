from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
REFERENCE_IMAGE = PROJECT_DIR / "reference.png"

START_DELAY = 5
MONITOR_INDEX = 1
PERFORMANCE_LOG_INTERVAL = 600  # Seconds

CONF_HP = 0.97
SEARCH_INTERVAL = 0.1 

PAUSE_KEY = "p"
RETRY_KEY = "r"
RETRY_DELAY = 0.3
POST_RETRY_DELAY = 2

# HP bar coordinates in the original MSS screenshot.
REFERENCE_SIZE = (1512, 982)
BAR_BOX = (28, 110, 660, 148)

# Enemy percentage coordinates in the original MSS screenshot.
# Enable enemy HP screenshots, OCR, and Excel logging.
ENABLE_ENEMY_HP_LOGGING = False
ENEMY_PERCENT_BOX = (1408, 115, 1476, 141)

RESULTS_FILE = PROJECT_DIR / "results.xlsx"