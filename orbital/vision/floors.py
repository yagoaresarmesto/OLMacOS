"""Recognize Orbital Lift screens and verify the floor before a click."""

import logging
import re
from enum import Enum, auto

import cv2
import numpy as np

from orbital.battle import Result
from orbital.vision.capture import grab_box
from orbital.vision.ocr import read_label

log = logging.getLogger("orbital")


class Step(Enum):
    MAP = auto()
    ENTER = auto()
    CONFIRM = auto()


# Coordinates relative to the 1512 x 850 game area, not the macOS menu bar.
TARGET = {Step.MAP: (688, 437), Step.ENTER: (1230, 770), Step.CONFIRM: (965, 718)}
# The exact same crop is compared again after OCR, just before a click.
LABEL_BOX = {
    Step.MAP: (444, 386, 650, 504),
    Step.ENTER: (1080, 176, 1420, 244),
    Step.CONFIRM: (823, 695, 957, 735),
}
# BGR midpoints between the emulator's sRGB output and macOS Display P3.
YELLOW = (47, 210, 248)
PALE = (222, 210, 187)
TIMEOUT_LABELS = {"timeout", "timeover", "timesup", "timeup"}


def parse_floor(label, map_row=False):
    number = re.sub(r"\s+", "", label.lower())
    pattern = r"([1-9]\d{0,4})" if map_row else r"([1-9]\d{0,4}|[1-9]\d?,\d{3})floor"
    match = re.fullmatch(pattern, number)
    if match:
        return int(match[1].replace(",", ""))
    return None


def floor_sample(sct):
    # Find the cyan line at the left of the Current floor badge. Keep only
    # the number and its suffix in memory. Normal retries require no OCR here.
    badge = grab_box(sct, (20, 315, 250, 430))
    if badge.shape[:2] != (115, 230):
        return None
    mask = cv2.inRange(badge[:, :34, :3], (160, 155, 0), (255, 239, 115))
    columns = np.flatnonzero(np.count_nonzero(mask, axis=0) >= 78)
    if not 4 <= len(columns) <= 9 or np.ptp(columns) > 9:
        return None
    rows = np.flatnonzero(np.count_nonzero(mask[:, columns], axis=1) >= 4)
    if len(rows) < 78:
        return None
    x, y = int(columns[-1]) - 5, int(rows[0])
    dx, dy = x + 20 - 33, y + 315 - 247
    if abs(dx) > 9 or abs(dy - 82) > 10:
        return None
    return (dx, dy), badge[y + 33 : y + 86, x + 12 : x + 181, :3].copy()


def menu_frame(sct, offset):
    dx, dy = offset
    frame = grab_box(sct, (0, dy, 1512, dy + 850))
    return np.roll(frame, -dx, axis=1) if dx else frame


def result_label(banner):
    if banner.shape[:2] != (57, 310):
        return None
    # Do not OCR black loading frames. A victory explicitly disarms recovery.
    if (banner[:, :, 1] > 185).sum() < 150:
        return None
    edges = banner[15:42, [8, 24, 285, 301], :3].mean(axis=(0, 1))
    b, g, r = edges
    words = re.sub("[^a-z]", "", read_label(banner, 185))
    if words in {"victory", "stageclear", "floorclear"}:
        return "victory"
    if words == "defeat" and r >= 50 and r >= 2 * max(b, g):
        return "defeat"
    if words in TIMEOUT_LABELS:
        return "timeout"
    return None


def defeat_reason(sct, offset):
    """MuMu shows DEFEAT for both outcomes. The second line distinguishes them."""
    subtitle = grab_box(sct, (676, 456, 837, 499), offset)
    if (subtitle[:, :, 1] > 160).sum() < 60:
        return Result.UNKNOWN
    text = read_label(subtitle, 163)
    if re.sub("[^a-z]", "", text) in TIMEOUT_LABELS:
        return Result.TIMEOUT
    if re.search(r"\d{1,2}:\d{2}[.,]\d{2}", text):
        return Result.DEFEAT
    if getattr(sct, "scaled", False):
        # Thin yellow lettering can lose strokes in a small window.
        if re.sub("[^a-z]", "", read_label(subtitle, 140)) in TIMEOUT_LABELS:
            return Result.TIMEOUT
    return Result.UNKNOWN


def near(frame, x, y, color, tolerance=38):
    sample = frame[y - 3 : y + 4, x - 3 : x + 4, :3].mean(axis=(0, 1))
    return bool(np.all(np.abs(sample - color) < tolerance))


def layout(frame):
    if frame.shape[:2] != (850, 1512):
        return None
    if (
        near(frame, 524, 714, PALE)
        and near(frame, 718, 715, PALE)
        and near(frame, 780, 714, YELLOW)
        and near(frame, 998, 714, YELLOW)
        and near(frame, 485, 93, (117, 70, 63))
        and near(frame, 825, 93, (117, 70, 63))
    ):
        return Step.CONFIRM
    if (
        near(frame, 1060, 766, YELLOW)
        and near(frame, 1266, 770, YELLOW)
        and near(frame, 1322, 772, PALE)
        and near(frame, 1441, 770, PALE)
    ):
        return Step.ENTER
    if (
        near(frame, 566, 379, (134, 141, 76))
        and near(frame, 680, 405, (109, 107, 49))
        and not near(frame, 927, 397, (65, 141, 195), 50)
        and near(frame, 1188, 726, (240, 185, 60), 65)
    ):
        return Step.MAP
    return None


def _read_number(image, threshold, source):
    """Retry an unreadable label, never a valid but different floor."""
    number = parse_floor(read_label(image, threshold))
    if number is not None:
        return number
    # On a one-pixel shift Tesseract can read the leading 1 as "]" or "l".
    # Preserve the thinner strokes instead of substituting characters.
    number = parse_floor(read_label(image, threshold - 20))
    if number is not None:
        log.info("%s floor %d read on second OCR pass.", source, number)
    return number


def read_badge(badge):
    return _read_number(badge, 172, "Battle")


def preview_floor(image):
    return _read_number(image, 150, "Preview")


def label_crop(frame, step):
    x, y, right, bottom = LABEL_BOX[step]
    return frame[y:bottom, x:right]


def verified(frame, step, floor):
    """Match the floor twice, on the map row and in the selected floor panel."""
    if step == Step.MAP:
        return (
            read_label(frame[16:62, 80:230], 150) == "orbital lift"
            and parse_floor(read_label(label_crop(frame, step), 174), True) == floor
        )
    if step == Step.ENTER:
        return (
            read_label(frame[133:180, 1110:1425], 130) == "orbital lift"
            and preview_floor(label_crop(frame, step)) == floor
        )
    if step == Step.CONFIRM:
        return read_label(label_crop(frame, step), 110, dark=True) == "confirm"
    return False


def unchanged(frame, fresh, step):
    if layout(fresh) != step:
        return False
    return cv2.absdiff(label_crop(frame, step), label_crop(fresh, step)).mean() <= 4


def read_banner(sct, offset):
    return result_label(grab_box(sct, (601, 379, 911, 436), offset))


def unfinished_map(frame):
    return layout(frame) == Step.MAP and near(frame, 927, 201, (65, 141, 195), 50)
