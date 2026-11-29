"""Download the official yt-dlp release into jzr's own per-user folder.

As with ffmpeg, nothing outside that folder changes and only ``resolve`` and
``install`` use the network, through the ``fetch`` function they are given.
The file is checked against the release's ``SHA2-256SUMS``, run once in
``yt-dlp-new`` and only then swapped with the old copy, so a failed install
leaves the old copy as it was.

jzr's copy keeps a record of when it last asked for a newer release, so
``jzr download`` can update it about once a week.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from jzr_tools.core.ffmpeg_install import (
    Archive,
    Fetch,
    InstallError,
    _download,
    _reason,
    _remove_tree,
    _swap,
    urlopen_fetch,
)
from jzr_tools.core.paths import data_dir

__all__ = [
    "CHECK_EVERY",
    "HOST",
    "LATEST",
    "Archive",
    "Asset",
    "InstallError",
    "Installed",
    "Release",
    "due_for_check",
    "install",
    "install_dir",
    "installed",
    "manual_route",
    "mark_checked",
    "pick_asset",
    "program_path",
    "remove",
    "resolve",
    "urlopen_fetch",
]

HOST = "github.com/yt-dlp/yt-dlp"
# Redirects to the page of the newest release, .../releases/tag/<version>.
LATEST = "https://github.com/yt-dlp/yt-dlp/releases/latest"
_DOWNLOADS = "https://github.com/yt-dlp/yt-dlp/releases/download/{version}/"
CHECK_EVERY = datetime.timedelta(days=7)

_SUMS = "SHA2-256SUMS"
_RECORD = "jzr-install.json"
_HEX = re.compile(r"^[0-9a-fA-F]{64}$")
_RELEASE_PAGE = re.compile(r"^https://github\.com/yt-dlp/yt-dlp/releases/tag/(\d+(?:\.\d+)*)/?$")


# --- which file ------------------------------------------------------------------


@dataclass(frozen=True)
class Asset:
    name: str
    # Run with the Python jzr runs on (the zipimport file).
    python: bool


_ZIPIMPORT = Asset("yt-dlp", python=True)
_X64 = {"x86_64", "amd64", "x64"}
_ARM64 = {"aarch64", "arm64"}
_X86 = {"x86", "i386", "i486", "i586", "i686"}


def pick_asset(system: str, machine: str, libc: str | None = None) -> Asset:
    """Return the release file for ``platform.system()`` and ``platform.machine()``.

    ``libc`` is ``"musl"`` on musl Linux. A machine without a standalone build
    gets the zipimport file, which runs on any Python.
    """
    system = system.lower()
    machine = machine.lower()
    if system == "windows":
        if machine in _X64:
            return Asset("yt-dlp.exe", python=False)
        if machine in _ARM64:
            return Asset("yt-dlp_arm64.exe", python=False)
        if machine in _X86:
            return Asset("yt-dlp_x86.exe", python=False)
    elif system == "darwin":
        if machine in _X64 or machine in _ARM64:
            return Asset("yt-dlp_macos", python=False)
    elif system == "linux":
        prefix = "yt-dlp_musllinux" if libc == "musl" else "yt-dlp_linux"
        if machine in _X64:
            return Asset(prefix, python=False)
        if machine in _ARM64:
            return Asset(f"{prefix}_aarch64", python=False)
    return _ZIPIMPORT


def manual_route(system: str) -> str:
    """Return the usual way to install yt-dlp by hand on ``system``."""
    lowered = system.lower()
    if lowered == "windows":
        return "winget install yt-dlp.yt-dlp"
    if lowered == "darwin":
        return "brew install yt-dlp"
    return "pip install yt-dlp"


def _yourself() -> str:
    import platform

    return f"Install it yourself: {manual_route(platform.system())}"


def _network_error(error: OSError) -> InstallError:
    return InstallError(f"could not download yt-dlp from {HOST}: {_reason(error)}. {_yourself()}")


def _layout_error(detail: str) -> InstallError:
    return InstallError(
        f"{HOST} has changed the layout of its releases ({detail}), "
        f"so jzr cannot install yt-dlp from it. {_yourself()}"
    )


# --- the newest release -------------------------------------------------------------


@dataclass(frozen=True)
class Release:
    version: str
    archive: Archive


def resolve(asset: Asset, *, fetch: Fetch) -> Release:
    """Find the newest release, with the checksum and size of ``asset``."""
    # The version is only in the URL of the release page; the downloads
    # themselves redirect to storage URLs that do not name it.
    try:
        with fetch(LATEST) as response:
            final = response.url
    except OSError as error:
        raise _network_error(error) from error
    match = _RELEASE_PAGE.match(final or "")
    if match is None:
        raise _layout_error(f"no version in {final}")
    version = match.group(1)
    folder = _DOWNLOADS.format(version=version)

    try:
        with fetch(folder + _SUMS) as response:
            listing = response.read().decode("utf-8", errors="replace")
    except OSError as error:
        raise _network_error(error) from error

    digest = None
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[1].lstrip("*") == asset.name:
            digest = fields[0]
            break
    if digest is None:
        raise _layout_error(f"no checksum for {asset.name} in {_SUMS}")
    if not _HEX.match(digest):
        raise _layout_error(f"no readable checksum for {asset.name}")

    url = folder + asset.name
    try:
        with fetch(url) as response:
            size = response.size
    except OSError as error:
        raise _network_error(error) from error
    return Release(version, Archive(url, asset.name, digest.lower(), size))


# --- jzr's copy -------------------------------------------------------------------------


@dataclass(frozen=True)
class Installed:
    version: str
    path: Path
    asset: str
    sha256: str
    python: bool
    checked: datetime.datetime


def install_dir(environ: Mapping[str, str] | None = None, platform: str | None = None) -> Path:
    """Return the folder ``jzr ytdlp install`` puts yt-dlp in."""
    return data_dir(environ, platform) / "yt-dlp"


def _utc(moment: datetime.datetime) -> datetime.datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=datetime.timezone.utc)
    return moment


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _read_record(directory: Path) -> dict[str, object] | None:
    try:
        record = json.loads((directory / _RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def installed(
    environ: Mapping[str, str] | None = None, platform: str | None = None
) -> Installed | None:
    """Describe jzr's copy from its record, or ``None`` when there is none."""
    directory = install_dir(environ, platform)
    record = _read_record(directory)
    if record is None:
        return None
    try:
        version = record["version"]
        asset = record["asset"]
        sha256 = record["sha256"]
        python = record["python"]
        checked = _utc(datetime.datetime.fromisoformat(str(record["checked"])))
    except (KeyError, TypeError, ValueError):
        return None
    if not all(isinstance(value, str) for value in (version, asset, sha256)):
        return None
    if not isinstance(python, bool) or "/" in asset or "\\" in asset:
        return None
    path = directory / asset
    if not path.is_file():
        return None
    return Installed(version, path, asset, sha256, python, checked)


def program_path(
    environ: Mapping[str, str] | None = None, platform: str | None = None
) -> Path | None:
    """Return jzr's yt-dlp file, or ``None`` when there is no copy."""
    copy = installed(environ, platform)
    return None if copy is None else copy.path


def _default_verify(path: Path, python: bool) -> str:
    """Run the new file once with ``--version``; return what it prints."""
    command = [sys.executable, str(path)] if python else [str(path)]
    try:
        completed = subprocess.run(
            [*command, "--version"], capture_output=True, timeout=120, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InstallError(
            f"the downloaded yt-dlp does not run on this machine ({error}), "
            "so nothing was installed."
        ) from error
    lines = completed.stdout.decode("utf-8", errors="replace").splitlines()
    if completed.returncode != 0 or not lines:
        raise InstallError(
            "the downloaded yt-dlp does not run on this machine "
            f"(exit code {completed.returncode}), so nothing was installed."
        )
    return lines[0].strip()


def install(
    release: Release,
    asset: Asset,
    *,
    fetch: Fetch,
    on_progress: Callable[[int, int | None], None] | None = None,
    environ: Mapping[str, str] | None = None,
    platform: str | None = None,
    verify: Callable[[Path, bool], str] | None = None,
    now: datetime.datetime | None = None,
) -> Installed:
    """Download, check and swap in ``release``; raise ``InstallError``."""
    platform = sys.platform if platform is None else platform
    now = _utc(now) if now is not None else _now()
    root = data_dir(environ, platform)
    final = root / "yt-dlp"
    new = root / "yt-dlp-new"
    old = root / "yt-dlp-old"
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise InstallError(f"could not create {root} ({_reason(error)}).") from error

    # A run that stopped between the two renames left the good copy here.
    if old.exists() and not final.exists():
        os.rename(old, final)
    _remove_tree(new)
    _remove_tree(old)

    done = 0

    def progress(count: int) -> None:
        nonlocal done
        done += count
        if on_progress is not None:
            on_progress(done, release.archive.size)

    try:
        new.mkdir()
        program = new / asset.name
        try:
            _download(release.archive, program, fetch=fetch, progress=progress)
        except OSError as error:
            raise _network_error(error) from error
        if platform != "win32":
            program.chmod(0o755)

        reported = (verify or _default_verify)(program, asset.python)
        if reported != release.version:
            raise InstallError(
                f"the downloaded yt-dlp says it is version {reported or 'unknown'}, "
                f"not {release.version}, so nothing was installed."
            )

        record = {
            "version": release.version,
            "asset": asset.name,
            "sha256": release.archive.sha256,
            "python": asset.python,
            "installed": _now().isoformat(timespec="seconds"),
            "checked": now.isoformat(),
        }
        (new / _RECORD).write_text(json.dumps(record, indent=2), encoding="utf-8")
        _swap(new, final, old, label="yt-dlp")
    except OSError as error:
        raise InstallError(f"could not install yt-dlp into {final} ({_reason(error)}).") from error
    finally:
        _remove_tree(new)

    return Installed(
        release.version, final / asset.name, asset.name, release.archive.sha256, asset.python, now
    )


def remove(environ: Mapping[str, str] | None = None, platform: str | None = None) -> bool:
    """Delete jzr's copy; ``False`` when there was nothing to delete."""
    root = data_dir(environ, platform)
    for leftover in ("yt-dlp-new", "yt-dlp-old"):
        _remove_tree(root / leftover)
    directory = root / "yt-dlp"
    if not directory.exists():
        return False
    import shutil

    try:
        shutil.rmtree(directory)
    except OSError as error:
        raise InstallError(f"could not remove {directory} ({_reason(error)}).") from error
    return True


# --- the update clock ---------------------------------------------------------------------


def due_for_check(copy: Installed, now: datetime.datetime) -> bool:
    """Whether more than a week has passed since ``copy`` last asked for a newer release."""
    return _utc(now) - _utc(copy.checked) > CHECK_EVERY


def mark_checked(
    now: datetime.datetime,
    environ: Mapping[str, str] | None = None,
    platform: str | None = None,
) -> None:
    """Record that jzr's copy was compared with the newest release at ``now``."""
    directory = install_dir(environ, platform)
    record = _read_record(directory)
    if record is None:
        return
    record["checked"] = _utc(now).isoformat()
    target = directory / _RECORD
    temporary = directory / (_RECORD + ".new")
    temporary.write_text(json.dumps(record, indent=2), encoding="utf-8")
    os.replace(temporary, target)
