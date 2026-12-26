"""Rebuild just the combat HUD on an otherwise blank BGRA monitor."""

from pathlib import Path

import cv2
import numpy as np

from config import BAR_BOX, REFERENCE_SIZE
from orbital.vision.hud import load_template


def empty_battle_frame():
    width, height = REFERENCE_SIZE
    frame = np.zeros((height, width, 4), dtype=np.uint8)
    frame[:, :, 3] = 255
    left, top, right, bottom = BAR_BOX
    bar = load_template()
    frame[top:bottom, left:right, :3] = bar[:, :, None]

    # Mirror the outline. The real timeout crop includes the enemy fill
    # and percentage but starts just inside the left edge of the bar.
    frame[top:bottom, width - right - 1 : width - left - 1, :3] = bar[:, ::-1, None]
    enemy = cv2.imread(str(Path(__file__).parent / "fixtures" / "last_bar.png"))
    frame[114:144, 868:1476, :3] = enemy[12:42, :608]
    return frame
