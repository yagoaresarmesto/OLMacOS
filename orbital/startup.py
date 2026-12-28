"""One-time setup and a read-only diagnostic. No controls are sent here."""

import logging
import os
import sqlite3
import time
from contextlib import closing, nullcontext

from mss import MSS

import config
from orbital import __version__, macos
from orbital.background import BackgroundDevice
from orbital.vision import floors, hud, ocr
from orbital.vision.patterns import load_patterns

log = logging.getLogger("orbital")


def prepare_workspace(root=config.PROJECT_DIR):
    """Run only under the original project lock, before opening logs or SQLite."""
    data, logs = root / "data", root / "logs"
    data.mkdir(exist_ok=True)
    logs.mkdir(exist_ok=True)
    local = root / "config.toml"
    if not local.exists():
        defaults = (root / "config.example.toml").read_bytes()
        with local.open("xb") as output:
            output.write(defaults)

    old_db = root / "results.sqlite3"
    old_report = root / "results.xlsx"
    if old_db.exists() or old_report.exists():
        if (data / old_db.name).exists() or (data / old_report.name).exists():
            raise RuntimeError("Results exist in both the project root and data/. Preserve both before starting.")
        if any(root.glob("results.sqlite3-*")):
            raise RuntimeError("SQLite has an outstanding journal. Close the other writer before migration.")
        # Move the report first. Roll it back if the database move fails.
        moved = []
        try:
            for src in (old_report, old_db):
                if src.exists():
                    moved.append((src, src.rename(data / src.name)))
        except OSError:
            for src, dst in reversed(moved):
                dst.rename(src)
            raise
    for name in ("macro.log", "macro.log.1", "macro.log.2", "incidents"):
        source, target = root / name, logs / name
        if source.exists() and not target.exists():
            try:
                source.rename(target)
            except OSError as exc:
                log.warning("Leaving %s in place: %s", name, exc)


def environment():
    """Report startup problems without blocking normal capture retries."""
    import Quartz

    log.info("OLMacOS %s | preset %s", __version__, config.PRESET or "-")
    load_patterns()
    log.info("[OK] HUD patterns")
    ok = True
    if not Quartz.CGPreflightScreenCaptureAccess():
        log.warning("Grant Screen Recording to Terminal or PyCharm and reopen it.")
        ok = False
    else:
        log.info("[OK] Screen recording")
    if config.BACKGROUND_MODE:
        if not config.MUMU_CLI.is_file() or not os.access(config.MUMU_CLI, os.X_OK):
            log.warning("Check MUMU_CLI in config.toml: %s", config.MUMU_CLI)
            ok = False
        else:
            log.info("[OK] MuMu CLI, device %d", config.MUMU_DEVICE_INDEX)
    else:
        from ctypes import CDLL, c_bool

        services = CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        services.AXIsProcessTrusted.restype = c_bool
        if not services.AXIsProcessTrusted():
            log.warning("Foreground input needs Accessibility permission.")
            ok = False
        else:
            log.info("[OK] Accessibility")
    if config.ENABLE_ENEMY_HP_LOGGING or config.ENABLE_FLOOR_RECOVERY:
        try:
            if "eng" not in ocr.configure_ocr().get_languages(config=""):
                raise RuntimeError("English OCR data is missing")
            log.info("[OK] Tesseract (eng)")
        except Exception as exc:
            log.warning("OCR unavailable: %s", exc)
            ok = False
    return ok


def check_database():
    if not config.ENABLE_ENEMY_HP_LOGGING:
        return
    path = config.DATABASE_FILE
    legacy = config.PROJECT_DIR / path.name
    if legacy.exists():
        if path.exists():
            raise RuntimeError("Results exist in both the root and data/ directories.")
        path = legacy
    if path.exists():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("SQLite integrity check failed")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (1, 2, 3, 4):
                raise RuntimeError(f"Unsupported SQLite version {version}")
        log.info("[OK] SQLite v%d (%s)", version, path.relative_to(config.PROJECT_DIR))
    else:
        log.info("No existing history. SQLite will be created on startup.")


def check():
    """Check one frame without a session, input adapter actions or file writes."""
    from orbital.app import calibrate

    log.info("Read-only diagnostic. No taps, keystrokes or results.")
    ok = environment()
    check_database()
    if config.BACKGROUND_MODE:
        device = BackgroundDevice()
        pid = device.connect()
        source = nullcontext(device)
    else:
        log.info("Bring MuMu to the foreground in %ss.", config.START_DELAY)
        time.sleep(config.START_DELAY)
        pid = macos.active_pid()
        if not pid:
            raise RuntimeError("MuMu must be in the foreground")
        source = MSS()

    with source as screen:
        capture = calibrate(screen, pid)
        log.info("[OK] MuMu capture")
        view = hud.observe(capture, hud.get_capture_region(capture), hud.load_template())
        if config.ENABLE_FLOOR_RECOVERY:
            sample = floors.floor_sample(capture)
            floor = floors.read_badge(sample[1]) if sample else None
            if floor is None:
                log.warning("Floor unreadable. Check the English battle badge.")
                ok = False
            else:
                log.info("[OK] Floor %d", floor)
        if config.ENABLE_ENEMY_HP_LOGGING:
            image, bar = view.enemy, view.enemy_bar
            if image is None:
                image, bar = hud.capture_enemy_bar(capture, view.match.offset if view.match else (0, 0))
            hp = ocr.read_enemy_percentage(
                image, scaled_live=view.enemy is not None and getattr(capture, "scaled", False), bar=bar,
            )
            if hp is None:
                log.warning("Enemy HP unreadable. Retry with both bars visible.")
                ok = False
            else:
                log.info("[OK] Enemy HP %d%%", hp)
    return ok
