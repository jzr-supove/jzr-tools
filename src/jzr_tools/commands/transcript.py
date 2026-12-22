"""``jzr transcript``: the words of a video, from its captions, through yt-dlp.

The Click layer only: ``core.ytdlp`` fetches the captions, ``core.captions``
chooses the track and turns it into text. Both are imported inside the command,
so ``jzr transcript --help`` stays cheap.
"""

from __future__ import annotations

from pathlib import Path
import re

import click

from jzr_tools.terminal import ProgressRow, address_label, echo_done, echo_fail, echo_note

_FORMATS = ("txt", "srt")
_LANG = re.compile(r"[A-Za-z][A-Za-z0-9]*(-[A-Za-z0-9]+)*")


def _lang(ctx: click.Context, param: click.Parameter, value: str | None) -> str | None:
    if value is not None and not _LANG.fullmatch(value):
        raise click.BadParameter(
            f"{value!r} is not a language code such as en or pt-BR.", ctx=ctx, param=param
        )
    return value


def _check_options(
    *, to: str | None, timestamps: bool, output: Path | None, overwrite: bool
) -> str:
    """Raise a usage error for options that do not fit; return the format."""
    if output is not None:
        named = output.suffix.lstrip(".").lower()
        if named not in _FORMATS:
            raise click.UsageError(f"--output {output} must end in .txt or .srt.")
        if to is not None and to != named:
            raise click.UsageError(f"--output {output} is a .{named} file, but --to asks for {to}.")
        to = named
    if timestamps and to == "srt":
        raise click.UsageError("--timestamps only applies to txt; srt always has times.")
    if output is None:
        if overwrite:
            raise click.UsageError("--overwrite needs -o/--output.")
    elif output.is_dir():
        raise click.UsageError(f"--output {output} is a folder; give a file name.")
    elif output.exists() and not overwrite:
        raise click.UsageError(f"{output} exists; add --overwrite to replace it.")
    return to or "txt"


def _write(path: Path, text: str) -> None:
    """Write ``text`` through a temporary name beside ``path``, then rename it."""
    import os
    import tempfile

    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(text.encode("utf-8"))
        os.replace(temporary, path)
    except OSError:
        Path(temporary).unlink(missing_ok=True)
        raise


@click.command(name="transcript")
@click.argument("url", metavar="URL")
@click.option(
    "--lang",
    default=None,
    metavar="LANG",
    callback=_lang,
    help="Captions in this language: en, pt-BR.  [default: the one spoken]",
)
@click.option("--timestamps", is_flag=True, help="One line per caption: [1:05] text.")
@click.option(
    "--to",
    type=click.Choice(_FORMATS, case_sensitive=False),
    default=None,
    help="Plain text or SRT subtitles.  [default: txt]",
)
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    metavar="FILE",
    help="Write to this .txt or .srt file instead of stdout.",
)
@click.option("--overwrite", is_flag=True, help="Replace an existing output file.")
@click.option(
    "--cookies-from-browser",
    default=None,
    metavar="BROWSER",
    help="Use this browser's cookies (chrome, firefox, edge...) for sign-in or age checks.",
)
@click.option("--no-update", is_flag=True, help="Do not update jzr's yt-dlp copy this run.")
def transcript_command(
    url: str,
    lang: str | None,
    timestamps: bool,
    to: str | None,
    output: Path | None,
    overwrite: bool,
    cookies_from_browser: str | None,
    no_update: bool,
) -> None:
    """Print the words of a video from its captions (yt-dlp).

    Works for YouTube and other sites, and downloads no video. The
    uploader's subtitles are used when there are any in the language, else
    the site's automatic captions, with a note on stderr. A video without
    captions fails: jzr does not recognise speech.
    """
    to = _check_options(to=to, timestamps=timestamps, output=output, overwrite=overwrite)

    from jzr_tools.commands.download import _JS_NOTE, ready_ytdlp
    from jzr_tools.core import captions, ytdlp

    tool = ready_ytdlp(update=not no_update)
    short = address_label(url)
    progress = ProgressRow(" ".join(part for part in short if part) if short else url)
    try:
        if progress.enabled:
            progress.show("getting captions")
        info = ytdlp.read_info(tool, url, cookies_from_browser=cookies_from_browser)
        choice = captions.choose(info, lang)
        data = ytdlp.fetch_captions(
            tool, info, choice.track, cookies_from_browser=cookies_from_browser
        )
        cues = captions.parse(data, choice.track.ext, automatic=choice.track.automatic)
    except (captions.CaptionError, ytdlp.YtDlpError) as error:
        progress.clear()
        echo_fail(url, error)
        if isinstance(error, ytdlp.YtDlpError) and not ytdlp.found_js_runtimes():
            click.echo(_JS_NOTE, err=True)
        raise click.exceptions.Exit(1) from error
    finally:
        progress.clear()

    for note in choice.notes:
        echo_note(note)
    if to == "srt":
        text = captions.to_srt(cues)
    elif timestamps:
        text = captions.to_timestamps(cues)
    else:
        text = captions.to_text(cues)

    if output is None:
        click.echo(text, nl=False)
        return
    try:
        _write(output, text)
    except OSError as error:
        echo_fail(url, f"cannot write {output}: {error.strerror or error}")
        raise click.exceptions.Exit(1) from error
    from jzr_tools.core.media import with_written_size

    echo_done(url, output, with_written_size("", output))
