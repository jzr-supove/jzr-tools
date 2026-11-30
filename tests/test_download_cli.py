"""CLI behaviour of `jzr download` against a stand-in yt-dlp (``fake_ytdlp.py``).

The stand-in is run through ``JZR_YTDLP``. It records the arguments it was
started with, prints progress and file marker lines the way jzr asks yt-dlp to,
and writes files or fails as a scenario variable says. ffmpeg and ffprobe are
stand-ins too, except in the GIF tests, which use the real ones.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import shutil
import time
import unittest
from unittest import mock

from jzr_tools.core.media import format_size

from media_fixtures import HAVE_FFMPEG, Clips
from ytdlp_fixtures import (
    JS_RUNTIME_NOTE,
    OTHER_URL,
    URL,
    FakeYtDlpCase,
    describe,
    err,
    path_without,
    write_fake_program,
)

OLD = time.mktime((2020, 1, 1, 12, 0, 0, 0, 0, -1))


def value_after(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def result_lines(result: object) -> list[str]:
    return [line for line in result.stdout.splitlines() if " -> " in line]  # type: ignore[attr-defined]


class ResultLineTests(FakeYtDlpCase):
    def test_a_download_prints_url_path_and_size_and_a_summary(self) -> None:
        result = self.invoke(["download", URL, "--outdir", str(self.out)])
        self.assertEqual(result.exit_code, 0, describe(result))
        written = self.out / "Clip abc123 [abc123].mp4"
        self.assertTrue(written.is_file(), describe(result))
        lines = result_lines(result)
        self.assertEqual(len(lines), 1, describe(result))
        match = re.fullmatch(re.escape(URL) + r" -> (.+) \((.+)\)", lines[0])
        self.assertIsNotNone(match, lines[0])
        self.assertEqual(Path(match.group(1)).name, written.name)
        self.assertEqual(match.group(2), format_size(written.stat().st_size))
        self.assertRegex(result.stdout, r"(?m)^1 downloaded$")
        self.assert_no_traceback(result)

    def test_no_marker_or_progress_text_reaches_the_user_without_a_terminal(self) -> None:
        result = self.invoke(["download", URL, "--outdir", str(self.out)])
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertNotIn("[jzr-", result.stdout + err(result))
        self.assertNotIn("downloading", err(result))

    def test_several_urls_run_one_process_each_in_order(self) -> None:
        result = self.invoke(["download", URL, OTHER_URL, "--outdir", str(self.out)])
        self.assertEqual(result.exit_code, 0, describe(result))
        runs = self.downloads()
        self.assertEqual([run[-1] for run in runs], [URL, OTHER_URL])
        self.assertEqual(len(result_lines(result)), 2, describe(result))
        self.assertTrue((self.out / "Clip abc123 [abc123].mp4").is_file())
        self.assertTrue((self.out / "Clip def456 [def456].mp4").is_file())
        self.assertRegex(result.stdout, r"(?m)^2 downloaded$")

    def test_the_url_is_last_after_a_double_dash_and_cannot_be_read_as_an_option(self) -> None:
        tricky = "https://example.test/watch?v=--exec"
        result = self.invoke(["download", "--outdir", str(self.out), "--", tricky])
        self.assertEqual(result.exit_code, 0, describe(result))
        run = self.downloads()[0]
        self.assertEqual(run[-2:], ["--", tricky])

    def test_without_outdir_the_file_goes_to_the_current_folder(self) -> None:
        work = self.root / "work"
        work.mkdir()
        before = os.getcwd()
        os.chdir(work)
        self.addCleanup(os.chdir, before)
        result = self.invoke(["download", URL])
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertTrue((work / "Clip abc123 [abc123].mp4").is_file(), describe(result))

    def test_a_missing_outdir_is_created_and_used(self) -> None:
        target = self.out / "deeper" / "still"
        result = self.invoke(["download", URL, "--outdir", str(target)])
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertTrue((target / "Clip abc123 [abc123].mp4").is_file(), describe(result))

    def test_output_text_is_decoded_as_utf_8_with_windows_line_endings(self) -> None:
        # The stand-in prints with the platform's line ending; a path with
        # non-ASCII text must come back whole on the result line.
        result = self.invoke(
            ["download", "https://example.test/watch?v=видео", "--outdir", str(self.out)]
        )
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertTrue((self.out / "Clip видео [видео].mp4").is_file())
        lines = result_lines(result)
        self.assertEqual(len(lines), 1, describe(result))
        self.assertIn("Clip видео [видео].mp4", lines[0])
        self.assertNotIn("\r", lines[0])


class FailureTests(FakeYtDlpCase):
    def test_an_unavailable_video_fails_with_the_error_line_and_exit_1(self) -> None:
        result = self.invoke(
            ["download", URL, "--outdir", str(self.out)], FAKE_YTDLP_SCENARIO="unavailable"
        )
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn(f"fail {URL}: [youtube] abc123: This video is unavailable", err(result))
        self.assertNotIn("ERROR:", result.output)
        self.assertEqual(result_lines(result), [])
        self.assertRegex(result.stdout, r"(?m)^1 failed$")
        self.assert_no_traceback(result)

    def test_a_failed_url_does_not_stop_the_next_one(self) -> None:
        result = self.invoke(
            ["download", URL, OTHER_URL, "--outdir", str(self.out)], FAKE_YTDLP_FAIL="abc123"
        )
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn(f"fail {URL}: ", err(result))
        self.assertEqual(len(result_lines(result)), 1, describe(result))
        self.assertTrue((self.out / "Clip def456 [def456].mp4").is_file())
        self.assertRegex(result.stdout, r"(?m)^1 downloaded, 1 failed$")
        self.assertEqual(len(self.downloads()), 2)

    def test_a_failure_after_the_first_url_still_downloads_the_rest(self) -> None:
        result = self.invoke(
            ["download", URL, OTHER_URL, "--outdir", str(self.out)], FAKE_YTDLP_FAIL="def456"
        )
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertTrue((self.out / "Clip abc123 [abc123].mp4").is_file())
        self.assertIn(f"fail {OTHER_URL}: ", err(result))

    def test_exit_0_with_no_file_and_no_error_is_a_failure(self) -> None:
        result = self.invoke(
            ["download", URL, "--outdir", str(self.out)], FAKE_YTDLP_SCENARIO="nothing"
        )
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn(f"fail {URL}: yt-dlp wrote no file", err(result))
        self.assert_no_traceback(result)


class PlaylistTests(FakeYtDlpCase):
    def test_playlist_items_go_into_a_folder_named_after_the_list(self) -> None:
        result = self.invoke(
            ["download", URL, "--playlist", "--outdir", str(self.out)],
            FAKE_YTDLP_SCENARIO="playlist",
        )
        self.assertEqual(result.exit_code, 0, describe(result))
        folder = self.out / "My List"
        self.assertTrue((folder / "1 - Song 1 [item1].mp4").is_file(), describe(result))
        self.assertTrue((folder / "2 - Song 2 [item2].mp4").is_file(), describe(result))
        self.assertEqual(len(result_lines(result)), 2, describe(result))
        self.assertTrue(all(line.startswith(f"{URL} -> ") for line in result_lines(result)))
        self.assertRegex(result.stdout, r"(?m)^\d+ downloaded$")

    def test_a_bad_item_fails_alone_and_the_rest_are_reported(self) -> None:
        result = self.invoke(
            ["download", URL, "--playlist", "--outdir", str(self.out)],
            FAKE_YTDLP_SCENARIO="partial",
        )
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertEqual(len(result_lines(result)), 2, describe(result))
        self.assertIn(f"fail {URL}: [youtube] item2: Video unavailable", err(result))
        self.assertRegex(result.stdout, r"(?m)^(.*, )?1 failed$")
        self.assertTrue((self.out / "My List" / "3 - Song 3 [item3].mp4").is_file())

    def test_a_single_video_url_is_not_expanded_unless_asked(self) -> None:
        self.invoke(["download", URL, "--outdir", str(self.out)])
        self.invoke(["download", URL, "--playlist", "--outdir", str(self.out)])
        self.assertEqual(len(self.downloads()), 2)
        plain, whole = self.downloads()
        self.assertIn("--no-playlist", plain)
        self.assertNotIn("--yes-playlist", plain)
        self.assertIn("--yes-playlist", whole)
        self.assertNotIn("--no-playlist", whole)


class ExistingFileTests(FakeYtDlpCase):
    def existing(self) -> Path:
        self.out.mkdir(parents=True)
        path = self.out / "Clip abc123 [abc123].mp4"
        path.write_bytes(b"earlier download")
        os.utime(path, (OLD, OLD))
        return path

    def test_an_existing_file_is_skipped_with_a_hint(self) -> None:
        path = self.existing()
        result = self.invoke(["download", URL, "--outdir", str(self.out)])
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertRegex(
            err(result),
            rf"(?m)^skip {re.escape(URL)}: .*Clip abc123 \[abc123\]\.mp4 exists \(use --overwrite\)$",
        )
        self.assertEqual(result_lines(result), [])
        self.assertRegex(result.stdout, r"(?m)^1 skipped$")
        self.assertEqual(path.read_bytes(), b"earlier download")
        self.assertNotIn("--force-overwrites", self.downloads()[0])

    def test_overwrite_downloads_again_and_replaces_the_file(self) -> None:
        path = self.existing()
        result = self.invoke(["download", URL, "--outdir", str(self.out), "--overwrite"])
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertIn("--force-overwrites", self.downloads()[0])
        self.assertNotEqual(path.read_bytes(), b"earlier download")
        self.assertEqual(len(result_lines(result)), 1, describe(result))
        self.assertRegex(result.stdout, r"(?m)^1 downloaded$")
        self.assertNotIn("skip ", err(result))

    def test_a_skip_does_not_stop_the_other_urls(self) -> None:
        self.existing()
        result = self.invoke(["download", URL, OTHER_URL, "--outdir", str(self.out)])
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertRegex(result.stdout, r"(?m)^1 downloaded, 1 skipped$")


class OutputNameTests(FakeYtDlpCase):
    def test_output_names_the_file_and_its_extension_sets_the_format(self) -> None:
        target = self.root / "my files" / "x.mp3"
        target.parent.mkdir()
        result = self.invoke(["download", URL, "-o", str(target)])
        self.assertEqual(result.exit_code, 0, describe(result))
        run = self.downloads()[0]
        self.assertEqual(value_after(run, "--audio-format"), "mp3")
        self.assertEqual(Path(value_after(run, "-o")), target)
        self.assertTrue(target.is_file(), describe(result))

    def test_output_and_a_different_to_is_a_usage_error(self) -> None:
        result = self.invoke(["download", URL, "-o", str(self.root / "x.mp3"), "--to", "mp4"])
        self.assertEqual(result.exit_code, 2, describe(result))
        self.assertIn("mp3", err(result))
        self.assertIn("mp4", err(result))
        self.assertEqual(self.downloads(), [])

    def test_output_and_the_same_to_are_accepted(self) -> None:
        result = self.invoke(["download", URL, "-o", str(self.root / "x.mp3"), "--to", "mp3"])
        self.assertEqual(result.exit_code, 0, describe(result))

    def test_output_cannot_name_several_urls_an_outdir_or_a_playlist(self) -> None:
        target = str(self.root / "x.mp4")
        cases = {
            "several urls": ["download", URL, OTHER_URL, "-o", target],
            "outdir": ["download", URL, "-o", target, "--outdir", str(self.out)],
            "playlist": ["download", URL, "-o", target, "--playlist"],
        }
        for name, args in cases.items():
            with self.subTest(name):
                result = self.invoke(args)
                self.assertEqual(result.exit_code, 2, describe(result))
                self.assertIn("-o", err(result) + result.stdout)
                self.assert_no_traceback(result)
        self.assertEqual(self.downloads(), [])


class UsageErrorTests(FakeYtDlpCase):
    def assert_usage_error(self, args: list[str], *needles: str) -> None:
        result = self.invoke(["download", *args])
        self.assertEqual(result.exit_code, 2, describe(result))
        for needle in needles:
            self.assertIn(needle, err(result), describe(result))
        self.assert_no_traceback(result)
        self.assertEqual(self.downloads(), [], "yt-dlp was started despite the usage error")
        self.assertFalse(self.out.exists())

    def test_an_unknown_format_lists_the_known_ones(self) -> None:
        self.assert_usage_error(
            [URL, "--to", "avi", "--outdir", str(self.out)],
            "avi",
            "mp4",
            "mov",
            "mkv",
            "webm",
            "mp3",
            "m4a",
            "opus",
            "ogg",
            "flac",
            "wav",
            "gif",
        )

    def test_width_and_fps_need_gif(self) -> None:
        self.assert_usage_error(
            [URL, "--width", "320", "--outdir", str(self.out)], "--width", "gif"
        )
        self.assert_usage_error([URL, "--fps", "5", "--outdir", str(self.out)], "--fps", "gif")
        self.assert_usage_error(
            [URL, "--fps", "5", "--to", "mp4", "--outdir", str(self.out)], "--fps", "gif"
        )

    def test_subtitles_need_a_video_format(self) -> None:
        for audio in ("mp3", "m4a", "flac"):
            with self.subTest(audio):
                self.assert_usage_error(
                    [URL, "--subs", "en", "--to", audio, "--outdir", str(self.out)], "--subs"
                )

    def test_end_before_start_is_refused(self) -> None:
        self.assert_usage_error(
            [URL, "--start", "0:30", "--end", "0:10", "--outdir", str(self.out)], "--end", "--start"
        )

    def test_a_download_needs_at_least_one_url(self) -> None:
        result = self.invoke(["download"])
        self.assertEqual(result.exit_code, 2, describe(result))
        self.assertIn("Missing argument", err(result))
        self.assert_no_traceback(result)


class OptionWiringTests(FakeYtDlpCase):
    def run_with(self, *options: str) -> list[str]:
        result = self.invoke(["download", URL, "--outdir", str(self.out), *options])
        self.assertEqual(result.exit_code, 0, describe(result))
        return self.downloads()[-1]

    def test_tools_are_found_and_handed_to_yt_dlp(self) -> None:
        run = self.run_with()
        self.assertEqual(Path(value_after(run, "--ffmpeg-location")), self.bin)
        for runtime in ("deno", "node", "bun", "quickjs"):
            self.assertIn(runtime, run)
        self.assertIn("--no-abort-on-error", run)

    def test_the_default_is_the_mp4_preset(self) -> None:
        run = self.run_with()
        self.assertIn("-t", run)
        self.assertEqual(value_after(run, "-t"), "mp4")

    def test_audio_formats_extract_audio(self) -> None:
        run = self.run_with("--to", "m4a")
        self.assertIn("-x", run)
        self.assertEqual(value_after(run, "--audio-format"), "m4a")
        self.assertTrue((self.out / "Clip abc123 [abc123].m4a").is_file())

    def test_a_video_container_is_merged_and_remuxed(self) -> None:
        run = self.run_with("--to", "mkv")
        self.assertEqual(value_after(run, "--merge-output-format"), "mkv")
        self.assertEqual(value_after(run, "--remux-video"), "mkv")

    def test_max_height_takes_a_number_or_a_p_suffix(self) -> None:
        for text in ("480", "480p"):
            with self.subTest(text):
                run = self.run_with("--max-height", text)
                sorts = [a for a in run if "res:480" in a]
                self.assertEqual(len(sorts), 1, run)
                self.assertEqual(run.count("-S"), 1, run)

    def test_a_time_range_downloads_only_that_part(self) -> None:
        run = self.run_with("--start", "0:10", "--end", "0:20")
        self.assertIn("--download-sections", run)
        self.assertTrue(value_after(run, "--download-sections").startswith("*"))
        self.assertIn("--force-keyframes-at-cuts", run)

    def test_subtitles_are_written_and_embedded(self) -> None:
        run = self.run_with("--subs", "en,de")
        self.assertIn("--write-subs", run)
        self.assertEqual(value_after(run, "--sub-langs"), "en,de")
        self.assertIn("--embed-subs", run)

    def test_metadata_is_embedded_unless_switched_off(self) -> None:
        run = self.run_with()
        for flag in ("--embed-metadata", "--embed-chapters", "--embed-thumbnail"):
            self.assertIn(flag, run)
        bare = self.run_with("--no-metadata")
        for flag in ("--embed-metadata", "--embed-chapters", "--embed-thumbnail"):
            self.assertNotIn(flag, bare)

    def test_cookies_from_browser_is_passed_through(self) -> None:
        run = self.run_with("--cookies-from-browser", "firefox")
        self.assertEqual(value_after(run, "--cookies-from-browser"), "firefox")

    def test_best_asks_for_the_highest_quality(self) -> None:
        run = self.run_with("--best")
        self.assertEqual(value_after(run, "-f"), "bv*+ba/b")
        self.assertNotIn("-t", run)

    def test_max_height_is_ignored_with_a_note_for_audio(self) -> None:
        result = self.invoke(
            ["download", URL, "--outdir", str(self.out), "--to", "mp3", "--max-height", "480"]
        )
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertRegex(err(result), r"(?m)^note: .*--max-height")
        self.assertFalse(any("res:480" in a for a in self.downloads()[0]))


class DryRunTests(FakeYtDlpCase):
    def test_dry_run_prints_the_command_and_runs_nothing(self) -> None:
        result = self.invoke(["download", URL, "--outdir", str(self.out), "--dry-run"])
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertIn(f"-- {shlex.quote(URL)}", result.stdout)
        self.assertIn("--no-playlist", result.stdout)
        self.assertEqual(self.downloads(), [])
        self.assertFalse(self.out.exists(), "a dry run created the output folder")
        self.assertNotIn("Traceback", describe(result))

    def test_dry_run_prints_one_command_per_url(self) -> None:
        result = self.invoke(["download", URL, OTHER_URL, "--dry-run"])
        self.assertEqual(result.exit_code, 0, describe(result))
        lines = [line for line in result.stdout.splitlines() if "--no-playlist" in line]
        self.assertEqual(len(lines), 2, describe(result))
        self.assertTrue(lines[0].endswith(shlex.quote(URL)))
        self.assertTrue(lines[1].endswith(shlex.quote(OTHER_URL)))

    def test_dry_run_for_gif_says_jzr_makes_the_gif_afterwards(self) -> None:
        result = self.invoke(
            ["download", URL, "--to", "gif", "--outdir", str(self.out), "--dry-run"]
        )
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertIn("then: jzr makes the GIF from the download", result.stdout)
        self.assertEqual(self.downloads(), [])

    def test_dry_run_neither_uses_the_network_nor_looks_for_updates(self) -> None:
        from jzr_tools.core import ytdlp_install

        with (
            mock.patch.object(
                ytdlp_install, "resolve", side_effect=AssertionError("looked up a release")
            ) as resolve,
            mock.patch.object(
                ytdlp_install, "urlopen_fetch", side_effect=AssertionError("fetched")
            ),
        ):
            result = self.invoke(["download", URL, "--dry-run"])
        self.assertEqual(result.exit_code, 0, describe(result))
        resolve.assert_not_called()
        self.assertFalse(any(a in call for call in self.calls() for a in ("-U", "--update")))


class FindingYtDlpTests(FakeYtDlpCase):
    def test_no_yt_dlp_without_a_terminal_says_how_to_install_it(self) -> None:
        result = self.invoke(
            ["download", URL, "--outdir", str(self.out)],
            JZR_YTDLP=None,
            PATH=path_without("yt-dlp", "yt-dlp.exe"),
        )
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("yt-dlp was not found. Run: jzr ytdlp install", err(result))
        self.assertEqual(self.calls(), [])
        self.assert_no_traceback(result)

    def test_a_jzr_ytdlp_that_names_no_file_is_an_error_not_a_fall_through(self) -> None:
        missing = self.root / "nowhere" / "yt-dlp.py"
        result = self.invoke(["download", URL, "--outdir", str(self.out)], JZR_YTDLP=str(missing))
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("JZR_YTDLP", err(result))
        self.assertEqual(self.downloads(), [])
        self.assert_no_traceback(result)

    def test_a_too_old_yt_dlp_fails_before_any_download(self) -> None:
        result = self.invoke(
            ["download", URL, "--outdir", str(self.out)], FAKE_YTDLP_VERSION="2025.10.1"
        )
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("yt-dlp 2025.10.1 at ", err(result))
        self.assertIn(
            "is too old (jzr needs 2025.11.12 or newer). Run: jzr ytdlp install", err(result)
        )
        self.assertEqual(self.downloads(), [])
        self.assertFalse(self.out.exists())
        self.assert_no_traceback(result)

    def test_the_minimum_version_itself_is_accepted(self) -> None:
        result = self.invoke(
            ["download", URL, "--outdir", str(self.out)], FAKE_YTDLP_VERSION="2025.11.12"
        )
        self.assertEqual(result.exit_code, 0, describe(result))

    def test_missing_ffmpeg_stops_before_yt_dlp_runs(self) -> None:
        result = self.invoke(
            ["download", URL, "--outdir", str(self.out)],
            JZR_FFMPEG=str(self.root / "nope" / "ffmpeg"),
        )
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("JZR_FFMPEG", err(result))
        self.assertEqual(self.downloads(), [])
        self.assert_no_traceback(result)


class JavaScriptRuntimeTests(FakeYtDlpCase):
    def test_no_runtime_prints_the_note_once_and_carries_on(self) -> None:
        result = self.invoke(
            ["download", URL, OTHER_URL, "--outdir", str(self.out)],
            PATH=path_without("deno", "node", "bun", "quickjs", "qjs"),
        )
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(err(result).count(JS_RUNTIME_NOTE), 1, describe(result))
        self.assertEqual(len(result_lines(result)), 2)

    def test_an_installed_runtime_means_no_note(self) -> None:
        runtimes = self.root / "runtimes"
        runtimes.mkdir()
        write_fake_program(runtimes, "node")
        result = self.invoke(
            ["download", URL, "--outdir", str(self.out)],
            PATH=path_without("deno", "node", "bun", "quickjs", "qjs", first=(runtimes,)),
        )
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertNotIn("no JavaScript runtime", err(result))


class NoUpdateCheckTests(FakeYtDlpCase):
    def test_a_copy_from_jzr_ytdlp_is_never_looked_up_or_updated(self) -> None:
        from jzr_tools.core import ytdlp_install

        with (
            mock.patch.object(
                ytdlp_install, "resolve", side_effect=AssertionError("looked up a release")
            ) as resolve,
            mock.patch.object(ytdlp_install, "install", side_effect=AssertionError("installed")),
            mock.patch.object(
                ytdlp_install, "urlopen_fetch", side_effect=AssertionError("fetched")
            ),
        ):
            result = self.invoke(["download", URL, "--outdir", str(self.out)])
        self.assertEqual(result.exit_code, 0, describe(result))
        resolve.assert_not_called()
        self.assertNotIn("Updating yt-dlp", err(result))
        self.assertFalse(any(a in call for call in self.calls() for a in ("-U", "--update")))


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg and ffprobe are not on PATH")
class GifRouteTests(FakeYtDlpCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.clips = Clips()
        cls.addClassCleanup(cls.clips.close)
        if cls.clips.error:
            raise unittest.SkipTest(cls.clips.error)

    def setUp(self) -> None:
        super().setUp()
        self.real = {
            "JZR_FFMPEG": shutil.which("ffmpeg"),
            "JZR_FFPROBE": shutil.which("ffprobe"),
            "FAKE_YTDLP_MP4": str(self.clips.path("clip.mp4")),
        }

    def leftovers(self) -> list[str]:
        return sorted(p.name for p in self.out.iterdir()) if self.out.exists() else []

    def test_gif_downloads_a_video_then_leaves_only_the_gif(self) -> None:
        result = self.invoke(
            [
                "download",
                URL,
                "--to",
                "gif",
                "--width",
                "32",
                "--fps",
                "5",
                "--outdir",
                str(self.out),
            ],
            **self.real,
        )
        self.assertEqual(result.exit_code, 0, describe(result))
        target = self.out / "Clip abc123 [abc123].gif"
        self.assertEqual(self.leftovers(), [target.name], describe(result))
        self.assertTrue(target.read_bytes().startswith(b"GIF8"))
        lines = result_lines(result)
        self.assertEqual(len(lines), 1, describe(result))
        self.assertTrue(lines[0].startswith(f"{URL} -> "), lines[0])
        self.assertIn(target.name, lines[0])
        self.assertRegex(result.stdout, r"(?m)^1 downloaded$")
        run = self.downloads()[0]
        self.assertTrue(any("res:720" in a for a in run), run)
        self.assert_no_traceback(result)

    def test_a_failed_download_leaves_no_temporary_folder(self) -> None:
        result = self.invoke(
            ["download", URL, "--to", "gif", "--outdir", str(self.out)],
            FAKE_YTDLP_SCENARIO="unavailable",
            **self.real,
        )
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertEqual(self.leftovers(), [], describe(result))
        self.assertIn(f"fail {URL}: ", err(result))

    def test_an_existing_gif_is_skipped_and_overwrite_replaces_it(self) -> None:
        self.out.mkdir(parents=True)
        target = self.out / "Clip abc123 [abc123].gif"
        target.write_bytes(b"old gif")
        skipped = self.invoke(
            ["download", URL, "--to", "gif", "--outdir", str(self.out)], **self.real
        )
        self.assertEqual(skipped.exit_code, 0, describe(skipped))
        self.assertIn("exists (use --overwrite)", err(skipped))
        self.assertEqual(target.read_bytes(), b"old gif")
        self.assertEqual(self.leftovers(), [target.name])
        replaced = self.invoke(
            ["download", URL, "--to", "gif", "--outdir", str(self.out), "--overwrite"], **self.real
        )
        self.assertEqual(replaced.exit_code, 0, describe(replaced))
        self.assertTrue(target.read_bytes().startswith(b"GIF8"))
        self.assertEqual(self.leftovers(), [target.name])

    def test_a_relative_outdir_is_reported_as_a_full_path(self) -> None:
        before = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, before)
        outdir = os.path.relpath(self.out, self.root)
        target = Path(os.path.abspath(self.out / "Clip abc123 [abc123].gif"))

        result = self.invoke(["download", URL, "--to", "gif", "--outdir", outdir], **self.real)
        self.assertEqual(result.exit_code, 0, describe(result))
        lines = result_lines(result)
        self.assertEqual(len(lines), 1, describe(result))
        self.assertTrue(lines[0].startswith(f"{URL} -> {target} ("), lines[0])

        skipped = self.invoke(["download", URL, "--to", "gif", "--outdir", outdir], **self.real)
        self.assertIn(f"skip {URL}: {target} exists (use --overwrite)", err(skipped))

    def test_output_names_the_gif(self) -> None:
        target = self.root / "named.gif"
        before = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, before)
        result = self.invoke(["download", URL, "-o", str(target)], **self.real)
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertTrue(target.read_bytes().startswith(b"GIF8"))
        self.assertEqual(sorted(p.name for p in self.root.glob(".jzr-download-*")), [])


if __name__ == "__main__":
    unittest.main()
