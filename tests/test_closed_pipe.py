"""Acceptance tests for output written to a pipe whose reader has already gone."""

from __future__ import annotations

import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from jzr_tools import cli

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_PATH = PROJECT_ROOT / "src"

# No test may read the real bindings file.
_CONFIG_DIR = tempfile.TemporaryDirectory(prefix="jzr-closed-pipe-config-")

# Standard output becomes a pipe whose read end is closed before the command runs.
_CLOSED_PIPE = "import os; r, w = os.pipe(); os.close(r); os.dup2(w, 1); os.close(w)\n"
_RUN = "import sys; sys.argv[1:] = {args!r}\nfrom jzr_tools.cli import main\nmain()\n"
_FAIL_UNRELATED = (
    "import errno\n"
    "from unittest import mock\n"
    "from jzr_tools import cli\n"
    "with mock.patch.object(cli, 'app', side_effect=OSError(errno.EINVAL, 'Invalid argument')):\n"
    "    cli.main()\n"
)


def _run(code: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC_PATH)
    env["JZR_CONFIG_DIR"] = _CONFIG_DIR.name
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _describe(proc: subprocess.CompletedProcess[str]) -> str:
    return f"rc={proc.returncode}\nstdout={proc.stdout!r}\nstderr={proc.stderr[-600:]!r}"


class ClosedPipeTests(unittest.TestCase):
    def _assert_quiet_failure(self, args: list[str]) -> None:
        proc = _run(_CLOSED_PIPE + _RUN.format(args=args))
        self.assertEqual(proc.returncode, 1, _describe(proc))
        self.assertEqual(proc.stderr, "", _describe(proc))

    def test_single_line_output_to_closed_pipe_exits_1_silently(self) -> None:
        self._assert_quiet_failure(["uuid"])

    def test_many_lines_to_closed_pipe_exit_1_silently(self) -> None:
        self._assert_quiet_failure(["uuid", "-n", "50"])

    def test_timestamp_output_to_closed_pipe_exits_1_silently(self) -> None:
        self._assert_quiet_failure(["timestamp", "1700000000"])


class UnrelatedErrorTests(unittest.TestCase):
    def test_einval_unrelated_to_stdout_still_propagates_from_main(self) -> None:
        error = OSError(errno.EINVAL, "Invalid argument")
        with mock.patch.object(cli, "app", side_effect=error):
            with self.assertRaises(OSError) as caught:
                cli.main()
        self.assertEqual(caught.exception.errno, errno.EINVAL)

    def test_einval_with_healthy_stdout_pipe_is_reported_not_hidden(self) -> None:
        proc = _run(_FAIL_UNRELATED)
        self.assertNotEqual(proc.returncode, 0, _describe(proc))
        self.assertIn("Traceback", proc.stderr, _describe(proc))
        self.assertIn("Invalid argument", proc.stderr, _describe(proc))


class HealthyPipeTests(unittest.TestCase):
    def test_output_to_a_readable_pipe_is_unchanged(self) -> None:
        proc = _run(_RUN.format(args=["uuid", "-n", "3"]))
        self.assertEqual(proc.returncode, 0, _describe(proc))
        self.assertEqual(proc.stderr, "", _describe(proc))
        self.assertEqual(len(proc.stdout.splitlines()), 3, _describe(proc))


if __name__ == "__main__":
    unittest.main()
