"""Tests for the ``jzr image similar`` command line, its start-up and its MCP tool.

This module imports only code that exists independently of the grouping core,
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

from score_fixtures import blobs, exif_with, reference_phash, with_offset
from test_startup import Observed

pillow_heif.register_heif_opener()

runner = CliRunner()

MESSAGE = "--within: 'x' is not a duration; use seconds (10), 10s, 2m, 1h or [H:]MM:SS"
PHOTOS_NOTE = (
    "These numbers are here so you need not look at the photos: do not open the user's "
    "photos, or images made from them, unless the user has said you may."
)
SUMMARY = re.compile(r"^\d+ images?: \d+ groups?, \d+ alone")


def jzr(*args: str):  # noqa: ANN201
    return runner.invoke(app, ["image", "similar", *args])


def squash(text: str) -> str:
    return " ".join(text.split())


def exif_at(clock: str, subsec: str | None = None, offset: str | None = None):  # noqa: ANN201
    exif = exif_with(taken=f"2026:10:07 {clock}", subsec=subsec)
    return with_offset(exif, offset) if offset is not None else exif


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="jzr-similar-cli-")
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

    def copies(self) -> None:
        """Two copies of one picture, one with fine detail, and a different picture."""
        self.save("copy_sharp.png", blobs(1, fine=True))
        self.save("copy_soft.png", blobs(1))
        self.save("other.png", blobs(2))

    def burst(self) -> None:
        """Two shots 3 seconds apart, one 16 minutes later, and one with no time.

        Every picture looks different, so only the capture time can group them.
        """
        self.save("t1.jpg", blobs(11), exif=exif_at("14:14:42", "874"))
        self.save("t2.jpg", blobs(12, fine=True), exif=exif_at("14:14:45"))
        self.save("t3.jpg", blobs(13), exif=exif_at("14:30:00"))
        self.save("plain.png", blobs(14))


# --- the text -------------------------------------------------------------------------------------


class TextTests(TempDirCase):
    def test_copies_are_grouped_by_look_with_the_sharpest_first(self) -> None:
        self.copies()
        result = jzr("copy_sharp.png", "copy_soft.png", "other.png")
        self.assertEqual(result.exit_code, 0, result.output)
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 4, result.stdout)
        self.assertEqual(lines[0], "group 1: 2 images, by look")
        self.assertRegex(lines[1], r"^  copy_sharp\.png  sharpness \d+  sharpest$")
        self.assertRegex(lines[2], r"^  copy_soft\.png {3}sharpness \d+$")
        self.assertEqual(lines[3], "3 images: 1 group, 1 alone")

    def test_the_sharpest_number_is_larger_than_the_softer_one(self) -> None:
        self.copies()
        lines = jzr("copy_soft.png", "copy_sharp.png").stdout.splitlines()
        numbers = [int(re.search(r"sharpness (\d+)", line).group(1)) for line in lines[1:3]]
        self.assertGreater(numbers[0], numbers[1])
        self.assertIn("copy_sharp.png", lines[1])

    def test_a_burst_is_grouped_by_time_with_its_time_range(self) -> None:
        self.burst()
        result = jzr("t1.jpg", "t2.jpg", "t3.jpg", "plain.png", "--within", "10s")
        self.assertEqual(result.exit_code, 0, result.output)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "group 1: 2 images, 14:14:42-14:14:45, by time")
        self.assertRegex(lines[1], r"^  t2\.jpg  sharpness \d+  sharpest$")
        self.assertRegex(lines[2], r"^  t1\.jpg  sharpness \d+$")
        self.assertEqual(lines[-1], "4 images: 1 group, 2 alone, 1 had no capture time")
        self.assertEqual(len(lines), 4)

    def test_without_within_time_links_nothing_and_untimed_files_are_not_counted(self) -> None:
        self.burst()
        result = jzr("t1.jpg", "t2.jpg", "t3.jpg", "plain.png")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stdout.splitlines(), ["4 images: 0 groups, 4 alone"])

    def test_a_single_image_uses_singular_words(self) -> None:
        self.save("a.png", blobs(1))
        self.assertEqual(jzr("a.png").stdout.splitlines(), ["1 image: 0 groups, 1 alone"])
        self.assertEqual(
            jzr("a.png", "--within", "10s").stdout.splitlines(),
            ["1 image: 0 groups, 1 alone, 1 had no capture time"],
        )

    def test_the_summary_is_the_last_line_on_stdout(self) -> None:
        self.copies()
        result = jzr()
        self.assertRegex(result.stdout.splitlines()[-1], SUMMARY)

    def test_only_the_summary_is_printed_when_nothing_is_grouped(self) -> None:
        self.save("a.png", blobs(1))
        self.save("b.png", blobs(2))
        self.assertEqual(jzr("a.png", "b.png").stdout.splitlines(), ["2 images: 0 groups, 2 alone"])

    def test_two_shots_in_the_same_second_show_one_time(self) -> None:
        self.save("a.jpg", blobs(21), exif=exif_at("09:30:15", "100"))
        self.save("b.jpg", blobs(22), exif=exif_at("09:30:15", "900"))
        result = jzr("a.jpg", "b.jpg", "--within", "5")
        self.assertEqual(result.stdout.splitlines()[0], "group 1: 2 images, 09:30:15, by time")

    def test_a_group_that_crosses_midnight_shows_both_dates(self) -> None:
        self.save("a.jpg", blobs(21), exif=exif_with(taken="2026:10:07 23:59:50"))
        self.save("b.jpg", blobs(22), exif=exif_with(taken="2026:10:08 00:00:12"))
        result = jzr("a.jpg", "b.jpg", "--within", "30s")
        self.assertEqual(
            result.stdout.splitlines()[0],
            "group 1: 2 images, 2026-10-07 23:59:50-2026-10-08 00:00:12, by time",
        )

    def test_a_group_joined_both_ways_says_so(self) -> None:
        self.save("a.jpg", blobs(31), exif=exif_at("08:00:00"))
        self.save("b.jpg", blobs(31, fine=True), exif=exif_at("12:00:00"))
        self.save("c.jpg", blobs(32), exif=exif_at("12:00:04"))
        result = jzr("a.jpg", "b.jpg", "c.jpg", "--within", "10s")
        self.assertEqual(
            result.stdout.splitlines()[0],
            "group 1: 3 images, 08:00:00-12:00:04, by time and look",
        )

    def test_a_shot_without_a_time_can_still_join_by_look(self) -> None:
        self.save("timed.jpg", blobs(41), exif=exif_at("10:00:00"))
        self.save("untimed.png", blobs(41))
        result = jzr("timed.jpg", "untimed.png", "--within", "10s")
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "group 1: 2 images, 10:00:00, by look")
        self.assertEqual(lines[-1], "2 images: 1 group, 0 alone, 1 had no capture time")

    def test_the_offset_decides_when_every_timed_shot_has_one(self) -> None:
        self.save("a.jpg", blobs(51), exif=exif_at("14:00:00", offset="+07:00"))
        self.save("b.jpg", blobs(52), exif=exif_at("07:00:05", offset="+00:00"))
        result = jzr("a.jpg", "b.jpg", "--within", "10s")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertTrue(result.stdout.startswith("group 1: 2 images,"), result.stdout)
        self.assertIn("by time", result.stdout.splitlines()[0])

    def test_one_timed_shot_without_an_offset_makes_clock_times_count(self) -> None:
        self.save("a.jpg", blobs(51), exif=exif_at("14:00:00", offset="+07:00"))
        self.save("b.jpg", blobs(52), exif=exif_at("07:00:05", offset="+00:00"))
        self.save("c.jpg", blobs(53), exif=exif_at("20:00:00"))
        result = jzr("a.jpg", "b.jpg", "c.jpg", "--within", "10s")
        self.assertEqual(result.stdout.splitlines(), ["3 images: 0 groups, 3 alone"])

    def test_a_distance_of_zero_links_identical_pictures_only(self) -> None:
        self.save("dup1.png", blobs(1))
        self.save("dup2.png", blobs(1))
        self.save("close.png", blobs(1, fine=True))
        wide = jzr("dup1.png", "dup2.png", "close.png")
        self.assertEqual(wide.stdout.splitlines()[0], "group 1: 3 images, by look")
        strict = jzr("dup1.png", "dup2.png", "close.png", "--distance", "0")
        lines = strict.stdout.splitlines()
        self.assertEqual(lines[0], "group 1: 2 images, by look")
        self.assertEqual(lines[-1], "3 images: 1 group, 1 alone")
        self.assertNotIn("close.png", "\n".join(lines[:-1]))

    def test_a_larger_distance_joins_pictures_that_differ(self) -> None:
        self.save("a.png", blobs(1))
        self.save("b.png", blobs(2))
        self.assertEqual(
            jzr("a.png", "b.png").stdout.splitlines()[-1], "2 images: 0 groups, 2 alone"
        )
        everything = jzr("a.png", "b.png", "--distance", "64")
        self.assertEqual(everything.stdout.splitlines()[0], "group 1: 2 images, by look")

    def test_paths_print_as_given_and_as_scanned(self) -> None:
        self.save("shots/a.png", blobs(1, fine=True))
        self.save("shots/b.png", blobs(1))
        given = str(Path("shots") / "a.png")
        listed = jzr(given, str(Path("shots") / "b.png")).stdout.splitlines()
        self.assertTrue(listed[1].startswith(f"  {given}  sharpness"), listed)
        scanned = jzr("-d", "shots").stdout.splitlines()
        self.assertTrue(scanned[1].startswith(f"  {given}  sharpness"), scanned)


class AloneTests(TempDirCase):
    def test_all_lists_the_images_in_no_group_after_the_groups(self) -> None:
        self.copies()
        lines = jzr("--all").stdout.splitlines()
        self.assertEqual(lines[0], "group 1: 2 images, by look")
        position = lines.index("alone:")
        self.assertGreater(position, 2)
        self.assertEqual(lines[position + 1].split()[:2], ["other.png", "sharpness"])
        self.assertNotIn("sharpest", lines[position + 1])
        self.assertEqual(lines[-1], "3 images: 1 group, 1 alone")

    def test_without_all_the_images_in_no_group_are_not_listed(self) -> None:
        self.copies()
        result = jzr()
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stdout.splitlines()[0], "group 1: 2 images, by look")
        self.assertNotIn("alone:", result.stdout)
        self.assertNotIn("other.png", result.stdout)

    def test_all_with_no_images_alone_prints_no_block(self) -> None:
        self.save("a.png", blobs(1))
        self.save("b.png", blobs(1))
        result = jzr("--all")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stdout.splitlines()[0], "group 1: 2 images, by look")
        self.assertNotIn("alone:", result.stdout)


# --- --best ---------------------------------------------------------------------------------------


class BestTests(TempDirCase):
    def test_best_prints_the_sharpest_of_each_group_then_every_other_image(self) -> None:
        self.copies()
        result = jzr("--best")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stdout.splitlines(), ["copy_sharp.png", "other.png"])

    def test_best_prints_no_header_or_summary(self) -> None:
        self.copies()
        result = jzr("--best")
        self.assertEqual(result.exit_code, 0, result.output)
        text = result.stdout
        self.assertTrue(text.strip())
        for word in ("group", "sharpness", "images", "alone"):
            self.assertNotIn(word, text)

    def test_all_changes_nothing_with_best(self) -> None:
        self.copies()
        with_all = jzr("--best", "--all")
        self.assertEqual(with_all.exit_code, 0, with_all.output)
        self.assertEqual(with_all.stdout.splitlines(), ["copy_sharp.png", "other.png"])
        self.assertEqual(with_all.stdout, jzr("--best").stdout)

    def test_best_follows_the_group_order_and_then_the_alone_order(self) -> None:
        self.save("late1.jpg", blobs(61, fine=True), exif=exif_at("16:00:00"))
        self.save("late2.jpg", blobs(61), exif=exif_at("16:00:03"))
        self.save("early1.jpg", blobs(62), exif=exif_at("09:00:00"))
        self.save("early2.jpg", blobs(62, fine=True), exif=exif_at("09:00:03"))
        self.save("solo_b.jpg", blobs(63), exif=exif_at("12:00:00"))
        self.save("solo_a.png", blobs(64))
        result = jzr("--best")
        self.assertEqual(
            result.stdout.splitlines(),
            ["early2.jpg", "late1.jpg", "solo_b.jpg", "solo_a.png"],
        )

    def test_best_works_with_within(self) -> None:
        self.burst()
        result = jzr("--within", "10s", "--best")
        self.assertEqual(result.stdout.splitlines(), ["t2.jpg", "t3.jpg", "plain.png"])

    def test_best_with_json_is_a_usage_error(self) -> None:
        self.copies()
        result = jzr("--best", "--json")
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertIn("--best and --json cannot be used together.", squash(result.output))
        self.assertNotIn("Traceback", result.output)
        self.assertEqual(result.stdout, "")

    def burst(self) -> None:
        self.save("t1.jpg", blobs(11), exif=exif_at("14:14:42", "874"))
        self.save("t2.jpg", blobs(12, fine=True), exif=exif_at("14:14:45"))
        self.save("t3.jpg", blobs(13), exif=exif_at("14:30:00"))
        self.save("plain.png", blobs(14))

    def copies(self) -> None:
        self.save("copy_sharp.png", blobs(1, fine=True))
        self.save("copy_soft.png", blobs(1))
        self.save("other.png", blobs(2))


# --- --json -----------------------------------------------------------------------------------------


class JsonTests(TempDirCase):
    def burst(self) -> None:
        self.save("t1.jpg", blobs(11), exif=exif_at("14:14:42", "874"))
        self.save("t2.jpg", blobs(12, fine=True), exif=exif_at("14:14:45"))
        self.save("t3.jpg", blobs(13), exif=exif_at("14:30:00"))
        self.save("plain.png", blobs(14))

    def document(self, *args: str) -> dict:
        result = jzr(*args, "--json")
        self.assertEqual(result.exit_code, 0, result.output)
        return json.loads(result.stdout)

    def test_the_object_has_groups_alone_and_no_capture_time(self) -> None:
        self.burst()
        document = self.document("--within", "10s")
        self.assertEqual(list(document), ["groups", "alone", "no_capture_time"])

    def test_a_group_has_its_links_times_best_and_files(self) -> None:
        self.burst()
        (group,) = self.document("--within", "10s")["groups"]
        self.assertEqual(list(group), ["linked_by", "first_taken", "last_taken", "best", "files"])
        self.assertEqual(group["linked_by"], ["time"])
        self.assertEqual(group["first_taken"], "2026-10-07T14:14:42.874")
        self.assertEqual(group["last_taken"], "2026-10-07T14:14:45")
        self.assertEqual(group["best"], "t2.jpg")
        self.assertEqual([entry["path"] for entry in group["files"]], ["t2.jpg", "t1.jpg"])

    def test_each_file_has_a_path_time_sharpness_and_hash(self) -> None:
        self.burst()
        (group,) = self.document("--within", "10s")["groups"]
        first, second = group["files"]
        for entry in (first, second):
            self.assertEqual(list(entry), ["path", "taken", "sharpness", "hash"])
            self.assertIsInstance(entry["sharpness"], float)
            self.assertEqual(entry["sharpness"], round(entry["sharpness"], 1))
            self.assertRegex(entry["hash"], r"^[0-9a-f]{16}$")
        self.assertEqual(first["taken"], "2026-10-07T14:14:45")
        self.assertEqual(second["taken"], "2026-10-07T14:14:42.874")
        self.assertGreater(first["sharpness"], second["sharpness"])

    def test_the_hash_is_the_hash_of_the_picture(self) -> None:
        picture = blobs(14)
        self.save("plain.png", picture)
        (entry,) = self.document("plain.png")["alone"]
        self.assertEqual(entry["hash"], f"{reference_phash(picture):016x}")

    def test_alone_is_complete_without_all_and_no_capture_time_is_listed(self) -> None:
        self.burst()
        document = self.document("--within", "10s")
        self.assertEqual([entry["path"] for entry in document["alone"]], ["t3.jpg", "plain.png"])
        self.assertEqual(document["alone"][0]["taken"], "2026-10-07T14:30:00")
        self.assertIsNone(document["alone"][1]["taken"])
        self.assertEqual(document["no_capture_time"], ["plain.png"])

    def test_no_capture_time_is_filled_without_within_and_sorted_by_path(self) -> None:
        self.save("z.png", blobs(1))
        self.save("a.png", blobs(2))
        self.save("m.jpg", blobs(3), exif=exif_at("10:00:00"))
        document = self.document()
        self.assertEqual(document["no_capture_time"], ["a.png", "z.png"])
        self.assertEqual(document["groups"], [])

    def test_a_look_group_is_marked_look_and_has_no_times_when_none_are_known(self) -> None:
        self.save("a.png", blobs(1, fine=True))
        self.save("b.png", blobs(1))
        (group,) = self.document()["groups"]
        self.assertEqual(group["linked_by"], ["look"])
        self.assertIsNone(group["first_taken"])
        self.assertIsNone(group["last_taken"])
        self.assertEqual(group["best"], "a.png")

    def test_all_changes_nothing_in_the_json(self) -> None:
        self.burst()
        self.assertEqual(
            self.document("--within", "10s", "--all"), self.document("--within", "10s")
        )

    def test_only_json_is_printed_on_stdout(self) -> None:
        self.burst()
        result = jzr("--within", "10s", "--json")
        self.assertEqual(result.stdout.strip()[0], "{")
        self.assertEqual(result.stdout.strip()[-1], "}")
        self.assertNotIn("group 1", result.stdout)

    def test_a_failed_file_goes_to_stderr_and_not_into_the_json(self) -> None:
        self.save("a.png", blobs(1))
        (self.dir / "bad.jpg").write_bytes(b"not an image" * 20)
        result = jzr("a.png", "bad.jpg", "--json")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("fail bad.jpg: not a readable image", result.stderr)
        document = json.loads(result.stdout)
        self.assertEqual([entry["path"] for entry in document["alone"]], ["a.png"])
        self.assertNotIn("bad.jpg", result.stdout)


# --- usage errors -------------------------------------------------------------------------------------


class UsageTests(TempDirCase):
    def test_a_bad_duration_is_a_usage_error_with_the_accepted_forms(self) -> None:
        self.save("a.png", blobs(1))
        result = jzr("a.png", "--within", "x")
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertIn(MESSAGE, squash(result.output))
        self.assertNotIn("Traceback", result.output)
        self.assertEqual(result.stdout, "")

    def test_other_bad_durations_are_usage_errors(self) -> None:
        self.save("a.png", blobs(1))
        for value in ("", "-1", "10x", "1:75"):
            with self.subTest(value=value):
                result = jzr("a.png", "--within", value)
                self.assertEqual(result.exit_code, 2, result.output)
                self.assertIn("--within", result.output)

    def test_the_duration_forms_are_accepted(self) -> None:
        self.save("a.png", blobs(1))
        for value in ("10", "2.5", "10s", "2m", "1h", "1:30", "0:01:30.5", "10S"):
            with self.subTest(value=value):
                result = jzr("a.png", "--within", value)
                self.assertEqual(result.exit_code, 0, result.output)

    def test_a_distance_outside_0_to_64_is_a_usage_error(self) -> None:
        self.save("a.png", blobs(1))
        for value in ("65", "-1", "abc", "8.5"):
            with self.subTest(value=value):
                result = jzr("a.png", "--distance", value)
                self.assertEqual(result.exit_code, 2, result.output)
                self.assertIn("--distance", result.output)
                self.assertNotIn("Traceback", result.output)
                self.assertEqual(result.stdout, "")

    def test_the_ends_of_the_distance_range_are_accepted(self) -> None:
        self.save("a.png", blobs(1))
        for value in ("0", "64"):
            with self.subTest(value=value):
                self.assertEqual(jzr("a.png", "--distance", value).exit_code, 0)


# --- choosing files ---------------------------------------------------------------------------------------


class SourceTests(TempDirCase):
    def test_the_default_folder_is_the_working_folder_without_recursion(self) -> None:
        self.save("top.png", blobs(1))
        self.save("deep/inner.png", blobs(1))
        self.assertEqual(jzr().stdout.splitlines(), ["1 image: 0 groups, 1 alone"])

    def test_recursive_scans_subfolders_and_finds_copies_across_folders(self) -> None:
        self.save("top.png", blobs(1, fine=True))
        self.save("deep/inner.png", blobs(1))
        lines = jzr("-r").stdout.splitlines()
        self.assertEqual(lines[0], "group 1: 2 images, by look")
        self.assertIn(str(Path("deep") / "inner.png"), "\n".join(lines))
        self.assertEqual(lines[-1], "2 images: 1 group, 0 alone")

    def test_a_scan_skips_contact_sheets(self) -> None:
        self.save("a.png", blobs(1))
        self.save("trip_sheet.jpg", blobs(1))
        self.save("trip_sheet-2.jpg", blobs(1))
        result = jzr()
        self.assertEqual(result.stdout.splitlines(), ["1 image: 0 groups, 1 alone"])
        self.assertNotIn("sheet", result.stdout)

    def test_a_listed_sheet_is_read(self) -> None:
        self.save("a.png", blobs(1))
        self.save("trip_sheet.jpg", blobs(1))
        lines = jzr("a.png", "trip_sheet.jpg").stdout.splitlines()
        self.assertEqual(lines[0], "group 1: 2 images, by look")

    def test_a_pattern_filters_the_scan(self) -> None:
        self.save("IMG_1.png", blobs(1))
        self.save("IMG_2.png", blobs(1))
        self.save("other.png", blobs(1))
        self.assertEqual(jzr("-p", "^IMG_").stdout.splitlines()[-1], "2 images: 1 group, 0 alone")
        self.assertEqual(
            jzr("--pattern", "other").stdout.splitlines(), ["1 image: 0 groups, 1 alone"]
        )

    def test_listed_files_with_dir_or_recursive_are_a_usage_error(self) -> None:
        self.save("a.png", blobs(1))
        for extra in (["-d", "."], ["--dir", "."], ["-r"], ["--recursive"]):
            with self.subTest(extra=extra):
                result = jzr("a.png", *extra)
                self.assertEqual(result.exit_code, 2, result.output)
                self.assertIn("only apply when no SOURCES are listed", result.output)

    def test_a_missing_listed_file_is_a_usage_error(self) -> None:
        self.save("a.png", blobs(1))
        result = jzr("a.png", "nope.png")
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertIn("File not found: nope.png", result.output)

    def test_no_matching_files_exits_1_with_a_message_on_stderr(self) -> None:
        (self.dir / "notes.txt").write_text("hello")
        result = jzr()
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("No matching files.", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_a_folder_with_only_sheets_has_no_matching_files(self) -> None:
        self.save("trip_sheet.jpg", blobs(1))
        result = jzr()
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("No matching files.", result.stderr)

    def test_nothing_is_written_moved_or_deleted(self) -> None:
        self.copies()
        before = {path.name: path.read_bytes() for path in self.dir.iterdir()}
        for args in ((), ("--all",), ("--best",), ("--json",), ("--within", "10s")):
            self.assertEqual(jzr(*args).exit_code, 0)
        after = {path.name: path.read_bytes() for path in self.dir.iterdir()}
        self.assertEqual(after, before)

    def copies(self) -> None:
        self.save("copy_sharp.png", blobs(1, fine=True))
        self.save("copy_soft.png", blobs(1))
        self.save("other.png", blobs(2))


# --- failures -----------------------------------------------------------------------------------------------


class FailureTests(TempDirCase):
    def test_a_broken_file_fails_alone_and_the_others_are_grouped(self) -> None:
        self.save("a.png", blobs(1, fine=True))
        (self.dir / "bad.jpg").write_bytes(b"this is not an image" * 10)
        self.save("b.png", blobs(1))
        result = jzr("a.png", "bad.jpg", "b.png")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("fail bad.jpg: not a readable image", result.stderr.splitlines())
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "group 1: 2 images, by look")
        self.assertEqual(lines[-1], "2 images: 1 group, 0 alone")
        self.assertNotIn("bad.jpg", result.stdout)
        self.assertNotIn("Traceback", result.output)

    def test_a_scan_with_a_broken_file_fails_alone(self) -> None:
        self.save("good.png", blobs(1))
        (self.dir / "broken.jpg").write_bytes(b"x" * 50)
        result = jzr()
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("fail broken.jpg: not a readable image", result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["1 image: 0 groups, 1 alone"])

    def test_a_listed_file_that_is_not_an_image_fails(self) -> None:
        (self.dir / "notes.txt").write_text("hello")
        result = jzr("notes.txt")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn("fail notes.txt: not a readable image", result.stderr)
        self.assertNotIn("Traceback", result.output)

    def test_every_broken_file_gets_its_own_line(self) -> None:
        (self.dir / "bad1.jpg").write_bytes(b"x" * 50)
        (self.dir / "bad2.png").write_bytes(b"")
        self.save("good.png", blobs(1))
        result = jzr("bad1.jpg", "bad2.png", "good.png")
        errors = result.stderr.splitlines()
        self.assertIn("fail bad1.jpg: not a readable image", errors)
        self.assertIn("fail bad2.png: not a readable image", errors)

    def test_with_best_a_broken_file_is_left_out_and_the_exit_is_1(self) -> None:
        self.save("a.png", blobs(1))
        (self.dir / "bad.jpg").write_bytes(b"x" * 50)
        result = jzr("a.png", "bad.jpg", "--best")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(result.stdout.splitlines(), ["a.png"])


# --- start-up and help ---------------------------------------------------------------------------------------------


class StartupTests(unittest.TestCase):
    def test_help_exits_zero_and_loads_neither_pillow_nor_the_measuring_code(self) -> None:
        for flag in ("-h", "--help"):
            with self.subTest(flag):
                obs = Observed(["image", "similar", flag])
                self.assertEqual(obs.exit_code, "0", obs.describe())
                self.assertIn("Usage:", obs.stdout)
                for name in ("PIL", "pillow_heif", "jzr_tools.core.image_measure"):
                    self.assertFalse(obs.loaded(name), f"{name} was imported\n{obs.describe()}")

    def test_the_image_group_lists_similar_without_loading_pillow(self) -> None:
        obs = Observed(["image", "-h"])
        self.assertEqual(obs.exit_code, "0", obs.describe())
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("similar", listed)
        self.assertFalse(obs.loaded("PIL"), obs.describe())


class HelpTests(unittest.TestCase):
    def text(self) -> str:
        return squash(jzr("-h").stdout)

    def test_help_says_what_the_command_finds(self) -> None:
        text = self.text()
        self.assertIn(
            "Find groups of images that show the same picture or were shot together.", text
        )
        self.assertIn("sharpest", text)
        self.assertIn("nothing is moved or deleted", text.lower())

    def test_help_lists_the_options(self) -> None:
        text = self.text()
        for word in (
            "SOURCES",
            "--dir",
            "--pattern",
            "--recursive",
            "--distance",
            "--within",
            "--all",
            "--best",
            "--json",
        ):
            self.assertIn(word, text)

    def test_the_option_help_texts(self) -> None:
        text = self.text()
        self.assertIn(
            "Most differing hash bits (0-64) for two images to count as the same picture.", text
        )
        self.assertIn("[default: 8]", text)
        self.assertIn(
            "Also group shots taken at most this far apart, such as 10s; "
            "uses the EXIF capture time.",
            text,
        )
        self.assertIn("Also list the images that are in no group.", text)
        self.assertIn(
            "Print only the paths to keep: the sharpest image of each group, "
            "then every image in no group.",
            text,
        )

    def test_the_command_writes_nothing_so_it_has_no_output_options(self) -> None:
        text = self.text()
        self.assertIn("--within", text)
        for flag in ("--outdir", "--overwrite", "--dry-run", "--output"):
            self.assertNotIn(flag, text)


# --- the MCP tool --------------------------------------------------------------------------------------------------------


class ToolTests(TempDirCase):
    def spec(self, name: str = "image_similar"):  # noqa: ANN202
        return {spec.name: spec for spec in _mcp_tools.tools()}[name]

    def test_image_similar_is_offered_as_a_read_tool_for_the_command(self) -> None:
        entry = _mcp_tools.EXPOSED["image_similar"]
        self.assertEqual(entry.path, "image similar")
        self.assertEqual(entry.kind, "read")
        self.assertEqual(entry.leave_out, frozenset())

    def test_the_schema_offers_the_options_with_their_types(self) -> None:
        schema = self.spec().schema
        properties = schema["properties"]
        self.assertEqual(
            set(properties),
            {"sources", "dir", "pattern", "recursive", "distance", "within", "all", "best", "json"},
        )
        self.assertEqual(properties["distance"]["type"], "integer")
        self.assertEqual(properties["within"]["type"], "string")
        for name in ("recursive", "all", "best", "json"):
            self.assertEqual(properties[name]["type"], "boolean")
        self.assertEqual(properties["sources"]["type"], "array")
        self.assertNotIn("required", schema)

    def test_the_description_says_what_it_finds_and_tells_agents_not_to_open_the_photos(
        self,
    ) -> None:
        description = squash(self.spec().description)
        self.assertIn(PHOTOS_NOTE, description)
        self.assertIn(
            "Find groups of images that show the same picture or were shot together.", description
        )

    def test_arguments_become_options_before_the_file_names(self) -> None:
        line = _mcp_tools.argv(
            self.spec(),
            {"sources": ["/x/a.jpg"], "distance": 3, "within": "10s", "all": True, "best": True},
        )
        self.assertEqual(line[:2], ["image", "similar"])
        self.assertIn("--distance=3", line)
        self.assertIn("--within=10s", line)
        self.assertIn("--all", line)
        self.assertIn("--best", line)
        self.assertEqual(line[-2:], ["--", "/x/a.jpg"])

    def test_a_call_returns_the_groups_as_data(self) -> None:
        sharp = self.save("sharp.png", blobs(1, fine=True))
        soft = self.save("soft.png", blobs(1))
        other = self.save("other.png", blobs(2))
        result = _mcp_tools.call(
            "image_similar",
            {"sources": [str(sharp), str(soft), str(other)], "json": True},
        )
        self.assertFalse(result.is_error, result.text)
        self.assertEqual(list(result.data), ["groups", "alone", "no_capture_time"])
        (group,) = result.data["groups"]
        self.assertEqual(group["best"], str(sharp))
        self.assertEqual([entry["path"] for entry in group["files"]], [str(sharp), str(soft)])
        self.assertEqual([entry["path"] for entry in result.data["alone"]], [str(other)])

    def test_a_call_for_a_folder_prints_the_text(self) -> None:
        self.save("a.png", blobs(1, fine=True))
        self.save("b.png", blobs(1))
        result = _mcp_tools.call("image_similar", {"dir": str(self.dir)})
        self.assertFalse(result.is_error, result.text)
        self.assertEqual(result.text.splitlines()[0], "group 1: 2 images, by look")

    def test_a_call_with_best_returns_paths(self) -> None:
        first = self.save("a.png", blobs(1, fine=True))
        self.save("b.png", blobs(1))
        result = _mcp_tools.call("image_similar", {"dir": str(self.dir), "best": True})
        self.assertFalse(result.is_error, result.text)
        self.assertEqual(result.text.splitlines(), [str(first)])

    def test_a_call_with_a_bad_duration_is_an_error(self) -> None:
        path = self.save("a.png", blobs(1))
        result = _mcp_tools.call("image_similar", {"sources": [str(path)], "within": "x"})
        self.assertTrue(result.is_error)
        self.assertIn("is not a duration", result.text)

    def test_a_call_with_a_missing_file_is_an_error(self) -> None:
        result = _mcp_tools.call("image_similar", {"sources": [str(self.dir / "nope.png")]})
        self.assertTrue(result.is_error)
        self.assertIn("File not found", result.text)


if __name__ == "__main__":
    unittest.main()
