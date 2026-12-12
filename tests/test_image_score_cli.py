"""Tests for the ``jzr image score`` command line, its start-up and its MCP tool.

This module imports only code that exists independently of the scoring core,
so each check reports on its own. Images are built in temporary folders, and
each CLI test runs with that folder as the working directory.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import unittest

from click.testing import CliRunner
from PIL import Image
import pillow_heif

from jzr_tools.cli import app
from jzr_tools.commands import _mcp_tools

from score_fixtures import even_noise, exif_with, flat, laplacian_variance, stripes
from test_startup import Observed

pillow_heif.register_heif_opener()

runner = CliRunner()

COLUMNS = ["file", "sharpness", "brightness", "highlights", "shadows"]
JSON_KEYS = ["path", "sharpness", "brightness", "highlights", "shadows", "measured_size", "taken"]
PHOTOS_NOTE = (
    "These numbers are here so you need not look at the photos: do not open the user's "
    "photos, or images made from them, unless the user has said you may."
)


def jzr(*args: str):  # noqa: ANN201
    return runner.invoke(app, ["image", "score", *args])


def squash(text: str) -> str:
    return " ".join(text.split())


def rows(stdout: str) -> list[list[str]]:
    """The words of each table line after the header."""
    lines = [line for line in stdout.splitlines() if line.strip()]
    return [line.split() for line in lines[1:]]


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="jzr-score-cli-")
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name).resolve()
        previous = os.getcwd()
        os.chdir(self.dir)
        self.addCleanup(os.chdir, previous)

    def save(self, name: str, image: Image.Image, **options: object) -> Path:
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, **options)  # type: ignore[arg-type]
        return path

    def four(self) -> list[str]:
        """Four images with known scores, as (sharpness, brightness percent).

        - flat200.png: 0, 78.4
        - Stripes.png: 6400, 47.1
        - mild.png: 1600, 43.1
        - tiny.png: none, 11.8
        """
        self.save("flat200.png", flat(200))
        self.save("Stripes.png", stripes(100, 140))
        self.save("mild.png", stripes(100, 120))
        self.save("tiny.png", flat(30, (2, 2)))
        return ["flat200.png", "Stripes.png", "mild.png", "tiny.png"]


# --- the table ----------------------------------------------------------------------


class TableTests(TempDirCase):
    def test_the_header_names_the_five_columns(self) -> None:
        self.four()
        result = jzr("flat200.png", "Stripes.png")
        self.assertEqual(result.exit_code, 0, result.output)
        header = result.stdout.splitlines()[0]
        self.assertEqual(header.split(), COLUMNS)
        self.assertTrue(header.startswith("file"))

    def test_each_file_is_a_line_in_source_order_with_its_numbers(self) -> None:
        names = self.four()
        result = jzr(*names)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            rows(result.stdout),
            [
                ["flat200.png", "0", "78%", "0.0%", "0.0%"],
                ["Stripes.png", "6400", "47%", "0.0%", "0.0%"],
                ["mild.png", "1600", "43%", "0.0%", "0.0%"],
                ["tiny.png", "-", "12%", "0.0%", "0.0%"],
            ],
        )

    def test_the_table_is_all_that_is_printed_on_stdout(self) -> None:
        names = self.four()
        result = jzr(*names)
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1 + len(names))

    def test_highlights_and_shadows_show_one_decimal(self) -> None:
        self.save("white.png", flat(255))
        self.save("black.png", flat(0))
        result = jzr("white.png", "black.png")
        self.assertEqual(
            rows(result.stdout),
            [
                ["white.png", "0", "100%", "100.0%", "0.0%"],
                ["black.png", "0", "0%", "0.0%", "100.0%"],
            ],
        )

    def test_a_noisy_image_shows_its_laplacian_variance_as_a_whole_number(self) -> None:
        noise = even_noise((40, 30), seed=11)
        self.save("noise.png", noise)
        result = jzr("noise.png")
        shown = int(rows(result.stdout)[0][1])
        self.assertAlmostEqual(shown, laplacian_variance(noise), delta=1.0)

    def test_numbers_line_up_on_their_right_edges_and_names_on_the_left(self) -> None:
        self.four()
        self.save("a_much_longer_file_name_for_the_table.png", flat(128))
        result = jzr("flat200.png", "a_much_longer_file_name_for_the_table.png", "tiny.png")
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(lines[0].split(), COLUMNS)
        self.assertEqual(len(lines), 4)
        ends = [[m.end() for m in re.finditer(r"\S+", line)][1:] for line in lines]
        starts = [re.search(r"\S", line).start() for line in lines]
        self.assertEqual(starts, [0] * len(lines))
        for line_ends in ends[1:]:
            self.assertEqual(line_ends, ends[0], lines)

    def test_the_table_has_no_verdict_words(self) -> None:
        self.save("black.png", flat(0))
        self.save("white.png", flat(255))
        result = jzr("black.png", "white.png")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(len(rows(result.stdout)), 2)
        text = result.stdout.lower()
        for word in ("dark", "clipped", "overexposed", "underexposed", "blown", "good", "bad"):
            self.assertNotIn(word, text)

    def test_a_scan_prints_each_path_joined_to_the_directory(self) -> None:
        self.save("shots/a.png", flat(100))
        result = jzr("-d", "shots")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(rows(result.stdout)[0][0], str(Path("shots") / "a.png"))

    def test_a_listed_path_prints_as_given(self) -> None:
        self.save("shots/a.png", flat(100))
        given = str(Path("shots") / "a.png")
        self.assertEqual(rows(jzr(given).stdout)[0][0], given)
        absolute = str(self.dir / "shots" / "a.png")
        self.assertEqual(rows(jzr(absolute).stdout)[0][0], absolute)


# --- sorting ------------------------------------------------------------------------


class SortTests(TempDirCase):
    def order(self, *args: str) -> list[str]:
        result = jzr(*args)
        self.assertEqual(result.exit_code, 0, result.output)
        return [row[0] for row in rows(result.stdout)]

    def test_sharpness_puts_the_sharpest_first_and_a_missing_value_last(self) -> None:
        names = self.four()
        self.assertEqual(
            self.order(*names, "--sort", "sharpness"),
            ["Stripes.png", "mild.png", "flat200.png", "tiny.png"],
        )

    def test_brightness_puts_the_brightest_first(self) -> None:
        names = self.four()
        self.assertEqual(
            self.order(*names, "--sort", "brightness"),
            ["flat200.png", "Stripes.png", "mild.png", "tiny.png"],
        )

    def test_name_sorts_ignoring_case(self) -> None:
        names = self.four()
        self.assertEqual(
            self.order(*names, "--sort", "name"),
            ["flat200.png", "mild.png", "Stripes.png", "tiny.png"],
        )

    def test_without_sort_the_listed_order_is_kept(self) -> None:
        names = self.four()
        reversed_names = list(reversed(names))
        self.assertEqual(self.order(*reversed_names), reversed_names)

    def test_equal_scores_keep_the_listed_order(self) -> None:
        self.save("z_same.png", flat(90))
        self.save("a_same.png", flat(90))
        self.save("m_sharp.png", stripes(100, 140))
        self.assertEqual(
            self.order("z_same.png", "a_same.png", "m_sharp.png", "--sort", "sharpness"),
            ["m_sharp.png", "z_same.png", "a_same.png"],
        )
        self.assertEqual(
            self.order("z_same.png", "a_same.png", "--sort", "brightness"),
            ["z_same.png", "a_same.png"],
        )

    def test_json_follows_the_sort(self) -> None:
        names = self.four()
        result = jzr(*names, "--sort", "brightness", "--json")
        self.assertEqual(
            [item["path"] for item in json.loads(result.stdout)],
            ["flat200.png", "Stripes.png", "mild.png", "tiny.png"],
        )

    def test_an_unknown_sort_key_is_a_usage_error(self) -> None:
        self.four()
        result = jzr("flat200.png", "--sort", "colour")
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertIn("--sort", result.output)
        self.assertIn("sharpness", result.output)
        self.assertNotIn("Traceback", result.output)


# --- json ---------------------------------------------------------------------------


class JsonTests(TempDirCase):
    def test_one_array_with_the_documented_keys_in_order_and_types(self) -> None:
        names = self.four()
        result = jzr(*names, "--json")
        self.assertEqual(result.exit_code, 0, result.output)
        documents = json.loads(result.stdout)
        self.assertEqual(len(documents), 4)
        for document in documents:
            self.assertEqual(list(document), JSON_KEYS)
            self.assertIsInstance(document["path"], str)
            self.assertIsInstance(document["brightness"], float)
            self.assertIsInstance(document["highlights"], float)
            self.assertIsInstance(document["shadows"], float)
            self.assertEqual(len(document["measured_size"]), 2)
            self.assertTrue(all(isinstance(side, int) for side in document["measured_size"]))
            self.assertIsNone(document["taken"])

    def test_the_values_are_the_measured_ones(self) -> None:
        names = self.four()
        documents = json.loads(jzr(*names, "--json").stdout)
        self.assertEqual([item["path"] for item in documents], names)
        self.assertEqual([item["sharpness"] for item in documents], [0.0, 6400.0, 1600.0, None])
        self.assertEqual([item["brightness"] for item in documents], [78.4, 47.1, 43.1, 11.8])
        self.assertEqual(documents[1]["measured_size"], [42, 30])
        self.assertEqual(documents[3]["measured_size"], [2, 2])

    def test_sharpness_keeps_one_decimal(self) -> None:
        noise = even_noise((40, 30), seed=5)
        self.save("noise.png", noise)
        (document,) = json.loads(jzr("noise.png", "--json").stdout)
        self.assertAlmostEqual(document["sharpness"], laplacian_variance(noise), delta=0.5)
        self.assertEqual(document["sharpness"], round(document["sharpness"], 1))

    def test_a_large_image_reports_its_measured_size(self) -> None:
        self.save("big.png", Image.new("RGB", (2048, 1024), (128, 128, 128)))
        (document,) = json.loads(jzr("big.png", "--json").stdout)
        self.assertEqual(document["measured_size"], [1024, 512])

    def test_the_capture_time_is_an_iso_string_or_null(self) -> None:
        exif = exif_with(taken="2026:10:07 14:14:42", subsec="874")
        self.save("timed.jpg", flat(120), exif=exif)
        self.save("plain.png", flat(120))
        self.save("odd.jpg", flat(120), exif=exif_with(taken="whenever"))
        self.save("fallback.jpg", flat(120), exif=exif_with(modified="2025:01:02 03:04:05"))
        by_path = {
            item["path"]: item["taken"]
            for item in json.loads(
                jzr("timed.jpg", "plain.png", "odd.jpg", "fallback.jpg", "--json").stdout
            )
        }
        self.assertEqual(by_path["timed.jpg"], "2026-10-07T14:14:42.874")
        self.assertIsNone(by_path["plain.png"])
        self.assertIsNone(by_path["odd.jpg"])
        self.assertEqual(by_path["fallback.jpg"], "2025-01-02T03:04:05")

    def test_a_turned_photo_is_measured_upright(self) -> None:
        self.save("turned.jpg", flat(120, (100, 60)), exif=exif_with(orientation=6))
        (document,) = json.loads(jzr("turned.jpg", "--json").stdout)
        self.assertEqual(document["measured_size"], [60, 100])

    def test_failed_files_are_left_out_of_the_array_and_the_exit_code_is_1(self) -> None:
        self.save("good.png", flat(100))
        (self.dir / "bad.jpg").write_bytes(b"not an image" * 20)
        result = jzr("good.png", "bad.jpg", "--json")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual([item["path"] for item in json.loads(result.stdout)], ["good.png"])
        self.assertIn("fail bad.jpg: not a readable image", result.stderr)


# --- choosing files -------------------------------------------------------------------


class SourceTests(TempDirCase):
    def scanned(self, *args: str) -> list[str]:
        result = jzr(*args)
        self.assertEqual(result.exit_code, 0, result.output)
        return sorted(row[0] for row in rows(result.stdout))

    def test_a_scan_takes_the_formats_convert_reads_and_nothing_else(self) -> None:
        self.save("a.png", flat(100))
        self.save("b.jpg", flat(100))
        self.save("c.webp", flat(100))
        (self.dir / "notes.txt").write_text("hello")
        (self.dir / "data.json").write_text("{}")
        self.assertEqual(self.scanned(), ["a.png", "b.jpg", "c.webp"])

    def test_a_scan_skips_contact_sheets(self) -> None:
        self.save("a.png", flat(100))
        for name in ("trip_sheet.jpg", "trip_sheet-2.jpg", "trip_sheet-12.png"):
            self.save(name, flat(100))
        # These only look similar, so they are scanned.
        for name in ("sheet.png", "trip_sheets.png", "trip_sheet-x.png"):
            self.save(name, flat(100))
        self.assertEqual(
            self.scanned(), ["a.png", "sheet.png", "trip_sheet-x.png", "trip_sheets.png"]
        )

    def test_a_listed_sheet_is_still_scored(self) -> None:
        self.save("trip_sheet.jpg", flat(100))
        self.assertEqual(self.scanned("trip_sheet.jpg"), ["trip_sheet.jpg"])

    def test_the_default_folder_is_the_working_folder_without_recursion(self) -> None:
        self.save("top.png", flat(100))
        self.save("deep/inner.png", flat(100))
        self.assertEqual(self.scanned(), ["top.png"])

    def test_recursive_scans_subfolders(self) -> None:
        self.save("top.png", flat(100))
        self.save("deep/inner.png", flat(100))
        self.assertEqual(self.scanned("-r"), sorted(["top.png", str(Path("deep") / "inner.png")]))
        self.assertEqual(
            self.scanned("--recursive", "-d", "deep"), [str(Path("deep") / "inner.png")]
        )

    def test_a_recursive_scan_skips_sheets_in_subfolders_too(self) -> None:
        self.save("deep/inner.png", flat(100))
        self.save("deep/deep_sheet.jpg", flat(100))
        self.assertEqual(self.scanned("-r"), [str(Path("deep") / "inner.png")])

    def test_a_pattern_filters_the_scan(self) -> None:
        self.save("IMG_1.png", flat(100))
        self.save("IMG_2.png", flat(100))
        self.save("other.png", flat(100))
        self.assertEqual(self.scanned("-p", "^IMG_"), ["IMG_1.png", "IMG_2.png"])
        self.assertEqual(self.scanned("--pattern", "other"), ["other.png"])

    def test_a_bad_pattern_is_a_usage_error(self) -> None:
        self.save("a.png", flat(100))
        result = jzr("-p", "(")
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertIn("--pattern", result.output)
        self.assertEqual(result.stdout, "")

    def test_listed_files_with_dir_or_recursive_are_a_usage_error(self) -> None:
        self.save("a.png", flat(100))
        for extra in (["-d", "."], ["--dir", "."], ["-r"], ["--recursive"]):
            with self.subTest(extra=extra):
                result = jzr("a.png", *extra)
                self.assertEqual(result.exit_code, 2, result.output)
                self.assertIn("only apply when no SOURCES are listed", result.output)
                self.assertEqual(result.stdout, "")

    def test_a_missing_listed_file_is_a_usage_error(self) -> None:
        self.save("a.png", flat(100))
        result = jzr("a.png", "nope.png")
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertIn("File not found: nope.png", result.output)
        self.assertNotIn("Traceback", result.output)

    def test_no_matching_files_exits_1_with_a_message_on_stderr(self) -> None:
        (self.dir / "notes.txt").write_text("hello")
        result = jzr()
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("No matching files.", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_a_pattern_that_matches_nothing_exits_1(self) -> None:
        self.save("a.png", flat(100))
        result = jzr("-p", "zzz")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("No matching files.", result.stderr)

    def test_a_folder_with_only_sheets_has_no_matching_files(self) -> None:
        self.save("trip_sheet.jpg", flat(100))
        result = jzr()
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("No matching files.", result.stderr)

    def test_the_images_are_not_changed_or_added_to(self) -> None:
        self.save("a.png", stripes(100, 140))
        before = {path.name: path.read_bytes() for path in self.dir.iterdir()}
        self.assertEqual(jzr("a.png").exit_code, 0)
        self.assertEqual(jzr().exit_code, 0)
        after = {path.name: path.read_bytes() for path in self.dir.iterdir()}
        self.assertEqual(after, before)


# --- failures ---------------------------------------------------------------------------


class FailureTests(TempDirCase):
    def test_a_broken_file_fails_alone_and_the_others_are_scored(self) -> None:
        self.save("good1.png", flat(100))
        (self.dir / "bad.jpg").write_bytes(b"this is not an image" * 10)
        self.save("good2.png", flat(200))
        result = jzr("good1.png", "bad.jpg", "good2.png")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("fail bad.jpg: not a readable image", result.stderr.splitlines())
        self.assertEqual([row[0] for row in rows(result.stdout)], ["good1.png", "good2.png"])
        self.assertNotIn("Traceback", result.output)

    def test_every_broken_file_gets_its_own_line(self) -> None:
        (self.dir / "bad1.jpg").write_bytes(b"x" * 50)
        (self.dir / "bad2.png").write_bytes(b"")
        self.save("good.png", flat(100))
        result = jzr("bad1.jpg", "bad2.png", "good.png")
        self.assertEqual(result.exit_code, 1, result.output)
        errors = result.stderr.splitlines()
        self.assertIn("fail bad1.jpg: not a readable image", errors)
        self.assertIn("fail bad2.png: not a readable image", errors)

    def test_a_scan_with_a_broken_file_fails_alone(self) -> None:
        self.save("good.png", flat(100))
        (self.dir / "broken.jpg").write_bytes(b"x" * 50)
        result = jzr()
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("fail broken.jpg: not a readable image", result.stderr)
        self.assertEqual([row[0] for row in rows(result.stdout)], ["good.png"])

    def test_a_listed_file_that_is_not_an_image_fails_instead_of_being_skipped(self) -> None:
        (self.dir / "notes.txt").write_text("hello")
        result = jzr("notes.txt")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("fail notes.txt: not a readable image", result.stderr)

    def test_all_files_failing_still_prints_no_tracebacks(self) -> None:
        (self.dir / "bad.jpg").write_bytes(b"x" * 50)
        result = jzr("bad.jpg")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertNotIn("Traceback", result.output)


# --- real HEIC, in a fresh process --------------------------------------------------------


class HeicTests(TempDirCase):
    def test_a_heic_file_is_scored_by_the_installed_command(self) -> None:
        path = self.dir / "photo.heic"
        try:
            flat(128, (64, 48)).convert("RGB").save(path)
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"cannot write HEIC here: {error}")
        obs = Observed(["image", "score", "--json", str(path)])
        self.assertEqual(obs.exit_code, "0", obs.describe())
        (document,) = json.loads(obs.stdout)
        self.assertEqual(document["measured_size"], [64, 48])
        self.assertAlmostEqual(document["brightness"], 50.2, delta=1.0)


# --- start-up -------------------------------------------------------------------------------


class StartupTests(unittest.TestCase):
    def test_help_exits_zero_and_loads_neither_pillow_nor_the_scoring_code(self) -> None:
        for flag in ("-h", "--help"):
            with self.subTest(flag):
                obs = Observed(["image", "score", flag])
                self.assertEqual(obs.exit_code, "0", obs.describe())
                self.assertIn("Usage:", obs.stdout)
                for name in ("PIL", "pillow_heif", "jzr_tools.core.image_measure"):
                    self.assertFalse(obs.loaded(name), f"{name} was imported\n{obs.describe()}")

    def test_the_image_group_lists_score(self) -> None:
        obs = Observed(["image", "-h"])
        self.assertEqual(obs.exit_code, "0", obs.describe())
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("score", listed)
        self.assertFalse(obs.loaded("PIL"), obs.describe())

    def test_the_command_has_its_own_short_help_line(self) -> None:
        obs = Observed(["image", "-h"])
        self.assertRegex(
            squash(obs.stdout), r"score\s+Score sharpness and exposure of images, as a table\."
        )


class HelpTests(unittest.TestCase):
    def text(self) -> str:
        return squash(jzr("-h").stdout)

    def test_help_lists_the_options_and_the_sort_keys(self) -> None:
        text = self.text()
        for word in ("--sort", "--json", "--dir", "--pattern", "--recursive", "SOURCES"):
            self.assertIn(word, text)
        for key in ("sharpness", "brightness", "name"):
            self.assertIn(key, text)

    def test_help_says_what_sharpness_can_and_cannot_tell(self) -> None:
        text = self.text()
        self.assertIn("Score sharpness and exposure of images, as a table.", text)
        self.assertIn("fine detail", text)

    def test_the_command_writes_nothing_so_it_has_no_output_options(self) -> None:
        text = self.text()
        self.assertIn("--sort", text)
        for flag in ("--outdir", "--overwrite", "--dry-run", "--output"):
            self.assertNotIn(flag, text)


# --- the MCP tool ---------------------------------------------------------------------------


class ToolTests(TempDirCase):
    def spec(self, name: str = "image_score"):  # noqa: ANN202
        return {spec.name: spec for spec in _mcp_tools.tools()}[name]

    def test_image_score_is_offered_as_a_read_tool_for_the_command(self) -> None:
        entry = _mcp_tools.EXPOSED["image_score"]
        self.assertEqual(entry.path, "image score")
        self.assertEqual(entry.kind, "read")
        self.assertEqual(entry.leave_out, frozenset())

    def test_the_schema_offers_the_options_with_their_types(self) -> None:
        schema = self.spec().schema
        properties = schema["properties"]
        self.assertEqual(
            set(properties), {"sources", "dir", "pattern", "recursive", "sort", "json"}
        )
        self.assertEqual(properties["sort"]["enum"], ["sharpness", "brightness", "name"])
        self.assertEqual(properties["json"]["type"], "boolean")
        self.assertEqual(properties["recursive"]["type"], "boolean")
        self.assertEqual(properties["sources"]["type"], "array")
        self.assertNotIn("required", schema)

    def test_the_description_tells_agents_not_to_open_the_photos(self) -> None:
        description = squash(self.spec().description)
        self.assertIn(PHOTOS_NOTE, description)
        self.assertIn("Score sharpness and exposure of images, as a table.", description)

    def test_the_note_belongs_to_the_measuring_tool_only(self) -> None:
        self.assertIn(PHOTOS_NOTE, squash(self.spec().description))
        for name in ("image_info", "image_convert", "image_formats"):
            with self.subTest(name):
                self.assertNotIn(
                    "do not open the user's photos", squash(self.spec(name).description)
                )

    def test_arguments_become_options_before_the_file_names(self) -> None:
        line = _mcp_tools.argv(
            self.spec(), {"sources": ["/x/a.jpg"], "sort": "sharpness", "json": True}
        )
        self.assertEqual(line[:2], ["image", "score"])
        self.assertIn("--sort=sharpness", line)
        self.assertIn("--json", line)
        self.assertEqual(line[-2:], ["--", "/x/a.jpg"])

    def test_a_call_returns_the_scores_as_data(self) -> None:
        first = self.save("one.png", stripes(100, 140))
        second = self.save("two.png", flat(200))
        result = _mcp_tools.call(
            "image_score",
            {"sources": [str(first), str(second)], "sort": "sharpness", "json": True},
        )
        self.assertFalse(result.is_error, result.text)
        self.assertEqual([item["path"] for item in result.data], [str(first), str(second)])
        self.assertEqual([item["sharpness"] for item in result.data], [6400.0, 0.0])

    def test_a_call_with_a_missing_file_is_an_error(self) -> None:
        result = _mcp_tools.call("image_score", {"sources": [str(self.dir / "nope.png")]})
        self.assertTrue(result.is_error)
        self.assertIn("File not found", result.text)

    def test_a_call_for_a_folder_prints_the_table(self) -> None:
        self.save("one.png", flat(100))
        result = _mcp_tools.call("image_score", {"dir": str(self.dir)})
        self.assertFalse(result.is_error, result.text)
        self.assertEqual(result.text.splitlines()[0].split(), COLUMNS)


if __name__ == "__main__":
    unittest.main()
