"""How output looks: styled on a terminal, plain everywhere else.

A terminal gets symbols, colour, frames and short paths. A pipe, a file, an
AI agent's shell or the MCP server gets the plain lines jzr has always
printed, so scripts and agents read the same text whatever this module does.
``Terminal.detect`` makes that choice for one stream; the ``echo_*`` helpers
print one kind of line in whichever form the stream gets.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import astuple, dataclass
import os
from pathlib import Path
import shutil
import sys

import click

from jzr_tools.core.display import cut, display_width, pad
from jzr_tools.frame import ASCII, BAR_WIDTH, GAP, UNICODE, Painter, draw_frame, writable

MARKS = {"ok": "✓", "skip": "↷", "fail": "✗", "warn": "!", "info": "·"}
ASCII_MARKS = {"ok": "+", "skip": "-", "fail": "x", "warn": "!", "info": "*"}
ARROW, ASCII_ARROW = "→", "->"
SEPARATOR, ASCII_SEPARATOR = " · ", ", "

_MARK_STYLE: dict[str, dict[str, object]] = {
    "ok": {"fg": "green"},
    "skip": {"fg": "yellow"},
    "fail": {"fg": "red"},
    "warn": {"fg": "yellow"},
    "info": {"dim": True},
}
# Every character a styled line may use, to tell whether the stream can show them.
_SYMBOLS = "".join(astuple(UNICODE)) + "".join(MARKS.values()) + ARROW + SEPARATOR


# Columns the id of a web address may take in a result line before it is cut.
ADDRESS_ID_WIDTH = 24
# Hosts whose name is not the site people know.
_SITE_NAMES = {"youtu.be": "youtube"}
# Second-level labels under a country code (bbc.co.uk): the site is one label further left.
_SECOND_LEVEL = frozenset({"co", "com", "org", "net", "ac", "gov", "edu"})
# Query parameters that name the video or list itself.
_ID_PARAMETERS = ("v", "list")


def address_label(address: str) -> tuple[str, str] | None:
    """The site and id of a web address, or None when it is not one.

    ``https://youtube.com/shorts/ID?si=...`` gives ``("youtube", "ID")``; an
    address with no path gives its host and an empty id.
    """
    from urllib.parse import parse_qs, urlsplit

    try:
        parts = urlsplit(address)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host:
        return None
    for prefix in ("www.", "m."):
        host = host.removeprefix(prefix)
    query = parse_qs(parts.query)
    ident = next((query[name][0] for name in _ID_PARAMETERS if query.get(name)), "")
    if not ident:
        segments = [segment for segment in parts.path.split("/") if segment]
        ident = segments[-1] if segments else ""
    if not ident:
        return host, ""
    labels = host.split(".")
    if host in _SITE_NAMES:
        site = _SITE_NAMES[host]
    elif len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
        site = labels[-3]
    elif len(labels) >= 2:
        site = labels[-2]
    else:
        site = host
    return site, ident


def _is_set(name: str) -> bool:
    value = os.environ.get(name, "")
    return value not in ("", "0")


def _wants_plain() -> bool:
    """``JZR_PLAIN`` when it is set, else the ``output.plain`` setting."""
    if os.environ.get("JZR_PLAIN"):
        return _is_set("JZR_PLAIN")
    from jzr_tools.core import config

    return bool(config.get("output.plain"))


def _is_terminal(stream: object) -> bool:
    try:
        return bool(stream.isatty())  # type: ignore[attr-defined]
    except Exception:
        # A closed or odd stream is no terminal.
        return False


def _can_show(encoding: str) -> bool:
    try:
        _SYMBOLS.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


@dataclass(frozen=True)
class Terminal:
    """What one output stream can show, and the pieces drawn for it.

    ``styled`` turns on symbols, frames and short paths; ``color`` adds ANSI
    colour; ``ascii`` swaps the symbols for plain characters; ``width`` is
    the most columns a line may take (None: no limit). The pieces always
    draw the styled form: callers keep their plain lines for ``styled=False``.
    """

    styled: bool
    color: bool
    ascii: bool
    width: int | None

    @classmethod
    def detect(cls, *, err: bool = False) -> Terminal:
        """Decide for stdout, or stderr when ``err``.

        ``JZR_PLAIN`` or the ``output.plain`` setting turns styling off; a terminal or ``FORCE_COLOR`` turns
        it on, with colour unless ``NO_COLOR``; anything else is plain. A
        variable counts when it is neither empty nor ``0``.
        """
        stream = sys.stderr if err else sys.stdout
        ascii = not _can_show(getattr(stream, "encoding", None) or "ascii")
        terminal = _is_terminal(stream)
        if (terminal or _is_set("FORCE_COLOR")) and not _wants_plain():
            # One column is left free: writing in the last one and then
            # clearing to the end of the line erases it on some terminals.
            width = shutil.get_terminal_size().columns - 1 if terminal else None
            return cls(styled=True, color=not _is_set("NO_COLOR"), ascii=ascii, width=width)
        return cls(styled=False, color=False, ascii=ascii, width=None)

    # --- small parts ---------------------------------------------------------

    @property
    def painter(self) -> Painter:
        return Painter(self.color, ASCII if self.ascii else UNICODE)

    def _style(self, text: str, **style: object) -> str:
        return click.style(text, **style) if self.color and text else text

    def _dim(self, text: str) -> str:
        return self._style(text, dim=True)

    @property
    def _arrow(self) -> str:
        return ASCII_ARROW if self.ascii else ARROW

    def mark(self, kind: str) -> str:
        """The symbol for ``ok``, ``skip``, ``fail``, ``warn`` or ``info``."""
        symbol = (ASCII_MARKS if self.ascii else MARKS)[kind]
        return self._style(symbol, **_MARK_STYLE[kind])

    def path(self, path: str | os.PathLike[str]) -> str:
        """``path`` relative to the current folder when it is inside it.

        A web address is shown as its site and the id of what it names
        (``youtube d541xmiTkV0``): the whole address is already on screen in
        the command. Other addresses stay as they are.
        """
        if "://" in str(path):
            short = address_label(str(path))
            if short is None:
                return str(path)
            site, ident = short
            if not ident:
                return site
            glyphs = ASCII if self.ascii else UNICODE
            return f"{self._dim(site)} {cut(ident, ADDRESS_ID_WIDTH, glyphs.cut)}"
        given = Path(path)
        if not given.is_absolute():
            return str(given)
        here = os.getcwd()
        absolute = os.path.abspath(given)
        try:
            common = os.path.commonpath([os.path.normcase(absolute), os.path.normcase(here)])
        except ValueError:  # another drive
            return str(path)
        if common != os.path.normcase(here) or os.path.normcase(absolute) == common:
            return str(path)
        return os.path.relpath(absolute, here)

    def fit(self, line: str) -> str:
        """Cut ``line`` to the width, ending it with the cut marker."""
        if self.width is None or display_width(line) <= self.width:
            return line
        glyphs = ASCII if self.ascii else UNICODE
        return cut(line, self.width, glyphs.cut)

    # --- lines ---------------------------------------------------------------

    def result(
        self,
        kind: str,
        source: str | os.PathLike[str],
        target: str | os.PathLike[str] | None = None,
        detail: str = "",
    ) -> str:
        """One file's outcome: ``ok``, ``skip``, ``fail`` or ``plan``."""
        mark = self.mark("info" if kind == "plan" else kind)
        line = f"{mark} {self.path(source)}"
        if kind in ("ok", "plan") and target is not None:
            line += f" {self._dim(self._arrow)} {self.path(target)}"
        if detail and kind != "plan":
            shown = self._style(detail, fg="red") if kind == "fail" else self._dim(detail)
            line += f"  {shown}"
        return self.fit(line)

    def summary(self, counts: Mapping[str, int], note: str = "") -> str:
        """``2 converted · 1 failed (note)``, zero counts left out."""
        separator = ASCII_SEPARATOR if self.ascii else SEPARATOR
        parts = []
        for status, count in sorted(counts.items()):
            if not count:
                continue
            colour = "red" if status == "failed" else "yellow" if status == "skipped" else "green"
            parts.append(self._style(f"{count} {status}", fg=colour))
        line = separator.join(parts)
        if note:
            line = f"{line} {self._dim(f'({note})')}"
        return self.fit(line)

    def progress(self, fraction: float) -> str:
        """A 20-cell bar for work under way, filled to ``fraction`` (0 to 1)."""
        filled = min(BAR_WIDTH, max(0, round(fraction * BAR_WIDTH)))
        glyphs = ASCII if self.ascii else UNICODE
        bar = self._style(glyphs.bar_full * filled, fg="green") + self._dim(
            glyphs.bar_empty * (BAR_WIDTH - filled)
        )
        return f"{glyphs.bar_open}{bar}{glyphs.bar_close}"

    def status(self, kind: str, text: str) -> str:
        """A sentence with its mark: ``✓ installed ffmpeg``."""
        return self.fit(f"{self.mark(kind)} {text}")

    # --- blocks --------------------------------------------------------------

    def card(self, title: str, rows: Sequence[tuple[str, str]]) -> str:
        """``rows`` of key and value in one frame titled ``title``."""
        width = max((display_width(key) for key, _ in rows), default=0)
        lines = [f"{self._dim(pad(key, width))}{GAP}{value}" for key, value in rows]
        return draw_frame([(title, lines)], self.painter, self.width)

    def table(
        self,
        title: str,
        header: Sequence[str],
        rows: Sequence[Sequence[str]],
        *,
        numeric: frozenset[int] | set[int] = frozenset(),
    ) -> str:
        """A header and rows in one frame; ``numeric`` columns align right."""
        table = [list(header), *(list(row) for row in rows)]
        last = len(header) - 1
        widths = [max(display_width(line[column]) for line in table) for column in range(last)]

        def joined(line: list[str]) -> str:
            cells = [
                pad(line[column], widths[column], right=column in numeric) for column in range(last)
            ]
            return GAP.join([*cells, line[last]]).rstrip()

        lines = [self._dim(joined(table[0])), *(joined(line) for line in table[1:])]
        return draw_frame([(title, lines)], self.painter, self.width)


# --- printing ----------------------------------------------------------------


def _echo(text: str, term: Terminal, *, err: bool, nl: bool = True) -> None:
    if term.styled:
        text = writable(text, err=err)
    click.echo(text, err=err, nl=nl, color=True if term.color else None)


def echo_done(
    source: str | os.PathLike[str], target: str | os.PathLike[str], detail: str = ""
) -> None:
    """``source -> target (detail)`` for work done, on stdout."""
    term = Terminal.detect()
    if term.styled:
        _echo(term.result("ok", source, target, detail), term, err=False)
    else:
        note = f" ({detail})" if detail else ""
        click.echo(f"{source} -> {target}{note}")


def echo_planned(
    source: str | os.PathLike[str], target: str | os.PathLike[str], detail: str = ""
) -> None:
    """``source -> target (detail)`` for a dry run, on stdout."""
    term = Terminal.detect()
    if term.styled:
        line = term.result("plan", source, target)
        if detail:
            line = term.fit(f"{line}  {term._dim(detail)}")
        _echo(line, term, err=False)
    else:
        note = f" ({detail})" if detail else ""
        click.echo(f"{source} -> {target}{note}")


def echo_skip(subject: str | os.PathLike[str], detail: object) -> None:
    """``skip subject: detail`` on stderr."""
    term = Terminal.detect(err=True)
    if term.styled:
        _echo(term.result("skip", subject, detail=str(detail)), term, err=True)
    else:
        click.echo(f"skip {subject}: {detail}", err=True)


def echo_fail(subject: str | os.PathLike[str], detail: object) -> None:
    """``fail subject: detail`` on stderr."""
    term = Terminal.detect(err=True)
    if term.styled:
        _echo(term.result("fail", subject, detail=str(detail)), term, err=True)
    else:
        click.echo(f"fail {subject}: {detail}", err=True)


def echo_result(
    kind: str,
    source: str | os.PathLike[str],
    target: str | os.PathLike[str] | None = None,
    detail: str = "",
    *,
    plain: str,
    err: bool = True,
) -> None:
    """A result line (``ok``, ``skip`` or ``fail``) on a terminal, else ``plain`` as it is.

    For commands whose plain line has its own long-standing form, such as
    ``wrote FILE (...)`` or ``FILE: reason``.
    """
    term = Terminal.detect(err=err)
    if term.styled:
        _echo(term.result(kind, source, target, detail), term, err=err)
    else:
        click.echo(plain, err=err)


def echo_note(text: object) -> None:
    """``note: text`` on stderr."""
    term = Terminal.detect(err=True)
    if term.styled:
        _echo(term.status("warn", text), term, err=True)
    else:
        click.echo(f"note: {text}", err=True)


def echo_status(kind: str, text: str, *, err: bool = False, prefix: str = "") -> None:
    """A sentence, with its mark on a terminal.

    ``prefix`` (such as ``"error: "``) starts the plain line; on a terminal
    the mark takes its place.
    """
    term = Terminal.detect(err=err)
    if term.styled:
        _echo(term.status(kind, text), term, err=err)
    else:
        click.echo(prefix + text, err=err)


def echo_summary(counts: Mapping[str, int], note: str = "") -> None:
    """``2 converted, 1 failed`` on stdout; ``note`` follows in brackets."""
    term = Terminal.detect()
    if term.styled:
        _echo(term.summary(counts, note), term, err=False)
    else:
        summary = ", ".join(f"{count} {status}" for status, count in sorted(counts.items()))
        click.echo(f"{summary} ({note})" if note else summary)


def echo_cards(
    cards: Sequence[tuple[str | os.PathLike[str], Sequence[tuple[str, str]]]],
    *,
    paths: bool = False,
    gap_before: bool = False,
) -> None:
    """Titled key/value blocks on stdout, a blank line between them.

    ``paths`` says the titles are file paths, shortened on a terminal;
    ``gap_before`` adds the blank line before the first block too, for
    blocks printed one at a time.
    """
    term = Terminal.detect()
    for index, (title, rows) in enumerate(cards):
        if index or gap_before:
            click.echo()
        if term.styled:
            shown = term.path(title) if paths else str(title)
            _echo(term.card(shown, rows), term, err=False, nl=False)
            continue
        width = max((len(key) for key, _ in rows), default=0)
        click.echo(str(title))
        for key, value in rows:
            click.echo(f"  {key.ljust(width)}  {value}")


def echo_table(
    title: str,
    header: Sequence[str],
    rows: Sequence[Sequence[str]],
    plain: Sequence[str],
    *,
    numeric: frozenset[int] | set[int] = frozenset(),
) -> None:
    """A table on stdout: framed on a terminal, else the ``plain`` lines given."""
    term = Terminal.detect()
    if term.styled:
        _echo(term.table(title, header, rows, numeric=numeric), term, err=False, nl=False)
        return
    for line in plain:
        click.echo(line)


class KeyValueReport:
    """``key: value`` lines printed as they come, or one card at the end on a terminal.

    Plain lines keep their place among messages on stderr; the card is drawn
    by ``close``.
    """

    def __init__(self, title: str) -> None:
        self.title = title
        self.term = Terminal.detect()
        self.rows: list[tuple[str, str]] = []

    def row(self, key: str, value: str) -> None:
        if self.term.styled:
            self.rows.append((key, value))
        else:
            click.echo(f"{key}: {value}")

    def close(self) -> None:
        if self.term.styled and self.rows:
            _echo(self.term.card(self.title, self.rows), self.term, err=False, nl=False)


def _keep_end(label: str, room: int) -> str:
    """Shorten ``label`` to ``room`` columns from the left, or drop it if too little room."""
    if display_width(label) <= room:
        return label
    if room <= 6:
        return ""
    kept: list[str] = []
    left = room - 3
    for char in reversed(label):
        left -= display_width(char)
        if left < 0:
            break
        kept.append(char)
    return "..." + "".join(reversed(kept))


class ProgressRow:
    """One line on stderr that rewrites itself while work goes on.

    It is drawn only when stderr is a terminal. A styled stderr also gets a
    bar before the status when the fraction done is known.
    """

    def __init__(self, label: str) -> None:
        self.label = label
        self.enabled = click.get_text_stream("stderr").isatty()
        self.term = Terminal.detect(err=True)
        self._width = 0

    def show(self, status: str, fraction: float | None = None) -> None:
        if self.term.styled and fraction is not None:
            status = f"{self.term.progress(fraction)}  {status}"
        # A line wider than the terminal wraps, and `\r` then rewrites only
        # its last row; shorten the name from the left instead.
        room = shutil.get_terminal_size().columns - 1 - display_width(status) - 2
        label = _keep_end(self.label, room)
        text = f"{label}  {status}" if label else status
        self._width = max(self._width, display_width(text))
        _echo("\r" + pad(text, self._width), self.term, err=True, nl=False)

    def clear(self) -> None:
        """Remove the line so the result line starts on a clean row."""
        if self._width:
            click.echo("\r" + " " * self._width + "\r", err=True, nl=False)
            self._width = 0
