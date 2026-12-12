"""Running Explorer menu actions without a console window.

Explorer starts one ``jzr menu run`` per selected file. Each adds its file
to a queue folder for its action; the one that gets the action's lock runs
the whole queue in one progress window, and the others leave. This module
holds that logic, how a jzr child process is run, and how its plain result
lines are read. The window itself is ``jzr_tools.menu_window``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
import itertools
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
import time
from typing import IO

from jzr_tools.core import explorer_menu

# jzr writes results under one of these names first, then renames them.
TEMP_PREFIXES = ("jzr-tmp-", ".jzr-tmp-")
_ENTRY = ".entry"
_LOCK = "lead.lock"
_STEP = 0.05

# "SRC -> OUT (details)"; the details never hold brackets of their own.
_MADE = re.compile(r"^(?P<src>.+?) -> (?P<out>.+?)(?: \((?P<info>[^()]*)\))?$")
_SKIP = re.compile(r"^skip (?P<src>.+?): (?P<reason>.*)$")
_FAIL = re.compile(r"^fail (?P<src>.+?): (?P<reason>.*)$")

Execute = Callable[[list[str]], tuple[int, str, str]]


@dataclass(frozen=True)
class JobResult:
    """What became of one file: ``made``, ``skipped`` or ``failed``."""

    status: str
    source: str
    output: str | None
    message: str


@dataclass(frozen=True)
class Summary:
    ok: bool
    title: str
    details: list[str] = field(default_factory=list)
    show: str | None = None


def windowless_python(python: str, exists: Callable[[str], bool] = os.path.exists) -> str:
    """The ``pythonw.exe`` beside ``python.exe``, which opens no console, if there is one."""
    folder, name = os.path.split(python)
    if name.lower() != "python.exe":
        return python
    candidate = os.path.join(folder, "pythonw.exe")
    return candidate if exists(candidate) else python


def console_python(python: str) -> str:
    """The ``python.exe`` beside ``pythonw.exe``; other names are kept."""
    folder, name = os.path.split(python)
    if name.lower() == "pythonw.exe":
        candidate = os.path.join(folder, "python.exe")
        if os.path.exists(candidate):
            return candidate
    return python


def _output_flag(argv: Sequence[str]) -> str | None:
    for index, word in enumerate(argv[:-1]):
        if word in ("-o", "--output"):
            return argv[index + 1]
    return None


def read_result(
    source: str, argv: Sequence[str], code: int, stdout: str, stderr: str
) -> JobResult:
    """Read what jzr's plain result lines say happened to ``source``.

    Made lines are on stdout; jzr writes ``skip`` and ``fail`` lines to stderr.
    """
    made: JobResult | None = None
    lines = [raw.strip() for raw in (*stdout.splitlines(), *stderr.splitlines())]
    for line in lines:
        if not line:
            continue
        failed = _FAIL.match(line)
        if failed:
            return JobResult("failed", source, None, failed["reason"])
        skipped = _SKIP.match(line)
        if skipped:
            return JobResult("skipped", source, None, skipped["reason"])
    for line in (raw.strip() for raw in stdout.splitlines()):
        done = _MADE.match(line)
        if done and made is None:
            made = JobResult("made", source, done["out"], "")
    if made is not None:
        return made
    if code != 0:
        lines = [line.strip() for line in stderr.splitlines() if line.strip()]
        message = lines[-1] if lines else f"jzr exited with code {code}"
        return JobResult("failed", source, None, message)
    return JobResult("made", source, _output_flag(argv), "")


def run_file(action_id: str, file: str, execute: Execute) -> JobResult:
    """Run one menu action on ``file`` through ``execute`` and read the result."""
    if not os.path.exists(file):
        return JobResult("failed", file, None, "file not found")
    argv = explorer_menu.action_argv(action_id, file)
    code, stdout, stderr = execute(argv)
    return read_result(file, argv, code, stdout, stderr)


def cleanup_temp(folder: str | os.PathLike[str], since: float) -> list[Path]:
    """Delete jzr's temporary files in ``folder`` made at or after ``since``."""
    removed: list[Path] = []
    try:
        candidates = list(Path(folder).iterdir())
    except OSError:
        return removed
    for path in candidates:
        if not path.name.startswith(TEMP_PREFIXES):
            continue
        try:
            if path.is_file() and path.stat().st_mtime >= since:
                path.unlink()
                removed.append(path)
        except OSError:
            continue
    return removed


# --- the queue ------------------------------------------------------------------

_counter = itertools.count()


def default_root() -> Path:
    from jzr_tools.core.paths import data_dir

    return data_dir() / "menu"


class MenuQueue:
    """Files waiting for one action, and the lock its leader holds.

    Entries are small files named so they sort oldest first. The lock is an
    OS lock on ``lead.lock``, held through this object's own handle, so it is
    gone when the process ends, however it ends.
    """

    def __init__(self, root: str | os.PathLike[str], action: str) -> None:
        self.action = action
        self.folder = Path(root) / action
        self._handle: IO[bytes] | None = None

    def _entries(self) -> list[Path]:
        try:
            return sorted(p for p in self.folder.iterdir() if p.name.endswith(_ENTRY))
        except OSError:
            return []

    def add(self, file: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        stem = f"{time.time_ns():020d}-{os.getpid():08d}-{next(_counter):06d}"
        partial = self.folder / f"{stem}.part"
        partial.write_text(file, encoding="utf-8")
        os.replace(partial, self.folder / f"{stem}{_ENTRY}")

    def pending(self) -> int:
        return len(self._entries())

    def take(self) -> list[str]:
        files: list[str] = []
        for entry in self._entries():
            try:
                files.append(entry.read_text(encoding="utf-8"))
                entry.unlink()
            except OSError:
                continue
        return files

    def try_lock(self) -> bool:
        if self._handle is not None:
            return True
        self.folder.mkdir(parents=True, exist_ok=True)
        handle = open(self.folder / _LOCK, "a+b")  # noqa: SIM115 - held while leading
        try:
            _lock(handle)
        except OSError:
            handle.close()
            return False
        self._handle = handle
        return True

    @property
    def holds_lock(self) -> bool:
        return self._handle is not None

    def unlock(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            _unlock(handle)
        except OSError:
            pass
        handle.close()


if sys.platform == "win32":
    import msvcrt

    def _lock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(handle: IO[bytes]) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(handle: IO[bytes]) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _settle(
    queue: MenuQueue,
    settle: float,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    cancelled: Callable[[], bool],
) -> None:
    """Wait until no entry has arrived for ``settle`` seconds."""
    count = queue.pending()
    changed = clock()
    while clock() - changed < settle - 1e-9 and not cancelled():
        sleep(_STEP)
        now = queue.pending()
        if now != count:
            count, changed = now, clock()


def run_batch(
    queue: MenuQueue,
    run_one: Callable[[str], JobResult],
    on_event: Callable[[tuple], None],
    *,
    settle: float = 0.4,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    cancelled: Callable[[], bool] = lambda: False,
) -> list[JobResult]:
    """Run every queued file once, one at a time; the caller holds the lock.

    Emits ``("start", file, index, total)`` and ``("result", JobResult)``.
    The lock is released at the end; an entry that arrives just then is
    picked up when the lock can be taken again.
    """
    results: list[JobResult] = []
    seen: set[str] = set()
    try:
        while True:
            _settle(queue, settle, clock, sleep, cancelled)
            while not cancelled():
                fresh = [f for f in dict.fromkeys(queue.take()) if f not in seen]
                if not fresh:
                    break
                seen.update(fresh)
                total = len(seen)
                start = total - len(fresh)
                for offset, file in enumerate(fresh, start=1):
                    if cancelled():
                        break
                    on_event(("start", file, start + offset, total))
                    result = run_one(file)
                    results.append(result)
                    on_event(("result", result))
            if cancelled():
                queue.take()
                break
            queue.unlock()
            if not queue.pending() or not queue.try_lock():
                break
    finally:
        if queue.holds_lock:
            queue.unlock()
    return results


def summary(results: Sequence[JobResult]) -> Summary:
    """The window's closing title, the problems by file name, and what to show."""
    made = [r for r in results if r.status == "made"]
    failed = [r for r in results if r.status == "failed"]
    skipped = [r for r in results if r.status == "skipped"]
    outputs = [r.output for r in made if r.output]
    show = outputs[-1] if outputs else None
    if made and not failed and not skipped:
        if len(made) == 1:
            name = PureWindowsPath(made[0].output or made[0].source).name
            return Summary(True, f"Done: {name}", [], show)
        return Summary(True, f"Done: {len(made)} files", [], show)
    counts = [(len(made), "made"), (len(failed), "failed"), (len(skipped), "skipped")]
    title = ", ".join(f"{n} {word}" for n, word in counts if n)
    details = [
        f"{PureWindowsPath(r.source).name}: {r.message}" for r in results if r.status != "made"
    ]
    return Summary(False, title or "Nothing was done", details, show)


# --- running jzr ----------------------------------------------------------------


class ProcessRunner:
    """Runs jzr as a child process with no console window; can be cancelled."""

    def __init__(self, python: str | None = None) -> None:
        self.python = console_python(python or sys.executable)
        self._process: subprocess.Popen[bytes] | None = None
        self._cancelled = False

    def run(self, argv: list[str]) -> tuple[int, str, str]:
        if self._cancelled:
            return 130, "", "cancelled"
        env = dict(os.environ, PYTHONIOENCODING="utf-8", JZR_NO_UPDATE_CHECK="1")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        source = next((a for a in argv if os.path.isabs(a)), None)
        self._process = subprocess.Popen(  # noqa: S603 - our own interpreter and module
            [self.python, "-m", "jzr_tools", *argv],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=os.path.dirname(source) if source else None,
            creationflags=flags,
        )
        out, err = self._process.communicate()
        code = self._process.returncode
        self._process = None
        return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    def cancel(self) -> None:
        """Stop the running jzr and everything it started (such as ffmpeg)."""
        self._cancelled = True
        process = self._process
        if process is None or process.poll() is not None:
            return
        if sys.platform == "win32":
            subprocess.run(  # noqa: S603, S607 - system tool, fixed arguments
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        else:
            process.kill()
