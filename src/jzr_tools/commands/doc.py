"""Office document CLI commands.

* ``jzr doc convert [SOURCES] --to FORMAT`` writes Word, PowerPoint and
  OpenDocument files as PDF or as another format of their kind.

LibreOffice does the work. The code that checks the files and runs it is
imported inside the command, so ``jzr doc -h`` stays fast.
"""

from __future__ import annotations

from collections import Counter
import os
from pathlib import Path

import click

from jzr_tools.commands._batch import batch_options, check_output, compile_pattern, summarize
from jzr_tools.core.media import with_written_size
from jzr_tools.terminal import echo_done, echo_fail, echo_note, echo_planned, echo_skip

# The same list as ``core.office.FORMATS`` (a test keeps them equal); kept
# here so that help and usage errors do not load the code that reads files.
FORMATS = ("pdf", "docx", "doc", "odt", "rtf", "pptx", "ppt", "odp")


@click.group()
def app() -> None:
    """Convert Word, PowerPoint and OpenDocument files."""


def _same_file(first: Path, second: Path) -> bool:
    try:
        return first.samefile(second)
    except OSError:
        return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


@app.command()
@batch_options(
    click.option(
        "-t",
        "--to",
        "to",
        type=click.Choice(FORMATS, case_sensitive=False),
        default=None,
        help="Target format. Taken from --output when left out.",
    ),
    click.option(
        "--pdfa",
        is_flag=True,
        help="With PDF output, write PDF/A-2b, for archives and portals that ask for it.",
    ),
)
def convert(
    sources: tuple[Path, ...],
    directory: Path | None,
    pattern: str | None,
    recursive: bool,
    output: Path | None,
    outdir: Path | None,
    to: str | None,
    pdfa: bool,
    overwrite: bool,
    dry_run: bool,
) -> None:
    """Convert Word, PowerPoint and OpenDocument files to PDF or to each other.

    Word files (.docx, .doc, .odt, .rtf) become pdf, docx, doc, odt or rtf;
    slides (.pptx, .ppt, .odp, .ppsx, .pps) become pdf, pptx, ppt or odp, one
    slide per PDF page. List SOURCES, or leave them out to convert every file
    in --dir that can become the target format and is not in it already.
    Each result is written beside its source unless -o or --outdir says
    otherwise.

    The work is done by the LibreOffice installed on this machine, run with
    settings of its own, so a LibreOffice you have open is left alone and
    macros stay off. Spreadsheets and password-protected files are refused,
    and fonts that are not installed are replaced, which can move line
    breaks.
    """
    regex = compile_pattern(pattern)
    check_output(output, sources=sources, outdir=outdir)
    named = output.suffix.lower().lstrip(".") if output is not None else ""
    if to is not None:
        to = to.lower()
        if output is not None and named != to:
            raise click.UsageError(f"--output {output} does not end in .{to}.")
    elif output is None:
        raise click.UsageError("Missing option '-t' / '--to' (or name the file with -o).")
    elif named in FORMATS:
        to = named
    else:
        raise click.UsageError(f"--output {output} does not end in a format this command writes.")
    if pdfa and to != "pdf":
        raise click.UsageError("--pdfa only applies to PDF output.")
    if sources and (directory is not None or recursive):
        raise click.UsageError("--dir and --recursive only apply when no SOURCES are listed.")

    from jzr_tools.core import office
    from jzr_tools.core.batch import find_sources, plan_targets

    if sources:
        selected = list(sources)
        if regex is not None:
            selected = [path for path in selected if regex.search(path.name) is not None]
        root = None
    else:
        root = directory if directory is not None else Path(".")
        selected = find_sources(
            root, extensions=office.scan_extensions(to), pattern=regex, recursive=recursive
        )

    if not selected:
        click.echo("No matching files.", err=True)
        raise click.exceptions.Exit(1)

    # Before any file is looked at: without LibreOffice nothing here can be
    # done, and a dry run that said otherwise would promise too much.
    from jzr_tools.core import soffice

    try:
        tool = soffice.locate()
    except soffice.SofficeError as error:
        click.echo(str(error), err=True)
        raise click.exceptions.Exit(1) from error

    if output is not None:
        targets = [output]
    else:
        targets = plan_targets(selected, to, outdir=outdir, root=root)

    counts: Counter[str] = Counter()

    def fail(source: Path, reason: object) -> None:
        echo_fail(source, reason)
        counts["failed"] += 1

    def skip(source: Path, reason: str) -> None:
        echo_skip(source, reason)
        counts["skipped"] += 1

    with soffice.Session(tool) as session:
        for source, target in zip(selected, targets):
            if not source.is_file():
                fail(source, "file not found")
                continue
            try:
                family = office.check(source)
            except office.OfficeError as error:
                fail(source, error)
                continue
            except OSError as error:
                fail(source, error.strerror or error)
                continue
            refusal = office.cannot_save(family, to)
            if refusal is not None:
                fail(source, refusal)
                continue
            if _same_file(source, target):
                skip(source, "source is the target")
                continue
            if target.exists() and not overwrite:
                skip(source, "target exists (use --overwrite)")
                continue
            if dry_run:
                echo_planned(source, target)
                counts["planned"] += 1
                continue
            try:
                pages = session.convert(source, target, family, to=to, pdfa=pdfa)
            except soffice.SofficeError as error:
                fail(source, error)
                continue
            except OSError as error:
                fail(source, error.strerror or error)
                continue
            detail = "" if pages is None else f"{pages} page" if pages == 1 else f"{pages} pages"
            echo_done(source, target, with_written_size(detail, target))
            counts["converted"] += 1

    if dry_run:
        echo_note(f"LibreOffice: {tool.path}")
    summarize(counts)
