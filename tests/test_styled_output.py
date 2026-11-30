"""What jzr prints when the output counts as a terminal.

Every run here sets FORCE_COLOR=1 and NO_COLOR=1, so the output is styled
(marks, frames, aligned tables, short paths) without colour codes and with no
width limit. The expected text is built with the pieces of
``jzr_tools.terminal.Terminal``, so a command must use them rather than draw
its own look. Values that depend on the machine (encoded sizes, tool
versions, install folders) are taken from the same command run piped, which
``test_piped_output`` pins character for character.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
import re
import shutil
import sys
import unittest
from unittest import mock

import click

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import test_piped_output as po  # noqa: E402
from jzr_tools.core import ffmpeg as core_ffmpeg  # noqa: E402
from jzr_tools.core.network import KillPortResult  # noqa: E402
from jzr_tools.terminal import Terminal  # noqa: E402
from media_fixtures import HAVE_FFMPEG, Clips, make_fake_tool  # noqa: E402
from test_jwt_cli import SECRET, make_token  # noqa: E402
from ytdlp_fixtures import write_fake_program  # noqa: E402

T = Terminal(styled=True, color=False, ascii=False, width=None)
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
STYLED_ENV = {"FORCE_COLOR": "1", "NO_COLOR": "1"}


# --- reading the piped form -------------------------------------------------


def parse_done(text: str) -> tuple[str, str, str]:
    """Source, target and detail of the first ``S -> D (detail)`` line."""
    match = re.match(r"^(.+?) -> (\S+?)(?: \((.*)\))?$", text.splitlines()[0])
    assert match, f"no result line in {text!r}"
    return match.group(1), match.group(2), match.group(3) or ""


def key_value_rows(lines: list[str]) -> list[tuple[str, str]]:
    """Rows of ``  key  value`` (the keys padded, a blank key for a continuation)."""
    rows = []
    for line in lines:
        body = line[2:]
        if body.startswith(" "):
            rows.append(("", body.strip()))
        else:
            key, value = re.split(r"\s{2,}", body, maxsplit=1)
            rows.append((key, value))
    return rows


def info_cards(text: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """The cards of a piped info listing: a title line, indented rows, blank line between."""
    return [
        (block.splitlines()[0], key_value_rows(block.splitlines()[1:]))
        for block in text.strip("\n").split("\n\n")
    ]


def colon_rows(text: str) -> list[tuple[str, str]]:
    """Rows of ``name: value``."""
    return [tuple(line.split(": ", 1)) for line in text.splitlines()]  # type: ignore[misc]


def spaced_rows(text: str) -> list[tuple[str, str]]:
    """Rows of ``Name   value`` with at least two spaces between."""
    return [tuple(re.split(r"\s{2,}", line, maxsplit=1)) for line in text.splitlines()]  # type: ignore[misc]


def cards(*items: tuple[str, list[tuple[str, str]]]) -> str:
    """Cards one after the other with a blank line between."""
    return "\n".join(T.card(title, rows) for title, rows in items)


class Styled(po.Piped):
    """A temporary world, and runs of the same command piped and as a terminal."""

    def styled(self, args, *, env=None, input=None):  # noqa: A002, ANN001, ANN201
        result = self.run_jzr(" ".join(args), args, input=input, env={**STYLED_ENV, **(env or {})})
        for text in (result.stdout, result.stderr):
            self.assertNotIn("\x1b", text, "NO_COLOR output holds colour codes")
        return result

    def piped(self, args, *, env=None, input=None):  # noqa: A002, ANN001, ANN201
        return self.run_jzr(" ".join(args), args, input=input, env=env)

    def piped_in_copy(self, args, *, env=None):  # noqa: ANN001, ANN201
        """Run piped in a copy of the working folder, so the real folder is left as it was."""
        copy = self.root / f"copy{len(list(self.root.glob('copy*')))}"
        shutil.copytree(self.work, copy)
        previous = os.getcwd()
        os.chdir(copy)
        try:
            return self.piped(args, env=env)
        finally:
            os.chdir(previous)

    def expect(self, result, stdout, stderr="", code=0):  # noqa: ANN001
        self.assertEqual(stdout, result.stdout, "stdout")
        self.assertEqual(stderr, result.stderr, "stderr")
        self.assertEqual(code, result.exit_code, "exit code")


# --- terminal or not --------------------------------------------------------


class StreamTests(Styled):
    def test_the_test_runner_streams_are_utf8(self) -> None:
        @click.command()
        def show() -> None:
            click.echo(sys.stdout.encoding)
            click.echo(sys.stderr.encoding, err=True)

        result = po.runner.invoke(show, [])
        self.assertEqual("utf-8", result.stdout.strip().lower())
        self.assertEqual("utf-8", result.stderr.strip().lower())

    def test_forced_colour_alone_adds_codes_and_strips_to_the_plain_look(self) -> None:
        self.put("a.png", po.ipf.rgb_png())
        self.put("two.pdf", po.fx.marked(2))
        for args in (
            ["image", "convert", "a.png", "--to", "bmp", "--dry-run"],
            ["image", "info", "a.png"],
            ["pdf", "info", "two.pdf"],
            ["hash", "a.png", "--expect", "00" * 32],
        ):
            with self.subTest(args=args):
                coloured = self.run_jzr("c", args, env={"FORCE_COLOR": "1"})
                bare = self.styled(args)
                self.assertIn("\x1b", coloured.stdout)
                self.assertEqual(bare.stdout, ANSI.sub("", coloured.stdout))
                self.assertEqual(bare.stderr, ANSI.sub("", coloured.stderr))
                self.assertEqual(bare.exit_code, coloured.exit_code)

    def test_plain_switch_gives_the_piped_output_even_when_colour_is_forced(self) -> None:
        self.put("a.png", po.ipf.rgb_png())
        self.put("two.pdf", po.fx.marked(2))
        self.put("one.txt", "one\n")
        self.put(".env", "A=1\nB=2\n")
        self.put("other.env", "A=2\nC=3\n")
        for args in (
            ["image", "convert", "a.png", "--to", "bmp", "--dry-run"],
            ["image", "convert", "missing-for-sure.png", "a.png", "--to", "bmp", "--dry-run"],
            ["image", "info", "a.png", "a.png"],
            ["pdf", "info", "two.pdf"],
            ["hash", "one.txt", "--expect", "00" * 32],
            ["env", "compare", ".env", "other.env", "--values"],
            ["file", "rename", "--replace", "one", "uno"],
            ["bind", "list"],
        ):
            with self.subTest(args=args):
                piped = self.piped(args)
                forced = self.run_jzr("p", args, env={"FORCE_COLOR": "1", "JZR_PLAIN": "1"})
                self.expect(forced, piped.stdout, piped.stderr, piped.exit_code)
                for text in (forced.stdout, forced.stderr):
                    self.assertNotIn("\x1b", text)


# --- batch lines ------------------------------------------------------------


class ImageBatchTests(Styled):
    def setUp(self) -> None:
        super().setUp()
        self.put("a.png", po.ipf.rgb_png())
        self.put("b.png", po.ipf.rgb_png(seed=9))
        self.put("bad.png", po.ipf.not_an_image())

    def test_converted_then_skipped(self) -> None:
        args = ["image", "convert", "a.png", "--to", "jpg"]
        _, _, detail = parse_done(self.piped_in_copy(args).stdout)
        self.assertTrue(detail, "the piped line carries a size")
        self.expect(
            self.styled(args),
            T.result("ok", "a.png", "a.jpg", detail) + "\n" + T.summary({"converted": 1}) + "\n",
        )
        self.expect(
            self.styled(args),
            T.summary({"skipped": 1}) + "\n",
            T.result("skip", "a.png", detail="target exists (use --overwrite)") + "\n",
        )

    def test_one_bad_file_fails_alone(self) -> None:
        args = ["image", "convert", "b.png", "bad.png", "--to", "webp", "--outdir", "out"]
        _, _, detail = parse_done(self.piped_in_copy(args).stdout)
        self.expect(
            self.styled(args),
            T.result("ok", "b.png", str(Path("out") / "b.webp"), detail)
            + "\n"
            + T.summary({"converted": 1, "failed": 1})
            + "\n",
            T.result("fail", "bad.png", detail="not a readable image") + "\n",
            1,
        )

    def test_dry_run_plans_every_file(self) -> None:
        self.expect(
            self.styled(["image", "convert", "a.png", "b.png", "--to", "bmp", "--dry-run"]),
            T.result("plan", "a.png", "a.bmp")
            + "\n"
            + T.result("plan", "b.png", "b.bmp")
            + "\n"
            + T.summary({"planned": 2})
            + "\n",
        )

    def test_a_source_inside_the_working_folder_is_shortened(self) -> None:
        absolute = str(self.work / "a.png")
        result = self.styled(["image", "convert", absolute, "--to", "bmp", "--dry-run"])
        self.expect(
            result,
            T.result("plan", "a.png", "a.bmp") + "\n" + T.summary({"planned": 1}) + "\n",
        )

    def test_info_cards(self) -> None:
        self.put("photo.jpg", po.ipf.jpeg_with_exif())
        args = ["image", "info", "a.png", "photo.jpg"]
        found = info_cards(self.piped(args).stdout)
        self.assertEqual(["a.png", "photo.jpg"], [title for title, _ in found])
        self.expect(self.styled(args), cards(*[(T.path(t), rows) for t, rows in found]))

    def test_info_of_one_file_and_one_bad_file(self) -> None:
        args = ["image", "info", "bad.png", "a.png"]
        found = info_cards(self.piped(args).stdout)
        self.expect(
            self.styled(args),
            cards(*found),
            T.result("fail", "bad.png", detail="not a readable image") + "\n",
            1,
        )

    def test_formats_card(self) -> None:
        rows = colon_rows(self.piped(["image", "formats"]).stdout)
        self.assertEqual(["extensions", "pillow", "magick"], [key for key, _ in rows])
        self.expect(self.styled(["image", "formats"]), T.card("Image formats", rows))


class PdfBatchTests(Styled):
    def setUp(self) -> None:
        super().setUp()
        self.put("three.pdf", po.fx.marked(3))
        self.put("two.pdf", po.fx.marked(2))
        self.put("broken.pdf", po.fx.truncated())

    def test_merge_ok_then_skip(self) -> None:
        args = ["pdf", "merge", "three.pdf", "two.pdf", "-o", "all.pdf"]
        source, target, detail = parse_done(self.piped_in_copy(args).stdout)
        self.assertEqual(("three.pdf + 1 more", "all.pdf"), (source, target))
        self.expect(
            self.styled(args),
            T.result("ok", source, target, detail) + "\n" + T.summary({"merged": 1}) + "\n",
        )
        self.expect(
            self.styled(args),
            T.summary({"skipped": 1}) + "\n",
            T.result("skip", "all.pdf", detail="target exists (use --overwrite)") + "\n",
            1,
        )

    def test_merge_dry_run_shows_the_detail_after_the_plan_line(self) -> None:
        args = ["pdf", "merge", "three.pdf", "two.pdf", "-o", "y.pdf", "--dry-run"]
        _, _, detail = parse_done(self.piped(args).stdout)
        self.assertEqual("5 pages", detail)
        self.expect(
            self.styled(args),
            T.result("plan", "three.pdf + 1 more", "y.pdf")
            + f"  {detail}\n"
            + T.summary({"planned": 1})
            + "\n",
        )

    def test_merge_bad_file(self) -> None:
        self.expect(
            self.styled(["pdf", "merge", "three.pdf", "broken.pdf", "-o", "x.pdf"]),
            T.summary({"failed": 1}) + "\n",
            T.result("fail", "broken.pdf", detail="damaged or not a PDF") + "\n",
            1,
        )

    def test_info_cards_with_a_blank_line_between(self) -> None:
        args = ["pdf", "info", "three.pdf", "two.pdf"]
        found = info_cards(self.piped(args).stdout)
        self.assertEqual(("page size", "39 x 71 mm: 1"), found[0][1][2])
        self.assertEqual(("", "42 x 71 mm: 2"), found[0][1][3])
        self.expect(self.styled(args), cards(*[(T.path(t), rows) for t, rows in found]))

    def test_info_with_a_damaged_file(self) -> None:
        args = ["pdf", "info", "broken.pdf", "two.pdf"]
        found = info_cards(self.piped(args).stdout)
        self.expect(
            self.styled(args),
            cards(*found),
            T.result("fail", "broken.pdf", detail="damaged or not a PDF") + "\n",
            1,
        )


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg and ffprobe are not on PATH")
class MediaBatchTests(Styled):
    clips: Clips | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.clips = Clips()
        if cls.clips.error:
            error = cls.clips.error
            cls.clips.close()
            raise unittest.SkipTest(error)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.clips is not None:
            cls.clips.close()

    def setUp(self) -> None:
        super().setUp()
        for name in ("clip.mp4", "tagged.mp3", "plain.flac", "notes.txt"):
            shutil.copyfile(self.clips.path(name), self.work / name)

    def test_audio_convert_ok_skip_fail(self) -> None:
        args = ["audio", "convert", "tagged.mp3", "--to", "wav"]
        _, _, detail = parse_done(self.piped_in_copy(args).stdout)
        self.expect(
            self.styled(args),
            T.result("ok", "tagged.mp3", "tagged.wav", detail)
            + "\n"
            + T.summary({"converted": 1})
            + "\n",
        )
        self.expect(
            self.styled(args),
            T.summary({"skipped": 1}) + "\n",
            T.result("skip", "tagged.mp3", detail="target exists (use --overwrite)") + "\n",
        )
        self.expect(
            self.styled(["audio", "convert", "notes.txt", "--to", "wav"]),
            T.summary({"failed": 1}) + "\n",
            T.result("fail", "notes.txt", detail="not a readable media file") + "\n",
            1,
        )

    def test_audio_trim_ok(self) -> None:
        args = ["audio", "trim", "plain.flac", "--start", "0.2", "--duration", "0.5"]
        source, target, detail = parse_done(self.piped_in_copy(args).stdout)
        self.expect(
            self.styled(args),
            T.result("ok", source, target, detail) + "\n" + T.summary({"converted": 1}) + "\n",
        )

    def test_video_dry_run_keeps_the_command_and_marks_the_note(self) -> None:
        args = ["video", "convert", "clip.mp4", "--to", "webm", "--dry-run"]
        piped = self.piped(args)
        command = piped.stdout.splitlines()[0]
        note = piped.stderr.strip().removeprefix("note: ")
        self.assertTrue(note)
        self.expect(
            self.styled(args),
            command + "\n" + T.summary({"planned": 1}) + "\n",
            T.status("warn", note) + "\n",
        )

    def test_audio_info_cards(self) -> None:
        args = ["audio", "info", "tagged.mp3", "plain.flac"]
        found = info_cards(self.piped(args).stdout)
        self.assertEqual(["tagged.mp3", "plain.flac"], [title for title, _ in found])
        self.expect(self.styled(args), cards(*found))

    def test_video_info_card_and_failure(self) -> None:
        args = ["video", "info", "notes.txt", "clip.mp4"]
        found = info_cards(self.piped(args).stdout)
        self.expect(
            self.styled(args),
            cards(*found),
            T.result("fail", "notes.txt", detail="not a readable media file") + "\n",
            1,
        )


class DownloadStyledTests(Styled):
    URL = "https://example.test/watch?v=abc123"

    def setUp(self) -> None:
        super().setUp()
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        shutil.copyfile(po.HERE / "fake_ytdlp.py", bin_dir / "yt-dlp.py")
        write_fake_program(bin_dir, "deno")
        windows = os.environ.get("SystemRoot")
        self.tool_env = {
            "JZR_YTDLP": str(bin_dir / "yt-dlp.py"),
            "JZR_FFMPEG": make_fake_tool(bin_dir, "ffmpeg"),
            "JZR_FFPROBE": make_fake_tool(bin_dir, "ffprobe"),
            "FAKE_YTDLP_LOG": str(self.root / "ytdlp.log"),
            "PATH": os.pathsep.join([str(bin_dir)] + ([windows + "\\System32"] if windows else [])),
        }
        urlopen = mock.patch("urllib.request.urlopen", side_effect=AssertionError("network used"))
        urlopen.start()
        self.addCleanup(urlopen.stop)

    def test_download_line_shows_the_site_and_id_not_the_address(self) -> None:
        args = ["download", self.URL, "--outdir", "out"]
        piped = self.piped_in_copy(args, env=self.tool_env)
        source, _, detail = re.match(
            r"^(\S+) -> (.+?) \((.*)\)$", piped.stdout.splitlines()[0]
        ).groups()
        # Piped, the whole address stays, for scripts.
        self.assertEqual(source, self.URL)
        target = str(Path("out") / "Clip abc123 [abc123].mp4")
        result = self.styled(args, env=self.tool_env)
        # On a terminal the address is already on screen in the command: only its site and id.
        line = f"{T.mark('ok')} example abc123 → {target}  {detail}"
        self.expect(result, line + "\n" + T.summary({"downloaded": 1}) + "\n")

    def test_progress_row_names_the_site_and_id(self) -> None:
        from jzr_tools.commands.download import _DownloadProgress

        row = _DownloadProgress("https://youtube.com/shorts/d541xmiTkV0?si=p1pkzEi28LoTRoJe")
        self.assertEqual(row.label, "youtube d541xmiTkV0")
        self.assertEqual(_DownloadProgress("ytsearch:cats").label, "ytsearch:cats")

    def test_ytdlp_status_card(self) -> None:
        rows = colon_rows(self.piped(["ytdlp", "status"], env=self.tool_env).stdout)
        self.assertEqual(
            ["yt-dlp", "jzr copy", "ffmpeg", "JavaScript runtime"], [key for key, _ in rows]
        )
        self.expect(self.styled(["ytdlp", "status"], env=self.tool_env), T.card("yt-dlp", rows))

    def test_ytdlp_remove_without_a_copy(self) -> None:
        text = self.piped(["ytdlp", "remove"], env=self.tool_env).stdout.strip()
        self.assertTrue(text.startswith("jzr has no yt-dlp"))
        self.expect(
            self.styled(["ytdlp", "remove"], env=self.tool_env), T.status("info", text) + "\n"
        )


# --- cards and tables -------------------------------------------------------


class TimeAndTokenStyledTests(Styled):
    def setUp(self) -> None:
        super().setUp()
        for target, value in (
            ("jzr_tools.core.timestamp.now", po.NOW * 1_000_000),
            ("jzr_tools.core.timestamp.local_zone", po.TASHKENT),
        ):
            patcher = mock.patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_timestamp_card(self) -> None:
        args = ["timestamp", str(po.STAMP)]
        rows = spaced_rows(self.piped(args).stdout)
        self.assertEqual("Unix seconds", rows[0][0])
        self.expect(self.styled(args), T.card("Timestamp", rows))

    def test_timestamp_format_and_json_stay_raw(self) -> None:
        for args in (
            ["timestamp", str(po.STAMP), "--format", "%Y/%m/%d %H:%M"],
            ["timestamp", str(po.STAMP), "--utc", "--json"],
        ):
            with self.subTest(args=args):
                piped = self.piped(args)
                self.expect(self.styled(args), piped.stdout, piped.stderr, piped.exit_code)

    def test_jwt_signature_lines_are_status_lines(self) -> None:
        token = make_token()
        for secret, word, mark, code in (
            (SECRET, "valid", "ok", 0),
            ("other", "INVALID", "fail", 1),
        ):
            with self.subTest(word=word):
                env = {"JWT_SECRET": secret}
                args = ["jwt", token, "--secret-env", "JWT_SECRET"]
                piped = self.piped(args, env=env)
                last = f"signature {word}\n"
                self.assertTrue(piped.stdout.endswith(last))
                # The cards above the line are pinned in test_styled_gaps.
                styled = self.styled(args, env=env)
                self.assertTrue(styled.stdout.endswith(T.status(mark, f"signature {word}") + "\n"))
                self.assertEqual(piped.stderr, styled.stderr)
                self.assertEqual(code, styled.exit_code)


class FfmpegStyledTests(Styled):
    def run_status(self, found: dict[str, str]):  # noqa: ANN201
        with (
            mock.patch.object(core_ffmpeg, "version", return_value="1.2.3"),
            mock.patch(
                "jzr_tools.core.ffmpeg.shutil.which",
                side_effect=lambda tool, *a, **k: found.get(Path(tool).stem),
            ),
        ):
            return self.piped(["ffmpeg", "status"]), self.styled(["ffmpeg", "status"])

    def test_status_card(self) -> None:
        piped, styled = self.run_status({"ffmpeg": "C:/bin/ffmpeg", "ffprobe": "C:/bin/ffprobe"})
        rows = colon_rows(piped.stdout)
        self.assertEqual(["ffmpeg", "ffprobe", "jzr copy"], [key for key, _ in rows])
        self.expect(styled, T.card("ffmpeg", rows))

    def test_status_card_when_nothing_is_found(self) -> None:
        piped, styled = self.run_status({})
        rows = colon_rows(piped.stdout)
        self.assertEqual(("ffmpeg", "not found"), rows[0])
        self.assertEqual(T.card("ffmpeg", rows), styled.stdout)

    def test_remove_without_a_copy(self) -> None:
        text = self.piped(["ffmpeg", "remove"]).stdout.strip()
        self.assertTrue(text.startswith("jzr has no ffmpeg in"))
        self.expect(self.styled(["ffmpeg", "remove"]), T.status("info", text) + "\n")


class PortStyledTests(Styled):
    OWNERS = po.PortTests.OWNERS

    def run_port(self, args: list[str]):  # noqa: ANN201
        with (
            mock.patch("jzr_tools.commands.network.list_listening", return_value=self.OWNERS),
            mock.patch("jzr_tools.commands.network.list_port_owners", return_value=self.OWNERS),
        ):
            return self.styled(args)

    def test_listening_ports_table(self) -> None:
        result = self.run_port(["port", "show"])
        self.expect(
            result,
            T.table(
                "Listening ports (1)",
                ["PORT", "PROTO", "PID", "NAME", "ADDRESS"],
                [["3000", "TCP", "4321", "node.exe", "0.0.0.0, [::]"]],
                numeric={0, 2},
            ),
        )

    def test_one_port_is_a_table(self) -> None:
        self.expect(
            self.run_port(["port", "show", "3000"]),
            T.table(
                "Port 3000",
                ["PID", "NAME", "PROTO", "ADDRESS", "STATE"],
                [
                    ["4321", "node.exe", "TCP", "0.0.0.0:3000", "LISTEN"],
                    ["4321", "node.exe", "TCP", "[::]:3000", "LISTEN"],
                ],
                numeric={0},
            ),
        )

    @contextlib.contextmanager
    def killing(self, results: dict):  # noqa: ANN201
        with (
            mock.patch("jzr_tools.commands.network.get_port_exclusions", return_value=[]),
            mock.patch("jzr_tools.commands.network.kill_ports", return_value=results),
        ):
            yield

    def test_killport_lines(self) -> None:
        with self.killing({3000: KillPortResult(killed=[101, 102])}):
            for command in (["killport", "3000"], ["port", "kill", "3000"]):
                with self.subTest(command=command):
                    self.expect(
                        self.styled(command),
                        T.status("ok", "Killed PID 101 using port 3000.")
                        + "\n"
                        + T.status("ok", "Killed PID 102 using port 3000.")
                        + "\n",
                    )
        with self.killing({3000: KillPortResult()}):
            self.expect(
                self.styled(["killport", "3000"]),
                T.status("info", "No visible processes using local port 3000.") + "\n",
            )


class BindStyledTests(Styled):
    def test_add_list_replace_remove(self) -> None:
        with mock.patch("jzr_tools.commands.bind.shutil.which", return_value=None):
            self.expect(
                self.styled(["bind", "add", "hi", "uuid", "--no-hyphens"]),
                T.status("ok", "Bound hi: uuid --no-hyphens") + "\n",
                T.status("warn", "'uuid' is not on PATH right now.") + "\n",
            )
            self.expect(
                self.styled(["bind", "add", "--force", "hi", "uuid", "--upper"]),
                T.status("ok", "Replaced hi: uuid --upper") + "\n",
                T.status("warn", "'uuid' is not on PATH right now.") + "\n",
            )
        self.expect(
            self.styled(["bind", "list"]),
            T.table("Bindings (1)", ["Name", "Command"], [["hi", "uuid --upper"]]),
        )
        self.expect(self.styled(["bind", "remove", "hi"]), T.status("ok", "Removed hi") + "\n")
        self.expect(
            self.styled(["bind", "remove", "hi"]),
            "",
            T.status("fail", "No binding named hi.") + "\n",
            1,
        )


class EnvStyledTests(Styled):
    def setUp(self) -> None:
        super().setUp()
        self.put(".env", "A=1\nB=two words\nSECRET=hunter2\nONLY_LEFT=x\n")
        self.put(".env.example", "A=\nB=\nSECRET=\nONLY_RIGHT=\n")
        self.put("other.env", "A=2\nB=two words\nC=3\n")

    def test_example_written(self) -> None:
        self.expect(
            self.styled(["env", "example", ".env", "-o", "made.example"]),
            T.status("ok", "Wrote 4 keys to made.example") + "\n",
        )

    def test_compare_groups_are_cards(self) -> None:
        self.expect(
            self.styled(["env", "compare", ".env.example", ".env"]),
            cards(
                ("Only in .env.example (1)", [("ONLY_RIGHT", "")]),
                ("Only in .env (1)", [("ONLY_LEFT", "")]),
            ),
            code=1,
        )

    def test_compare_values_has_a_group_of_different_values(self) -> None:
        self.expect(
            self.styled(["env", "compare", ".env", "other.env", "--values"]),
            cards(
                ("Only in .env (2)", [("SECRET", ""), ("ONLY_LEFT", "")]),
                ("Only in other.env (1)", [("C", "")]),
                ("Different values (1)", [("A", "1 -> 2")]),
            ),
            code=1,
        )

    def test_compare_same_keys(self) -> None:
        self.expect(
            self.styled(["env", "compare", ".env", ".env"]),
            T.status("ok", "Same keys in .env and .env (4 keys).") + "\n",
        )


class HashStyledTests(Styled):
    def setUp(self) -> None:
        super().setUp()
        self.put("one.txt", "one\n")
        self.put("two.txt", "two\n")

    def test_expect(self) -> None:
        digest = self.piped(["hash", "one.txt"]).stdout.split()[0]
        self.expect(
            self.styled(["hash", "one.txt", "--expect", digest]), T.status("ok", "OK") + "\n"
        )
        self.expect(
            self.styled(["hash", "one.txt", "--expect", "00" * 32]),
            T.status("fail", "MISMATCH") + "\n",
            code=1,
        )

    def test_digests_stay_in_sha256sum_form(self) -> None:
        piped = self.piped(["hash", "one.txt", "two.txt"])
        self.expect(self.styled(["hash", "one.txt", "two.txt"]), piped.stdout)

    def test_check_lines(self) -> None:
        self.put("sums.txt", self.piped(["hash", "one.txt", "two.txt"]).stdout)
        self.expect(
            self.styled(["hash", "--check", "sums.txt"]),
            T.status("ok", "one.txt: OK") + "\n" + T.status("ok", "two.txt: OK") + "\n",
        )
        self.put("two.txt", "changed\n")
        result = self.styled(["hash", "--check", "sums.txt"])
        self.assertEqual(
            T.status("ok", "one.txt: OK") + "\n" + T.status("fail", "two.txt: FAILED") + "\n",
            result.stdout,
        )
        self.assertEqual(1, result.exit_code)


class RenameStyledTests(Styled):
    def setUp(self) -> None:
        super().setUp()
        for name in ("foo1.txt", "foo2.txt", "keep.txt", "bar2.txt"):
            self.put(name, f"content of {name}")
        self.skip_line = T.result("skip", "foo2.txt", detail="bar2.txt exists") + "\n"

    def test_plan(self) -> None:
        self.expect(
            self.styled(["file", "rename", "--replace", "foo", "bar"]),
            T.result("plan", "foo1.txt", "bar1.txt")
            + "\n"
            + T.status(
                "info",
                "1 file would be renamed, 1 skipped, 2 unchanged. Run again with --apply to rename.",
            )
            + "\n",
            self.skip_line,
        )

    def test_plan_verbose_marks_unchanged_names(self) -> None:
        self.expect(
            self.styled(["file", "rename", "--replace", "foo", "bar", "-v"]),
            T.status("info", "same bar2.txt")
            + "\n"
            + T.result("plan", "foo1.txt", "bar1.txt")
            + "\n"
            + T.status("info", "same keep.txt")
            + "\n"
            + T.status(
                "info",
                "1 file would be renamed, 1 skipped, 2 unchanged. Run again with --apply to rename.",
            )
            + "\n",
            self.skip_line,
        )

    def test_apply(self) -> None:
        self.expect(
            self.styled(["file", "rename", "--replace", "foo", "bar", "--apply"]),
            T.result("ok", "foo1.txt", "bar1.txt")
            + "\n"
            + T.status("ok", "Renamed 1 file, 1 skipped, 2 unchanged.")
            + "\n",
            self.skip_line,
        )
        self.assertTrue((self.work / "bar1.txt").exists())


if __name__ == "__main__":
    unittest.main()
