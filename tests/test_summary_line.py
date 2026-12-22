"""The closing line of a batch command: counts only, no engine or group label.

Piped it reads ``2 converted, 1 failed``; on a terminal ``2 converted · 1 failed``.
Only an ImageMagick run of ``jzr image convert`` ends in ``(ImageMagick)``.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from click.testing import CliRunner

HERE = Path(__file__).resolve().parent
for folder in (HERE, HERE.parent):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from jzr_tools.cli import app  # noqa: E402
from tests import image_pdf_fixtures as ipf  # noqa: E402
from tests import pdf_fixtures as fx  # noqa: E402
import no_user_settings  # noqa: E402, F401

HAS_MAGICK = shutil.which("magick") is not None
COLOUR_VARIABLES = ("FORCE_COLOR", "NO_COLOR", "CLICOLOR", "CLICOLOR_FORCE", "JZR_PLAIN")
DIM = "\x1b[2m"


class SummaryLineCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="jzr-summary-")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        (self.work / "a.png").write_bytes(ipf.rgb_png())
        (self.work / "b.png").write_bytes(ipf.rgb_png(seed=9))
        (self.work / "bad.png").write_bytes(ipf.not_an_image())
        previous = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, previous)

    def run_jzr(self, args: list[str], **env: str):  # noqa: ANN201
        base = {key: value for key, value in os.environ.items() if key not in COLOUR_VARIABLES}
        with mock.patch.dict(os.environ, {**base, **env}, clear=True):
            result = CliRunner().invoke(app, args, prog_name="jzr")
        if result.exception is not None and not isinstance(result.exception, SystemExit):
            self.fail(f"crashed with {result.exception!r}")
        return result

    @staticmethod
    def last(result) -> str:  # noqa: ANN001
        return result.stdout.splitlines()[-1]


class PlainSummaryTests(SummaryLineCase):
    def test_a_mixed_run_ends_with_the_counts_alone_and_exits_one(self) -> None:
        result = self.run_jzr(["image", "convert", "a.png", "b.png", "bad.png", "--to", "jpg"])

        self.assertEqual(result.exit_code, 1)
        self.assertEqual(self.last(result), "2 converted, 1 failed")

    def test_a_clean_run_exits_zero(self) -> None:
        result = self.run_jzr(["image", "convert", "a.png", "b.png", "--to", "jpg"])

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.last(result), "2 converted")

    def test_a_dry_run_counts_planned_files(self) -> None:
        result = self.run_jzr(["image", "convert", "a.png", "b.png", "--to", "jpg", "--dry-run"])

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.last(result), "2 planned")

    def test_a_skipped_file_is_counted_in_sorted_order(self) -> None:
        self.run_jzr(["image", "convert", "a.png", "--to", "jpg"])

        result = self.run_jzr(["image", "convert", "a.png", "b.png", "--to", "jpg"])

        self.assertEqual(self.last(result), "1 converted, 1 skipped")

    def test_no_line_starts_with_an_engine_label(self) -> None:
        result = self.run_jzr(["image", "convert", "a.png", "b.png", "bad.png", "--to", "jpg"])

        for line in result.stdout.splitlines():
            for label in ("pillow:", "magick:", "ffmpeg:", "pdf:", "download:", "strip:"):
                self.assertFalse(line.startswith(label), line)

    def test_the_plain_switch_gives_the_same_line_when_colour_is_forced(self) -> None:
        result = self.run_jzr(
            ["image", "convert", "a.png", "bad.png", "--to", "jpg"], FORCE_COLOR="1", JZR_PLAIN="1"
        )

        self.assertEqual(self.last(result), "1 converted, 1 failed")
        self.assertNotIn("\x1b", result.stdout)

    def test_pillow_never_adds_a_suffix(self) -> None:
        result = self.run_jzr(
            ["image", "convert", "a.png", "--to", "jpg", "--backend", "pillow", "--dry-run"]
        )

        self.assertEqual(self.last(result), "1 planned")
        self.assertNotIn("ImageMagick", result.stdout)

    def test_a_pdf_merge_run(self) -> None:
        (self.work / "one.pdf").write_bytes(fx.marked(1))
        (self.work / "two.pdf").write_bytes(fx.marked(2))

        result = self.run_jzr(["pdf", "merge", "one.pdf", "two.pdf", "-o", "all.pdf"])

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.last(result), "1 merged")
        self.assertNotIn("pdf:", result.stdout)

    def test_a_pdf_from_images_run(self) -> None:
        result = self.run_jzr(["pdf", "from-images", "a.png", "b.png", "-o", "pics.pdf"])

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.last(result), "1 combined")
        self.assertNotIn("pdf:", result.stdout)

    def test_a_dry_run_of_a_pdf_command(self) -> None:
        (self.work / "one.pdf").write_bytes(fx.marked(1))
        (self.work / "two.pdf").write_bytes(fx.marked(2))

        result = self.run_jzr(["pdf", "merge", "one.pdf", "two.pdf", "-o", "all.pdf", "--dry-run"])

        self.assertEqual(self.last(result), "1 planned")

    def test_an_image_strip_run(self) -> None:
        result = self.run_jzr(["image", "strip", "a.png", "--dry-run"])

        self.assertEqual(result.exit_code, 0)
        self.assertRegex(self.last(result), r"^1 (planned|skipped)$")


class StyledSummaryTests(SummaryLineCase):
    def test_a_terminal_uses_the_dot_separator_and_no_label(self) -> None:
        result = self.run_jzr(
            ["image", "convert", "a.png", "b.png", "bad.png", "--to", "jpg"],
            FORCE_COLOR="1",
            NO_COLOR="1",
        )

        self.assertEqual(result.exit_code, 1)
        self.assertEqual(self.last(result), "2 converted · 1 failed")

    def test_a_styled_dry_run(self) -> None:
        result = self.run_jzr(
            ["image", "convert", "a.png", "b.png", "--to", "jpg", "--dry-run"],
            FORCE_COLOR="1",
            NO_COLOR="1",
        )

        self.assertEqual(self.last(result), "2 planned")

    def test_colour_adds_escape_codes_to_the_counts_only(self) -> None:
        args = ["image", "convert", "a.png", "bad.png", "--to", "jpg"]
        bare = self.run_jzr(args, FORCE_COLOR="1", NO_COLOR="1")
        (self.work / "a.jpg").unlink()
        coloured = self.run_jzr(args, FORCE_COLOR="1")

        self.assertEqual(self.last(bare), "1 converted · 1 failed")
        self.assertIn("\x1b[31m1 failed", self.last(coloured))
        self.assertIn("\x1b[32m1 converted", self.last(coloured))
        self.assertNotIn("ImageMagick", coloured.stdout)

    def test_a_styled_pdf_run(self) -> None:
        result = self.run_jzr(
            ["pdf", "from-images", "a.png", "b.png", "-o", "pics.pdf"],
            FORCE_COLOR="1",
            NO_COLOR="1",
        )

        self.assertEqual(self.last(result), "1 combined")


@unittest.skipUnless(HAS_MAGICK, "needs ImageMagick")
class ImageMagickSuffixTests(SummaryLineCase):
    def test_the_magick_backend_names_itself_at_the_end(self) -> None:
        result = self.run_jzr(
            [
                "image",
                "convert",
                "a.png",
                "b.png",
                "--to",
                "jpg",
                "--backend",
                "magick",
                "--dry-run",
            ]
        )

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.last(result), "2 planned (ImageMagick)")

    def test_a_real_magick_run_with_a_failure(self) -> None:
        result = self.run_jzr(
            ["image", "convert", "a.png", "bad.png", "--to", "jpg", "--backend", "magick"]
        )

        self.assertEqual(result.exit_code, 1)
        self.assertEqual(self.last(result), "1 converted, 1 failed (ImageMagick)")

    def test_the_suffix_follows_the_styled_counts(self) -> None:
        result = self.run_jzr(
            [
                "image",
                "convert",
                "a.png",
                "b.png",
                "--to",
                "jpg",
                "--backend",
                "magick",
                "--dry-run",
            ],
            FORCE_COLOR="1",
            NO_COLOR="1",
        )

        self.assertEqual(self.last(result), "2 planned (ImageMagick)")

    def test_the_suffix_is_dim_when_colour_is_on(self) -> None:
        result = self.run_jzr(
            ["image", "convert", "a.png", "--to", "jpg", "--backend", "magick", "--dry-run"],
            FORCE_COLOR="1",
        )

        self.assertIn(f" {DIM}(ImageMagick)", self.last(result))
        self.assertEqual(ANSI_FREE(self.last(result)), "1 planned (ImageMagick)")


def ANSI_FREE(text: str) -> str:  # noqa: N802
    import re

    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)


if __name__ == "__main__":
    unittest.main()
