"""Tests for the yt-dlp wrapper: finding it, building its command line,
reading its output and running one URL.

Nothing here touches the network or the real per-user folder. yt-dlp is
replaced by tiny Python scripts that print what a test tells them to, and
jzr's own copy is set up in a temporary ``JZR_DATA_DIR`` passed via ``environ``.
"""

from __future__ import annotations

import datetime
import hashlib
import io
import os
from pathlib import Path
import sys
import tempfile
import textwrap
import time
import unittest

from jzr_tools.core import ytdlp_install
from jzr_tools.core.ytdlp import (
    JS_RUNTIMES,
    MIN_VERSION,
    DownloadOptions,
    FileEvent,
    ProgressEvent,
    YtDlp,
    YtDlpError,
    YtDlpNotFoundError,
    build_command,
    error_message,
    found_js_runtimes,
    is_python_script,
    locate,
    parse_line,
    run,
    too_old,
    version,
)

UTC = datetime.timezone.utc
TEMPLATE_TAIL = "%(playlist_title&{}/|)s%(playlist_index&{} - |)s%(title)s [%(id)s].%(ext)s"
PROGRESS_TEMPLATE = (
    "download:[jzr-progress] %(progress.status)s %(progress.downloaded_bytes)s "
    "%(progress.total_bytes)s %(progress.total_bytes_estimate)s %(progress.speed)s "
    "%(progress.eta)s"
)
FILE_PRINT = "after_move:[jzr-file] %(filepath)s"


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.data = self.root / "data"
        self.environ = {"JZR_DATA_DIR": str(self.data)}

    def make_file(self, name: str, content: bytes | str = b"x") -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            path.write_text(content, encoding="utf-8", newline="")
        else:
            path.write_bytes(content)
        return path

    def install_jzr_copy(self, *, python: bool) -> Path:
        """Put a copy in jzr's data folder the way ``jzr ytdlp install`` does."""
        name = "yt-dlp" if python else ("yt-dlp.exe" if sys.platform == "win32" else "yt-dlp_linux")
        data = b"print('2026.11.23')\n" if python else b"program"
        url = "https://github.com/yt-dlp/yt-dlp/releases/download/2026.11.23/" + name
        archive = ytdlp_install.Archive(url, name, hashlib.sha256(data).hexdigest(), len(data))
        release = ytdlp_install.Release("2026.11.23", archive)

        class Response:
            def __init__(self) -> None:
                self.url, self.size, self._data = url, len(data), io.BytesIO(data)

            def __enter__(self):  # noqa: ANN204
                return self

            def __exit__(self, *exc: object) -> None:
                return None

            def read(self, n: int = -1) -> bytes:
                return self._data.read(n)

        ytdlp_install.install(
            release,
            ytdlp_install.Asset(name, python),
            fetch=lambda _url: Response(),
            environ=self.environ,
            platform=sys.platform,
            verify=lambda _path, _python: "2026.11.23",
            now=datetime.datetime(2026, 11, 23, tzinfo=UTC),
        )
        return self.data / "yt-dlp" / name


# --- locate ----------------------------------------------------------------------------


class LocateTests(TempDirCase):
    def which_returning(self, path: Path | None):  # noqa: ANN201
        calls: list[str] = []

        def which(name: str) -> str | None:
            calls.append(name)
            return str(path) if path is not None and name == "yt-dlp" else None

        which.calls = calls  # type: ignore[attr-defined]
        return which

    def test_jzr_ytdlp_wins_over_jzr_copy_and_path(self) -> None:
        self.install_jzr_copy(python=False)
        on_path = self.make_file("bin/yt-dlp-on-path", b"x")
        chosen = self.make_file("mine/yt-dlp-mine", b"x")
        tool = locate({**self.environ, "JZR_YTDLP": str(chosen)}, self.which_returning(on_path))
        self.assertEqual(tool.origin, "JZR_YTDLP")
        self.assertEqual(Path(tool.path), chosen)
        self.assertEqual(tool.command, (str(chosen),))

    def test_a_missing_jzr_ytdlp_file_is_an_error_not_a_fall_through(self) -> None:
        self.install_jzr_copy(python=False)
        on_path = self.make_file("bin/yt-dlp-on-path", b"x")
        missing = self.root / "nowhere" / "yt-dlp.exe"
        with self.assertRaises(YtDlpError) as caught:
            locate({**self.environ, "JZR_YTDLP": str(missing)}, self.which_returning(on_path))
        self.assertNotIsInstance(caught.exception, YtDlpNotFoundError)
        self.assertIn("JZR_YTDLP", str(caught.exception))
        self.assertIn(str(missing), str(caught.exception))

    def test_jzr_copy_comes_before_path(self) -> None:
        copy = self.install_jzr_copy(python=False)
        on_path = self.make_file("bin/yt-dlp-on-path", b"x")
        tool = locate(self.environ, self.which_returning(on_path))
        self.assertEqual(tool.origin, "jzr")
        self.assertEqual(Path(tool.path), copy)
        self.assertEqual(tool.command, (str(copy),))

    def test_a_python_copy_of_jzr_runs_with_this_python(self) -> None:
        copy = self.install_jzr_copy(python=True)
        tool = locate(self.environ, self.which_returning(None))
        self.assertEqual(tool.origin, "jzr")
        self.assertEqual(tool.command, (sys.executable, str(copy)))

    def test_path_is_the_last_resort(self) -> None:
        on_path = self.make_file("bin/yt-dlp", b"\x7fELF binary")
        which = self.which_returning(on_path)
        tool = locate(self.environ, which)
        self.assertEqual(tool.origin, "PATH")
        self.assertEqual(Path(tool.path), on_path)
        self.assertEqual(tool.command, (str(on_path),))
        self.assertIn("yt-dlp", which.calls)

    def test_nothing_found_says_how_to_install(self) -> None:
        with self.assertRaises(YtDlpNotFoundError) as caught:
            locate(self.environ, self.which_returning(None))
        self.assertIn("jzr ytdlp install", str(caught.exception))
        self.assertIn("yt-dlp was not found", str(caught.exception))

    def test_an_empty_data_folder_is_not_a_copy(self) -> None:
        self.data.mkdir()
        with self.assertRaises(YtDlpNotFoundError):
            locate(self.environ, self.which_returning(None))

    def test_a_python_script_from_jzr_ytdlp_runs_with_this_python(self) -> None:
        script = self.make_file("fake/yt_dlp_fake.py", "print('hi')\n")
        tool = locate({**self.environ, "JZR_YTDLP": str(script)}, self.which_returning(None))
        self.assertEqual(tool.command, (sys.executable, str(script)))

    def test_a_python_script_found_on_path_runs_with_this_python(self) -> None:
        script = self.make_file("bin/yt-dlp", "#!/usr/bin/env python3\nprint('hi')\n")
        tool = locate(self.environ, self.which_returning(script))
        self.assertEqual(tool.origin, "PATH")
        self.assertEqual(tool.command, (sys.executable, str(script)))


class IsPythonScriptTests(TempDirCase):
    def test_a_py_file_is_a_python_script(self) -> None:
        self.assertTrue(is_python_script(self.make_file("a/tool.py", "print(1)\n")))

    def test_a_shebang_naming_python_is_a_python_script(self) -> None:
        for first in (
            "#!/usr/bin/env python3\n",
            "#!/usr/bin/env python\n",
            "#!/usr/bin/python3\n",
            "#!/usr/bin/python3.12\n",
            "#!/usr/bin/env python3\r\n",
        ):
            with self.subTest(first=first):
                path = self.make_file("b/yt-dlp", first + "print(1)\n")
                self.assertTrue(is_python_script(path))

    def test_a_shell_script_is_not_a_python_script(self) -> None:
        self.assertFalse(is_python_script(self.make_file("c/yt-dlp", "#!/bin/sh\necho hi\n")))

    def test_a_binary_file_is_not_a_python_script(self) -> None:
        binary = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\xff\xfe" + bytes(range(256))
        self.assertFalse(is_python_script(self.make_file("d/yt-dlp.exe", binary)))
        self.assertFalse(is_python_script(self.make_file("d/yt-dlp_linux", b"\x7fELF\x02\x01\x01")))

    def test_an_empty_file_is_not_a_python_script(self) -> None:
        self.assertFalse(is_python_script(self.make_file("e/yt-dlp", b"")))

    def test_python_later_in_the_file_does_not_count(self) -> None:
        self.assertFalse(
            is_python_script(self.make_file("f/yt-dlp", "echo hi\n#!/usr/bin/env python3\n"))
        )


# --- version -------------------------------------------------------------------------------


FAKE_VERSION_SCRIPT = """\
import sys
if sys.argv[1:] == ["--version"]:
    print("2026.11.23")
    print("a second line that is ignored")
else:
    print("unexpected arguments: " + " ".join(sys.argv[1:]))
    raise SystemExit(2)
"""


class VersionTests(TempDirCase):
    def test_version_is_the_first_line_of_dash_dash_version(self) -> None:
        script = self.make_file("fake/yt-dlp-fake.py", FAKE_VERSION_SCRIPT)
        tool = YtDlp(script, "JZR_YTDLP", (sys.executable, str(script)))
        self.assertEqual(version(tool), "2026.11.23")


class TooOldTests(unittest.TestCase):
    def test_the_minimum_is_the_first_release_with_js_runtimes(self) -> None:
        self.assertEqual(MIN_VERSION, "2025.11.12")

    def test_older_versions_are_too_old(self) -> None:
        for text in ("2025.11.11", "2025.11.2", "2025.10.31", "2024.12.30", "2025.01.02"):
            with self.subTest(version=text):
                self.assertTrue(too_old(text))

    def test_the_minimum_and_newer_versions_are_not_too_old(self) -> None:
        for text in (
            "2025.11.12",
            "2025.11.13",
            "2025.12.1",
            "2026.1.2",
            "2026.01.02",
            "2026.11.23",
        ):
            with self.subTest(version=text):
                self.assertFalse(too_old(text))

    def test_numbers_are_compared_as_numbers_not_text(self) -> None:
        self.assertTrue(too_old("2025.11.9"))
        self.assertFalse(too_old("2025.11.100"))

    def test_an_unreadable_version_is_not_called_too_old(self) -> None:
        for text in ("", "unknown", "abc.def", "nightly", "  "):
            with self.subTest(version=text):
                self.assertFalse(too_old(text))


class JsRuntimeTests(unittest.TestCase):
    def test_the_runtimes_jzr_knows_about(self) -> None:
        self.assertEqual(tuple(JS_RUNTIMES), ("deno", "node", "bun", "quickjs"))

    def test_found_runtimes_are_those_on_path_in_jzrs_order(self) -> None:
        present = {"node", "deno", "git"}
        found = found_js_runtimes(lambda name: f"/bin/{name}" if name in present else None)
        self.assertEqual(found, ("deno", "node"))

    def test_nothing_on_path_gives_an_empty_tuple(self) -> None:
        self.assertEqual(found_js_runtimes(lambda name: None), ())

    def test_all_four_are_found(self) -> None:
        self.assertEqual(
            found_js_runtimes(lambda name: f"/bin/{name}"), ("deno", "node", "bun", "quickjs")
        )


# --- build_command ------------------------------------------------------------------------------


def pairs(command: list[str], option: str) -> list[str]:
    """The values that follow each occurrence of ``option``."""
    return [command[i + 1] for i, item in enumerate(command[:-1]) if item == option]


def has_pair(command: list[str], option: str, value: str) -> bool:
    return value in pairs(command, option)


def sort_tokens(command: list[str]) -> list[str]:
    values = pairs(command, "-S")
    return values[0].split(",") if values else []


class BuildCommandTests(TempDirCase):
    def setUp(self) -> None:
        super().setUp()
        self.tool = YtDlp(Path("yt-dlp"), "PATH", ("yt-dlp",))
        self.url = "https://www.youtube.com/watch?v=abc123"
        self.outdir = self.root / "out"
        self.ffmpeg = self.root / "ffmpeg bin"

    def build(
        self, ffmpeg_dir: Path | None = None, tool: YtDlp | None = None, **options: object
    ) -> list[str]:
        options.setdefault("outdir", self.outdir)
        return build_command(
            tool or self.tool, self.url, DownloadOptions(**options), ffmpeg_dir=ffmpeg_dir
        )

    # the invariant parts

    def test_the_command_starts_with_the_tools_own_command(self) -> None:
        tool = YtDlp(Path("script.py"), "JZR_YTDLP", (sys.executable, "script.py"))
        command = self.build(tool=tool)
        self.assertEqual(command[:2], [sys.executable, "script.py"])
        self.assertEqual(self.build()[0], "yt-dlp")

    def test_every_argument_is_a_string(self) -> None:
        command = self.build(
            to="mov",
            max_height=720,
            start=1.5,
            end=9.0,
            subs="en",
            cookies_from_browser="firefox",
            output=self.root / "x.mov",
            overwrite=True,
            playlist=True,
        )
        for item in command:
            self.assertIsInstance(item, str)
            self.assertNotEqual(item, "")

    def test_the_url_is_last_after_a_double_dash(self) -> None:
        for url in (self.url, "--exec=evil", "-x"):
            with self.subTest(url=url):
                command = build_command(
                    self.tool, url, DownloadOptions(outdir=self.outdir), ffmpeg_dir=None
                )
                self.assertEqual(command[-2:], ["--", url])
                self.assertEqual(command.count("--"), 1)

    def test_the_always_passed_flags(self) -> None:
        command = self.build()
        self.assertTrue(has_pair(command, "--encoding", "utf-8"))
        for flag in ("--newline", "--progress", "--no-colors", "--no-abort-on-error"):
            self.assertIn(flag, command)
        self.assertTrue(has_pair(command, "--progress-template", PROGRESS_TEMPLATE))
        self.assertTrue(has_pair(command, "--print", FILE_PRINT))

    def test_every_js_runtime_is_named(self) -> None:
        self.assertEqual(sorted(pairs(self.build(), "--js-runtimes")), sorted(JS_RUNTIMES))

    def test_ffmpeg_location_is_passed_only_when_given(self) -> None:
        self.assertTrue(has_pair(self.build(self.ffmpeg), "--ffmpeg-location", str(self.ffmpeg)))
        self.assertNotIn("--ffmpeg-location", self.build(None))

    def test_a_single_video_url_is_not_expanded_to_its_playlist_by_default(self) -> None:
        command = self.build()
        self.assertIn("--no-playlist", command)
        self.assertNotIn("--yes-playlist", command)

    def test_playlist_on_asks_for_the_whole_list(self) -> None:
        command = self.build(playlist=True)
        self.assertIn("--yes-playlist", command)
        self.assertNotIn("--no-playlist", command)

    # output name

    def test_the_default_output_template_sits_in_the_outdir(self) -> None:
        (value,) = pairs(self.build(), "-o")
        self.assertTrue(value.startswith(str(self.outdir)), value)
        self.assertEqual(value[len(str(self.outdir)) :].lstrip("/\\"), TEMPLATE_TAIL)

    def test_an_explicit_output_is_used_as_given(self) -> None:
        output = self.root / "my clip.mp4"
        self.assertEqual(pairs(self.build(output=output), "-o"), [str(output)])

    # format table

    def test_default_is_the_mp4_preset(self) -> None:
        for options in ({}, {"to": "mp4"}):
            with self.subTest(options=options):
                command = self.build(**options)
                self.assertTrue(has_pair(command, "-t", "mp4"))
                for absent in (
                    "-f",
                    "-x",
                    "--audio-format",
                    "--merge-output-format",
                    "--remux-video",
                    "-S",
                ):
                    self.assertNotIn(absent, command)

    def test_mkv_and_webm_merge_and_remux_into_the_container(self) -> None:
        for container in ("mkv", "webm"):
            with self.subTest(container=container):
                command = self.build(to=container)
                self.assertTrue(has_pair(command, "--merge-output-format", container))
                self.assertTrue(has_pair(command, "--remux-video", container))
                self.assertNotIn("-t", command)
                self.assertNotIn("-S", command)
                self.assertNotIn("-x", command)

    def test_mov_prefers_h264_and_aac_then_merges_and_remuxes_into_mov(self) -> None:
        command = self.build(to="mov")
        self.assertEqual(
            pairs(command, "-S"), ["vcodec:h264,lang,quality,res,fps,hdr:12,acodec:aac"]
        )
        self.assertTrue(has_pair(command, "--merge-output-format", "mov"))
        self.assertTrue(has_pair(command, "--remux-video", "mov"))
        self.assertNotIn("-t", command)

    def test_best_takes_the_best_streams_in_the_container_yt_dlp_picks(self) -> None:
        command = self.build(best=True)
        self.assertTrue(has_pair(command, "-f", "bv*+ba/b"))
        self.assertNotIn("-t", command)
        self.assertNotIn("--merge-output-format", command)
        self.assertNotIn("--remux-video", command)

    def test_best_with_a_container_merges_into_it(self) -> None:
        command = self.build(best=True, to="mkv")
        self.assertTrue(has_pair(command, "-f", "bv*+ba/b"))
        self.assertTrue(has_pair(command, "--merge-output-format", "mkv"))
        self.assertTrue(has_pair(command, "--remux-video", "mkv"))

    def test_each_audio_format_extracts_audio_and_prefers_a_stream_already_in_it(self) -> None:
        matches = {
            "mp3": "mp3",
            "m4a": "mp4a",
            "opus": "opus",
            "ogg": "vorbis",
            "flac": "flac",
            "wav": "wav",
        }
        for audio, codec in matches.items():
            with self.subTest(audio=audio):
                command = self.build(to=audio)
                self.assertTrue(has_pair(command, "-f", f"ba[acodec^={codec}]/ba/b"))
                self.assertIn("-x", command)
                # yt-dlp names the Ogg Vorbis output "vorbis".
                expected = "vorbis" if audio == "ogg" else audio
                self.assertTrue(has_pair(command, "--audio-format", expected))
                self.assertNotIn("-t", command)
                self.assertNotIn("--merge-output-format", command)

    def test_gif_downloads_an_mp4_no_higher_than_720p(self) -> None:
        command = self.build(to="gif")
        self.assertTrue(has_pair(command, "-t", "mp4"))
        self.assertEqual(pairs(command, "-S"), ["res:720"])
        self.assertNotIn("--audio-format", command)

    # max height

    def test_max_height_on_the_default_adds_one_sort(self) -> None:
        command = self.build(max_height=480)
        self.assertTrue(has_pair(command, "-t", "mp4"))
        self.assertEqual(pairs(command, "-S"), ["res:480"])

    def test_max_height_with_best_is_a_sort_beside_the_format(self) -> None:
        command = self.build(best=True, max_height=1080)
        self.assertTrue(has_pair(command, "-f", "bv*+ba/b"))
        self.assertEqual(pairs(command, "-S"), ["res:1080"])

    def test_max_height_is_merged_into_the_sort_of_mov_never_a_second_sort(self) -> None:
        command = self.build(to="mov", max_height=720)
        (value,) = pairs(command, "-S")
        tokens = value.split(",")
        self.assertIn("res:720", tokens)
        for token in ("vcodec:h264", "lang", "quality", "fps", "hdr:12", "acodec:aac"):
            self.assertIn(token, tokens)

    def test_max_height_with_gif_still_has_one_sort(self) -> None:
        command = self.build(to="gif", max_height=480)
        (value,) = pairs(command, "-S")
        self.assertRegex(value, r"(^|,)res:\d+(,|$)")

    def test_max_height_with_mkv_has_exactly_one_sort(self) -> None:
        self.assertEqual(pairs(self.build(to="mkv", max_height=360), "-S"), ["res:360"])

    def test_max_height_is_ignored_for_audio(self) -> None:
        self.assertNotIn("-S", self.build(to="mp3", max_height=720))

    # sections

    def test_start_and_end_download_only_that_part_cut_at_keyframes(self) -> None:
        command = self.build(start=10.0, end=20.5)
        (section,) = pairs(command, "--download-sections")
        self.assertRegex(section, r"^\*10(\.0)?-20\.5$")
        self.assertIn("--force-keyframes-at-cuts", command)

    def test_a_start_alone_runs_to_the_end(self) -> None:
        command = self.build(start=90.0)
        (section,) = pairs(command, "--download-sections")
        self.assertRegex(section, r"^\*90(\.0)?-(inf)?$")
        self.assertIn("--force-keyframes-at-cuts", command)

    def test_an_end_alone_starts_at_zero(self) -> None:
        command = self.build(end=30.0)
        (section,) = pairs(command, "--download-sections")
        self.assertRegex(section, r"^\*(0(\.0)?)?-30(\.0)?$")
        self.assertIn("--force-keyframes-at-cuts", command)

    def test_no_section_flags_without_start_or_end(self) -> None:
        command = self.build()
        self.assertNotIn("--download-sections", command)
        self.assertNotIn("--force-keyframes-at-cuts", command)

    # subtitles

    def test_subs_write_and_embed_the_chosen_languages(self) -> None:
        for langs in ("en", "en,de", "all"):
            with self.subTest(langs=langs):
                command = self.build(subs=langs)
                self.assertIn("--write-subs", command)
                self.assertTrue(has_pair(command, "--sub-langs", langs))
                self.assertIn("--embed-subs", command)
                self.assertNotIn("--write-auto-subs", command)

    def test_no_subtitle_flags_by_default(self) -> None:
        command = self.build()
        for flag in ("--write-subs", "--sub-langs", "--embed-subs", "--write-auto-subs"):
            self.assertNotIn(flag, command)

    # metadata

    def test_metadata_is_embedded_by_default(self) -> None:
        command = self.build()
        self.assertIn("--embed-metadata", command)
        self.assertIn("--embed-chapters", command)

    def test_the_thumbnail_is_embedded_for_formats_that_hold_cover_art(self) -> None:
        for fmt in ("mp4", "mkv", "mov", "m4a", "mp3", "opus", "ogg", "flac"):
            with self.subTest(to=fmt):
                self.assertIn("--embed-thumbnail", self.build(to=fmt))
        self.assertIn("--embed-thumbnail", self.build())

    def test_the_thumbnail_is_not_embedded_where_the_format_cannot_hold_it(self) -> None:
        for fmt in ("webm", "wav", "gif"):
            with self.subTest(to=fmt):
                self.assertNotIn("--embed-thumbnail", self.build(to=fmt))

    def test_no_metadata_turns_all_three_off(self) -> None:
        for fmt in (None, "mp4", "mp3", "mkv"):
            with self.subTest(to=fmt):
                command = self.build(to=fmt, metadata=False)
                for flag in ("--embed-metadata", "--embed-chapters", "--embed-thumbnail"):
                    self.assertNotIn(flag, command)

    # cookies and overwrite

    def test_cookies_from_browser_is_passed_through(self) -> None:
        self.assertTrue(
            has_pair(
                self.build(cookies_from_browser="firefox"), "--cookies-from-browser", "firefox"
            )
        )
        self.assertNotIn("--cookies-from-browser", self.build())

    def test_overwrite_forces_overwrites(self) -> None:
        self.assertIn("--force-overwrites", self.build(overwrite=True))
        self.assertNotIn("--force-overwrites", self.build())


# --- parse_line / error_message -----------------------------------------------------------


class ParseLineTests(unittest.TestCase):
    def test_a_progress_line_with_every_number(self) -> None:
        event = parse_line("[jzr-progress] downloading 1048576 2097152 NA 524288.5 4")
        self.assertEqual(
            event,
            ProgressEvent(
                status="downloading", downloaded=1048576, total=2097152, speed=524288.5, eta=4
            ),
        )

    def test_the_estimate_is_the_total_when_there_is_no_exact_total(self) -> None:
        event = parse_line("[jzr-progress] downloading 1000 NA 2000 150.0 7")
        self.assertEqual(event.total, 2000)
        self.assertEqual(event.downloaded, 1000)

    def test_the_exact_total_wins_over_the_estimate(self) -> None:
        self.assertEqual(parse_line("[jzr-progress] downloading 10 500 900 1.0 1").total, 500)

    def test_na_and_none_are_unknown(self) -> None:
        for line in (
            "[jzr-progress] downloading NA NA NA NA NA",
            "[jzr-progress] downloading None None None None None",
        ):
            with self.subTest(line=line):
                event = parse_line(line)
                self.assertEqual(
                    event,
                    ProgressEvent(
                        status="downloading", downloaded=None, total=None, speed=None, eta=None
                    ),
                )

    def test_a_finished_line(self) -> None:
        event = parse_line("[jzr-progress] finished 2097152 2097152 NA NA NA")
        self.assertEqual(event.status, "finished")
        self.assertEqual((event.downloaded, event.total), (2097152, 2097152))
        self.assertIsNone(event.speed)
        self.assertIsNone(event.eta)

    def test_line_endings_are_not_part_of_the_values(self) -> None:
        for ending in ("\n", "\r\n"):
            with self.subTest(ending=repr(ending)):
                event = parse_line("[jzr-progress] downloading 5 10 NA 2.5 3" + ending)
                self.assertEqual(event, ProgressEvent("downloading", 5, 10, 2.5, 3))

    def test_a_file_line_gives_the_path_with_spaces_and_non_ascii_kept(self) -> None:
        name = "Ünï cödé 日本語 - clip [abc_123].mp4"
        for line in (
            f"[jzr-file] C:\\Users\\Test User\\Videos\\{name}",
            f"[jzr-file] /home/test user/Videos/{name}",
        ):
            for ending in ("", "\n", "\r\n"):
                with self.subTest(line=line, ending=repr(ending)):
                    event = parse_line(line + ending)
                    self.assertEqual(event, FileEvent(Path(line[len("[jzr-file] ") :])))
                    self.assertTrue(str(event.path).endswith(name))
                    self.assertNotIn("\n", str(event.path))
                    self.assertNotIn("\r", str(event.path))

    def test_a_file_path_with_trailing_text_inside_the_name_is_kept_whole(self) -> None:
        event = parse_line("[jzr-file] out/My  Video  [id].mp4")
        self.assertEqual(event.path, Path("out/My  Video  [id].mp4"))

    def test_other_output_is_not_an_event(self) -> None:
        for line in (
            "",
            "\n",
            "[youtube] abc123: Downloading webpage",
            "[download] Destination: clip.mp4",
            "[download]  42.0% of 29.10MiB at 3.40MiB/s ETA 00:05",
            "ERROR: [youtube] abc123: Video unavailable",
            "WARNING: something",
            "jzr-file without brackets",
        ):
            with self.subTest(line=line):
                self.assertIsNone(parse_line(line))


class ErrorMessageTests(unittest.TestCase):
    def test_the_last_error_line_without_its_prefix(self) -> None:
        lines = [
            "WARNING: slow network",
            "ERROR: [youtube] aaa: first problem",
            "[download] noise",
            "ERROR: [youtube] bbb: This video is unavailable",
            "WARNING: trailing warning",
        ]
        self.assertEqual(error_message(lines), "[youtube] bbb: This video is unavailable")

    def test_no_error_gives_none(self) -> None:
        self.assertIsNone(error_message([]))
        self.assertIsNone(
            error_message(["WARNING: x", "[download] 100%", "some ERROR: in the middle"])
        )

    def test_any_iterable_and_line_endings_are_accepted(self) -> None:
        lines = iter(["ERROR: one\r\n", "ERROR: two\n"])
        self.assertEqual(error_message(lines), "two")

    def test_an_error_text_keeps_non_ascii(self) -> None:
        self.assertEqual(error_message(["ERROR: [x] 日本: gone"]), "[x] 日本: gone")


# --- run ----------------------------------------------------------------------------------------


FAKE_YTDLP = """\
import os
import sys


def emit(stream, text, ending=b"\\n"):
    stream.buffer.write(text.encode("utf-8") + ending)
    stream.buffer.flush()


code = 0
for step in sys.argv[1:]:
    kind, _, value = step.partition("=")
    if kind == "out":
        emit(sys.stdout, value)
    elif kind == "outcrlf":
        emit(sys.stdout, value, b"\\r\\n")
    elif kind == "err":
        emit(sys.stderr, value)
    elif kind == "make":
        with open(value, "wb") as handle:
            handle.write(b"data")
    elif kind == "exit":
        code = int(value)
sys.exit(code)
"""


class RunTests(TempDirCase):
    def setUp(self) -> None:
        super().setUp()
        self.script = self.make_file("fake/fake_ytdlp.py", FAKE_YTDLP)
        self.url = "https://example.test/watch?v=abc"

    def run_fake(self, *steps: str, on_progress=None):  # noqa: ANN001, ANN201
        return run([sys.executable, str(self.script), *steps], self.url, on_progress=on_progress)

    def test_a_file_made_by_the_process_is_written(self) -> None:
        target = self.root / "out" / "Clip [abc].mp4"
        target.parent.mkdir()
        outcome = self.run_fake(f"make={target}", f"out=[jzr-file] {target}")
        self.assertEqual(outcome.url, self.url)
        self.assertEqual(outcome.written, (target,))
        self.assertEqual(outcome.skipped, ())
        self.assertEqual(outcome.errors, ())
        self.assertEqual(outcome.returncode, 0)

    def test_a_file_older_than_the_process_is_skipped(self) -> None:
        old = self.make_file("out/Old [abc].mp4", b"already here")
        long_ago = time.time() - 3600
        os.utime(old, (long_ago, long_ago))
        outcome = self.run_fake(f"out=[jzr-file] {old}")
        self.assertEqual(outcome.skipped, (old,))
        self.assertEqual(outcome.written, ())
        self.assertEqual(outcome.errors, ())
        self.assertEqual(outcome.returncode, 0)

    def test_written_and_skipped_files_are_told_apart_in_one_run(self) -> None:
        old = self.make_file("out/1 - Old [a].mp4")
        long_ago = time.time() - 86400
        os.utime(old, (long_ago, long_ago))
        new = self.root / "out" / "2 - New [b].mp4"
        outcome = self.run_fake(f"out=[jzr-file] {old}", f"make={new}", f"out=[jzr-file] {new}")
        self.assertEqual(outcome.skipped, (old,))
        self.assertEqual(outcome.written, (new,))
        self.assertEqual(outcome.returncode, 0)

    def test_paths_with_spaces_and_non_ascii_survive_the_pipe(self) -> None:
        target = self.root / "out" / "Ünï cödé 日本語 [x y].mp4"
        target.parent.mkdir()
        outcome = self.run_fake(f"make={target}", f"outcrlf=[jzr-file] {target}")
        self.assertEqual(outcome.written, (target,))

    def test_progress_lines_reach_the_callback_in_order(self) -> None:
        events = []
        target = self.root / "p.mp4"
        self.run_fake(
            "out=[youtube] abc: Downloading webpage",
            "out=[jzr-progress] downloading 100 200 NA 50.0 2",
            "outcrlf=[jzr-progress] downloading 200 200 NA 60.5 0",
            "out=[jzr-progress] finished 200 200 NA NA NA",
            f"make={target}",
            f"out=[jzr-file] {target}",
            on_progress=events.append,
        )
        self.assertEqual(
            events,
            [
                ProgressEvent("downloading", 100, 200, 50.0, 2),
                ProgressEvent("downloading", 200, 200, 60.5, 0),
                ProgressEvent("finished", 200, 200, None, None),
            ],
        )

    def test_progress_without_a_callback_is_fine(self) -> None:
        target = self.root / "q.mp4"
        outcome = self.run_fake(
            "out=[jzr-progress] downloading 1 2 NA NA NA",
            f"make={target}",
            f"out=[jzr-file] {target}",
        )
        self.assertEqual(outcome.written, (target,))

    def test_error_lines_are_collected_without_their_prefix_and_the_return_code_kept(self) -> None:
        outcome = self.run_fake(
            "err=WARNING: slow",
            "err=ERROR: [youtube] aaa: This video is unavailable",
            "err=ERROR: [youtube] bbb: Private video",
            "exit=1",
        )
        self.assertEqual(
            outcome.errors,
            ("[youtube] aaa: This video is unavailable", "[youtube] bbb: Private video"),
        )
        self.assertEqual(outcome.returncode, 1)
        self.assertEqual(outcome.written, ())
        self.assertFalse(any("wrote no file" in text for text in outcome.errors))

    def test_one_bad_playlist_item_keeps_the_files_of_the_others(self) -> None:
        good = self.root / "list" / "1 - Good [a].mp4"
        good.parent.mkdir()
        outcome = self.run_fake(
            f"make={good}",
            f"out=[jzr-file] {good}",
            "err=ERROR: [youtube] b: unavailable",
            "exit=1",
        )
        self.assertEqual(outcome.written, (good,))
        self.assertEqual(outcome.errors, ("[youtube] b: unavailable",))
        self.assertEqual(outcome.returncode, 1)

    def test_a_non_zero_return_code_is_kept_as_is(self) -> None:
        outcome = self.run_fake("err=ERROR: boom", "exit=3")
        self.assertEqual(outcome.returncode, 3)

    def test_exit_zero_with_no_file_and_no_error_is_a_failure(self) -> None:
        outcome = self.run_fake("out=[youtube] abc: Downloading webpage")
        self.assertEqual(outcome.written, ())
        self.assertEqual(outcome.skipped, ())
        self.assertTrue(
            any("yt-dlp wrote no file" in text for text in outcome.errors), outcome.errors
        )

    def test_exit_zero_with_only_a_skipped_file_is_not_a_failure(self) -> None:
        old = self.make_file("out/Old [abc].mp4")
        long_ago = time.time() - 3600
        os.utime(old, (long_ago, long_ago))
        outcome = self.run_fake(f"out=[jzr-file] {old}")
        self.assertFalse(any("wrote no file" in text for text in outcome.errors))

    def test_a_real_error_is_not_hidden_by_the_no_file_message(self) -> None:
        outcome = self.run_fake("err=ERROR: nothing to download", "exit=1")
        self.assertEqual(outcome.errors, ("nothing to download",))


class RunStderrTests(TempDirCase):
    def test_a_lot_of_stderr_does_not_block_the_process(self) -> None:
        script = self.make_file(
            "fake/noisy.py",
            textwrap.dedent(
                """\
                import sys
                for i in range(20000):
                    sys.stderr.write("WARNING: line %d padding padding padding padding\\n" % i)
                sys.stderr.write("ERROR: the end\\n")
                sys.exit(1)
                """
            ),
        )
        outcome = run([sys.executable, str(script)], "https://example.test/x")
        self.assertEqual(outcome.errors, ("the end",))
        self.assertEqual(outcome.returncode, 1)


class TranscriptCommandTests(unittest.TestCase):
    """The two runs of ``jzr transcript``: the information, then one caption track."""

    TOOL = YtDlp(Path("yt-dlp"), "PATH", ("python", "yt-dlp"))
    URL = "https://example.test/watch?v=--exec"

    def info_command(self, **options: str) -> list[str]:
        from jzr_tools.core.ytdlp import build_info_command

        return build_info_command(self.TOOL, self.URL, **options)

    def captions_command(self, key: str, *, automatic: bool, ext: str, **options: str) -> list[str]:
        from jzr_tools.core.captions import Track
        from jzr_tools.core.ytdlp import build_captions_command

        track = Track(
            key=key,
            lang=key.removesuffix("-orig"),
            ext=ext,
            automatic=automatic,
            translated=False,
        )
        return build_captions_command(
            self.TOOL, track, Path("work") / "info.json", Path("work") / "folder", **options
        )

    def test_the_information_is_read_as_json_without_downloading(self) -> None:
        command = self.info_command()
        self.assertEqual(command[:2], ["python", "yt-dlp"])
        for flag in (
            "-J",
            "--flat-playlist",
            "--no-playlist",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
        ):
            self.assertIn(flag, command)
        runtimes = [command[i + 1] for i, a in enumerate(command) if a == "--js-runtimes"]
        self.assertEqual(runtimes, list(JS_RUNTIMES))
        self.assertEqual(command[-2:], ["--", self.URL])
        self.assertNotIn("--cookies-from-browser", command)

    def test_the_captions_come_from_the_saved_information_and_no_url(self) -> None:
        command = self.captions_command("en", automatic=False, ext="json3")
        self.assertEqual(command[:2], ["python", "yt-dlp"])
        loaded = command[command.index("--load-info-json") + 1]
        self.assertEqual(Path(loaded), Path("work") / "info.json")
        self.assertIn("--skip-download", command)
        self.assertNotIn("--", command)
        self.assertFalse([word for word in command if "://" in word])
        target = Path(command[command.index("-o") + 1])
        self.assertEqual(target.parent, Path("work") / "folder")
        self.assertEqual(command[command.index("--sub-format") + 1], "json3")

    def test_uploader_and_automatic_tracks_use_their_own_flag(self) -> None:
        uploader = self.captions_command("de", automatic=False, ext="vtt")
        self.assertIn("--write-subs", uploader)
        self.assertNotIn("--write-auto-subs", uploader)
        self.assertEqual(uploader[uploader.index("--sub-format") + 1], "vtt")
        automatic = self.captions_command("de", automatic=True, ext="srt")
        self.assertIn("--write-auto-subs", automatic)
        self.assertNotIn("--write-subs", automatic)
        self.assertEqual(automatic[automatic.index("--sub-format") + 1], "srt")

    def test_the_key_is_given_as_an_escaped_regular_expression(self) -> None:
        for key, pattern in (("en-orig", r"en\-orig"), ("pt-BR", r"pt\-BR"), ("en", "en")):
            with self.subTest(key=key):
                command = self.captions_command(key, automatic=True, ext="json3")
                self.assertEqual(command[command.index("--sub-langs") + 1], pattern)

    def test_cookies_go_to_both_commands(self) -> None:
        for command in (
            self.info_command(cookies_from_browser="firefox"),
            self.captions_command(
                "en", automatic=False, ext="json3", cookies_from_browser="firefox"
            ),
        ):
            self.assertEqual(command[command.index("--cookies-from-browser") + 1], "firefox")


class ModuleHygieneTests(unittest.TestCase):
    def test_importing_the_module_does_not_import_click_or_the_network_stack(self) -> None:
        import subprocess

        src = Path(__file__).resolve().parents[1] / "src"
        code = (
            "import sys\n"
            "import jzr_tools.core.ytdlp, jzr_tools.core.ytdlp_install\n"
            "print('click' in sys.modules, 'urllib.request' in sys.modules)\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", code],
            env={**os.environ, "PYTHONPATH": str(src)},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "False False")


if __name__ == "__main__":
    unittest.main()
