import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from config import (
    BAR_BOX,
    BAR_SEARCH_MARGIN,
    ENEMY_PERCENT_BOX,
    PATTERNS,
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
from orbital.vision.patterns import load_patterns
from tests.hud_frame import empty_battle_frame


class PatternTests(unittest.TestCase):
    def test_only_the_two_grayscale_crops_are_shipped(self):
        with np.load(PATTERNS, allow_pickle=False) as archive:
            self.assertCountEqual(archive.files, ["player", "percent"])
            self.assertEqual(archive["player"].shape, (38, 632))
            self.assertEqual(archive["percent"].shape, (10, 22))

    def test_crops_are_read_once_and_shared_read_only(self):
        load_patterns.cache_clear()
        with patch("numpy.load", wraps=np.load) as read:
            player = load_template()
            patterns = load_patterns()
            self.assertIs(player, patterns.player)
            self.assertFalse(player.flags.writeable)
            self.assertFalse(patterns.percent.flags.writeable)
            read.assert_called_once_with(PATTERNS, allow_pickle=False)

    def test_incomplete_or_invalid_archive_is_rejected_at_startup(self):
        player, percent = load_patterns()
        load_patterns.cache_clear()
        self.addCleanup(load_patterns.cache_clear)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "patrones.npz"
            with patch("orbital.vision.patterns.PATTERNS", path):
                for data in (
                    {"player": player},
                    {"player": player[:-1], "percent": percent},
                    {"player": player, "percent": percent.astype(np.float32)},
                ):
                    np.savez(path, **data)
                    with self.assertRaisesRegex(ValueError, "patrones.npz"):
                        load_template()


class Screen:
    """Replay the HUD at a different position on a second display."""

    def __init__(self, dx=0, dy=0):
        width, height = REFERENCE_SIZE
        self.monitors = [None, dict(left=-width, top=20, width=width, height=height)]
        self.image = np.roll(empty_battle_frame(), (dy, dx), axis=(0, 1))

    def grab(self, region):
        x = region["left"] - self.monitors[1]["left"]
        y = region["top"] - self.monitors[1]["top"]
        return self.image[y : y + region["height"], x : x + region["width"]]


class DetectorTests(unittest.TestCase):
    def detect(self, screen):
        return find_empty_bar(screen, get_capture_region(screen), load_template())

    def test_real_2560_bar_between_rows_requires_scaled_capture(self):
        screen = Screen()
        region = get_capture_region(screen, include_enemy=False)
        gray = cv2.imread(str(Path(__file__).parent / "fixtures" / "empty_2560.png"), cv2.IMREAD_GRAYSCALE)
        screen.grab(region)[:, :, :3] = gray[:, :, None]
        template = load_template()
        self.assertIsNone(self.detect(screen))
        screen.scaled = True
        view = observe(screen, region, template)
        self.assertEqual(view.scene, Scene.EMPTY)
        self.assertEqual(view.match.offset, (0, -1))
        self.assertGreaterEqual(view.match.score, 0.97)

        # A dimmed empty bar alone must never authorize Retry.
        screen.grab(region)[:, :, :3] //= 2
        self.assertEqual(observe(screen, region, template, after_defeat=True).scene, Scene.UNKNOWN)

    def test_real_2560_outline_cannot_bypass_zero_or_interior_checks(self):
        screen = Screen()
        screen.scaled = True
        strip = screen.grab(get_capture_region(screen, include_enemy=False))
        gray = cv2.imread(str(Path(__file__).parent / "fixtures" / "empty_2560.png"), cv2.IMREAD_GRAYSCALE)
        for box in (np.s_[12:38, 16:39], np.s_[20:27, 98:103]):
            strip[:, :, :3] = gray[:, :, None]
            strip[box] = (45, 230, 160, 255)
            self.assertIsNone(self.detect(screen))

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
