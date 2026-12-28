"""Command-level cleanup policy on disposable project roots."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from orbital.cleanup import clean
from orbital.macos import single_instance

SESSION = "logs/bug_tracker/20250101-120000-abcdef01"
HISTORY = [
    "data/results.xlsx", "data/results.sqlite3", "data/results.sqlite3-shm",
    "data/results.sqlite3-wal", "data/results.sqlite3-journal", "data/results.tmp.xlsx",
    "data/results.recovered.xlsx", "data/debug_hp/0012_84pct_Defeat_20250101-120100.png",
    "data/debug_hp/10123_unreadable_Timeout_20250101-120200.png",
    "logs/incidents/incident-20250101-120300.jpg", "logs/macro.log", "logs/macro.log.2",
]
PROTECTED = [
    "data/results.pre-sqlite.xlsx", "logs/bug_tracker/active.json", SESSION + "/session.json",
    SESSION + "/unity.jsonl.gz",
    SESSION + "/events.jsonl", SESSION + "/attempts.jsonl", SESSION + "/incidents/0001/timeline.jsonl",
    SESSION + "/incidents/0001/report.md", SESSION + "/incidents/0001/incident.json",
]
OTHER = [
    "config.toml", "config.example.toml", "patrones.npz", "data/custom.xlsx",
    "data/debug_hp/mine.png", "logs/incidents/private.jpg", "logs/bug_tracker/archive/attempts.jsonl",
    SESSION + "/incidents/0001/notes.md", "data/results.sqlite3.copy",
]


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        for name in HISTORY + PROTECTED + OTHER:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)

    def verify_kept(self, names):
        for name in names:
            self.assertEqual((self.root / name).read_text(), name)

    def test_reset_preserves_tracker_backups_and_personal_files(self):
        with patch("builtins.input", return_value="clean"):
            self.assertEqual(clean(self.root), 0)
        self.verify_kept(PROTECTED + OTHER)
        self.assertTrue(all(not (self.root / name).exists() for name in HISTORY))
        self.assertIn("ALL only", self.output.getvalue())

    def test_explicit_all_only_removes_generated_files(self):
        with patch("builtins.input", return_value="ALL"):
            self.assertEqual(clean(self.root), 0)
            self.assertEqual(clean(self.root), 0)
        self.assertTrue(all(not (self.root / name).exists() for name in HISTORY + PROTECTED))
        self.verify_kept(OTHER)

    def test_cancellation_and_busy_project(self):
        with patch("builtins.input", side_effect=["", "yes", EOFError()]):
            for _ in range(3):
                clean(self.root)
        with single_instance(self.root / ".macro.lock"), self.assertRaises(RuntimeError):
            clean(self.root)
        self.verify_kept(HISTORY + PROTECTED + OTHER)

    def test_links_do_not_redirect_deletion(self):
        target = self.root / "other"
        target.mkdir()
        (target / "results.xlsx").write_text("keep")
        (self.root / "data").rename(self.root / "saved")
        (self.root / "data").symlink_to(target, target_is_directory=True)
        (self.root / "results.xlsx").symlink_to(target / "results.xlsx")
        with patch("builtins.input", return_value="ALL"):
            clean(self.root)
        self.assertEqual((target / "results.xlsx").read_text(), "keep")
        self.assertTrue((self.root / "results.xlsx").is_symlink())

    def test_changed_files_cancel_reset(self):
        def add_result(_):
            (self.root / "results.xlsx").touch()
            return "ALL"

        with patch("builtins.input", side_effect=add_result), self.assertRaisesRegex(RuntimeError, "changed"):
            clean(self.root)
        self.verify_kept(HISTORY + PROTECTED + OTHER)
