"""`jzr menu`: the jzr submenu in the Windows Explorer right-click menu.

* ``jzr menu install`` writes it for the file types jzr works on.
* ``jzr menu remove`` takes it away.
* ``jzr menu status`` says whether it is there and what it runs.
* ``jzr menu run`` (hidden) is what the menu entries call.
"""

from __future__ import annotations

import sys

import click

from jzr_tools.terminal import KeyValueReport, echo_status

HINT = "Right-click a file, then Show more options (or Shift+right-click)."
ONLY_WINDOWS = "jzr menu works on Windows only."


def _is_windows() -> bool:
    return sys.platform == "win32"


def _registry():  # noqa: ANN202 - a Registry, imported lazily
    from jzr_tools.core.explorer_menu import WinRegistry

    return WinRegistry()


def _python() -> str:
    """The interpreter the menu starts: pythonw.exe, so no console opens."""
    from jzr_tools.core.menu_jobs import windowless_python

    return windowless_python(sys.executable)


def _notify() -> None:
    from jzr_tools.core.explorer_menu import notify_explorer

    try:
        notify_explorer()
    except (AttributeError, OSError):
        pass


def _queue(action: str):  # noqa: ANN202 - a MenuQueue, imported lazily
    from jzr_tools.core.menu_jobs import MenuQueue, default_root

    return MenuQueue(default_root(), action)


def _show_window(label: str, queue):  # noqa: ANN001, ANN202
    from jzr_tools.menu_window import show_window

    return show_window(label, queue)


def _show_failure(message: str) -> None:
    from jzr_tools.menu_window import show_failure

    show_failure(message)


def _fail(message: str, code: int = 1) -> None:
    echo_status("error", message, err=True, prefix="error: ")
    sys.exit(code)


def _windows_only() -> None:
    if not _is_windows():
        _fail(ONLY_WINDOWS)


@click.group()
def app() -> None:
    """Add jzr to the Windows Explorer right-click menu.

    `jzr menu install` adds a jzr submenu to images, videos, audio, PDF and
    Word or slide files: convert, compress, resize, make a GIF and more, one
    click away. It is written for your user only (no admin rights). On
    Windows 11 it is under Show more options, or Shift+right-click.
    """


@app.command()
def install() -> None:
    """Add the jzr submenu, or refresh it after jzr moved or was updated."""
    _windows_only()
    from jzr_tools.core import explorer_menu

    try:
        count = explorer_menu.install(_registry(), _python())
    except OSError as exc:
        _fail(f"could not write the menu to the registry: {exc}")
    _notify()
    echo_status("ok", f"Added the jzr menu for {count} file types.")
    echo_status("info", HINT)


@app.command()
def remove() -> None:
    """Take the jzr submenu out of the right-click menu."""
    _windows_only()
    from jzr_tools.core import explorer_menu

    try:
        count = explorer_menu.remove(_registry())
    except OSError as exc:
        _fail(f"could not remove the menu from the registry: {exc}")
    if count:
        _notify()
        echo_status("ok", f"Removed the jzr menu from {count} file types.")
    else:
        echo_status("info", "The jzr menu is not installed.")


@app.command()
def status() -> None:
    """Show whether the jzr submenu is installed and what it runs."""
    _windows_only()
    from jzr_tools.core import explorer_menu

    try:
        state = explorer_menu.status(_registry())
    except OSError as exc:
        _fail(f"could not read the registry: {exc}")
    report = KeyValueReport("jzr menu")
    report.row("installed", "yes" if state.installed else "no")
    report.row("file types", str(state.file_types))
    if state.program is not None:
        report.row("command", state.program)
        report.row("exists", "yes" if state.program_exists else "no")
    report.close()
    if state.program is not None and not state.program_exists:
        echo_status("warn", "Run jzr menu install again.")


@app.command(hidden=True)
@click.argument("action")
@click.argument("file")
def run(action: str, file: str) -> None:
    """Run one menu action on FILE in a progress window (what the menu entries call).

    Several files picked at once arrive as several runs; they gather in one
    window per action.
    """
    _windows_only()
    from jzr_tools.core import explorer_menu

    try:
        chosen = explorer_menu.find_action(action)
    except explorer_menu.UnknownAction as exc:
        _show_failure(str(exc))
        sys.exit(2)

    queue = _queue(action)
    queue.add(file)
    if not queue.try_lock():
        # Another run of this action has the window open and takes the file.
        return
    try:
        results = _show_window(chosen.label, queue)
    finally:
        queue.unlock()
    if not results or any(result.status != "made" for result in results):
        sys.exit(1)
