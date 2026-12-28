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
from orbital.vision import floors, hud, ocr, timer
from orbital.vision.calibration import CalibrationPending
from orbital.vision.capture import GameCapture, screen_position

log = logging.getLogger("orbital")


class Session:
    def __init__(self, results, now, *, device=None, debug_hp=False, enemy_portraits=False):
        self.results = results
        self.debug_hp = debug_hp and results is not None
        self.enemy_portraits = enemy_portraits and results is not None
        self.pending_portraits = None
        self.device = device
        self.tracker = None
        self._tracked_scene = None
        self._tracker_failed = False
        self.stats = Stats(now)
        self.battle = Battle()
        self.floor_return = FloorRecovery()
        self.pending_at = None
        self.pending_timer = None
        self.next_report = now + 30
        self.next_watchdog = now + WATCHDOG_INTERVAL
        self.next_diagnostic = now
        self.last_change = now
        self.signature = None
        self.status = "Starting"
        self._report_badge = self._report_floor = None

    def track(self, kind, **fields):
        """A diagnostic failure must never cancel an action or a result."""
        if self.tracker is None or self._tracker_failed:
            return
        try:
            self.tracker.emit(kind, **fields)
        except Exception as exc:
            self._tracker_failed = True
            log.warning("Bug tracker events disabled (%s). Macro continues.", type(exc).__name__)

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

    def record(self, image=None, result: Result = Result.DEFEAT, *, scaled_live=False, bar=None,
               fallback_timer=None) -> None:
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
        number = seconds = floor = None
        if self.results is not None:
            try:
                if result == Result.TIMEOUT:
                    seconds = 0
                else:
                    seconds = timer.read_seconds(self.pending_timer)
                    if seconds is None and fallback_timer is not None:
                        seconds = timer.read_seconds(fallback_timer)
            except Exception as exc:
                log.warning("Stage timer unavailable: %s", exc)
            try:
                floor = self.report_floor()
            except Exception as exc:
                floor = None
                log.warning("Floor unavailable for report: %s", exc)
            portraits = None
            if self.pending_portraits is not None:
                try:
                    portraits = hud.encode_enemy_portraits(self.pending_portraits)
                except Exception as exc:
                    log.warning("Enemy portraits could not be encoded: %s", exc)
            debug = HPDebug(image, bar) if self.debug_hp else None
            number = self.results.append(
                self.pending_at, hp, self.stats.last_attempt, result, floor=floor, debug=debug,
                remaining_seconds=seconds, portraits=portraits,
            )
            if hp is not None:
                self.stats.reads += 1
                if self.stats.best is None or hp < self.stats.best:
                    self.stats.best = hp
            log.info(
                "Attempt %s | enemy HP %s | %s | floor %s | time left %s",
                number or "queued",
                f"{hp}%" if hp is not None else "unreadable",
                result,
                floor or "-",
                f"{seconds}s" if seconds is not None else "-",
            )
        else:
            log.info("Attempt %d", self.stats.attempts)
        if self.tracker is not None:
            self.track("attempt_end", result=str(result), result_id=number, enemy_hp=hp,
                       floor=floor or self.floor_return.floor, remaining_seconds=seconds,
                       retry_count=self.battle.retries)
        self.pending_at = None
        self.pending_timer = None
        self.pending_portraits = None

    def incident(self, pid, now):
        if now >= self.next_diagnostic:
            self.next_diagnostic = now + WATCHDOG_INTERVAL
            diagnose(pid, use_ocr=self.results is not None, device=self.device)

    def reset_observations(self):
        """Keep pending results and key limits, discard stale screen evidence."""
        if self.tracker is not None and self._tracked_scene is not None:
            self.track("capture_reset")
            self._tracked_scene = None
        self.battle.live_frames = 0
        self.floor_return.reset()

    def handle(self, sct, pid: int, view: hud.Observation, now: float) -> bool:
        """Handle one observation. True asks the monitor to refresh capture."""
        if self.tracker is not None and self._tracked_scene != view.scene:
            self._tracked_scene = view.scene
            self.track("scene", scene=view.scene.name)
        if view.signature != self.signature:
            self.signature = view.signature
            self.last_change = now
        first_zero = view.match is not None and not self.battle.defeated
        action = self.battle.observe(view.scene, now)
        if first_zero:
            self.pending_at = datetime.now()
            # Keep the first 0% frame even if pause or retry takes several tries.
            self.pending_timer = view.timer.copy() if view.timer is not None else None
            self.next_watchdog = now + WATCHDOG_INTERVAL
            log.info("0%% HP detected (match %.4f, offset %s)", *view.match)
            self.track("player_zero_hp")
            if self.enemy_portraits:
                try:
                    self.pending_portraits = hud.capture_enemy_portraits(sct, view.match.offset)
                except (macos.FailSafeException, CalibrationPending):
                    raise
                except Exception as exc:
                    log.warning("Enemy portraits unavailable: %s", exc)

        if action == Action.RESUMED:
            self.record()  # No readable pause if a battle resumed independently.
            self.floor_return.reset()
            if self.battle.recovering:
                self.stats.recovered += 1
                self.battle.recovering = False
            self.update_status("New battle verified")
            self.track("battle_verified")
            self.next_watchdog = now + WATCHDOG_INTERVAL
        elif action == Action.COOLDOWN:
            self.track("cooldown")
            self.stats.errors += 1
            log.warning("Key limit reached. Cooling down before another verified attempt.")
            self.incident(pid, now)
        elif action in (Action.PAUSE, Action.RETRY):
            self.send(sct, pid, view, action)
        elif ENABLE_FLOOR_RECOVERY and view.scene in (Scene.BATTLE, Scene.UNKNOWN):
            self.check_floor(sct, pid, view, now)
        if now >= self.next_watchdog:
            self.track("watchdog")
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
            if self.tracker is not None:
                self.track("menu_requested", step=self.floor_return.step.name,
                           floor=self.floor_return.floor)
            if self.device is not None:
                return self.device.click(x, y)
            if isinstance(sct, GameCapture):
                sct.ensure_current()
            if macos.click(pid, *screen_position(sct, x, y)):
                return True
            self.floor_return.reset()
            return False

        try:
            lost = self.floor_return.tick(
                sct, view.scene, now, click, view.enemy, enemy_bar=view.enemy_bar, timer=view.timer,
            )
        except (macos.FailSafeException, CalibrationPending):
            raise
        except Exception as exc:
            self.stats.errors += 1
            self.floor_return.due = now + 2
            log.warning("Floor recovery check failed: %s", exc)
            return
        if self.tracker is not None and self.floor_return.victory_seen:
            self.floor_return.victory_seen = False
            self.track("attempt_end", result="Victory", result_id=None, floor=None)
        if lost:
            if self.tracker is not None:
                self.track("loss_verified", floor=self.floor_return.floor,
                           result=str(self.floor_return.result))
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
                fallback_timer=self.floor_return.timer,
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
        if self.tracker is not None:
            self.track(action.name.lower() + "_requested")
        if self.device is not None:
            sent = self.device.press(action)
        else:
            if isinstance(sct, GameCapture):
                sct.ensure_current()
            sent = macos.press(pid, key)
        if self.tracker is not None:
            self.track(action.name.lower() + ("_sent" if sent else "_skipped"))
        if not sent:
            return
        self.battle.sent(action, time.monotonic())

        if action == Action.PAUSE:
            self.update_status("Checking pause menu")
            tries = self.battle.pauses
        else:
            self.update_status("Checking for a new battle")
            tries = self.battle.retries
            self.record(image, bar=bar, fallback_timer=view.timer)
        if tries > 1:
            log.warning("Repeated %s after checking the screen (try %d)", key, tries)

    def maintain(self, now):
        if self.results is not None:
            between_attempts = self.battle.defeated and self.pending_at is None
            self.results.service(now, defer_export=self.enemy_portraits and not between_attempts)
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
