"""Acceptance tests for running the bench on WSL: the Windows drives under /mnt are empty inside every run.

1. The private /tmp wrapper can put a tmpfs over folders it is told to hide, right after the fresh /proc.
2. WSL is recognised from the interop file or from "microsoft" in the kernel release.
3. prepare_arm passes the folders on, only when it makes a wrapper.
4. run_all hides the folders on a WSL machine, records them, refuses a repository or sandbox folder that lies
   under one, and only notes the problem with --shared-tmp. Elsewhere nothing changes.
5. The summary shows "hidden paths" when there are some.
6. With the real bubblewrap, a hidden folder is empty inside a run and unchanged outside it.

The run_all tests use a fake bwrap that logs its arguments. A folder made inside the test's temp folder stands for
/mnt, so nothing real is hidden or touched. The real-bubblewrap test is skipped, with the reason, where bubblewrap
cannot be used.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import stream_fixtures as fx  # noqa: E402
import test_arms as ta  # noqa: E402
import test_private_tmp as tpt  # noqa: E402
import test_round4 as r4  # noqa: E402
import test_runner as tr  # noqa: E402
from jzr_bench import arms  # noqa: E402
from jzr_bench import runner as runner_module  # noqa: E402
from jzr_bench.arms import ARMS, Auth, Sandbox, prepare_arm  # noqa: E402
from jzr_bench.plan import PlannedRun  # noqa: E402
from jzr_bench.report import render_markdown  # noqa: E402
from jzr_bench.runner import run_one  # noqa: E402

words_at = r4.words_at
UNDER_VAR_TMP = "/var/tmp/wab12cd34"  # a sandbox beside /tmp
UNDER_TMP = "/tmp/wab12cd34"  # a sandbox inside it
HIDE = (Path("/mnt"), Path("/var/lib/some folder"))  # a space: a path is one word of the wrapper


# -- 1. the wrapper -------------------------------------------------------------------------------


class HideWrapperTest(unittest.TestCase):
    EXTRA = r4.PidNamespaceWrapperTest.EXTRA
    CACHE = Path("/var/tmp/shared cache/pip")

    def setUp(self) -> None:
        # No kept files, so the words seen are the tmpfs ones on any machine (on WSL the real
        # /etc/resolv.conf lies under /mnt).
        patcher = mock.patch.object(arms, "kept_visible", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def wrapper(self, root: str, hide: object = HIDE, **kwargs: Any) -> list[str]:
        return arms.private_tmp_wrapper(ta.FAKE_BWRAP, Sandbox.at(Path(root)), hide=hide, **kwargs)

    def test_each_hidden_folder_is_a_tmpfs_right_after_the_fresh_proc_in_the_order_given(
        self,
    ) -> None:
        for root in (UNDER_VAR_TMP, UNDER_TMP):
            with self.subTest(root=root):
                wrapper = self.wrapper(root)
                [at] = words_at(wrapper, "--proc", "/proc")
                self.assertEqual(
                    wrapper[at + 2 : at + 6], ["--tmpfs", "/mnt", "--tmpfs", "/var/lib/some folder"]
                )
                self.assertEqual(wrapper.count("--tmpfs"), 2)

    def test_the_tmpfs_comes_before_the_tmp_bind_the_sandbox_bind_the_pip_cache_and_extra(
        self,
    ) -> None:
        for root in (UNDER_VAR_TMP, UNDER_TMP):
            with self.subTest(root=root):
                wrapper = self.wrapper(root, extra=self.EXTRA[:6], pip_cache=self.CACHE)
                tmpfs_at = [i for i, word in enumerate(wrapper) if word == "--tmpfs"]
                self.assertEqual(
                    [wrapper[i + 1] for i in tmpfs_at], ["/mnt", "/var/lib/some folder"]
                )
                last_hidden = tmpfs_at[1] + 1
                binds = [i for i, word in enumerate(wrapper) if word == "--bind"]
                self.assertTrue(binds, "the /tmp bind must still be there")
                self.assertLess(last_hidden, min(binds))
                self.assertLess(last_hidden, wrapper.index("--overlay-src"))
                self.assertLess(last_hidden, wrapper.index("--die-with-parent"))

    def test_a_single_folder_and_a_list_work_like_a_tuple(self) -> None:
        as_tuple = self.wrapper(UNDER_VAR_TMP, (Path("/mnt"),))
        as_list = self.wrapper(UNDER_VAR_TMP, [Path("/mnt")])
        self.assertEqual(as_tuple, as_list)
        self.assertEqual(as_tuple.count("--tmpfs"), 1)

    def test_nothing_but_the_tmpfs_words_differs_from_the_wrapper_without_hiding(self) -> None:
        for root in (UNDER_VAR_TMP, UNDER_TMP):
            for extra in (None, self.EXTRA):
                for cache in (None, self.CACHE):
                    with self.subTest(root=root, extra=bool(extra), cache=bool(cache)):
                        plain = arms.private_tmp_wrapper(
                            ta.FAKE_BWRAP, Sandbox.at(Path(root)), extra or (), pip_cache=cache
                        )
                        hidden = self.wrapper(root, HIDE, extra=extra or (), pip_cache=cache)
                        [at] = words_at(hidden, "--proc", "/proc", "--tmpfs", "/mnt")
                        removed = hidden[: at + 2] + hidden[at + 2 + 4 :]
                        self.assertEqual(removed, plain)

    def test_without_folders_the_wrapper_is_exactly_the_one_there_has_always_been(self) -> None:
        expected = [
            ta.FAKE_BWRAP, "--dev-bind", "/", "/", "--unshare-pid", "--proc", "/proc",
            "--bind", f"{UNDER_VAR_TMP}/tmp", "/tmp",
            "--die-with-parent", "--chdir", f"{UNDER_VAR_TMP}/work", "--",
        ]  # fmt: skip
        sandbox = Sandbox.at(Path(UNDER_VAR_TMP))
        self.assertEqual(arms.private_tmp_wrapper(ta.FAKE_BWRAP, sandbox), expected)
        self.assertEqual(arms.private_tmp_wrapper(ta.FAKE_BWRAP, sandbox, hide=()), expected)
        self.assertEqual(arms.private_tmp_wrapper(ta.FAKE_BWRAP, sandbox, hide=[]), expected)
        self.assertNotIn("--tmpfs", expected)

    def test_the_other_binds_and_the_end_of_the_wrapper_are_kept(self) -> None:
        wrapper = self.wrapper(UNDER_TMP, pip_cache=self.CACHE)
        home = Sandbox.at(Path(UNDER_TMP)).home
        self.assertEqual(
            ta.bind_pairs(wrapper),
            [
                (f"{UNDER_TMP}/tmp", "/tmp"),
                (UNDER_TMP, UNDER_TMP),
                (str(self.CACHE), f"{home}/.cache/pip"),
            ],
        )
        self.assertEqual(wrapper[-1], "--")
        self.assertEqual(wrapper[wrapper.index("--chdir") + 1], f"{UNDER_TMP}/work")


class WslHiddenConstantTest(unittest.TestCase):
    def test_the_windows_drives_are_under_mnt(self) -> None:
        self.assertEqual(tuple(arms.WSL_HIDDEN), (Path("/mnt"),))


# -- 2. detecting WSL -----------------------------------------------------------------------------


class OnWslTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.present = self.tmp / "WSLInterop"
        self.present.write_text("")
        self.missing = self.tmp / "no-such-interop"

    def test_the_interop_file_alone_is_enough(self) -> None:
        self.assertIs(arms.on_wsl("6.8.0-45-generic", self.present), True)

    def test_microsoft_in_the_release_alone_is_enough_in_any_case(self) -> None:
        for release in (
            "5.15.167.4-microsoft-standard-WSL2",
            "4.4.0-19041-Microsoft",
            "6.6.87.2-MICROSOFT-STANDARD-WSL2",
            "microsoft",
        ):
            with self.subTest(release=release):
                self.assertIs(arms.on_wsl(release, self.missing), True)

    def test_neither_sign_is_not_wsl(self) -> None:
        for release in ("6.8.0-45-generic", "5.15.0-1052-azure", "", "6.1.0-wsl2-ish"):
            with self.subTest(release=release):
                self.assertIs(arms.on_wsl(release, self.missing), False)

    def test_both_signs_are_wsl(self) -> None:
        self.assertIs(arms.on_wsl("5.15.167.4-microsoft-standard-WSL2", self.present), True)

    def test_without_a_release_the_kernels_own_is_read(self) -> None:
        with mock.patch("platform.release", return_value="5.15.167.4-Microsoft-standard-WSL2"):
            self.assertIs(arms.on_wsl(interop=self.missing), True)
        with mock.patch("platform.release", return_value="6.8.0-45-generic"):
            self.assertIs(arms.on_wsl(interop=self.missing), False)

    def test_a_given_release_wins_over_the_kernels_own(self) -> None:
        with mock.patch("platform.release", return_value="5.15.167.4-microsoft-standard-WSL2"):
            self.assertIs(arms.on_wsl("6.8.0-45-generic", self.missing), False)


# -- 3. the runner's list of folders --------------------------------------------------------------


class HiddenPathsTest(unittest.TestCase):
    def patched(self, wsl: bool) -> None:
        for module in (runner_module, arms):
            patcher = mock.patch.object(module, "on_wsl", return_value=wsl, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_on_wsl_it_is_the_windows_drives(self) -> None:
        self.patched(True)
        self.assertEqual(tuple(runner_module.hidden_paths()), (Path("/mnt"),))
        self.assertEqual(tuple(runner_module.hidden_paths()), tuple(arms.WSL_HIDDEN))

    def test_elsewhere_it_is_empty(self) -> None:
        self.patched(False)
        self.assertEqual(tuple(runner_module.hidden_paths()), ())


# -- 4. prepare_arm -------------------------------------------------------------------------------


class PrepareArmHideTest(ta.ArmTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.hidden = self.tmp / "windows drives"  # never made: preparing a run must not touch it
        machine = self.tmp / "machine"
        (machine / "bin").mkdir(parents=True)
        (machine / "site" / "pip").mkdir(parents=True)
        self.bare = arms.BareMachine((machine / "bin",), (machine / "site",), None)
        self.cache = self.tmp / "results" / "pip"

    def prepare_with(
        self, arm: str, *, bwrap: str | None = ta.FAKE_BWRAP, hide: Any = None, **kwargs: Any
    ):
        # the same root with and without `hide`, so two setups of one arm can be compared once the first is removed
        root = self.tmp / f"sandbox-{arm}-{bwrap is not None}-{'bare' in kwargs}"
        root.mkdir()
        extra: dict[str, Any] = dict(kwargs)
        if bwrap is not None:
            extra["bwrap"] = bwrap
        if hide is not None:
            extra["hide"] = hide
        return prepare_arm(
            arm,
            root,
            self.source,
            self.auth,
            model="sonnet",
            max_turns=30,
            system_path=self.system_path,
            **extra,
        )

    def test_with_bwrap_the_wrapper_hides_the_folders_for_every_arm(self) -> None:
        for arm in ARMS:
            with self.subTest(arm=arm):
                setup = self.prepare_with(arm, hide=(self.hidden,))
                self.assertEqual(
                    setup.wrapper,
                    arms.private_tmp_wrapper(ta.FAKE_BWRAP, setup.sandbox, hide=(self.hidden,)),
                )
                self.assertEqual(
                    len(words_at(setup.wrapper, "--proc", "/proc", "--tmpfs", str(self.hidden))), 1
                )
                self.assertFalse(self.hidden.exists())

    def test_on_the_bare_machine_and_with_a_pip_cache_the_tmpfs_still_comes_first(self) -> None:
        for arm in ARMS:
            with self.subTest(arm=arm):
                setup = self.prepare_with(
                    arm, hide=(self.hidden,), bare=self.bare, pip_cache=self.cache
                )
                wrapper = setup.wrapper
                [at] = words_at(wrapper, "--tmpfs", str(self.hidden))
                self.assertEqual(wrapper[at - 2 : at], ["--proc", "/proc"])
                self.assertLess(at, wrapper.index("--overlay-src"))
                self.assertLess(at, wrapper.index("--bind"))
                self.assertEqual(setup.machine, "bare")
                self.assertIn(str(self.bare.site_dirs[0]), wrapper)

    def test_without_bwrap_the_folders_are_ignored_and_the_setup_is_the_old_one(self) -> None:
        for arm in ARMS:
            with self.subTest(arm=arm):
                setup = self.prepare_with(arm, bwrap=None, hide=(self.hidden,))
                self.assertEqual(setup.wrapper, [])
                self.assertEqual(setup.env["TMPDIR"], str(setup.sandbox.tmp))
                self.assertNotIn(str(self.hidden), json.dumps([setup.env, setup.claude_args]))
                shutil.rmtree(setup.sandbox.root)
                plain = self.prepare_with(arm, bwrap=None)
                self.assertEqual((setup.env, setup.claude_args), (plain.env, plain.claude_args))

    def test_without_folders_the_wrapper_has_no_tmpfs_for_the_full_machine(self) -> None:
        for arm in ARMS:
            with self.subTest(arm=arm):
                setup = self.prepare_with(arm)
                self.assertEqual(
                    setup.wrapper, arms.private_tmp_wrapper(ta.FAKE_BWRAP, setup.sandbox)
                )
                self.assertNotIn("--tmpfs", setup.wrapper)

    def test_the_environment_and_the_claude_arguments_do_not_depend_on_the_folders(self) -> None:
        for arm in ARMS:
            with self.subTest(arm=arm):
                hidden = self.prepare_with(arm, hide=(self.hidden,))
                shutil.rmtree(hidden.sandbox.root)
                plain = self.prepare_with(arm)
                self.assertEqual((hidden.env, hidden.claude_args), (plain.env, plain.claude_args))


# -- 5. run_all on a WSL-like machine and on another ----------------------------------------------


@tr.needs_the_real_source
class RunAllWslTest(tr.RunAllCase):
    """run_all with a fake bwrap that logs its calls. A folder of the test stands for /mnt."""

    def setUp(self) -> None:
        super().setUp()
        self.hidden = self.tmp / "fake-mnt"
        self.hidden.mkdir()
        self.bwrap_folder = self.fake_bwrap_folder()

    def machine(self, *, wsl: bool) -> None:
        hidden = (self.hidden,) if wsl else ()
        self.patch(runner_module, "hidden_paths", mock.Mock(return_value=hidden))
        self.patch(runner_module, "on_wsl", mock.Mock(return_value=wsl))
        self.patch(arms, "on_wsl", mock.Mock(return_value=wsl))

    def patch(self, target: Any, name: str, value: Any) -> None:
        patcher = mock.patch.object(target, name, value, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_repo_under(self, folder: Path) -> Path:
        repo = folder / "repo"
        jzr = repo / ".venv" / "bin" / "jzr"
        jzr.parent.mkdir(parents=True)
        jzr.write_text("#!/bin/sh\nexit 0\n")
        jzr.chmod(0o755)
        self.patch(runner_module, "REPO", repo)
        return repo

    def run_private(
        self, *argv: str, arm_list: str = "baseline", sandbox_dir: bool = True
    ) -> tuple[int, str, str, Path]:
        return self.run_all_streams(
            "--arms", arm_list, "--keep-sandboxes", *argv,
            claude=self.good_claude(), path=self.path_with(self.bwrap_folder), sandbox_dir=sandbox_dir,
        )  # fmt: skip

    def nothing_ran(self, out: Path) -> None:
        self.assertEqual(self.bwrap_commands(), [], "a run was started")
        self.assertFalse((self.rec / "argv.txt").exists(), "claude was started")
        runs = out / "runs.jsonl"
        self.assertTrue(not runs.exists() or runs.read_text().strip() == "", "a run was recorded")

    # every run on WSL

    def test_every_run_has_the_tmpfs_right_after_the_fresh_proc(self) -> None:
        self.machine(wsl=True)
        code, stdout, stderr, out = self.run_private("--runs", "2", arm_list="baseline,skill")
        self.assertEqual(code, 0, stdout + stderr)
        records = self.records(out)
        self.assertEqual(len(records), 4)
        commands = self.bwrap_commands()
        self.assertEqual(len(commands), 4)
        for command in commands:
            with self.subTest(sandbox=command[command.index("--chdir") + 1]):
                self.assertEqual(
                    len(words_at(command, "--proc", "/proc", "--tmpfs", str(self.hidden))), 1
                )
                self.assertEqual(command.count("--tmpfs"), 1)
                self.assertLess(command.index("--tmpfs"), command.index("--bind"))
                self.assertLess(command.index("--tmpfs"), command.index("--die-with-parent"))
        self.assertTrue(all(r["passed"] for r in records))

    def test_the_meta_file_lists_the_hidden_folders(self) -> None:
        self.machine(wsl=True)
        code, stdout, stderr, out = self.run_private()
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(self.meta(out)["hidden_paths"], [str(self.hidden)])
        self.assertIs(self.meta(out)["private_tmp"], True)

    def test_the_summary_names_them(self) -> None:
        self.machine(wsl=True)
        code, stdout, stderr, out = self.run_private()
        self.assertEqual(code, 0, stdout + stderr)
        self.assertIn(f"- hidden paths: {self.hidden}", (out / "summary.md").read_text())
        self.assertIn(f"- hidden paths: {self.hidden}", stdout)

    def test_a_dry_run_shows_the_first_command_with_the_tmpfs(self) -> None:
        self.machine(wsl=True)
        code, stdout, stderr, _ = self.run_private("--dry-run")
        self.assertEqual(code, 0, stdout + stderr)
        [line] = [ln for ln in stdout.splitlines() if ln.startswith("first command")]
        self.assertIn(f"--proc /proc --tmpfs {self.hidden} ", line)
        self.assertEqual(self.bwrap_commands(), [], "a dry run starts no run")

    # a repository or sandbox folder under a hidden folder

    def test_a_repository_under_a_hidden_folder_is_refused_before_any_run(self) -> None:
        self.machine(wsl=True)
        self.fake_repo_under(self.hidden / "work")
        code, stdout, stderr, out = self.run_private()
        self.assertEqual(code, 2, stdout + stderr)
        self.assertIn(str(self.hidden), stderr)
        self.assertNotIn("Traceback", stderr)
        self.nothing_ran(out)

    def test_a_sandbox_folder_under_a_hidden_folder_is_refused_before_any_run(self) -> None:
        self.machine(wsl=True)
        parent = self.hidden / "sandboxes"
        parent.mkdir()
        code, stdout, stderr, out = self.run_private(
            "--sandbox-dir", str(parent), sandbox_dir=False
        )
        self.assertEqual(code, 2, stdout + stderr)
        self.assertIn(str(self.hidden), stderr)
        self.assertNotIn("Traceback", stderr)
        self.nothing_ran(out)

    def test_a_sandbox_folder_that_is_a_link_into_a_hidden_folder_is_refused_too(self) -> None:
        self.machine(wsl=True)
        target = self.hidden / "behind the link"
        target.mkdir()
        link = self.tmp / "link-to-sandboxes"
        link.symlink_to(target)
        code, stdout, stderr, out = self.run_private("--sandbox-dir", str(link), sandbox_dir=False)
        self.assertEqual(code, 2, stdout + stderr)
        self.nothing_ran(out)

    def test_a_folder_that_only_starts_with_the_hidden_name_is_not_under_it(self) -> None:
        self.machine(wsl=True)
        neighbour = self.tmp / "fake-mnt-two"  # "fake-mnt" is a prefix of its name, not its parent
        neighbour.mkdir()
        self.fake_repo_under(neighbour)
        code, stdout, stderr, out = self.run_private(
            "--sandbox-dir", str(neighbour), sandbox_dir=False
        )
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(len(self.records(out)), 1)

    def test_the_refusal_names_a_way_out(self) -> None:
        self.machine(wsl=True)
        self.fake_repo_under(self.hidden / "work")
        _, stdout, stderr, _ = self.run_private()
        text = (stdout + stderr).lower()
        self.assertTrue(
            "wsl" in text and ("home" in text or "~" in text or "clone" in text), stdout + stderr
        )

    # --shared-tmp: there is no wrapper, so nothing can be hidden

    def test_shared_tmp_on_wsl_notes_that_the_windows_drives_stay_visible_and_runs(self) -> None:
        self.machine(wsl=True)
        code, stdout, stderr, out = self.run_private("--shared-tmp")
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(self.bwrap_calls(), [])
        [note] = [ln for ln in stderr.splitlines() if "windows" in ln.lower()]
        self.assertTrue(note.startswith("note"), note)
        self.assertIn("visible", note.lower())
        self.assertEqual([r["passed"] for r in self.records(out)], [True])
        self.assertEqual(self.meta(out)["hidden_paths"], [])
        self.assertNotIn("hidden paths", (out / "summary.md").read_text())

    def test_shared_tmp_on_wsl_does_not_refuse_a_repository_it_cannot_hide(self) -> None:
        self.machine(wsl=True)
        self.fake_repo_under(self.hidden / "work")
        code, stdout, stderr, out = self.run_private("--shared-tmp")
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(len(self.records(out)), 1)

    # any other machine

    def test_elsewhere_there_is_no_tmpfs_no_note_and_an_empty_list(self) -> None:
        self.machine(wsl=False)
        code, stdout, stderr, out = self.run_private("--runs", "2", arm_list="baseline,skill")
        self.assertEqual(code, 0, stdout + stderr)
        commands = self.bwrap_commands()
        self.assertEqual(len(commands), 4)
        for command in commands:
            self.assertNotIn("--tmpfs", command)
            self.assertEqual(
                len(words_at(command, "--proc", "/proc", "--bind")),
                1,
                "the /tmp bind follows /proc",
            )
        self.assertEqual(self.meta(out)["hidden_paths"], [])
        self.assertNotIn("hidden paths", (out / "summary.md").read_text())
        self.assertNotIn("windows", stderr.lower())

    def test_elsewhere_shared_tmp_has_no_note_and_a_repository_anywhere_is_fine(self) -> None:
        self.machine(wsl=False)
        self.fake_repo_under(self.hidden / "work")
        code, stdout, stderr, out = self.run_private("--shared-tmp")
        self.assertEqual(code, 0, stdout + stderr)
        self.assertNotIn("windows", stderr.lower())
        self.assertEqual(self.meta(out)["hidden_paths"], [])

    def test_elsewhere_a_dry_run_has_no_tmpfs(self) -> None:
        self.machine(wsl=False)
        code, stdout, stderr, _ = self.run_private("--dry-run")
        self.assertEqual(code, 0, stdout + stderr)
        [line] = [ln for ln in stdout.splitlines() if ln.startswith("first command")]
        self.assertNotIn("--tmpfs", line)


# -- 6. the summary -------------------------------------------------------------------------------


class SummaryHiddenPathsTest(unittest.TestCase):
    META = {"model": "sonnet", "private_tmp": True}

    def lines(self, meta: dict[str, Any]) -> list[str]:
        return render_markdown([], meta).splitlines()

    def test_the_folders_are_listed_when_there_are_some(self) -> None:
        self.assertIn("- hidden paths: /mnt", self.lines({**self.META, "hidden_paths": ["/mnt"]}))

    def test_several_folders_are_joined_with_commas(self) -> None:
        self.assertIn(
            "- hidden paths: /mnt, /srv/x",
            self.lines({**self.META, "hidden_paths": ["/mnt", "/srv/x"]}),
        )

    def test_an_empty_list_and_a_missing_key_show_nothing(self) -> None:
        for meta in ({**self.META, "hidden_paths": []}, dict(self.META)):
            with self.subTest(meta=meta):
                self.assertNotIn("hidden paths", render_markdown([], meta))
                self.assertIn("- private tmp: true", self.lines(meta))


# -- 7. the real bubblewrap -----------------------------------------------------------------------


@tpt.needs_bwrap
class RealHiddenFolderTest(tpt.RealBwrapCase):
    """A folder passed as hidden is empty inside a run, can be written to there, and is unchanged outside."""

    def folder(self, prefix: str, **files: str) -> Path:
        folder = Path(tempfile.mkdtemp(prefix=prefix, dir=tpt.OUTSIDE_TMP))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        for name, text in files.items():
            (folder / name).write_text(text)
        return folder

    def run_hiding(self, claude_bin: str, hidden: tuple[Path, ...]) -> dict[str, Any]:
        assert tpt.BWRAP is not None
        setup = prepare_arm(
            "baseline",
            self.sandbox_root(tpt.OUTSIDE_TMP),
            self.source,
            Auth("CLAUDE_CODE_OAUTH_TOKEN", "tok-123"),
            model="sonnet",
            max_turns=12,
            system_path=self.system_path,
            bwrap=tpt.BWRAP,
            hide=hidden,
        )
        task = self.task()
        planned = PlannedRun(run_id="r01-probe-baseline", round=1, task=task.name, arm="baseline")
        return run_one(
            planned,
            task,
            setup,
            claude_bin=claude_bin,
            fixture_dir=self.fixture_dir,
            transcript_path=self.transcript,
            timeout_s=30,
        )

    def probing_claude(self, hidden: Path, open_folder: Path) -> str:
        answer = self.canned(fx.init_for_arm("baseline"), fx.result_event(text="ok"))
        return self.fake_claude(
            f'/usr/bin/ls -A "{hidden}" > "$REC/hidden_listing.txt"\n'
            f'/usr/bin/ls -A "{open_folder}" > "$REC/open_listing.txt"\n'
            f'if [ -e "{hidden}/secret.txt" ]; then echo yes > "$REC/secret_seen.txt"; fi\n'
            f'echo scribbled-inside > "{hidden}/scribble.txt"\n'
            f'/usr/bin/cat "{hidden}/scribble.txt" > "$REC/scribble_inside.txt"\n'
            f"/usr/bin/cat '{answer}'\nexit 0"
        )

    def test_the_folder_is_empty_inside_and_unchanged_outside(self) -> None:
        hidden = self.folder("hide-me-", **{"secret.txt": "the windows drive\n"})
        open_folder = self.folder("keep-open-", **{"visible.txt": "nothing hidden here\n"})
        record = self.run_hiding(self.probing_claude(hidden, open_folder), (hidden,))
        self.assertIs(record["passed"], True, record)

        self.assertEqual(
            self.recorded("open_listing.txt").split(),
            ["visible.txt"],
            "the probe must see what it may",
        )
        self.assertEqual(
            self.recorded("hidden_listing.txt").split(), [], "the hidden folder is not empty inside"
        )
        self.assertFalse((self.rec / "secret_seen.txt").exists(), "the run saw the secret file")
        self.assertEqual(
            self.recorded("scribble_inside.txt"),
            "scribbled-inside\n",
            "the tmpfs is writable inside",
        )

        self.assertEqual(sorted(p.name for p in hidden.iterdir()), ["secret.txt"])
        self.assertEqual((hidden / "secret.txt").read_text(), "the windows drive\n")
        self.assertEqual(sorted(p.name for p in open_folder.iterdir()), ["visible.txt"])

    def test_without_the_folder_in_the_list_the_same_probe_sees_the_file(self) -> None:
        hidden = self.folder("hide-me-", **{"secret.txt": "the windows drive\n"})
        open_folder = self.folder("keep-open-", **{"visible.txt": "nothing hidden here\n"})
        record = self.run_hiding(self.probing_claude(hidden, open_folder), ())
        self.assertIs(record["passed"], True, record)
        self.assertEqual(sorted(self.recorded("hidden_listing.txt").split()), ["secret.txt"])
        self.assertEqual(self.recorded("secret_seen.txt").strip(), "yes")
        self.assertEqual(
            (hidden / "scribble.txt").read_text(),
            "scribbled-inside\n",
            "no tmpfs: the write is real",
        )


# -- 8. files that stay visible inside a hidden folder ----------------------------------------------------


class KeptVisibleTest(unittest.TestCase):
    """kept_visible names the real paths of listed files that would vanish under a hidden folder."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.hidden = self.tmp / "hidden drive"
        self.hidden.mkdir()
        self.outside = self.tmp / "outside"
        self.outside.mkdir()

    def hidden_file(self, name: str = "real.txt") -> Path:
        path = self.hidden / name
        path.write_text("data\n")
        return path

    def link(self, name: str, target: Path) -> Path:
        link = self.outside / name
        link.symlink_to(target)
        return link

    def test_a_link_into_a_hidden_folder_gives_the_real_path_of_its_target(self) -> None:
        real = self.hidden_file()
        link = self.link("resolv.conf", real)
        self.assertEqual(arms.kept_visible((self.hidden,), files=(link,)), [real])

    def test_a_chain_of_links_gives_the_final_target(self) -> None:
        real = self.hidden_file()
        first = self.link("first", real)
        second = self.link("second", first)
        self.assertEqual(arms.kept_visible((self.hidden,), files=(second,)), [real])

    def test_a_hidden_folder_given_as_a_link_is_compared_by_its_real_path(self) -> None:
        real = self.hidden_file()
        folder_link = self.tmp / "folder-link"
        folder_link.symlink_to(self.hidden)
        link = self.link("resolv.conf", real)
        self.assertEqual(arms.kept_visible((folder_link,), files=(link,)), [real])

    def test_a_plain_file_inside_a_hidden_folder_gives_itself(self) -> None:
        real = self.hidden_file()
        self.assertEqual(arms.kept_visible((self.hidden,), files=(real,)), [real])

    def test_a_link_to_a_file_outside_the_hidden_folders_gives_nothing(self) -> None:
        target = self.outside / "plain.txt"
        target.write_text("data\n")
        link = self.link("resolv.conf", target)
        self.assertEqual(arms.kept_visible((self.hidden,), files=(link,)), [])

    def test_a_plain_file_outside_the_hidden_folders_gives_nothing(self) -> None:
        target = self.outside / "plain.txt"
        target.write_text("data\n")
        self.assertEqual(arms.kept_visible((self.hidden,), files=(target,)), [])

    def test_a_folder_that_only_starts_with_the_hidden_name_is_not_under_it(self) -> None:
        neighbour = self.tmp / "hidden drive two"
        neighbour.mkdir()
        target = neighbour / "real.txt"
        target.write_text("data\n")
        link = self.link("resolv.conf", target)
        self.assertEqual(arms.kept_visible((self.hidden,), files=(link,)), [])

    def test_a_missing_file_and_a_link_to_nothing_give_nothing(self) -> None:
        dangling = self.link("dangling", self.hidden / "not-there.txt")
        missing = self.outside / "no-such-file"
        self.assertEqual(arms.kept_visible((self.hidden,), files=(dangling, missing)), [])

    def test_without_hidden_folders_nothing_is_kept(self) -> None:
        link = self.link("resolv.conf", self.hidden_file())
        self.assertEqual(arms.kept_visible((), files=(link,)), [])
        self.assertEqual(arms.kept_visible([], files=(link,)), [])

    def test_the_order_of_the_files_is_kept_and_a_shared_target_comes_once(self) -> None:
        first, second = self.hidden_file("b.txt"), self.hidden_file("a.txt")
        files = (self.link("l1", first), self.link("l2", second), self.link("l3", first), second)
        self.assertEqual(arms.kept_visible((self.hidden,), files=files), [first, second])

    def test_only_the_files_that_qualify_are_returned(self) -> None:
        real = self.hidden_file()
        plain = self.outside / "plain.txt"
        plain.write_text("data\n")
        files = (plain, self.outside / "missing", self.link("l", real))
        self.assertEqual(arms.kept_visible((self.hidden,), files=files), [real])

    def test_the_default_is_the_resolver_file(self) -> None:
        self.assertEqual(tuple(arms.KEEP_VISIBLE), (Path("/etc/resolv.conf"),))

    def test_by_default_the_resolver_file_is_looked_at(self) -> None:
        resolv = Path("/etc/resolv.conf")
        if not resolv.exists():
            self.skipTest("this machine has no /etc/resolv.conf")
        real = resolv.resolve()
        folder = real.parent  # hiding the folder of the real file must keep it visible
        self.assertEqual(arms.kept_visible((folder,)), [real])
        self.assertEqual(arms.kept_visible((self.hidden,)), [])


class KeepVisibleWrapperTest(unittest.TestCase):
    """private_tmp_wrapper read-only binds each kept file after the tmpfs words and before the /tmp bind."""

    KEPT = [Path("/mnt/wsl/resolv.conf"), Path("/mnt/wsl/other file.conf")]

    def wrapper(self, root: str, hide: Any, kept: list[Path], **kwargs: Any) -> list[str]:
        with mock.patch.object(arms, "kept_visible", return_value=kept) as patched:
            wrapper = arms.private_tmp_wrapper(
                ta.FAKE_BWRAP, Sandbox.at(Path(root)), hide=hide, **kwargs
            )
        patched.assert_called_once()
        self.assertEqual(
            list(patched.call_args.args[0]),
            list(hide),
            "kept_visible is asked about the hidden folders",
        )
        return wrapper

    def test_each_kept_file_is_a_read_only_bind_of_itself_between_the_tmpfs_and_the_tmp_bind(
        self,
    ) -> None:
        for root in (UNDER_VAR_TMP, UNDER_TMP):
            with self.subTest(root=root):
                wrapper = self.wrapper(root, HIDE, self.KEPT)
                [at] = words_at(wrapper, "--tmpfs", "/var/lib/some folder")
                self.assertEqual(
                    wrapper[at + 2 : at + 8],
                    [
                        "--ro-bind", "/mnt/wsl/resolv.conf", "/mnt/wsl/resolv.conf",
                        "--ro-bind", "/mnt/wsl/other file.conf", "/mnt/wsl/other file.conf",
                    ],
                )  # fmt: skip
                self.assertEqual(wrapper.count("--ro-bind"), 2)
                self.assertEqual(wrapper[at + 8 : at + 11], ["--bind", f"{root}/tmp", "/tmp"])

    def test_nothing_but_the_ro_binds_differs_from_the_wrapper_without_kept_files(self) -> None:
        for root in (UNDER_VAR_TMP, UNDER_TMP):
            with self.subTest(root=root):
                extra = r4.PidNamespaceWrapperTest.EXTRA[:6]
                kept = self.wrapper(root, HIDE, self.KEPT, extra=extra)
                plain = self.wrapper(root, HIDE, [], extra=extra)
                [at] = words_at(kept, "--ro-bind", "/mnt/wsl/resolv.conf", "/mnt/wsl/resolv.conf")
                self.assertEqual(kept[:at] + kept[at + 6 :], plain)
                self.assertNotIn("--ro-bind", plain)

    def test_without_hidden_folders_the_wrapper_has_no_ro_bind(self) -> None:
        for hide in ((), []):
            with self.subTest(hide=hide):
                wrapper = self.wrapper(UNDER_VAR_TMP, hide, [])
                self.assertNotIn("--ro-bind", wrapper)
                self.assertNotIn("--tmpfs", wrapper)
        # the real resolver, with nothing hidden: the wrapper is the plain one
        sandbox = Sandbox.at(Path(UNDER_VAR_TMP))
        self.assertNotIn("--ro-bind", arms.private_tmp_wrapper(ta.FAKE_BWRAP, sandbox))


@tpt.needs_bwrap
class RealKeptFileTest(unittest.TestCase):
    """With the real bubblewrap, a link that points into a hidden folder still reads, and nothing else there does."""

    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="keep-", dir=tpt.OUTSIDE_TMP)).resolve()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.hidden = self.base / "drive"
        self.hidden.mkdir()
        (self.hidden / "keep.txt").write_text("kept content\n")
        (self.hidden / "other.txt").write_text("other content\n")
        self.link = self.base / "resolv.conf"
        self.link.symlink_to(self.hidden / "keep.txt")
        root = self.base / "sandbox"
        for name in ("tmp", "work"):
            (root / name).mkdir(parents=True)
        self.sandbox = Sandbox.at(root)

    def inside(self, *command: str) -> Any:
        original = arms.kept_visible
        with mock.patch.object(
            arms, "kept_visible", lambda hide: original(hide, files=(self.link,))
        ):
            assert tpt.BWRAP is not None
            wrapper = arms.private_tmp_wrapper(tpt.BWRAP, self.sandbox, hide=(self.hidden,))
        return subprocess.run([*wrapper, *command], capture_output=True, text=True, timeout=60)

    def test_the_link_reads_and_the_rest_of_the_hidden_folder_is_gone(self) -> None:
        done = self.inside("/usr/bin/cat", str(self.link))
        self.assertEqual((done.returncode, done.stdout), (0, "kept content\n"), done.stderr)
        gone = self.inside("/usr/bin/sh", "-c", f'[ ! -e "{self.hidden}/other.txt" ]')
        self.assertEqual(gone.returncode, 0, "other.txt is visible inside the run")

    def test_the_kept_file_cannot_be_changed_from_inside(self) -> None:
        done = self.inside("/usr/bin/sh", "-c", f'echo changed >> "{self.hidden}/keep.txt"')
        self.assertNotEqual(done.returncode, 0, "the kept file was writable")
        self.assertEqual((self.hidden / "keep.txt").read_text(), "kept content\n")

    def test_without_the_kept_file_the_same_link_is_dead(self) -> None:
        assert tpt.BWRAP is not None
        with mock.patch.object(arms, "kept_visible", create=True, return_value=[]):
            wrapper = arms.private_tmp_wrapper(tpt.BWRAP, self.sandbox, hide=(self.hidden,))
        done = subprocess.run(
            [*wrapper, "/usr/bin/cat", str(self.link)], capture_output=True, text=True, timeout=60
        )
        self.assertNotEqual(done.returncode, 0)


if __name__ == "__main__":
    unittest.main()
