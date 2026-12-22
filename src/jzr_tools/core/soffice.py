"""Find and run LibreOffice to convert office documents.

This is the only module that starts LibreOffice. jzr does not bring it or
download it: ``locate`` finds the one on this machine, and when there is
none the error names the command that installs it.

Every run uses a profile folder of its own, made for the command and removed
after it. LibreOffice run on the user's profile hands the work to a
LibreOffice they have open and takes its settings; a private profile keeps a
conversion independent of both, with macros off.

LibreOffice writes into a hidden folder beside the target and the finished
file is renamed onto it, so a failed, timed-out or interrupted run never
leaves a partial file or damages an existing one.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import glob
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from types import TracebackType

from jzr_tools.core import office
from jzr_tools.core.system import distribution_ids

__all__ = [
    "ENVIRONMENT",
    "FAILED",
    "TIMEOUT",
    "NotFoundError",
    "Session",
    "SofficeError",
    "Tool",
    "command_line",
    "known_paths",
    "locate",
    "manual_route",
    "missing_message",
]

ENVIRONMENT = "JZR_SOFFICE"
# Seconds one file may take. Read when a conversion starts.
TIMEOUT = 120.0
FAILED = "LibreOffice could not convert this file; it may be damaged"

OS_RELEASE = Path("/etc/os-release")

# apt only recommends the fonts that stand in for Calibri and Cambria, and
# documents made in Word change their line breaks without them.
_APT = (
    "sudo apt install libreoffice-writer libreoffice-impress "
    "fonts-crosextra-carlito fonts-crosextra-caladea"
)
_DNF = "sudo dnf install libreoffice-writer libreoffice-impress"
_ZYPPER = "sudo zypper install libreoffice-writer libreoffice-impress"
# Distribution IDs (from os-release ID, then ID_LIKE) and how each installs
# the two LibreOffice programs this needs.
_LINUX_ROUTES = {
    "debian": _APT,
    "ubuntu": _APT,
    "fedora": _DNF,
    "rhel": _DNF,
    "centos": _DNF,
    "arch": "sudo pacman -S libreoffice-fresh",
    "opensuse": _ZYPPER,
    "suse": _ZYPPER,
    "alpine": "sudo apk add libreoffice",
}
_LINUX_FALLBACK = "your package manager's LibreOffice package"

# What follows --convert-to: the extension, then LibreOffice's name for the
# export. PDF has one export per kind of document.
_PDF_FILTERS = {"word": "pdf:writer_pdf_Export", "slides": "pdf:impress_pdf_Export"}
_FILTERS = {
    "docx": "docx:MS Word 2007 XML",
    "doc": "doc:MS Word 97",
    "odt": "odt:writer8",
    "rtf": "rtf:Rich Text Format",
    "pptx": "pptx:Impress MS PowerPoint 2007 XML",
    "ppt": "ppt:MS PowerPoint 97",
    "odp": "odp:impress8",
}
# PDF/A-2b, as a JSON filter option (LibreOffice 7.4 and newer).
_PDFA = ':{"SelectPdfVersion":{"type":"long","value":"2"}}'

_SCRIPTING = "/org.openoffice.Office.Common/Security/Scripting"
# Macros off and no fetching of files a document links to from elsewhere.
_SECURITY = (
    ("MacroSecurityLevel", "3"),
    ("DisableMacrosExecution", "true"),
    ("BlockUntrustedRefererLinks", "true"),
)


class SofficeError(Exception):
    """LibreOffice could not be used or did not convert a file; the message is for the user."""


class NotFoundError(SofficeError):
    """No LibreOffice on this machine; the message is the whole line to print."""


@dataclass(frozen=True)
class Tool:
    path: str
    # Where it was found: "environment", "PATH" or "installed" (a usual folder).
    origin: str
    # The words that start it.
    command: tuple[str, ...]


def _tool(path: str, origin: str) -> Tool:
    # A stand-in written in Python is started with this Python, on every system.
    if path.lower().endswith(".py"):
        return Tool(path, origin, (sys.executable, path))
    return Tool(path, origin, (path,))


def known_paths(system: str, environ: Mapping[str, str]) -> list[Path]:
    """Where LibreOffice's installer puts ``soffice`` on ``system``, most likely first."""
    if system == "Windows":
        found = []
        for variable in ("ProgramFiles", "ProgramFiles(x86)"):
            folder = environ.get(variable)
            if folder:
                program = Path(folder) / "LibreOffice" / "program"
                # soffice.com is the console launcher: it waits for the conversion.
                found += [program / "soffice.com", program / "soffice.exe"]
        return found
    if system == "Darwin":
        tail = Path("LibreOffice.app") / "Contents" / "MacOS" / "soffice"
        home = Path(environ["HOME"]) if environ.get("HOME") else Path.home()
        return [Path("/Applications") / tail, home / "Applications" / tail]
    versions = sorted(glob.glob("/opt/libreoffice*"), reverse=True)
    return [
        Path("/usr/lib/libreoffice/program/soffice"),
        Path("/usr/lib64/libreoffice/program/soffice"),
        *(Path(folder) / "program" / "soffice" for folder in versions),
        Path("/snap/bin/libreoffice"),
    ]


def manual_route(system: str, *, os_release: Path | None = None) -> str:
    """Return the usual way to install LibreOffice on ``system``.

    On Linux the package manager is taken from ``os_release`` (default
    :data:`OS_RELEASE`).
    """
    if system == "Windows":
        return "winget install TheDocumentFoundation.LibreOffice"
    if system == "Darwin":
        return "brew install --cask libreoffice"
    for distribution in distribution_ids(OS_RELEASE if os_release is None else os_release):
        if distribution in _LINUX_ROUTES:
            return _LINUX_ROUTES[distribution]
    return _LINUX_FALLBACK


def missing_message(system: str, *, os_release: Path | None = None) -> str:
    return f"LibreOffice is needed for this command: {manual_route(system, os_release=os_release)}"


def locate(environ: Mapping[str, str] | None = None) -> Tool:
    """Find LibreOffice: the environment variable, the ``tools.libreoffice`` setting,
    then PATH, then the usual folders."""
    from jzr_tools.core import config

    environ = os.environ if environ is None else environ
    configured = environ.get(ENVIRONMENT)
    if configured:
        if not os.path.isfile(configured):
            raise SofficeError(f"{ENVIRONMENT} is set to {configured}, which is not a file")
        return _tool(configured, "environment")

    choice = str(config.get("tools.libreoffice", environ))
    if choice != "auto":
        path = os.path.expanduser(choice)
        if not os.path.isfile(path):
            raise SofficeError(
                f"tools.libreoffice is set to {choice}, which is not a file "
                f"({config.config_path(environ)})"
            )
        return _tool(path, "config")

    system = platform.system()
    names = ("soffice", "libreoffice")
    if system == "Windows":
        names = ("soffice.com", *names)
    for name in names:
        found = shutil.which(name)
        if found is not None:
            return _tool(found, "PATH")

    for path in known_paths(system, environ):
        if os.path.isfile(path):
            return _tool(str(path), "installed")
    raise NotFoundError(missing_message(system))


def _filter(family: str, to: str, pdfa: bool) -> str:
    """What to pass after ``--convert-to``.

    ``ValueError`` for what LibreOffice cannot do; callers refuse those
    files themselves, with a message for the user, before coming here.
    """
    if to not in office.TARGETS.get(family, ()):
        raise ValueError(f"a {family} document cannot be written as {to}")
    if to == "pdf":
        return _PDF_FILTERS[family] + (_PDFA if pdfa else "")
    if pdfa:
        raise ValueError("PDF/A only applies to PDF output")
    return _FILTERS[to]


def command_line(
    tool: Tool,
    *,
    profile: Path,
    outdir: Path,
    source: Path,
    family: str,
    to: str = "pdf",
    pdfa: bool = False,
) -> list[str]:
    """The words that convert ``source`` into the format ``to`` in ``outdir``.

    Paths are passed absolute: LibreOffice reads an argument that starts with
    ``-`` as an option, and an absolute path never does.
    """
    chosen = _filter(family, to, pdfa)
    return [
        *tool.command,
        f"-env:UserInstallation={Path(os.path.abspath(profile)).as_uri()}",
        "--headless",
        "--invisible",
        "--norestore",
        "--nolockcheck",
        "--nodefault",
        "--nologo",
        "--convert-to",
        chosen,
        "--outdir",
        os.path.abspath(outdir),
        os.path.abspath(source),
    ]


def _registry() -> str:
    items = "".join(
        f'<item oor:path="{_SCRIPTING}">'
        f'<prop oor:name="{name}" oor:op="fuse"><value>{value}</value></prop></item>\n'
        for name, value in _SECURITY
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
        'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
        f"{items}</oor:items>\n"
    )


def _start(command: list[str]) -> subprocess.Popen[bytes]:
    """Start LibreOffice as the head of a process group of its own.

    ``soffice`` is a launcher that starts the real program, so stopping a run
    means stopping the group. A group of its own also keeps a Ctrl+C in the
    terminal with jzr, which then stops the run and cleans up.
    """
    options: dict[str, object] = {}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        options["start_new_session"] = True
    return subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **options,  # type: ignore[arg-type]
    )


def _group_gone(group: int, seconds: float) -> bool:
    """Wait until no process is left in a POSIX process group; ``False`` if some still are."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            os.killpg(group, 0)
        except (ProcessLookupError, PermissionError):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Leave nothing of a run behind: kill what still runs and wait until it is gone.

    The launcher's exit is not the end of the run: the program it started
    can still be writing into the profile and the output folder, and a
    folder removed under it comes back. So this returns only when the whole
    process group is gone.
    """
    if os.name == "nt":
        if process.poll() is None:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            process.kill()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        return

    if process.poll() is None:
        try:
            # The launcher is not reaped yet, so the group still has its number
            # and this cannot reach anything else.
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            process.kill()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    # After a normal end this only looks (signal 0); it is the usual case
    # that nothing is left.
    _group_gone(process.pid, 5.0)


def _remove(folder: Path) -> None:
    """Remove a work folder; a program that is just ending may hold it for a moment."""
    for _ in range(20):
        shutil.rmtree(folder, ignore_errors=True)
        if not os.path.lexists(folder):
            return
        time.sleep(0.1)


def _pages(path: Path) -> int:
    """How many pages a PDF has; 0 when it is not one."""
    from pypdf import PdfReader

    from jzr_tools.core.pdfdoc import quiet

    try:
        with quiet():
            return len(PdfReader(path).pages)
    except Exception:  # noqa: BLE001 - pypdf raises many kinds for a broken file
        return 0


def _is_document(path: Path, family: str) -> bool:
    """Whether ``path`` holds a document of ``family``, going by its content."""
    try:
        return path.stat().st_size > 0 and office.check(path) == family
    except (office.OfficeError, OSError):
        return False


class Session:
    """One command's use of LibreOffice: a private profile, removed at the end."""

    def __init__(self, tool: Tool) -> None:
        self.tool = tool
        self.profile = Path()

    def __enter__(self) -> Session:
        self.profile = Path(tempfile.mkdtemp(prefix="jzr-office-profile-"))
        user = self.profile / "user"
        user.mkdir()
        (user / "registrymodifications.xcu").write_text(_registry(), encoding="utf-8")
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        _remove(self.profile)

    def convert(
        self, source: Path, target: Path, family: str, *, to: str = "pdf", pdfa: bool = False
    ) -> int | None:
        """Write ``source`` in the format ``to`` at ``target``.

        Returns the page count of a PDF and ``None`` for the other formats.
        ``target`` is replaced if it exists; whether it may be is the
        caller's decision. Raises ``SofficeError`` when LibreOffice made no
        usable file or took longer than ``TIMEOUT``; ``target`` is then as it
        was before.
        """
        timeout = TIMEOUT
        _filter(family, to, pdfa)  # refuse the impossible before anything is made
        target.parent.mkdir(parents=True, exist_ok=True)
        outdir = Path(tempfile.mkdtemp(prefix=".jzr-office-", dir=target.parent))
        try:
            command = command_line(
                self.tool,
                profile=self.profile,
                outdir=outdir,
                source=source,
                family=family,
                to=to,
                pdfa=pdfa,
            )
            try:
                process = _start(command)
            except OSError as error:
                reason = error.strerror or str(error)
                raise SofficeError(f"could not start LibreOffice ({reason})") from error
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                raise SofficeError(f"took longer than {timeout:g} s") from None
            finally:
                # Also after Ctrl+C: nothing of a stopped run is left behind.
                _stop(process)

            # The exit status is not trusted: LibreOffice exits 0 for some
            # files it could not make sense of. One file of the target format
            # that holds what it should is the proof; a crash leaves other
            # files here, which go with the folder.
            made = [path for path in outdir.iterdir() if path.suffix.lower() == f".{to}"]
            if len(made) != 1:
                raise SofficeError(FAILED)
            pages = None
            if to == "pdf":
                pages = _pages(made[0])
                if pages < 1:
                    raise SofficeError(FAILED)
            elif not _is_document(made[0], family):
                raise SofficeError(FAILED)
            os.replace(made[0], target)
            return pages
        finally:
            _remove(outdir)
