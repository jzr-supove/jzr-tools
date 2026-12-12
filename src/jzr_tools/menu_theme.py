"""Colours, font and icon of the Explorer menu's progress window.

Kept apart from the window so it can be imported without tkinter. The
colours follow the jzr brand: a dark window, off-white text and one
green accent; markers are small squares.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

COLORS = {
    "bg": "#1c1c22",
    "bar": "#191A20",
    "panel": "#22222a",
    "text": "#F7F6F2",
    "muted": "#9a9aa3",
    "track": "#2a2a32",
    "border": "#3a3a43",
    "accent": "#00FF99",
    "on_accent": "#191A20",
    "failed": "#F09595",
    "skipped": "#EF9F27",
}

# Hover colours for the drawn buttons.
ACCENT_HOVER = "#33FFAD"
GHOST_HOVER = "#2a2a32"

FONT_FAMILY = "JetBrains Mono"
FALLBACK_FONTS = ("Cascadia Mono", "Consolas", "Courier New")

_DATA = Path(__file__).resolve().parent / "data" / "menu"
_MARKERS = {"made": "accent", "failed": "failed", "skipped": "skipped"}


def font_file() -> Path:
    return _DATA / "JetBrainsMono.ttf"


def icon_file() -> Path:
    return _DATA / "jzr.ico"


def licence_file() -> Path:
    return _DATA / "OFL.txt"


def load_font(add: Callable[[str], int]) -> str:
    """Make the shipped font available and return the family to use.

    ``add`` registers a font file for this process and returns how many
    faces it added; when it adds none or fails, the first fallback is used.
    """
    try:
        added = add(str(font_file()))
    except OSError:
        added = 0
    return FONT_FAMILY if added > 0 else FALLBACK_FONTS[0]


def marker(status: str) -> str:
    """The colour of the square in front of a result: made, failed or skipped."""
    return COLORS[_MARKERS[status]]
