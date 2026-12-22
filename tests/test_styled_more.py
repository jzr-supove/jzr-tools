"""Progress bars, and the styled form of the port, formats, agent, completion and host clean output.

The bar is a piece of ``jzr_tools.terminal.Terminal``; the progress lines of
``jzr video`` / ``jzr audio`` and ``jzr download`` draw it when stderr is a
terminal. The command rows run with FORCE_COLOR=1 and NO_COLOR=1, so the
output is styled without colour codes and without a width limit, and the
expected text is built from the same pieces. Piped output (no variables) must
keep the old text, and JZR_PLAIN=1 turns the styling off even when colour is
forced.
"""

from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import re
import shutil
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import test_completion_install_cli as cic  # noqa: E402
import test_host_clean_cli as hcc  # noqa: E402
import test_piped_output as po  # noqa: E402
import test_styled_output as st  # noqa: E402
from jzr_tools.cli import app  # noqa: E402
from jzr_tools.commands import _media, download  # noqa: E402
from jzr_tools.core import network as core_network  # noqa: E402
from jzr_tools.core.display import display_width  # noqa: E402
from jzr_tools.core.ffmpeg import Progress  # noqa: E402
from jzr_tools.core.media import format_size, format_time  # noqa: E402
from jzr_tools.core.ytdlp import ProgressEvent  # noqa: E402
from jzr_tools.frame import draw_frame  # noqa: E402
from jzr_tools.terminal import Terminal  # noqa: E402
from media_fixtures import HAVE_FFMPEG  # noqa: E402
import no_user_settings  # noqa: E402, F401

T = Terminal(styled=True, color=False, ascii=False, width=None)
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
STYLED_ENV = {"FORCE_COLOR": "1", "NO_COLOR": "1"}
PLAIN_ENV = {"JZR_PLAIN": "1", "FORCE_COLOR": "1"}
SWITCHES = ("FORCE_COLOR", "NO_COLOR", "JZR_PLAIN")


# --- Terminal.progress ------------------------------------------------------


class ProgressBarTests(unittest.TestCase):
    ASCII = Terminal(styled=True, color=False, ascii=True, width=None)
    COLOUR = Terminal(styled=True, color=True, ascii=False, width=None)

    def test_empty_partial_and_full_bars_are_twenty_cells(self) -> None:
        self.assertEqual("░" * 20, T.progress(0))
        self.assertEqual("█" * 8 + "░" * 12, T.progress(0.42))
        self.assertEqual("█" * 20, T.progress(1))

    def test_the_filled_part_is_rounded_to_the_nearest_cell(self) -> None:
        self.assertEqual("█" + "░" * 19, T.progress(0.03))
        self.assertEqual("█" * 10 + "░" * 10, T.progress(0.5))
        self.assertEqual("█" * 19 + "░", T.progress(0.96))

    def test_values_outside_zero_to_one_are_clamped(self) -> None:
        self.assertEqual(T.progress(0), T.progress(-0.5))
        self.assertEqual(T.progress(1), T.progress(1.7))

    def test_ascii_bar_is_bracketed_with_hashes_and_dots(self) -> None:
        self.assertEqual("[" + "." * 20 + "]", self.ASCII.progress(0))
        self.assertEqual("[" + "#" * 8 + "." * 12 + "]", self.ASCII.progress(0.42))
        self.assertEqual("[" + "#" * 20 + "]", self.ASCII.progress(1))
        self.assertEqual(self.ASCII.progress(1), self.ASCII.progress(3))
        self.assertEqual(self.ASCII.progress(0), self.ASCII.progress(-1))

    def test_colour_only_adds_codes(self) -> None:
        for fraction in (0, 0.03, 0.42, 0.95, 1):
            with self.subTest(fraction=fraction):
                self.assertEqual(T.progress(fraction), ANSI.sub("", self.COLOUR.progress(fraction)))

    def test_the_filled_part_is_green_and_the_empty_part_dim(self) -> None:
        bar = self.COLOUR.progress(0.42)
        self.assertIn("\x1b[32m" + "█" * 8 + "\x1b[0m", bar)
        self.assertIn("\x1b[2m" + "░" * 12 + "\x1b[0m", bar)

    def test_a_nearly_finished_bar_is_not_red_or_yellow(self) -> None:
        for fraction in (0.1, 0.75, 0.95, 0.99, 1):
            with self.subTest(fraction=fraction):
                bar = self.COLOUR.progress(fraction)
                self.assertNotIn("\x1b[31m", bar)
                self.assertNotIn("\x1b[33m", bar)
                self.assertIn("\x1b[32m", bar)


# --- the progress lines -----------------------------------------------------


class FakeTerminal(io.StringIO):
    """A stderr that says it is a terminal and can show any character."""

    def isatty(self) -> bool:
        return True

    @property
    def encoding(self) -> str:  # type: ignore[override]
        return "utf-8"


def drive(make, events, *, columns: int, env: dict[str, str]) -> str:  # noqa: ANN001
    """Feed ``events`` to a progress line on a terminal ``columns`` wide.

    Returns what the last update left on the row: the text after the last
    carriage return, without trailing spaces.
    """
    kept = {key: value for key, value in os.environ.items() if key not in SWITCHES}
    written: list[str] = []

    def echo(message: object = None, *args: object, **kwargs: object) -> None:
        written.append("" if message is None else str(message))

    fake = FakeTerminal()
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.dict(os.environ, {**kept, **env}, clear=True))
        stack.enter_context(mock.patch("sys.stderr", fake))
        stack.enter_context(mock.patch("click.get_text_stream", return_value=fake))
        stack.enter_context(
            mock.patch("shutil.get_terminal_size", return_value=os.terminal_size((columns, 24)))
        )
        stack.enter_context(mock.patch("click.echo", side_effect=echo))
        line = make()
        for event in events:
            line(event)
    text = "".join(written) or fake.getvalue()
    return text.split("\r")[-1].rstrip(" ")


MEDIA_KNOWN = Progress(step=1, steps=1, seconds=12.0, fraction=0.42, speed=3.1)
MEDIA_UNKNOWN = Progress(step=1, steps=1, seconds=12.0, fraction=None, speed=None)
MEDIA_COMPACT = Progress(step=1, steps=1, seconds=12.0, fraction=0.42, speed=None)
DOWNLOAD_KNOWN = ProgressEvent("downloading", 4_200_000, 10_000_000, 1_000_000.0, 6.0)
DOWNLOAD_UNKNOWN = ProgressEvent("downloading", 1_000_000, None, 500_000.0, None)

MEDIA_PLAIN_KNOWN = f"{0.42:4.0%}  3.1x  {format_time(12.0 * (1 / 0.42 - 1) / 3.1)} left"
DOWNLOAD_PLAIN_KNOWN = (
    f"{0.42:4.0%}  {format_size(4_200_000)} of {format_size(10_000_000)}  "
    f"{format_size(1_000_000)}/s  {format_time(6.0)} left"
)
DOWNLOAD_PLAIN_UNKNOWN = f"{format_size(1_000_000)}  {format_size(500_000)}/s"

LINES = {
    "ProgressLine": {
        "make": lambda label: _media.ProgressLine(label),
        "known": MEDIA_KNOWN,
        "unknown": MEDIA_UNKNOWN,
        "plain_known": MEDIA_PLAIN_KNOWN,
        "plain_unknown": f"{format_time(12.0)}",
    },
    "_DownloadProgress": {
        "make": lambda label: download._DownloadProgress(label),
        "known": DOWNLOAD_KNOWN,
        "unknown": DOWNLOAD_UNKNOWN,
        "plain_known": DOWNLOAD_PLAIN_KNOWN,
        "plain_unknown": DOWNLOAD_PLAIN_UNKNOWN,
    },
}


class ProgressLineTests(unittest.TestCase):
    @property
    def BAR(self) -> str:  # noqa: N802
        return T.progress(0.42)

    def run_line(
        self, kind: str, which: str, *, label: str = "name", columns: int = 100, env=None
    ) -> str:  # noqa: ANN001
        kit = LINES[kind]
        return drive(
            lambda: kit["make"](label), [kit[which]], columns=columns, env=env or STYLED_ENV
        )

    def test_plain_form_is_label_percentage_and_rate_without_a_bar(self) -> None:
        for kind, kit in LINES.items():
            with self.subTest(kind=kind):
                text = self.run_line(kind, "known", env={"JZR_PLAIN": "1"})
                self.assertEqual(f"name  {kit['plain_known']}", text)

    def test_plain_form_without_a_known_fraction(self) -> None:
        for kind, kit in LINES.items():
            with self.subTest(kind=kind):
                text = self.run_line(kind, "unknown", env={"JZR_PLAIN": "1"})
                self.assertEqual(f"name  {kit['plain_unknown']}", text)

    def test_the_bar_comes_straight_after_the_label_and_before_the_percentage(self) -> None:
        for kind in LINES:
            with self.subTest(kind=kind):
                text = self.run_line(kind, "known")
                self.assertTrue(text.startswith(f"name  {self.BAR}"), text)
                after = text.split(self.BAR, 1)[1]
                self.assertTrue(after.startswith("  "), text)
                self.assertTrue(after.lstrip().startswith("42%"), text)

    def test_the_bar_adds_nothing_else_to_the_line(self) -> None:
        for kind in LINES:
            with self.subTest(kind=kind):
                plain = self.run_line(kind, "known", env={"JZR_PLAIN": "1"})
                styled = self.run_line(kind, "known")
                self.assertEqual(plain.split(), styled.replace(self.BAR, "").split())

    def test_a_fraction_that_is_not_known_gets_no_bar(self) -> None:
        for kind in LINES:
            with self.subTest(kind=kind):
                styled = self.run_line(kind, "unknown")
                plain = self.run_line(kind, "unknown", env={"JZR_PLAIN": "1"})
                self.assertEqual(plain, styled)
                self.assertNotIn("█", styled)
                self.assertNotIn("░", styled)

    def test_plain_wins_over_forced_colour(self) -> None:
        for kind in LINES:
            with self.subTest(kind=kind):
                text = self.run_line(kind, "known", env=PLAIN_ENV)
                self.assertNotIn("█", text)
                self.assertNotIn("░", text)

    def test_the_visible_line_fits_the_terminal_whatever_the_label(self) -> None:
        labels = {
            "ascii": "x" * 200,
            "wide characters": "日本語" * 40,
            "a long path": "folder/" * 30 + "movie.mp4",
        }
        # The status and the bar are never cut, so 40 columns is tried only with
        # events whose status and bar fit by themselves.
        events = (
            ("ProgressLine", "known", 80),
            ("ProgressLine", "unknown", 80),
            ("ProgressLine", "compact", 40),
            ("ProgressLine", "unknown", 40),
            ("_DownloadProgress", "known", 80),
            ("_DownloadProgress", "unknown", 80),
            ("_DownloadProgress", "unknown", 40),
        )
        for kind, which, columns in events:
            for label_name, label in labels.items():
                with self.subTest(kind=kind, label=label_name, columns=columns, fraction=which):
                    kit = LINES[kind]
                    event = MEDIA_COMPACT if which == "compact" else kit[which]
                    text = drive(
                        lambda: kit["make"](label), [event], columns=columns, env=STYLED_ENV
                    )
                    self.assertLessEqual(display_width(text), columns - 1, text)

    def test_a_short_label_is_kept_whole_with_the_bar_at_80_columns(self) -> None:
        for kind in LINES:
            with self.subTest(kind=kind):
                text = self.run_line(kind, "known", label="holiday.mp4", columns=80)
                self.assertTrue(text.startswith("holiday.mp4  " + self.BAR), text)


# --- command rows -----------------------------------------------------------


def _empty(folder: Path) -> None:
    for child in folder.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink()


def no_marks(test: unittest.TestCase, steps: list[tuple[str, str, int]]) -> None:
    for out, err, _ in steps:
        for text in (out, err):
            for mark in po.STYLE_MARKS:
                test.assertNotIn(mark, text, f"piped output holds {mark!r}")


class Rows(st.Styled):
    """Runs a list of steps three ways, each in an emptied world."""

    def reset_world(self) -> None:
        for folder in (self.home, self.data, self.config, self.work):
            _empty(folder)

    def step(self, args: list[str], env: dict[str, str]) -> tuple[str, str, int]:
        result = self.run_jzr(" ".join(args), args, env=env)
        return result.stdout, result.stderr, result.exit_code

    def trio(self, scenario):  # noqa: ANN001, ANN201
        runs = {}
        for name, env in (("piped", {}), ("plain", PLAIN_ENV), ("styled", STYLED_ENV)):
            self.reset_world()
            runs[name] = scenario(env)
        piped, plain, styled = runs["piped"], runs["plain"], runs["styled"]
        self.assertEqual(piped, plain, "JZR_PLAIN=1 with FORCE_COLOR=1 differs from the piped form")
        no_marks(self, piped)
        for out, err, _ in styled:
            self.assertNotIn("\x1b", out)
            self.assertNotIn("\x1b", err)
        return piped, styled

    def assert_steps(self, styled, expected) -> None:  # noqa: ANN001
        self.assertEqual(len(expected), len(styled))
        for index, (got, want) in enumerate(zip(styled, expected)):
            with self.subTest(step=index):
                self.assertEqual(want[0], got[0], "stdout")
                self.assertEqual(want[1], got[1], "stderr")
                self.assertEqual(want[2], got[2], "exit code")


# -- port show PORT -----------------------------------------------------------


class PortShowRows(Rows):
    HEADER = ["PID", "NAME", "PROTO", "ADDRESS", "STATE"]
    NODE = [
        core_network.PortOwner(4321, "node.exe", "tcp", "0.0.0.0", 3000, "LISTEN"),
        core_network.PortOwner(4321, "node.exe", "tcp", "::", 3000, "LISTEN"),
    ]
    ODD = [core_network.PortOwner(None, "svc", "udp", "127.0.0.1", 5353, "NONE")]

    def scenario(self, args: list[str], owners: dict[int, list]):  # noqa: ANN201
        def run(env):  # noqa: ANN001, ANN202
            with mock.patch(
                "jzr_tools.commands.network.list_port_owners",
                side_effect=lambda port: owners.get(port, []),
            ):
                return [self.step(["port", "show", *args], env)]

        return run

    def test_a_port_with_sockets_is_one_table(self) -> None:
        piped, styled = self.trio(self.scenario(["3000"], {3000: self.NODE}))
        self.assertIn("PID 4321 (node.exe) TCP 0.0.0.0:3000 LISTEN", piped[0][0])
        table = T.table(
            "Port 3000",
            self.HEADER,
            [
                ["4321", "node.exe", "TCP", "0.0.0.0:3000", "LISTEN"],
                ["4321", "node.exe", "TCP", "[::]:3000", "LISTEN"],
            ],
            numeric={0},
        )
        self.assert_steps(styled, [(table, "", 0)])

    def test_an_unknown_pid_is_a_question_mark_and_no_state_is_empty(self) -> None:
        piped, styled = self.trio(self.scenario(["5353"], {5353: self.ODD}))
        self.assertIn("PID ? (svc) UDP 127.0.0.1:5353", piped[0][0])
        table = T.table(
            "Port 5353", self.HEADER, [["?", "svc", "UDP", "127.0.0.1:5353", ""]], numeric={0}
        )
        self.assert_steps(styled, [(table, "", 0)])

    def test_a_port_without_sockets_is_an_info_line(self) -> None:
        piped, styled = self.trio(self.scenario(["3000"], {}))
        sentence = "No visible processes using local port 3000."
        self.assertEqual(sentence + "\n", piped[0][0])
        self.assert_steps(styled, [(T.status("info", sentence) + "\n", "", 0)])

    def test_several_ports_give_a_table_or_a_line_each_in_the_order_given(self) -> None:
        piped, styled = self.trio(self.scenario(["3001", "3000"], {3000: self.NODE}))
        self.assertEqual(0, styled[0][2])
        free = T.status("info", "No visible processes using local port 3001.")
        table = T.table(
            "Port 3000",
            self.HEADER,
            [
                ["4321", "node.exe", "TCP", "0.0.0.0:3000", "LISTEN"],
                ["4321", "node.exe", "TCP", "[::]:3000", "LISTEN"],
            ],
            numeric={0},
        )
        shown = [line for line in styled[0][0].splitlines() if line]
        self.assertEqual([line for line in (free + "\n" + table).splitlines() if line], shown)
        self.assertEqual("", styled[0][1])


# -- video formats, audio formats ---------------------------------------------


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg and ffprobe are not on PATH")
class FormatsRows(Rows):
    def check(self, group: str, title: str) -> None:
        piped, styled = self.trio(lambda env: [self.step([group, "formats"], env)])
        out, err, code = piped[0]
        self.assertEqual(0, code, err)
        lines = out.splitlines()
        split = lines.index("encoders:")
        rows = [tuple(line.split(": ", 1)) for line in lines[:split]]
        self.assertEqual(["targets", "ffmpeg", "ffprobe"], [key for key, _ in rows])
        encoders = [re.split(r"\s{2,}", line.strip()) for line in lines[split + 1 :]]
        self.assertTrue(encoders)
        for row in encoders:
            self.assertEqual(3, len(row), row)
            self.assertIn(row[2], ("yes", "missing"))
        expected = T.card(title, rows) + T.table(
            "Encoders", ["Codec", "Encoder", "State"], encoders
        )
        self.assert_steps(styled, [(expected, err, 0)])

    def test_video_formats_is_a_card_and_an_encoder_table(self) -> None:
        self.check("video", "Video formats")

    def test_audio_formats_is_a_card_and_an_encoder_table(self) -> None:
        self.check("audio", "Audio formats")


# -- agent -------------------------------------------------------------------


SKIP_WHY = "not installed by jzr; use --overwrite to replace it"


class AgentRows(Rows):
    def line(self, text: str, err: bool) -> str:
        if err:
            if text.startswith("error: "):
                return T.status("fail", text[len("error: ") :])
            raise AssertionError(f"unexpected stderr line {text!r}")
        if text.startswith("note: "):
            return T.status("warn", text[len("note: ") :])
        if text.startswith(("installed ", "updated ", "registered ", "removed ")):
            return T.status("ok", text)
        if text.startswith(("would ", "no ", "the jzr MCP server is ", "Restart ")):
            return T.status("info", text)
        if text.startswith("Claude Code is not on PATH"):
            return T.status("warn", text)
        raise AssertionError(f"unexpected stdout line {text!r}")

    def expected(self, piped: list[tuple[str, str, int]]) -> list[tuple[str, str, int]]:
        found = []
        for out, err, code in piped:
            stdout = "".join(self.line(line, False) + "\n" for line in out.splitlines())
            stderr = ""
            for line in err.splitlines():
                skipped = re.match(r"^skip (.+): ([^:]*)$", line)
                if skipped:
                    stderr += T.result("skip", skipped.group(1), detail=skipped.group(2)) + "\n"
                else:
                    stderr += self.line(line, True) + "\n"
            found.append((stdout, stderr, code))
        return found

    def scenario(self, steps, *, prepare=None, patches=()):  # noqa: ANN001, ANN201
        def run(env):  # noqa: ANN001, ANN202
            with contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.object(Path, "home", return_value=self.home))
                for patch in patches:
                    stack.enter_context(patch())
                (self.home / ".claude").mkdir()
                if prepare:
                    prepare()
                return [self.step(args, env) for args in steps]

        return run

    @property
    def skills(self) -> Path:
        return self.home / ".claude" / "skills"

    def test_install_and_remove_lines_get_a_mark(self) -> None:
        steps = [["agent", "install"], ["agent", "remove"], ["agent", "remove"]]
        piped, styled = self.trio(self.scenario(steps))
        self.assertTrue(piped[0][0].startswith("installed jzr-"), piped[0][0])
        self.assertTrue(piped[1][0].startswith("removed jzr-"), piped[1][0])
        self.assertTrue(piped[2][0].startswith("no jzr-"), piped[2][0])
        expected = self.expected(piped)
        self.assertEqual(
            T.status("ok", piped[0][0].splitlines()[0]) + "\n", expected[0][0].splitlines(True)[0]
        )
        self.assert_steps(styled, expected)

    def test_dry_run_lines_are_info_lines(self) -> None:
        piped, styled = self.trio(self.scenario([["agent", "install", "--dry-run"]]))
        self.assertTrue(piped[0][0].startswith("would install jzr-"), piped[0][0])
        self.assertNotIn("Restart", piped[0][0])
        self.assert_steps(styled, self.expected(piped))
        for line in styled[0][0].splitlines():
            self.assertTrue(line.startswith(T.mark("info") + " would install"), line)

    def test_a_skill_that_is_not_jzrs_is_a_skip_line_on_stderr(self) -> None:
        def prepare() -> None:
            foreign = self.skills / "jzr-media"
            foreign.mkdir(parents=True)
            (foreign / "custom.md").write_text("someone else's skill\n", encoding="utf-8")

        piped, styled = self.trio(self.scenario([["agent", "install"]], prepare=prepare))
        path = self.skills / "jzr-media"
        self.assertEqual(f"skip {path}: {SKIP_WHY}\n", piped[0][1])
        self.assertEqual(1, piped[0][2])
        expected_stdout = self.expected(piped)[0][0]
        self.assert_steps(
            styled, [(expected_stdout, T.result("skip", str(path), detail=SKIP_WHY) + "\n", 1)]
        )
        self.assertIn(T.mark("info") + " Restart", styled[0][0])

    def test_a_foreign_old_skill_is_a_warning_on_stdout(self) -> None:
        def prepare() -> None:
            old = self.skills / "jzr"
            old.mkdir(parents=True)
            (old / "SKILL.md").write_text("someone else's old skill\n", encoding="utf-8")

        piped, styled = self.trio(self.scenario([["agent", "install"]], prepare=prepare))
        note = f"{self.skills / 'jzr'} was not installed by jzr; it is left as it is"
        self.assertIn("note: " + note, piped[0][0].splitlines())
        self.assertIn(T.status("warn", note), styled[0][0].splitlines())
        self.assertEqual("", styled[0][1])
        self.assert_steps(styled, self.expected(piped))

    # MCP lines: Claude Code is the one client with a deterministic path.

    def mcp_patches(self, *, on_path: bool, register=None, unregister=None):  # noqa: ANN001, ANN202
        patches = [lambda: mock.patch("jzr_tools.core.mcp_setup.available", return_value=True)]
        found = "C:/bin/claude" if on_path else None
        patches.append(
            lambda: mock.patch(
                "shutil.which",
                side_effect=lambda name, *a, **k: found if name == "claude" else None,
            )
        )
        if register:
            patches.append(
                lambda: mock.patch("jzr_tools.core.mcp_setup.register", return_value=register)
            )
        if unregister:
            patches.append(
                lambda: mock.patch("jzr_tools.core.mcp_setup.unregister", return_value=unregister)
            )
        return tuple(patches)

    def test_claude_code_not_on_path_is_a_warning_on_install_and_on_remove(self) -> None:
        for command, phrase in (("install", "to register there"), ("remove", "to remove it there")):
            with self.subTest(command=command):
                steps = [["agent", command, "--mcp", "--client", "claude", "--dry-run"]]
                piped, styled = self.trio(
                    self.scenario(steps, patches=self.mcp_patches(on_path=False))
                )
                (line,) = [ln for ln in piped[0][0].splitlines() if "not on PATH" in ln]
                self.assertTrue(line.startswith("Claude Code is not on PATH; " + phrase), line)
                self.assertIn(T.status("warn", line), styled[0][0].splitlines())
                self.assert_steps(styled, self.expected(piped))

    def test_registered_exists_and_failure_lines(self) -> None:
        cases = (
            ("added", "registered the jzr MCP server with Claude Code", "ok", 0),
            ("exists", "the jzr MCP server is already registered with Claude Code", "info", 0),
        )
        for status, sentence, kind, code in cases:
            with self.subTest(status=status):
                register = SimpleNamespace(status=status, detail="")
                steps = [["agent", "install", "--mcp", "--client", "claude"]]
                piped, styled = self.trio(
                    self.scenario(steps, patches=self.mcp_patches(on_path=True, register=register))
                )
                self.assertIn(sentence, piped[0][0].splitlines())
                self.assertEqual(code, piped[0][2])
                self.assertIn(T.status(kind, sentence), styled[0][0].splitlines())
                self.assert_steps(styled, self.expected(piped))

        register = SimpleNamespace(status="failed", detail="boom")
        piped, styled = self.trio(
            self.scenario(
                [["agent", "install", "--mcp", "--client", "claude"]],
                patches=self.mcp_patches(on_path=True, register=register),
            )
        )
        self.assertEqual("error: Claude Code: boom\n", piped[0][1])
        self.assertEqual(1, piped[0][2])
        self.assertEqual(T.status("fail", "Claude Code: boom") + "\n", styled[0][1])

    def test_removed_and_not_registered_lines(self) -> None:
        for status, sentence, kind in (
            ("removed", "removed the jzr MCP server from Claude Code", "ok"),
            ("absent", "the jzr MCP server is not registered with Claude Code", "info"),
        ):
            with self.subTest(status=status):
                result = SimpleNamespace(status=status, detail="")
                steps = [["agent", "remove", "--mcp", "--client", "claude"]]
                piped, styled = self.trio(
                    self.scenario(steps, patches=self.mcp_patches(on_path=True, unregister=result))
                )
                self.assertIn(sentence, piped[0][0].splitlines())
                self.assertIn(T.status(kind, sentence), styled[0][0].splitlines())
                self.assert_steps(styled, self.expected(piped))

    def test_would_run_is_an_info_line(self) -> None:
        steps = [["agent", "install", "--mcp", "--client", "claude", "--dry-run"]]
        piped, styled = self.trio(self.scenario(steps, patches=self.mcp_patches(on_path=True)))
        (line,) = [ln for ln in piped[0][0].splitlines() if ln.startswith("would run: ")]
        self.assertIn(T.status("info", line), styled[0][0].splitlines())
        self.assert_steps(styled, self.expected(piped))


# -- completion ----------------------------------------------------------------


class CompletionRows(cic.CompletionInstallCase):
    def setUp(self) -> None:
        super().setUp()
        self.ancestors = self.launchers(self.ancestor("bash.exe", "C:/Git/usr/bin/bash.exe"))

    def reset(self) -> None:
        shutil.rmtree(self.home, ignore_errors=True)
        self.home.mkdir()

    def go(self, env: dict[str, str], *args: str) -> tuple[str, str, int]:
        quiet = {name: None for name in SWITCHES}
        result = self.runner.invoke(app, ["completion", *args], env={**self.env, **quiet, **env})
        return result.stdout, result.stderr, result.exit_code

    def trio(self, steps: list[list[str]]):  # noqa: ANN201
        runs = {}
        for name, env in (("piped", {}), ("plain", PLAIN_ENV), ("styled", STYLED_ENV)):
            self.reset()
            runs[name] = [self.go(env, *args) for args in steps]
        self.assertEqual(
            runs["piped"], runs["plain"], "JZR_PLAIN=1 with FORCE_COLOR=1 differs from piped"
        )
        no_marks(self, runs["piped"])
        for out, err, _ in runs["styled"]:
            self.assertNotIn("\x1b", out)
            self.assertNotIn("\x1b", err)
        return runs["piped"], runs["styled"]

    def line(self, text: str, err: bool) -> str:
        if err:
            for prefix, kind in (("warning: ", "warn"), ("error: ", "fail")):
                if text.startswith(prefix):
                    return T.status(kind, text[len(prefix) :])
            raise AssertionError(f"unexpected stderr line {text!r}")
        if text.startswith(("Wrote ", "Updated ", "Added ", "Removed ", "Deleted ")):
            return T.status("ok", text)
        if text.startswith(("Would ", "Completion for ", "Note: ", "Open a new terminal")):
            return T.status("info", text)
        raise AssertionError(f"unexpected stdout line {text!r}")

    def check(self, piped, styled, *, shell_lines: int = 1) -> None:  # noqa: ANN001
        self.assertEqual(len(piped), len(styled))
        for (p_out, p_err, p_code), (s_out, s_err, s_code) in zip(piped, styled):
            self.assertEqual(p_code, s_code)
            p_lines = p_out.splitlines()
            s_lines = s_out.splitlines()
            self.assertIn(p_lines[0].removeprefix("Shell: ").split(" ")[0], s_lines[0])
            self.assertTrue(s_lines[0].strip(), "the shell line is empty")
            self.assertEqual(
                [self.line(line, False) for line in p_lines[shell_lines:]], s_lines[shell_lines:]
            )
            self.assertEqual(
                "".join(self.line(ln, True) + "\n" for ln in p_err.splitlines()), s_err
            )

    def test_install_remove_and_repeats(self) -> None:
        steps = [["install"], ["install"], ["remove"], ["remove"]]
        piped, styled = self.trio(steps)
        self.assertTrue(any(line.startswith("Wrote ") for line in piped[0][0].splitlines()))
        self.assertIn("Completion for bash is already set up", piped[1][0])
        self.assertTrue(any(line.startswith("Deleted ") for line in piped[2][0].splitlines()))
        self.assertIn("Completion for bash is not set up.", piped[3][0])
        self.check(piped, styled)
        self.assertIn(T.mark("ok") + " Wrote ", styled[0][0])
        self.assertIn(T.mark("info") + " Open a new terminal", styled[0][0])
        self.assertIn(T.mark("info") + " Completion for bash is already set up", styled[1][0])
        self.assertIn(T.mark("ok") + " Deleted ", styled[2][0])
        self.assertIn(T.mark("info") + " Completion for bash is not set up.", styled[3][0])

    def test_dry_run_install_and_remove_lines_are_info_lines(self) -> None:
        steps = [["install", "--dry-run"], ["install"], ["remove", "--dry-run"]]
        piped, styled = self.trio(steps)
        self.assertTrue(any(line.startswith("Would write ") for line in piped[0][0].splitlines()))
        self.assertTrue(any(line.startswith("Would delete ") for line in piped[2][0].splitlines()))
        self.check(piped, styled)
        self.assertIn(T.mark("info") + " Would write ", styled[0][0])
        self.assertNotIn(T.mark("ok"), styled[0][0])
        self.assertIn(T.mark("info") + " Would delete ", styled[2][0])

    def test_a_warning_is_a_warn_line_on_stderr(self) -> None:
        self.bash_ver = (3, 2)
        piped, styled = self.trio([["install", "--dry-run"]])
        self.assertIn("warning: bash 3.2 is too old", piped[0][1])
        self.check(piped, styled)
        self.assertIn(T.mark("warn") + " bash 3.2 is too old for jzr completion", styled[0][1])
        self.assertNotIn("warning:", styled[0][1])

    def test_an_error_is_a_fail_line_on_stderr(self) -> None:
        self.ancestors = self.launchers(self.ancestor("cmd.exe", "C:/Windows/System32/cmd.exe"))
        piped, styled = self.trio([["install"]])
        message = (
            "cmd.exe has no programmable completion; use PowerShell, "
            "or name a shell: jzr completion install SHELL"
        )
        self.assertEqual(f"error: {message}\n", piped[0][1])
        self.assertEqual(1, piped[0][2])
        self.assertEqual("", styled[0][0])
        self.assertEqual(T.status("fail", message) + "\n", styled[0][1])
        self.assertEqual(1, styled[0][2])

    def test_an_error_while_writing_is_a_fail_line(self) -> None:
        runs = {}
        for name, env in (("piped", {}), ("plain", PLAIN_ENV), ("styled", STYLED_ENV)):
            self.reset()
            (self.home / ".bashrc").mkdir()
            runs[name] = [self.go(env, "install")]
        self.assertEqual(runs["piped"], runs["plain"])
        no_marks(self, runs["piped"])
        err = runs["piped"][0][1]
        self.assertTrue(err.startswith("error: "), err)
        self.assertIn(".bashrc", err)
        self.assertEqual(
            T.status("fail", err.removeprefix("error: ").rstrip("\n")) + "\n", runs["styled"][0][1]
        )
        self.assertEqual(1, runs["styled"][0][2])


# -- host clean -----------------------------------------------------------------


HEADINGS = ("Safe to remove", "Review first", "Needs root")
ROW = re.compile(r"^  \[(x| )\] (.*)$")


def clean_kind(line: str, err: bool) -> str:
    if err:
        if ": failed: " in line:
            return "fail"
        if line.startswith("Cancelled."):
            return "warn"
        raise AssertionError(f"unexpected stderr line {line!r}")
    if (
        line.startswith(("Selected: ", "would run: ", "would empty: ", "Dry run: "))
        or line.startswith(("Nothing selected.", "Nothing was removed."))
        or line == "Nothing to clean."
        or line.endswith(": nothing to remove")
    ):
        return "info"
    if line.startswith("Removed about") or ": removed " in line:
        return "ok"
    raise AssertionError(f"unexpected stdout line {line!r}")


def expected_clean_stdout(piped: str) -> list[str]:
    """The non-blank lines of the styled output, built from the piped report."""
    pieces: list[list[str]] = []
    sections: list[tuple[str, list[str]]] = []
    placeholder: list[str] = []
    for line in piped.splitlines():
        if not line:
            continue
        row = ROW.match(line)
        if line in HEADINGS:
            if not sections:
                pieces.append(placeholder)
            sections.append((line, []))
        elif row and sections:
            mark = T.mark("ok" if row.group(1) == "x" else "info")
            sections[-1][1].append(f"{mark} {row.group(2)}")
        else:
            pieces.append([T.status(clean_kind(line, False), line)])
    if sections:
        placeholder.extend(draw_frame(sections, T.painter, None).splitlines())
    return [line for piece in pieces for line in piece]


class HostCleanRows(hcc.CleanCase):
    def setUp(self) -> None:
        super().setUp()
        for patch in (
            mock.patch("jzr_tools.core.cleanup._windows", return_value=False),
            mock.patch("jzr_tools.commands.host_clean._free_space", return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def go(self, env: dict[str, str], *args: str, **kwargs):  # noqa: ANN003, ANN201
        kept = {key: value for key, value in os.environ.items() if key not in SWITCHES}
        with mock.patch.dict(os.environ, {**kept, **env}, clear=True):
            result = self.invoke(*args, **kwargs)
        return result.stdout, result.stderr, result.exit_code

    def trio(self, *args: str, **kwargs):  # noqa: ANN002, ANN003, ANN201
        piped = self.go({}, *args, **kwargs)
        plain = self.go(PLAIN_ENV, *args, **kwargs)
        styled = self.go(STYLED_ENV, *args, **kwargs)
        self.assertEqual(piped, plain, "JZR_PLAIN=1 with FORCE_COLOR=1 differs from the piped form")
        no_marks(self, [piped])
        self.assertNotIn("\x1b", styled[0])
        self.assertNotIn("\x1b", styled[1])
        self.assertEqual(piped[2], styled[2], "exit code")
        return piped, styled

    def check(self, piped, styled) -> None:  # noqa: ANN001
        self.assertEqual(
            expected_clean_stdout(piped[0]),
            [line for line in styled[0].splitlines() if line],
            "stdout",
        )
        want = "".join(T.status(clean_kind(ln, True), ln) + "\n" for ln in piped[1].splitlines())
        self.assertEqual(want, styled[1], "stderr")

    def test_the_report_is_one_frame_with_a_section_per_tier(self) -> None:
        piped, styled = self.trio("--dry-run")
        self.assertIn("Safe to remove", piped[0])
        self.check(piped, styled)
        out = styled[0]
        self.assertIn("╭", out)
        self.assertIn(T.mark("ok") + " docker-build-cache", out)
        self.assertIn(T.mark("info") + " trash", out)
        for heading in HEADINGS:
            self.assertIn(heading, out)
        self.assertNotIn("[x]", out)
        self.assertNotIn("[ ]", out)

    def test_selected_dry_run_and_would_run_lines_are_info_lines(self) -> None:
        piped, styled = self.trio("--dry-run")
        selected = next(line for line in piped[0].splitlines() if line.startswith("Selected: "))
        self.assertIn(T.status("info", selected), styled[0].splitlines())
        self.assertIn(T.status("info", "Dry run: nothing was removed."), styled[0].splitlines())
        would = [line for line in piped[0].splitlines() if line.startswith("would ")]
        self.assertTrue(would)
        for line in would:
            self.assertIn(T.status("info", line), styled[0].splitlines())

    def test_removed_lines_and_the_summary_are_ok_lines(self) -> None:
        piped, styled = self.trio("--yes", "--only", "pip,trash")
        self.assertIn("pip cache: removed 512.0 MiB", piped[0])
        self.check(piped, styled)
        lines = styled[0].splitlines()
        self.assertIn(T.status("ok", "pip cache: removed 512.0 MiB"), lines)
        self.assertTrue(any(line.startswith(T.mark("ok") + " Removed about ") for line in lines))
        self.assertEqual("", styled[1])

    def test_a_failed_removal_is_a_fail_line_on_stderr(self) -> None:
        self.failing = {"pip": "boom"}
        piped, styled = self.trio("--yes", "--only", "pip")
        self.assertEqual(1, piped[2])
        self.assertIn(": failed: boom", piped[1])
        self.check(piped, styled)
        self.assertEqual(T.status("fail", "pip cache: failed: boom") + "\n", styled[1])

    def test_nothing_to_clean_is_an_info_line(self) -> None:
        piped, styled = self.trio("--dry-run", items=[])
        self.assertEqual("Nothing to clean.\n", piped[0])
        self.assertEqual(T.status("info", "Nothing to clean.") + "\n", styled[0])

    def test_an_id_that_was_not_found_and_an_empty_selection_are_info_lines(self) -> None:
        items = [hcc.make_item("pip", 512 * hcc.MIB, title="pip cache")]
        piped, styled = self.trio("--yes", "--only", "trash", items=items)
        self.assertIn("trash: nothing to remove", piped[0])
        self.assertIn("Nothing selected. Nothing was removed.", piped[0])
        self.check(piped, styled)
        self.assertIn(T.status("info", "trash: nothing to remove"), styled[0].splitlines())
        self.assertIn(
            T.status("info", "Nothing selected. Nothing was removed."), styled[0].splitlines()
        )

    def test_cancelling_the_picker_is_a_warning_on_stderr(self) -> None:
        self.choose_result = None
        piped, styled = self.trio(interactive=True)
        self.assertEqual("Cancelled. Nothing was removed.\n", piped[1])
        self.assertEqual(1, piped[2])
        self.assertEqual(T.status("warn", "Cancelled. Nothing was removed.") + "\n", styled[1])


if __name__ == "__main__":
    unittest.main()
