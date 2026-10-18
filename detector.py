import cv2
import numpy as np

from config import (
    BAR_BOX,
    MONITOR_INDEX,
    REFERENCE_IMAGE,
    REFERENCE_SIZE,
)


def monitor_value(monitor, key):
    """Support MSS versions that return dictionaries or objects."""
    if isinstance(monitor, dict):
        return monitor[key]
    return getattr(monitor, key)


def load_template():
    image = cv2.imdecode(
        np.frombuffer(REFERENCE_IMAGE.read_bytes(), dtype=np.uint8),
        cv2.IMREAD_GRAYSCALE,
    )

    if image is None:
        raise ValueError(f"Could not read {REFERENCE_IMAGE.name}")

    height, width = image.shape

    if (width, height) != REFERENCE_SIZE:
        raise ValueError(
            f"{REFERENCE_IMAGE.name} must be "
            f"{REFERENCE_SIZE[0]}x{REFERENCE_SIZE[1]}, "
            f"but its size is {width}x{height}."
        )

    left, top, right, bottom = BAR_BOX
    return image[top:bottom, left:right].copy()


def get_capture_region(sct):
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

    left, top, right, bottom = BAR_BOX

    return {
        "left": int(monitor_value(monitor, "left")) + left,
        "top": int(monitor_value(monitor, "top")) + top,
        "width": right - left,
        "height": bottom - top,
    }


def get_match_score(sct, region, template):
    shot = sct.grab(region)
    frame = cv2.cvtColor(
        np.asarray(shot),
        cv2.COLOR_BGRA2GRAY,
    )

    if frame.shape != template.shape:
        raise ValueError(
            "The capture scale does not match the template."
        )

    result = cv2.matchTemplate(
        frame,
        template,
        cv2.TM_CCOEFF_NORMED,
    )

    return float(result[0, 0])