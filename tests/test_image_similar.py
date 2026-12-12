"""Tests for finding similar images: the perceptual hash, durations and grouping.

Hashing runs on images built here and is checked against a plain-Python
reference in ``score_fixtures``. Grouping runs on hand-made ``Scores``, so no
files are read. The grouping module is imported inside each test, so a
missing module fails that test alone.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta
import importlib
import io
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from jzr_tools.core import image_measure, pillow_engine
from jzr_tools.core.image_measure import Scores

from score_fixtures import (
    blobs,
    checkerboard,
    exif_with,
    flat,
    formula_image,
    hamming,
    reference_phash,
    stripes,
    with_offset,
)

# Hashes that are 16 bits or more apart from each other.
FAR = [0, 0xFFFF, 0xFFFF0000, 0xFFFF00000000, 0xFFFF000000000000]
FORMULA_HASH = 0xE04A1F3292171FBD
MESSAGE = "--within: 'x' is not a duration; use seconds (10), 10s, 2m, 1h or [H:]MM:SS"


def at(clock: str, day: str = "2026-10-07") -> datetime:
    return datetime.fromisoformat(f"{day}T{clock}")


def item(
    name: str,
    *,
    sharpness: float | None = 10.0,
    hash: int | None = 0,  # noqa: A002
    taken: datetime | None = None,
    offset: timedelta | None = None,
) -> Scores:
    return Scores(
        path=Path(name),
        sharpness=sharpness,
        brightness=50.0,
        highlights=0.0,
        shadows=0.0,
        measured_size=(10, 10),
        taken=taken,
        hash=hash,
        offset=offset,
    )


def names(group_or_items) -> list[str]:  # noqa: ANN001
    members = getattr(group_or_items, "members", group_or_items)
    return [str(member.path) for member in members]


def jpeg_copy(image: Image.Image, quality: int = 70) -> Image.Image:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality)
    buffer.seek(0)
    return Image.open(buffer).convert("L")


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="jzr-similar-")
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name).resolve()

    def save(self, name: str, image: Image.Image, **options: object) -> Path:
        path = self.dir / name
        image.save(path, **options)  # type: ignore[arg-type]
        return path


class SimilarCase(unittest.TestCase):
    @property
    def m(self):  # noqa: ANN201
        return importlib.import_module("jzr_tools.core.image_similar")

    def grouping(self, items, **options):  # noqa: ANN001, ANN201
        return self.m.group_images(items, **options)


# --- the hash ------------------------------------------------------------------------------


class PhashTests(unittest.TestCase):
    def test_the_hash_is_an_int_of_64_bits(self) -> None:
        for image in (blobs(1), flat(100), formula_image(), checkerboard()):
            value = image_measure.phash(image)
            self.assertIsInstance(value, int)
            self.assertGreaterEqual(value, 0)
            self.assertLess(value, 2**64)

    def test_the_hash_follows_the_plain_reference_on_several_images(self) -> None:
        images = {
            "blobs 1": blobs(1),
            "blobs 2": blobs(2),
            "blobs 3 wide": blobs(3, (400, 150)),
            "blobs 4 tall": blobs(4, (90, 300)),
            "checkerboard": checkerboard((256, 192), 16),
            "gradient": Image.linear_gradient("L").resize((256, 192)),
            "formula": formula_image(),
            "odd size": formula_image((101, 37)),
            "tiny": formula_image((10, 7)),
        }
        for label, image in images.items():
            with self.subTest(label):
                self.assertEqual(image_measure.phash(image), reference_phash(image))

    def test_a_fixed_picture_has_a_fixed_hash(self) -> None:
        picture = formula_image()
        self.assertEqual(reference_phash(picture), FORMULA_HASH)
        self.assertEqual(image_measure.phash(picture), FORMULA_HASH)

    def test_hashing_does_not_change_the_image(self) -> None:
        picture = formula_image()
        before = picture.tobytes()
        image_measure.phash(picture)
        self.assertEqual(picture.tobytes(), before)
        self.assertEqual(picture.size, (64, 48))

    def test_copies_of_one_picture_stay_within_two_bits(self) -> None:
        original = blobs(1)
        copies = {
            "jpeg q70": jpeg_copy(original),
            "half size": original.resize((128, 96), Image.Resampling.LANCZOS),
            "320 wide": original.resize((320, 240), Image.Resampling.LANCZOS),
            "brighter by 20": original.point(lambda level: min(255, level + 20)),
            "fine detail added": blobs(1, fine=True),
        }
        base = image_measure.phash(original)
        for label, copy in copies.items():
            with self.subTest(label):
                self.assertLessEqual(hamming(base, image_measure.phash(copy)), 2)

    def test_different_pictures_are_more_than_eight_bits_apart(self) -> None:
        pictures = {
            "checkerboard": checkerboard((256, 192), 16),
            "gradient": Image.linear_gradient("L").resize((256, 192)),
            "noise seed 1": blobs(1),
            "noise seed 2": blobs(2),
        }
        hashes = {label: image_measure.phash(image) for label, image in pictures.items()}
        labels = list(hashes)
        for index, first in enumerate(labels):
            for second in labels[index + 1 :]:
                with self.subTest(first=first, second=second):
                    self.assertGreater(hamming(hashes[first], hashes[second]), 8)


# --- the capture offset -------------------------------------------------------------------------


class CaptureOffsetTests(unittest.TestCase):
    def offset(self, text: str | None):  # noqa: ANN202
        exif = exif_with(taken="2026:10:07 14:14:42")
        if text is not None:
            with_offset(exif, text)
        return image_measure.capture_offset(exif)

    def test_signed_hours_and_minutes_become_a_timedelta(self) -> None:
        self.assertEqual(self.offset("+07:00"), timedelta(hours=7))
        self.assertEqual(self.offset("-03:30"), -timedelta(hours=3, minutes=30))
        self.assertEqual(self.offset("+05:45"), timedelta(hours=5, minutes=45))

    def test_a_zero_offset_is_a_value_and_not_missing(self) -> None:
        result = self.offset("+00:00")
        self.assertIsNotNone(result)
        self.assertEqual(result, timedelta(0))

    def test_anything_else_gives_none(self) -> None:
        for text in (None, "", "Z", "UTC", "+0700", "07:00", "abc", "+07", "+07:00:00"):
            with self.subTest(text=text):
                self.assertIsNone(self.offset(text))

    def test_exif_without_any_details_gives_none(self) -> None:
        self.assertIsNone(image_measure.capture_offset(Image.Exif()))


# --- Scores and scoring with a hash ---------------------------------------------------------------


class ScoresFieldTests(unittest.TestCase):
    def test_seven_positional_arguments_still_build_scores_without_a_hash(self) -> None:
        scores = Scores(Path("a.png"), 1.0, 2.0, 3.0, 4.0, (5, 6), None)
        self.assertIsNone(scores.hash)
        self.assertIsNone(scores.offset)

    def test_the_hash_and_offset_follow_the_capture_time(self) -> None:
        offset = timedelta(hours=2)
        scores = Scores(Path("a.png"), 1.0, 2.0, 3.0, 4.0, (5, 6), None, 77, offset)
        self.assertEqual(scores.hash, 77)
        self.assertEqual(scores.offset, offset)

    def test_the_score_json_keeps_its_keys_with_a_hash_set(self) -> None:
        scores = Scores(Path("a.png"), 1.0, 2.0, 3.0, 4.0, (5, 6), None, 77, timedelta(hours=2))
        self.assertEqual(
            list(scores.as_dict()),
            ["path", "sharpness", "brightness", "highlights", "shadows", "measured_size", "taken"],
        )


class ScoreWithHashTests(TempDirCase):
    def test_a_file_scored_with_a_hash_has_the_hash_of_its_grey_picture(self) -> None:
        picture = blobs(1)
        path = self.save("a.png", picture)
        scores = image_measure.score_file(path, with_hash=True)
        self.assertEqual(scores.hash, reference_phash(picture))

    def test_without_with_hash_the_hash_and_offset_stay_empty(self) -> None:
        exif = with_offset(exif_with(taken="2026:10:07 14:14:42"), "+07:00")
        path = self.save("a.jpg", blobs(1), exif=exif)
        scores = image_measure.score_file(path)
        self.assertIsNone(scores.hash)
        self.assertIsNone(scores.offset)
        self.assertEqual(scores.taken, at("14:14:42"))

    def test_with_hash_the_offset_is_read_from_the_file(self) -> None:
        exif = with_offset(exif_with(taken="2026:10:07 14:14:42"), "+07:00")
        path = self.save("a.jpg", blobs(1), exif=exif)
        scores = image_measure.score_file(path, with_hash=True)
        self.assertEqual(scores.offset, timedelta(hours=7))
        self.assertEqual(scores.taken, at("14:14:42"))

    def test_a_file_without_an_offset_has_none(self) -> None:
        path = self.save("a.jpg", blobs(1), exif=exif_with(taken="2026:10:07 14:14:42"))
        self.assertIsNone(image_measure.score_file(path, with_hash=True).offset)

    def test_a_large_picture_hashes_like_the_picture_itself(self) -> None:
        picture = blobs(2, (2048, 1536))
        path = self.save("big.png", picture)
        scores = image_measure.score_file(path, with_hash=True)
        self.assertEqual(scores.measured_size, (1024, 768))
        self.assertLessEqual(hamming(scores.hash, reference_phash(picture)), 2)

    def test_a_turned_photo_is_hashed_upright(self) -> None:
        picture = blobs(3, (240, 120))
        path = self.save("turned.jpg", picture, exif=exif_with(orientation=6))
        upright = picture.transpose(Image.Transpose.ROTATE_270)
        scores = image_measure.score_file(path, with_hash=True)
        self.assertEqual(scores.measured_size, (120, 240))
        self.assertLessEqual(hamming(scores.hash, reference_phash(upright)), 2)
        self.assertGreater(hamming(scores.hash, reference_phash(picture)), 8)

    def test_score_files_with_a_hash_keeps_order_and_failures(self) -> None:
        first = self.save("one.png", blobs(1))
        broken = self.dir / "bad.jpg"
        broken.write_bytes(b"not an image" * 10)
        second = self.save("two.png", blobs(2))
        results = image_measure.score_files([first, broken, second], workers=2, with_hash=True)
        self.assertIsInstance(results[1], pillow_engine.ConversionError)
        self.assertEqual(results[0].path, first)
        self.assertEqual(results[2].path, second)
        self.assertEqual(results[0].hash, reference_phash(blobs(1)))
        self.assertEqual(results[2].hash, reference_phash(blobs(2)))

    def test_score_files_without_with_hash_gives_no_hashes(self) -> None:
        path = self.save("one.png", blobs(1))
        (result,) = image_measure.score_files([path])
        self.assertIsNone(result.hash)

    def test_scoring_with_a_hash_does_not_change_the_other_numbers(self) -> None:
        path = self.save("s.png", stripes(100, 140))
        plain = image_measure.score_file(path)
        hashed = image_measure.score_file(path, with_hash=True)
        self.assertEqual(plain.as_dict(), hashed.as_dict())


# --- durations -----------------------------------------------------------------------------------


class ParseDurationTests(SimilarCase):
    def test_plain_numbers_are_seconds(self) -> None:
        self.assertEqual(self.m.parse_duration("10"), 10)
        self.assertEqual(self.m.parse_duration("2.5"), 2.5)

    def test_a_number_with_a_unit_letter(self) -> None:
        self.assertEqual(self.m.parse_duration("10s"), 10)
        self.assertEqual(self.m.parse_duration("2m"), 120)
        self.assertEqual(self.m.parse_duration("1h"), 3600)
        self.assertEqual(self.m.parse_duration("1.5m"), 90)

    def test_clock_forms(self) -> None:
        self.assertEqual(self.m.parse_duration("1:30"), 90)
        self.assertEqual(self.m.parse_duration("0:01:30.5"), 90.5)

    def test_letter_case_and_outer_spaces_are_ignored(self) -> None:
        self.assertEqual(self.m.parse_duration("10S"), 10)
        self.assertEqual(self.m.parse_duration("2M"), 120)
        self.assertEqual(self.m.parse_duration("1H"), 3600)
        self.assertEqual(self.m.parse_duration("  10s "), 10)

    def test_the_result_is_a_float(self) -> None:
        self.assertIsInstance(self.m.parse_duration("10"), float)
        self.assertIsInstance(self.m.parse_duration("2m"), float)

    def test_bad_input_raises_a_value_error(self) -> None:
        for text in ("", "-1", "10x", "abc", "1:75"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.m.parse_duration(text)

    def test_the_error_message_says_what_is_accepted(self) -> None:
        with self.assertRaises(ValueError) as caught:
            self.m.parse_duration("x")
        self.assertEqual(str(caught.exception), MESSAGE)

    def test_the_error_message_quotes_the_text_given(self) -> None:
        with self.assertRaises(ValueError) as caught:
            self.m.parse_duration("10x")
        self.assertIn("'10x' is not a duration", str(caught.exception))


# --- links by look -----------------------------------------------------------------------------------


class LookLinkTests(SimilarCase):
    def test_hashes_within_the_distance_form_a_group_and_those_beyond_do_not(self) -> None:
        near = item("near.png", hash=0b11111111)  # 8 bits from zero
        edge = item("edge.png", hash=0b111111111 << 20)  # 9 bits from zero, 17 from near
        result = self.grouping([item("zero.png", hash=0), near, edge])
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(sorted(names(result.groups[0])), ["near.png", "zero.png"])
        self.assertEqual(names(result.alone), ["edge.png"])

    def test_the_default_distance_is_eight(self) -> None:
        pair = [item("a.png", hash=0), item("b.png", hash=(1 << 8) - 1)]
        self.assertEqual(len(self.grouping(pair).groups), 1)
        pair = [item("a.png", hash=0), item("b.png", hash=(1 << 9) - 1)]
        self.assertEqual(len(self.grouping(pair).groups), 0)

    def test_the_distance_argument_moves_the_limit(self) -> None:
        pair = [item("a.png", hash=0), item("b.png", hash=0b11111)]
        self.assertEqual(len(self.grouping(pair, distance=5).groups), 1)
        self.assertEqual(len(self.grouping(pair, distance=4).groups), 0)
        self.assertEqual(len(self.grouping(pair, distance=64).groups), 1)

    def test_distance_zero_links_identical_hashes_only(self) -> None:
        items = [
            item("a.png", hash=0x1234),
            item("b.png", hash=0x1234),
            item("c.png", hash=0x1235),
        ]
        result = self.grouping(items, distance=0)
        self.assertEqual([sorted(names(group)) for group in result.groups], [["a.png", "b.png"]])
        self.assertEqual(names(result.alone), ["c.png"])

    def test_links_chain_through_a_middle_image(self) -> None:
        first, second, third = 0, (1 << 5) - 1, (1 << 10) - 1
        self.assertEqual(hamming(first, third), 10)
        result = self.grouping(
            [item("a.png", hash=first), item("b.png", hash=second), item("c.png", hash=third)],
            distance=5,
        )
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(sorted(names(result.groups[0])), ["a.png", "b.png", "c.png"])
        self.assertEqual(result.alone, ())

    def test_separate_looks_make_separate_groups_and_leave_the_rest_alone(self) -> None:
        items = [
            item("a1.png", hash=FAR[1]),
            item("a2.png", hash=FAR[1] ^ 0b11),
            item("b1.png", hash=FAR[2]),
            item("b2.png", hash=FAR[2]),
            item("lone.png", hash=FAR[3]),
        ]
        result = self.grouping(items)
        self.assertEqual(
            sorted(sorted(names(group)) for group in result.groups),
            [["a1.png", "a2.png"], ["b1.png", "b2.png"]],
        )
        self.assertEqual(names(result.alone), ["lone.png"])

    def test_every_image_is_in_exactly_one_place(self) -> None:
        items = [item(f"{index}.png", hash=FAR[index % 3]) for index in range(9)]
        result = self.grouping(items)
        placed = [name for group in result.groups for name in names(group)] + names(result.alone)
        self.assertEqual(sorted(placed), sorted(names(items)))

    def test_no_images_give_an_empty_result(self) -> None:
        result = self.grouping([])
        self.assertEqual(result.groups, ())
        self.assertEqual(result.alone, ())
        self.assertEqual(result.no_capture_time, ())

    def test_one_image_is_alone(self) -> None:
        result = self.grouping([item("a.png")])
        self.assertEqual(result.groups, ())
        self.assertEqual(names(result.alone), ["a.png"])

    def test_an_image_without_a_hash_links_to_nothing_by_look(self) -> None:
        result = self.grouping([item("a.png", hash=0), item("b.png", hash=None)])
        self.assertEqual(result.groups, ())
        self.assertEqual(len(result.alone), 2)

    def test_the_result_types(self) -> None:
        result = self.grouping([item("a.png"), item("b.png")])
        self.assertIsInstance(result.groups, tuple)
        self.assertIsInstance(result.alone, tuple)
        self.assertIsInstance(result.no_capture_time, tuple)
        self.assertIsInstance(result.groups[0].members, tuple)
        self.assertIsInstance(result.groups[0].linked_by, tuple)

    def test_the_results_are_frozen(self) -> None:
        result = self.grouping([item("a.png"), item("b.png")])
        with self.assertRaises(FrozenInstanceError):
            result.groups = ()  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            result.groups[0].linked_by = ()  # type: ignore[misc]


# --- links by time ----------------------------------------------------------------------------------------


class TimeLinkTests(SimilarCase):
    def shots(self, *clocks: str) -> list[Scores]:
        return [
            item(f"s{index}.png", hash=FAR[index % len(FAR)], taken=at(clock))
            for index, clock in enumerate(clocks)
        ]

    def test_without_within_time_links_nothing(self) -> None:
        result = self.grouping(self.shots("12:00:00", "12:00:01"))
        self.assertEqual(result.groups, ())
        self.assertEqual(len(result.alone), 2)

    def test_shots_within_the_duration_form_a_group(self) -> None:
        result = self.grouping(self.shots("12:00:00", "12:00:05", "12:30:00"), within=10)
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(sorted(names(result.groups[0])), ["s0.png", "s1.png"])
        self.assertEqual(names(result.alone), ["s2.png"])

    def test_a_gap_equal_to_the_duration_still_links(self) -> None:
        result = self.grouping(self.shots("12:00:00", "12:00:10"), within=10)
        self.assertEqual(len(result.groups), 1)

    def test_a_gap_a_little_over_the_duration_does_not_link(self) -> None:
        items = [
            item("a.png", hash=FAR[0], taken=at("12:00:00")),
            item("b.png", hash=FAR[1], taken=datetime.fromisoformat("2026-10-07T12:00:10.500")),
        ]
        self.assertEqual(self.grouping(items, within=10).groups, ())
        self.assertEqual(len(self.grouping(items, within=10.5).groups), 1)

    def test_links_follow_consecutive_gaps_so_a_burst_chains(self) -> None:
        # 0 to 16 seconds is more than 10, but each step is 8.
        result = self.grouping(self.shots("12:00:00", "12:00:08", "12:00:16"), within=10)
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(len(result.groups[0].members), 3)

    def test_a_gap_larger_than_the_duration_splits_a_burst(self) -> None:
        result = self.grouping(
            self.shots("12:00:00", "12:00:08", "12:00:30", "12:00:36"), within=10
        )
        self.assertEqual(
            sorted(sorted(names(group)) for group in result.groups),
            [["s0.png", "s1.png"], ["s2.png", "s3.png"]],
        )

    def test_the_input_order_does_not_matter(self) -> None:
        shots = self.shots("12:00:00", "12:00:08", "12:00:16", "13:00:00")
        result = self.grouping([shots[3], shots[1], shots[2], shots[0]], within=10)
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(sorted(names(result.groups[0])), ["s0.png", "s1.png", "s2.png"])

    def test_shots_on_different_days_at_the_same_clock_time_do_not_link(self) -> None:
        items = [
            item("a.png", hash=FAR[0], taken=at("12:00:00", "2026-10-07")),
            item("b.png", hash=FAR[1], taken=at("12:00:00", "2026-10-08")),
        ]
        self.assertEqual(self.grouping(items, within=60).groups, ())

    def test_a_file_without_a_time_is_alone_by_time(self) -> None:
        items = [
            item("timed.png", hash=FAR[0], taken=at("12:00:00")),
            item("none1.png", hash=FAR[1]),
            item("none2.png", hash=FAR[2]),
        ]
        result = self.grouping(items, within=3600)
        self.assertEqual(result.groups, ())
        self.assertEqual(sorted(names(result.alone)), ["none1.png", "none2.png", "timed.png"])

    def test_a_file_without_a_time_still_joins_by_look(self) -> None:
        items = [
            item("timed.png", hash=FAR[1], taken=at("12:00:00")),
            item("untimed.png", hash=FAR[1]),
        ]
        result = self.grouping(items, within=10)
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(sorted(names(result.groups[0])), ["timed.png", "untimed.png"])

    def test_an_untimed_file_does_not_break_a_chain_of_timed_ones(self) -> None:
        items = [
            item("a.png", hash=FAR[0], taken=at("12:00:00")),
            item("mid.png", hash=FAR[1]),
            item("b.png", hash=FAR[2], taken=at("12:00:05")),
        ]
        result = self.grouping(items, within=10)
        self.assertEqual([sorted(names(group)) for group in result.groups], [["a.png", "b.png"]])
        self.assertEqual(names(result.alone), ["mid.png"])

    def test_the_capture_time_of_untimed_files_is_listed_sorted_by_path(self) -> None:
        items = [
            item("z.png", hash=FAR[0]),
            item("a.png", hash=FAR[1]),
            item("t.png", hash=FAR[2], taken=at("12:00:00")),
            item("m.png", hash=FAR[3]),
        ]
        expected = (Path("a.png"), Path("m.png"), Path("z.png"))
        self.assertEqual(self.grouping(items).no_capture_time, expected)
        self.assertEqual(self.grouping(items, within=10).no_capture_time, expected)

    def test_untimed_files_inside_groups_are_still_listed_as_untimed(self) -> None:
        items = [item("a.png", hash=0), item("b.png", hash=0)]
        result = self.grouping(items)
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(result.no_capture_time, (Path("a.png"), Path("b.png")))


# --- how a group was linked ------------------------------------------------------------------------------


class LinkedByTests(SimilarCase):
    def test_a_look_group(self) -> None:
        result = self.grouping([item("a.png", hash=FAR[1]), item("b.png", hash=FAR[1])])
        self.assertEqual(result.groups[0].linked_by, ("look",))

    def test_a_look_group_stays_by_look_when_within_is_given(self) -> None:
        items = [
            item("a.png", hash=FAR[1], taken=at("08:00:00")),
            item("b.png", hash=FAR[1], taken=at("12:00:00")),
        ]
        result = self.grouping(items, within=10)
        self.assertEqual(result.groups[0].linked_by, ("look",))

    def test_a_time_group(self) -> None:
        items = [
            item("a.png", hash=FAR[1], taken=at("12:00:00")),
            item("b.png", hash=FAR[2], taken=at("12:00:05")),
        ]
        result = self.grouping(items, within=10)
        self.assertEqual(result.groups[0].linked_by, ("time",))

    def test_a_group_joined_by_both_kinds_lists_look_then_time(self) -> None:
        items = [
            item("a.png", hash=FAR[1], taken=at("08:00:00")),
            item("b.png", hash=FAR[1], taken=at("12:00:00")),
            item("c.png", hash=FAR[2], taken=at("12:00:05")),
        ]
        result = self.grouping(items, within=10)
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(sorted(names(result.groups[0])), ["a.png", "b.png", "c.png"])
        self.assertEqual(result.groups[0].linked_by, ("look", "time"))


# --- offsets ---------------------------------------------------------------------------------------------


class OffsetTests(SimilarCase):
    def test_when_every_timed_image_has_an_offset_times_are_compared_in_utc(self) -> None:
        # 14:00:00 at +07:00 and 07:00:05 at +00:00 are 5 seconds apart in UTC.
        items = [
            item("a.png", hash=FAR[1], taken=at("14:00:00"), offset=timedelta(hours=7)),
            item("b.png", hash=FAR[2], taken=at("07:00:05"), offset=timedelta(0)),
        ]
        result = self.grouping(items, within=10)
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(result.groups[0].linked_by, ("time",))

    def test_offsets_can_also_pull_clock_times_that_look_close_apart(self) -> None:
        items = [
            item("a.png", hash=FAR[1], taken=at("14:00:00"), offset=timedelta(hours=7)),
            item("b.png", hash=FAR[2], taken=at("14:00:05"), offset=timedelta(0)),
        ]
        self.assertEqual(self.grouping(items, within=10).groups, ())

    def test_one_timed_image_without_an_offset_means_clock_times_are_compared(self) -> None:
        items = [
            item("a.png", hash=FAR[1], taken=at("14:00:00"), offset=timedelta(hours=7)),
            item("b.png", hash=FAR[2], taken=at("07:00:05"), offset=timedelta(0)),
            item("c.png", hash=FAR[3], taken=at("20:00:00")),
        ]
        result = self.grouping(items, within=10)
        self.assertEqual(result.groups, ())
        local = [
            item("a.png", hash=FAR[1], taken=at("14:00:00"), offset=timedelta(hours=7)),
            item("b.png", hash=FAR[2], taken=at("14:00:05"), offset=None),
        ]
        self.assertEqual(len(self.grouping(local, within=10).groups), 1)

    def test_an_image_without_a_time_does_not_stop_offsets_from_being_used(self) -> None:
        items = [
            item("a.png", hash=FAR[1], taken=at("14:00:00"), offset=timedelta(hours=7)),
            item("b.png", hash=FAR[2], taken=at("07:00:05"), offset=timedelta(0)),
            item("none.png", hash=FAR[3]),
        ]
        result = self.grouping(items, within=10)
        self.assertEqual([sorted(names(group)) for group in result.groups], [["a.png", "b.png"]])

    def test_offsets_are_ignored_when_within_is_not_given(self) -> None:
        items = [
            item("a.png", hash=FAR[1], taken=at("14:00:00"), offset=timedelta(hours=7)),
            item("b.png", hash=FAR[2], taken=at("07:00:05"), offset=timedelta(0)),
        ]
        self.assertEqual(self.grouping(items).groups, ())


# --- order -----------------------------------------------------------------------------------------------


class OrderTests(SimilarCase):
    def test_members_go_from_sharpest_to_softest(self) -> None:
        items = [
            item("soft.png", sharpness=5.0),
            item("sharp.png", sharpness=80.0),
            item("mid.png", sharpness=20.0),
        ]
        group = self.grouping(items).groups[0]
        self.assertEqual(names(group), ["sharp.png", "mid.png", "soft.png"])
        self.assertEqual(str(group.best.path), "sharp.png")

    def test_ties_go_to_the_earlier_shot_then_a_missing_time_then_the_path(self) -> None:
        items = [
            item("a.png", sharpness=50.0, taken=at("10:00:05")),
            item("b.png", sharpness=50.0, taken=at("10:00:01")),
            item("c.png", sharpness=80.0, taken=at("10:00:09")),
            item("0.png", sharpness=50.0),
            item("1.png", sharpness=50.0),
        ]
        group = self.grouping(items).groups[0]
        self.assertEqual(names(group), ["c.png", "b.png", "a.png", "0.png", "1.png"])

    def test_ties_with_the_same_time_go_by_path(self) -> None:
        items = [
            item("b.png", sharpness=7.0, taken=at("10:00:00")),
            item("a.png", sharpness=7.0, taken=at("10:00:00")),
        ]
        self.assertEqual(names(self.grouping(items).groups[0]), ["a.png", "b.png"])

    def test_a_missing_sharpness_goes_last(self) -> None:
        items = [
            item("unknown.png", sharpness=None, taken=at("09:00:00")),
            item("zero.png", sharpness=0.0, taken=at("11:00:00")),
            item("some.png", sharpness=3.0, taken=at("12:00:00")),
        ]
        self.assertEqual(
            names(self.grouping(items).groups[0]), ["some.png", "zero.png", "unknown.png"]
        )

    def test_groups_go_by_their_earliest_capture_time(self) -> None:
        items = [
            item("late1.png", hash=FAR[1], taken=at("11:00:00")),
            item("late2.png", hash=FAR[1], taken=at("11:00:30")),
            item("early1.png", hash=FAR[2], taken=at("09:30:00")),
            item("early2.png", hash=FAR[2], taken=at("12:00:00")),
        ]
        result = self.grouping(items)
        self.assertEqual(
            [sorted(names(group)) for group in result.groups],
            [["early1.png", "early2.png"], ["late1.png", "late2.png"]],
        )

    def test_a_group_with_no_capture_time_comes_after_the_rest(self) -> None:
        items = [
            item("a1.png", hash=FAR[1]),
            item("a2.png", hash=FAR[1]),
            item("z1.png", hash=FAR[2], taken=at("23:00:00")),
            item("z2.png", hash=FAR[2], taken=at("23:30:00")),
        ]
        result = self.grouping(items)
        self.assertEqual(
            [sorted(names(group)) for group in result.groups],
            [["z1.png", "z2.png"], ["a1.png", "a2.png"]],
        )

    def test_groups_with_the_same_earliest_time_go_by_smallest_member_path(self) -> None:
        items = [
            item("m1.png", hash=FAR[1], taken=at("10:00:00")),
            item("m2.png", hash=FAR[1], taken=at("10:05:00")),
            item("b1.png", hash=FAR[2], taken=at("10:00:00")),
            item("q2.png", hash=FAR[2], taken=at("10:07:00")),
        ]
        result = self.grouping(items)
        self.assertEqual(
            [sorted(names(group)) for group in result.groups],
            [["b1.png", "q2.png"], ["m1.png", "m2.png"]],
        )

    def test_groups_without_times_go_by_smallest_member_path(self) -> None:
        items = [
            item("p1.png", hash=FAR[1]),
            item("p2.png", hash=FAR[1]),
            item("c1.png", hash=FAR[2]),
            item("c2.png", hash=FAR[2]),
        ]
        result = self.grouping(items)
        self.assertEqual(
            [sorted(names(group)) for group in result.groups],
            [["c1.png", "c2.png"], ["p1.png", "p2.png"]],
        )

    def test_alone_images_go_by_time_then_path_and_untimed_ones_last(self) -> None:
        items = [
            item("z.png", hash=FAR[0]),
            item("b.png", hash=FAR[1], taken=at("10:00:00")),
            item("a.png", hash=FAR[2]),
            item("c.png", hash=FAR[3], taken=at("09:00:00")),
            item("a_same.png", hash=FAR[4], taken=at("10:00:00")),
        ]
        self.assertEqual(
            names(self.grouping(items).alone),
            ["c.png", "a_same.png", "b.png", "a.png", "z.png"],
        )

    def test_the_first_and_last_capture_times_of_a_group(self) -> None:
        items = [
            item("a.png", taken=at("12:00:05")),
            item("b.png", taken=at("12:00:01")),
            item("c.png"),
            item("d.png", taken=at("12:00:09")),
        ]
        group = self.grouping(items).groups[0]
        self.assertEqual(group.first_taken, at("12:00:01"))
        self.assertEqual(group.last_taken, at("12:00:09"))

    def test_a_group_with_no_capture_time_has_no_first_or_last(self) -> None:
        group = self.grouping([item("a.png"), item("b.png")]).groups[0]
        self.assertIsNone(group.first_taken)
        self.assertIsNone(group.last_taken)


# --- data and paths ----------------------------------------------------------------------------------------


class DictTests(SimilarCase):
    def build(self):  # noqa: ANN202
        items = [
            item(
                "burst/b.heic",
                sharpness=55.84,
                hash=0xD4BE7A938345683A,
                taken=datetime(2026, 10, 7, 14, 14, 45, 365000),
            ),
            item(
                "burst/a.heic",
                sharpness=52.0,
                hash=0xD4BE7A938345683B,
                taken=datetime(2026, 10, 7, 14, 14, 42, 874000),
            ),
            item("solo.png", sharpness=3.04, hash=5),
            item("odd.png", sharpness=None, hash=None, taken=at("08:00:00")),
        ]
        return self.grouping(items)

    def test_the_dictionary_has_the_documented_shape(self) -> None:
        document = self.m.grouping_as_dict(self.build())
        self.assertEqual(list(document), ["groups", "alone", "no_capture_time"])
        (group,) = document["groups"]
        self.assertEqual(list(group), ["linked_by", "first_taken", "last_taken", "best", "files"])
        self.assertEqual(group["linked_by"], ["look"])
        self.assertEqual(group["first_taken"], "2026-10-07T14:14:42.874")
        self.assertEqual(group["last_taken"], "2026-10-07T14:14:45.365")
        self.assertEqual(group["best"], str(Path("burst/b.heic")))
        self.assertEqual(
            group["files"],
            [
                {
                    "path": str(Path("burst/b.heic")),
                    "taken": "2026-10-07T14:14:45.365",
                    "sharpness": 55.8,
                    "hash": "d4be7a938345683a",
                },
                {
                    "path": str(Path("burst/a.heic")),
                    "taken": "2026-10-07T14:14:42.874",
                    "sharpness": 52.0,
                    "hash": "d4be7a938345683b",
                },
            ],
        )
        self.assertEqual(list(group["files"][0]), ["path", "taken", "sharpness", "hash"])

    def test_alone_images_have_the_same_fields_and_missing_values_are_null(self) -> None:
        document = self.m.grouping_as_dict(self.build())
        self.assertEqual(
            document["alone"],
            [
                {
                    "path": "odd.png",
                    "taken": "2026-10-07T08:00:00",
                    "sharpness": None,
                    "hash": None,
                },
                {"path": "solo.png", "taken": None, "sharpness": 3.0, "hash": "0000000000000005"},
            ],
        )

    def test_the_images_without_a_capture_time_are_listed_by_path(self) -> None:
        document = self.m.grouping_as_dict(self.build())
        self.assertEqual(document["no_capture_time"], ["solo.png"])

    def test_an_empty_grouping_has_three_empty_lists(self) -> None:
        document = self.m.grouping_as_dict(self.grouping([]))
        self.assertEqual(document, {"groups": [], "alone": [], "no_capture_time": []})

    def test_hashes_are_sixteen_lower_case_hex_digits(self) -> None:
        result = self.grouping([item("a.png", hash=0xABC), item("b.png", hash=FAR[4] | 0xABC)])
        document = self.m.grouping_as_dict(result)
        self.assertEqual(
            sorted(entry["hash"] for entry in document["alone"]),
            ["0000000000000abc", "ffff000000000abc"],
        )

    def test_the_dictionary_can_be_written_as_json(self) -> None:
        import json

        text = json.dumps(self.m.grouping_as_dict(self.build()))
        self.assertIn("d4be7a938345683a", text)


class BestPathsTests(SimilarCase):
    def test_each_groups_best_comes_first_then_every_alone_image(self) -> None:
        items = [
            item("g2_soft.png", sharpness=1.0, hash=FAR[2], taken=at("12:00:00")),
            item("g2_sharp.png", sharpness=9.0, hash=FAR[2], taken=at("12:00:01")),
            item("g1_soft.png", sharpness=2.0, hash=FAR[1], taken=at("09:00:00")),
            item("g1_sharp.png", sharpness=8.0, hash=FAR[1], taken=at("09:00:01")),
            item("lone_b.png", hash=FAR[3]),
            item("lone_a.png", hash=FAR[4], taken=at("07:00:00")),
        ]
        paths = self.m.best_paths(self.grouping(items))
        self.assertEqual(
            paths,
            [
                Path("g1_sharp.png"),
                Path("g2_sharp.png"),
                Path("lone_a.png"),
                Path("lone_b.png"),
            ],
        )
        self.assertTrue(all(isinstance(path, Path) for path in paths))

    def test_nothing_to_keep_gives_an_empty_list(self) -> None:
        self.assertEqual(self.m.best_paths(self.grouping([])), [])


# --- the text ------------------------------------------------------------------------------------------------


class LinesTests(SimilarCase):
    def lines(self, items, *, show_alone=False, within=None):  # noqa: ANN001, ANN201
        result = self.grouping(items, within=within)
        return self.m.group_lines(result, show_alone=show_alone, within_given=within is not None)

    def test_a_group_has_a_header_its_members_and_a_summary(self) -> None:
        items = [
            item(
                "20261007_141442_IMG_3927.HEIC", sharpness=52.2, hash=FAR[1], taken=at("14:14:42")
            ),
            item(
                "20261007_141445_IMG_3928.HEIC", sharpness=55.8, hash=FAR[2], taken=at("14:14:45")
            ),
            item(
                "20261007_141454_IMG_3929.HEIC", sharpness=10.0, hash=FAR[3], taken=at("14:14:54")
            ),
            item("other.png", sharpness=1.0, hash=FAR[4]),
        ]
        self.assertEqual(
            self.lines(items, within=10),
            [
                "group 1: 3 images, 14:14:42-14:14:54, by time",
                "  20261007_141445_IMG_3928.HEIC  sharpness 56  sharpest",
                "  20261007_141442_IMG_3927.HEIC  sharpness 52",
                "  20261007_141454_IMG_3929.HEIC  sharpness 10",
                "4 images: 1 group, 1 alone, 1 had no capture time",
            ],
        )

    def test_groups_are_numbered_in_order(self) -> None:
        items = [
            item("a1.png", hash=FAR[1], taken=at("10:00:00")),
            item("a2.png", hash=FAR[1], taken=at("10:00:03")),
            item("b1.png", hash=FAR[2], taken=at("11:00:00")),
            item("b2.png", hash=FAR[2], taken=at("11:00:04")),
        ]
        headers = [line for line in self.lines(items) if line.startswith("group")]
        self.assertEqual(
            headers,
            [
                "group 1: 2 images, 10:00:00-10:00:03, by look",
                "group 2: 2 images, 11:00:00-11:00:04, by look",
            ],
        )

    def test_the_header_says_by_look_by_time_or_by_time_and_look(self) -> None:
        look = [item("a.png", hash=FAR[1]), item("b.png", hash=FAR[1])]
        self.assertEqual(self.lines(look)[0], "group 1: 2 images, by look")
        time = [
            item("a.png", hash=FAR[1], taken=at("12:00:00")),
            item("b.png", hash=FAR[2], taken=at("12:00:01")),
        ]
        self.assertEqual(
            self.lines(time, within=10)[0], "group 1: 2 images, 12:00:00-12:00:01, by time"
        )
        both = [
            item("a.png", hash=FAR[1], taken=at("08:00:00")),
            item("b.png", hash=FAR[1], taken=at("12:00:00")),
            item("c.png", hash=FAR[2], taken=at("12:00:05")),
        ]
        self.assertEqual(
            self.lines(both, within=10)[0],
            "group 1: 3 images, 08:00:00-12:00:05, by time and look",
        )

    def test_one_time_is_shown_when_both_ends_are_the_same_second(self) -> None:
        items = [
            item("a.png", hash=FAR[1], taken=datetime(2026, 10, 7, 14, 14, 42, 100000)),
            item("b.png", hash=FAR[2], taken=datetime(2026, 10, 7, 14, 14, 42, 900000)),
        ]
        self.assertEqual(self.lines(items, within=5)[0], "group 1: 2 images, 14:14:42, by time")

    def test_the_time_range_gets_dates_when_the_ends_are_on_different_days(self) -> None:
        items = [
            item("a.png", hash=FAR[1], taken=at("23:59:50", "2026-10-07")),
            item("b.png", hash=FAR[2], taken=at("00:00:12", "2026-10-08")),
        ]
        self.assertEqual(
            self.lines(items, within=30)[0],
            "group 1: 2 images, 2026-10-07 23:59:50-2026-10-08 00:00:12, by time",
        )

    def test_the_time_range_covers_the_members_that_have_a_time(self) -> None:
        items = [
            item("a.png", hash=FAR[1], taken=at("10:00:00")),
            item("b.png", hash=FAR[1]),
            item("c.png", hash=FAR[1], taken=at("10:00:07")),
        ]
        self.assertEqual(self.lines(items)[0], "group 1: 3 images, 10:00:00-10:00:07, by look")

    def test_a_missing_sharpness_prints_a_dash_and_is_not_marked_sharpest(self) -> None:
        items = [item("a.png", sharpness=None), item("b.png", sharpness=None)]
        lines = self.lines(items)
        self.assertEqual(lines[1], "  a.png  sharpness -")
        self.assertEqual(lines[2], "  b.png  sharpness -")

    def test_a_group_whose_best_has_a_sharpness_marks_only_that_one(self) -> None:
        items = [item("a.png", sharpness=None), item("b.png", sharpness=4.0)]
        lines = self.lines(items)
        self.assertEqual(lines[1], "  b.png  sharpness 4  sharpest")
        self.assertEqual(lines[2], "  a.png  sharpness -")

    def test_the_sharpness_is_a_whole_number(self) -> None:
        items = [item("a.png", sharpness=1234.56), item("b.png", sharpness=0.0)]
        lines = self.lines(items)
        self.assertEqual(lines[1], "  a.png  sharpness 1235  sharpest")
        self.assertEqual(lines[2], "  b.png  sharpness 0")

    def test_paths_are_padded_to_the_longest_path_of_their_group(self) -> None:
        items = [
            item("a.png", sharpness=12.0, hash=FAR[1]),
            item("copy/a.webp", sharpness=11.0, hash=FAR[1]),
            item("x1.png", sharpness=9.0, hash=FAR[2]),
            item("x22.png", sharpness=8.0, hash=FAR[2]),
        ]
        lines = self.lines(items)
        first = lines[1:3]
        second = lines[4:6]
        self.assertTrue(lines[3].startswith("group 2:"), lines)
        for block in (first, second):
            columns = {line.index("sharpness") for line in block}
            self.assertEqual(len(columns), 1, block)
        longest = Path("copy/a.webp")
        self.assertEqual(first[1], f"  {longest}  sharpness 11")
        self.assertEqual(first[0], f"  {'a.png'.ljust(len(str(longest)))}  sharpness 12  sharpest")
        # The second group is padded to its own longest path, not the first one's.
        self.assertEqual(second[0], "  x1.png   sharpness 9  sharpest")
        self.assertEqual(second[1], "  x22.png  sharpness 8")

    def test_the_summary_counts_groups_alone_and_untimed_images(self) -> None:
        items = [
            item("a1.png", hash=FAR[1], taken=at("10:00:00")),
            item("a2.png", hash=FAR[1], taken=at("10:00:01")),
            item("lone1.png", hash=FAR[2]),
            item("lone2.png", hash=FAR[3], taken=at("10:00:30")),
            item("lone3.png", hash=FAR[4]),
        ]
        self.assertEqual(
            self.lines(items, within=10)[-1], "5 images: 1 group, 3 alone, 2 had no capture time"
        )

    def test_the_untimed_count_is_left_out_without_within(self) -> None:
        items = [item("a.png", hash=FAR[1]), item("b.png", hash=FAR[2])]
        self.assertEqual(self.lines(items)[-1], "2 images: 0 groups, 2 alone")

    def test_the_untimed_count_is_left_out_when_every_image_has_a_time(self) -> None:
        items = [
            item("a.png", hash=FAR[1], taken=at("10:00:00")),
            item("b.png", hash=FAR[2], taken=at("10:00:30")),
        ]
        self.assertEqual(self.lines(items, within=5)[-1], "2 images: 0 groups, 2 alone")

    def test_words_are_singular_for_one(self) -> None:
        self.assertEqual(self.lines([item("a.png")])[-1], "1 image: 0 groups, 1 alone")
        pair = [item("a.png", hash=FAR[1]), item("b.png", hash=FAR[1])]
        self.assertEqual(self.lines(pair)[-1], "2 images: 1 group, 0 alone")
        items = [item("a.png", hash=FAR[1]), item("b.png"), item("c.png", hash=FAR[2])]
        self.assertEqual(
            self.lines(items, within=5)[-1], "3 images: 0 groups, 3 alone, 3 had no capture time"
        )
        self.assertEqual(
            self.lines([item("a.png", taken=at("10:00:00")), item("b.png")], within=5)[-1],
            "2 images: 1 group, 0 alone, 1 had no capture time",
        )

    def test_with_no_groups_only_the_summary_is_printed(self) -> None:
        items = [item("a.png", hash=FAR[1]), item("b.png", hash=FAR[2])]
        self.assertEqual(self.lines(items), ["2 images: 0 groups, 2 alone"])

    def test_no_images_give_a_summary_line_only(self) -> None:
        self.assertEqual(self.lines([]), ["0 images: 0 groups, 0 alone"])

    def test_alone_images_are_listed_only_when_asked(self) -> None:
        items = [
            item("a1.png", hash=FAR[1]),
            item("a2.png", hash=FAR[1]),
            item("lone.png", sharpness=7.0, hash=FAR[2]),
        ]
        self.assertNotIn("alone:", self.lines(items))
        self.assertNotIn("lone.png", "\n".join(self.lines(items)))

        lines = self.lines(items, show_alone=True)
        self.assertIn("alone:", lines)
        position = lines.index("alone:")
        self.assertGreater(
            position, max(i for i, line in enumerate(lines) if line.startswith("group"))
        )
        self.assertEqual(lines[position + 1].split(), ["lone.png", "sharpness", "7"])
        self.assertNotIn("sharpest", lines[position + 1])
        self.assertEqual(lines[-1], "3 images: 1 group, 1 alone")
        self.assertEqual(lines.index("alone:"), len(lines) - 3)

    def test_the_alone_block_follows_the_alone_order_and_shows_missing_sharpness(self) -> None:
        items = [
            item("later.png", sharpness=None, hash=FAR[1], taken=at("10:00:09")),
            item("sooner.png", sharpness=20.0, hash=FAR[2], taken=at("10:00:01")),
            item("untimed.png", sharpness=1.0, hash=FAR[3]),
        ]
        lines = self.lines(items, show_alone=True)
        position = lines.index("alone:")
        self.assertEqual(
            [line.split() for line in lines[position + 1 : -1]],
            [
                ["sooner.png", "sharpness", "20"],
                ["later.png", "sharpness", "-"],
                ["untimed.png", "sharpness", "1"],
            ],
        )

    def test_show_alone_with_nothing_alone_prints_no_block(self) -> None:
        items = [item("a.png"), item("b.png")]
        self.assertNotIn("alone:", self.lines(items, show_alone=True))

    def test_the_lines_have_no_trailing_spaces_or_styling(self) -> None:
        items = [item("a.png", sharpness=None), item("b.png", sharpness=3.0)]
        for line in self.lines(items, show_alone=True):
            self.assertEqual(line, line.rstrip())
            self.assertNotIn("\x1b", line)


if __name__ == "__main__":
    unittest.main()
