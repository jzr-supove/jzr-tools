"""Find out whether a newer jzr is on PyPI, and how this one can be updated.

``jzr update`` uses :func:`latest_version` and :func:`current_install`. The
console entry point calls :func:`maybe_notify` after each command: it reads a
small cache file, starts a background check about once a day, and prints one
line when the cache knows of a newer release.

Run as ``python -m jzr_tools.core.selfupdate`` this module is that background
check: it asks PyPI and writes the answer into the cache.

Nothing here imports the network helper until it goes to the network, so the
notice costs a jzr call almost nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import datetime
import json
import os
from pathlib import Path
import re
import sys
from typing import IO, Any

from jzr_tools.core.paths import data_dir

__all__ = [
    "PACKAGE",
    "PYPI_URL",
    "Install",
    "UpdateError",
    "cache_path",
    "current_install",
    "detect_install",
    "is_newer",
    "latest_version",
    "load_cache",
    "maybe_notify",
    "move_launcher_aside",
    "notice_text",
    "parse_version",
    "refresh_cache",
    "remove_old_launchers",
    "restore_launcher",
    "should_check",
]

PACKAGE = "jzr-tools"
PYPI_URL = "https://pypi.org/pypi/jzr-tools/json"
# How often the notice asks PyPI, and how often it may be shown.
CHECK_EVERY = datetime.timedelta(hours=24)
OFF_SWITCH = "JZR_NO_UPDATE_CHECK"
LAUNCHER = "jzr.exe"
_ASIDE_SUFFIX = ".old"

Fetch = Callable[[str], Any]


class UpdateError(Exception):
    """PyPI could not be asked, or gave no usable version."""


@dataclass(frozen=True)
class Install:
    """How the running jzr was installed.

    ``command`` updates it, when jzr can run that itself; ``hint`` is what to
    tell the user otherwise.
    """

    kind: str  # "source", "uvx", "uv", "pipx" or "other"
    command: tuple[str, ...] | None
    hint: str


# Versions


_RELEASE = re.compile(r"\s*v?(\d+(?:\.\d+)*)")


def parse_version(text: object) -> tuple[int, ...] | None:
    """The release numbers of ``text`` (``"0.10.0rc1"`` -> ``(0, 10, 0)``), or None."""
    if not isinstance(text, str):
        return None
    match = _RELEASE.match(text)
    if match is None:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer(latest: object, installed: object) -> bool:
    """Whether ``latest`` is a later release than ``installed``; False if either does not parse."""
    new, old = parse_version(latest), parse_version(installed)
    if new is None or old is None:
        return False
    # 1.0 and 1.0.0 are the same release.
    width = max(len(new), len(old))
    return new + (0,) * (width - len(new)) > old + (0,) * (width - len(old))


def latest_version(fetch: Fetch | None = None) -> str:
    """The newest jzr-tools version on PyPI, as PyPI writes it."""
    if fetch is None:
        from jzr_tools.core.ffmpeg_install import urlopen_fetch

        fetch = urlopen_fetch
    try:
        with fetch(PYPI_URL) as response:
            body = response.read()
    except (OSError, ValueError) as error:  # URLError and timeouts are OSErrors
        raise UpdateError(f"could not reach PyPI: {_reason(error)}") from error
    try:
        data = json.loads(body)
    except (ValueError, TypeError) as error:
        raise UpdateError("PyPI's answer is not JSON") from error
    info = data.get("info") if isinstance(data, dict) else None
    version = info.get("version") if isinstance(info, dict) else None
    if not isinstance(version, str) or parse_version(version) is None:
        raise UpdateError("PyPI's answer names no version of jzr-tools")
    return version.strip()


def _reason(error: BaseException) -> str:
    reason = getattr(error, "reason", None)  # urllib.error.URLError
    return str(reason if reason is not None else error) or type(error).__name__


# How jzr was installed


def detect_install(prefix: Path, direct_url: str | None) -> Install:
    """Tell how jzr was installed from its environment and its ``direct_url.json``.

    A distribution that records a ``direct_url.json`` came from a folder, a
    file or a git URL rather than from PyPI.
    """
    prefix = Path(prefix)
    if direct_url is not None:
        where = _source_location(direct_url)
        return Install(
            "source",
            None,
            f"jzr runs from {where}, not from PyPI: update it there (for example with git pull).",
        )
    if "archive-v0" in prefix.parts:
        return Install("uvx", None, "This jzr was started by uvx: run uvx jzr-tools@latest.")
    if (prefix / "uv-receipt.toml").is_file():
        return Install("uv", ("uv", "tool", "upgrade", PACKAGE), "Run: jzr update")
    if (prefix / "pipx_metadata.json").is_file():
        return Install("pipx", ("pipx", "upgrade", PACKAGE), "Run: jzr update")
    return Install("other", None, f"Run: {sys.executable} -m pip install --upgrade {PACKAGE}")


def _source_location(direct_url: str) -> str:
    try:
        url = json.loads(direct_url).get("url")
    except (ValueError, AttributeError):
        url = None
    if not isinstance(url, str) or not url:
        return "a local copy"
    if url.startswith("file:"):
        from urllib.parse import urlparse
        from urllib.request import url2pathname

        parsed = urlparse(url)
        path = url2pathname(parsed.path)
        if parsed.netloc and parsed.netloc != "localhost":
            path = f"//{parsed.netloc}{path}"
        return path
    return url


def current_install() -> Install:
    """How the running jzr was installed."""
    import importlib.metadata

    try:
        direct_url = importlib.metadata.distribution(PACKAGE).read_text("direct_url.json")
    except importlib.metadata.PackageNotFoundError:
        direct_url = None
    return detect_install(Path(sys.prefix), direct_url)


# The notice


def notice_text(latest: str, installed: str) -> str:
    return f"jzr {latest} is out (you have {installed}). Run: jzr update"


def should_check(environ: Mapping[str, str], stderr_is_tty: bool, argv: list[str]) -> bool:
    """Whether this call may look at the cache, start a check or print the notice."""
    if not stderr_is_tty:
        return False
    # As for jzr's other variables, anything but empty or 0 counts.
    if any(environ.get(name, "") not in ("", "0") for name in (OFF_SWITCH, "CI")):
        return False
    if environ.get("_JZR_COMPLETE"):
        return False
    if argv and argv[0] == "update":
        return False
    if environ.get(OFF_SWITCH):
        return True  # set to 0: the variable wins over the settings
    from jzr_tools.core import config

    return bool(config.get("updates.check", environ))


def cache_path(environ: Mapping[str, str] | None = None) -> Path:
    return data_dir(environ) / "update-check.json"


def load_cache(path: Path) -> dict[str, Any]:
    """The cache's contents; ``{}`` when it is missing or damaged."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_cache(path: Path, cache: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(cache), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _time(value: object) -> datetime.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc)


def refresh_cache(path: Path, *, now: datetime.datetime, fetch: Fetch | None = None) -> None:
    """Ask PyPI and store the answer. A failed check keeps the last known version."""
    try:
        cache = load_cache(path)
        try:
            cache["latest"] = latest_version(fetch)
        except UpdateError:
            pass
        cache["checked"] = now.isoformat()
        _save_cache(Path(path), cache)
    except Exception:  # noqa: BLE001 - a background check must never fail loudly
        pass


def maybe_notify(
    *,
    environ: Mapping[str, str],
    installed: str,
    now: datetime.datetime,
    stderr: IO[str],
    spawn: Callable[[], object],
    install: Install | Callable[[], Install],
) -> None:
    """Start a background check when one is due, and print the notice when it is.

    ``install`` may be a function: it is then called only when a notice would
    be printed, which keeps reading package metadata off the common path.
    Never raises.
    """
    try:
        path = cache_path(environ)
        cache = load_cache(path)
        checked = _time(cache.get("checked"))
        if checked is None:
            cache = {}
        if checked is None or now - checked > CHECK_EVERY:
            # Record the attempt first, so calls made meanwhile start no second check.
            cache["checked"] = now.isoformat()
            try:
                _save_cache(path, cache)
                spawn()
            except Exception:  # noqa: BLE001
                pass

        latest = cache.get("latest")
        if not is_newer(latest, installed):
            return
        shown = _time(cache.get("notified"))
        if shown is not None and now - shown <= CHECK_EVERY:
            return
        if callable(install):
            install = install()
        if install.kind in ("source", "uvx"):
            return  # `jzr update` cannot help them
        cache["notified"] = now.isoformat()
        _save_cache(path, cache)
        stderr.write(notice_text(str(latest), installed) + "\n")
    except Exception:  # noqa: BLE001 - the notice must never break a command
        pass


def spawn_check() -> None:
    """Start the background check, detached, without waiting for it."""
    import subprocess

    options: dict[str, Any] = {}
    if sys.platform == "win32":
        options["creationflags"] = (
            subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NEW_PROCESS_GROUP
            | subprocess.CREATE_NO_WINDOW
        )
    else:
        options["start_new_session"] = True
    subprocess.Popen(
        [sys.executable, "-m", "jzr_tools.core.selfupdate"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **options,
    )


# The Windows launcher
#
# A running .exe cannot be replaced or deleted on Windows, but it can be
# renamed. `jzr update` moves its own launcher aside so the upgrade can write
# a new one, and deletes the old one on a later update.


def move_launcher_aside(launcher: Path) -> Path | None:
    """Rename ``launcher`` to ``jzr.exe.old`` beside it; None when there is nothing to move."""
    launcher = Path(launcher)
    if launcher.name.lower() != LAUNCHER or not launcher.is_file():
        return None
    aside = launcher.with_name(launcher.name + _ASIDE_SUFFIX)
    try:
        os.replace(launcher, aside)
    except OSError:
        return None
    return aside


def restore_launcher(launcher: Path, aside: Path | None, *, succeeded: bool) -> None:
    """Put the old launcher back unless the upgrade succeeded and wrote a new one."""
    if aside is None or not Path(aside).exists():
        return
    if succeeded and Path(launcher).exists():
        return
    try:
        os.replace(aside, launcher)
    except OSError:
        pass


def remove_old_launchers(folder: Path) -> None:
    """Delete launchers an earlier update left aside in ``folder``."""
    try:
        candidates = list(Path(folder).iterdir())
    except OSError:
        return
    for path in candidates:
        if path.name.lower() == LAUNCHER + _ASIDE_SUFFIX:
            try:
                path.unlink()
            except OSError:
                pass  # still running: the next update deletes it


if __name__ == "__main__":
    refresh_cache(cache_path(), now=datetime.datetime.now(datetime.timezone.utc))
