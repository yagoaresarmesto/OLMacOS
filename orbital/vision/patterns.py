"""Load the two grayscale HUD crops once per process."""

from functools import cache
from typing import NamedTuple
from zipfile import BadZipFile

import numpy as np

from config import BAR_BOX, PATTERNS


class Patterns(NamedTuple):
    player: np.ndarray
    percent: np.ndarray


@cache
def load_patterns() -> Patterns:
    try:
        with np.load(PATTERNS, allow_pickle=False) as data:
            player, percent = data["player"], data["percent"]
    except (OSError, EOFError, BadZipFile, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Cannot read {PATTERNS.name}. Restore it next to config.py.") from exc

    left, top, right, bottom = BAR_BOX
    if player.shape != (bottom - top, right - left) or player.dtype != np.uint8:
        raise ValueError(f"Invalid empty HP bar in {PATTERNS.name}")
    if percent.shape != (10, 22) or percent.dtype != np.uint8:
        raise ValueError(f"Invalid percentage sign in {PATTERNS.name}")
    player.setflags(write=False)
    percent.setflags(write=False)
    return Patterns(player, percent)
