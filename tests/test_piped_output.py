"""Pins, character for character, what jzr prints when it is not on a terminal.

Every run here is piped (Click's test runner, or the in-process runner behind
the MCP tools), with the colour variables removed from the environment. The
expected text of each run lives in ``data/piped/outputs.json``, keyed by the
name given to ``Piped.pin``; the folder of the run is written as ``<TMP>``.
Whatever styling jzr adds on a terminal, a pipe must keep getting these bytes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from click.testing import CliRunner

from jzr_tools import __version__
from jzr_tools.cli import app
from jzr_tools.commands import _mcp_tools as mcp_tools

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

from tests import image_pdf_fixtures as ipf  # noqa: E402
from tests import office_fixtures as of  # noqa: E402
from tests import pdf_fixtures as fx  # noqa: E402

from jzr_tools.core import ffmpeg as core_ffmpeg  # noqa: E402
from jzr_tools.core import network as core_network  # noqa: E402
from jzr_tools.core import timestamp as core_timestamp  # noqa: E402
from jzr_tools.core.network import KillPortResult  # noqa: E402
from test_jwt_cli import SECRET, make_token  # noqa: E402
from media_fixtures import HAVE_FFMPEG, Clips, make_fake_tool  # noqa: E402
from ytdlp_fixtures import write_fake_program  # noqa: E402
import no_user_settings  # noqa: E402, F401

GOLDEN_FILE = HERE / "data" / "piped" / "outputs.json"
GOLDEN: dict[str, dict[str, object]] = json.loads(GOLDEN_FILE.read_text(encoding="utf-8"))

# Set to a dict by a tool that wants to (re)write the expected file.
RECORD: dict[str, dict[str, object]] | None = None

# Everything a terminal-only style could leave behind in piped output.
STYLE_MARKS = ("\x1b", "✓", "✗", "↷", "→", "·", "╭", "│", "█")

# Lines that name a program of this machine: the ffmpeg or Python that a
# printed command line starts with, and the .cmd launchers of the stand-in tools.
MACHINE_SCRUB = {
    r"(?m)^'[^']*ffmpeg[^']*'": "'<FFMPEG>'",
    r"(?m)^'[^']*python[^']*'": "'<PYTHON>'",
    r"\b(ffmpeg|ffprobe)\.cmd\b": r"\1",
}

runner = CliRunner()

# The expected text holds encoded sizes that depend on the Pillow and ffmpeg it
# was recorded with. With another version these tests would only report that
# the toolchain differs, so they skip instead. Paths and command-line quoting
# are written the same way on every system (see Piped.normalise).
RECORDED_PILLOW = "13.0.0"
RECORDED_FFMPEG = "7.1.1"

# The first word of a printed command line that runs one of these programs.
_PROGRAM = re.compile(r"(?i)(?:^|[/\\])(ffmpeg|ffprobe|python)[^/\\]*$")
_PLACEHOLDER = {"ffmpeg": "<FFMPEG>", "ffprobe": "<FFMPEG>", "python": "<PYTHON>"}


def _toolchain_difference() -> str | None:
    import PIL

    if PIL.__version__ != RECORDED_PILLOW:
        return (
            f"expected output was recorded with Pillow {RECORDED_PILLOW}, this is {PIL.__version__}"
        )
    return None


def _requote_command_lines(text: str) -> str:
    """Write a printed command line (``shlex.join``) the same on every system.

    Its program becomes <FFMPEG> or <PYTHON>, and the words are quoted again
    once the paths in them are placeholders: a Windows path is quoted for its
    backslashes, the same path on Linux is not.
    """
    import shlex

    lines = []
    for line in text.split("\n"):
        try:
            words = shlex.split(line)
        except ValueError:
            words = []
        program = _PROGRAM.search(words[0]) if len(words) > 1 else None
        if (
            program
            and ("/" in words[0] or "\\" in words[0])
            and any(word.startswith("-") for word in words[1:])
        ):
            line = shlex.join([_PLACEHOLDER[program.group(1).lower()], *words[1:]])
        lines.append(line)
    return "\n".join(lines)


def setUpModule() -> None:  # noqa: N802
    difference = _toolchain_difference()
    if difference:
        raise unittest.SkipTest(difference)


def clean_environment() -> dict[str, str]:
    """The real environment without the colour switches and the jzr variables."""
    return {
        key: value
        for key, value in os.environ.items()
        if key not in ("FORCE_COLOR", "NO_COLOR", "CLICOLOR", "CLICOLOR_FORCE")
        and not key.startswith(("JZR_", "FAKE_YTDLP_", "FAKE_SOFFICE_"))
    }


class Piped(unittest.TestCase):
    """A temporary world: working folder, data, config and home folders."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzr-piped-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.work = self.root / "work"
        self.data = self.root / "data"
        self.config = self.root / "config"
        self.home = self.root / "home"
        for folder in (self.work, self.data, self.config, self.home):
            folder.mkdir()
        self.env = clean_environment()
        self.env.update(
            JZR_DATA_DIR=str(self.data),
            JZR_CONFIG_DIR=str(self.config),
            HOME=str(self.home),
            USERPROFILE=str(self.home),
            TZ="UTC",
        )
        patch = mock.patch.dict(os.environ, self.env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        previous = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, previous)

    # -- files ---------------------------------------------------------

    def put(self, name: str, data: bytes | str) -> Path:
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8", newline="")
        else:
            path.write_bytes(data)
        return path

    # -- running and comparing ----------------------------------------

    def normalise(self, text: str) -> str:
        """Write the temporary folder as <TMP>, in every spelling a message may use."""
        spellings = {str(self.root), str(self.root).replace("\\", "\\\\"), self.root.as_posix()}
        for spelling in sorted(spellings, key=len, reverse=True):
            text = text.replace(spelling, "<TMP>")
        # Paths are pinned with forward slashes, so the pins hold on every system.
        text = re.sub(r"(?<=[\w.>-])\\(?=[\w.<%-])", "/", text)
        text = _requote_command_lines(text)
        return text.replace(__version__, "<VERSION>")

    def pin(
        self,
        name: str,
        args: list[str],
        *,
        input: str | None = None,  # noqa: A002
        env: dict[str, str] | None = None,
        scrub: dict[str, str] | None = None,
    ) -> None:
        """Run ``jzr args`` piped and compare stdout, stderr and the exit code.

        ``scrub`` maps a regex to its replacement, for the few lines that name
        this machine (tool versions, install paths), on top of MACHINE_SCRUB.
        """
        result = self.run_jzr(name, args, input=input, env=env)
        out, err = self.normalise(result.stdout), self.normalise(result.stderr)
        for pattern, replacement in {**MACHINE_SCRUB, **(scrub or {})}.items():
            out, err = re.sub(pattern, replacement, out), re.sub(pattern, replacement, err)
        self.check(name, out, err, result.exit_code)

    def run_jzr(self, name, args, *, input=None, env=None):  # noqa: A002, ANN001, ANN201
        with mock.patch.dict(os.environ, env or {}):
            result = runner.invoke(app, args, input=input, prog_name="jzr")
        if result.exception is not None and not isinstance(result.exception, SystemExit):
            self.fail(f"{name}: crashed with {result.exception!r}")
        return result

    def check(self, name: str, out: str, err: str, code: object, data: object = None) -> None:
        got: dict[str, object] = {"code": code, "stdout": out, "stderr": err}
        if data is not None:
            got["data"] = data
        for stream, text in (("stdout", out), ("stderr", err)):
            for mark in STYLE_MARKS:
                self.assertNotIn(mark, text, f"{name}: {stream} contains {mark!r}")
        if RECORD is not None:
            RECORD[name] = got
            return
        self.assertIn(name, GOLDEN, f"no expected output recorded for {name}")
        want = GOLDEN[name]
        self.assertEqual(want["stdout"], out, f"{name}: stdout")
        self.assertEqual(want["stderr"], err, f"{name}: stderr")
        self.assertEqual(want["code"], code, f"{name}: exit code")
        self.assertEqual(want.get("data"), data, f"{name}: data")


class ImageTests(Piped):
    def setUp(self) -> None:
        super().setUp()
        self.put("a.png", ipf.rgb_png())
        self.put("b.png", ipf.rgb_png(seed=9))
        self.put("bad.png", ipf.not_an_image())

    def test_convert(self) -> None:
        self.pin("image convert ok", ["image", "convert", "a.png", "--to", "jpg"])
        self.pin("image convert skip", ["image", "convert", "a.png", "--to", "jpg"])
        self.pin(
            "image convert overwrite", ["image", "convert", "a.png", "--to", "jpg", "--overwrite"]
        )
        self.pin("image convert bad file", ["image", "convert", "bad.png", "--to", "jpg"])
        self.pin(
            "image convert mixed",
            ["image", "convert", "b.png", "bad.png", "--to", "webp", "--outdir", "out"],
        )
        self.pin(
            "image convert dry run",
            ["image", "convert", "a.png", "b.png", "--to", "bmp", "--dry-run"],
        )
        self.pin("image convert no source", ["image", "convert", "missing.png", "--to", "jpg"])
        self.pin("image convert no target", ["image", "convert", "a.png"])

    def test_pairs_and_formats(self) -> None:
        self.pin("image png2gif", ["image", "png2gif", "a.png"])
        self.pin(
            "image formats",
            ["image", "formats"],
            scrub={
                r"(?m)^pillow: .*$": "pillow: <VERSIONS>",
                r"(?m)^magick: .*$": "magick: <PATH>",
            },
        )

    def test_compress(self) -> None:
        self.put("big.jpg", ipf.noisy_large_jpeg())
        self.pin(
            "image compress dry run",
            ["image", "compress", "big.jpg", "--dry-run", "--max-side", "800"],
        )
        self.pin("image compress ok", ["image", "compress", "big.jpg", "--quality", "40"])
        self.pin("image compress skip", ["image", "compress", "big.jpg", "--quality", "40"])
        self.pin("image compress bad file", ["image", "compress", "bad.png"])

    def test_resize(self) -> None:
        self.pin("image resize ok", ["image", "resize", "a.png", "--width", "20"])
        self.pin("image resize skip", ["image", "resize", "a.png", "--width", "20"])
        self.pin("image resize bad file", ["image", "resize", "bad.png", "--width", "20"])
        self.pin(
            "image resize dry run", ["image", "resize", "b.png", "--percent", "50", "--dry-run"]
        )
        self.pin("image resize larger than source", ["image", "resize", "b.png", "--width", "400"])

    def test_strip(self) -> None:
        self.put("photo.jpg", ipf.jpeg_with_exif())
        self.pin("image strip ok", ["image", "strip", "photo.jpg"])
        self.pin("image strip skip", ["image", "strip", "photo.jpg"])
        self.pin("image strip bad file", ["image", "strip", "bad.png"])
        self.pin("image strip dry run", ["image", "strip", "photo.jpg", "--dry-run", "--overwrite"])
        self.pin("image strip in place", ["image", "strip", "photo.jpg", "--in-place"])

    def test_info(self) -> None:
        self.put("photo.jpg", ipf.jpeg_with_exif())
        self.pin("image info one", ["image", "info", "photo.jpg"])
        self.pin("image info several", ["image", "info", "a.png", "photo.jpg"])
        self.pin("image info bad file", ["image", "info", "bad.png", "a.png"])


class PdfTests(Piped):
    def setUp(self) -> None:
        super().setUp()
        self.put("three.pdf", fx.marked(3))
        self.put("two.pdf", fx.marked(2))
        self.put("broken.pdf", fx.truncated())
        self.put("pic.png", ipf.rgb_png())
        self.put("pic2.jpg", ipf.solid_jpeg())

    def test_info(self) -> None:
        self.pin("pdf info one", ["pdf", "info", "three.pdf"])
        self.pin("pdf info several", ["pdf", "info", "three.pdf", "two.pdf"])
        self.pin("pdf info bad file", ["pdf", "info", "broken.pdf", "two.pdf"])

    def test_merge(self) -> None:
        self.pin("pdf merge ok", ["pdf", "merge", "three.pdf", "two.pdf", "-o", "all.pdf"])
        self.pin("pdf merge skip", ["pdf", "merge", "three.pdf", "two.pdf", "-o", "all.pdf"])
        self.pin("pdf merge bad file", ["pdf", "merge", "three.pdf", "broken.pdf", "-o", "x.pdf"])
        self.pin(
            "pdf merge dry run",
            ["pdf", "merge", "three.pdf", "two.pdf", "-o", "y.pdf", "--dry-run"],
        )

    def test_split(self) -> None:
        self.pin("pdf split ok", ["pdf", "split", "three.pdf", "--every", "1", "--outdir", "parts"])
        self.pin(
            "pdf split skip", ["pdf", "split", "three.pdf", "--every", "1", "--outdir", "parts"]
        )
        self.pin("pdf split bad file", ["pdf", "split", "broken.pdf", "--every", "1"])
        self.pin(
            "pdf split dry run", ["pdf", "split", "three.pdf", "--pages", "1;2-3", "--dry-run"]
        )

    def test_compress(self) -> None:
        self.put("img.pdf", fx.with_image(2))
        self.pin(
            "pdf compress dry run", ["pdf", "compress", "img.pdf", "--dry-run", "--level", "strong"]
        )
        self.pin("pdf compress ok", ["pdf", "compress", "img.pdf"])
        self.pin("pdf compress skip", ["pdf", "compress", "img.pdf"])
        self.pin("pdf compress bad file", ["pdf", "compress", "broken.pdf"])

    def test_from_images(self) -> None:
        self.pin(
            "pdf from-images ok", ["pdf", "from-images", "pic.png", "pic2.jpg", "-o", "book.pdf"]
        )
        self.pin(
            "pdf from-images skip", ["pdf", "from-images", "pic.png", "pic2.jpg", "-o", "book.pdf"]
        )
        self.pin(
            "pdf from-images bad file",
            ["pdf", "from-images", "pic.png", "broken.pdf", "-o", "z.pdf"],
        )
        self.pin("pdf from-images dry run", ["pdf", "from-images", "pic.png", "--dry-run"])

    def test_images(self) -> None:
        self.put("drawn.pdf", ipf.red_quarter_pdf())
        self.pin("pdf images ok", ["pdf", "images", "drawn.pdf", "--dpi", "72", "--to", "png"])
        self.pin("pdf images skip", ["pdf", "images", "drawn.pdf", "--dpi", "72", "--to", "png"])
        self.pin("pdf images bad file", ["pdf", "images", "broken.pdf"])
        self.pin(
            "pdf images dry run", ["pdf", "images", "three.pdf", "--dry-run", "--pages", "1-2"]
        )

    def test_organize(self) -> None:
        self.pin(
            "pdf organize ok", ["pdf", "organize", "three.pdf", "--order", "3,1,2", "-o", "re.pdf"]
        )
        self.pin(
            "pdf organize skip",
            ["pdf", "organize", "three.pdf", "--order", "3,1,2", "-o", "re.pdf"],
        )
        self.pin("pdf organize bad file", ["pdf", "organize", "broken.pdf", "--delete", "1"])
        self.pin("pdf organize bad pages", ["pdf", "organize", "three.pdf", "--delete", "9"])
        self.pin(
            "pdf organize dry run", ["pdf", "organize", "three.pdf", "--rotate", "90", "--dry-run"]
        )


class DocTests(Piped):
    """`doc convert` with the stand-in LibreOffice, so no real one is needed.

    The stand-in writes a three-page PDF, or a few bytes of the format asked for; the sizes
    are scrubbed because they depend on the pypdf and zlib that wrote them.
    """

    SIZE = {
        r"\((\d+ pages?), [\d.]+ (?:B|kB|MB)\)": r"(\1, <SIZE>)",
        r"\([\d.]+ (?:B|kB|MB)\)": "(<SIZE>)",
    }

    def setUp(self) -> None:
        super().setUp()
        bin_folder = self.root / "bin"
        bin_folder.mkdir()
        self.fake = bin_folder / "soffice.py"
        shutil.copyfile(HERE / "fake_soffice.py", self.fake)
        self.office_env = {
            "JZR_SOFFICE": str(self.fake),
            "FAKE_SOFFICE_SCENARIO": "pdf:3",
            # The copy of the stand-in is not beside office_fixtures.py.
            "FAKE_SOFFICE_TESTS": str(HERE),
        }
        for name in ("report.docx", "report.doc", "letter.odt", "deck.pptx", "encrypted.docx"):
            of.copy_fixture(name, self.work)
        of.copy_fixture("sheet.xlsx", self.work)
        (self.work / "empty").mkdir()

    def pin_doc(self, name: str, args: list[str], **env: str) -> None:
        self.pin(name, ["doc", "convert", *args], env={**self.office_env, **env}, scrub=self.SIZE)

    def test_convert_to_pdf(self) -> None:
        to_pdf = ["--to", "pdf"]
        self.pin_doc("doc convert dry run", ["report.docx", "letter.odt", *to_pdf, "--dry-run"])
        self.pin_doc("doc convert ok", ["report.docx", "letter.odt", *to_pdf])
        self.pin_doc("doc convert skip", ["report.docx", *to_pdf])
        self.pin_doc("doc convert bad file", ["encrypted.docx", *to_pdf])
        self.pin_doc(
            "doc convert mixed",
            [
                "letter.odt",
                "encrypted.docx",
                "sheet.xlsx",
                "ghost.docx",
                *to_pdf,
                "--outdir",
                "out",
            ],
        )
        self.pin_doc("doc convert no files", ["-d", "empty", *to_pdf])
        self.pin_doc(
            "doc convert missing engine",
            ["report.docx", *to_pdf],
            JZR_SOFFICE=str(self.root / "bin" / "nope"),
        )

    def test_convert_to_another_format(self) -> None:
        # report.docx is in the folder already, so these go to a folder of their own.
        to_docx = ["--to", "docx", "--outdir", "word"]
        self.pin_doc("doc convert docx ok", ["report.doc", "letter.odt", *to_docx])
        self.pin_doc("doc convert docx skip", ["report.doc", *to_docx])
        self.pin_doc("doc convert docx dry run", ["report.doc", "--to", "rtf", "--dry-run"])
        self.pin_doc("doc convert from output name", ["letter.odt", "-o", "Letter 2026.rtf"])

    def test_refusals(self) -> None:
        self.pin_doc("doc convert across families", ["deck.pptx", "--to", "docx"])
        self.pin_doc("doc convert same format", ["report.docx", "--to", "docx"])

    def test_usage_errors(self) -> None:
        self.pin_doc("doc convert no format", ["report.docx"])
        self.pin_doc("doc convert pdfa other format", ["report.docx", "--to", "odt", "--pdfa"])
        self.pin_doc("doc convert bad output name", ["report.docx", "-o", "out.txt"])


class VideoAudioTests(Piped):
    """Real ffmpeg on one-second clips; skipped without ffmpeg and ffprobe."""

    clips: Clips | None = None

    @classmethod
    def setUpClass(cls) -> None:
        if not HAVE_FFMPEG:
            raise unittest.SkipTest("ffmpeg and ffprobe are not on PATH")
        version = core_ffmpeg.version(core_ffmpeg.locate_tool("ffmpeg"))
        if not version.startswith(RECORDED_FFMPEG):
            raise unittest.SkipTest(f"expected output was recorded with ffmpeg {RECORDED_FFMPEG}")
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
        for name in ("clip.mp4", "tagged.mp3", "tagged.opus", "plain.flac", "notes.txt"):
            shutil.copyfile(self.clips.path(name), self.work / name)

    def test_video_convert(self) -> None:
        self.pin("video convert ok", ["video", "convert", "clip.mp4", "--to", "mkv"])
        self.pin("video convert skip", ["video", "convert", "clip.mp4", "--to", "mkv"])
        self.pin("video convert bad file", ["video", "convert", "notes.txt", "--to", "mkv"])
        self.pin(
            "video convert dry run", ["video", "convert", "clip.mp4", "--to", "webm", "--dry-run"]
        )

    def test_video_trim(self) -> None:
        self.pin("video trim dry run", ["video", "trim", "clip.mp4", "--start", "0.2", "--dry-run"])
        self.pin(
            "video trim ok", ["video", "trim", "clip.mp4", "--start", "0.2", "--duration", "0.5"]
        )
        self.pin(
            "video trim skip", ["video", "trim", "clip.mp4", "--start", "0.2", "--duration", "0.5"]
        )
        self.pin("video trim bad file", ["video", "trim", "notes.txt", "--start", "0.2"])

    def test_video_info(self) -> None:
        self.pin("video info", ["video", "info", "clip.mp4"])
        self.pin("video info bad file", ["video", "info", "notes.txt", "clip.mp4"])

    def test_video_gif(self) -> None:
        self.pin("video gif dry run", ["video", "gif", "clip.mp4", "--dry-run"])
        self.pin("video gif ok", ["video", "gif", "clip.mp4", "--width", "32"])
        self.pin("video gif skip", ["video", "gif", "clip.mp4", "--width", "32"])
        self.pin("video gif bad file", ["video", "gif", "notes.txt"])

    def test_audio(self) -> None:
        self.pin("audio convert ok", ["audio", "convert", "tagged.mp3", "--to", "wav"])
        self.pin("audio convert skip", ["audio", "convert", "tagged.mp3", "--to", "wav"])
        self.pin("audio convert bad file", ["audio", "convert", "notes.txt", "--to", "wav"])
        self.pin(
            "audio convert dry run", ["audio", "convert", "plain.flac", "--to", "mp3", "--dry-run"]
        )
        self.pin(
            "audio trim ok", ["audio", "trim", "plain.flac", "--start", "0.2", "--duration", "0.5"]
        )
        self.pin("audio info", ["audio", "info", "tagged.mp3", "plain.flac"])
        self.pin("audio info bad file", ["audio", "info", "notes.txt"])

    def test_audio_tags_read(self) -> None:
        self.pin("audio tags read", ["audio", "tags", "tagged.mp3", "tagged.opus"])
        self.pin("audio tags read bad file", ["audio", "tags", "notes.txt", "tagged.mp3"])
        self.pin("audio tags read untagged", ["audio", "tags", "plain.flac"])


class FfmpegTests(Piped):
    def status(
        self,
        name: str,
        *,
        found: dict[str, str],
        env: dict[str, str] | None = None,
        scrub: dict[str, str] | None = None,
    ) -> None:
        with (
            mock.patch.object(core_ffmpeg, "version", return_value="1.2.3"),
            mock.patch(
                "jzr_tools.core.ffmpeg.shutil.which",
                side_effect=lambda tool, *a, **k: found.get(Path(tool).stem),
            ),
        ):
            self.pin(name, ["ffmpeg", "status"], env=env, scrub=scrub)

    def test_status_from_the_environment(self) -> None:
        folder = self.root / "tools"
        folder.mkdir()
        env = {
            "JZR_FFMPEG": make_fake_tool(folder, "ffmpeg"),
            "JZR_FFPROBE": make_fake_tool(folder, "ffprobe"),
        }
        self.status("ffmpeg status environment", found={}, env=env)

    def test_status_from_path(self) -> None:
        self.status(
            "ffmpeg status path", found={"ffmpeg": "C:/bin/ffmpeg", "ffprobe": "C:/bin/ffprobe"}
        )

    def test_status_nothing_found(self) -> None:
        self.status("ffmpeg status none", found={})
        self.status(
            "ffmpeg status variable points nowhere",
            found={},
            env={"JZR_FFMPEG": str(self.root / "nope")},
        )

    def test_remove_without_a_copy(self) -> None:
        self.pin("ffmpeg remove none", ["ffmpeg", "remove"])


class DownloadTests(Piped):
    """`jzr download` and `jzr ytdlp status` against the stand-in yt-dlp."""

    URL = "https://example.test/watch?v=abc123"
    OTHER = "https://example.test/watch?v=def456"

    def setUp(self) -> None:
        super().setUp()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "ytdlp.log"
        shutil.copyfile(HERE / "fake_ytdlp.py", self.bin / "yt-dlp.py")
        write_fake_program(self.bin, "deno")
        windows = os.environ.get("SystemRoot")
        self.tool_env = {
            "JZR_YTDLP": str(self.bin / "yt-dlp.py"),
            "JZR_FFMPEG": make_fake_tool(self.bin, "ffmpeg"),
            "JZR_FFPROBE": make_fake_tool(self.bin, "ffprobe"),
            "FAKE_YTDLP_LOG": str(self.log),
            "PATH": os.pathsep.join(
                [str(self.bin)] + ([windows + "\\System32"] if windows else [])
            ),
        }
        urlopen = mock.patch("urllib.request.urlopen", side_effect=AssertionError("network used"))
        urlopen.start()
        self.addCleanup(urlopen.stop)

    def download(self, name: str, *args: str, **env: str) -> None:
        self.pin(name, ["download", *args], env={**self.tool_env, **env})

    def test_download(self) -> None:
        self.download("download ok", self.URL, "--outdir", "out")
        self.download("download skip", self.URL, "--outdir", "out")
        self.download("download overwrite", self.URL, "--outdir", "out", "--overwrite")
        self.download("download dry run", self.OTHER, "--outdir", "out", "--dry-run")

    def test_download_failures(self) -> None:
        self.download(
            "download unavailable", self.URL, "--outdir", "bad", FAKE_YTDLP_SCENARIO="unavailable"
        )
        self.download(
            "download nothing", self.URL, "--outdir", "none", FAKE_YTDLP_SCENARIO="nothing"
        )

    def test_download_playlist(self) -> None:
        self.download(
            "download playlist",
            self.URL,
            "--playlist",
            "--outdir",
            "list",
            FAKE_YTDLP_SCENARIO="playlist",
        )
        self.download(
            "download partial",
            self.OTHER,
            "--playlist",
            "--outdir",
            "part",
            FAKE_YTDLP_SCENARIO="partial",
        )

    def test_download_two_urls_one_fails(self) -> None:
        self.download(
            "download mixed", self.URL, self.OTHER, "--outdir", "mixed", FAKE_YTDLP_FAIL="def456"
        )

    def test_ytdlp_status(self) -> None:
        self.pin("ytdlp status", ["ytdlp", "status"], env=self.tool_env)
        self.pin("ytdlp remove none", ["ytdlp", "remove"], env=self.tool_env)


class FileAndHashTests(Piped):
    def test_rename(self) -> None:
        for name in ("foo1.txt", "foo2.txt", "keep.txt", "bar2.txt"):
            self.put(name, f"content of {name}")
        self.pin("file rename plan", ["file", "rename", "--replace", "foo", "bar"])
        self.pin("file rename plan verbose", ["file", "rename", "--replace", "foo", "bar", "-v"])
        self.pin("file rename plan nothing", ["file", "rename", "--replace", "zzz", "bar"])
        self.pin("file rename apply", ["file", "rename", "--replace", "foo", "bar", "--apply"])
        self.pin(
            "file rename apply again", ["file", "rename", "--replace", "foo", "bar", "--apply"]
        )
        self.pin(
            "file rename template", ["file", "rename", "--template", "{n}-{name}", "--sort", "name"]
        )

    def test_hash(self) -> None:
        self.put("one.txt", "one\n")
        self.put("two.txt", "two\n")
        self.pin("hash file", ["hash", "one.txt"])
        self.pin("hash files", ["hash", "one.txt", "two.txt"])
        self.pin("hash algorithm", ["hash", "one.txt", "--algorithm", "md5"])
        self.pin("hash text", ["hash", "--text", "abc"])
        self.pin("hash missing file", ["hash", "one.txt", "absent.txt"])
        self.pin("hash expect wrong", ["hash", "one.txt", "--expect", "00" * 32])
        self.put("sums.txt", "")
        sums = self.invoke_text(["hash", "one.txt", "two.txt"])
        self.put("sums.txt", sums)
        self.pin("hash check ok", ["hash", "--check", "sums.txt"])
        self.put("two.txt", "changed\n")
        self.pin("hash check mismatch", ["hash", "--check", "sums.txt"])

    def invoke_text(self, args: list[str]) -> str:
        return runner.invoke(app, args, prog_name="jzr").stdout


class EnvTests(Piped):
    def test_env(self) -> None:
        self.put(".env", "A=1\nB=two words\nSECRET=hunter2\nONLY_LEFT=x\n")
        self.put(".env.example", "A=\nB=\nSECRET=\nONLY_RIGHT=\n")
        self.put("other.env", "A=2\nB=two words\nC=3\n")
        self.pin("env example print", ["env", "example", ".env"])
        self.pin("env example output", ["env", "example", ".env", "-o", "made.example"])
        self.pin("env example output exists", ["env", "example", ".env", "-o", "made.example"])
        self.pin("env example missing file", ["env", "example", "absent.env"])
        self.pin("env compare", ["env", "compare", ".env.example", ".env"])
        self.pin("env compare values", ["env", "compare", ".env", "other.env", "--values"])
        self.pin("env compare same", ["env", "compare", ".env", ".env"])
        self.pin("env compare missing file", ["env", "compare", ".env", "absent.env"])


class BindTests(Piped):
    def test_bind(self) -> None:
        self.pin("bind list empty", ["bind", "list"])
        self.pin("bind add", ["bind", "add", "hi", "uuid", "--no-hyphens"])
        self.pin("bind add again", ["bind", "add", "hi", "uuid"])
        self.pin("bind add force", ["bind", "add", "--force", "hi", "uuid", "--upper"])
        self.pin("bind add builtin name", ["bind", "add", "image", "uuid"])
        self.pin("bind list", ["bind", "list"])
        self.pin("bind remove", ["bind", "remove", "hi"])
        self.pin("bind remove unknown", ["bind", "remove", "hi"])
        self.pin("bind path", ["bind", "path"])


class PortTests(Piped):
    OWNERS = [
        core_network.PortOwner(4321, "node.exe", "tcp", "0.0.0.0", 3000, "LISTEN"),
        core_network.PortOwner(4321, "node.exe", "tcp", "::", 3000, "LISTEN"),
    ]

    def show(self, name: str, args: list[str], owners: object) -> None:
        kwargs = (
            {"side_effect": owners} if isinstance(owners, Exception) else {"return_value": owners}
        )
        with (
            mock.patch("jzr_tools.commands.network.list_port_owners", **kwargs),
            mock.patch("jzr_tools.commands.network.list_listening", return_value=self.OWNERS),
        ):
            self.pin(name, ["port", "show", *args])

    def kill(self, name: str, command: list[str], results: object) -> None:
        kwargs = (
            {"side_effect": results}
            if isinstance(results, Exception)
            else {"return_value": results}
        )
        with (
            mock.patch("jzr_tools.commands.network.get_port_exclusions", return_value=[]),
            mock.patch("jzr_tools.commands.network.kill_ports", **kwargs),
        ):
            self.pin(name, command)

    def test_show(self) -> None:
        self.show("port show one", ["3000"], self.OWNERS)
        self.show("port show free", ["3000"], [])
        self.show("port show all", [], self.OWNERS)
        self.show("port show json", ["--json"], self.OWNERS)
        self.show("port show cannot inspect", ["3000"], RuntimeError("no access"))
        self.pin("port show out of range", ["port", "show", "70000"])

    def test_kill(self) -> None:
        self.kill(
            "port kill killed", ["port", "kill", "3000"], {3000: KillPortResult(killed=[101, 102])}
        )
        self.kill("port kill nothing", ["port", "kill", "3000"], {3000: KillPortResult()})
        self.kill(
            "port kill partial",
            ["port", "kill", "3000"],
            {3000: KillPortResult(killed=[101], errors=["Access denied for PID 102."])},
        )
        self.kill("killport killed", ["killport", "3000"], {3000: KillPortResult(killed=[101])})
        self.kill("port kill cannot inspect", ["port", "kill", "3000"], RuntimeError("no access"))


STAMP = 1_795_236_000  # 2026-11-21T04:40:00Z
NOW = 1_795_262_400  # 2026-11-21T12:00:00Z
TASHKENT = core_timestamp.Zone("Asia/Tashkent", ZoneInfo("Asia/Tashkent"))


class TimeAndTokenTests(Piped):
    def setUp(self) -> None:
        super().setUp()
        for target, value in (
            ("jzr_tools.core.timestamp.now", NOW * 1_000_000),
            ("jzr_tools.core.timestamp.local_zone", TASHKENT),
        ):
            patcher = mock.patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_timestamp(self) -> None:
        self.pin("timestamp seconds", ["timestamp", str(STAMP)])
        self.pin("timestamp milliseconds", ["timestamp", str(STAMP * 1000)])
        self.pin("timestamp date", ["timestamp", "2026-11-21T04:40:00Z", "--tz", "Europe/Berlin"])
        self.pin("timestamp utc json", ["timestamp", str(STAMP), "--utc", "--json"])
        self.pin("timestamp format", ["timestamp", str(STAMP), "--format", "%Y/%m/%d %H:%M"])
        self.pin("timestamp now", ["timestamp"])
        self.pin("timestamp bad value", ["timestamp", "not a date"])
        self.pin("timestamp bad zone", ["timestamp", str(STAMP), "--tz", "Nowhere/Land"])

    def test_jwt(self) -> None:
        token = make_token()
        self.pin("jwt decode", ["jwt", token])
        self.pin(
            "jwt secret ok",
            ["jwt", token, "--secret-env", "JWT_SECRET"],
            env={"JWT_SECRET": SECRET},
        )
        self.pin(
            "jwt secret wrong",
            ["jwt", token, "--secret-env", "JWT_SECRET"],
            env={"JWT_SECRET": "other"},
        )
        self.pin("jwt json", ["jwt", token, "--json"])
        expired = make_token({"sub": "9", "exp": NOW - 60})
        self.pin("jwt expired", ["jwt", expired])
        self.pin("jwt expired require valid", ["jwt", expired, "--require-valid"])
        self.pin("jwt not a token", ["jwt", "abc.def"])


class TextAndDataTests(Piped):
    def test_diff(self) -> None:
        self.put("old.txt", "one\ntwo\nthree\nfour\n")
        self.put("new.txt", "one\n2\nthree\nfour\nfive\n")
        self.pin("text diff changed", ["text", "diff", "old.txt", "new.txt"])
        self.pin("text diff same", ["text", "diff", "old.txt", "old.txt"])
        self.pin("text diff context", ["text", "diff", "old.txt", "new.txt", "-U", "0"])
        self.pin("text diff missing file", ["text", "diff", "old.txt", "absent.txt"])
        self.pin(
            "text diff color never", ["text", "diff", "old.txt", "new.txt", "--color", "never"]
        )

    def test_slug_base64_url(self) -> None:
        self.pin("text slug", ["text", "slug", "Hello, World! Ünïcode Text"])
        self.pin(
            "text slug separator", ["text", "slug", "Hello World", "-s", "_", "--preserve-case"]
        )
        self.pin("text slug stdin", ["text", "slug"], input="From stdin\n")
        self.pin("text base64 encode", ["text", "base64", "hello world"])
        self.pin("text base64 decode", ["text", "base64", "-d", "aGVsbG8gd29ybGQ="])
        self.pin("text base64 bad", ["text", "base64", "-d", "@@@"])
        self.pin("text url encode", ["text", "url", "a b&c=d/é"])
        self.pin("text url form", ["text", "url", "a b", "--form"])
        self.pin("text url decode", ["text", "url", "-d", "a%20b%26c"])
        self.pin(
            "text url parse",
            ["text", "url", "--parse", "https://u:p@example.com:8080/a/b?x=1&y=2#frag"],
        )
        self.pin(
            "text url parse json", ["text", "url", "--parse", "--json", "https://example.com/a?x=1"]
        )

    def test_data(self) -> None:
        self.put("a.json", '{"b": 1, "a": [1, 2, {"c": null}]}')
        self.put("broken.json", '{"a": ')
        self.put("rows.csv", "name,age\nAda,36\nGrace,45\n")
        self.pin("data json format", ["data", "json", "a.json"])
        self.pin("data json minify sorted", ["data", "json", "a.json", "--minify", "--sort-keys"])
        self.pin("data json check ok", ["data", "json", "a.json", "--check"])
        self.pin("data json check bad", ["data", "json", "broken.json", "--check"])
        self.pin("data json bad", ["data", "json", "broken.json"])
        self.pin("data json stdin", ["data", "json"], input='{"x":[1,2]}')
        self.pin("data json write", ["data", "json", "a.json", "--write"])
        self.pin("data convert csv to json", ["data", "convert", "rows.csv", "--to", "json"])
        self.pin("data convert csv to yaml", ["data", "convert", "rows.csv", "--to", "yaml"])
        self.pin(
            "data convert to file",
            ["data", "convert", "rows.csv", "--to", "json", "-o", "rows.json"],
        )
        self.pin(
            "data convert file exists",
            ["data", "convert", "rows.csv", "--to", "json", "-o", "rows.json"],
        )
        self.pin("data convert bad input", ["data", "convert", "broken.json", "--to", "yaml"])


class GeneratorTests(Piped):
    """Random values, so only the shape of the output is pinned."""

    def shape(self, name: str, args: list[str], pattern: str) -> None:
        result = self.run_jzr(name, args)
        self.assertEqual(result.exit_code, 0, name)
        self.assertRegex(result.stdout, pattern, name)
        self.assertEqual(result.stderr, "", name)
        for mark in STYLE_MARKS:
            self.assertNotIn(mark, result.stdout, f"{name}: stdout contains {mark!r}")

    def test_uuid(self) -> None:
        self.shape("uuid", ["uuid"], r"\A[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\n\Z")
        self.shape("uuid count", ["uuid", "-n", "2", "--upper"], r"\A([0-9A-F-]{36}\n){2}\Z")
        self.shape("uuid v7 plain", ["uuid", "--v7", "--no-hyphens"], r"\A[0-9a-f]{32}\n\Z")

    def test_password(self) -> None:
        self.shape("password", ["password"], r"\A\S{20}\n\Z")
        self.shape(
            "password length",
            ["password", "-l", "8", "--no-symbols", "-n", "2"],
            r"\A([A-Za-z0-9]{8}\n){2}\Z",
        )
        self.shape(
            "password passphrase",
            ["password", "--words", "4", "--separator", "."],
            # Four words of the list have a hyphen in them, such as "felt-tip".
            r"\A[a-z-]+(\.[a-z-]+){3}\n\Z",
        )
        self.pin("password too short", ["password", "-l", "2"])

    def test_random(self) -> None:
        self.shape("random int", ["random", "int", "5", "9"], r"\A[5-9]\n\Z")
        self.shape(
            "random int unique",
            ["random", "int", "1", "3", "-n", "3", "--unique"],
            r"\A[1-3]\n[1-3]\n[1-3]\n\Z",
        )
        self.pin("random int bounds", ["random", "int", "9", "5"])
        self.pin("random pick one item", ["random", "pick", "only"])
        self.pin("random pick no items", ["random", "pick"])
        self.pin("random shuffle one item", ["random", "shuffle", "only"])


class SetupTests(Piped):
    def test_version(self) -> None:
        self.pin("version", ["version"])
        self.pin("version option", ["--version"])

    def test_completion(self) -> None:
        self.pin("completion bash", ["completion", "bash"])

    def test_agent(self) -> None:
        with mock.patch.object(Path, "home", return_value=self.home):
            self.pin("agent skill list", ["agent", "skill"])
            self.pin("agent install no agent", ["agent", "install"])
            (self.home / ".claude").mkdir()
            self.pin("agent install", ["agent", "install"])
            self.pin("agent install again", ["agent", "install"])
            self.pin("agent remove", ["agent", "remove"])
            self.pin("agent remove again", ["agent", "remove"])


class McpToolTests(Piped):
    """What the MCP tools return: the text, whether it is an error, and the data."""

    def setUp(self) -> None:
        super().setUp()
        self.put("a.png", ipf.rgb_png())
        self.put("bad.png", ipf.not_an_image())
        self.put("three.pdf", fx.marked(3))
        self.put(".env", "A=1\nB=2\n")
        self.put(".env.example", "A=\nC=\n")
        self.put("hello.txt", "hello\n")

    def tool(self, name: str, arguments: dict[str, object], *, tool: str | None = None) -> None:
        with mock.patch.dict(os.environ, {}):
            result = mcp_tools.call(tool or name.split(" ")[0], arguments)
        text = self.normalise(result.text)
        self.check("mcp " + name, text, "", result.is_error, result.data)

    def path(self, name: str) -> str:
        return str(self.work / name)

    def test_read_tools(self) -> None:
        self.tool("image_info", {"files": [self.path("a.png")]})
        self.tool(
            "image_info bad file",
            {"files": [self.path("bad.png"), self.path("a.png")]},
            tool="image_info",
        )
        self.tool("pdf_info", {"files": [self.path("three.pdf")]})
        self.tool("env_compare", {"a": self.path(".env.example"), "b": self.path(".env")})
        self.tool("host_procs wrong argument", {"top": "many"}, tool="host_procs")
        self.tool("no_such_tool", {})

    def test_the_tools_agents_do_better_with_standard_tools_are_not_offered(self) -> None:
        # Each of these answers like any other unknown name (see "mcp no_such_tool").
        self.tool("hash removed", {"files": [self.path("hello.txt")]}, tool="hash")
        self.tool("uuid removed", {"count": 2}, tool="uuid")
        self.tool("text_base64 removed", {"text": "hello"}, tool="text_base64")
        self.tool(
            "file_rename removed",
            {"sources": [self.path("hello.txt")], "replace": [["hello", "bye"]]},
            tool="file_rename",
        )
        self.assertTrue((self.work / "hello.txt").exists())

    def test_write_tools(self) -> None:
        self.tool("image_convert", {"sources": [self.path("a.png")], "to": "jpg"})
        self.tool(
            "image_convert skip",
            {"sources": [self.path("a.png")], "to": "jpg"},
            tool="image_convert",
        )
        self.tool(
            "image_convert bad file",
            {"sources": [self.path("bad.png")], "to": "jpg"},
            tool="image_convert",
        )
        self.tool(
            "image_convert dry run",
            {"sources": [self.path("a.png")], "to": "bmp", "dry_run": True},
            tool="image_convert",
        )
        self.tool(
            "pdf_merge",
            {
                "files": [self.path("three.pdf"), self.path("three.pdf")],
                "output": self.path("m.pdf"),
            },
        )


if __name__ == "__main__":
    unittest.main()
