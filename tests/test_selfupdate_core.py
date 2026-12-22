"""Tests for the self-update logic: versions, how jzr was installed, the PyPI
lookup, the once-a-day notice and its cache, and the Windows launcher moves.

Nothing here touches the network, the real per-user folder or the real
``sys.prefix``. PyPI is a fake ``fetch``, the data folder is a temporary
``JZR_DATA_DIR`` passed through ``environ``, and the launcher is a file in a
temporary folder (the moves are plain renames, so they run on every platform).

The cache file is a JSON object with the keys ``latest`` (the newest version
seen), ``checked`` (when jzr last started a check) and ``notified`` (when the
notice was last shown). The times are ISO 8601 text of an aware UTC time.
"""

from __future__ import annotations

import datetime
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from jzr_tools.core import selfupdate
from jzr_tools.core.paths import data_dir
from jzr_tools.core.selfupdate import (
    PACKAGE,
    PYPI_URL,
    Install,
    UpdateError,
    cache_path,
    detect_install,
    is_newer,
    latest_version,
    load_cache,
    maybe_notify,
    move_launcher_aside,
    notice_text,
    parse_version,
    refresh_cache,
    remove_old_launchers,
    restore_launcher,
    should_check,
)

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
HOUR = datetime.timedelta(hours=1)


# --- fake PyPI ------------------------------------------------------------------


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self, n: int = -1) -> bytes:
        return self._body if n < 0 else self._body[:n]


class FakeFetch:
    """A ``fetch`` that answers every url with ``body`` (or raises ``error``)."""

    def __init__(self, body: bytes | str = b"", error: BaseException | None = None) -> None:
        self.body = body.encode() if isinstance(body, str) else body
        self.error = error
        self.calls: list[str] = []

    def __call__(self, url: str) -> FakeResponse:
        self.calls.append(url)
        if self.error is not None:
            raise self.error
        return FakeResponse(self.body)


def pypi(version: object) -> str:
    return json.dumps({"info": {"name": "jzr-tools", "version": version}, "releases": {}})


# --- versions -------------------------------------------------------------------


class ConstantsTests(unittest.TestCase):
    def test_the_package_and_the_pypi_address(self) -> None:
        self.assertEqual(PACKAGE, "jzr-tools")
        self.assertEqual(PYPI_URL, "https://pypi.org/pypi/jzr-tools/json")


class ParseVersionTests(unittest.TestCase):
    def test_release_numbers_become_a_tuple_of_integers(self) -> None:
        self.assertEqual(parse_version("0.5.0"), (0, 5, 0))
        self.assertEqual(parse_version("0.10.0"), (0, 10, 0))
        self.assertEqual(parse_version("12.3"), (12, 3))

    def test_dev_and_pre_release_suffixes_are_dropped(self) -> None:
        for text in ("0.6.0.dev3", "0.6.0rc1", "0.6.0a2", "0.6.0b1", "0.6.0.dev0+g1234abc"):
            with self.subTest(text=text):
                self.assertEqual(parse_version(text), (0, 6, 0))

    def test_text_that_is_not_a_version_gives_none(self) -> None:
        for text in ("", "banana", "latest", "v", ".", "..", "x.y.z"):
            with self.subTest(text=text):
                self.assertIsNone(parse_version(text))


class IsNewerTests(unittest.TestCase):
    def test_numbers_are_compared_as_numbers_not_as_text(self) -> None:
        self.assertTrue(is_newer("0.10.0", "0.9.2"))
        self.assertFalse(is_newer("0.9.2", "0.10.0"))

    def test_the_same_version_is_not_newer(self) -> None:
        self.assertFalse(is_newer("0.5.0", "0.5.0"))

    def test_an_older_latest_is_not_newer(self) -> None:
        self.assertFalse(is_newer("0.4.9", "0.5.0"))

    def test_each_part_of_the_release_counts(self) -> None:
        self.assertTrue(is_newer("1.0.0", "0.99.99"))
        self.assertTrue(is_newer("0.6.0", "0.5.9"))
        self.assertTrue(is_newer("0.5.1", "0.5.0"))

    def test_a_dev_or_pre_release_suffix_on_the_installed_version_is_ignored(self) -> None:
        # 0.6.0.dev1 counts as 0.6.0, so the 0.6.0 release is not news.
        self.assertFalse(is_newer("0.6.0", "0.6.0.dev1"))
        self.assertFalse(is_newer("0.6.0", "0.6.0rc2"))
        self.assertTrue(is_newer("0.6.1", "0.6.0.dev1"))

    def test_a_latest_that_does_not_parse_is_never_newer(self) -> None:
        self.assertFalse(is_newer("banana", "0.5.0"))
        self.assertFalse(is_newer("", "0.5.0"))


# --- the PyPI lookup ------------------------------------------------------------


class LatestVersionTests(unittest.TestCase):
    def test_returns_info_version_from_the_pypi_address(self) -> None:
        fetch = FakeFetch(pypi("0.6.0"))
        self.assertEqual(latest_version(fetch), "0.6.0")
        self.assertEqual(fetch.calls, [PYPI_URL])

    def test_a_network_error_is_an_update_error_naming_the_reason(self) -> None:
        fetch = FakeFetch(error=OSError("no route to host"))
        with self.assertRaises(UpdateError) as caught:
            latest_version(fetch)
        self.assertIn("no route to host", str(caught.exception))

    def test_a_timeout_is_an_update_error(self) -> None:
        with self.assertRaises(UpdateError):
            latest_version(FakeFetch(error=TimeoutError("timed out")))

    def test_an_answer_that_is_not_json_is_an_update_error(self) -> None:
        for body in ("<html>Bad gateway</html>", "", "{"):
            with self.subTest(body=body):
                with self.assertRaises(UpdateError):
                    latest_version(FakeFetch(body))

    def test_json_without_a_version_is_an_update_error(self) -> None:
        bodies = {
            "a list": "[]",
            "no info": json.dumps({"releases": {}}),
            "info is not an object": json.dumps({"info": "x"}),
            "no version": json.dumps({"info": {"name": "jzr-tools"}}),
            "version is null": pypi(None),
            "version is a number": pypi(6),
            "version is empty": pypi(""),
        }
        for label, body in bodies.items():
            with self.subTest(label=label):
                with self.assertRaises(UpdateError):
                    latest_version(FakeFetch(body))

    def test_a_version_that_does_not_parse_is_an_update_error(self) -> None:
        with self.assertRaises(UpdateError):
            latest_version(FakeFetch(pypi("banana")))

    def test_a_pre_release_number_is_accepted_as_given(self) -> None:
        self.assertEqual(latest_version(FakeFetch(pypi("1.0.0rc1"))), "1.0.0rc1")


# --- how jzr was installed ------------------------------------------------------


class DetectInstallTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def prefix(self, *parts: str, files: tuple[str, ...] = ()) -> Path:
        folder = self.root.joinpath(*parts) if parts else self.root / "venv"
        folder.mkdir(parents=True, exist_ok=True)
        for name in files:
            (folder / name).write_text("", encoding="utf-8")
        return folder

    def test_a_direct_url_means_a_source_install_with_no_command(self) -> None:
        direct = json.dumps(
            {"url": "file:///home/me/jzr-tools-src", "dir_info": {"editable": True}}
        )
        install = detect_install(self.prefix(), direct)
        self.assertEqual(install.kind, "source")
        self.assertIsNone(install.command)
        self.assertIn("jzr-tools-src", install.hint)

    def test_any_direct_url_file_counts_even_one_without_a_url(self) -> None:
        install = detect_install(self.prefix(), "{}")
        self.assertEqual(install.kind, "source")
        self.assertIsNone(install.command)
        self.assertTrue(install.hint)

    def test_source_wins_over_every_other_marker(self) -> None:
        prefix = self.prefix(
            "cache", "archive-v0", "abc", files=("uv-receipt.toml", "pipx_metadata.json")
        )
        self.assertEqual(detect_install(prefix, "{}").kind, "source")

    def test_a_prefix_inside_the_uv_cache_is_uvx_and_says_to_run_uvx_latest(self) -> None:
        prefix = self.prefix("uv", "archive-v0", "Xy12Ab")
        install = detect_install(prefix, None)
        self.assertEqual(install.kind, "uvx")
        self.assertIsNone(install.command)
        self.assertIn("uvx jzr-tools@latest", install.hint)

    def test_uvx_is_found_from_the_path_even_when_the_folder_does_not_exist(self) -> None:
        prefix = self.root / "nowhere" / "archive-v0" / "abc"
        self.assertFalse(prefix.exists())
        self.assertEqual(detect_install(prefix, None).kind, "uvx")

    def test_uvx_wins_over_a_receipt_and_pipx_metadata(self) -> None:
        prefix = self.prefix(
            "uv", "archive-v0", "abc", files=("uv-receipt.toml", "pipx_metadata.json")
        )
        self.assertEqual(detect_install(prefix, None).kind, "uvx")

    def test_a_part_that_only_contains_archive_v0_is_not_the_uv_cache(self) -> None:
        prefix = self.prefix("my-archive-v0-copy", "venv")
        self.assertEqual(detect_install(prefix, None).kind, "other")

    def test_a_uv_receipt_means_uv_tool_upgrade(self) -> None:
        prefix = self.prefix("tools", "jzr-tools", files=("uv-receipt.toml",))
        install = detect_install(prefix, None)
        self.assertEqual(install.kind, "uv")
        self.assertEqual(install.command, ("uv", "tool", "upgrade", "jzr-tools"))

    def test_pipx_metadata_means_pipx_upgrade(self) -> None:
        prefix = self.prefix("pipx", "venvs", "jzr-tools", files=("pipx_metadata.json",))
        install = detect_install(prefix, None)
        self.assertEqual(install.kind, "pipx")
        self.assertEqual(install.command, ("pipx", "upgrade", "jzr-tools"))

    def test_uv_is_checked_before_pipx(self) -> None:
        prefix = self.prefix("both", files=("uv-receipt.toml", "pipx_metadata.json"))
        self.assertEqual(detect_install(prefix, None).kind, "uv")

    def test_anything_else_prints_the_pip_line_for_this_interpreter(self) -> None:
        install = detect_install(self.prefix(), None)
        self.assertEqual(install.kind, "other")
        self.assertIsNone(install.command)
        self.assertIn(f"{sys.executable} -m pip install --upgrade jzr-tools", install.hint)

    def test_only_uv_and_pipx_have_a_command_to_run(self) -> None:
        cases = {
            "source": self.prefix("a"),
            "uvx": self.prefix("b", "archive-v0", "x"),
            "uv": self.prefix("c", files=("uv-receipt.toml",)),
            "pipx": self.prefix("d", files=("pipx_metadata.json",)),
            "other": self.prefix("e"),
        }
        for kind, prefix in cases.items():
            with self.subTest(kind=kind):
                install = detect_install(prefix, "{}" if kind == "source" else None)
                self.assertEqual(install.kind, kind)
                self.assertEqual(install.command is not None, kind in ("uv", "pipx"))

    def test_install_is_a_frozen_record(self) -> None:
        install = detect_install(self.prefix(), None)
        self.assertIsInstance(install, Install)
        with self.assertRaises(AttributeError):
            install.kind = "uv"  # type: ignore[misc]


class FakeDistribution:
    def __init__(self, direct_url: str | None) -> None:
        self._direct_url = direct_url

    def read_text(self, name: str) -> str | None:
        return self._direct_url if name == "direct_url.json" else None


class CurrentInstallTests(unittest.TestCase):
    """``current_install`` reads ``sys.prefix`` and ``importlib.metadata.distribution``."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.prefix = Path(tmp.name)

    def current(self, distribution: object) -> Install:
        patched = mock.patch("importlib.metadata.distribution")
        with patched as distribution_mock, mock.patch.object(sys, "prefix", str(self.prefix)):
            if isinstance(distribution, BaseException):
                distribution_mock.side_effect = distribution
            else:
                distribution_mock.return_value = distribution
            return selfupdate.current_install()

    def test_reads_the_prefix_and_the_distribution_metadata(self) -> None:
        (self.prefix / "pipx_metadata.json").write_text("{}", encoding="utf-8")
        install = self.current(FakeDistribution(None))
        self.assertEqual(install.kind, "pipx")
        self.assertEqual(install.command, ("pipx", "upgrade", "jzr-tools"))

    def test_a_direct_url_in_the_metadata_makes_it_a_source_install(self) -> None:
        (self.prefix / "uv-receipt.toml").write_text("", encoding="utf-8")
        install = self.current(FakeDistribution('{"url": "file:///src/jzr-tools"}'))
        self.assertEqual(install.kind, "source")

    def test_a_missing_distribution_counts_as_no_direct_url(self) -> None:
        import importlib.metadata

        (self.prefix / "uv-receipt.toml").write_text("", encoding="utf-8")
        install = self.current(importlib.metadata.PackageNotFoundError("jzr-tools"))
        self.assertEqual(install.kind, "uv")


# --- the notice text and when it may be shown -----------------------------------


class NoticeTextTests(unittest.TestCase):
    def test_the_line_is_exactly_the_documented_one(self) -> None:
        self.assertEqual(
            notice_text("0.6.0", "0.5.0"), "jzr 0.6.0 is out (you have 0.5.0). Run: jzr update"
        )


class ShouldCheckTests(unittest.TestCase):
    def check(
        self,
        environ: dict[str, str] | None = None,
        tty: bool = True,
        argv: list[str] | None = None,
    ) -> bool:
        # A folder that is never made: the developer's own settings are not read.
        with tempfile.TemporaryDirectory() as folder:
            environ = {"JZR_CONFIG_DIR": folder, **(environ or {})}
            return should_check(environ, tty, ["image", "info"] if argv is None else argv)

    def test_an_ordinary_call_in_a_terminal_may_check(self) -> None:
        self.assertTrue(self.check())

    def test_a_call_without_arguments_may_check(self) -> None:
        self.assertTrue(self.check(argv=[]))

    def test_the_off_switch_stops_it(self) -> None:
        self.assertFalse(self.check({"JZR_NO_UPDATE_CHECK": "1"}))
        self.assertFalse(self.check({"JZR_NO_UPDATE_CHECK": "yes"}))

    def test_an_empty_off_switch_does_not_stop_it(self) -> None:
        self.assertTrue(self.check({"JZR_NO_UPDATE_CHECK": ""}))

    def test_an_off_switch_set_to_0_does_not_stop_it(self) -> None:
        # jzr's rule for its variables: anything but empty or 0 counts.
        self.assertTrue(self.check({"JZR_NO_UPDATE_CHECK": "0"}))

    def test_ci_stops_it_unless_it_is_empty(self) -> None:
        self.assertFalse(self.check({"CI": "true"}))
        self.assertTrue(self.check({"CI": ""}))
        self.assertTrue(self.check({"CI": "0"}))

    def test_a_stderr_that_is_not_a_terminal_stops_it(self) -> None:
        self.assertFalse(self.check(tty=False))

    def test_shell_completion_stops_it(self) -> None:
        self.assertFalse(self.check({"_JZR_COMPLETE": "bash_complete"}))
        self.assertTrue(self.check({"_JZR_COMPLETE": ""}))

    def test_the_update_command_itself_stops_it(self) -> None:
        self.assertFalse(self.check(argv=["update"]))
        self.assertFalse(self.check(argv=["update", "--check"]))

    def test_the_word_update_later_in_the_call_does_not_stop_it(self) -> None:
        self.assertTrue(self.check(argv=["text", "slug", "update"]))

    def test_unrelated_environment_variables_do_not_stop_it(self) -> None:
        self.assertTrue(self.check({"HOME": "/home/me", "PATH": "/usr/bin"}))


# --- the cache ------------------------------------------------------------------


class CacheFixture(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"  # does not exist yet
        self.environ = {"JZR_DATA_DIR": str(self.data)}
        self.path = cache_path(self.environ)

    def seed(
        self,
        latest: object = "0.6.0",
        checked: datetime.datetime | None = NOW - HOUR,
        notified: datetime.datetime | None = None,
    ) -> None:
        record: dict[str, object] = {"latest": latest}
        if checked is not None:
            record["checked"] = checked.isoformat()
        if notified is not None:
            record["notified"] = notified.isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(record), encoding="utf-8")

    def stored(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def time_of(self, key: str) -> datetime.datetime:
        return datetime.datetime.fromisoformat(self.stored()[key])


class CachePathTests(unittest.TestCase):
    def test_the_file_lives_in_the_data_folder(self) -> None:
        environ = {"JZR_DATA_DIR": "/some/where"}
        self.assertEqual(cache_path(environ).parent, data_dir(environ))

    def test_it_is_a_file_not_the_folder_itself(self) -> None:
        self.assertNotEqual(cache_path({"JZR_DATA_DIR": "/some/where"}), Path("/some/where"))

    def test_without_an_argument_it_reads_the_process_environment(self) -> None:
        with mock.patch.dict(os.environ, {"JZR_DATA_DIR": "/from/os/environ"}):
            self.assertEqual(cache_path().parent, Path("/from/os/environ"))


class LoadCacheTests(CacheFixture):
    def test_a_missing_file_gives_an_empty_cache(self) -> None:
        self.assertEqual(load_cache(self.path), {})

    def test_a_good_file_gives_its_fields(self) -> None:
        self.seed("0.6.0", checked=NOW)
        cache = load_cache(self.path)
        self.assertEqual(cache["latest"], "0.6.0")
        self.assertEqual(datetime.datetime.fromisoformat(cache["checked"]), NOW)

    def test_a_damaged_file_counts_as_missing(self) -> None:
        self.path.parent.mkdir(parents=True)
        for text in ("", "not json", "{", "[1, 2]", '"text"', "null", "\x00\x01\x02"):
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                self.assertEqual(load_cache(self.path), {})

    def test_a_file_of_bytes_that_are_not_text_counts_as_missing(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"\xff\xfe\x00{")
        self.assertEqual(load_cache(self.path), {})

    def test_a_folder_where_the_file_should_be_counts_as_missing(self) -> None:
        self.path.mkdir(parents=True)
        self.assertEqual(load_cache(self.path), {})


class RefreshCacheTests(CacheFixture):
    """What the background process does: ask PyPI and write the answer."""

    def test_a_good_answer_is_stored_as_latest_and_checked(self) -> None:
        refresh_cache(self.path, now=NOW, fetch=FakeFetch(pypi("0.7.0")))
        self.assertEqual(self.stored()["latest"], "0.7.0")
        self.assertEqual(self.time_of("checked"), NOW)

    def test_it_keeps_the_time_the_notice_was_last_shown(self) -> None:
        shown = NOW - 2 * HOUR
        self.seed("0.6.0", checked=NOW - 30 * HOUR, notified=shown)
        refresh_cache(self.path, now=NOW, fetch=FakeFetch(pypi("0.7.0")))
        self.assertEqual(self.time_of("notified"), shown)

    def test_a_failed_check_does_not_raise_and_keeps_the_known_version(self) -> None:
        self.seed("0.6.0", checked=NOW - 30 * HOUR)
        refresh_cache(self.path, now=NOW, fetch=FakeFetch(error=OSError("offline")))
        self.assertEqual(self.stored()["latest"], "0.6.0")

    def test_an_answer_without_a_version_does_not_raise(self) -> None:
        refresh_cache(self.path, now=NOW, fetch=FakeFetch("<html>"))
        self.assertIsNone(load_cache(self.path).get("latest"))

    def test_it_never_raises_when_the_folder_cannot_be_written(self) -> None:
        blocker = self.data.parent / "blocker"
        blocker.write_text("a file, not a folder", encoding="utf-8")
        refresh_cache(blocker / "inside" / "cache.json", now=NOW, fetch=FakeFetch(pypi("0.7.0")))


# --- maybe_notify ---------------------------------------------------------------


UV = Install("uv", ("uv", "tool", "upgrade", "jzr-tools"), "run jzr update")
PIPX = Install("pipx", ("pipx", "upgrade", "jzr-tools"), "run jzr update")
OTHER = Install("other", None, "python -m pip install --upgrade jzr-tools")
SOURCE = Install("source", None, "runs from /src/jzr-tools; update it there with git pull")
UVX = Install("uvx", None, "run uvx jzr-tools@latest")


class MaybeNotifyTests(CacheFixture):
    def notify(
        self,
        *,
        installed: str = "0.5.0",
        now: datetime.datetime = NOW,
        install: Install = UV,
        spawn: object = None,
    ) -> tuple[str, mock.Mock]:
        stderr = io.StringIO()
        spawn_mock = spawn if isinstance(spawn, mock.Mock) else mock.Mock()
        maybe_notify(
            environ=self.environ,
            installed=installed,
            now=now,
            stderr=stderr,
            spawn=spawn_mock,
            install=install,
        )
        return stderr.getvalue(), spawn_mock

    # criterion 5: the background check

    def test_a_missing_cache_starts_exactly_one_check_and_shows_nothing(self) -> None:
        text, spawn = self.notify()
        self.assertEqual(text, "")
        spawn.assert_called_once_with()

    def test_the_attempt_is_recorded_before_the_check_starts(self) -> None:
        seen: list[dict] = []
        spawn = mock.Mock(side_effect=lambda: seen.append(load_cache(self.path)))
        self.notify(spawn=spawn)
        self.assertEqual(len(seen), 1)
        self.assertEqual(datetime.datetime.fromisoformat(seen[0]["checked"]), NOW)

    def test_the_attempt_is_recorded_in_a_data_folder_that_does_not_exist_yet(self) -> None:
        self.assertFalse(self.data.exists())
        self.notify()
        self.assertEqual(self.time_of("checked"), NOW)

    def test_a_cache_older_than_24_hours_starts_exactly_one_check(self) -> None:
        self.seed("0.5.0", checked=NOW - datetime.timedelta(hours=24, minutes=1))
        _, spawn = self.notify()
        spawn.assert_called_once_with()
        self.assertEqual(self.time_of("checked"), NOW)

    def test_a_cache_checked_less_than_24_hours_ago_starts_none(self) -> None:
        self.seed("0.5.0", checked=NOW - datetime.timedelta(hours=23, minutes=59))
        _, spawn = self.notify()
        spawn.assert_not_called()

    def test_a_fresh_cache_is_left_as_it_was(self) -> None:
        self.seed("0.5.0", checked=NOW - HOUR)
        self.notify()
        self.assertEqual(self.time_of("checked"), NOW - HOUR)

    def test_a_check_that_never_answers_is_not_started_again_within_a_day(self) -> None:
        # The attempt is on record even though nothing ever fills in "latest".
        spawn = mock.Mock()
        self.notify(spawn=spawn)
        self.notify(spawn=spawn, now=NOW + 5 * HOUR)
        self.notify(spawn=spawn, now=NOW + 23 * HOUR)
        self.assertEqual(spawn.call_count, 1)
        self.notify(spawn=spawn, now=NOW + 25 * HOUR)
        self.assertEqual(spawn.call_count, 2)

    def test_a_damaged_cache_counts_as_missing(self) -> None:
        damaged = {
            "garbage": "not json at all",
            "a list": "[1, 2, 3]",
            "empty": "",
            "no checked time": json.dumps({"latest": "0.6.0"}),
            "checked is not a time": json.dumps({"latest": "0.6.0", "checked": "yesterday"}),
            "checked is a number": json.dumps({"latest": "0.6.0", "checked": 12345}),
        }
        for label, text in damaged.items():
            with self.subTest(label=label):
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(text, encoding="utf-8")
                shown, spawn = self.notify()
                self.assertEqual(shown, "")
                spawn.assert_called_once_with()
                # the damaged file was replaced by a record of this attempt
                self.assertEqual(self.time_of("checked"), NOW)

    # criterion 4: the notice

    def test_a_newer_cached_version_is_shown_once_on_stderr(self) -> None:
        self.seed("0.6.0", checked=NOW - HOUR)
        text, spawn = self.notify(installed="0.5.0")
        self.assertEqual(text, notice_text("0.6.0", "0.5.0") + "\n")
        self.assertEqual(text, "jzr 0.6.0 is out (you have 0.5.0). Run: jzr update\n")
        spawn.assert_not_called()

    def test_showing_the_notice_is_recorded(self) -> None:
        self.seed("0.6.0", checked=NOW - HOUR)
        self.notify()
        self.assertEqual(self.time_of("notified"), NOW)
        self.assertEqual(self.stored()["latest"], "0.6.0")
        self.assertEqual(self.time_of("checked"), NOW - HOUR)

    def test_it_is_not_shown_again_within_24_hours(self) -> None:
        self.seed("0.6.0", checked=NOW - HOUR)
        first, _ = self.notify()
        second, _ = self.notify(now=NOW + HOUR)
        third, _ = self.notify(now=NOW + datetime.timedelta(hours=23))
        self.assertNotEqual(first, "")
        self.assertEqual((second, third), ("", ""))

    def test_it_is_shown_again_after_24_hours(self) -> None:
        self.seed("0.6.0", checked=NOW - HOUR)
        self.notify()
        again, _ = self.notify(now=NOW + datetime.timedelta(hours=25))
        self.assertEqual(again, notice_text("0.6.0", "0.5.0") + "\n")

    def test_a_notice_shown_long_ago_does_not_hold_back_a_new_one(self) -> None:
        self.seed("0.6.0", checked=NOW - HOUR, notified=NOW - datetime.timedelta(days=3))
        text, _ = self.notify()
        self.assertEqual(text, notice_text("0.6.0", "0.5.0") + "\n")

    def test_a_stale_cache_still_shows_what_it_knows_and_starts_a_check(self) -> None:
        self.seed("0.6.0", checked=NOW - 30 * HOUR)
        text, spawn = self.notify()
        self.assertEqual(text, notice_text("0.6.0", "0.5.0") + "\n")
        spawn.assert_called_once_with()

    def test_nothing_is_shown_when_the_installed_version_is_current(self) -> None:
        self.seed("0.6.0")
        for installed in ("0.6.0", "0.7.0", "0.6.0.dev4", "0.6.0rc1"):
            with self.subTest(installed=installed):
                text, _ = self.notify(installed=installed)
                self.assertEqual(text, "")

    def test_a_ten_is_newer_than_a_nine(self) -> None:
        self.seed("0.10.0")
        text, _ = self.notify(installed="0.9.2")
        self.assertEqual(text, notice_text("0.10.0", "0.9.2") + "\n")

    def test_a_latest_that_does_not_parse_is_never_shown(self) -> None:
        for latest in ("banana", "", None, 6, ["0.6.0"]):
            with self.subTest(latest=latest):
                self.seed(latest)
                text, _ = self.notify()
                self.assertEqual(text, "")

    def test_a_cache_without_a_latest_version_shows_nothing(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"checked": (NOW - HOUR).isoformat()}), encoding="utf-8")
        text, _ = self.notify()
        self.assertEqual(text, "")

    def test_source_and_uvx_installs_never_see_it(self) -> None:
        for install in (SOURCE, UVX):
            with self.subTest(kind=install.kind):
                self.seed("0.6.0", checked=NOW - HOUR)
                text, _ = self.notify(install=install)
                self.assertEqual(text, "")
                self.assertNotIn("notified", self.stored())

    def test_uv_pipx_and_other_installs_see_it(self) -> None:
        for install in (UV, PIPX, OTHER):
            with self.subTest(kind=install.kind):
                self.seed("0.6.0", checked=NOW - HOUR)
                text, _ = self.notify(install=install)
                self.assertEqual(text, notice_text("0.6.0", "0.5.0") + "\n")

    # never raises

    def test_a_check_that_cannot_start_does_not_raise(self) -> None:
        for error in (OSError("no such file"), PermissionError("denied"), RuntimeError("odd")):
            with self.subTest(error=type(error).__name__):
                if self.path.exists():
                    self.path.unlink()
                spawn = mock.Mock(side_effect=error)
                text, _ = self.notify(spawn=spawn)
                self.assertEqual(text, "")

    def test_a_stderr_that_cannot_be_written_does_not_raise(self) -> None:
        self.seed("0.6.0")
        for error in (OSError("closed"), ValueError("I/O operation on closed file")):
            with self.subTest(error=type(error).__name__):
                stderr = mock.Mock()
                stderr.write.side_effect = error
                maybe_notify(
                    environ=self.environ,
                    installed="0.5.0",
                    now=NOW,
                    stderr=stderr,
                    spawn=mock.Mock(),
                    install=UV,
                )

    def test_a_data_folder_that_cannot_be_written_does_not_raise(self) -> None:
        blocker = self.data.parent / "blocker"
        blocker.write_text("a file, not a folder", encoding="utf-8")
        environ = {"JZR_DATA_DIR": str(blocker / "inside")}
        stderr = io.StringIO()
        maybe_notify(
            environ=environ,
            installed="0.5.0",
            now=NOW,
            stderr=stderr,
            spawn=mock.Mock(),
            install=UV,
        )
        self.assertEqual(stderr.getvalue(), "")

    def test_a_cache_folder_where_the_file_should_be_does_not_raise(self) -> None:
        self.path.mkdir(parents=True)
        text, _ = self.notify()
        self.assertEqual(text, "")


# --- the Windows launcher -------------------------------------------------------


class LauncherFixture(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "Scripts"
        self.folder.mkdir()
        self.launcher = self.folder / "jzr.exe"

    def write_launcher(self, text: str = "old launcher") -> None:
        self.launcher.write_text(text, encoding="utf-8")

    def names(self) -> set[str]:
        return {p.name for p in self.folder.iterdir()}


class MoveLauncherAsideTests(LauncherFixture):
    def test_the_launcher_is_renamed_to_a_name_ending_in_old(self) -> None:
        self.write_launcher("old launcher")
        aside = move_launcher_aside(self.launcher)
        self.assertIsNotNone(aside)
        assert aside is not None
        self.assertTrue(aside.name.endswith(".old"), aside.name)
        self.assertEqual(aside.parent, self.folder)
        self.assertFalse(self.launcher.exists())
        self.assertEqual(aside.read_text(encoding="utf-8"), "old launcher")

    def test_the_path_is_free_for_the_upgrade_to_write_a_new_launcher(self) -> None:
        self.write_launcher("old")
        move_launcher_aside(self.launcher)
        self.launcher.write_text("new", encoding="utf-8")
        self.assertEqual(self.launcher.read_text(encoding="utf-8"), "new")

    def test_an_old_file_left_by_an_earlier_update_does_not_block_it(self) -> None:
        self.write_launcher("current")
        first = move_launcher_aside(self.launcher)
        assert first is not None
        self.write_launcher("newer")
        second = move_launcher_aside(self.launcher)
        self.assertIsNotNone(second)
        self.assertFalse(self.launcher.exists())
        assert second is not None
        self.assertEqual(second.read_text(encoding="utf-8"), "newer")

    def test_no_launcher_gives_none_and_changes_nothing(self) -> None:
        self.assertIsNone(move_launcher_aside(self.launcher))
        self.assertEqual(self.names(), set())

    def test_a_folder_is_not_a_launcher(self) -> None:
        self.launcher.mkdir()
        self.assertIsNone(move_launcher_aside(self.launcher))
        self.assertTrue(self.launcher.is_dir())

    def test_a_file_that_is_not_called_jzr_exe_is_left_alone(self) -> None:
        other = self.folder / "python.exe"
        other.write_text("interpreter", encoding="utf-8")
        self.assertIsNone(move_launcher_aside(other))
        self.assertEqual(self.names(), {"python.exe"})
        self.assertEqual(other.read_text(encoding="utf-8"), "interpreter")


class RestoreLauncherTests(LauncherFixture):
    def moved(self) -> Path:
        self.write_launcher("old launcher")
        aside = move_launcher_aside(self.launcher)
        assert aside is not None
        return aside

    def test_a_failed_upgrade_that_wrote_nothing_gets_the_old_launcher_back(self) -> None:
        aside = self.moved()
        restore_launcher(self.launcher, aside, succeeded=False)
        self.assertEqual(self.launcher.read_text(encoding="utf-8"), "old launcher")
        self.assertFalse(aside.exists())

    def test_a_failed_upgrade_that_left_a_partial_launcher_gets_the_old_one_back(self) -> None:
        aside = self.moved()
        self.launcher.write_text("half written", encoding="utf-8")
        restore_launcher(self.launcher, aside, succeeded=False)
        self.assertEqual(self.launcher.read_text(encoding="utf-8"), "old launcher")
        self.assertFalse(aside.exists())

    def test_a_good_upgrade_that_wrote_a_launcher_keeps_the_new_one(self) -> None:
        aside = self.moved()
        self.launcher.write_text("new launcher", encoding="utf-8")
        restore_launcher(self.launcher, aside, succeeded=True)
        self.assertEqual(self.launcher.read_text(encoding="utf-8"), "new launcher")
        # the old one stays for a later update to delete: it may still be running
        self.assertTrue(aside.exists())

    def test_a_good_upgrade_that_left_no_launcher_gets_the_old_one_back(self) -> None:
        aside = self.moved()
        restore_launcher(self.launcher, aside, succeeded=True)
        self.assertEqual(self.launcher.read_text(encoding="utf-8"), "old launcher")
        self.assertFalse(aside.exists())

    def test_nothing_was_moved_aside_so_nothing_is_restored(self) -> None:
        restore_launcher(self.launcher, None, succeeded=False)
        restore_launcher(self.launcher, None, succeeded=True)
        self.assertEqual(self.names(), set())

    def test_an_old_file_that_has_gone_does_not_raise(self) -> None:
        aside = self.moved()
        aside.unlink()
        restore_launcher(self.launcher, aside, succeeded=False)
        self.assertFalse(self.launcher.exists())


class RemoveOldLaunchersTests(LauncherFixture):
    def leave_old_one(self, text: str = "old") -> Path:
        self.write_launcher(text)
        aside = move_launcher_aside(self.launcher)
        assert aside is not None
        return aside

    def test_the_old_launcher_left_by_an_earlier_update_is_deleted(self) -> None:
        aside = self.leave_old_one()
        self.write_launcher("new launcher")
        remove_old_launchers(self.folder)
        self.assertFalse(aside.exists())
        self.assertEqual(self.launcher.read_text(encoding="utf-8"), "new launcher")

    def test_other_files_in_the_folder_are_left_alone(self) -> None:
        self.leave_old_one()
        self.write_launcher("new launcher")
        (self.folder / "pip.exe").write_text("pip", encoding="utf-8")
        (self.folder / "notes.txt").write_text("notes", encoding="utf-8")
        (self.folder / "data.old").write_text("somebody else's backup", encoding="utf-8")
        remove_old_launchers(self.folder)
        self.assertEqual(self.names(), {"jzr.exe", "pip.exe", "notes.txt", "data.old"})

    def test_a_folder_without_old_launchers_is_left_as_it_is(self) -> None:
        self.write_launcher("current")
        remove_old_launchers(self.folder)
        self.assertEqual(self.names(), {"jzr.exe"})

    def test_a_folder_that_does_not_exist_does_not_raise(self) -> None:
        remove_old_launchers(self.folder / "missing")


if __name__ == "__main__":
    unittest.main()
