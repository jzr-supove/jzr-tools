"""Captions of a video as text: choose a track, read its file, write it out.

Works on what yt-dlp gives: its information about a video as a dict, and
caption files in YouTube's ``json3``, WebVTT or SubRip. Nothing here runs a
program or uses the network; ``core.ytdlp`` builds the commands.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
import html
import json
import re
from typing import Any

__all__ = [
    "CaptionError",
    "Choice",
    "Cue",
    "Track",
    "choose",
    "parse",
    "to_srt",
    "to_text",
    "to_timestamps",
]

# The caption formats jzr reads, best first. json3 has no rolled-up lines.
FORMATS = ("json3", "vtt", "srt")
# YouTube's mark for automatic captions in the language that is spoken.
_ORIGINAL = "-orig"

_PAUSE = 2.0
_SENTENCE_LIMIT = 500
_HARD_LIMIT = 1000


class CaptionError(Exception):
    """No transcript can be made; the text is meant for the user."""


@dataclass(frozen=True)
class Cue:
    """One caption: seconds from the start of the video, and its text."""

    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Track:
    # yt-dlp's name for it (`en-orig`), and the language that stands for (`en`).
    key: str
    lang: str
    ext: str
    automatic: bool
    translated: bool


@dataclass(frozen=True)
class Choice:
    track: Track
    notes: tuple[str, ...]


# --- choosing a track -----------------------------------------------------------------------


def _readable(files: object) -> str | None:
    """The best format jzr reads among the ``files`` of a track."""
    offered = {entry.get("ext") for entry in files or ()}  # type: ignore[attr-defined]
    return next((name for name in FORMATS if name in offered), None)


def _uploader_tracks(listed: Mapping[str, Any]) -> list[Track]:
    found = ((key, _readable(files)) for key, files in listed.items())
    return [Track(key, key, ext, False, False) for key, ext in found if ext]


def _automatic_tracks(
    listed: Mapping[str, Any], uploader: Mapping[str, Any], source: Track | None
) -> list[Track]:
    """The automatic captions, best first.

    YouTube lists what was recognised as ``en-orig``, translations of that as
    ``nl``, and each of the uploader's subtitles translated into each language
    as ``nl-en``. Of the last kind only the translations of ``source`` count.
    """
    has_original = any(key.endswith(_ORIGINAL) for key in listed)
    spoken, from_uploader, others = [], [], []
    for key, files in listed.items():
        ext = _readable(files)
        if ext is None:
            continue
        if key.endswith(_ORIGINAL):
            spoken.append(Track(key, key.removesuffix(_ORIGINAL), ext, True, False))
        elif any(key.endswith(f"-{name}") for name in uploader):
            lang = key.removesuffix(f"-{source.key}") if source else key
            if source and lang not in (key, source.lang):
                from_uploader.append(Track(key, lang, ext, True, True))
        else:
            others.append(Track(key, key, ext, True, has_original))
    return [*spoken, *from_uploader, *others]


def _match(tracks: Sequence[Track], lang: str, *, regions: bool) -> Track | None:
    """The track for ``lang``: the same code, its plain language, then another region."""
    wanted = lang.lower()
    base = wanted.partition("-")[0]
    for code in (wanted, base):
        for track in tracks:
            if track.lang.lower() == code:
                return track
    if regions or wanted == base:
        for track in tracks:
            if track.lang.lower().partition("-")[0] == base:
                return track
    return None


def _available(uploader: Sequence[Track], automatic: Sequence[Track]) -> str:
    parts = []
    if uploader:
        parts.append("uploader: " + ", ".join(track.lang for track in uploader))
    spoken = ", ".join(track.lang for track in automatic if not track.translated)
    count = len({track.lang for track in automatic if track.translated})
    translations = f"{count} translation{'s' if count != 1 else ''}" if count else ""
    if automatic:
        parts.append("automatic: " + " and ".join(filter(None, (spoken, translations))))
    return "; ".join(parts)


def _english_or_first(tracks: Sequence[Track]) -> Track | None:
    return next((track for track in tracks if track.lang.lower() == "en"), next(iter(tracks), None))


def choose(info: Mapping[str, Any], lang: str | None = None) -> Choice:
    """The captions to read from yt-dlp's ``info``, in ``lang`` or the spoken language."""
    if info.get("_type") == "playlist":
        raise CaptionError("this is a playlist; give the URL of one video")
    subtitles = info.get("subtitles") or {}
    listed = info.get("automatic_captions") or {}
    recognised = next((key for key in listed if key.endswith(_ORIGINAL)), "")
    spoken = info.get("language") or recognised.removesuffix(_ORIGINAL)

    uploader = _uploader_tracks(subtitles)
    in_spoken = _match(uploader, spoken, regions=True) if spoken else None
    automatic = _automatic_tracks(listed, subtitles, in_spoken or _english_or_first(uploader))
    if not uploader and not automatic:
        raise CaptionError("the video has no captions")

    notes = []
    if lang:
        track = _match(uploader, lang, regions=False) or _match(automatic, lang, regions=False)
        if track is None:
            raise CaptionError(f"no captions in {lang} ({_available(uploader, automatic)})")
    else:
        heard = [track for track in automatic if not track.translated]
        track = in_spoken or (_match(heard, spoken, regions=True) if spoken else None)
        if track is None:
            original = heard[0] if heard and heard[0].key.endswith(_ORIGINAL) else None
            track = (
                _english_or_first(uploader)
                or original
                or _english_or_first(heard)
                or _english_or_first(automatic)
            )
            assert track is not None  # one of the lists has a track
            if spoken:
                notes.append(f"no captions in {spoken}; using {track.lang}")

    if track.translated and track.key != track.lang:
        source = track.key.removeprefix(f"{track.lang}-")
        notes.append(f"the uploader's {source} subtitles, machine-translated ({track.lang})")
    elif track.translated:
        notes.append(f"automatic captions, machine-translated ({track.lang})")
    elif track.automatic:
        notes.append(f"automatic captions ({track.lang})")
    return Choice(track, tuple(notes))


# --- reading a caption file --------------------------------------------------------------------

_TIME = r"(?:(\d+):)?(\d{1,2}):(\d{1,2})[.,](\d{1,3})"
_TIMING = re.compile(rf"^\s*{_TIME}\s*-->\s*{_TIME}")
# `<i>`, `</c>`, `<c.color>`, `<v Name>`, `<00:00:01.000>`, but not `a < b`.
_TAG = re.compile(r"</?[A-Za-z][^<>]*>|<[\d:.]+>")
_OVERRIDE = re.compile(r"\{\\[^{}]*\}")
_INVISIBLE = re.compile("[\u200b-\u200f\u2060\ufeff]")


def _clean(text: str) -> str:
    """``text`` without invisible characters, white space runs and empty lines."""
    lines = (" ".join(_INVISIBLE.sub("", line).split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def _seconds(hours: str | None, minutes: str, seconds: str, fraction: str) -> float:
    whole = int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)
    return whole + int(fraction.ljust(3, "0")) / 1000


def _read_json3(data: bytes) -> list[Cue]:
    try:
        events = json.loads(data.decode("utf-8-sig", errors="replace")).get("events") or []
    except (ValueError, AttributeError) as error:
        raise CaptionError("the captions cannot be read") from error
    cues = []
    for event in events:
        text = "".join(seg.get("utf8") or "" for seg in event.get("segs") or ())
        start = (event.get("tStartMs") or 0) / 1000
        cues.append(Cue(start, start + (event.get("dDurationMs") or 0) / 1000, _clean(text)))
    return cues


def _read_blocks(data: bytes) -> list[Cue]:
    """The cues of a WebVTT or SubRip file: a timing line, then text up to an empty line."""
    cues: list[Cue] = []
    lines: list[str] | None = None
    times = (0.0, 0.0)

    def finish() -> None:
        if lines is not None:
            text = _OVERRIDE.sub("", _TAG.sub("", "\n".join(lines)))
            cues.append(Cue(*times, _clean(html.unescape(text))))

    for line in data.decode("utf-8-sig", errors="replace").splitlines():
        timing = _TIMING.match(line)
        if timing:
            finish()
            found = timing.groups()
            times = (_seconds(*found[:4]), _seconds(*found[4:]))
            lines = []
        elif not line:
            finish()
            lines = None
        elif lines is not None:
            lines.append(line)
    finish()
    return cues


def _unroll(cues: Iterable[Cue]) -> list[Cue]:
    """Drop the lines a caption repeats from the one before it."""
    kept = []
    before: list[str] = []
    for cue in cues:
        lines = cue.text.split("\n") if cue.text else []
        repeated = next(
            (n for n in range(min(len(before), len(lines)), 0, -1) if before[-n:] == lines[:n]), 0
        )
        if lines:
            before = lines
        kept.append(replace(cue, text="\n".join(lines[repeated:])))
    return kept


def parse(data: bytes, ext: str, *, automatic: bool = False) -> list[Cue]:
    """The captions in a file of format ``ext``, cleaned, without empty ones."""
    cues = _read_json3(data) if ext == "json3" else _read_blocks(data)
    if automatic and ext != "json3":
        cues = _unroll(cues)
    cues = [cue for cue in cues if cue.text]
    if not cues:
        raise CaptionError("the captions are empty")
    if automatic:
        ends = [cue.start for cue in cues[1:]] + [cues[-1].end]
        cues = [replace(cue, end=max(cue.start, min(cue.end, end))) for cue, end in zip(cues, ends)]
    return cues


# --- writing it out -------------------------------------------------------------------------------

_SENTENCE_END = re.compile(r"[.!?…。！？][\"'”’»)\]」』）]*$")


def _unspaced(character: str) -> bool:
    """Whether ``character`` is written without spaces around it (Chinese, Japanese)."""
    return (
        "\u3000" <= character <= "\u9fff"
        or "\uf900" <= character <= "\ufaff"
        or ("\uff00" <= character <= "\uffef")
    )


def _join(left: str, right: str) -> str:
    if not left:
        return right
    return left + ("" if _unspaced(left[-1]) and _unspaced(right[0]) else " ") + right


def _line(cue: Cue) -> str:
    text = ""
    for part in cue.text.split("\n"):
        text = _join(text, part)
    return text


def to_text(cues: Iterable[Cue]) -> str:
    """The words as paragraphs with an empty line between them."""
    paragraphs = []
    current = ""
    end = 0.0
    for cue in cues:
        if current and (
            cue.start - end >= _PAUSE
            or len(current) >= _HARD_LIMIT
            or (len(current) >= _SENTENCE_LIMIT and _SENTENCE_END.search(current))
        ):
            paragraphs.append(current)
            current = ""
        current = _join(current, _line(cue))
        end = cue.end
    paragraphs.append(current)
    return "\n\n".join(paragraphs) + "\n"


def _stamp(seconds: float) -> str:
    minutes, second = divmod(int(seconds), 60)
    hour, minute = divmod(minutes, 60)
    return f"{hour}:{minute:02}:{second:02}" if hour else f"{minute}:{second:02}"


def to_timestamps(cues: Iterable[Cue]) -> str:
    """One line per caption, ``[1:05] text``."""
    return "".join(f"[{_stamp(cue.start)}] {_line(cue)}\n" for cue in cues)


def _srt_time(seconds: float) -> str:
    whole, milliseconds = divmod(round(seconds * 1000), 1000)
    minutes, second = divmod(whole, 60)
    hour, minute = divmod(minutes, 60)
    return f"{hour:02}:{minute:02}:{second:02},{milliseconds:03}"


def to_srt(cues: Iterable[Cue]) -> str:
    """SubRip: numbered captions with their times."""
    return "\n".join(
        f"{number}\n{_srt_time(cue.start)} --> {_srt_time(cue.end)}\n{cue.text}\n"
        for number, cue in enumerate(cues, 1)
    )
