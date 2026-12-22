"""CLI behaviour of `jzr transcript` against a stand-in yt-dlp (``fake_ytdlp.py``).

The behaviour is docs/features/transcript/spec.md. The stand-in prints the
information a test gives it for ``-J``, and writes the caption file a test gives
it for ``--load-info-json``; it writes nothing when jzr asks for a track that the
information does not have. A stand-in ``node`` is on PATH, so the note about a
missing JavaScript runtime only shows where a test takes it away.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

from jzr_tools.core.media import format_size

from fake_ytdlp import DEFAULT_VERSION
from test_ytdlp_cli import (
    HOST,
    MODULE,
    NEW_VERSION,
    NO_YTDLP_ON_PATH,
    NOT_FOUND,
    OLD_VERSION,
    YtDlpCliCase,
)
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

JS_RUNTIMES = ("deno", "node", "bun", "quickjs", "qjs")

# Two captions close together, then one after a pause of five seconds.
EVENTS = (
    (1000, 2000, "Hello there."),
    (3500, 1500, "General Kenobi."),
    (10000, 1000, "New paragraph."),
)
TEXT = "Hello there. General Kenobi.\n\nNew paragraph.\n"
STAMPED = "[0:01] Hello there.\n[0:03] General Kenobi.\n[0:10] New paragraph.\n"
SRT = (
    "1\n00:00:01,000 --> 00:00:03,000\nHello there.\n\n"
    "2\n00:00:03,500 --> 00:00:05,000\nGeneral Kenobi.\n\n"
    "3\n00:00:10,000 --> 00:00:11,000\nNew paragraph.\n"
)


def value_after(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def formats(*extensions: str) -> list[dict[str, str]]:
    extensions = extensions or ("json3", "srv1", "srv3", "ttml", "srt", "vtt")
    return [{"ext": ext, "url": f"https://example.test/timedtext?fmt={ext}"} for ext in extensions]


def information(
    language: str | None = "en-US",
    subs: tuple[str, ...] = ("en",),
    auto: tuple[str, ...] = ("en", "en-orig", "de"),
) -> dict[str, object]:
    return {
        "id": "abc123",
        "title": "Clip abc123 — видео",
        "ext": "mp4",
        "language": language,
        "subtitles": {key: formats() for key in subs},
        "automatic_captions": {key: formats() for key in auto},
    }


def json3(*events: tuple[int, int, str]) -> bytes:
    found = [
        {"tStartMs": start, "dDurationMs": duration, "segs": [{"utf8": text}]}
        for start, duration, text in events
    ]
    return json.dumps({"events": found}, ensure_ascii=False).encode("utf-8")


class TranscriptCase(FakeYtDlpCase):
    def setUp(self) -> None:
        super().setUp()
        self.info_file = self.root / "info.json"
        self.captions_file = self.root / "captions.data"
        self.use(information(), json3(*EVENTS))

        self.runtimes = self.root / "runtimes"
        self.runtimes.mkdir()
        write_fake_program(self.runtimes, "node")

        # Where jzr's temporary folders would go, and the folder it runs in.
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        temporary = mock.patch.object(tempfile, "tempdir", str(self.scratch))
        temporary.start()
        self.addCleanup(temporary.stop)
        self.work = self.root / "work"
        self.work.mkdir()
        before = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, before)

    def environment(self, **extra: str | None) -> dict[str, str]:
        environ = super().environment()
        for name in ("FORCE_COLOR", "NO_COLOR"):
            environ.pop(name, None)
        environ.update(
            JZR_CONFIG_DIR=str(self.root / "config"),
            PATH=path_without(*JS_RUNTIMES, first=(self.runtimes,)),
            FAKE_YTDLP_INFO=str(self.info_file),
            FAKE_YTDLP_CAPTIONS=str(self.captions_file),
        )
        for key, value in extra.items():
            if value is None:
                environ.pop(key, None)
            else:
                environ[key] = value
        return environ

    def use(self, info: object = None, captions: bytes | str | None = None) -> None:
        if info is not None:
            self.info_file.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        if captions is not None:
            data = captions.encode("utf-8") if isinstance(captions, str) else captions
            self.captions_file.write_bytes(data)

    def transcript(self, *args: str, **extra: str | None):  # noqa: ANN201
        return self.invoke(["transcript", *args], **extra)

    def info_runs(self) -> list[list[str]]:
        return [call for call in self.calls() if "-J" in call]

    def caption_runs(self) -> list[list[str]]:
        return [call for call in self.calls() if "--load-info-json" in call]

    def assert_no_crash(self, result: object) -> None:
        self.assert_no_traceback(result)
        crashed = result.exception  # type: ignore[attr-defined]
        if crashed is not None and not isinstance(crashed, SystemExit):
            self.fail(f"crashed with {crashed!r}\n{describe(result)}")

    def assert_text(self, result: object, expected: str) -> None:
        self.assertEqual(result.exit_code, 0, describe(result))  # type: ignore[attr-defined]
        self.assertEqual(result.stdout, expected, describe(result))  # type: ignore[attr-defined]
        self.assert_no_crash(result)

    def assert_nothing_left(self) -> None:
        for run in self.caption_runs():
            info = Path(value_after(run, "--load-info-json"))
            folder = Path(value_after(run, "-o")).parent
            self.assertFalse(info.exists(), f"{info} is still there")
            self.assertFalse(folder.exists(), f"{folder} is still there")
        self.assertEqual(sorted(p.name for p in self.scratch.iterdir()), [])
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), [])


class PrintingTests(TranscriptCase):
    def test_the_words_go_to_stdout_as_paragraphs_and_nothing_else_is_said(self) -> None:
        result = self.transcript(URL)
        self.assert_text(result, TEXT)
        self.assertEqual(err(result), "")
        self.assert_nothing_left()

    def test_timestamps_give_one_line_per_caption(self) -> None:
        self.assert_text(self.transcript(URL, "--timestamps"), STAMPED)

    def test_to_srt_gives_subrip(self) -> None:
        self.assert_text(self.transcript(URL, "--to", "srt"), SRT)

    def test_to_txt_is_the_default(self) -> None:
        self.assert_text(self.transcript(URL, "--to", "txt"), TEXT)

    def test_a_terminal_gets_the_transcript_as_it_is(self) -> None:
        self.assert_text(self.transcript(URL, FORCE_COLOR="1"), TEXT)

    def test_text_outside_ascii_comes_through(self) -> None:
        self.use(captions=json3((0, 1000, "Привет, мир."), (1000, 1000, "これは 😀")))
        address = "https://example.test/watch?v=видео"
        self.assert_text(self.transcript(address), "Привет, мир. これは 😀\n")

    def test_automatic_captions_that_roll_up_are_printed_once_with_a_note(self) -> None:
        rolled = "\n".join(
            [
                "WEBVTT",
                "Kind: captions",
                "Language: en",
                "",
                "00:00:04.280 --> 00:00:06.830 align:start position:0%",
                " ",
                "This<00:00:04.760><c> is</c><00:00:04.960><c> a three.</c>",
                "",
                "00:00:06.830 --> 00:00:06.840 align:start position:0%",
                "This is a three.",
                " ",
                "",
                "00:00:06.840 --> 00:00:08.350 align:start position:0%",
                "This is a three.",
                "and<00:00:07.040><c> rendered</c>",
                "",
            ]
        )
        info = information("en", subs=(), auto=())
        info["automatic_captions"] = {"en-orig": formats("vtt", "vtt")}
        self.use(info, rolled)
        result = self.transcript(URL)
        self.assert_text(result, "This is a three. and rendered\n")
        self.assertEqual(err(result), "note: automatic captions (en)\n")
        self.assertEqual(value_after(self.caption_runs()[0], "--sub-format"), "vtt")

    def test_srt_captions_are_read_when_that_is_all_there_is(self) -> None:
        info = information("en", subs=(), auto=())
        info["subtitles"] = {"en": formats("srt")}
        self.use(info, "1\n00:00:01,000 --> 00:00:02,000\n<i>Only srt.</i>\n")
        self.assert_text(self.transcript(URL), "Only srt.\n")


class NoteTests(TranscriptCase):
    def test_a_machine_translation_says_so(self) -> None:
        result = self.transcript(URL, "--lang", "de")
        self.assert_text(result, TEXT)
        self.assertEqual(err(result), "note: automatic captions, machine-translated (de)\n")

    def test_lang_matches_without_regard_to_case(self) -> None:
        result = self.transcript(URL, "--lang", "DE")
        self.assert_text(result, TEXT)
        self.assertEqual(err(result), "note: automatic captions, machine-translated (de)\n")
        self.assertEqual(value_after(self.caption_runs()[0], "--sub-langs"), "de")

    def test_another_language_than_the_videos_is_said(self) -> None:
        self.use(information("ja", subs=("en",), auto=()))
        result = self.transcript(URL)
        self.assert_text(result, TEXT)
        self.assertEqual(err(result), "note: no captions in ja; using en\n")

    def test_both_notes_when_the_other_language_is_automatic(self) -> None:
        self.use(information("ja", subs=(), auto=("en-orig",)))
        result = self.transcript(URL)
        self.assert_text(result, TEXT)
        self.assertCountEqual(
            err(result).splitlines(),
            ["note: no captions in ja; using en", "note: automatic captions (en)"],
        )


class RunTests(TranscriptCase):
    def test_the_information_is_read_first_and_the_captions_come_from_it(self) -> None:
        result = self.transcript(URL)
        self.assert_text(result, TEXT)
        self.assertEqual(
            [call for call in self.calls() if call != ["--version"]],
            [*self.info_runs(), *self.caption_runs()],
        )
        self.assertEqual(len(self.info_runs()), 1)
        self.assertEqual(len(self.caption_runs()), 1)
        first, second = self.info_runs()[0], self.caption_runs()[0]
        for flag in ("--flat-playlist", "--no-playlist", "--skip-download"):
            self.assertIn(flag, first)
        self.assertEqual(first[-2:], ["--", URL])
        self.assertIn("--skip-download", second)
        self.assertNotIn(URL, second)

    def test_only_the_chosen_track_is_asked_for(self) -> None:
        self.assert_text(self.transcript(URL), TEXT)
        run = self.caption_runs()[0]
        self.assertIn("--write-subs", run)
        self.assertNotIn("--write-auto-subs", run)
        self.assertEqual(value_after(run, "--sub-langs"), "en")
        self.assertEqual(value_after(run, "--sub-format"), "json3")

    def test_an_automatic_track_is_asked_for_by_its_key_as_a_regular_expression(self) -> None:
        self.use(information("en", subs=()))
        self.assert_text(self.transcript(URL), TEXT)
        run = self.caption_runs()[0]
        self.assertIn("--write-auto-subs", run)
        self.assertNotIn("--write-subs", run)
        self.assertEqual(value_after(run, "--sub-langs"), r"en\-orig")

    def test_the_url_cannot_be_read_as_an_option(self) -> None:
        tricky = "https://example.test/watch?v=--exec"
        self.assert_text(self.transcript("--", tricky), TEXT)
        self.assertEqual(self.info_runs()[0][-2:], ["--", tricky])

    def test_cookies_are_given_to_both_runs(self) -> None:
        self.assert_text(self.transcript(URL, "--cookies-from-browser", "firefox"), TEXT)
        self.assertEqual(len(self.info_runs() + self.caption_runs()), 2)
        for run in (*self.info_runs(), *self.caption_runs()):
            self.assertEqual(value_after(run, "--cookies-from-browser"), "firefox")

    def test_no_cookies_unless_asked(self) -> None:
        self.assert_text(self.transcript(URL), TEXT)
        for run in (*self.info_runs(), *self.caption_runs()):
            self.assertNotIn("--cookies-from-browser", run)

    def test_ffmpeg_is_not_needed(self) -> None:
        nowhere = str(self.root / "nowhere" / "ffmpeg")
        result = self.transcript(URL, JZR_FFMPEG=nowhere, JZR_FFPROBE=nowhere)
        self.assert_text(result, TEXT)
        self.assertEqual(err(result), "")


class OutputFileTests(TranscriptCase):
    def setUp(self) -> None:
        super().setUp()
        self.out.mkdir()

    def written(self, target: Path, *args: str) -> str:
        result = self.transcript(URL, "-o", str(target), *args)
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assert_no_crash(result)
        data = target.read_bytes()
        line = f"{URL} -> {target} ({format_size(len(data))})\n"
        self.assertEqual(result.stdout, line, describe(result))
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), [target.name])
        self.assert_nothing_left()
        self.assertFalse(data.startswith(b"\xef\xbb\xbf"), "the file has a BOM")
        self.assertNotIn(b"\r", data)
        return data.decode("utf-8")

    def test_a_txt_file_holds_the_paragraphs(self) -> None:
        self.assertEqual(self.written(self.out / "talk.txt"), TEXT)

    def test_an_srt_name_makes_subrip(self) -> None:
        self.assertEqual(self.written(self.out / "talk.srt"), SRT)

    def test_to_that_agrees_with_the_name_is_accepted(self) -> None:
        self.assertEqual(self.written(self.out / "talk.srt", "--to", "srt"), SRT)

    def test_timestamps_go_into_a_txt_file(self) -> None:
        self.assertEqual(self.written(self.out / "talk.txt", "--timestamps"), STAMPED)

    def test_text_outside_ascii_is_written_as_utf_8(self) -> None:
        self.use(captions=json3((0, 1000, "Привет — これは 😀")))
        self.assertEqual(self.written(self.out / "talk.txt"), "Привет — これは 😀\n")

    def test_overwrite_replaces_an_existing_file(self) -> None:
        target = self.out / "talk.txt"
        target.write_bytes(b"earlier")
        self.assertEqual(self.written(target, "--overwrite"), TEXT)

    def test_a_relative_name_is_written_in_the_current_folder(self) -> None:
        result = self.transcript(URL, "-o", "talk.txt")
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual((self.work / "talk.txt").read_bytes(), TEXT.encode("utf-8"))
        self.assertRegex(result.stdout, rf"^{re.escape(URL)} -> .*talk\.txt \(\d+ B\)\n$")


class UsageErrorTests(TranscriptCase):
    def assert_usage_error(self, args: list[str], *needles: str) -> None:
        result = self.transcript(*args)
        self.assertEqual(result.exit_code, 2, describe(result))
        self.assertNotIn("No such command", err(result))
        self.assertRegex(err(result), r"Usage: \S+ transcript ", describe(result))
        for needle in needles:
            self.assertIn(needle, err(result), describe(result))
        self.assertEqual(result.stdout, "")
        self.assert_no_crash(result)
        self.assertEqual(self.calls(), [], "yt-dlp was started despite the usage error")

    def test_timestamps_are_text_only(self) -> None:
        self.assert_usage_error([URL, "--timestamps", "--to", "srt"], "--timestamps")
        self.assert_usage_error([URL, "--timestamps", "-o", "talk.srt"], "--timestamps")

    def test_output_must_end_in_txt_or_srt(self) -> None:
        for name in ("talk.md", "talk", "talk.vtt"):
            with self.subTest(name):
                self.assert_usage_error([URL, "-o", name], name)

    def test_output_and_to_must_agree(self) -> None:
        self.assert_usage_error([URL, "-o", "talk.srt", "--to", "txt"], "--to")
        self.assert_usage_error([URL, "-o", "talk.txt", "--to", "srt"], "--to")

    def test_output_cannot_be_a_folder(self) -> None:
        folder = self.root / "folder.txt"
        folder.mkdir()
        self.assert_usage_error([URL, "-o", str(folder)], "folder.txt")
        self.assert_usage_error([URL, "-o", str(folder), "--overwrite"], "folder.txt")
        self.assertEqual(list(folder.iterdir()), [])

    def test_an_existing_file_needs_overwrite(self) -> None:
        target = self.root / "talk.txt"
        target.write_bytes(b"earlier")
        self.assert_usage_error([URL, "-o", str(target)], "talk.txt")
        self.assertEqual(target.read_bytes(), b"earlier")

    def test_overwrite_needs_output(self) -> None:
        self.assert_usage_error([URL, "--overwrite"], "--overwrite")

    def test_lang_must_be_a_language_code(self) -> None:
        for text in ("", "1en", "-en", "en_US", "en,de", "en.*", "en us"):
            with self.subTest(text=text):
                self.assert_usage_error([URL, f"--lang={text}"], "--lang")

    def test_an_unknown_format_is_refused(self) -> None:
        self.assert_usage_error([URL, "--to", "vtt"], "--to")

    def test_it_takes_exactly_one_url(self) -> None:
        self.assert_usage_error([], "URL")
        self.assert_usage_error([URL, OTHER_URL], OTHER_URL)


class FailureTests(TranscriptCase):
    def assert_failure(self, reason: str, *args: str, then: str = "", **extra: str | None) -> None:
        """One fail line, exit 1, nothing on stdout, no file, nothing left behind."""
        target = self.root / "never.txt"
        for options in ((), ("-o", str(target))):
            with self.subTest(to_a_file=bool(options)):
                result = self.transcript(URL, *args, *options, **extra)
                self.assertEqual(result.exit_code, 1, describe(result))
                self.assertEqual(result.stdout, "", describe(result))
                self.assertEqual(err(result), f"fail {URL}: {reason}\n{then}", describe(result))
                self.assert_no_crash(result)
                self.assertFalse(target.exists())
                self.assert_nothing_left()

    def test_yt_dlps_own_error_about_the_video(self) -> None:
        self.assert_failure(
            "[youtube] abc123: This video is unavailable", FAKE_YTDLP_SCENARIO="unavailable"
        )
        self.assertEqual(self.caption_runs(), [])

    def test_yt_dlps_own_error_about_the_captions(self) -> None:
        self.assert_failure(
            "Unable to download video subtitles for 'en': HTTP Error 429: Too Many Requests",
            FAKE_YTDLP_SCENARIO="captions_fail",
        )
        self.assertEqual(len(self.caption_runs()), 2)

    def test_a_video_without_captions(self) -> None:
        info = information(subs=(), auto=())
        info["subtitles"] = {"live_chat": [{"ext": "json", "url": "https://example.test/chat"}]}
        self.use(info)
        self.assert_failure("the video has no captions")
        self.assertEqual(self.caption_runs(), [])

    def test_a_language_that_is_not_there_names_what_is(self) -> None:
        self.use(information("en", subs=("de", "en"), auto=("en-orig", "de", "fr")))
        self.assert_failure(
            "no captions in xx (uploader: de, en; automatic: en and 2 translations)",
            "--lang",
            "xx",
        )
        self.assertEqual(self.caption_runs(), [])

    def test_empty_captions(self) -> None:
        self.use(captions=b'{"events": []}')
        self.assert_failure("the captions are empty")

    def test_a_playlist(self) -> None:
        self.use({"_type": "playlist", "id": "PL1", "title": "List", "entries": [{"id": "a"}]})
        self.assert_failure("this is a playlist; give the URL of one video")
        self.assertEqual(self.caption_runs(), [])

    def test_a_failure_leaves_an_existing_file_alone_despite_overwrite(self) -> None:
        target = self.root / "talk.txt"
        target.write_bytes(b"earlier")
        result = self.transcript(
            URL, "-o", str(target), "--overwrite", FAKE_YTDLP_SCENARIO="captions_fail"
        )
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn(f"fail {URL}: ", err(result))
        self.assertEqual(target.read_bytes(), b"earlier")

    def test_runs_that_give_nothing_or_nonsense_fail_without_a_traceback(self) -> None:
        cases = {
            "no information": ({"FAKE_YTDLP_SCENARIO": "nothing"}, None),
            "no caption file": ({"FAKE_YTDLP_SCENARIO": "captions_nothing"}, None),
            "a broken caption file": ({}, b"this is not json"),
        }
        for name, (environment, data) in cases.items():
            with self.subTest(name):
                self.use(captions=data)
                result = self.transcript(URL, **environment)
                self.assertEqual(result.exit_code, 1, describe(result))
                self.assertEqual(result.stdout, "", describe(result))
                self.assertIn(f"fail {URL}: ", err(result))
                self.assert_no_crash(result)
                self.assert_nothing_left()


class JavaScriptRuntimeTests(TranscriptCase):
    def without_runtime(self) -> str:
        return path_without(*JS_RUNTIMES)

    def test_a_success_without_a_runtime_says_nothing(self) -> None:
        result = self.transcript(URL, PATH=self.without_runtime())
        self.assert_text(result, TEXT)
        self.assertEqual(err(result), "")

    def test_a_yt_dlp_failure_is_followed_by_the_note(self) -> None:
        for scenario in ("unavailable", "captions_fail"):
            with self.subTest(scenario):
                result = self.transcript(
                    URL, PATH=self.without_runtime(), FAKE_YTDLP_SCENARIO=scenario
                )
                self.assertEqual(result.exit_code, 1, describe(result))
                lines = err(result).splitlines()
                self.assertEqual(len(lines), 2, describe(result))
                self.assertTrue(lines[0].startswith(f"fail {URL}: "), describe(result))
                self.assertEqual(lines[1], JS_RUNTIME_NOTE)

    def test_another_failure_has_no_note(self) -> None:
        self.use(information(subs=(), auto=()))
        result = self.transcript(URL, PATH=self.without_runtime())
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertEqual(err(result), f"fail {URL}: the video has no captions\n")


class FindingYtDlpTests(TranscriptCase):
    def assert_stopped(self, result: object, message: str) -> None:
        self.assertEqual(result.exit_code, 1, describe(result))  # type: ignore[attr-defined]
        self.assertEqual(result.stdout, "")  # type: ignore[attr-defined]
        self.assertIn(message, err(result), describe(result))
        self.assertEqual(self.info_runs() + self.caption_runs(), [])
        self.assert_no_crash(result)

    def test_no_yt_dlp_without_a_terminal_says_how_to_install_it(self) -> None:
        result = self.transcript(URL, JZR_YTDLP=None, PATH=path_without(*NO_YTDLP_ON_PATH))
        self.assert_stopped(result, NOT_FOUND)

    def test_a_jzr_ytdlp_that_names_no_file(self) -> None:
        result = self.transcript(URL, JZR_YTDLP=str(self.root / "nowhere" / "yt-dlp.py"))
        self.assert_stopped(result, "JZR_YTDLP")

    def test_a_too_old_yt_dlp(self) -> None:
        result = self.transcript(URL, FAKE_YTDLP_VERSION="2025.10.1")
        self.assert_stopped(result, "yt-dlp 2025.10.1 at ")
        self.assertIn(
            "is too old (jzr needs 2025.11.12 or newer). Run: jzr ytdlp install", err(result)
        )


class OwnCopyTests(TranscriptCase, YtDlpCliCase):
    """jzr's own yt-dlp: offered and updated as for `jzr download`, never on stdout."""

    def with_copy(self, *options: str):  # noqa: ANN201
        self.write_copy(OLD_VERSION, checked=self.week_ago())
        return self.transcript(
            URL,
            *options,
            JZR_YTDLP=None,
            PATH=path_without(*NO_YTDLP_ON_PATH, *JS_RUNTIMES, first=(self.runtimes,)),
            FAKE_YTDLP_VERSION=OLD_VERSION,
        )

    def week_ago(self):  # noqa: ANN201
        import datetime

        return datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=8)

    def test_a_week_old_copy_is_updated_first(self) -> None:
        with (
            mock.patch(f"{MODULE}.resolve", return_value=self.release(NEW_VERSION)),
            mock.patch(
                f"{MODULE}.install", return_value=self.installed_result(NEW_VERSION)
            ) as install,
        ):
            result = self.with_copy()
        self.assert_text(result, TEXT)
        install.assert_called_once()
        self.assertIn(f"Updating yt-dlp {OLD_VERSION} to {NEW_VERSION}", err(result))

    def test_a_failed_update_is_a_note_and_the_copy_is_used(self) -> None:
        failure = self.install_module.InstallError(f"could not download yt-dlp from {HOST}")
        with mock.patch(f"{MODULE}.resolve", side_effect=failure):
            result = self.with_copy()
        self.assert_text(result, TEXT)
        self.assertIn("note: could not update yt-dlp (", err(result))

    def test_no_update_skips_the_check(self) -> None:
        with mock.patch(f"{MODULE}.resolve", side_effect=AssertionError("looked up")) as resolve:
            result = self.with_copy("--no-update")
        self.assert_text(result, TEXT)
        resolve.assert_not_called()

    def test_on_a_terminal_a_missing_yt_dlp_is_offered(self) -> None:
        def install(*_args: object, **_kwargs: object):  # noqa: ANN202
            self.write_copy(DEFAULT_VERSION)
            return self.installed_result()

        with (
            mock.patch("jzr_tools.commands._batch._interactive", return_value=True),
            mock.patch(f"{MODULE}.resolve", return_value=self.release()),
            mock.patch(f"{MODULE}.install", side_effect=install),
        ):
            result = self.invoke(
                ["transcript", URL],
                input="y\n",
                JZR_YTDLP=None,
                PATH=path_without(*NO_YTDLP_ON_PATH, *JS_RUNTIMES, first=(self.runtimes,)),
            )
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertIn("Download yt-dlp", err(result))
        self.assertIn("installed yt-dlp", err(result))
        # The test runner echoes the typed answer; nothing of the install may follow it.
        self.assertTrue(result.stdout.endswith(TEXT), describe(result))
        self.assertNotIn("yt-dlp", result.stdout)


class McpCallTests(TranscriptCase):
    def call(self, **extra: str | None):  # noqa: ANN201
        from jzr_tools.commands import _mcp_tools

        with mock.patch.dict(os.environ, self.environment(**extra), clear=True):
            return _mcp_tools.call("transcript", {"url": URL})

    def test_the_tool_answers_with_the_words(self) -> None:
        result = self.call()
        self.assertFalse(result.is_error, result.text)
        self.assertIn(TEXT.strip(), result.text)

    def test_a_failure_gives_the_reason_and_the_exit_code(self) -> None:
        result = self.call(FAKE_YTDLP_SCENARIO="unavailable")
        self.assertIn(f"fail {URL}: [youtube] abc123: This video is unavailable", result.text)
        self.assertIn("[exit code 1]", result.text)


class HelpTests(TranscriptCase):
    def test_help_lists_the_options_and_starts_nothing(self) -> None:
        result = self.transcript("--help")
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertIn("Print the words of a video from its captions (yt-dlp).", result.stdout)
        for option in (
            "--lang",
            "--timestamps",
            "--to",
            "--output",
            "--overwrite",
            "--cookies-from-browser",
            "--no-update",
        ):
            self.assertIn(option, result.stdout)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
