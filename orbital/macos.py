"""macOS integration and the last focus check before every input event."""

import fcntl
from contextlib import contextmanager
from typing import NamedTuple

import numpy as np
import objc
import pyautogui
from AppKit import NSRunningApplication, NSWorkspace

from config import MUMU_BUNDLE_ID, PROJECT_DIR
from orbital.vision.calibration import MIN_WIDTH, Rect

FailSafeException = pyautogui.FailSafeException


@contextmanager
def single_instance(path=PROJECT_DIR / ".macro.lock"):
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("This macro is already running.") from exc
        yield


def configure_input():
    # Keep macOS hot corners available. Ctrl+C and SIGTERM stop the loop.
    pyautogui.FAILSAFE = False


def press(pid: int, key: str) -> bool:
    if not pid or active_pid() != pid:
        return False
    pyautogui.press(key)
    return True


def click(pid: int, x: int, y: int) -> bool:
    if not pid or active_pid() != pid:
        return False
    pyautogui.click(x, y)
    return True


def active_pid() -> int | None:
    # Bound the lifetime of Cocoa objects created on every poll.
    with objc.autorelease_pool():
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app and app.bundleIdentifier() == MUMU_BUNDLE_ID:
            return int(app.processIdentifier())
    return None


def emulator_running():
    with objc.autorelease_pool():
        return bool(NSRunningApplication.runningApplicationsWithBundleIdentifier_(MUMU_BUNDLE_ID))


class Window(NamedTuple):
    number: int
    bounds: Rect


def current_window(pid):
    """Return the visible game window in the same logical units used by MSS."""
    import Quartz as q

    with objc.autorelease_pool():
        windows = q.CGWindowListCopyWindowInfo(q.kCGWindowListOptionOnScreenOnly, 0)
        # Front to back. Ignore the floating menu strip, but never click through
        # settings windows or other apps covering the game.
        foreground = []
        for w in windows:
            if w["kCGWindowLayer"] != 0:
                continue
            bounds = w["kCGWindowBounds"]
            if bounds["Height"] < 64 or bounds["Width"] < 64:
                continue
            rect = Rect(*(round(bounds[k]) for k in ("X", "Y", "Width", "Height")))
            if w["kCGWindowOwnerPID"] == pid and rect.width >= MIN_WIDTH and rect.height >= 440:
                if any(rect.intersects(other) for other in foreground):
                    return None
                return Window(int(w["kCGWindowNumber"]), rect)
            foreground.append(rect)
    return None


def named_window(pid, title, number=None):
    """Find one exact MuMu device window, including on an inactive Space."""
    import Quartz as q

    with objc.autorelease_pool():
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if not app or app.bundleIdentifier() != MUMU_BUNDLE_ID:
            return None
        # Enumerate once when binding. Recheck just the bound ID on later polls.
        option = q.kCGWindowListOptionAll if number is None else q.kCGWindowListOptionIncludingWindow
        windows = q.CGWindowListCopyWindowInfo(option, number or 0)
        found = None
        for w in windows or ():
            if w["kCGWindowOwnerPID"] != pid or w["kCGWindowLayer"] != 0:
                continue
            if w.get("kCGWindowName") != title:
                continue
            bounds = w["kCGWindowBounds"]
            rect = Rect(*(round(bounds[k]) for k in ("X", "Y", "Width", "Height")))
            if rect.width < MIN_WIDTH or rect.height < 440:
                continue
            if found is not None:
                return None
            found = Window(int(w["kCGWindowNumber"]), rect)
        return found


def window_pixels(window, region=None):
    """Read BGRA pixels from one window only, optionally cropped in desktop points."""
    import Quartz as q

    with objc.autorelease_pool():
        bounds = q.CGRectNull if region is None else q.CGRectMake(
            region["left"], region["top"], region["width"], region["height"]
        )
        image = q.CGWindowListCreateImage(
            bounds,
            q.kCGWindowListOptionIncludingWindow,
            window.number,
            q.kCGWindowImageBoundsIgnoreFraming | q.kCGWindowImageNominalResolution,
        )
        if not image or q.CGImageGetBitsPerPixel(image) != 32:
            return None
        width = q.CGImageGetWidth(image)
        height = q.CGImageGetHeight(image)
        data = q.CGDataProviderCopyData(q.CGImageGetDataProvider(image))
        rows = np.frombuffer(data, np.uint8).reshape(height, q.CGImageGetBytesPerRow(image))
        return rows[:, : width * 4].reshape(height, width, 4)


def game_window(pid, window=None):
    # Capture the emulator alone, never the desktop or an overlapping app.
    window = window or current_window(pid)
    if window is None:
        return None
    pixels = window_pixels(window)
    return None if pixels is None else pixels[:, :, :3].copy()
