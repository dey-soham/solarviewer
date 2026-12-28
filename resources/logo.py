"""The logo as the program's icon: with a clear ground, at every size a title
bar, a task bar or a menu of programs asks for.

    python resources/logo.py

``assets/icon.png`` is the logo as it was drawn: 1024 pixels square, in one gold
on white, saved as a JPEG. White lies between the lines and round them, so that
how much gold a pixel holds is how much the drawing covers of it, and the rest is
clear. Nothing of the drawing is changed; the margin round it is smaller. (At 16
to 24 pixels its lines are less than half a pixel wide: they are drawn a little
stronger, and more than that needs a simpler drawing for the small sizes.)
"""

from pathlib import Path

import numpy as np
from PIL import Image

ASSETS = Path(__file__).resolve().parents[1] / "solar_radio_image_viewer/assets"
SIZES = (16, 22, 24, 32, 48, 64, 128, 256, 512, 1024)
MARGIN = 0.03  # of the size, at each side

picture = np.asarray(Image.open(ASSETS / "icon.png").convert("RGB"), float)
gold = np.median(picture[picture[..., 2] < 80], axis=0)
# How far each pixel is on the way from white to the gold, without the grain that
# JPEG leaves in both
from_white = 255 - gold
covered = (255 - picture) @ from_white / (from_white @ from_white)
covered = np.clip((covered - 0.08) / 0.84, 0, 1)
rows, columns = np.nonzero(covered.max(axis=1) > 0.5)[0], np.nonzero(covered.max(axis=0) > 0.5)[0]
drawing = covered[rows[0]:rows[-1] + 1, columns[0]:columns[-1] + 1]

side = round(max(drawing.shape) / (1 - 2 * MARGIN))
square = np.zeros((side, side), np.float32)
top, left = ((side - length) // 2 for length in drawing.shape)
square[top:top + drawing.shape[0], left:left + drawing.shape[1]] = drawing

(ASSETS / "logo").mkdir(exist_ok=True)
for size in SIZES:
    small = Image.fromarray(square).resize((size, size), Image.BOX if size < side / 2 else Image.LANCZOS)
    ink = np.clip(np.asarray(small), 0, 1) ** (0.7 if size < 48 else 1.0)
    icon = np.empty((size, size, 4), np.uint8)
    icon[..., :3], icon[..., 3] = np.round(gold), np.round(255 * ink)
    Image.fromarray(icon).save(ASSETS / "logo" / f"{size}.png", optimize=True)
