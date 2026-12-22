"""``core.config``: the settings file (docs/features/config)."""

from __future__ import annotations

import os
from pathlib import Path
import re
import tomllib
import unittest
from unittest import mock

from config_fixtures import ConfigCase, config_module, make_program

KEYS = (
    "tools.ffmpeg",
    "tools.yt-dlp",
    "tools.libreoffice",
    "updates.check",
    "updates.yt-dlp",
    "output.plain",
)
DEFAULTS = {
    "tools.ffmpeg": "auto",
    "tools.yt-dlp": "auto",
    "tools.libreoffice": "auto",
    "updates.check": True,
    "updates.yt-dlp": True,
    "output.plain": False,
}
EVERY_VALUE = """\
[tools]
ffmpeg = "system"
yt-dlp = "jzr"
libreoffice = "auto"

[updates]
check = false
yt-dlp = false

[output]
plain = true
"""
SET_VALUES = {
    "tools.ffmpeg": "system",
    "tools.yt-dlp": "jzr",
    "tools.libreoffice": "auto",
    "updates.check": False,
    "updates.yt-dlp": False,
    "output.plain": True,
}


class CoreCase(ConfigCase):
    def setUp(self) -> None:
        super().setUp()
        patch = self.env()
        patch.start()
        self.addCleanup(patch.stop)


class PathTests(CoreCase):
    def test_the_file_is_config_toml_in_the_config_folder(self) -> None:
        self.assertEqual(config_module().config_path(), self.config_file)

    def test_a_given_environment_decides_the_folder(self) -> None:
        other = self.root / "elsewhere"
        found = config_module().config_path({"JZR_CONFIG_DIR": str(other)})
        self.assertEqual(found, other / "config.toml")

    def test_config_dir_lives_in_paths_and_bindings_keeps_the_name(self) -> None:
        from jzr_tools.core import bindings, paths

        self.assertEqual(paths.config_dir({"JZR_CONFIG_DIR": str(self.root)}), self.root)
        self.assertIs(bindings.config_dir, paths.config_dir)


class SettingsTableTests(CoreCase):
    def test_the_settings_are_those_of_the_spec_in_its_order(self) -> None:
        settings = config_module().SETTINGS
        self.assertEqual(tuple(settings), KEYS)
        for key, setting in settings.items():
            with self.subTest(key=key):
                self.assertEqual(setting.key, key)
                self.assertEqual(setting.default, DEFAULTS[key])
                self.assertIs(type(setting.default), type(DEFAULTS[key]))
                self.assertTrue(setting.help.strip())

    def test_choices_paths_and_variables(self) -> None:
        expected = {
            "tools.ffmpeg": (("auto", "system", "jzr"), True, ("JZR_FFMPEG", "JZR_FFPROBE")),
            "tools.yt-dlp": (("auto", "system", "jzr"), True, ("JZR_YTDLP",)),
            "tools.libreoffice": (("auto",), True, ("JZR_SOFFICE",)),
            "updates.check": ((), False, ("JZR_NO_UPDATE_CHECK",)),
            "updates.yt-dlp": ((), False, ()),
            "output.plain": ((), False, ("JZR_PLAIN",)),
        }
        for key, (choices, path, variables) in expected.items():
            with self.subTest(key=key):
                setting = config_module().SETTINGS[key]
                self.assertEqual(setting.choices, choices)
                self.assertEqual(setting.path, path)
                self.assertEqual(setting.variables, variables)


class LoadTests(CoreCase):
    def load(self):  # noqa: ANN201
        return config_module().load()

    def assert_empty(self, config: object) -> None:
        self.assertEqual(
            (config.values, config.problems, config.unknown),  # type: ignore[attr-defined]
            ({}, (), ()),
        )

    def test_without_a_file_everything_is_empty_and_nothing_is_made(self) -> None:
        config = self.load()
        self.assertEqual(config.path, self.config_file)
        self.assert_empty(config)
        self.assertFalse(self.config_dir.exists())

    def test_every_value_of_a_valid_file_is_read(self) -> None:
        self.write_config(EVERY_VALUE)
        config = self.load()
        self.assertEqual(config.values, SET_VALUES)
        self.assertEqual((config.problems, config.unknown), ((), ()))

    def test_only_keys_that_are_set_are_in_values(self) -> None:
        self.write_config("[updates]\ncheck = false\n")
        self.assertEqual(self.load().values, {"updates.check": False})

    def test_dotted_keys_and_inline_tables_read_the_same(self) -> None:
        for text in (
            'tools.ffmpeg = "system"\nupdates.check = false\n',
            'tools = { ffmpeg = "system" }\nupdates = { check = false }\n',
        ):
            with self.subTest(text=text):
                self.write_config(text)
                self.assertEqual(
                    self.load().values, {"tools.ffmpeg": "system", "updates.check": False}
                )
                self.config_file.unlink()

    def test_a_path_is_kept_as_typed(self) -> None:
        for typed in ("~/bin/ffmpeg", str(self.root / "not there" / "ffmpeg")):
            with self.subTest(typed=typed):
                self.set_tool("ffmpeg", typed)
                config = self.load()
                self.assertEqual(config.values, {"tools.ffmpeg": typed})
                # A missing program is found out when it is looked for, not here.
                self.assertEqual(config.problems, ())

    def test_a_file_that_is_not_toml_gives_one_problem_and_no_values(self) -> None:
        self.write_config('[tools\nffmpeg = "system"\n')
        config = self.load()
        self.assertEqual(config.values, {})
        self.assertEqual(len(config.problems), 1)
        self.assertTrue(
            config.problems[0].startswith(f"{self.config_file}: not valid TOML ("),
            config.problems[0],
        )

    def test_bytes_that_are_not_utf8_are_a_problem_not_a_crash(self) -> None:
        self.config_dir.mkdir()
        self.config_file.write_bytes(b"# \xff\xfe\n[output]\nplain = true\n")
        config = self.load()
        self.assertEqual(config.values, {})
        self.assertEqual(len(config.problems), 1)
        self.assertIn(str(self.config_file), config.problems[0])

    def test_a_file_that_cannot_be_read_is_a_problem(self) -> None:
        # A folder of that name cannot be read on any system.
        self.config_file.mkdir(parents=True)
        config = self.load()
        self.assertEqual(config.values, {})
        self.assertEqual(len(config.problems), 1)
        self.assertIn(str(self.config_file), config.problems[0])

    def test_a_byte_order_mark_is_accepted(self) -> None:
        self.config_dir.mkdir()
        self.config_file.write_bytes(b'\xef\xbb\xbf[tools]\nffmpeg = "system"\n')
        config = self.load()
        self.assertEqual(config.values, {"tools.ffmpeg": "system"})
        self.assertEqual(config.problems, ())

    def test_a_change_with_the_same_size_and_time_is_noticed(self) -> None:
        # Two writes within one tick of the clock, which is coarse on Windows.
        self.write_config('[tools]\nffmpeg = "jzr"\n')
        before = self.config_file.stat()
        self.assertEqual(dict(self.load().values), {"tools.ffmpeg": "jzr"})

        self.write_config('[tools]\nyt-dlp = "jzr"\n')
        os.utime(self.config_file, ns=(before.st_atime_ns, before.st_mtime_ns))
        after = self.config_file.stat()
        self.assertEqual((after.st_mtime_ns, after.st_size), (before.st_mtime_ns, before.st_size))
        self.assertEqual(dict(self.load().values), {"tools.yt-dlp": "jzr"})

    def test_a_choice_that_does_not_fit_names_the_choices(self) -> None:
        cases = {
            ("tools", "ffmpeg"): "auto, system, jzr or a full path",
            ("tools", "yt-dlp"): "auto, system, jzr or a full path",
            ("tools", "libreoffice"): "auto or a full path",
        }
        for (section, key), allowed in cases.items():
            with self.subTest(key=key):
                self.write_config(f'[{section}]\n{key} = "x"\n')
                config = self.load()
                self.assertEqual(config.values, {})
                self.assertEqual(
                    config.problems,
                    (f'{self.config_file}: {section}.{key} is "x"; use {allowed}',),
                )

    def test_a_switch_that_does_not_fit_asks_for_true_or_false(self) -> None:
        for section, key in (("updates", "check"), ("updates", "yt-dlp"), ("output", "plain")):
            with self.subTest(key=f"{section}.{key}"):
                self.write_config(f'[{section}]\n{key} = "x"\n')
                config = self.load()
                self.assertEqual(config.values, {})
                self.assertEqual(
                    config.problems,
                    (f'{self.config_file}: {section}.{key} is "x"; use true or false',),
                )

    def test_values_of_the_wrong_type_or_form_are_problems(self) -> None:
        cases = [
            ("tools.ffmpeg", "[tools]\nffmpeg = 5\n"),
            ("tools.ffmpeg", "[tools]\nffmpeg = true\n"),
            ("tools.ffmpeg", '[tools]\nffmpeg = ["system"]\n'),
            ("tools.ffmpeg", '[tools]\nffmpeg = ""\n'),
            ("tools.ffmpeg", '[tools]\nffmpeg = "bin/ffmpeg"\n'),
            ("tools.yt-dlp", '[tools]\nyt-dlp = "./yt-dlp"\n'),
            ("tools.libreoffice", '[tools]\nlibreoffice = "system"\n'),
            ("tools.libreoffice", '[tools]\nlibreoffice = "jzr"\n'),
            ("updates.check", "[updates]\ncheck = 0\n"),
            ("updates.yt-dlp", '[updates]\nyt-dlp = "false"\n'),
            ("output.plain", "[output]\nplain = 1\n"),
        ]
        for key, text in cases:
            with self.subTest(text=text):
                self.write_config(text)
                config = self.load()
                self.assertEqual(config.values, {})
                self.assertEqual(len(config.problems), 1, config.problems)
                self.assertTrue(
                    config.problems[0].startswith(f"{self.config_file}: {key} "),
                    config.problems[0],
                )

    def test_a_section_that_is_not_a_table_does_not_crash(self) -> None:
        self.write_config('tools = "system"\n')
        config = self.load()
        self.assertEqual(config.values, {})
        self.assertIn("tools", " ".join((*config.problems, *config.unknown)))

    def test_a_bad_value_falls_back_while_the_good_ones_hold(self) -> None:
        self.write_config('[tools]\nffmpeg = "x"\nyt-dlp = "system"\n[updates]\ncheck = false\n')
        config = self.load()
        self.assertEqual(config.values, {"tools.yt-dlp": "system", "updates.check": False})
        self.assertEqual(len(config.problems), 1)
        self.assertEqual(config_module().get("tools.ffmpeg"), "auto")
        self.assertEqual(config_module().get("tools.yt-dlp"), "system")

    def test_unknown_keys_are_listed_with_dots_and_are_no_problem(self) -> None:
        self.write_config(
            'colour = true\n[tools]\nffmpg = "system"\nffmpeg = "jzr"\n[extra]\na = 1\n'
        )
        config = self.load()
        self.assertEqual(config.values, {"tools.ffmpeg": "jzr"})
        self.assertEqual(config.problems, ())
        self.assertIn("tools.ffmpg", config.unknown)
        self.assertIn("colour", config.unknown)
        self.assertTrue(any(name.startswith("extra") for name in config.unknown), config.unknown)
        self.assertNotIn("tools.ffmpeg", config.unknown)

    def test_a_change_of_the_file_is_noticed_within_one_process(self) -> None:
        self.assertEqual(self.load().values, {})
        self.set_tool("ffmpeg", "auto")
        self.assertEqual(self.load().values, {"tools.ffmpeg": "auto"})

        self.set_tool("ffmpeg", "system")  # another size
        self.assertEqual(self.load().values, {"tools.ffmpeg": "system"})

        before = self.config_file.stat()
        self.set_tool("ffmpeg", "jzr")
        self.assertEqual(self.load().values, {"tools.ffmpeg": "jzr"})

        self.set_tool("ffmpeg", "xyz")  # the same size as "jzr": only the time tells
        os.utime(self.config_file, ns=(before.st_atime_ns, before.st_mtime_ns + 5_000_000_000))
        self.assertEqual(self.load().values, {})
        self.assertEqual(len(self.load().problems), 1)

        self.config_file.unlink()
        self.assert_empty(self.load())

    def test_each_folder_has_its_own_file(self) -> None:
        self.set_tool("ffmpeg", "system")
        other = self.root / "other"
        other.mkdir()
        (other / "config.toml").write_text('[tools]\nffmpeg = "jzr"\n', encoding="utf-8")

        self.assertEqual(config_module().get("tools.ffmpeg"), "system")
        self.assertEqual(config_module().get("tools.ffmpeg", {"JZR_CONFIG_DIR": str(other)}), "jzr")
        self.assertEqual(config_module().get("tools.ffmpeg"), "system")

    def test_a_file_in_the_current_folder_is_not_read(self) -> None:
        folder = self.root / "downloaded"
        folder.mkdir()
        for name in ("config.toml", "jzr.toml", ".jzr.toml"):
            (folder / name).write_text('[tools]\nffmpeg = "system"\n', encoding="utf-8")
        before = os.getcwd()
        os.chdir(folder)
        self.addCleanup(os.chdir, before)

        self.assert_empty(self.load())


class GetAndValuesTests(CoreCase):
    def test_get_gives_the_default_without_a_file(self) -> None:
        for key, default in DEFAULTS.items():
            with self.subTest(key=key):
                self.assertEqual(config_module().get(key), default)

    def test_get_gives_the_file_and_ignores_the_variables(self) -> None:
        self.write_config(EVERY_VALUE)
        variables = {
            "JZR_FFMPEG": "/v/ffmpeg",
            "JZR_YTDLP": "/v/yt-dlp",
            "JZR_SOFFICE": "/v/soffice",
            "JZR_NO_UPDATE_CHECK": "0",
            "JZR_PLAIN": "0",
        }
        with self.env(**variables):
            for key, value in SET_VALUES.items():
                with self.subTest(key=key):
                    self.assertEqual(config_module().get(key), value)

    def values(self, **variables: str) -> dict[str, tuple[object, str]]:
        with self.env(**variables):
            found = config_module().values()
        self.assertEqual(tuple(value.key for value in found), KEYS)
        return {value.key: (value.value, value.source) for value in found}

    def test_values_without_a_file_are_the_defaults(self) -> None:
        self.assertEqual(self.values(), {key: (v, "default") for key, v in DEFAULTS.items()})

    def test_values_from_the_file_say_config(self) -> None:
        self.write_config("[tools]\nffmpeg = 'system'\n[output]\nplain = true\n")
        found = self.values()
        self.assertEqual(found["tools.ffmpeg"], ("system", "config"))
        self.assertEqual(found["output.plain"], (True, "config"))
        self.assertEqual(found["tools.yt-dlp"], ("auto", "default"))

    def test_each_variable_wins_over_the_file_and_is_named(self) -> None:
        self.write_config(EVERY_VALUE)
        cases = [
            ("JZR_FFMPEG", "/v/ffmpeg", "tools.ffmpeg", "/v/ffmpeg"),
            ("JZR_FFPROBE", "/v/ffprobe", "tools.ffmpeg", "/v/ffprobe"),
            ("JZR_YTDLP", "/v/yt-dlp", "tools.yt-dlp", "/v/yt-dlp"),
            ("JZR_SOFFICE", "/v/soffice", "tools.libreoffice", "/v/soffice"),
            # A path variable holds a path, whatever it looks like.
            ("JZR_FFMPEG", "0", "tools.ffmpeg", "0"),
            ("JZR_NO_UPDATE_CHECK", "1", "updates.check", False),
            ("JZR_NO_UPDATE_CHECK", "yes", "updates.check", False),
            ("JZR_NO_UPDATE_CHECK", "0", "updates.check", True),
            ("JZR_PLAIN", "1", "output.plain", True),
            ("JZR_PLAIN", "false", "output.plain", True),
            ("JZR_PLAIN", "0", "output.plain", False),
        ]
        for variable, text, key, value in cases:
            with self.subTest(variable=variable, text=text):
                self.assertEqual(self.values(**{variable: text})[key], (value, variable))

    def test_the_first_variable_that_is_set_wins(self) -> None:
        found = self.values(JZR_FFMPEG="/v/ffmpeg", JZR_FFPROBE="/v/ffprobe")
        self.assertEqual(found["tools.ffmpeg"], ("/v/ffmpeg", "JZR_FFMPEG"))

    def test_an_empty_variable_counts_as_not_set(self) -> None:
        self.write_config(EVERY_VALUE)
        empty = dict.fromkeys(
            (
                "JZR_FFMPEG",
                "JZR_FFPROBE",
                "JZR_YTDLP",
                "JZR_SOFFICE",
                "JZR_NO_UPDATE_CHECK",
                "JZR_PLAIN",
            ),
            "",
        )
        found = self.values(**empty)
        for key, value in SET_VALUES.items():
            with self.subTest(key=key):
                self.assertEqual(found[key], (value, "config"))


class ParseValueTests(CoreCase):
    def parse(self, key: str, text: str) -> object:
        return config_module().parse_value(key, text)

    def assert_refused(self, key: str, text: str) -> str:
        config = config_module()
        with self.assertRaises(config.ConfigError) as caught:
            config.parse_value(key, text)
        return str(caught.exception)

    def test_the_choices_of_the_tool_settings(self) -> None:
        for key in ("tools.ffmpeg", "tools.yt-dlp"):
            for text in ("auto", "system", "jzr"):
                with self.subTest(key=key, text=text):
                    self.assertEqual(self.parse(key, text), text)
        self.assertEqual(self.parse("tools.libreoffice", "auto"), "auto")

    def test_an_absolute_path_that_exists_is_kept_as_typed(self) -> None:
        program = make_program(self.root / "tools", "ffmpeg")
        for key, typed in (
            ("tools.ffmpeg", str(program)),
            ("tools.ffmpeg", str(program.parent)),
            ("tools.yt-dlp", str(program)),
            ("tools.libreoffice", str(program)),
        ):
            with self.subTest(key=key, typed=typed):
                self.assertEqual(self.parse(key, typed), typed)

    def test_a_path_from_home_is_checked_expanded_and_kept_as_typed(self) -> None:
        program = make_program(self.home / "tools", "ffmpeg")
        typed = f"~/tools/{program.name}"
        self.assertEqual(self.parse("tools.ffmpeg", typed), typed)
        self.assert_refused("tools.ffmpeg", "~/tools/nothing")

    def test_other_text_is_refused_naming_the_setting_and_what_is_allowed(self) -> None:
        cases = [
            ("tools.ffmpeg", "x"),
            ("tools.ffmpeg", ""),
            ("tools.ffmpeg", str(self.root / "nothing")),
            ("tools.yt-dlp", "latest"),
            ("tools.libreoffice", "system"),
            ("tools.libreoffice", "jzr"),
        ]
        for key, text in cases:
            with self.subTest(key=key, text=text):
                message = self.assert_refused(key, text)
                self.assertIn(key, message)
                self.assertIn("auto", message)

    def test_a_relative_path_is_refused_although_it_exists(self) -> None:
        make_program(self.root / "tools", "ffmpeg")
        before = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, before)
        name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
        self.assertTrue(Path("tools", name).is_file())
        for key in ("tools.ffmpeg", "tools.yt-dlp", "tools.libreoffice"):
            with self.subTest(key=key):
                self.assert_refused(key, f"tools/{name}")

    def test_switches_take_the_usual_words_in_any_case(self) -> None:
        words = {
            True: ("true", "on", "yes", "1", "True", "ON", "Yes"),
            False: ("false", "off", "no", "0", "FALSE", "Off", "No"),
        }
        for key in ("updates.check", "updates.yt-dlp", "output.plain"):
            for value, texts in words.items():
                for text in texts:
                    with self.subTest(key=key, text=text):
                        self.assertIs(self.parse(key, text), value)

    def test_a_switch_refuses_other_words(self) -> None:
        for key in ("updates.check", "updates.yt-dlp", "output.plain"):
            for text in ("", "2", "maybe", "auto"):
                with self.subTest(key=key, text=text):
                    message = self.assert_refused(key, text)
                    self.assertIn(key, message)
                    self.assertIn("true or false", message)

    def test_an_unknown_setting_lists_the_settings(self) -> None:
        message = self.assert_refused("tools.ffmpg", "system")
        self.assertIn("unknown setting tools.ffmpg. Settings: " + ", ".join(KEYS), message)


class WriteTests(CoreCase):
    def set(self, key: str, value: object) -> Path:
        return config_module().set_value(key, value)

    def unset(self, key: str) -> bool:
        return config_module().unset_value(key)

    def test_set_makes_the_folder_and_the_file(self) -> None:
        deeper = self.root / "not" / "yet" / "there"
        with self.env(JZR_CONFIG_DIR=str(deeper)):
            path = self.set("tools.ffmpeg", "system")
            self.assertEqual(path, deeper / "config.toml")
            self.assertEqual(config_module().load().values, {"tools.ffmpeg": "system"})
        self.assertEqual(
            tomllib.loads(path.read_text(encoding="utf-8")), {"tools": {"ffmpeg": "system"}}
        )
        self.assertEqual([p.name for p in deeper.iterdir()], ["config.toml"])

    def test_a_given_environment_decides_where_it_is_written(self) -> None:
        other = self.root / "other"
        path = config_module().set_value(
            "output.plain", True, environ={"JZR_CONFIG_DIR": str(other)}
        )
        self.assertEqual(path, other / "config.toml")
        self.assertFalse(self.config_dir.exists())

    def test_every_setting_can_be_set_and_read_back(self) -> None:
        for key, value in SET_VALUES.items():
            self.set(key, value)
        config = config_module().load()
        self.assertEqual(config.values, SET_VALUES)
        self.assertEqual((config.problems, config.unknown), ((), ()))
        self.assertIs(self.config_data()["updates"]["check"], False)

    def test_comments_and_order_are_kept(self) -> None:
        self.write_config(
            "# my settings — мои\n"
            "[output]\n"
            "plain = false  # for the logs\n"
            "\n"
            "# the tools\n"
            "[tools]\n"
            'yt-dlp = "system"\n'
            'ffmpeg = "auto"  # changed later\n'
            "mine = 1\n"
        )
        self.set("tools.ffmpeg", "jzr")
        text = self.config_text()
        for kept in ("# my settings — мои", "# for the logs", "# the tools", "mine = 1"):
            self.assertIn(kept, text)
        self.assertEqual(
            self.config_data()["tools"], {"yt-dlp": "system", "ffmpeg": "jzr", "mine": 1}
        )
        self.assertLess(text.index("[output]"), text.index("[tools]"))
        self.assertLess(text.index("yt-dlp"), text.index("ffmpeg"))
        self.assertLess(text.index("ffmpeg"), text.index("mine"))

    def test_dotted_keys_and_inline_tables_stay_valid(self) -> None:
        cases = [
            'tools.ffmpeg = "auto"\n',
            'tools.ffmpeg = "auto"\n[output]\nplain = true\n',
            'tools = { ffmpeg = "auto" }\n',
        ]
        for text in cases:
            with self.subTest(text=text):
                self.write_config(text)
                self.set("tools.yt-dlp", "system")
                self.assertEqual(
                    self.config_data()["tools"], {"ffmpeg": "auto", "yt-dlp": "system"}
                )
                self.set("tools.ffmpeg", "jzr")
                self.assertEqual(self.config_data()["tools"]["ffmpeg"], "jzr")
                self.assertTrue(self.unset("tools.ffmpeg"))
                self.assertEqual(self.config_data()["tools"], {"yt-dlp": "system"})
                if "plain" in text:
                    self.assertEqual(self.config_data()["output"], {"plain": True})

    def test_a_bad_value_is_replaced(self) -> None:
        self.write_config('[tools]\nffmpeg = "x"\n')
        self.set("tools.ffmpeg", "system")
        self.assertEqual(config_module().load().problems, ())
        self.assertEqual(self.saved("tools", "ffmpeg"), "system")

    def test_a_byte_order_mark_and_windows_line_ends_survive_a_set(self) -> None:
        self.config_dir.mkdir()
        self.config_file.write_bytes(b'\xef\xbb\xbf# mine\r\n[tools]\r\nffmpeg = "auto"\r\n')
        self.set("tools.ffmpeg", "system")
        self.assertNotIn(b"\r\r", self.config_file.read_bytes())
        self.assertIn("# mine", self.config_text())
        self.assertEqual(config_module().load().values, {"tools.ffmpeg": "system"})

    def test_a_path_outside_ascii_comes_back_as_it_was(self) -> None:
        typed = str(self.root / "программы" / "ffmpeg")
        self.set("tools.ffmpeg", typed)
        self.assertEqual(config_module().get("tools.ffmpeg"), typed)

    def test_unset_removes_one_setting_and_keeps_the_rest(self) -> None:
        self.write_config('# mine\n[tools]\nffmpeg = "system"  # why\nyt-dlp = "jzr"\n')
        self.assertIs(self.unset("tools.ffmpeg"), True)
        self.assertEqual(self.config_data()["tools"], {"yt-dlp": "jzr"})
        self.assertIn("# mine", self.config_text())
        self.assertEqual(config_module().get("tools.ffmpeg"), "auto")

    def test_unset_of_what_is_not_set_is_false_and_changes_nothing(self) -> None:
        self.assertIs(self.unset("tools.ffmpeg"), False)
        self.assertFalse(self.config_file.exists())

        text = "# mine\n[tools]\nyt-dlp = 'jzr'\n"
        self.write_config(text)
        self.assertIs(self.unset("tools.ffmpeg"), False)
        self.assertIs(self.unset("updates.check"), False)
        self.assertEqual(self.config_text(), text)

    def test_a_file_that_is_not_toml_is_refused_and_left_as_it_was(self) -> None:
        text = '[tools\nffmpeg = "system"  # half written\n'
        self.write_config(text)
        config = config_module()
        with self.assertRaises(config.ConfigError) as caught:
            config.set_value("tools.ffmpeg", "jzr")
        self.assertIn(str(self.config_file), str(caught.exception))
        with self.assertRaises(config.ConfigError):
            config.unset_value("tools.ffmpeg")
        self.assertEqual(self.config_text(), text)
        self.assertEqual([p.name for p in self.config_dir.iterdir()], ["config.toml"])

    def test_a_folder_that_cannot_be_made_is_a_config_error(self) -> None:
        self.config_dir.write_bytes(b"a file where the folder should be")
        config = config_module()
        with self.assertRaises(config.ConfigError):
            config.set_value("tools.ffmpeg", "system")
        self.assertEqual(self.config_dir.read_bytes(), b"a file where the folder should be")

    def test_a_failed_write_leaves_the_old_file_and_no_temporary_one(self) -> None:
        self.set_tool("ffmpeg", "system")
        before = self.config_text()
        config = config_module()
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(config.ConfigError):
                config.set_value("tools.ffmpeg", "jzr")
        self.assertEqual(self.config_text(), before)
        self.assertEqual([p.name for p in self.config_dir.iterdir()], ["config.toml"])

    def link(self, target: Path) -> None:
        self.config_dir.mkdir(exist_ok=True)
        try:
            os.symlink(target, self.config_file)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"cannot make a symbolic link here: {error}")

    def test_a_symbolic_link_stays_and_its_target_is_written(self) -> None:
        dotfiles = self.root / "dotfiles"
        dotfiles.mkdir()
        target = dotfiles / "jzr.toml"
        target.write_text('# kept\n[tools]\nffmpeg = "auto"\n', encoding="utf-8")
        self.link(target)

        self.set("tools.ffmpeg", "system")

        self.assertTrue(self.config_file.is_symlink())
        written = target.read_text(encoding="utf-8")
        self.assertIn("# kept", written)
        self.assertEqual(tomllib.loads(written), {"tools": {"ffmpeg": "system"}})
        self.assertTrue(self.unset("tools.ffmpeg"))
        self.assertTrue(self.config_file.is_symlink())
        self.assertNotIn("system", target.read_text(encoding="utf-8"))

    def test_a_link_to_a_file_not_yet_there_makes_it(self) -> None:
        dotfiles = self.root / "dotfiles"
        dotfiles.mkdir()
        self.link(dotfiles / "jzr.toml")

        self.set("tools.ffmpeg", "system")

        self.assertTrue(self.config_file.is_symlink())
        self.assertTrue((dotfiles / "jzr.toml").is_file())


# A line of the template that sets something once its "#" is gone.
COMMENTED_LINE = re.compile(
    r"^#\s*(\[(?:tools|updates|output)\]\s*$|(?:(?:tools|updates|output)\.)?"
    r"(?:ffmpeg|yt-dlp|libreoffice|check|plain)\s*=.*$)"
)


class TemplateTests(CoreCase):
    def settings_set_by(self, text: str) -> list[str]:
        data = tomllib.loads(text)
        return [f"{section}.{key}" for section, table in data.items() for key in table]

    def test_it_is_valid_toml_with_nothing_set(self) -> None:
        self.assertEqual(self.settings_set_by(config_module().template()), [])
        self.write_config(config_module().template())
        config = config_module().load()
        self.assertEqual((config.values, config.problems, config.unknown), ({}, (), ()))

    def test_every_setting_is_there_commented_out(self) -> None:
        text = config_module().template()
        uncommented = "\n".join(
            match.group(1) if (match := COMMENTED_LINE.match(line)) else line
            for line in text.splitlines()
        )
        self.write_config(uncommented + "\n")
        config = config_module().load()
        self.assertEqual(sorted(config.values), sorted(KEYS), uncommented)
        self.assertEqual((config.problems, config.unknown), ((), ()), uncommented)

    def test_it_can_be_edited_by_set(self) -> None:
        self.write_config(config_module().template())
        config_module().set_value("tools.ffmpeg", "system")
        self.assertEqual(config_module().load().values, {"tools.ffmpeg": "system"})


if __name__ == "__main__":
    unittest.main()
