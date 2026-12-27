"""Exercise the timer independently of the emulator and the HP OCR engine."""

import unittest
from unittest.mock import patch

import cv2
import numpy as np

from orbital.vision import hud, timer
from tests.test_detector import Screen


def counter(text):
    """Draw simple strokes for timer digits without using the reader's templates."""
    image = np.zeros((54, 100, 3), dtype=np.uint8)
    gold = (60, 211, 248)
    for digit, center in zip(text, (50,) if len(text) == 1 else (31, 69)):
        box = image[:42, center - 15:center + 15]
        box[:, :10] = gold
        box[:, 20:] = gold
        box[35:] = gold
        if digit == "0":
            cv2.line(box, (7, 23), (22, 8), gold, 6)
        else:
            box[14:21] = gold
            if digit == "5":
                box[:14, 20:] = 0
                box[21:35, :10] = 0
    return image


class TimerTests(unittest.TestCase):
    def test_dim_and_live_counters_including_zero_and_eight(self):
        for value in (0, 5, 8, 50, 58, 80, 85, 88):
            image = counter(str(value))
            for frame in (image, image // 2, np.roll(image, (3, -4), axis=(0, 1))):
                with self.subTest(value=value):
                    self.assertEqual(timer.read_seconds(frame), value)

    def test_invalid_images_are_not_zero(self):
        solid = np.full((54, 100, 3), (60, 211, 248), np.uint8)
        for frame in (None, counter("5")[:30], counter("8") // 5, solid, solid * 0):
            self.assertIsNone(timer.read_seconds(frame))

    def test_first_zero_frame_includes_clock_in_same_grab_with_or_without_recovery(self):
        screen = Screen()
        screen.image[102:156, 706:806, :3] = counter("58")
        for recovery in (True, False):
            region = hud.get_capture_region(screen, include_enemy=recovery, include_timer=True)
            with patch.object(screen, "grab", wraps=screen.grab) as grab:
                view = hud.observe(screen, region, hud.load_template())
            grab.assert_called_once()
            self.assertIsNotNone(view.match)
            self.assertEqual(timer.read_seconds(view.timer), 58)
