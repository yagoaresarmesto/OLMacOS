import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from orbital import app, macos
from orbital.macos import single_instance


class AppTests(unittest.TestCase):
    def test_second_instance_blocked_then_lock_released(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lock"
            with single_instance(path):
                with self.assertRaises(RuntimeError), single_instance(path):
                    self.fail("double start")
            with single_instance(path):
                pass

    def test_click_requires_same_process_and_foreground(self):
        with (
            patch("orbital.macos.active_pid", side_effect=[None, 99, 42]),
            patch("orbital.macos.pyautogui.click") as click,
        ):
            self.assertFalse(macos.click(42, 688, 520))
            self.assertFalse(macos.click(42, 688, 520))
            self.assertTrue(macos.click(42, 688, 520))
            click.assert_called_once_with(688, 520)

    def test_stop_during_startup_closes_store_without_opening_capture(self):
        with (
            patch("orbital.macos.single_instance", return_value=nullcontext()),
            patch("orbital.app.startup.prepare_workspace"),
            patch("orbital.app.startup.environment"),
            patch("orbital.macos.configure_input"),
            patch("orbital.app.configure_logging"),
            patch("orbital.app.BUG_TRACKER", False),
            patch("orbital.app.ENABLE_ENEMY_HP_LOGGING", True),
            patch("orbital.app.ResultsLogger") as store,
            patch("orbital.app.MSS") as capture,
            patch("orbital.app.time.sleep", side_effect=KeyboardInterrupt),
        ):
            store.return_value.failures = 0
            store.return_value.pending = []
            app.run_macro()
        capture.assert_not_called()
        store.return_value.close.assert_called_once()
