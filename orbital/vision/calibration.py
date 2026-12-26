"""Locate the game from the paired HP bars, independently of window decorations."""

from dataclasses import dataclass

import cv2
import numpy as np

from config import GAME_BOX

LEFT, TOP, RIGHT, BOTTOM = GAME_BOX
WIDTH, HEIGHT = RIGHT - LEFT, BOTTOM - TOP
MIN_WIDTH = 800


class CalibrationPending(Exception):
    """No trustworthy viewport is available yet. Wait without sending input."""


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    width: int
    height: int

    def intersects(self, other):
        return (
            self.left < other.left + other.width and other.left < self.left + self.width
            and self.top < other.top + other.height and other.top < self.top + self.height
        )

    def contains(self, other):
        return (
            self.left <= other.left and self.top <= other.top
            and self.left + self.width >= other.left + other.width
            and self.top + self.height >= other.top + other.height
        )

    def position(self, x, y):
        """Map a reference point to the macOS desktop, in logical points."""
        return (
            self.left + round((x - LEFT) * self.width / WIDTH),
            self.top + round((y - TOP) * self.height / HEIGHT),
        )


def _bar_edges(gray):
    """Find pairs of long, flat, equally bright lines including dimmed pause bars."""
    width = gray.shape[1]
    # The bars span roughly 2–43% and 57–98% of the game width.
    # Sparse samples discard almost all rows before checking exact endpoints.
    samples = gray[:, (np.array([.22, .26, .30, .34, .66, .70, .74, .78]) * width).astype(int)]
    levels = samples.mean(axis=1)
    candidates = np.flatnonzero((levels >= 60) & (np.ptp(samples, axis=1) <= 16))
    for y in candidates:
        row = gray[y]
        bright = cv2.inRange(row, int(levels[y]) - 15, int(levels[y]) + 15).ravel()
        edges = np.flatnonzero(np.diff(np.r_[0, bright, 0])).reshape(-1, 2)
        bars = edges[edges[:, 1] - edges[:, 0] > width * 0.22]
        if len(bars) != 2:
            continue
        (a, b), (c, d) = bars
        # MuMu's fixed-size FPS overlay can hide the upper right corner.
        # Check that the lower border reaches the expected end of the bar.
        missing = (b - a) - (d - c)
        if 3 <= missing <= 24 and width - d <= 40:
            bottom = y + round(35 * (c - a) / 824.5)
            d += missing
            if bottom + 2 >= len(gray) or d > width:
                continue
            band = gray[bottom - 2 : bottom + 3]
            row = band[:, c + 20 : c + 60].mean(axis=1).argmax()
            level = band[row, c + 20 : c + 60].mean()
            if level < 45 or abs(band[row, d - 9 : d - 4].mean() - level) > 40:
                continue
        # Centers are 824.5 pixels apart at the reference scale.
        scale = (c + d - a - b) / (2 * 824.5)
        if max(abs((b - a) / scale - 625), abs((d - c) / scale - 625)) > 8:
            continue
        # Combine the center spacing with the outside span to reduce rounding
        # errors when the game is narrower than its window.
        span_scale = (d - a) / 1449
        yield int(y), levels[y], (scale + span_scale) / 2, (a + b + c + d) / 4


def _lower_border(gray, y, level, scale, center):
    # At small sizes the bottom outline mixes with the moving background.
    # Require it at the same height on both sides, with dark insets on each bar.
    bottom = y + round(35 * scale)
    radius = max(2, round(1.7 * scale))
    inset = max(3, round(7 * scale))
    xs = np.round(center + np.array([-600, -460, -310, 310, 460, 600]) * scale).astype(int)
    if xs[0] < 0 or xs[-1] >= gray.shape[1] or bottom + radius >= len(gray):
        return 0
    region = gray[y : bottom + radius + 1, xs]
    if region[:inset].min(axis=0).max() > level * .45:
        return 0
    if region[-inset-radius : -radius].min(axis=0).max() > level * .45:
        return 0
    bands = region[-(radius * 2 + 1):]
    line = bands[bands.mean(axis=1).argmax()]
    if np.ptp(line) > 48 or line.min() < max(45, level * .38):
        return 0
    return float(line.mean())


def locate(frame, window):
    """Infer a 16:9 viewport from both upper and lower borders. Reject ambiguity."""
    if frame.shape[:2] != (window.height, window.width):
        return None
    gray = cv2.cvtColor(frame[: window.height // 2], cv2.COLOR_BGR2GRAY)
    found = []
    for y, level, scale, center in _bar_edges(gray):
        lower = _lower_border(gray, y, level, scale, center)
        if not lower:
            continue
        w = round(WIDTH * scale)
        if abs(w - window.width) <= 4:
            w = window.width
        elif abs(center - window.width / 2) <= 1:
            # Centered pillarboxing leaves equal integral margins on either side.
            w = window.width - 2 * round((window.width - WIDTH * scale) / 2)
        h = round(w * 9 / 16)
        if w < MIN_WIDTH or w > window.width or h > window.height + 2:
            continue
        h = min(h, window.height)
        x = round(center - w / 2)
        if abs(center - window.width / 2) <= 1:
            x = round((window.width - w) / 2)
        top = round(y + 0.5 - 30.5 * w / WIDTH)
        if x < -3 or x + w > window.width + 3 or top < -3 or top + h > window.height + 3:
            continue
        x = max(0, min(x, window.width - w))
        top = max(0, min(top, window.height - h))
        found.append((level + lower, Rect(window.left + x, window.top + top, w, h)))
    if not found:
        return None
    best = max(found, key=lambda match: match[0])[1]
    if any(abs(box.top - best.top) > 5 or abs(box.left - best.left) > 5 for _, box in found):
        return None
    return best
