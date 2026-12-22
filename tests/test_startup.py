"""Acceptance tests for the lazy-loading, Typer-free CLI startup refactor."""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from unittest import mock
import tomllib
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_PATH = PROJECT_ROOT / "src"

LAZY_NAMES = {
    "image",
    "text",
    "port",
    "killport",
    "host",
    "bind",
    "video",
    "audio",
    "ffmpeg",
    "completion",
    "file",
    "uuid",
    "password",
    "random",
    "hash",
    "timestamp",
    "data",
    "jwt",
    "env",
    "agent",
    "pdf",
    "doc",
    "download",
    "transcript",
    "ytdlp",
    "update",
    "config",
}
BOX_CHARS = ("╭", "│", "╰", "─")

_RUNNER = """
import json, sys
from jzr_tools.cli import app
code = 0
try:
    app({args!r}, prog_name="jzr")
except SystemExit as exit_:
    code = exit_.code
print("\\n@@EXIT@@" + str(code))
print("@@MODULES@@" + ",".join(sorted(sys.modules)))
"""


# Unknown command names consult the bindings file, so no test may see the real one.
_CONFIG_DIR = tempfile.TemporaryDirectory(prefix="jzr-startup-config-")


def _env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC_PATH)
    env["JZR_CONFIG_DIR"] = _CONFIG_DIR.name
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class Observed:
    def __init__(self, args: list[str]) -> None:
        proc = subprocess.run(
            [sys.executable, "-c", _RUNNER.format(args=args)],
            cwd=PROJECT_ROOT,
            env=_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.stderr = proc.stderr
        self.returncode = proc.returncode
        self.exit_code: str | None = None
        self.modules: set[str] = set()
        out_lines = []
        for line in proc.stdout.splitlines():
            if line.startswith("@@EXIT@@"):
                self.exit_code = line[len("@@EXIT@@") :]
            elif line.startswith("@@MODULES@@"):
                self.modules = set(filter(None, line[len("@@MODULES@@") :].split(",")))
            else:
                out_lines.append(line)
        self.stdout = "\n".join(out_lines)

    def loaded(self, name: str) -> bool:
        return name in self.modules

    def describe(self) -> str:
        return (
            f"exit={self.exit_code} rc={self.returncode}\nstdout={self.stdout!r}\n"
            f"stderr={self.stderr[-500:]!r}"
        )


class _ObservedTestCase(unittest.TestCase):
    def run_cli(self, *args: str) -> Observed:
        return Observed(list(args))

    def assert_ok(self, obs: Observed) -> None:
        self.assertEqual(obs.exit_code, "0", obs.describe())

    def assert_not_loaded(self, obs: Observed, names: list[str]) -> None:
        for name in names:
            self.assertFalse(obs.loaded(name), f"{name} was imported\n{obs.describe()}")

    def assert_no_prefix_loaded(self, obs: Observed, prefixes: list[str]) -> None:
        bad = sorted(m for m in obs.modules if any(m.startswith(p) for p in prefixes))
        self.assertEqual(bad, [], f"unexpected modules loaded: {bad}")


class NoTyperTests(unittest.TestCase):
    def test_package_import_pulls_in_neither_typer_nor_rich(self) -> None:
        # _mcp_server needs the optional mcp package.
        code = (
            "import importlib, json, pkgutil, sys\n"
            "import jzr_tools\n"
            "for m in pkgutil.walk_packages(jzr_tools.__path__, 'jzr_tools.'):\n"
            "    if m.name.endswith(('__main__', '._mcp_server')):\n"
            "        continue\n"
            "    importlib.import_module(m.name)\n"
            "print('@@MODULES@@' + ','.join(sorted(sys.modules)))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            env=_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("@@MODULES@@"))
        modules = set(line[len("@@MODULES@@") :].split(","))
        for banned in ("typer", "rich"):
            offenders = sorted(m for m in modules if m == banned or m.startswith(banned + "."))
            self.assertEqual(offenders, [], f"{banned} imported: {offenders[:5]}")

    def test_pyproject_dependencies_drop_typer_and_keep_click_and_psutil(self) -> None:
        data = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        deps = data["project"]["dependencies"]

        def name_of(spec: str) -> str:
            for i, ch in enumerate(spec):
                if ch in "<>=!~[ ;(":
                    return spec[:i].strip().lower()
            return spec.strip().lower()

        names = [name_of(d) for d in deps]
        self.assertNotIn("typer", names)
        self.assertIn("click", names)
        self.assertIn("psutil", names)
        self.assertIn("questionary", names)
        self.assertIn("tzdata", names)

    def test_app_is_a_click_group(self) -> None:
        import click

        sys.path.insert(0, str(SRC_PATH))
        try:
            cli = importlib.import_module("jzr_tools.cli")
        finally:
            sys.path.remove(str(SRC_PATH))
        self.assertIsInstance(cli.app, click.Group)


class RootCallsAreLightTests(_ObservedTestCase):
    def _check(self, *args: str) -> None:
        obs = self.run_cli(*args)
        self.assert_ok(obs)
        self.assert_not_loaded(obs, ["psutil", "typer", "rich"])
        self.assert_no_prefix_loaded(obs, ["jzr_tools.commands.", "jzr_tools.core."])

    def test_dash_dash_version_loads_nothing_command_specific(self) -> None:
        self._check("--version")

    def test_dash_dash_help_loads_nothing_command_specific(self) -> None:
        self._check("--help")

    def test_version_command_loads_nothing_command_specific(self) -> None:
        self._check("version")


class CommandLoadsOnlyItsOwnTests(_ObservedTestCase):
    def test_text_slug_does_not_load_network_or_image_code(self) -> None:
        obs = self.run_cli("text", "slug", "Hello World")
        self.assert_ok(obs)
        self.assertIn("hello-world", obs.stdout)
        self.assert_not_loaded(
            obs,
            [
                "psutil",
                "typer",
                "rich",
                "jzr_tools.commands.network",
                "jzr_tools.commands.image",
                "jzr_tools.core.network",
                "jzr_tools.core.images",
                "jzr_tools.core.windows_network",
                "jzr_tools.commands.host",
                "jzr_tools.core.host",
            ],
        )

    def test_image_formats_does_not_load_network_or_text(self) -> None:
        obs = self.run_cli("image", "formats")
        self.assert_ok(obs)
        self.assert_not_loaded(
            obs,
            [
                "psutil",
                "jzr_tools.commands.network",
                "jzr_tools.commands.text",
                "jzr_tools.commands.host",
                "jzr_tools.core.host",
            ],
        )

    def test_image_info_help_loads_neither_pillow_nor_the_info_reader(self) -> None:
        obs = self.run_cli("image", "info", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        self.assert_not_loaded(obs, ["PIL", "pillow_heif", "jzr_tools.core.image_info"])

    def test_image_resize_help_loads_neither_pillow_nor_pillow_heif(self) -> None:
        obs = self.run_cli("image", "resize", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        self.assertIn("--max-side", obs.stdout)
        self.assert_not_loaded(obs, ["PIL", "pillow_heif"])

    def test_image_group_help_lists_info_and_the_new_group_text(self) -> None:
        obs = self.run_cli("image", "-h")
        self.assert_ok(obs)
        self.assertIn("Convert, compress, resize and inspect images.", " ".join(obs.stdout.split()))
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("info", listed)
        self.assert_not_loaded(obs, ["PIL", "pillow_heif", "jzr_tools.core.image_info"])

    def test_root_help_lists_image_with_the_new_group_text(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(
            obs.stdout, r"(?m)^  image\s+Convert, compress, resize and inspect images\."
        )

    def test_host_status_json_does_not_load_image_or_text_code(self) -> None:
        obs = self.run_cli("host", "status", "--json")
        self.assert_ok(obs)
        self.assert_not_loaded(
            obs,
            [
                "jzr_tools.commands.image",
                "jzr_tools.core.images",
                "jzr_tools.commands.text",
            ],
        )

    def test_host_help_flags_exit_zero_and_print_usage(self) -> None:
        for args in (["host", "-h"], ["host", "status", "-h"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)

    def test_killport_help_does_not_load_image_code(self) -> None:
        obs = self.run_cli("killport", "--help")
        self.assert_ok(obs)
        self.assert_not_loaded(obs, ["jzr_tools.commands.image", "jzr_tools.core.images"])

    def test_port_help_does_not_load_image_code(self) -> None:
        obs = self.run_cli("port", "-h")
        self.assert_ok(obs)
        self.assert_not_loaded(obs, ["jzr_tools.commands.image", "jzr_tools.core.images"])


HOST_ONLY_MODULES = [
    "jzr_tools.core.cleanup",
    "jzr_tools.core.procs",
    "jzr_tools.commands.host_clean",
    "jzr_tools.commands.host_procs",
    "jzr_tools.prompts",
    "questionary",
    "prompt_toolkit",
]
PROMPT_MODULES = ["questionary", "prompt_toolkit"]


class HostSubcommandTests(_ObservedTestCase):
    def test_host_help_lists_status_clean_and_procs(self) -> None:
        obs = self.run_cli("host", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertEqual(sorted(listed), ["clean", "procs", "status"])

    def test_host_help_loads_no_subcommand_module(self) -> None:
        obs = self.run_cli("host", "-h")
        self.assert_ok(obs)
        self.assert_not_loaded(obs, HOST_ONLY_MODULES)

    def test_host_status_json_loads_none_of_the_clean_or_procs_code(self) -> None:
        obs = self.run_cli("host", "status", "--json")
        self.assert_ok(obs)
        self.assert_not_loaded(obs, HOST_ONLY_MODULES)

    def test_host_clean_help_exits_zero_without_prompt_libraries(self) -> None:
        obs = self.run_cli("host", "clean", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        self.assert_not_loaded(obs, PROMPT_MODULES)

    def test_host_clean_json_prints_a_document_without_prompt_libraries(self) -> None:
        obs = self.run_cli("host", "clean", "--json")
        self.assert_ok(obs)
        document = json.loads(obs.stdout)
        self.assertEqual(set(document), {"items", "total_bytes", "selected_bytes"})
        self.assert_not_loaded(obs, PROMPT_MODULES)

    def test_host_clean_dry_run_loads_no_prompt_libraries(self) -> None:
        obs = self.run_cli("host", "clean", "--dry-run")
        self.assert_ok(obs)
        self.assertTrue(
            "Dry run: nothing was removed." in obs.stdout or "Nothing to clean." in obs.stdout,
            obs.describe(),
        )
        self.assert_not_loaded(obs, PROMPT_MODULES)

    def test_host_clean_without_a_terminal_is_a_usage_error_before_prompting(self) -> None:
        obs = self.run_cli("host", "clean")
        self.assertEqual(obs.exit_code, "2", obs.describe())
        self.assert_not_loaded(obs, PROMPT_MODULES)


class RegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import click

        sys.path.insert(0, str(SRC_PATH))
        try:
            cls.cli = importlib.import_module("jzr_tools.cli")
        finally:
            sys.path.remove(str(SRC_PATH))
        cls.click = click
        cls.app = cls.cli.app

    def _lazy(self) -> dict:
        lazy = getattr(self.app, "lazy_commands", None)
        self.assertIsInstance(lazy, dict, "app.lazy_commands must be a dict")
        return lazy

    def test_lazy_commands_keys_are_exactly_the_registered_commands(self) -> None:
        self.assertEqual(set(self._lazy()), LAZY_NAMES)

    def test_lazy_commands_values_are_import_path_and_help_tuples(self) -> None:
        for name, value in self._lazy().items():
            with self.subTest(name=name):
                self.assertIsInstance(value, tuple)
                self.assertEqual(len(value), 2)
                import_path, help_text = value
                self.assertIsInstance(import_path, str)
                module_name, sep, attr = import_path.partition(":")
                self.assertEqual(sep, ":", import_path)
                self.assertTrue(module_name and attr, import_path)
                self.assertIsInstance(help_text, str)
                self.assertTrue(help_text.strip())

    def test_list_commands_has_lazy_commands_and_version(self) -> None:
        self._lazy()
        ctx = self.click.Context(self.app)
        listed = set(self.app.list_commands(ctx))
        self.assertTrue((LAZY_NAMES | {"version"}) <= listed, listed)

    def test_get_command_resolves_every_lazy_command_and_help_matches(self) -> None:
        ctx = self.click.Context(self.app)
        for name, (_path, help_text) in self._lazy().items():
            with self.subTest(name=name):
                command = self.app.get_command(ctx, name)
                self.assertIsInstance(command, self.click.Command)
                self.assertEqual(help_text, command.get_short_help_str(limit=300))

    def test_host_group_lazily_registers_clean_and_procs(self) -> None:
        ctx = self.click.Context(self.app)
        host = self.app.get_command(ctx, "host")
        lazy = getattr(host, "lazy_commands", None)
        self.assertIsInstance(lazy, dict, "host must be a LazyGroup")
        self.assertEqual(set(lazy), {"clean", "procs"})
        self.assertEqual(lazy["clean"][0].partition(":")[0], "jzr_tools.commands.host_clean")
        self.assertEqual(lazy["procs"][0].partition(":")[0], "jzr_tools.commands.host_procs")
        self.assertIn("status", host.commands)
        host_ctx = self.click.Context(host)
        for name, (_path, help_text) in lazy.items():
            with self.subTest(name=name):
                command = host.get_command(host_ctx, name)
                self.assertEqual(help_text, command.get_short_help_str(limit=300))

    def test_get_command_unknown_returns_none(self) -> None:
        ctx = self.click.Context(self.app)
        # An unknown name is looked up among the user's bindings; keep that
        # away from the real file.
        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.dict(os.environ, {"JZR_CONFIG_DIR": folder}),
        ):
            self.assertIsNone(self.app.get_command(ctx, "nope"))

    def test_ffmpeg_group_is_registered_with_the_groups_own_help(self) -> None:
        import_path, help_text = self._lazy()["ffmpeg"]
        self.assertEqual(help_text, "Install and check the ffmpeg jzr uses.")
        module_name, _, attribute = import_path.partition(":")
        self.assertTrue(module_name.startswith("jzr_tools.commands."), import_path)
        self.assertEqual(attribute, "app")
        command = self.app.get_command(self.click.Context(self.app), "ffmpeg")
        self.assertEqual(command.get_short_help_str(limit=300), help_text)

    def test_the_doc_group_is_registered_right_after_pdf_with_its_help(self) -> None:
        names = list(self._lazy())
        self.assertEqual(names.index("doc"), names.index("pdf") + 1)
        self.assertEqual(
            self._lazy()["doc"],
            ("jzr_tools.commands.doc:app", "Convert Word, PowerPoint and OpenDocument files."),
        )

    def test_transcript_is_registered_right_after_download_with_its_help(self) -> None:
        lazy = self._lazy()
        self.assertIn("transcript", lazy)
        names = list(lazy)
        self.assertEqual(names.index("transcript"), names.index("download") + 1)
        self.assertEqual(
            lazy["transcript"],
            (
                "jzr_tools.commands.transcript:transcript_command",
                "Print the words of a video from its captions (yt-dlp).",
            ),
        )

    def test_lazy_commands_point_at_the_new_modules(self) -> None:
        paths = {name: value[0] for name, value in self._lazy().items() if name != "ffmpeg"}
        self.assertEqual(
            paths,
            {
                "image": "jzr_tools.commands.image:app",
                "text": "jzr_tools.commands.text:app",
                "port": "jzr_tools.commands.network:app",
                "killport": "jzr_tools.commands.network:killport",
                "host": "jzr_tools.commands.host:app",
                "bind": "jzr_tools.commands.bind:app",
                "video": "jzr_tools.commands.video:app",
                "audio": "jzr_tools.commands.audio:app",
                "completion": "jzr_tools.commands.completion:app",
                "file": "jzr_tools.commands.file:app",
                "uuid": "jzr_tools.commands.generate:uuid_command",
                "password": "jzr_tools.commands.generate:password_command",
                "random": "jzr_tools.commands.generate:random_group",
                "hash": "jzr_tools.commands.hashing:hash_command",
                "timestamp": "jzr_tools.commands.timestamp:timestamp_command",
                "data": "jzr_tools.commands.data:app",
                "jwt": "jzr_tools.commands.jwt:jwt_command",
                "env": "jzr_tools.commands.env:app",
                "agent": "jzr_tools.commands.agent:app",
                "pdf": "jzr_tools.commands.pdf:app",
                "doc": "jzr_tools.commands.doc:app",
                "download": "jzr_tools.commands.download:download_command",
                "transcript": "jzr_tools.commands.transcript:transcript_command",
                "ytdlp": "jzr_tools.commands.ytdlp:app",
                "update": "jzr_tools.commands.selfupdate:update_command",
                "config": "jzr_tools.commands.config:app",
            },
        )


MEDIA_MODULES = [
    "jzr_tools.core.ffmpeg",
    "jzr_tools.core.ffmpeg_install",
    "jzr_tools.core.media",
    "jzr_tools.commands.video",
    "jzr_tools.commands.audio",
]
HEAVY_MODULES = ["PIL", "psutil", "questionary", "jzr_tools.core.images"]


class MediaStartupTests(_ObservedTestCase):
    def test_calls_that_are_not_video_or_audio_never_load_the_media_code(self) -> None:
        cases = [["--help"], ["--version"], ["image", "formats"], ["text", "slug", "Hello World"]]
        for args in cases:
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, MEDIA_MODULES)

    def test_root_help_lists_video_and_audio_with_their_help(self) -> None:
        obs = self.run_cli("-h")
        self.assert_ok(obs)
        self.assertRegex(obs.stdout, r"(?m)^  video\s+\S")
        self.assertRegex(obs.stdout, r"(?m)^  audio\s+\S")

    def test_group_help_and_formats_load_no_image_or_prompt_code(self) -> None:
        for group in ("video", "audio"):
            for args in ([group, "-h"], [group, "formats"]):
                with self.subTest(args=args):
                    obs = self.run_cli(*args)
                    self.assert_ok(obs)
                    self.assert_not_loaded(obs, HEAVY_MODULES)

    def test_audio_convert_and_pair_help_load_no_image_or_prompt_code(self) -> None:
        for args in (["audio", "convert", "-h"], ["audio", "wav2mp3", "-h"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)
                self.assert_not_loaded(obs, HEAVY_MODULES)

    def test_video_convert_and_pair_help_load_no_image_or_prompt_code(self) -> None:
        for args in (["video", "convert", "-h"], ["video", "mov2mp4", "-h"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)
                self.assert_not_loaded(obs, HEAVY_MODULES)

    def test_video_group_help_lists_convert(self) -> None:
        obs = self.run_cli("video", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("convert", listed)
        self.assert_not_loaded(obs, HEAVY_MODULES)

    def test_audio_group_help_lists_convert(self) -> None:
        obs = self.run_cli("audio", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("convert", listed)
        self.assert_not_loaded(obs, HEAVY_MODULES)

    def test_group_help_lists_info_and_formats(self) -> None:
        for group in ("video", "audio"):
            with self.subTest(group=group):
                obs = self.run_cli(group, "-h")
                self.assert_ok(obs)
                listed = re.findall(
                    r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE
                )
                self.assertIn("info", listed)
                self.assertIn("formats", listed)

    def test_group_help_flags_exit_zero_and_print_usage(self) -> None:
        for args in (
            ["video", "info", "-h"],
            ["audio", "info", "-h"],
            ["video", "formats", "-h"],
            ["audio", "formats", "-h"],
        ):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)


class CompressStartupTests(_ObservedTestCase):
    def test_help_calls_never_load_the_compress_code(self) -> None:
        for args in (["--help"], ["video", "-h"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, ["jzr_tools.core.compress"])

    def test_video_group_help_lists_compress(self) -> None:
        obs = self.run_cli("video", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("compress", listed)


class GifStartupTests(_ObservedTestCase):
    def test_video_group_help_lists_gif(self) -> None:
        obs = self.run_cli("video", "--help")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("gif", listed)
        self.assert_not_loaded(obs, ["jzr_tools.core.gif"])

    def test_gif_help_exits_zero_and_loads_no_heavy_module(self) -> None:
        obs = self.run_cli("video", "gif", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        self.assertIn("--width", obs.stdout)
        self.assert_not_loaded(obs, HEAVY_MODULES)


class AudioTagsStartupTests(_ObservedTestCase):
    def test_calls_that_do_not_read_tags_never_load_mutagen(self) -> None:
        cases = [
            ["--help"],
            ["-h"],
            ["audio", "-h"],
            ["audio", "tags", "-h"],
            ["audio", "info", "-h"],
            ["audio", "formats"],
            ["video", "-h"],
            ["image", "formats"],
            ["text", "slug", "x"],
        ]
        for args in cases:
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_no_prefix_loaded(obs, ["mutagen"])
                self.assert_not_loaded(obs, ["jzr_tools.core.tags"])

    def test_audio_group_help_lists_tags(self) -> None:
        obs = self.run_cli("audio", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("tags", listed)

    def test_tags_help_exits_zero_and_prints_usage(self) -> None:
        obs = self.run_cli("audio", "tags", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        self.assert_not_loaded(obs, HEAVY_MODULES)

    def test_the_tags_module_does_not_import_mutagen_when_it_is_imported(self) -> None:
        code = (
            "import sys\n"
            "import jzr_tools.core.tags\n"
            "import jzr_tools.commands.audio\n"
            "loaded = sorted(m for m in sys.modules if m == 'mutagen' or m.startswith('mutagen.'))\n"
            "print('@@LOADED@@' + ','.join(loaded))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            env=_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("@@LOADED@@"))
        self.assertEqual(line, "@@LOADED@@")

    def test_reading_the_tags_of_a_real_file_loads_mutagen(self) -> None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg is not on PATH")
        with tempfile.TemporaryDirectory(prefix="jzr-startup-tags-") as folder:
            song = Path(folder) / "song.mp3"
            subprocess.run(
                [
                    ffmpeg,
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=1",
                    "-c:a",
                    "libmp3lame",
                    str(song),
                ],
                check=True,
                capture_output=True,
            )
            obs = self.run_cli("audio", "tags", str(song))
        self.assert_ok(obs)
        self.assertTrue(obs.loaded("mutagen"), obs.describe())
        self.assertIn("mp3", obs.stdout)


class TrimStartupTests(_ObservedTestCase):
    def test_group_help_lists_trim(self) -> None:
        for group in ("video", "audio"):
            with self.subTest(group=group):
                obs = self.run_cli(group, "-h")
                self.assert_ok(obs)
                listed = re.findall(
                    r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE
                )
                self.assertIn("trim", listed)

    def test_trim_help_exits_zero_and_loads_no_heavy_module(self) -> None:
        for group in ("video", "audio"):
            with self.subTest(group=group):
                obs = self.run_cli(group, "trim", "-h")
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)
                self.assertIn("--start", obs.stdout)
                self.assert_not_loaded(obs, HEAVY_MODULES)

    def test_audio_trim_help_does_not_load_mutagen(self) -> None:
        obs = self.run_cli("audio", "trim", "-h")
        self.assert_ok(obs)
        self.assert_no_prefix_loaded(obs, ["mutagen"])

    def test_importing_the_trim_module_does_not_import_mutagen(self) -> None:
        code = (
            "import sys\n"
            "import jzr_tools.core.trim\n"
            "loaded = sorted(m for m in sys.modules if m == 'mutagen' or m.startswith('mutagen.'))\n"
            "print('@@LOADED@@' + ','.join(loaded))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            env=_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("@@LOADED@@"))
        self.assertEqual(line, "@@LOADED@@")


class FfmpegStartupTests(_ObservedTestCase):
    def test_root_help_lists_ffmpeg_with_its_help(self) -> None:
        obs = self.run_cli("-h")
        self.assert_ok(obs)
        self.assertRegex(obs.stdout, r"(?m)^  ffmpeg\s+Install and check the ffmpeg jzr uses\.")

    def test_group_help_lists_install_status_and_remove_without_the_network_stack(self) -> None:
        obs = self.run_cli("ffmpeg", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertEqual(sorted(listed), ["install", "remove", "status"])
        self.assert_not_loaded(
            obs, ["urllib.request", "jzr_tools.core.ffmpeg_install"] + HEAVY_MODULES
        )

    def test_install_help_exits_zero_and_mentions_yes(self) -> None:
        obs = self.run_cli("ffmpeg", "install", "-h")
        self.assert_ok(obs)
        self.assertIn("--yes", obs.stdout)
        self.assertIn("-y", obs.stdout)


class DownloadStartupTests(_ObservedTestCase):
    NETWORK_AND_DOWNLOAD_MODULES = [
        "urllib.request",
        "jzr_tools.core.ytdlp_install",
        "jzr_tools.core.ytdlp",
        "jzr_tools.core.ffmpeg_install",
    ]

    def test_root_help_lists_download_and_ytdlp_with_their_help(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(
            obs.stdout,
            r"(?m)^  download\s+Download video or audio from YouTube and other sites \(yt-dlp\)\.",
        )
        self.assertRegex(obs.stdout, r"(?m)^  ytdlp\s+Install and check the yt-dlp jzr uses\.")

    def test_download_help_loads_neither_the_network_stack_nor_the_installer(self) -> None:
        obs = self.run_cli("download", "--help")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        for option in ("--to", "--outdir", "--dry-run", "--overwrite", "--no-update"):
            self.assertIn(option, obs.stdout)
        self.assert_not_loaded(obs, self.NETWORK_AND_DOWNLOAD_MODULES + HEAVY_MODULES)

    def test_root_help_lists_transcript_with_its_help(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(
            obs.stdout,
            r"(?m)^  transcript\s+Print the words of a video from its captions \(yt-dlp\)\.",
        )

    def test_transcript_help_loads_neither_the_network_stack_nor_the_caption_code(self) -> None:
        obs = self.run_cli("transcript", "--help")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        for option in ("--lang", "--timestamps", "--to", "--overwrite", "--no-update"):
            self.assertIn(option, obs.stdout)
        self.assert_not_loaded(
            obs,
            self.NETWORK_AND_DOWNLOAD_MODULES + HEAVY_MODULES + ["jzr_tools.core.captions"],
        )

    def test_other_calls_never_load_the_transcript_code(self) -> None:
        for args in (["--help"], ["download", "--help"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                # The help lists the command, so its absence below is not an unknown name.
                if args == ["--help"]:
                    self.assertIn("transcript", obs.stdout)
                self.assert_not_loaded(
                    obs, ["jzr_tools.commands.transcript", "jzr_tools.core.captions"]
                )

    def test_ytdlp_group_help_lists_install_status_and_remove_without_the_network_stack(
        self,
    ) -> None:
        obs = self.run_cli("ytdlp", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertEqual(sorted(listed), ["install", "remove", "status"])
        self.assert_not_loaded(obs, self.NETWORK_AND_DOWNLOAD_MODULES + HEAVY_MODULES)

    def test_ytdlp_install_help_mentions_yes(self) -> None:
        obs = self.run_cli("ytdlp", "install", "-h")
        self.assert_ok(obs)
        self.assertIn("--yes", obs.stdout)
        self.assertIn("-y", obs.stdout)
        self.assert_not_loaded(obs, ["urllib.request", "jzr_tools.core.ytdlp_install"])


class UpdateStartupTests(_ObservedTestCase):
    NETWORK_MODULES = ["urllib.request", "jzr_tools.core.ffmpeg_install"]

    def test_root_help_lists_update(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(obs.stdout, r"(?m)^  update\s+\S")

    def test_update_help_loads_neither_the_network_helper_nor_urllib(self) -> None:
        obs = self.run_cli("update", "--help")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        self.assertIn("--check", obs.stdout)
        self.assert_not_loaded(obs, self.NETWORK_MODULES + HEAVY_MODULES)

    def test_update_dash_h_loads_neither_the_network_helper_nor_urllib(self) -> None:
        obs = self.run_cli("update", "-h")
        self.assert_ok(obs)
        self.assert_not_loaded(obs, self.NETWORK_MODULES + HEAVY_MODULES)

    def test_root_calls_still_load_no_core_module(self) -> None:
        # The notice is printed from main(), so app itself must stay as light as before.
        for args in (["--help"], ["--version"], ["version"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_no_prefix_loaded(obs, ["jzr_tools.core.", "jzr_tools.commands."])
                self.assert_not_loaded(obs, ["urllib.request"])


class ConfigStartupTests(_ObservedTestCase):
    """The settings file costs nothing until there is one (docs/features/config)."""

    TOML = ["tomllib", "tomlkit"]

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="jzr-startup-settings-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.file = root / "config" / "config.toml"
        empty = root / "empty"
        empty.mkdir()
        # No program is on PATH, and jzr has no copy of its own.
        patcher = mock.patch.dict(
            os.environ,
            {
                "JZR_CONFIG_DIR": str(self.file.parent),
                "JZR_DATA_DIR": str(root / "data"),
                "PATH": str(empty),
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        # _env() names a folder of its own; point it at this test's instead.
        folder = mock.patch.object(_CONFIG_DIR, "name", str(self.file.parent))
        folder.start()
        self.addCleanup(folder.stop)

    def write(self, text: str) -> None:
        self.file.parent.mkdir(exist_ok=True)
        self.file.write_text(text, encoding="utf-8")

    def test_version_and_config_help_load_no_toml_code(self) -> None:
        for args in (["version"], ["config", "--help"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, self.TOML)

    def test_config_help_loads_no_toml_code_with_a_file_either(self) -> None:
        self.write("[output]\nplain = false\n")
        obs = self.run_cli("config", "--help")
        self.assert_ok(obs)
        self.assert_not_loaded(obs, self.TOML)

    def test_without_a_file_nothing_loads_tomllib(self) -> None:
        for args in (
            ["text", "slug", "Hello World"],
            ["ffmpeg", "status"],
            ["audio", "formats"],
            ["config"],
            ["config", "path"],
        ):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, self.TOML)

    def test_with_a_file_it_is_read_with_tomllib_and_tomlkit_stays_out(self) -> None:
        self.write("[output]\nplain = false\n")
        for args in (["text", "slug", "Hello World"], ["config"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertTrue(obs.loaded("tomllib"), obs.describe())
                self.assert_not_loaded(obs, ["tomlkit"])

    def test_set_is_what_loads_tomlkit(self) -> None:
        obs = self.run_cli("config", "set", "output.plain", "false")
        self.assert_ok(obs)
        self.assertTrue(obs.loaded("tomlkit"), obs.describe())


class RootHelpTests(_ObservedTestCase):
    def test_root_help_lists_all_commands_with_their_help(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        for name in LAZY_NAMES | {"version"}:
            self.assertIn(name, obs.stdout)
        self.assertIn("Text utilities.", obs.stdout)
        commands_section = obs.stdout.split("Commands:", 1)[1]
        for removed in ("convert", "png2jpg", "fs", "system"):
            self.assertIsNone(
                re.search(rf"^  {removed}\s", commands_section, flags=re.MULTILINE),
                f"{removed} is still listed",
            )


class ShortHelpFlagTests(_ObservedTestCase):
    def test_dash_h_works_everywhere_dash_dash_help_does(self) -> None:
        cases = [
            ["-h"],
            ["text", "-h"],
            ["text", "slug", "-h"],
            ["image", "-h"],
            ["image", "convert", "-h"],
            ["image", "png2jpg", "-h"],
            ["image", "info", "-h"],
            ["image", "resize", "-h"],
            ["image", "compress", "-h"],
            ["image", "strip", "-h"],
            ["port", "-h"],
            ["port", "kill", "-h"],
            ["port", "show", "-h"],
            ["killport", "-h"],
        ]
        for args in cases:
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)


BINDING_MODULES = ["jzr_tools.core.bindings", "jzr_tools.commands.bind"]


class BindStartupTests(_ObservedTestCase):
    def test_registry_entry_points_at_bind_app_with_design_help(self) -> None:
        sys.path.insert(0, str(SRC_PATH))
        try:
            cli = importlib.import_module("jzr_tools.cli")
        finally:
            sys.path.remove(str(SRC_PATH))
        self.assertEqual(
            cli.app.lazy_commands["bind"],
            (
                "jzr_tools.commands.bind:app",
                "Save your own shortcuts for long commands.",
            ),
        )

    def test_root_help_lists_bind_with_its_help(self) -> None:
        obs = self.run_cli("-h")
        self.assert_ok(obs)
        self.assertRegex(
            obs.stdout,
            r"(?m)^  bind\s+Save your own shortcuts for long commands\.",
        )

    def test_calls_that_are_not_bind_never_load_the_bindings_code(self) -> None:
        cases = [
            ["--version"],
            ["-h"],
            ["version"],
            ["text", "slug", "Hello World"],
            ["host", "status", "--json"],
        ]
        for args in cases:
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, BINDING_MODULES)

    def test_unknown_name_consults_bindings_but_still_says_no_such_command(self) -> None:
        obs = self.run_cli("texxt", "slug")
        self.assertEqual(obs.exit_code, "2", obs.describe())
        self.assertIn("No such command", obs.stderr)

    def test_bind_help_and_every_subcommand_help_exit_zero(self) -> None:
        for args in (
            ["bind", "-h"],
            ["bind", "add", "-h"],
            ["bind", "list", "-h"],
            ["bind", "remove", "-h"],
            ["bind", "run", "-h"],
            ["bind", "path", "-h"],
        ):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)

    def test_bind_help_lists_its_five_subcommands(self) -> None:
        obs = self.run_cli("bind", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertEqual(sorted(listed), ["add", "list", "path", "remove", "run"])


class PlainErrorOutputTests(_ObservedTestCase):
    def test_usage_error_is_plain_text_with_exit_code_2(self) -> None:
        obs = self.run_cli("text", "slug", "--bogus")
        self.assertEqual(obs.exit_code, "2", obs.describe())
        self.assertIn("Error:", obs.stderr)
        for ch in BOX_CHARS:
            self.assertNotIn(ch, obs.stderr)


class CompletionStartupTests(_ObservedTestCase):
    def test_root_help_lists_completion_with_its_help(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(
            obs.stdout, r"(?m)^  completion\s+Set up shell completion, or print its script\."
        )

    def test_completion_help_exits_zero_and_loads_no_heavy_module(self) -> None:
        obs = self.run_cli("completion", "--help")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        self.assert_not_loaded(obs, HEAVY_MODULES)
        self.assert_no_prefix_loaded(
            obs,
            [
                "jzr_tools.commands.image",
                "jzr_tools.commands.network",
                "jzr_tools.commands.host",
                "jzr_tools.commands.video",
                "jzr_tools.commands.audio",
            ],
        )

    def test_install_and_remove_help_exit_zero_without_psutil_or_other_heavy_code(self) -> None:
        for args in (
            ["completion", "-h"],
            ["completion", "install", "--help"],
            ["completion", "install", "-h"],
            ["completion", "setup", "-h"],
            ["completion", "remove", "-h"],
        ):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)
                self.assert_not_loaded(obs, HEAVY_MODULES)
                if args[1] != "-h" and args[1] != "--help":
                    self.assertIn("--dry-run", obs.stdout)

    def test_install_help_describes_the_shell_argument_and_dry_run(self) -> None:
        obs = self.run_cli("completion", "install", "-h")
        self.assert_ok(obs)
        self.assertIn("SHELL", obs.stdout)
        self.assertIn("--dry-run", obs.stdout)

    def test_completion_help_lists_install_and_remove_but_not_setup(self) -> None:
        obs = self.run_cli("completion", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("install", listed)
        self.assertIn("remove", listed)
        self.assertNotIn("setup", listed)

    def test_other_calls_never_load_the_completion_module(self) -> None:
        for args in (["--help"], ["version"], ["text", "slug", "Hello World"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, ["jzr_tools.commands.completion"])


RENAME_MODULES = ["jzr_tools.core.rename", "jzr_tools.commands.file"]


class FileRenameStartupTests(_ObservedTestCase):
    def test_root_help_lists_file_with_its_help(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(obs.stdout, r"(?m)^  file\s+Rename and organise files\.")

    def test_group_help_lists_rename(self) -> None:
        obs = self.run_cli("file", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("rename", listed)

    def test_rename_help_exits_zero_and_loads_no_heavy_or_media_module(self) -> None:
        obs = self.run_cli("file", "rename", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        self.assertIn("--apply", obs.stdout)
        self.assert_not_loaded(obs, HEAVY_MODULES + MEDIA_MODULES)

    def test_other_calls_never_load_the_rename_code(self) -> None:
        for args in (["--version"], ["--help"], ["text", "slug", "x"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, RENAME_MODULES)


GENERATE_MODULES = [
    "jzr_tools.core.generate",
    "jzr_tools.core.hashing",
    "jzr_tools.commands.generate",
    "jzr_tools.commands.hashing",
]


class GenerateStartupTests(_ObservedTestCase):
    def test_root_help_lists_the_four_commands_with_their_help(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        expected = {
            "uuid": "Generate UUIDs (v4, or v7 with --v7).",
            "password": "Generate passwords or passphrases.",
            "random": "Pick random numbers or items, or shuffle a list.",
            "hash": "Hash files or text (SHA-256 by default).",
        }
        for name, help_text in expected.items():
            with self.subTest(name=name):
                self.assertRegex(obs.stdout, rf"(?m)^  {name}\s+{re.escape(help_text)}")

    def test_help_of_each_command_exits_zero_and_loads_no_heavy_module(self) -> None:
        cases = [
            ["uuid", "-h"],
            ["password", "-h"],
            ["random", "-h"],
            ["random", "int", "-h"],
            ["random", "pick", "-h"],
            ["random", "shuffle", "-h"],
            ["hash", "-h"],
        ]
        for args in cases:
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)
                self.assert_not_loaded(obs, HEAVY_MODULES)

    def test_random_help_lists_int_pick_and_shuffle(self) -> None:
        obs = self.run_cli("random", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertEqual(sorted(listed), ["int", "pick", "shuffle"])

    def test_other_calls_never_load_the_generator_or_hash_code(self) -> None:
        for args in (["--version"], ["text", "slug", "x"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, GENERATE_MODULES)


TIMESTAMP_MODULES = [
    "jzr_tools.core.timestamp",
    "jzr_tools.commands.timestamp",
    "zoneinfo",
    "tzdata",
]
ENCODING_MODULES = ["jzr_tools.core.encoding"]


class TimestampStartupTests(_ObservedTestCase):
    def test_root_help_lists_timestamp_with_its_help(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(obs.stdout, r"(?m)^  timestamp\s+Convert between Unix time and dates\.")

    def test_registry_entry_points_at_the_command_with_its_help(self) -> None:
        sys.path.insert(0, str(SRC_PATH))
        try:
            cli = importlib.import_module("jzr_tools.cli")
        finally:
            sys.path.remove(str(SRC_PATH))
        self.assertEqual(
            cli.app.lazy_commands["timestamp"],
            (
                "jzr_tools.commands.timestamp:timestamp_command",
                "Convert between Unix time and dates.",
            ),
        )

    def test_timestamp_help_lists_its_options_and_loads_no_zone_data(self) -> None:
        obs = self.run_cli("timestamp", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        for option in ("--unit", "--tz", "--utc", "--format", "--json"):
            self.assertIn(option, obs.stdout)
        self.assert_not_loaded(obs, HEAVY_MODULES + ["zoneinfo", "tzdata"])
        self.assert_not_loaded(obs, ["jzr_tools.core.timestamp"])

    def test_text_base64_and_url_help_load_nothing_heavy(self) -> None:
        for args in (["text", "base64", "-h"], ["text", "url", "-h"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)
                self.assert_not_loaded(
                    obs, HEAVY_MODULES + ["zoneinfo", "tzdata"] + ENCODING_MODULES
                )
                self.assert_not_loaded(obs, ["jzr_tools.core.timestamp"])

    def test_text_group_help_lists_base64_and_url(self) -> None:
        obs = self.run_cli("text", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("base64", listed)
        self.assertIn("url", listed)
        self.assert_not_loaded(obs, ENCODING_MODULES)

    def test_other_calls_never_load_the_timestamp_code_or_zone_data(self) -> None:
        for args in (["--version"], ["--help"], ["text", "slug", "x"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, TIMESTAMP_MODULES)

    def test_running_timestamp_loads_zone_support(self) -> None:
        obs = self.run_cli("timestamp", "0", "--utc")
        self.assert_ok(obs)
        self.assertIn("Unix seconds  0", obs.stdout)
        self.assertTrue(obs.loaded("zoneinfo"), obs.describe())


DATA_JWT_MODULES = [
    "hmac",
    "zoneinfo",
    "jzr_tools.core.jsonfmt",
    "jzr_tools.core.jwt",
    "jzr_tools.commands.data",
    "jzr_tools.commands.jwt",
]


class DataAndJwtStartupTests(_ObservedTestCase):
    def test_root_help_lists_data_and_jwt_with_their_help(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(obs.stdout, r"(?m)^  data\s+Format, check and convert structured data\.")
        self.assertRegex(
            obs.stdout,
            r"(?m)^  jwt\s+Decode a JWT and check its times and HMAC signature\.",
        )

    def test_registry_entries_point_at_the_commands_with_their_help(self) -> None:
        sys.path.insert(0, str(SRC_PATH))
        try:
            cli = importlib.import_module("jzr_tools.cli")
        finally:
            sys.path.remove(str(SRC_PATH))
        self.assertEqual(
            cli.app.lazy_commands["data"],
            ("jzr_tools.commands.data:app", "Format, check and convert structured data."),
        )
        self.assertEqual(
            cli.app.lazy_commands["jwt"],
            (
                "jzr_tools.commands.jwt:jwt_command",
                "Decode a JWT and check its times and HMAC signature.",
            ),
        )

    def test_help_loads_no_heavy_or_command_specific_module(self) -> None:
        for args in (["data", "-h"], ["data", "json", "-h"], ["jwt", "-h"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)
                self.assert_not_loaded(obs, HEAVY_MODULES + DATA_JWT_MODULES[:4])

    def test_data_help_lists_convert_and_json(self) -> None:
        obs = self.run_cli("data", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertEqual(sorted(listed), ["convert", "json"])

    def test_json_help_lists_its_options(self) -> None:
        obs = self.run_cli("data", "json", "-h")
        self.assert_ok(obs)
        for option in (
            "--indent",
            "--tab",
            "--minify",
            "--sort-keys",
            "--check",
            "--write",
            "--python",
        ):
            self.assertIn(option, obs.stdout)

    def test_jwt_help_lists_its_options(self) -> None:
        obs = self.run_cli("jwt", "-h")
        self.assert_ok(obs)
        for option in ("--secret-env", "--secret-file", "--require-valid", "--json"):
            self.assertIn(option, obs.stdout)

    def test_version_and_help_never_load_the_data_or_jwt_code(self) -> None:
        for args in (["--version"], ["--help"], ["text", "slug", "x"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, DATA_JWT_MODULES)

    def test_running_jwt_loads_its_core_module(self) -> None:
        obs = self.run_cli("jwt", "a.b.c")
        self.assertEqual(obs.exit_code, "1", obs.describe())
        self.assertTrue(obs.loaded("jzr_tools.core.jwt"), obs.describe())


CONVERT_LIBRARIES = ["yaml", "openpyxl", "tomli_w", "et_xmlfile"]


class DataConvertStartupTests(_ObservedTestCase):
    def test_group_help_and_convert_help_import_no_format_library(self) -> None:
        for args in (["data", "-h"], ["data", "convert", "-h"], ["data", "convert", "--help"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)
                self.assert_not_loaded(obs, CONVERT_LIBRARIES + HEAVY_MODULES)
                self.assert_not_loaded(obs, ["jzr_tools.core.dataconv"])

    def test_convert_help_lists_its_options(self) -> None:
        obs = self.run_cli("data", "convert", "-h")
        self.assert_ok(obs)
        for option in (
            "--from",
            "--to",
            "--output",
            "--delimiter",
            "--no-header",
            "--header-row",
            "--types",
            "--nest",
            "--sheet",
            "--indent",
            "--minify",
            "--overwrite",
        ):
            self.assertIn(option, obs.stdout)

    def test_calls_that_are_not_conversions_never_load_the_conversion_code(self) -> None:
        for args in (["--version"], ["--help"], ["text", "slug", "x"], ["data", "json", "-h"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, CONVERT_LIBRARIES + ["jzr_tools.core.dataconv"])

    def _convert(self, name: str, content: bytes, *args: str) -> Observed:
        with tempfile.TemporaryDirectory(prefix="jzr-startup-convert-") as folder:
            source = Path(folder) / name
            source.write_bytes(content)
            return self.run_cli("data", "convert", str(source), *args)

    def test_json_to_csv_and_json_to_json_load_no_format_library(self) -> None:
        cases = [
            ("a.json", b'[{"a": 1}]', ["--to", "csv"]),
            ("a.json", b'[{"a": 1}]', ["--to", "json", "--minify"]),
            ("a.json", b'[{"a": 1}]', ["--to", "jsonl"]),
            ("a.csv", b"a,b\n1,2\n", ["--to", "json"]),
            ("a.toml", b"a = 1\n", ["--to", "json"]),
        ]
        for name, content, args in cases:
            with self.subTest(name=name, args=args):
                obs = self._convert(name, content, *args)
                self.assert_ok(obs)
                self.assertTrue(obs.loaded("jzr_tools.core.dataconv"), obs.describe())
                self.assert_not_loaded(obs, CONVERT_LIBRARIES)

    def test_each_format_loads_only_its_own_library(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jzr-startup-convert-") as folder:
            data = Path(folder) / "a.json"
            data.write_bytes(b'[{"a": 1}]')
            table = Path(folder) / "t.json"
            table.write_bytes(b'{"a": 1}')
            to_yaml = self.run_cli("data", "convert", str(data), "--to", "yaml")
            to_toml = self.run_cli("data", "convert", str(table), "--to", "toml")
            to_xlsx = self.run_cli(
                "data", "convert", str(data), "-o", str(Path(folder) / "out.xlsx")
            )
            yaml_file = Path(folder) / "a.yaml"
            yaml_file.write_bytes(b"a: 1\n")
            from_yaml = self.run_cli("data", "convert", str(yaml_file), "--to", "json")
            from_xlsx = self.run_cli(
                "data", "convert", str(Path(folder) / "out.xlsx"), "--to", "json"
            )
        for obs, wanted in (
            (to_yaml, "yaml"),
            (to_toml, "tomli_w"),
            (to_xlsx, "openpyxl"),
            (from_yaml, "yaml"),
            (from_xlsx, "openpyxl"),
        ):
            with self.subTest(wanted=wanted):
                self.assert_ok(obs)
                self.assertTrue(obs.loaded(wanted), obs.describe())
                self.assert_not_loaded(
                    obs, [m for m in ("yaml", "openpyxl", "tomli_w") if m != wanted]
                )


class AgentInstallStartupTests(_ObservedTestCase):
    def test_install_and_remove_help_list_client_and_load_nothing_heavy(self) -> None:
        for action in ("install", "remove"):
            with self.subTest(action=action):
                obs = self.run_cli("agent", action, "-h")
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)
                self.assertIn("--client", obs.stdout)
                self.assert_not_loaded(
                    obs,
                    HEAVY_MODULES
                    + [
                        "mcp",
                        "jzr_tools.core.mcp_setup",
                        "jzr_tools.core.skill",
                        "jzr_tools.commands._plugin",
                    ],
                )

    def test_the_group_short_help_is_unchanged(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(
            obs.stdout, r"(?m)^  agent\s+Connect jzr to AI agents \(skill and MCP server\)\."
        )
        sys.path.insert(0, str(SRC_PATH))
        try:
            cli = importlib.import_module("jzr_tools.cli")
        finally:
            sys.path.remove(str(SRC_PATH))
        self.assertEqual(
            cli.app.lazy_commands["agent"],
            ("jzr_tools.commands.agent:app", "Connect jzr to AI agents (skill and MCP server)."),
        )

    def test_an_ordinary_run_never_loads_the_plugin_generator(self) -> None:
        for args in (["--version"], ["--help"], ["text", "slug", "x"], ["agent", "-h"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, ["jzr_tools.commands._plugin"])


ENV_DIFF_MODULES = [
    "jzr_tools.core.envfile",
    "jzr_tools.core.textdiff",
    "jzr_tools.commands.env",
]


class EnvAndTextDiffStartupTests(_ObservedTestCase):
    def test_registry_entry_points_at_the_group_with_its_help(self) -> None:
        sys.path.insert(0, str(SRC_PATH))
        try:
            cli = importlib.import_module("jzr_tools.cli")
        finally:
            sys.path.remove(str(SRC_PATH))
        self.assertEqual(
            cli.app.lazy_commands["env"],
            ("jzr_tools.commands.env:app", "Make .env.example files and compare .env keys."),
        )

    def test_root_help_lists_env_with_its_help(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(
            obs.stdout, r"(?m)^  env\s+Make \.env\.example files and compare \.env keys\."
        )

    def test_help_loads_no_heavy_or_command_specific_module(self) -> None:
        cases = [
            ["env", "-h"],
            ["env", "example", "-h"],
            ["env", "compare", "-h"],
            ["text", "diff", "-h"],
        ]
        for args in cases:
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assertIn("Usage:", obs.stdout)
                self.assert_not_loaded(
                    obs, HEAVY_MODULES + ["jzr_tools.core.envfile", "jzr_tools.core.textdiff"]
                )

    def test_version_and_root_help_never_load_the_env_or_diff_code(self) -> None:
        for args in (["--version"], ["--help"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, ENV_DIFF_MODULES + ["difflib"])

    def test_other_text_commands_never_load_the_env_or_diff_code(self) -> None:
        obs = self.run_cli("text", "slug", "x")
        self.assert_ok(obs)
        self.assert_not_loaded(obs, ENV_DIFF_MODULES)

    def test_env_help_lists_exactly_compare_and_example(self) -> None:
        obs = self.run_cli("env", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertEqual(sorted(listed), ["compare", "example"])

    def test_example_help_lists_its_options(self) -> None:
        obs = self.run_cli("env", "example", "-h")
        self.assert_ok(obs)
        for option in ("-o", "--output", "--overwrite", "-c", "--copy"):
            self.assertRegex(obs.stdout, rf"(?<![\w-]){re.escape(option)}(?![\w-])")

    def test_compare_help_lists_its_options(self) -> None:
        obs = self.run_cli("env", "compare", "-h")
        self.assert_ok(obs)
        for option in ("--values", "--json"):
            self.assertIn(option, obs.stdout)

    def test_text_group_help_lists_diff(self) -> None:
        obs = self.run_cli("text", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("diff", listed)
        self.assertIn("Text utilities.", obs.stdout)
        self.assert_not_loaded(obs, ["jzr_tools.core.textdiff"])

    def test_text_diff_help_lists_its_options(self) -> None:
        obs = self.run_cli("text", "diff", "-h")
        self.assert_ok(obs)
        for option in ("-U", "--unified", "-w", "--ignore-space", "--strict-eol", "--color"):
            self.assertRegex(obs.stdout, rf"(?<![\w-]){re.escape(option)}(?![\w-])")

    def test_running_env_example_loads_its_core_module(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jzr-startup-env-") as folder:
            path = Path(folder) / "x.env"
            path.write_text("A=1\n", encoding="utf-8")
            obs = self.run_cli("env", "example", str(path))
        self.assert_ok(obs)
        self.assertEqual(obs.stdout.strip(), "A=")
        self.assertTrue(obs.loaded("jzr_tools.core.envfile"), obs.describe())
        self.assert_not_loaded(obs, ["jzr_tools.core.textdiff"])


class ImageCompressStartupTests(_ObservedTestCase):
    def test_compress_help_loads_neither_pillow_nor_pillow_heif(self) -> None:
        obs = self.run_cli("image", "compress", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        self.assertIn("--max-side", obs.stdout)
        self.assertIn("--size", obs.stdout)
        self.assert_not_loaded(obs, ["PIL", "pillow_heif"])

    def test_compress_dry_run_of_a_real_file_loads_neither_pillow_nor_pillow_heif(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory(prefix="jzr-startup-compress-") as folder:
            photo = Path(folder) / "photo.jpg"
            Image.new("RGB", (32, 32), (200, 30, 30)).save(photo)
            obs = self.run_cli("image", "compress", "--dry-run", str(photo))
            planned = sorted(entry.name for entry in Path(folder).iterdir())
        self.assert_ok(obs)
        self.assertIn(str(Path(folder) / "photo_compressed.jpg"), obs.stdout)
        self.assertIn("1 planned", obs.stdout.splitlines())
        self.assertEqual(planned, ["photo.jpg"])
        self.assert_not_loaded(obs, ["PIL", "pillow_heif"])

    def test_the_image_group_help_lists_compress_without_loading_pillow(self) -> None:
        obs = self.run_cli("image", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("compress", listed)
        self.assert_not_loaded(obs, ["PIL", "pillow_heif"])


class ImageStripStartupTests(_ObservedTestCase):
    def test_strip_help_loads_neither_pillow_nor_pillow_heif(self) -> None:
        obs = self.run_cli("image", "strip", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        self.assertIn("--in-place", obs.stdout)
        self.assertIn("--no-color-profile", obs.stdout)
        self.assert_not_loaded(obs, ["PIL", "pillow_heif"])

    def test_strip_dry_run_of_a_real_file_loads_neither_pillow_nor_pillow_heif(self) -> None:
        from tests import strip_fixtures as fx

        with tempfile.TemporaryDirectory(prefix="jzr-startup-strip-") as folder:
            photo = Path(folder) / "photo.jpg"
            photo.write_bytes(
                fx.build_jpeg(
                    [fx.JFIF_CLEAN, fx.exif_app1(fx.photo_tiff(6))],
                    fx.jpeg_body(fx.plain_jpeg()),
                )
            )
            obs = self.run_cli("image", "strip", "--dry-run", str(photo))
            planned = sorted(entry.name for entry in Path(folder).iterdir())
        self.assert_ok(obs)
        self.assertIn(str(Path(folder) / "photo_clean.jpg"), obs.stdout)
        self.assertIn("would remove EXIF, GPS", obs.stdout)
        self.assertIn("1 planned", obs.stdout.splitlines())
        self.assertEqual(planned, ["photo.jpg"])
        self.assert_not_loaded(obs, ["PIL", "pillow_heif"])

    def test_the_image_group_help_lists_strip_without_loading_pillow(self) -> None:
        obs = self.run_cli("image", "-h")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertIn("strip", listed)
        self.assert_not_loaded(obs, ["PIL", "pillow_heif"])


SKILL_TEXT_MODULES = [
    "jzr_tools.commands._skill_text",
    "jzr_tools.commands._skill_examples",
    "jzr_tools.core.skill",
]
OTHER_COMMAND_MODULES = [
    "jzr_tools.commands." + name
    for name in (
        "image",
        "video",
        "audio",
        "ffmpeg",
        "file",
        "text",
        "generate",
        "hashing",
        "timestamp",
        "data",
        "env",
        "jwt",
        "network",
        "host",
        "host_clean",
        "host_procs",
        "bind",
        "completion",
    )
]


MCP_MODULES = [
    "mcp",
    "mcp_types",
    "jzr_tools.commands._mcp_tools",
    "jzr_tools.commands._mcp_server",
    "jzr_tools.commands._tree",
]


class AgentStartupTests(_ObservedTestCase):
    def test_registry_entry_points_at_the_group_with_its_help(self) -> None:
        sys.path.insert(0, str(SRC_PATH))
        try:
            cli = importlib.import_module("jzr_tools.cli")
        finally:
            sys.path.remove(str(SRC_PATH))
        self.assertEqual(
            cli.app.lazy_commands["agent"],
            ("jzr_tools.commands.agent:app", "Connect jzr to AI agents (skill and MCP server)."),
        )

    def test_root_help_lists_agent_with_its_help(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        self.assertRegex(
            obs.stdout, r"(?m)^  agent\s+Connect jzr to AI agents \(skill and MCP server\)\."
        )

    def test_agent_comes_after_completion_and_before_killport_in_the_listing(self) -> None:
        obs = self.run_cli("--help")
        self.assert_ok(obs)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertLess(listed.index("completion"), listed.index("agent"))
        self.assertLess(listed.index("agent"), listed.index("killport"))

    def test_group_help_lists_skill_install_and_remove_and_loads_no_skill_code(self) -> None:
        obs = self.run_cli("agent", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        listed = re.findall(r"^  (\S+)", obs.stdout.split("Commands:", 1)[1], flags=re.MULTILINE)
        self.assertEqual(sorted(listed), ["install", "mcp", "remove", "skill"])
        self.assert_not_loaded(obs, SKILL_TEXT_MODULES + HEAVY_MODULES + MCP_MODULES)
        self.assert_no_prefix_loaded(obs, ["mcp."])

    def test_install_help_lists_its_options_and_never_loads_the_text_generator(self) -> None:
        obs = self.run_cli("agent", "install", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        for option in ("--agent", "--project", "--overwrite", "--dry-run"):
            self.assertIn(option, obs.stdout)
        self.assert_not_loaded(
            obs,
            ["jzr_tools.commands._skill_text", "jzr_tools.commands._skill_examples"]
            + HEAVY_MODULES,
        )

    def test_skill_prints_the_skill_without_loading_other_commands_or_the_generator(self) -> None:
        obs = self.run_cli("agent", "skill", "jzr-media")
        self.assert_ok(obs)
        self.assertTrue(obs.stdout.startswith("---"), obs.describe())
        self.assertIn("name: jzr-media", obs.stdout)
        self.assert_not_loaded(
            obs,
            OTHER_COMMAND_MODULES
            + ["jzr_tools.commands._skill_text", "jzr_tools.commands._skill_examples"]
            + HEAVY_MODULES
            + MCP_MODULES,
        )

    def test_the_skill_list_loads_neither_other_commands_nor_the_generator(self) -> None:
        obs = self.run_cli("agent", "skill")
        self.assert_ok(obs)
        for name in ("jzr-media", "jzr-pdf", "jzr-data", "jzr-system"):
            self.assertIn(f"{name}: ", obs.stdout)
        self.assert_not_loaded(
            obs,
            OTHER_COMMAND_MODULES
            + ["jzr_tools.commands._skill_text", "jzr_tools.commands._skill_examples"]
            + HEAVY_MODULES
            + MCP_MODULES,
        )

    def test_other_calls_never_load_the_agent_or_skill_code(self) -> None:
        for args in (["--version"], ["--help"], ["text", "slug", "x"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, ["jzr_tools.commands.agent"] + SKILL_TEXT_MODULES)

    def test_install_help_lists_the_mcp_option_and_loads_no_mcp_code(self) -> None:
        for action in ("install", "remove"):
            with self.subTest(action=action):
                obs = self.run_cli("agent", action, "-h")
                self.assert_ok(obs)
                self.assertIn("--mcp", obs.stdout)
                self.assert_not_loaded(obs, MCP_MODULES)
                self.assert_no_prefix_loaded(obs, ["mcp."])

    def test_a_dry_run_install_without_mcp_loads_no_mcp_code(self) -> None:
        obs = self.run_cli("agent", "install", "--project", "--dry-run")
        self.assert_ok(obs)
        self.assertIn("would install jzr-media skill", obs.stdout)
        self.assert_not_loaded(obs, MCP_MODULES)
        self.assert_no_prefix_loaded(obs, ["mcp."])

    def test_the_mcp_help_loads_neither_the_sdk_nor_the_server_code(self) -> None:
        obs = self.run_cli("agent", "mcp", "-h")
        self.assert_ok(obs)
        self.assertIn("Usage:", obs.stdout)
        self.assert_not_loaded(obs, ["mcp", "mcp_types", "jzr_tools.commands._mcp_server"])
        self.assert_no_prefix_loaded(obs, ["mcp."])

    def test_ordinary_calls_never_load_the_mcp_or_tree_code(self) -> None:
        for args in (["--version"], ["--help"], ["text", "slug", "x"], ["hash", "-t", "x"]):
            with self.subTest(args=args):
                obs = self.run_cli(*args)
                self.assert_ok(obs)
                self.assert_not_loaded(obs, MCP_MODULES + ["jzr_tools.core.mcp_setup"])
                self.assert_no_prefix_loaded(obs, ["mcp."])


if __name__ == "__main__":
    unittest.main()
