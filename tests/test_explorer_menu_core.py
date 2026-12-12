"""Behaviour of the Explorer right-click menu logic in `jzr_tools.core.explorer_menu`.

The registry is an in-memory fake (see menu_fixtures.py); the real Windows
registry is never read or written.

Interface under test:
  ACTIONS                      ordered sequence of objects with `.id` and `.label`
  entries(python)              {".ext": [(key_name, label, command_line), ...]}
  action_argv(id, file)        jzr arguments without the program name
  UnknownAction                raised by action_argv for an unknown id
  install(registry, python)    -> number of file types written
  remove(registry)             -> number of file types the menu was removed from
  status(registry)             -> MenuStatus(installed, file_types, program, program_exists)
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from menu_fixtures import BASE, FakeRegistry  # noqa: E402

from jzr_tools.core import explorer_menu as menu  # noqa: E402
from jzr_tools.core import images, media, office  # noqa: E402

PYTHON = r"C:\Program Files\Python 312\python.exe"

MENU_ORDER = [
    "image-jpg",
    "image-png",
    "image-webp",
    "image-compress",
    "image-half",
    "image-strip",
    "video-mp4",
    "video-compress",
    "video-gif",
    "video-mp3",
    "audio-mp3",
    "audio-m4a",
    "audio-flac",
    "pdf-compress",
    "pdf-markdown",
    "doc-pdf",
]

LABELS = {
    "image-jpg": "Convert to JPG",
    "image-png": "Convert to PNG",
    "image-webp": "Convert to WebP",
    "image-compress": "Compress",
    "image-half": "Resize to 50%",
    "image-strip": "Remove metadata",
    "video-mp4": "Convert to MP4",
    "video-compress": "Compress",
    "video-gif": "Make GIF",
    "video-mp3": "Extract audio (MP3)",
    "audio-mp3": "Convert to MP3",
    "audio-m4a": "Convert to M4A",
    "audio-flac": "Convert to FLAC",
    "pdf-compress": "Compress",
    "pdf-markdown": "Extract text (Markdown)",
    "doc-pdf": "Convert to PDF",
}

EXPECTED_IDS = {
    ".png": ["image-jpg", "image-webp", "image-compress", "image-half", "image-strip"],
    ".jpg": ["image-png", "image-webp", "image-compress", "image-half", "image-strip"],
    ".jpeg": ["image-png", "image-webp", "image-compress", "image-half", "image-strip"],
    ".webp": ["image-jpg", "image-png", "image-compress", "image-half", "image-strip"],
    ".gif": ["image-jpg", "image-png", "image-webp", "image-compress", "image-half"],
    ".bmp": ["image-jpg", "image-png", "image-webp", "image-compress", "image-half"],
    ".mp4": ["video-compress", "video-gif", "video-mp3"],
    ".mkv": ["video-mp4", "video-compress", "video-gif", "video-mp3"],
    ".mov": ["video-mp4", "video-compress", "video-gif", "video-mp3"],
    ".mp3": ["audio-m4a", "audio-flac"],
    ".m4a": ["audio-mp3", "audio-flac"],
    ".flac": ["audio-mp3", "audio-m4a"],
    ".wav": ["audio-mp3", "audio-m4a", "audio-flac"],
    ".pdf": ["pdf-compress", "pdf-markdown"],
    ".docx": ["doc-pdf"],
    ".pptx": ["doc-pdf"],
}


def action_id(key_name: str) -> str:
    return re.fullmatch(r"\d\d-(.+)", key_name).group(1)


class ActionTableTests(unittest.TestCase):
    def test_actions_come_in_menu_order_with_their_labels(self) -> None:
        self.assertEqual([a.id for a in menu.ACTIONS], MENU_ORDER)
        self.assertEqual({a.id: a.label for a in menu.ACTIONS}, LABELS)


class EntriesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = menu.entries(PYTHON)

    def ids(self, ext: str) -> list[str]:
        return [action_id(key) for key, _label, _cmd in self.entries[ext]]

    def test_each_file_type_gets_the_actions_that_apply_to_it_in_menu_order(self) -> None:
        for ext, expected in EXPECTED_IDS.items():
            with self.subTest(ext=ext):
                self.assertEqual(self.ids(ext), expected)

    def test_every_supported_family_extension_is_covered(self) -> None:
        for ext in images.SUPPORTED_EXTENSIONS:
            self.assertIn("image-compress", self.ids("." + ext), ext)
        for ext in media.VIDEO_EXTENSIONS:
            self.assertIn("video-compress", self.ids("." + ext), ext)
        for ext in media.AUDIO_EXTENSIONS - media.VIDEO_EXTENSIONS:
            self.assertTrue(
                any(i.startswith("audio-") for i in self.ids("." + ext)), ext
            )
        for ext in office.WORD | office.SLIDES:
            self.assertIn("doc-pdf", self.ids("." + ext), ext)

    def test_extensions_are_lower_case_with_a_dot_and_nothing_else_is_listed(self) -> None:
        for ext in self.entries:
            self.assertRegex(ext, r"^\.[a-z0-9]+$")
        for ext in (".txt", ".xlsx", ".csv", ".zip", ".exe"):
            self.assertNotIn(ext, self.entries)

    def test_no_file_type_is_offered_a_conversion_to_its_own_format(self) -> None:
        self.assertNotIn("image-jpg", self.ids(".jpg"))
        self.assertNotIn("image-jpg", self.ids(".jpeg"))
        self.assertNotIn("image-png", self.ids(".png"))
        self.assertNotIn("image-webp", self.ids(".webp"))
        self.assertNotIn("video-mp4", self.ids(".mp4"))
        self.assertNotIn("audio-mp3", self.ids(".mp3"))
        self.assertNotIn("audio-m4a", self.ids(".m4a"))
        self.assertNotIn("audio-flac", self.ids(".flac"))

    def test_remove_metadata_is_only_for_jpeg_png_and_webp_images(self) -> None:
        with_strip = {ext for ext in self.entries if "image-strip" in self.ids(ext)}
        self.assertEqual(with_strip, {".jpg", ".jpeg", ".png", ".webp"})

    def test_key_names_sort_in_menu_order_and_are_unique_per_type(self) -> None:
        for ext, items in self.entries.items():
            names = [key for key, _label, _cmd in items]
            with self.subTest(ext=ext):
                self.assertEqual(names, sorted(names))
                self.assertEqual(len(set(names)), len(names))
                for name in names:
                    self.assertRegex(name, r"^\d\d-[a-z0-9-]+$")

    def test_labels_are_what_the_menu_shows(self) -> None:
        for ext, items in self.entries.items():
            for key, label, _cmd in items:
                with self.subTest(ext=ext, key=key):
                    self.assertEqual(label, LABELS[action_id(key)])

    def test_command_line_quotes_the_interpreter_and_passes_the_clicked_file(self) -> None:
        for key, _label, command in self.entries[".png"]:
            with self.subTest(key=key):
                self.assertEqual(
                    command,
                    f'"{PYTHON}" -m jzr_tools menu run {action_id(key)} "%1"',
                )

    def test_command_line_follows_the_interpreter_given(self) -> None:
        other = menu.entries("/usr/bin/python3")
        self.assertEqual(
            other[".pdf"][0][2],
            '"/usr/bin/python3" -m jzr_tools menu run pdf-compress "%1"',
        )


class ActionArgvTests(unittest.TestCase):
    FILE = r"C:\My Files\photo.final.png"

    def test_each_action_maps_to_its_jzr_command(self) -> None:
        f = self.FILE
        expected = {
            "image-jpg": ["image", "convert", f, "--to", "jpg"],
            "image-png": ["image", "convert", f, "--to", "png"],
            "image-webp": ["image", "convert", f, "--to", "webp"],
            "image-compress": ["image", "compress", f],
            "image-half": ["image", "resize", f, "--percent", "50"],
            "image-strip": ["image", "strip", f],
            "video-mp4": ["video", "convert", f, "--to", "mp4"],
            "video-compress": ["video", "compress", f],
            "video-gif": ["video", "gif", f],
            "video-mp3": ["video", "convert", f, "--to", "mp3"],
            "audio-mp3": ["audio", "convert", f, "--to", "mp3"],
            "audio-m4a": ["audio", "convert", f, "--to", "m4a"],
            "audio-flac": ["audio", "convert", f, "--to", "flac"],
            "pdf-compress": ["pdf", "compress", f],
            "doc-pdf": ["doc", "convert", f, "--to", "pdf"],
        }
        self.assertEqual(set(expected) | {"pdf-markdown"}, set(MENU_ORDER))
        for action, argv in expected.items():
            with self.subTest(action=action):
                self.assertEqual(menu.action_argv(action, f), argv)

    def test_extract_text_writes_markdown_beside_the_pdf(self) -> None:
        self.assertEqual(
            menu.action_argv("pdf-markdown", r"C:\docs\annual report.v2.pdf"),
            ["pdf", "text", r"C:\docs\annual report.v2.pdf", "--markdown", "-o",
             r"C:\docs\annual report.v2.md"],
        )

    def test_extract_text_handles_an_upper_case_extension(self) -> None:
        argv = menu.action_argv("pdf-markdown", r"C:\docs\SCAN.PDF")
        self.assertEqual(argv[-1], r"C:\docs\SCAN.md")

    def test_an_unknown_action_is_refused_with_its_name(self) -> None:
        with self.assertRaises(menu.UnknownAction) as caught:
            menu.action_argv("image-sepia", self.FILE)
        self.assertIn("image-sepia", str(caught.exception))

    def test_unknown_action_is_not_a_key_error(self) -> None:
        try:
            menu.action_argv("nope", self.FILE)
        except KeyError:
            self.fail("an unknown action must raise UnknownAction, not KeyError")
        except menu.UnknownAction:
            pass


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reg = FakeRegistry()
        self.entries = menu.entries(PYTHON)

    def test_install_reports_how_many_file_types_it_wrote(self) -> None:
        count = menu.install(self.reg, PYTHON)

        self.assertEqual(count, len(self.entries))
        written = [e for e in self.reg.subkeys(BASE) if self.reg.exists(self.reg.jzr_key(e))]
        self.assertEqual(sorted(written), sorted(self.entries))

    def test_each_type_gets_a_cascade_with_ordered_sub_entries_and_commands(self) -> None:
        menu.install(self.reg, PYTHON)

        for ext in (".png", ".mp4", ".mp3", ".pdf", ".docx"):
            root = self.reg.jzr_key(ext)
            with self.subTest(ext=ext):
                self.assertEqual(self.reg.get_value(root, "MUIVerb"), "jzr")
                self.assertEqual(self.reg.get_value(root, "SubCommands"), "")
                wanted = self.entries[ext]
                self.assertEqual(self.reg.subkeys(root + r"\shell"), [k for k, _l, _c in wanted])
                for key, label, command in wanted:
                    sub = f"{root}\\shell\\{key}"
                    self.assertEqual(self.reg.get_value(sub, "MUIVerb"), label)
                    self.assertEqual(self.reg.get_value(sub + r"\command", ""), command)

    def test_a_type_without_actions_gets_nothing(self) -> None:
        menu.install(self.reg, PYTHON)

        self.assertFalse(self.reg.exists(self.reg.jzr_key(".txt")))

    def test_install_writes_only_below_the_per_user_classes_key(self) -> None:
        menu.install(self.reg, PYTHON)

        parents = {BASE.rsplit("\\", n)[0] for n in range(1, BASE.count("\\") + 1)}
        for key in self.reg.keys:
            self.assertTrue(key.startswith(BASE) or key in parents, key)

    def test_installing_again_replaces_entries_left_by_an_earlier_install(self) -> None:
        menu.install(self.reg, r"C:\old\python.exe")
        stale = self.reg.jzr_key(".png") + r"\shell\99-removed-action"
        self.reg.set_value(stale, "MUIVerb", "Old action")
        self.reg.put_jzr(".oldtype")

        count = menu.install(self.reg, PYTHON)

        self.assertEqual(count, len(self.entries))
        self.assertFalse(self.reg.exists(stale))
        self.assertFalse(self.reg.exists(self.reg.jzr_key(".oldtype")))
        first = self.entries[".png"][0]
        command = self.reg.get_value(
            f"{self.reg.jzr_key('.png')}\\shell\\{first[0]}\\command", ""
        )
        self.assertEqual(command, first[2])
        for key, value in self.reg.keys.items():
            self.assertNotIn(r"C:\old", "".join(value.values()), key)

    def test_installing_twice_gives_the_same_registry(self) -> None:
        menu.install(self.reg, PYTHON)
        once = self.reg.snapshot()

        menu.install(self.reg, PYTHON)

        self.assertEqual(self.reg.snapshot(), once)

    def test_install_leaves_other_programs_entries_alone(self) -> None:
        other = f"{BASE}\\.png\\shell\\other"
        self.reg.set_value(other, "MUIVerb", "Other tool")
        self.reg.set_value(other + r"\command", "", "other.exe %1")
        foreign_jzr = f"{BASE}\\.pdf\\shell\\jzr"
        self.reg.set_value(foreign_jzr, "MUIVerb", "Something else")

        menu.install(self.reg, PYTHON)

        self.assertEqual(self.reg.get_value(other, "MUIVerb"), "Other tool")
        self.assertEqual(self.reg.get_value(other + r"\command", ""), "other.exe %1")


class RemoveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reg = FakeRegistry()

    def test_remove_deletes_the_menu_from_every_type_and_counts_them(self) -> None:
        written = menu.install(self.reg, PYTHON)

        removed = menu.remove(self.reg)

        self.assertEqual(removed, written)
        for key in self.reg.keys:
            self.assertNotIn(r"\shell\jzr", key)

    def test_remove_finds_types_that_are_not_in_todays_list(self) -> None:
        menu.install(self.reg, PYTHON)
        self.reg.put_jzr(".retired")
        self.reg.set_value(self.reg.jzr_key(".retired") + r"\shell\01-x\command", "", "x")

        removed = menu.remove(self.reg)

        self.assertEqual(removed, len(menu.entries(PYTHON)) + 1)
        self.assertFalse(self.reg.exists(self.reg.jzr_key(".retired")))

    def test_remove_never_touches_another_programs_keys(self) -> None:
        menu.install(self.reg, PYTHON)
        other = f"{BASE}\\.png\\shell\\other"
        self.reg.set_value(other, "MUIVerb", "Other tool")
        self.reg.set_value(other + r"\command", "", "other.exe %1")
        impostor = f"{BASE}\\.pdf\\shell\\jzr"
        self.reg.delete_tree(impostor)
        self.reg.set_value(impostor, "MUIVerb", "Not ours")
        self.reg.set_value(impostor + r"\command", "", "tool.exe")
        no_verb = f"{BASE}\\.gif\\shell\\jzr"
        self.reg.delete_tree(no_verb)
        self.reg.create_key(no_verb)

        removed = menu.remove(self.reg)

        self.assertEqual(removed, len(menu.entries(PYTHON)) - 2)
        self.assertEqual(self.reg.get_value(other, "MUIVerb"), "Other tool")
        self.assertEqual(self.reg.get_value(other + r"\command", ""), "other.exe %1")
        self.assertEqual(self.reg.get_value(impostor, "MUIVerb"), "Not ours")
        self.assertEqual(self.reg.get_value(impostor + r"\command", ""), "tool.exe")
        self.assertTrue(self.reg.exists(no_verb))

    def test_remove_with_nothing_installed_returns_zero_and_changes_nothing(self) -> None:
        self.reg.set_value(f"{BASE}\\.png\\shell\\other", "MUIVerb", "Other tool")
        before = self.reg.snapshot()

        self.assertEqual(menu.remove(self.reg), 0)
        self.assertEqual(self.reg.snapshot(), before)

    def test_remove_on_an_empty_registry_returns_zero(self) -> None:
        self.assertEqual(menu.remove(FakeRegistry()), 0)


class StatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reg = FakeRegistry()
        folder = tempfile.TemporaryDirectory(prefix="jzr menu status ")
        self.addCleanup(folder.cleanup)
        self.program = Path(folder.name) / "my python" / "python.exe"
        self.program.parent.mkdir()
        self.program.write_text("", encoding="utf-8")

    def test_nothing_installed(self) -> None:
        st = menu.status(self.reg)

        self.assertFalse(st.installed)
        self.assertEqual(st.file_types, 0)
        self.assertIsNone(st.program)
        self.assertFalse(st.program_exists)

    def test_installed_menu_counts_types_and_finds_the_program(self) -> None:
        menu.install(self.reg, str(self.program))

        st = menu.status(self.reg)

        self.assertTrue(st.installed)
        self.assertEqual(st.file_types, len(menu.entries(str(self.program))))
        self.assertEqual(st.program, str(self.program))
        self.assertTrue(st.program_exists)

    def test_a_program_that_has_gone_is_reported_missing(self) -> None:
        menu.install(self.reg, str(self.program))
        self.program.unlink()

        st = menu.status(self.reg)

        self.assertTrue(st.installed)
        self.assertEqual(st.program, str(self.program))
        self.assertFalse(st.program_exists)

    def test_other_programs_jzr_keys_are_not_counted(self) -> None:
        menu.install(self.reg, str(self.program))
        total = menu.status(self.reg).file_types
        self.reg.delete_tree(self.reg.jzr_key(".pdf"))
        self.reg.set_value(self.reg.jzr_key(".pdf"), "MUIVerb", "Not ours")

        self.assertEqual(menu.status(self.reg).file_types, total - 1)

    def test_a_menu_on_a_retired_type_still_counts(self) -> None:
        self.reg.put_jzr(".retired")
        self.reg.set_value(
            self.reg.jzr_key(".retired") + r"\shell\01-x\command",
            "",
            f'"{self.program}" -m jzr_tools menu run x "%1"',
        )

        st = menu.status(self.reg)

        self.assertTrue(st.installed)
        self.assertEqual(st.file_types, 1)
        self.assertEqual(st.program, str(self.program))
        self.assertTrue(st.program_exists)

    def test_status_does_not_change_the_registry(self) -> None:
        menu.install(self.reg, str(self.program))
        before = self.reg.snapshot()

        menu.status(self.reg)

        self.assertEqual(self.reg.snapshot(), before)


class ModuleLoadTests(unittest.TestCase):
    def test_the_module_imports_where_winreg_cannot_be_imported(self) -> None:
        import subprocess

        code = (
            "import sys; sys.modules['winreg'] = None;"
            "import jzr_tools.core.explorer_menu as m;"
            "print(len(m.entries('python')) > 0)"
        )
        out = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=True
        )
        self.assertEqual(out.stdout.strip(), "True")


if __name__ == "__main__":
    unittest.main()
