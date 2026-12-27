"""Control re-entry after a loss. Each click requires a verified menu step."""

import logging

from config import DIRECT_MAP_AFTER, FLOOR_RECOVERY_WINDOW, MAX_KEY_ATTEMPTS, MENU_CLICK_DELAY
from orbital.battle import Result, Scene
from orbital.vision import floors
from orbital.vision.floors import Step

log = logging.getLogger("orbital")


class FloorRecovery:
    def __init__(self):
        self.sample = None
        self.sample_at = None
        self.floor = None
        self.step = Step.MAP
        self.tries = 0
        self.due = 0.0
        self.deadline = 0.0
        self.missing_since = None
        self.active_seconds = 0.0
        self.last_active = None
        self.enemy = None
        self.enemy_bar = None
        self.enemy_at = None
        self.timer = None
        self.timer_at = None
        self.result = Result.UNKNOWN
        self.victory_seen = False

    def reset(self):
        self.__init__()

    def tick(self, sct, scene: Scene, now: float, click, enemy=None, *, enemy_bar=None, timer=None) -> bool:
        """Return True only when a new loss has been verified."""
        if self.floor is None and timer is not None and (scene == Scene.BATTLE or enemy is not None):
            self.timer, self.timer_at = timer.copy(), now
        if self.floor is None and self.sample is not None and enemy is not None:
            self.enemy, self.enemy_bar, self.enemy_at = enemy, enemy_bar, now
            # A bright enemy bar can persist when player HP is too low to
            # identify combat. Keep the image, but never click on this evidence.
            if scene == Scene.UNKNOWN:
                self.last_active = self.missing_since = None
                return False
        if scene == Scene.BATTLE:
            self._track_battle(sct, now)
            return False

        self.last_active = None
        if scene != Scene.UNKNOWN or self.sample is None or now < self.due:
            return False
        if self.floor is None:
            return self._check_loss(sct, now)
        if now >= self.deadline:
            log.warning(
                "Re-entry window expired on floor %d at %s (%d clicks). Waiting for combat.",
                self.floor, self.step.name, self.tries,
            )
            self.reset()
            return False
        self.due = now + 0.65
        self._navigate(sct, self.sample[0], now, click)
        return False

    def _track_battle(self, sct, now):
        if self.last_active is not None:
            # Exclude manual pauses, app switches, sleep and long polling gaps.
            self.active_seconds += min(0.5, max(0, now - self.last_active))
        self.last_active = now
        self.missing_since = None
        if self.sample_at is None:
            self.sample_at = now + 3
        if self.sample is None and now >= self.sample_at:
            self.sample_at = now + 5
            self.sample = floors.floor_sample(sct)

    def _check_loss(self, sct, now):
        if self.missing_since is None:
            self.missing_since = now
            # Measure age before OCR or map loading.
            if self.enemy_at is None or now - self.enemy_at > 1.0:
                self.enemy = self.enemy_bar = None
            if self.timer_at is None or now - self.timer_at > 1.0:
                self.timer = None

        offset, badge = self.sample
        gap = now - self.missing_since
        direct = DIRECT_MAP_AFTER > 0 and self.active_seconds >= DIRECT_MAP_AFTER
        if gap > (20 if direct else 9):
            return False
        self.due = now + (0.45 if gap < 6 else 1.0)
        banner = floors.read_banner(sct, offset) if gap < 6 else None
        if banner == "victory":
            self.reset()
            self.victory_seen = True
            return False
        if banner is None:
            if not direct or gap < 2:
                return False
            frame = floors.menu_frame(sct, offset)
            if not floors.unfinished_map(frame):
                return False

        floor = floors.read_badge(badge)
        if floor is None:
            log.warning("Defeat, but the prior floor is unreadable. No menu input.")
            self.reset()
            return False
        if banner is None and not floors.verified(frame, Step.MAP, floor):
            return False
        if banner == "timeout":
            self.result = Result.TIMEOUT
        elif banner == "defeat":
            try:
                self.result = floors.defeat_reason(sct, offset)
            except Exception as exc:
                # The verified defeat still allows menu recovery.
                log.warning("Could not read the defeat subtitle: %s", exc)
        self.floor = floor
        self.deadline = now + FLOOR_RECOVERY_WINDOW
        self.due = now + 1.0
        log.info(
            "Floor %d: %s (%s). Verifying map.",
            self.floor, banner or "same floor after long fight", self.result,
        )
        return True

    def _navigate(self, sct, offset, now, click):
        # The full game area is scanned only during verified menu recovery.
        frame = floors.menu_frame(sct, offset)
        step = floors.layout(frame)
        if step is None:
            return
        if step != self.step:
            if self.tries == 0 or step.value != self.step.value + 1:
                return
            self.step, self.tries = step, 0
        if self.tries >= MAX_KEY_ATTEMPTS:
            log.warning("Floor %d: %s retry limit reached.", self.floor, step.name)
            self.reset()
            return
        if not floors.verified(frame, step, self.floor):
            self.due = now + 2
            return
        # A fade, popup, or change of selection during OCR cancels the click.
        if not floors.unchanged(frame, floors.menu_frame(sct, offset), step):
            return
        x, y = floors.TARGET[step]
        if click(x + offset[0], y + offset[1]):
            self.tries += 1
            self.due = now + MENU_CLICK_DELAY
            log.info("Floor %d: %s (try %d)", self.floor, step.name, self.tries)
