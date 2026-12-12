"""Tests for the colours, font, icon and licence used by the menu progress window."""

from __future__ import annotations

import importlib
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_PATH = PROJECT_ROOT / "src"

EXPECTED_COLORS = {
    "bg": "#1c1c22",
    "bar": "#191A20",
    "panel": "#22222a",
    "text": "#F7F6F2",
    "muted": "#9a9aa3",
    "track": "#2a2a32",
    "border": "#3a3a43",
    "accent": "#00FF99",
    "on_accent": "#191A20",
    "failed": "#F09595",
    "skipped": "#EF9F27",
}


def _load_theme():
    sys.path.insert(0, str(SRC_PATH))
    try:
        return importlib.import_module("jzr_tools.menu_theme")
    finally:
        sys.path.remove(str(SRC_PATH))


def _package_dir() -> Path:
    package = importlib.import_module("jzr_tools")
    return Path(package.__file__).resolve().parent


class ColorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.theme = _load_theme()

    def test_colors_have_exactly_the_expected_keys(self) -> None:
        self.assertEqual(set(self.theme.COLORS), set(EXPECTED_COLORS))

    def test_each_color_has_the_expected_hex_value(self) -> None:
        for key, expected in EXPECTED_COLORS.items():
            with self.subTest(key=key):
                value = self.theme.COLORS[key]
                self.assertRegex(value, r"^#[0-9A-Fa-f]{6}$")
                self.assertEqual(value.lower(), expected.lower())

    def test_marker_made_is_the_accent(self) -> None:
        self.assertEqual(self.theme.marker("made").lower(), EXPECTED_COLORS["accent"].lower())

    def test_marker_failed_and_skipped_use_the_problem_colors(self) -> None:
        self.assertEqual(self.theme.marker("failed").lower(), EXPECTED_COLORS["failed"].lower())
        self.assertEqual(self.theme.marker("skipped").lower(), EXPECTED_COLORS["skipped"].lower())

    def test_marker_rejects_an_unknown_status(self) -> None:
        for status in ("unknown", "", "MADE"):
            with self.subTest(status=status):
                with self.assertRaises((KeyError, ValueError)):
                    self.theme.marker(status)


class DataFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.theme = _load_theme()
        cls.data_dir = (_package_dir() / "data" / "menu").resolve()

    def _checked(self, path_like) -> Path:
        path = Path(path_like)
        self.assertTrue(path.is_file(), f"{path} is not a file")
        resolved = path.resolve()
        self.assertTrue(
            resolved.is_relative_to(self.data_dir),
            f"{resolved} is not inside {self.data_dir}",
        )
        return resolved

    def test_font_file_is_a_truetype_font_in_the_package(self) -> None:
        path = self._checked(self.theme.font_file())
        self.assertEqual(path.suffix.lower(), ".ttf")
        head = path.read_bytes()[:4]
        self.assertIn(head, (b"\x00\x01\x00\x00", b"true"))

    def test_icon_file_is_an_ico_in_the_package(self) -> None:
        path = self._checked(self.theme.icon_file())
        self.assertEqual(path.suffix.lower(), ".ico")
        self.assertEqual(path.read_bytes()[:4], b"\x00\x00\x01\x00")

    def test_licence_file_names_the_font_and_its_licence(self) -> None:
        path = self._checked(self.theme.licence_file())
        text = path.read_text(encoding="utf-8", errors="replace")
        self.assertIn("SIL Open Font License", text)
        self.assertIn("JetBrains Mono", text)


class LoadFontTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.theme = _load_theme()

    def test_fallback_fonts_start_with_cascadia_mono_then_consolas(self) -> None:
        self.assertEqual(list(self.theme.FALLBACK_FONTS[:2]), ["Cascadia Mono", "Consolas"])

    def test_returns_the_shipped_family_when_a_face_was_added(self) -> None:
        calls: list[str] = []

        def fake(path: str) -> int:
            calls.append(path)
            return 1

        self.assertEqual(self.theme.load_font(add=fake), "JetBrains Mono")
        self.assertEqual(calls, [str(self.theme.font_file())])

    def test_returns_the_first_fallback_when_no_face_was_added(self) -> None:
        calls: list[str] = []

        def fake(path: str) -> int:
            calls.append(path)
            return 0

        self.assertEqual(self.theme.load_font(add=fake), self.theme.FALLBACK_FONTS[0])
        self.assertEqual(len(calls), 1)

    def test_returns_the_first_fallback_when_adding_raises_oserror(self) -> None:
        def fake(path: str) -> int:
            raise OSError("cannot load")

        self.assertEqual(self.theme.load_font(add=fake), self.theme.FALLBACK_FONTS[0])


class ImportCostTests(unittest.TestCase):
    def test_importing_the_theme_does_not_import_tkinter(self) -> None:
        code = (
            "import sys\n"
            "import jzr_tools.menu_theme\n"
            "print('@@TK@@' + str('tkinter' in sys.modules))\n"
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = str(SRC_PATH)
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("@@TK@@False", proc.stdout)


class NoticeTests(unittest.TestCase):
    def test_notice_names_the_font_and_its_licence(self) -> None:
        text = (PROJECT_ROOT / "NOTICE").read_text(encoding="utf-8")
        self.assertIn("JetBrains Mono", text)
        self.assertRegex(text, re.compile(r"SIL Open Font License"))


if __name__ == "__main__":
    unittest.main()
