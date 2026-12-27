"""Coordinate battle actions, floor recovery and exactly one record per attempt."""

import logging
import time
from datetime import datetime

import cv2
import numpy as np

from config import (
    ENABLE_FLOOR_RECOVERY,
    PAUSE_KEY,
    PERFORMANCE_LOG_INTERVAL,
    RETRY_KEY,
    WATCHDOG_INTERVAL,
)
from orbital import macos
from orbital.battle import Action, Battle, Result, Scene
from orbital.diagnostics import HPDebug, Stats, diagnose
from orbital.recovery import FloorRecovery
from orbital.vision import floors, hud, ocr
from orbital.vision.calibration import CalibrationPending
from orbital.vision.capture import GameCapture, screen_position

log = logging.getLogger("orbital")


class Session:
    def __init__(self, results, now, *, device=None, debug_hp=False):
        self.results = results
        self.debug_hp = debug_hp and results is not None
        self.device = device
        self.stats = Stats(now)
        self.battle = Battle()
        self.floor_return = FloorRecovery()
        self.pending_at = None
        self.next_report = now + 30
        self.next_watchdog = now + WATCHDOG_INTERVAL
        self.next_diagnostic = now
        self.last_change = now
        self.signature = None
        self.status = "Starting"
        self._report_badge = self._report_floor = None

    def update_status(self, status):
        if status != self.status:
            log.info(status)
            self.status = status

    def report_floor(self):
        """Only for storage. Never use a cached number to navigate the map."""
        recovery = self.floor_return
        if recovery.floor is not None:
            return recovery.floor
        if recovery.sample is None:
            return None
        badge = recovery.sample[1]
        # Ignore the dark animated background and minor brightness jitter
        # along glyph edges. Always compare to the last OCR sample.
        letters = np.maximum(cv2.cvtColor(badge, cv2.COLOR_BGR2GRAY), 152)
        if self._report_floor is None or cv2.norm(letters, self._report_badge, cv2.NORM_INF) > 12:
            self._report_floor = floors.read_badge(badge)
            self._report_badge = letters
        return self._report_floor

    def record(self, image=None, result: Result = Result.DEFEAT, *, scaled_live=False, bar=None) -> None:
        """Consume the defeat once, independently of the number of key retries."""
        if self.pending_at is None:
            return

        hp = None
        if self.results is not None and image is not None:
            try:
                hp = ocr.read_enemy_percentage(image, scaled_live=scaled_live)
            except Exception as exc:
                ocr.configure_ocr.cache_clear()
                self.stats.errors += 1
                log.warning("OCR unavailable for this attempt: %s", exc)

        self.stats.attempts += 1
        self.stats.last_attempt = time.monotonic()
        if self.results is not None:
            try:
                floor = self.report_floor()
            except Exception as exc:
                floor = None
                log.warning("Floor unavailable for report: %s", exc)
            debug = HPDebug(image, bar) if self.debug_hp else None
            number = self.results.append(
                self.pending_at, hp, self.stats.last_attempt, result, floor=floor, debug=debug
            )
            if hp is not None:
                self.stats.reads += 1
                if self.stats.best is None or hp < self.stats.best:
                    self.stats.best = hp
            log.info(
                "Attempt %s | enemy HP %s | %s | floor %s",
                number or "queued",
                f"{hp}%" if hp is not None else "unreadable",
                result,
                floor or "-",
            )
        else:
            log.info("Attempt %d", self.stats.attempts)
        self.pending_at = None

    def incident(self, pid, now):
        if now >= self.next_diagnostic:
            self.next_diagnostic = now + WATCHDOG_INTERVAL
            diagnose(pid, use_ocr=self.results is not None, device=self.device)

    def reset_observations(self):
        """Keep pending results and key limits, discard stale screen evidence."""
        self.battle.live_frames = 0
        self.floor_return.reset()

    def handle(self, sct, pid: int, view: hud.Observation, now: float) -> bool:
        """Handle one observation. True asks the monitor to refresh capture."""
        if view.signature != self.signature:
            self.signature = view.signature
            self.last_change = now
        if view.match and not self.battle.defeated:
            self.pending_at = datetime.now()
            self.next_watchdog = now + WATCHDOG_INTERVAL
            log.info("0%% HP detected (match %.4f, offset %s)", *view.match)

        action = self.battle.observe(view.scene, now)
        if action == Action.RESUMED:
            self.record()  # No readable pause if a battle resumed independently.
            self.floor_return.reset()
            if self.battle.recovering:
                self.stats.recovered += 1
                self.battle.recovering = False
            self.update_status("New battle verified")
            self.next_watchdog = now + WATCHDOG_INTERVAL
        elif action == Action.COOLDOWN:
            self.stats.errors += 1
            log.warning("Key limit reached. Cooling down before another verified attempt.")
            self.incident(pid, now)
        elif action in (Action.PAUSE, Action.RETRY):
            self.send(sct, pid, view, action)
        elif ENABLE_FLOOR_RECOVERY and view.scene in (Scene.BATTLE, Scene.UNKNOWN):
            self.check_floor(sct, pid, view, now)
        if now >= self.next_watchdog:
            self.next_watchdog = now + WATCHDOG_INTERVAL
            log.warning(
                "No progress for %ds. Scene: %s. HP area unchanged for %.0fs. "
                "Refreshing capture.",
                WATCHDOG_INTERVAL,
                view.scene.name,
                now - self.last_change,
            )
            self.incident(pid, now)
            return True
        return False

    def check_floor(self, sct, pid, view, now):
        def click(x, y):
            if self.device is not None:
                return self.device.click(x, y)
            if isinstance(sct, GameCapture):
                sct.ensure_current()
            if macos.click(pid, *screen_position(sct, x, y)):
                return True
            self.floor_return.reset()
            return False

        try:
            lost = self.floor_return.tick(sct, view.scene, now, click, view.enemy, enemy_bar=view.enemy_bar)
        except (macos.FailSafeException, CalibrationPending):
            raise
        except Exception as exc:
            self.stats.errors += 1
            self.floor_return.due = now + 2
            log.warning("Floor recovery check failed: %s", exc)
            return
        if lost:
            # Read the last visible enemy percentage only once, after the loss.
            # A previously logged pause/retry has already consumed pending_at.
            if not self.battle.defeated:
                self.pending_at = datetime.now()
            self.battle.defeated = True
            self.battle.recovering = True
            self.record(
                self.floor_return.enemy,
                self.floor_return.result,
                scaled_live=getattr(sct, "scaled", False),
                bar=self.floor_return.enemy_bar,
            )
            self.next_watchdog = now + WATCHDOG_INTERVAL
            self.update_status("Returning to the same floor")

    def send(self, sct, pid, view, action):
        image = bar = None
        if action == Action.RETRY and self.pending_at and self.results is not None:
            try:
                if self.debug_hp:
                    image, bar = hud.capture_enemy_bar(sct, view.match.offset)
                else:
                    image = hud.capture_enemy_percentage(sct, view.match.offset)
            except CalibrationPending:
                raise
            except Exception as exc:
                self.stats.errors += 1
                log.warning("Enemy capture failed: %s", exc)

        key = PAUSE_KEY if action == Action.PAUSE else RETRY_KEY
        if self.device is not None:
            sent = self.device.press(action)
        else:
            if isinstance(sct, GameCapture):
                sct.ensure_current()
            sent = macos.press(pid, key)
        if not sent:
            return
        self.battle.sent(action, time.monotonic())

        if action == Action.PAUSE:
            self.update_status("Checking pause menu")
            tries = self.battle.pauses
        else:
            self.update_status("Checking for a new battle")
            tries = self.battle.retries
            self.record(image, bar=bar)
        if tries > 1:
            log.warning("Repeated %s after checking the screen (try %d)", key, tries)

    def maintain(self, now):
        if self.results is not None:
            self.results.service(now)
        if PERFORMANCE_LOG_INTERVAL > 0 and now >= self.next_report:
            self.stats.report(now, self.status, self.results)
            self.next_report = now + PERFORMANCE_LOG_INTERVAL

    def close(self):
        try:
            self.record()
        finally:
            if self.results is not None:
                self.results.close()
            self.stats.report(time.monotonic(), "Stopped", self.results)
