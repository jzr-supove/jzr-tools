"""Shared pieces for the Word, PowerPoint and OpenDocument to PDF tests.

* The documents under ``tests/data/office`` (copied from the jzr.uz website
  repo, see the README there) and their ``manifest.json``.
* Small containers built in code, so the content-check tests do not rest only
  on binary files: ZIPs with a chosen ``[Content_Types].xml`` or ODF
  ``mimetype``, and a minimal OLE2 compound file with chosen directory names.
* ``interrupt_when``: a Ctrl+C sent to this process once something is true.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterator, Mapping, Sequence
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import signal
import struct
import threading
import time
import zipfile

import psutil

DATA = Path(__file__).resolve().parent / "data" / "office"
MANIFEST: dict = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))

# The messages of core/office.py, as the spec words them.
NOT_OFFICE_FILE = "not a Word, PowerPoint or OpenDocument file"
SHEETS_REFUSED = "spreadsheets are not supported yet"
NOT_DOCUMENT = "not an Office document, or damaged"
PASSWORD = "password-protected; remove the password and try again"
FAILED = "LibreOffice could not convert this file; it may be damaged"

# The content types that name the main part of a document.
WORD_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
WORD_TEMPLATE_MAIN = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml"
)
WORD_MACRO_MAIN = "application/vnd.ms-word.document.macroEnabled.main+xml"
SLIDES_MAIN = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
SLIDESHOW_MAIN = "application/vnd.openxmlformats-officedocument.presentationml.slideshow.main+xml"
SLIDES_MACRO_MAIN = "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml"
SHEET_MAIN = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
SHEET_MACRO_MAIN = "application/vnd.ms-excel.sheet.macroEnabled.main+xml"
VISIO_MAIN = "application/vnd.ms-visio.drawing.main+xml"
# Content types that mention a spreadsheet without naming a main part.
EMBEDDED_WORKBOOK = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EMBEDDED_MACRO_WORKBOOK = "application/vnd.ms-excel.sheet.macroEnabled.12"

ODF_TEXT = "application/vnd.oasis.opendocument.text"
ODF_PRESENTATION = "application/vnd.oasis.opendocument.presentation"
ODF_SPREADSHEET = "application/vnd.oasis.opendocument.spreadsheet"
ODF_GRAPHICS = "application/vnd.oasis.opendocument.graphics"

OLE2_SIGNATURE = bytes.fromhex("D0CF11E0A1B11AE1")
RTF = b"{\\rtf1\\ansi\\deff0 {\\fonttbl{\\f0 Calibri;}} Hello world\\par}"


def slow_rtf(paragraphs: int = 100_000) -> bytes:
    """An RTF document that keeps LibreOffice busy for many seconds.

    The tests that stop a conversion need one that cannot finish first. A
    small document is converted in under half a second on a fast machine;
    with 100,000 paragraphs (7 MB) LibreOffice 26.8 took 33 s where it took
    1.4 s for ``report.docx``.
    """
    line = b"\\par The quick brown fox jumps over the lazy dog, again and again and again.\n"
    return b"{\\rtf1\\ansi\\deff0 {\\fonttbl{\\f0 Liberation Serif;}}\n" + line * paragraphs + b"}"


ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

CONTENT_TYPES = "[Content_Types].xml"


# --- the committed documents ---------------------------------------------------


def fixture_path(name: str) -> Path:
    path = DATA / name
    if not path.is_file():
        raise FileNotFoundError(f"missing test document {path}")
    return path


def copy_fixture(name: str, folder: Path, as_name: str | None = None) -> Path:
    """Copy the committed document ``name`` into ``folder`` (as ``as_name``) and return the copy."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (as_name or name)
    shutil.copyfile(fixture_path(name), target)
    return target


# --- ZIP containers -------------------------------------------------------------


def zip_of(entries: Mapping[str, bytes | str], *, stored: Sequence[str] = ()) -> bytes:
    """A ZIP holding ``entries`` in order; the names in ``stored`` are not compressed."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            method = zipfile.ZIP_STORED if name in stored else zipfile.ZIP_DEFLATED
            archive.writestr(zipfile.ZipInfo(name), data, compress_type=method)
    return buffer.getvalue()


def content_types_xml(
    main: Sequence[str] = (),
    *,
    other: Sequence[str] = (),
    main_part: str = "/word/document.xml",
) -> str:
    """A ``[Content_Types].xml`` naming each type in ``main`` for ``main_part`` and the rest as defaults."""
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
    ]
    for index, content_type in enumerate(other):
        parts.append(f'<Default Extension="ext{index}" ContentType="{content_type}"/>')
    for content_type in main:
        parts.append(f'<Override PartName="{main_part}" ContentType="{content_type}"/>')
    parts.append("</Types>")
    return "".join(parts)


def ooxml(*main: str, other: Sequence[str] = (), main_part: str = "word/document.xml") -> bytes:
    """A ZIP whose ``[Content_Types].xml`` names ``main`` for ``main_part``."""
    return zip_of(
        {
            CONTENT_TYPES: content_types_xml(main, other=other, main_part="/" + main_part),
            "_rels/.rels": "<Relationships/>",
            main_part: "<document/>",
        }
    )


ODF_MANIFEST = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"'
    ' manifest:version="1.3">'
    '<manifest:file-entry manifest:full-path="/" manifest:media-type="{mimetype}"/>'
    '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"{inner}'
    "</manifest:manifest>"
)
_ENCRYPTION = (
    '><manifest:encryption-data manifest:checksum-type="SHA1/1K" manifest:checksum="AAAA">'
    '<manifest:algorithm manifest:algorithm-name="Blowfish CFB" manifest:initialisation-vector="AAAA"/>'
    '<manifest:key-derivation manifest:key-derivation-name="PBKDF2" manifest:salt="AAAA"'
    ' manifest:iteration-count="100000"/>'
    "</manifest:encryption-data></manifest:file-entry>"
)


def odf(mimetype: str, *, encrypted: bool = False, manifest: bool = True) -> bytes:
    """An OpenDocument ZIP: ``mimetype`` first and stored, then a manifest."""
    entries: dict[str, bytes | str] = {"mimetype": mimetype}
    if manifest:
        inner = _ENCRYPTION if encrypted else "/>"
        entries["META-INF/manifest.xml"] = ODF_MANIFEST.format(mimetype=mimetype, inner=inner)
    entries["content.xml"] = "<office:document-content/>"
    return zip_of(entries, stored=("mimetype",))


def with_encrypted_entry(data: bytes, name: str) -> bytes:
    """``data`` (a ZIP) with the "encrypted" flag set on the entry ``name`` only.

    The bytes of the entry stay as they were; what matters is that the ZIP
    says it is encrypted, which is how a password-protected ZIP looks from outside.
    """
    raw = bytearray(data)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        local = archive.getinfo(name).header_offset
    raw[local + 6] |= 1
    wanted = name.encode("utf-8")
    position = raw.find(b"PK\x01\x02")
    while position != -1:
        length = int.from_bytes(raw[position + 28 : position + 30], "little")
        if bytes(raw[position + 46 : position + 46 + length]) == wanted:
            raw[position + 8] |= 1
            break
        position = raw.find(b"PK\x01\x02", position + 4)
    else:  # pragma: no cover - a fixture mistake
        raise ValueError(f"{name} is not in the central directory")
    flagged = bytes(raw)
    with zipfile.ZipFile(io.BytesIO(flagged)) as archive:
        assert archive.getinfo(name).flag_bits & 1, "the encrypted flag did not take"
    return flagged


# --- OLE2 compound files ----------------------------------------------------------

_END_OF_CHAIN = 0xFFFFFFFE
_FAT_SECTOR = 0xFFFFFFFD
_FREE = 0xFFFFFFFF
_SECTOR = 512


def _directory_entry(name: str, kind: int, left: int, right: int, child: int) -> bytes:
    raw = name.encode("utf-16-le")[:62]
    entry = bytearray(128)
    entry[: len(raw)] = raw
    struct.pack_into("<H", entry, 64, len(raw) + 2 if name else 0)
    entry[66] = kind
    entry[67] = 1  # black
    struct.pack_into("<III", entry, 68, left, right, child)
    struct.pack_into("<I", entry, 116, _END_OF_CHAIN if kind == 2 else 0)
    return bytes(entry)


def ole2(*names: str, nested: Sequence[str] = (), storage: str = "ObjectPool") -> bytes:
    """A compound file (three sectors) whose root holds an empty stream for each of ``names``.

    With ``nested``, the root also holds a storage (a folder) called ``storage``, and the
    streams in ``nested`` are inside it, not in the root: a Word document with an embedded
    spreadsheet looks like this (``names=("WordDocument",), nested=("Workbook",)``).

    Not something Word or LibreOffice would open; it has the signature, a FAT, and a
    directory with these entry names, which is all a content check that only looks at the
    directory needs. The directory is one sector, so root, names and nested together fit
    in four entries.
    """
    assert 0 < len(names) and len(names) + (1 + len(nested) if nested else 0) <= 3
    header = bytearray(_SECTOR)
    header[:8] = OLE2_SIGNATURE
    # minor version, major version (3), byte order, sector shift (512), mini sector shift (64)
    struct.pack_into("<HHHHH", header, 24, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<I", header, 44, 1)  # one FAT sector
    struct.pack_into("<I", header, 48, 1)  # the directory starts in sector 1
    struct.pack_into("<I", header, 56, 4096)  # mini stream cutoff
    struct.pack_into("<I", header, 60, _END_OF_CHAIN)  # no mini FAT
    struct.pack_into("<I", header, 68, _END_OF_CHAIN)  # no DIFAT sectors
    struct.pack_into("<109I", header, 76, 0, *([_FREE] * 108))  # the FAT is sector 0

    fat = bytearray(_SECTOR)
    entries = [_FAT_SECTOR, _END_OF_CHAIN, *([_FREE] * 126)]
    struct.pack_into("<128I", fat, 0, *entries)

    in_root = [*names, *([storage] if nested else [])]
    directory = [_directory_entry("Root Entry", 5, _FREE, _FREE, 1)]
    for index, name in enumerate(in_root, start=1):
        right = index + 1 if index < len(in_root) else _FREE
        if nested and name == storage:
            # a storage (type 1) whose child tree is the nested streams, chained to the right
            directory.append(_directory_entry(name, 1, _FREE, right, index + 1))
        else:
            directory.append(_directory_entry(name, 2, _FREE, right, _FREE))
    for index, name in enumerate(nested, start=len(in_root) + 1):
        right = index + 1 if index < len(in_root) + len(nested) else _FREE
        directory.append(_directory_entry(name, 2, _FREE, right, _FREE))
    while len(directory) < 4:
        directory.append(_directory_entry("", 0, _FREE, _FREE, _FREE))
    return bytes(header) + bytes(fat) + b"".join(directory)


# --- a small valid document of each format ------------------------------------------------

FORMAT_FAMILY = {
    "docx": "word",
    "doc": "word",
    "odt": "word",
    "rtf": "word",
    "pptx": "slides",
    "ppt": "slides",
    "odp": "slides",
}


def document(fmt: str) -> bytes:
    """A few bytes that the content check takes for a document of format ``fmt``."""
    if fmt == "docx":
        return ooxml(WORD_MAIN)
    if fmt == "doc":
        return ole2("WordDocument")
    if fmt == "odt":
        return odf(ODF_TEXT)
    if fmt == "rtf":
        return RTF
    if fmt == "pptx":
        return ooxml(SLIDES_MAIN, main_part="ppt/presentation.xml")
    if fmt == "ppt":
        return ole2("PowerPoint Document")
    if fmt == "odp":
        return odf(ODF_PRESENTATION)
    raise ValueError(f"no sample document of format {fmt}")


def document_of_the_other_family(fmt: str) -> bytes:
    """What the content check takes for a presentation when ``fmt`` is a Word format, and
    for a Word document when it is a slides format: the wrong thing to find in a ``.<fmt>``."""
    return document("pptx" if FORMAT_FAMILY[fmt] == "word" else "docx")


# --- processes ------------------------------------------------------------------------


def alive(pid: int) -> bool:
    """Whether ``pid`` is a running process (a zombie awaiting its parent counts as gone)."""
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def wait_until_gone(pids: Sequence[int], seconds: float = 10.0) -> list[int]:
    """The pids still alive after waiting up to ``seconds`` for them to go."""
    deadline = time.monotonic() + seconds
    left = [pid for pid in pids if alive(pid)]
    while left and time.monotonic() < deadline:
        time.sleep(0.1)
        left = [pid for pid in left if alive(pid)]
    return left


# --- Ctrl+C -------------------------------------------------------------------------


@contextlib.contextmanager
def interrupt_when(
    ready: Callable[[], bool], *, give_up: float = 30.0
) -> Iterator[threading.Event]:
    """Send this process Ctrl+C (SIGINT) once ``ready()`` is true; POSIX only.

    While the block runs, SIGINT raises ``KeyboardInterrupt`` in the main
    thread, as it does for a person at a terminal; afterwards the previous
    handler is back and a late signal is ignored. The event it yields is set
    when the signal was sent.
    """
    armed = threading.Event()
    sent = threading.Event()
    stop = threading.Event()

    def handler(signum: int, frame: object) -> None:
        if armed.is_set():
            raise KeyboardInterrupt

    previous = signal.signal(signal.SIGINT, handler)

    def watch() -> None:
        deadline = time.monotonic() + give_up
        while not stop.is_set() and time.monotonic() < deadline:
            if ready():
                sent.set()
                os.kill(os.getpid(), signal.SIGINT)
                return
            time.sleep(0.05)

    thread = threading.Thread(target=watch, daemon=True)
    armed.set()
    thread.start()
    try:
        yield sent
    finally:
        armed.clear()
        stop.set()
        thread.join()
        signal.signal(signal.SIGINT, previous)
