"""Which ffmpeg, yt-dlp and LibreOffice jzr uses, and what else the settings file changes.

Every lookup is a real one: PATH holds only the case's stand-in folder, jzr's
own copies live in the case's data folder, and nothing that a lookup finds is
started unless it is the stand-in yt-dlp script.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest import mock

from jzr_tools.core import ffmpeg, ffmpeg_install, media, soffice, ytdlp, ytdlp_install
from jzr_tools.core.selfupdate import should_check

from config_fixtures import (
    ConfigCase,
    config_module,
    describe,
    err,
    make_path_ytdlp,
    make_program,
    same_path,
)
from media_fixtures import make_fake_tool
from test_terminal import detect

URL = "https://example.test/watch?v=abc123"
INSTALL = "jzr_tools.core.ffmpeg_install"
YTDLP_INSTALL = "jzr_tools.core.ytdlp_install"
INTERACTIVE = "jzr_tools.commands._batch._interactive"
TOOLS = ("ffmpeg", "ffprobe")
VARIABLES = {"ffmpeg": "JZR_FFMPEG", "ffprobe": "JZR_FFPROBE"}
# (present in one place, present in the other)
PAIRS = ((True, True), (True, False), (False, True), (False, False))


def release(version: str = "9.0"):  # noqa: ANN201
    source = ffmpeg_install.pick_source("Windows", "AMD64")
    archive = ffmpeg_install.Archive(
        f"https://example.test/ffmpeg-{version}.zip",
        f"ffmpeg-{version}.zip",
        "a" * 64,
        81_000_000,
    )
    return source, ffmpeg_install.Release(source, version, (archive,))


class ChoiceCase(ConfigCase):
    def jzr_ffmpeg_copy(self) -> dict[str, Path]:
        paths = {}
        for name in TOOLS:
            path = ffmpeg_install.tool_path(name, {"JZR_DATA_DIR": str(self.data)})
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"#!/bin/sh\nexit 0\n")
            path.chmod(0o755)
            paths[name] = path
        return paths

    def system_ffmpeg(self) -> dict[str, Path]:
        return {name: make_program(self.system, name) for name in TOOLS}

    def folder_of_tools(self, folder: Path) -> dict[str, Path]:
        return {name: make_program(folder, name) for name in TOOLS}

    def assert_found(self, tool: object, path: object, origin: str) -> None:
        self.assertEqual(tool.origin, origin, tool)  # type: ignore[attr-defined]
        self.assertTrue(same_path(tool.path, path), f"{tool.path} is not {path}")  # type: ignore[attr-defined]


def normal(*lines: str) -> list[str]:
    """Lines with paths, comparable on Windows, where a lookup may upper-case the extension."""
    return [os.path.normcase(line) for line in lines]


def extras(result: object) -> list[str]:
    """The lines `status` adds only when they apply."""
    return normal(
        *(
            line
            for line in result.stdout.splitlines()  # type: ignore[attr-defined]
            if line.startswith(("setting:", "also on PATH:"))
        )
    )


# --- ffmpeg and ffprobe ------------------------------------------------------------


class FfmpegChoiceTests(ChoiceCase):
    def combinations(self):  # noqa: ANN201
        """A subtest for each (jzr copy, on PATH) pair, giving what is on disk for it."""

        @contextlib.contextmanager
        def arranged(has_copy: bool, on_path: bool):  # noqa: ANN202
            with self.subTest(jzr_copy=has_copy, on_path=on_path):
                for folder in (self.data / "ffmpeg", self.system):
                    for found in sorted(folder.rglob("ff*"), reverse=True):
                        if found.is_file():
                            found.unlink()
                own = self.jzr_ffmpeg_copy() if has_copy else None
                system = self.system_ffmpeg() if on_path else None
                yield own, system

        return [arranged(*pair) for pair in PAIRS]

    def locate(self, name: str, **variables: str):  # noqa: ANN201
        with self.env(**variables):
            return ffmpeg.locate_tool(name)

    def assert_offer(self, name: str) -> None:
        with self.assertRaises(media.ToolNotFoundError) as caught:
            self.locate(name)
        self.assertIn(name, str(caught.exception))

    def assert_refused(self, name: str, *needles: str, **variables: str) -> None:
        """An error that gets no offer to install."""
        with self.assertRaises(media.MissingToolError) as caught:
            self.locate(name, **variables)
        self.assertNotIsInstance(caught.exception, media.ToolNotFoundError)
        for needle in needles:
            self.assertIn(needle, str(caught.exception))

    def check_auto(self) -> None:
        for case in self.combinations():
            with case as (own, system):
                for name in TOOLS:
                    if own:
                        self.assert_found(self.locate(name), own[name], "jzr")
                    elif system:
                        self.assert_found(self.locate(name), system[name], "PATH")
                    else:
                        self.assert_offer(name)

    def test_without_a_file_the_order_is_as_before(self) -> None:
        self.check_auto()

    def test_auto_is_the_same_as_no_file(self) -> None:
        self.set_tool("ffmpeg", "auto")
        self.check_auto()

    def test_a_value_that_does_not_fit_counts_as_auto(self) -> None:
        self.set_tool("ffmpeg", "newest")
        self.check_auto()

    def test_a_file_that_is_not_toml_counts_as_auto(self) -> None:
        self.write_config('[tools\nffmpeg = "system"\n')
        self.check_auto()

    def test_system_takes_only_the_one_on_path_and_never_offers(self) -> None:
        self.set_tool("ffmpeg", "system")
        for case in self.combinations():
            with case as (_, system):
                for name in TOOLS:
                    if system:
                        self.assert_found(self.locate(name), system[name], "PATH")
                    else:
                        self.assert_refused(name, "tools.ffmpeg")

    def test_jzr_takes_only_its_own_copy_and_offers_it(self) -> None:
        self.set_tool("ffmpeg", "jzr")
        for case in self.combinations():
            with case as (own, _):
                for name in TOOLS:
                    if own:
                        self.assert_found(self.locate(name), own[name], "jzr")
                    else:
                        self.assert_offer(name)

    def test_a_path_to_the_program_takes_it_and_the_ffprobe_beside_it(self) -> None:
        chosen = self.folder_of_tools(self.root / "my tools")
        self.set_tool("ffmpeg", chosen["ffmpeg"])
        for case in self.combinations():
            with case:
                for name in TOOLS:
                    self.assert_found(self.locate(name), chosen[name], "config")

    def test_a_path_to_the_folder_takes_both_from_it(self) -> None:
        chosen = self.folder_of_tools(self.root / "my tools")
        self.set_tool("ffmpeg", chosen["ffmpeg"].parent)
        for case in self.combinations():
            with case:
                for name in TOOLS:
                    self.assert_found(self.locate(name), chosen[name], "config")

    def test_a_program_with_another_name_is_taken_as_ffmpeg(self) -> None:
        folder = self.root / "builds"
        chosen = make_program(folder, "ffmpeg-7")
        probe = make_program(folder, "ffprobe")
        self.set_tool("ffmpeg", chosen)
        self.assert_found(self.locate("ffmpeg"), chosen, "config")
        self.assert_found(self.locate("ffprobe"), probe, "config")

    def test_a_path_from_home_is_expanded(self) -> None:
        chosen = self.folder_of_tools(self.home / "tools")
        for typed in ("~/tools", f"~/tools/{chosen['ffmpeg'].name}"):
            with self.subTest(typed=typed):
                self.set_tool("ffmpeg", typed)
                for name in TOOLS:
                    self.assert_found(self.locate(name), chosen[name], "config")

    def test_a_path_that_is_not_there_names_the_setting_and_the_path(self) -> None:
        missing = self.root / "gone" / "ffmpeg-here"
        self.set_tool("ffmpeg", missing)
        for case in self.combinations():
            with case:
                for name in TOOLS:
                    self.assert_refused(name, "tools.ffmpeg", str(missing))

    def test_a_folder_without_ffprobe_is_an_error_not_an_offer(self) -> None:
        folder = self.root / "half"
        make_program(folder, "ffmpeg")
        self.set_tool("ffmpeg", folder)
        self.jzr_ffmpeg_copy()
        self.system_ffmpeg()
        self.assert_refused("ffprobe", "tools.ffmpeg")

    def test_a_variable_wins_over_every_setting(self) -> None:
        chosen = self.folder_of_tools(self.root / "from variables")
        variables = {VARIABLES[name]: str(chosen[name]) for name in TOOLS}
        in_config = self.folder_of_tools(self.root / "from config")
        for value in ("auto", "system", "jzr", str(in_config["ffmpeg"]), str(self.root / "gone")):
            self.set_tool("ffmpeg", value)
            for case in self.combinations():
                with case:
                    for name in TOOLS:
                        with self.subTest(value=value):
                            tool = self.locate(name, **variables)
                            self.assert_found(tool, chosen[name], "environment")

    def test_one_variable_leaves_the_other_tool_to_the_setting(self) -> None:
        chosen = make_program(self.root / "from variables", "ffmpeg")
        self.jzr_ffmpeg_copy()
        system = self.system_ffmpeg()
        self.set_tool("ffmpeg", "system")
        variable = {"JZR_FFMPEG": str(chosen)}
        self.assert_found(self.locate("ffmpeg", **variable), chosen, "environment")
        self.assert_found(self.locate("ffprobe", **variable), system["ffprobe"], "PATH")

    def test_an_empty_variable_leaves_the_setting_in_charge(self) -> None:
        self.jzr_ffmpeg_copy()
        system = self.system_ffmpeg()
        self.set_tool("ffmpeg", "system")
        tool = self.locate("ffmpeg", JZR_FFMPEG="")
        self.assert_found(tool, system["ffmpeg"], "PATH")


class FfmpegCommandTests(ChoiceCase):
    """What a command does with the lookup, and what `ffmpeg install` and `status` say."""

    def setUp(self) -> None:
        super().setUp()
        source, newest = release()
        self.resolve = self.patch(f"{INSTALL}.resolve", return_value=newest)
        self.patch(f"{INSTALL}.pick_source", return_value=source)
        self.installer = self.patch(f"{INSTALL}.install", side_effect=self.drop_tools)
        self.patch(f"{INSTALL}.urlopen_fetch", side_effect=AssertionError("fetched"))
        self.patch("jzr_tools.core.ffmpeg.version", return_value="1.2.3")
        self.patch("jzr_tools.core.ffmpeg.probe", side_effect=media.MediaError("unreadable"))
        self.clip = self.root / "clip.mp4"
        self.clip.write_bytes(b"not really media")

    def patch(self, target: str, **kwargs: object):  # noqa: ANN201
        patcher = mock.patch(target, **kwargs)
        found = patcher.start()
        self.addCleanup(patcher.stop)
        return found

    def drop_tools(self, *args: object, **kwargs: object) -> None:
        self.jzr_ffmpeg_copy()

    def info(self, *, input: str | None = None):  # noqa: A002, ANN201
        with mock.patch(INTERACTIVE, return_value=True):
            return self.invoke(["video", "info", str(self.clip)], input=input)

    def test_system_without_one_is_an_error_without_an_offer(self) -> None:
        self.set_tool("ffmpeg", "system")
        self.jzr_ffmpeg_copy()
        result = self.info(input="y\n")
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("tools.ffmpeg", err(result))
        self.assertNotIn("Download", result.output)
        self.resolve.assert_not_called()
        self.installer.assert_not_called()

    def test_jzr_without_a_copy_offers_it_although_path_has_one(self) -> None:
        self.set_tool("ffmpeg", "jzr")
        self.system_ffmpeg()
        before = self.config_text()
        result = self.info(input="n\n")
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("Download ffmpeg 9.0 (81.0 MB)", err(result))
        self.assertIn("jzr ffmpeg install", err(result))
        self.installer.assert_not_called()
        self.assertEqual(self.config_text(), before)

    def test_jzr_yes_installs_the_copy_and_goes_on(self) -> None:
        self.set_tool("ffmpeg", "jzr")
        self.system_ffmpeg()
        result = self.info(input="y\n")
        self.installer.assert_called_once()
        self.assertIn("unreadable", err(result), describe(result))  # the probe ran

    def install(self):  # noqa: ANN201
        result = self.invoke(["ffmpeg", "install", "--yes"])
        self.assertEqual(result.exit_code, 0, describe(result))
        self.installer.assert_called_once()
        self.assertIn("installed ffmpeg 9.0", result.stdout)
        return result

    def test_install_says_nothing_about_settings_that_use_the_copy(self) -> None:
        for value in (None, "auto", "jzr"):
            with self.subTest(value=value):
                if value is not None:
                    self.set_tool("ffmpeg", value)
                self.installer.reset_mock()
                result = self.install()
                self.assertNotIn("tools.ffmpeg", result.output)

    def test_install_says_when_a_setting_keeps_the_copy_unused(self) -> None:
        mine = self.folder_of_tools(self.root / "mine")
        self.system_ffmpeg()
        for value in ("system", str(mine["ffmpeg"])):
            with self.subTest(value=value):
                self.set_tool("ffmpeg", value)
                before = self.config_text()
                self.installer.reset_mock()
                result = self.install()
                self.assertIn("tools.ffmpeg", result.output)
                self.assertIn("jzr config ", result.output)
                self.assertEqual(self.config_text(), before)

    def status(self, **variables: str):  # noqa: ANN201
        result = self.invoke(["ffmpeg", "status"], **variables)
        self.assertEqual(result.exit_code, 0, describe(result))
        return result

    def setting_line(self, value: object) -> str:
        return os.path.normcase(f"setting: tools.ffmpeg = {value} ({self.config_file})")

    def test_status_has_no_extra_lines_with_one_copy_and_no_setting(self) -> None:
        self.system_ffmpeg()
        self.assertEqual(extras(self.status()), [])
        self.jzr_ffmpeg_copy()
        for found in self.system.iterdir():
            found.unlink()
        self.assertEqual(extras(self.status()), [])

    def test_status_names_the_unused_one_on_path(self) -> None:
        self.jzr_ffmpeg_copy()
        system = self.system_ffmpeg()
        lines = extras(self.status())
        self.assertIn(*normal(f"also on PATH: {system['ffmpeg']} (not used)"), lines)
        self.assertEqual([line for line in lines if line.startswith("setting:")], [])

    def test_status_does_not_call_jzrs_own_folder_a_second_copy(self) -> None:
        own = self.jzr_ffmpeg_copy()
        result = self.status(PATH=str(own["ffmpeg"].parent))
        self.assertIn("from jzr", result.stdout)
        self.assertEqual(extras(result), [])

    def test_status_names_the_setting_that_decided(self) -> None:
        self.jzr_ffmpeg_copy()
        system = self.system_ffmpeg()
        mine = self.folder_of_tools(self.root / "mine")
        (unused,) = normal(f"also on PATH: {system['ffmpeg']} (not used)")

        self.set_tool("ffmpeg", "system")
        result = self.status()
        self.assertIn(self.setting_line("system"), extras(result))
        self.assertNotIn(unused, extras(result))  # it is the one in use
        self.assertIn(
            *normal(f"ffmpeg: {system['ffmpeg']} (1.2.3, from PATH)"),
            normal(*result.stdout.splitlines()),
        )

        self.set_tool("ffmpeg", "jzr")
        lines = extras(self.status())
        self.assertIn(self.setting_line("jzr"), lines)
        self.assertIn(unused, lines)

        self.set_tool("ffmpeg", mine["ffmpeg"])
        result = self.status()
        self.assertIn(self.setting_line(mine["ffmpeg"]), extras(result))
        self.assertIn(unused, extras(result))
        self.assertIn(
            *normal(f"ffmpeg: {mine['ffmpeg']} (1.2.3, from config)"),
            normal(*result.stdout.splitlines()),
        )

    def test_status_names_no_setting_when_a_variable_decided(self) -> None:
        mine = self.folder_of_tools(self.root / "mine")
        self.set_tool("ffmpeg", "system")
        result = self.status(JZR_FFMPEG=str(mine["ffmpeg"]), JZR_FFPROBE=str(mine["ffprobe"]))
        self.assertIn("from environment", result.stdout)
        self.assertNotIn("setting:", result.stdout)

    def test_status_names_the_setting_when_it_finds_nothing(self) -> None:
        self.set_tool("ffmpeg", "system")
        self.jzr_ffmpeg_copy()
        result = self.status()
        self.assertIn("ffmpeg: not found", result.stdout.splitlines())
        self.assertIn(self.setting_line("system"), extras(result))
        self.assertIn("tools.ffmpeg", err(result))


# --- yt-dlp ------------------------------------------------------------------------


class YtDlpChoiceTests(ChoiceCase):
    def combinations(self):  # noqa: ANN201
        @contextlib.contextmanager
        def arranged(has_copy: bool, on_path: bool):  # noqa: ANN202
            with self.subTest(jzr_copy=has_copy, on_path=on_path):
                shutil.rmtree(self.data / "yt-dlp", ignore_errors=True)
                for found in self.system.iterdir():
                    found.unlink()
                own = self.jzr_ytdlp_copy() if has_copy else None
                system = make_path_ytdlp(self.system) if on_path else None
                yield own, system

        return [arranged(*pair) for pair in PAIRS]

    def locate(self, **variables: str):  # noqa: ANN201
        with self.env(**variables):
            return ytdlp.locate()

    def assert_offer(self) -> None:
        with self.assertRaises(ytdlp.YtDlpNotFoundError):
            self.locate()

    def assert_refused(self, *needles: str) -> None:
        with self.assertRaises(ytdlp.YtDlpError) as caught:
            self.locate()
        for needle in needles:
            self.assertIn(needle, str(caught.exception))

    def check_auto(self) -> None:
        for case in self.combinations():
            with case as (own, system):
                if own:
                    self.assert_found(self.locate(), own, "jzr")
                elif system:
                    self.assert_found(self.locate(), system, "PATH")
                else:
                    self.assert_offer()

    def test_without_a_file_the_order_is_as_before(self) -> None:
        self.check_auto()

    def test_auto_is_the_same_as_no_file(self) -> None:
        self.set_tool("yt-dlp", "auto")
        self.check_auto()

    def test_a_value_that_does_not_fit_counts_as_auto(self) -> None:
        self.set_tool("yt-dlp", "newest")
        self.check_auto()

    def test_system_takes_only_the_one_on_path_and_never_offers(self) -> None:
        self.set_tool("yt-dlp", "system")
        for case in self.combinations():
            with case as (_, system):
                if system:
                    self.assert_found(self.locate(), system, "PATH")
                else:
                    self.assert_refused("tools.yt-dlp")

    def test_jzr_takes_only_its_own_copy_and_offers_it(self) -> None:
        self.set_tool("yt-dlp", "jzr")
        for case in self.combinations():
            with case as (own, _):
                if own:
                    self.assert_found(self.locate(), own, "jzr")
                else:
                    self.assert_offer()

    def test_a_path_is_taken_whatever_else_there_is(self) -> None:
        mine = make_path_ytdlp(self.root / "mine")
        self.set_tool("yt-dlp", mine)
        for case in self.combinations():
            with case:
                tool = self.locate()
                self.assert_found(tool, mine, "config")
                # A Python script is run with jzr's own Python.
                self.assertEqual(len(tool.command), 2)
                self.assertTrue(same_path(tool.command[1], mine))

    def test_a_path_from_home_is_expanded(self) -> None:
        mine = make_path_ytdlp(self.home / "tools")
        self.set_tool("yt-dlp", f"~/tools/{mine.name}")
        self.assert_found(self.locate(), mine, "config")

    def test_a_path_that_is_no_file_names_the_setting_and_the_path(self) -> None:
        folder = self.root / "a folder"
        folder.mkdir()
        for chosen in (self.root / "gone" / "yt-dlp-here", folder):
            self.set_tool("yt-dlp", chosen)
            for case in self.combinations():
                with case:
                    self.assert_refused("tools.yt-dlp", str(chosen))

    def test_the_variable_wins_over_every_setting(self) -> None:
        chosen = make_path_ytdlp(self.root / "from variable")
        in_config = make_path_ytdlp(self.root / "from config")
        for value in ("auto", "system", "jzr", str(in_config), str(self.root / "gone")):
            self.set_tool("yt-dlp", value)
            for case in self.combinations():
                with case:
                    with self.subTest(value=value):
                        tool = self.locate(JZR_YTDLP=str(chosen))
                        self.assert_found(tool, chosen, "JZR_YTDLP")


class YtDlpCommandTests(ChoiceCase):
    """`jzr download`, `transcript`, `ytdlp install` and `status` with the settings."""

    def setUp(self) -> None:
        super().setUp()
        self.log = self.root / "ytdlp.log"
        self.out = self.root / "out"
        self.ffmpeg = make_fake_tool(self.root, "ffmpeg")
        self.ffprobe = make_fake_tool(self.root, "ffprobe")
        asset = ytdlp_install.pick_asset("Linux", "x86_64", "glibc")
        archive = ffmpeg_install.Archive(
            f"https://example.test/{asset.name}", asset.name, "a" * 64, 23_600_000
        )
        self.newest = ytdlp_install.Release("2026.12.05", archive)

    def environment(self, **extra: str | None) -> dict[str, str]:
        base = {
            "JZR_FFMPEG": self.ffmpeg,
            "JZR_FFPROBE": self.ffprobe,
            "FAKE_YTDLP_LOG": str(self.log),
        }
        return super().environment(**{**base, **extra})

    def download(self, *args: str, **extra: str | None):  # noqa: ANN201
        return self.invoke(
            ["download", URL, "--outdir", str(self.out), "--overwrite", *args], **extra
        )

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def updates(self) -> int:
        return sum(call == ["-U"] for call in self.calls())

    def due(self) -> str:
        then = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)
        return then.isoformat()

    def test_system_without_one_is_an_error_without_an_offer(self) -> None:
        self.set_tool("yt-dlp", "system")
        self.jzr_ytdlp_copy()
        with (
            mock.patch(INTERACTIVE, return_value=True),
            mock.patch(f"{YTDLP_INSTALL}.resolve") as resolve,
            mock.patch(f"{YTDLP_INSTALL}.install") as install,
        ):
            result = self.invoke(["download", URL, "--outdir", str(self.out)], input="y\n")
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("tools.yt-dlp", err(result))
        self.assertNotIn("Download yt-dlp", result.output)
        resolve.assert_not_called()
        install.assert_not_called()
        self.assertEqual(self.calls(), [])

    def test_jzr_without_a_copy_offers_it_although_path_has_one(self) -> None:
        self.set_tool("yt-dlp", "jzr")
        make_path_ytdlp(self.system)
        before = self.config_text()
        with (
            mock.patch(INTERACTIVE, return_value=True),
            mock.patch(f"{YTDLP_INSTALL}.resolve", return_value=self.newest),
            mock.patch(f"{YTDLP_INSTALL}.install") as install,
        ):
            result = self.invoke(["download", URL, "--outdir", str(self.out)], input="n\n")
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("Download yt-dlp 2026.12.05 (23.6 MB)", err(result))
        self.assertIn("jzr ytdlp install", err(result))
        install.assert_not_called()
        self.assertEqual(self.calls(), [])  # the one on PATH is not started
        self.assertEqual(self.config_text(), before)

    def test_a_yt_dlp_given_by_path_is_used_and_never_updated(self) -> None:
        mine = make_path_ytdlp(self.root / "mine")
        self.jzr_ytdlp_copy(checked=self.due())
        self.set_tool("yt-dlp", mine)
        with mock.patch(f"{YTDLP_INSTALL}.resolve", side_effect=AssertionError("looked up")):
            result = self.download(FAKE_YTDLP_NEWER="2026.12.30")
        self.assertEqual(result.exit_code, 0, describe(result))
        self.assertEqual(self.updates(), 0)
        self.assertTrue(any(URL in call for call in self.calls()), self.calls())

    def test_the_updates_setting_leaves_the_one_on_path_alone(self) -> None:
        make_path_ytdlp(self.system, "2026.08.19")
        for command in (["download", URL, "--outdir", str(self.out)], ["transcript", URL]):
            for text, expected in (
                ("[updates]\nyt-dlp = false\n", 0),
                ("[updates]\nyt-dlp = true\n", 1),
            ):
                with self.subTest(command=command[0], text=text):
                    self.log.unlink(missing_ok=True)
                    (self.data / "yt-dlp-update.json").unlink(missing_ok=True)
                    self.write_config(text)
                    self.invoke(command, FAKE_YTDLP_SCENARIO="unavailable")
                    self.assertTrue(self.calls(), "the stand-in was not run")
                    self.assertEqual(self.updates(), expected)

    def test_the_updates_setting_leaves_jzrs_copy_alone(self) -> None:
        self.write_config("[updates]\nyt-dlp = false\n")
        self.jzr_ytdlp_copy(checked=self.due())
        with mock.patch(f"{YTDLP_INSTALL}.resolve") as resolve:
            result = self.download()
        self.assertEqual(result.exit_code, 0, describe(result))
        resolve.assert_not_called()

    def test_without_the_setting_jzrs_copy_is_looked_up_when_due(self) -> None:
        self.jzr_ytdlp_copy(checked=self.due())
        same = ytdlp_install.Release("2026.11.23", self.newest.archive)
        with mock.patch(f"{YTDLP_INSTALL}.resolve", return_value=same) as resolve:
            result = self.download()
        self.assertEqual(result.exit_code, 0, describe(result))
        resolve.assert_called_once()

    def install(self):  # noqa: ANN201
        with (
            mock.patch(f"{YTDLP_INSTALL}.resolve", return_value=self.newest),
            mock.patch(
                f"{YTDLP_INSTALL}.install",
                side_effect=lambda *args, **kwargs: self.jzr_ytdlp_copy(),
            ) as install,
        ):
            result = self.invoke(["ytdlp", "install", "--yes"])
        self.assertEqual(result.exit_code, 0, describe(result))
        install.assert_called_once()
        self.assertIn("installed yt-dlp 2026.12.05", result.stdout)
        (self.data / "yt-dlp" / "jzr-install.json").unlink()
        return result

    def test_install_says_nothing_about_settings_that_use_the_copy(self) -> None:
        for value in (None, "auto", "jzr"):
            with self.subTest(value=value):
                if value is not None:
                    self.set_tool("yt-dlp", value)
                self.assertNotIn("tools.yt-dlp", self.install().output)

    def test_install_says_when_a_setting_keeps_the_copy_unused(self) -> None:
        mine = make_path_ytdlp(self.root / "mine")
        for value in ("system", str(mine)):
            with self.subTest(value=value):
                self.set_tool("yt-dlp", value)
                before = self.config_text()
                result = self.install()
                self.assertIn("tools.yt-dlp", result.output)
                self.assertIn("jzr config ", result.output)
                self.assertEqual(self.config_text(), before)

    def status(self):  # noqa: ANN201
        with mock.patch.object(ytdlp, "version", return_value="2026.11.23"):
            return self.invoke(["ytdlp", "status"])

    def test_status_has_no_extra_lines_with_one_copy_and_no_setting(self) -> None:
        program = make_path_ytdlp(self.system)
        self.assertEqual(extras(self.status()), [])
        program.unlink()
        self.jzr_ytdlp_copy()
        self.assertEqual(extras(self.status()), [])

    def test_status_names_the_unused_one_and_the_setting(self) -> None:
        program = make_path_ytdlp(self.system)
        own = self.jzr_ytdlp_copy()
        mine = make_path_ytdlp(self.root / "mine")
        (unused,) = normal(f"also on PATH: {program} (not used)")

        def lines() -> list[str]:
            result = self.status()
            self.assertEqual(result.exit_code, 0, describe(result))
            return extras(result)

        def setting(value: object) -> str:
            return os.path.normcase(f"setting: tools.yt-dlp = {value} ({self.config_file})")

        self.assertEqual(lines(), [unused])

        self.set_tool("yt-dlp", "system")
        self.assertEqual(lines(), [setting("system")])

        self.set_tool("yt-dlp", "jzr")
        self.assertCountEqual(lines(), [setting("jzr"), unused])

        self.set_tool("yt-dlp", mine)
        self.assertCountEqual(lines(), [setting(mine), unused])
        self.assertTrue(own.is_file())

    def test_status_with_system_and_nothing_on_path_says_why(self) -> None:
        self.set_tool("yt-dlp", "system")
        self.jzr_ytdlp_copy()
        result = self.status()
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("yt-dlp: not found", result.stdout.splitlines())
        self.assertIn(
            f"setting: tools.yt-dlp = system ({self.config_file})", result.stdout.splitlines()
        )
        self.assertIn("tools.yt-dlp", err(result))


# --- LibreOffice -------------------------------------------------------------------


class SofficeChoiceTests(ChoiceCase):
    def setUp(self) -> None:
        super().setUp()
        # The usual folders of the machine running the tests are never searched.
        self.usual: list[Path] = []
        patcher = mock.patch.object(soffice, "known_paths", side_effect=lambda *a: self.usual)
        patcher.start()
        self.addCleanup(patcher.stop)

    def locate(self, **variables: str):  # noqa: ANN201
        with self.env(**variables):
            return soffice.locate()

    def combinations(self):  # noqa: ANN201
        usual = make_program(self.root / "usual", "soffice")

        @contextlib.contextmanager
        def arranged(on_path: bool, installed: bool):  # noqa: ANN202
            with self.subTest(on_path=on_path, usual_folder=installed):
                for found in self.system.iterdir():
                    found.unlink()
                system = make_program(self.system, "soffice") if on_path else None
                self.usual = [usual] if installed else []
                yield system, usual if installed else None

        return [arranged(*pair) for pair in PAIRS]

    def check_auto(self) -> None:
        for case in self.combinations():
            with case as (system, usual):
                if system:
                    self.assert_found(self.locate(), system, "PATH")
                elif usual:
                    self.assert_found(self.locate(), usual, "installed")
                else:
                    with self.assertRaises(soffice.NotFoundError):
                        self.locate()

    def test_without_a_file_the_order_is_as_before(self) -> None:
        self.check_auto()

    def test_auto_is_the_same_as_no_file(self) -> None:
        self.set_tool("libreoffice", "auto")
        self.check_auto()

    def test_system_and_jzr_are_not_choices_here_and_count_as_auto(self) -> None:
        for value in ("system", "jzr"):
            self.set_tool("libreoffice", value)
            self.check_auto()

    def test_a_path_is_taken_whatever_else_there_is(self) -> None:
        mine = make_program(self.root / "mine", "soffice")
        self.set_tool("libreoffice", mine)
        for case in self.combinations():
            with case:
                tool = self.locate()
                self.assert_found(tool, mine, "config")
                self.assertEqual(len(tool.command), 1)

    def test_a_path_from_home_is_expanded(self) -> None:
        mine = make_program(self.home / "office", "soffice")
        self.set_tool("libreoffice", f"~/office/{mine.name}")
        self.assert_found(self.locate(), mine, "config")

    def test_a_path_that_is_no_file_names_the_setting_and_the_path(self) -> None:
        folder = self.root / "a folder"
        folder.mkdir()
        for chosen in (self.root / "gone" / "soffice-here", folder):
            self.set_tool("libreoffice", chosen)
            for case in self.combinations():
                with case:
                    with self.assertRaises(soffice.SofficeError) as caught:
                        self.locate()
                    self.assertIn("tools.libreoffice", str(caught.exception))
                    self.assertIn(str(chosen), str(caught.exception))

    def test_the_variable_wins_over_the_setting(self) -> None:
        chosen = make_program(self.root / "from variable", "soffice")
        for value in ("auto", str(make_program(self.root / "mine", "soffice")), "/gone/soffice"):
            self.set_tool("libreoffice", value)
            for case in self.combinations():
                with case:
                    with self.subTest(value=value):
                        tool = self.locate(JZR_SOFFICE=str(chosen))
                        self.assert_found(tool, chosen, "environment")

    def test_doc_convert_uses_the_program_of_the_setting(self) -> None:
        fake = Path(__file__).with_name("fake_soffice.py")
        self.set_tool("libreoffice", fake)
        missing = self.root / "report.docx"
        result = self.invoke(["doc", "convert", str(missing), "--to", "pdf", "--dry-run"])
        self.assertIn(f"LibreOffice: {fake}", result.output, describe(result))

    def test_doc_convert_says_when_the_setting_points_nowhere(self) -> None:
        chosen = self.root / "gone" / "soffice"
        self.set_tool("libreoffice", chosen)
        make_program(self.system, "soffice")
        result = self.invoke(["doc", "convert", "report.docx", "--to", "pdf", "--dry-run"])
        self.assertEqual(result.exit_code, 1, describe(result))
        self.assertIn("tools.libreoffice", err(result))
        self.assertIn(str(chosen), err(result))


# --- the other settings ------------------------------------------------------------


class UpdateCheckSettingTests(ConfigCase):
    def allowed(self, **variables: str) -> bool:
        environ = self.environment(**variables)
        with mock.patch.dict(os.environ, environ, clear=True):
            return should_check(environ, True, ["image", "info"])

    def test_the_setting_turns_the_check_off(self) -> None:
        self.assertTrue(self.allowed())
        self.write_config("[updates]\ncheck = true\n")
        self.assertTrue(self.allowed())
        self.write_config("[updates]\ncheck = false\n")
        self.assertFalse(self.allowed())

    def test_a_variable_that_is_set_wins_both_ways(self) -> None:
        self.write_config("[updates]\ncheck = false\n")
        self.assertTrue(self.allowed(JZR_NO_UPDATE_CHECK="0"))
        self.assertFalse(self.allowed(JZR_NO_UPDATE_CHECK=""))
        self.write_config("[updates]\ncheck = true\n")
        self.assertFalse(self.allowed(JZR_NO_UPDATE_CHECK="1"))

    def test_the_cheap_checks_come_first(self) -> None:
        self.write_config("[updates]\ncheck = false\n")
        self.assertFalse(self.allowed())  # the file is what says no here
        config = config_module()
        with (
            mock.patch.object(config, "get", side_effect=AssertionError("read the file")),
            mock.patch.object(config, "load", side_effect=AssertionError("read the file")),
        ):
            self.assertFalse(should_check({}, False, []))
            self.assertFalse(should_check({"CI": "true"}, True, []))
            self.assertFalse(should_check({}, True, ["update"]))


class PlainSettingTests(ConfigCase):
    def detect(self, env: dict[str, str] | None = None, **kwargs: object):  # noqa: ANN201
        return detect(env={"JZR_CONFIG_DIR": str(self.config_dir), **(env or {})}, **kwargs)

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"JZR_CONFIG_DIR": str(self.config_dir)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_setting_turns_styling_off(self) -> None:
        self.assertTrue(self.detect(out=True).styled)
        self.write_config("[output]\nplain = true\n")
        for kwargs in (
            {"out": True},
            {"env": {"FORCE_COLOR": "1"}},
            {"err": True, "use_err": True},
            {"out": True, "env": {"JZR_PLAIN": ""}},
        ):
            with self.subTest(kwargs=kwargs):
                found = self.detect(**kwargs)
                self.assertEqual((found.styled, found.color, found.width), (False, False, None))

    def test_jzr_plain_wins_both_ways(self) -> None:
        self.write_config("[output]\nplain = true\n")
        self.assertFalse(self.detect(out=True).styled)
        self.assertTrue(self.detect(out=True, env={"JZR_PLAIN": "0"}).styled)
        self.write_config("[output]\nplain = false\n")
        self.assertTrue(self.detect(out=True).styled)
        self.assertFalse(self.detect(out=True, env={"JZR_PLAIN": "1"}).styled)

    def test_a_pipe_does_not_read_the_file(self) -> None:
        config = config_module()
        with (
            mock.patch.object(config, "get", return_value=False) as get,
            mock.patch.object(config, "load", wraps=config.load) as load,
        ):
            self.assertFalse(self.detect(out=False).styled)
        get.assert_not_called()
        load.assert_not_called()


if __name__ == "__main__":
    unittest.main()
