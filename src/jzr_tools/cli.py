"""Root CLI application for jzr-tools.

Every ``jzr`` call pays for the modules it imports, so this module imports
nothing command-specific. Commands are listed in ``_COMMANDS`` and their
modules are loaded only when a command is actually invoked.
"""

from __future__ import annotations

from collections.abc import Sequence
import errno
import importlib
import os
import sys
from typing import TextIO

import click

from jzr_tools import __version__

# name -> ("package.module:attribute", one-line help shown by `jzr --help`).
# The help is repeated here so listing commands does not import them; a test
# keeps it equal to each command's own short help.
_COMMANDS: dict[str, tuple[str, str]] = {
    "image": ("jzr_tools.commands.image:app", "Convert, compress, resize and inspect images."),
    "video": ("jzr_tools.commands.video:app", "Work with video files."),
    "audio": ("jzr_tools.commands.audio:app", "Work with audio files."),
    "pdf": ("jzr_tools.commands.pdf:app", "Merge, split, compress, render and read PDF files."),
    "doc": ("jzr_tools.commands.doc:app", "Convert Word, PowerPoint and OpenDocument files."),
    "ffmpeg": ("jzr_tools.commands.ffmpeg:app", "Install and check the ffmpeg jzr uses."),
    "download": (
        "jzr_tools.commands.download:download_command",
        "Download video or audio from YouTube and other sites (yt-dlp).",
    ),
    "transcript": (
        "jzr_tools.commands.transcript:transcript_command",
        "Print the words of a video from its captions (yt-dlp).",
    ),
    "ytdlp": ("jzr_tools.commands.ytdlp:app", "Install and check the yt-dlp jzr uses."),
    "file": ("jzr_tools.commands.file:app", "Rename and organise files."),
    "text": ("jzr_tools.commands.text:app", "Text utilities."),
    "uuid": ("jzr_tools.commands.generate:uuid_command", "Generate UUIDs (v4, or v7 with --v7)."),
    "password": (
        "jzr_tools.commands.generate:password_command",
        "Generate passwords or passphrases.",
    ),
    "random": (
        "jzr_tools.commands.generate:random_group",
        "Pick random numbers or items, or shuffle a list.",
    ),
    "hash": ("jzr_tools.commands.hashing:hash_command", "Hash files or text (SHA-256 by default)."),
    "timestamp": (
        "jzr_tools.commands.timestamp:timestamp_command",
        "Convert between Unix time and dates.",
    ),
    "data": ("jzr_tools.commands.data:app", "Format, check and convert structured data."),
    "env": ("jzr_tools.commands.env:app", "Make .env.example files and compare .env keys."),
    "jwt": (
        "jzr_tools.commands.jwt:jwt_command",
        "Decode a JWT and check its times and HMAC signature.",
    ),
    "port": ("jzr_tools.commands.network:app", "Inspect and free local ports."),
    "host": ("jzr_tools.commands.host:app", "Inspect and clean up this machine."),
    "bind": ("jzr_tools.commands.bind:app", "Save your own shortcuts for long commands."),
    "config": ("jzr_tools.commands.config:app", "Show and change jzr's settings."),
    "completion": (
        "jzr_tools.commands.completion:app",
        "Set up shell completion, or print its script.",
    ),
    "agent": ("jzr_tools.commands.agent:app", "Connect jzr to AI agents (skill and MCP server)."),
    "update": (
        "jzr_tools.commands.selfupdate:update_command",
        "Update jzr to the newest release on PyPI.",
    ),
    # The one shortcut: the same command as `jzr port kill`.
    "killport": (
        "jzr_tools.commands.network:killport",
        "Force-kill processes using a local port (Windows, Linux, and macOS).",
    ),
}


# Commands defined on the root group itself, below.
_ROOT_COMMANDS = frozenset({"version"})


class LazyGroup(click.Group):
    """Click group whose subcommands are imported on first use."""

    def __init__(
        self,
        *args: object,
        lazy_commands: dict[str, tuple[str, str]] | None = None,
        fallback: str | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.lazy_commands = dict(lazy_commands or {})
        # "package.module:function" asked for names this group does not know;
        # it returns a command or None. Imported only when that happens.
        self.fallback = fallback

    def list_commands(self, ctx: click.Context) -> list[str]:
        return [*self.commands, *self.lazy_commands]

    def get_command(self, ctx: click.Context, name: str) -> click.Command | None:
        entry = self.lazy_commands.get(name)
        if entry is not None:
            return self._load(entry[0])

        command = super().get_command(ctx, name)
        if command is None and self.fallback is not None:
            command = self._load(self.fallback)(name)
        return command

    @staticmethod
    def _load(path: str) -> object:
        module_name, _, attribute = path.partition(":")
        return getattr(importlib.import_module(module_name), attribute)

    def format_commands(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        # The default implementation loads every command to read its help.
        rows = []
        for name in self.list_commands(ctx):
            if name in self.lazy_commands:
                rows.append((name, self.lazy_commands[name][1]))
                continue
            command = self.commands[name]
            if not command.hidden:
                rows.append((name, command.get_short_help_str(formatter.width)))

        if rows:
            with formatter.section("Commands"):
                formatter.write_dl(rows)

    def shell_complete(self, ctx: click.Context, incomplete: str) -> list:
        # The default implementation loads every command to read its help.
        from click.shell_completion import CompletionItem

        items = []
        for name in self.list_commands(ctx):
            if not name.startswith(incomplete):
                continue
            if name in self.lazy_commands:
                items.append(CompletionItem(name, help=self.lazy_commands[name][1]))
            elif not self.commands[name].hidden:
                items.append(CompletionItem(name, help=self.commands[name].get_short_help_str()))
        # Options of the group itself, skipping Group's own command listing.
        items.extend(click.Command.shell_complete(self, ctx, incomplete))
        return items


@click.group(
    cls=LazyGroup,
    lazy_commands=_COMMANDS,
    # A name that is not a command may be one of the user's own shortcuts.
    fallback="jzr_tools.commands.bind:command_for",
    context_settings={"help_option_names": ["-h", "--help"]},
)
@click.version_option(
    __version__,
    "--version",
    message="%(version)s",
    help="Show the installed version and exit.",
)
@click.pass_context
def app(ctx: click.Context) -> None:
    """Fast everyday tools for images, video, audio, ports and your machine."""
    # `config` reports the problems itself, `version` reads no settings.
    if ctx.invoked_subcommand not in _ROOT_COMMANDS | {"config"}:
        _note_settings_problems()


def _note_settings_problems() -> None:
    """Say what is wrong with the settings file; without one this costs one look."""
    from jzr_tools.core.paths import config_dir

    try:
        if not os.path.lexists(config_dir() / "config.toml"):
            return
    except (OSError, RuntimeError):
        return
    from jzr_tools.core import config
    from jzr_tools.terminal import echo_note

    for problem in config.load().problems:
        echo_note(problem)


@app.command()
def version() -> None:
    """Print the toolkit version."""
    click.echo(__version__)


def should_expand_windows_args(argv: Sequence[str]) -> bool:
    """Decide whether Click may expand ``$VAR``, ``%VAR%``, ``~`` and globs.

    On Windows the shell leaves that to the program, and Click does it for
    every argument. File commands want the globs; a bound command and the
    words given to ``bind`` must reach the program exactly as typed.
    """
    if not argv:
        return True
    first = argv[0]
    if first == "bind":
        return False
    if first.startswith("-") or first in _COMMANDS or first in _ROOT_COMMANDS:
        return True
    from jzr_tools.core import bindings

    try:
        return first not in bindings.load()
    except bindings.BindingError:
        return True  # the binding fallback reports the damaged file


def _utf8_output() -> None:
    """Write UTF-8 to pipes and files, whatever the locale's encoding is.

    On Windows a pipe gets the ANSI code page (often cp1252), which cannot
    hold a Cyrillic file name, so result lines would end with a traceback.
    A terminal is left alone: Click writes to the Windows console through
    its wide-character API, and a POSIX terminal keeps the locale's encoding.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            terminal = stream.isatty()
        except (OSError, ValueError):
            terminal = False
        if terminal:
            # Never crash on a character the terminal cannot show.
            reconfigure(errors="backslashreplace")
        else:
            reconfigure(encoding="utf-8", errors="backslashreplace")


# What Windows answers a write to a pipe that nobody reads any more.
_ERROR_BROKEN_PIPE = 109
_ERROR_NO_DATA = 232


def _reader_has_gone(stream: TextIO) -> bool:
    """True when ``stream`` is a Windows pipe whose other end is closed.

    A write of no bytes changes nothing, yet Windows refuses it once the
    reader has left. Files, the console and a pipe that is still read accept it.
    """
    try:
        import ctypes
        import msvcrt

        handle = msvcrt.get_osfhandle(stream.fileno())
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (AttributeError, ImportError, OSError, ValueError):
        return False
    written = ctypes.c_ulong(0)
    if kernel32.WriteFile(ctypes.c_void_p(handle), b"", 0, ctypes.byref(written), None):
        return False
    return ctypes.get_last_error() in (_ERROR_BROKEN_PIPE, _ERROR_NO_DATA)


def _closed_pipes(error: OSError) -> list[TextIO]:
    """The output streams whose reader left, when that is what ``error`` reports.

    `jzr ... | head -1` ends the reader early. A write that is waiting at that
    moment fails with EPIPE, which Click ends quietly. On Windows a write that
    starts afterwards fails with EINVAL instead, the same number an invalid
    file name gets, so the streams themselves are asked.
    """
    if os.name != "nt" or error.errno != errno.EINVAL:
        return []
    return [stream for stream in (sys.stdout, sys.stderr) if _reader_has_gone(stream)]


def _discard(stream: TextIO) -> None:
    """Send what is still buffered for ``stream`` nowhere, so exiting does not fail on it."""
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, stream.fileno())
    finally:
        os.close(devnull)


# Shell completion calls jzr with this variable set; see `jzr completion`.
COMPLETE_VAR = "_JZR_COMPLETE"


def _update_notice() -> None:
    """Say when a newer jzr is out; see :func:`jzr_tools.core.selfupdate.maybe_notify`.

    Never raises: a command's own outcome is what counts.
    """
    try:
        stderr_is_tty = sys.stderr.isatty()
    except (AttributeError, OSError, ValueError):
        return
    try:
        import datetime

        from jzr_tools.core import selfupdate

        if not selfupdate.should_check(os.environ, stderr_is_tty, sys.argv[1:]):
            return
        selfupdate.maybe_notify(
            environ=os.environ,
            installed=__version__,
            now=datetime.datetime.now(datetime.timezone.utc),
            stderr=sys.stderr,
            spawn=selfupdate.spawn_check,
            install=lambda: selfupdate.current_install(),
        )
    except Exception:  # noqa: BLE001
        pass


def main() -> None:
    """Console script entrypoint."""
    try:
        _run()
    except SystemExit:
        # Click ends every run this way, whatever the outcome. Ctrl+C and
        # crashes are other exceptions and get no notice.
        _update_notice()
        raise
    _update_notice()


def _run() -> None:
    _utf8_output()
    completing = os.environ.get(COMPLETE_VAR, "")
    if completing:
        # Shells split the reply on "\n"; a Windows pipe would get "\r\n".
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(newline="\n")
    if completing.startswith("powershell"):
        # Click has no PowerShell support of its own; importing this adds it.
        import jzr_tools.commands.completion  # noqa: F401
    try:
        app(
            # Fixed, so a `jzr.exe` launcher does not change the name or variable.
            prog_name="jzr",
            complete_var=COMPLETE_VAR,
            windows_expand_args=should_expand_windows_args(sys.argv[1:]),
        )
    except OSError as error:
        closed = _closed_pipes(error)
        if not closed:
            raise
        # Nobody is reading: stop as Click does for a broken pipe, without a traceback.
        for stream in closed:
            _discard(stream)
        sys.exit(1)
