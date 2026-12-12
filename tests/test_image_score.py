"""Tests for measuring images: sharpness, exposure, size and capture time.

All images are built here from known numbers in temporary folders. Expected
sharpness is worked out in plain Python as the variance of the 4-neighbour
Laplacian over the inner pixels of the grey image.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image, ImageFilter
import pillow_heif

from jzr_tools.core import image_measure, pillow_engine
from jzr_tools.core.image_measure import Scores

from score_fixtures import (
    checkerboard,
    even_noise,
    exif_with,
    flat,
    laplacian_variance,
    stripes,
)

pillow_heif.register_heif_opener()

NOT_READABLE = "not a readable image"


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="jzr-score-")
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name).resolve()

    def save(self, name: str, image: Image.Image, **options: object) -> Path:
        path = self.dir / name
        image.save(path, **options)  # type: ignore[arg-type]
        return path


def scores(name: str, sharpness: float | None = 0.0, brightness: float = 50.0) -> Scores:
    return Scores(
        path=Path(name),
        sharpness=sharpness,
        brightness=brightness,
        highlights=0.0,
        shadows=0.0,
        measured_size=(10, 10),
        taken=None,
    )


# --- measure_grey ---------------------------------------------------------------


class MeasureGreyTests(unittest.TestCase):
    def test_a_flat_image_has_no_sharpness_and_its_level_as_brightness(self) -> None:
        sharpness, brightness, highlights, shadows = image_measure.measure_grey(flat(128))
        self.assertEqual(sharpness, 0)
        self.assertEqual(brightness, 50.2)
        self.assertEqual(highlights, 0.0)
        self.assertEqual(shadows, 0.0)

    def test_brightness_is_the_mean_level_as_a_percentage_with_one_decimal(self) -> None:
        for level, expected in ((0, 0.0), (51, 20.0), (200, 78.4), (255, 100.0)):
            with self.subTest(level=level):
                _, brightness, _, _ = image_measure.measure_grey(flat(level))
                self.assertEqual(brightness, expected)

    def test_brightness_is_the_mean_of_a_mixed_image(self) -> None:
        # Half 100, half 140: mean 120 of 255.
        _, brightness, _, _ = image_measure.measure_grey(stripes(100, 140))
        self.assertEqual(brightness, 47.1)

    def test_sharpness_matches_the_laplacian_variance_of_noise(self) -> None:
        image = even_noise()
        expected = laplacian_variance(image)
        self.assertGreater(expected, 500)  # the pattern really has detail
        sharpness, _, _, _ = image_measure.measure_grey(image)
        self.assertIsNotNone(sharpness)
        self.assertAlmostEqual(sharpness, expected, delta=0.5)

    def test_sharpness_of_one_pixel_stripes_is_a_known_number(self) -> None:
        # Each inner pixel has a Laplacian of +80 or -80, so the variance is 6400.
        sharpness, _, _, _ = image_measure.measure_grey(stripes(100, 140))
        self.assertAlmostEqual(sharpness, 6400.0, delta=0.5)

    def test_sharpness_follows_the_amount_of_detail(self) -> None:
        # Half the contrast gives a quarter of the variance.
        strong, _, _, _ = image_measure.measure_grey(stripes(100, 140))
        weak, _, _, _ = image_measure.measure_grey(stripes(100, 120))
        self.assertAlmostEqual(weak, 1600.0, delta=0.5)
        self.assertGreater(strong, weak)

    def test_a_checkerboard_is_sharper_than_the_same_board_blurred(self) -> None:
        board = checkerboard()
        blurred = board.filter(ImageFilter.GaussianBlur(2))
        sharp, _, _, _ = image_measure.measure_grey(board)
        soft, _, _, _ = image_measure.measure_grey(blurred)
        self.assertGreater(sharp, soft)
        self.assertGreater(soft, 0)

    def test_pure_black_is_all_shadows_and_pure_white_all_highlights(self) -> None:
        _, brightness, highlights, shadows = image_measure.measure_grey(flat(0))
        self.assertEqual((brightness, highlights, shadows), (0.0, 0.0, 100.0))
        _, brightness, highlights, shadows = image_measure.measure_grey(flat(255))
        self.assertEqual((brightness, highlights, shadows), (100.0, 100.0, 0.0))

    def test_highlights_start_at_250_and_shadows_end_at_5(self) -> None:
        for low, high, expected_highlights, expected_shadows in (
            (249, 250, 50.0, 0.0),
            (5, 6, 0.0, 50.0),
            (4, 251, 50.0, 50.0),
            (6, 249, 0.0, 0.0),
        ):
            with self.subTest(low=low, high=high):
                image = Image.new("L", (10, 10), low)
                image.paste(high, (5, 0, 10, 10))
                _, _, highlights, shadows = image_measure.measure_grey(image)
                self.assertEqual(highlights, expected_highlights)
                self.assertEqual(shadows, expected_shadows)

    def test_highlights_and_shadows_are_percentages_with_one_decimal(self) -> None:
        image = Image.new("L", (10, 10), 128)
        image.putpixel((0, 0), 255)
        image.putpixel((1, 0), 0)
        image.putpixel((2, 0), 0)
        _, _, highlights, shadows = image_measure.measure_grey(image)
        self.assertEqual(highlights, 1.0)
        self.assertEqual(shadows, 2.0)

    def test_sharpness_needs_three_pixels_on_each_side(self) -> None:
        for size in ((2, 2), (2, 50), (50, 2), (1, 1)):
            with self.subTest(size=size):
                sharpness, brightness, _, _ = image_measure.measure_grey(flat(100, size))
                self.assertIsNone(sharpness)
                self.assertEqual(brightness, 39.2)

    def test_a_three_by_three_image_has_a_sharpness_of_zero(self) -> None:
        image = flat(100, (3, 3))
        image.putpixel((1, 1), 140)
        sharpness, _, _, _ = image_measure.measure_grey(image)
        self.assertEqual(sharpness, 0)


# --- grey_image -------------------------------------------------------------------


class GreyImageTests(unittest.TestCase):
    def test_the_result_is_an_eight_bit_grey_image(self) -> None:
        for mode in ("RGB", "RGBA", "L", "LA", "CMYK", "P", "1"):
            with self.subTest(mode=mode):
                grey = image_measure.grey_image(Image.new(mode, (30, 20)))
                self.assertEqual(grey.mode, "L")
                self.assertEqual(grey.size, (30, 20))

    def test_a_wide_image_is_scaled_to_1024_on_its_longer_side(self) -> None:
        grey = image_measure.grey_image(Image.new("RGB", (2048, 1024), (90, 90, 90)))
        self.assertEqual(grey.size, (1024, 512))

    def test_a_tall_image_is_scaled_to_1024_on_its_longer_side(self) -> None:
        grey = image_measure.grey_image(Image.new("RGB", (1024, 4096), (90, 90, 90)))
        self.assertEqual(grey.size, (256, 1024))

    def test_an_image_of_1024_pixels_is_not_resized(self) -> None:
        grey = image_measure.grey_image(Image.new("L", (1024, 700), 10))
        self.assertEqual(grey.size, (1024, 700))

    def test_a_smaller_image_is_not_enlarged(self) -> None:
        grey = image_measure.grey_image(Image.new("RGB", (300, 200), (10, 10, 10)))
        self.assertEqual(grey.size, (300, 200))

    def test_scaling_keeps_the_overall_brightness(self) -> None:
        image = Image.new("L", (2048, 1024), 0)
        image.paste(255, (1024, 0, 2048, 1024))
        _, brightness, _, _ = image_measure.measure_grey(image_measure.grey_image(image))
        self.assertAlmostEqual(brightness, 50.0, delta=1.0)

    def test_a_fully_transparent_image_is_measured_as_white(self) -> None:
        for mode, fill in (("RGBA", (0, 0, 0, 0)), ("LA", (0, 0))):
            with self.subTest(mode=mode):
                grey = image_measure.grey_image(Image.new(mode, (20, 20), fill))
                _, brightness, highlights, shadows = image_measure.measure_grey(grey)
                self.assertEqual((brightness, highlights, shadows), (100.0, 100.0, 0.0))

    def test_a_half_transparent_black_image_is_measured_over_white(self) -> None:
        grey = image_measure.grey_image(Image.new("RGBA", (20, 20), (0, 0, 0, 128)))
        _, brightness, _, _ = image_measure.measure_grey(grey)
        self.assertAlmostEqual(brightness, 49.8, delta=1.0)

    def test_a_palette_image_with_transparency_is_measured_over_white(self) -> None:
        image = Image.new("P", (20, 20), 0)
        image.putpalette([0, 0, 0] * 256)
        image.info["transparency"] = 0
        grey = image_measure.grey_image(image)
        _, brightness, _, _ = image_measure.measure_grey(grey)
        self.assertEqual(brightness, 100.0)

    def test_a_palette_image_is_measured_through_its_colours(self) -> None:
        image = Image.new("P", (20, 20), 1)
        image.putpalette([0, 0, 0, 255, 255, 255] + [0] * (254 * 3))
        _, brightness, _, _ = image_measure.measure_grey(image_measure.grey_image(image))
        self.assertEqual(brightness, 100.0)

    def test_cmyk_is_measured_through_rgb(self) -> None:
        for ink, expected in (((0, 0, 0, 0), 100.0), ((0, 0, 0, 255), 0.0)):
            with self.subTest(ink=ink):
                grey = image_measure.grey_image(Image.new("CMYK", (20, 20), ink))
                _, brightness, _, _ = image_measure.measure_grey(grey)
                self.assertAlmostEqual(brightness, expected, delta=1.0)

    def test_sixteen_bit_grey_is_scaled_down_and_not_clipped(self) -> None:
        # 40000 / 256 = 156, which is 61.2 percent; clipping would give 100.
        grey = image_measure.grey_image(Image.new("I;16", (20, 20), 40000))
        _, brightness, highlights, _ = image_measure.measure_grey(grey)
        self.assertAlmostEqual(brightness, 61.2, delta=0.5)
        self.assertEqual(highlights, 0.0)

    def test_sixteen_bit_grey_from_a_png_file_is_scaled_down(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jzr-score-") as folder:
            path = Path(folder) / "deep.png"
            Image.new("I;16", (20, 20), 32768).save(path)
            with Image.open(path) as image:
                grey = image_measure.grey_image(image)
        _, brightness, _, _ = image_measure.measure_grey(grey)
        self.assertAlmostEqual(brightness, 50.2, delta=0.5)


class UprightTests(TempDirCase):
    def stored(self, orientation: int, size: tuple[int, int] = (100, 60)) -> Path:
        """A JPEG whose left half is black and right half white, with an orientation."""
        image = Image.new("L", size, 0)
        image.paste(255, (size[0] // 2, 0, size[0], size[1]))
        return self.save(
            f"o{orientation}.jpg", image, exif=exif_with(orientation=orientation), quality=95
        )

    def test_a_quarter_turn_swaps_the_measured_size(self) -> None:
        for orientation, expected in (
            (1, (100, 60)),
            (3, (100, 60)),
            (6, (60, 100)),
            (8, (60, 100)),
        ):
            with (
                self.subTest(orientation=orientation),
                Image.open(self.stored(orientation)) as image,
            ):
                self.assertEqual(image_measure.grey_image(image).size, expected)

    def test_orientation_6_puts_the_stored_left_edge_at_the_top(self) -> None:
        with Image.open(self.stored(6)) as image:
            grey = image_measure.grey_image(image)
        self.assertLess(grey.getpixel((30, 5)), 30)
        self.assertGreater(grey.getpixel((30, 94)), 225)

    def test_orientation_8_puts_the_stored_left_edge_at_the_bottom(self) -> None:
        with Image.open(self.stored(8)) as image:
            grey = image_measure.grey_image(image)
        self.assertGreater(grey.getpixel((30, 5)), 225)
        self.assertLess(grey.getpixel((30, 94)), 30)

    def test_an_animated_file_is_measured_on_its_first_frame(self) -> None:
        black = Image.new("RGB", (20, 20), (0, 0, 0))
        white = Image.new("RGB", (20, 20), (255, 255, 255))
        path = self.save(
            "anim.gif", black, save_all=True, append_images=[white, white], duration=50
        )
        with Image.open(path) as image:
            self.assertGreater(image.n_frames, 1)
            grey = image_measure.grey_image(image)
        _, brightness, _, shadows = image_measure.measure_grey(grey)
        self.assertEqual(brightness, 0.0)
        self.assertEqual(shadows, 100.0)


# --- capture time -----------------------------------------------------------------


class CaptureTimeTests(unittest.TestCase):
    def test_date_time_original_is_read_as_local_time(self) -> None:
        moment = image_measure.capture_time(exif_with(taken="2026:10:07 14:14:42"))
        self.assertEqual(moment, datetime(2026, 10, 7, 14, 14, 42))
        self.assertIsNone(moment.tzinfo)

    def test_the_sub_second_time_adds_the_fraction(self) -> None:
        moment = image_measure.capture_time(exif_with(taken="2026:10:07 14:14:42", subsec="874"))
        self.assertEqual(moment, datetime(2026, 10, 7, 14, 14, 42, 874000))

    def test_date_time_is_the_fallback(self) -> None:
        moment = image_measure.capture_time(exif_with(modified="2025:01:02 03:04:05"))
        self.assertEqual(moment, datetime(2025, 1, 2, 3, 4, 5))

    def test_date_time_original_wins_over_date_time(self) -> None:
        moment = image_measure.capture_time(
            exif_with(taken="2026:10:07 14:14:42", modified="2030:01:01 00:00:00")
        )
        self.assertEqual(moment, datetime(2026, 10, 7, 14, 14, 42))

    def test_no_date_gives_none(self) -> None:
        self.assertIsNone(image_measure.capture_time(Image.Exif()))
        self.assertIsNone(image_measure.capture_time(exif_with(orientation=1)))

    def test_a_malformed_date_gives_none_and_does_not_raise(self) -> None:
        for text in ("not a date", "", "2026:13:45 99:99:99", "0000:00:00 00:00:00", "2026-10-07"):
            with self.subTest(text=text):
                self.assertIsNone(image_measure.capture_time(exif_with(taken=text)))


class TakenTextTests(unittest.TestCase):
    def test_a_time_with_a_fraction_shows_three_digits(self) -> None:
        text = image_measure.taken_text(datetime(2026, 10, 7, 14, 14, 42, 874000))
        self.assertEqual(text, "2026-10-07T14:14:42.874")

    def test_a_time_without_a_fraction_shows_none(self) -> None:
        moment = image_measure.capture_time(exif_with(taken="2026:10:07 14:14:42"))
        self.assertEqual(image_measure.taken_text(moment), "2026-10-07T14:14:42")

    def test_no_time_gives_none(self) -> None:
        self.assertIsNone(image_measure.taken_text(None))


# --- Scores -----------------------------------------------------------------------


class ScoresTests(unittest.TestCase):
    def test_as_dict_has_the_documented_keys_in_order(self) -> None:
        document = scores("a.jpg").as_dict()
        self.assertEqual(
            list(document),
            ["path", "sharpness", "brightness", "highlights", "shadows", "measured_size", "taken"],
        )

    def test_as_dict_renders_the_path_the_size_and_the_time(self) -> None:
        moment = datetime(2026, 10, 7, 14, 14, 42, 874000)
        item = Scores(Path("shots/a.jpg"), 55.83, 59.0, 0.1, 0.2, (1024, 512), moment)
        document = item.as_dict()
        self.assertEqual(document["path"], str(Path("shots/a.jpg")))
        self.assertEqual(list(document["measured_size"]), [1024, 512])
        self.assertEqual(document["taken"], "2026-10-07T14:14:42.874")
        self.assertEqual(document["sharpness"], 55.8)

    def test_as_dict_keeps_a_missing_sharpness_and_time_as_none(self) -> None:
        document = scores("a.jpg", sharpness=None).as_dict()
        self.assertIsNone(document["sharpness"])
        self.assertIsNone(document["taken"])

    def test_as_dict_can_be_written_as_json(self) -> None:
        text = json.dumps(scores("a.jpg").as_dict())
        self.assertEqual(json.loads(text)["measured_size"], [10, 10])

    def test_the_scores_cannot_be_changed(self) -> None:
        with self.assertRaises(FrozenInstanceError):
            scores("a.jpg").brightness = 1.0  # type: ignore[misc]


# --- score_file -------------------------------------------------------------------


class ScoreFileTests(TempDirCase):
    def test_a_png_is_scored_with_its_path_and_measured_size(self) -> None:
        path = self.save("noise.png", even_noise((40, 30)))
        result = image_measure.score_file(path)
        self.assertEqual(result.path, path)
        self.assertEqual(result.measured_size, (40, 30))
        self.assertAlmostEqual(
            result.sharpness, laplacian_variance(even_noise((40, 30))), delta=0.5
        )
        self.assertIsNone(result.taken)

    def test_the_numbers_come_from_the_whole_pipeline(self) -> None:
        path = self.save("white.png", Image.new("RGBA", (30, 20), (0, 0, 0, 0)))
        result = image_measure.score_file(path)
        self.assertEqual(
            (result.brightness, result.highlights, result.shadows), (100.0, 100.0, 0.0)
        )
        self.assertEqual(result.sharpness, 0)

    def test_a_large_file_is_measured_at_1024_pixels(self) -> None:
        path = self.save("big.png", Image.new("RGB", (2048, 1024), (128, 128, 128)))
        result = image_measure.score_file(path)
        self.assertEqual(result.measured_size, (1024, 512))
        self.assertEqual(result.brightness, 50.2)

    def test_a_large_sharp_image_scores_higher_than_the_same_image_blurred(self) -> None:
        board = checkerboard((1600, 1200), square=8)
        sharp = image_measure.score_file(self.save("sharp.png", board))
        soft = image_measure.score_file(
            self.save("soft.png", board.filter(ImageFilter.GaussianBlur(6)))
        )
        self.assertEqual(sharp.measured_size, (1024, 768))
        self.assertGreater(sharp.sharpness, soft.sharpness)

    def test_a_tiny_image_has_no_sharpness(self) -> None:
        result = image_measure.score_file(self.save("tiny.png", flat(90, (2, 2))))
        self.assertIsNone(result.sharpness)
        self.assertEqual(result.measured_size, (2, 2))

    def test_the_capture_time_is_read_from_the_exif(self) -> None:
        exif = exif_with(taken="2026:10:07 14:14:42", subsec="874")
        path = self.save("shot.jpg", flat(120), exif=exif)
        self.assertEqual(
            image_measure.score_file(path).taken, datetime(2026, 10, 7, 14, 14, 42, 874000)
        )

    def test_a_malformed_capture_time_does_not_fail_the_file(self) -> None:
        path = self.save("shot.jpg", flat(120), exif=exif_with(taken="yesterday-ish"))
        result = image_measure.score_file(path)
        self.assertIsNone(result.taken)
        self.assertEqual(result.measured_size, (40, 30))

    def test_the_files_modified_time_is_never_the_capture_time(self) -> None:
        path = self.save("plain.png", flat(120))
        result = image_measure.score_file(path)
        self.assertIsNone(result.taken)

    def test_the_orientation_decides_the_measured_size(self) -> None:
        path = self.save("turned.jpg", flat(120, (100, 60)), exif=exif_with(orientation=6))
        self.assertEqual(image_measure.score_file(path).measured_size, (60, 100))

    def test_a_heic_file_can_be_scored(self) -> None:
        path = self.dir / "photo.heic"
        try:
            Image.new("RGB", (64, 48), (128, 128, 128)).save(path)
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"cannot write HEIC here: {error}")
        result = image_measure.score_file(path)
        self.assertEqual(result.measured_size, (64, 48))
        self.assertAlmostEqual(result.brightness, 50.2, delta=1.0)

    def test_a_file_that_is_not_an_image_is_not_readable(self) -> None:
        for name, content in (
            ("text.jpg", b"this is not an image" * 10),
            ("empty.png", b""),
            ("cut.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 10),
        ):
            with self.subTest(name):
                path = self.dir / name
                path.write_bytes(content)
                with self.assertRaises(pillow_engine.ConversionError) as caught:
                    image_measure.score_file(path)
                self.assertEqual(str(caught.exception), NOT_READABLE)

    def test_a_missing_file_raises_an_os_error(self) -> None:
        with self.assertRaises(OSError):
            image_measure.score_file(self.dir / "missing.png")


# --- score_files ------------------------------------------------------------------


class ScoreFilesTests(TempDirCase):
    def levels(self, count: int) -> list[Path]:
        return [self.save(f"p{index}.png", flat(20 * index)) for index in range(count)]

    def test_results_come_back_in_source_order(self) -> None:
        paths = self.levels(8)
        for workers in (1, 4):
            with self.subTest(workers=workers):
                results = image_measure.score_files(paths, workers=workers)
                self.assertEqual([item.path for item in results], paths)
                self.assertEqual(
                    [item.brightness for item in results],
                    [round(20 * index * 100 / 255, 1) for index in range(8)],
                )

    def test_the_default_worker_count_gives_the_same_results(self) -> None:
        paths = self.levels(6)
        self.assertEqual(
            image_measure.score_files(paths), image_measure.score_files(paths, workers=1)
        )

    def test_a_bad_file_becomes_an_error_in_its_place(self) -> None:
        good = self.levels(2)
        bad = self.dir / "bad.jpg"
        bad.write_bytes(b"garbage" * 20)
        missing = self.dir / "missing.png"
        results = image_measure.score_files([good[0], bad, missing, good[1]], workers=2)
        self.assertEqual(len(results), 4)
        self.assertIsInstance(results[0], Scores)
        self.assertIsInstance(results[1], pillow_engine.ConversionError)
        self.assertEqual(str(results[1]), NOT_READABLE)
        self.assertIsInstance(results[2], OSError)
        self.assertIsInstance(results[3], Scores)
        self.assertEqual(results[3].path, good[1])

    def test_no_files_give_no_results(self) -> None:
        self.assertEqual(image_measure.score_files([]), [])


# --- sort_scores ------------------------------------------------------------------


def names(items: list[Scores]) -> list[str]:
    return [item.path.as_posix() for item in items]


class SortScoresTests(unittest.TestCase):
    def test_without_a_key_the_source_order_stays(self) -> None:
        items = [scores("c.jpg", 1), scores("a.jpg", 9), scores("b.jpg", 5)]
        self.assertEqual(names(image_measure.sort_scores(items, None)), ["c.jpg", "a.jpg", "b.jpg"])

    def test_sharpness_puts_the_highest_first(self) -> None:
        items = [scores("a.jpg", 1), scores("b.jpg", 9), scores("c.jpg", 5)]
        self.assertEqual(
            names(image_measure.sort_scores(items, "sharpness")), ["b.jpg", "c.jpg", "a.jpg"]
        )

    def test_equal_sharpness_keeps_the_source_order(self) -> None:
        items = [scores("z.jpg", 5), scores("m.jpg", 9), scores("a.jpg", 5), scores("k.jpg", 5)]
        self.assertEqual(
            names(image_measure.sort_scores(items, "sharpness")),
            ["m.jpg", "z.jpg", "a.jpg", "k.jpg"],
        )

    def test_a_missing_sharpness_goes_last_and_keeps_its_order(self) -> None:
        items = [
            scores("n1.jpg", None),
            scores("a.jpg", 0.0),
            scores("n2.jpg", None),
            scores("b.jpg", 7.0),
        ]
        self.assertEqual(
            names(image_measure.sort_scores(items, "sharpness")),
            ["b.jpg", "a.jpg", "n1.jpg", "n2.jpg"],
        )

    def test_brightness_puts_the_highest_first_and_keeps_ties_in_order(self) -> None:
        items = [
            scores("a.jpg", 1, 20.0),
            scores("b.jpg", 1, 80.0),
            scores("c.jpg", 1, 50.0),
            scores("d.jpg", 1, 80.0),
        ]
        self.assertEqual(
            names(image_measure.sort_scores(items, "brightness")),
            ["b.jpg", "d.jpg", "c.jpg", "a.jpg"],
        )

    def test_brightness_does_not_move_a_missing_sharpness(self) -> None:
        items = [scores("a.jpg", None, 10.0), scores("b.jpg", 3.0, 90.0)]
        self.assertEqual(names(image_measure.sort_scores(items, "brightness")), ["b.jpg", "a.jpg"])

    def test_name_ignores_case(self) -> None:
        items = [scores("B.jpg"), scores("a.jpg"), scores("C.jpg"), scores("b2.jpg")]
        self.assertEqual(
            names(image_measure.sort_scores(items, "name")),
            ["a.jpg", "B.jpg", "b2.jpg", "C.jpg"],
        )

    def test_name_sorts_by_file_name_before_the_folder(self) -> None:
        items = [scores("z/a.jpg"), scores("a/b.jpg"), scores("m/c.jpg")]
        self.assertEqual(
            names(image_measure.sort_scores(items, "name")), ["z/a.jpg", "a/b.jpg", "m/c.jpg"]
        )

    def test_the_same_name_in_two_folders_is_ordered_by_the_full_path(self) -> None:
        items = [scores("z/a.jpg"), scores("y/A.jpg"), scores("b/a.jpg")]
        self.assertEqual(
            names(image_measure.sort_scores(items, "name")), ["b/a.jpg", "y/A.jpg", "z/a.jpg"]
        )

    def test_the_given_list_is_not_changed(self) -> None:
        items = [scores("a.jpg", 1), scores("b.jpg", 9)]
        image_measure.sort_scores(items, "sharpness")
        self.assertEqual(names(items), ["a.jpg", "b.jpg"])


# --- the sheet name filter ---------------------------------------------------------


class SheetStemTests(unittest.TestCase):
    def test_a_sheet_name_matches_with_or_without_a_number(self) -> None:
        for stem in ("trip_sheet", "trip_sheet-2", "trip_sheet-12", "a_b_sheet"):
            with self.subTest(stem):
                self.assertIsNotNone(image_measure.SHEET_STEM.search(stem))

    def test_other_names_do_not_match(self) -> None:
        for stem in (
            "sheet",
            "tripsheet",
            "trip_sheets",
            "trip_sheet-",
            "trip_sheet-x",
            "trip_sheet_2",
            "my_sheet_music",
            "trip_sheet-2b",
        ):
            with self.subTest(stem):
                self.assertIsNone(image_measure.SHEET_STEM.search(stem))


if __name__ == "__main__":
    unittest.main()
