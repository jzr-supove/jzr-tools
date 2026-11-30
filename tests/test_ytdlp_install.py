"""Tests for the yt-dlp installer: which file for which machine, what it asks
the release page, how a new copy replaces the old one, and the update clock.

Nothing here touches the network or the real per-user folder. Downloads are
served by a fake ``fetch`` from memory and the check that the new copy runs is
replaced by a fake ``verify`` (except in the tests that exercise the default
check on tiny Python scripts). Every install goes into a temporary
``JZR_DATA_DIR`` passed through ``environ``.
"""

from __future__ import annotations

import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest

from jzr_tools.core.ffmpeg_install import Archive, InstallError
from jzr_tools.core.ytdlp_install import (
    Asset,
    Installed,
    Release,
    due_for_check,
    install,
    install_dir,
    installed,
    manual_route,
    mark_checked,
    pick_asset,
    program_path,
    remove,
    resolve,
)

HOST = "github.com/yt-dlp/yt-dlp"
LATEST_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest"
VERSION = "2026.11.23"
RELEASE_PAGE = f"https://github.com/yt-dlp/yt-dlp/releases/tag/{VERSION}"
FOLDER = f"https://github.com/yt-dlp/yt-dlp/releases/download/{VERSION}/"
SUMS_URL = FOLDER + "SHA2-256SUMS"
MANUAL_ROUTES = ("winget install yt-dlp.yt-dlp", "brew install yt-dlp", "pip install yt-dlp")

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 11, 23, 12, 0, 0, tzinfo=UTC)


def sha(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


# --- which file for which machine -----------------------------------------------


class PickAssetTests(unittest.TestCase):
    def test_windows_machines(self) -> None:
        cases = [
            ("Windows", "AMD64", "yt-dlp.exe"),
            ("Windows", "x86_64", "yt-dlp.exe"),
            ("Windows", "ARM64", "yt-dlp_arm64.exe"),
            ("Windows", "aarch64", "yt-dlp_arm64.exe"),
            ("Windows", "x86", "yt-dlp_x86.exe"),
            ("Windows", "i686", "yt-dlp_x86.exe"),
        ]
        for system, machine, name in cases:
            with self.subTest(system=system, machine=machine):
                self.assertEqual(pick_asset(system, machine), Asset(name, python=False))

    def test_macos_has_one_file_for_both_architectures(self) -> None:
        for machine in ("arm64", "x86_64", "aarch64", "AMD64"):
            with self.subTest(machine=machine):
                self.assertEqual(pick_asset("Darwin", machine), Asset("yt-dlp_macos", python=False))

    def test_linux_glibc_machines(self) -> None:
        cases = [
            ("x86_64", "yt-dlp_linux"),
            ("AMD64", "yt-dlp_linux"),
            ("aarch64", "yt-dlp_linux_aarch64"),
            ("arm64", "yt-dlp_linux_aarch64"),
        ]
        for machine, name in cases:
            for libc in (None, "glibc"):
                with self.subTest(machine=machine, libc=libc):
                    self.assertEqual(pick_asset("Linux", machine, libc), Asset(name, python=False))

    def test_linux_musl_machines(self) -> None:
        cases = [
            ("x86_64", "yt-dlp_musllinux"),
            ("aarch64", "yt-dlp_musllinux_aarch64"),
            ("arm64", "yt-dlp_musllinux_aarch64"),
        ]
        for machine, name in cases:
            with self.subTest(machine=machine):
                self.assertEqual(pick_asset("Linux", machine, "musl"), Asset(name, python=False))

    def test_the_libc_does_not_matter_off_linux(self) -> None:
        self.assertEqual(pick_asset("Windows", "AMD64", "musl").name, "yt-dlp.exe")
        self.assertEqual(pick_asset("Darwin", "arm64", "musl").name, "yt-dlp_macos")

    def test_unknown_machines_get_the_python_zipimport_file(self) -> None:
        cases = [
            ("Linux", "armv7l", None),
            ("Linux", "i686", None),
            ("Linux", "riscv64", None),
            ("Linux", "riscv64", "musl"),
            ("FreeBSD", "amd64", None),
            ("Darwin", "ppc", None),
            ("", "", None),
        ]
        for system, machine, libc in cases:
            with self.subTest(system=system, machine=machine, libc=libc):
                self.assertEqual(pick_asset(system, machine, libc), Asset("yt-dlp", python=True))


class ManualRouteTests(unittest.TestCase):
    def test_one_route_per_system(self) -> None:
        self.assertEqual(manual_route("Windows"), "winget install yt-dlp.yt-dlp")
        self.assertEqual(manual_route("Darwin"), "brew install yt-dlp")
        self.assertEqual(manual_route("Linux"), "pip install yt-dlp")
        self.assertEqual(manual_route("FreeBSD"), "pip install yt-dlp")


# --- fake downloads ---------------------------------------------------------------


class FakeResponse:
    def __init__(self, url: str, data: bytes, size: int | None) -> None:
        self.url = url
        self.size = size
        self._data = io.BytesIO(data)

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self, n: int = -1) -> bytes:
        return self._data.read(n)


class FakeFetch:
    """A ``fetch`` answering from a dict of url -> (body, final url or None, size).

    A url that is not in the dict fails like a network error.
    """

    def __init__(self, pages: dict[str, tuple]) -> None:
        self.pages = pages
        self.calls: list[str] = []

    def __call__(self, url: str) -> FakeResponse:
        self.calls.append(url)
        if url not in self.pages:
            raise OSError(f"no route to {url}")
        body, final, size = self.pages[url]
        return FakeResponse(final or url, body, size)


def refuse(url: str) -> FakeResponse:
    raise OSError("connection refused")


ASSET_NAMES = [
    "yt-dlp.exe",
    "yt-dlp_arm64.exe",
    "yt-dlp_x86.exe",
    "yt-dlp_macos",
    "yt-dlp_linux",
    "yt-dlp_linux_aarch64",
    "yt-dlp_musllinux",
    "yt-dlp_musllinux_aarch64",
    "yt-dlp",
]


def sums_body(names: list[str] = ASSET_NAMES, newline: str = "\n") -> bytes:
    return "".join(f"{sha(n)}  {n}{newline}" for n in names).encode()


def release_fetch(
    names: list[str] = ASSET_NAMES,
    *,
    size: int | None = 23_600_000,
    sums: bytes | None = None,
    final: str | None = RELEASE_PAGE,
) -> FakeFetch:
    # The latest-release URL redirects to the release page, which names the
    # version; the checksum list sits in that release's download folder.
    pages: dict[str, tuple] = {
        LATEST_URL: (b"<html>release page</html>", final, None),
        SUMS_URL: (sums if sums is not None else sums_body(names), None, None),
    }
    for name in names:
        pages[FOLDER + name] = (b"", None, size)
    return FakeFetch(pages)


class ResolveTests(unittest.TestCase):
    def test_the_version_comes_from_the_redirected_release_page(self) -> None:
        release = resolve(Asset("yt-dlp.exe", False), fetch=release_fetch())
        self.assertEqual(release.version, VERSION)

    def test_the_archive_is_the_asset_with_its_checksum_and_size(self) -> None:
        for name in ("yt-dlp.exe", "yt-dlp_linux", "yt-dlp_musllinux_aarch64", "yt-dlp"):
            with self.subTest(asset=name):
                fetch = release_fetch()
                release = resolve(Asset(name, name == "yt-dlp"), fetch=fetch)
                self.assertEqual(release.archive.name, name)
                self.assertEqual(release.archive.sha256, sha(name))
                self.assertEqual(release.archive.size, 23_600_000)
                self.assertTrue(release.archive.url.endswith("/" + name))
                self.assertIn(VERSION, release.archive.url)
                self.assertTrue(release.archive.url.startswith("https://" + HOST))
                self.assertIn(SUMS_URL, fetch.calls)

    def test_a_checksum_list_with_windows_line_endings_is_read(self) -> None:
        fetch = release_fetch(sums=sums_body(newline="\r\n"))
        release = resolve(Asset("yt-dlp.exe", False), fetch=fetch)
        self.assertEqual(release.archive.sha256, sha("yt-dlp.exe"))

    def test_an_unknown_size_stays_unknown(self) -> None:
        release = resolve(Asset("yt-dlp.exe", False), fetch=release_fetch(size=None))
        self.assertIsNone(release.archive.size)

    def test_a_line_with_bad_hex_is_refused(self) -> None:
        for bad in ("zz" * 32, "ab" * 31, "ab" * 33, ""):
            with self.subTest(hex=bad[:6]):
                body = f"{bad}  yt-dlp.exe\n".encode()
                with self.assertRaises(InstallError) as caught:
                    resolve(Asset("yt-dlp.exe", False), fetch=release_fetch(sums=body))
                self.assertIn(HOST, str(caught.exception))

    def test_a_list_without_a_line_for_the_asset_is_refused(self) -> None:
        names = [n for n in ASSET_NAMES if n != "yt-dlp.exe"]
        with self.assertRaises(InstallError) as caught:
            resolve(Asset("yt-dlp.exe", False), fetch=release_fetch(names))
        self.assertIn(HOST, str(caught.exception))

    def test_a_name_that_only_starts_like_the_asset_is_not_a_match(self) -> None:
        body = f"{sha('x')}  yt-dlp.exe.sig\n{sha('y')}  yt-dlp_x86.exe\n".encode()
        with self.assertRaises(InstallError):
            resolve(Asset("yt-dlp.exe", False), fetch=release_fetch(sums=body))

    def test_an_empty_or_unreadable_list_is_refused(self) -> None:
        for body in (b"", b"<html>not a checksum list</html>\n"):
            with self.subTest(body=body):
                with self.assertRaises(InstallError) as caught:
                    resolve(Asset("yt-dlp.exe", False), fetch=release_fetch(sums=body))
                self.assertIn(HOST, str(caught.exception))

    def test_a_url_without_a_version_is_refused(self) -> None:
        for final in (
            None,
            LATEST_URL,
            "https://github.com/yt-dlp/yt-dlp/releases/tag/nightly",
            "https://release-assets.githubusercontent.com/github-production-release-asset/1/2?filename=SHA2-256SUMS",
        ):
            with self.subTest(final=final):
                with self.assertRaises(InstallError) as caught:
                    resolve(Asset("yt-dlp.exe", False), fetch=release_fetch(final=final))
                self.assertIn(HOST, str(caught.exception))

    def test_a_network_failure_names_the_host_the_reason_and_a_manual_route(self) -> None:
        with self.assertRaises(InstallError) as caught:
            resolve(Asset("yt-dlp.exe", False), fetch=refuse)
        message = str(caught.exception)
        self.assertIn(HOST, message)
        self.assertIn("connection refused", message)
        self.assertTrue(any(route in message for route in MANUAL_ROUTES), message)
        self.assertNotIn("Traceback", message)

    def test_a_failure_while_asking_for_the_size_is_an_install_error(self) -> None:
        fetch = FakeFetch(
            {LATEST_URL: (b"", RELEASE_PAGE, None), SUMS_URL: (sums_body(), None, None)}
        )
        with self.assertRaises(InstallError) as caught:
            resolve(Asset("yt-dlp.exe", False), fetch=fetch)
        self.assertIn(HOST, str(caught.exception))


# --- installing -----------------------------------------------------------------------


PROGRAM = b"MZ pretend yt-dlp program bytes"


def release_of(
    data: bytes = PROGRAM,
    *,
    name: str = "yt-dlp.exe",
    version: str = VERSION,
    declared_sha: str | None = None,
) -> tuple[Release, FakeFetch]:
    url = FOLDER + name
    archive = Archive(url, name, declared_sha or sha(data), len(data))
    return Release(version, archive), FakeFetch({url: (data, None, len(data))})


class FakeVerify:
    """A stand-in for "does the new copy run"; records what it was given."""

    def __init__(
        self, version: str = VERSION, error: Exception | None = None, watch: Path | None = None
    ) -> None:
        self.version = version
        self.error = error
        self.watch = watch
        self.calls: list[dict[str, object]] = []

    def __call__(self, path: Path, python: bool) -> str:
        path = Path(path)
        self.calls.append(
            {
                "path": path,
                "python": python,
                "content": path.read_bytes() if path.exists() else None,
                "watched_still_there": self.watch is not None and self.watch.exists(),
            }
        )
        if self.error is not None:
            raise self.error
        return self.version


def snapshot(root: Path) -> dict[str, object]:
    found: dict[str, object] = {}
    for path in sorted(root.rglob("*")):
        key = path.relative_to(root).as_posix()
        found[key] = "dir" if path.is_dir() else path.read_bytes()
    return found


def leftovers(root: Path) -> list[str]:
    bad = []
    for path in root.rglob("*"):
        if path.name in ("yt-dlp-new", "yt-dlp-old") or path.name.endswith(".part"):
            bad.append(path.relative_to(root).as_posix())
    return bad


class InstallTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.data = self.root / "data"
        self.environ = {"JZR_DATA_DIR": str(self.data)}
        self.dest = self.data / "yt-dlp"

    def run_install(self, release, fetch, *, asset=None, verify=None, now=NOW, platform="win32"):  # noqa: ANN001, ANN201
        return install(
            release,
            asset or Asset(release.archive.name, False),
            fetch=fetch,
            environ=self.environ,
            platform=platform,
            verify=verify or FakeVerify(release.version),
            now=now,
        )

    def previous_install(self) -> Path:
        """Install a first copy (an older version) and return its program path."""
        release, fetch = release_of(b"old program", version="2026.01.01")
        self.run_install(release, fetch, verify=FakeVerify("2026.01.01"))
        return self.dest / "yt-dlp.exe"


class InstallSuccessTests(InstallTestCase):
    def test_the_program_lands_in_the_install_folder_and_the_result_describes_it(self) -> None:
        release, fetch = release_of()
        result = self.run_install(release, fetch)
        self.assertEqual(result.version, VERSION)
        self.assertEqual(Path(result.path), self.dest / "yt-dlp.exe")
        self.assertEqual(result.asset, "yt-dlp.exe")
        self.assertEqual(result.sha256, sha(PROGRAM))
        self.assertIs(result.python, False)
        self.assertEqual(result.checked, NOW)
        self.assertEqual((self.dest / "yt-dlp.exe").read_bytes(), PROGRAM)

    def test_install_dir_is_yt_dlp_inside_the_data_dir(self) -> None:
        for platform in ("win32", "darwin", "linux"):
            with self.subTest(platform=platform):
                self.assertEqual(
                    install_dir({"JZR_DATA_DIR": "data"}, platform), Path("data") / "yt-dlp"
                )

    def test_the_record_file_says_what_was_installed(self) -> None:
        release, fetch = release_of()
        self.run_install(release, fetch)
        record = json.loads((self.dest / "jzr-install.json").read_text(encoding="utf-8"))
        self.assertEqual(record["version"], VERSION)
        self.assertEqual(record["asset"], "yt-dlp.exe")
        self.assertEqual(record["sha256"], sha(PROGRAM))
        self.assertIs(record["python"], False)
        self.assertEqual(datetime.datetime.fromisoformat(record["checked"]), NOW)
        datetime.datetime.fromisoformat(record["installed"])

    def test_installed_reads_the_record_back(self) -> None:
        self.assertIsNone(installed(self.environ, "win32"))
        release, fetch = release_of()
        result = self.run_install(release, fetch)
        found = installed(self.environ, "win32")
        self.assertEqual(found, result)
        self.assertIsNotNone(found.checked.tzinfo)

    def test_program_path_follows_the_record(self) -> None:
        self.assertIsNone(program_path(self.environ, "win32"))
        release, fetch = release_of()
        self.run_install(release, fetch)
        self.assertEqual(program_path(self.environ, "win32"), self.dest / "yt-dlp.exe")

    def test_a_python_asset_is_recorded_as_python(self) -> None:
        script = b"print('2026.11.23')\n"
        release, fetch = release_of(script, name="yt-dlp")
        self.run_install(release, fetch, asset=Asset("yt-dlp", True))
        found = installed(self.environ, "win32")
        self.assertIs(found.python, True)
        self.assertEqual(found.asset, "yt-dlp")
        self.assertEqual(found.path, self.dest / "yt-dlp")
        self.assertEqual(program_path(self.environ, "win32"), self.dest / "yt-dlp")

    def test_the_new_copy_is_checked_beside_the_final_folder_before_the_swap(self) -> None:
        marker = self.previous_install()
        verify = FakeVerify(watch=marker)
        release, fetch = release_of()
        self.run_install(release, fetch, verify=verify)
        (call,) = verify.calls
        self.assertNotEqual(Path(call["path"]).parent, self.dest)
        self.assertEqual(Path(call["path"]).name, "yt-dlp.exe")
        self.assertEqual(call["content"], PROGRAM)
        self.assertIs(call["python"], False)
        self.assertTrue(call["watched_still_there"], "old copy was gone before the check ran")

    def test_verify_is_told_whether_the_file_is_a_python_script(self) -> None:
        verify = FakeVerify()
        release, fetch = release_of(b"print(1)\n", name="yt-dlp")
        self.run_install(release, fetch, asset=Asset("yt-dlp", True), verify=verify)
        self.assertIs(verify.calls[0]["python"], True)

    @unittest.skipIf(os.name == "nt", "file modes mean little on Windows")
    def test_the_program_is_made_executable_off_windows(self) -> None:
        release, fetch = release_of(name="yt-dlp_linux")
        self.run_install(release, fetch, platform="linux")
        mode = stat.S_IMODE((self.dest / "yt-dlp_linux").stat().st_mode)
        self.assertEqual(mode, 0o755)

    def test_a_second_install_replaces_the_first(self) -> None:
        first = self.previous_install()
        self.assertEqual(first.read_bytes(), b"old program")
        self.assertEqual(installed(self.environ, "win32").version, "2026.01.01")

        release, fetch = release_of(b"newer program")
        self.run_install(release, fetch)
        self.assertEqual((self.dest / "yt-dlp.exe").read_bytes(), b"newer program")
        found = installed(self.environ, "win32")
        self.assertEqual(found.version, VERSION)
        self.assertEqual(found.sha256, sha(b"newer program"))
        self.assertEqual(sorted(os.listdir(self.data)), ["yt-dlp"])
        self.assertEqual(sorted(os.listdir(self.dest)), ["jzr-install.json", "yt-dlp.exe"])

    def test_a_second_install_with_another_asset_leaves_only_the_new_file(self) -> None:
        self.previous_install()
        release, fetch = release_of(b"x86 build", name="yt-dlp_x86.exe")
        self.run_install(release, fetch)
        self.assertEqual(sorted(os.listdir(self.dest)), ["jzr-install.json", "yt-dlp_x86.exe"])
        self.assertEqual(program_path(self.environ, "win32"), self.dest / "yt-dlp_x86.exe")

    def test_no_working_folders_are_left_after_a_success(self) -> None:
        self.previous_install()
        release, fetch = release_of()
        self.run_install(release, fetch)
        self.assertEqual(sorted(os.listdir(self.data)), ["yt-dlp"])
        self.assertEqual(leftovers(self.data), [])

    def test_a_damaged_record_reads_as_not_installed(self) -> None:
        self.dest.mkdir(parents=True)
        for text in ("{not json", "[]", "{}", ""):
            with self.subTest(text=text):
                (self.dest / "jzr-install.json").write_text(text, encoding="utf-8")
                self.assertIsNone(installed(self.environ, "win32"))

    def test_defaults_come_from_the_process_environment(self) -> None:
        from unittest import mock

        release, fetch = release_of()
        with mock.patch.dict(os.environ, {"JZR_DATA_DIR": str(self.data)}):
            install(release, Asset("yt-dlp.exe", False), fetch=fetch, verify=FakeVerify(), now=NOW)
            self.assertEqual(install_dir(), self.dest)
            self.assertEqual(installed().version, VERSION)
            self.assertTrue(remove())
        self.assertFalse(self.dest.exists())


class InstallDefaultVerifyTests(InstallTestCase):
    """The default check runs the new file with ``--version`` (Python scripts via the running Python)."""

    def test_a_python_script_that_prints_the_release_version_installs(self) -> None:
        script = (
            b"import sys\n"
            b"print('2026.11.23' if sys.argv[1:] == ['--version'] else 'wrong arguments')\n"
        )
        release, fetch = release_of(script, name="yt-dlp")
        result = install(
            release,
            Asset("yt-dlp", True),
            fetch=fetch,
            environ=self.environ,
            platform="win32",
            now=NOW,
        )
        self.assertEqual(result.version, VERSION)
        self.assertEqual(installed(self.environ, "win32").version, VERSION)

    def test_a_script_that_prints_another_version_installs_nothing(self) -> None:
        release, fetch = release_of(b"print('2026.11.01')\n", name="yt-dlp")
        with self.assertRaises(InstallError):
            install(
                release,
                Asset("yt-dlp", True),
                fetch=fetch,
                environ=self.environ,
                platform="win32",
                now=NOW,
            )
        self.assertIsNone(installed(self.environ, "win32"))
        self.assertEqual(leftovers(self.root), [])

    def test_a_script_that_fails_installs_nothing(self) -> None:
        release, fetch = release_of(b"raise SystemExit(3)\n", name="yt-dlp")
        marker = self.previous_install_for_script()
        before = snapshot(self.root)
        with self.assertRaises(InstallError):
            install(
                release,
                Asset("yt-dlp", True),
                fetch=fetch,
                environ=self.environ,
                platform="win32",
                now=NOW,
            )
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(marker.read_bytes(), b"print('2026.01.01')\n")

    def test_a_file_that_is_not_a_program_installs_nothing(self) -> None:
        name = "yt-dlp.exe" if os.name == "nt" else "yt-dlp_linux"
        platform = "win32" if os.name == "nt" else "linux"
        release, fetch = release_of(b"\x00\x01 junk, not an executable \xff", name=name)
        with self.assertRaises(InstallError):
            install(
                release,
                Asset(name, False),
                fetch=fetch,
                environ=self.environ,
                platform=platform,
                now=NOW,
            )
        self.assertIsNone(installed(self.environ, platform))
        self.assertEqual(leftovers(self.root), [])

    def previous_install_for_script(self) -> Path:
        release, fetch = release_of(b"print('2026.01.01')\n", name="yt-dlp", version="2026.01.01")
        self.run_install(
            release, fetch, asset=Asset("yt-dlp", True), verify=FakeVerify("2026.01.01")
        )
        return self.dest / "yt-dlp"


class InstallFailureTests(InstallTestCase):
    """Every failure leaves the previous copy and the data folder as they were."""

    def assert_fails_and_changes_nothing(self, release, fetch, *, verify=None, contains=None):  # noqa: ANN001, ANN201
        marker = self.previous_install()
        before = snapshot(self.root)
        with self.assertRaises(InstallError) as caught:
            self.run_install(release, fetch, verify=verify)
        if contains is not None:
            self.assertIn(contains, str(caught.exception))
        self.assertEqual(snapshot(self.root), before, "files changed by a failed install")
        self.assertEqual(marker.read_bytes(), b"old program")
        self.assertEqual(installed(self.environ, "win32").version, "2026.01.01")
        self.assertEqual(sorted(os.listdir(self.data)), ["yt-dlp"])
        return caught.exception

    def test_a_checksum_mismatch_installs_nothing_and_keeps_the_old_copy(self) -> None:
        release, fetch = release_of(declared_sha="0" * 64)
        verify = FakeVerify()
        self.assert_fails_and_changes_nothing(release, fetch, verify=verify, contains="yt-dlp.exe")
        self.assertEqual(verify.calls, [], "a file that failed its checksum was run")

    def test_a_checksum_mismatch_with_no_previous_copy_leaves_nothing(self) -> None:
        release, fetch = release_of(declared_sha="1" * 64)
        with self.assertRaises(InstallError):
            self.run_install(release, fetch)
        self.assertIsNone(installed(self.environ, "win32"))
        self.assertIsNone(program_path(self.environ, "win32"))
        self.assertEqual(leftovers(self.data) if self.data.exists() else [], [])
        self.assertEqual(sorted(os.listdir(self.data)) if self.data.exists() else [], [])

    def test_a_check_that_reports_another_version_installs_nothing(self) -> None:
        release, fetch = release_of()
        error = self.assert_fails_and_changes_nothing(
            release, fetch, verify=FakeVerify("2026.11.22")
        )
        text = str(error)
        self.assertTrue(VERSION in text or "2026.11.22" in text, text)

    def test_a_check_that_raises_keeps_its_message_and_installs_nothing(self) -> None:
        release, fetch = release_of()
        verify = FakeVerify(error=InstallError("the new yt-dlp does not run"))
        self.assert_fails_and_changes_nothing(
            release, fetch, verify=verify, contains="the new yt-dlp does not run"
        )
        self.assertEqual(len(verify.calls), 1)

    def test_a_network_error_installs_nothing(self) -> None:
        release, _ = release_of()
        self.assert_fails_and_changes_nothing(release, refuse)

    def test_a_download_that_fails_midway_installs_nothing(self) -> None:
        release, _ = release_of()

        def failing(url: str) -> FakeResponse:
            response = FakeResponse(url, b"", len(PROGRAM))

            def read(n: int = -1) -> bytes:
                raise OSError("connection reset")

            response.read = read  # type: ignore[method-assign]
            return response

        self.assert_fails_and_changes_nothing(release, failing)

    def test_a_truncated_download_installs_nothing(self) -> None:
        release, fetch = release_of()
        fetch.pages[release.archive.url] = (PROGRAM[:5], None, len(PROGRAM))
        self.assert_fails_and_changes_nothing(release, fetch)

    def test_no_working_folders_or_part_files_remain_after_a_failure(self) -> None:
        release, fetch = release_of(declared_sha="2" * 64)
        self.previous_install()
        with self.assertRaises(InstallError):
            self.run_install(release, fetch)
        self.assertEqual(leftovers(self.data), [])


class RemoveTests(InstallTestCase):
    def test_remove_deletes_the_install_folder_and_forgets_the_copy(self) -> None:
        release, fetch = release_of()
        self.run_install(release, fetch)
        self.assertTrue(remove(self.environ, "win32"))
        self.assertFalse(self.dest.exists())
        self.assertIsNone(installed(self.environ, "win32"))
        self.assertIsNone(program_path(self.environ, "win32"))

    def test_remove_says_false_when_nothing_was_there(self) -> None:
        self.assertFalse(remove(self.environ, "win32"))
        self.data.mkdir()
        self.assertFalse(remove(self.environ, "win32"))

    def test_removing_twice_reports_true_then_false(self) -> None:
        release, fetch = release_of()
        self.run_install(release, fetch)
        self.assertTrue(remove(self.environ, "win32"))
        self.assertFalse(remove(self.environ, "win32"))

    def test_remove_leaves_the_rest_of_the_data_folder_alone(self) -> None:
        release, fetch = release_of()
        self.run_install(release, fetch)
        other = self.data / "ffmpeg"
        other.mkdir()
        (other / "keep.txt").write_text("keep", encoding="utf-8")
        remove(self.environ, "win32")
        self.assertEqual((other / "keep.txt").read_text(encoding="utf-8"), "keep")


# --- the update clock -------------------------------------------------------------------


def copy_checked_at(when: datetime.datetime) -> Installed:
    return Installed(
        version=VERSION,
        path=Path("yt-dlp.exe"),
        asset="yt-dlp.exe",
        sha256="0" * 64,
        python=False,
        checked=when,
    )


class DueForCheckTests(unittest.TestCase):
    def test_a_check_is_due_only_after_more_than_seven_days(self) -> None:
        cases = [
            (datetime.timedelta(0), False),
            (datetime.timedelta(days=6, hours=23, minutes=59), False),
            (datetime.timedelta(days=7), False),
            (datetime.timedelta(days=7, seconds=1), True),
            (datetime.timedelta(days=30), True),
        ]
        for age, expected in cases:
            with self.subTest(age=age):
                self.assertIs(due_for_check(copy_checked_at(NOW - age), NOW), expected)

    def test_a_clock_set_back_is_not_due(self) -> None:
        self.assertFalse(due_for_check(copy_checked_at(NOW + datetime.timedelta(days=2)), NOW))


class MarkCheckedTests(InstallTestCase):
    def test_mark_checked_moves_the_clock_and_nothing_else(self) -> None:
        release, fetch = release_of()
        before = self.run_install(release, fetch, now=NOW)
        later = NOW + datetime.timedelta(days=9)
        self.assertTrue(due_for_check(installed(self.environ, "win32"), later))

        mark_checked(later, self.environ, "win32")

        after = installed(self.environ, "win32")
        self.assertEqual(after.checked, later)
        self.assertFalse(due_for_check(after, later))
        self.assertEqual(
            (after.version, after.path, after.asset, after.sha256, after.python),
            (before.version, before.path, before.asset, before.sha256, before.python),
        )
        self.assertEqual((self.dest / "yt-dlp.exe").read_bytes(), PROGRAM)

    def test_a_checked_copy_is_due_again_a_week_later(self) -> None:
        release, fetch = release_of()
        self.run_install(release, fetch, now=NOW)
        mark_checked(NOW + datetime.timedelta(days=1), self.environ, "win32")
        copy = installed(self.environ, "win32")
        self.assertFalse(due_for_check(copy, NOW + datetime.timedelta(days=8)))
        self.assertTrue(due_for_check(copy, NOW + datetime.timedelta(days=8, seconds=1)))


if __name__ == "__main__":
    unittest.main()
