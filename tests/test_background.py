"""Exercise the MuMu adapter without a real emulator or desktop input."""

import json
import subprocess
import time
import unittest
from unittest.mock import Mock, patch

from config import GAME_PACKAGE
from orbital import app, macos
from orbital.background import BackgroundDevice
from orbital.battle import Action, Scene
from orbital.session import Session
from orbital.vision.calibration import CalibrationPending, Rect
from orbital.vision.floors import TARGET
from orbital.vision.hud import BarMatch, Observation, get_capture_region, load_template, observe
from tests.hud_frame import empty_battle_frame


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.window = macos.Window(11, Rect(-1512, 0, 1512, 982))
        self.info = dict(pid=42, index=2, state="running", name="Test device")
        self.focus = f"mCurrentFocus=Window{{abc u0 {GAME_PACKAGE}/.UnityPlayerActivity}}"
        self.size = "logicalFrame=[0, 0, 1920, 1080]"
        self.reply = "TAPPED"
        self.device = BackgroundDevice(2)
        self.named = self.enterContext(patch.object(macos, "named_window", return_value=self.window))
        self.run = self.enterContext(patch("orbital.background.subprocess.run", side_effect=self.cli))
        self.press = self.enterContext(patch.object(macos, "press"))
        self.click = self.enterContext(patch.object(macos, "click"))
        self.taps = []

    def tearDown(self):
        self.press.assert_not_called()
        self.click.assert_not_called()

    def cli(self, args, **kwargs):
        self.assertEqual(args[2], "2")
        self.assertGreater(kwargs["timeout"], 0)
        data = self.info.copy()
        if args[1] == "control":
            command = args[-1]
            if "input tap" in command:
                self.assertIn(f" {GAME_PACKAGE}/", command)
                self.assertIn(self.size, command)
                self.taps.append(command.split("input tap ")[1].split(" &&")[0])
                output = self.reply
            else:
                output = f"{self.focus}\n{self.size}"
            data["callback"] = {"errcode": 0, "return": {"output": output}}
        return Mock(stdout=json.dumps({"errcode": 0, "return": data}))

    def test_idle_frames_only_grab_the_strip_from_the_bound_window(self):
        self.device.connect()
        frame = empty_battle_frame()

        def pixels(window, region=None):
            self.assertEqual(window, self.window)
            if region is None:
                return frame
            x, y = region["left"] + 1512, region["top"]
            self.assertEqual((region["width"], region["height"]), (1472, 54))
            return frame[y:y + 54, x:x + 1472]

        with (
            patch.object(macos, "window_pixels", side_effect=pixels) as grabs,
            patch.object(macos, "active_pid", side_effect=AssertionError),
            patch.object(app, "AUTO_CALIBRATE", False),
        ):
            cc = app.calibrate(self.device, 42)
            tpl = load_template()
            for _ in range(10):
                self.assertEqual(observe(cc, get_capture_region(cc), tpl).scene, Scene.EMPTY)
        self.assertEqual(grabs.call_count, 11)
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual(self.taps, [])

    def test_loop_runs_without_desktop_focus_and_sends_only_android_taps(self):
        session = Session(None, time.monotonic(), device=self.device)
        zero = BarMatch(0.99, (0, 0))
        with (
            patch.object(macos, "active_pid") as active,
            patch.object(app, "MSS") as desktop,
            patch.object(macos, "game_window", return_value=empty_battle_frame()[:, :, :3]),
            patch.object(app, "observe", side_effect=[
                Observation(Scene.EMPTY, zero), Observation(Scene.PAUSED_EMPTY, zero),
                Observation(Scene.BATTLE), Observation(Scene.BATTLE), KeyboardInterrupt,
            ]),
            patch("orbital.app.time.sleep"),
            patch("orbital.battle.RETRY_DELAY", 0),
            patch("orbital.session.log"),
            self.assertRaises(KeyboardInterrupt),
        ):
            app.monitor(session, load_template())
        active.assert_not_called()
        desktop.assert_not_called()
        self.assertEqual(self.taps, ["960 145", "1298 870"])
        self.assertEqual(session.stats.attempts, 1)
        self.assertEqual(session.status, "New battle verified")

    def test_menu_uses_android_coordinates_even_on_a_negative_origin_display(self):
        self.device.connect()
        session = Session(None, 0, device=self.device)

        def navigate(sct, scene, now, send, hp, **evidence):
            for x, y in TARGET.values():
                self.assertTrue(send(x, y + 81))
            return False

        session.floor_return.tick = navigate
        session.check_floor(None, 42, Observation(Scene.UNKNOWN), 1)
        self.assertEqual(self.taps, ["874 555", "1562 978", "1225 912"])
        with self.assertRaises(CalibrationPending):
            self.device.click(100, 2)

    def test_android_size_is_independent_of_window_size(self):
        self.size = "logicalFrame=[0, 0, 1280, 720]"
        self.device.connect()
        self.device.press(Action.PAUSE)
        self.device.press(Action.RETRY)
        self.assertEqual(self.taps, ["640 97", "865 580"])

    def test_moved_or_missing_window_never_triggers_input(self):
        self.device.connect()
        for other in (None, macos.Window(55, self.window.bounds), macos.Window(11, Rect(0, 0, 1512, 982))):
            self.named.return_value = other
            with self.assertRaises(CalibrationPending):
                self.device.press(Action.PAUSE)
        self.assertEqual(self.taps, [])

    def test_missing_game_or_wrong_device_or_orientation_waits(self):
        self.focus = "mCurrentFocus=Window{abc u0 com.other/.Activity}"
        with self.assertRaises(CalibrationPending):
            self.device.connect()
        self.focus = f"mCurrentFocus=Window{{abc u0 {GAME_PACKAGE}/.Activity}}"
        self.size = "logicalFrame=[0, 0, 1080, 1920]"
        with self.assertRaises(CalibrationPending):
            self.device.connect()
        self.info["index"] = 3
        with self.assertRaises(CalibrationPending):
            self.device.connect()
        for invalid in ("all", "0,1", -1, True):
            with self.assertRaises(ValueError):
                BackgroundDevice(invalid)
        self.assertEqual(self.taps, [])

    def test_command_timeout_or_rejected_tap_never_falls_back_to_mac(self):
        self.device.connect()
        session = Session(None, 0, device=self.device)
        self.reply = ""
        with self.assertRaises(CalibrationPending):
            session.send(None, 42, None, Action.PAUSE)
        self.assertEqual(session.battle.pauses, 0)
        self.run.side_effect = subprocess.TimeoutExpired("mumu-cli", 3)
        with self.assertRaises(CalibrationPending):
            session.send(None, 42, None, Action.PAUSE)
        self.assertEqual(session.battle.pauses, 0)

    def test_foreground_switch_uses_existing_adapter(self):
        with (
            patch.object(app, "BACKGROUND_MODE", False),
            patch("orbital.app.startup.prepare_workspace"),
            patch("orbital.app.startup.environment"),
            patch.object(app, "ENABLE_ENEMY_HP_LOGGING", False),
            patch.object(app, "DEBUG_HP", False),
            patch.object(app, "BUG_TRACKER", False),
            patch.object(app, "configure_logging"),
            patch.object(macos, "single_instance"),
            patch.object(macos, "configure_input") as configure,
            patch("orbital.app.time.sleep"),
            patch.object(app, "monitor", side_effect=KeyboardInterrupt) as monitor,
        ):
            app.run_macro()
        configure.assert_called_once()
        self.assertIsNone(monitor.call_args.args[0].device)
        self.run.assert_not_called()
