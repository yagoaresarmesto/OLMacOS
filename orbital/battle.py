"""Small, clock-driven controller. Only observed game states authorize keys."""

from dataclasses import dataclass
from enum import Enum, StrEnum, auto

from config import MAX_KEY_ATTEMPTS, POST_RETRY_DELAY, RECOVERY_COOLDOWN, RETRY_DELAY


class Scene(Enum):
    UNKNOWN = auto()
    BATTLE = auto()
    EMPTY = auto()
    PAUSED_EMPTY = auto()


class Result(StrEnum):
    DEFEAT = "Defeat"
    TIMEOUT = "Timeout"
    UNKNOWN = "Unknown"


class Action(Enum):
    PAUSE = auto()
    RETRY = auto()
    COOLDOWN = auto()
    RESUMED = auto()


@dataclass
class Battle:
    defeated: bool = False
    pauses: int = 0
    retries: int = 0
    live_frames: int = 0
    next_key: float = 0.0
    recovering: bool = False

    def observe(self, scene: Scene, now: float) -> Action | None:
        if scene == Scene.BATTLE:
            if self.defeated:
                self.live_frames += 1
                if self.live_frames >= 2:
                    self.defeated = False
                    self.pauses = self.retries = self.live_frames = 0
                    self.next_key = 0.0
                    return Action.RESUMED
            return None

        self.live_frames = 0
        if scene not in (Scene.EMPTY, Scene.PAUSED_EMPTY):
            return None

        self.defeated = True
        if now < self.next_key:
            return None

        paused = scene == Scene.PAUSED_EMPTY
        if (self.retries if paused else self.pauses) >= MAX_KEY_ATTEMPTS:
            self.recovering = True
            self.next_key = now + RECOVERY_COOLDOWN
            self.pauses = self.retries = 0
            return Action.COOLDOWN
        return Action.RETRY if paused else Action.PAUSE

    def sent(self, action: Action, now: float) -> None:
        # Only count a key after the last focus check and successful dispatch.
        if action == Action.PAUSE:
            self.pauses += 1
            self.next_key = now + RETRY_DELAY
            self.recovering |= self.pauses > 1
        elif action == Action.RETRY:
            self.retries += 1
            self.next_key = now + POST_RETRY_DELAY
            self.recovering |= self.retries > 1
