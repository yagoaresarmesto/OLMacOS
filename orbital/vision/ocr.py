"""Tesseract setup and preprocessing for labels and HP percentages."""

import logging
import re
import shutil
from functools import cache
from pathlib import Path

import cv2
import numpy as np

from config import ENEMY_PERCENT_BOX, REFERENCE_IMAGE

log = logging.getLogger("orbital")


@cache
def configure_ocr():
    """Initialize on demand. A failed initialization can be retried."""
    import pytesseract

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
    return pytesseract


def read_label(image, threshold, dark=False):
    pytesseract = configure_ocr()
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    enlarged = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    mode = cv2.THRESH_BINARY if dark else cv2.THRESH_BINARY_INV
    binary = cv2.threshold(enlarged, threshold, 255, mode)[1]
    padded = cv2.copyMakeBorder(binary, 18, 18, 18, 18, cv2.BORDER_CONSTANT, value=255)
    return pytesseract.image_to_string(padded, config="--psm 7", timeout=1).strip().lower()


@cache
def _percent_tail():
    left, top, _, _ = ENEMY_PERCENT_BOX
    reference = cv2.imread(str(REFERENCE_IMAGE), cv2.IMREAD_GRAYSCALE)
    return reference[top + 12 : top + 22, left + 42 : left + 64].copy()


def _fps_over_percent(image, gray):
    """MuMu's cyan FPS text can hide the top of the % in a narrow window."""
    if gray.shape != (26, 68):
        return False
    b, g, r = cv2.split(image[:12, 45:, :3].astype(np.int16))
    if np.count_nonzero((b > 150) & (b - r > 28) & (g - r > 18)) < 3:
        return False
    # Require the visible part of the percent sign before reading digits alone.
    scores = cv2.matchTemplate(gray[7:, 37:], _percent_tail(), cv2.TM_CCOEFF_NORMED)
    return cv2.minMaxLoc(scores)[1] >= 0.80


def read_enemy_percentage(image, *, scaled_live=False):
    pytesseract = configure_ocr()
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    digits_only = _fps_over_percent(image, gray)
    if digits_only:
        # Suppress the red HP fill next to narrow white digits.
        gray = image[:, :40, 1]

    enlarged = cv2.resize(
        gray,
        None,
        fx=4,
        fy=4,
        interpolation=cv2.INTER_CUBIC,
    )

    # First version: preserve grayscale details.
    grayscale_version = cv2.bitwise_not(enlarged)

    # On a resized live HUD, keep only the white centers of the digits.
    # Paused (dimmed) and native crops retain the original Otsu pass.
    _, threshold_version = cv2.threshold(
        enlarged,
        180 if scaled_live else 0,
        255,
        cv2.THRESH_BINARY_INV | (0 if scaled_live else cv2.THRESH_OTSU),
    )

    readings = []
    raw_outputs = []

    for version in (grayscale_version, threshold_version):
        prepared = cv2.copyMakeBorder(
            version,
            15,
            15,
            15,
            15,
            cv2.BORDER_CONSTANT,
            value=255,
        )

        try:
            text = pytesseract.image_to_string(
                prepared,
                config=(
                    "--psm 7 "
                    "-c tessedit_char_whitelist=0123456789%"
                ),
                timeout=2,
            ).strip()
        except RuntimeError as exc:
            log.warning("Enemy HP OCR failed: %s", exc)
            return None

        raw_outputs.append(text)
        match = re.fullmatch(r"(\d{1,3})" if digits_only else r"(\d{1,3})\s*%", text)

        if match is None:
            readings.append(None)
            continue

        percentage = int(match.group(1))
        readings.append(
            percentage if 0 <= percentage <= 100 else None
        )

    first, second = readings

    if first is not None and first == second:
        return first

    log.warning("Enemy HP reading rejected: grayscale=%r, threshold=%r", *raw_outputs)
    return None
