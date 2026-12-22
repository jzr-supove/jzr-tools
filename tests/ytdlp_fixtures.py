"""Shared setup for the `jzr download` and `jzr ytdlp` CLI tests.

Each test gets a temporary folder holding a copy of ``fake_ytdlp.py`` (given to
jzr through ``JZR_YTDLP``), stand-in ffmpeg and ffprobe, an empty jzr data
folder and an output folder whose name has a space in it. Runs never touch the
real data folder, and ``urllib.request.urlopen`` fails the test when called.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from click.testing import CliRunner

from jzr_tools.cli import app

from media_fixtures import make_fake_tool

URL = "https://example.test/watch?v=abc123"
OTHER_URL = "https://example.test/watch?v=def456"
FAKE_SOURCE = Path(__file__).with_name("fake_ytdlp.py")
JS_RUNTIME_NOTE = (
    "note: no JavaScript runtime found (deno, node, bun or quickjs); "
    "YouTube downloads may fail. Install deno: https://deno.com"
)

runner = CliRunner()


def err(result: object) -> str:
    try:
        return result.stderr  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        return ""


def describe(result: object) -> str:
    return (
        f"exit={result.exit_code}\nstdout={result.stdout!r}\n"  # type: ignore[attr-defined]
        f"stderr={err(result)!r}"
    )


def path_without(*names: str, first: tuple[Path, ...] = ()) -> str:
    """The real PATH minus every folder that holds one of ``names``, with ``first`` in front."""
    kept = [
        entry
        for entry in os.environ.get("PATH", "").split(os.pathsep)
        if entry and not any(shutil.which(name, path=entry) for name in names)
    ]
    return os.pathsep.join([*map(str, first), *kept])


def write_fake_program(folder: Path, name: str) -> Path:
    """An executable file called ``name`` (``name.cmd`` on Windows) that does nothing."""
    if os.name == "nt":
        path = folder / f"{name}.cmd"
        path.write_text("@exit /b 0\r\n", encoding="ascii")
    else:
        path = folder / name
        path.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
        path.chmod(0o755)
    return path


class FakeYtDlpCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzr-dl-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.data = self.root / "data"
        self.data.mkdir()
        self.bin = self.root / "tool bin"
        self.bin.mkdir()
        self.out = self.root / "out dir"
        self.log = self.root / "ytdlp.log"
        self.ytdlp = self.bin / "yt-dlp.py"
        shutil.copyfile(FAKE_SOURCE, self.ytdlp)
        self.ffmpeg = make_fake_tool(self.bin, "ffmpeg")
        self.ffprobe = make_fake_tool(self.bin, "ffprobe")

        urlopen = mock.patch("urllib.request.urlopen", side_effect=AssertionError("network used"))
        urlopen.start()
        self.addCleanup(urlopen.stop)

    def environment(self, **extra: str | None) -> dict[str, str]:
        environ = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("JZR_", "FAKE_YTDLP_"))
        }
        environ.update(
            JZR_DATA_DIR=str(self.data),
            JZR_CONFIG_DIR=str(self.root / "config"),
            JZR_YTDLP=str(self.ytdlp),
            JZR_FFMPEG=self.ffmpeg,
            JZR_FFPROBE=self.ffprobe,
            FAKE_YTDLP_LOG=str(self.log),
        )
        for key, value in extra.items():
            if value is None:
                environ.pop(key, None)
            else:
                environ[key] = value
        return environ

    def invoke(self, args: list[str], *, input: str | None = None, **extra: str | None):  # noqa: A002, ANN201
        with mock.patch.dict(os.environ, self.environment(**extra), clear=True):
            return runner.invoke(app, args, input=input)

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        lines = self.log.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    def downloads(self) -> list[list[str]]:
        """The runs that were given a URL, as opposed to `--version` checks."""
        return [call for call in self.calls() if "--" in call]

    def assert_no_traceback(self, result: object) -> None:
        self.assertNotIn("Traceback", describe(result))
