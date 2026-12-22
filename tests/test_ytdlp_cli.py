"""CLI behaviour of `jzr ytdlp install|status|remove` and the update of jzr's own copy.

Nothing reaches the network or the real data folder: the release lookup and the
installer are replaced where a test needs them, urllib's ``urlopen`` fails the
test if called, and every run points ``JZR_DATA_DIR`` at a temporary folder.
jzr's own copy is a ``.py`` copy of the stand-in yt-dlp, which jzr runs with its
own Python.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import platform
import shutil
import sys
import unittest
from unittest import mock

from jzr_tools.core.ffmpeg_install import Archive
from jzr_tools.core.media import format_size

from fake_ytdlp import DEFAULT_VERSION
from ytdlp_fixtures import (
    FAKE_SOURCE,
    URL,
    FakeYtDlpCase,
    describe,
    err,
    path_without,
    write_fake_program,
)

MODULE = "jzr_tools.core.ytdlp_install"
HOST = "github.com/yt-dlp/yt-dlp"
OLD_VERSION = "2026.11.23"
NEW_VERSION = "2026.12.05"
NOT_FOUND = "yt-dlp was not found. Run: jzr ytdlp install"
NO_YTDLP_ON_PATH = ("yt-dlp", "yt-dlp.exe")


def utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


class YtDlpCliCase(FakeYtDlpCase):
    def setUp(self) -> None:
        super().setUp()
        from jzr_tools.core import ytdlp_install

        self.install_module = ytdlp_install
        self.dest = self.data / "yt-dlp"

    def release(self, version: str = DEFAULT_VERSION, size: int | None = 23_600_000):  # noqa: ANN201
        asset = self.install_module.pick_asset(platform.system(), platform.machine())
        archive = Archive(
            f"https://github.com/yt-dlp/yt-dlp/releases/download/{version}/{asset.name}",
            asset.name,
            "a" * 64,
            size,
        )
        return self.install_module.Release(version, archive)

    def write_copy(
        self,
        version: str = OLD_VERSION,
        *,
        checked: datetime.datetime | None = None,
        name: str = "yt-dlp.py",
        python: bool = True,
    ) -> Path:
        """Put a jzr copy (the stand-in script) and its record into the data folder."""
        self.dest.mkdir(parents=True, exist_ok=True)
        program = self.dest / name
        shutil.copyfile(FAKE_SOURCE, program)
        when = (checked or utc_now()).isoformat()
        record = {
            "version": version,
            "asset": name,
            "sha256": "b" * 64,
            "python": python,
            "installed": when,
            "checked": when,
        }
        (self.dest / "jzr-install.json").write_text(json.dumps(record), encoding="utf-8")
        return program

    def installed_result(self, version: str = DEFAULT_VERSION):  # noqa: ANN201
        release = self.release(version)
        return self.install_module.Installed(
            version=version,
            path=self.dest / release.archive.name,
            asset=release.archive.name,
            sha256="a" * 64,
            python=False,
            checked=utc_now(),
        )

    def run_install(self, args: list[str], *, input: str | None = None, release=None):  # noqa: A002, ANN001, ANN201
        release = release or self.release()
        with (
            mock.patch(f"{MODULE}.resolve", return_value=release) as resolve,
            mock.patch(
                f"{MODULE}.install", return_value=self.installed_result(release.version)
            ) as install,
        ):
            result = self.invoke(["ytdlp", "install", *args], input=input)
        return result, resolve, install


class InstallCommandTests(YtDlpCliCase):
    def test_yes_installs_and_prints_the_version(self) -> None:
        result, resolve, install = self.run_install(["--yes"])
        self.assertEqual(result.exit_code, 0, describe(result))
        resolve.assert_called_once()
        install.assert_called_once()
        self.assertEqual(install.call_args.args[0].version, DEFAULT_VERSION)
        self.assertIn(DEFAULT_VERSION, result.output)
        self.assertNotIn("Download yt-dlp", result.output)
        self.assert_no_traceback(result)

    def test_the_short_flag_works_too(self) -> None:
        result, _, install = self.run_install(["-y"])
        self.assertEqual(result.exit_code, 0, describe(result))
        install.assert_called_once()

    def test_without_a_terminal_and_without_yes_nothing_is_installed(self) -> None:
        result, _, install = self.run_install([])
        self.assertEqual(result.exit_code, 1, describe(result))
        install.assert_not_called()
        self.assertIn("--yes", result.output)
        self.assert_no_traceback(result)

    def test_on_a_terminal_it_asks_and_a_no_installs_nothing(self) -> None:
        release = self.release(DEFAULT_VERSION, size=23_600_000)
        question = (
            f"Download yt-dlp {DEFAULT_VERSION} ({format_size(23_600_000)}) from {HOST} "
            f"into {self.dest}? [Y/n]"
        )
        with mock.patch("jzr_tools.commands._batch._interactive", return_value=True):
            result, _, install = self.run_install([], input="n\n", release=release)
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn(question, err(result))
        install.assert_not_called()

    def test_the_newest_release_already_in_place_is_up_to_date(self) -> None:
        release = self.release(OLD_VERSION)
        program = self.dest / release.archive.name
        self.dest.mkdir(parents=True)
        program.write_bytes(b"x")
        record = {
            "version": OLD_VERSION,
            "asset": release.archive.name,
            "sha256": "b" * 64,
            "python": False,
            "installed": utc_now().isoformat(),
            "checked": utc_now().isoformat(),
        }
        (self.dest / "jzr-install.json").write_text(json.dumps(record), encoding="utf-8")
        result, _, install = self.run_install(["--yes"], release=release)
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertIn(f"yt-dlp {OLD_VERSION} is up to date ({program}).", result.output)
        install.assert_not_called()

    def test_a_newer_release_replaces_an_older_copy(self) -> None:
        self.write_copy(OLD_VERSION)
        result, _, install = self.run_install(["--yes"], release=self.release(NEW_VERSION))
        self.assertEqual(result.exit_code, 0, describe(result))
        install.assert_called_once()
        self.assertNotIn("is up to date", result.output)

    def test_a_failed_lookup_is_one_line_on_stderr_with_exit_1(self) -> None:
        text = f"could not download yt-dlp from {HOST}: connection refused. Install it yourself: winget install yt-dlp.yt-dlp"
        with (
            mock.patch(f"{MODULE}.resolve", side_effect=self.install_module.InstallError(text)),
            mock.patch(f"{MODULE}.install") as install,
        ):
            result = self.invoke(["ytdlp", "install", "--yes"])
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn(text, err(result))
        install.assert_not_called()
        self.assert_no_traceback(result)


class StatusCommandTests(YtDlpCliCase):
    def status(self, **extra: str | None):  # noqa: ANN201
        with (
            mock.patch(f"{MODULE}.resolve", side_effect=AssertionError("looked up a release")),
            mock.patch(f"{MODULE}.urlopen_fetch", side_effect=AssertionError("fetched")),
        ):
            return self.invoke(["ytdlp", "status"], **extra)

    def test_shows_path_version_and_origin_of_a_jzr_ytdlp_copy(self) -> None:
        result = self.status()
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertIn(str(self.ytdlp), result.stdout)
        self.assertIn(DEFAULT_VERSION, result.stdout)
        self.assertIn("JZR_YTDLP", result.stdout)
        self.assert_no_traceback(result)

    def test_shows_the_version_the_tool_reports(self) -> None:
        result = self.status(FAKE_YTDLP_VERSION="2026.01.02")
        self.assertIn("2026.01.02", result.stdout)

    def test_shows_the_ffmpeg_it_would_hand_over(self) -> None:
        result = self.status()
        self.assertIn(self.ffmpeg, result.stdout)

    def test_names_the_javascript_runtimes_it_finds(self) -> None:
        runtimes = self.root / "runtimes"
        runtimes.mkdir()
        write_fake_program(runtimes, "bun")
        result = self.status(
            PATH=path_without("deno", "node", "bun", "quickjs", "qjs", first=(runtimes,))
        )
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertIn("bun", result.stdout)

    def test_shows_the_jzr_copy_when_there_is_one(self) -> None:
        program = self.write_copy(OLD_VERSION)
        result = self.status(JZR_YTDLP=None, PATH=path_without(*NO_YTDLP_ON_PATH))
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertIn(str(program), result.stdout)
        self.assertIn(DEFAULT_VERSION, result.stdout)

    def test_without_any_yt_dlp_it_says_so_and_how_to_install_it(self) -> None:
        result = self.status(JZR_YTDLP=None, PATH=path_without(*NO_YTDLP_ON_PATH))
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("jzr ytdlp install", result.output)
        self.assert_no_traceback(result)


class RemoveCommandTests(YtDlpCliCase):
    def test_nothing_installed_says_so_and_exits_0(self) -> None:
        result = self.invoke(["ytdlp", "remove"])
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertIn(str(self.dest), result.output)
        self.assertIn("no yt-dlp", result.output)
        self.assert_no_traceback(result)

    def test_removes_jzrs_copy_and_leaves_the_rest_of_the_data_folder(self) -> None:
        self.write_copy()
        other = self.data / "ffmpeg"
        other.mkdir()
        result = self.invoke(["ytdlp", "remove"])
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertFalse(self.dest.exists())
        self.assertTrue(other.is_dir())
        self.assertIsNone(self.install_module.installed({"JZR_DATA_DIR": str(self.data)}))


class UpdateOnDownloadTests(YtDlpCliCase):
    def download(self, *options: str, **extra: str | None):  # noqa: ANN201
        return self.invoke(
            ["download", URL, "--outdir", str(self.out), *options],
            JZR_YTDLP=None,
            PATH=path_without(*NO_YTDLP_ON_PATH),
            FAKE_YTDLP_VERSION=OLD_VERSION,
            **extra,
        )

    def due(self) -> datetime.datetime:
        return utc_now() - datetime.timedelta(days=8)

    def test_a_week_old_copy_is_updated_before_the_download(self) -> None:
        self.write_copy(OLD_VERSION, checked=self.due())
        newer = self.release(NEW_VERSION)
        with (
            mock.patch(f"{MODULE}.resolve", return_value=newer) as resolve,
            mock.patch(
                f"{MODULE}.install", return_value=self.installed_result(NEW_VERSION)
            ) as install,
        ):
            result = self.download()
        self.assertEqual(result.exit_code, 0, describe(result))
        resolve.assert_called_once()
        install.assert_called_once()
        self.assertIn(f"Updating yt-dlp {OLD_VERSION} to {NEW_VERSION}", err(result))
        self.assertEqual(len(self.downloads()), 1, describe(result))
        self.assertEqual(len([line for line in result.stdout.splitlines() if " -> " in line]), 1)

    def test_a_failing_check_is_a_note_and_the_download_goes_on(self) -> None:
        self.write_copy(OLD_VERSION, checked=self.due())
        failure = self.install_module.InstallError(
            f"could not download yt-dlp from {HOST}: connection refused"
        )
        with (
            mock.patch(f"{MODULE}.resolve", side_effect=failure),
            mock.patch(f"{MODULE}.install") as install,
        ):
            result = self.download()
        self.assertEqual(result.exit_code, 0, describe(result))
        install.assert_not_called()
        self.assertRegex(
            err(result),
            rf"(?m)^note: could not update yt-dlp \(.*connection refused.*\); using {OLD_VERSION}$",
        )
        self.assertEqual(len(self.downloads()), 1, describe(result))
        self.assert_no_traceback(result)

    def test_a_current_copy_is_checked_but_not_reinstalled_and_the_clock_restarts(self) -> None:
        self.write_copy(OLD_VERSION, checked=self.due())
        with (
            mock.patch(f"{MODULE}.resolve", return_value=self.release(OLD_VERSION)) as resolve,
            mock.patch(f"{MODULE}.install") as install,
        ):
            result = self.download()
        self.assertEqual(result.exit_code, 0, describe(result))
        resolve.assert_called_once()
        install.assert_not_called()
        self.assertNotIn("Updating yt-dlp", err(result))
        record = self.install_module.installed({"JZR_DATA_DIR": str(self.data)})
        self.assertGreater(record.checked, utc_now() - datetime.timedelta(days=1))

    def test_a_copy_checked_this_week_is_not_looked_up_again(self) -> None:
        self.write_copy(OLD_VERSION, checked=utc_now() - datetime.timedelta(days=1))
        with mock.patch(
            f"{MODULE}.resolve", side_effect=AssertionError("looked up a release")
        ) as resolve:
            result = self.download()
        self.assertEqual(result.exit_code, 0, describe(result))
        resolve.assert_not_called()
        self.assertEqual(len(self.downloads()), 1)

    def test_no_update_skips_the_check_for_this_run(self) -> None:
        self.write_copy(OLD_VERSION, checked=self.due())
        with mock.patch(
            f"{MODULE}.resolve", side_effect=AssertionError("looked up a release")
        ) as resolve:
            result = self.download("--no-update")
        self.assertEqual(result.exit_code, 0, describe(result))
        resolve.assert_not_called()
        self.assertNotIn("Updating yt-dlp", err(result))
        self.assertEqual(len(self.downloads()), 1)

    def test_a_dry_run_does_not_check_for_updates(self) -> None:
        self.write_copy(OLD_VERSION, checked=self.due())
        with mock.patch(
            f"{MODULE}.resolve", side_effect=AssertionError("looked up a release")
        ) as resolve:
            result = self.download("--dry-run")
        self.assertEqual(result.exit_code, 0, describe(result))
        resolve.assert_not_called()
        self.assertEqual(self.downloads(), [])


class MissingToolOfferTests(YtDlpCliCase):
    def test_no_yt_dlp_and_no_terminal_installs_nothing_and_downloads_nothing(self) -> None:
        with mock.patch(f"{MODULE}.install") as install, mock.patch(f"{MODULE}.resolve") as resolve:
            result = self.invoke(
                ["download", URL, "--outdir", str(self.out)],
                JZR_YTDLP=None,
                PATH=path_without(*NO_YTDLP_ON_PATH),
            )
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn(NOT_FOUND, err(result))
        install.assert_not_called()
        resolve.assert_not_called()
        self.assertEqual(self.calls(), [])


class PathCopyUpdateTests(FakeYtDlpCase):
    """A yt-dlp from PATH is updated with its own `-U`, at most once a week, without a word."""

    OLD, NEW = "2026.08.19", "2026.12.20"

    def setUp(self) -> None:
        super().setUp()
        self.origin = "PATH"

    def run_jzr(self, *extra: str, newer: str | None = NEW, version: str = OLD):  # noqa: ANN201
        from jzr_tools.core import ytdlp

        tool = ytdlp.YtDlp(self.ytdlp, self.origin, (sys.executable, str(self.ytdlp)))
        with mock.patch.object(ytdlp, "locate", return_value=tool):
            return self.invoke(
                ["download", URL, "--outdir", str(self.out), "--overwrite", *extra],
                FAKE_YTDLP_NEWER=newer,
                FAKE_YTDLP_VERSION=version,
                PATH=path_without(first=(self.deno(),)),
            )

    def deno(self) -> Path:
        folder = self.root / "js"
        if not folder.exists():
            folder.mkdir()
            write_fake_program(folder, "deno")
        return folder

    def updates(self) -> int:
        return sum(call == ["-U"] for call in self.calls())

    def later(self, **delta: int) -> None:
        """Move the last try back in time."""
        stamp = self.data / "yt-dlp-update.json"
        record = json.loads(stamp.read_text(encoding="utf-8"))
        moment = datetime.datetime.fromisoformat(record["checked"])
        record["checked"] = (moment - datetime.timedelta(**delta)).isoformat()
        stamp.write_text(json.dumps(record), encoding="utf-8")

    def test_it_is_updated_before_the_download(self) -> None:
        result = self.run_jzr()
        self.assertEqual(result.exit_code, 0, describe(result))
        calls = [call for call in self.calls() if call != ["--version"]]
        self.assertEqual(calls[0], ["-U"])
        self.assertIn(URL, calls[1])
        self.assertEqual(err(result), f"Updated yt-dlp {self.OLD} to {self.NEW}\n")

    def test_a_refused_update_says_nothing_and_the_download_goes_on(self) -> None:
        result = self.run_jzr(newer=None)
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(self.updates(), 1)
        self.assertEqual(err(result), "")
        self.assertEqual(len(self.downloads()), 1)

    def test_nothing_is_said_when_it_is_the_newest(self) -> None:
        result = self.run_jzr(newer=self.OLD)
        self.assertEqual(self.updates(), 1)
        self.assertEqual(err(result), "")

    def test_the_next_try_is_a_week_later_also_after_a_refusal(self) -> None:
        for newer in (None, self.OLD):
            with self.subTest(newer=newer):
                self.log.unlink(missing_ok=True)
                (self.data / "yt-dlp-update.json").unlink(missing_ok=True)
                self.run_jzr(newer=newer)
                self.run_jzr(newer=newer)
                self.later(days=6)
                self.run_jzr(newer=newer)
                self.assertEqual(self.updates(), 1)
                self.later(days=2)
                self.run_jzr(newer=newer)
                self.assertEqual(self.updates(), 2)

    def test_a_broken_stamp_counts_as_none(self) -> None:
        (self.data / "yt-dlp-update.json").write_text("[oops", encoding="utf-8")
        result = self.run_jzr()
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(self.updates(), 1)

    def test_without_a_place_for_the_stamp_it_is_left_alone(self) -> None:
        (self.data / "yt-dlp-update.json").mkdir()
        result = self.run_jzr()
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(self.updates(), 0)
        self.assertEqual(err(result), "")

    def test_one_that_is_too_old_is_updated_whatever_the_stamp_says(self) -> None:
        self.run_jzr(newer=None)
        result = self.run_jzr(version="2025.01.01")
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(self.updates(), 2)

    def test_one_that_is_too_old_and_cannot_update_is_refused(self) -> None:
        result = self.run_jzr(newer=None, version="2025.01.01")
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("is too old", err(result))
        self.assertEqual(self.downloads(), [])

    def test_no_update_and_dry_run_leave_it_alone(self) -> None:
        for option in ("--no-update", "--dry-run"):
            with self.subTest(option=option):
                result = self.run_jzr(option)
                self.assertEqual(result.exit_code, 0, describe(result))
                self.assertEqual(self.updates(), 0)

    def test_a_file_named_by_jzr_ytdlp_is_left_alone(self) -> None:
        self.origin = "JZR_YTDLP"
        result = self.run_jzr()
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(self.updates(), 0)

    def test_transcript_does_the_same(self) -> None:
        from jzr_tools.core import ytdlp

        tool = ytdlp.YtDlp(self.ytdlp, "PATH", (sys.executable, str(self.ytdlp)))
        with mock.patch.object(ytdlp, "locate", return_value=tool):
            self.invoke(["transcript", URL], FAKE_YTDLP_SCENARIO="unavailable")
        self.assertEqual(self.updates(), 1)


if __name__ == "__main__":
    unittest.main()
