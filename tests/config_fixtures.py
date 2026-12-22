"""Shared setup for the tests of the settings file (docs/features/config).

Every test gets a temporary folder with its own JZR_CONFIG_DIR, JZR_DATA_DIR,
home folder and a PATH that holds only stand-in programs, so neither the
developer's settings nor a tool installed on the machine can be seen, and
nothing on the machine can be started or updated.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import tomllib
import unittest
from unittest import mock

from click.testing import CliRunner

from jzr_tools.cli import app

FAKE_YTDLP = Path(__file__).with_name("fake_ytdlp.py")
runner = CliRunner()


def config_module():  # noqa: ANN201
    """``core.config``, imported in the test so each one fails on its own while it is missing."""
    return importlib.import_module("jzr_tools.core.config")


def err(result: object) -> str:
    try:
        return result.stderr  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        return ""


def describe(result: object) -> str:
    return (
        f"exit={result.exit_code}\nstdout={result.stdout!r}\n"  # type: ignore[attr-defined]
        f"stderr={err(result)!r}\nexception={result.exception!r}"  # type: ignore[attr-defined]
    )


def toml_string(value: object) -> str:
    """``value`` as a TOML basic string, safe for Windows paths."""
    return json.dumps(str(value), ensure_ascii=False)


def same_path(first: object, second: object) -> bool:
    return os.path.normcase(os.path.abspath(str(first))) == os.path.normcase(
        os.path.abspath(str(second))
    )


def make_program(folder: Path, name: str) -> Path:
    """A file that lookups take for the program ``name``; it is never started."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (f"{name}.exe" if os.name == "nt" else name)
    path.write_bytes(b"#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def make_path_ytdlp(folder: Path, version: str | None = None) -> Path:
    """The stand-in yt-dlp as a real ``yt-dlp`` that a PATH lookup finds.

    On POSIX a ``yt-dlp`` with a python ``#!`` line, on Windows ``yt-dlp.py``
    (with .PY in PATHEXT, which ``ConfigCase.environment`` sets). jzr runs
    both with its own Python. ``version`` is what this copy reports.
    """
    folder.mkdir(parents=True, exist_ok=True)
    source = FAKE_YTDLP.read_text(encoding="utf-8")
    path = folder / ("yt-dlp.py" if os.name == "nt" else "yt-dlp")
    path.write_text("#!/usr/bin/env python3\n" + source, encoding="utf-8")
    path.chmod(0o755)
    if version is not None:
        # The stand-in reports what this file holds, as after an update of itself.
        path.with_suffix(".updated").write_text(version, encoding="utf-8")
    return path


class ConfigCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzr-config-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.config_dir = self.root / "config"
        self.config_file = self.config_dir / "config.toml"
        self.data = self.root / "data"
        self.home = self.root / "home"
        self.system = self.root / "system bin"
        for folder in (self.data, self.home, self.system):
            folder.mkdir()

        urlopen = mock.patch("urllib.request.urlopen", side_effect=AssertionError("network used"))
        urlopen.start()
        self.addCleanup(urlopen.stop)

    # --- the environment

    def environment(self, **extra: str | None) -> dict[str, str]:
        dropped = ("JZR_", "FAKE_YTDLP_", "FAKE_SOFFICE_")
        environ = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(dropped) and key not in ("FORCE_COLOR", "NO_COLOR", "CI")
        }
        environ.update(
            JZR_CONFIG_DIR=str(self.config_dir),
            JZR_DATA_DIR=str(self.data),
            HOME=str(self.home),
            USERPROFILE=str(self.home),
            PATH=str(self.system),
        )
        if os.name == "nt":
            environ["PATHEXT"] = ".PY;.COM;.EXE;.BAT;.CMD"
        for key, value in extra.items():
            if value is None:
                environ.pop(key, None)
            else:
                environ[key] = value
        return environ

    def env(self, **extra: str | None):  # noqa: ANN201
        return mock.patch.dict(os.environ, self.environment(**extra), clear=True)

    def invoke(self, args: list[str], *, input: str | None = None, **extra: str | None):  # noqa: A002, ANN201
        with self.env(**extra):
            return runner.invoke(app, args, input=input)

    # --- the settings file

    def write_config(self, text: str) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.config_file.write_bytes(text.encode("utf-8"))

    def set_tool(self, key: str, value: object) -> None:
        """A file with the one setting ``tools.<key> = value``."""
        self.write_config(f"[tools]\n{key} = {toml_string(value)}\n")

    def config_text(self) -> str:
        return self.config_file.read_bytes().decode("utf-8-sig")

    def config_data(self) -> dict:
        return tomllib.loads(self.config_text())

    def saved(self, section: str, key: str) -> object:
        if not self.config_file.exists():
            return None
        return self.config_data().get(section, {}).get(key)

    # --- programs

    def jzr_ytdlp_copy(self, *, checked: str = "2999-01-01T00:00:00+00:00") -> Path:
        """jzr's own yt-dlp (the stand-in script) with its record."""
        folder = self.data / "yt-dlp"
        folder.mkdir(parents=True, exist_ok=True)
        program = folder / "yt-dlp.py"
        shutil.copyfile(FAKE_YTDLP, program)
        record = {
            "version": "2026.11.23",
            "asset": program.name,
            "sha256": "b" * 64,
            "python": True,
            "installed": checked,
            "checked": checked,
        }
        (folder / "jzr-install.json").write_text(json.dumps(record), encoding="utf-8")
        return program
