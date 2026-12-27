"""Test calibration from HUD crops without sending input to MuMu."""

import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

import cv2
import numpy as np

from config import ENEMY_PERCENT_BOX, GAME_BOX
from orbital import app, macos
from orbital.battle import Scene
from orbital.session import Session
from orbital.vision import ocr
from orbital.vision.calibration import CalibrationPending, Rect, locate
from orbital.vision.capture import GameCapture, on_display, screen_position
from orbital.vision.hud import Observation, get_capture_region, load_template, observe
from tests.hud_frame import empty_battle_frame


class Screen:
    """A window on a monitor with a negative desktop origin."""

    def __init__(self, game, width, left=0, top=0, margin=0):
        height = round(width * 9 / 16)
        resized = cv2.resize(game, (width, height), interpolation=cv2.INTER_AREA)
        self.image = cv2.copyMakeBorder(
            resized, 38, 17, margin, margin, cv2.BORDER_CONSTANT, value=(0, 0, 0, 255)
        )
        self.monitors = [None, dict(left=-3000, top=-20, width=6000, height=2020)]
        self.rect = Rect(left, top, self.image.shape[1], self.image.shape[0])
        self.grabs = []

    def grab(self, region):
        self.grabs.append(region)
        x = region["left"] - self.rect.left
        y = region["top"] - self.rect.top
        return self.image[y : y + region["height"], x : x + region["width"]]


class CalibrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = load_template()
        x, y, right, bottom = GAME_BOX
        cls.game = empty_battle_frame()[y:bottom, x:right].copy()

    def test_native_capture_keeps_original_pixels_and_one_grab(self):
        src = Screen(self.game, 1512, top=43)
        viewport = locate(src.image, src.rect)
        self.assertEqual(viewport, Rect(0, 81, 1512, 850))
        capture = GameCapture(src, viewport, lambda: True)
        with patch("cv2.warpAffine", side_effect=AssertionError):
            region = get_capture_region(capture)
            sample = capture.grab(region)
        self.assertEqual(len(src.grabs), 1)
        self.assertEqual(src.grabs[0], region)
        np.testing.assert_array_equal(sample, self.game[21:75, 20:1492])

    def test_scaled_windows_and_clicks(self):
        for width in (800, 960, 1024, 1280, 1366, 1440, 1512, 1920, 2560):
            for margin in (0, 35):
                with self.subTest(width=width, margin=margin):
                    src = Screen(self.game, width, -2810, 54, margin)
                    viewport = locate(src.image, src.rect)
                    self.assertIsNotNone(viewport)
                    capture = GameCapture(src, viewport, lambda: True)
                    view = observe(capture, get_capture_region(capture), self.template)
                    self.assertEqual(view.scene, Scene.EMPTY)
                    self.assertEqual(len(src.grabs), 1)
                    self.assertLess(src.grabs[0]["height"], src.rect.height // 8)
                    x, y = screen_position(capture, 1230, 81 + 770)
                    self.assertAlmostEqual(x, -2810 + margin + width * 1230 / 1512, delta=3)
                    self.assertAlmostEqual(y, 54 + 38 + (width * 9 / 16) * 770 / 850, delta=4)

    def test_pause_calibrates_but_no_retry_without_buttons(self):
        dimmed = self.game.copy()
        dimmed[:, :, :3] //= 2
        src = Screen(dimmed, 1280)
        viewport = locate(src.image, src.rect)
        self.assertIsNotNone(viewport)
        capture = GameCapture(src, viewport, lambda: True)
        self.assertEqual(
            observe(capture, get_capture_region(capture), self.template, True).scene,
            Scene.UNKNOWN,
        )

    def test_scaled_empty_bar_needs_zero_digit(self):
        game = self.game.copy()
        game[33:62, 35:61, :3] = 45
        src = Screen(game, 1024)
        capture = GameCapture(src, locate(src.image, src.rect), lambda: True)
        self.assertIsNone(observe(capture, get_capture_region(capture), self.template).match)

    def test_fixed_size_fps_counter_over_upper_right_edge(self):
        for width in (800, 854, 960, 1024, 1200, 1280):
            with self.subTest(width=width):
                src = Screen(self.game, width)
                edge = 38 + round(30 * width / 1512)
                src.image[edge - 10 : edge + 6, -33:] = (6, 6, 6, 255)
                viewport = locate(src.image, src.rect)
                self.assertIsNotNone(viewport)
                self.assertEqual((viewport.left, viewport.width), (0, width))
                self.assertAlmostEqual(viewport.top, 38, delta=1)
                # The opposite outline is required to resolve the hidden corner.
                src.image[edge + 9 :, -38:] = (0, 0, 0, 255)
                self.assertIsNone(locate(src.image, src.rect))

    def test_fps_over_percent_still_requires_suffix_and_two_equal_readings(self):
        left, top, right, bottom = ENEMY_PERCENT_BOX
        image = empty_battle_frame()[top:bottom, left:right, :3].copy()
        image[:9, 52:] = (255, 224, 135)
        with patch.object(ocr, "configure_ocr") as get_ocr:
            read = get_ocr.return_value.image_to_string
            read.side_effect = ["15", "15", "15", "11", "15", "15"]
            self.assertEqual(ocr.read_enemy_percentage(image), 15)
            with self.assertLogs("orbital", level="WARNING"):
                self.assertIsNone(ocr.read_enemy_percentage(image))
                image[10:, 40:] = 0
                self.assertIsNone(ocr.read_enemy_percentage(image))

    def test_wait_on_black_small_partial_or_invalid_capture(self):
        src = Screen(self.game, 1280)
        self.assertIsNone(locate(src.image[:-1], src.rect))
        self.assertIsNone(locate(np.zeros_like(src.image), src.rect))
        src.image[:, 640:] = 0
        self.assertIsNone(locate(src.image, src.rect))
        small = Screen(self.game, 640)
        self.assertIsNone(locate(small.image, small.rect))
        self.assertFalse(on_display(src, Rect(2750, 0, 1280, 720)))
        self.assertTrue(on_display(src, Rect(-2400, 50, 1280, 720)))

    def test_calibration_checks_window_after_snapshot_and_before_input(self):
        src = Screen(self.game, 1280)
        original = macos.Window(11, src.rect)
        moved = macos.Window(11, Rect(120, 0, src.rect.width, src.rect.height))
        with (
            patch("orbital.app.AUTO_CALIBRATE", True),
            patch.object(macos, "active_pid", return_value=42),
            patch.object(macos, "current_window", return_value=original) as window,
            patch.object(macos, "game_window", return_value=src.image) as image,
            patch.object(macos, "press") as press,
            patch.object(macos, "click") as click,
        ):
            capture = app.calibrate(src, 42)
            region = get_capture_region(capture)
            for _ in range(10):
                view = observe(capture, region, self.template)
            image.assert_called_once()
            self.assertEqual(window.call_count, 2)
            window.return_value = moved
            session = Session(None, 0)
            with self.assertRaises(CalibrationPending):
                session.handle(capture, 42, view, 1)
            session.floor_return.tick = lambda sc, scene, now, send, hp, *, enemy_bar=None: send(680, 520)
            with self.assertRaises(CalibrationPending):
                session.check_floor(capture, 42, view, 2)
            press.assert_not_called()
            click.assert_not_called()
            window.side_effect = [original, moved]
            with self.assertRaises(CalibrationPending):
                app.calibrate(src, 42)

    def test_no_capture_for_hidden_window_and_fixed_mode(self):
        src = Mock()
        with patch.object(macos, "current_window", return_value=None), patch.object(macos, "game_window") as shot:
            with patch("orbital.app.AUTO_CALIBRATE", True), self.assertRaises(CalibrationPending):
                app.calibrate(src, 42)
            with patch("orbital.app.AUTO_CALIBRATE", False):
                self.assertIs(app.calibrate(src, 42), src)
            shot.assert_not_called()

    def test_occluded_window_is_ignored(self):
        game = {
            "kCGWindowLayer": 0, "kCGWindowOwnerPID": 42, "kCGWindowNumber": 11,
            "kCGWindowBounds": dict(X=0, Y=0, Width=1280, Height=760),
        }
        popup = dict(game, kCGWindowOwnerPID=43, kCGWindowBounds=dict(X=40, Y=20, Width=200, Height=80))
        with patch("Quartz.CGWindowListCopyWindowInfo") as windows:
            windows.return_value = [popup, game]
            self.assertIsNone(macos.current_window(42))
            windows.return_value = [game, popup]
            self.assertEqual(macos.current_window(42).number, 11)

    def test_reacquire_game_inside_same_window_without_interrupting_floor_recovery(self):
        src = Screen(self.game, 1280)
        first = GameCapture(src, Rect(0, 38, 1280, 720), lambda: True)
        second = GameCapture(src, Rect(80, 83, 1120, 630), lambda: True)
        for navigating in (True, False):
            session = Session(None, 0)
            session.handle = Mock(return_value=False)
            if navigating:
                session.floor_return.floor = 1340
            with (
                self.subTest(navigating=navigating),
                patch.object(app, "AUTO_CALIBRATE", True),
                patch.object(macos, "active_pid", return_value=42),
                patch.object(app, "MSS", return_value=nullcontext(src)),
                patch.object(app, "calibrate", side_effect=[first, second]) as calibration,
                patch.object(app, "observe", side_effect=[
                    Observation(Scene.UNKNOWN), Observation(Scene.UNKNOWN), KeyboardInterrupt
                ]) as observations,
                patch("orbital.app.time.monotonic", return_value=0) as clock,
                patch("orbital.app.time.sleep", side_effect=lambda _: setattr(clock, "return_value", 11)),
                self.assertRaises(KeyboardInterrupt),
            ):
                app.monitor(session, self.template)
            self.assertEqual(calibration.call_count, 1 if navigating else 2)
            self.assertIs(observations.call_args.args[0], first if navigating else second)
