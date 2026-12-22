"""Run yt-dlp for ``jzr download`` and ``jzr transcript``: find it, build its
commands, read its output.

jzr never imports yt-dlp; it runs the program and reads two kinds of marker
lines it asks for on stdout: ``[jzr-progress] ...`` from
``--progress-template`` and ``[jzr-file] PATH`` from ``--print after_move:``.
yt-dlp's ``ERROR:`` lines on stderr become the failure messages.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
import datetime
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING, Any

from jzr_tools.core import ytdlp_install
from jzr_tools.core.paths import data_dir

if TYPE_CHECKING:
    from jzr_tools.core.captions import Track

__all__ = [
    "AUDIO_TARGETS",
    "JS_RUNTIMES",
    "MIN_VERSION",
    "TARGETS",
    "VIDEO_TARGETS",
    "DownloadOptions",
    "FileEvent",
    "Outcome",
    "ProgressEvent",
    "YtDlp",
    "YtDlpError",
    "YtDlpNotFoundError",
    "build_captions_command",
    "build_command",
    "build_info_command",
    "error_message",
    "fetch_captions",
    "found_js_runtimes",
    "is_python_script",
    "locate",
    "parse_line",
    "read_info",
    "run",
    "self_update",
    "self_update_due",
    "too_old",
    "version",
]

# The first release with --js-runtimes, which YouTube needs.
MIN_VERSION = "2025.11.12"
JS_RUNTIMES = ("deno", "node", "bun", "quickjs")

VIDEO_TARGETS = ("mp4", "mov", "mkv", "webm")
AUDIO_TARGETS = ("mp3", "m4a", "opus", "ogg", "flac", "wav")
TARGETS = VIDEO_TARGETS + AUDIO_TARGETS + ("gif",)

# Formats that can carry the thumbnail as cover art.
_COVER_TARGETS = frozenset({"mp4", "mkv", "mov", "m4a", "mp3", "opus", "ogg", "flac"})
# How yt-dlp names the codec of each audio target in format filters, and the
# --audio-format value that writes it.
_AUDIO_CODEC = {
    "mp3": "mp3",
    "m4a": "mp4a",
    "opus": "opus",
    "ogg": "vorbis",
    "flac": "flac",
    "wav": "wav",
}
_AUDIO_FORMAT = {"ogg": "vorbis"}
# yt-dlp's `-t mp4` sort, used for MOV, which has no preset.
_COMPATIBLE_SORT = ("vcodec:h264", "lang", "quality", "res", "fps", "hdr:12", "acodec:aac")
_GIF_HEIGHT = 720

_TEMPLATE = "%(playlist_title&{}/|)s%(playlist_index&{} - |)s%(title)s [%(id)s].%(ext)s"
_PROGRESS = "[jzr-progress] "
_FILE = "[jzr-file] "
_PROGRESS_TEMPLATE = (
    "download:" + _PROGRESS + "%(progress.status)s %(progress.downloaded_bytes)s "
    "%(progress.total_bytes)s %(progress.total_bytes_estimate)s %(progress.speed)s "
    "%(progress.eta)s"
)
_FILE_PRINT = "after_move:" + _FILE + "%(filepath)s"


class YtDlpNotFoundError(Exception):
    """No yt-dlp anywhere jzr looks."""


class YtDlpError(Exception):
    """An expected failure around yt-dlp; the text is meant for the user."""


# --- finding it ----------------------------------------------------------------------


@dataclass(frozen=True)
class YtDlp:
    path: Path
    # "JZR_YTDLP", "config", "jzr" or "PATH".
    origin: str
    command: tuple[str, ...]


_PYTHON_SHEBANG = re.compile(rb"^#![^\r\n]*\bpython[\d.]*\b")


def is_python_script(path: Path) -> bool:
    """Whether ``path`` is a Python file: ``.py``, or a ``#!`` line naming python."""
    if Path(path).suffix.lower() == ".py":
        return True
    try:
        with open(path, "rb") as handle:
            first = handle.readline(256)
    except OSError:
        return False
    return _PYTHON_SHEBANG.match(first) is not None


def _tool(path: Path, origin: str) -> YtDlp:
    if is_python_script(path):
        return YtDlp(path, origin, (sys.executable, str(path)))
    return YtDlp(path, origin, (str(path),))


def locate(
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> YtDlp:
    """Find yt-dlp: ``JZR_YTDLP``, then what the ``tools.yt-dlp`` setting says;
    left alone that is jzr's copy, then PATH."""
    from jzr_tools.core import config

    environ = os.environ if environ is None else environ
    chosen = environ.get("JZR_YTDLP")
    if chosen:
        path = Path(chosen)
        if not path.is_file():
            raise YtDlpError(f"JZR_YTDLP is set to {path}, but there is no file there.")
        return _tool(path, "JZR_YTDLP")

    choice = str(config.get("tools.yt-dlp", environ))
    if choice not in ("auto", "system", "jzr"):
        path = Path(os.path.expanduser(choice))
        if not path.is_file():
            raise YtDlpError(
                f"tools.yt-dlp is set to {choice}, but there is no file there "
                f"({config.config_path(environ)})."
            )
        return _tool(path, "config")

    copy = ytdlp_install.installed(environ) if choice != "system" else None
    if copy is not None:
        if copy.python:
            return YtDlp(copy.path, "jzr", (sys.executable, str(copy.path)))
        return YtDlp(copy.path, "jzr", (str(copy.path),))
    if choice == "jzr":
        raise YtDlpNotFoundError(
            "jzr has no yt-dlp of its own, and tools.yt-dlp is set to jzr. Run: jzr ytdlp install"
        )

    found = which("yt-dlp")
    if found:
        return _tool(Path(found), "PATH")
    if choice == "system":
        raise YtDlpError(
            "yt-dlp was not found on PATH, and tools.yt-dlp is set to system. "
            "To use jzr's own: jzr config unset tools.yt-dlp"
        )
    raise YtDlpNotFoundError("yt-dlp was not found. Run: jzr ytdlp install")


def version(tool: YtDlp) -> str:
    """Return the first line ``yt-dlp --version`` prints."""
    try:
        completed = subprocess.run(
            [*tool.command, "--version"], capture_output=True, timeout=120, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise YtDlpError(f"yt-dlp at {tool.path} does not run ({error}).") from error
    lines = completed.stdout.decode("utf-8", errors="replace").splitlines()
    if completed.returncode != 0 or not lines:
        raise YtDlpError(f"yt-dlp at {tool.path} does not run (exit code {completed.returncode}).")
    return lines[0].strip()


def _version_key(text: str) -> tuple[int, ...] | None:
    parts = text.strip().split(".")
    if not parts or not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def too_old(text: str) -> bool:
    """Whether yt-dlp ``text`` is older than ``MIN_VERSION``; unreadable is not."""
    key = _version_key(text)
    if key is None:
        return False
    return key < _version_key(MIN_VERSION)  # type: ignore[operator]


def found_js_runtimes(which: Callable[[str], str | None] = shutil.which) -> tuple[str, ...]:
    """The JavaScript runtimes on PATH, in yt-dlp's order of preference."""
    return tuple(name for name in JS_RUNTIMES if which(name))


# --- updating the one on PATH -------------------------------------------------------------

_UPDATE_STAMP = "yt-dlp-update.json"
_UPDATE_TIMEOUT = 120


def self_update_due(
    tool: YtDlp,
    now: datetime.datetime,
    *,
    force: bool = False,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Whether to try to update ``tool`` now; the try is recorded before it is made.

    Once a week, also after a try that failed: a yt-dlp installed by pip or a
    package manager refuses each time. Where nothing can be recorded the answer
    is no, or every run would try. ``force`` tries regardless.
    """
    import json

    stamp = data_dir(environ) / _UPDATE_STAMP
    try:
        record = json.loads(stamp.read_text(encoding="utf-8"))
        checked = datetime.datetime.fromisoformat(record["checked"])
        recent = record["path"] == str(tool.path) and now - checked <= ytdlp_install.CHECK_EVERY
    except (OSError, ValueError, KeyError, TypeError):
        recent = False
    if recent and not force:
        return False
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(
            json.dumps({"path": str(tool.path), "checked": now.isoformat()}), encoding="utf-8"
        )
    except OSError:
        return force
    return True


def self_update(tool: YtDlp) -> None:
    """Have ``tool`` update itself with ``-U``; when it cannot, it stays as it is.

    yt-dlp checks the download and puts the new file in place by renaming it.
    """
    try:
        subprocess.run(
            [*tool.command, "-U"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=_UPDATE_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


# --- the command line ----------------------------------------------------------------------


@dataclass(frozen=True)
class DownloadOptions:
    to: str | None = None
    best: bool = False
    max_height: int | None = None
    start: float | None = None
    end: float | None = None
    playlist: bool = False
    subs: str | None = None
    metadata: bool = True
    cookies_from_browser: str | None = None
    overwrite: bool = False
    output: Path | None = None
    outdir: Path = Path(".")


def _seconds(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return text or "0"


def _format_args(options: DownloadOptions) -> list[str]:
    target = options.to or "mp4"
    if target in _AUDIO_CODEC:
        codec = _AUDIO_CODEC[target]
        return [
            "-f",
            f"ba[acodec^={codec}]/ba/b",
            "-x",
            "--audio-format",
            _AUDIO_FORMAT.get(target, target),
        ]

    height = options.max_height
    if target == "gif":
        height = _GIF_HEIGHT if height is None else min(height, _GIF_HEIGHT)

    args: list[str] = []
    sort: list[str] = []
    if options.best:
        args += ["-f", "bv*+ba/b"]
    elif target in ("mp4", "gif"):
        args += ["-t", "mp4"]
    elif target == "mov":
        sort += _COMPATIBLE_SORT
    if height is not None:
        # yt-dlp ranks earlier sort fields first, so the height comes first.
        sort.insert(0, f"res:{height}")
    if sort:
        args += ["-S", ",".join(sort)]

    container = None
    if options.best:
        container = options.to if options.to in VIDEO_TARGETS else None
    elif target in ("mov", "mkv", "webm"):
        container = target
    if container is not None:
        args += ["--merge-output-format", container, "--remux-video", container]
    return args


def build_command(
    tool: YtDlp, url: str, options: DownloadOptions, *, ffmpeg_dir: Path | None
) -> list[str]:
    """The yt-dlp command that downloads ``url`` with ``options``."""
    target = options.to or "mp4"
    command = [*tool.command]
    command += [
        "--encoding",
        "utf-8",
        "--newline",
        "--progress",
        "--no-colors",
        "--no-abort-on-error",
        "--yes-playlist" if options.playlist else "--no-playlist",
    ]
    for runtime in JS_RUNTIMES:
        command += ["--js-runtimes", runtime]
    if ffmpeg_dir is not None:
        command += ["--ffmpeg-location", str(ffmpeg_dir)]

    command += _format_args(options)

    if options.start is not None or options.end is not None:
        start = _seconds(options.start or 0.0)
        end = "inf" if options.end is None else _seconds(options.end)
        command += ["--download-sections", f"*{start}-{end}", "--force-keyframes-at-cuts"]
    if options.subs:
        command += ["--write-subs", "--sub-langs", options.subs, "--embed-subs"]
    if options.metadata:
        command += ["--embed-metadata", "--embed-chapters"]
        if target in _COVER_TARGETS:
            command += ["--embed-thumbnail"]
    if options.cookies_from_browser:
        command += ["--cookies-from-browser", options.cookies_from_browser]
    if options.overwrite:
        command += ["--force-overwrites"]

    if options.output is not None:
        template = str(options.output)
    else:
        template = os.path.join(str(options.outdir), _TEMPLATE)
    command += [
        "--progress-template",
        _PROGRESS_TEMPLATE,
        "--print",
        _FILE_PRINT,
        "-o",
        template,
        "--",
        url,
    ]
    return command


def _captions_base(tool: YtDlp, cookies_from_browser: str | None) -> list[str]:
    command = [*tool.command, "--encoding", "utf-8", "--no-colors", "--skip-download"]
    for runtime in JS_RUNTIMES:
        command += ["--js-runtimes", runtime]
    if cookies_from_browser:
        command += ["--cookies-from-browser", cookies_from_browser]
    return command


def build_info_command(
    tool: YtDlp, url: str, *, cookies_from_browser: str | None = None
) -> list[str]:
    """The yt-dlp command that prints what it knows about ``url`` as JSON.

    ``-J`` writes no files; without the ``--write`` options some sites'
    captions are not looked up. A playlist is listed, not read item by item.
    """
    return [
        *_captions_base(tool, cookies_from_browser),
        "-J",
        "--flat-playlist",
        "--no-playlist",
        "--write-subs",
        "--write-auto-subs",
        "--",
        url,
    ]


def build_captions_command(
    tool: YtDlp,
    track: Track,
    info_file: Path,
    folder: Path,
    *,
    cookies_from_browser: str | None = None,
) -> list[str]:
    """The yt-dlp command that writes ``track`` into ``folder``, from saved JSON."""
    template = os.path.join(str(folder).replace("%", "%%"), "captions.%(ext)s")
    return [
        *_captions_base(tool, cookies_from_browser),
        "--load-info-json",
        str(info_file),
        "--write-auto-subs" if track.automatic else "--write-subs",
        # Each language is a regular expression to yt-dlp.
        "--sub-langs",
        re.escape(track.key),
        "--sub-format",
        track.ext,
        "-o",
        template,
    ]


# --- reading the output ----------------------------------------------------------------------


@dataclass(frozen=True)
class ProgressEvent:
    status: str
    downloaded: int | None
    total: int | None
    speed: float | None
    eta: float | None


@dataclass(frozen=True)
class FileEvent:
    path: Path


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def _whole(text: str) -> int | None:
    value = _number(text)
    return None if value is None else int(value)


def parse_line(line: str) -> ProgressEvent | FileEvent | None:
    """Read one stdout line of yt-dlp; ``None`` for anything that is not a marker."""
    line = line.rstrip("\r\n")
    if line.startswith(_FILE):
        path = line[len(_FILE) :]
        return FileEvent(Path(path)) if path else None
    if line.startswith(_PROGRESS):
        fields = line[len(_PROGRESS) :].split()
        if len(fields) != 6:
            return None
        status, downloaded, total, estimate, speed, eta = fields
        exact = _whole(total)
        return ProgressEvent(
            status=status,
            downloaded=_whole(downloaded),
            total=exact if exact is not None else _whole(estimate),
            speed=_number(speed),
            eta=_whole(eta),
        )
    return None


def _errors(lines: Iterable[str]) -> list[str]:
    found = []
    for line in lines:
        line = line.rstrip("\r\n")
        if line.startswith("ERROR: "):
            found.append(line[len("ERROR: ") :])
    return found


def error_message(stderr_lines: Iterable[str]) -> str | None:
    """The last ``ERROR:`` line without its prefix, or ``None``."""
    found = _errors(stderr_lines)
    return found[-1] if found else None


# --- running ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    url: str
    written: tuple[Path, ...]
    skipped: tuple[Path, ...]
    errors: tuple[str, ...]
    returncode: int


def _stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def run(
    command: Sequence[str],
    url: str,
    *,
    on_progress: Callable[[ProgressEvent], None] | None = None,
) -> Outcome:
    """Run one yt-dlp ``command`` for ``url`` and say what it wrote."""
    # Files last written before this moment were there already. One second of
    # slack covers file systems that store coarse times.
    started = time.time() - 1.0
    try:
        process = subprocess.Popen(
            list(command), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
    except OSError as error:
        raise YtDlpError(f"could not run yt-dlp ({error}).") from error

    stderr_lines: list[str] = []

    def drain() -> None:
        assert process.stderr is not None
        for raw in process.stderr:
            stderr_lines.append(raw.decode("utf-8", errors="replace"))

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()

    files: list[Path] = []
    try:
        assert process.stdout is not None
        for raw in process.stdout:
            event = parse_line(raw.decode("utf-8", errors="replace"))
            if isinstance(event, FileEvent):
                if event.path not in files:
                    files.append(event.path)
            elif isinstance(event, ProgressEvent) and on_progress is not None:
                on_progress(event)
        returncode = process.wait()
    except BaseException:
        _stop(process)
        raise
    finally:
        reader.join(timeout=5)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()

    written: list[Path] = []
    skipped: list[Path] = []
    for path in files:
        try:
            fresh = path.stat().st_mtime >= started
        except OSError:
            continue
        (written if fresh else skipped).append(path)

    errors = _errors(stderr_lines)
    if not errors and not written and not skipped:
        if returncode == 0:
            errors = ["yt-dlp wrote no file"]
        else:
            errors = [f"yt-dlp failed (exit code {returncode})"]
    return Outcome(url, tuple(written), tuple(skipped), tuple(errors), returncode)


def _capture(command: Sequence[str]) -> bytes:
    """What ``command`` prints on stdout; its last error becomes a ``YtDlpError``."""
    try:
        completed = subprocess.run(
            list(command), stdin=subprocess.DEVNULL, capture_output=True, check=False
        )
    except OSError as error:
        raise YtDlpError(f"could not run yt-dlp ({error}).") from error
    if completed.returncode != 0:
        lines = completed.stderr.decode("utf-8", errors="replace").splitlines()
        raise YtDlpError(
            error_message(lines) or f"yt-dlp failed (exit code {completed.returncode})"
        )
    return completed.stdout


def read_info(tool: YtDlp, url: str, *, cookies_from_browser: str | None = None) -> dict[str, Any]:
    """What yt-dlp knows about ``url``, captions included; downloads nothing."""
    import json

    printed = _capture(build_info_command(tool, url, cookies_from_browser=cookies_from_browser))
    try:
        info = json.loads(printed.decode("utf-8", errors="replace"))
    except ValueError:
        info = None
    if not isinstance(info, dict):
        raise YtDlpError("yt-dlp gave no information about the video")
    return info


def fetch_captions(
    tool: YtDlp,
    info: Mapping[str, Any],
    track: Track,
    *,
    cookies_from_browser: str | None = None,
) -> bytes:
    """The caption file of ``track``, one of the tracks in ``info``."""
    import json
    import tempfile

    with tempfile.TemporaryDirectory(prefix="jzr-captions-") as temporary:
        info_file = Path(temporary, "info.json")
        info_file.write_text(json.dumps(info), encoding="utf-8")
        folder = Path(temporary, "out")
        folder.mkdir()
        _capture(
            build_captions_command(
                tool, track, info_file, folder, cookies_from_browser=cookies_from_browser
            )
        )
        written = sorted(folder.iterdir())
        if not written:
            raise YtDlpError("yt-dlp wrote no captions")
        return written[0].read_bytes()
