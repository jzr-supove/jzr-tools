"""Click pieces shared by ``jzr video`` and ``jzr audio``.

The media modules are imported inside the commands, so listing a group's
commands or asking for help starts nothing and imports little.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import click

from jzr_tools.terminal import KeyValueReport, ProgressRow, echo_cards, echo_fail, echo_table

if TYPE_CHECKING:
    from jzr_tools.core.ffmpeg import Progress


def info_command(*, tags: bool, help_text: str) -> click.Command:
    """Build the ``info`` command; ``tags`` adds the tag rows (audio)."""

    @click.command(name="info", help=help_text)
    @click.argument(
        "files",
        nargs=-1,
        required=True,
        type=click.Path(exists=True, dir_okay=False, path_type=Path),
    )
    @click.option("--json", "as_json", is_flag=True, help="Print one JSON array.")
    def command(files: tuple[Path, ...], as_json: bool) -> None:
        from jzr_tools.commands._batch import require_tools
        from jzr_tools.core import ffmpeg, media

        (tool,) = require_tools("ffprobe")

        documents: list[dict[str, object]] = []
        failed = False
        printed = False
        for path in files:
            try:
                info = ffmpeg.probe(path, tool)
            except media.MediaError as error:
                echo_fail(path, error)
                failed = True
                continue

            if as_json:
                documents.append(media.info_as_dict(info))
                continue

            rows = media.info_rows(info, tags=tags)
            echo_cards([(path, rows)], paths=True, gap_before=printed)
            printed = True

        if as_json:
            click.echo(json.dumps(documents, indent=2, ensure_ascii=False))
        if failed:
            raise click.exceptions.Exit(1)

    return command


def formats_command(*, targets: tuple[str, ...], video: bool, help_text: str) -> click.Command:
    """Build the ``formats`` command; ``video`` adds the video encoders."""

    @click.command(name="formats", help=help_text)
    def command() -> None:
        from jzr_tools.core import ffmpeg, media

        report = KeyValueReport("Video formats" if video else "Audio formats")
        report.row("targets", " ".join(targets))

        found: dict[str, ffmpeg.Tool] = {}
        for name in ("ffmpeg", "ffprobe"):
            try:
                tool = ffmpeg.locate_tool(name)
            except media.MissingToolError as error:
                report.row(name, "not found")
                click.echo(str(error), err=True)
                continue
            found[name] = tool
            report.row(name, f"{tool.path} ({ffmpeg.version(tool)}, from {tool.origin})")
        report.close()

        if "ffmpeg" not in found:
            return
        available = ffmpeg.encoders(found["ffmpeg"])
        tables = (media.VIDEO_ENCODERS, media.AUDIO_ENCODERS) if video else (media.AUDIO_ENCODERS,)
        rows = [
            [codec, encoder, "yes" if encoder in available else "missing"]
            for table in tables
            for codec, encoder in table.items()
        ]
        codec_width = max(len(codec) for codec, _, _ in rows)
        encoder_width = max(len(encoder) for _, encoder, _ in rows)
        plain = ["encoders:"] + [
            f"  {codec.ljust(codec_width)}  {encoder.ljust(encoder_width)}  {state}"
            for codec, encoder, state in rows
        ]
        echo_table("Encoders", ["Codec", "Encoder", "State"], rows, plain)

    return command


def resolve_source(path: Path, source_extension: str | None) -> Path:
    """Return the file a listed source refers to.

    With a known source format the extension may be left off (``song`` for
    ``song.wav``), and a file with another extension is a usage error.
    """
    if source_extension is None:
        if path.is_file():
            return path
        raise click.UsageError(f"File not found: {path}")

    if path.is_file() and path.suffix.lstrip(".").lower() == source_extension:
        return path
    # Append rather than replace the suffix, so dotted names stay intact.
    candidate = path.with_name(f"{path.name}.{source_extension}")
    if candidate.is_file():
        return candidate
    if path.is_file():
        raise click.UsageError(f"{path} is not a .{source_extension} file.")
    raise click.UsageError(f"File not found: {path} (also tried {candidate})")


class ProgressLine(ProgressRow):
    """One updating line on stderr while ffmpeg works, on a terminal only."""

    def __call__(self, progress: "Progress") -> None:
        from jzr_tools.core.media import format_time

        parts: list[str] = []
        if progress.fraction is not None:
            parts.append(f"{progress.fraction:4.0%}")
        if progress.speed:
            parts.append(f"{progress.speed:.1f}x")
            if progress.fraction:
                remaining = progress.seconds * (1 / progress.fraction - 1) / progress.speed
                parts.append(f"{format_time(remaining)} left")
        else:
            parts.append(format_time(progress.seconds))
        self.show("  ".join(parts), progress.fraction)
