"""Tests for ``jzr_tools.terminal``: when output is styled, and how each piece looks."""

from __future__ import annotations

import dataclasses
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import jzr_tools
from jzr_tools import terminal
from jzr_tools.core.display import display_width
from jzr_tools.frame import ASCII, UNICODE, Painter
from jzr_tools.terminal import ASCII_MARKS, MARKS, Terminal

SRC_PATH = Path(jzr_tools.__file__).resolve().parents[1]
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
OVERRIDES = ("FORCE_COLOR", "NO_COLOR", "JZR_PLAIN")
RED, YELLOW, GREEN = "\x1b[31m", "\x1b[33m", "\x1b[32m"


def strip(text: str) -> str:
    return ANSI.sub("", text)


class FakeStream:
    """A text stream that says whether it is a terminal, and how it encodes."""

    def __init__(self, tty: bool | type[Exception], encoding: str = "utf-8") -> None:
        self._tty = tty
        self.encoding = encoding

    def isatty(self) -> bool:
        if isinstance(self._tty, type):
            raise self._tty("closed")
        return self._tty

    def write(self, text: str) -> int:
        return len(text)

    def flush(self) -> None:
        pass


def detect(
    *,
    out=False,
    err=False,
    env: dict[str, str] | None = None,
    use_err: bool = False,
    out_encoding: str = "utf-8",
    err_encoding: str = "utf-8",
    columns: int = 100,
) -> Terminal:
    """Run ``Terminal.detect`` against fake streams, an exact environment and a fixed size."""
    clean = {k: v for k, v in os.environ.items() if k not in OVERRIDES}
    # A folder that does not exist: the developer's own settings are not read.
    clean["JZR_CONFIG_DIR"] = os.path.join(tempfile.gettempdir(), "jzr-no-settings-here")
    clean.update(env or {})
    size = os.terminal_size((columns, 30))
    with (
        mock.patch.dict(os.environ, clean, clear=True),
        mock.patch.object(sys, "stdout", FakeStream(out, out_encoding)),
        mock.patch.object(sys, "stderr", FakeStream(err, err_encoding)),
        mock.patch("shutil.get_terminal_size", return_value=size),
    ):
        return Terminal.detect(err=use_err)


def shown(
    *, color: bool = False, ascii: bool = False, width: int | None = None, styled: bool = True
) -> Terminal:
    return Terminal(styled=styled, color=color, ascii=ascii, width=width)


class ConstantsTests(unittest.TestCase):
    def test_marks_for_a_unicode_terminal(self) -> None:
        self.assertEqual(MARKS, {"ok": "✓", "skip": "↷", "fail": "✗", "warn": "!", "info": "·"})
        self.assertEqual((terminal.ARROW, terminal.SEPARATOR), ("→", " · "))

    def test_marks_for_a_terminal_that_cannot_show_symbols(self) -> None:
        self.assertEqual(
            ASCII_MARKS, {"ok": "+", "skip": "-", "fail": "x", "warn": "!", "info": "*"}
        )
        self.assertEqual((terminal.ASCII_ARROW, terminal.ASCII_SEPARATOR), ("->", ", "))

    def test_a_terminal_cannot_be_changed_after_it_is_made(self) -> None:
        with self.assertRaises(dataclasses.FrozenInstanceError):
            shown().styled = False  # type: ignore[misc]


class DetectTests(unittest.TestCase):
    def test_a_terminal_is_styled_with_colour_and_its_width_less_one_column(self) -> None:
        found = detect(out=True, columns=100)

        self.assertEqual((found.styled, found.color, found.width), (True, True, 99))
        self.assertFalse(found.ascii)

    def test_width_follows_the_size_of_the_terminal(self) -> None:
        for columns in (40, 80, 200):
            with self.subTest(columns=columns):
                self.assertEqual(detect(out=True, columns=columns).width, columns - 1)

    def test_a_pipe_is_not_styled_and_has_no_colour_or_width(self) -> None:
        found = detect(out=False, columns=100)

        self.assertEqual((found.styled, found.color, found.width), (False, False, None))

    def test_a_stream_whose_isatty_raises_counts_as_a_pipe(self) -> None:
        for error in (ValueError, OSError, AttributeError):
            with self.subTest(error=error.__name__):
                found = detect(out=error)

                self.assertEqual((found.styled, found.color, found.width), (False, False, None))

    def test_no_color_keeps_the_layout_of_a_terminal_and_drops_the_colour(self) -> None:
        found = detect(out=True, env={"NO_COLOR": "1"}, columns=100)

        self.assertEqual((found.styled, found.color, found.width), (True, False, 99))

    def test_no_color_does_not_style_a_pipe(self) -> None:
        found = detect(out=False, env={"NO_COLOR": "1"})

        self.assertEqual((found.styled, found.color), (False, False))

    def test_force_color_styles_a_pipe_with_colour_and_no_width_limit(self) -> None:
        found = detect(out=False, env={"FORCE_COLOR": "1"}, columns=100)

        self.assertEqual((found.styled, found.color, found.width), (True, True, None))

    def test_force_color_with_no_color_styles_a_pipe_without_colour(self) -> None:
        found = detect(out=False, env={"FORCE_COLOR": "1", "NO_COLOR": "1"})

        self.assertEqual((found.styled, found.color, found.width), (True, False, None))

    def test_force_color_on_a_terminal_still_uses_the_terminal_width(self) -> None:
        found = detect(out=True, env={"FORCE_COLOR": "1"}, columns=60)

        self.assertEqual((found.styled, found.color, found.width), (True, True, 59))

    def test_jzr_plain_turns_everything_off_on_a_terminal(self) -> None:
        found = detect(out=True, env={"JZR_PLAIN": "1"})

        self.assertEqual((found.styled, found.color, found.width), (False, False, None))

    def test_jzr_plain_wins_over_force_color(self) -> None:
        found = detect(out=False, env={"JZR_PLAIN": "1", "FORCE_COLOR": "1"})

        self.assertEqual((found.styled, found.color, found.width), (False, False, None))

    def test_values_that_are_empty_or_zero_count_as_not_set(self) -> None:
        for value in ("", "0"):
            with self.subTest(value=value):
                piped = detect(out=False, env={"FORCE_COLOR": value})
                self.assertEqual((piped.styled, piped.color), (False, False))

                coloured = detect(out=True, env={"NO_COLOR": value})
                self.assertEqual((coloured.styled, coloured.color), (True, True))

                styled = detect(out=True, env={"JZR_PLAIN": value})
                self.assertEqual((styled.styled, styled.color), (True, True))

    def test_other_values_count_as_set(self) -> None:
        for value in ("1", "yes", "true", "00"):
            with self.subTest(value=value):
                self.assertTrue(detect(out=False, env={"FORCE_COLOR": value}).styled)
                self.assertFalse(detect(out=True, env={"NO_COLOR": value}).color)
                self.assertFalse(detect(out=True, env={"JZR_PLAIN": value}).styled)

    def test_the_default_reads_stdout_and_err_reads_stderr(self) -> None:
        only_stdout = dict(out=True, err=False)
        only_stderr = dict(out=False, err=True)

        self.assertTrue(detect(**only_stdout).styled)
        self.assertFalse(detect(**only_stdout, use_err=True).styled)
        self.assertFalse(detect(**only_stderr).styled)
        self.assertTrue(detect(**only_stderr, use_err=True).styled)

    def test_err_takes_the_width_colour_and_overrides_the_same_way(self) -> None:
        found = detect(err=True, use_err=True, columns=70)
        self.assertEqual((found.styled, found.color, found.width), (True, True, 69))

        found = detect(err=True, use_err=True, env={"NO_COLOR": "1"}, columns=70)
        self.assertEqual((found.styled, found.color, found.width), (True, False, 69))

        found = detect(err=False, use_err=True, env={"FORCE_COLOR": "1"}, columns=70)
        self.assertEqual((found.styled, found.color, found.width), (True, True, None))

        found = detect(err=True, use_err=True, env={"JZR_PLAIN": "1"})
        self.assertEqual((found.styled, found.color, found.width), (False, False, None))

    def test_an_encoding_that_cannot_show_the_symbols_gets_ascii(self) -> None:
        for encoding in ("cp1252", "ascii", "latin-1"):
            with self.subTest(encoding=encoding):
                self.assertTrue(detect(out=True, out_encoding=encoding).ascii)

    def test_a_unicode_encoding_keeps_the_symbols(self) -> None:
        for encoding in ("utf-8", "utf-16"):
            with self.subTest(encoding=encoding):
                self.assertFalse(detect(out=True, out_encoding=encoding).ascii)

    def test_ascii_is_decided_whatever_the_style(self) -> None:
        for env in ({}, {"JZR_PLAIN": "1"}, {"FORCE_COLOR": "1"}):
            for out in (True, False):
                with self.subTest(env=env, tty=out):
                    self.assertTrue(detect(out=out, env=env, out_encoding="cp1252").ascii)
                    self.assertFalse(detect(out=out, env=env, out_encoding="utf-8").ascii)

    def test_ascii_follows_the_encoding_of_the_stream_that_is_asked_about(self) -> None:
        stdout_only = dict(out_encoding="cp1252", err_encoding="utf-8")
        stderr_only = dict(out_encoding="utf-8", err_encoding="cp1252")

        self.assertTrue(detect(out=True, err=True, **stdout_only).ascii)
        self.assertFalse(detect(out=True, err=True, use_err=True, **stdout_only).ascii)
        self.assertFalse(detect(out=True, err=True, **stderr_only).ascii)
        self.assertTrue(detect(out=True, err=True, use_err=True, **stderr_only).ascii)


class PainterTests(unittest.TestCase):
    def test_the_painter_carries_the_colour_and_the_glyph_set(self) -> None:
        for color in (False, True):
            for ascii in (False, True):
                with self.subTest(color=color, ascii=ascii):
                    painter = shown(color=color, ascii=ascii).painter

                    self.assertIsInstance(painter, Painter)
                    self.assertEqual(painter.color, color)
                    self.assertEqual(painter.glyphs, ASCII if ascii else UNICODE)


class MarkTests(unittest.TestCase):
    def test_each_mark_in_unicode_and_ascii_without_colour(self) -> None:
        expected = {
            "ok": ("✓", "+"),
            "skip": ("↷", "-"),
            "fail": ("✗", "x"),
            "warn": ("!", "!"),
            "info": ("·", "*"),
        }
        for kind, (uni, plain) in expected.items():
            with self.subTest(kind=kind):
                self.assertEqual(shown().mark(kind), uni)
                self.assertEqual(shown(ascii=True).mark(kind), plain)

    def test_colour_wraps_the_mark_and_changes_nothing_else(self) -> None:
        for kind in MARKS:
            for ascii in (False, True):
                with self.subTest(kind=kind, ascii=ascii):
                    plain = shown(ascii=ascii).mark(kind)
                    coloured = shown(color=True, ascii=ascii).mark(kind)

                    self.assertIn("\x1b", coloured)
                    self.assertEqual(strip(coloured), plain)

    def test_ok_is_green_skip_and_warn_yellow_fail_red(self) -> None:
        coloured = shown(color=True)

        self.assertIn(GREEN, coloured.mark("ok"))
        self.assertIn(YELLOW, coloured.mark("skip"))
        self.assertIn(YELLOW, coloured.mark("warn"))
        self.assertIn(RED, coloured.mark("fail"))

    def test_without_colour_there_are_no_escape_codes(self) -> None:
        for kind in MARKS:
            self.assertNotIn("\x1b", shown().mark(kind))

    def test_the_pieces_draw_the_styled_form_even_when_styled_is_false(self) -> None:
        self.assertEqual(shown(styled=False).mark("ok"), "✓")


class WorkingFolderCase(unittest.TestCase):
    """Runs each test with a scratch folder as the current folder."""

    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.base = Path(holder.name).resolve()
        self.work = self.base / "work"
        self.work.mkdir()
        (self.base / "other").mkdir()
        previous = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, previous)


class PathTests(WorkingFolderCase):
    def test_a_path_inside_the_current_folder_is_shown_relative(self) -> None:
        self.assertEqual(shown().path(self.work / "a.png"), "a.png")

    def test_a_nested_path_keeps_the_native_separator_and_has_no_dot_prefix(self) -> None:
        text = shown().path(self.work / "out" / "a.webp")

        self.assertEqual(text, os.path.join("out", "a.webp"))
        self.assertFalse(text.startswith("."))

    def test_a_relative_argument_stays_relative(self) -> None:
        self.assertEqual(shown().path("pics/a.png"), os.path.join("pics", "a.png"))
        self.assertEqual(shown().path(Path("a.png")), "a.png")

    def test_a_path_outside_the_current_folder_is_unchanged(self) -> None:
        outside = self.base / "other" / "a.png"

        self.assertEqual(shown().path(outside), str(outside))

    def test_a_sibling_whose_name_starts_like_the_folder_is_outside_it(self) -> None:
        sibling = self.base / "work-two" / "a.png"

        self.assertEqual(shown().path(sibling), str(sibling))

    def test_the_current_folder_itself_stays_as_given(self) -> None:
        self.assertEqual(shown().path(self.work), str(self.work))

    def test_a_parent_of_the_current_folder_is_unchanged(self) -> None:
        self.assertEqual(shown().path(self.base), str(self.base))


class AddressTests(unittest.TestCase):
    """An address in a result line is shown as its site and the id of what it names."""

    def test_site_and_id_of_common_addresses(self) -> None:
        cases = {
            "https://youtube.com/shorts/d541xmiTkV0?si=p1pkzEi28LoTRoJe": "youtube d541xmiTkV0",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s": "youtube dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ?si=x": "youtube dQw4w9WgXcQ",
            "https://m.youtube.com/watch?v=abc": "youtube abc",
            "https://www.youtube.com/playlist?list=PLx0sYbCqOb8T": "youtube PLx0sYbCqOb8T",
            "https://www.tiktok.com/@someone/video/7300000000000000000": (
                "tiktok 7300000000000000000"
            ),
            "https://www.instagram.com/reel/C1a2B3c4D5e/": "instagram C1a2B3c4D5e",
            "https://x.com/someone/status/1790000000000000000": "x 1790000000000000000",
            "https://vimeo.com/76979871": "vimeo 76979871",
            "https://www.bbc.co.uk/news/av/world-12345": "bbc world-12345",
            "https://example.test/watch?v=abc123": "example abc123",
        }
        for address, expected in cases.items():
            with self.subTest(address):
                self.assertEqual(shown().path(address), expected)

    def test_an_address_without_an_id_shows_its_host(self) -> None:
        self.assertEqual(shown().path("https://www.example.com/"), "example.com")
        self.assertEqual(shown().path("https://example.com"), "example.com")

    def test_a_long_id_is_cut(self) -> None:
        address = "https://example.com/news/" + "a-very-long-article-slug-" * 4
        text = shown().path(address)

        self.assertTrue(text.startswith("example a-very-long"))
        self.assertTrue(text.endswith(UNICODE.cut))
        self.assertLessEqual(display_width(text), len("example ") + 24)
        self.assertTrue(shown(ascii=True).path(address).endswith(ASCII.cut))

    def test_the_site_is_dimmed_with_colour(self) -> None:
        text = shown(color=True).path("https://youtu.be/abc")

        self.assertIn("\x1b[", text)
        self.assertEqual(ANSI.sub("", text), "youtube abc")

    def test_what_is_not_a_web_address_stays_as_given(self) -> None:
        for given in ("ytsearch:cat videos", "ftp://host/file", "https://", "file:///tmp/a.mp4"):
            with self.subTest(given):
                self.assertEqual(shown().path(given), given)


class FitTests(unittest.TestCase):
    def test_a_line_that_fits_is_unchanged(self) -> None:
        self.assertEqual(shown(width=20).fit("x" * 20), "x" * 20)
        self.assertEqual(shown(width=20).fit("short"), "short")

    def test_without_a_width_nothing_is_cut(self) -> None:
        self.assertEqual(shown(width=None).fit("x" * 500), "x" * 500)

    def test_a_longer_line_is_cut_to_the_width_and_ends_with_the_marker(self) -> None:
        self.assertEqual(shown(width=20).fit("x" * 50), "x" * 19 + "…")
        self.assertEqual(shown(width=20, ascii=True).fit("x" * 50), "x" * 19 + ">")

    def test_wide_characters_are_counted_by_their_columns(self) -> None:
        line = shown(width=11).fit("サーバー" * 5)

        self.assertLessEqual(display_width(line), 11)
        self.assertTrue(line.endswith("…"))

    def test_a_cut_coloured_line_keeps_its_codes_closed(self) -> None:
        coloured = f"{RED}{'x' * 50}\x1b[0m"

        line = shown(width=20, color=True).fit(coloured)

        self.assertEqual(display_width(line), 20)
        self.assertEqual(strip(line), "x" * 19 + "…")
        self.assertIn("\x1b[0m", line)
        self.assertLess(line.index("\x1b[0m"), line.index("…"))


class ResultTests(WorkingFolderCase):
    def test_ok_line_with_a_target_and_a_detail(self) -> None:
        line = shown().result("ok", "a.png", "out/a.webp", "665 B → 204 B  −69%")

        self.assertEqual(line, f"✓ a.png → {os.path.join('out', 'a.webp')}  665 B → 204 B  −69%")

    def test_ok_line_without_a_detail_has_no_trailing_gap(self) -> None:
        line = shown().result("ok", "a.png", "a.webp")

        self.assertEqual(line, "✓ a.png → a.webp")

    def test_ok_line_in_ascii(self) -> None:
        line = shown(ascii=True).result("ok", "a.png", "a.webp", "665 B")

        self.assertEqual(line, "+ a.png -> a.webp  665 B")

    def test_skip_line_ignores_a_target(self) -> None:
        line = shown().result(
            "skip", "a.png", "ignored.webp", detail="target exists (use --overwrite)"
        )

        self.assertEqual(line, "↷ a.png  target exists (use --overwrite)")
        self.assertNotIn("ignored", line)

    def test_fail_line(self) -> None:
        line = shown().result("fail", "c.png", detail="cannot identify image file")

        self.assertEqual(line, "✗ c.png  cannot identify image file")

    def test_plan_line_has_a_dot_an_arrow_and_no_detail(self) -> None:
        self.assertEqual(shown().result("plan", "a.txt", "b.txt"), "· a.txt → b.txt")

    def test_skip_fail_and_plan_lines_in_ascii(self) -> None:
        term = shown(ascii=True)

        self.assertEqual(term.result("skip", "a", detail="why"), "- a  why")
        self.assertEqual(term.result("fail", "a", detail="why"), "x a  why")
        self.assertEqual(term.result("plan", "a", "b"), "* a -> b")

    def test_paths_inside_the_current_folder_are_shortened_and_others_are_not(self) -> None:
        inside = self.work / "pics" / "a.png"
        outside = self.base / "other" / "a.webp"

        line = shown().result("ok", inside, outside)

        self.assertEqual(line, f"✓ {os.path.join('pics', 'a.png')} → {outside}")

    def test_a_failing_source_is_shortened_too(self) -> None:
        line = shown().result("fail", self.work / "c.png", detail="broken")

        self.assertEqual(line, "✗ c.png  broken")

    def test_colour_only_adds_escape_codes(self) -> None:
        cases = [
            ("ok", "a.png", "a.webp", "665 B"),
            ("ok", "a.png", "a.webp", ""),
            ("skip", "a.png", None, "target exists"),
            ("fail", "a.png", None, "broken"),
            ("plan", "a.png", "b.png", ""),
        ]
        for ascii in (False, True):
            for kind, source, target, detail in cases:
                with self.subTest(kind=kind, ascii=ascii, detail=detail):
                    plain = shown(ascii=ascii).result(kind, source, target, detail)
                    coloured = shown(color=True, ascii=ascii).result(kind, source, target, detail)

                    self.assertIn("\x1b", coloured)
                    self.assertEqual(strip(coloured), plain)

    def test_without_colour_there_are_no_escape_codes(self) -> None:
        self.assertNotIn("\x1b", shown().result("ok", "a", "b", "c"))

    def test_the_detail_of_a_failure_is_red(self) -> None:
        line = shown(color=True).result("fail", "a.png", detail="broken file")

        self.assertIn(RED + "broken file", line)

    def test_the_detail_of_a_skip_is_not_red(self) -> None:
        line = shown(color=True).result("skip", "a.png", detail="target exists")

        self.assertNotIn(RED + "target exists", line)

    def test_lines_fit_the_width_and_never_exceed_it(self) -> None:
        long_source = self.base / "other" / ("deep-folder-" * 8) / "photograph-0001.png"
        long_target = self.base / "other" / ("deep-folder-" * 8) / "photograph-0001.webp"
        detail = "665 B → 204 B  −69%"
        for width in (80, 40):
            for ascii in (False, True):
                for color in (False, True):
                    term = shown(width=width, ascii=ascii, color=color)
                    lines = {
                        "ok": term.result("ok", long_source, long_target, detail),
                        "skip": term.result(
                            "skip", long_source, detail="target exists (use --overwrite)" * 3
                        ),
                        "fail": term.result(
                            "fail", long_source, detail="cannot identify image file" * 4
                        ),
                        "plan": term.result("plan", long_source, long_target),
                    }
                    for kind, line in lines.items():
                        with self.subTest(width=width, ascii=ascii, color=color, kind=kind):
                            self.assertLessEqual(display_width(line), width)
                            self.assertNotIn("\n", line)
                            self.assertTrue(
                                strip(line).startswith(
                                    shown(ascii=ascii).mark(kind if kind != "plan" else "info")
                                )
                            )

    def test_a_line_that_fits_is_not_cut(self) -> None:
        line = shown(width=80).result("ok", "a.png", "a.webp", "665 B")

        self.assertEqual(line, "✓ a.png → a.webp  665 B")
        self.assertNotIn("…", line)

    def test_a_cut_line_ends_with_the_marker(self) -> None:
        line = shown(width=30).result("ok", "a" * 40 + ".png", "b.webp", "665 B")

        self.assertEqual(display_width(line), 30)
        self.assertTrue(line.endswith("…"))
        self.assertTrue(shown(width=30, ascii=True).result("ok", "a" * 40, "b").endswith(">"))


class SummaryTests(unittest.TestCase):
    def test_counts_are_joined_in_sorted_order_with_the_separator(self) -> None:
        line = shown().summary({"skipped": 1, "converted": 2, "failed": 1})

        self.assertEqual(line, "2 converted · 1 failed · 1 skipped")

    def test_ascii_uses_a_comma(self) -> None:
        line = shown(ascii=True).summary({"merged": 1, "failed": 2})

        self.assertEqual(line, "2 failed, 1 merged")

    def test_zero_counts_are_left_out(self) -> None:
        line = shown().summary({"converted": 3, "skipped": 0, "failed": 0})

        self.assertEqual(line, "3 converted")

    def test_a_single_count(self) -> None:
        self.assertEqual(shown().summary({"trimmed": 1}), "1 trimmed")

    def test_the_line_has_no_label(self) -> None:
        self.assertNotIn(":", shown().summary({"converted": 2, "failed": 1}))

    def test_colour_only_adds_escape_codes(self) -> None:
        counts = {"converted": 2, "skipped": 1, "failed": 1}
        for ascii in (False, True):
            with self.subTest(ascii=ascii):
                plain = shown(ascii=ascii).summary(counts)
                coloured = shown(color=True, ascii=ascii).summary(counts)

                self.assertIn("\x1b", coloured)
                self.assertEqual(strip(coloured), plain)

    def test_failed_is_red_skipped_yellow_and_the_rest_green(self) -> None:
        term = shown(color=True)

        self.assertIn(RED, term.summary({"failed": 1}))
        self.assertNotIn(RED, term.summary({"converted": 1}))
        self.assertIn(YELLOW, term.summary({"skipped": 1}))
        self.assertNotIn(YELLOW, term.summary({"converted": 1}))
        self.assertIn(GREEN, term.summary({"converted": 1}))
        self.assertNotIn(GREEN, term.summary({"failed": 1}))

    def test_without_colour_there_are_no_escape_codes(self) -> None:
        self.assertNotIn("\x1b", shown().summary({"failed": 1, "converted": 2}))

    def test_lines_fit_the_width_and_never_exceed_it(self) -> None:
        counts = {"converted": 12, "skipped": 3, "failed": 7, "overwritten": 100}
        for width in (80, 40, 20):
            for ascii in (False, True):
                for color in (False, True):
                    with self.subTest(width=width, ascii=ascii, color=color):
                        line = shown(width=width, ascii=ascii, color=color).summary(counts)

                        self.assertLessEqual(display_width(line), width)
                        self.assertNotIn("\n", line)

    def test_a_short_summary_is_not_cut(self) -> None:
        line = shown(width=40).summary({"resized": 2})

        self.assertEqual(line, "2 resized")

    def test_a_note_follows_the_counts_after_one_space(self) -> None:
        line = shown().summary({"planned": 2}, "ImageMagick")

        self.assertEqual(line, "2 planned (ImageMagick)")

    def test_a_note_follows_the_counts_in_ascii(self) -> None:
        line = shown(ascii=True).summary({"failed": 1, "converted": 2}, "ImageMagick")

        self.assertEqual(line, "2 converted, 1 failed (ImageMagick)")

    def test_an_empty_note_adds_nothing(self) -> None:
        self.assertEqual(shown().summary({"planned": 2}, ""), "2 planned")
        self.assertEqual(shown().summary({"planned": 2}), "2 planned")

    def test_the_note_is_dim_and_the_counts_keep_their_colour(self) -> None:
        line = shown(color=True).summary({"failed": 1, "converted": 2}, "ImageMagick")

        self.assertEqual(strip(line), "2 converted · 1 failed (ImageMagick)")
        self.assertIn(GREEN, line)
        self.assertIn(RED, line)
        self.assertIn(" \x1b[2m(ImageMagick)", line)
        self.assertNotIn(GREEN + "(ImageMagick)", line)
        self.assertNotIn(RED + "(ImageMagick)", line)

    def test_without_colour_the_note_has_no_escape_codes(self) -> None:
        self.assertNotIn("\x1b", shown().summary({"planned": 2}, "ImageMagick"))

    def test_a_note_does_not_break_the_width(self) -> None:
        counts = {"converted": 12, "skipped": 3, "failed": 7}
        for width in (80, 30, 20):
            for ascii in (False, True):
                for color in (False, True):
                    with self.subTest(width=width, ascii=ascii, color=color):
                        line = shown(width=width, ascii=ascii, color=color).summary(
                            counts, "ImageMagick"
                        )

                        self.assertLessEqual(display_width(line), width)
                        self.assertNotIn("\n", line)

    def test_a_note_that_fits_is_kept_whole(self) -> None:
        line = shown(width=80).summary({"planned": 2}, "ImageMagick")

        self.assertTrue(line.endswith("(ImageMagick)"))


class StatusTests(unittest.TestCase):
    def test_a_mark_and_the_text(self) -> None:
        term = shown()

        self.assertEqual(term.status("ok", "installed ffmpeg 7.1.1"), "✓ installed ffmpeg 7.1.1")
        self.assertEqual(term.status("warn", "already up to date"), "! already up to date")
        self.assertEqual(term.status("fail", "no network"), "✗ no network")
        self.assertEqual(term.status("info", "nothing to do"), "· nothing to do")

    def test_ascii_marks(self) -> None:
        term = shown(ascii=True)

        self.assertEqual(term.status("ok", "installed"), "+ installed")
        self.assertEqual(term.status("fail", "broken"), "x broken")

    def test_colour_only_adds_escape_codes(self) -> None:
        for kind in MARKS:
            with self.subTest(kind=kind):
                coloured = shown(color=True).status(kind, "some text")

                self.assertIn("\x1b", coloured)
                self.assertEqual(strip(coloured), shown().status(kind, "some text"))

    def test_lines_fit_the_width_and_never_exceed_it(self) -> None:
        text = "installed ffmpeg into " + "/very/long/folder/name" * 10
        for width in (80, 40):
            for ascii in (False, True):
                for color in (False, True):
                    with self.subTest(width=width, ascii=ascii, color=color):
                        line = shown(width=width, ascii=ascii, color=color).status("ok", text)

                        self.assertLessEqual(display_width(line), width)
                        self.assertTrue(strip(line).startswith(shown(ascii=ascii).mark("ok")))

    def test_a_short_line_is_not_cut(self) -> None:
        self.assertEqual(shown(width=40).status("ok", "done"), "✓ done")


class CardTests(unittest.TestCase):
    ROWS = [("Format", "PNG"), ("Size", "10 B")]

    def test_the_exact_frame_in_unicode(self) -> None:
        text = shown().card("a.png", self.ROWS)

        self.assertEqual(
            text,
            "╭─ a.png ────────╮\n│  Format  PNG   │\n│  Size    10 B  │\n╰────────────────╯\n",
        )

    def test_the_exact_frame_in_ascii(self) -> None:
        text = shown(ascii=True).card("a.png", self.ROWS)

        self.assertEqual(
            text,
            "+- a.png --------+\n|  Format  PNG   |\n|  Size    10 B  |\n+----------------+\n",
        )

    def test_keys_are_padded_to_the_widest_key(self) -> None:
        text = shown().card("t", [("A", "1"), ("Longer key", "2")])

        rows = text.splitlines()[1:-1]
        self.assertEqual([r[3:].rstrip(" │") for r in rows], ["A           1", "Longer key  2"])

    def test_the_frame_starts_with_the_corner_and_ends_with_a_newline(self) -> None:
        text = shown().card("title", self.ROWS)

        self.assertTrue(text.startswith("╭"))
        self.assertTrue(text.endswith("\n"))
        self.assertFalse(text.endswith("\n\n"))

    def test_every_line_is_as_wide_as_the_first(self) -> None:
        text = shown().card("a longer title than any row", [("k", "v"), ("サーバー", "名前")])

        lines = text.splitlines()
        self.assertEqual({display_width(line) for line in lines}, {display_width(lines[0])})

    def test_colour_only_adds_escape_codes(self) -> None:
        for ascii in (False, True):
            with self.subTest(ascii=ascii):
                plain = shown(ascii=ascii).card("a.png", self.ROWS)
                coloured = shown(color=True, ascii=ascii).card("a.png", self.ROWS)

                self.assertIn("\x1b", coloured)
                self.assertEqual(strip(coloured), plain)

    def test_without_colour_there_are_no_escape_codes(self) -> None:
        self.assertNotIn("\x1b", shown().card("a.png", self.ROWS))

    def test_no_line_is_wider_than_the_width(self) -> None:
        rows = [("Path", "/very/long/folder/" * 10 + "a.png"), ("Format", "PNG")]
        for width in (80, 40):
            for ascii in (False, True):
                with self.subTest(width=width, ascii=ascii):
                    text = shown(width=width, ascii=ascii).card("a.png", rows)

                    lines = text.splitlines()
                    self.assertEqual({display_width(line) for line in lines}, {width})
                    self.assertTrue(text.endswith("\n"))
                    self.assertIn(">" if ascii else "…", text)

    def test_without_a_width_nothing_is_cut(self) -> None:
        value = "x" * 300
        text = shown(width=None).card("a.png", [("Path", value)])

        self.assertIn(value, text)


class TableTests(unittest.TestCase):
    HEADER = ["Name", "Size", "Note"]
    ROWS = [("a", "5", "x"), ("bbb", "10", "longer note")]

    @staticmethod
    def body(text: str, left: str = "│", right: str = "│") -> list[str]:
        """The content of each framed line, without borders or their padding."""
        lines = text.splitlines()[1:-1]
        return [line[len(left) + 2 : -(len(right) + 2)].rstrip() for line in lines]

    def test_columns_are_padded_and_numbers_right_aligned(self) -> None:
        text = shown().table("Files", self.HEADER, self.ROWS, numeric={1})

        self.assertEqual(
            self.body(text),
            [
                "Name  Size  Note",
                "a        5  x",
                "bbb     10  longer note",
            ],
        )

    def test_without_numeric_columns_everything_is_left_aligned(self) -> None:
        text = shown().table("Files", self.HEADER, self.ROWS)

        self.assertEqual(
            self.body(text),
            [
                "Name  Size  Note",
                "a     5     x",
                "bbb   10    longer note",
            ],
        )

    def test_the_last_column_is_not_padded(self) -> None:
        text = shown().table("Files", self.HEADER, self.ROWS, numeric={1})

        for line in self.body(text):
            self.assertEqual(line, line.rstrip())

    def test_a_numeric_column_widens_to_its_longest_figure(self) -> None:
        rows = [("a", "1,000,000", "x"), ("b", "2", "y")]
        text = shown().table("t", ["N", "Bytes", "Z"], rows, numeric={1})

        self.assertEqual(self.body(text), ["N      Bytes  Z", "a  1,000,000  x", "b          2  y"])

    def test_the_title_is_in_the_top_border_of_one_frame(self) -> None:
        text = shown().table("Files", self.HEADER, self.ROWS, numeric={1})

        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("╭─ Files "))
        self.assertTrue(lines[0].endswith("╮"))
        self.assertTrue(lines[-1].startswith("╰"))
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(len(lines), 2 + 1 + len(self.ROWS))
        self.assertEqual({display_width(line) for line in lines}, {display_width(lines[0])})

    def test_ascii_frame(self) -> None:
        text = shown(ascii=True).table("Files", self.HEADER, self.ROWS, numeric={1})

        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("+- Files "))
        self.assertTrue(lines[1].startswith("|  Name  Size  Note"))
        self.assertTrue(lines[-1].startswith("+--"))
        self.assertEqual(self.body(text, "|", "|")[1], "a        5  x")

    def test_colour_only_adds_escape_codes_and_the_header_is_dim(self) -> None:
        plain = shown().table("Files", self.HEADER, self.ROWS, numeric={1})
        coloured = shown(color=True).table("Files", self.HEADER, self.ROWS, numeric={1})

        self.assertEqual(strip(coloured), plain)
        self.assertIn("\x1b[2mName", coloured)
        self.assertNotIn("\x1b[2ma ", coloured)
        self.assertNotIn("\x1b[2mbbb", coloured)

    def test_without_colour_there_are_no_escape_codes(self) -> None:
        self.assertNotIn("\x1b", shown().table("Files", self.HEADER, self.ROWS))

    def test_no_line_is_wider_than_the_width(self) -> None:
        rows = [("a" * 60, "5", "n" * 100), ("bbb", "10", "short")]
        for width in (80, 40):
            for ascii in (False, True):
                with self.subTest(width=width, ascii=ascii):
                    text = shown(width=width, ascii=ascii).table(
                        "Files", self.HEADER, rows, numeric={1}
                    )

                    lines = text.splitlines()
                    self.assertEqual({display_width(line) for line in lines}, {width})
                    self.assertTrue(text.endswith("\n"))

    def test_without_a_width_nothing_is_cut(self) -> None:
        rows = [("a", "1", "n" * 300)]

        self.assertIn("n" * 300, shown().table("t", self.HEADER, rows))


class ImportCostTests(unittest.TestCase):
    HEAVY = ("PIL", "mutagen", "psutil", "pypdf", "pypdfium2", "openpyxl", "questionary")

    def test_importing_the_module_loads_none_of_the_heavy_libraries(self) -> None:
        code = (
            "import sys\n"
            "import jzr_tools.terminal\n"
            f"heavy = {self.HEAVY!r}\n"
            "loaded = sorted(m for m in sys.modules if m.split('.')[0] in heavy)\n"
            "print('@@LOADED@@' + ','.join(loaded))\n"
        )
        env = {**os.environ, "PYTHONPATH": str(SRC_PATH)}
        done = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120
        )

        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        line = next(ln for ln in done.stdout.splitlines() if ln.startswith("@@LOADED@@"))
        self.assertEqual(line[len("@@LOADED@@") :], "")


if __name__ == "__main__":
    unittest.main()
