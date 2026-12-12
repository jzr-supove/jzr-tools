"""Builders for the images that the scoring tests measure.

Every image is made from numbers chosen here, so the expected scores can be
worked out in plain Python and do not depend on the code under test. The
patterns are gentle: pixel values differ by at most 40 levels, so the 3x3
Laplacian filter never clips at 8 bits.
"""

from __future__ import annotations

import random
import statistics

from PIL import Image

EXIF_ORIENTATION = 0x0112
EXIF_DATETIME = 0x0132
EXIF_IFD = 0x8769
EXIF_DATETIME_ORIGINAL = 0x9003
EXIF_SUBSEC_ORIGINAL = 0x9291


def laplacian_variance(image: Image.Image) -> float:
    """Population variance of the 4-neighbour Laplacian over the inner pixels."""
    width, height = image.size
    pixels = image.convert("L").load()
    values = [
        pixels[x - 1, y] + pixels[x + 1, y] + pixels[x, y - 1] + pixels[x, y + 1] - 4 * pixels[x, y]
        for y in range(1, height - 1)
        for x in range(1, width - 1)
    ]
    return statistics.pvariance(values)


def flat(level: int, size: tuple[int, int] = (40, 30)) -> Image.Image:
    return Image.new("L", size, level)


def even_noise(size: tuple[int, int] = (40, 30), seed: int = 7) -> Image.Image:
    """Random even levels from 100 to 140, so the Laplacian is always even.

    With an even Laplacian the filter result is an exact integer, and the
    variance can be compared with a tolerance far below one level.
    """
    rng = random.Random(seed)
    image = Image.new("L", size)
    image.putdata([2 * rng.randint(50, 70) for _ in range(size[0] * size[1])])
    return image


def stripes(low: int, high: int, size: tuple[int, int] = (42, 30)) -> Image.Image:
    """One pixel wide vertical stripes, ``low`` first.

    On an even width every inner row holds the same number of stripes of each
    kind, so the Laplacian takes two opposite values and its mean is zero.
    """
    image = Image.new("L", size, low)
    for x in range(1, size[0], 2):
        image.paste(high, (x, 0, x + 1, size[1]))
    return image


def checkerboard(size: tuple[int, int] = (64, 64), square: int = 4) -> Image.Image:
    image = Image.new("L", size, 0)
    for y in range(0, size[1], square):
        for x in range(0, size[0], square):
            if (x // square + y // square) % 2:
                image.paste(255, (x, y, x + square, y + square))
    return image


def exif_with(
    *,
    taken: str | None = None,
    subsec: str | None = None,
    modified: str | None = None,
    orientation: int | None = None,
) -> Image.Exif:
    """EXIF with a DateTimeOriginal (and fraction), a DateTime, an orientation."""
    exif = Image.Exif()
    if orientation is not None:
        exif[EXIF_ORIENTATION] = orientation
    if modified is not None:
        exif[EXIF_DATETIME] = modified
    if taken is not None:
        exif.get_ifd(EXIF_IFD)[EXIF_DATETIME_ORIGINAL] = taken
    if subsec is not None:
        exif.get_ifd(EXIF_IFD)[EXIF_SUBSEC_ORIGINAL] = subsec
    return exif
