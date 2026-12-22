"""``jzr download``: video or audio from YouTube and other sites, through yt-dlp.

The Click layer only: yt-dlp is found, run and read in ``core.ytdlp``, and
jzr's own copy is installed and updated by ``core.ytdlp_install``. Both are
imported inside the command, so ``jzr download --help`` stays cheap.
"""

from __future__ import annotations

from collections import Counter
import os
from pathlib import Path
import shutil
from typing import TYPE_CHECKING

import click

from jzr_tools.commands._trim import _time
from jzr_tools.terminal import (
    ProgressRow,
    address_label,
    echo_done,
    echo_fail,
    echo_note,
    echo_skip,
    echo_status,
)

if TYPE_CHECKING:
    from jzr_tools.core.batch import ConversionResult
    from jzr_tools.core.ffmpeg import Tools
    from jzr_tools.core.ytdlp import DownloadOptions, Outcome, ProgressEvent, YtDlp

# Kept here as well as in core.ytdlp so `--help` imports nothing more.
_TARGETS = ("mp4", "mov", "mkv", "webm", "mp3", "m4a", "opus", "ogg", "flac", "wav", "gif")
_AUDIO = frozenset({"mp3", "m4a", "opus", "ogg", "flac", "wav"})
_JS_NOTE = (
    "note: no JavaScript runtime found (deno, node, bun or quickjs); "
    "YouTube downloads may fail. Install deno: https://deno.com"
)


def _height(ctx: click.Context, param: click.Parameter, value: str | None) -> int | None:
    if value is None:
        return None
    text = value.strip().lower().removesuffix("p")
    if not text.isdigit() or int(text) < 1:
        raise click.BadParameter(
            f"{value!r} is not a height such as 720 or 720p.", ctx=ctx, param=param
        )
    return int(text)


def _target(ctx: click.Context, param: click.Parameter, value: str | None) -> str | None:
    if value is None:
        return None
    extension = value.strip().lstrip(".").lower()
    if extension not in _TARGETS:
        raise click.BadParameter(
            f"Unsupported format: {value}. Choose from {', '.join(_TARGETS)}.", ctx=ctx, param=param
        )
    return extension


def _check_options(
    *,
    urls: tuple[str, ...],
    to: str | None,
    output: Path | None,
    outdir: Path | None,
    playlist: bool,
    width: int | None,
    fps: float | None,
    subs: str | None,
    start: float | None,
    end: float | None,
) -> str | None:
    """Raise a usage error for options that do not fit; return the target format."""
    if output is not None:
        if len(urls) > 1:
            raise click.UsageError("-o/--output names one file; give one URL with it.")
        if outdir is not None:
            raise click.UsageError("-o/--output and --outdir cannot be used together.")
        if playlist:
            raise click.UsageError("-o/--output names one file; it cannot be used with --playlist.")
        named = output.suffix.lstrip(".").lower()
        if named not in _TARGETS:
            raise click.UsageError(
                f"--output {output} must end in one of: {', '.join('.' + t for t in _TARGETS)}."
            )
        if to is not None and to != named:
            raise click.UsageError(f"--output {output} is a .{named} file, but --to asks for {to}.")
        to = named
    if to != "gif":
        for name, value in (("--width", width), ("--fps", fps)):
            if value is not None:
                raise click.UsageError(f"{name} only applies with --to gif.")
    if subs is not None and to in _AUDIO:
        raise click.UsageError(f"--subs needs a video format; {to} holds no subtitles.")
    if start is not None and end is not None and end <= start:
        raise click.UsageError("--end must come after --start.")
    return to


# --- yt-dlp itself ---------------------------------------------------------------------


def _interactive() -> bool:
    from jzr_tools.commands import _batch

    return _batch._interactive()


def install_ytdlp(*, assume_yes: bool, offer: bool = False) -> bool:
    """Ask, download and install jzr's yt-dlp; return whether it is in place."""
    return ask_ytdlp(assume_yes=assume_yes, offer=offer) == "installed"


def ask_ytdlp(*, assume_yes: bool = False, offer: bool = False, lead: str | None = None) -> str:
    """Ask, download and install; return "installed", "declined" or "failed".

    ``lead`` starts the question with why it is asked. ``offer`` is for ``jzr download`` finding none: messages go to stderr and a
    "no" prints nothing, leaving the caller to say what is missing.
    """
    import platform

    from jzr_tools.commands.ffmpeg import _ProgressLine
    from jzr_tools.core import ytdlp_install
    from jzr_tools.core.media import format_size

    asset = ytdlp_install.pick_asset(platform.system(), platform.machine(), _libc())
    destination = ytdlp_install.install_dir()
    try:
        release = ytdlp_install.resolve(asset, fetch=ytdlp_install.urlopen_fetch)
        current = ytdlp_install.installed()
        if (
            current is not None
            and current.version == release.version
            and current.asset == asset.name
        ):
            click.echo(f"yt-dlp {release.version} is up to date ({current.path}).", err=offer)
            return "installed"

        if not assume_yes:
            if not _interactive():
                click.echo(
                    f"Not downloading yt-dlp {release.version} without asking; "
                    "run it on a terminal, or add --yes.",
                    err=True,
                )
                return "failed"
            size = (
                format_size(release.archive.size)
                if release.archive.size is not None
                else "size unknown"
            )
            question = (
                f"{lead} Download jzr's own ({size})?"
                if lead
                else f"Download yt-dlp {release.version} ({size}) from {ytdlp_install.HOST} "
                f"into {destination}?"
            )
            if not click.confirm(question, default=True, err=True):
                if not offer:
                    click.echo("Nothing was installed.", err=True)
                return "declined"

        progress = _ProgressLine()
        try:
            ytdlp_install.install(
                release, asset, fetch=ytdlp_install.urlopen_fetch, on_progress=progress
            )
        finally:
            progress.close()
    except ytdlp_install.InstallError as error:
        click.echo(str(error), err=True)
        return "failed"
    except click.Abort:
        click.echo("Nothing was installed.", err=True)
        return "failed"

    echo_status("ok", f"installed yt-dlp {release.version} into {destination}", err=offer)
    return "installed"


def _libc() -> str | None:
    import platform

    if platform.system() != "Linux":
        return None
    name, _ = platform.libc_ver()
    if name == "glibc":
        return "glibc"
    import glob

    return "musl" if glob.glob("/lib/ld-musl-*") else None


def _find_ytdlp() -> YtDlp:
    """yt-dlp for this run, offering to install it on a terminal."""
    from jzr_tools.core import ytdlp

    try:
        return ytdlp.locate()
    except ytdlp.YtDlpNotFoundError as error:
        missing = error
    except ytdlp.YtDlpError as error:
        click.echo(str(error), err=True)
        raise click.exceptions.Exit(1) from error

    if _interactive() and install_ytdlp(assume_yes=False, offer=True):
        try:
            return ytdlp.locate()
        except (ytdlp.YtDlpNotFoundError, ytdlp.YtDlpError) as error:
            missing = error
    click.echo(str(missing), err=True)
    raise click.exceptions.Exit(1) from missing


def _update_on_path(tool: YtDlp, version: str, *, force: bool) -> str:
    """Let a yt-dlp from PATH update itself when due; say so only when it did."""
    import datetime

    from jzr_tools.core import ytdlp

    now = datetime.datetime.now(datetime.timezone.utc)
    if not ytdlp.self_update_due(tool, now, force=force):
        return version
    progress = ProgressRow("yt-dlp")
    try:
        if progress.enabled:
            progress.show("looking for an update")
        ytdlp.self_update(tool)
        fresh = ytdlp.version(tool)
    except ytdlp.YtDlpError:
        return version
    finally:
        progress.clear()
    if fresh != version:
        click.echo(f"Updated yt-dlp {version} to {fresh}", err=True)
    return fresh


def _update(tool: YtDlp, version: str, *, force: bool) -> tuple[YtDlp, str]:
    """Update yt-dlp when a week has passed (or ``force``); keep it on failure.

    One named by ``JZR_YTDLP`` was picked on purpose and is left alone.
    """
    import datetime
    import platform

    from jzr_tools.commands.ffmpeg import _ProgressLine
    from jzr_tools.core import ytdlp, ytdlp_install

    if tool.origin == "PATH":
        return tool, _update_on_path(tool, version, force=force)
    copy = ytdlp_install.installed()
    if tool.origin != "jzr" or copy is None:
        return tool, version
    now = datetime.datetime.now(datetime.timezone.utc)
    if not force and not ytdlp_install.due_for_check(copy, now):
        return tool, version

    asset = ytdlp_install.pick_asset(platform.system(), platform.machine(), _libc())
    try:
        release = ytdlp_install.resolve(asset, fetch=ytdlp_install.urlopen_fetch)
        if release.version == version:
            ytdlp_install.mark_checked(now)
            return tool, version
        click.echo(f"Updating yt-dlp {version} to {release.version}", err=True)
        progress = _ProgressLine()
        try:
            ytdlp_install.install(
                release, asset, fetch=ytdlp_install.urlopen_fetch, on_progress=progress
            )
        finally:
            progress.close()
    except (ytdlp_install.InstallError, OSError) as error:
        echo_note(f"could not update yt-dlp ({error}); using {version}")
        return tool, version

    try:
        fresh = ytdlp.locate()
        return fresh, ytdlp.version(fresh)
    except (ytdlp.YtDlpNotFoundError, ytdlp.YtDlpError):
        return tool, version


def ready_ytdlp(*, update: bool) -> YtDlp:
    """yt-dlp for this run, updated when due (with ``update``), or exit 1 with the reason."""
    from jzr_tools.core import config, ytdlp

    tool = _find_ytdlp()
    try:
        version = ytdlp.version(tool)
    except ytdlp.YtDlpError as error:
        click.echo(str(error), err=True)
        raise click.exceptions.Exit(1) from error
    if update and config.get("updates.yt-dlp"):
        tool, version = _update(tool, version, force=ytdlp.too_old(version))
    if ytdlp.too_old(version):
        fresh = _replace_too_old(tool, version)
        if fresh is not None:
            return fresh
        remedy = "Run: jzr ytdlp install"
        if config.get("tools.yt-dlp") == "system":
            remedy = "Update it, or use jzr's own: jzr config unset tools.yt-dlp"
        click.echo(
            f"yt-dlp {version} at {tool.path} is too old (jzr needs {ytdlp.MIN_VERSION} "
            f"or newer). {remedy}",
            err=True,
        )
        raise click.exceptions.Exit(1)
    return tool


def _replace_too_old(tool: YtDlp, version: str) -> YtDlp | None:
    """Offer jzr's own yt-dlp for one from PATH that is too old; return it once installed."""
    from jzr_tools.commands._batch import keep_system_tool
    from jzr_tools.core import config, ytdlp

    if tool.origin != "PATH" or config.get("tools.yt-dlp") != "auto" or not _interactive():
        return None
    outcome = ask_ytdlp(offer=True, lead=f"Your yt-dlp {version} is too old.")
    if outcome == "declined":
        keep_system_tool("tools.yt-dlp", "yt-dlp")
    if outcome != "installed":
        return None
    try:
        fresh = ytdlp.locate()
        return None if ytdlp.too_old(ytdlp.version(fresh)) else fresh
    except (ytdlp.YtDlpNotFoundError, ytdlp.YtDlpError):
        return None


# --- progress and results ---------------------------------------------------------------


class _DownloadProgress(ProgressRow):
    """One updating line on stderr while yt-dlp downloads, on a terminal only."""

    def __init__(self, url: str) -> None:
        # The address is on screen in the command already: name it by its site and id.
        short = address_label(url)
        super().__init__(" ".join(part for part in short if part) if short else url)

    def __call__(self, event: ProgressEvent) -> None:
        from jzr_tools.core.media import format_size, format_time

        parts: list[str] = []
        fraction = None
        if event.downloaded is not None and event.total:
            fraction = min(event.downloaded / event.total, 1)
            parts.append(f"{fraction:4.0%}")
            parts.append(f"{format_size(event.downloaded)} of {format_size(event.total)}")
        elif event.downloaded is not None:
            parts.append(format_size(event.downloaded))
        if event.speed:
            parts.append(f"{format_size(int(event.speed))}/s")
        if event.eta is not None and event.status == "downloading":
            parts.append(f"{format_time(event.eta)} left")
        self.show("  ".join(parts) or event.status, fraction)


def _written(url: str, path: Path) -> None:
    from jzr_tools.core.media import with_written_size

    echo_done(url, path, with_written_size("", path))


def _report(outcome: Outcome, counts: Counter[str]) -> None:
    for path in outcome.written:
        _written(outcome.url, path)
        counts["downloaded"] += 1
    for path in outcome.skipped:
        echo_skip(outcome.url, f"{path} exists (use --overwrite)")
        counts["skipped"] += 1
    for message in outcome.errors:
        echo_fail(outcome.url, message)
        counts["failed"] += 1


def _run_one(tool: YtDlp, url: str, options: DownloadOptions, ffmpeg_dir: Path) -> Outcome:
    from jzr_tools.core import ytdlp

    command = ytdlp.build_command(tool, url, options, ffmpeg_dir=ffmpeg_dir)
    progress = _DownloadProgress(url)
    try:
        return ytdlp.run(command, url, on_progress=progress if progress.enabled else None)
    finally:
        progress.clear()


def _gif_one(
    tool: YtDlp,
    url: str,
    options: DownloadOptions,
    *,
    tools: Tools,
    width: int | None,
    fps: float | None,
    counts: Counter[str],
) -> Tools:
    """Download ``url`` as an MP4 into a temporary folder, then make the GIF beside it.

    Returns the ffmpeg tools for the next address.
    """
    import dataclasses
    import tempfile

    from jzr_tools.commands._batch import offer_encoder
    from jzr_tools.commands._media import ProgressLine
    from jzr_tools.core import gif as gifs
    from jzr_tools.core import trim
    from jzr_tools.core.ytdlp import YtDlpError

    folder = options.output.parent if options.output is not None else options.outdir
    folder.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".jzr-download-", dir=folder))
    try:
        fetched = dataclasses.replace(options, output=None, outdir=temporary)
        try:
            outcome = _run_one(tool, url, fetched, Path(tools.ffmpeg.path).parent)
        except YtDlpError as error:
            echo_fail(url, error)
            counts["failed"] += 1
            return tools
        for message in outcome.errors:
            echo_fail(url, message)
            counts["failed"] += 1

        gif_options = gifs.GifOptions(
            **{k: v for k, v in (("width", width), ("fps", fps)) if v is not None}
        )

        def plan(info: object, _keyframe: float | None) -> trim.TrimPlan:
            return gifs.plan_gif(info, trim.TrimRange(), gif_options)

        for source in (*outcome.written, *outcome.skipped):
            if options.output is not None:
                target = options.output
            else:
                relative = source.relative_to(temporary)
                target = options.outdir / relative.with_suffix(".gif")
                target.parent.mkdir(parents=True, exist_ok=True)
            # Reported as a full path, like the files yt-dlp writes itself.
            target = Path(os.path.abspath(target))
            if target.exists() and not options.overwrite:
                echo_skip(url, f"{target} exists (use --overwrite)")
                counts["skipped"] += 1
                continue

            def run(tools: Tools, source: Path = source, target: Path = target) -> ConversionResult:
                progress = ProgressLine(target.name)
                try:
                    return trim.trim_file(
                        source,
                        target,
                        tools=tools,
                        plan=plan,
                        overwrite=True,
                        on_progress=progress if progress.enabled else None,
                    )
                finally:
                    progress.clear()

            result, tools = offer_encoder(tools, run)
            if result.status == "failed":
                echo_fail(url, result.detail)
                counts["failed"] += 1
            else:
                _written(url, target)
                counts["downloaded"] += 1
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    return tools


# --- the command ------------------------------------------------------------------------


@click.command(name="download")
@click.argument("urls", nargs=-1, required=True, metavar="URL...")
@click.option(
    "--to",
    "to",
    default=None,
    metavar="FORMAT",
    callback=_target,
    help="mp4 (default), mov, mkv, webm, mp3, m4a, opus, ogg, flac, wav or gif.",
)
@click.option(
    "--best", is_flag=True, help="Highest resolution in any codec, not plays-everywhere MP4."
)
@click.option(
    "--max-height",
    default=None,
    metavar="N",
    callback=_height,
    help="No video taller than N (720 or 720p).",
)
@click.option(
    "--start", default=None, metavar="TIME", callback=_time, help="Download from this time on."
)
@click.option(
    "--end", default=None, metavar="TIME", callback=_time, help="Download up to this time."
)
@click.option(
    "--playlist", is_flag=True, help="Download the whole playlist a video URL belongs to."
)
@click.option(
    "--subs", default=None, metavar="LANGS", help="Embed these subtitles: en, en,de or all."
)
@click.option("--no-metadata", is_flag=True, help="Do not embed title, chapters and thumbnail.")
@click.option(
    "--cookies-from-browser",
    default=None,
    metavar="BROWSER",
    help="Use this browser's cookies (chrome, firefox, edge...) for sign-in or age checks.",
)
@click.option(
    "--width",
    type=click.IntRange(min=2),
    default=None,
    metavar="N",
    help="GIF only: widest it may be.  [default: 480]",
)
@click.option(
    "--fps",
    type=click.FloatRange(min=0, min_open=True),
    default=None,
    metavar="N",
    help="GIF only: highest frame rate.  [default: 15]",
)
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    metavar="FILE",
    help="Name the file (one URL).",
)
@click.option(
    "--outdir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    metavar="DIR",
    help="Folder to download into.  [default: current folder]",
)
@click.option("--overwrite", is_flag=True, help="Download again and replace an existing file.")
@click.option("--no-update", is_flag=True, help="Do not update yt-dlp this run.")
@click.option("--dry-run", is_flag=True, help="Print the yt-dlp command and download nothing.")
def download_command(
    urls: tuple[str, ...],
    to: str | None,
    best: bool,
    max_height: int | None,
    start: float | None,
    end: float | None,
    playlist: bool,
    subs: str | None,
    no_metadata: bool,
    cookies_from_browser: str | None,
    width: int | None,
    fps: float | None,
    output: Path | None,
    outdir: Path | None,
    overwrite: bool,
    no_update: bool,
    dry_run: bool,
) -> None:
    """Download video or audio from YouTube and other sites (yt-dlp).

    By default each URL becomes an MP4 with H.264 video and AAC audio, which
    plays everywhere; --best takes the highest resolution in any codec.
    --to picks another format: a video container, an audio format (the
    audio is extracted) or gif (jzr makes it from the download). Files are
    named "<title> [<id>].<ext>"; playlist items go into a folder named
    after the playlist. An existing file is skipped unless --overwrite.

    yt-dlp comes from JZR_YTDLP, jzr's own copy (`jzr ytdlp install`) or
    PATH; the last two are updated about once a week. ffmpeg is found as
    for the video commands.
    """
    from jzr_tools.commands._batch import require_tools, summarize
    from jzr_tools.core import ffmpeg, ytdlp

    to = _check_options(
        urls=urls,
        to=to,
        output=output,
        outdir=outdir,
        playlist=playlist,
        width=width,
        fps=fps,
        subs=subs,
        start=start,
        end=end,
    )
    if max_height is not None and to in _AUDIO:
        echo_note(f"--max-height has no effect on {to} audio.")
        max_height = None

    options = ytdlp.DownloadOptions(
        to=to,
        best=best,
        max_height=max_height,
        start=start,
        end=end,
        playlist=playlist,
        subs=subs,
        metadata=not no_metadata,
        cookies_from_browser=cookies_from_browser,
        overwrite=overwrite,
        output=output,
        outdir=outdir if outdir is not None else Path("."),
    )

    tools = ffmpeg.Tools(*require_tools("ffmpeg", "ffprobe"))
    ffmpeg_dir = Path(tools.ffmpeg.path).parent

    tool = ready_ytdlp(update=not dry_run and not no_update)

    if dry_run:
        import shlex

        for url in urls:
            click.echo(shlex.join(ytdlp.build_command(tool, url, options, ffmpeg_dir=ffmpeg_dir)))
            if to == "gif":
                click.echo("then: jzr makes the GIF from the download")
        return

    if not ytdlp.found_js_runtimes():
        click.echo(_JS_NOTE, err=True)
    if outdir is not None:
        outdir.mkdir(parents=True, exist_ok=True)

    counts: Counter[str] = Counter()
    for url in urls:
        if to == "gif":
            tools = _gif_one(
                tool,
                url,
                options,
                tools=tools,
                width=width,
                fps=fps,
                counts=counts,
            )
            continue
        try:
            outcome = _run_one(tool, url, options, ffmpeg_dir)
        except ytdlp.YtDlpError as error:
            echo_fail(url, error)
            counts["failed"] += 1
            continue
        _report(outcome, counts)

    summarize(counts)
