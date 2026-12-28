"""Replay defeats offline and verify the actual attachment to each sorted Excel row."""

import sqlite3
import tempfile
import unittest
from datetime import datetime
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, call, patch

import cv2
import numpy as np
from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image

from config import ENEMY_PORTRAITS_BOX, ENEMY_PORTRAITS_SIZE, EXPORT_INTERVAL
from orbital.battle import Action, Result, Scene
from orbital.excel import LEGACY_PORTRAIT_HEADERS, LEGACY_SESSION_HEADERS, PORTRAIT_HEADERS
from orbital.session import Session
from orbital.storage import ResultsLogger
from orbital.vision import hud
from orbital.vision.calibration import CalibrationPending, Rect
from orbital.vision.capture import GameCapture
from tests.test_detector import Screen


def lineup(color):
    strip = np.zeros((84, 636, 3), np.uint8)
    for x in range(185, 631, 75):
        strip[3:67, x:x + 65] = color
        strip[72:78, x:x + 60] = (32, 215, 120)
    return strip


class PortraitTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = folder / "report.xlsx"
        self.db = folder / "test.sqlite3"
        self.store = self.logger()
        self.stamp = datetime(2026, 12, 28, 12, 30)
        self.red = lineup((25, 30, 240))
        self.blue = lineup((240, 40, 35))

    def logger(self):
        store = ResultsLogger(self.db, self.path)
        self.addCleanup(store.close)
        return store

    def test_detected_zero_once_before_pause_despite_repeated_keys_and_unreadable_hp(self):
        screen = Screen(2, -1)
        left, top, right, bottom = ENEMY_PORTRAITS_BOX
        area = screen.image[top - 1:bottom - 1, left + 2:right + 2, :3]
        area[:] = self.red
        empty = hud.observe(screen, hud.get_capture_region(screen), hud.load_template())
        self.assertEqual(empty.scene, Scene.EMPTY)
        self.assertEqual(empty.match.offset, (2, -1))
        paused = hud.Observation(Scene.PAUSED_EMPTY, empty.match)
        device = Mock()
        session = Session(self.store, 0, device=device, enemy_portraits=True)
        with (
            patch.object(screen, "grab", wraps=screen.grab) as grab,
            patch("orbital.session.time.monotonic", return_value=0),
            patch("orbital.session.ocr.read_enemy_percentage", return_value=None),
            self.assertLogs("orbital", level="WARNING"),
        ):
            session.handle(screen, 1, empty, 0)
            grab.assert_called_once()
            device.press.assert_called_once_with(Action.PAUSE)
            area[:] = self.blue
            session.handle(screen, 1, empty, 1)
            session.handle(screen, 1, paused, 2)
            session.handle(screen, 1, paused, 5)
            self.assertEqual(grab.call_count, 2)  # One portrait strip + one normal HP crop.
        self.assertEqual(device.press.call_args_list, [call(Action.PAUSE)] * 2 + [call(Action.RETRY)] * 2)
        self.assertIsNone(session.pending_portraits)
        self.assertEqual(self.store.db.execute("SELECT id, hp FROM attempts").fetchall(), [(1, None)])
        self.assertEqual(self.store._read_portraits(1), hud.encode_enemy_portraits(self.red))

        with patch.object(session.floor_return, "tick", side_effect=[False, True]):
            for t in (6, 7):
                session.handle(screen, 1, hud.Observation(Scene.BATTLE), t)
            session.floor_return.result = Result.TIMEOUT
            session.handle(screen, 1, hud.Observation(Scene.UNKNOWN), 8)
        self.assertEqual(self.store.db.execute("SELECT result, remaining_seconds FROM attempts WHERE id=2")
                         .fetchone(), ("Timeout", 0))
        self.assertEqual(self.store.db.execute("SELECT attempt_id FROM enemy_portraits").fetchall(), [(1,)])

    def test_no_extra_grabs_while_playing_or_when_disabled(self):
        view = hud.Observation(Scene.EMPTY, hud.BarMatch(1, (0, 0)))
        with patch.object(hud, "capture_enemy_portraits") as capture:
            for results, enabled in ((self.store, False), (None, True), (self.store, True)):
                session = Session(results, 0, device=Mock(), enemy_portraits=enabled)
                with patch.object(session, "check_floor"):
                    session.handle(None, 1, hud.Observation(Scene.BATTLE), 0)
                if not enabled or results is None:
                    session.handle(None, 1, view, 1)
            capture.assert_not_called()

    def test_scaled_game_with_negative_desktop_coordinates_includes_hp_bars(self):
        source = Mock()
        source.grab.side_effect = lambda r: cv2.copyMakeBorder(
            cv2.resize(self.blue, (1272, 168), interpolation=cv2.INTER_NEAREST),
            2, 2, 2, 2, cv2.BORDER_REPLICATE,
        )
        capture = GameCapture(source, Rect(-3024, 17, 3024, 1700), lambda: True)
        strip = hud.capture_enemy_portraits(capture, (0, 0))
        source.grab.assert_called_once_with(dict(left=-1314, top=161, width=1276, height=172))
        thumb = cv2.imdecode(np.frombuffer(hud.encode_enemy_portraits(strip), np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(thumb.shape[1::-1], ENEMY_PORTRAITS_SIZE)
        for x in range(140, 400, 50):
            self.assertGreater(thumb[20, x, 0], 200)
            self.assertGreater(thumb[50, x, 1], 180)

    def test_bad_image_does_not_cancel_retry_or_save_an_empty_picture(self):
        view = hud.Observation(Scene.PAUSED_EMPTY, hud.BarMatch(1, (0, 0)))
        for error in (OSError("no capture"), None):
            session = Session(self.store, 0, device=Mock(), enemy_portraits=True)
            with (
                patch.object(hud, "capture_enemy_portraits", return_value=np.zeros_like(self.blue),
                             side_effect=error),
                patch("orbital.session.ocr.read_enemy_percentage", return_value=70),
                self.assertLogs("orbital", level="WARNING"),
            ):
                session.handle(Screen(), 1, view, 1)
            session.device.press.assert_called_once_with(Action.RETRY)
        self.store.close()
        book = load_workbook(self.path)
        self.addCleanup(book.close)
        self.assertEqual(book.active.auto_filter.ref, "A1:H3")
        self.assertEqual(book.active["C3"].value, 0.7)
        self.assertFalse(book.active._images)

    def test_recalibration_blocks_stale_input(self):
        view = hud.Observation(Scene.EMPTY, hud.BarMatch(1, (0, 0)))
        session = Session(self.store, 0, device=Mock(), enemy_portraits=True)
        with patch.object(hud, "capture_enemy_portraits", side_effect=CalibrationPending), \
                self.assertRaises(CalibrationPending):
            session.handle(None, 1, view, 1)
        session.device.press.assert_not_called()
        session.reset_observations()
        with patch.object(session, "check_floor"):
            for t in (2, 3):
                session.handle(None, 1, hud.Observation(Scene.BATTLE), t)
        self.assertEqual(self.store.db.execute("SELECT id, hp FROM attempts").fetchall(), [(1, None)])
        self.assertIsNone(session.pending_at)

    def test_locked_writes_sorted_report_and_recovery_from_either_file(self):
        red, blue = map(hud.encode_enemy_portraits, (self.red, self.blue))
        self.store.append(self.stamp, 30, 0, Result.TIMEOUT, remaining_seconds=0)
        lock = sqlite3.connect(self.db)
        try:
            with lock, self.assertLogs("orbital", level="ERROR"):
                lock.execute("BEGIN IMMEDIATE")
                self.store.append(self.stamp, 89, 1, Result.DEFEAT, remaining_seconds=41, portraits=red)
                self.store.append(self.stamp, 12, 2, Result.DEFEAT, remaining_seconds=63, portraits=blue)
        finally:
            lock.close()
        self.store.service(35)
        self.store.close()
        for remove in (None, self.path, self.db):
            if remove:
                remove.unlink()
                self.logger().close()
            book = load_workbook(self.path)
            self.addCleanup(book.close)
            sheet = book["Attempts"]
            self.assertEqual(sheet.auto_filter.ref, "A1:I4")
            self.assertEqual(sheet.freeze_panes, "D2")
            self.assertEqual(tuple(next(sheet.values)), PORTRAIT_HEADERS)
            self.assertEqual([(sheet[f"A{i}"].value, sheet[f"H{i}"].value) for i in (2, 3, 4)],
                             [(3, 63), (1, 0), (2, 41)])
            self.assertEqual(sheet["E3"].value, "Timeout")
            self.assertEqual(sheet["E3"].fill.patternType, "solid")
            self.assertEqual(sheet["C2"].number_format, "0%")
            self.assertEqual(len(sheet._images), 2)
            for image, row, jpeg in zip(sheet._images, (2, 4), (blue, red)):
                anchor = image.anchor
                self.assertEqual(anchor.editAs, "twoCell")
                self.assertEqual((anchor._from.col, anchor.to.col), (8, 8))
                self.assertEqual((anchor._from.row, anchor.to.row), (row - 1, row - 1))
                self.assertEqual(sheet.row_dimensions[row].height, 48)
                self.assertEqual(image._data(), jpeg)
            self.assertFalse(book["Sessions"]._images)

    def test_legacy_portrait_in_j_reappears_in_i_with_correct_seconds(self):
        old = Workbook()
        attempts = old.active
        attempts.title = "Attempts"
        attempts.append(LEGACY_PORTRAIT_HEADERS)
        start = self.stamp.isoformat()
        attempts.append([14, self.stamp, 0.72, "Read", "Defeat", 1340, "Team A", start, 52])
        jpeg = hud.encode_enemy_portraits(self.blue)
        attempts.add_image(Image(BytesIO(jpeg)), "J2")
        old.create_sheet("Sessions").append(LEGACY_SESSION_HEADERS)
        old.save(self.path)
        self.store.close()
        book = load_workbook(self.path)
        self.addCleanup(book.close)
        self.assertEqual(tuple(next(book.active.values)), PORTRAIT_HEADERS)
        self.assertEqual(book.active["A2"].value, 14)
        self.assertEqual(book.active["G2"].value, start)
        self.assertEqual(book.active["H2"].value, 52)
        image, = book.active._images
        self.assertEqual((image.anchor._from.col, image.anchor._from.row), (8, 1))
        self.assertEqual(image._data(), jpeg)
        self.assertNotIn("Preset", next(book["Sessions"].values))

    def test_failed_image_insert_keeps_the_result_once(self):
        with patch("orbital.storage._save_portraits", side_effect=sqlite3.OperationalError), \
                self.assertLogs("orbital", level="WARNING"):
            self.assertEqual(self.store.append(self.stamp, 63, 0, portraits=b"test"), 1)
        self.assertFalse(self.store.pending)
        self.assertEqual(self.store.db.execute("SELECT hp FROM attempts").fetchall(), [(63,)])

    def test_export_prefers_retry_gap_with_bounded_wait_and_immediate_sqlite(self):
        session = Session(self.store, 0, device=Mock(), enemy_portraits=True)
        jpeg = hud.encode_enemy_portraits(self.blue)
        self.store.append(self.stamp, 63, 0, portraits=jpeg)
        session.maintain(EXPORT_INTERVAL)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.store._read_portraits(1), jpeg)
        session.battle.defeated = True
        session.maintain(EXPORT_INTERVAL + 1)
        self.assertTrue(self.path.exists())
        self.path.unlink()
        session.battle.defeated = False
        self.store.append(self.stamp, 87, EXPORT_INTERVAL + 2, portraits=jpeg)
        session.maintain(2 * EXPORT_INTERVAL + 91)
        self.assertTrue(self.path.exists())
