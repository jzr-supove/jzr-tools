"""A stand-in for yt-dlp, run by jzr through ``JZR_YTDLP`` (a ``.py`` file).

Every start appends its argument list as one JSON line to the file named by
``FAKE_YTDLP_LOG``. ``--version`` prints ``FAKE_YTDLP_VERSION`` (default
``2026.11.23``). ``-U`` "installs" the version in ``FAKE_YTDLP_NEWER``, which
``--version`` prints from then on, or refuses with exit 100 when that is not
set. A download reads the output template after ``-o`` and writes
what ``FAKE_YTDLP_SCENARIO`` asks for:

``file`` (default)  one file named from the template, title ``Clip <id>``
``playlist``        two items in the playlist "My List"
``partial``         three playlist items, the second fails, exit 1
``unavailable``     ``ERROR: [youtube] <id>: This video is unavailable``, exit 1
``nothing``         no file, no error, exit 0

``FAKE_YTDLP_FAIL`` is a comma-separated list; a URL containing one of the
entries fails like ``unavailable`` whatever the scenario says. When
``FAKE_YTDLP_MP4`` names a real video, it is copied for every ``mp4`` output.
A file that exists is left alone unless ``--force-overwrites`` was given, but
its path is still printed, as yt-dlp does.

Progress goes to stdout as ``[jzr-progress] ...`` lines and each finished file
as ``[jzr-file] <path>``; errors go to stderr as ``ERROR: ...``.

``jzr transcript`` makes two other runs, without any of the lines above:

``-J``  prints the JSON file named by ``FAKE_YTDLP_INFO``. ``unavailable`` (and
    ``FAKE_YTDLP_FAIL``) prints the error line and ``null`` and exits 1;
    ``nothing`` prints nothing and exits 0.
``--load-info-json FILE``  writes subtitles as yt-dlp does: for every key of the
    loaded information that ``--sub-langs`` (a regular expression) matches, among
    the uploader's subtitles with ``--write-subs`` and the automatic captions with
    ``--write-auto-subs``, a copy of the file named by ``FAKE_YTDLP_CAPTIONS`` goes
    to the ``-o`` name plus ``.<key>.<ext>``; ``ext`` is ``--sub-format`` when the
    key offers it, else the last one offered. It chatters on stdout as yt-dlp
    does. The scenario ``captions_fail`` prints an HTTP 429 error and exits 1;
    ``captions_nothing`` writes nothing and exits 0.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys

DEFAULT_VERSION = "2026.11.23"


def value_after(args: list[str], flag: str) -> str | None:
    return args[args.index(flag) + 1] if flag in args else None


def fill(template: str, fields: dict[str, object]) -> str:
    def replace(match: re.Match[str]) -> str:
        value = fields.get(match.group(1))
        wrapper = match.group(2)
        if wrapper is not None:
            return wrapper.replace("{}", str(value)) if value not in (None, "") else ""
        return "NA" if value is None else str(value)

    return re.sub(r"%\((\w+)(?:&([^|)]*)\|)?\)s", replace, template)


def extension(args: list[str]) -> str:
    return (
        value_after(args, "--audio-format") or value_after(args, "--merge-output-format") or "mp4"
    )


def write_media(path: Path, ext: str, force: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not force:
        return
    video = os.environ.get("FAKE_YTDLP_MP4")
    if ext == "mp4" and video:
        shutil.copyfile(video, path)
    else:
        path.write_bytes(f"fake {ext} data ".encode("ascii") * 20)


def print_info(url: str, scenario: str) -> int:
    if scenario == "unavailable":
        ident = re.split(r"[/=]", url.rstrip("/"))[-1]
        print(f"ERROR: [youtube] {ident}: This video is unavailable", file=sys.stderr)
        print("null")
        return 1
    if scenario == "nothing":
        return 0
    print(Path(os.environ["FAKE_YTDLP_INFO"]).read_text(encoding="utf-8"))
    return 0


def write_captions(args: list[str], scenario: str) -> int:
    loaded = Path(str(value_after(args, "--load-info-json")))
    info = json.loads(loaded.read_text(encoding="utf-8"))
    if scenario == "captions_fail":
        print(
            "ERROR: Unable to download video subtitles for 'en': HTTP Error 429: Too Many Requests",
            file=sys.stderr,
        )
        return 1
    if scenario == "captions_nothing":
        return 0

    offered: dict[str, list[dict[str, str]]] = {}
    if "--write-auto-subs" in args:
        offered.update(info.get("automatic_captions") or {})
    if "--write-subs" in args:
        offered.update(info.get("subtitles") or {})
    pattern = str(value_after(args, "--sub-langs"))
    asked = value_after(args, "--sub-format")
    template = value_after(args, "-o") or "%(title)s [%(id)s].%(ext)s"
    real_ext = info.get("ext") or "mp4"
    name = fill(template, {**info, "ext": real_ext})
    data = Path(os.environ["FAKE_YTDLP_CAPTIONS"]).read_bytes()

    for key, formats in offered.items():
        if not re.fullmatch(pattern, key):
            continue
        extensions = [entry["ext"] for entry in formats]
        ext = asked if asked in extensions else extensions[-1]
        stem, current = os.path.splitext(name)
        path = Path(f"{stem if current[1:] == real_ext else name}.{key}.{ext}")
        path.parent.mkdir(parents=True, exist_ok=True)
        print(f"[info] {info.get('id')}: Downloading subtitles: {key}")
        print(f"[info] Writing video subtitles to: {path}")
        path.write_bytes(data)
        print("[download] 100% of    1.00KiB in 00:00:00", flush=True)
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    log = os.environ.get("FAKE_YTDLP_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(args) + "\n")

    updated = Path(__file__).with_suffix(".updated")
    if "--version" in args:
        if updated.exists():
            print(updated.read_text(encoding="utf-8"))
            return 0
        print(os.environ.get("FAKE_YTDLP_VERSION", DEFAULT_VERSION))
        return 0
    if "-U" in args or "--update" in args or "--update-to" in args:
        newer = os.environ.get("FAKE_YTDLP_NEWER")
        if newer is None:
            print("ERROR: You installed yt-dlp with pip; use that to update", file=sys.stderr)
            return 100
        updated.write_text(newer, encoding="utf-8")
        print(f"Updated yt-dlp to stable@{newer}")
        return 0

    scenario = os.environ.get("FAKE_YTDLP_SCENARIO", "file")
    if "--load-info-json" in args:
        return write_captions(args, scenario)

    url = args[-1]
    failing = [x for x in os.environ.get("FAKE_YTDLP_FAIL", "").split(",") if x]
    if any(x in url for x in failing):
        scenario = "unavailable"
    if "-J" in args:
        return print_info(url, scenario)

    template = value_after(args, "-o") or "%(title)s [%(id)s].%(ext)s"
    ident = re.split(r"[/=]", url.rstrip("/"))[-1]
    ext = extension(args)
    force = "--force-overwrites" in args

    if scenario == "unavailable":
        print(f"ERROR: [youtube] {ident}: This video is unavailable", file=sys.stderr)
        return 1
    if scenario == "nothing":
        return 0

    if scenario in ("playlist", "partial"):
        count = 2 if scenario == "playlist" else 3
        items = [
            {
                "playlist_title": "My List",
                "playlist_index": n,
                "title": f"Song {n}",
                "id": f"item{n}",
                "ext": ext,
            }
            for n in range(1, count + 1)
        ]
    else:
        items = [{"title": f"Clip {ident}", "id": ident, "ext": ext}]

    code = 0
    for number, fields in enumerate(items, 1):
        if scenario == "partial" and number == 2:
            print(f"ERROR: [youtube] {fields['id']}: Video unavailable", file=sys.stderr)
            code = 1
            continue
        path = Path(fill(template, fields))
        write_media(path, ext, force)
        print("[jzr-progress] downloading 100 1000 NA 5000.0 2", flush=True)
        print("[jzr-progress] finished 1000 1000 NA NA NA", flush=True)
        print(f"[jzr-file] {path}", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
