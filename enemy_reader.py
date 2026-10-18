import re
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytesseract

from config import ENEMY_PERCENT_BOX, MONITOR_INDEX
from detector import monitor_value


def configure_ocr():
    executable = shutil.which("tesseract")

    if executable is None:
        for candidate in (
            "/opt/homebrew/bin/tesseract",
            "/usr/local/bin/tesseract",
        ):
            if Path(candidate).is_file():
                executable = candidate
                break

    if executable is None:
        raise RuntimeError(
            "Tesseract was not found. Install it with: "
            "brew install tesseract"
        )

    pytesseract.pytesseract.tesseract_cmd = executable
    pytesseract.get_tesseract_version()


def capture_enemy_percentage(sct):
    monitor = sct.monitors[MONITOR_INDEX]
    left, top, right, bottom = ENEMY_PERCENT_BOX

    region = {
        "left": int(monitor_value(monitor, "left")) + left,
        "top": int(monitor_value(monitor, "top")) + top,
        "width": right - left,
        "height": bottom - top,
    }

    shot = sct.grab(region)
    return cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2BGR)


def read_enemy_percentage(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

    enlarged = cv2.resize(
        gray,
        None,
        fx=4,
        fy=4,
        interpolation=cv2.INTER_CUBIC,
    )

    # Preserve gray characters instead of removing them with a threshold.
    prepared = cv2.bitwise_not(enlarged)
    prepared = cv2.copyMakeBorder(
        prepared,
        15,
        15,
        15,
        15,
        cv2.BORDER_CONSTANT,
        value=255,
    )

    text = pytesseract.image_to_string(
        prepared,
        config="--psm 7 -c tessedit_char_whitelist=0123456789%",
        timeout=2,
    ).strip()

    match = re.fullmatch(r"(\d{1,3})\s*%", text)

    if match is None:
        print(f"Could not read enemy HP. OCR output: {text!r}", flush=True)
        return None

    percentage = int(match.group(1))

    return percentage if 0 <= percentage <= 100 else None