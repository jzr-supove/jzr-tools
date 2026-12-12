"""Builders for images that carry a Display P3 colour profile.

The profile is a small ICC v2 matrix profile assembled from bytes (about 490
bytes), so no profile file has to ship with the tests. LittleCMS reads it, and
its description is the name it is built with.
"""

from __future__ import annotations

import io
import struct

from PIL import Image, ImageCms

# Mid-saturated colours change when read as Display P3 and shown as sRGB.
# Fully saturated primaries do not: P3 red clips to sRGB red.
P3_ORANGE = (200, 80, 60)
P3_GREEN = (60, 160, 90)


def _s15(value: float) -> bytes:
    return struct.pack(">i", round(value * 65536))


def _xyz(x: float, y: float, z: float) -> bytes:
    return b"XYZ " + b"\0" * 4 + _s15(x) + _s15(y) + _s15(z)


def _text_description(text: str) -> bytes:
    ascii_text = text.encode() + b"\0"
    body = b"desc" + b"\0" * 4 + struct.pack(">I", len(ascii_text)) + ascii_text
    return body + b"\0" * 8 + b"\0" * 3 + b"\0" * 67


def _gamma_curve(gamma: float) -> bytes:
    return b"curv" + b"\0" * 4 + struct.pack(">I", 1) + struct.pack(">H", round(gamma * 256))


def display_p3_profile(name: str = "Display P3") -> bytes:
    """A Display P3 matrix profile (primaries adapted to D50, gamma 2.2)."""
    tags = [
        (b"desc", _text_description(name)),
        (b"wtpt", _xyz(0.96420, 1.0, 0.82491)),
        (b"rXYZ", _xyz(0.51512, 0.24120, -0.00105)),
        (b"gXYZ", _xyz(0.29198, 0.69225, 0.04189)),
        (b"bXYZ", _xyz(0.15710, 0.06657, 0.78407)),
        (b"rTRC", _gamma_curve(2.2)),
        (b"gTRC", _gamma_curve(2.2)),
        (b"bTRC", _gamma_curve(2.2)),
        (b"cprt", b"text" + b"\0" * 4 + b"none\0"),
    ]
    offset = 128 + 4 + 12 * len(tags)
    table, data = b"", b""
    for signature, body in tags:
        while len(body) % 4:
            body += b"\0"
        table += signature + struct.pack(">II", offset + len(data), len(body))
        data += body
    size = offset + len(data)
    header = (
        struct.pack(">I", size) + b"lcms" + bytes([2, 0x10, 0, 0]) + b"mntr" + b"RGB " + b"XYZ "
    )
    header += b"\0" * 12 + b"acsp" + b"MSFT" + b"\0" * 12 + b"\0" * 8
    header += struct.pack(">I", 0) + _s15(0.9642) + _s15(1.0) + _s15(0.82491) + b"\0" * 4
    header += b"\0" * (128 - len(header))
    return header + struct.pack(">I", len(tags)) + table + data


_SRGB: list[bytes] = []


def srgb_profile() -> bytes:
    """Pillow's built-in sRGB profile, made once (each one carries its creation time)."""
    if not _SRGB:
        _SRGB.append(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    return _SRGB[0]


def description(profile: bytes) -> str:
    """The description text of an ICC profile."""
    return ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(profile))).strip()


def profile_of(path: object) -> bytes | None:
    """The ICC profile stored in an image file, or None."""
    with Image.open(path) as image:  # type: ignore[arg-type]
        return image.info.get("icc_profile")


def picture(mode: str = "RGB", size: tuple[int, int] = (64, 48)) -> Image.Image:
    """Two flat halves in mid-saturated colours (left orange, right green)."""
    width, height = size
    colours = {
        "RGB": (P3_ORANGE, P3_GREEN),
        "RGBA": (P3_ORANGE + (255,), P3_GREEN + (255,)),
        "L": (110, 150),
    }
    left, right = colours[mode]
    image = Image.new(mode, size, left)
    image.paste(right, (width // 2, 0, width, height))
    return image


def save_with_profile(
    path: object, image: Image.Image, profile: bytes | None, **options: object
) -> object:
    """Save ``image`` to ``path`` (the format follows the extension), tagged with ``profile``."""
    if profile is not None:
        options["icc_profile"] = profile
    image.save(path, **options)  # type: ignore[arg-type]
    return path
