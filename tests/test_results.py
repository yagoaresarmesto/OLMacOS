import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from config import EXPORT_INTERVAL
from orbital.excel import HEADERS
from orbital.storage import ResultsLogger


class StorageTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = folder / "test.xlsx"
        self.database = folder / "test.sqlite3"
        self.stamp = datetime(2026, 12, 26, 1, 15, 20)

    def report(self, path=None):
        book = load_workbook(path or self.path, read_only=True)
        try:
            return list(book.active.values)
        finally:
            book.close()

    def logger(self):
        store = ResultsLogger(self.database, self.path)
        self.addCleanup(store.close)
        return store

    def test_v1_migration_preserves_rows_and_never_guesses_a_timeout(self):
        old = sqlite3.connect(self.database)
        with old:
            old.execute("CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT)")
            old.execute("CREATE TABLE attempts (id INTEGER PRIMARY KEY, detected_at TEXT, hp INTEGER)")
            old.execute("INSERT INTO attempts VALUES (17, ?, NULL)", (self.stamp.isoformat(),))
            old.execute("PRAGMA user_version=1")
        old.close()
        store = self.logger()
        self.assertEqual(store.append(self.stamp, 14, 0, "Timeout"), 18)
        self.assertEqual(store.db.execute("PRAGMA user_version").fetchone()[0], 2)
        store.close()
        rows = self.report()
        self.assertEqual(rows[1], (18, self.stamp, 0.14, "Read", "Timeout"))
        self.assertEqual(rows[2], (17, self.stamp, None, "Unreadable", "Unknown"))

    def test_result_is_filterable_and_independent_of_ocr(self):
        store = self.logger()
        store.append(self.stamp, None, 1, "Timeout")
        store.append(self.stamp, 32, 2, "Defeat")
        store.append(self.stamp, 0, 3, "Timeout")
        store.close()
        book = load_workbook(self.path)
        self.addCleanup(book.close)
        self.assertEqual(book.active.auto_filter.ref, "A1:E4")
        self.assertEqual(book.active["E2"].fill.patternType, "solid")
        self.assertIsNone(book.active["E3"].fill.patternType)
        rows = self.report()
        self.assertEqual([r[2:] for r in rows[1:]], [
            (0, "Read", "Timeout"), (0.32, "Read", "Defeat"), (None, "Unreadable", "Timeout")
        ])
        self.database.unlink()
        self.logger().close()
        self.assertEqual(self.report(), rows)

    def test_import_only_once_and_export_on_stop(self):
        book = Workbook()
        book.active.title = "Attempts"
        book.active.append(HEADERS)
        book.active.append([5, self.stamp, 0.68, "Read"])
        book.active.append([1, self.stamp, None, "Unreadable"])
        book.save(self.path)
        original = self.path.read_bytes()
        first = self.logger()
        self.assertEqual(first.append(self.stamp, 88, 10), 6)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.path.with_suffix(".pre-sqlite.xlsx").read_bytes(), original)
        first.close()
        second = self.logger()
        self.assertEqual(second.append(self.stamp, 0, 0), 7)
        second.close()
        data = self.report()
        self.assertEqual([row[0] for row in data[1:]], [7, 5, 6, 1])
        self.assertEqual([row[2] for row in data[1:]], [0, 0.68, 0.88, None])

    def test_commit_visible_immediately_and_excel_retry(self):
        store = self.logger()
        store.append(self.stamp, 50, 0)
        store.service(EXPORT_INTERVAL - 1)
        self.assertFalse(self.path.exists())
        other = sqlite3.connect(self.database)
        try:
            self.assertEqual(other.execute("SELECT hp FROM attempts").fetchall(), [(50,)])
        finally:
            other.close()
        store.service(EXPORT_INTERVAL)
        first = self.path.read_bytes()
        store.append(self.stamp, 55, EXPORT_INTERVAL + 1)
        with patch("orbital.excel.os.replace", side_effect=PermissionError), self.assertLogs("orbital"):
            store.service(EXPORT_INTERVAL * 2)
        self.assertEqual(self.path.read_bytes(), first)
        store.service(EXPORT_INTERVAL * 2 + 61)
        self.assertEqual(len(self.report()), 3)

    def test_locked_database_retries_once_without_duplicates(self):
        store = self.logger()
        store.service(0)
        with sqlite3.connect(self.database) as other:
            other.execute("BEGIN IMMEDIATE")
            with self.assertLogs("orbital"):
                self.assertIsNone(store.append(self.stamp, 0, 1))
            store.append(self.stamp, 30, 2, "Timeout")
            self.assertEqual(len(store.pending), 2)
        other.close()
        store.service(35)
        store.service(40)
        self.assertFalse(store.pending)
        self.assertEqual(store.db.execute("SELECT result FROM attempts WHERE id=2").fetchone(),
                         ("Timeout",))
        self.assertEqual(
            store.db.execute("SELECT id, hp FROM attempts ORDER BY id").fetchall(),
            [(1, 0), (2, 30)],
        )

    def test_bad_legacy_file_is_never_overwritten(self):
        self.path.write_bytes(b"not an Excel file")
        with self.assertLogs("orbital"):
            for _ in range(2):
                store = self.logger()
                store.append(self.stamp, None, 1)
                store.close()
        self.assertEqual(self.path.read_bytes(), b"not an Excel file")
        self.assertEqual(len(self.report(self.path.with_suffix(".recovered.xlsx"))), 3)
