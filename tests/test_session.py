import unittest
from pathlib import Path
from contextlib import nullcontext
from unittest.mock import Mock, call, patch

import cv2

from config import WATCHDOG_INTERVAL
from orbital import app
from orbital.battle import Scene
from orbital.session import Session
from orbital.vision.hud import BarMatch, Observation
from tests.test_timer import counter

EMPTY = Observation(Scene.EMPTY, BarMatch(0.98, (0, -1)))
MENU = Observation(Scene.PAUSED_EMPTY, EMPTY.match)
LIVE = Observation(Scene.BATTLE)
BLANK = Observation(Scene.UNKNOWN)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.results = Mock(failures=0, pending=[])
        self.session = Session(self.results, 0)
        self.focus = self.enterContext(patch("orbital.macos.active_pid", return_value=42))
        self.press = self.enterContext(patch("orbital.macos.pyautogui.press"))
        self.clock = self.enterContext(patch("orbital.app.time.monotonic", return_value=0))
        self.diagnostic = self.enterContext(patch("orbital.session.diagnose"))
        self.capture = self.enterContext(patch("orbital.vision.hud.capture_enemy_bar",
                                               return_value=(object(), object())))
        self.configure = self.enterContext(patch("orbital.vision.ocr.configure_ocr"))
        self.ocr = self.enterContext(patch("orbital.vision.ocr.read_enemy_percentage", return_value=68))
        self.enterContext(patch("orbital.session.log"))
        self.enterContext(patch("orbital.app.log"))
        self.enterContext(patch("orbital.app.AUTO_CALIBRATE", False))

    def step(self, now, view):
        self.clock.return_value = now
        return self.session.handle(None, 42, view, now)

    def test_both_keys_lost_one_db_entry_per_defeat(self):
        for t, view in [
            (0, EMPTY),
            (0.5, EMPTY),
            (1, MENU),
            (1.3, MENU),
            (3.1, MENU),
            (6, BLANK),
            (7, LIVE),
            (7.5, LIVE),
        ]:
            self.step(t, view)
        self.assertEqual(self.press.call_args_list, [call("p"), call("p"), call("r"), call("r")])
        self.assertEqual(self.session.stats.recovered, 1)
        self.capture.assert_called_once_with(None, (0, -1))
        image, bar = self.capture.return_value
        self.ocr.assert_called_once_with(image, scaled_live=False, bar=bar)
        self.results.append.assert_called_once()
        self.assertEqual(self.results.append.call_args.args[1], 68)
        self.step(30, EMPTY)
        self.step(31, MENU)
        self.assertEqual(self.results.append.call_count, 2)

    def test_focus_lost_during_ocr_capture(self):
        self.focus.return_value = 99
        self.step(0, MENU)
        self.press.assert_not_called()
        self.results.append.assert_not_called()
        self.focus.return_value = 42
        self.step(1, MENU)
        self.press.assert_called_once_with("r")
        self.results.append.assert_called_once()

    def test_ocr_exception_keeps_retry_and_blank_result(self):
        self.ocr.side_effect = OSError("Tesseract missing")
        self.step(0, MENU)
        self.press.assert_called_once_with("r")
        self.assertIsNone(self.results.append.call_args.args[1])
        self.configure.cache_clear.assert_called_once()

    def test_timeout_uses_cached_image_once_even_if_retry_is_delayed(self):
        self.session = Session(self.results, 0, debug_hp=True)
        recovery = self.session.floor_return
        recovery.floor = 1340
        image = object()
        recovery.enemy = image
        bar = recovery.enemy_bar = object()
        recovery.result = "Timeout"
        with patch.object(recovery, "tick", side_effect=[True, False, False, False]):
            self.step(100, BLANK)
            self.step(103, BLANK)
            self.step(110, LIVE)
            self.step(111, LIVE)
        self.capture.assert_not_called()
        self.ocr.assert_called_once_with(image, scaled_live=False, bar=bar)
        self.results.append.assert_called_once()
        self.assertEqual(self.results.append.call_args.args[1:], (68, 100, "Timeout"))
        self.assertEqual(self.results.append.call_args.kwargs["floor"], 1340)
        self.assertEqual(self.results.append.call_args.kwargs["debug"], (image, bar))
        self.assertEqual(self.session.stats.recovered, 1)
        self.assertIsNone(recovery.enemy)

    def test_report_floor_ignores_flicker_and_never_arms_input(self):
        sample = cv2.imread(str(Path(__file__).parent / "fixtures" / "battle_1340.png"))
        sample[0, 0] = 171
        self.session.floor_return.sample = ((0, 82), sample)
        with patch("orbital.session.floors.read_badge", side_effect=[1340, 1341]) as read:
            self.assertEqual(self.session.report_floor(), 1340)
            sample[0, 0] = 174
            self.assertEqual(self.session.report_floor(), 1340)
            sample[10:20, 30:40] = 255 - sample[10:20, 30:40]
            self.assertEqual(self.session.report_floor(), 1341)
            self.assertEqual(read.call_count, 2)
        self.assertIsNone(self.session.floor_return.floor)
        self.session.floor_return.reset()
        self.assertIsNone(self.session.report_floor())
        self.press.assert_not_called()

    def test_failed_floor_ocr_preserves_hp_and_retry(self):
        with patch.object(self.session, "report_floor", side_effect=RuntimeError):
            self.step(0, MENU)
        self.press.assert_called_once_with("r")
        self.assertEqual(self.results.append.call_args.args[1], 68)
        self.assertIsNone(self.results.append.call_args.kwargs["floor"])

    def test_timeout_without_a_fresh_image_still_records_reason(self):
        recovery = self.session.floor_return
        recovery.result = "Timeout"
        with patch.object(recovery, "tick", return_value=True):
            self.step(100, BLANK)
        self.ocr.assert_not_called()
        self.assertEqual(self.results.append.call_args.args[1:], (None, 100, "Timeout"))
        self.assertEqual(self.results.append.call_args.kwargs["remaining_seconds"], 0)

    def test_defeat_keeps_first_zero_time_even_if_pause_is_delayed_and_hp_unreadable(self):
        self.ocr.return_value = None
        image = counter("58")
        self.step(1, EMPTY._replace(timer=image))
        image[:] = 0
        self.step(2, EMPTY._replace(timer=counter("55")))
        self.step(3, MENU._replace(timer=counter("50")))
        self.step(6, MENU)
        self.results.append.assert_called_once()
        self.assertEqual(self.results.append.call_args.kwargs["remaining_seconds"], 58)
        self.step(9, LIVE)
        self.step(10, LIVE)
        self.step(11, MENU)
        self.assertIsNone(self.results.append.call_args.kwargs["remaining_seconds"])

    def test_paused_clock_is_a_fallback_and_never_controls_retry(self):
        self.step(1, EMPTY)
        self.step(2, MENU._replace(timer=counter("85") // 2))
        self.assertEqual(self.results.append.call_args.kwargs["remaining_seconds"], 85)
        self.assertEqual(self.press.call_args_list, [call("p"), call("r")])

    def test_map_defeat_uses_last_visible_clock_without_requiring_an_hp_reading(self):
        recovery = self.session.floor_return
        self.step(1, LIVE._replace(timer=counter("8")))
        recovery.result = "Defeat"
        with patch.object(recovery, "tick", return_value=True):
            self.step(1.25, BLANK)
        self.assertEqual(self.results.append.call_args.kwargs["remaining_seconds"], 8)

    def test_timer_failure_does_not_change_the_saved_attempt_or_retry(self):
        with patch("orbital.session.timer.read_seconds", side_effect=ValueError("Bad clock")):
            self.step(1, MENU)
        self.press.assert_called_once_with("r")
        self.assertIsNone(self.results.append.call_args.kwargs["remaining_seconds"])
        self.assertEqual(self.results.append.call_args.args[1], 68)

    def test_result_banner_after_recorded_pause_does_not_duplicate(self):
        self.step(1, EMPTY)
        self.step(2, MENU)
        with patch.object(self.session.floor_return, "tick", return_value=True):
            self.step(4, BLANK)
        self.results.append.assert_called_once()
        self.assertEqual(self.results.append.call_args.args[1:], (68, 2, "Defeat"))

    def test_repeated_unknown_frames_only_trigger_periodic_diagnostics(self):
        self.assertTrue(self.step(WATCHDOG_INTERVAL, BLANK))
        self.assertFalse(self.step(WATCHDOG_INTERVAL + 1, BLANK))
        self.diagnostic.assert_called_once()
        self.press.assert_not_called()

    def test_camera_exception_reopens_without_losing_state(self):
        with (
            patch("orbital.app.MSS", side_effect=lambda: nullcontext(object())) as camera,
            patch("orbital.app.get_capture_region"),
            patch(
                "orbital.app.observe", side_effect=[EMPTY, OSError("capture"), MENU, KeyboardInterrupt]
            ),
            patch("orbital.app.time.sleep", side_effect=lambda _: setattr(self.clock, "return_value", 2)),
        ):
            with self.assertRaises(KeyboardInterrupt):
                app.monitor(self.session, None)
        self.assertEqual(camera.call_count, 2)
        self.assertEqual(self.press.call_args_list, [call("p"), call("r")])
        self.results.append.assert_called_once()

    def test_broken_capture_discards_unverified_menu_state(self):
        recovery = self.session.floor_return
        recovery.floor = 1340
        recovery.enemy = object()
        self.session.battle.defeated = True
        self.session.battle.live_frames = 1
        self.session.battle.retries = 2
        with (
            patch("orbital.app.MSS", side_effect=[OSError("capture"), KeyboardInterrupt]),
            patch("orbital.app.time.sleep"),
            self.assertRaises(KeyboardInterrupt),
        ):
            app.monitor(self.session, None)
        self.assertIsNone(recovery.floor)
        self.assertIsNone(recovery.enemy)
        self.assertEqual(self.session.battle.live_frames, 0)
        self.assertTrue(self.session.battle.defeated)
        self.assertEqual(self.session.battle.retries, 2)
        self.press.assert_not_called()

    def test_background_or_closed_never_grabs_or_presses(self):
        self.focus.return_value = None
        with (
            patch("orbital.macos.emulator_running", side_effect=[True, False]),
            patch("orbital.app.MSS") as camera,
            patch("orbital.app.time.sleep", side_effect=[None, KeyboardInterrupt]),
        ):
            with self.assertRaises(KeyboardInterrupt):
                app.monitor(self.session, None)
        camera.assert_not_called()
        self.press.assert_not_called()

    def test_logging_disabled_needs_no_ocr(self):
        self.session = Session(None, 0)
        self.step(0, MENU)
        self.press.assert_called_once_with("r")
        self.capture.assert_not_called()
        self.ocr.assert_not_called()
        self.assertEqual(self.session.stats.attempts, 1)
