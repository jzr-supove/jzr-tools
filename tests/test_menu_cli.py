"""CLI behaviour of `jzr menu install|remove|status` and the hidden `jzr menu run`.

Nothing here touches the real Windows registry or waits: the registry, the
interpreter path, the platform check, the pause, the key wait and the inner
jzr call are all replaced.

Module-level names in `jzr_tools.commands.menu` that the tests replace:
  _is_windows()      -> bool
  _registry()        -> object with create_key / set_value / get_value /
                        subkeys / delete_tree (see menu_fixtures.py)
  _python()          -> path of the interpreter the menu should start
  _sleep(seconds)    pause before the window closes
  _wait_for_key()    block until a key is pressed
  _run_jzr(argv)     -> int, runs jzr with the given arguments, returns its exit code
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from click.testing import CliRunner  # noqa: E402
from menu_fixtures import BASE, FakeRegistry  # noqa: E402

from jzr_tools.cli import app  # noqa: E402
from jzr_tools.core import explorer_menu  # noqa: E402

MODULE = "jzr_tools.commands.menu"
HINT = "Right-click a file, then Show more options (or Shift+right-click)."
ONLY_WINDOWS = "jzr menu works on Windows only."


def err(result: object) -> str:
    try:
        return result.stderr
    except (AttributeError, ValueError):
        return ""


def describe(result: object) -> str:
    return f"exit={result.exit_code}\nstdout={result.stdout!r}\nstderr={err(result)!r}"


class MenuCase(unittest.TestCase):
    windows = True

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="jzr menu cli ")
        self.addCleanup(folder.cleanup)
        self.program = Path(folder.name) / "py dir" / "python.exe"
        self.program.parent.mkdir()
        self.program.write_text("", encoding="utf-8")

        self.reg = FakeRegistry()
        self.registry_calls = 0
        self.calls: list[tuple] = []
        self.jzr_exit = 0

        def registry():
            self.registry_calls += 1
            return self.reg

        def run_jzr(argv):
            self.calls.append(("jzr", list(argv)))
            return self.jzr_exit

        self._patch("_is_windows", return_value=self.windows)
        self._patch("_registry", side_effect=registry)
        self._patch("_python", return_value=str(self.program))
        self._patch("_sleep", side_effect=lambda s: self.calls.append(("sleep", s)))
        self._patch("_wait_for_key", side_effect=lambda: self.calls.append(("key",)))
        self._patch("_run_jzr", side_effect=run_jzr)
        self.runner = CliRunner()

    def _patch(self, name: str, **kwargs):
        patcher = mock.patch(f"{MODULE}.{name}", **kwargs)
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked

    def jzr(self, *args: str):
        return self.runner.invoke(app, ["menu", *args])

    def kinds(self) -> list[str]:
        return [call[0] for call in self.calls]

    @property
    def type_count(self) -> int:
        return len(explorer_menu.entries(str(self.program)))


class InstallTests(MenuCase):
    def test_install_writes_the_menu_and_says_how_to_find_it(self) -> None:
        result = self.jzr("install")

        self.assertEqual(result.exit_code, 0, describe(result))
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], f"Added the jzr menu for {self.type_count} file types.")
        self.assertIn(HINT, lines)
        self.assertTrue(self.reg.exists(self.reg.jzr_key(".png")))
        self.assertEqual(self.reg.get_value(self.reg.jzr_key(".pdf"), "MUIVerb"), "jzr")

    def test_install_points_the_menu_at_the_running_interpreter(self) -> None:
        self.jzr("install")

        command = self.reg.get_value(
            f"{self.reg.jzr_key('.pdf')}\\shell\\01-pdf-compress\\command", ""
        )
        self.assertEqual(
            command, f'"{self.program}" -m jzr_tools menu run pdf-compress "%1"'
        )

    def test_install_again_replaces_an_older_menu(self) -> None:
        self.reg.put_jzr(".retired")
        self.reg.set_value(self.reg.jzr_key(".png") + r"\shell\99-old", "MUIVerb", "Old")

        result = self.jzr("install")

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertFalse(self.reg.exists(self.reg.jzr_key(".retired")))
        self.assertFalse(self.reg.exists(self.reg.jzr_key(".png") + r"\shell\99-old"))

    def test_a_registry_failure_is_a_plain_message_and_exit_1(self) -> None:
        with mock.patch.object(
            self.reg, "set_value", side_effect=PermissionError("Access is denied")
        ):
            result = self.jzr("install")

        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("Access is denied", err(result))
        self.assertNotIn("Traceback", result.output)
        self.assertNotIn("Added the jzr menu", result.output)


class RemoveTests(MenuCase):
    def test_remove_reports_how_many_file_types_lost_the_menu(self) -> None:
        self.jzr("install")

        result = self.jzr("remove")

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(
            result.stdout.strip(), f"Removed the jzr menu from {self.type_count} file types."
        )
        self.assertFalse(any(r"\shell\jzr" in key for key in self.reg.keys))

    def test_remove_with_no_menu_says_so_and_still_succeeds(self) -> None:
        result = self.jzr("remove")

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(result.stdout.strip(), "The jzr menu is not installed.")

    def test_remove_keeps_other_programs_entries(self) -> None:
        self.jzr("install")
        other = f"{BASE}\\.png\\shell\\other"
        self.reg.set_value(other, "MUIVerb", "Other tool")

        self.jzr("remove")

        self.assertEqual(self.reg.get_value(other, "MUIVerb"), "Other tool")


class StatusTests(MenuCase):
    def field(self, text: str, name: str) -> str | None:
        match = re.search(rf"^\s*{name}\s*:?\s+(.+?)\s*$", text, flags=re.MULTILINE | re.IGNORECASE)
        return match.group(1) if match else None

    def test_status_of_an_installed_menu(self) -> None:
        self.jzr("install")

        result = self.jzr("status")

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(self.field(result.stdout, "installed"), "yes")
        self.assertEqual(self.field(result.stdout, "file types"), str(self.type_count))
        self.assertIn(str(self.program), result.stdout)
        self.assertRegex(result.stdout, r"(?im)^\s*exists\s*:?\s+yes\s*$")
        self.assertNotIn("Run jzr menu install again.", result.output)

    def test_status_when_the_program_has_gone_suggests_installing_again(self) -> None:
        self.jzr("install")
        self.program.unlink()

        result = self.jzr("status")

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertRegex(result.stdout, r"(?im)^\s*exists\s*:?\s+no\s*$")
        self.assertIn("Run jzr menu install again.", result.output)

    def test_status_with_no_menu(self) -> None:
        result = self.jzr("status")

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(self.field(result.stdout, "installed"), "no")
        self.assertEqual(self.field(result.stdout, "file types"), "0")

    def test_status_changes_nothing(self) -> None:
        self.jzr("install")
        before = self.reg.snapshot()

        self.jzr("status")

        self.assertEqual(self.reg.snapshot(), before)


class OtherPlatformTests(MenuCase):
    windows = False

    def test_every_command_refuses_and_leaves_the_registry_alone(self) -> None:
        for args in (
            ("install",),
            ("remove",),
            ("status",),
            ("run", "image-jpg", "/home/me/a.png"),
        ):
            with self.subTest(command=args[0]):
                result = self.jzr(*args)

                self.assertEqual(result.exit_code, 1, describe(result))
                self.assertIn(ONLY_WINDOWS, result.output)
                self.assertNotIn("Traceback", result.output)
        self.assertEqual(self.registry_calls, 0)
        self.assertEqual(self.reg.snapshot(), {})
        self.assertEqual(self.calls, [])


class RunTests(MenuCase):
    FILE = r"C:\My Pictures\holiday photo.png"

    def test_success_prints_done_pauses_three_seconds_and_does_not_wait_for_a_key(self) -> None:
        result = self.jzr("run", "image-jpg", self.FILE)

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(
            self.calls,
            [("jzr", ["image", "convert", self.FILE, "--to", "jpg"]), ("sleep", 3)],
        )
        self.assertEqual(result.stdout.splitlines()[-1], "Done.")
        self.assertNotIn("Press any key", result.output)

    def test_a_title_line_names_the_action_and_the_file_before_the_work(self) -> None:
        result = self.jzr("run", "image-half", self.FILE)

        title = result.stdout.splitlines()[0]
        self.assertIn(self.FILE, title)
        self.assertIn("Resize to 50%", title)

    def test_the_markdown_action_asks_for_a_md_file_beside_the_pdf(self) -> None:
        self.jzr("run", "pdf-markdown", r"C:\docs\report.pdf")

        self.assertEqual(
            self.calls[0],
            (
                "jzr",
                ["pdf", "text", r"C:\docs\report.pdf", "--markdown", "-o", r"C:\docs\report.md"],
            ),
        )

    def test_failure_keeps_the_window_open_and_passes_the_exit_code_on(self) -> None:
        self.jzr_exit = 3

        result = self.jzr("run", "video-compress", r"C:\clips\a.mp4")

        self.assertEqual(result.exit_code, 3, describe(result))
        self.assertEqual(
            self.calls, [("jzr", ["video", "compress", r"C:\clips\a.mp4"]), ("key",)]
        )
        self.assertNotIn("sleep", self.kinds())
        self.assertNotIn("Done.", result.output)
        self.assertEqual(result.stdout.splitlines()[-1], "Press any key to close.")

    def test_any_nonzero_exit_code_counts_as_failure(self) -> None:
        for code in (1, 2, 130):
            with self.subTest(code=code):
                self.calls.clear()
                self.jzr_exit = code

                result = self.jzr("run", "audio-mp3", r"C:\m\a.wav")

                self.assertEqual(result.exit_code, code, describe(result))
                self.assertEqual(self.kinds(), ["jzr", "key"])

    def test_an_unknown_action_exits_2_waits_for_a_key_and_runs_nothing(self) -> None:
        result = self.jzr("run", "image-sepia", self.FILE)

        self.assertEqual(result.exit_code, 2, describe(result))
        self.assertEqual(self.calls, [("key",)])
        self.assertIn("image-sepia", result.output)
        self.assertIn("Press any key to close.", result.output)
        self.assertNotIn("Traceback", result.output)
        self.assertNotIn("Done.", result.output)

    def test_run_needs_no_registry(self) -> None:
        self.jzr("run", "image-jpg", self.FILE)

        self.assertEqual(self.registry_calls, 0)


class HelpTests(unittest.TestCase):
    def test_help_lists_install_remove_and_status_but_not_run(self) -> None:
        result = CliRunner().invoke(app, ["menu", "--help"])

        self.assertEqual(result.exit_code, 0, describe(result))
        listed = re.findall(
            r"^  (\S+)", result.stdout.split("Commands:", 1)[1], flags=re.MULTILINE
        )
        self.assertEqual(sorted(listed), ["install", "remove", "status"])

    def test_the_menu_group_is_listed_in_the_top_level_help(self) -> None:
        result = CliRunner().invoke(app, ["--help"])

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertRegex(result.stdout, r"(?m)^  menu\s")


if __name__ == "__main__":
    unittest.main()
