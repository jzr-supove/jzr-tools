"""Tests of ``jzr doc convert`` through the real entry point, with a stand-in LibreOffice.

``JZR_SOFFICE`` points at ``tests/fake_soffice.py``, which logs every start and
writes a small PDF or document (or fails, or sleeps), so what is checked here is
what jzr decides: which files go to LibreOffice, which are refused first, where
results go, and what is printed. Output is piped (``JZR_PLAIN``), so the lines are
the plain ones. The step order is the one in the design's "Interfaces, round 2".

The classes up to ``McpToolTests`` use ``--to pdf`` (``run_command`` adds it); the
rules that are new with other formats follow, from ``FormatOptionTests`` on, and
use ``convert`` for the whole command line.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import tempfile
import unittest
from unittest import mock

from click.testing import CliRunner
from pypdf import PdfReader

from jzr_tools.cli import app
from jzr_tools.commands import _mcp_tools as mcp_tools
from jzr_tools.core.media import format_size
from tests import office_fixtures as of
import no_user_settings  # noqa: F401

runner = CliRunner()
FAKE = Path(__file__).with_name("fake_soffice.py")

EXISTS = "target exists (use --overwrite)"
NO_FILES = "No matching files."
PAGES = 3  # what the stand-in writes unless a test says otherwise


def flat(text: str) -> str:
    return " ".join(text.split())


class CliCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzr-doc-convert-")
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name).resolve()
        self.root = base / "work"
        self.aux = base / "aux"
        self.root.mkdir()
        self.aux.mkdir()
        self.log = self.aux / "fake.log"
        self.fake = str(FAKE)
        kept = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("FAKE_SOFFICE_", "JZR_SOFFICE"))
        }
        patch = mock.patch.dict(
            os.environ,
            {
                **kept,
                "JZR_SOFFICE": self.fake,
                "JZR_PLAIN": "1",
                "FAKE_SOFFICE_LOG": str(self.log),
                "FAKE_SOFFICE_SCENARIO": f"pdf:{PAGES}",
            },
            clear=True,
        )
        patch.start()
        self.addCleanup(patch.stop)
        previous = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)

    # -- running

    def run_command(self, *args: str):  # noqa: ANN201
        """``jzr doc convert --to pdf`` and ``args``."""
        return runner.invoke(app, ["doc", "convert", "--to", "pdf", *args])

    def convert(self, *args: str):  # noqa: ANN201
        """``jzr doc convert`` and ``args``, as given."""
        return runner.invoke(app, ["doc", "convert", *args])

    def calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def started_for(self) -> list[str]:
        """The file names LibreOffice was started for, in order."""
        return [Path(call["argv"][-1]).name for call in self.calls()]

    @contextlib.contextmanager
    def no_libreoffice(self, system: str = "Linux"):  # noqa: ANN201
        """Nothing named, nothing on PATH, nothing installed."""
        from jzr_tools.core import soffice

        environ = {k: v for k, v in os.environ.items() if k != "JZR_SOFFICE"}
        with (
            mock.patch.dict(os.environ, environ, clear=True),
            mock.patch("shutil.which", return_value=None),
            mock.patch("platform.system", return_value=system),
            mock.patch.object(soffice, "known_paths", return_value=[]),
        ):
            yield

    # -- files

    def put(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def doc(self, name: str, as_name: str | None = None) -> Path:
        return of.copy_fixture(
            name, (self.root / (as_name or name)).parent, Path(as_name or name).name
        )

    def tree(self) -> list[str]:
        return sorted(
            path.relative_to(self.root).as_posix()
            for path in self.root.rglob("*")
            if path.is_file() or path.is_dir()
        )

    def digests(self) -> dict[str, str]:
        return {
            path.relative_to(self.root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(self.root.rglob("*"))
            if path.is_file()
        }

    # -- expected lines

    def done(self, source: str, target: str, pages: int = PAGES) -> str:
        size = format_size((self.root / target).stat().st_size)
        count = "1 page" if pages == 1 else f"{pages} pages"
        return f"{source} -> {target} ({count}, {size})"

    def assertLines(self, result, out: list[str], err: list[str], code: int) -> None:  # noqa: ANN001
        self.assertEqual(result.stdout.splitlines(), out, result.output)
        self.assertEqual(result.stderr.splitlines(), err, result.output)
        self.assertEqual(result.exit_code, code, result.output)

    def pages_of(self, name: str) -> int:
        return len(PdfReader(self.root / name).pages)

    def title_of(self, name: str) -> str | None:
        metadata = PdfReader(self.root / name).metadata
        return metadata.title if metadata else None


def p(*parts: str) -> str:
    """A relative path as the command prints it on this system."""
    return str(Path(*parts))


# ---- help


class HelpTests(CliCase):
    def test_the_group_lists_the_command(self) -> None:
        result = runner.invoke(app, ["doc", "-h"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertRegex(result.stdout, r"(?m)^  convert\s+\S")

    def test_the_root_help_lists_the_group_with_its_help(self) -> None:
        result = runner.invoke(app, ["-h"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertRegex(
            result.stdout, r"(?m)^  doc\s+Convert Word, PowerPoint and OpenDocument files\."
        )

    def test_the_old_command_is_gone(self) -> None:
        result = runner.invoke(app, ["pdf", "from-office", "-h"])
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertIn("No such command", result.stderr + result.stdout)
        listing = runner.invoke(app, ["pdf", "-h"])
        self.assertNotIn("from-office", listing.stdout)

    def test_the_help_names_the_options_and_the_engine(self) -> None:
        result = runner.invoke(app, ["doc", "convert", "-h"])
        self.assertEqual(result.exit_code, 0, result.output)
        text = flat(result.stdout)
        for word in (
            "--pdfa",
            "--to",
            "--outdir",
            "--overwrite",
            "--dry-run",
            "--recursive",
            "--pattern",
            "--dir",
            "--output",
            "LibreOffice",
        ):
            with self.subTest(word=word):
                self.assertIn(word, text)

    def test_help_never_starts_libreoffice(self) -> None:
        result = runner.invoke(app, ["doc", "convert", "-h"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.calls(), [])


# ---- step 1: usage errors


class UsageErrorTests(CliCase):
    def assertUsage(self, args: list[str], text: str) -> None:
        result = self.run_command(*args)
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertIn(text, flat(result.stderr + result.stdout))
        self.assertEqual(self.calls(), [], "LibreOffice was started")

    def test_output_must_end_in_pdf(self) -> None:
        self.doc("report.docx")
        self.assertUsage(["report.docx", "-o", "out.txt"], "--output out.txt does not end in .pdf.")

    def test_output_and_outdir_cannot_be_combined(self) -> None:
        self.doc("report.docx")
        self.assertUsage(
            ["report.docx", "-o", "out.pdf", "--outdir", "x"],
            "--output and --outdir cannot be used together.",
        )

    def test_output_names_exactly_one_source(self) -> None:
        self.doc("report.docx")
        self.doc("letter.odt")
        self.assertUsage(
            ["report.docx", "letter.odt", "-o", "out.pdf"],
            "--output names one file, so list exactly one SOURCE; use --outdir for several.",
        )
        self.assertUsage(
            ["-o", "out.pdf"],
            "--output names one file, so list exactly one SOURCE; use --outdir for several.",
        )

    def test_output_cannot_be_a_folder(self) -> None:
        self.doc("report.docx")
        (self.root / "folder.pdf").mkdir()
        self.assertUsage(
            ["report.docx", "-o", "folder.pdf"], "is a directory; use --outdir for that."
        )

    def test_dir_and_recursive_need_an_empty_source_list(self) -> None:
        self.doc("report.docx")
        (self.root / "docs").mkdir()
        message = "--dir and --recursive only apply when no SOURCES are listed."
        self.assertUsage(["report.docx", "-d", "docs"], message)
        self.assertUsage(["report.docx", "-r"], message)

    def test_a_pattern_that_is_not_a_regular_expression(self) -> None:
        self.doc("report.docx")
        self.assertUsage(["report.docx", "-p", "("], "is not a valid regular expression")

    def test_a_folder_that_does_not_exist(self) -> None:
        self.assertUsage(["-d", "nowhere"], "nowhere")

    def test_usage_errors_come_before_the_search_for_libreoffice(self) -> None:
        self.doc("report.docx")
        with self.no_libreoffice():
            result = self.run_command("report.docx", "-o", "out.txt")
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertNotIn("LibreOffice is needed", result.output)


# ---- step 2: the sources


class SourceTests(CliCase):
    def test_listed_sources_each_make_a_pdf_beside_them(self) -> None:
        self.doc("report.docx")
        self.doc("letter.odt")
        self.doc("deck.pptx")
        before = self.digests()
        result = self.run_command("report.docx", "deck.pptx", "letter.odt")
        self.assertLines(
            result,
            [
                self.done("report.docx", "report.pdf"),
                self.done("deck.pptx", "deck.pdf"),
                self.done("letter.odt", "letter.pdf"),
                "3 converted",
            ],
            [],
            0,
        )
        for name in ("report.pdf", "deck.pdf", "letter.pdf"):
            self.assertEqual(self.pages_of(name), PAGES)
        self.assertEqual(self.started_for(), ["report.docx", "deck.pptx", "letter.odt"])
        # Sources are never changed.
        self.assertEqual(
            {k: v for k, v in self.digests().items() if not k.endswith(".pdf")}, before
        )

    def test_each_pdf_is_the_one_made_from_its_own_source(self) -> None:
        self.doc("report.docx")
        self.doc("letter.odt")
        self.run_command("report.docx", "letter.odt")
        self.assertEqual(self.title_of("report.pdf"), "report.docx")
        self.assertEqual(self.title_of("letter.pdf"), "letter.odt")

    def test_a_one_page_result_says_1_page(self) -> None:
        os.environ["FAKE_SOFFICE_SCENARIO"] = "pdf:1"
        self.doc("report.docx")
        result = self.run_command("report.docx")
        self.assertLines(result, [self.done("report.docx", "report.pdf", 1), "1 converted"], [], 0)
        self.assertIn("(1 page, ", result.stdout)
        self.assertNotIn("1 pages", result.stdout)

    def test_the_done_line_gives_the_pages_of_the_pdf_that_was_written(self) -> None:
        os.environ["FAKE_SOFFICE_BY_NAME"] = "deck=pdf:7"
        self.doc("report.docx")
        self.doc("deck.pptx")
        result = self.run_command("report.docx", "deck.pptx")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.pages_of("deck.pdf"), 7)
        self.assertIn(self.done("deck.pptx", "deck.pdf", 7), result.stdout.splitlines())
        self.assertIn(self.done("report.docx", "report.pdf", PAGES), result.stdout.splitlines())

    def test_a_scan_of_a_folder_picks_only_word_powerpoint_and_opendocument_files(self) -> None:
        accepted = {
            "docs/report.docx": "report.docx",
            "docs/old.doc": "report.doc",
            "docs/letter.odt": "letter.odt",
            "docs/memo.rtf": "report.rtf",
            "docs/deck.pptx": "deck.pptx",
            "docs/old deck.ppt": "deck.ppt",
            "docs/show.odp": "deck.odp",
            "docs/slideshow.ppsx": "deck.ppsx",
            "docs/UPPER.DOCX": "report.docx",
        }
        for name, fixture in accepted.items():
            self.doc(fixture, name)
        for name, data in (
            ("docs/sheet.xlsx", b"x"),
            ("docs/data.csv", b"a,b\n"),
            ("docs/notes.txt", b"hi"),
            ("docs/other.pdf", b"%PDF-1.7"),
            ("docs/macro.docm", b"PK"),
            ("docs/deeper/hidden.docx", b"PK"),
        ):
            self.put(name, data)
        result = self.run_command("-d", "docs")
        self.assertEqual(result.stderr, "", result.output)
        self.assertEqual(result.exit_code, 0, result.output)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[-1], f"{len(accepted)} converted")
        self.assertEqual(
            sorted(line.split(" -> ")[0] for line in lines[:-1]),
            sorted(p(name) for name in accepted),
        )
        self.assertEqual(sorted(self.started_for()), sorted(Path(n).name for n in accepted))
        for name in accepted:
            self.assertTrue((self.root / Path(name).with_suffix(".pdf")).is_file(), name)
        self.assertEqual((self.root / "docs" / "other.pdf").read_bytes(), b"%PDF-1.7")

    def test_a_scan_prints_the_paths_as_the_folder_was_given(self) -> None:
        self.doc("report.docx", "docs/report.docx")
        result = self.run_command("-d", "docs")
        self.assertLines(
            result,
            [
                self.done(p("docs", "report.docx"), p("docs", "report.pdf")),
                "1 converted",
            ],
            [],
            0,
        )

    def test_recursive_goes_into_subfolders_and_the_default_does_not(self) -> None:
        self.doc("report.docx", "docs/report.docx")
        self.doc("letter.odt", "docs/sub/deeper/letter.odt")
        result = self.run_command("-d", "docs")
        self.assertEqual(result.stdout.splitlines()[-1], "1 converted", result.output)
        self.assertFalse((self.root / "docs/sub/deeper/letter.pdf").exists())
        result = self.run_command("-d", "docs", "-r", "--overwrite")
        self.assertLines(
            result,
            [
                self.done(p("docs", "report.docx"), p("docs", "report.pdf")),
                self.done(
                    p("docs", "sub", "deeper", "letter.odt"),
                    p("docs", "sub", "deeper", "letter.pdf"),
                ),
                "2 converted",
            ],
            [],
            0,
        )

    def test_pattern_filters_a_scan(self) -> None:
        self.doc("report.docx")
        self.doc("report.docx", "report-final.docx")
        self.doc("deck.pptx")
        result = self.run_command("-p", "^rep")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(sorted(self.started_for()), ["report-final.docx", "report.docx"])
        self.assertFalse((self.root / "deck.pdf").exists())

    def test_pattern_filters_listed_sources_too(self) -> None:
        self.doc("report.docx")
        self.doc("deck.pptx")
        result = self.run_command("report.docx", "deck.pptx", "-p", "report")
        self.assertLines(result, [self.done("report.docx", "report.pdf"), "1 converted"], [], 0)
        self.assertEqual(self.started_for(), ["report.docx"])

    def test_with_no_sources_the_current_folder_is_scanned(self) -> None:
        self.doc("report.docx")
        self.doc("deck.pptx")
        self.put("sheet.xlsx", b"x")
        self.put("sub/inner.docx", b"x")
        result = self.run_command()
        self.assertEqual(
            sorted(result.stdout.splitlines()),
            sorted(
                [
                    "2 converted",
                    self.done("report.docx", "report.pdf"),
                    self.done("deck.pptx", "deck.pdf"),
                ]
            ),
            result.output,
        )
        self.assertEqual(result.stderr, "")

    def test_nothing_to_convert_says_so_and_exits_1(self) -> None:
        self.put("notes.txt", b"hi")
        self.put("sheet.xlsx", b"x")
        self.put("old.pdf", b"%PDF-1.7")
        (self.root / "empty").mkdir()
        self.doc("report.docx", "docs/report.docx")
        cases = {
            "current folder with none": [],
            "empty folder": ["-d", "empty"],
            "pattern matches nothing": ["-d", "docs", "-p", "zzz"],
            "listed source filtered out": ["notes.txt", "-p", "zzz"],
            "recursive in an empty folder": ["-d", "empty", "-r"],
        }
        for label, args in cases.items():
            with self.subTest(case=label):
                result = self.run_command(*args)
                self.assertLines(result, [], [NO_FILES], 1)
        self.assertEqual(self.calls(), [])

    def test_nothing_to_convert_is_reported_before_libreoffice_is_looked_for(self) -> None:
        with self.no_libreoffice():
            result = self.run_command("-d", ".")
        self.assertLines(result, [], [NO_FILES], 1)


# ---- step 3: LibreOffice not found


class MissingLibreOfficeTests(CliCase):
    def setUp(self) -> None:
        super().setUp()
        self.doc("report.docx")
        self.doc("encrypted.docx")
        self.before = self.tree()

    def assertOnlyTheInstallLine(self, result, line: str) -> None:  # noqa: ANN001
        self.assertEqual(result.stdout, "", result.output)
        self.assertEqual(result.stderr.splitlines(), [line], result.output)
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(self.tree(), self.before)

    def expected(self, system: str = "Linux") -> str:
        from jzr_tools.core import soffice

        return soffice.missing_message(system)

    def test_the_line_names_what_to_run_on_this_system(self) -> None:
        # Read before the helper patches it: on Windows and macOS the line is theirs.
        system = platform.system()
        with self.no_libreoffice(system):
            result = self.run_command("report.docx")
        self.assertOnlyTheInstallLine(result, self.expected(system))
        self.assertTrue(result.stderr.startswith("LibreOffice is needed for this command: "))

    def test_windows(self) -> None:
        with self.no_libreoffice("Windows"):
            result = self.run_command("report.docx")
        self.assertOnlyTheInstallLine(
            result,
            "LibreOffice is needed for this command: winget install TheDocumentFoundation.LibreOffice",
        )

    def test_macos(self) -> None:
        with self.no_libreoffice("Darwin"):
            result = self.run_command("report.docx")
        self.assertOnlyTheInstallLine(
            result, "LibreOffice is needed for this command: brew install --cask libreoffice"
        )

    def test_linux_names_a_package_for_the_distribution(self) -> None:
        with self.no_libreoffice("Linux"):
            result = self.run_command("report.docx")
        self.assertOnlyTheInstallLine(result, self.expected("Linux"))
        self.assertRegex(result.stderr, r"(?i)libreoffice")

    def test_a_dry_run_looks_first_too(self) -> None:
        with self.no_libreoffice("Darwin"):
            result = self.run_command("report.docx", "--dry-run")
        self.assertOnlyTheInstallLine(
            result, "LibreOffice is needed for this command: brew install --cask libreoffice"
        )

    def test_it_comes_before_any_file_is_looked_at(self) -> None:
        # A missing source, a refused one and an existing target would each print a line.
        self.put("report.pdf", b"OLD")
        self.before = self.tree()
        with self.no_libreoffice("Darwin"):
            result = self.run_command(
                "report.docx", "encrypted.docx", "ghost.docx", "notes.txt", "--outdir", "pdfs"
            )
        self.assertOnlyTheInstallLine(
            result, "LibreOffice is needed for this command: brew install --cask libreoffice"
        )

    def test_the_variable_naming_a_file_that_is_not_there_is_the_one_line(self) -> None:
        missing = str(self.aux / "no-such-soffice")
        os.environ["JZR_SOFFICE"] = missing
        result = self.run_command("report.docx")
        self.assertOnlyTheInstallLine(
            result, f"JZR_SOFFICE is set to {missing}, which is not a file"
        )

    def test_the_variable_naming_a_file_that_is_not_there_also_stops_a_dry_run(self) -> None:
        missing = str(self.aux / "no-such-soffice")
        os.environ["JZR_SOFFICE"] = missing
        result = self.run_command("report.docx", "--dry-run")
        self.assertOnlyTheInstallLine(
            result, f"JZR_SOFFICE is set to {missing}, which is not a file"
        )


# ---- step 4: where the PDFs go


class TargetTests(CliCase):
    def test_output_names_the_result_of_one_source(self) -> None:
        self.doc("report.docx", "cv.docx")
        result = self.run_command("cv.docx", "-o", "CV 2026.pdf")
        self.assertLines(result, [self.done("cv.docx", "CV 2026.pdf"), "1 converted"], [], 0)
        self.assertFalse((self.root / "cv.pdf").exists())
        self.assertEqual(self.pages_of("CV 2026.pdf"), PAGES)

    def test_output_in_a_new_folder_makes_the_folder(self) -> None:
        self.doc("report.docx")
        result = self.run_command("report.docx", "-o", p("made", "here", "out.pdf"))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.pages_of("made/here/out.pdf"), PAGES)

    def test_outdir_collects_the_results_and_is_created(self) -> None:
        self.doc("report.docx")
        self.doc("deck.pptx")
        result = self.run_command("report.docx", "deck.pptx", "--outdir", "pdfs")
        self.assertLines(
            result,
            [
                self.done("report.docx", p("pdfs", "report.pdf")),
                self.done("deck.pptx", p("pdfs", "deck.pdf")),
                "2 converted",
            ],
            [],
            0,
        )
        self.assertEqual(
            sorted(entry.name for entry in (self.root / "pdfs").iterdir()),
            ["deck.pdf", "report.pdf"],
        )
        self.assertFalse((self.root / "report.pdf").exists())

    def test_a_scan_keeps_its_subfolders_under_outdir(self) -> None:
        self.doc("report.docx", "docs/report.docx")
        self.doc("letter.odt", "docs/sub/letter.odt")
        result = self.run_command("-d", "docs", "-r", "--outdir", "out")
        self.assertLines(
            result,
            [
                self.done(p("docs", "report.docx"), p("out", "report.pdf")),
                self.done(p("docs", "sub", "letter.odt"), p("out", "sub", "letter.pdf")),
                "2 converted",
            ],
            [],
            0,
        )

    def test_two_sources_with_one_stem_give_report_and_report_2(self) -> None:
        self.doc("report.docx")
        self.doc("letter.odt", "report.odt")
        result = self.run_command("report.docx", "report.odt")
        self.assertLines(
            result,
            [
                self.done("report.docx", "report.pdf"),
                self.done("report.odt", "report-2.pdf"),
                "2 converted",
            ],
            [],
            0,
        )
        self.assertEqual(self.title_of("report.pdf"), "report.docx")
        self.assertEqual(self.title_of("report-2.pdf"), "report.odt")

    def test_three_sources_with_one_stem_in_an_outdir(self) -> None:
        self.doc("report.docx")
        self.doc("report.doc")
        self.doc("report.rtf")
        result = self.run_command("report.docx", "report.doc", "report.rtf", "--outdir", "o")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            sorted(entry.name for entry in (self.root / "o").iterdir()),
            ["report-2.pdf", "report-3.pdf", "report.pdf"],
        )

    def test_a_source_in_a_folder_gets_its_pdf_in_that_folder(self) -> None:
        self.doc("report.docx", "docs/report.docx")
        result = self.run_command(p("docs", "report.docx"))
        self.assertLines(
            result,
            [self.done(p("docs", "report.docx"), p("docs", "report.pdf")), "1 converted"],
            [],
            0,
        )


# ---- existing targets


class ExistingTargetTests(CliCase):
    def test_an_existing_pdf_is_skipped_untouched_with_exit_0(self) -> None:
        self.doc("report.docx")
        existing = self.put("report.pdf", b"OLD")
        result = self.run_command("report.docx")
        self.assertLines(result, ["1 skipped"], [f"skip report.docx: {EXISTS}"], 0)
        self.assertEqual(existing.read_bytes(), b"OLD")
        self.assertEqual(self.calls(), [], "LibreOffice was started for a skipped file")

    def test_overwrite_replaces_it(self) -> None:
        self.doc("report.docx")
        existing = self.put("report.pdf", b"OLD")
        result = self.run_command("report.docx", "--overwrite")
        self.assertLines(result, [self.done("report.docx", "report.pdf"), "1 converted"], [], 0)
        self.assertNotEqual(existing.read_bytes(), b"OLD")
        self.assertEqual(self.pages_of("report.pdf"), PAGES)

    def test_a_named_output_that_exists_is_skipped_too(self) -> None:
        self.doc("report.docx")
        existing = self.put("out.pdf", b"OLD")
        result = self.run_command("report.docx", "-o", "out.pdf")
        self.assertLines(result, ["1 skipped"], [f"skip report.docx: {EXISTS}"], 0)
        self.assertEqual(existing.read_bytes(), b"OLD")

    def test_a_skip_does_not_stop_the_others(self) -> None:
        self.doc("report.docx")
        self.doc("deck.pptx")
        self.put("report.pdf", b"OLD")
        result = self.run_command("report.docx", "deck.pptx")
        self.assertLines(
            result,
            [self.done("deck.pptx", "deck.pdf"), "1 converted, 1 skipped"],
            [f"skip report.docx: {EXISTS}"],
            0,
        )
        self.assertEqual(self.started_for(), ["deck.pptx"])

    def test_the_second_of_two_same_named_sources_is_still_converted(self) -> None:
        self.doc("report.docx")
        self.doc("letter.odt", "report.odt")
        self.put("report.pdf", b"OLD")
        result = self.run_command("report.docx", "report.odt")
        self.assertLines(
            result,
            [self.done("report.odt", "report-2.pdf"), "1 converted, 1 skipped"],
            [f"skip report.docx: {EXISTS}"],
            0,
        )

    def test_a_target_that_exists_in_the_outdir_is_skipped(self) -> None:
        self.doc("report.docx")
        self.put("out/report.pdf", b"OLD")
        result = self.run_command("report.docx", "--outdir", "out")
        self.assertLines(result, ["1 skipped"], [f"skip report.docx: {EXISTS}"], 0)


# ---- dry runs


class DryRunTests(CliCase):
    def test_it_lists_what_would_be_written_and_names_libreoffice(self) -> None:
        self.doc("report.docx")
        self.doc("letter.odt")
        before = self.tree()
        result = self.run_command("report.docx", "letter.odt", "--dry-run")
        self.assertLines(
            result,
            ["report.docx -> report.pdf", "letter.odt -> letter.pdf", "2 planned"],
            [f"note: LibreOffice: {self.fake}"],
            0,
        )
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.calls(), [], "LibreOffice was started in a dry run")

    def test_it_writes_nothing_with_outdir_or_output(self) -> None:
        self.doc("report.docx")
        before = self.tree()
        result = self.run_command("report.docx", "--outdir", "pdfs", "--dry-run")
        self.assertLines(
            result,
            [p("report.docx") + " -> " + p("pdfs", "report.pdf"), "1 planned"],
            [f"note: LibreOffice: {self.fake}"],
            0,
        )
        result = self.run_command("report.docx", "-o", "named.pdf", "--dry-run")
        self.assertEqual(result.stdout.splitlines(), ["report.docx -> named.pdf", "1 planned"])
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.calls(), [])

    def test_it_predicts_the_names_of_same_stem_sources(self) -> None:
        self.doc("report.docx")
        self.doc("letter.odt", "report.odt")
        result = self.run_command("report.docx", "report.odt", "--dry-run")
        self.assertEqual(
            result.stdout.splitlines(),
            ["report.docx -> report.pdf", "report.odt -> report-2.pdf", "2 planned"],
        )

    def test_an_existing_target_is_a_skip_line_in_a_dry_run_too(self) -> None:
        self.doc("report.docx")
        self.doc("deck.pptx")
        self.put("report.pdf", b"OLD")
        result = self.run_command("report.docx", "deck.pptx", "--dry-run")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            result.stdout.splitlines(), ["deck.pptx -> deck.pdf", "1 planned, 1 skipped"]
        )
        self.assertEqual(
            result.stderr.splitlines(),
            [f"skip report.docx: {EXISTS}", f"note: LibreOffice: {self.fake}"],
        )

    def test_the_content_check_runs_in_a_dry_run(self) -> None:
        self.doc("report.docx")
        self.doc("encrypted.docx")
        self.doc("sheet.xlsx")
        result = self.run_command(
            "report.docx", "encrypted.docx", "sheet.xlsx", "ghost.docx", "--dry-run"
        )
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(
            result.stdout.splitlines(), ["report.docx -> report.pdf", "3 failed, 1 planned"]
        )
        self.assertEqual(
            result.stderr.splitlines(),
            [
                f"fail encrypted.docx: {of.PASSWORD}",
                f"fail sheet.xlsx: {of.SHEETS_REFUSED}",
                "fail ghost.docx: file not found",
                f"note: LibreOffice: {self.fake}",
            ],
        )
        self.assertEqual(self.calls(), [])

    def test_overwrite_makes_no_difference_to_a_dry_run(self) -> None:
        self.doc("report.docx")
        existing = self.put("report.pdf", b"OLD")
        result = self.run_command("report.docx", "--dry-run", "--overwrite")
        self.assertLines(
            result,
            ["report.docx -> report.pdf", "1 planned"],
            [f"note: LibreOffice: {self.fake}"],
            0,
        )
        self.assertEqual(existing.read_bytes(), b"OLD")
        self.assertEqual(self.calls(), [])


# ---- files that are refused before LibreOffice sees them


class RefusedFileTests(CliCase):
    def test_each_refused_file_gets_its_own_line_and_libreoffice_is_not_started_for_it(
        self,
    ) -> None:
        self.doc("report.docx")
        self.doc("encrypted.docx")
        self.doc("renamed.docx")
        self.doc("renamed.doc")
        self.doc("sheet.xlsx")
        self.doc("sheet.xls")
        self.doc("sheet.ods")
        self.doc("sheet.csv")
        self.doc("sheet.xlsx", "workbook.docx")
        self.doc("sheet.xls", "workbook.doc")
        self.doc("letter.odt")
        self.put("notes.txt", b"hello")
        self.put("folder.docx/inner.txt", b"x")
        before = self.digests()
        result = self.run_command(
            "report.docx",
            "encrypted.docx",
            "renamed.docx",
            "renamed.doc",
            "sheet.xlsx",
            "sheet.xls",
            "sheet.ods",
            "sheet.csv",
            "workbook.docx",
            "workbook.doc",
            "notes.txt",
            "ghost.docx",
            "folder.docx",
            "letter.odt",
        )
        self.assertEqual(
            result.stdout.splitlines(),
            [
                self.done("report.docx", "report.pdf"),
                self.done("letter.odt", "letter.pdf"),
                "2 converted, 12 failed",
            ],
        )
        self.assertEqual(
            result.stderr.splitlines(),
            [
                f"fail encrypted.docx: {of.PASSWORD}",
                f"fail renamed.docx: {of.NOT_DOCUMENT}",
                f"fail renamed.doc: {of.NOT_DOCUMENT}",
                f"fail sheet.xlsx: {of.SHEETS_REFUSED}",
                f"fail sheet.xls: {of.SHEETS_REFUSED}",
                f"fail sheet.ods: {of.SHEETS_REFUSED}",
                f"fail sheet.csv: {of.SHEETS_REFUSED}",
                f"fail workbook.docx: {of.SHEETS_REFUSED}",
                f"fail workbook.doc: {of.SHEETS_REFUSED}",
                f"fail notes.txt: {of.NOT_OFFICE_FILE}",
                "fail ghost.docx: file not found",
                "fail folder.docx: file not found",
            ],
        )
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(self.started_for(), ["report.docx", "letter.odt"])
        self.assertEqual(
            {k: v for k, v in self.digests().items() if not k.endswith(".pdf")}, before
        )
        for name in ("encrypted", "renamed", "sheet", "workbook", "notes", "ghost", "folder"):
            self.assertFalse((self.root / f"{name}.pdf").exists(), name)

    def test_a_missing_file_is_file_not_found_whatever_its_extension(self) -> None:
        self.doc("report.docx")
        result = self.run_command("ghost.txt", "ghost.xlsx", "ghost.docx", "report.docx")
        self.assertEqual(
            result.stderr.splitlines(),
            [
                "fail ghost.txt: file not found",
                "fail ghost.xlsx: file not found",
                "fail ghost.docx: file not found",
            ],
        )
        self.assertEqual(result.stdout.splitlines()[-1], "1 converted, 3 failed")
        self.assertEqual(result.exit_code, 1)

    def test_a_missing_source_alone(self) -> None:
        result = self.run_command("ghost.docx")
        self.assertLines(result, ["1 failed"], ["fail ghost.docx: file not found"], 1)
        self.assertEqual(self.calls(), [])

    def test_a_read_error_in_the_content_check_is_its_system_message_and_the_batch_goes_on(
        self,
    ) -> None:
        # Click already refuses a file this user may not read (exit 2); what is left is an error
        # that comes up while the file is being read.
        from jzr_tools.core import office

        real = office.check

        def check(path):  # noqa: ANN001, ANN202
            if Path(path).name == "broken.docx":
                raise OSError(5, "Input/output error")
            return real(path)

        self.doc("report.docx", "broken.docx")
        self.doc("letter.odt")
        with mock.patch.object(office, "check", side_effect=check):
            result = self.run_command("broken.docx", "letter.odt")
        self.assertLines(
            result,
            [self.done("letter.odt", "letter.pdf"), "1 converted, 1 failed"],
            ["fail broken.docx: Input/output error"],
            1,
        )
        self.assertEqual(self.started_for(), ["letter.odt"])

    def test_the_family_found_in_the_file_chooses_the_export(self) -> None:
        # A presentation named .docx and a Word file named .pptx.
        self.doc("deck.pptx", "slides-as-word.docx")
        self.doc("report.docx", "word-as-slides.pptx")
        self.doc("report.rtf", "rtf.doc")
        result = self.run_command("slides-as-word.docx", "word-as-slides.pptx", "rtf.doc")
        self.assertEqual(result.exit_code, 0, result.output)
        filters = [call["argv"][call["argv"].index("--convert-to") + 1] for call in self.calls()]
        self.assertEqual(
            filters,
            ["pdf:impress_pdf_Export", "pdf:writer_pdf_Export", "pdf:writer_pdf_Export"],
        )

    def test_a_workbook_in_a_scan_by_extension_is_never_picked(self) -> None:
        self.doc("sheet.xlsx")
        self.doc("report.docx")
        result = self.run_command()
        self.assertEqual(result.stderr, "")
        self.assertEqual(self.started_for(), ["report.docx"])

    def test_a_scanned_file_that_is_not_what_its_name_says_still_fails_its_own_line(self) -> None:
        self.doc("renamed.docx")
        self.doc("report.docx")
        result = self.run_command()
        self.assertEqual(
            result.stderr.splitlines(), [f"fail renamed.docx: {of.NOT_DOCUMENT}"], result.output
        )
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(self.started_for(), ["report.docx"])


# ---- conversions that fail in LibreOffice


class ConversionFailureTests(CliCase):
    def test_damaged_docx_passes_the_check_and_fails_in_libreoffice_and_the_rest_converts(
        self,
    ) -> None:
        os.environ["FAKE_SOFFICE_BY_NAME"] = "damaged=error"
        self.doc("report.docx")
        self.doc("damaged.docx")
        self.doc("letter.odt")
        result = self.run_command("report.docx", "damaged.docx", "letter.odt")
        self.assertLines(
            result,
            [
                self.done("report.docx", "report.pdf"),
                self.done("letter.odt", "letter.pdf"),
                "2 converted, 1 failed",
            ],
            [f"fail damaged.docx: {of.FAILED}"],
            1,
        )
        # It was given to LibreOffice, unlike the refused files.
        self.assertEqual(self.started_for(), ["report.docx", "damaged.docx", "letter.odt"])
        self.assertFalse((self.root / "damaged.pdf").exists())

    def test_every_kind_of_empty_handed_run_is_the_same_failure(self) -> None:
        for scenario in ("nothing", "error", "notpdf", "two", "empty"):
            with self.subTest(scenario=scenario):
                os.environ["FAKE_SOFFICE_SCENARIO"] = scenario
                self.doc("report.docx")
                result = self.run_command("report.docx", "--overwrite")
                self.assertLines(result, ["1 failed"], [f"fail report.docx: {of.FAILED}"], 1)
                self.assertEqual(
                    sorted(entry.name for entry in self.root.iterdir()), ["report.docx"]
                )

    def test_a_failed_conversion_leaves_an_existing_pdf_as_it_was(self) -> None:
        os.environ["FAKE_SOFFICE_SCENARIO"] = "error"
        self.doc("report.docx")
        existing = self.put("report.pdf", b"OLD")
        result = self.run_command("report.docx", "--overwrite")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(existing.read_bytes(), b"OLD")
        self.assertEqual(
            sorted(entry.name for entry in self.root.iterdir()), ["report.docx", "report.pdf"]
        )

    def test_a_failure_in_an_outdir_leaves_no_file_in_it(self) -> None:
        os.environ["FAKE_SOFFICE_SCENARIO"] = "notpdf"
        self.doc("report.docx")
        result = self.run_command("report.docx", "--outdir", "pdfs")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual([e for e in self.root.joinpath("pdfs").rglob("*")], [])

    def test_a_timeout_is_a_fail_line_and_the_batch_goes_on(self) -> None:
        from jzr_tools.core import soffice

        os.environ["FAKE_SOFFICE_BY_NAME"] = "slow=sleep"
        self.doc("report.docx", "slow.docx")
        self.doc("letter.odt")
        existing = self.put("slow.pdf", b"OLD")
        with mock.patch.object(soffice, "TIMEOUT", 1.5):
            result = self.run_command("slow.docx", "letter.odt", "--overwrite")
        self.assertLines(
            result,
            [self.done("letter.odt", "letter.pdf"), "1 converted, 1 failed"],
            ["fail slow.docx: took longer than 1.5 s"],
            1,
        )
        self.assertEqual(existing.read_bytes(), b"OLD")
        self.assertEqual(
            sorted(entry.name for entry in self.root.iterdir()),
            ["letter.odt", "letter.pdf", "slow.docx", "slow.pdf"],
        )
        slow = self.calls()[0]
        self.assertIsNotNone(slow["child"], "the stand-in did not get as far as starting its child")
        self.assertEqual(of.wait_until_gone([slow["pid"], slow["child"]]), [])


# ---- options and the LibreOffice run


class OptionTests(CliCase):
    def filters(self) -> list[str]:
        return [call["argv"][call["argv"].index("--convert-to") + 1] for call in self.calls()]

    def test_pdfa_reaches_libreoffice_as_a_filter_option(self) -> None:
        self.doc("report.docx")
        self.doc("deck.pptx")
        result = self.run_command("report.docx", "deck.pptx", "--pdfa")
        self.assertEqual(result.exit_code, 0, result.output)
        options = ':{"SelectPdfVersion":{"type":"long","value":"2"}}'
        self.assertEqual(
            self.filters(),
            ["pdf:writer_pdf_Export" + options, "pdf:impress_pdf_Export" + options],
        )

    def test_without_pdfa_there_is_no_version_option(self) -> None:
        self.doc("report.docx")
        self.run_command("report.docx")
        self.assertEqual(self.filters(), ["pdf:writer_pdf_Export"])

    def test_every_file_of_a_run_shares_one_throw_away_profile_that_is_gone_afterwards(
        self,
    ) -> None:
        self.doc("report.docx")
        self.doc("deck.pptx")
        self.run_command("report.docx", "deck.pptx")
        first, second = self.calls()
        self.assertTrue(first["profile"])
        self.assertEqual(first["profile"], second["profile"])
        self.assertTrue(first["profile_exists"] and second["profile_exists"])
        self.assertFalse(Path(first["profile"]).exists())
        self.assertNotEqual(first["pid"], second["pid"], "one LibreOffice process per file")

    def test_the_profile_is_removed_when_files_fail_too(self) -> None:
        os.environ["FAKE_SOFFICE_SCENARIO"] = "error"
        self.doc("report.docx")
        self.run_command("report.docx")
        (call,) = self.calls()
        self.assertFalse(Path(call["profile"]).exists())

    def test_libreoffice_is_given_the_absolute_source_path(self) -> None:
        self.doc("report.docx", "docs/report.docx")
        self.run_command(p("docs", "report.docx"))
        (call,) = self.calls()
        self.assertEqual(Path(call["argv"][-1]), self.root / "docs" / "report.docx")

    def test_the_hidden_work_folder_is_beside_the_target_and_gone_afterwards(self) -> None:
        self.doc("report.docx")
        self.run_command("report.docx", "--outdir", "pdfs")
        (call,) = self.calls()
        outdir = Path(call["argv"][call["argv"].index("--outdir") + 1])
        self.assertTrue(outdir.name.startswith(".jzr-office-"), outdir)
        self.assertEqual(outdir.parent, self.root / "pdfs")
        self.assertFalse(outdir.exists())
        self.assertEqual(sorted(e.name for e in (self.root / "pdfs").iterdir()), ["report.pdf"])


# ---- round 2: the target format

FILTERS = {
    "pdf": "pdf:",
    "docx": "docx:MS Word 2007 XML",
    "doc": "doc:MS Word 97",
    "odt": "odt:writer8",
    "rtf": "rtf:Rich Text Format",
    "pptx": "pptx:Impress MS PowerPoint 2007 XML",
    "ppt": "ppt:MS PowerPoint 97",
    "odp": "odp:impress8",
}
CHOICES = "[pdf|docx|doc|odt|rtf|pptx|ppt|odp]"
MISSING_TO = "Missing option '-t' / '--to' (or name the file with -o)."
PRESENTATION = "a presentation cannot be saved as {}"
TEXT = "a text document cannot be saved as {}"


class FormatCase(CliCase):
    """What the format tests share."""

    def done_plain(self, source: str, target: str) -> str:
        """The done line of a result that is not a PDF: no pages, only the size."""
        return f"{source} -> {target} ({format_size((self.root / target).stat().st_size)})"

    def every_fixture(self, folder: str = "all") -> None:
        """Every committed document in ``folder``, and ``deck.ppt`` again as ``deck.pps``."""
        for path in sorted(of.DATA.iterdir()):
            of.copy_fixture(path.name, self.root / folder)
        of.copy_fixture("deck.ppt", self.root / folder, "deck.pps")

    def filter_of(self, call: dict) -> str:
        return call["argv"][call["argv"].index("--convert-to") + 1]


class FormatOptionTests(FormatCase):
    def test_the_help_lists_the_formats_in_order(self) -> None:
        result = runner.invoke(app, ["doc", "convert", "-h"])
        self.assertEqual(result.exit_code, 0, result.output)
        text = flat(result.stdout)
        self.assertIn(CHOICES, text)
        self.assertIn("-t, --to", text)

    def test_the_choices_of_the_option_are_the_formats_of_the_content_module(self) -> None:
        # The group's module may keep its own copy of the list so that listing commands
        # does not import the content check; the two must not drift apart.
        import click

        from jzr_tools.core import office

        group = app.get_command(click.Context(app), "doc")
        command = group.get_command(click.Context(group), "convert")
        option = next(param for param in command.params if param.name == "to")
        self.assertEqual(tuple(option.type.choices), office.FORMATS)
        self.assertFalse(option.type.case_sensitive)
        self.assertEqual(sorted(option.opts), ["--to", "-t"])

    def test_the_format_is_taken_in_any_case(self) -> None:
        for given in ("docx", "DOCX", "Docx", "dOcX"):
            with self.subTest(given=given):
                self.doc("report.doc", f"in-{given}/report.doc")
                result = self.convert(p(f"in-{given}", "report.doc"), "--to", given)
                self.assertEqual(result.exit_code, 0, result.output)
                # The file is written with the lower-case extension of the format.
                self.assertEqual(
                    sorted(e.name for e in (self.root / f"in-{given}").iterdir()),
                    ["report.doc", "report.docx"],
                )

    def test_the_short_option_works(self) -> None:
        self.doc("report.doc")
        result = self.convert("report.doc", "-t", "odt")
        self.assertLines(
            result, [self.done_plain("report.doc", "report.odt"), "1 converted"], [], 0
        )

    def test_the_format_is_taken_from_the_output_name_when_to_is_left_out(self) -> None:
        self.doc("report.doc")
        result = self.convert("report.doc", "-o", "Old report.docx")
        self.assertLines(
            result,
            [self.done_plain("report.doc", "Old report.docx"), "1 converted"],
            [],
            0,
        )
        self.assertEqual(self.filter_of(self.calls()[0]), FILTERS["docx"])

    def test_the_output_name_gives_pdf_too(self) -> None:
        self.doc("letter.odt")
        result = self.convert("letter.odt", "-o", "CV 2026.pdf")
        self.assertLines(result, [self.done("letter.odt", "CV 2026.pdf"), "1 converted"], [], 0)

    def test_every_format_can_be_named_by_the_output_extension(self) -> None:
        for fmt, source in (
            ("pdf", "report.docx"),
            ("docx", "report.doc"),
            ("doc", "report.docx"),
            ("odt", "report.docx"),
            ("rtf", "letter.odt"),
            ("pptx", "deck.ppt"),
            ("ppt", "deck.odp"),
            ("odp", "deck.pptx"),
        ):
            with self.subTest(fmt=fmt):
                self.doc(source, f"d-{fmt}/{source}")
                result = self.convert(p(f"d-{fmt}", source), "-o", p(f"d-{fmt}", f"made.{fmt}"))
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertTrue((self.root / f"d-{fmt}" / f"made.{fmt}").is_file())

    def test_a_format_that_is_not_one_of_the_eight_is_a_usage_error(self) -> None:
        self.doc("report.docx")
        for given in ("xlsx", "md", "txt", "html", "odf", "pdfa", ""):
            with self.subTest(given=given):
                result = self.convert("report.docx", "--to", given)
                self.assertEqual(result.exit_code, 2, result.output)
                self.assertIn("--to", result.stderr)
        self.assertEqual(self.calls(), [])

    def test_a_format_that_is_not_one_of_the_eight_names_the_choices(self) -> None:
        result = self.convert("report.docx", "--to", "xlsx")
        self.assertEqual(result.exit_code, 2, result.output)
        for fmt in ("pdf", "docx", "doc", "odt", "rtf", "pptx", "ppt", "odp"):
            self.assertIn(f"'{fmt}'", result.stderr)


class FormatUsageErrorTests(FormatCase):
    """The usage errors of the command, in the order the design lists them."""

    def assertUsage(self, args: list[str], text: str) -> None:
        result = self.convert(*args)
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertIn(text, flat(result.stderr + result.stdout))
        self.assertEqual(self.calls(), [], "LibreOffice was started")
        self.assertEqual(result.stdout, "")

    def test_with_neither_to_nor_output(self) -> None:
        self.doc("report.docx")
        self.assertUsage(["report.docx"], MISSING_TO)
        self.assertUsage(["-d", "."], MISSING_TO)
        self.assertUsage([], MISSING_TO)

    def test_an_output_that_is_not_a_format_this_command_writes(self) -> None:
        self.doc("report.docx")
        for name in ("out.txt", "out.xlsx", "out", "out.md", "out.docm"):
            with self.subTest(name=name):
                self.assertUsage(
                    ["report.docx", "-o", name],
                    f"--output {name} does not end in a format this command writes.",
                )

    def test_an_output_that_does_not_end_in_the_target_format(self) -> None:
        self.doc("report.docx")
        self.assertUsage(
            ["report.docx", "--to", "docx", "-o", "out.pdf"],
            "--output out.pdf does not end in .docx.",
        )
        self.assertUsage(
            ["report.docx", "--to", "pdf", "-o", "out.txt"],
            "--output out.txt does not end in .pdf.",
        )
        self.assertUsage(
            ["report.docx", "--to", "odt", "-o", "out.doc"],
            "--output out.doc does not end in .odt.",
        )

    def test_pdfa_needs_pdf_output(self) -> None:
        self.doc("report.docx")
        message = "--pdfa only applies to PDF output."
        self.assertUsage(["report.docx", "--to", "docx", "--pdfa"], message)
        self.assertUsage(["report.docx", "--to", "pptx", "--pdfa"], message)
        self.assertUsage(["report.docx", "-o", "out.odt", "--pdfa"], message)
        self.assertUsage(["report.docx", "--pdfa", "--to", "ODT"], message)

    def test_pdfa_with_pdf_is_fine(self) -> None:
        self.doc("report.docx")
        for args in (["--to", "pdf"], ["-o", "out.pdf"], ["--to", "PDF"]):
            with self.subTest(args=args):
                result = self.convert("report.docx", *args, "--pdfa", "--overwrite")
                self.assertEqual(result.exit_code, 0, result.output)

    def test_the_order_of_the_checks(self) -> None:
        self.doc("report.docx")
        self.doc("letter.odt")
        (self.root / "docs").mkdir()
        # 1. --output with --outdir or several sources, before the format is looked at.
        self.assertUsage(
            ["report.docx", "letter.odt", "-o", "x.pdf"],
            "--output names one file, so list exactly one SOURCE; use --outdir for several.",
        )
        self.assertUsage(
            ["report.docx", "-o", "x.pdf", "--outdir", "o"],
            "--output and --outdir cannot be used together.",
        )
        self.assertUsage(
            ["report.docx", "letter.odt", "-o", "x.txt"],
            "--output names one file, so list exactly one SOURCE; use --outdir for several.",
        )
        # 2. the format from --to or from -o, else the missing option
        self.assertUsage(["report.docx", "-d", "docs"], MISSING_TO)
        # 3. an -o with no --to that is not a format of ours
        self.assertUsage(
            ["report.docx", "-o", "x.txt", "--pdfa"],
            "--output x.txt does not end in a format this command writes.",
        )
        # 4. an -o that does not end in the target
        self.assertUsage(
            ["report.docx", "--to", "docx", "-o", "x.pdf", "--pdfa"],
            "--output x.pdf does not end in .docx.",
        )
        # 5. --pdfa with another format
        self.assertUsage(
            ["report.docx", "--to", "docx", "--pdfa", "-r"], "--pdfa only applies to PDF output."
        )
        # 6. --dir and --recursive with sources
        message = "--dir and --recursive only apply when no SOURCES are listed."
        self.assertUsage(["report.docx", "--to", "docx", "-d", "docs"], message)
        self.assertUsage(["report.docx", "--to", "pdf", "-r"], message)

    def test_a_bad_pattern_is_a_usage_error(self) -> None:
        self.assertUsage(["--to", "docx", "-p", "("], "is not a valid regular expression")

    def test_an_output_that_is_a_folder(self) -> None:
        self.doc("report.docx")
        (self.root / "made.docx").mkdir()
        self.assertUsage(
            ["report.doc", "-o", "made.docx"], "is a directory; use --outdir for that."
        )

    def test_usage_errors_come_before_the_search_for_libreoffice(self) -> None:
        self.doc("report.docx")
        with self.no_libreoffice():
            for args in (["report.docx"], ["report.docx", "--to", "docx", "--pdfa"]):
                with self.subTest(args=args):
                    result = self.convert(*args)
                    self.assertEqual(result.exit_code, 2, result.output)
                    self.assertNotIn("LibreOffice is needed", result.output)


class OtherFormatTests(FormatCase):
    """Acceptance A, through the stand-in: each conversion is a LibreOffice run with its filter."""

    PAIRS = (
        ("report.doc", "docx"),
        ("report.docx", "odt"),
        ("report.docx", "doc"),
        ("letter.odt", "rtf"),
        ("report.rtf", "docx"),
        ("deck.ppt", "pptx"),
        ("deck.pptx", "odp"),
        ("deck.odp", "ppt"),
        ("deck.ppsx", "pptx"),
    )

    def test_each_conversion_writes_the_target_beside_the_source_with_a_size_only_line(
        self,
    ) -> None:
        for source, to in self.PAIRS:
            with self.subTest(source=source, to=to):
                folder = f"{Path(source).suffix[1:]}-to-{to}"
                self.doc(source, p(folder, source))
                before = (self.root / folder / source).read_bytes()
                result = self.convert(p(folder, source), "--to", to)
                target = p(folder, f"{Path(source).stem}.{to}")
                self.assertLines(
                    result,
                    [self.done_plain(p(folder, source), target), "1 converted"],
                    [],
                    0,
                )
                self.assertNotIn("page", result.stdout)
                self.assertEqual((self.root / target).read_bytes(), of.document(to))
                self.assertEqual((self.root / folder / source).read_bytes(), before)
                self.assertEqual(self.filter_of(self.calls()[-1]), FILTERS[to])

    def test_a_slide_show_can_become_a_presentation(self) -> None:
        self.doc("deck.ppt", "deck.pps")
        result = self.convert("deck.pps", "--to", "pptx")
        self.assertLines(result, [self.done_plain("deck.pps", "deck.pptx"), "1 converted"], [], 0)
        self.assertEqual(self.filter_of(self.calls()[0]), FILTERS["pptx"])

    def test_a_pdf_line_still_has_pages_and_other_lines_do_not(self) -> None:
        self.doc("report.doc")
        result = self.convert("report.doc", "--to", "pdf")
        self.assertIn("(3 pages, ", result.stdout)
        result = self.convert("report.doc", "--to", "docx")
        self.assertNotIn("pages", result.stdout)
        self.assertRegex(
            result.stdout.splitlines()[0], r"^report\.doc -> report\.docx \(\S+ k?B\)$"
        )

    def test_the_name_of_the_source_does_not_matter_only_its_family(self) -> None:
        # The filter follows the target format; the file only has to be a text document.
        self.doc("report.rtf", "text.pptx")  # a Word file with a presentation name
        result = self.convert("text.pptx", "--to", "odt")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.filter_of(self.calls()[0]), FILTERS["odt"])

    def test_same_stem_sources_are_numbered(self) -> None:
        self.doc("report.doc")
        self.doc("report.rtf")
        result = self.convert("report.doc", "report.rtf", "--to", "docx")
        self.assertLines(
            result,
            [
                self.done_plain("report.doc", "report.docx"),
                self.done_plain("report.rtf", "report-2.docx"),
                "2 converted",
            ],
            [],
            0,
        )
        self.assertEqual(self.started_for(), ["report.doc", "report.rtf"])

    def test_outdir_collects_other_formats_too(self) -> None:
        self.doc("report.doc")
        self.doc("letter.odt")
        result = self.convert("report.doc", "letter.odt", "--to", "docx", "--outdir", "out")
        self.assertLines(
            result,
            [
                self.done_plain("report.doc", p("out", "report.docx")),
                self.done_plain("letter.odt", p("out", "letter.docx")),
                "2 converted",
            ],
            [],
            0,
        )

    def test_an_existing_target_is_skipped_and_overwrite_replaces_it(self) -> None:
        self.doc("report.doc")
        existing = self.put("report.docx", b"OLD")
        result = self.convert("report.doc", "--to", "docx")
        self.assertLines(result, ["1 skipped"], [f"skip report.doc: {EXISTS}"], 0)
        self.assertEqual(existing.read_bytes(), b"OLD")
        self.assertEqual(self.calls(), [])
        result = self.convert("report.doc", "--to", "docx", "--overwrite")
        self.assertLines(
            result, [self.done_plain("report.doc", "report.docx"), "1 converted"], [], 0
        )
        self.assertEqual(existing.read_bytes(), of.document("docx"))

    def test_a_dry_run_lists_the_targets_and_starts_nothing(self) -> None:
        self.doc("report.doc")
        self.doc("deck.ppt")
        before = self.tree()
        result = self.convert("report.doc", "--to", "odt", "--dry-run")
        self.assertLines(
            result,
            ["report.doc -> report.odt", "1 planned"],
            [f"note: LibreOffice: {self.fake}"],
            0,
        )
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.calls(), [])

    def test_a_failed_result_is_the_could_not_convert_line_and_the_batch_goes_on(self) -> None:
        os.environ["FAKE_SOFFICE_BY_NAME"] = "bad=wrong"
        self.doc("report.doc", "bad.doc")
        self.doc("letter.odt")
        keep = self.put("bad.docx", b"OLD")
        result = self.convert("bad.doc", "letter.odt", "--to", "docx", "--overwrite")
        self.assertLines(
            result,
            [self.done_plain("letter.odt", "letter.docx"), "1 converted, 1 failed"],
            [f"fail bad.doc: {of.FAILED}"],
            1,
        )
        self.assertEqual(keep.read_bytes(), b"OLD")
        self.assertEqual(
            sorted(e.name for e in self.root.iterdir()),
            ["bad.doc", "bad.docx", "letter.docx", "letter.odt"],
        )

    def test_every_kind_of_bad_result_is_the_same_failure(self) -> None:
        for scenario in ("nothing", "error", "crash", "empty", "notpdf", "wrong", "two"):
            with self.subTest(scenario=scenario):
                os.environ["FAKE_SOFFICE_SCENARIO"] = scenario
                self.doc("report.doc", f"{scenario}/report.doc")
                result = self.convert(p(scenario, "report.doc"), "--to", "docx")
                self.assertLines(
                    result,
                    ["1 failed"],
                    [f"fail {p(scenario, 'report.doc')}: {of.FAILED}"],
                    1,
                )
                self.assertEqual(
                    sorted(e.name for e in (self.root / scenario).iterdir()), ["report.doc"]
                )

    def test_files_left_beside_a_good_result_do_not_matter(self) -> None:
        os.environ["FAKE_SOFFICE_SCENARIO"] = "stray"
        self.doc("deck.ppt")
        result = self.convert("deck.ppt", "--to", "pptx")
        self.assertLines(result, [self.done_plain("deck.ppt", "deck.pptx"), "1 converted"], [], 0)
        self.assertEqual(sorted(e.name for e in self.root.iterdir()), ["deck.ppt", "deck.pptx"])

    def test_one_throw_away_profile_serves_a_run_of_other_formats_and_is_gone_afterwards(
        self,
    ) -> None:
        self.doc("report.doc")
        self.doc("report.rtf")
        result = self.convert("report.doc", "report.rtf", "--to", "odt")
        self.assertEqual(result.exit_code, 0, result.output)
        first, second = self.calls()
        self.assertEqual(first["profile"], second["profile"])
        self.assertTrue(first["profile_exists"] and second["profile_exists"])
        self.assertFalse(Path(first["profile"]).exists())


class CrossFamilyTests(FormatCase):
    """Rule 2: a presentation is never written as a text format or the other way round."""

    def test_the_two_messages(self) -> None:
        self.doc("deck.pptx")
        self.doc("report.docx")
        result = self.convert("deck.pptx", "--to", "docx")
        self.assertLines(
            result, ["1 failed"], [f"fail deck.pptx: {PRESENTATION.format('docx')}"], 1
        )
        result = self.convert("report.docx", "--to", "pptx")
        self.assertLines(result, ["1 failed"], [f"fail report.docx: {TEXT.format('pptx')}"], 1)
        self.assertEqual(self.calls(), [], "LibreOffice was started for a refused file")

    def test_every_pair_across_the_families(self) -> None:
        self.doc("deck.pptx")
        self.doc("report.docx")
        for to in ("docx", "doc", "odt", "rtf"):
            with self.subTest(source="deck.pptx", to=to):
                result = self.convert("deck.pptx", "--to", to)
                self.assertEqual(
                    result.stderr.splitlines(), [f"fail deck.pptx: {PRESENTATION.format(to)}"]
                )
                self.assertEqual(result.exit_code, 1)
        for to in ("pptx", "ppt", "odp"):
            with self.subTest(source="report.docx", to=to):
                result = self.convert("report.docx", "--to", to)
                self.assertEqual(
                    result.stderr.splitlines(), [f"fail report.docx: {TEXT.format(to)}"]
                )
                self.assertEqual(result.exit_code, 1)
        self.assertEqual(self.calls(), [])

    def test_the_family_is_the_one_found_in_the_file_not_the_one_in_its_name(self) -> None:
        # Acceptance B: deck.pptx saved as x.docx, to odt.
        self.doc("deck.pptx", "x.docx")
        result = self.convert("x.docx", "--to", "odt")
        self.assertLines(result, ["1 failed"], [f"fail x.docx: {PRESENTATION.format('odt')}"], 1)
        self.assertEqual(self.calls(), [])

    def test_a_word_file_with_a_presentation_name_is_refused_as_slides_too(self) -> None:
        self.doc("report.docx", "x.pptx")
        result = self.convert("x.pptx", "--to", "odp")
        self.assertLines(result, ["1 failed"], [f"fail x.pptx: {TEXT.format('odp')}"], 1)

    def test_a_word_file_with_a_presentation_name_can_become_a_word_format(self) -> None:
        self.doc("report.docx", "x.pptx")
        result = self.convert("x.pptx", "--to", "rtf")
        self.assertLines(result, [self.done_plain("x.pptx", "x.rtf"), "1 converted"], [], 0)

    def test_pdf_is_allowed_for_both_families(self) -> None:
        self.doc("deck.pptx")
        self.doc("report.docx")
        result = self.convert("deck.pptx", "report.docx", "--to", "pdf")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stderr, "")

    def test_the_rest_of_the_batch_goes_on(self) -> None:
        self.doc("report.doc")
        self.doc("deck.pptx")
        self.doc("letter.odt")
        result = self.convert("report.doc", "deck.pptx", "letter.odt", "--to", "docx")
        self.assertLines(
            result,
            [
                self.done_plain("report.doc", "report.docx"),
                self.done_plain("letter.odt", "letter.docx"),
                "2 converted, 1 failed",
            ],
            [f"fail deck.pptx: {PRESENTATION.format('docx')}"],
            1,
        )
        self.assertEqual(self.started_for(), ["report.doc", "letter.odt"])
        self.assertFalse((self.root / "deck.docx").exists())

    def test_a_dry_run_reports_it_too_and_plans_the_others(self) -> None:
        self.doc("report.doc")
        self.doc("deck.pptx")
        result = self.convert("report.doc", "deck.pptx", "--to", "docx", "--dry-run")
        self.assertLines(
            result,
            ["report.doc -> report.docx", "1 failed, 1 planned"],
            [f"fail deck.pptx: {PRESENTATION.format('docx')}", f"note: LibreOffice: {self.fake}"],
            1,
        )

    def test_it_is_said_before_the_target_is_looked_at(self) -> None:
        # deck.docx exists, and x.docx is its own target: the refusal still comes first.
        self.doc("deck.pptx")
        self.put("deck.docx", b"OLD")
        self.doc("deck.pptx", "x.docx")
        result = self.convert("deck.pptx", "x.docx", "--to", "docx")
        self.assertEqual(
            result.stderr.splitlines(),
            [
                f"fail deck.pptx: {PRESENTATION.format('docx')}",
                f"fail x.docx: {PRESENTATION.format('docx')}",
            ],
        )
        self.assertEqual(result.stdout.splitlines(), ["2 failed"])

    def test_the_content_check_comes_before_it(self) -> None:
        self.doc("encrypted.docx")
        self.doc("sheet.xlsx")
        self.doc("renamed.docx")
        result = self.convert("encrypted.docx", "sheet.xlsx", "renamed.docx", "--to", "pptx")
        self.assertEqual(
            result.stderr.splitlines(),
            [
                f"fail encrypted.docx: {of.PASSWORD}",
                f"fail sheet.xlsx: {of.SHEETS_REFUSED}",
                f"fail renamed.docx: {of.NOT_DOCUMENT}",
            ],
        )

    def test_libreoffice_is_looked_for_before_any_file_is_judged(self) -> None:
        self.doc("deck.pptx")
        with self.no_libreoffice("Darwin"):
            result = self.convert("deck.pptx", "--to", "docx")
        self.assertLines(
            result,
            [],
            ["LibreOffice is needed for this command: brew install --cask libreoffice"],
            1,
        )


class ScanPerTargetTests(FormatCase):
    """Rule 3 and acceptance D: a scan picks what can become the target and is not in it."""

    EVERY = {
        "report.docx", "report.doc", "report.rtf", "letter.odt", "deck.pptx", "deck.ppt",
        "deck.odp", "deck.ppsx", "deck.pps", "renamed.docx", "renamed.doc", "encrypted.docx",
        "damaged.docx",
    }  # fmt: skip
    PICKED = {
        "pdf": EVERY,
        "docx": {"report.doc", "report.rtf", "letter.odt", "renamed.doc"},
        "doc": {
            "report.docx", "report.rtf", "letter.odt", "renamed.docx", "encrypted.docx",
            "damaged.docx",
        },
        "odt": {
            "report.docx", "report.doc", "report.rtf", "renamed.docx", "renamed.doc",
            "encrypted.docx", "damaged.docx",
        },
        "rtf": {
            "report.docx", "report.doc", "letter.odt", "renamed.docx", "renamed.doc",
            "encrypted.docx", "damaged.docx",
        },
        "pptx": {"deck.ppt", "deck.odp", "deck.ppsx", "deck.pps"},
        "ppt": {"deck.pptx", "deck.odp", "deck.ppsx", "deck.pps"},
        "odp": {"deck.pptx", "deck.ppt", "deck.ppsx", "deck.pps"},
    }  # fmt: skip

    def test_a_dry_scan_names_the_files_each_target_picks(self) -> None:
        self.every_fixture()
        for to, picked in self.PICKED.items():
            with self.subTest(to=to):
                result = self.convert("-d", "all", "--to", to, "--outdir", f"out-{to}", "--dry-run")
                planned = {
                    Path(line.split(" -> ")[0]).name
                    for line in result.stdout.splitlines()
                    if " -> " in line
                }
                failed = {
                    Path(line.split(": ")[0].removeprefix("fail ")).name
                    for line in result.stderr.splitlines()
                    if line.startswith("fail ")
                }
                self.assertEqual(planned | failed, picked)
                self.assertFalse(planned & failed)
        self.assertEqual(self.calls(), [])

    def test_a_scan_never_picks_a_spreadsheet_or_other_files(self) -> None:
        self.every_fixture()
        for to in self.PICKED:
            result = self.convert("-d", "all", "--to", to, "--outdir", "o", "--dry-run")
            for name in ("sheet", "manifest", "README"):
                self.assertNotIn(name, result.stdout + result.stderr)

    def test_acceptance_d_a_scan_to_docx_converts_the_three_word_files(self) -> None:
        self.every_fixture()
        result = self.convert("-d", "all", "--to", "docx", "--outdir", "out")
        self.assertEqual(
            result.stdout.splitlines(),
            [
                self.done_plain(p("all", "letter.odt"), p("out", "letter.docx")),
                self.done_plain(p("all", "report.doc"), p("out", "report.docx")),
                self.done_plain(p("all", "report.rtf"), p("out", "report-2.docx")),
                "3 converted, 1 failed",
            ],
        )
        # renamed.doc is picked by its name and refused by its content.
        self.assertEqual(
            result.stderr.splitlines(), [f"fail {p('all', 'renamed.doc')}: {of.NOT_DOCUMENT}"]
        )
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(sorted(self.started_for()), ["letter.odt", "report.doc", "report.rtf"])

    def test_a_scan_beside_the_sources_skips_what_is_already_there(self) -> None:
        # In a folder with every fixture report.docx exists, so report.doc is skipped. The
        # targets are planned without looking at the disk, so report.rtf is report-2.docx,
        # which is free.
        self.every_fixture()
        result = self.convert("-d", "all", "--to", "docx")
        self.assertEqual(
            result.stdout.splitlines(),
            [
                self.done_plain(p("all", "letter.odt"), p("all", "letter.docx")),
                self.done_plain(p("all", "report.rtf"), p("all", "report-2.docx")),
                "2 converted, 1 failed, 1 skipped",
            ],
        )
        self.assertEqual(
            result.stderr.splitlines(),
            [
                f"fail {p('all', 'renamed.doc')}: {of.NOT_DOCUMENT}",
                f"skip {p('all', 'report.doc')}: {EXISTS}",
            ],
        )

    def test_a_scan_to_pptx_converts_the_four_slide_files(self) -> None:
        self.every_fixture()
        result = self.convert("-d", "all", "--to", "pptx", "--outdir", "out")
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                self.done_plain(p("all", "deck.odp"), p("out", "deck.pptx")),
                self.done_plain(p("all", "deck.pps"), p("out", "deck-2.pptx")),
                self.done_plain(p("all", "deck.ppsx"), p("out", "deck-3.pptx")),
                self.done_plain(p("all", "deck.ppt"), p("out", "deck-4.pptx")),
                "4 converted",
            ],
        )

    def test_a_scan_with_nothing_for_the_target_finds_no_files(self) -> None:
        self.doc("report.docx", "w/report.docx")
        self.doc("letter.odt", "w/letter.odt")
        result = self.convert("-d", "w", "--to", "pptx")
        self.assertLines(result, [], [NO_FILES], 1)
        # A folder of presentations only has nothing for docx either.
        self.doc("deck.pptx", "s/deck.pptx")
        result = self.convert("-d", "s", "--to", "docx")
        self.assertLines(result, [], [NO_FILES], 1)
        self.assertEqual(self.calls(), [])

    def test_a_scan_only_of_what_is_already_in_the_target_format_finds_no_files(self) -> None:
        self.doc("report.docx", "w/report.docx")
        result = self.convert("-d", "w", "--to", "docx")
        self.assertLines(result, [], [NO_FILES], 1)

    def test_recursive_scans_go_by_the_same_rule(self) -> None:
        self.doc("report.doc", "t/a/report.doc")
        self.doc("deck.ppt", "t/a/b/deck.ppt")
        self.doc("report.docx", "t/a/b/already.docx")
        result = self.convert("-d", "t", "-r", "--to", "docx", "--outdir", "out")
        self.assertLines(
            result,
            [
                self.done_plain(p("t", "a", "report.doc"), p("out", "a", "report.docx")),
                "1 converted",
            ],
            [],
            0,
        )

    def test_listed_sources_are_not_filtered_by_the_scan_rule(self) -> None:
        # A listed file is converted whatever its extension, as long as the family allows it.
        self.doc("report.docx", "listed.docx")
        result = self.convert("listed.docx", "--to", "odt")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertTrue((self.root / "listed.odt").is_file())


class SameFormatTests(FormatCase):
    """Rule 4: a listed source already in the target format."""

    def test_beside_itself_it_is_its_own_target_and_is_skipped(self) -> None:
        self.doc("report.docx")
        before = self.digests()
        result = self.convert("report.docx", "--to", "docx")
        self.assertLines(result, ["1 skipped"], ["skip report.docx: source is the target"], 0)
        self.assertEqual(self.digests(), before)
        self.assertEqual(self.calls(), [])

    def test_overwrite_does_not_change_that(self) -> None:
        self.doc("deck.pptx")
        before = self.digests()
        result = self.convert("deck.pptx", "--to", "pptx", "--overwrite")
        self.assertLines(result, ["1 skipped"], ["skip deck.pptx: source is the target"], 0)
        self.assertEqual(self.digests(), before)

    def test_a_dry_run_says_the_same(self) -> None:
        self.doc("letter.odt")
        result = self.convert("letter.odt", "--to", "odt", "--dry-run")
        self.assertEqual(result.stderr.splitlines()[0], "skip letter.odt: source is the target")
        self.assertEqual(result.stdout.splitlines(), ["1 skipped"])
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.calls(), [])

    def test_naming_the_source_as_the_output_is_the_same_skip(self) -> None:
        self.doc("report.docx")
        before = self.digests()
        result = self.convert("report.docx", "-o", "report.docx")
        self.assertLines(result, ["1 skipped"], ["skip report.docx: source is the target"], 0)
        self.assertEqual(self.digests(), before)

    def test_with_an_outdir_elsewhere_it_is_written_again(self) -> None:
        self.doc("report.docx")
        result = self.convert("report.docx", "--to", "docx", "--outdir", "again")
        self.assertLines(
            result,
            [self.done_plain("report.docx", p("again", "report.docx")), "1 converted"],
            [],
            0,
        )
        self.assertEqual(self.filter_of(self.calls()[0]), FILTERS["docx"])

    def test_with_an_output_elsewhere_it_is_written_again(self) -> None:
        self.doc("deck.pptx")
        result = self.convert("deck.pptx", "-o", p("copy", "deck2.pptx"))
        self.assertLines(
            result,
            [self.done_plain("deck.pptx", p("copy", "deck2.pptx")), "1 converted"],
            [],
            0,
        )

    def test_the_other_sources_of_the_run_go_on(self) -> None:
        self.doc("report.docx")
        self.doc("report.doc")
        result = self.convert("report.docx", "report.doc", "--to", "docx", "--outdir", "o")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                self.done_plain("report.docx", p("o", "report.docx")),
                self.done_plain("report.doc", p("o", "report-2.docx")),
                "2 converted",
            ],
        )

    def test_a_listed_source_that_is_its_own_target_does_not_push_another_to_a_numbered_name(
        self,
    ) -> None:
        self.doc("report.docx")
        self.doc("report.doc")
        result = self.convert("report.docx", "report.doc", "--to", "docx")
        # report.docx is its own target (skipped); report.doc would be report.docx too, which
        # exists, so it is skipped for that reason.
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            sorted(result.stderr.splitlines()),
            sorted(
                [
                    "skip report.docx: source is the target",
                    f"skip report.doc: {EXISTS}",
                ]
            ),
        )


class PdfaTests(FormatCase):
    def test_pdfa_goes_to_the_pdf_filter_only(self) -> None:
        self.doc("report.docx")
        self.doc("deck.pptx")
        self.convert("report.docx", "deck.pptx", "--to", "pdf", "--pdfa")
        options = ':{"SelectPdfVersion":{"type":"long","value":"2"}}'
        self.assertEqual(
            [self.filter_of(call) for call in self.calls()],
            ["pdf:writer_pdf_Export" + options, "pdf:impress_pdf_Export" + options],
        )

    def test_without_pdfa_there_is_no_option_for_any_format(self) -> None:
        self.doc("report.doc")
        for to in ("pdf", "docx", "odt", "rtf"):
            self.convert("report.doc", "--to", to, "--outdir", f"o-{to}")
        for call in self.calls():
            self.assertNotIn("SelectPdfVersion", self.filter_of(call))


# ---- the agent tool


class McpToolTests(CliCase):
    def call(self, **arguments: object):  # noqa: ANN201
        return mcp_tools.call("doc_convert", {"to": "pdf", **arguments})

    def path(self, name: str) -> str:
        return str(self.root / name)

    def test_a_conversion_is_not_an_error(self) -> None:
        self.doc("report.docx")
        result = self.call(sources=[self.path("report.docx")])
        self.assertFalse(result.is_error, result.text)
        self.assertIn(
            f"{self.path('report.docx')} -> {self.path('report.pdf')} (3 pages, ", result.text
        )
        self.assertIn("1 converted", result.text)
        self.assertEqual(self.pages_of("report.pdf"), PAGES)

    def test_a_skipped_target_is_not_an_error(self) -> None:
        self.doc("report.docx")
        existing = self.put("report.pdf", b"OLD")
        result = self.call(sources=[self.path("report.docx")])
        self.assertFalse(result.is_error, result.text)
        self.assertIn("1 skipped", result.text)
        self.assertIn(EXISTS, result.text)
        self.assertEqual(existing.read_bytes(), b"OLD")

    def test_a_refused_file_is_reported_in_the_text_with_exit_1_but_is_not_a_tool_error(
        self,
    ) -> None:
        self.doc("encrypted.docx")
        result = self.call(sources=[self.path("encrypted.docx")])
        self.assertFalse(result.is_error, result.text)
        self.assertIn(f"fail {self.path('encrypted.docx')}: {of.PASSWORD}", result.text)
        self.assertIn("[exit code 1]", result.text)

    def test_pdfa_and_dry_run_are_arguments_of_the_tool(self) -> None:
        self.doc("report.docx")
        result = self.call(sources=[self.path("report.docx")], dry_run=True)
        self.assertFalse(result.is_error, result.text)
        self.assertIn("1 planned", result.text)
        self.assertEqual(self.calls(), [])
        result = self.call(sources=[self.path("report.docx")], pdfa=True)
        self.assertFalse(result.is_error, result.text)
        (call,) = self.calls()
        self.assertIn("SelectPdfVersion", call["argv"][call["argv"].index("--convert-to") + 1])

    def test_another_format_is_a_line_with_a_size_only(self) -> None:
        self.doc("report.doc")
        result = self.call(sources=[self.path("report.doc")], to="docx")
        self.assertFalse(result.is_error, result.text)
        size = format_size((self.root / "report.docx").stat().st_size)
        self.assertIn(
            f"{self.path('report.doc')} -> {self.path('report.docx')} ({size})", result.text
        )
        self.assertNotIn("pages", result.text)

    def test_the_format_can_come_from_the_output_name(self) -> None:
        self.doc("letter.odt")
        result = mcp_tools.call(
            "doc_convert",
            {"sources": [self.path("letter.odt")], "output": self.path("made.rtf")},
        )
        self.assertFalse(result.is_error, result.text)
        self.assertTrue((self.root / "made.rtf").is_file())

    def test_a_refusal_across_families_is_reported_but_is_not_a_tool_error(self) -> None:
        self.doc("deck.pptx")
        result = self.call(sources=[self.path("deck.pptx")], to="docx")
        self.assertFalse(result.is_error, result.text)
        self.assertIn(f"fail {self.path('deck.pptx')}: {PRESENTATION.format('docx')}", result.text)
        self.assertIn("[exit code 1]", result.text)
        self.assertEqual(self.calls(), [])

    def test_usage_errors_are_tool_errors(self) -> None:
        self.doc("report.docx")
        missing = mcp_tools.call("doc_convert", {"sources": [self.path("report.docx")]})
        self.assertTrue(missing.is_error, missing.text)
        self.assertIn(MISSING_TO, missing.text)
        pdfa = self.call(sources=[self.path("report.docx")], to="docx", pdfa=True)
        self.assertTrue(pdfa.is_error, pdfa.text)
        self.assertIn("--pdfa only applies to PDF output.", pdfa.text)
        unknown = self.call(sources=[self.path("report.docx")], to="xlsx")
        self.assertTrue(unknown.is_error, unknown.text)
        self.assertEqual(self.calls(), [])

    def test_the_old_tool_is_gone(self) -> None:
        result = mcp_tools.call("pdf_from_office", {"sources": [self.path("report.docx")]})
        self.assertTrue(result.is_error)
        self.assertIn("unknown tool", result.text)

    def test_overwrite_is_not_an_argument_of_the_tool(self) -> None:
        self.doc("report.docx")
        existing = self.put("report.pdf", b"OLD")
        # The tool exists and keeps what is there ...
        kept = self.call(sources=[self.path("report.docx")])
        self.assertFalse(kept.is_error, kept.text)
        self.assertIn("1 skipped", kept.text)
        # ... and it cannot be told to replace it.
        result = self.call(sources=[self.path("report.docx")], overwrite=True)
        self.assertTrue(result.is_error, result.text)
        self.assertIn("overwrite", result.text)
        self.assertEqual(existing.read_bytes(), b"OLD")
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
