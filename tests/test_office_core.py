"""Tests of ``jzr_tools.core.office``: which files are Word, PowerPoint or OpenDocument.

No LibreOffice and no subprocess. ``check`` is run on the committed documents in
``tests/data/office`` and on small containers built in code, in the order the
design gives for its rules: extension, ZIP, OLE2, RTF, anything else.
"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from jzr_tools.core import office
from tests import office_fixtures as of

NOT_OFFICE_FILE = "not a Word, PowerPoint or OpenDocument file"
SHEETS_REFUSED = "spreadsheets are not supported yet"
NOT_DOCUMENT = "not an Office document, or damaged"
PASSWORD = "password-protected; remove the password and try again"


class FolderCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzr-office-core-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()

    def put(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def fixture(self, name: str, as_name: str | None = None) -> Path:
        return of.copy_fixture(name, self.root, as_name)

    def assertChecks(self, path: Path, family: str) -> None:
        self.assertEqual(office.check(path), family, f"{path.name}")

    def assertRefused(self, path: Path, message: str) -> None:
        with self.assertRaises(office.OfficeError) as caught:
            office.check(path)
        self.assertEqual(str(caught.exception), message, f"{path.name}")


# ---- what the module promises about its names


class ConstantTests(unittest.TestCase):
    def test_the_extension_sets(self) -> None:
        self.assertEqual(office.WORD, frozenset({"docx", "doc", "odt", "rtf"}))
        self.assertEqual(office.SLIDES, frozenset({"pptx", "ppt", "odp", "ppsx", "pps"}))
        self.assertEqual(office.SHEETS, frozenset({"xlsx", "xls", "ods", "csv"}))
        self.assertEqual(office.ACCEPTED, office.WORD | office.SLIDES)

    def test_the_messages_are_the_ones_the_spec_words(self) -> None:
        self.assertEqual(office.NOT_OFFICE_FILE, NOT_OFFICE_FILE)
        self.assertEqual(office.SHEETS_REFUSED, SHEETS_REFUSED)
        self.assertEqual(office.NOT_DOCUMENT, NOT_DOCUMENT)
        self.assertEqual(office.PASSWORD, PASSWORD)

    def test_an_office_error_is_an_exception_whose_text_is_the_message(self) -> None:
        self.assertTrue(issubclass(office.OfficeError, Exception))
        self.assertEqual(str(office.OfficeError(PASSWORD)), PASSWORD)


# ---- family_of


class FamilyOfTests(unittest.TestCase):
    def test_every_accepted_extension_has_its_family(self) -> None:
        for extension in ("docx", "doc", "odt", "rtf"):
            with self.subTest(extension=extension):
                self.assertEqual(office.family_of(Path(f"a.{extension}")), "word")
        for extension in ("pptx", "ppt", "odp", "ppsx", "pps"):
            with self.subTest(extension=extension):
                self.assertEqual(office.family_of(Path(f"a.{extension}")), "slides")

    def test_spreadsheets_are_a_family_of_their_own(self) -> None:
        for extension in ("xlsx", "xls", "ods", "csv"):
            with self.subTest(extension=extension):
                self.assertEqual(office.family_of(Path(f"a.{extension}")), "sheet")

    def test_the_extension_is_read_in_any_case(self) -> None:
        self.assertEqual(office.family_of(Path("REPORT.DOCX")), "word")
        self.assertEqual(office.family_of(Path("Deck.PpTx")), "slides")
        self.assertEqual(office.family_of(Path("Sheet.XLSX")), "sheet")

    def test_other_extensions_have_no_family(self) -> None:
        for name in ("a.pdf", "a.txt", "a.docm", "a.pptm", "a.png", "a", "docx", "a.docx.bak"):
            with self.subTest(name=name):
                self.assertIsNone(office.family_of(Path(name)))

    def test_only_the_last_extension_counts_and_folders_are_ignored(self) -> None:
        self.assertEqual(office.family_of(Path("my.report.v2.docx")), "word")
        self.assertEqual(office.family_of(Path("some.docx") / "inner.txt"), None)
        self.assertEqual(office.family_of(Path("folder.pptx") / "inner.odt"), "word")

    def test_a_plain_string_path_is_accepted(self) -> None:
        self.assertEqual(office.family_of("deck.pptx"), "slides")  # type: ignore[arg-type]

    def test_the_file_is_not_opened(self) -> None:
        self.assertEqual(office.family_of(Path("/no/such/folder/report.docx")), "word")


# ---- check, step 1: the extension


class ExtensionStepTests(FolderCase):
    def test_a_spreadsheet_extension_is_refused_without_opening_the_file(self) -> None:
        # The files do not exist: a check that opened them would raise FileNotFoundError.
        for name in ("sheet.xlsx", "sheet.xls", "sheet.ods", "sheet.csv", "SHEET.XLSX"):
            with self.subTest(name=name):
                self.assertRefused(self.root / name, SHEETS_REFUSED)

    def test_another_extension_is_not_an_office_file_and_is_not_opened_either(self) -> None:
        for name in ("a.txt", "a.pdf", "a.png", "a.docm", "a.pptm", "a", "a.docx.bak"):
            with self.subTest(name=name):
                self.assertRefused(self.root / name, NOT_OFFICE_FILE)

    def test_the_extension_decides_before_the_bytes_do(self) -> None:
        # A perfectly good Word document, named .txt, is still not accepted by name.
        self.assertRefused(self.fixture("report.docx", "report.txt"), NOT_OFFICE_FILE)
        self.assertRefused(self.fixture("report.docx", "report.docm"), NOT_OFFICE_FILE)

    def test_a_real_spreadsheet_is_refused_by_extension(self) -> None:
        for name in ("sheet.xlsx", "sheet.xls", "sheet.ods", "sheet.csv"):
            with self.subTest(name=name):
                self.assertRefused(self.fixture(name), SHEETS_REFUSED)

    def test_a_missing_accepted_file_raises_the_operating_system_error(self) -> None:
        with self.assertRaises(OSError) as caught:
            office.check(self.root / "missing.docx")
        self.assertNotIsInstance(caught.exception, office.OfficeError)

    def test_a_folder_named_like_a_document_raises_the_operating_system_error(self) -> None:
        folder = self.root / "folder.docx"
        folder.mkdir()
        with self.assertRaises(OSError) as caught:
            office.check(folder)
        self.assertNotIsInstance(caught.exception, office.OfficeError)


# ---- check on the committed documents


class CommittedDocumentTests(FolderCase):
    def test_the_good_documents_say_which_export_to_use(self) -> None:
        expected = {
            "report.docx": "word",
            "report.doc": "word",
            "report.rtf": "word",
            "letter.odt": "word",
            "deck.pptx": "slides",
            "deck.ppt": "slides",
            "deck.odp": "slides",
            "deck.ppsx": "slides",
        }
        for name, family in expected.items():
            with self.subTest(name=name):
                self.assertChecks(self.fixture(name), family)

    def test_deck_ppt_under_the_name_deck_pps(self) -> None:
        self.assertChecks(self.fixture("deck.ppt", "deck.pps"), "slides")

    def test_an_encrypted_docx_is_password_protected(self) -> None:
        self.assertRefused(self.fixture("encrypted.docx"), PASSWORD)

    def test_an_encrypted_document_is_password_protected_whatever_it_is_named(self) -> None:
        for name in ("secret.doc", "secret.pptx", "secret.rtf", "secret.odt"):
            with self.subTest(name=name):
                self.assertRefused(self.fixture("encrypted.docx", name), PASSWORD)

    def test_a_picture_and_a_text_file_with_a_document_name_are_not_documents(self) -> None:
        self.assertRefused(self.fixture("renamed.docx"), NOT_DOCUMENT)
        self.assertRefused(self.fixture("renamed.doc"), NOT_DOCUMENT)

    def test_a_workbook_renamed_to_a_document_is_refused_as_a_spreadsheet(self) -> None:
        self.assertRefused(self.fixture("sheet.xlsx", "sheet.docx"), SHEETS_REFUSED)
        self.assertRefused(self.fixture("sheet.xls", "sheet.doc"), SHEETS_REFUSED)
        self.assertRefused(self.fixture("sheet.xlsx", "sheet.pptx"), SHEETS_REFUSED)
        self.assertRefused(self.fixture("sheet.xls", "sheet.ppt"), SHEETS_REFUSED)
        self.assertRefused(self.fixture("sheet.ods", "sheet.odt"), SHEETS_REFUSED)
        self.assertRefused(self.fixture("sheet.ods", "sheet.odp"), SHEETS_REFUSED)

    def test_a_zip_with_garbage_after_its_signature_is_left_to_libreoffice(self) -> None:
        # damaged.docx passes the content check, as on the website; LibreOffice fails on it.
        self.assertChecks(self.fixture("damaged.docx"), "word")

    def test_a_damaged_zip_goes_by_its_extension(self) -> None:
        damaged = of.fixture_path("damaged.docx").read_bytes()
        for name, family in (
            ("a.docx", "word"),
            ("a.odt", "word"),
            ("a.rtf", "word"),
            ("a.pptx", "slides"),
            ("a.odp", "slides"),
            ("a.ppsx", "slides"),
        ):
            with self.subTest(name=name):
                self.assertChecks(self.put(name, damaged), family)

    def test_the_container_decides_not_the_extension(self) -> None:
        cases = (
            ("report.rtf", "x.doc", "word"),
            ("report.rtf", "x.docx", "word"),
            ("report.rtf", "x.pptx", "word"),
            ("deck.pptx", "x.docx", "slides"),
            ("deck.ppt", "x.doc", "slides"),
            ("deck.odp", "x.odt", "slides"),
            ("report.docx", "x.pptx", "word"),
            ("report.doc", "x.pptx", "word"),
            ("report.doc", "x.docx", "word"),
            ("letter.odt", "x.pptx", "word"),
            ("letter.odt", "x.docx", "word"),
        )
        for name, as_name, family in cases:
            with self.subTest(file=name, named=as_name):
                self.assertChecks(self.fixture(name, as_name), family)

    def test_the_corpus_is_all_there_and_the_manifest_lists_the_convertible_files(self) -> None:
        convertible = set(of.MANIFEST["files"])
        self.assertEqual(
            convertible,
            {
                "report.docx",
                "report.doc",
                "report.rtf",
                "letter.odt",
                "deck.pptx",
                "deck.ppt",
                "deck.odp",
                "deck.ppsx",
            },
        )
        for name in (*convertible, "encrypted.docx", "renamed.docx", "renamed.doc"):
            self.assertTrue(of.fixture_path(name).is_file(), name)
        self.assertEqual(len(of.MANIFEST["markers"]), 3)


# ---- check, step 2: ZIP containers built in code


class ZipContainerTests(FolderCase):
    def test_a_zip_with_a_word_main_part(self) -> None:
        for content_type in (of.WORD_MAIN, of.WORD_TEMPLATE_MAIN, of.WORD_MACRO_MAIN):
            with self.subTest(content_type=content_type):
                self.assertChecks(self.put("a.docx", of.ooxml(content_type)), "word")

    def test_a_zip_with_a_presentation_main_part(self) -> None:
        for content_type in (of.SLIDES_MAIN, of.SLIDESHOW_MAIN, of.SLIDES_MACRO_MAIN):
            with self.subTest(content_type=content_type):
                data = of.ooxml(content_type, main_part="ppt/presentation.xml")
                self.assertChecks(self.put("a.pptx", data), "slides")

    def test_a_zip_whose_content_types_name_a_spreadsheet_is_refused(self) -> None:
        for content_type in (of.SHEET_MAIN, of.SHEET_MACRO_MAIN):
            with self.subTest(content_type=content_type):
                data = of.ooxml(content_type, main_part="xl/workbook.xml")
                self.assertRefused(self.put("a.docx", data), SHEETS_REFUSED)
                self.assertRefused(self.put("a.pptx", data), SHEETS_REFUSED)

    def test_the_main_part_is_found_by_content_type_not_by_path(self) -> None:
        # Some producers call the main part word/document2.xml; there is no word/document.xml.
        data = of.ooxml(of.WORD_MAIN, main_part="word/document2.xml")
        self.assertChecks(self.put("a.docx", data), "word")
        data = of.ooxml(of.SLIDES_MAIN, main_part="ppt/presentation2.xml")
        self.assertChecks(self.put("a.pptx", data), "slides")

    def test_a_workbook_part_at_the_usual_path_is_not_a_document_without_its_content_type(
        self,
    ) -> None:
        data = of.zip_of({"xl/workbook.xml": "<workbook/>", "word/document.xml": "<document/>"})
        self.assertRefused(self.put("a.docx", data), NOT_DOCUMENT)

    def test_an_embedded_workbook_does_not_make_a_word_document_a_spreadsheet(self) -> None:
        # A document with a chart or an embedded sheet also lists a spreadsheet type, but it is
        # not a main+xml one.
        data = of.ooxml(of.WORD_MAIN, other=[of.EMBEDDED_WORKBOOK, of.EMBEDDED_MACRO_WORKBOOK])
        self.assertChecks(self.put("a.docx", data), "word")

    def test_an_embedded_workbook_does_not_make_a_presentation_a_spreadsheet(self) -> None:
        data = of.ooxml(
            of.SLIDES_MAIN, other=[of.EMBEDDED_WORKBOOK], main_part="ppt/presentation.xml"
        )
        self.assertChecks(self.put("a.pptx", data), "slides")

    def test_a_zip_with_only_an_unrelated_main_part_is_not_a_document(self) -> None:
        data = of.ooxml(of.VISIO_MAIN, main_part="visio/document.xml")
        self.assertRefused(self.put("a.docx", data), NOT_DOCUMENT)

    def test_a_zip_with_neither_content_types_nor_mimetype_is_not_a_document(self) -> None:
        data = of.zip_of({"readme.txt": "hello", "data/x.bin": b"\x00\x01"})
        for name in ("a.docx", "a.pptx", "a.odt", "a.doc"):
            with self.subTest(name=name):
                self.assertRefused(self.put(name, data), NOT_DOCUMENT)

    def test_an_empty_zip_is_not_a_document(self) -> None:
        self.assertRefused(self.put("a.docx", of.zip_of({})), NOT_DOCUMENT)

    def test_the_opendocument_mimetype_gives_the_family(self) -> None:
        self.assertChecks(self.put("a.odt", of.odf(of.ODF_TEXT)), "word")
        self.assertChecks(self.put("a.odp", of.odf(of.ODF_PRESENTATION)), "slides")
        self.assertRefused(self.put("a.ods", of.odf(of.ODF_SPREADSHEET)), SHEETS_REFUSED)

    def test_the_opendocument_mimetype_decides_not_the_extension(self) -> None:
        self.assertChecks(self.put("a.docx", of.odf(of.ODF_TEXT)), "word")
        self.assertChecks(self.put("a.pptx", of.odf(of.ODF_TEXT)), "word")
        self.assertChecks(self.put("a.docx", of.odf(of.ODF_PRESENTATION)), "slides")
        self.assertRefused(self.put("a.docx", of.odf(of.ODF_SPREADSHEET)), SHEETS_REFUSED)
        self.assertRefused(self.put("a.odt", of.odf(of.ODF_SPREADSHEET)), SHEETS_REFUSED)

    def test_the_mimetype_is_matched_by_its_start(self) -> None:
        self.assertChecks(self.put("a.odt", of.odf(of.ODF_TEXT + "-template")), "word")
        self.assertChecks(self.put("a.odp", of.odf(of.ODF_PRESENTATION + "-template")), "slides")

    def test_an_opendocument_file_of_another_kind_is_not_a_document(self) -> None:
        self.assertRefused(self.put("a.odt", of.odf(of.ODF_GRAPHICS)), NOT_DOCUMENT)
        self.assertRefused(self.put("a.odt", of.odf("application/zip")), NOT_DOCUMENT)

    def test_an_opendocument_file_without_a_manifest_still_goes_by_its_mimetype(self) -> None:
        self.assertChecks(self.put("a.odt", of.odf(of.ODF_TEXT, manifest=False)), "word")

    def test_an_opendocument_manifest_with_encryption_data_is_password_protected(self) -> None:
        for mimetype in (of.ODF_TEXT, of.ODF_PRESENTATION, of.ODF_SPREADSHEET):
            with self.subTest(mimetype=mimetype):
                data = of.odf(mimetype, encrypted=True)
                self.assertRefused(self.put("a.odt", data), PASSWORD)
                self.assertRefused(self.put("a.odp", data), PASSWORD)

    def test_an_unencrypted_manifest_does_not_say_password(self) -> None:
        self.assertNotIn(b"encryption-data", of.odf(of.ODF_TEXT))
        self.assertChecks(self.put("a.odt", of.odf(of.ODF_TEXT)), "word")

    def test_a_zip_with_an_entry_encrypted_at_zip_level_is_password_protected(self) -> None:
        good = of.ooxml(of.WORD_MAIN)
        self.assertChecks(self.put("good.docx", good), "word")
        locked = of.with_encrypted_entry(good, "word/document.xml")
        self.assertRefused(self.put("locked.docx", locked), PASSWORD)
        locked_odf = of.with_encrypted_entry(of.odf(of.ODF_TEXT), "content.xml")
        self.assertRefused(self.put("locked.odt", locked_odf), PASSWORD)

    def test_a_signature_alone_is_a_zip_that_does_not_open(self) -> None:
        self.assertChecks(self.put("a.docx", b"PK\x03\x04"), "word")
        self.assertChecks(self.put("a.pptx", b"PK\x03\x04garbage" * 20), "slides")


# ---- check, steps 3 to 5: OLE2, RTF and anything else


class OleRtfAndOtherTests(FolderCase):
    def test_ole2_directory_names_give_the_family(self) -> None:
        cases = (
            (("WordDocument",), "word"),
            (("PowerPoint Document",), "slides"),
            (("1Table", "WordDocument"), "word"),
            (("Current User", "PowerPoint Document"), "slides"),
        )
        for names, family in cases:
            with self.subTest(names=names):
                # The extension says the opposite, so the directory is what decided.
                wrong = "x.ppt" if family == "word" else "x.doc"
                self.assertChecks(self.put(wrong, of.ole2(*names)), family)

    def test_a_workbook_deeper_than_the_root_folder_does_not_make_a_document_a_spreadsheet(
        self,
    ) -> None:
        # A Word document with an embedded spreadsheet has a Workbook stream inside a storage.
        embedded = of.ole2("WordDocument", nested=("Workbook",))
        self.assertChecks(self.put("a.doc", embedded), "word")
        self.assertChecks(self.put("a.ppt", embedded), "word")
        slides = of.ole2("PowerPoint Document", nested=("Workbook",))
        self.assertChecks(self.put("b.ppt", slides), "slides")
        self.assertChecks(self.put("b.doc", slides), "slides")

    def test_an_encryption_stream_deeper_than_the_root_folder_is_not_a_password(self) -> None:
        for nested in (("EncryptedPackage",), ("EncryptionInfo",)):
            with self.subTest(nested=nested):
                data = of.ole2("WordDocument", nested=nested)
                self.assertChecks(self.put("a.doc", data), "word")

    def test_a_workbook_only_below_the_root_folder_leaves_the_decision_to_the_extension(
        self,
    ) -> None:
        data = of.ole2("SummaryInformation", nested=("Workbook",))
        self.assertChecks(self.put("a.doc", data), "word")
        self.assertChecks(self.put("a.ppt", data), "slides")

    def test_the_nested_fixture_really_has_the_workbook_below_the_root(self) -> None:
        # Guards the test data: with the stream in the root, the file is a workbook.
        flat = of.ole2("SummaryInformation", "Workbook")
        self.assertRefused(self.put("a.doc", flat), SHEETS_REFUSED)

    def test_ole2_workbooks_are_refused_as_spreadsheets(self) -> None:
        for names in (("Workbook",), ("Book",), ("SummaryInformation", "Workbook")):
            with self.subTest(names=names):
                data = of.ole2(*names)
                self.assertRefused(self.put("a.doc", data), SHEETS_REFUSED)
                self.assertRefused(self.put("a.ppt", data), SHEETS_REFUSED)
                self.assertRefused(self.put("a.docx", data), SHEETS_REFUSED)

    def test_ole2_encryption_streams_mean_a_password(self) -> None:
        for names in (
            ("EncryptedPackage",),
            ("EncryptionInfo",),
            ("EncryptionInfo", "EncryptedPackage"),
        ):
            with self.subTest(names=names):
                data = of.ole2(*names)
                self.assertRefused(self.put("a.docx", data), PASSWORD)
                self.assertRefused(self.put("a.doc", data), PASSWORD)

    def test_a_directory_with_only_other_names_goes_by_the_extension(self) -> None:
        data = of.ole2("SummaryInformation")
        self.assertChecks(self.put("a.doc", data), "word")
        self.assertChecks(self.put("a.docx", data), "word")
        self.assertChecks(self.put("a.ppt", data), "slides")
        self.assertChecks(self.put("a.pps", data), "slides")

    def test_an_ole2_file_whose_directory_cannot_be_walked_goes_by_the_extension(self) -> None:
        data = of.OLE2_SIGNATURE + b"\x00" * 600
        self.assertChecks(self.put("a.doc", data), "word")
        self.assertChecks(self.put("a.ppt", data), "slides")
        short = of.OLE2_SIGNATURE
        self.assertChecks(self.put("b.doc", short), "word")
        self.assertChecks(self.put("b.ppt", short), "slides")

    def test_an_ole2_file_whose_directory_points_outside_the_file_goes_by_the_extension(
        self,
    ) -> None:
        good = bytearray(of.ole2("WordDocument"))
        good[48:52] = (0x7FFFFFF0).to_bytes(4, "little")  # first directory sector, far away
        self.assertChecks(self.put("a.doc", bytes(good)), "word")
        self.assertChecks(self.put("a.ppt", bytes(good)), "slides")

    def test_rtf_is_word_whatever_the_extension(self) -> None:
        for name in ("a.rtf", "a.doc", "a.docx", "a.odt", "a.pptx", "a.ppt"):
            with self.subTest(name=name):
                self.assertChecks(self.put(name, of.RTF), "word")

    def test_rtf_needs_its_first_five_bytes(self) -> None:
        self.assertChecks(self.put("a.rtf", b"{\\rtf"), "word")
        self.assertRefused(self.put("b.rtf", b"{\\rt"), NOT_DOCUMENT)
        self.assertRefused(self.put("c.rtf", b" {\\rtf1"), NOT_DOCUMENT)

    def test_an_empty_file_is_not_a_document(self) -> None:
        for name in ("a.docx", "a.doc", "a.rtf", "a.odt", "a.pptx", "a.ppt", "a.odp"):
            with self.subTest(name=name):
                self.assertRefused(self.put(name, b""), NOT_DOCUMENT)

    def test_a_picture_is_not_a_document(self) -> None:
        for name in ("a.docx", "a.doc", "a.pptx", "a.odt"):
            with self.subTest(name=name):
                self.assertRefused(self.put(name, of.ONE_PIXEL_PNG), NOT_DOCUMENT)

    def test_plain_text_and_other_bytes_are_not_documents(self) -> None:
        for name, data in (
            ("a.doc", b"Just plain text, named like a Word file.\n"),
            ("a.docx", b"<html><body>hi</body></html>"),
            ("a.pptx", b"%PDF-1.7\n"),
            ("a.odt", b"\xff\xfe\x00\x00" * 10),
            ("a.docx", b"P"),
            ("a.docx", b"PK\x03"),
            ("a.doc", of.OLE2_SIGNATURE[:7]),
        ):
            with self.subTest(name=name, data=data[:12]):
                self.assertRefused(self.put(name, data), NOT_DOCUMENT)

    def test_nothing_is_changed_by_a_check(self) -> None:
        paths = [
            self.fixture("report.docx"),
            self.fixture("encrypted.docx"),
            self.fixture("renamed.docx"),
            self.fixture("sheet.xls", "sheet.doc"),
        ]
        before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in paths]
        for path in paths:
            try:
                office.check(path)
            except office.OfficeError:
                pass
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns) for p in paths], before)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), sorted(p.name for p in paths))


# ---- formats and what can be written as what (round 2)

FORMATS = ("pdf", "docx", "doc", "odt", "rtf", "pptx", "ppt", "odp")
WORD_TARGETS = ("pdf", "docx", "doc", "odt", "rtf")
SLIDE_TARGETS = ("pdf", "pptx", "ppt", "odp")


class FormatTests(unittest.TestCase):
    def test_formats_are_the_choices_of_the_command_in_this_order(self) -> None:
        self.assertEqual(office.FORMATS, FORMATS)
        self.assertIsInstance(office.FORMATS, tuple)

    def test_targets_say_what_each_family_can_be_written_as(self) -> None:
        self.assertEqual(dict(office.TARGETS), {"word": WORD_TARGETS, "slides": SLIDE_TARGETS})

    def test_every_format_is_a_target_of_some_family_and_nothing_else_is(self) -> None:
        written = {fmt for formats in office.TARGETS.values() for fmt in formats}
        self.assertEqual(written, set(office.FORMATS))

    def test_a_scan_for_pdf_picks_every_accepted_extension(self) -> None:
        picked = office.scan_extensions("pdf")
        self.assertEqual(picked, office.ACCEPTED)
        self.assertIsInstance(picked, frozenset)

    def test_a_scan_for_a_word_format_picks_the_other_word_extensions_only(self) -> None:
        for to in ("docx", "doc", "odt", "rtf"):
            with self.subTest(to=to):
                self.assertEqual(office.scan_extensions(to), office.WORD - {to})
                self.assertIsInstance(office.scan_extensions(to), frozenset)
        self.assertEqual(office.scan_extensions("docx"), frozenset({"doc", "odt", "rtf"}))

    def test_a_scan_for_a_slides_format_picks_the_other_slides_extensions_only(self) -> None:
        for to in ("pptx", "ppt", "odp"):
            with self.subTest(to=to):
                self.assertEqual(office.scan_extensions(to), office.SLIDES - {to})
        self.assertEqual(office.scan_extensions("pptx"), frozenset({"ppt", "odp", "ppsx", "pps"}))
        # .ppsx and .pps are slide shows: they can become any slides format.
        for to in ("pptx", "ppt", "odp"):
            self.assertLessEqual({"ppsx", "pps"}, office.scan_extensions(to))

    def test_a_scan_never_picks_a_spreadsheet_or_the_target_itself(self) -> None:
        for to in FORMATS:
            with self.subTest(to=to):
                picked = office.scan_extensions(to)
                self.assertFalse(picked & office.SHEETS)
                self.assertNotIn(to, picked)


class CannotSaveTests(unittest.TestCase):
    def test_the_two_messages_as_the_spec_words_them(self) -> None:
        self.assertEqual(
            office.cannot_save("slides", "docx"), "a presentation cannot be saved as docx"
        )
        self.assertEqual(
            office.cannot_save("word", "pptx"), "a text document cannot be saved as pptx"
        )

    def test_every_pair_of_a_family_and_a_format(self) -> None:
        for family, allowed in (("word", WORD_TARGETS), ("slides", SLIDE_TARGETS)):
            for to in FORMATS:
                with self.subTest(family=family, to=to):
                    if to in allowed:
                        self.assertIsNone(office.cannot_save(family, to))
                    elif family == "word":
                        self.assertEqual(
                            office.cannot_save(family, to),
                            f"a text document cannot be saved as {to}",
                        )
                    else:
                        self.assertEqual(
                            office.cannot_save(family, to),
                            f"a presentation cannot be saved as {to}",
                        )

    def test_pdf_can_be_written_from_either_family(self) -> None:
        self.assertIsNone(office.cannot_save("word", "pdf"))
        self.assertIsNone(office.cannot_save("slides", "pdf"))


if __name__ == "__main__":
    unittest.main()
