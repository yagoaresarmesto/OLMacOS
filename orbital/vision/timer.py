"""Read the yellow seconds counter from the combat strip, once per loss."""

import cv2
import numpy as np

# The HP strip clips the very top of the timer. These are the lower 36
# pixels of each glyph at 8 x 10 resolution, ordered from 0 to 9.
_ROWS = """
###..### ..###... .....### .....### ##...### .##..... ###..... ....#### ###..### ###..###
###.#### ..###... .....### .....### ##...### .##..... ###..... ....#### ###..### ###..###
###.#### ..###... .....### ...####. ##...### .#####.. ######.. ...####. .######. ########
####.### ..###... ....###. ...##### ###..### ######## ######## ...####. ######## .#######
###..### ..####.. ...###.. .....### ###..### .....### ###..### ..#####. ###..### .....###
###..### ..####.. ..###... .....### ######## .....### ###..### ..####.. ###..### .....###
###..### ..####.. .###.... .....### ######## .....### ###..### .#####.. ###..### .....###
###..### ..####.. .###.... ###..### .....### .....### ###..### .####... ###..### ###..###
######## ######## ######## ######## .....### ######## ######## #####... ######## ########
.######. ######## ######## .######. .....### #######. .######. ####.... .######. .######.
"""
_DIGITS = np.array([list(row) for row in _ROWS.split()]).reshape(10, 10, 8)
_DIGITS = (_DIGITS.transpose(1, 0, 2) == "#").astype(np.float32)


def _digit(field):
    columns = np.flatnonzero(field.sum(axis=0) >= 3)
    if len(columns) < 11 or not 13 <= columns[-1] - columns[0] + 1 <= 38:
        return None
    glyph = field[:, columns[0]:columns[-1] + 1].astype(np.float32)
    shape = cv2.resize(glyph, (8, 10), interpolation=cv2.INTER_AREA)
    error = np.mean((_DIGITS - shape) ** 2, axis=(1, 2))
    if np.argmin(error) in (0, 8):
        # A zero has a slash across the two openings of an eight.
        slash = shape[1, 4] + shape[4, 3]
        if 0.35 < slash < 0.60:
            return None
        error[8 if slash >= 0.60 else 0] = 1
    best, second = np.argsort(error)[:2]
    if error[best] > 0.09 or error[second] - error[best] < 0.015:
        return None
    return int(best)


def read_seconds(image):
    """Return the displayed integer or None for clipped, faint or ambiguous text."""
    if image is None or image.shape[:2] != (54, 100):
        return None
    b, g, r = cv2.split(image[:, :, :3])
    # Keep the gold face, excluding its dark red shadow. Adapt to pause dimming.
    gold = (r >= 70) & (g > r * .38) & (b < r * .8) & (r > g * .95)
    if np.count_nonzero(gold) < 120:
        return None
    level = np.percentile(r[gold], 85)
    mask = (gold & (r > level * .77)).astype(np.uint8)
    rows = np.flatnonzero(mask.sum(axis=1) >= 5)
    if len(rows) < 34 or not 36 <= rows[-1] <= 51:
        return None
    glyphs = mask[rows[-1] - 35:rows[-1] + 1]
    columns = np.flatnonzero(glyphs.sum(axis=0) >= 3)
    if not len(columns):
        return None
    center = round((columns[0] + columns[-1] + 1) / 2)
    if abs(center - 50) > 10:
        return None
    if columns[-1] - columns[0] < 42:
        return _digit(glyphs)
    # Split at the darkest column near the middle even if one digit is narrow.
    center += int(np.argmin(glyphs[:, center - 4:center + 5].sum(axis=0))) - 4
    tens, units = _digit(glyphs[:, :center]), _digit(glyphs[:, center:])
    if not tens or units is None:
        return None
    return 10 * tens + units
