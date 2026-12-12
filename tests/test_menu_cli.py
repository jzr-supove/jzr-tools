"""CLI behaviour of `jzr menu install|remove|status` and the hidden `jzr menu run`.

Nothing here touches the real Windows registry, opens a window, waits or runs
jzr: the registry, the interpreter path, the platform check, the queue folder,
the progress window and the failure window are all replaced.

Module-level names in `jzr_tools.commands.menu` that the tests replace:
  _is_windows()          -> bool
  _registry()            -> object with create_key / set_value / get_value /
                            subkeys / delete_tree (see menu_fixtures.py)
  _python()              -> path of the interpreter the menu should start
  _queue(action)         -> MenuQueue for that action (on a temp folder here)
  _show_window(label, queue) -> list[JobResult]; the progress window, which
                            runs the queue and returns what each file gave
  _show_failure(message) the window shown straight in the failed state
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
from jzr_tools.commands import menu as menu_command  # noqa: E402
from jzr_tools.core import explorer_menu  # noqa: E402
from jzr_tools.core.menu_jobs import JobResult, MenuQueue, run_batch  # noqa: E402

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

        def registry():
            self.registry_calls += 1
            return self.reg

        self._patch("_is_windows", return_value=self.windows)
        self._patch("_registry", side_effect=registry)
        self._patch("_python", return_value=str(self.program))
        self.runner = CliRunner()

    def _patch(self, name: str, **kwargs):
        patcher = mock.patch(f"{MODULE}.{name}", **kwargs)
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked

    def jzr(self, *args: str):
        return self.runner.invoke(app, ["menu", *args])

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


class PythonPathTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="jzr python ")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.python = self.folder / "python.exe"
        self.python.write_text("", encoding="utf-8")

    def test_the_menu_starts_pythonw_when_it_sits_beside_the_interpreter(self) -> None:
        (self.folder / "pythonw.exe").write_text("", encoding="utf-8")

        with mock.patch.object(sys, "executable", str(self.python)):
            chosen = menu_command._python()

        self.assertEqual(
            os.path.normcase(chosen), os.path.normcase(str(self.folder / "pythonw.exe"))
        )

    def test_the_menu_keeps_python_when_there_is_no_pythonw(self) -> None:
        with mock.patch.object(sys, "executable", str(self.python)):
            chosen = menu_command._python()

        self.assertEqual(chosen, str(self.python))

    def test_install_writes_the_windowless_interpreter_into_the_menu(self) -> None:
        (self.folder / "pythonw.exe").write_text("", encoding="utf-8")
        reg = FakeRegistry()

        with (
            mock.patch.object(sys, "executable", str(self.python)),
            mock.patch(f"{MODULE}._is_windows", return_value=True),
            mock.patch(f"{MODULE}._registry", return_value=reg),
            mock.patch(f"{MODULE}._notify"),
        ):
            result = CliRunner().invoke(app, ["menu", "install"])

        self.assertEqual(result.exit_code, 0, describe(result))
        command = reg.get_value(f"{reg.jzr_key('.pdf')}\\shell\\01-pdf-compress\\command", "")
        self.assertIn("pythonw.exe", command.lower())
        self.assertNotIn("python.exe", command.lower())


class RunCase(MenuCase):
    """`menu run` with the queue on a temp folder and the windows replaced."""

    FILE = r"C:\My Pictures\holiday photo.png"

    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory(prefix="jzr run queue ")
        self.addCleanup(folder.cleanup)
        self.queue_root = Path(folder.name)
        self.queue_actions: list[str] = []
        self.window_calls: list[tuple[str, int]] = []
        self.failures: list[str] = []
        self.ran: list[str] = []
        self.outcome = "made"

        self._patch("_queue", side_effect=self.make_queue)
        self._patch("_show_window", side_effect=self.show_window)
        self._patch("_show_failure", side_effect=self.failures.append)

    def make_queue(self, action: str) -> MenuQueue:
        self.queue_actions.append(action)
        return MenuQueue(self.queue_root, action)

    def run_one(self, file: str) -> JobResult:
        self.ran.append(file)
        if self.outcome == "made":
            return JobResult(status="made", source=file, output=file + ".out", message="")
        return JobResult(status=self.outcome, source=file, output=None, message="because")

    def show_window(self, label: str, queue: MenuQueue) -> list[JobResult]:
        self.window_calls.append((label, queue.pending()))
        clock = [0.0]

        def sleep(seconds: float) -> None:
            clock[0] += seconds

        return run_batch(
            queue,
            self.run_one,
            lambda event: None,
            settle=0.4,
            clock=lambda: clock[0],
            sleep=sleep,
            cancelled=lambda: False,
        )


class RunTests(RunCase):
    def test_all_made_exits_0_and_opens_one_window_for_the_action(self) -> None:
        result = self.jzr("run", "image-jpg", self.FILE)

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(self.queue_actions, ["image-jpg"])
        self.assertEqual(len(self.window_calls), 1)
        self.assertEqual(self.window_calls[0][0], "Convert to JPG")
        self.assertEqual(self.ran, [self.FILE])
        self.assertEqual(self.failures, [])

    def test_the_file_is_queued_before_the_window_opens(self) -> None:
        self.jzr("run", "image-half", self.FILE)

        self.assertEqual(self.window_calls, [("Resize to 50%", 1)])

    def test_a_skipped_or_failed_file_makes_the_exit_code_1(self) -> None:
        for outcome in ("skipped", "failed"):
            with self.subTest(outcome=outcome):
                self.outcome = outcome

                result = self.jzr("run", "video-compress", r"C:\clips\a.mp4")

                self.assertEqual(result.exit_code, 1, describe(result))
                self.assertNotIn("Traceback", result.output)

    def test_files_already_queued_by_other_processes_are_run_in_this_window(self) -> None:
        MenuQueue(self.queue_root, "image-jpg").add(r"C:\d\first.png")

        result = self.jzr("run", "image-jpg", r"C:\d\second.png")

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(self.ran, [r"C:\d\first.png", r"C:\d\second.png"])
        self.assertEqual(len(self.window_calls), 1)

    def test_a_second_process_adds_its_file_and_leaves_without_a_window(self) -> None:
        leader = MenuQueue(self.queue_root, "image-jpg")
        self.assertTrue(leader.try_lock())
        self.addCleanup(leader.unlock)

        result = self.jzr("run", "image-jpg", self.FILE)

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(self.window_calls, [])
        self.assertEqual(self.ran, [])
        self.assertEqual(leader.take(), [self.FILE])
        self.assertEqual(self.failures, [])

    def test_a_different_action_is_not_blocked_by_another_actions_leader(self) -> None:
        leader = MenuQueue(self.queue_root, "image-jpg")
        self.assertTrue(leader.try_lock())
        self.addCleanup(leader.unlock)

        result = self.jzr("run", "image-png", self.FILE)

        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(len(self.window_calls), 1)
        self.assertEqual(self.ran, [self.FILE])

    def test_the_lock_is_free_again_once_the_window_has_finished(self) -> None:
        self.jzr("run", "image-jpg", self.FILE)

        self.assertTrue(MenuQueue(self.queue_root, "image-jpg").try_lock())

    def test_an_unknown_action_shows_the_failure_window_and_exits_2(self) -> None:
        result = self.jzr("run", "image-sepia", self.FILE)

        self.assertEqual(result.exit_code, 2, describe(result))
        self.assertEqual(len(self.failures), 1)
        self.assertIn("image-sepia", self.failures[0])
        self.assertEqual(self.window_calls, [])
        self.assertEqual(self.ran, [])
        self.assertNotIn("Traceback", result.output)

    def test_nothing_is_printed_for_a_console_that_does_not_exist(self) -> None:
        result = self.jzr("run", "image-jpg", self.FILE)

        for old in ("Done.", "Press any key"):
            self.assertNotIn(old, result.output)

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
