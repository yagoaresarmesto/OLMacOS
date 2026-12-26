"""One coordinate system for all detectors, even when MuMu moves or scales."""

import math
from functools import lru_cache

import cv2
import numpy as np

from config import MONITOR_INDEX, REFERENCE_SIZE
from orbital.vision.calibration import HEIGHT, LEFT, TOP, WIDTH, CalibrationPending, Rect


class GameCapture:
    """Expose the reference coordinate system over the real MSS capture."""

    def __init__(self, source, viewport, is_current):
        self.source = source
        self.viewport = viewport
        self.is_current = is_current
        self.scaled = (viewport.width, viewport.height) != (WIDTH, HEIGHT)

    @staticmethod
    @lru_cache(maxsize=24)
    def _region(v, x, y, width, height):
        # Cache only coordinate calculations. Never cache pixels or MSS sessions.
        sx, sy = v.width / WIDTH, v.height / HEIGHT
        x0, y0 = (x - LEFT) * sx, (y - TOP) * sy
        pad = 2 if (sx, sy) != (1, 1) else 0
        left = max(0, math.floor(x0) - pad)
        top = max(0, math.floor(y0) - pad)
        right = min(v.width, math.ceil(x0 + width * sx) + pad)
        bottom = min(v.height, math.ceil(y0 + height * sy) + pad)
        if right <= left or bottom <= top:
            raise CalibrationPending("Crop outside the game area")
        box = dict(left=v.left + left, top=v.top + top, width=right - left, height=bottom - top)
        if not pad and box["width"] == width and box["height"] == height:
            return box, None
        # Keep fractional pixel phase consistent between HUD, OCR and menu crops.
        transform = np.array([
            [sx, 0, x0 - left + (sx - 1) / 2],
            [0, sy, y0 - top + (sy - 1) / 2],
        ])
        return box, transform

    def grab(self, region):
        width, height = region["width"], region["height"]
        box, transform = self._region(self.viewport, region["left"], region["top"], width, height)
        frame = np.asarray(self.source.grab(box))
        if frame.shape[:2] != (box["height"], box["width"]):
            raise CalibrationPending("Display scale changed during capture")
        if transform is None:
            return frame
        return cv2.warpAffine(
            frame, transform, (width, height),
            flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP,
            borderMode=cv2.BORDER_REPLICATE,
        )

    def ensure_current(self):
        if not self.is_current():
            raise CalibrationPending("MuMu window changed")


def monitor_value(monitor, key):
    """Support MSS versions that return dictionaries or objects."""
    if isinstance(monitor, dict):
        return monitor[key]
    return getattr(monitor, key)


def screen_position(sct, x, y):
    if isinstance(sct, GameCapture):
        v = sct.viewport
        if not (LEFT <= x < LEFT + WIDTH and TOP <= y < TOP + HEIGHT):
            raise CalibrationPending("Click outside the game area")
        return v.position(x, y)
    monitor = sct.monitors[MONITOR_INDEX]
    return int(monitor_value(monitor, "left")) + x, int(monitor_value(monitor, "top")) + y


def capture_position(sct, x, y):
    # GameCapture.grab needs the original box, not converted click coordinates.
    return (x, y) if isinstance(sct, GameCapture) else screen_position(sct, x, y)


def on_display(sct, bounds):
    for monitor in sct.monitors[1:]:
        display = Rect(*(int(monitor_value(monitor, k)) for k in ("left", "top", "width", "height")))
        if display.contains(bounds):
            return True
    return False


def check_monitor(sct):
    if isinstance(sct, GameCapture):
        return
    monitors = sct.monitors

    if not 1 <= MONITOR_INDEX < len(monitors):
        raise ValueError(f"Monitor {MONITOR_INDEX} is not available.")

    monitor = monitors[MONITOR_INDEX]
    width = int(monitor_value(monitor, "width"))
    height = int(monitor_value(monitor, "height"))

    if (width, height) != REFERENCE_SIZE:
        raise ValueError(
            f"The monitor must be "
            f"{REFERENCE_SIZE[0]}x{REFERENCE_SIZE[1]}, "
            f"but its size is {width}x{height}."
        )


def grab_box(sct, box, offset=(0, 0)):
    left, top, right, bottom = box
    dx, dy = offset
    x, y = capture_position(sct, left + dx, top + dy)
    return np.asarray(
        sct.grab({"left": x, "top": y, "width": right - left, "height": bottom - top})
    )
