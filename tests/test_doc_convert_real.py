"""``jzr doc convert`` against the real LibreOffice (skipped when there is none).

The documents are the website's corpus in ``tests/data/office``. LibreOffice is
started through ``tests/spy_soffice.py``, which logs each start and then runs
the real program, so the tests can tell which files LibreOffice was started for
and with which profile, and can look for processes left behind (by the throw-away
profile path in their command line).

Page counts are compared with ``manifest.json`` only for a PDF whose fonts
include Carlito: without it Calibri is replaced by a font of another width and
the count can change. The three text markers and the document tag are checked
whatever the fonts.

The conversions between formats (acceptance A, B and D of round 2) are judged by the
content check of ``jzr_tools.core.office`` on what was written, and by converting the
result on to PDF and reading the markers from its first page.

After every test, no LibreOffice process of the run and no ``jzr-office-profile-*`` folder
that the run made in the system temporary folder may be left.

On systems other than Windows these tests run with ``HOME`` pointing at a
temporary folder (and ``XDG_CONFIG_HOME`` unset), so nothing here can start
LibreOffice on, or write to, the developer's own profile.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from urllib.parse import urlparse
from urllib.request import url2pathname
import xml.etree.ElementTree as ET
from typing import Any

from click.testing import CliRunner, Result
import psutil
from pypdf import PdfReader
from pypdf.generic import IndirectObject

from jzr_tools.cli import app
from jzr_tools.core import office
from jzr_tools.core.media import format_size
from tests import office_fixtures as of

try:
    from jzr_tools.core import soffice
except ImportError as error:  # the module is written after these tests
    soffice = None  # type: ignore[assignment]
    IMPORT_ERROR: str | None = str(error)
else:
    IMPORT_ERROR = None

SPY = Path(__file__).with_name("spy_soffice.py")
runner = CliRunner()
TOOL: Any = None

PDFA_ID = "{http://www.aiim.org/pdfa/ns/id/}"
CORPUS = {
    # file in the work folder: (fixture it is a copy of, manifest entry)
    "report.docx": ("report.docx", "report.docx"),
    "report.doc": ("report.doc", "report.doc"),
    "report.rtf": ("report.rtf", "report.rtf"),
    "letter.odt": ("letter.odt", "letter.odt"),
    "deck.pptx": ("deck.pptx", "deck.pptx"),
    "deck.ppt": ("deck.ppt", "deck.ppt"),
    "deck.odp": ("deck.odp", "deck.odp"),
    "deck.ppsx": ("deck.ppsx", "deck.ppsx"),
    "deck.pps": ("deck.ppt", "deck.ppt"),  # the PowerPoint 97 bytes under the slide-show name
}


def setUpModule() -> None:  # noqa: N802
    global TOOL
    if soffice is None:
        raise AssertionError(
            "jzr_tools.core.soffice does not exist yet, so these tests cannot find LibreOffice "
            f"({IMPORT_ERROR})"
        )
    try:
        TOOL = soffice.locate()
    except soffice.SofficeError as error:
        raise unittest.SkipTest(f"no LibreOffice to run the real tests with: {error}") from error
    if TOOL.path.endswith(".py"):
        raise unittest.SkipTest(f"JZR_SOFFICE names a stand-in, not LibreOffice: {TOOL.path}")


# ---- helpers on PDFs


def font_names(path: Path) -> set[str]:
    """Every font name (``BaseFont``) the PDF declares, wherever it is used."""
    reader = PdfReader(path)
    trailer: Any = reader.trailer
    names: set[str] = set()
    for number in range(1, int(trailer["/Size"])):
        try:
            found: Any = IndirectObject(number, 0, reader).get_object()
        except Exception:  # noqa: BLE001 - a number that is not an object
            continue
        if hasattr(found, "get") and found.get("/Type") == "/Font" and "/BaseFont" in found:
            names.add(str(found["/BaseFont"]))
    return names


def has_carlito(path: Path) -> bool:
    return any("Carlito" in name for name in font_names(path))


def xmp_pdfa(path: Path) -> tuple[str | None, str | None]:
    """The ``pdfaid:part`` and ``pdfaid:conformance`` of the PDF's XMP metadata, or Nones."""
    trailer: Any = PdfReader(path).trailer
    root = trailer["/Root"]
    if "/Metadata" not in root:
        return None, None
    tree = ET.fromstring(root["/Metadata"].get_object().get_data())
    part = tree.find(f".//{PDFA_ID}part")
    conformance = tree.find(f".//{PDFA_ID}conformance")
    return (
        part.text.strip() if part is not None and part.text else None,
        conformance.text.strip() if conformance is not None and conformance.text else None,
    )


def profile_folders() -> set[str]:
    """The throw-away profile folders that exist in the system temporary folder now."""
    return {str(path) for path in Path(tempfile.gettempdir()).glob("jzr-office-profile-*")}


def profile_path(argument: str) -> Path:
    """The folder named by a ``-env:UserInstallation=file:///...`` argument."""
    return Path(url2pathname(urlparse(argument.split("=", 1)[1]).path))


DONE = re.compile(r"^(?P<source>.+) -> (?P<target>.+) \((?P<pages>\d+) pages?, (?P<size>.+)\)$")


def parse_done(line: str) -> re.Match[str]:
    match = DONE.match(line)
    if match is None:
        raise AssertionError(f"not a done line: {line!r}")
    return match


# ---- a temporary world with the spy in front of LibreOffice


class Workspace:
    """A work folder, an isolated home, and the environment that points jzr at the spy."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzr-office-real-")
        base = Path(self._tmp.name).resolve()
        self.root = base / "work"
        self.home = base / "home"
        self.log = base / "spy.log"
        self.root.mkdir()
        self.home.mkdir()
        kept = {
            key: value
            for key, value in os.environ.items()
            if key not in ("JZR_SOFFICE", "XDG_CONFIG_HOME") and not key.startswith("SPY_SOFFICE_")
        }
        self.env = {
            **kept,
            "JZR_SOFFICE": str(SPY),
            "SPY_SOFFICE_REAL": json.dumps(list(TOOL.command)),
            "SPY_SOFFICE_LOG": str(self.log),
            "JZR_PLAIN": "1",
        }
        if os.name != "nt":
            # LibreOffice's own profile lives under HOME: keep it away from the developer's.
            self.env["HOME"] = str(self.home)
        self.profile_folders_before = profile_folders()

    def close(self) -> None:
        self._tmp.cleanup()

    def copy(self, fixture: str, as_name: str | None = None) -> Path:
        return of.copy_fixture(fixture, self.root, as_name)

    def run(self, *args: str, timeout: float | None = None):  # noqa: ANN201
        """``jzr doc convert`` with ``args``, in the work folder."""
        previous = os.getcwd()
        os.chdir(self.root)
        try:
            with mock.patch.dict(os.environ, self.env, clear=True):
                if timeout is None:
                    return runner.invoke(app, ["doc", "convert", *args])
                with mock.patch.object(soffice, "TIMEOUT", timeout):
                    return runner.invoke(app, ["doc", "convert", *args])
        finally:
            os.chdir(previous)

    def pdf(self, *args: str, timeout: float | None = None):  # noqa: ANN201
        """``jzr doc convert --to pdf`` with ``args``."""
        return self.run("--to", "pdf", *args, timeout=timeout)

    def new_profile_folders(self, wait: float = 2.0) -> list[str]:
        """``jzr-office-profile-*`` folders that appeared in the temporary folder and stayed."""
        deadline = time.monotonic() + wait
        while True:
            left = sorted(profile_folders() - self.profile_folders_before)
            if not left or time.monotonic() > deadline:
                return left
            time.sleep(0.1)

    def starts(self) -> list[list[str]]:
        """The argument list of every LibreOffice start so far."""
        if not self.log.exists():
            return []
        lines = self.log.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip().endswith("]")]

    def started_for(self) -> list[str]:
        return [Path(args[-1]).name for args in self.starts()]

    def profiles(self) -> list[str]:
        """The ``UserInstallation`` argument of every start: how its processes are recognised."""
        return [
            word
            for args in self.starts()
            for word in args
            if word.startswith("-env:UserInstallation=")
        ]

    def leftovers(self, extra: Sequence[str] = (), wait: float = 8.0) -> list[str]:
        """Command lines of processes still running with one of this workspace's profiles."""
        markers = [*self.profiles(), *extra]
        if not markers:
            return []
        deadline = time.monotonic() + wait
        while True:
            found = []
            for proc in psutil.process_iter(["pid", "cmdline"]):
                words = proc.info["cmdline"] or []
                joined = " ".join(words)
                if any(marker in joined for marker in markers):
                    found.append(joined[:200])
            if not found or time.monotonic() > deadline:
                return found
            time.sleep(0.1)

    def hidden_folders(self) -> list[str]:
        return sorted(str(path.relative_to(self.root)) for path in self.root.rglob(".jzr-office-*"))

    def names(self) -> list[str]:
        return sorted(entry.name for entry in self.root.iterdir())


class RealCase(unittest.TestCase):
    """One workspace per test, checked for left-over LibreOffice processes afterwards."""

    # How long a process may take to disappear after the command returned. A LibreOffice that
    # was not stopped carries on for a second or more (it was started with a fresh profile), so
    # the tests of stopping it allow far less.
    grace = 8.0

    def setUp(self) -> None:
        self.ws = Workspace()
        self.addCleanup(self.ws.close)
        self.addCleanup(self.check_no_processes_left)

    def check_no_processes_left(self) -> None:
        self.assertEqual(
            self.ws.leftovers(wait=self.grace), [], "LibreOffice processes were left running"
        )
        self.assertEqual(self.ws.new_profile_folders(), [], "a profile folder was left behind")


# ---- acceptance 1: the corpus


class CorpusTests(unittest.TestCase):
    ws: Workspace
    result: Result
    before: dict[str, bytes]

    @classmethod
    def setUpClass(cls) -> None:
        cls.ws = Workspace()
        cls.addClassCleanup(cls.ws.close)
        for name, (fixture, _entry) in CORPUS.items():
            cls.ws.copy(fixture, name)
        cls.before = {name: (cls.ws.root / name).read_bytes() for name in CORPUS}
        cls.result = cls.ws.pdf(*CORPUS)

    @classmethod
    def tearDownClass(cls) -> None:
        left = cls.ws.leftovers()
        if left:
            raise AssertionError(f"LibreOffice processes were left running: {left}")
        folders = cls.ws.new_profile_folders()
        if folders:
            raise AssertionError(f"profile folders were left behind: {folders}")

    def test_the_run_converts_all_nine_and_prints_one_line_each(self) -> None:
        result = self.result
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stderr, "")
        lines = result.stdout.splitlines()
        self.assertEqual(lines[-1], "9 converted")
        self.assertEqual(len(lines), 10)

    def test_the_done_lines_give_the_pages_and_size_of_what_was_written(self) -> None:
        lines = self.result.stdout.splitlines()[:-1]
        for name, line in zip(CORPUS, lines):
            with self.subTest(source=name):
                match = parse_done(line)
                target = Path(name).with_suffix(".pdf")
                self.assertEqual(match["source"], name)
                # deck.ppt, deck.pps and the others share a stem: the later ones are numbered.
                written = self.ws.root / match["target"]
                self.assertTrue(written.is_file(), line)
                self.assertEqual(int(match["pages"]), len(PdfReader(written).pages))
                self.assertEqual(match["size"], format_size(written.stat().st_size))
                self.assertEqual(Path(match["target"]).suffix, ".pdf")
                self.assertTrue(Path(match["target"]).stem.startswith(target.stem))

    def written(self) -> dict[str, Path]:
        """Each source's PDF, by the target its done line names."""
        lines = self.result.stdout.splitlines()[:-1]
        return {
            name: self.ws.root / parse_done(line)["target"] for name, line in zip(CORPUS, lines)
        }

    def test_every_pdf_has_the_three_markers_on_page_1_and_its_tag_on_every_page(self) -> None:
        markers = of.MANIFEST["markers"]
        for name, path in self.written().items():
            with self.subTest(source=name):
                reader = PdfReader(path)
                first = reader.pages[0].extract_text()
                for marker in markers:
                    self.assertIn(marker, first)
                tag = of.MANIFEST["files"][CORPUS[name][1]]["tag"]
                for number, page in enumerate(reader.pages, start=1):
                    self.assertIn(tag, page.extract_text(), f"page {number}")

    def test_page_counts_match_the_manifest_where_carlito_stands_in_for_calibri(self) -> None:
        compared = 0
        for name, path in self.written().items():
            if not has_carlito(path):
                continue
            compared += 1
            with self.subTest(source=name):
                expected = of.MANIFEST["files"][CORPUS[name][1]]["pages"]
                self.assertEqual(len(PdfReader(path).pages), expected)
        if not compared:
            self.skipTest("no PDF used Carlito (not installed?), so page counts cannot be compared")

    def test_the_sources_are_unchanged(self) -> None:
        for name, data in self.before.items():
            with self.subTest(source=name):
                self.assertEqual((self.ws.root / name).read_bytes(), data)

    def test_libreoffice_was_started_once_per_file_with_one_profile_that_is_gone_afterwards(
        self,
    ) -> None:
        self.assertEqual(self.ws.started_for(), list(CORPUS))
        profiles = set(self.ws.profiles())
        self.assertEqual(len(profiles), 1, profiles)
        self.assertFalse(profile_path(next(iter(profiles))).exists())

    def test_nothing_but_the_sources_and_their_pdfs_is_in_the_folder(self) -> None:
        names = self.ws.names()
        self.assertEqual(len(names), 18, names)
        self.assertEqual(self.ws.hidden_folders(), [])
        self.assertEqual(sorted(n for n in names if not n.endswith(".pdf")), sorted(CORPUS))


# ---- acceptance 2: refused and damaged files


class RefusedTests(unittest.TestCase):
    ws: Workspace
    result: Result
    order: list[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.ws = Workspace()
        cls.addClassCleanup(cls.ws.close)
        for name in (
            "encrypted.docx",
            "renamed.docx",
            "renamed.doc",
            "sheet.xlsx",
            "sheet.xls",
            "sheet.ods",
            "sheet.csv",
            "damaged.docx",
            "report.docx",
            "deck.pptx",
        ):
            cls.ws.copy(name)
        cls.ws.copy("sheet.xlsx", "sheet.docx")
        cls.order = [
            "encrypted.docx",
            "renamed.docx",
            "renamed.doc",
            "sheet.xlsx",
            "sheet.xls",
            "sheet.ods",
            "sheet.csv",
            "sheet.docx",
            "damaged.docx",
            "report.docx",
            "deck.pptx",
        ]
        cls.result = cls.ws.pdf(*cls.order)

    @classmethod
    def tearDownClass(cls) -> None:
        left = cls.ws.leftovers()
        if left:
            raise AssertionError(f"LibreOffice processes were left running: {left}")
        folders = cls.ws.new_profile_folders()
        if folders:
            raise AssertionError(f"profile folders were left behind: {folders}")

    def test_each_refused_file_fails_with_its_own_message(self) -> None:
        self.assertEqual(
            self.result.stderr.splitlines(),
            [
                f"fail encrypted.docx: {of.PASSWORD}",
                f"fail renamed.docx: {of.NOT_DOCUMENT}",
                f"fail renamed.doc: {of.NOT_DOCUMENT}",
                f"fail sheet.xlsx: {of.SHEETS_REFUSED}",
                f"fail sheet.xls: {of.SHEETS_REFUSED}",
                f"fail sheet.ods: {of.SHEETS_REFUSED}",
                f"fail sheet.csv: {of.SHEETS_REFUSED}",
                f"fail sheet.docx: {of.SHEETS_REFUSED}",
                f"fail damaged.docx: {of.FAILED}",
            ],
        )

    def test_libreoffice_is_started_for_the_damaged_zip_and_the_good_files_only(self) -> None:
        self.assertEqual(self.ws.started_for(), ["damaged.docx", "report.docx", "deck.pptx"])

    def test_the_other_files_still_convert_and_the_run_exits_1(self) -> None:
        self.assertEqual(self.result.exit_code, 1, self.result.output)
        lines = self.result.stdout.splitlines()
        self.assertEqual(len(lines), 3, lines)
        self.assertTrue(lines[0].startswith("report.docx -> report.pdf ("), lines[0])
        self.assertTrue(lines[1].startswith("deck.pptx -> deck.pdf ("), lines[1])
        self.assertEqual(lines[2], "2 converted, 9 failed")
        for name in ("report.pdf", "deck.pdf"):
            self.assertGreaterEqual(len(PdfReader(self.ws.root / name).pages), 1)

    def test_no_pdf_exists_for_a_file_that_failed(self) -> None:
        pdfs = sorted(entry.name for entry in self.ws.root.glob("*.pdf"))
        self.assertEqual(pdfs, ["deck.pdf", "report.pdf"])
        self.assertEqual(self.ws.hidden_folders(), [])


# ---- round 2, acceptance A: between formats


def missing_markers(pdf: Path) -> list[str]:
    """The text markers that are not on page 1 of ``pdf``."""
    first = PdfReader(pdf).pages[0].extract_text()
    return [marker for marker in of.MANIFEST["markers"] if marker not in first]


class BetweenFormatsTests(unittest.TestCase):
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
    ws: Workspace
    results: dict[tuple[str, str], Result]
    pdf_result: Result
    targets: dict[tuple[str, str], Path]

    @classmethod
    def setUpClass(cls) -> None:
        cls.ws = Workspace()
        cls.addClassCleanup(cls.ws.close)
        cls.results = {}
        cls.targets = {}
        for number, (source, to) in enumerate(cls.PAIRS):
            folder = f"{number}-{Path(source).suffix[1:]}-to-{to}"
            of.copy_fixture(source, cls.ws.root / folder)
            cls.results[(source, to)] = cls.ws.run(str(Path(folder) / source), "--to", to)
            cls.targets[(source, to)] = Path(folder) / f"{Path(source).stem}.{to}"
        # Each result on to PDF, beside itself.
        cls.pdf_result = cls.ws.pdf(*(str(path) for path in cls.targets.values()))

    @classmethod
    def tearDownClass(cls) -> None:
        left = cls.ws.leftovers()
        if left:
            raise AssertionError(f"LibreOffice processes were left running: {left}")
        folders = cls.ws.new_profile_folders()
        if folders:
            raise AssertionError(f"profile folders were left behind: {folders}")

    def test_each_conversion_succeeds_with_a_line_that_ends_in_the_size_only(self) -> None:
        for (source, to), result in self.results.items():
            with self.subTest(source=source, to=to):
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertEqual(result.stderr, "")
                target = self.targets[(source, to)]
                (line, summary) = result.stdout.splitlines()
                self.assertEqual(summary, "1 converted")
                size = format_size((self.ws.root / target).stat().st_size)
                self.assertEqual(line, f"{Path(target).parent / source} -> {target} ({size})")

    def test_the_content_check_takes_each_result_for_a_document_of_the_right_family(self) -> None:
        family = {"docx": "word", "doc": "word", "odt": "word", "rtf": "word"}
        family |= {"pptx": "slides", "ppt": "slides", "odp": "slides"}
        for (source, to), target in self.targets.items():
            with self.subTest(source=source, to=to):
                self.assertEqual(office.check(self.ws.root / target), family[to])

    def test_each_result_has_the_extension_of_its_format_and_is_not_empty(self) -> None:
        for (source, to), target in self.targets.items():
            with self.subTest(source=source, to=to):
                path = self.ws.root / target
                self.assertEqual(path.suffix, f".{to}")
                self.assertGreater(path.stat().st_size, 100)

    def test_converting_each_result_on_to_pdf_gives_the_three_markers_on_page_1(self) -> None:
        self.assertEqual(self.pdf_result.exit_code, 0, self.pdf_result.output)
        self.assertEqual(self.pdf_result.stderr, "")
        for (source, to), target in self.targets.items():
            with self.subTest(source=source, to=to):
                pdf = self.ws.root / target.with_suffix(".pdf")
                self.assertEqual(missing_markers(pdf), [])

    def test_the_sources_are_unchanged(self) -> None:
        for number, (source, to) in enumerate(self.PAIRS):
            folder = f"{number}-{Path(source).suffix[1:]}-to-{to}"
            with self.subTest(source=source, to=to):
                self.assertEqual(
                    (self.ws.root / folder / source).read_bytes(),
                    of.fixture_path(source).read_bytes(),
                )

    def test_libreoffice_was_started_once_per_file_and_a_pdf_run_per_result(self) -> None:
        started = self.ws.started_for()
        self.assertEqual(len(started), 2 * len(self.PAIRS))
        self.assertEqual(started[: len(self.PAIRS)], [source for source, _ in self.PAIRS])


# ---- round 2, acceptance B: across families, LibreOffice never started


class AcrossFamiliesTests(RealCase):
    def test_the_refusals_are_lines_and_libreoffice_is_not_started(self) -> None:
        self.ws.copy("deck.pptx")
        self.ws.copy("report.docx")
        self.ws.copy("deck.pptx", "x.docx")
        cases = (
            (["deck.pptx", "--to", "docx"], "deck.pptx", "a presentation cannot be saved as docx"),
            (
                ["report.docx", "--to", "pptx"],
                "report.docx",
                "a text document cannot be saved as pptx",
            ),
            (["x.docx", "--to", "odt"], "x.docx", "a presentation cannot be saved as odt"),
        )
        for args, source, message in cases:
            with self.subTest(args=args):
                result = self.ws.run(*args)
                self.assertEqual(result.exit_code, 1, result.output)
                self.assertEqual(result.stderr.splitlines(), [f"fail {source}: {message}"])
                self.assertEqual(result.stdout.splitlines(), ["1 failed"])
        self.assertEqual(self.ws.starts(), [], "LibreOffice was started")
        self.assertEqual(self.ws.names(), ["deck.pptx", "report.docx", "x.docx"])

    def test_the_other_files_of_the_run_still_convert(self) -> None:
        self.ws.copy("deck.pptx")
        self.ws.copy("report.doc")
        result = self.ws.run("report.doc", "deck.pptx", "--to", "odt")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(
            result.stderr.splitlines(), ["fail deck.pptx: a presentation cannot be saved as odt"]
        )
        self.assertEqual(self.ws.started_for(), ["report.doc"])
        self.assertEqual(office.check(self.ws.root / "report.odt"), "word")


# ---- round 2, acceptance D and rule 4: scans, and a file already in the format


class ScanAndSameFormatTests(RealCase):
    def every_fixture(self) -> None:
        for path in sorted(of.DATA.iterdir()):
            of.copy_fixture(path.name, self.ws.root / "all")
        of.copy_fixture("deck.ppt", self.ws.root / "all", "deck.pps")

    def test_a_scan_to_docx_over_every_fixture_converts_the_three_word_files(self) -> None:
        self.every_fixture()
        result = self.ws.run("-d", "all", "--to", "docx", "--outdir", "out")
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 4, result.output)
        for line, (source, target) in zip(
            lines,
            (
                ("letter.odt", "letter.docx"),
                ("report.doc", "report.docx"),
                ("report.rtf", "report-2.docx"),
            ),
        ):
            self.assertRegex(
                line,
                rf"^{re.escape(str(Path('all') / source))} -> {re.escape(str(Path('out') / target))} \(\S+ k?B\)$",
            )
        self.assertEqual(lines[-1], "3 converted, 1 failed")
        # renamed.doc is picked by its name and refused by what is in it.
        self.assertEqual(
            result.stderr.splitlines(),
            [f"fail {Path('all') / 'renamed.doc'}: {of.NOT_DOCUMENT}"],
        )
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(self.ws.started_for(), ["letter.odt", "report.doc", "report.rtf"])
        for name in ("letter.docx", "report.docx", "report-2.docx"):
            with self.subTest(name=name):
                self.assertEqual(office.check(self.ws.root / "out" / name), "word")

    def test_a_scan_to_pptx_converts_the_four_slide_files(self) -> None:
        self.every_fixture()
        result = self.ws.run("-d", "all", "--to", "pptx", "--outdir", "out")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines()[-1], "4 converted")
        self.assertEqual(self.ws.started_for(), ["deck.odp", "deck.pps", "deck.ppsx", "deck.ppt"])
        for name in ("deck.pptx", "deck-2.pptx", "deck-3.pptx", "deck-4.pptx"):
            with self.subTest(name=name):
                self.assertEqual(office.check(self.ws.root / "out" / name), "slides")

    def test_a_file_beside_itself_is_skipped_and_with_an_outdir_it_is_written_again(self) -> None:
        self.ws.copy("report.docx")
        before = (self.ws.root / "report.docx").read_bytes()
        result = self.ws.run("report.docx", "--to", "docx")
        self.assertEqual(result.stderr.splitlines(), ["skip report.docx: source is the target"])
        self.assertEqual(result.stdout.splitlines(), ["1 skipped"])
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.ws.starts(), [])
        self.assertEqual((self.ws.root / "report.docx").read_bytes(), before)

        result = self.ws.run("report.docx", "--to", "docx", "--outdir", "again")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.ws.started_for(), ["report.docx"])
        self.assertEqual(office.check(self.ws.root / "again" / "report.docx"), "word")
        self.assertEqual((self.ws.root / "report.docx").read_bytes(), before)


# ---- acceptance 7: PDF/A


class PdfaTests(RealCase):
    def test_a_word_document_declares_pdf_a_2b(self) -> None:
        self.ws.copy("report.docx")
        result = self.ws.pdf("report.docx", "--pdfa")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(xmp_pdfa(self.ws.root / "report.pdf"), ("2", "B"))

    def test_a_presentation_declares_pdf_a_2b(self) -> None:
        self.ws.copy("deck.pptx")
        result = self.ws.pdf("deck.pptx", "--pdfa")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(xmp_pdfa(self.ws.root / "deck.pdf"), ("2", "B"))

    def test_without_pdfa_the_pdf_does_not_claim_it(self) -> None:
        self.ws.copy("report.docx")
        self.ws.copy("deck.pptx")
        result = self.ws.pdf("report.docx", "deck.pptx")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(xmp_pdfa(self.ws.root / "report.pdf"), (None, None))
        self.assertEqual(xmp_pdfa(self.ws.root / "deck.pdf"), (None, None))


# ---- acceptance 5: the deadline and Ctrl+C


class StopTests(RealCase):
    """Stopping a conversion that is under way.

    The document is one LibreOffice needs many seconds for (``of.slow_rtf``),
    so the conversion cannot end by itself before it is stopped, however fast
    the machine: with a small document it did, on a fast CI runner, and the
    Ctrl+C had nothing left to stop.
    """

    grace = 0.4

    def slow(self) -> None:
        (self.ws.root / "slow.rtf").write_bytes(of.slow_rtf())

    def test_the_deadline_stops_libreoffice_and_leaves_no_file_and_no_process(self) -> None:
        self.slow()
        old = self.ws.root / "slow.pdf"
        old.write_bytes(b"OLD")
        result = self.ws.pdf("slow.rtf", "--overwrite", timeout=0.3)
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(result.stderr.splitlines(), ["fail slow.rtf: took longer than 0.3 s"])
        self.assertEqual(result.stdout.splitlines(), ["1 failed"])
        self.assertEqual(old.read_bytes(), b"OLD")
        self.assertEqual(self.ws.names(), ["slow.pdf", "slow.rtf"])
        self.assertEqual(self.ws.started_for(), ["slow.rtf"])
        self.assertFalse(profile_path(self.ws.profiles()[0]).exists())

    def test_the_deadline_with_no_earlier_pdf_leaves_nothing_at_the_target(self) -> None:
        self.slow()
        result = self.ws.pdf("slow.rtf", timeout=0.3)
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(self.ws.names(), ["slow.rtf"])

    @unittest.skipIf(os.name == "nt", "sends SIGINT to this process")
    def test_ctrl_c_stops_libreoffice_and_leaves_no_file_and_no_process(self) -> None:
        self.slow()
        old = self.ws.root / "slow.pdf"
        old.write_bytes(b"OLD")
        first_seen: list[float] = []

        def running() -> bool:
            # The spy has logged its start; give LibreOffice itself a moment to be up.
            if not self.ws.starts():
                return False
            if not first_seen:
                first_seen.append(time.monotonic())
            return time.monotonic() - first_seen[0] > 0.4

        outcome = None
        try:
            with of.interrupt_when(running) as sent:
                outcome = self.ws.pdf("slow.rtf", "--overwrite")
        except KeyboardInterrupt:
            pass
        self.assertTrue(sent.is_set(), "the run ended before Ctrl+C could be sent")
        if outcome is not None:
            self.assertNotEqual(outcome.exit_code, 0, outcome.output)
        self.assertEqual(old.read_bytes(), b"OLD")
        self.assertEqual(self.ws.names(), ["slow.pdf", "slow.rtf"])
        self.assertEqual(self.ws.hidden_folders(), [])


# ---- acceptance 4: a LibreOffice the user already has open


@unittest.skipUnless(
    sys.platform.startswith("linux"), "the default profile folder is checked on Linux"
)
class OpenInstanceTests(RealCase):
    def snapshot(self, folder: Path) -> list[str]:
        return sorted(
            str(path.relative_to(folder)).replace("\\", "/") for path in folder.rglob("*")
        )

    def wait_for_profile(self, folder: Path, instance: subprocess.Popen) -> None:
        """Until the profile folder exists and its file list has stopped growing."""
        deadline = time.monotonic() + 60
        last: list[str] | None = None
        while time.monotonic() < deadline:
            self.assertIsNone(instance.poll(), "the long-lived LibreOffice exited early")
            now = self.snapshot(folder) if folder.exists() else []
            ready = (folder / "4" / "user" / "registrymodifications.xcu").exists()
            if ready and now == last:
                return
            last = now
            time.sleep(1.0)
        self.fail(f"LibreOffice did not create its profile in {folder}")

    def test_a_conversion_succeeds_and_leaves_the_users_profile_alone(self) -> None:
        self.assertNotEqual(self.ws.env["HOME"], str(Path.home()), "the real home is not isolated")
        profile = self.ws.home / ".config" / "libreoffice"
        self.assertFalse(profile.exists())
        instance = subprocess.Popen(
            [*TOOL.command, "--headless", "--norestore", "--nologo"],
            env=self.ws.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.addCleanup(self.stop_instance, instance)
        self.wait_for_profile(profile, instance)
        before = self.snapshot(profile)
        self.assertGreater(len(before), 10, "the open LibreOffice made no profile")

        self.ws.copy("report.docx")
        result = self.ws.pdf("report.docx")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stderr, "")
        self.assertRegex(result.stdout, r"report\.docx -> report\.pdf \(3 pages, ")
        self.assertEqual(len(PdfReader(self.ws.root / "report.pdf").pages), 3)
        self.assertEqual(self.ws.started_for(), ["report.docx"])
        # Still the same running instance, and its profile folder is as it was.
        self.assertIsNone(instance.poll(), "the open LibreOffice was stopped by the conversion")
        self.assertEqual(self.snapshot(profile), before)

    def stop_instance(self, instance: subprocess.Popen) -> None:
        try:
            os.killpg(instance.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        instance.wait(timeout=10)
        deadline = time.monotonic() + 10
        group_gone = False
        while time.monotonic() < deadline:
            try:
                os.killpg(instance.pid, 0)
            except ProcessLookupError:
                group_gone = True
                break
            time.sleep(0.1)
        self.assertTrue(group_gone, "the long-lived LibreOffice is still running")


if __name__ == "__main__":
    unittest.main()
