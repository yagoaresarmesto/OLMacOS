"""Check the HP reader in isolation, including ambiguous OCR outputs."""

import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from orbital.vision import ocr


class EnemyOCRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # A real 72% HUD crop with simulated pause dimming and a 0.25 px
        # horizontal shift. Tesseract 5.5.1 reads the binary line as 712%.
        cls.crop = cv2.imread(str(Path(__file__).parent / "fixtures" / "paused_72.png"))

    def test_dimmed_resampled_72_with_tesseract(self):
        try:
            ocr.configure_ocr()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        self.assertEqual(ocr.read_enemy_percentage(self.crop), 72)

    def simulate(self, answers, expected, image=None):
        with patch.object(ocr, "configure_ocr") as get_ocr, patch.object(ocr, "log"):
            read = get_ocr.return_value.image_to_string
            read.side_effect = answers
            self.assertEqual(ocr.read_enemy_percentage(self.crop if image is None else image), expected)
            self.assertEqual(read.call_count, len(answers))
            return read.call_args_list

    def test_matching_values_keep_the_two_original_passes(self):
        for value in (0, 7, 14, 70, 71, 72, 73, 79, 99, 100):
            with self.subTest(value=value):
                self.simulate([f"{value}%", f"{value} %"], value)

    def test_recheck_uses_the_same_binary_pixels_in_single_word_mode(self):
        for value, split in [(72, 712), (73, 713), (79, 719)]:
            with self.subTest(value=value):
                calls = self.simulate([f"{value}%", f"{split}%", f"{value} %"], value)
                self.assertIn("--psm 7 ", calls[1].kwargs["config"])
                self.assertIn("--psm 8 ", calls[2].kwargs["config"])
                np.testing.assert_array_equal(calls[1].args[0], calls[2].args[0])

    def test_plausible_conflicts_and_unrelated_errors_stay_blank(self):
        for pair in [
            ("74%", "14%"), ("72%", "12%"), ("10%", "100%"), ("712%", "712%"),
            ("72%", "719%"), ("72%", "712"), ("", "712%"), ("712%", "72%"),
            ("7%", "717%"), ("100%", "110%"), ("72%", "72.0%"),
        ]:
            with self.subTest(pair=pair):
                self.simulate(pair, None)

    def test_missing_or_extra_ink_cannot_trigger_recheck(self):
        self.simulate(["72%", "712%"], None, np.zeros_like(self.crop))
        third = self.crop.copy()
        third[5:21, 3:6] = 110
        self.simulate(["72%", "712%"], None, third)

    def test_retry_must_confirm_both_digits_and_the_percent_sign(self):
        for word in ("", "72", "12%", "712%", "072%", RuntimeError("timeout")):
            with self.subTest(word=word):
                self.simulate(["72%", "712%", word], None)
