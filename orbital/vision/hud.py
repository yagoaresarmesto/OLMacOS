"""Detect the combat HUD and capture enemy HP without running OCR."""

from typing import NamedTuple

import cv2
import numpy as np

from config import (
    BAR_BOX,
    BAR_SEARCH_MARGIN,
    CONF_HP,
    CONF_ZERO,
    ENEMY_PERCENT_BOX,
    ENEMY_PORTRAITS_BOX,
    ENEMY_PORTRAITS_SIZE,
    PAUSE_BUTTONS_BOX,
    REFERENCE_SIZE,
    ZERO_DIGIT_BOX,
)
from orbital.battle import Scene
from orbital.vision.capture import capture_position, check_monitor, grab_box
from orbital.vision.patterns import load_patterns


class BarMatch(NamedTuple):
    score: float
    offset: tuple[int, int]


class Observation(NamedTuple):
    scene: Scene
    match: BarMatch | None = None
    signature: bytes = b""
    enemy: np.ndarray | None = None
    enemy_bar: np.ndarray | None = None
    timer: np.ndarray | None = None


PLAYER_WIDTH = BAR_BOX[2] - BAR_BOX[0] + 2 * BAR_SEARCH_MARGIN
STRIP_WIDTH = REFERENCE_SIZE[0] - 2 * (BAR_BOX[0] - BAR_SEARCH_MARGIN)
TIMER_LEFT = STRIP_WIDTH // 2 - 50
TIMER_RIGHT = TIMER_LEFT + 100


def load_template():
    return load_patterns().player


def get_capture_region(sct, include_enemy=True, *, include_timer=False):
    check_monitor(sct)
    left, top, right, bottom = BAR_BOX
    margin = BAR_SEARCH_MARGIN
    if include_enemy:
        # Capture both bars in one MSS call.
        right = REFERENCE_SIZE[0] - left
    elif include_timer:
        right = REFERENCE_SIZE[0] // 2 + 50 - margin
    x, y = capture_position(sct, left - margin, top - margin)
    return {
        "left": x,
        "top": y,
        "width": right - left + 2 * margin,
        "height": bottom - top + 2 * margin,
    }


def capture_enemy_percentage(sct, offset=(0, 0)):
    return cv2.cvtColor(grab_box(sct, ENEMY_PERCENT_BOX, offset), cv2.COLOR_BGRA2BGR)


def capture_enemy_portraits(sct, offset):
    """Keep only the enemy lineup from the first observed defeat, before Pause."""
    pixels = grab_box(sct, ENEMY_PORTRAITS_BOX, offset)
    left, top, right, bottom = ENEMY_PORTRAITS_BOX
    if pixels.shape[:2] != (bottom - top, right - left):
        raise ValueError("Incomplete portrait strip")
    return cv2.cvtColor(pixels, cv2.COLOR_BGRA2BGR)


def encode_enemy_portraits(pixels):
    """Compress once when recording the result, outside the pause/retry path."""
    thumb = cv2.resize(pixels, ENEMY_PORTRAITS_SIZE, interpolation=cv2.INTER_AREA)
    if np.ptp(thumb[:, :, 1]) < 8:
        raise ValueError("Blank portrait strip")
    # Keep color detail in the thin HP bars.
    ok, jpeg = cv2.imencode(".jpg", thumb, [
        cv2.IMWRITE_JPEG_QUALITY, 86,
        cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444,
    ])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return jpeg.tobytes()


def capture_enemy_bar(sct, offset=(0, 0)):
    """Capture digits and red fill together, independently of debug logging."""
    left, top, right, bottom = BAR_BOX
    x = REFERENCE_SIZE[0] - right
    box = (x, top, REFERENCE_SIZE[0] - left, bottom)
    bar = cv2.cvtColor(grab_box(sct, box, offset), cv2.COLOR_BGRA2BGR)
    x1, y1, x2, y2 = ENEMY_PERCENT_BOX
    return bar[y1 - top:y2 - top, x1 - x:x2 - x], bar


def pause_menu_visible(sct, offset=(0, 0)):
    # Sample both ends of Cancel, Close Challenge and Retry, away from text.
    strip = grab_box(sct, PAUSE_BUTTONS_BOX, offset)
    colors = strip[:, [15, 178, 262, 448, 530, 700], :3].mean(axis=0)
    cancel, close, retry = colors.reshape(3, 2, 3)
    return bool(
        np.all(np.abs(cancel - (223, 210, 190)) < 40)
        and np.all(np.abs(close - (50, 210, 250)) < 60)
        and np.all(np.abs(retry - (80, 240, 150)) < 55)
    )


def _vertical_match(frame, template, response, x, y):
    """Refine the outline alignment between rows without moving the capture."""
    if not 0 < y < response.shape[0] - 1:
        return 0.0
    above, peak, below = map(float, response[y - 1 : y + 2, x])
    curvature = (peak - above) + (peak - below)
    if curvature <= 0:
        return 0.0
    # A parabola through the local maximum and its two neighbors gives
    # a vertical correction of at most half a reference pixel.
    dy = (below - above) / (2 * curvature)
    height, width = template.shape
    center = (x + (width - 1) / 2, y + (height - 1) / 2 + dy)
    aligned = cv2.getRectSubPix(frame, (width, height), center)
    return float(cv2.matchTemplate(aligned, template, cv2.TM_CCOEFF_NORMED)[0, 0])


def _match_empty(frame, template, threshold=CONF_HP, *, scaled=False):
    expected = tuple(size + 2 * BAR_SEARCH_MARGIN for size in template.shape)
    if frame.shape != expected:
        raise ValueError("The capture scale does not match the template.")

    result = cv2.matchTemplate(
        frame,
        template,
        cv2.TM_CCOEFF_NORMED,
    )

    _, score, _, (x, y) = cv2.minMaxLoc(result)
    if score < threshold and (not scaled or score < 0.86):
        return None

    # The long white border alone can give a near-empty bar a high score.
    left, top, right, bottom = ZERO_DIGIT_BOX
    digit = frame[y + top : y + bottom, x + left : x + right]
    zero = template[top:bottom, left:right]
    digit_score = cv2.matchTemplate(digit, zero, cv2.TM_CCOEFF_NORMED)
    if digit_score[0, 0] < CONF_ZERO:
        return None

    if scaled and frame[y + 1, 90:-90:12].mean() > 175:
        threshold = CONF_HP
    if score < threshold:
        # Resampling changes the thickness of the outline. Check low frequencies
        # only for a close match that already passed the unblurred zero test.
        bar = frame[y : y + template.shape[0], x : x + template.shape[1]]
        if np.any(bar[12:24, 84:-10] > 170):
            return None
        blurred = cv2.GaussianBlur(bar, (0, 0), 1.8, borderType=cv2.BORDER_REPLICATE)
        reference = cv2.GaussianBlur(template, (0, 0), 1.8, borderType=cv2.BORDER_REPLICATE)
        score = float(cv2.matchTemplate(blurred, reference, cv2.TM_CCOEFF_NORMED)[0, 0])
        if score < threshold and scaled:
            # At 2560 x 1440 an empty bar can fall between two reference
            # rows. The raw zero and the empty interior already passed.
            score = _vertical_match(frame, template, result, x, y)
        if score < threshold:
            return None

    return BarMatch(score, (x - BAR_SEARCH_MARGIN, y - BAR_SEARCH_MARGIN))


def find_empty_bar(sct, region, template) -> BarMatch | None:
    pixels = np.asarray(sct.grab(region))[:, :PLAYER_WIDTH]
    frame = cv2.cvtColor(pixels, cv2.COLOR_BGRA2GRAY)
    return _match_empty(frame, template, scaled=getattr(sct, "scaled", False))


def live_enemy(strip, scaled=False):
    """Keep only the percentage from a bright, aligned enemy bar, without OCR."""
    if strip.shape[1] < STRIP_WIDTH:
        return None
    margin = BAR_SEARCH_MARGIN
    height = BAR_BOX[3] - BAR_BOX[1]
    # The white border survives even at very low HP. Reject pauses and fades.
    lines = strip[:, -530:-110:16, 1].mean(axis=1)
    top = int(lines[: 2 * margin + 2].argmax())
    if lines[top] < 190 or lines[top + height - 4 : top + height].max() < (120 if scaled else 165):
        return None
    edge = strip.shape[1] - margin - 2
    columns = strip[top + 7 : top + 29, edge - margin : edge + margin + 1, 1].mean(axis=0)
    if columns.max() < 165:
        return None
    dx = int(columns.argmax()) - margin
    x, y, right, bottom = ENEMY_PERCENT_BOX
    left = x - BAR_BOX[0] + margin + dx
    first = top + y - BAR_BOX[1] - 1
    return strip[first : first + bottom - y, left : left + right - x, :3].copy()


def _playing(pixels, gray, scaled=False):
    # Require the bright edges of the HUD plus green HP. Loading screens,
    # menus and a single failed match must never rearm the macro.
    margin = BAR_SEARCH_MARGIN
    height = BAR_BOX[3] - BAR_BOX[1]
    lines = gray[:, 90:-90:12].mean(axis=1)
    top = int(lines[: 2 * margin + 2].argmax())
    if lines[top] < 190 or lines[top + height - 4 : top + height].max() < (120 if scaled else 165):
        return False
    b, g, r = pixels[top + height // 2, 80 : -(margin + 8) : 3, :3].T.astype(np.int16)
    return np.count_nonzero((g > 150) & (g > r + 20) & (g > b + 65)) >= 8


def observe(sct, region, template, after_defeat=False, *, debug_hp=False) -> Observation:
    strip = np.asarray(sct.grab(region))
    pixels = strip[:, :PLAYER_WIDTH]
    gray = cv2.cvtColor(pixels, cv2.COLOR_BGRA2GRAY)
    # A dimmed, resampled HUD can lose contrast. Only allow the wider
    # tolerance after a confirmed defeat, with a zero AND all three buttons.
    signature = gray[::7, ::24].tobytes()
    timer = strip[:, TIMER_LEFT:TIMER_RIGHT, :3] if strip.shape[1] >= TIMER_RIGHT else None
    scaled = getattr(sct, "scaled", False)
    threshold = min(0.92, CONF_HP) if after_defeat else CONF_HP
    match = _match_empty(gray, template, threshold, scaled=scaled)
    if match is None:
        scene = Scene.BATTLE if _playing(pixels, gray, scaled) else Scene.UNKNOWN
        enemy = live_enemy(strip, scaled)
        # Timeouts use the same frame for digits and fill. With debug off,
        # retain just five scanlines and defer all color checks until a loss.
        bar = None
        if enemy is not None:
            if debug_hp:
                bar = cv2.cvtColor(strip[:, -PLAYER_WIDTH:], cv2.COLOR_BGRA2BGR)
            else:
                middle = strip.shape[0] // 2
                bar = strip[middle - 2:middle + 3, -PLAYER_WIDTH:, :3].copy()
        return Observation(scene, signature=signature, enemy=enemy, enemy_bar=bar, timer=timer)

    y = BAR_SEARCH_MARGIN + match.offset[1]
    if gray[y + 1, 90:-90:12].mean() > 175:
        if match.score >= CONF_HP:
            return Observation(Scene.EMPTY, match, signature, timer=timer)
        return Observation(Scene.UNKNOWN, signature=signature)
    if pause_menu_visible(sct, match.offset):
        return Observation(Scene.PAUSED_EMPTY, match, signature, timer=timer)
    return Observation(Scene.UNKNOWN, signature=signature)
