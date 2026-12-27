"""Startup, user settings and read-only diagnostics in isolated directories."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import config
from orbital import app, startup
from orbital.battle import Scene
from orbital.vision.hud import Observation


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copy(config.PROJECT_DIR / "config.example.toml", self.root)
        self.local = self.root / "config.toml"

    def test_partial_overrides_preserve_defaults_and_survive_updates(self):
        defaults = config.load_settings(self.root)
        self.assertEqual(defaults["SEARCH_INTERVAL"], 0.2)
        self.assertEqual(defaults["MUMU_DEVICE_INDEX"], 0)
        self.assertFalse(defaults["DEBUG_HP"])
        settings = 'PRESET = "Team A"\nBACKGROUND_MODE = false\nSTART_DELAY = 0\n'
        self.local.write_text(settings)
        startup.prepare_workspace(self.root)
        overridden = config.load_settings(self.root)
        self.assertEqual(overridden["PRESET"], "Team A")
        self.assertFalse(overridden["BACKGROUND_MODE"])
        self.assertEqual(overridden["SEARCH_INTERVAL"], defaults["SEARCH_INTERVAL"])
        self.assertEqual(self.local.read_text(), settings)

    def test_invalid_settings_rejected(self):
        for text in ("MUMU_DEVICE_INDEX = true", "BACKGROUND_MODE = 0", "DEBUG_HP = 1", "SEARCH_INTERVAL = 0",
                     "WINDOW_CHECK_INTERVAL = nan", 'PRESET = "\\u0001"', "XYZ = 0", "PRESET ="):
            with self.subTest(text):
                self.local.write_text(text)
                with self.assertRaisesRegex(ValueError, "config.toml"):
                    config.load_settings(self.root)

    def test_legacy_layout_moved_once(self):
        for name in ("results.sqlite3", "results.xlsx", "macro.log", "macro.log.1"):
            (self.root / name).write_text(name)
        (self.root / "incidents").mkdir()
        (self.root / "incidents/test.jpg").write_bytes(b"incident")
        for _ in range(2):
            startup.prepare_workspace(self.root)
        self.assertEqual(config.load_settings(self.root)["PRESET"], "")
        self.assertEqual((self.root / "data/results.sqlite3").read_text(), "results.sqlite3")
        self.assertEqual((self.root / "data/results.xlsx").read_text(), "results.xlsx")
        self.assertEqual((self.root / "logs/macro.log").read_text(), "macro.log")
        self.assertEqual((self.root / "logs/incidents/test.jpg").read_bytes(), b"incident")

    def test_conflicting_histories_are_never_overwritten(self):
        startup.prepare_workspace(self.root)
        (self.root / "data/results.sqlite3").write_bytes(b"new")
        (self.root / "results.sqlite3").write_bytes(b"old")
        with self.assertRaises(RuntimeError):
            startup.prepare_workspace(self.root)
        self.assertEqual((self.root / "data/results.sqlite3").read_bytes(), b"new")
        self.assertEqual((self.root / "results.sqlite3").read_bytes(), b"old")

    def test_lock_acquired_before_any_migration(self):
        with (
            patch("orbital.macos.single_instance", side_effect=RuntimeError("busy")),
            patch.object(startup, "prepare_workspace") as migrate,
            self.assertRaises(RuntimeError),
        ):
            app.run_macro()
        migrate.assert_not_called()

    def test_read_only_diagnostic_does_not_issue_input_or_write_reports(self):
        device = Mock()
        with (
            patch.object(config, "BACKGROUND_MODE", True),
            patch.object(config, "ENABLE_FLOOR_RECOVERY", True),
            patch.object(config, "ENABLE_ENEMY_HP_LOGGING", True),
            patch.object(startup, "environment", return_value=True),
            patch.object(startup, "check_database"),
            patch.object(startup, "BackgroundDevice", return_value=device),
            patch.object(app, "calibrate"),
            patch("orbital.vision.hud.get_capture_region"),
            patch("orbital.vision.hud.observe", return_value=Observation(Scene.BATTLE, enemy=object())),
            patch("orbital.vision.floors.floor_sample", return_value=((0, 0), object())),
            patch("orbital.vision.floors.read_badge", return_value=1341),
            patch("orbital.vision.ocr.read_enemy_percentage", return_value=0),
            patch.object(startup, "prepare_workspace") as migrate,
            patch.object(app, "ResultsLogger") as report,
            patch("orbital.macos.click") as click,
            patch("orbital.macos.press") as press,
        ):
            self.assertTrue(startup.check())
        device.connect.assert_called_once()
        for operation in (device.click, device.press, click, press, migrate, report):
            operation.assert_not_called()
