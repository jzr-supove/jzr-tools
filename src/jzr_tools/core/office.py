"""Tell whether a file is a Word, PowerPoint or OpenDocument file, by content.

LibreOffice opens almost anything: a picture named ``.docx`` becomes a
one-page PDF, a workbook named ``.docx`` a PDF of its sheets, and a
password-protected file fails with a message that says nothing. ``check``
looks at the file first, so each of those gets a line of its own and
LibreOffice is never started for it.

Nothing here starts a program or changes a file.
"""

from __future__ import annotations

from collections.abc import Callable
import os
from pathlib import Path
import re
import struct
import zipfile
import zlib

__all__ = [
    "ACCEPTED",
    "FORMATS",
    "NOT_DOCUMENT",
    "NOT_OFFICE_FILE",
    "PASSWORD",
    "SHEETS",
    "SHEETS_REFUSED",
    "SLIDES",
    "TARGETS",
    "WORD",
    "OfficeError",
    "cannot_save",
    "check",
    "family_of",
    "scan_extensions",
]

WORD = frozenset({"docx", "doc", "odt", "rtf"})
SLIDES = frozenset({"pptx", "ppt", "odp", "ppsx", "pps"})
# Recognised only to be refused with their own message.
SHEETS = frozenset({"xlsx", "xls", "ods", "csv"})
# What a folder scan picks.
ACCEPTED = WORD | SLIDES

# What `jzr doc convert --to` takes, in the order its help lists them.
FORMATS = ("pdf", "docx", "doc", "odt", "rtf", "pptx", "ppt", "odp")
# What each family can be written as. LibreOffice fails, or crashes, when
# asked to save a presentation as a text document or the other way round.
TARGETS = {
    "word": ("pdf", "docx", "doc", "odt", "rtf"),
    "slides": ("pdf", "pptx", "ppt", "odp"),
}
_FAMILY_NAMES = {"word": "a text document", "slides": "a presentation"}

NOT_OFFICE_FILE = "not a Word, PowerPoint or OpenDocument file"
SHEETS_REFUSED = "spreadsheets are not supported yet"
NOT_DOCUMENT = "not an Office document, or damaged"
PASSWORD = "password-protected; remove the password and try again"

_ZIP = b"PK\x03\x04"
_OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_RTF = b"{\\rtf"

# The most that is read of a part that is only searched for a few words.
_PART_LIMIT = 4 * 1024 * 1024
_CONTENT_TYPE = re.compile(rb"""ContentType\s*=\s*["']([^"']+)["']""")
_ODF = "application/vnd.oasis.opendocument."

_ENCRYPTED_STREAMS = frozenset({"EncryptedPackage", "EncryptionInfo"})
_WORKBOOK_STREAMS = frozenset({"Workbook", "Book"})
# No compound file needs more sectors than this for its directory or its FAT
# lists; a file that says otherwise is damaged or hostile.
_SECTOR_LIMIT = 65536


class OfficeError(Exception):
    """The file is not one this tool converts; the message is for the user."""


def family_of(path: str | os.PathLike[str]) -> str | None:
    """``"word"``, ``"slides"`` or ``"sheet"`` from the extension; the file is not opened."""
    extension = Path(path).suffix.lower().lstrip(".")
    if extension in WORD:
        return "word"
    if extension in SLIDES:
        return "slides"
    if extension in SHEETS:
        return "sheet"
    return None


def scan_extensions(to: str) -> frozenset[str]:
    """The extensions a folder scan picks for the target format ``to``.

    Those that can become it and are not it already.
    """
    if to == "pdf":
        return ACCEPTED
    if to in TARGETS["word"]:
        return WORD - {to}
    if to in TARGETS["slides"]:
        return SLIDES - {to}
    raise ValueError(f"{to} is not a format documents are written as")


def cannot_save(family: str, to: str) -> str | None:
    """Why a file of ``family`` cannot be written as ``to``; ``None`` when it can."""
    if to in TARGETS[family]:
        return None
    return f"{_FAMILY_NAMES[family]} cannot be saved as {to}"


def check(path: str | os.PathLike[str]) -> str:
    """Return which PDF export fits the file, ``"word"`` or ``"slides"``.

    The extension has to be one jzr accepts; after that the content decides,
    so an RTF saved as ``.doc`` or a presentation named ``.docx`` is still
    converted, as what it is. Where the content cannot tell (a ZIP that does
    not open, an old-format file without the usual streams) the extension's
    family is returned and LibreOffice has the last word. Raises
    ``OfficeError`` for a file that is refused and ``OSError`` for one that
    cannot be read.
    """
    by_name = family_of(path)
    if by_name == "sheet":
        raise OfficeError(SHEETS_REFUSED)
    if by_name is None:
        raise OfficeError(NOT_OFFICE_FILE)

    with open(path, "rb") as handle:
        start = handle.read(8)
        if start.startswith(_ZIP):
            return _zip_family(handle) or by_name
        if start == _OLE2:
            return _ole2_family(handle) or by_name
    if start.startswith(_RTF):
        return "word"
    raise OfficeError(NOT_DOCUMENT)


# --- ZIP: Office Open XML and OpenDocument -----------------------------------


def _part(archive: zipfile.ZipFile, name: str) -> bytes | None:
    """The start of one part, or ``None`` when the archive has no such part."""
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    with archive.open(info) as part:
        return part.read(_PART_LIMIT)


def _zip_family(handle: object) -> str | None:
    """The family of a ZIP container; ``None`` when it does not open as one."""
    try:
        with zipfile.ZipFile(handle) as archive:  # type: ignore[arg-type]
            if any(info.flag_bits & 0x1 for info in archive.infolist()):
                raise OfficeError(PASSWORD)
            manifest = _part(archive, "META-INF/manifest.xml")
            if manifest is not None and b"encryption-data" in manifest:
                raise OfficeError(PASSWORD)
            content_types = _part(archive, "[Content_Types].xml")
            mimetype = _part(archive, "mimetype")
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError):
        # Damaged: LibreOffice repairs some of these, and says so for the rest.
        return None

    if content_types is not None:
        # Only the main part says what the file is: a document with a chart
        # also lists the type of the workbook embedded for it.
        for value in _CONTENT_TYPE.findall(content_types):
            kind = value.decode("ascii", errors="replace").lower()
            if not kind.endswith("main+xml"):
                continue
            if "wordprocessingml" in kind or "ms-word" in kind:
                return "word"
            if "presentationml" in kind or "ms-powerpoint" in kind:
                return "slides"
            if "spreadsheetml" in kind or "ms-excel" in kind:
                raise OfficeError(SHEETS_REFUSED)
    if mimetype is not None:
        kind = mimetype.decode("ascii", errors="replace").strip()
        if kind.startswith(_ODF + "text"):
            return "word"
        if kind.startswith(_ODF + "presentation"):
            return "slides"
        if kind.startswith(_ODF + "spreadsheet"):
            raise OfficeError(SHEETS_REFUSED)
    raise OfficeError(NOT_DOCUMENT)


# --- OLE2: .doc, .ppt, and password-protected Office Open XML ----------------


def _ole2_family(handle: object) -> str | None:
    """The family of a compound file, from the names in its root folder.

    ``None`` when they do not tell, or when the directory cannot be read.
    """
    try:
        names = _ole2_root_names(handle)
    except (OSError, struct.error, ValueError):
        return None
    if names & _ENCRYPTED_STREAMS:
        raise OfficeError(PASSWORD)
    if "WordDocument" in names:
        return "word"
    if "PowerPoint Document" in names:
        return "slides"
    if names & _WORKBOOK_STREAMS:
        raise OfficeError(SHEETS_REFUSED)
    return None


def _ole2_root_names(handle: object) -> set[str]:
    """Names of the streams and folders directly in a compound file's root.

    Only the root counts: a Word document with a spreadsheet embedded in it
    has a ``Workbook`` stream further down, and is still a Word document.
    Every chain is followed with bounds and loop guards, so a malformed file
    gives fewer names rather than a long wait.
    """
    seek: Callable[..., int] = handle.seek  # type: ignore[attr-defined]
    read: Callable[[int], bytes] = handle.read  # type: ignore[attr-defined]

    def at(offset: int, size: int) -> bytes:
        seek(offset)
        return read(size)

    header = at(0, 512)
    if len(header) < 512:
        return set()
    sector_size = 4096 if struct.unpack_from("<H", header, 30)[0] == 12 else 512
    sector_count = seek(0, os.SEEK_END) // sector_size
    per_sector = sector_size // 4

    def sector(index: int) -> bytes:
        return at((index + 1) * sector_size, sector_size)

    # Where the FAT is: 109 sector numbers in the header, more in DIFAT sectors.
    fat_sectors = [number for number in struct.unpack_from("<109I", header, 76)]
    difat = struct.unpack_from("<I", header, 68)[0]
    visited: set[int] = set()
    while difat < sector_count and difat not in visited and len(visited) < _SECTOR_LIMIT:
        visited.add(difat)
        block = sector(difat)
        if len(block) < sector_size:
            break
        numbers = struct.unpack_from(f"<{per_sector}I", block)
        fat_sectors.extend(numbers[:-1])
        difat = numbers[-1]

    def following(index: int) -> int | None:
        position = index // per_sector
        if position >= len(fat_sectors) or fat_sectors[position] >= sector_count:
            return None
        entry = at((fat_sectors[position] + 1) * sector_size + (index % per_sector) * 4, 4)
        return struct.unpack("<I", entry)[0] if len(entry) == 4 else None

    # The directory: 128-byte entries in a chain of sectors.
    entries: list[bytes] = []
    current: int | None = struct.unpack_from("<I", header, 48)[0]
    visited = set()
    while (
        current is not None
        and current < sector_count
        and current not in visited
        and len(visited) < _SECTOR_LIMIT
    ):
        visited.add(current)
        block = sector(current)
        entries.extend(block[start : start + 128] for start in range(0, len(block) - 127, 128))
        current = following(current)
    if not entries:
        return set()

    # The root's children are one tree, linked left and right.
    names: set[str] = set()
    pending = [struct.unpack_from("<I", entries[0], 76)[0]]
    seen: set[int] = set()
    while pending:
        index = pending.pop()
        if index >= len(entries) or index in seen:
            continue
        seen.add(index)
        entry = entries[index]
        name = entry[:64].decode("utf-16-le", errors="replace").split("\x00", 1)[0]
        if name:
            names.add(name)
        pending.extend(struct.unpack_from("<II", entry, 68))
    return names
