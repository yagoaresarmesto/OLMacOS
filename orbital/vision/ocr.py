"""Tesseract setup and preprocessing for labels and HP percentages."""

import logging
import re
import shutil
from functools import cache
from pathlib import Path

import cv2
import numpy as np

from config import BAR_BOX, BAR_SEARCH_MARGIN, ENEMY_PERCENT_BOX, REFERENCE_SIZE
from orbital.vision.patterns import load_patterns

log = logging.getLogger("orbital")

HP_SCALE = 4
DIGITS_WIDTH = 40  # Reference pixels before the percent sign.
BAR_INSET = 8  # Border between the reference bar box and its colored interior.
FILL_TOLERANCE = 4  # Percentage points, including alignment and display rounding.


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


def _fps_over_percent(image, gray):
    """MuMu's cyan FPS text can hide the top of the % in a narrow window."""
    left, top, right, bottom = ENEMY_PERCENT_BOX
    if gray.shape != (bottom - top, right - left):
        return False
    b, g, r = cv2.split(image[:12, 45:, :3].astype(np.int16))
    if np.count_nonzero((b > 150) & (b - r > 28) & (g - r > 18)) < 3:
        return False
    # Require the visible part of the percent sign before reading digits alone.
    scores = cv2.matchTemplate(gray[7:, 37:], load_patterns().percent, cv2.TM_CCOEFF_NORMED)
    return cv2.minMaxLoc(scores)[1] >= 0.80


def _two_separate_digits(binary):
    """Require two distinct, digit-height ink shapes before the percent sign."""
    ink = cv2.bitwise_not(binary[:, :DIGITS_WIDTH * HP_SCALE])
    count, _, stats, _ = cv2.connectedComponentsWithStats(ink)
    if count != 3:  # background and two digits
        return False
    left, right = sorted(stats[1:], key=lambda box: box[cv2.CC_STAT_LEFT])
    return (
        min(left[cv2.CC_STAT_HEIGHT], right[cv2.CC_STAT_HEIGHT]) >= binary.shape[0] // 2
        and left[cv2.CC_STAT_LEFT] + left[cv2.CC_STAT_WIDTH] < right[cv2.CC_STAT_LEFT]
    )


def _hp_text(engine, pixels, psm):
    prepared = cv2.copyMakeBorder(pixels, 15, 15, 15, 15, cv2.BORDER_CONSTANT, value=255)
    return engine.image_to_string(
        prepared, config=f"--psm {psm} -c tessedit_char_whitelist=0123456789%", timeout=2
    ).strip()


def _red_hp_range(bar):
    """Bound the reading by a continuous red fill, never infer exact HP from it."""
    if bar is None or bar.ndim != 3 or bar.shape[0] < 5 or bar.shape[2] < 3:
        return None
    width = BAR_BOX[2] - BAR_BOX[0]
    margin = (bar.shape[1] - width) // 2
    if margin not in (0, BAR_SEARCH_MARGIN) or bar.shape[1] != width + 2 * margin:
        return None

    # Live timeout strips include the search margin. Paused bars are aligned.
    # Stop before the digits, which cover the fill on a nearly full bar.
    middle = bar.shape[0] // 2
    start = margin + BAR_INSET
    end = margin + ENEMY_PERCENT_BOX[0] - (REFERENCE_SIZE[0] - BAR_BOX[2])
    band = bar[middle - 2:middle + 3, start:end, :3].astype(np.int16)
    blue, green, red = cv2.split(band)
    filled = (red >= 45) & (red >= np.maximum(blue, green) + 30)
    columns = np.flatnonzero(filled.sum(axis=0) >= 3)
    if len(columns) < 12:
        return None
    edge = int(columns[-1]) + 1
    if edge - len(columns) > margin + 4:
        return None  # Broken or occluded fill is not reliable evidence.
    percent = 100 * edge / (width - 2 * BAR_INSET)
    obscured = edge >= end - start - margin - 4
    return max(0, percent - FILL_TOLERANCE), 100 if obscured else percent + FILL_TOLERANCE


def _verify_fill(engine, image, value, bounds):
    if bounds is None or bounds[0] <= value <= bounds[1]:
        return value

    # Grayscale and binary line OCR can both mistake 90% for 30%. Read the
    # digits as one word, using green to suppress the red background.
    digits = cv2.resize(image[:, :DIGITS_WIDTH, 1], None, fx=HP_SCALE, fy=HP_SCALE,
                        interpolation=cv2.INTER_CUBIC)
    binary = cv2.threshold(digits, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    word = _hp_text(engine, binary, 8)
    if 10 <= value <= 99 and re.fullmatch(r"[1-9]\d", word):
        candidate = int(word)
        # A tens-digit correction must preserve the independently read units.
        if candidate % 10 == value % 10 and bounds[0] <= candidate <= bounds[1]:
            log.info("Enemy HP rechecked against red bar: %d%% -> %d%%", value, candidate)
            return candidate
    log.warning("Enemy HP rejected by red bar: OCR=%d%%, digits=%r, expected %.1f-%.1f%%",
                value, word, *bounds)
    return None


def read_enemy_percentage(image, *, scaled_live=False, bar=None):
    pytesseract = configure_ocr()
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    digits_only = _fps_over_percent(image, gray)
    if digits_only:
        # Suppress the red HP fill next to narrow white digits.
        gray = image[:, :DIGITS_WIDTH, 1]

    enlarged = cv2.resize(
        gray,
        None,
        fx=HP_SCALE,
        fy=HP_SCALE,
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

    pattern = r"(\d{1,3})" if digits_only else r"(\d{1,3})\s*%"
    try:
        gray_text = _hp_text(pytesseract, grayscale_version, 7)
        binary_text = _hp_text(pytesseract, threshold_version, 7)
        first = re.fullmatch(pattern, gray_text)
        second = re.fullmatch(pattern, binary_text)
        if first and second:
            value = int(first[1])
            other = int(second[1])
            if value == other and value <= 100:
                return _verify_fill(pytesseract, image, value, _red_hp_range(bar))

            # Line segmentation can split the 7 in 72% into 71. Retry the
            # original binary image as a single word only on impossible HP.
            # Never repair a string or resolve two plausible values by vote.
            if (
                not digits_only
                and len(first[1]) == 2 and value >= 10
                and other > 100
                and second[1][0] == first[1][0] and second[1][-1] == first[1][-1]
                and _two_separate_digits(threshold_version)
            ):
                word = _hp_text(pytesseract, threshold_version, 8)
                bounds = _red_hp_range(bar)
                if (re.fullmatch(rf"{value}\s*%", word)
                        and (bounds is None or bounds[0] <= value <= bounds[1])):
                    log.info("Enemy HP confirmed by single-word OCR: %s -> %s", binary_text, word)
                    return value
    except RuntimeError as exc:
        log.warning("Enemy HP OCR failed: %s", exc)
        return None

    log.warning("Enemy HP reading rejected: grayscale=%r, threshold=%r", gray_text, binary_text)
    return None
