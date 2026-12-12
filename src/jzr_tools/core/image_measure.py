"""Measures of a photo's pixels: sharpness, exposure and capture time.

Every measure reads the same image: the first frame, upright, scaled down to
at most 1024 pixels on its longer side and made 8-bit grey. That size makes
photos of different resolutions comparable. Importing this module imports
Pillow, so commands import it only when they score files.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
import math
import os
from pathlib import Path
import re
import warnings

from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError

from jzr_tools.core import pillow_engine

MEASURE_SIDE = 1024
# A contact sheet's own name, so a folder scan does not score the sheet.
SHEET_STEM = re.compile(r"_sheet(-\d+)?$")

_HIGHLIGHT = 250
_SHADOW = 5
# The 4-neighbour Laplacian, halved and centred on 128 so that it fits in 8
# bits; the variance is multiplied back by 4.
_LAPLACIAN = ImageFilter.Kernel((3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), scale=2, offset=128)

_EXIF_IFD = 0x8769
_DATE_TIME = 0x0132
_DATE_TIME_ORIGINAL = 0x9003
_SUB_SEC_TIME_ORIGINAL = 0x9291
_OFFSET_TIME_ORIGINAL = 0x9011
_OFFSET = re.compile(r"([+-])(\d{2}):(\d{2})")
_ORIENTATION = 0x0112


@dataclass(frozen=True)
class Scores:
    """The measures of one image file."""

    path: Path
    sharpness: float | None
    brightness: float
    highlights: float
    shadows: float
    measured_size: tuple[int, int]
    taken: datetime | None
    # Filled only when asked for (``with_hash``): the perceptual hash of the
    # measured image and the capture time's UTC offset.
    hash: int | None = None
    offset: timedelta | None = None

    def as_dict(self) -> dict[str, object]:
        """The JSON object of these scores."""
        return {
            "path": str(self.path),
            "sharpness": None if self.sharpness is None else round(self.sharpness, 1),
            "brightness": self.brightness,
            "highlights": self.highlights,
            "shadows": self.shadows,
            "measured_size": list(self.measured_size),
            "taken": taken_text(self.taken),
        }


def grey_image(image: Image.Image) -> Image.Image:
    """The 8-bit grey image every measure reads, made from an open image.

    The current frame is turned upright by its EXIF orientation. Larger
    images are scaled down with Lanczos so that the longer side is
    ``MEASURE_SIDE``; smaller ones keep their size. Transparent pixels are
    put over white first, and 16-bit grey is scaled to 8 bits, not clipped.
    The result is a new image, independent of the file.
    """
    image.load()
    try:
        orientation = image.getexif().get(_ORIENTATION)
    except Exception:  # noqa: BLE001 - unreadable EXIF means upright
        orientation = None
    image = _upright(image, orientation)
    if image.mode.startswith("I;16") or image.mode == "I":
        image = image.convert("I").point(lambda value: value * (1 / 256)).convert("L")
    elif image.mode == "F":
        image = image.convert("L")
    elif image.has_transparency_data:
        layer = image.convert("RGBA")
        white = Image.new("RGBA", layer.size, (255, 255, 255, 255))
        image = Image.alpha_composite(white, layer).convert("RGB")
    elif image.mode in {"CMYK", "P", "1", "YCbCr", "LAB", "HSV"}:
        image = image.convert("L" if image.mode == "1" else "RGB")

    longer = max(image.size)
    if longer > MEASURE_SIDE:
        scale = MEASURE_SIDE / longer
        size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        image = image.resize(size, Image.Resampling.LANCZOS)
    return image.copy() if image.mode == "L" else image.convert("L")


def measure_grey(grey: Image.Image) -> tuple[float | None, float, float, float]:
    """Sharpness, brightness, highlights and shadows of an 8-bit grey image.

    Sharpness is the variance of the Laplacian with the 1-pixel border left
    out, or ``None`` when the image is too small to have an inside.
    Brightness is the mean level in percent; highlights and shadows are the
    percent of pixels at 250 or more and at 5 or less. All but sharpness
    are rounded to one decimal.
    """
    histogram = grey.histogram()
    count = grey.width * grey.height
    total = sum(level * number for level, number in enumerate(histogram))
    brightness = round(total * 100 / (255 * count), 1)
    highlights = round(sum(histogram[_HIGHLIGHT:]) * 100 / count, 1)
    shadows = round(sum(histogram[: _SHADOW + 1]) * 100 / count, 1)

    sharpness: float | None = None
    if grey.width >= 3 and grey.height >= 3:
        edges = grey.filter(_LAPLACIAN).crop((1, 1, grey.width - 1, grey.height - 1))
        sharpness = ImageStat.Stat(edges).var[0] * 4
    return sharpness, brightness, highlights, shadows


def _text(value: object) -> str | None:
    if isinstance(value, bytes):
        value = value.decode("ascii", "replace")
    if not isinstance(value, str):
        return None
    value = value.strip("\x00 ")
    return value or None


def _moment(text: str | None) -> datetime | None:
    if text is None:
        return None
    try:
        return datetime.strptime(text, "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def capture_time(exif: Image.Exif) -> datetime | None:
    """When the photo was taken, as a local clock time, or ``None``.

    Reads DateTimeOriginal, else DateTime, plus SubSecTimeOriginal. A missing
    or malformed value gives ``None``; the file's modified time is never used.
    """
    try:
        details = exif.get_ifd(_EXIF_IFD)
    except Exception:  # noqa: BLE001 - a broken EXIF block means no time
        details = {}
    original = _moment(_text(details.get(_DATE_TIME_ORIGINAL)))
    if original is None:
        return _moment(_text(exif.get(_DATE_TIME)))

    fraction = _text(details.get(_SUB_SEC_TIME_ORIGINAL))
    if fraction is not None and fraction.isdigit():
        microseconds = int(fraction[:6].ljust(6, "0"))
        original = original.replace(microsecond=microseconds)
    return original


def capture_offset(exif: Image.Exif) -> timedelta | None:
    """OffsetTimeOriginal (``+07:00``) as a ``timedelta``, or ``None``."""
    try:
        text = _text(exif.get_ifd(_EXIF_IFD).get(_OFFSET_TIME_ORIGINAL))
    except Exception:  # noqa: BLE001 - a broken EXIF block means no offset
        return None
    match = _OFFSET.fullmatch(text or "")
    if match is None:
        return None
    sign, hours, minutes = match.groups()
    offset = timedelta(hours=int(hours), minutes=int(minutes))
    return -offset if sign == "-" else offset


# Cosine tables of the 32-point DCT-II, for the 8 lowest frequencies.
_COSINES = [[math.cos(math.pi * (2 * x + 1) * u / 64) for x in range(32)] for u in range(8)]


def phash(image: Image.Image) -> int:
    """The 64-bit perceptual hash of ``image``, as an int.

    The picture is made grey and scaled to 32x32 with Lanczos. A cosine
    transform (type II, unscaled) runs along each row for the 8 lowest
    frequencies, then down those 8 columns. Of the 8x8 block, read row by
    row, each coefficient sets a bit when it is above the median of the 63
    after the first; the first coefficient is the most significant bit. Two
    copies of one picture, resized or re-saved, differ in a few bits.
    """
    small = image.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
    pixels = small.tobytes()
    across = [
        [sum(pixels[y * 32 + x] * table[x] for x in range(32)) for table in _COSINES]
        for y in range(32)
    ]
    block = [
        sum(across[y][u] * table[y] for y in range(32)) for table in _COSINES for u in range(8)
    ]
    median = sorted(block[1:])[31]
    value = 0
    for coefficient in block:
        value = (value << 1) | (1 if coefficient > median else 0)
    return value


def taken_text(moment: datetime | None) -> str | None:
    """``moment`` as ISO 8601, with milliseconds when it has a fraction."""
    if moment is None:
        return None
    if moment.microsecond:
        return moment.isoformat(timespec="milliseconds")
    return moment.isoformat(timespec="seconds")


def score_file(path: Path, *, with_hash: bool = False) -> Scores:
    """Measure one file; ``with_hash`` adds the hash and the capture offset.

    Raises ``pillow_engine.ConversionError`` when it is not a readable image,
    and ``OSError`` when it cannot be opened.
    """
    if path.suffix.lstrip(".").lower() in {"heic", "heif"}:
        pillow_engine._register_heif()
    with open(path, "rb") as stream:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                try:
                    image = Image.open(stream)
                except UnidentifiedImageError:
                    # Phones and chat apps hand out HEIC files named `.jpg`.
                    if not pillow_engine._register_heif():
                        raise
                    stream.seek(0)
                    image = Image.open(stream)
                with image:
                    grey = grey_image(image)
                    try:
                        exif = image.getexif()
                    except Exception:  # noqa: BLE001 - unreadable EXIF means none
                        exif = Image.Exif()
                    taken = capture_time(exif)
                    offset = capture_offset(exif) if with_hash else None
        except Exception as error:  # noqa: BLE001 - any reader failure is this file's
            raise pillow_engine.ConversionError("not a readable image") from error
    sharpness, brightness, highlights, shadows = measure_grey(grey)
    return Scores(
        path,
        sharpness,
        brightness,
        highlights,
        shadows,
        grey.size,
        taken,
        phash(grey) if with_hash else None,
        offset,
    )


_TRANSPOSITIONS = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


def _upright(image: Image.Image, orientation: object) -> Image.Image:
    method = _TRANSPOSITIONS.get(orientation)  # type: ignore[arg-type]
    return image if method is None else image.transpose(method)


def _worker_count() -> int:
    return max(1, min(8, os.cpu_count() or 1))


def score_files(
    paths: Sequence[Path],
    *,
    workers: int | None = None,
    progress: Callable[[int, int], None] | None = None,
    with_hash: bool = False,
) -> list[Scores | Exception]:
    """Measure every file, in source order; a failure takes its file's place.

    Files are read by ``workers`` threads (by default up to 8), since
    Pillow's decoders run outside the GIL. ``progress`` is called with the
    number done and the total after each file.
    """

    def one(path: Path) -> Scores | Exception:
        try:
            return score_file(path, with_hash=with_hash)
        except (pillow_engine.ConversionError, OSError) as error:
            return error

    total = len(paths)
    count = workers if workers is not None else _worker_count()
    results: list[Scores | Exception] = []
    if count <= 1 or total <= 1:
        for path in paths:
            results.append(one(path))
            if progress is not None:
                progress(len(results), total)
        return results

    with ThreadPoolExecutor(max_workers=count) as pool:
        for result in pool.map(one, paths):
            results.append(result)
            if progress is not None:
                progress(len(results), total)
    return results


def sort_scores(items: Sequence[Scores], key: str | None) -> list[Scores]:
    """``items`` in the order ``--sort`` asks for; ``None`` keeps source order.

    ``sharpness`` and ``brightness`` put the highest first, with ties in
    source order and a missing sharpness last. ``name`` sorts by file name,
    ignoring case, then by the whole path.
    """
    if key is None:
        return list(items)
    if key == "name":
        return sorted(items, key=lambda item: (item.path.name.casefold(), str(item.path)))
    if key == "sharpness":
        known = [item for item in items if item.sharpness is not None]
        unknown = [item for item in items if item.sharpness is None]
        return sorted(known, key=lambda item: -item.sharpness) + unknown  # type: ignore[operator]
    if key == "brightness":
        return sorted(items, key=lambda item: -item.brightness)
    raise ValueError(f"unknown sort key: {key}")
