"""The two questions jzr asks only when needed (docs/features/config).

A system ffmpeg without an encoder the job needs, and a system yt-dlp that is
too old. Both "system" tools are stand-ins on a PATH that holds nothing else,
the installers are replaced by functions that drop stand-ins into jzr's data
folder, and whether someone is there to answer is
``jzr_tools.commands._batch._interactive``.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest import mock

from jzr_tools.core import ffmpeg_install, ytdlp_install

from config_fixtures import (
    FAKE_YTDLP,
    ConfigCase,
    describe,
    err,
    make_path_ytdlp,
    toml_string,
)
from media_fixtures import recorded_calls
from test_transcript_cli import EVENTS, TEXT, information, json3
from test_trim_cli import audio_probe, make_tool, video_probe

URL = "https://example.test/watch?v=abc123"
OTHER_URL = "https://example.test/watch?v=def456"
INTERACTIVE = "jzr_tools.commands._batch._interactive"
FFMPEG_INSTALL = "jzr_tools.core.ffmpeg_install"
YTDLP_INSTALL = "jzr_tools.core.ytdlp_install"
FFMPEG_NOTE = (
    'note: jzr will keep using your ffmpeg (tools.ffmpeg = "system"). '
    "Undo: jzr config unset tools.ffmpeg"
)
YTDLP_NOTE = (
    'note: jzr will keep using your yt-dlp (tools.yt-dlp = "system"). '
    "Undo: jzr config unset tools.yt-dlp"
)
NO_ENCODER = "this ffmpeg build has no"
OLD_YTDLP = "2025.01.01"


def unknown(encoder: str) -> str:
    return f"Unknown encoder '{encoder}'\n"


@dataclass(frozen=True)
class Media:
    """One command that encodes, run on two files."""

    name: str
    args: tuple[str, ...]
    sources: tuple[str, str]
    outputs: tuple[str, str]
    encoder: str


COMMANDS = (
    Media(
        "audio convert",
        ("audio", "convert", "--to", "mp3"),
        ("song.wav", "tune.wav"),
        ("song.mp3", "tune.mp3"),
        "libmp3lame",
    ),
    Media(
        "video convert",
        ("video", "convert", "--to", "mp4", "--codec", "h264"),
        ("a.mov", "b.mov"),
        ("a.mp4", "b.mp4"),
        "libx264",
    ),
    Media(
        "compress",
        ("video", "compress"),
        ("a.mov", "b.mov"),
        ("a_compressed.mp4", "b_compressed.mp4"),
        "libx264",
    ),
    Media("gif", ("video", "gif"), ("a.mov", "b.mov"), ("a.gif", "b.gif"), "gif"),
    Media(
        "trim",
        ("video", "trim", "--start", "1", "--end", "3"),
        ("a.mov", "b.mov"),
        ("a_trim.mov", "b_trim.mov"),
        "libx264",
    ),
)
AUDIO, VIDEO = COMMANDS[0], COMMANDS[1]


# --- ffmpeg ------------------------------------------------------------------------


class EncoderCase(ConfigCase):
    def setUp(self) -> None:
        super().setUp()
        self.media = self.root / "media"
        self.media.mkdir()
        self.probes = {
            "stdout": video_probe(),
            "by_name": {".wav": audio_probe("pcm_s16le", "wav")},
        }
        self.ffprobe = make_tool(self.system, "ffprobe", **self.probes)
        self.system_ffmpeg = self.failing(unknown("libx264"))

        # Where jzr's own copy goes. A stand-in cannot be an .exe, so on Windows
        # the place jzr looks in is moved to one that holds .cmd files.
        self.own = self.data / "ffmpeg" / "bin"
        if os.name == "nt":
            self.patch(
                f"{FFMPEG_INSTALL}.tool_path",
                side_effect=lambda name, *a, **k: self.own / f"{name}.cmd",
            )
        self.own_fails: str | None = None

        source = ffmpeg_install.pick_source("Windows", "AMD64")
        archive = ffmpeg_install.Archive(
            "https://example.test/ffmpeg.zip", "ffmpeg.zip", "a" * 64, 81_000_000
        )
        release = ffmpeg_install.Release(source, "9.0", (archive,))
        self.resolve = self.patch(f"{FFMPEG_INSTALL}.resolve", return_value=release)
        self.patch(f"{FFMPEG_INSTALL}.pick_source", return_value=source)
        self.installer = self.patch(f"{FFMPEG_INSTALL}.install", side_effect=self.drop_tools)
        self.patch(f"{FFMPEG_INSTALL}.urlopen_fetch", side_effect=AssertionError("fetched"))

    def patch(self, target: str, **kwargs: object):  # noqa: ANN201
        patcher = mock.patch(target, **kwargs)
        found = patcher.start()
        self.addCleanup(patcher.stop)
        return found

    def failing(self, stderr: str) -> str:
        """Make the ffmpeg on PATH fail every encode with ``stderr``."""
        return make_tool(self.system, "ffmpeg", code=1, stderr=stderr)

    def working_ffmpeg(self, folder: Path) -> str:
        folder.mkdir(parents=True, exist_ok=True)
        make_tool(folder, "ffprobe", **self.probes)
        return make_tool(folder, "ffmpeg")

    def drop_tools(self, *args: object, **kwargs: object) -> None:
        """Stand-in for a real install: an ffmpeg and ffprobe in jzr's folder."""
        self.working_ffmpeg(self.own)
        if self.own_fails is not None:
            make_tool(self.own, "ffmpeg", code=1, stderr=self.own_fails)

    def own_ffmpeg(self) -> str:
        return str(self.own / ("ffmpeg.cmd" if os.name == "nt" else "ffmpeg"))

    def encodes(self, tool: str) -> int:
        return sum("-i" in call for call in recorded_calls(tool))

    def sources(self, command: Media) -> list[Path]:
        paths = [self.media / name for name in command.sources]
        for path in paths:
            path.write_bytes(b"\0" * 10_000)  # larger than what compress writes back
        return paths

    def run_media(
        self,
        command: Media,
        *,
        input: str = "",  # noqa: A002
        interactive: bool = True,
        fail_with: str | None = None,
        **variables: str,
    ):  # noqa: ANN201
        self.failing(unknown(command.encoder) if fail_with is None else fail_with)
        sources = self.sources(command)
        with mock.patch(INTERACTIVE, return_value=interactive):
            return self.invoke([*command.args, *map(str, sources)], input=input, **variables)

    def question(self, command: Media) -> str:
        return (
            f"Your ffmpeg ({self.system_ffmpeg}) has no {command.encoder} encoder. "
            "Download jzr's own ffmpeg (81.0 MB)?"
        )

    def assert_asked(self, result: object, command: Media, times: int = 1) -> None:
        output = os.path.normcase(err(result))
        self.assertEqual(
            output.count(os.path.normcase(self.question(command))), times, describe(result)
        )

    def assert_not_asked(self, result: object) -> None:
        self.assertNotIn("Download", result.output, describe(result))  # type: ignore[attr-defined]
        self.installer.assert_not_called()

    def assert_both_fail(self, result: object, command: Media) -> None:
        self.assertEqual(result.exit_code, 1, describe(result))  # type: ignore[attr-defined]
        self.assertNotIn("Traceback", describe(result))
        self.assertEqual(
            result.output.count(f"{NO_ENCODER} {command.encoder} encoder"),  # type: ignore[attr-defined]
            2,
            describe(result),
        )
        for name in command.outputs:
            self.assertFalse((self.media / name).exists(), name)

    def assert_both_written(self, result: object, command: Media) -> None:
        self.assertEqual(result.exit_code, 0, describe(result))  # type: ignore[attr-defined]
        for name in command.outputs:
            self.assertTrue((self.media / name).is_file(), f"{name}\n{describe(result)}")

    def clear_outputs(self, command: Media) -> None:
        for name in command.outputs:
            (self.media / name).unlink(missing_ok=True)


class EncoderQuestionTests(EncoderCase):
    def test_yes_installs_and_redoes_the_file_and_the_rest_use_the_new_copy(self) -> None:
        for command in COMMANDS:
            with self.subTest(command=command.name):
                shutil.rmtree(self.data / "ffmpeg", ignore_errors=True)
                (self.system / "ffmpeg.json.argv").unlink(missing_ok=True)
                self.installer.reset_mock()

                result = self.run_media(command, input="y\n")

                self.assert_both_written(result, command)
                self.assert_asked(result, command)
                self.installer.assert_called_once()
                self.assertEqual(self.encodes(self.system_ffmpeg), 1)
                self.assertEqual(self.encodes(self.own_ffmpeg()), 2)
                # The first try is not reported as a failure: the file was redone.
                self.assertNotIn(NO_ENCODER, result.output)
                self.assertFalse(self.config_file.exists())
                self.clear_outputs(command)

    def test_no_keeps_the_system_one_and_is_not_asked_again(self) -> None:
        for command in COMMANDS:
            with self.subTest(command=command.name):
                self.config_file.unlink(missing_ok=True)

                result = self.run_media(command, input="n\ny\n")

                self.assert_asked(result, command)
                self.assert_both_fail(result, command)
                self.installer.assert_not_called()
                self.assertEqual(self.saved("tools", "ffmpeg"), "system")
                self.assertEqual(err(result).count(FFMPEG_NOTE), 1, describe(result))

                again = self.run_media(command, input="y\n")

                self.assert_not_asked(again)
                self.assert_both_fail(again, command)
                self.assertNotIn(FFMPEG_NOTE, again.output)

    def test_no_with_auto_written_out_saves_system_and_keeps_the_comments(self) -> None:
        self.write_config('# mine\n[tools]\nffmpeg = "auto"  # why\n')
        result = self.run_media(VIDEO, input="n\n")
        self.assert_asked(result, VIDEO)
        self.assertEqual(self.saved("tools", "ffmpeg"), "system")
        self.assertIn("# mine", self.config_text())
        self.assertIn("# why", self.config_text())

    def test_a_failed_download_saves_nothing_and_is_not_offered_again(self) -> None:
        self.installer.side_effect = ffmpeg_install.InstallError("the download broke off")
        for command in (AUDIO, VIDEO):
            with self.subTest(command=command.name):
                result = self.run_media(command, input="y\ny\n")
                self.assert_asked(result, command)
                self.assertIn("the download broke off", err(result))
                self.assert_both_fail(result, command)
                self.assertFalse(self.config_file.exists())
                self.assertNotIn("keep using", result.output)

    def test_a_release_that_cannot_be_looked_up_saves_nothing(self) -> None:
        self.resolve.side_effect = ffmpeg_install.InstallError("could not reach the host")
        result = self.run_media(VIDEO, input="y\n")
        self.assertIn("could not reach the host", err(result), describe(result))
        self.assert_both_fail(result, VIDEO)
        self.assertFalse(self.config_file.exists())
        self.installer.assert_not_called()

    def test_ctrl_c_at_the_question_saves_nothing(self) -> None:
        # An end of input at a prompt is what Click makes of Ctrl+C: an Abort.
        result = self.run_media(VIDEO, input="")
        self.assert_asked(result, VIDEO)
        self.assertNotEqual(result.exit_code, 0, describe(result))
        self.assertNotIn("Traceback", describe(result))
        self.assertFalse(self.config_file.exists())
        self.installer.assert_not_called()

    def test_a_new_copy_that_lacks_the_encoder_too_is_not_asked_about(self) -> None:
        self.own_fails = unknown("libx264")
        result = self.run_media(VIDEO, input="y\ny\n")
        self.assert_asked(result, VIDEO)
        self.installer.assert_called_once()
        self.assert_both_fail(result, VIDEO)
        self.assertFalse(self.config_file.exists())

    def test_without_a_person_the_failure_names_the_command_that_fixes_it(self) -> None:
        for command in COMMANDS:
            with self.subTest(command=command.name):
                result = self.run_media(command, input="y\n", interactive=False)
                self.assert_not_asked(result)
                self.assert_both_fail(result, command)
                self.assertEqual(
                    result.output.count(
                        f"{NO_ENCODER} {command.encoder} encoder; run: jzr ffmpeg install"
                    ),
                    2,
                    describe(result),
                )
                self.assertFalse(self.config_file.exists())

    def assert_no_question_and_no_advice(self, result: object) -> None:
        self.assert_not_asked(result)
        self.assertNotIn("jzr ffmpeg install", result.output)  # type: ignore[attr-defined]
        self.assertNotIn("keep using", result.output)  # type: ignore[attr-defined]

    def check_silent(self, **kwargs: object) -> None:
        """The failure as today, with and without a person, for each command."""
        for command in COMMANDS:
            for interactive in (True, False):
                with self.subTest(command=command.name, interactive=interactive):
                    result = self.run_media(
                        command,
                        input="y\n",
                        interactive=interactive,
                        **kwargs,  # type: ignore[arg-type]
                    )
                    self.assert_no_question_and_no_advice(result)
                    self.assert_both_fail(result, command)

    def assert_asked_when_nothing_is_chosen(self) -> None:
        """The control for the silent cases: the same run does ask without the choice."""
        self.config_file.unlink(missing_ok=True)
        asked = self.run_media(VIDEO, input="n\n")
        self.assert_asked(asked, VIDEO)
        self.config_file.unlink()

    def test_the_setting_system_is_not_asked(self) -> None:
        self.assert_asked_when_nothing_is_chosen()
        self.set_tool("ffmpeg", "system")
        self.check_silent()

    def test_an_ffmpeg_from_a_variable_is_not_asked_about(self) -> None:
        self.assert_asked_when_nothing_is_chosen()
        self.check_silent(JZR_FFMPEG=self.system_ffmpeg, JZR_FFPROBE=self.ffprobe)

    def test_an_ffmpeg_from_a_path_in_the_file_is_not_asked_about(self) -> None:
        self.assert_asked_when_nothing_is_chosen()
        self.set_tool("ffmpeg", self.system_ffmpeg)
        self.check_silent()

    def test_jzrs_own_copy_is_not_asked_about(self) -> None:
        self.working_ffmpeg(self.own)
        for command in (AUDIO, VIDEO):
            for interactive in (True, False):
                with self.subTest(command=command.name, interactive=interactive):
                    make_tool(self.own, "ffmpeg", code=1, stderr=unknown(command.encoder))
                    result = self.run_media(command, input="y\n", interactive=interactive)
                    self.assert_no_question_and_no_advice(result)
                    self.assert_both_fail(result, command)
        self.assertGreater(self.encodes(self.own_ffmpeg()), 0)
        self.assertEqual(self.encodes(self.system_ffmpeg), 0)

    def test_other_failures_are_not_asked_about(self) -> None:
        self.assert_asked_when_nothing_is_chosen()
        for text in (unknown("libfoo"), "Invalid data found when processing input\n"):
            for command in (AUDIO, VIDEO):
                for interactive in (True, False):
                    with self.subTest(text=text, command=command.name, interactive=interactive):
                        result = self.run_media(
                            command, input="y\n", interactive=interactive, fail_with=text
                        )
                        self.assertEqual(result.exit_code, 1, describe(result))
                        self.assert_no_question_and_no_advice(result)
                        self.assertFalse(self.config_file.exists())

    def test_a_setting_that_cannot_be_saved_does_not_crash(self) -> None:
        broken = '[tools\nffmpeg = "system"\n'
        for command in (AUDIO, VIDEO):
            with self.subTest(command=command.name):
                # A file that is not TOML counts as `auto` and is never rewritten.
                self.write_config(broken)
                result = self.run_media(command, input="n\ny\n")
                self.assert_asked(result, command)
                self.assert_both_fail(result, command)
                self.assertEqual(self.config_text(), broken)
                self.assertIn("not valid TOML", err(result))
                self.assertNotIn("keep using", result.output)
                self.installer.assert_not_called()


class DownloadGifQuestionTests(EncoderCase):
    """`jzr download --to gif` encodes with ffmpeg after yt-dlp is done."""

    def setUp(self) -> None:
        super().setUp()
        self.out = self.root / "out"
        self.failing(unknown("gif"))
        self.ytdlp = make_path_ytdlp(self.root / "mine")

    def download(self, *, input: str = "", interactive: bool = True, **variables: str):  # noqa: A002, ANN201
        args = ["download", URL, OTHER_URL, "--to", "gif", "--outdir", str(self.out)]
        with mock.patch(INTERACTIVE, return_value=interactive):
            return self.invoke(args, input=input, JZR_YTDLP=str(self.ytdlp), **variables)

    def gifs(self) -> list[str]:
        return sorted(p.name for p in self.out.glob("*.gif")) if self.out.exists() else []

    def question_text(self) -> str:
        return (
            f"Your ffmpeg ({self.system_ffmpeg}) has no gif encoder. "
            "Download jzr's own ffmpeg (81.0 MB)?"
        )

    def assert_question(self, result: object, times: int = 1) -> None:
        output = os.path.normcase(err(result))
        self.assertEqual(
            output.count(os.path.normcase(self.question_text())), times, describe(result)
        )

    def test_yes_makes_both_gifs_with_the_new_copy(self) -> None:
        result = self.download(input="y\n")
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assert_question(result)
        self.installer.assert_called_once()
        self.assertEqual(self.gifs(), ["Clip abc123 [abc123].gif", "Clip def456 [def456].gif"])
        self.assertEqual(self.encodes(self.system_ffmpeg), 1)
        self.assertEqual(self.encodes(self.own_ffmpeg()), 2)
        self.assertNotIn(NO_ENCODER, result.output)

    def test_no_keeps_the_system_one_and_asks_once(self) -> None:
        result = self.download(input="n\ny\n")
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assert_question(result)
        self.assertEqual(result.output.count(f"{NO_ENCODER} gif encoder"), 2, describe(result))
        self.assertEqual(self.saved("tools", "ffmpeg"), "system")
        self.assertEqual(err(result).count(FFMPEG_NOTE), 1, describe(result))
        self.assertEqual(self.gifs(), [])
        self.installer.assert_not_called()

    def test_a_failed_download_of_ffmpeg_saves_nothing(self) -> None:
        self.installer.side_effect = ffmpeg_install.InstallError("the download broke off")
        result = self.download(input="y\ny\n")
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assert_question(result)
        self.assertIn("the download broke off", err(result))
        self.assertFalse(self.config_file.exists())

    def test_without_a_person_the_failure_names_the_command(self) -> None:
        result = self.download(interactive=False)
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertEqual(
            result.output.count(f"{NO_ENCODER} gif encoder; run: jzr ffmpeg install"),
            2,
            describe(result),
        )
        self.installer.assert_not_called()
        self.assertFalse(self.config_file.exists())


# --- yt-dlp ------------------------------------------------------------------------

# jzr's own copy in these tests: it notes that it ran, then is the stand-in.
OWN_YTDLP = """\
import json, runpy, sys
from pathlib import Path

with open(Path(__file__).with_name("ran.log"), "a", encoding="utf-8") as handle:
    handle.write(json.dumps(sys.argv[1:]) + "\\n")
runpy.run_path({fake!r}, run_name="__main__")
"""


class OldYtDlpCase(ConfigCase):
    def setUp(self) -> None:
        super().setUp()
        self.log = self.root / "ytdlp.log"
        self.out = self.root / "out"
        tools = self.root / "tools"
        tools.mkdir()
        self.ffmpeg = make_tool(tools, "ffmpeg")
        self.ffprobe = make_tool(tools, "ffprobe")
        self.info_file = self.root / "info.json"
        self.info_file.write_text(json.dumps(information()), encoding="utf-8")
        self.captions_file = self.root / "captions.data"
        self.captions_file.write_bytes(json3(*EVENTS))
        # Never a real yt-dlp: PATH holds only the stand-in.
        self.program = make_path_ytdlp(self.system, OLD_YTDLP)

        asset = ytdlp_install.pick_asset("Linux", "x86_64", "glibc")
        archive = ffmpeg_install.Archive(
            f"https://example.test/{asset.name}", asset.name, "a" * 64, 23_600_000
        )
        release = ytdlp_install.Release("2026.12.05", archive)
        self.resolve = self.patch(f"{YTDLP_INSTALL}.resolve", return_value=release)
        self.installer = self.patch(f"{YTDLP_INSTALL}.install", side_effect=self.drop_copy)
        self.patch(f"{YTDLP_INSTALL}.urlopen_fetch", side_effect=AssertionError("fetched"))

    def patch(self, target: str, **kwargs: object):  # noqa: ANN201
        patcher = mock.patch(target, **kwargs)
        found = patcher.start()
        self.addCleanup(patcher.stop)
        return found

    def drop_copy(self, *args: object, **kwargs: object) -> None:
        program = self.jzr_ytdlp_copy()
        program.write_text(OWN_YTDLP.format(fake=str(FAKE_YTDLP)), encoding="utf-8")

    def environment(self, **extra: str | None) -> dict[str, str]:
        base = {
            "JZR_FFMPEG": self.ffmpeg,
            "JZR_FFPROBE": self.ffprobe,
            "FAKE_YTDLP_LOG": str(self.log),
            "FAKE_YTDLP_INFO": str(self.info_file),
            "FAKE_YTDLP_CAPTIONS": str(self.captions_file),
        }
        return super().environment(**{**base, **extra})

    def command(self, name: str) -> list[str]:
        if name == "download":
            return ["download", URL, "--outdir", str(self.out), "--overwrite"]
        return ["transcript", URL]

    def run_command(
        self,
        name: str,
        *,
        input: str = "",  # noqa: A002
        interactive: bool = True,
        **variables: str,
    ):  # noqa: ANN201
        with mock.patch(INTERACTIVE, return_value=interactive):
            return self.invoke(self.command(name), input=input, **variables)

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def real_runs(self) -> list[list[str]]:
        """Runs that were to fetch something, as opposed to --version and -U."""
        return [call for call in self.calls() if call not in (["--version"], ["-U"])]

    def fresh(self) -> None:
        shutil.rmtree(self.data, ignore_errors=True)
        self.data.mkdir()
        self.config_file.unlink(missing_ok=True)
        self.log.unlink(missing_ok=True)
        self.installer.reset_mock()

    def question(self) -> str:
        return f"Your yt-dlp {OLD_YTDLP} is too old. Download jzr's own (23.6 MB)?"

    def assert_refused_as_today(self, result: object) -> None:
        self.assertEqual(result.exit_code, 1, describe(result))  # type: ignore[attr-defined]
        self.assertNotIn("Traceback", describe(result))
        self.assertIn(f"yt-dlp {OLD_YTDLP}", err(result))
        self.assertIn("is too old", err(result))
        self.assertEqual(self.real_runs(), [])


class YtDlpQuestionTests(OldYtDlpCase):
    def test_yes_installs_and_goes_on_with_jzrs_copy(self) -> None:
        for name in ("download", "transcript"):
            with self.subTest(command=name):
                self.fresh()
                result = self.run_command(name, input="y\n")

                self.assertEqual(result.exit_code, 0, describe(result))
                self.assertEqual(result.output.count(self.question()), 1, describe(result))
                self.installer.assert_called_once()
                ran = (self.data / "yt-dlp" / "ran.log").read_text(encoding="utf-8")
                self.assertIn(URL if name == "download" else "--load-info-json", ran)
                self.assertIn(self.question(), err(result))
                if name == "transcript":
                    # Click's test runner puts the typed answer on stdout, ahead of the text.
                    self.assertEqual(result.stdout.removeprefix(" y\n"), TEXT)
                else:
                    self.assertTrue((self.out / "Clip abc123 [abc123].mp4").is_file())
                self.assertFalse(self.config_file.exists())

    def test_no_saves_system_says_how_to_undo_and_is_not_asked_again(self) -> None:
        for name in ("download", "transcript"):
            with self.subTest(command=name):
                self.fresh()
                result = self.run_command(name, input="n\n")

                self.assertEqual(result.output.count(self.question()), 1, describe(result))
                self.assert_refused_as_today(result)
                self.installer.assert_not_called()
                self.assertEqual(self.saved("tools", "yt-dlp"), "system")
                self.assertEqual(err(result).count(YTDLP_NOTE), 1, describe(result))

                again = self.run_command(name, input="y\n")

                self.assertNotIn("Download", again.output)
                self.assertNotIn(YTDLP_NOTE, again.output)
                self.assert_refused_as_today(again)
                self.installer.assert_not_called()

    def test_a_failed_download_saves_nothing(self) -> None:
        self.installer.side_effect = ytdlp_install.InstallError("the download broke off")
        for name in ("download", "transcript"):
            with self.subTest(command=name):
                self.fresh()
                result = self.run_command(name, input="y\n")

                self.assertEqual(result.output.count(self.question()), 1, describe(result))
                self.assertIn("the download broke off", err(result))
                self.assert_refused_as_today(result)
                self.assertFalse(self.config_file.exists())
                self.assertNotIn("keep using", result.output)

    def test_ctrl_c_at_the_question_saves_nothing(self) -> None:
        for name in ("download", "transcript"):
            with self.subTest(command=name):
                self.fresh()
                result = self.run_command(name, input="")

                self.assertIn(self.question(), result.output, describe(result))
                self.assertNotEqual(result.exit_code, 0, describe(result))
                self.assertNotIn("Traceback", describe(result))
                self.assertFalse(self.config_file.exists())
                self.installer.assert_not_called()
                self.assertEqual(self.real_runs(), [])

    def test_a_setting_that_cannot_be_saved_does_not_crash(self) -> None:
        broken = "[tools\n"
        for name in ("download", "transcript"):
            with self.subTest(command=name):
                self.fresh()
                self.write_config(broken)
                result = self.run_command(name, input="n\n")

                self.assertIn(self.question(), result.output, describe(result))
                self.assert_refused_as_today(result)
                self.assertEqual(self.config_text(), broken)
                self.assertNotIn("keep using", result.output)

    def assert_no_question(self, name: str, **kwargs: object):  # noqa: ANN201
        result = self.run_command(name, input="y\n", **kwargs)  # type: ignore[arg-type]
        self.assertNotIn("Download jzr's own", result.output, describe(result))
        self.assertNotIn("Download yt-dlp", result.output, describe(result))
        self.assertNotIn("keep using", result.output)
        self.installer.assert_not_called()
        return result

    def test_without_a_person_the_message_is_todays(self) -> None:
        for name in ("download", "transcript"):
            with self.subTest(command=name):
                self.fresh()
                result = self.assert_no_question(name, interactive=False)
                self.assert_refused_as_today(result)
                self.assertIn("Run: jzr ytdlp install", err(result))
                self.assertFalse(self.config_file.exists())

    def test_the_setting_system_is_not_asked(self) -> None:
        for name in ("download", "transcript"):
            with self.subTest(command=name):
                self.fresh()
                self.set_tool("yt-dlp", "system")
                self.assert_refused_as_today(self.assert_no_question(name))

    def test_a_yt_dlp_from_the_variable_or_a_path_is_not_asked_about(self) -> None:
        for name in ("download", "transcript"):
            for chosen in ("variable", "path"):
                with self.subTest(command=name, chosen=chosen):
                    self.fresh()
                    variables = {}
                    if chosen == "variable":
                        variables["JZR_YTDLP"] = str(self.program)
                    else:
                        # Found here and nowhere else, so it is the file that chose it.
                        self.write_config(f"[tools]\nyt-dlp = {toml_string(self.program)}\n")
                        variables["PATH"] = str(self.home)
                    result = self.assert_no_question(name, **variables)
                    self.assert_refused_as_today(result)

    def test_jzrs_own_old_copy_is_not_asked_about(self) -> None:
        for name in ("download", "transcript"):
            with self.subTest(command=name):
                self.fresh()
                own = self.jzr_ytdlp_copy()
                own.with_suffix(".updated").write_text(OLD_YTDLP, encoding="utf-8")
                self.resolve.side_effect = ytdlp_install.InstallError("offline")
                result = self.assert_no_question(name)
                self.assert_refused_as_today(result)
                self.assertFalse(self.config_file.exists())
                self.resolve.side_effect = None

    def test_one_that_can_update_itself_is_not_asked_about(self) -> None:
        for name in ("download", "transcript"):
            with self.subTest(command=name):
                self.fresh()
                self.program = make_path_ytdlp(self.system, None)
                updated = self.program.with_suffix(".updated")
                updated.unlink(missing_ok=True)
                # Old until its -U "installs" the newer one.
                result = self.assert_no_question(
                    name, FAKE_YTDLP_VERSION=OLD_YTDLP, FAKE_YTDLP_NEWER="2026.12.20"
                )
                self.assertEqual(result.exit_code, 0, describe(result))
                self.assertIn(["-U"], self.calls())


if __name__ == "__main__":
    unittest.main()
