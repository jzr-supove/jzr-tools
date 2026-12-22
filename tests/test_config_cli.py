"""CLI behaviour of `jzr config`, and the note about a broken settings file."""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from config_fixtures import ConfigCase, config_module, describe, err, make_program
from media_fixtures import make_fake_tool

KEYS = [
    "tools.ffmpeg",
    "tools.yt-dlp",
    "tools.libreoffice",
    "updates.check",
    "updates.yt-dlp",
    "output.plain",
]
DEFAULT_ROWS = [
    "tools.ffmpeg: auto (default)",
    "tools.yt-dlp: auto (default)",
    "tools.libreoffice: auto (default)",
    "updates.check: true (default)",
    "updates.yt-dlp: true (default)",
    "output.plain: false (default)",
]
DEFAULTS = ["auto", "auto", "auto", True, True, False]
BROKEN = '[tools\nffmpeg = "system"\n'
BAD_VALUE = '[tools]\nffmpeg = "x"\n'


class CliCase(ConfigCase):
    def config(self, *args: str, **extra: str | None):  # noqa: ANN201
        return self.invoke(["config", *args], **extra)

    def assert_ok(self, result: object) -> None:
        self.assertEqual(result.exit_code, 0, describe(result))  # type: ignore[attr-defined]

    def assert_failed(self, result: object, code: int) -> None:
        self.assertEqual(result.exit_code, code, describe(result))  # type: ignore[attr-defined]
        self.assertNotIn("Traceback", describe(result))
        exception = result.exception  # type: ignore[attr-defined]
        self.assertIsInstance(exception, SystemExit, describe(result))


class ListTests(CliCase):
    def test_without_a_file_it_lists_every_default(self) -> None:
        result = self.config()
        self.assert_ok(result)
        self.assertEqual(
            result.stdout.splitlines(),
            [f"file: {self.config_file} (not there yet)", *DEFAULT_ROWS],
        )
        self.assertEqual(err(result), "")
        self.assertFalse(self.config_dir.exists())

    def test_it_says_where_each_value_comes_from(self) -> None:
        self.write_config('[tools]\nffmpeg = "system"\n[updates]\ncheck = false\n')
        result = self.config(JZR_YTDLP="/v/yt-dlp", JZR_PLAIN="1")
        self.assert_ok(result)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                f"file: {self.config_file}",
                "tools.ffmpeg: system (config)",
                "tools.yt-dlp: /v/yt-dlp (JZR_YTDLP)",
                "tools.libreoffice: auto (default)",
                "updates.check: false (config)",
                "updates.yt-dlp: true (default)",
                "output.plain: true (JZR_PLAIN)",
            ],
        )

    def test_json_without_a_file(self) -> None:
        result = self.config("--json")
        self.assert_ok(result)
        document = json.loads(result.stdout)
        self.assertEqual(
            document,
            {
                "file": str(self.config_file),
                "exists": False,
                "settings": [
                    {"key": key, "value": value, "source": "default", "default": value}
                    for key, value in zip(KEYS, DEFAULTS)
                ],
            },
        )

    def test_json_with_a_file_and_a_variable(self) -> None:
        self.write_config('[tools]\nffmpeg = "system"\n')
        result = self.config("--json", JZR_NO_UPDATE_CHECK="1")
        self.assert_ok(result)
        document = json.loads(result.stdout)
        self.assertIs(document["exists"], True)
        rows = {row["key"]: row for row in document["settings"]}
        self.assertEqual(
            rows["tools.ffmpeg"],
            {"key": "tools.ffmpeg", "value": "system", "source": "config", "default": "auto"},
        )
        self.assertEqual(
            rows["updates.check"],
            {
                "key": "updates.check",
                "value": False,
                "source": "JZR_NO_UPDATE_CHECK",
                "default": True,
            },
        )

    def test_unknown_keys_are_reported_here(self) -> None:
        self.write_config('[tools]\nffmpg = "system"\n')
        for args in ((), ("--json",)):
            with self.subTest(args=args):
                result = self.config(*args)
                self.assert_ok(result)
                self.assertEqual(
                    result.output.count(f"{self.config_file}: unknown setting tools.ffmpg"),
                    1,
                    describe(result),
                )
                if args:
                    self.assertEqual(len(json.loads(result.stdout)["settings"]), 6)

    def test_a_broken_file_is_reported_once_and_the_defaults_are_listed(self) -> None:
        for text, problem in (
            (BROKEN, "not valid TOML ("),
            (BAD_VALUE, 'tools.ffmpeg is "x"; use auto, system, jzr or a full path'),
        ):
            with self.subTest(problem=problem):
                self.write_config(text)
                result = self.config()
                self.assert_ok(result)
                self.assertEqual(
                    result.output.count(f"{self.config_file}: {problem}"), 1, describe(result)
                )
                self.assertIn(problem, err(result))
                self.assertEqual(result.stdout.splitlines()[1:], DEFAULT_ROWS)

    def test_json_stays_one_document_with_a_broken_file(self) -> None:
        self.write_config(BROKEN)
        result = self.config("--json")
        self.assert_ok(result)
        document = json.loads(result.stdout)
        self.assertEqual([row["value"] for row in document["settings"]], DEFAULTS)
        self.assertIs(document["exists"], True)
        self.assertEqual(err(result).count("not valid TOML"), 1, describe(result))


class PathTests(CliCase):
    def test_path_prints_only_the_path(self) -> None:
        for text in (None, BROKEN):
            with self.subTest(text=text):
                if text is not None:
                    self.write_config(text)
                result = self.config("path")
                self.assert_ok(result)
                self.assertEqual(result.stdout, f"{self.config_file}\n")
        self.assertTrue(self.config_file.exists())


class SetTests(CliCase):
    def test_set_saves_and_prints_one_line(self) -> None:
        result = self.config("set", "tools.ffmpeg", "system")
        self.assert_ok(result)
        self.assertEqual(self.config_data(), {"tools": {"ffmpeg": "system"}})
        self.assertEqual(len(result.stdout.splitlines()), 1, describe(result))
        for part in ("tools.ffmpeg", "system", str(self.config_file)):
            self.assertIn(part, result.stdout)
        self.assertEqual(err(result), "")

    def test_a_switch_is_saved_as_true_or_false(self) -> None:
        self.assert_ok(self.config("set", "updates.check", "off"))
        self.assert_ok(self.config("set", "output.plain", "YES"))
        self.assertIs(self.saved("updates", "check"), False)
        self.assertIs(self.saved("output", "plain"), True)

    def test_a_path_from_home_is_saved_as_typed(self) -> None:
        program = make_program(self.home / "tools", "yt-dlp")
        typed = f"~/tools/{program.name}"
        self.assert_ok(self.config("set", "tools.yt-dlp", typed))
        self.assertEqual(self.saved("tools", "yt-dlp"), typed)

    def test_set_keeps_the_comments(self) -> None:
        self.write_config('# mine\n[tools]\nffmpeg = "auto"  # why\n')
        self.assert_ok(self.config("set", "tools.ffmpeg", "jzr"))
        self.assertIn("# mine", self.config_text())
        self.assertIn("# why", self.config_text())
        self.assertEqual(self.saved("tools", "ffmpeg"), "jzr")

    def test_a_value_that_does_not_fit_is_a_usage_error(self) -> None:
        cases = [
            ("tools.ffmpeg", "x", "auto, system, jzr"),
            ("tools.ffmpeg", "relative/ffmpeg", "auto, system, jzr"),
            ("tools.yt-dlp", str(self.root / "nothing"), "auto, system, jzr"),
            ("tools.libreoffice", "system", "auto"),
            ("updates.check", "maybe", "true or false"),
        ]
        for key, value, allowed in cases:
            with self.subTest(key=key, value=value):
                result = self.config("set", key, value)
                self.assert_failed(result, 2)
                message = " ".join(err(result).split())
                self.assertIn(key, message)
                self.assertIn(allowed, message)
                self.assertFalse(self.config_file.exists())

    def test_an_unknown_setting_is_a_usage_error_listing_them(self) -> None:
        text = "# mine\n"
        self.write_config(text)
        expected = "unknown setting tools.ffmpg. Settings: " + ", ".join(KEYS)
        for args in (("set", "tools.ffmpg", "system"), ("unset", "tools.ffmpg")):
            with self.subTest(args=args):
                result = self.config(*args)
                self.assert_failed(result, 2)
                self.assertIn(expected, " ".join(err(result).split()))
                self.assertEqual(self.config_text(), text)

    def test_set_and_unset_refuse_a_broken_file_with_exit_1(self) -> None:
        self.write_config(BROKEN)
        for args in (("set", "tools.ffmpeg", "jzr"), ("unset", "tools.ffmpeg")):
            with self.subTest(args=args):
                result = self.config(*args)
                self.assert_failed(result, 1)
                self.assertIn(str(self.config_file), err(result))
                self.assertIn("not valid TOML", err(result))
                self.assertEqual(result.stdout, "")
                self.assertEqual(self.config_text(), BROKEN)

    def test_a_file_that_cannot_be_written_exits_1(self) -> None:
        self.config_dir.write_bytes(b"a file where the folder should be")
        result = self.config("set", "tools.ffmpeg", "system")
        self.assert_failed(result, 1)
        self.assertIn(str(self.config_file), err(result))
        self.assertEqual(result.stdout, "")


class UnsetTests(CliCase):
    def test_unset_removes_the_setting_and_prints_one_line(self) -> None:
        self.write_config('[tools]\nffmpeg = "system"\nyt-dlp = "jzr"\n')
        result = self.config("unset", "tools.ffmpeg")
        self.assert_ok(result)
        self.assertEqual(self.config_data(), {"tools": {"yt-dlp": "jzr"}})
        self.assertEqual(len(result.stdout.splitlines()), 1, describe(result))
        self.assertIn("tools.ffmpeg", result.stdout)
        self.assertIn(str(self.config_file), result.stdout)

    def test_unset_of_what_is_not_set_succeeds_and_makes_no_file(self) -> None:
        result = self.config("unset", "tools.ffmpeg")
        self.assert_ok(result)
        self.assertIn("tools.ffmpeg", result.output)
        self.assertFalse(self.config_file.exists())


class EditTests(CliCase):
    def edit(self, effect=None):  # noqa: ANN001, ANN201
        with mock.patch("click.edit", side_effect=effect, return_value=None) as editor:
            result = self.config("edit")
        return result, editor

    def test_without_a_file_it_makes_the_template_and_opens_it(self) -> None:
        result, editor = self.edit()
        self.assert_ok(result)
        editor.assert_called_once()
        self.assertEqual(editor.call_args.kwargs.get("filename"), str(self.config_file))
        with self.env():
            template = config_module().template()
        self.assertEqual(self.config_text().replace("\r\n", "\n"), template)
        self.assertEqual(err(result), "")

    def test_a_file_that_is_there_is_opened_as_it_is(self) -> None:
        text = '# mine\n[tools]\nffmpeg = "system"\n'
        self.write_config(text)
        result, editor = self.edit()
        self.assert_ok(result)
        editor.assert_called_once()
        self.assertEqual(self.config_text(), text)
        self.assertEqual(err(result), "")

    def test_problems_are_reported_after_the_editor_closes(self) -> None:
        def save_broken(*args: object, **kwargs: object) -> None:
            self.write_config(BROKEN)

        result, _ = self.edit(save_broken)
        self.assertIn(result.exit_code, (0, 1), describe(result))
        self.assertNotIn("Traceback", describe(result))
        self.assertEqual(
            result.output.count(f"{self.config_file}: not valid TOML"), 1, describe(result)
        )

    def test_a_problem_mended_in_the_editor_is_not_reported(self) -> None:
        self.write_config(BROKEN)

        def mend(*args: object, **kwargs: object) -> None:
            self.write_config('[tools]\nffmpeg = "system"\n')

        result, _ = self.edit(mend)
        self.assert_ok(result)
        self.assertNotIn("not valid TOML", result.output)


class NoteTests(CliCase):
    """What every other command says about a file it cannot use."""

    def slug(self):  # noqa: ANN201
        return self.invoke(["text", "slug", "Hello, World!"])

    def test_without_a_file_nothing_is_said(self) -> None:
        # The same command with a broken file does say something (below).
        self.write_config(BROKEN)
        self.assertNotEqual(err(self.slug()), "")
        self.config_file.unlink()

        result = self.slug()
        self.assert_ok(result)
        self.assertEqual((result.stdout, err(result)), ("hello-world\n", ""))

    def test_a_broken_file_gives_one_note_and_the_command_still_works(self) -> None:
        for text, problem in (
            (BROKEN, "not valid TOML ("),
            (BAD_VALUE, 'tools.ffmpeg is "x"; use auto, system, jzr or a full path'),
        ):
            with self.subTest(problem=problem):
                self.write_config(text)
                # Twice: once per run, not once per process.
                for _ in range(2):
                    result = self.slug()
                    self.assert_ok(result)
                    self.assertEqual(result.stdout, "hello-world\n")
                    self.assertEqual(len(err(result).splitlines()), 1, describe(result))
                    self.assertIn(f"{self.config_file}: {problem}", err(result))

    def test_every_problem_is_told(self) -> None:
        self.write_config('[tools]\nffmpeg = "x"\n[output]\nplain = "x"\n')
        result = self.slug()
        self.assert_ok(result)
        self.assertEqual(err(result).count("tools.ffmpeg is"), 1, describe(result))
        self.assertEqual(err(result).count("output.plain is"), 1, describe(result))

    def test_unknown_keys_are_not_told_by_other_commands(self) -> None:
        self.write_config('[tools]\nffmpg = "system"\n[output]\nplain = "x"\n')
        result = self.slug()
        self.assertIn("output.plain", err(result))
        self.assertNotIn("ffmpg", result.output)

    def test_a_command_that_reads_settings_often_says_it_once(self) -> None:
        make_fake_tool(self.system, "ffmpeg", version_text="ffmpeg version 7.0 x\n")
        make_fake_tool(self.system, "ffprobe", version_text="ffprobe version 7.0 x\n")
        self.write_config(BAD_VALUE)
        result = self.invoke(["ffmpeg", "status"])
        self.assert_ok(result)
        self.assertEqual(err(result).count(str(self.config_file)), 1, describe(result))
        self.assertIn("from PATH", result.stdout)
        self.assertNotIn(str(self.config_file), result.stdout)


class AgentTests(CliCase):
    def test_config_is_a_command_but_not_offered_to_agents(self) -> None:
        from jzr_tools.cli import app
        from jzr_tools.commands import _mcp_tools, _tree

        self.assertIn("config", app.lazy_commands)
        self.assertIn("config", _tree.LEFT_OUT)
        offered = [entry.path for entry in _tree.entries()]
        self.assertIn("ffmpeg status", offered)
        self.assertEqual([path for path in offered if path.split()[0] == "config"], [])
        # EXPOSED is keyed by tool name (config_set), NOT_EXPOSED by command path.
        for name in (*_mcp_tools.EXPOSED, *_mcp_tools.NOT_EXPOSED):
            self.assertFalse(name.startswith("config"), name)

    def test_the_group_help_and_its_commands(self) -> None:
        result = self.config("-h")
        self.assert_ok(result)
        self.assertIn("Show and change jzr's settings.", result.stdout)
        listed = result.stdout.split("Commands:", 1)[1].split()
        for name in ("set", "unset", "path", "edit"):
            self.assertIn(name, listed)
        self.assertIn("--json", result.stdout)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    unittest.main()
