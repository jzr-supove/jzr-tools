"""Behaviour of `jzr update [--check]` and of the new-version notice that
`jzr_tools.cli.main()` prints after a command.

Nothing here touches the network, the real per-user folder or a real upgrade.
`jzr update` is driven through ``CliRunner`` with these seams patched:

- ``jzr_tools.core.selfupdate.latest_version``: what PyPI says (or fails with);
- ``jzr_tools.core.selfupdate.current_install``: how jzr "was installed";
- ``shutil.which``: whether ``uv`` and ``pipx`` are on PATH;
- ``subprocess.run``: the upgrade command (nothing is ever started).

The notice is driven through ``main()`` with ``jzr_tools.cli.app`` replaced by
a stand-in command, ``sys.argv``, ``sys.stderr`` (with a chosen ``isatty``) and
the environment patched, and ``subprocess.Popen`` / ``subprocess.run`` replaced
to see whether a background check was started.
"""

from __future__ import annotations

import datetime
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import click
from click.testing import CliRunner

from jzr_tools import __version__
from jzr_tools.cli import _COMMANDS, app, main
from jzr_tools.core.selfupdate import Install, UpdateError, cache_path, notice_text
import no_user_settings  # noqa: F401

runner = CliRunner()

UTC = datetime.timezone.utc
CORE = "jzr_tools.core.selfupdate"

UV = Install("uv", ("uv", "tool", "upgrade", "jzr-tools"), "run: jzr update")
PIPX = Install("pipx", ("pipx", "upgrade", "jzr-tools"), "run: jzr update")
SOURCE = Install("source", None, "jzr runs from /src/jzr-tools; update it there with git pull")
UVX = Install("uvx", None, "jzr runs from the uv cache; run uvx jzr-tools@latest instead")
OTHER = Install("other", None, "run: /usr/bin/python3 -m pip install --upgrade jzr-tools")
ALL_KINDS = (UV, PIPX, SOURCE, UVX, OTHER)
UPDATABLE = (UV, PIPX)
NOT_UPDATABLE = (SOURCE, UVX, OTHER)

# Far above any real release, so the tests do not depend on the version in the checkout.
NEWER = "99.0.0"
OLDER = "0.0.1"


def hand_command(install: Install) -> str:
    assert install.command is not None
    return " ".join(install.command)


# --- jzr update -----------------------------------------------------------------


class UpdateTestCase(unittest.TestCase):
    def setUp(self) -> None:
        # Load the command module before anything is patched, so a patch cannot
        # be captured by a module-level import inside it.
        import jzr_tools.commands.selfupdate  # noqa: F401

        self.run_calls: list[tuple[list[str], dict]] = []

    def invoke(
        self,
        args: list[str],
        *,
        latest: str | BaseException = NEWER,
        install: Install = UV,
        programs: tuple[str, ...] = ("uv", "pipx"),
        returncode: int = 0,
        run_error: BaseException | None = None,
    ):  # noqa: ANN201
        """Run `jzr update ...` with every outside seam replaced.

        ``self.latest``, ``self.current``, ``self.which`` and ``self.run`` are the mocks.
        """
        latest_mock = mock.Mock()
        if isinstance(latest, BaseException):
            latest_mock.side_effect = latest
        else:
            latest_mock.return_value = latest
        self.latest = latest_mock
        self.current = mock.Mock(return_value=install)
        self.which = mock.Mock(
            side_effect=lambda name, *a, **k: (
                f"/fake/bin/{Path(name).stem}" if Path(name).stem in programs else None
            )
        )

        def fake_run(command, *a, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
            self.run_calls.append((list(command), kwargs))
            if run_error is not None:
                raise run_error
            if kwargs.get("check") and returncode:
                raise subprocess.CalledProcessError(returncode, command)
            return subprocess.CompletedProcess(command, returncode)

        self.run = mock.Mock(side_effect=fake_run)
        with (
            mock.patch(f"{CORE}.latest_version", self.latest),
            mock.patch(f"{CORE}.current_install", self.current),
            mock.patch("shutil.which", self.which),
            mock.patch("subprocess.run", self.run),
        ):
            return runner.invoke(app, ["update", *args])

    def assert_nothing_run(self) -> None:
        self.assertEqual(self.run_calls, [], "the upgrade command must not run")

    def lines(self, result) -> list[str]:  # noqa: ANN001
        return [line for line in result.output.splitlines() if line.strip()]

    def assert_clean(self, result) -> None:  # noqa: ANN001
        self.assertNotIn("Traceback", result.output)
        if result.exception is not None and not isinstance(result.exception, SystemExit):
            self.fail(f"unexpected exception {result.exception!r}\n{result.output}")


class RegistrationTests(unittest.TestCase):
    def test_update_is_a_lazy_top_level_command(self) -> None:
        self.assertIn("update", _COMMANDS)
        self.assertEqual(_COMMANDS["update"][0], "jzr_tools.commands.selfupdate:update_command")
        self.assertTrue(_COMMANDS["update"][1].strip())

    def test_the_command_has_a_check_flag_and_no_sibling_actions(self) -> None:
        from jzr_tools.commands.selfupdate import update_command

        self.assertIsInstance(update_command, click.Command)
        self.assertNotIsInstance(update_command, click.Group)
        self.assertEqual(update_command.name, "update")
        options = {opt for p in update_command.params for opt in getattr(p, "opts", [])}
        self.assertIn("--check", options)

    def test_help_describes_the_check_flag(self) -> None:
        result = runner.invoke(app, ["update", "--help"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("--check", result.output)

    def test_unknown_options_and_extra_words_are_usage_errors(self) -> None:
        for args in (["update", "--bogus"], ["update", "now"]):
            with self.subTest(args=args):
                with mock.patch("subprocess.run") as run:
                    result = runner.invoke(app, args)
                self.assertEqual(result.exit_code, 2, result.output)
                run.assert_not_called()


class UpdateRunsTheUpgradeTests(UpdateTestCase):
    def test_a_newer_release_runs_exactly_the_stated_command(self) -> None:
        for install in UPDATABLE:
            with self.subTest(kind=install.kind):
                self.run_calls.clear()
                result = self.invoke([], install=install)
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertEqual(len(self.run_calls), 1)
                argv, _ = self.run_calls[0]
                assert install.command is not None
                self.assertEqual(Path(argv[0]).stem, install.command[0])
                self.assertEqual(argv[1:], list(install.command[1:]))
                self.assert_clean(result)

    def test_it_reports_the_old_and_the_new_version(self) -> None:
        for install in UPDATABLE:
            with self.subTest(kind=install.kind):
                result = self.invoke([], install=install)
                self.assertRegex(
                    result.output,
                    rf"updated from {re.escape(__version__)} to {re.escape(NEWER)}",
                )

    def test_the_output_of_the_upgrade_is_shown_as_it_comes_not_captured(self) -> None:
        for install in UPDATABLE:
            with self.subTest(kind=install.kind):
                self.run_calls.clear()
                self.invoke([], install=install)
                _, kwargs = self.run_calls[0]
                self.assertFalse(kwargs.get("capture_output"), kwargs)
                self.assertNotEqual(kwargs.get("stdout"), subprocess.PIPE, kwargs)
                self.assertNotEqual(kwargs.get("stderr"), subprocess.PIPE, kwargs)

    def test_it_asks_pypi_once(self) -> None:
        self.invoke([])
        self.latest.assert_called_once()

    def test_the_success_line_is_not_printed_when_the_command_fails(self) -> None:
        result = self.invoke([], returncode=1)
        self.assertNotIn("updated from", result.output)

    def test_a_failing_command_exits_1_and_gives_the_command_to_run_by_hand(self) -> None:
        for install in UPDATABLE:
            for returncode in (1, 2, 127):
                with self.subTest(kind=install.kind, returncode=returncode):
                    self.run_calls.clear()
                    result = self.invoke([], install=install, returncode=returncode)
                    self.assertEqual(result.exit_code, 1, result.output)
                    self.assertIn(hand_command(install), result.output)
                    self.assert_clean(result)

    def test_a_command_that_cannot_be_started_exits_1_with_the_command_by_hand(self) -> None:
        errors = (FileNotFoundError("uv"), PermissionError("denied"), OSError("exec format"))
        for install in UPDATABLE:
            for error in errors:
                with self.subTest(kind=install.kind, error=type(error).__name__):
                    result = self.invoke([], install=install, run_error=error)
                    self.assertEqual(result.exit_code, 1, result.output)
                    self.assertIn(hand_command(install), result.output)
                    self.assertNotIn("updated from", result.output)
                    self.assert_clean(result)

    def test_a_missing_program_names_it_and_the_command_and_runs_nothing(self) -> None:
        for install in UPDATABLE:
            with self.subTest(kind=install.kind):
                self.run_calls.clear()
                result = self.invoke([], install=install, programs=())
                self.assertEqual(result.exit_code, 1, result.output)
                assert install.command is not None
                self.assertIn(install.command[0], result.output)
                self.assertIn(hand_command(install), result.output)
                self.assert_nothing_run()
                self.assert_clean(result)

    def test_only_the_program_of_this_install_is_needed(self) -> None:
        result = self.invoke([], install=UV, programs=("uv",))
        self.assertEqual(result.exit_code, 0, result.output)
        result = self.invoke([], install=PIPX, programs=("pipx",))
        self.assertEqual(result.exit_code, 0, result.output)


class LauncherAsideTests(unittest.TestCase):
    """`jzr update` frees the path of the running jzr.exe before the upgrade runs."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.exe = self.folder / "jzr.exe"
        self.exe.write_text("running launcher", encoding="utf-8")

    def aside(self, platform: str, argv0: str):  # noqa: ANN201
        from jzr_tools.commands.selfupdate import _launcher_aside

        return _launcher_aside(platform, argv0)

    def assert_moved_aside(self, launcher, aside) -> None:  # noqa: ANN001
        self.assertEqual(launcher, self.exe)
        self.assertEqual(aside, self.folder / "jzr.exe.old")
        self.assertFalse(self.exe.exists(), "the upgrade could not write a new jzr.exe")
        self.assertEqual(aside.read_text(encoding="utf-8"), "running launcher")

    def test_argv0_without_the_exe_the_windows_launcher_cuts_off_is_moved_aside(self) -> None:
        # The script inside a uv or pip launcher removes ".exe" from sys.argv[0].
        self.assert_moved_aside(*self.aside("win32", str(self.folder / "jzr")))

    def test_argv0_with_the_exe_is_moved_aside(self) -> None:
        self.assert_moved_aside(*self.aside("win32", str(self.exe)))

    def test_the_case_of_the_name_does_not_matter(self) -> None:
        self.assert_moved_aside(*self.aside("win32", str(self.folder / "JZR")))

    def test_a_name_without_a_jzr_exe_beside_it_moves_nothing(self) -> None:
        self.exe.unlink()
        _, aside = self.aside("win32", str(self.folder / "jzr"))
        self.assertIsNone(aside)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_another_program_name_moves_nothing(self) -> None:
        self.assertEqual(self.aside("win32", str(self.folder / "python")), (None, None))
        self.assertTrue(self.exe.exists())

    def test_nothing_is_moved_outside_windows(self) -> None:
        for argv0 in (self.folder / "jzr", self.exe):
            with self.subTest(argv0=argv0.name):
                self.assertEqual(self.aside("linux", str(argv0)), (None, None))
                self.assertTrue(self.exe.exists())


class UpdateWhenJzrCannotUpdateItselfTests(UpdateTestCase):
    def test_the_message_from_the_table_is_shown_and_the_exit_code_is_1(self) -> None:
        for install in NOT_UPDATABLE:
            with self.subTest(kind=install.kind):
                self.run_calls.clear()
                result = self.invoke([], install=install)
                self.assertEqual(result.exit_code, 1, result.output)
                self.assertIn(install.hint, result.output)
                self.assertNotIn("updated from", result.output)
                self.assert_nothing_run()
                self.assert_clean(result)

    def test_check_reports_both_versions_and_the_message_with_exit_0(self) -> None:
        for install in NOT_UPDATABLE:
            with self.subTest(kind=install.kind):
                result = self.invoke(["--check"], install=install)
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertIn(f"jzr {NEWER} is out (installed {__version__})", result.output)
                self.assertIn(install.hint, result.output)
                self.assert_nothing_run()


class CheckTests(UpdateTestCase):
    def test_check_says_what_is_out_and_to_run_jzr_update_for_uv_and_pipx(self) -> None:
        for install in UPDATABLE:
            with self.subTest(kind=install.kind):
                result = self.invoke(["--check"], install=install)
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertIn(f"jzr {NEWER} is out (installed {__version__})", result.output)
                self.assertIn("jzr update", result.output)

    def test_check_never_runs_anything(self) -> None:
        for install in ALL_KINDS:
            with self.subTest(kind=install.kind):
                self.run_calls.clear()
                self.invoke(["--check"], install=install)
                self.assert_nothing_run()

    def test_check_with_a_missing_uv_still_exits_0(self) -> None:
        result = self.invoke(["--check"], install=UV, programs=())
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(f"jzr {NEWER} is out", result.output)


class AlreadyNewestTests(UpdateTestCase):
    def test_installed_equal_to_latest_says_so_in_one_line_and_runs_nothing(self) -> None:
        for install in ALL_KINDS:
            for args in ([], ["--check"]):
                with self.subTest(kind=install.kind, args=args):
                    self.run_calls.clear()
                    result = self.invoke(args, install=install, latest=__version__)
                    self.assertEqual(result.exit_code, 0, result.output)
                    self.assertEqual(
                        self.lines(result), [f"jzr {__version__} is the newest version"]
                    )
                    self.assert_nothing_run()

    def test_a_latest_older_than_the_installed_version_counts_as_newest(self) -> None:
        for args in ([], ["--check"]):
            with self.subTest(args=args):
                result = self.invoke(args, latest=OLDER)
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertIn(f"jzr {__version__} is the newest version", result.output)
                self.assert_nothing_run()

    def test_the_message_does_not_say_a_newer_release_is_out(self) -> None:
        result = self.invoke([], latest=__version__)
        self.assertNotIn("is out", result.output)
        self.assertNotIn("updated from", result.output)


class PyPIFailureTests(UpdateTestCase):
    def test_an_unreachable_pypi_is_one_line_naming_the_reason_and_exit_1(self) -> None:
        for install in ALL_KINDS:
            for args in ([], ["--check"]):
                with self.subTest(kind=install.kind, args=args):
                    self.run_calls.clear()
                    result = self.invoke(
                        args, install=install, latest=UpdateError("PyPI is down: no route to host")
                    )
                    self.assertEqual(result.exit_code, 1, result.output)
                    self.assertEqual(len(self.lines(result)), 1, result.output)
                    self.assertIn("PyPI is down: no route to host", result.output)
                    self.assertNotIn("is the newest version", result.output)
                    self.assert_nothing_run()
                    self.assert_clean(result)

    def test_nothing_is_started(self) -> None:
        self.invoke([], latest=UpdateError("offline"))
        self.assert_nothing_run()


# --- the notice printed by main() -----------------------------------------------


class TtyStream(io.StringIO):
    def __init__(self, tty: bool) -> None:
        super().__init__()
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


class MainNoticeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.cache = cache_path({"JZR_DATA_DIR": str(self.data)})

    def seed(self, latest: object = NEWER, age: datetime.timedelta | None = None) -> None:
        """Write a cache whose last check was ``age`` ago (default: a fresh one)."""
        age = datetime.timedelta(hours=1) if age is None else age
        checked = datetime.datetime.now(UTC) - age
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        self.cache.write_text(
            json.dumps({"latest": latest, "checked": checked.isoformat()}), encoding="utf-8"
        )

    def stored(self) -> dict:
        return json.loads(self.cache.read_text(encoding="utf-8"))

    def run_main(
        self,
        argv: list[str] | None = None,
        *,
        tty: bool = True,
        env: dict[str, str] | None = None,
        install: Install | BaseException = UV,
        exit_code: int | None = 0,
        output: str = "RESULT LINE\n",
        notify: object = None,
    ) -> "MainRun":
        """Call ``main()`` as the console script does, around a stand-in command."""
        stderr = TtyStream(tty)
        stdout = TtyStream(False)

        def fake_app(*args: object, **kwargs: object) -> None:
            sys.stderr.write(output)
            if exit_code is not None:
                raise SystemExit(exit_code)

        popen = mock.Mock()
        run = mock.Mock()
        current = mock.Mock()
        if isinstance(install, BaseException):
            current.side_effect = install
        else:
            current.return_value = install
        patches = [
            mock.patch("jzr_tools.cli.app", fake_app),
            mock.patch.object(sys, "argv", ["jzr", *(argv if argv is not None else ["image"])]),
            mock.patch.object(sys, "stderr", stderr),
            mock.patch.object(sys, "stdout", stdout),
            mock.patch(f"{CORE}.current_install", current),
            mock.patch("subprocess.Popen", popen),
            mock.patch("subprocess.run", run),
        ]
        if notify is not None:
            patches.append(mock.patch(f"{CORE}.maybe_notify", notify))
        code: object = "no exit"
        with mock.patch.dict(os.environ):
            for name in ("CI", "JZR_NO_UPDATE_CHECK", "_JZR_COMPLETE"):
                os.environ.pop(name, None)
            os.environ["JZR_DATA_DIR"] = str(self.data)
            os.environ.update(env or {})
            for patch in patches:
                patch.start()
            try:
                main()
            except SystemExit as exit_:
                code = exit_.code
            finally:
                for patch in reversed(patches):
                    patch.stop()
        return MainRun(
            code, stderr.getvalue(), stdout.getvalue(), popen.call_count + run.call_count
        )


class MainRun:
    def __init__(self, code: object, stderr: str, stdout: str, spawned: int) -> None:
        self.code = code
        self.stderr = stderr
        self.stdout = stdout
        self.spawned = spawned


class NoticeTests(MainNoticeTestCase):
    NOTICE = notice_text(NEWER, __version__) + "\n"

    def test_a_newer_cached_version_is_printed_on_stderr_after_the_command(self) -> None:
        self.seed()
        result = self.run_main()
        self.assertEqual(result.stderr, "RESULT LINE\n" + self.NOTICE)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.spawned, 0)

    def test_the_notice_names_the_installed_version_of_this_jzr(self) -> None:
        self.seed()
        self.assertIn(f"(you have {__version__})", self.run_main().stderr)

    def test_the_exit_code_of_the_command_is_unchanged(self) -> None:
        for code in (0, 1, 2, 130):
            with self.subTest(code=code):
                self.seed()
                self.assertEqual(self.run_main(exit_code=code).code, code)

    def test_a_command_that_returns_normally_still_gets_the_notice(self) -> None:
        self.seed()
        result = self.run_main(exit_code=None)
        self.assertEqual(result.code, "no exit")
        self.assertEqual(result.stderr, "RESULT LINE\n" + self.NOTICE)

    def test_it_is_printed_at_most_once_in_24_hours(self) -> None:
        self.seed()
        first = self.run_main()
        second = self.run_main()
        self.assertIn(self.NOTICE, first.stderr)
        self.assertEqual(second.stderr, "RESULT LINE\n")
        self.assertEqual(first.spawned + second.spawned, 0)

    def test_a_current_version_prints_nothing(self) -> None:
        for latest in (__version__, OLDER):
            with self.subTest(latest=latest):
                self.seed(latest)
                self.assertEqual(self.run_main().stderr, "RESULT LINE\n")

    def test_a_damaged_cache_prints_nothing_and_starts_one_check(self) -> None:
        self.cache.parent.mkdir(parents=True)
        self.cache.write_text("{ this is not json", encoding="utf-8")
        result = self.run_main()
        self.assertEqual(result.stderr, "RESULT LINE\n")
        self.assertEqual(result.spawned, 1)
        self.assertEqual(result.code, 0)

    def test_source_and_uvx_installs_never_get_the_notice(self) -> None:
        for install in (SOURCE, UVX):
            with self.subTest(kind=install.kind):
                self.seed()
                self.assertEqual(self.run_main(install=install).stderr, "RESULT LINE\n")

    def test_uv_pipx_and_other_installs_get_the_notice(self) -> None:
        for install in (UV, PIPX, OTHER):
            with self.subTest(kind=install.kind):
                self.seed()
                self.assertEqual(
                    self.run_main(install=install).stderr, "RESULT LINE\n" + self.NOTICE
                )


class NoticeConditionTests(MainNoticeTestCase):
    """Each condition from the spec, against a scenario that would otherwise show the
    notice and start a check (the cache knows a newer release but is two days old)."""

    TWO_DAYS = datetime.timedelta(days=2)

    def test_the_scenario_without_any_blocker_shows_the_notice_and_starts_one_check(self) -> None:
        self.seed(age=self.TWO_DAYS)
        result = self.run_main()
        self.assertEqual(result.stderr, "RESULT LINE\n" + notice_text(NEWER, __version__) + "\n")
        self.assertEqual(result.spawned, 1)

    def assert_silent(self, result: MainRun) -> None:
        self.assertEqual(result.stderr, "RESULT LINE\n")
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.spawned, 0)

    def test_stderr_that_is_not_a_terminal_gets_nothing(self) -> None:
        self.seed(age=self.TWO_DAYS)
        self.assert_silent(self.run_main(tty=False))

    def test_the_off_switch_gets_nothing(self) -> None:
        self.seed(age=self.TWO_DAYS)
        self.assert_silent(self.run_main(env={"JZR_NO_UPDATE_CHECK": "1"}))

    def test_an_empty_off_switch_does_not_count(self) -> None:
        self.seed(age=self.TWO_DAYS)
        result = self.run_main(env={"JZR_NO_UPDATE_CHECK": ""})
        self.assertIn(notice_text(NEWER, __version__), result.stderr)

    def test_ci_gets_nothing(self) -> None:
        self.seed(age=self.TWO_DAYS)
        self.assert_silent(self.run_main(env={"CI": "true"}))

    def test_an_empty_ci_variable_does_not_count(self) -> None:
        self.seed(age=self.TWO_DAYS)
        result = self.run_main(env={"CI": ""})
        self.assertIn(notice_text(NEWER, __version__), result.stderr)

    def test_shell_completion_gets_nothing(self) -> None:
        self.seed(age=self.TWO_DAYS)
        self.assert_silent(self.run_main(argv=[], env={"_JZR_COMPLETE": "bash_complete"}))

    def test_the_update_command_itself_gets_nothing(self) -> None:
        for argv in (["update"], ["update", "--check"]):
            with self.subTest(argv=argv):
                self.seed(age=self.TWO_DAYS)
                self.assert_silent(self.run_main(argv=argv))

    def test_a_blocked_call_leaves_the_cache_alone(self) -> None:
        self.seed(age=self.TWO_DAYS)
        before = self.cache.read_text(encoding="utf-8")
        self.run_main(tty=False)
        self.run_main(env={"CI": "1"})
        self.assertEqual(self.cache.read_text(encoding="utf-8"), before)


class NoticeCheckStartTests(MainNoticeTestCase):
    def test_a_missing_cache_starts_exactly_one_check_and_records_the_attempt(self) -> None:
        result = self.run_main()
        self.assertEqual(result.spawned, 1)
        self.assertEqual(result.stderr, "RESULT LINE\n")
        recorded = datetime.datetime.fromisoformat(self.stored()["checked"])
        self.assertLess(abs(datetime.datetime.now(UTC) - recorded), datetime.timedelta(minutes=5))

    def test_a_stale_cache_starts_exactly_one_check(self) -> None:
        self.seed(age=datetime.timedelta(hours=25))
        self.assertEqual(self.run_main().spawned, 1)

    def test_a_fresh_cache_starts_none(self) -> None:
        self.seed(age=datetime.timedelta(hours=23))
        self.assertEqual(self.run_main().spawned, 0)

    def test_the_check_is_not_started_again_by_the_next_call(self) -> None:
        first = self.run_main()
        second = self.run_main()
        self.assertEqual((first.spawned, second.spawned), (1, 0))


class NoticeNeverBreaksACommandTests(MainNoticeTestCase):
    def test_a_notice_that_fails_changes_neither_the_exit_code_nor_stderr(self) -> None:
        self.seed()
        failures = {
            "maybe_notify raises": {"notify": mock.Mock(side_effect=RuntimeError("boom"))},
            "current_install raises": {"install": RuntimeError("boom")},
        }
        for label, extra in failures.items():
            for code in (0, 3):
                with self.subTest(label=label, code=code):
                    result = self.run_main(exit_code=code, **extra)
                    self.assertEqual(result.code, code)
                    self.assertEqual(result.stderr, "RESULT LINE\n")
                    self.assertEqual(result.stdout, "")

    def test_an_unwritable_data_folder_changes_neither_the_exit_code_nor_stdout(self) -> None:
        blocker = self.data.parent / "blocker"
        blocker.write_text("a file, not a folder", encoding="utf-8")
        result = self.run_main(env={"JZR_DATA_DIR": str(blocker / "inside")}, exit_code=4)
        self.assertEqual(result.code, 4)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
