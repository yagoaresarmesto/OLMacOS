"""Startup, shutdown and the capture loop. Session owns the game state."""

import logging
import time
from contextlib import nullcontext

from mss import MSS

from config import (
    AUTO_CALIBRATE,
    BACKGROUND_MODE,
    BUG_TRACKER,
    DEBUG_HP,
    ENABLE_ENEMY_HP_LOGGING,
    ENABLE_FLOOR_RECOVERY,
    EXCEL_ENEMY_PORTRAITS,
    POST_RETRY_DELAY,
    SEARCH_INTERVAL,
    START_DELAY,
    WINDOW_CHECK_INTERVAL,
)
from orbital import macos, startup
from orbital.background import BackgroundDevice
from orbital.battle import Scene
from orbital.diagnostics import configure_logging
from orbital.session import Session
from orbital.storage import ResultsLogger
from orbital.vision.calibration import CalibrationPending, locate
from orbital.vision.capture import GameCapture, on_display
from orbital.vision.hud import get_capture_region, load_template, observe

log = logging.getLogger("orbital")


def calibrate(source, pid):
    if isinstance(source, BackgroundDevice):
        window = source.window
        is_current = source.is_current
    elif not AUTO_CALIBRATE:
        return source
    else:
        window = macos.current_window(pid)
        if window is None or not on_display(source, window.bounds):
            raise CalibrationPending("Waiting for a fully visible MuMu window")

        def is_current():
            return macos.active_pid() == pid and macos.current_window(pid) == window

    frame = macos.game_window(pid, window)
    area = locate(frame, window.bounds) if frame is not None else None
    if area is None:
        raise CalibrationPending("Waiting for both HP bars in combat or pause")

    capture = GameCapture(source, area, is_current)
    capture.ensure_current()
    log.info("Calibrated MuMu: %dx%d at (%d, %d)", area.width, area.height, area.left, area.top)
    return capture


def monitor(session: Session, template) -> None:
    failures = 0
    waiting = 0
    device = session.device
    calibrated = device is not None or AUTO_CALIBRATE
    while True:
        try:
            session.maintain(time.monotonic())
            pid = device.connect() if device is not None else macos.active_pid()
            if not pid:
                session.reset_observations()
                session.update_status(
                    "Waiting for MuMu focus" if macos.emulator_running() else "Waiting for MuMu to start"
                )
                time.sleep(1)
                continue

            with (nullcontext(device) if device is not None else MSS()) as source:
                sct = calibrate(source, pid)
                waiting = 0
                next_check = time.monotonic() + WINDOW_CHECK_INTERVAL
                next_search = time.monotonic() + 10
                region = get_capture_region(
                    sct,
                    include_enemy=ENABLE_FLOOR_RECOVERY and session.results is not None,
                    include_timer=session.results is not None,
                )
                session.update_status("Monitoring MuMu")
                while device is not None or macos.active_pid() == pid:
                    start = time.monotonic()
                    if calibrated and start >= next_check:
                        sct.ensure_current()
                        next_check = start + WINDOW_CHECK_INTERVAL
                    view = observe(sct, region, template, session.battle.defeated, debug_hp=session.debug_hp)
                    now = time.monotonic()
                    session.stats.sample(now - start)
                    if device is None and macos.active_pid() != pid:
                        break
                    if session.handle(sct, pid, view, now):
                        break
                    # The Android image can resize inside an unchanged window.
                    # Leave the floor check in control while it is navigating menus.
                    if calibrated:
                        if (
                            view.scene != Scene.UNKNOWN
                            or view.enemy is not None
                            or session.floor_return.floor is not None
                        ):
                            next_search = now + 10
                        elif now >= next_search:
                            next_search = now + 30
                            try:
                                fresh = calibrate(source, pid)
                            except CalibrationPending:
                                sct.ensure_current()
                            else:
                                if fresh.viewport != sct.viewport:
                                    session.reset_observations()
                                    sct = fresh
                    if failures:
                        log.info("Monitoring recovered after %d errors.", failures)
                        session.stats.recovered += 1
                        failures = 0
                    session.maintain(time.monotonic())
                    # Avoid sampling while waiting for a key to take effect.
                    wait = session.battle.next_key - time.monotonic()
                    time.sleep(max(SEARCH_INTERVAL, min(POST_RETRY_DELAY, wait)))
            session.reset_observations()

        except CalibrationPending as exc:
            session.reset_observations()
            session.update_status(str(exc))
            waiting += 1
            time.sleep(min(waiting, 4))
        except macos.FailSafeException:
            raise
        except Exception:
            # A broken capture must not authorize stale clicks or confirm a restart.
            session.reset_observations()
            session.track("capture_error")
            failures += 1
            session.stats.errors += 1
            delay = min(30, 2 ** min(5, failures - 1))
            if failures <= 3 or failures % 10 == 0:
                log.exception("Monitoring error %d. Reopening capture in %ds.", failures, delay)
            time.sleep(delay)


def run_macro() -> None:
    with macos.single_instance():
        startup.prepare_workspace()
        device = BackgroundDevice() if BACKGROUND_MODE else None
        if device is None:
            macos.configure_input()
        configure_logging()
        startup.environment()
        template = load_template()
        results = ResultsLogger() if ENABLE_ENEMY_HP_LOGGING else None
        session = Session(results, time.monotonic(), device=device, debug_hp=DEBUG_HP,
                          enemy_portraits=EXCEL_ENEMY_PORTRAITS)
        try:
            if BUG_TRACKER:
                try:
                    from orbital.bug_tracker import Tracker

                    session.tracker = Tracker().start()
                except Exception as exc:
                    log.warning("Bug tracker unavailable (%s). Macro continues.", type(exc).__name__)
            session.maintain(time.monotonic())
            if results is not None and results.db is not None:
                log.info("[OK] SQLite database ready")
            mode = (
                f"Background mode on MuMu device {device.index}. Desktop input disabled."
                if device is not None else "Foreground mode. Bring MuMu to the foreground."
            )
            log.info("Starting in %ds. %s HP logging: %s", START_DELAY, mode, "on" if results else "off")
            if session.debug_hp:
                log.info("HP debug enabled. Saving enemy bars in data/debug_hp/")
            elif DEBUG_HP:
                log.warning("HP debug requires ENABLE_ENEMY_HP_LOGGING = true.")
            if session.enemy_portraits:
                log.info("Excel enemy portraits enabled at 0% player HP.")
            time.sleep(START_DELAY)
            monitor(session, template)
        except KeyboardInterrupt:
            log.info("Stop requested.")
        finally:
            try:
                session.close()
            finally:
                if session.tracker is not None:
                    try:
                        session.tracker.close()
                    except Exception as exc:
                        log.warning("Bug tracker shutdown incomplete (%s).", type(exc).__name__)
