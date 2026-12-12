"""Tests for converting wide-gamut images to sRGB with ``--srgb``.

Sources are small images built in temporary folders and tagged with a
hand-built Display P3 profile. The expected sRGB colour of a pixel is computed
with LittleCMS directly, so the tests do not trust the code they check. Each
CLI test runs with the temporary folder as the working directory.
"""

from __future__ import annotations

import io
import os
from pathlib import Path
import random
import re
import tempfile
import unittest
from unittest import mock

from click.testing import CliRunner
from PIL import Image, ImageCms
import pillow_heif

from jzr_tools.cli import app
from jzr_tools.commands import _mcp_tools
from jzr_tools.core import image_compress, images, pillow_engine, resize

from srgb_fixtures import (
    P3_GREEN,
    P3_ORANGE,
    description,
    display_p3_profile,
    picture,
    profile_of,
    save_with_profile,
    srgb_profile,
)
from test_startup import Observed

pillow_heif.register_heif_opener()

runner = CliRunner()

NOTE = "Display P3 -> sRGB"
UNAVAILABLE = "--srgb needs Pillow with LittleCMS; reinstall Pillow from a wheel"
MISMATCH = "colour profile does not match the pixels"
UNREADABLE = "colour profile could not be read"
ANIMATED_NOTE = "animated; colour profile kept, not converted"
MAGICK_ONLY = "--srgb works with the built-in engine only."
BUILT_IN = "sRGB built-in"
AVAILABLE = "jzr_tools.core.pillow_engine.srgb_available"
PATCH_BACKEND = "jzr_tools.commands.image.resolve_backend"


def expected_srgb(colour: tuple[int, int, int]) -> tuple[int, ...]:
    """What LittleCMS makes of a Display P3 colour in sRGB."""
    p3 = ImageCms.ImageCmsProfile(io.BytesIO(display_p3_profile()))
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
    patch = Image.new("RGB", (1, 1), colour)
    out = ImageCms.profileToProfile(
        patch, p3, srgb, renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC
    )
    return out.getpixel((0, 0))


def near(actual: tuple[int, ...], expected: tuple[int, ...], tolerance: int = 2) -> bool:
    return all(abs(a - e) <= tolerance for a, e in zip(actual, expected))


def pixel(path: Path, at: tuple[int, int]) -> tuple[int, ...]:
    with Image.open(path) as image:
        return image.convert("RGB").getpixel(at)


def raw(path: Path) -> tuple[str, bytes]:
    with Image.open(path) as image:
        image.load()
        return image.mode, image.tobytes()


def cmyk_with_p3(path: Path, size: tuple[int, int] = (64, 48)) -> Path:
    """A CMYK JPEG tagged with an RGB profile, which cannot be applied to it."""
    save_with_profile(path, Image.new("CMYK", size, (0, 200, 200, 0)), display_p3_profile())
    return path


def animation(path: Path, profile: bytes) -> Path:
    frames = [Image.new("RGB", (16, 16), (60 * i + 10, 80, 60)) for i in range(3)]
    frames[0].save(
        path,
        save_all=True,
        append_images=frames[1:],
        icc_profile=profile,
        duration=100,
        lossless=True,
    )
    return path


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="jzr-srgb-")
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name).resolve()
        self.out = self.dir / "out"
        self.out.mkdir()
        previous = os.getcwd()
        os.chdir(self.dir)
        self.addCleanup(os.chdir, previous)

    def p3(self, name: str, mode: str = "RGB", **options: object) -> Path:
        path = self.dir / name
        save_with_profile(path, picture(mode), display_p3_profile(), **options)
        return path

    def tagged(self, name: str, profile: bytes | None, mode: str = "RGB") -> Path:
        path = self.dir / name
        save_with_profile(path, picture(mode), profile)
        return path

    def left(self, path: Path) -> tuple[int, ...]:
        return pixel(path, (8, 24))

    def right(self, path: Path) -> tuple[int, ...]:
        return pixel(path, (56, 24))


# --- the engine ---------------------------------------------------------------


class EngineTests(TempDirCase):
    def convert(self, source: Path, name: str, **options: object) -> tuple[Path, str | None]:
        target = self.out / name
        note = pillow_engine.convert(source, target, **options)
        return target, note

    def test_the_engine_reports_that_it_can_convert_colours(self) -> None:
        self.assertIs(pillow_engine.srgb_available(), True)

    def test_the_unavailable_message_names_the_remedy(self) -> None:
        self.assertEqual(pillow_engine.SRGB_UNAVAILABLE, UNAVAILABLE)

    def test_a_display_p3_png_gets_srgb_pixels_a_note_and_the_srgb_profile(self) -> None:
        source = self.p3("p3.png")
        target, note = self.convert(source, "p3.png", srgb=True)
        self.assertEqual(note, NOTE)
        self.assertTrue(near(self.left(target), expected_srgb(P3_ORANGE)), self.left(target))
        self.assertTrue(near(self.right(target), expected_srgb(P3_GREEN)), self.right(target))
        self.assertEqual(description(profile_of(target)), BUILT_IN)

    def test_the_colours_really_change_compared_with_a_run_without_the_flag(self) -> None:
        source = self.p3("p3.png")
        plain, plain_note = self.convert(source, "plain.png")
        converted, _ = self.convert(source, "converted.png", srgb=True)
        self.assertIsNone(plain_note)
        self.assertEqual(self.left(plain), P3_ORANGE)
        self.assertNotEqual(self.left(converted), self.left(plain))
        self.assertNotEqual(self.right(converted), self.right(plain))
        self.assertEqual(description(profile_of(plain)), "Display P3")

    def test_the_converted_output_never_keeps_the_source_profile(self) -> None:
        source = self.p3("p3.png")
        for name in ("a.png", "a.jpg", "a.webp"):
            with self.subTest(name):
                target, note = self.convert(source, name, srgb=True)
                self.assertEqual(note, NOTE)
                self.assertEqual(description(profile_of(target)), BUILT_IN)

    def test_jpeg_and_webp_outputs_hold_the_converted_colours(self) -> None:
        source = self.p3("p3.png")
        for name in ("a.jpg", "a.webp"):
            with self.subTest(name):
                target, _ = self.convert(source, name, srgb=True)
                self.assertTrue(
                    near(self.left(target), expected_srgb(P3_ORANGE), 12), self.left(target)
                )

    def test_a_p3_jpeg_source_is_converted_too(self) -> None:
        source = self.p3("p3.jpg", quality=95)
        target, note = self.convert(source, "a.png", srgb=True)
        self.assertEqual(note, NOTE)
        self.assertTrue(near(self.left(target), expected_srgb(P3_ORANGE), 10), self.left(target))

    def test_conversion_follows_the_resize_and_is_exact_on_flat_colour(self) -> None:
        source = self.p3("p3.png")
        target, note = self.convert(source, "small.png", srgb=True, size=(32, 24))
        self.assertEqual(note, NOTE)
        with Image.open(target) as result:
            self.assertEqual(result.size, (32, 24))
        self.assertTrue(near(pixel(target, (4, 12)), expected_srgb(P3_ORANGE)))

    def test_a_srgb_tagged_source_is_left_alone_without_a_note(self) -> None:
        source = self.tagged("s.png", srgb_profile())
        plain, _ = self.convert(source, "plain.png")
        target, note = self.convert(source, "flag.png", srgb=True)
        self.assertIsNone(note)
        self.assertEqual(raw(target), raw(plain))
        self.assertEqual(profile_of(target), profile_of(plain))

    def test_a_profile_described_as_srgb_in_any_case_counts_as_srgb(self) -> None:
        for name in ("sRGB IEC61966-2.1", "srgb custom"):
            with self.subTest(name):
                source = self.tagged("s.png", display_p3_profile(name))
                plain, _ = self.convert(source, "plain.png")
                target, note = self.convert(source, "flag.png", srgb=True)
                self.assertIsNone(note)
                self.assertEqual(raw(target), raw(plain))
                target.unlink()
                plain.unlink()

    def test_an_untagged_source_is_left_alone_without_a_note(self) -> None:
        source = self.tagged("u.png", None)
        plain, _ = self.convert(source, "plain.png")
        target, note = self.convert(source, "flag.png", srgb=True)
        self.assertIsNone(note)
        self.assertEqual(raw(target), raw(plain))
        self.assertIsNone(profile_of(target))

    def test_a_grey_source_is_left_alone_even_with_a_colour_profile(self) -> None:
        source = self.tagged("g.png", display_p3_profile(), mode="L")
        plain, _ = self.convert(source, "plain.png")
        target, note = self.convert(source, "flag.png", srgb=True)
        self.assertIsNone(note)
        self.assertEqual(raw(target), raw(plain))
        self.assertEqual(profile_of(target), profile_of(plain))

    def test_alpha_values_survive_the_conversion(self) -> None:
        image = picture("RGBA")
        alpha = Image.new("L", image.size, 77)
        alpha.paste(200, (image.width // 2, 0, image.width, image.height))
        image.putalpha(alpha)
        source = self.dir / "a.png"
        save_with_profile(source, image, display_p3_profile())
        target, note = self.convert(source, "out.png", srgb=True)
        self.assertEqual(note, NOTE)
        with Image.open(target) as result:
            self.assertEqual(result.mode, "RGBA")
            self.assertEqual(result.getchannel("A").tobytes(), alpha.tobytes())
            self.assertTrue(near(result.getpixel((8, 24))[:3], expected_srgb(P3_ORANGE)))

    def test_a_palette_image_with_a_profile_is_widened_and_converted(self) -> None:
        image = Image.new("P", (16, 16), 0)
        image.putpalette(list(P3_ORANGE) + list(P3_GREEN) + [0] * (256 * 3 - 6))
        source = self.dir / "p.png"
        save_with_profile(source, image, display_p3_profile())
        target, note = self.convert(source, "out.png", srgb=True)
        self.assertEqual(note, NOTE)
        self.assertTrue(near(pixel(target, (4, 4)), expected_srgb(P3_ORANGE)))
        self.assertEqual(description(profile_of(target)), BUILT_IN)

    def test_a_profile_that_does_not_fit_the_pixels_fails_and_writes_nothing(self) -> None:
        source = cmyk_with_p3(self.dir / "cmyk.jpg")
        target = self.out / "out.jpg"
        with self.assertRaises(pillow_engine.ConversionError) as caught:
            pillow_engine.convert(source, target, srgb=True)
        self.assertEqual(str(caught.exception), MISMATCH)
        self.assertEqual(os.listdir(self.out), [])

    def test_a_profile_that_cannot_be_read_fails_and_writes_nothing(self) -> None:
        source = self.dir / "bad.png"
        save_with_profile(source, picture(), b"this is not an icc profile" * 8)
        target = self.out / "out.png"
        with self.assertRaises(pillow_engine.ConversionError) as caught:
            pillow_engine.convert(source, target, srgb=True)
        self.assertEqual(str(caught.exception), UNREADABLE)
        self.assertEqual(os.listdir(self.out), [])

    def test_the_same_files_without_the_flag_still_convert(self) -> None:
        bad = self.dir / "bad.png"
        save_with_profile(bad, picture(), b"junk" * 40)
        cmyk = cmyk_with_p3(self.dir / "cmyk.jpg")
        for source in (bad, cmyk):
            with self.subTest(source.name):
                target, note = self.convert(source, "x_" + source.name)
                self.assertIsNone(note)
                self.assertTrue(target.exists())

    def test_an_animated_file_keeps_its_frames_and_says_the_profile_was_not_converted(self) -> None:
        source = animation(self.dir / "anim.webp", display_p3_profile())
        target, note = self.convert(source, "out.webp", srgb=True)
        self.assertEqual(note, ANIMATED_NOTE)
        with Image.open(target) as result:
            self.assertEqual(result.n_frames, 3)

    def test_an_animated_file_with_an_srgb_profile_gets_no_note(self) -> None:
        source = animation(self.dir / "anim.webp", srgb_profile())
        _, note = self.convert(source, "out.webp", srgb=True)
        self.assertIsNone(note)

    def test_a_resize_of_an_animated_file_is_still_refused(self) -> None:
        source = animation(self.dir / "anim.webp", display_p3_profile())
        with self.assertRaises(pillow_engine.ConversionError):
            pillow_engine.convert(source, self.out / "o.webp", size=(8, 8), srgb=True)


class PrepareTests(TempDirCase):
    def test_prepare_records_the_note_and_encode_writes_converted_colours(self) -> None:
        source = self.p3("p3.png")
        prepared = pillow_engine.prepare(source, "png", srgb=True)
        self.assertEqual(prepared.colour_note, NOTE)
        data = prepared.encode(None, (prepared.width, prepared.height))
        with Image.open(io.BytesIO(data)) as result:
            self.assertTrue(near(result.convert("RGB").getpixel((8, 24)), expected_srgb(P3_ORANGE)))
            self.assertEqual(description(result.info["icc_profile"]), BUILT_IN)

    def test_prepare_without_the_flag_has_no_note_and_keeps_the_profile(self) -> None:
        source = self.p3("p3.png")
        prepared = pillow_engine.prepare(source, "png")
        self.assertIsNone(prepared.colour_note)
        data = prepared.encode(None, (prepared.width, prepared.height))
        with Image.open(io.BytesIO(data)) as result:
            self.assertEqual(result.convert("RGB").getpixel((8, 24)), P3_ORANGE)
            self.assertEqual(description(result.info["icc_profile"]), "Display P3")

    def test_prepare_has_no_note_for_srgb_untagged_and_grey_sources(self) -> None:
        for name, profile, mode in (
            ("s.png", srgb_profile(), "RGB"),
            ("u.png", None, "RGB"),
            ("g.png", display_p3_profile(), "L"),
        ):
            with self.subTest(name):
                prepared = pillow_engine.prepare(self.tagged(name, profile, mode), "png", srgb=True)
                self.assertIsNone(prepared.colour_note)

    def test_every_size_of_one_prepared_image_is_converted(self) -> None:
        prepared = pillow_engine.prepare(self.p3("p3.png"), "jpg", srgb=True)
        for size in ((64, 48), (32, 24), (16, 12), (32, 24)):
            with self.subTest(size=size):
                data = prepared.encode(90, size)
                with Image.open(io.BytesIO(data)) as result:
                    self.assertEqual(result.size, size)
                    corner = result.convert("RGB").getpixel((2, size[1] // 2))
                    self.assertTrue(near(corner, expected_srgb(P3_ORANGE), 12), corner)
                    self.assertEqual(description(result.info["icc_profile"]), BUILT_IN)

    def test_strip_with_srgb_keeps_the_srgb_profile_and_drops_exif(self) -> None:
        exif = Image.Exif()
        exif[0x010F] = "AcmeCamCo"
        source = self.dir / "photo.jpg"
        save_with_profile(source, picture(), display_p3_profile(), exif=exif.tobytes(), quality=95)
        prepared = pillow_engine.prepare(source, "jpg", strip=True, srgb=True)
        data = prepared.encode(90, (prepared.width, prepared.height))
        self.assertNotIn(b"AcmeCamCo", data)
        with Image.open(io.BytesIO(data)) as result:
            self.assertEqual(description(result.info["icc_profile"]), BUILT_IN)
            self.assertEqual(len(result.getexif()), 0)

    def test_a_mismatched_profile_fails_in_prepare_or_encode_with_the_reason(self) -> None:
        source = cmyk_with_p3(self.dir / "cmyk.jpg", (16, 16))
        with self.assertRaises(pillow_engine.ConversionError) as caught:
            prepared = pillow_engine.prepare(source, "jpg", srgb=True)
            prepared.encode(90, (prepared.width, prepared.height))
        self.assertEqual(str(caught.exception), MISMATCH)


# --- the file functions -----------------------------------------------------------


class ConvertFileTests(TempDirCase):
    def run_convert(self, source: Path, name: str, **options: object):  # noqa: ANN201
        return images.convert_file(
            source, self.out / name, backend="pillow", executable=[], **options
        )

    def test_the_note_becomes_the_detail_of_a_converted_file(self) -> None:
        result = self.run_convert(self.p3("p3.png"), "a.jpg", srgb=True)
        self.assertEqual(result.status, "converted")
        self.assertEqual(result.detail, NOTE)

    def test_a_file_that_needs_no_conversion_has_no_detail(self) -> None:
        result = self.run_convert(self.tagged("u.png", None), "a.jpg", srgb=True)
        self.assertEqual(result.status, "converted")
        self.assertFalse(result.detail)

    def test_without_the_flag_there_is_no_detail_and_the_profile_stays(self) -> None:
        result = self.run_convert(self.p3("p3.png"), "a.png")
        self.assertFalse(result.detail)
        self.assertEqual(description(profile_of(self.out / "a.png")), "Display P3")

    def test_a_mismatched_profile_fails_that_file(self) -> None:
        source = cmyk_with_p3(self.dir / "cmyk.jpg")
        result = self.run_convert(source, "a.jpg", srgb=True)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.detail, MISMATCH)
        self.assertEqual(os.listdir(self.out), [])

    def test_a_dry_run_with_the_flag_opens_nothing(self) -> None:
        result = self.run_convert(self.dir / "missing.png", "a.jpg", srgb=True, dry_run=True)
        self.assertEqual(result.status, "planned")


class CompressFileTests(TempDirCase):
    def run_compress(self, source: Path, name: str, **fields: object):  # noqa: ANN201
        options = {
            "quality": None,
            "size_limit": None,
            "max_side": None,
            "background": None,
            "strip": False,
            "overwrite": False,
            "dry_run": False,
        }
        options.update(fields)
        return image_compress.compress_file(source, self.out / name, **options)

    def big(self, name: str = "p3.png") -> Path:
        path = self.dir / name
        save_with_profile(path, picture(size=(400, 300)), display_p3_profile())
        return path

    def test_the_colour_note_ends_the_result_line(self) -> None:
        result = self.run_compress(self.big(), "a.jpg", srgb=True)
        self.assertEqual(result.status, "compressed", result.detail)
        self.assertRegex(result.detail, r", kept 400x300, " + re.escape(NOTE) + r"$")

    def test_the_note_follows_the_resized_text(self) -> None:
        result = self.run_compress(self.big(), "a.jpg", srgb=True, max_side=200)
        self.assertRegex(result.detail, r"resized to 200x150, " + re.escape(NOTE) + r"$")

    def test_the_compressed_copy_holds_srgb_colours_and_the_srgb_profile(self) -> None:
        self.run_compress(self.big(), "a.jpg", srgb=True, max_side=200)
        target = self.out / "a.jpg"
        self.assertTrue(near(pixel(target, (20, 75)), expected_srgb(P3_ORANGE), 12))
        self.assertEqual(description(profile_of(target)), BUILT_IN)

    def test_a_size_search_converts_every_attempt(self) -> None:
        source = self.dir / "noisy.png"
        data = random.Random(3).randbytes(300 * 300 * 3)
        save_with_profile(source, Image.frombytes("RGB", (300, 300), data), display_p3_profile())
        result = self.run_compress(source, "a.jpg", srgb=True, size_limit=20_000)
        self.assertEqual(result.status, "compressed", result.detail)
        self.assertTrue(result.detail.endswith(NOTE), result.detail)
        self.assertEqual(description(profile_of(self.out / "a.jpg")), BUILT_IN)

    def test_without_the_flag_the_line_has_no_note(self) -> None:
        result = self.run_compress(self.big(), "a.jpg")
        self.assertNotIn("sRGB", result.detail)

    def test_an_untagged_source_has_no_note(self) -> None:
        path = self.dir / "u.png"
        save_with_profile(path, picture(size=(400, 300)), None)
        result = self.run_compress(path, "a.jpg", srgb=True)
        self.assertEqual(result.status, "compressed", result.detail)
        self.assertNotIn("sRGB", result.detail)

    def test_strip_with_srgb_leaves_the_srgb_profile_and_no_exif(self) -> None:
        exif = Image.Exif()
        exif[0x010F] = "AcmeCamCo"
        source = self.dir / "photo.jpg"
        save_with_profile(
            source, picture(size=(400, 300)), display_p3_profile(), exif=exif.tobytes(), quality=100
        )
        result = self.run_compress(source, "a.jpg", srgb=True, strip=True, max_side=200)
        self.assertEqual(result.status, "compressed", result.detail)
        target = self.out / "a.jpg"
        self.assertNotIn(b"AcmeCamCo", target.read_bytes())
        self.assertEqual(description(profile_of(target)), BUILT_IN)

    def test_a_mismatched_profile_fails_that_file(self) -> None:
        source = cmyk_with_p3(self.dir / "cmyk.jpg", (64, 64))
        result = self.run_compress(source, "a.jpg", srgb=True)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.detail, MISMATCH)
        self.assertEqual(os.listdir(self.out), [])


class ResizeFileTests(TempDirCase):
    def run_resize(self, source: Path, name: str, plan: resize.SizePlan, **fields: object):  # noqa: ANN201
        options = {
            "quality": None,
            "background": None,
            "strip": False,
            "overwrite": False,
            "dry_run": False,
        }
        options.update(fields)
        return resize.resize_file(source, self.out / name, plan, **options)

    def test_the_colour_note_follows_the_sizes(self) -> None:
        plan = resize.SizePlan(width=32, height=24, enlarged=False)
        result = self.run_resize(self.p3("p3.png"), "a.png", plan, srgb=True)
        self.assertEqual(result.status, "resized")
        self.assertEqual(result.detail, f"64x48 -> 32x24, {NOTE}")
        self.assertTrue(near(pixel(self.out / "a.png", (4, 12)), expected_srgb(P3_ORANGE)))
        self.assertEqual(description(profile_of(self.out / "a.png")), BUILT_IN)

    def test_the_enlarged_note_comes_before_the_colour_note(self) -> None:
        plan = resize.SizePlan(width=128, height=96, enlarged=True)
        result = self.run_resize(self.p3("p3.png"), "a.png", plan, srgb=True)
        self.assertEqual(result.detail, f"64x48 -> 128x96, enlarged; may look soft, {NOTE}")

    def test_without_the_flag_the_detail_is_unchanged_and_the_profile_stays(self) -> None:
        plan = resize.SizePlan(width=32, height=24, enlarged=False)
        result = self.run_resize(self.p3("p3.png"), "a.png", plan)
        self.assertEqual(result.detail, "64x48 -> 32x24")
        self.assertEqual(description(profile_of(self.out / "a.png")), "Display P3")

    def test_an_untagged_source_has_no_note(self) -> None:
        plan = resize.SizePlan(width=32, height=24, enlarged=False)
        result = self.run_resize(self.tagged("u.png", None), "a.png", plan, srgb=True)
        self.assertEqual(result.detail, "64x48 -> 32x24")

    def test_a_mismatched_profile_fails_that_file(self) -> None:
        source = cmyk_with_p3(self.dir / "cmyk.jpg")
        plan = resize.SizePlan(width=32, height=24, enlarged=False)
        result = self.run_resize(source, "a.jpg", plan, srgb=True)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.detail, MISMATCH)
        self.assertEqual(os.listdir(self.out), [])


# --- the command line ---------------------------------------------------------------


def jzr(*args: str):  # noqa: ANN201
    return runner.invoke(app, ["image", *args])


class CliTests(TempDirCase):
    def test_convert_with_the_flag_converts_and_prints_the_note(self) -> None:
        self.p3("p3.png")
        result = jzr("convert", "p3.png", "--to", "jpg", "--srgb", "--outdir", "out")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(NOTE, result.output)
        target = self.out / "p3.jpg"
        self.assertEqual(description(profile_of(target)), BUILT_IN)
        self.assertTrue(near(pixel(target, (8, 24)), expected_srgb(P3_ORANGE), 12))

    def test_convert_without_the_flag_prints_no_note_and_keeps_the_profile(self) -> None:
        self.p3("p3.png")
        result = jzr("convert", "p3.png", "--to", "jpg", "--outdir", "out")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertNotIn("sRGB", result.output)
        self.assertEqual(description(profile_of(self.out / "p3.jpg")), "Display P3")

    def test_a_pair_command_accepts_the_flag(self) -> None:
        self.p3("p3.png")
        result = jzr("png2jpg", "p3.png", "--srgb", "--outdir", "out")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(NOTE, result.output)
        self.assertEqual(description(profile_of(self.out / "p3.jpg")), BUILT_IN)

    def test_compress_prints_the_note_at_the_end_of_the_line(self) -> None:
        save_with_profile(self.dir / "p3.png", picture(size=(400, 300)), display_p3_profile())
        result = jzr(
            "compress", "p3.png", "--to", "jpg", "--max-side", "200", "--srgb", "--outdir", "out"
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertRegex(result.output, "(?m)" + re.escape(NOTE) + r"\)?$")
        (written,) = list(self.out.iterdir())
        self.assertEqual(description(profile_of(written)), BUILT_IN)

    def test_resize_prints_the_note_after_the_sizes(self) -> None:
        self.p3("p3.png")
        result = jzr("resize", "p3.png", "--width", "32", "--srgb", "--outdir", "out")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(f"64x48 -> 32x24, {NOTE}", " ".join(result.output.split()))
        (written,) = list(self.out.iterdir())
        self.assertEqual(description(profile_of(written)), BUILT_IN)

    def test_a_file_with_a_mismatched_profile_fails_alone_and_the_exit_code_is_1(self) -> None:
        self.p3("good.png")
        cmyk_with_p3(self.dir / "bad.jpg", (32, 32))
        result = jzr("convert", "good.png", "bad.jpg", "--to", "webp", "--srgb", "--outdir", "out")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn(MISMATCH, result.output)
        self.assertEqual(sorted(os.listdir(self.out)), ["good.webp"])

    def test_resize_and_compress_fail_a_mismatched_file_alone_too(self) -> None:
        self.p3("good.png")
        cmyk_with_p3(self.dir / "bad.jpg", (64, 64))
        result = jzr("resize", "good.png", "bad.jpg", "--width", "32", "--srgb", "--outdir", "out")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn(MISMATCH, result.output)
        self.assertEqual(len(os.listdir(self.out)), 1)
        result = jzr("compress", "bad.jpg", "--srgb", "--outdir", "out2")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertIn(MISMATCH, result.output)
        self.assertEqual(os.listdir(self.dir / "out2") if (self.dir / "out2").exists() else [], [])

    def test_the_magick_backend_with_the_flag_is_a_usage_error(self) -> None:
        self.p3("p3.png")
        with mock.patch(PATCH_BACKEND, return_value=("magick", ["magick"])):
            result = jzr(
                "convert",
                "p3.png",
                "--to",
                "jpg",
                "--backend",
                "magick",
                "--srgb",
                "--outdir",
                "out",
            )
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertIn(MAGICK_ONLY, result.output)
        self.assertEqual(os.listdir(self.out), [])

    def test_a_pair_command_with_the_magick_backend_and_the_flag_is_a_usage_error(self) -> None:
        self.p3("p3.png")
        with mock.patch(PATCH_BACKEND, return_value=("magick", ["magick"])):
            result = jzr("png2jpg", "p3.png", "-b", "magick", "--srgb", "--outdir", "out")
        self.assertEqual(result.exit_code, 2, result.output)
        self.assertIn(MAGICK_ONLY, result.output)

    def test_without_littlecms_each_command_stops_before_any_file(self) -> None:
        self.p3("p3.png")
        commands = (
            ("convert", "p3.png", "--to", "jpg"),
            ("png2jpg", "p3.png"),
            ("compress", "p3.png", "--to", "jpg"),
            ("resize", "p3.png", "--width", "32"),
        )
        for command in commands:
            with self.subTest(command[0]), mock.patch(AVAILABLE, return_value=False):
                result = jzr(*command, "--srgb", "--outdir", "out")
                self.assertEqual(result.exit_code, 1, result.output)
                self.assertIn(UNAVAILABLE, result.output)
                self.assertEqual(os.listdir(self.out), [])

    def test_without_littlecms_nothing_is_written_beside_the_source_either(self) -> None:
        self.p3("p3.png")
        with mock.patch(AVAILABLE, return_value=False):
            result = jzr("convert", "p3.png", "--to", "jpg", "--srgb")
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(sorted(os.listdir(self.dir)), ["out", "p3.png"])

    def test_without_the_flag_a_missing_littlecms_does_not_matter(self) -> None:
        self.p3("p3.png")
        with mock.patch(AVAILABLE, return_value=False):
            result = jzr("convert", "p3.png", "--to", "jpg", "--outdir", "out")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertTrue((self.out / "p3.jpg").exists())

    def test_a_dry_run_works_without_littlecms(self) -> None:
        self.p3("p3.png")
        commands = (
            ("convert", "p3.png", "--to", "jpg"),
            ("compress", "p3.png", "--to", "jpg"),
            ("resize", "p3.png", "--width", "32"),
        )
        for command in commands:
            with self.subTest(command[0]), mock.patch(AVAILABLE, return_value=False):
                result = jzr(*command, "--srgb", "--dry-run", "--outdir", "out")
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertNotIn(UNAVAILABLE, result.output)
                self.assertEqual(os.listdir(self.out), [])

    def test_a_dry_run_prints_the_same_lines_with_and_without_the_flag(self) -> None:
        self.p3("p3.png")
        commands = (
            ("convert", "p3.png", "--to", "jpg"),
            ("compress", "p3.png", "--to", "jpg"),
            ("resize", "p3.png", "--width", "32"),
        )
        for command in commands:
            with self.subTest(command[0]):
                plain = jzr(*command, "--dry-run", "--outdir", "out")
                flagged = jzr(*command, "--srgb", "--dry-run", "--outdir", "out")
                self.assertEqual(flagged.exit_code, 0, flagged.output)
                self.assertEqual(flagged.output, plain.output)

    def test_help_describes_the_flag_on_each_command(self) -> None:
        for command in ("convert", "png2jpg", "compress", "resize"):
            with self.subTest(command):
                result = jzr(command, "-h")
                text = " ".join(result.stdout.split())
                self.assertIn("--srgb", text)
                self.assertIn("Display P3", text)
                self.assertIn("sRGB", text)


# --- start-up and tool schemas ---------------------------------------------------------


class StartupTests(unittest.TestCase):
    def check(self, *args: str) -> None:
        obs = Observed(list(args))
        self.assertEqual(obs.exit_code, "0", obs.describe())
        for name in ("PIL", "PIL.ImageCms", "pillow_heif"):
            self.assertFalse(obs.loaded(name), f"{name} was imported\n{obs.describe()}")

    def test_help_with_the_flag_loads_no_pillow(self) -> None:
        for command in ("convert", "png2jpg", "compress", "resize"):
            with self.subTest(command):
                obs = Observed(["image", command, "-h"])
                self.assertEqual(obs.exit_code, "0", obs.describe())
                self.assertIn("--srgb", obs.stdout)
                self.assertFalse(obs.loaded("PIL"), obs.describe())
                self.assertFalse(obs.loaded("PIL.ImageCms"), obs.describe())

    def test_dry_runs_with_the_flag_load_no_pillow(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jzr-srgb-start-") as folder:
            source = str(Path(folder) / "a.png")
            Path(source).write_bytes(b"not read in a dry run")
            out = str(Path(folder) / "out")
            flags = ["--srgb", "--dry-run", "--outdir", out]
            self.check("image", "convert", source, "--to", "jpg", *flags)
            self.check("image", "png2jpg", source, *flags)
            self.check("image", "compress", source, "--to", "jpg", *flags)

    def test_a_resize_dry_run_with_the_flag_loads_no_colour_engine(self) -> None:
        # A resize dry run reads each image's size, so it loads Pillow, but
        # nothing converts colours.
        with tempfile.TemporaryDirectory(prefix="jzr-srgb-start-") as folder:
            source = Path(folder) / "a.png"
            save_with_profile(source, picture(), display_p3_profile())
            out = str(Path(folder) / "out")
            obs = Observed(
                [
                    "image",
                    "resize",
                    str(source),
                    "--width",
                    "10",
                    "--srgb",
                    "--dry-run",
                    "--outdir",
                    out,
                ]
            )
            self.assertEqual(obs.exit_code, "0", obs.describe())
            self.assertFalse(obs.loaded("PIL.ImageCms"), obs.describe())


class ToolSchemaTests(unittest.TestCase):
    def spec(self, name: str):  # noqa: ANN202
        return {spec.name: spec for spec in _mcp_tools.tools()}[name]

    def test_the_three_image_tools_offer_a_boolean_srgb_property(self) -> None:
        for name in ("image_convert", "image_compress", "image_resize"):
            with self.subTest(name):
                properties = self.spec(name).schema["properties"]
                self.assertIn("srgb", properties)
                self.assertEqual(properties["srgb"]["type"], "boolean")

    def test_a_srgb_argument_becomes_the_flag_only_when_true(self) -> None:
        spec = self.spec("image_convert")
        arguments = {"sources": ["/x/a.png"], "to": "jpg"}
        self.assertIn("--srgb", _mcp_tools.argv(spec, {**arguments, "srgb": True}))
        self.assertNotIn("--srgb", _mcp_tools.argv(spec, {**arguments, "srgb": False}))


if __name__ == "__main__":
    unittest.main()
