"""Start-up checks for the doc group: nothing that reads Office files or runs LibreOffice loads early.

Help screens and usage errors must not import the content check (``core.office``), the
LibreOffice runner (``core.soffice``) or a PDF library; the root listing must not even
import the group's module.
"""

from __future__ import annotations

import importlib
import re
import sys
import unittest

import click

from tests import test_startup as startup

PDF_LIBRARIES = ["pypdf", "pypdfium2", "PIL"]
OFFICE_CORE = ["jzr_tools.core.office", "jzr_tools.core.soffice"]
GROUP_HELP = "Convert Word, PowerPoint and OpenDocument files."


def load_cli():  # noqa: ANN201
    sys.path.insert(0, str(startup.SRC_PATH))
    try:
        return importlib.import_module("jzr_tools.cli")
    finally:
        sys.path.remove(str(startup.SRC_PATH))


class DocRegistryTests(unittest.TestCase):
    def test_the_registry_text_equals_the_groups_own_short_help(self) -> None:
        cli = load_cli()
        import_path, help_text = cli.app.lazy_commands["doc"]
        self.assertEqual(import_path, "jzr_tools.commands.doc:app")
        self.assertEqual(help_text, GROUP_HELP)
        command = cli.app.get_command(click.Context(cli.app), "doc")
        self.assertIsInstance(command, click.Group)
        self.assertEqual(command.get_short_help_str(limit=300), help_text)

    def test_the_group_has_one_command_convert(self) -> None:
        cli = load_cli()
        group = cli.app.get_command(click.Context(cli.app), "doc")
        self.assertEqual(group.list_commands(click.Context(group)), ["convert"])


class DocStartupTests(startup._ObservedTestCase):
    def test_the_root_help_lists_doc_without_loading_its_code(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(obs.stdout, rf"(?m)^  doc\s+{re.escape(GROUP_HELP)}")
        self.assert_not_loaded(obs, PDF_LIBRARIES + OFFICE_CORE + ["jzr_tools.commands.doc"])

    def test_the_group_help_lists_convert_and_loads_no_office_code_or_pdf_library(self) -> None:
        obs = self.run_cli("doc", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertEqual(listed, ["convert"])
        self.assert_not_loaded(obs, PDF_LIBRARIES + OFFICE_CORE)

    def test_the_command_help_loads_no_office_code_or_pdf_library(self) -> None:
        obs = self.run_cli("doc", "convert", "-h")
        self.assert_ok(obs)
        self.assertIn("--to", obs.stdout)
        self.assert_not_loaded(obs, PDF_LIBRARIES + OFFICE_CORE)

    def test_usage_errors_load_no_office_code_or_pdf_library(self) -> None:
        for args in (
            ["a.docx"],
            [],
            ["--to", "xlsx", "a.docx"],
            ["a.docx", "-o", "result.txt"],
            ["a.docx", "--to", "docx", "-o", "result.pdf"],
            ["a.docx", "-o", "one.pdf", "--outdir", "out"],
            ["a.docx", "b.docx", "-o", "one.pdf"],
            ["a.docx", "--to", "docx", "--pdfa"],
            ["a.docx", "--to", "pdf", "-r"],
            ["--to", "pdf", "-p", "("],
            ["--bogus"],
        ):
            with self.subTest(args=args):
                obs = self.run_cli("doc", "convert", *args)
                self.assertEqual(obs.exit_code, "2", obs.describe())
                self.assertNotIn("No such command", obs.stderr + obs.stdout)
                self.assert_not_loaded(obs, PDF_LIBRARIES + OFFICE_CORE)

    def test_nothing_to_convert_loads_no_office_runner_or_pdf_library(self) -> None:
        # The sources are looked for first; LibreOffice is looked for after that.
        obs = self.run_cli("doc", "convert", "--to", "pdf", "-p", "^no-such-file-name$")
        self.assertEqual(obs.exit_code, "1", obs.describe())
        self.assertIn("No matching files.", obs.stderr)
        self.assert_not_loaded(obs, PDF_LIBRARIES + ["jzr_tools.core.soffice"])


if __name__ == "__main__":
    unittest.main()
