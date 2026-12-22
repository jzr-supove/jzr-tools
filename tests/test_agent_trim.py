"""Acceptance tests for docs/features/agent-trim/spec.md: what the agent skills leave out.

13 commands (file rename; uuid, password, random int/pick/shuffle; hash, timestamp, text
base64/url/slug/diff, data json) stay in the CLI and are left out of the skills. The MCP
side of the same rule is in test_mcp_tools.py and test_mcp_server.py.

Everything is checked through the public build (`build()`, `skill_text()`, `command_map()`) and
through the committed skill files, never through the name of a constant in the code.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

import click
from click.testing import CliRunner

import jzr_tools
from jzr_tools.cli import app

REPO = Path(jzr_tools.__file__).resolve().parents[2]
PACKAGED = Path(jzr_tools.__file__).resolve().parent / "data" / "skill"
PLUGIN_SKILLS = REPO / "plugins" / "jzr" / "skills"
DOCS = REPO / "docs"
SKILL_NAMES = ("jzr-media", "jzr-pdf", "jzr-data", "jzr-system")

LEFT_OUT = (
    "file rename",
    "uuid",
    "password",
    "random int",
    "random pick",
    "random shuffle",
    "hash",
    "timestamp",
    "text base64",
    "text url",
    "text slug",
    "text diff",
    "data json",
)
EMPTIED_GROUPS = ("file", "text", "random")
DATA_COMMANDS = {"data convert", "jwt", "env compare", "env example"}
# Words the jzr-data description must no longer promise (spec, acceptance 3).
BANNED_IN_DESCRIPTION = ("renam", "hash", "uuid", "password", "timestamp", "slug", "base64")

# A command named in a skill: `jzr <path>` as a code span, a heading, or a rule.
_NAMES = "|".join(re.escape(path) for path in LEFT_OUT)
LEFT_OUT_MENTION = re.compile(
    rf"\bjzr (?:{_NAMES})\b"  # `jzr uuid --count N`, `jzr file rename`, ...
    r"|\bjzr (?:file|text|random)\b"  # the groups that have nothing left
    r"|(?m:^### (?:file|text|random)$)"  # their headings in SKILL.md
    r"|(?m:^# jzr (?:file|text|random)$)"  # the title of their reference files
)


def _skills():
    return importlib.import_module("jzr_tools.commands._skill_text")


def _mentions(text: str) -> list[str]:
    return [match.group(0) for match in LEFT_OUT_MENTION.finditer(text)]


def _spans(text: str) -> list[str]:
    """The code span of every line of the command list (not of the rules after it)."""
    if "## Commands" in text and "## Rules" in text:
        text = text[text.index("## Commands") : text.index("## Rules")]
    return re.findall(r"(?m)^- `(jzr [^`]+)`", text)


def _paths_listed(text: str) -> set[str]:
    """The command paths a SKILL.md lists: the longest known path each span starts with."""
    known = [entry.path for entry in _skills().entries()]
    found = set()
    for span in _spans(text):
        owners = [p for p in known if span == f"jzr {p}" or span.startswith(f"jzr {p} ")]
        found.add(max(owners, key=len) if owners else span)
    return found


def _rules(text: str) -> str:
    return text[text.index("## Rules") :]


def _description(text: str) -> str:
    match = re.search(r"(?m)^description: (.+)$", text)
    assert match, "no description in the front matter"
    return match.group(1)


def _files(folder: Path) -> dict[str, str]:
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(folder.rglob("*.md"))
        if "__pycache__" not in path.parts
    }


class Hermetic(unittest.TestCase):
    """No binding of the user's own may reach a built text."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.config = tempfile.TemporaryDirectory(prefix="jzr-agent-trim-")
        cls.patched = mock.patch.dict(os.environ, {"JZR_CONFIG_DIR": cls.config.name})
        cls.patched.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.patched.stop()
        cls.config.cleanup()


class MatcherTests(unittest.TestCase):
    """The patterns below must be able to fail, or the tests that use them prove nothing."""

    def test_every_left_out_command_is_found_as_a_code_span_a_rule_or_a_heading(self) -> None:
        for path in LEFT_OUT:
            with self.subTest(path=path):
                self.assertTrue(_mentions(f"- `jzr {path} --json` - does it"), path)
                self.assertTrue(_mentions(f"Run `jzr {path}` first."), path)
        for group in EMPTIED_GROUPS:
            with self.subTest(group=group):
                self.assertTrue(_mentions(f"### {group}\n- x"))
                self.assertTrue(_mentions(f"# jzr {group}\n"))

    def test_the_commands_that_stay_are_not_found(self) -> None:
        for text in (
            "- `jzr data convert [FILE] --types` - Convert data.",
            "- `jzr jwt [TOKEN] --json` - Decode.",
            "- `jzr env compare A B` - Compare.",
            "### data\n### tools\n### env\n",
            "`jzr host procs`, `jzr image compress`, `jzr pdf text`",
        ):
            with self.subTest(text=text):
                self.assertEqual(_mentions(text), [])


class BuiltSkillTests(Hermetic):
    """Acceptance 1 to 3: what build() makes."""

    built: dict[str, dict[str, str]]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.built = _skills().build()

    def test_no_file_of_any_skill_names_a_left_out_command(self) -> None:
        checked = 0
        for name, files in self.built.items():
            for path, text in files.items():
                checked += 1
                with self.subTest(skill=name, file=path):
                    self.assertEqual(_mentions(text), [])
        self.assertGreater(checked, 15)

    def test_the_installers_four_skills_are_still_built_by_name(self) -> None:
        self.assertEqual(tuple(self.built), SKILL_NAMES)
        self.assertEqual(tuple(_skills().SKILLS), SKILL_NAMES)

    def test_jzr_data_lists_exactly_data_convert_jwt_env_compare_and_env_example(self) -> None:
        text = self.built["jzr-data"]["SKILL.md"]

        listed = _paths_listed(text)

        self.assertEqual(listed, DATA_COMMANDS)
        self.assertEqual(len(_spans(text)), len(DATA_COMMANDS), "a command is listed twice")

    def test_the_command_list_has_a_heading_for_each_group_that_has_a_command_left(self) -> None:
        text = self.built["jzr-data"]["SKILL.md"]

        headings = re.findall(r"(?m)^### (.*)$", text)
        self.assertEqual(sorted(headings), ["data", "env", "tools"])

    def test_no_skill_lists_a_group_that_has_nothing_left(self) -> None:
        for name, files in self.built.items():
            with self.subTest(skill=name):
                for group in EMPTIED_GROUPS:
                    self.assertNotIn(f"### {group}", files["SKILL.md"])

    def test_jzr_data_has_a_reference_file_for_data_tools_and_env_only(self) -> None:
        self.assertEqual(
            set(self.built["jzr-data"]),
            {"SKILL.md", "reference/data.md", "reference/tools.md", "reference/env.md"},
        )

    def test_no_skill_has_a_reference_file_for_file_text_or_random(self) -> None:
        for name, files in self.built.items():
            for group in EMPTIED_GROUPS:
                with self.subTest(skill=name, group=group):
                    self.assertNotIn(f"reference/{group}.md", files)

    def test_the_tools_reference_documents_jwt_only(self) -> None:
        text = self.built["jzr-data"]["reference/tools.md"]

        self.assertEqual(re.findall(r"(?m)^## (.*)$", text), ["jzr jwt"])
        self.assertTrue(text.startswith("# jzr top-level commands"))

    def test_the_data_reference_documents_data_convert_only(self) -> None:
        text = self.built["jzr-data"]["reference/data.md"]

        self.assertEqual(re.findall(r"(?m)^## (.*)$", text), ["jzr data convert"])

    def test_the_env_reference_keeps_both_its_commands(self) -> None:
        text = self.built["jzr-data"]["reference/env.md"]

        self.assertEqual(re.findall(r"(?m)^## (.*)$", text), ["jzr env compare", "jzr env example"])

    def test_the_other_skills_still_have_every_reference_file_they_had(self) -> None:
        self.assertEqual(
            set(self.built["jzr-media"]),
            {"SKILL.md"}
            | {
                f"reference/{g}.md"
                for g in ("image", "video", "audio", "ffmpeg", "download", "transcript", "ytdlp")
            },
        )
        self.assertEqual(
            set(self.built["jzr-pdf"]), {"SKILL.md", "reference/pdf.md", "reference/doc.md"}
        )
        self.assertEqual(
            set(self.built["jzr-system"]),
            {"SKILL.md"} | {f"reference/{g}.md" for g in ("port", "host", "bind", "completion")},
        )

    def test_the_jzr_data_description_promises_none_of_the_left_out_jobs(self) -> None:
        description = _description(self.built["jzr-data"]["SKILL.md"]).lower()

        self.assertEqual(description, _skills().SKILLS["jzr-data"].description.lower())
        for word in BANNED_IN_DESCRIPTION:
            with self.subTest(word=word):
                self.assertNotIn(word, description)

    def test_the_jzr_data_description_still_says_what_the_skill_is_for(self) -> None:
        description = _description(self.built["jzr-data"]["SKILL.md"]).lower()

        self.assertTrue(description.startswith("run the jzr command line"), description)
        for word in ("convert", "jwt"):
            with self.subTest(word=word):
                self.assertIn(word, description)

    def test_the_rules_of_jzr_data_name_none_of_the_left_out_jobs(self) -> None:
        rules = _rules(self.built["jzr-data"]["SKILL.md"])
        lowered = rules.lower()

        for word in ("rename", "data json", "text diff", "quote regex", "template"):
            with self.subTest(word=word):
                self.assertNotIn(word, lowered)
        self.assertNotIn("`-y`", rules)
        self.assertNotIn(" -w", rules)

    def test_the_rules_of_jzr_data_that_stay_still_say_so(self) -> None:
        rules = _rules(self.built["jzr-data"]["SKILL.md"])

        self.assertIn("--secret-env", rules)
        self.assertIn("--types", rules)
        self.assertIn("jzr data convert", rules)
        (exit_rule,) = [
            line for line in rules.splitlines() if line.startswith("- ") and "env compare" in line
        ]
        self.assertRegex(exit_rule, r"exits? 1")
        self.assertRegex(exit_rule, r"\b2\b")

    def test_the_skill_text_of_every_skill_is_what_build_made(self) -> None:
        for name in SKILL_NAMES:
            with self.subTest(skill=name):
                self.assertEqual(_skills().skill_text(name), self.built[name]["SKILL.md"])

    def test_a_command_map_of_every_group_lists_only_what_agents_get(self) -> None:
        text = _skills().command_map(["data", "text", "tools", "random", "env", "file"])

        self.assertEqual(_mentions(text), [])
        self.assertEqual(_paths_listed(text), DATA_COMMANDS)

    def test_a_reference_file_is_only_made_for_a_group_with_a_command_left(self) -> None:
        for group in ("data", "tools", "env"):
            with self.subTest(group=group):
                self.assertTrue(_skills().reference(group).startswith("# jzr"))
        for group in EMPTIED_GROUPS:
            with self.subTest(group=group), self.assertRaises((KeyError, ValueError)):
                _skills().reference(group)


class CommittedFilesTests(unittest.TestCase):
    """Acceptance 1 and 2 for the files that ship: the packaged skills and the plugin copies."""

    def folders(self) -> list[tuple[str, Path]]:
        folders = [("packaged", PACKAGED)]
        if PLUGIN_SKILLS.is_dir():
            folders.append(("plugin", PLUGIN_SKILLS))
        return folders

    def test_no_committed_skill_file_names_a_left_out_command(self) -> None:
        checked = 0
        for where, folder in self.folders():
            for name in SKILL_NAMES:
                for path, text in _files(folder / name).items():
                    checked += 1
                    with self.subTest(where=where, skill=name, file=path):
                        self.assertEqual(_mentions(text), [])
        self.assertGreater(checked, 15)

    def test_the_committed_jzr_data_folders_hold_no_reference_for_the_emptied_groups(self) -> None:
        for where, folder in self.folders():
            with self.subTest(where=where):
                self.assertEqual(
                    set(_files(folder / "jzr-data")),
                    {"SKILL.md", "reference/data.md", "reference/tools.md", "reference/env.md"},
                )

    def test_the_committed_jzr_data_skill_lists_exactly_its_four_commands(self) -> None:
        for where, folder in self.folders():
            with self.subTest(where=where):
                text = (folder / "jzr-data" / "SKILL.md").read_text(encoding="utf-8")
                self.assertEqual(_paths_listed(text), DATA_COMMANDS)

    def test_the_committed_jzr_data_description_promises_none_of_the_left_out_jobs(self) -> None:
        for where, folder in self.folders():
            with self.subTest(where=where):
                text = (folder / "jzr-data" / "SKILL.md").read_text(encoding="utf-8")
                description = _description(text).lower()
                for word in BANNED_IN_DESCRIPTION:
                    self.assertNotIn(word, description)


class BuildGuardTests(Hermetic):
    """Acceptance 4 of the spec's Rule and acceptance 6: a new command still forces a choice."""

    def build_with(self, *entries):
        module = _skills()
        listed = [*module.entries(), *entries]
        examples = importlib.import_module("jzr_tools.commands._skill_examples").EXAMPLES
        fake_examples = {
            entry.path: [(f"jzr {entry.path}", "Run the new command")] for entry in entries
        }
        with (
            mock.patch.object(module, "entries", lambda: listed),
            mock.patch("jzr_tools.commands._tree.entries", lambda: listed),
            mock.patch.dict(examples, fake_examples),
        ):
            return module.build()

    def test_the_real_tree_builds_although_three_groups_have_nothing_left(self) -> None:
        built = _skills().build()

        self.assertEqual(tuple(built), SKILL_NAMES)

    def test_a_command_in_a_group_that_is_in_no_skill_fails_the_build_and_the_error_names_it(
        self,
    ) -> None:
        extra = _skills().Entry(("zzzgroup", "go"), click.Command("go", help="Go."))

        with self.assertRaises(ValueError) as caught:
            self.build_with(extra)

        self.assertIn("zzzgroup", str(caught.exception))

    def test_a_new_command_is_either_refused_or_listed_never_dropped_in_silence(self) -> None:
        # In a group the build left out whole (file, text, random) and in the groups it keeps:
        # the new command is not one of the 13, so it must be in a skill or the build must fail.
        for names in (("file", "shred"), ("text", "reverse"), ("random", "coin"), ("zzznew",)):
            path = " ".join(names)
            extra = _skills().Entry(names, click.Command(names[-1], help="A new command."))
            with self.subTest(command=path):
                try:
                    built = self.build_with(extra)
                except ValueError as error:
                    self.assertTrue(
                        path in str(error) or names[0] in str(error),
                        f"the error does not say which command: {error}",
                    )
                    continue
                spans = [span for files in built.values() for span in _spans(files["SKILL.md"])]
                self.assertTrue(
                    any(span == f"jzr {path}" or span.startswith(f"jzr {path} ") for span in spans),
                    f"{path} is in no skill and the build did not fail",
                )


class CliStillRunsTests(Hermetic):
    """Acceptance 5: every left-out command still runs from the CLI as before.

    The commands have their own test files; this is the check that none of them was cut.
    """

    runner = CliRunner()

    def invoke(self, *args: str, input: str | None = None):  # noqa: A002
        return self.runner.invoke(app, list(args), input=input, prog_name="jzr")

    def test_each_command_still_has_help(self) -> None:
        for path in LEFT_OUT:
            with self.subTest(path=path):
                result = self.invoke(*path.split(), "--help")

                self.assertEqual(result.exit_code, 0, result.output)
                self.assertIn(f"Usage: jzr {path}", result.output)

    def test_jzr_help_still_lists_the_commands_and_groups(self) -> None:
        result = self.invoke("--help")

        self.assertEqual(result.exit_code, 0, result.output)
        commands = {line.split()[0] for line in result.output.splitlines() if line.startswith("  ")}
        for name in ("file", "uuid", "password", "random", "hash", "timestamp", "text", "data"):
            with self.subTest(command=name):
                self.assertIn(name, commands)

    def test_a_few_of_them_still_do_their_job(self) -> None:
        cases = (
            (
                ("hash", "--text", "abc"),
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            ),
            (("text", "base64", "abc"), "YWJj"),
            (("text", "url", "a b"), "a%20b"),
            (("text", "slug", "Hello, World!"), "hello-world"),
            (("random", "int", "7", "7"), "7"),
            (("timestamp", "0", "--utc"), "1970-01-01T00:00:00Z"),
        )
        for args, wanted in cases:
            with self.subTest(args=args):
                result = self.invoke(*args)

                self.assertEqual(result.exit_code, 0, result.output)
                self.assertIn(wanted, result.output)

    def test_uuid_and_password_still_make_values(self) -> None:
        uuids = self.invoke("uuid", "--count", "2")
        password = self.invoke("password", "--length", "20")

        self.assertEqual(uuids.exit_code, 0, uuids.output)
        self.assertEqual(len(uuids.output.split()), 2)
        self.assertEqual(password.exit_code, 0, password.output)
        self.assertEqual(len(password.output.strip()), 20)

    def test_random_pick_and_shuffle_still_use_their_items(self) -> None:
        picked = self.invoke("random", "pick", "a", "b", "c", "--count", "3")
        shuffled = self.invoke("random", "shuffle", "a", "b", "c")

        self.assertEqual(sorted(picked.output.split()), ["a", "b", "c"], picked.output)
        self.assertEqual(sorted(shuffled.output.split()), ["a", "b", "c"], shuffled.output)

    def test_text_diff_still_exits_1_on_a_difference(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "old.txt"
            new = Path(tmp) / "new.txt"
            old.write_text("one\ntwo\n", encoding="utf-8")
            new.write_text("one\nzwei\n", encoding="utf-8")

            different = self.invoke("text", "diff", str(old), str(new))
            same = self.invoke("text", "diff", str(old), str(old))

        self.assertEqual(different.exit_code, 1, different.output)
        self.assertIn("-two", different.output)
        self.assertEqual(same.exit_code, 0, same.output)

    def test_data_json_still_formats_and_file_rename_still_plans_then_applies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data = folder / "d.json"
            data.write_text('{"b":1}', encoding="utf-8")
            (folder / "f1.txt").write_text("1", encoding="utf-8")

            shown = self.invoke("data", "json", str(data), "--indent", "2")
            plan = self.invoke("file", "rename", "--prefix", "x_", str(folder / "f1.txt"))
            after_plan = (folder / "f1.txt").exists()
            applied = self.invoke(
                "file", "rename", "--prefix", "x_", "--apply", str(folder / "f1.txt")
            )
            moved = (folder / "x_f1.txt").exists()

        self.assertEqual(shown.exit_code, 0, shown.output)
        self.assertEqual(json.loads(shown.output), {"b": 1})
        self.assertEqual(plan.exit_code, 0, plan.output)
        self.assertTrue(after_plan, "the plan renamed the file")
        self.assertEqual(applied.exit_code, 0, applied.output)
        self.assertTrue(moved, applied.output)


class DocsTests(unittest.TestCase):
    """The docs describe the trimmed set and say why (spec, Rule 5)."""

    def test_the_agents_page_does_not_offer_the_left_out_tools_or_skill_commands(self) -> None:
        text = (DOCS / "ai-agents.md").read_text(encoding="utf-8")
        removed = (
            "file_rename",
            "file_rename_apply",
            "uuid",
            "password",
            "random_int",
            "random_pick",
            "random_shuffle",
            "hash",
            "timestamp",
            "text_base64",
            "text_url",
            "text_slug",
            "text_diff",
            "data_json",
        )

        for name in removed:
            with self.subTest(tool=name):
                self.assertNotIn(f"`{name}`", text)

    def test_the_jzr_data_row_names_only_the_groups_that_are_left(self) -> None:
        text = (DOCS / "ai-agents.md").read_text(encoding="utf-8")
        (row,) = [line for line in text.splitlines() if line.startswith("| `jzr-data`")]

        tokens = set(re.findall(r"`([^`]+)`", row))

        self.assertIn("jwt", tokens)
        self.assertEqual(
            tokens & {"text", "file", "random", "hash", "timestamp", "uuid", "password"}, set()
        )

    def test_the_destructive_row_keeps_the_two_tools_that_stay(self) -> None:
        text = (DOCS / "ai-agents.md").read_text(encoding="utf-8")
        (row,) = [line for line in text.splitlines() if line.startswith("| Destructive")]

        self.assertIn("`audio_tags_edit`", row)
        self.assertIn("`port_kill`", row)

    def test_one_sentence_says_small_jobs_are_left_out_on_purpose(self) -> None:
        text = (DOCS / "ai-agents.md").read_text(encoding="utf-8")

        self.assertRegex(text, r"(?i)standard tools")

    def test_the_picture_does_not_show_the_left_out_examples(self) -> None:
        svg = (DOCS / "assets" / "agents.svg").read_text(encoding="utf-8")

        self.assertNotRegex(svg, r"\b(hash|diff|rename)\b")
        self.assertIn("port", svg)


if __name__ == "__main__":
    unittest.main()
