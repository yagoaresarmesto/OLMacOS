import unittest

import cv2
import numpy as np

from config import (
    BAR_BOX,
    BAR_SEARCH_MARGIN,
    ENEMY_PERCENT_BOX,
    REFERENCE_IMAGE,
    REFERENCE_SIZE,
    ZERO_DIGIT_BOX,
)
from orbital.battle import Scene
from orbital.vision.hud import (
    capture_enemy_percentage,
    find_empty_bar,
    get_capture_region,
    load_template,
    observe,
)


class Screen:
    """Replay the reference at a different position on a second display."""

    def __init__(self, dx=0, dy=0):
        width, height = REFERENCE_SIZE
        self.monitors = [None, dict(left=-width, top=20, width=width, height=height)]
        image = cv2.imread(str(REFERENCE_IMAGE))
        self.image = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
        self.image = np.roll(self.image, (dy, dx), axis=(0, 1))

    def grab(self, region):
        x = region["left"] - self.monitors[1]["left"]
        y = region["top"] - self.monitors[1]["top"]
        return self.image[y : y + region["height"], x : x + region["width"]]


class DetectorTests(unittest.TestCase):
    def detect(self, screen):
        return find_empty_bar(screen, get_capture_region(screen), load_template())

    def test_alignment_moves_both_bars(self):
        left, top, right, bottom = ENEMY_PERCENT_BOX
        expected = Screen().image[top:bottom, left:right, :3]
        margin = BAR_SEARCH_MARGIN
        for offset in [(0, 0), (0, -1), (-margin, margin), (margin, -margin)]:
            with self.subTest(offset=offset):
                screen = Screen(*offset)
                match = self.detect(screen)
                self.assertIsNotNone(match)
                self.assertEqual(match.offset, offset)
                actual = capture_enemy_percentage(screen, match.offset)
                np.testing.assert_array_equal(actual, expected)

    def test_paused_screen(self):
        screen = Screen(dy=-1)
        screen.image[:, :, :3] //= 2
        self.assertEqual(self.detect(screen).offset, (0, -1))

    def test_matching_border_without_zero_is_rejected(self):
        screen = Screen()
        x, y = BAR_BOX[:2]
        left, top, right, bottom = ZERO_DIGIT_BOX
        screen.image[y + top : y + bottom, x + left : x + right, :3] = 40
        self.assertIsNone(self.detect(screen))

    def test_filled_bar_is_rejected(self):
        screen = Screen()
        left, top, right, bottom = BAR_BOX
        screen.image[top + 8 : bottom - 8, left + 60 : right - 8, :3] = (45, 222, 145)
        self.assertIsNone(self.detect(screen))
        view = observe(screen, get_capture_region(screen), load_template())
        self.assertEqual(view.scene, Scene.BATTLE)

    def test_dimmed_zero_requires_all_three_buttons(self):
        screen = Screen(dy=-1)
        region = get_capture_region(screen)
        template = load_template()
        self.assertEqual(observe(screen, region, template).scene, Scene.EMPTY)
        screen.image[:, :, :3] //= 2
        self.assertEqual(observe(screen, region, template).scene, Scene.UNKNOWN)
        screen.image[740:785, 900:1145, :3] = (93, 239, 163)
        self.assertEqual(observe(screen, region, template).scene, Scene.UNKNOWN)
        screen.image[740:785, 365:610, :3] = (223, 210, 191)
        screen.image[740:785, 630:880, :3] = (73, 209, 247)
        self.assertEqual(observe(screen, region, template).scene, Scene.PAUSED_EMPTY)
        screen.image[119:137, 90:650, :3] = (25, 100, 72)
        self.assertEqual(observe(screen, region, template, after_defeat=True).scene, Scene.UNKNOWN)

    def test_black_screen_and_scale_change(self):
        screen = Screen()
        region = get_capture_region(screen)
        template = load_template()
        screen.image.fill(0)
        self.assertEqual(observe(screen, region, template).scene, Scene.UNKNOWN)
        with self.assertRaises(ValueError):
            observe(screen, dict(region, width=1), template)
