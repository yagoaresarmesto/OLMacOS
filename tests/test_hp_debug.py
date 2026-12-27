"""Verify that local HP evidence matches committed attempts, even after retries."""

import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

from orbital.battle import Action, Result, Scene
from orbital.diagnostics import HPDebug
from orbital.session import Session
from orbital.storage import ResultsLogger
from orbital.vision.hud import BarMatch, Observation, capture_enemy_percentage
from tests.test_detector import Screen


class HPDebugTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.images = self.root / "debug_hp"
        self.store = ResultsLogger(self.root / "test.sqlite3", self.root / "test.xlsx")
        self.addCleanup(self.store.close)
        self.stamp = datetime(2026, 12, 27, 16, 23, 28)
        self.crop = cv2.imread(str(Path(__file__).parent / "fixtures" / "paused_72.png"))
        self.debug = HPDebug(self.crop, None)

    def test_one_capture_per_attempt_with_exact_ocr_pixels_even_if_unreadable(self):
        device = Mock()
        session = Session(self.store, 0, device=device, debug_hp=True)
        screen = Screen(2, -1)
        offset = (2, -1)
        expected = capture_enemy_percentage(screen, offset)
        menu = Observation(Scene.PAUSED_EMPTY, BarMatch(0.98, offset))
        with (
            patch.object(screen, "grab", wraps=screen.grab) as grab,
            patch("orbital.session.ocr.read_enemy_percentage", return_value=None) as read,
            patch("orbital.session.time.monotonic", return_value=1),
            self.assertLogs("orbital", level="WARNING"),
        ):
            session.handle(screen, 1, menu, 1)
            session.handle(screen, 1, menu, 5)
        grab.assert_called_once()
        read.assert_called_once()
        self.assertEqual([c.args[0] for c in device.press.call_args_list], [Action.RETRY, Action.RETRY])
        self.assertEqual(session.stats.attempts, 1)
        np.testing.assert_array_equal(read.call_args.args[0], expected)
        path, = self.images.iterdir()
        self.assertTrue(path.name.startswith("0001_unreadable_Defeat_"))
        saved = cv2.imread(str(path))
        np.testing.assert_array_equal(saved[:38], screen.image[109:147, 854:1486, :3])
        np.testing.assert_array_equal(saved[50:-12:6, 112:-112:6], expected)

    def test_delayed_writes_keep_their_own_ids_and_images(self):
        self.store.append(self.stamp, 23, 0)
        self.assertFalse(self.images.exists())
        with sqlite3.connect(self.store.database) as lock:
            lock.execute("BEGIN IMMEDIATE")
            with self.assertLogs("orbital", level="ERROR"):
                self.store.append(self.stamp, 72, 1, Result.DEFEAT, debug=self.debug)
            other = HPDebug(255 - self.crop, None)
            self.store.append(self.stamp, 0, 2, Result.TIMEOUT, debug=other)
            self.assertFalse(self.images.exists())
        lock.close()
        self.store.service(35)
        self.store.service(36)
        self.assertEqual(sorted(p.name for p in self.images.iterdir()), [
            "0002_72pct_Defeat_20261227-162328.png",
            "0003_0pct_Timeout_20261227-162328.png",
        ])
        for path, pixels in zip(sorted(self.images.iterdir()), (self.crop, other.crop)):
            np.testing.assert_array_equal(cv2.imread(str(path))[::6, ::6], pixels)

    def test_missing_frame_or_write_error_never_requeues_the_result(self):
        with self.assertLogs("orbital", level="WARNING") as messages:
            self.assertEqual(self.store.append(self.stamp, None, 1, debug=HPDebug(None, None)), 1)
            self.images.touch()  # A regular file blocks directory creation.
            self.assertEqual(self.store.append(self.stamp, 72, 2, debug=self.debug), 2)
        self.assertEqual(len(messages.output), 2)
        self.assertFalse(self.store.pending)
        self.assertEqual(self.store.db.execute("SELECT id, hp FROM attempts ORDER BY id").fetchall(),
                         [(1, None), (2, 72)])
