"""A one-file PDF command that writes nothing exits 1; batch commands keep exiting 0.

``pdf merge``, ``pdf organize`` and ``pdf from-images`` make one file. When they
skip it (the target exists without --overwrite, or the target is a source) the
run did not produce what was asked, so it exits 1. The printed lines stay as
they were. A dry run predicts the real run. The MCP tools for the three
commands report the skip as an error result. Commands over many sources or
targets still exit 0 on skips, so a re-run over a folder stays idempotent.

Spec: docs/features/release-0.5-fixes/spec.md, fix 1.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
import tempfile
import unittest

from click.testing import CliRunner

from jzr_tools.cli import app
from jzr_tools.commands import _mcp_tools as mcp_tools
from tests import image_pdf_fixtures as ipf
from tests import pdf_fixtures as fx

runner = CliRunner()

OLD = b"old content"
EXISTS = "target exists (use --overwrite)"
SAME = "source is the target"


def jzr(*args: str):  # noqa: ANN201
    return runner.invoke(app, list(args))


class FolderCase(unittest.TestCase):
    def setUp(self) -> None:
        self._folder = tempfile.TemporaryDirectory(prefix="jzr-pdf-one-output-")
        self.addCleanup(self._folder.cleanup)
        self.root = Path(self._folder.name).resolve()
        previous = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)

    def put(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def tree(self) -> list[str]:
        return sorted(
            str(path.relative_to(self.root)).replace("\\", "/")
            for path in self.root.rglob("*")
            if path.is_file()
        )

    def assertSkipped(self, result, line: str) -> None:  # noqa: ANN001
        """Exit 1, exactly the one skip line on stderr, ``1 skipped`` alone on stdout."""
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(result.stderr.splitlines(), [line])
        self.assertEqual(result.stdout.splitlines(), ["1 skipped"])


COMMANDS = ("merge", "organize", "from-images")
SUMMARY_WORD = {"merge": "merged", "organize": "organized", "from-images": "combined"}


class OneOutputCase(FolderCase):
    """The three commands, driven by one set of scenarios."""

    def args_for(self, command: str, target: str) -> list[str]:
        """Put the sources of ``command`` in the folder; return its arguments for ``target``."""
        if command == "merge":
            self.put("a.pdf", fx.marked(2))
            self.put("b.pdf", fx.marked(3))
            return ["pdf", "merge", "a.pdf", "b.pdf", "-o", target]
        if command == "organize":
            self.put("a.pdf", fx.marked(3))
            return ["pdf", "organize", "a.pdf", "--delete", "1", "-o", target]
        self.put("a.jpg", ipf.solid_jpeg())
        self.put("b.png", ipf.rgb_png())
        return ["pdf", "from-images", "a.jpg", "b.png", "-o", target]

    def source_target_args(self, command: str) -> tuple[list[str], Path]:
        """Arguments whose output is one of their own sources, and that source."""
        if command == "from-images":
            self.put("b.png", ipf.rgb_png())
            source = self.put("pic.pdf", ipf.solid_jpeg())  # a picture with a .pdf name
            return ["pdf", "from-images", "pic.pdf", "b.png", "-o", "pic.pdf"], source
        args = self.args_for(command, "a.pdf")
        return args, self.root / "a.pdf"

    @contextlib.contextmanager
    def fresh(self, command: str):  # noqa: ANN201
        """A subtest in an empty working folder, so one command cannot leave files for the next."""
        with (
            self.subTest(command=command),
            tempfile.TemporaryDirectory(prefix="jzr-pdf-one-output-") as folder,
        ):
            previous = os.getcwd()
            self.root = Path(folder).resolve()
            os.chdir(self.root)
            try:
                yield
            finally:
                os.chdir(previous)


class ExistingTargetTests(OneOutputCase):
    def test_an_existing_target_exits_1_with_the_same_lines_and_is_not_touched(
        self,
    ) -> None:
        for command in COMMANDS:
            with self.fresh(command):
                args = self.args_for(command, "out.pdf")
                target = self.put("out.pdf", OLD)
                before = self.tree()

                result = jzr(*args)

                self.assertSkipped(result, f"skip out.pdf: {EXISTS}")
                self.assertEqual(target.read_bytes(), OLD)
                self.assertEqual(self.tree(), before)

    def test_the_default_target_of_merge_and_organize_is_skipped_with_exit_1_too(
        self,
    ) -> None:
        self.put("a.pdf", fx.marked(3))
        self.put("b.pdf", fx.marked(1))
        self.put("a_merged.pdf", OLD)
        self.put("a_organized.pdf", OLD)

        merged = jzr("pdf", "merge", "a.pdf", "b.pdf")
        organized = jzr("pdf", "organize", "a.pdf", "--delete", "1")

        self.assertSkipped(merged, f"skip a_merged.pdf: {EXISTS}")
        self.assertSkipped(organized, f"skip a_organized.pdf: {EXISTS}")
        self.assertEqual((self.root / "a_merged.pdf").read_bytes(), OLD)
        self.assertEqual((self.root / "a_organized.pdf").read_bytes(), OLD)

    def test_the_default_target_of_from_images_is_skipped_with_exit_1_too(self) -> None:
        self.put("a.jpg", ipf.solid_jpeg())
        self.put("a_combined.pdf", OLD)

        result = jzr("pdf", "from-images", "a.jpg")

        self.assertSkipped(result, f"skip a_combined.pdf: {EXISTS}")
        self.assertEqual((self.root / "a_combined.pdf").read_bytes(), OLD)

    def test_overwrite_replaces_an_existing_target_and_exits_0(self) -> None:
        for command in COMMANDS:
            with self.fresh(command):
                args = self.args_for(command, "out.pdf")
                self.put("out.pdf", OLD)

                result = jzr(*args, "--overwrite")

                self.assertEqual(result.exit_code, 0, result.output)
                self.assertTrue(
                    (self.root / "out.pdf").read_bytes().startswith(b"%PDF")
                )
                self.assertEqual(
                    result.stdout.splitlines()[-1], f"1 {SUMMARY_WORD[command]}"
                )

    def test_a_target_that_does_not_exist_is_written_with_exit_0(self) -> None:
        # Control for the tests above: the same arguments succeed when nothing is in the way.
        for command in COMMANDS:
            with self.fresh(command):
                args = self.args_for(command, "out.pdf")

                result = jzr(*args)

                self.assertEqual(result.exit_code, 0, result.output)
                self.assertTrue((self.root / "out.pdf").is_file())


class SourceIsTargetTests(OneOutputCase):
    def test_a_target_that_is_a_source_exits_1_and_the_source_is_unchanged(
        self,
    ) -> None:
        for command in COMMANDS:
            with self.fresh(command):
                args, source = self.source_target_args(command)
                before = source.read_bytes()
                tree = self.tree()

                result = jzr(*args)

                self.assertSkipped(result, f"skip {source.name}: {SAME}")
                self.assertEqual(source.read_bytes(), before)
                self.assertEqual(self.tree(), tree)

    def test_overwrite_does_not_make_a_source_replaceable_and_still_exits_1(
        self,
    ) -> None:
        for command in COMMANDS:
            with self.fresh(command):
                args, source = self.source_target_args(command)
                before = source.read_bytes()

                result = jzr(*args, "--overwrite")

                self.assertSkipped(result, f"skip {source.name}: {SAME}")
                self.assertEqual(source.read_bytes(), before)


class DryRunTests(OneOutputCase):
    def test_a_dry_run_that_would_skip_exits_1_with_the_skip_line_and_writes_nothing(
        self,
    ) -> None:
        for command in COMMANDS:
            with self.fresh(command):
                args = self.args_for(command, "out.pdf")
                target = self.put("out.pdf", OLD)
                tree = self.tree()

                result = jzr(*args, "--dry-run")

                self.assertSkipped(result, f"skip out.pdf: {EXISTS}")
                self.assertNotIn("planned", result.stdout)
                self.assertEqual(target.read_bytes(), OLD)
                self.assertEqual(self.tree(), tree)

    def test_a_dry_run_over_a_source_target_exits_1(self) -> None:
        for command in COMMANDS:
            with self.fresh(command):
                args, source = self.source_target_args(command)
                before = source.read_bytes()

                result = jzr(*args, "--dry-run")

                self.assertSkipped(result, f"skip {source.name}: {SAME}")
                self.assertEqual(source.read_bytes(), before)

    def test_a_dry_run_that_would_write_exits_0_and_plans_one(self) -> None:
        for command in COMMANDS:
            with self.fresh(command):
                args = self.args_for(command, "out.pdf")
                tree = self.tree()

                result = jzr(*args, "--dry-run")

                self.assertEqual(result.exit_code, 0, result.output)
                self.assertEqual(result.stdout.splitlines()[-1], "1 planned")
                self.assertEqual(result.stderr, "")
                self.assertEqual(self.tree(), tree)

    def test_a_dry_run_with_overwrite_over_an_existing_target_exits_0(self) -> None:
        for command in COMMANDS:
            with self.fresh(command):
                args = self.args_for(command, "out.pdf")
                target = self.put("out.pdf", OLD)

                result = jzr(*args, "--dry-run", "--overwrite")

                self.assertEqual(result.exit_code, 0, result.output)
                self.assertEqual(result.stdout.splitlines()[-1], "1 planned")
                self.assertEqual(target.read_bytes(), OLD)


class BatchCommandsKeepExitZeroTests(FolderCase):
    """Many sources or many targets: skipping is routine, so a re-run stays exit 0."""

    def test_image_convert_over_a_folder_whose_targets_all_exist(self) -> None:
        self.put("a.png", ipf.rgb_png())
        self.put("b.png", ipf.rgb_png(seed=9))
        self.put("a.jpg", OLD)
        self.put("b.jpg", OLD)

        result = jzr("image", "convert", "--to", "jpg", "-d", ".", "-p", r"\.png$")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            sorted(result.stderr.splitlines()),
            [
                f"skip a.png: {EXISTS}",
                f"skip b.png: {EXISTS}",
            ],
        )
        self.assertEqual(result.stdout.splitlines(), ["2 skipped"])
        self.assertEqual((self.root / "a.jpg").read_bytes(), OLD)

    def test_image_convert_of_one_source_with_an_existing_target(self) -> None:
        self.put("a.png", ipf.rgb_png())
        self.put("a.jpg", OLD)

        result = jzr("image", "convert", "a.png", "--to", "jpg")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stdout.splitlines(), ["1 skipped"])

    def test_pdf_compress_with_an_existing_target(self) -> None:
        self.put("a.pdf", fx.with_image(2))
        self.put("a_compressed.pdf", OLD)

        result = jzr("pdf", "compress", "a.pdf")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stderr.splitlines(), [f"skip a.pdf: {EXISTS}"])
        self.assertEqual(result.stdout.splitlines(), ["1 skipped"])
        self.assertEqual((self.root / "a_compressed.pdf").read_bytes(), OLD)

    def test_pdf_compress_over_a_folder_whose_targets_all_exist(self) -> None:
        self.put("a.pdf", fx.with_image(2))
        self.put("b.pdf", fx.with_image(1))
        self.put("a_compressed.pdf", OLD)
        self.put("b_compressed.pdf", OLD)

        result = jzr("pdf", "compress", "a.pdf", "b.pdf")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stdout.splitlines(), ["2 skipped"])

    def test_pdf_compress_with_a_source_target_still_exits_0(self) -> None:
        self.put("a.pdf", fx.with_image(2))

        result = jzr("pdf", "compress", "a.pdf", "-o", "a.pdf", "--overwrite")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stderr.splitlines(), [f"skip a.pdf: {SAME}"])

    def test_pdf_images_with_an_existing_target(self) -> None:
        self.put("drawn.pdf", ipf.red_quarter_pdf())
        self.put("drawn_page-001.png", OLD)

        result = jzr("pdf", "images", "drawn.pdf", "--dpi", "72", "--to", "png")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stdout.splitlines(), ["1 skipped"])
        self.assertEqual((self.root / "drawn_page-001.png").read_bytes(), OLD)


class McpToolTests(FolderCase):
    """The tools report a one-file skip as an error result, with the text of the run."""

    def call(self, name: str, arguments: dict[str, object]):  # noqa: ANN201
        return mcp_tools.call(name, arguments)

    def path(self, name: str) -> str:
        return str(self.root / name)

    def assertErrorSkip(self, result, line: str) -> None:  # noqa: ANN001
        self.assertTrue(result.is_error, result.text)
        self.assertIn(line, result.text)
        self.assertIn("1 skipped", result.text)
        self.assertIn("[exit code 1]", result.text)

    def test_merge_with_an_existing_output_is_an_error(self) -> None:
        self.put("a.pdf", fx.marked(2))
        self.put("b.pdf", fx.marked(3))
        target = self.put("out.pdf", OLD)

        result = self.call(
            "pdf_merge",
            {
                "files": [self.path("a.pdf"), self.path("b.pdf")],
                "output": self.path("out.pdf"),
            },
        )

        self.assertErrorSkip(result, f"skip {target}: {EXISTS}")
        self.assertEqual(target.read_bytes(), OLD)

    def test_merge_into_a_source_is_an_error(self) -> None:
        a = self.put("a.pdf", fx.marked(2))
        self.put("b.pdf", fx.marked(3))
        before = a.read_bytes()

        result = self.call(
            "pdf_merge",
            {
                "files": [self.path("a.pdf"), self.path("b.pdf")],
                "output": self.path("a.pdf"),
            },
        )

        self.assertErrorSkip(result, f"skip {a}: {SAME}")
        self.assertEqual(a.read_bytes(), before)

    def test_organize_with_an_existing_output_is_an_error(self) -> None:
        self.put("a.pdf", fx.marked(3))
        target = self.put("a_organized.pdf", OLD)

        result = self.call("pdf_organize", {"file": self.path("a.pdf"), "delete": "1"})

        self.assertErrorSkip(result, f"skip {target}: {EXISTS}")
        self.assertEqual(target.read_bytes(), OLD)

    def test_organize_into_its_source_is_an_error(self) -> None:
        a = self.put("a.pdf", fx.marked(3))
        before = a.read_bytes()

        result = self.call(
            "pdf_organize",
            {"file": self.path("a.pdf"), "delete": "1", "output": self.path("a.pdf")},
        )

        self.assertErrorSkip(result, f"skip {a}: {SAME}")
        self.assertEqual(a.read_bytes(), before)

    def test_from_images_with_an_existing_output_is_an_error(self) -> None:
        self.put("a.jpg", ipf.solid_jpeg())
        target = self.put("a_combined.pdf", OLD)

        result = self.call("pdf_from_images", {"pictures": [self.path("a.jpg")]})

        self.assertErrorSkip(result, f"skip {target}: {EXISTS}")
        self.assertEqual(target.read_bytes(), OLD)

    def test_from_images_into_one_of_its_pictures_is_an_error(self) -> None:
        pic = self.put("pic.pdf", ipf.solid_jpeg())
        self.put("b.png", ipf.rgb_png())
        before = pic.read_bytes()

        result = self.call(
            "pdf_from_images",
            {
                "pictures": [self.path("pic.pdf"), self.path("b.png")],
                "output": self.path("pic.pdf"),
            },
        )

        self.assertErrorSkip(result, f"skip {pic}: {SAME}")
        self.assertEqual(pic.read_bytes(), before)

    def test_a_dry_run_that_would_skip_is_an_error_and_one_that_would_write_is_not(
        self,
    ) -> None:
        self.put("a.pdf", fx.marked(2))
        self.put("b.pdf", fx.marked(3))
        files = [self.path("a.pdf"), self.path("b.pdf")]

        free = self.call(
            "pdf_merge",
            {"files": files, "output": self.path("out.pdf"), "dry_run": True},
        )
        self.put("out.pdf", OLD)
        taken = self.call(
            "pdf_merge",
            {"files": files, "output": self.path("out.pdf"), "dry_run": True},
        )

        self.assertFalse(free.is_error, free.text)
        self.assertIn("1 planned", free.text)
        self.assertErrorSkip(taken, f"skip {self.root / 'out.pdf'}: {EXISTS}")

    def test_a_write_that_succeeds_is_not_an_error(self) -> None:
        self.put("a.pdf", fx.marked(2))
        self.put("b.pdf", fx.marked(3))

        result = self.call(
            "pdf_merge",
            {
                "files": [self.path("a.pdf"), self.path("b.pdf")],
                "output": self.path("out.pdf"),
            },
        )

        self.assertFalse(result.is_error, result.text)
        self.assertTrue((self.root / "out.pdf").is_file())

    def test_a_batch_tool_that_skips_is_not_an_error(self) -> None:
        self.put("a.pdf", fx.with_image(2))
        self.put("a_compressed.pdf", OLD)

        result = self.call("pdf_compress", {"sources": [self.path("a.pdf")]})

        self.assertFalse(result.is_error, result.text)
        self.assertIn("1 skipped", result.text)


if __name__ == "__main__":
    unittest.main()
