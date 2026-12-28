import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

from config import DIRECT_MAP_AFTER, FLOOR_RECOVERY_WINDOW, MAX_KEY_ATTEMPTS
from orbital.battle import Scene
from orbital.recovery import FloorRecovery
from orbital.vision.floors import Step, defeat_reason, parse_floor, preview_floor, read_badge
from orbital.vision.hud import get_capture_region, load_template, observe
from orbital.vision.ocr import configure_ocr, read_enemy_percentage

FIXTURES = Path(__file__).parent / "fixtures"


class Capture:
    monitors = [None, dict(left=0, top=0, width=1512, height=982)]

    def __init__(self):
        self.image = np.zeros((982, 1512, 4), dtype=np.uint8)

    def grab(self, region):
        x, y = region["left"], region["top"]
        return self.image[y : y + region["height"], x : x + region["width"]]


def page(step):
    frame = np.zeros((850, 1512, 4), dtype=np.uint8)

    def color(x, y, bgr):
        frame[y - 5 : y + 5, x - 5 : x + 5, :3] = bgr

    if step == Step.MAP:
        color(566, 379, (134, 141, 76))
        color(680, 405, (109, 107, 49))
        color(1188, 726, (241, 185, 26))
        color(927, 201, (56, 138, 193))
    if step == Step.ENTER:
        for x in [1060, 1266]:
            color(x, 768, (73, 209, 247))
        for x in [1322, 1441]:
            color(x, 771, (223, 210, 191))
    if step == Step.CONFIRM:
        for x in [524, 718]:
            color(x, 714, (223, 210, 191))
        for x in [780, 998]:
            color(x, 714, (17, 207, 255))
        for x in [485, 825]:
            color(x, 93, (117, 70, 63))
    return frame


class PreviewOCRTests(unittest.TestCase):
    def setUp(self):
        try:
            configure_ocr()
        except RuntimeError as exc:
            self.skipTest(str(exc))

    def test_real_mumu_preview_after_defeat(self):
        # Captured with menu offset (0, 83). Only the floor label is retained.
        path = FIXTURES / "preview_1340.png"
        image = cv2.imread(str(path))
        self.assertIsNotNone(image)
        self.assertEqual(preview_floor(image), 1340)

    def test_actual_defeat_subtitles(self):
        screen = Capture()
        for label, reason in [("time_over", "Timeout"), ("defeat_elapsed", "Defeat")]:
            screen.image[538:581, 676:837, :3] = cv2.imread(str(FIXTURES / (label + ".png")))
            self.assertEqual(defeat_reason(screen, (0, 82)), reason)

    def test_real_battle_badge_with_thin_leading_digit(self):
        image = cv2.imread(str(FIXTURES / "battle_1340.png"))
        self.assertIsNotNone(image)
        self.assertEqual(read_badge(image), 1340)

    def test_paused_hp_under_fps_counter_in_800_point_window(self):
        image = cv2.imread(str(FIXTURES / "fps_percent.png"))
        self.assertIsNotNone(image)
        self.assertEqual(read_enemy_percentage(image), 45)

    def test_last_visible_bar_from_real_timeout(self):
        screen = Capture()
        screen.image[102:156, 868:1492, :3] = cv2.imread(str(FIXTURES / "last_bar.png"))
        template = load_template()
        region = get_capture_region(screen)
        original = screen.image
        for x, y in [(0, 0), (-8, -8), (8, 8), (0, -1)]:
            screen.image = np.roll(original, (y, x), axis=(0, 1))
            seen = observe(screen, region, template, debug_hp=True)
            self.assertEqual(seen.enemy.shape, (26, 68, 3))
            np.testing.assert_array_equal(seen.enemy_bar, screen.grab(region)[:, -648:, :3])
            self.assertEqual(read_enemy_percentage(seen.enemy), 15)
            compact = observe(screen, region, template)
            np.testing.assert_array_equal(compact.enemy_bar, seen.enemy_bar[25:30])
            self.assertEqual(read_enemy_percentage(compact.enemy, bar=compact.enemy_bar), 15)
        screen.image //= 2
        self.assertIsNone(observe(screen, region, template).enemy)
        small = get_capture_region(screen, include_enemy=False)
        self.assertEqual(small["width"], 648)
        self.assertIsNone(observe(screen, small, template).enemy)


class FloorTests(unittest.TestCase):
    def setUp(self):
        self.path = FloorRecovery()
        self.sct = Capture()
        self.click = Mock(return_value=True)
        self.ocr = self.enterContext(patch("orbital.vision.floors.read_label"))
        self.enterContext(patch("orbital.recovery.log"))

    def arm(self):
        self.sct.image[329:418, 33:39, :3] = (218, 180, 86)
        self.path.tick(self.sct, Scene.BATTLE, 0, self.click)
        self.path.tick(self.sct, Scene.BATTLE, 4, self.click)
        self.assertIsNotNone(self.path.sample)
        self.ocr.assert_not_called()

    def loss(self):
        self.arm()
        self.sct.image[461:518, 601:911, :3] = (25, 22, 90)
        self.sct.image[476:510, 701:811, :3] = 255
        self.ocr.side_effect = ["defeat", "1,340 floor"]
        self.assertTrue(self.path.tick(self.sct, Scene.UNKNOWN, 5, self.click))

    def show(self, step, now, labels):
        self.sct.image[82:932] = page(step)
        self.ocr.side_effect = labels
        return self.path.tick(self.sct, Scene.UNKNOWN, now, self.click)

    def test_strict_floor_parsing(self):
        self.assertEqual(parse_floor("1,340 Floor"), 1340)
        self.assertEqual(parse_floor("1 340 floor"), 1340)
        self.assertEqual(parse_floor("1340", map_row=True), 1340)
        for text in ("", "0", "Level 183", "1340", "13?0 floor", "1340 floors"):
            self.assertIsNone(parse_floor(text))

    def test_never_select_on_initial_map_or_after_victory(self):
        self.show(Step.MAP, 0, [])
        self.click.assert_not_called()
        self.arm()
        self.path.active_seconds = DIRECT_MAP_AFTER + 5
        self.sct.image[475:502, 705:811, :3] = 255
        self.ocr.side_effect = ["victory"]
        self.path.tick(self.sct, Scene.UNKNOWN, 100, self.click)
        self.show(Step.MAP, 108, [])
        self.click.assert_not_called()
        self.assertIsNone(self.path.sample)

    def test_timeout_and_three_verified_steps(self):
        self.arm()
        self.sct.image[477:509, 701:811, :3] = 255
        self.ocr.side_effect = ["time over", "1,340 floor"]
        self.assertTrue(self.path.tick(self.sct, Scene.UNKNOWN, 95, self.click))
        self.assertEqual(self.path.result, "Timeout")
        self.show(Step.MAP, 100, ["orbital lift", "1340"])
        self.show(Step.ENTER, 102, ["orbital lift", "1340 floor"])
        self.show(Step.CONFIRM, 104, ["confirm"])
        self.assertEqual(
            [c.args for c in self.click.call_args_list], [(688, 519), (1230, 852), (965, 800)]
        )

    def test_defeat_recovers_when_preview_misreads_leading_one(self):
        self.loss()
        self.show(Step.MAP, 12, ["orbital lift", "1340"])
        self.ocr.reset_mock()
        self.show(Step.ENTER, 14, ["orbital lift", "] 340 floor", "1340 floor"])
        self.assertEqual([c.args[1] for c in self.ocr.call_args_list], [130, 150, 130])
        self.show(Step.CONFIRM, 16, ["confirm"])
        self.assertEqual(
            [c.args for c in self.click.call_args_list], [(688, 519), (1230, 852), (965, 800)]
        )

    def test_preview_never_reinterprets_a_valid_number(self):
        for number in (1340, 1341):
            with self.subTest(number=number):
                self.ocr.reset_mock()
                self.ocr.side_effect = [f"{number} floor"]
                self.assertEqual(preview_floor(self.sct.image), number)
                self.ocr.assert_called_once()

    def test_unreadable_or_mismatched_second_pass_blocks_enter_and_confirm(self):
        self.loss()
        self.show(Step.MAP, 12, ["orbital lift", "1340"])
        self.show(Step.ENTER, 14, ["orbital lift", "] 340 floor", "l 340 floor"])
        self.show(Step.ENTER, 17, ["orbital lift", "] 340 floor", "1341 floor"])
        self.show(Step.CONFIRM, 20, [])
        self.click.assert_called_once_with(688, 519)

    def test_wrong_floor_and_out_of_order_dialog(self):
        self.loss()
        self.show(Step.MAP, 8, ["orbital lift", "1341"])
        self.show(Step.CONFIRM, 12, [])
        self.click.assert_not_called()
        self.show(Step.MAP, 14, ["orbital lift", "1340"])
        self.show(Step.ENTER, 16, ["orbital lift", "1339 floor"])
        self.show(Step.CONFIRM, 18, [])
        self.click.assert_called_once_with(688, 519)

    def test_badge_fallback_still_requires_the_same_map_row(self):
        self.arm()
        self.sct.image[477:509, 701:811, :3] = 255
        self.ocr.side_effect = ["time over", "l ,340 floor", "1,340 floor"]
        self.assertTrue(self.path.tick(self.sct, Scene.UNKNOWN, 95, self.click))
        self.assertEqual(self.path.floor, 1340)
        self.show(Step.MAP, 100, ["orbital lift", "1341"])
        self.click.assert_not_called()

    def test_unreadable_badge_cancels_recovery(self):
        self.arm()
        self.sct.image[477:509, 701:811, :3] = 255
        self.ocr.side_effect = ["time over", "l ,340 floor", "] 340 floor"]
        self.assertFalse(self.path.tick(self.sct, Scene.UNKNOWN, 95, self.click))
        self.show(Step.MAP, 100, [])
        self.click.assert_not_called()
        self.assertIsNone(self.path.sample)

    def test_timeout_without_banner_needs_long_active_battle_and_matching_map(self):
        self.arm()
        for i in range(1, DIRECT_MAP_AFTER * 4 + 8):
            self.path.tick(self.sct, Scene.BATTLE, 4 + i * 0.25, self.click)
        self.path.tick(self.sct, Scene.UNKNOWN, 100, self.click)
        self.assertTrue(self.show(Step.MAP, 105, ["1340 floor", "orbital lift", "1340"]))
        self.click.assert_not_called()
        self.show(Step.MAP, 108, ["orbital lift", "1340"])
        self.click.assert_called_once_with(688, 519)

    def test_inactive_clock_does_not_count_a_sleep_gap(self):
        self.arm()
        self.path.tick(self.sct, Scene.BATTLE, 300, self.click)
        self.path.tick(self.sct, Scene.UNKNOWN, 301, self.click)
        self.show(Step.MAP, 305, [])
        self.click.assert_not_called()

    def test_last_fresh_image_only_and_no_per_frame_ocr(self):
        self.arm()
        latest = np.ones((26, 68, 3), dtype=np.uint8)
        self.path.tick(self.sct, Scene.BATTLE, 5, self.click, latest.copy())
        bar = object()
        self.path.tick(self.sct, Scene.UNKNOWN, 6, self.click, latest, enemy_bar=bar)
        self.ocr.assert_not_called()
        self.sct.image[477:509, 701:811, :3] = 255
        self.ocr.side_effect = ["time over", "1340 floor"]
        self.assertTrue(self.path.tick(self.sct, Scene.UNKNOWN, 6.25, self.click))
        self.assertIs(self.path.enemy, latest)
        self.assertIs(self.path.enemy_bar, bar)
        self.path.reset()
        self.assertIsNone(self.path.enemy)
        self.assertIsNone(self.path.enemy_bar)

    def test_old_percentage_never_used_after_gap(self):
        self.arm()
        self.path.tick(self.sct, Scene.BATTLE, 5, self.click, np.ones((26, 68, 3)),
                       enemy_bar=object(), timer=np.ones((54, 100, 3)))
        self.sct.image[477:509, 701:811, :3] = 255
        self.ocr.side_effect = ["time over", "1340 floor"]
        self.assertTrue(self.path.tick(self.sct, Scene.UNKNOWN, 8, self.click))
        self.assertIsNone(self.path.enemy)
        self.assertIsNone(self.path.enemy_bar)
        self.assertIsNone(self.path.timer)
        self.assertEqual(self.path.result, "Timeout")

    def test_repeated_clicks_are_bounded(self):
        self.loss()
        for t in range(7, 27, 2):
            self.show(Step.MAP, t, ["orbital lift", "1340"])
        self.assertEqual(self.click.call_count, MAX_KEY_ATTEMPTS)

    def test_expired_or_stale_screen_cannot_click(self):
        self.loss()
        with patch("orbital.vision.floors.menu_frame", side_effect=[page(Step.MAP), page(None)]):
            self.show(Step.MAP, 7, ["orbital lift", "1340"])
        self.show(Step.MAP, 10 + FLOOR_RECOVERY_WINDOW, [])
        self.click.assert_not_called()
