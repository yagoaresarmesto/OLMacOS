import unittest

from config import MAX_KEY_ATTEMPTS, POST_RETRY_DELAY, RECOVERY_COOLDOWN
from orbital.battle import Action, Battle, Scene


class BattleTests(unittest.TestCase):
    def test_unknown_does_not_authorize_keys_or_reset_a_defeat(self):
        battle = Battle()
        self.assertIsNone(battle.observe(Scene.UNKNOWN, 0))
        self.assertEqual(battle.observe(Scene.EMPTY, 1), Action.PAUSE)
        battle.sent(Action.PAUSE, 1)
        self.assertIsNone(battle.observe(Scene.PAUSED_EMPTY, 1.05))
        self.assertIsNone(battle.observe(Scene.UNKNOWN, 2))
        self.assertEqual(battle.observe(Scene.PAUSED_EMPTY, 3), Action.RETRY)
        battle.sent(Action.RETRY, 3)
        for t, scene in enumerate([Scene.UNKNOWN, Scene.BATTLE, Scene.UNKNOWN, Scene.BATTLE], 4):
            self.assertIsNone(battle.observe(scene, t))
            self.assertTrue(battle.defeated)
        self.assertEqual(battle.observe(Scene.BATTLE, 8), Action.RESUMED)

    def test_frozen_menu_is_rate_limited(self):
        battle = Battle()
        for i in range(MAX_KEY_ATTEMPTS):
            now = POST_RETRY_DELAY * i
            self.assertEqual(battle.observe(Scene.PAUSED_EMPTY, now), Action.RETRY)
            battle.sent(Action.RETRY, now)
            self.assertIsNone(battle.observe(Scene.PAUSED_EMPTY, now + 0.1))
        now = MAX_KEY_ATTEMPTS * POST_RETRY_DELAY
        self.assertEqual(battle.observe(Scene.PAUSED_EMPTY, now), Action.COOLDOWN)
        self.assertIsNone(battle.observe(Scene.PAUSED_EMPTY, now + RECOVERY_COOLDOWN - 1))
        self.assertIsNone(battle.observe(Scene.UNKNOWN, now + RECOVERY_COOLDOWN))
        self.assertEqual(battle.observe(Scene.PAUSED_EMPTY, now + RECOVERY_COOLDOWN), Action.RETRY)
