"""Builders for the images that the scoring tests measure.

Every image is made from numbers chosen here, so the expected scores can be
worked out in plain Python and do not depend on the code under test. The
patterns are gentle: pixel values differ by at most 40 levels, so the 3x3
Laplacian filter never clips at 8 bits.
"""

from __future__ import annotations

import math
import random
import statistics

from PIL import Image

EXIF_ORIENTATION = 0x0112
EXIF_DATETIME = 0x0132
EXIF_IFD = 0x8769
EXIF_DATETIME_ORIGINAL = 0x9003
EXIF_SUBSEC_ORIGINAL = 0x9291
EXIF_OFFSET_ORIGINAL = 0x9011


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


def blobs(seed: int, size: tuple[int, int] = (256, 192), fine: bool = False) -> Image.Image:
    """A smooth picture made of random 8x6 patches, enlarged to ``size``.

    Different seeds give clearly different low-frequency pictures. With
    ``fine`` a one-pixel checker of plus and minus 40 levels is laid over it:
    that changes the sharpness a great deal and the look of the picture
    hardly at all.
    """
    rng = random.Random(seed)
    patches = Image.new("L", (8, 6))
    patches.putdata([rng.randint(40, 215) for _ in range(48)])
    image = patches.resize(size, Image.Resampling.BICUBIC)
    if not fine:
        return image
    width = size[0]
    raw = image.tobytes()
    out = bytearray(len(raw))
    for index, value in enumerate(raw):
        x, y = index % width, index // width
        out[index] = max(0, min(255, value + (40 if (x + y) % 2 else -40)))
    return Image.frombytes("L", size, bytes(out))


def formula_image(size: tuple[int, int] = (64, 48)) -> Image.Image:
    """A fixed picture made from a formula, with no random numbers."""
    width, height = size
    image = Image.new("L", size)
    image.putdata(
        [(x * 5 + y * 3 + ((x * y) % 17) * 7) % 256 for y in range(height) for x in range(width)]
    )
    return image


def reference_phash(grey: Image.Image) -> int:
    """The 64-bit perceptual hash of an 8-bit grey image, in plain Python.

    The picture is scaled to 32x32 with Lanczos. A cosine transform (type II,
    no scaling) runs over each row, keeping 8 frequencies, and then over each
    of those 8 columns. The 8x8 block is read in row-major order. The median
    of the 63 values after the first is ``sorted(rest)[31]``; coefficient i
    sets a bit when it is greater than that median, and the first coefficient
    is the most significant bit.
    """
    small = grey.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
    pixels = list(small.tobytes())
    rows = [pixels[y * 32 : (y + 1) * 32] for y in range(32)]
    across = [
        [
            sum(rows[y][x] * math.cos(math.pi * (2 * x + 1) * u / 64) for x in range(32))
            for u in range(8)
        ]
        for y in range(32)
    ]
    block = [
        sum(across[y][u] * math.cos(math.pi * (2 * y + 1) * v / 64) for y in range(32))
        for v in range(8)
        for u in range(8)
    ]
    median = sorted(block[1:])[31]
    value = 0
    for coefficient in block:
        value = (value << 1) | (1 if coefficient > median else 0)
    return value


def hamming(first: int, second: int) -> int:
    """The number of bits in which two hashes differ."""
    return bin(first ^ second).count("1")


def with_offset(exif: Image.Exif, offset: str) -> Image.Exif:
    """``exif`` with an OffsetTimeOriginal such as ``+07:00``."""
    exif.get_ifd(EXIF_IFD)[EXIF_OFFSET_ORIGINAL] = offset
    return exif
