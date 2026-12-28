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

    def simulate(self, answers, expected, image=None, *, bar=None):
        with patch.object(ocr, "configure_ocr") as get_ocr, patch.object(ocr, "log"):
            read = get_ocr.return_value.image_to_string
            read.side_effect = answers
            self.assertEqual(ocr.read_enemy_percentage(self.crop if image is None else image, bar=bar), expected)
            self.assertEqual(read.call_count, len(answers))
            return read.call_args_list

    def test_matching_values_keep_the_two_original_passes(self):
        for value in (0, 7, 14, 70, 71, 72, 73, 79, 99, 100):
            with self.subTest(value=value):
                self.simulate([f"{value}%", f"{value} %"], value)

    @staticmethod
    def bar(hp, *, bright=False):
        image = np.zeros((38, 632, 3), np.uint8)
        color = (32, 45, 205) if bright else (11, 17, 92)
        image[7:30, 8:8 + round(616 * hp / 100)] = color
        image[9:27, 562:619] = 100  # Shadow and lettering obscure the right end.
        return image

    def test_red_fill_challenges_two_identical_false_readings(self):
        calls = self.simulate(["30%", "30%", "90"], 90, bar=self.bar(90))
        self.assertIn("--psm 8 ", calls[2].kwargs["config"])
        self.assertLess(calls[2].args[0].shape[1], calls[1].args[0].shape[1])
        self.simulate(["31%", "31%", "91"], 91, bar=self.bar(91))

    def test_credible_fill_keeps_real_thirty_and_needs_no_more_ocr(self):
        for value in (3, 15, 30, 55, 72, 89, 90, 93, 100):
            with self.subTest(value=value):
                self.simulate([f"{value}%", f"{value}%"], value, bar=self.bar(value))
        self.simulate(["30%", "30%"], 30, bar=self.bar(31, bright=True))

    def test_recheck_never_uses_bar_length_as_the_result(self):
        for word in ("30", "91", "70", "9", "090", "", RuntimeError("timeout")):
            with self.subTest(word=word):
                self.simulate(["30%", "30%", word], None, bar=self.bar(90))
        self.simulate(["30%", "90%"], None, bar=self.bar(90))
        self.simulate(["72%", "712%", "72%"], None, bar=self.bar(90))
        self.simulate(["72%", "712%", "72%"], 72, bar=self.bar(72))

    def test_unknown_fill_does_not_override_matching_ocr(self):
        broken = self.bar(90)
        broken[:, 120:300] = 0
        for bar in (broken, np.zeros_like(broken), broken[:3], broken[:, :68]):
            self.simulate(["30%", "30%"], 30, bar=bar)

    def test_timeout_scanlines_validate_the_same_way_as_full_debug_bars(self):
        for shift in (-8, 0, 8):
            full = np.zeros((54, 648, 3), np.uint8)
            full[8:46, 8 + shift:640 + shift] = self.bar(90, bright=True)
            for bar in (full, full[25:30].copy()):
                self.simulate(["30%", "30%", "90"], 90, bar=bar)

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
