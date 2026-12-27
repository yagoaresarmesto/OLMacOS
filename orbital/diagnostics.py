"""Session metrics, bounded logs and diagnostic screenshots."""

import logging
import resource
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from logging.handlers import RotatingFileHandler
from typing import NamedTuple

import cv2
import numpy as np

from config import INCIDENT_DIR, INCIDENT_LIMIT, LOG_FILE
from orbital import macos
from orbital.battle import Result
from orbital.vision import ocr

log = logging.getLogger("orbital")


def configure_logging():
    log.setLevel(logging.INFO)
    log.propagate = False
    if log.handlers:
        return
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    log.addHandler(console)
    try:
        file = RotatingFileHandler(LOG_FILE, maxBytes=512_000, backupCount=2, encoding="utf-8")
    except OSError:
        log.warning("Cannot open macro.log. Using console only.")
    else:
        file.setFormatter(formatter)
        log.addHandler(file)


def diagnose(pid, use_ocr=True, *, device=None):
    """Diagnostic OCR is advisory only. Its output never authorizes input."""
    try:
        def current():
            return device.is_current() if device is not None else macos.active_pid() == pid

        if not pid or not current():
            return
        frame = macos.game_window(pid, device.window) if device is not None else macos.game_window(pid)
        if frame is None or not current():
            return
        if INCIDENT_LIMIT > 0:
            INCIDENT_DIR.mkdir(exist_ok=True)
            path = INCIDENT_DIR / time.strftime("incident-%Y%m%d-%H%M%S.jpg")
            if not cv2.imwrite(str(path), frame, [cv2.IMWRITE_JPEG_QUALITY, 78]):
                raise OSError("Could not save diagnostic image")
            for old in sorted(INCIDENT_DIR.glob("incident-*.jpg"))[:-INCIDENT_LIMIT]:
                old.unlink(missing_ok=True)
            log.warning("Diagnostic image: %s", path.name)
        if use_ocr:
            pytesseract = ocr.configure_ocr()

            text = pytesseract.image_to_string(frame, config="--psm 11", timeout=2).lower()
            for reason, words in (
                ("victory", ("victory", "floor clear", "stage clear")),
                ("connection issue", ("disconnect", "connection", "network", "reconnect")),
                ("pause menu", ("paused the battle", "close challenge")),
                ("defeat screen", ("defeat", "challenge failed")),
                ("floor selection", ("orbital lift",)),
            ):
                if any(word in text for word in words):
                    log.warning("Possible %s. Waiting for a recognized battle.", reason)
                    break
    except Exception as exc:
        log.warning("Diagnostic unavailable: %s", exc)


class HPDebug(NamedTuple):
    crop: np.ndarray | None
    bar: np.ndarray | None

    def save(self, directory, number, detected_at, hp, result):
        if self.crop is None:
            raise ValueError("No fresh enemy HP image was available")

        # Integer enlargement preserves the exact OCR pixels, including dimming.
        zoom = cv2.resize(self.crop, None, fx=6, fy=6, interpolation=cv2.INTER_NEAREST)
        image = zoom
        if self.bar is not None:
            h, w = self.bar.shape[:2]
            image = np.full((h + 24 + zoom.shape[0], w, 3), 20, dtype=np.uint8)
            image[:h] = self.bar
            x = (w - zoom.shape[1]) // 2
            image[h + 12:-12, x:x + zoom.shape[1]] = zoom

        stamp = datetime.fromisoformat(detected_at).strftime("%Y%m%d-%H%M%S")
        reading = f"{hp}pct" if hp is not None else "unreadable"
        path = directory / f"{number:04d}_{reading}_{Result(result).value}_{stamp}.png"
        directory.mkdir(parents=True, exist_ok=True)
        ok, png = cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 3])
        if not ok:
            raise OSError("Could not encode the HP screenshot")
        with path.open("xb") as file:
            file.write(png)
        return path


@dataclass
class Stats:
    started: float
    attempts: int = 0
    reads: int = 0
    best: int | None = None
    last_attempt: float | None = None
    recovered: int = 0
    errors: int = 0
    samples: int = 0
    total: float = 0.0
    longest: float = 0.0

    def sample(self, duration):
        self.samples += 1
        self.total += duration
        self.longest = max(self.longest, duration)

    def report(self, now, status, results):
        elapsed = max(now - self.started, 0.01)
        rate = self.attempts * 3600 / elapsed
        best = "-" if self.best is None else f"{self.best}%"
        last = "-" if self.last_attempt is None else f"{now - self.last_attempt:.0f}s ago"
        accuracy = f"{100 * self.reads / self.attempts:.1f}%" if results and self.attempts else "-"
        # macOS reports peak resident memory in bytes.
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024**2
        log.info(
            "%s | %.2fh | %d attempts (%.1f/h), last %s | best %s, OCR accepted %s | "
            "recoveries %d, errors %d, queued %d | peak %.1f MiB | search avg %.1f ms, max %.1f ms",
            status,
            elapsed / 3600,
            self.attempts,
            rate,
            last,
            best,
            accuracy,
            self.recovered,
            self.errors + (results.failures if results else 0),
            len(results.pending) if results else 0,
            peak,
            1000 * self.total / max(1, self.samples),
            1000 * self.longest,
        )
        self.samples = 0
        self.total = self.longest = 0.0
