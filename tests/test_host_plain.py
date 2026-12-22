"""Tests for the plain form of ``host status`` and ``host procs``.

Without a terminal (a pipe, a file, an agent's shell) the two commands print
lines instead of a frame: each section title on its own line, its readings
indented two spaces, a percentage where the frame has a bar. On a terminal, or
with ``FORCE_COLOR``, they draw the frame as before; ``JZR_PLAIN`` asks for the
plain lines on a terminal too.
"""

from __future__ import annotations

import dataclasses
import json
import re
import unittest
from unittest import mock

from click.testing import CliRunner

import test_host_procs_cli as procs_data
from host_fixtures import PIPE_ENV, TIB, make_bare, make_full, strip_ansi
from jzr_tools.cli import app
from jzr_tools.commands.host import render_status
from jzr_tools.commands.host_procs import render_procs
from jzr_tools.core import procs as core_procs
from jzr_tools.core.host import StorageInfo
from test_host_cli import combined, fake_sampler
import no_user_settings  # noqa: F401

runner = CliRunner()

BOX_AND_BARS = "╭╮╰╯├┤─│█░"
FRAME_TITLE = re.compile(r"^[╭├]─ (.*?) ─+[╮┤]$")
FRAMED_BAR = re.compile(r"[█░]{20}  ")

# What a person who sets only FORCE_COLOR, or only NO_COLOR, ..., sees.
PLAIN_ENV = PIPE_ENV
COLOUR_ENV = {**PIPE_ENV, "FORCE_COLOR": "1"}
FRAME_ENV = {**PIPE_ENV, "FORCE_COLOR": "1", "NO_COLOR": "1"}
JZR_PLAIN_ENV = {**PIPE_ENV, "FORCE_COLOR": "1", "JZR_PLAIN": "1"}

_linux_layout = mock.patch("jzr_tools.core.procs._windows", return_value=False)


def setUpModule() -> None:  # noqa: N802
    _linux_layout.start()


def tearDownModule() -> None:  # noqa: N802
    _linux_layout.stop()


def plain_from_frame(framed: str) -> str:
    """What the plain form should say for a frame: the same facts in the same order.

    A title line stands for each border that holds a title, a row is indented
    two spaces, the bar and the gap after it are removed, and the line is
    right-stripped. Nothing else is touched.
    """
    out: list[str] = []
    for line in strip_ansi(framed).splitlines():
        title = FRAME_TITLE.match(line)
        if title:
            out.append(title.group(1))
        elif line.startswith("╰"):
            continue
        else:
            assert line.startswith("│  ") and line.endswith("  │"), line
            out.append(("  " + FRAMED_BAR.sub("", line[3:-3])).rstrip())
    return "\n".join(out) + "\n"


def unindented(text: str) -> list[str]:
    """The lines that start in the first column: the section titles."""
    return [line for line in text.splitlines() if line and not line.startswith(" ")]


class PlainShapeCase(unittest.TestCase):
    """Checks that hold for the plain form of either command."""

    def assert_plain_shape(self, text: str) -> None:
        self.assertTrue(text.endswith("\n"), repr(text[-20:]))
        self.assertFalse(text.endswith("\n\n"), "no blank line at the end")
        self.assertNotIn("\x1b", text)
        for char in BOX_AND_BARS + "+|":
            self.assertNotIn(char, text)
        for char in "#[]…":
            self.assertNotIn(char, text)
        self.assertNotRegex(text, r"\.{5,}")
        for line in text.splitlines():
            self.assertEqual(line, line.rstrip(), "lines are right-stripped")
            if line:
                self.assertTrue(line[0] != " " or line.startswith("  "), repr(line))


class RenderStatusPlainTests(PlainShapeCase):
    def test_every_fact_of_the_frame_is_there_in_the_same_order(self) -> None:
        for name, make in (("full", make_full), ("bare", make_bare)):
            for detail in (False, True):
                with self.subTest(machine=name, detail=detail):
                    plain = render_status(make(), detail=detail, framed=False)
                    framed = render_status(make(), detail=detail)

                    self.assertEqual(plain, plain_from_frame(framed))

    def test_shape_of_the_plain_form(self) -> None:
        for make in (make_full, make_bare):
            for detail in (False, True):
                with self.subTest(machine=make.__name__, detail=detail):
                    self.assert_plain_shape(render_status(make(), detail=detail, framed=False))

    def test_the_sections_are_titled_in_order_each_on_its_own_line(self) -> None:
        self.assertEqual(
            unindented(render_status(make_full(), framed=False)),
            ["atlas", "CPU", "Memory", "Storage", "GPU"],
        )
        self.assertEqual(
            unindented(render_status(make_full(), detail=True, framed=False)),
            ["atlas", "CPU", "Memory", "Storage", "GPU", "Network", "Temperatures", "Battery"],
        )
        self.assertEqual(
            unindented(render_status(make_bare(), detail=True, framed=False)),
            ["bare-host", "CPU", "Memory", "Storage", "GPU"],
        )

    def test_the_bare_machine_reads_as_titles_and_indented_rows(self) -> None:
        lines = render_status(make_bare(), framed=False).splitlines()

        self.assertEqual(lines[0], "bare-host")
        self.assertEqual(lines[1], "  Windows 11  AMD64  up 4h 12m")
        self.assertEqual(lines[2], "CPU")
        self.assertEqual(lines[3], "  Generic CPU  (4 threads)")
        self.assertRegex(lines[4], r"^  Usage\s+5%$")
        self.assertEqual(lines[5], "Memory")
        self.assertRegex(lines[6], r"^  RAM\s+25%\s{3,}2\.0 / 8\.0 GiB$")
        self.assertEqual(lines[7], "Storage")
        self.assertRegex(lines[8], r"^  C:\\\s+20%\s{3,}100\.0 / 500\.0 GiB$")
        self.assertEqual(lines[9:], ["GPU", "  none detected"])

    def test_usage_rows_read_key_percent_pair_and_the_columns_line_up(self) -> None:
        lines = render_status(make_full(), framed=False).splitlines()

        usage = [line for line in lines if re.search(r"\d+%", line)]
        self.assertGreaterEqual(len(usage), 8)
        ends = {re.search(r"\d+%", line).end() for line in usage}
        self.assertEqual(len(ends), 1, usage)
        ram = next(line for line in lines if line.lstrip().startswith("RAM"))
        self.assertRegex(ram, r"^  RAM\s+72%\s{3,}22\.5 / 31\.1 GiB$")
        pairs = [line for line in usage if " / " in line]
        pair_ends = {len(line.rstrip()) for line in pairs}
        self.assertEqual(len(pair_ends), 1, pairs)

    def test_a_long_mount_point_is_kept_whole_and_the_key_column_stays_aligned(self) -> None:
        mount = "/media/jzr/" + "a" * 29
        status = make_full()
        status = dataclasses.replace(
            status, storage=(StorageInfo(mount, "/dev/sdb1", "ext4", 2 * TIB, TIB, TIB, 50.0),)
        )

        for detail in (False, True):
            with self.subTest(detail=detail):
                text = render_status(status, detail=detail, framed=False)

                self.assertEqual(len(mount), 40)
                self.assertTrue(any(line.startswith(f"  {mount}  ") for line in text.splitlines()))
                self.assertNotIn("…", text)
                usage = [line for line in text.splitlines() if re.search(r"\d+%", line)]
                ends = {
                    re.search(r"\d+%", line).end()
                    for line in usage
                    if "GiB" in line or "TiB" in line
                }
                self.assertEqual(len(ends), 1, usage)

    def test_a_blank_row_between_two_gpus_stays_one_empty_line(self) -> None:
        lines = render_status(make_full(), framed=False).splitlines()

        self.assertEqual(lines.count(""), 1)
        blank = lines.index("")
        self.assertTrue(lines[blank - 1].startswith("  "))
        self.assertTrue(any(name in lines[blank + 1] for name in ("AMD Radeon RX 6800",)))

    def test_a_machine_without_gpus_has_no_empty_line(self) -> None:
        self.assertNotIn("", render_status(make_bare(), detail=True, framed=False).splitlines())

    def test_detail_adds_its_rows_under_the_same_titles(self) -> None:
        plain = render_status(make_full(), detail=True, framed=False)

        for fact in (
            "kernel 6.15.10-200.fc42.x86_64",
            "Frequency",
            "Cores",
            "Swap",
            "Available",
            "/dev/nvme0n1p2",
            "eth0",
            "192.168.1.20",
            "Package id 0",
            "Charge",
        ):
            with self.subTest(fact=fact):
                self.assertIn(fact, plain)

    def test_colour_width_and_ascii_are_ignored(self) -> None:
        baseline = render_status(make_full(), detail=True, framed=False)

        for options in (
            {"color": True},
            {"ascii": True},
            {"width": 30},
            {"color": True, "ascii": True, "width": 20},
        ):
            with self.subTest(options=options):
                self.assertEqual(
                    render_status(make_full(), detail=True, framed=False, **options), baseline
                )

    def test_the_degree_sign_is_kept(self) -> None:
        self.assertIn("63°C", render_status(make_full(), framed=False))

    def test_without_framed_the_frame_is_still_drawn(self) -> None:
        for detail in (False, True):
            with self.subTest(detail=detail):
                default = render_status(make_full(), detail=detail)

                self.assertTrue(default.startswith("╭─ atlas "))
                self.assertEqual(default, render_status(make_full(), detail=detail, framed=True))
                self.assertIn("█", default)

    def test_the_frame_keeps_its_colour_and_ascii_options(self) -> None:
        self.assertIn("\x1b", render_status(make_full(), color=True))
        self.assertTrue(render_status(make_full(), ascii=True).startswith("+- atlas "))


def sample_rows(each: bool):
    return procs_data.sample_singles() if each else procs_data.sample_groups()


def render_sample(each: bool, **options) -> str:
    rows = sample_rows(each)
    return render_procs(rows, rows, procs_data.CLEAN_TOTALS, each=each, **options)


class RenderProcsPlainTests(PlainShapeCase):
    def test_every_fact_of_the_frame_is_there_in_the_same_order(self) -> None:
        for each in (False, True):
            for top in (None, 2):
                for outside in (None, procs_data.OUTSIDE):
                    with self.subTest(each=each, top=top, outside=bool(outside)):
                        rows = sample_rows(each)
                        shown = rows if top is None else rows[:top]
                        args = (shown, rows, procs_data.CLEAN_TOTALS)

                        plain = render_procs(*args, each=each, outside=outside, framed=False)
                        framed = render_procs(*args, each=each, outside=outside)

                        self.assertEqual(plain, plain_from_frame(framed))

    def test_shape_of_the_plain_form(self) -> None:
        for each in (False, True):
            with self.subTest(each=each):
                rows = sample_rows(each)
                self.assert_plain_shape(
                    render_procs(
                        rows,
                        rows,
                        procs_data.CLEAN_TOTALS,
                        each=each,
                        outside=procs_data.OUTSIDE,
                        framed=False,
                    )
                )

    def test_sections_are_memory_the_table_and_the_total(self) -> None:
        self.assertEqual(
            unindented(render_sample(False, framed=False)),
            ["Memory", "Applications (4 of 4)", "Total"],
        )
        self.assertEqual(
            unindented(render_sample(True, framed=False)),
            ["Memory", "Processes (7 of 7)", "Total"],
        )

    def test_memory_rows_are_usage_rows_with_a_percentage_and_a_pair(self) -> None:
        lines = render_sample(False, framed=False).splitlines()

        self.assertEqual(lines[0], "Memory")
        self.assertRegex(lines[1], r"^  RAM\s+25%\s{3,}8\.0 / 32\.0 GiB$")
        self.assertRegex(lines[2], r"^  Swap\s+75%\s{3,}6\.0 / 8\.0 GiB$")

    def test_a_machine_without_swap_says_none(self) -> None:
        totals = dict(procs_data.CLEAN_TOTALS, swap_total_bytes=0, swap_used_bytes=0)
        rows = sample_rows(False)

        lines = render_procs(rows, rows, totals, framed=False).splitlines()

        self.assertRegex(lines[2], r"^  Swap\s+none$")

    def test_the_application_table(self) -> None:
        lines = render_sample(False, framed=False).splitlines()
        table = lines[lines.index("Applications (4 of 4)") + 1 : lines.index("Total")]

        self.assertRegex(table[0], r"^  Application\s+Procs\s+Memory\s+Swap\s+User$")
        self.assertRegex(table[1], r"^  firefox\s+3\s+1\.5 GiB\s+600\.0 KiB\s+alice$")
        self.assertRegex(table[2], r"^  editor\s+1\s+512\.0 MiB\s+50\.0 KiB\s+bob$")
        self.assertRegex(table[3], r"^  systemd\s+2\s+98\.5 MiB\s+30\.0 KiB\s+root \(system\)$")
        self.assertRegex(table[4], r"^  tiny\s+1\s+64\.0 MiB\s+70\.0 KiB\s+alice$")
        self.assertEqual(len(table), 5)

    def test_the_process_table_keeps_the_whole_command(self) -> None:
        lines = render_sample(True, framed=False).splitlines()
        table = lines[lines.index("Processes (7 of 7)") + 1 : lines.index("Total")]

        self.assertRegex(table[0], r"^\s+PID\s+Name\s+Memory\s+Swap\s+User\s+Command$")
        self.assertRegex(
            table[1],
            r"^\s+10\s+firefox\s+1000\.0 MiB\s+300\.0 KiB\s+alice\s+/usr/lib/firefox/firefox --new-window$",
        )
        self.assertTrue(table[6].endswith("/sbin/init (system)"), table[6])

    def test_a_long_command_is_not_cut(self) -> None:
        command = "/usr/bin/app " + "--option-value-" * 40
        rows = [procs_data.make_proc(5, command=command)]

        text = render_procs(rows, rows, procs_data.CLEAN_TOTALS, each=True, framed=False)

        self.assertIn(command, text)

    def test_the_total_rows(self) -> None:
        groups = procs_data.sample_groups()

        lines = render_procs(
            groups[:2], groups, procs_data.CLEAN_TOTALS, outside=procs_data.OUTSIDE, framed=False
        ).splitlines()

        total = lines[lines.index("Total") + 1 :]
        self.assertRegex(total[0], r"^  Top 2\s+4\s+2\.0 GiB\s+650\.0 KiB$")
        self.assertRegex(total[1], r"^  All 4\s+7\s+2\.2 GiB\s+750\.0 KiB$")
        self.assertRegex(total[2], r"^  Outside processes\s+5\.5 GiB\s+3\.5 GiB$")
        self.assertRegex(total[3], r"^  In use\s+8\.0 GiB\s+6\.0 GiB$")
        self.assertEqual(len(total), 4)

    def test_wide_characters_are_kept(self) -> None:
        rows = [
            procs_data.make_proc(
                1,
                name="サーバー",
                exe="/opt/サーバー",
                user="管理者",
                command="/opt/サーバー --起動",
            )
        ]

        text = render_procs(rows, rows, procs_data.CLEAN_TOTALS, each=True, framed=False)

        self.assertIn("サーバー", text)
        self.assertIn("管理者", text)

    def test_colour_width_and_ascii_are_ignored(self) -> None:
        for each in (False, True):
            with self.subTest(each=each):
                baseline = render_sample(each, framed=False)

                for options in ({"color": True}, {"ascii": True}, {"width": 30}):
                    self.assertEqual(render_sample(each, framed=False, **options), baseline)

    def test_without_framed_the_frame_is_still_drawn(self) -> None:
        for each in (False, True):
            with self.subTest(each=each):
                default = render_sample(each)

                self.assertTrue(default.startswith("╭─ Memory "))
                self.assertEqual(default, render_sample(each, framed=True))

    def test_the_frame_keeps_its_colour_and_ascii_options(self) -> None:
        self.assertIn("\x1b", render_sample(False, color=True))
        self.assertTrue(render_sample(False, ascii=True).startswith("+- Memory "))


class StatusCommandCase(unittest.TestCase):
    def status(self, *args: str, env=PLAIN_ENV, readings=None):
        with fake_sampler(*(readings or [make_full()])):
            return runner.invoke(app, ["host", "status", *args], env=env)


class PipedStatusTests(StatusCommandCase, PlainShapeCase):
    def test_default_view_is_the_plain_form(self) -> None:
        result = self.status()

        self.assertEqual(result.exit_code, 0, combined(result))
        self.assertEqual(result.stdout, render_status(make_full(), framed=False))
        self.assert_plain_shape(result.stdout)

    def test_detail_view_is_the_plain_form_with_detail(self) -> None:
        for flag in ("--detail", "-d"):
            with self.subTest(flag=flag):
                result = self.status(flag)

                self.assertEqual(result.exit_code, 0, combined(result))
                self.assertEqual(
                    result.stdout, render_status(make_full(), detail=True, framed=False)
                )
                self.assert_plain_shape(result.stdout)

    def test_the_bare_machine_is_plain_too(self) -> None:
        for args in ((), ("--detail",)):
            with self.subTest(args=args):
                result = self.status(*args, readings=[make_bare()])

                self.assertEqual(
                    result.stdout, render_status(make_bare(), detail=bool(args), framed=False)
                )

    def test_a_mount_point_over_24_columns_is_not_shortened(self) -> None:
        mount = "/media/jzr/" + "b" * 29
        status = dataclasses.replace(
            make_full(),
            storage=(StorageInfo(mount, "/dev/sdb1", "ext4", TIB, TIB // 2, TIB // 2, 50.0),),
        )

        result = self.status(readings=[status])

        self.assertIn(f"  {mount}  ", result.stdout)

    def test_the_facts_are_those_of_the_frame_in_the_same_order(self) -> None:
        for args, detail in (((), False), (("--detail",), True)):
            with self.subTest(args=args):
                piped = self.status(*args)
                framed = self.status(*args, env=FRAME_ENV)

                self.assertEqual(piped.stdout, plain_from_frame(framed.stdout))

    def test_live_prints_one_plain_block_per_reading_with_one_blank_line_between(self) -> None:
        first, second = make_full(hostname="first-host"), make_full(hostname="second-host")

        result = self.status("--live", readings=[first, second, KeyboardInterrupt()])

        self.assertEqual(result.exit_code, 0, combined(result))
        self.assertEqual(
            result.stdout,
            render_status(first, framed=False) + "\n" + render_status(second, framed=False),
        )
        self.assertEqual(result.stdout.count("first-host"), 1)
        self.assertNotIn("\x1b", result.stdout)
        self.assertNotIn("\n\n\n", result.stdout)

    def test_live_with_detail_is_plain_with_detail(self) -> None:
        first, second = make_full(hostname="first-host"), make_full(hostname="second-host")

        result = self.status("--live", "--detail", readings=[first, second, KeyboardInterrupt()])

        self.assertEqual(
            result.stdout,
            render_status(first, detail=True, framed=False)
            + "\n"
            + render_status(second, detail=True, framed=False),
        )

    def test_json_is_unchanged_and_does_not_depend_on_the_environment(self) -> None:
        expected = json.dumps(make_full().to_dict(), indent=2) + "\n"
        for name, env in (("pipe", PLAIN_ENV), ("force", COLOUR_ENV), ("plain", JZR_PLAIN_ENV)):
            with self.subTest(env=name):
                result = self.status("--json", env=env)

                self.assertEqual(result.exit_code, 0, combined(result))
                self.assertEqual(result.stdout, expected)

    def test_live_json_is_unchanged(self) -> None:
        first, second = make_full(hostname="first-host"), make_full(hostname="second-host")

        result = self.status("--live", "--json", readings=[first, second, KeyboardInterrupt()])

        expected = "".join(
            json.dumps(status.to_dict(), separators=(",", ":")) + "\n" for status in (first, second)
        )
        self.assertEqual(result.stdout, expected)

    def test_no_color_alone_does_not_draw_a_frame_on_a_pipe(self) -> None:
        result = self.status(env={**PIPE_ENV, "NO_COLOR": "1"})

        self.assertEqual(result.stdout, render_status(make_full(), framed=False))

    def test_force_color_set_to_zero_or_empty_is_not_set(self) -> None:
        for value in ("0", ""):
            with self.subTest(value=value):
                result = self.status(env={**PIPE_ENV, "FORCE_COLOR": value})

                self.assertEqual(result.stdout, render_status(make_full(), framed=False))


class ForcedStatusTests(StatusCommandCase):
    def test_force_color_draws_the_coloured_frame_on_a_pipe(self) -> None:
        for detail in (False, True):
            with self.subTest(detail=detail):
                result = self.status(*(("--detail",) if detail else ()), env=COLOUR_ENV)

                self.assertEqual(result.exit_code, 0, combined(result))
                self.assertIn("\x1b", result.stdout)
                self.assertEqual(
                    result.stdout, render_status(make_full(), detail=detail, color=True)
                )

    def test_force_color_with_no_color_draws_the_frame_without_colour(self) -> None:
        for detail in (False, True):
            with self.subTest(detail=detail):
                result = self.status(*(("--detail",) if detail else ()), env=FRAME_ENV)

                self.assertNotIn("\x1b", result.stdout)
                self.assertEqual(result.stdout, render_status(make_full(), detail=detail))
                self.assertTrue(result.stdout.startswith("╭─ atlas "))

    def test_jzr_plain_gives_the_plain_form_even_with_force_color(self) -> None:
        result = self.status(env=JZR_PLAIN_ENV)

        self.assertEqual(result.stdout, render_status(make_full(), framed=False))
        self.assertNotIn("\x1b", result.stdout)

    def test_live_with_force_color_prints_a_frame_per_reading(self) -> None:
        first, second = make_full(hostname="first-host"), make_full(hostname="second-host")

        result = self.status("--live", env=FRAME_ENV, readings=[first, second, KeyboardInterrupt()])

        self.assertEqual(result.stdout, render_status(first) + "\n" + render_status(second))

    def test_a_forced_frame_in_an_encoding_without_the_glyphs_uses_ascii(self) -> None:
        with fake_sampler(make_full()):
            result = CliRunner(charset="cp1252").invoke(app, ["host", "status"], env=FRAME_ENV)

        self.assertIsNone(result.exception, repr(result.exception))
        self.assertEqual(result.stdout, render_status(make_full(), ascii=True))


class ProcsCommandCase(unittest.TestCase):
    def setUp(self) -> None:
        for name, kwargs in (
            ("snapshot", {"return_value": procs_data.sample_processes()}),
            ("memory_totals", {"return_value": dict(procs_data.TOTALS)}),
        ):
            patcher = mock.patch.object(core_procs, name, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    def procs(self, *args: str, env=PLAIN_ENV):
        return runner.invoke(app, ["host", "procs", *args], env=env)

    @staticmethod
    def expected(each: bool = False, pattern: str | None = None, **options) -> str:
        processes = procs_data.sample_processes()
        if pattern:
            processes = [p for p in processes if pattern in p.name or pattern in p.command]
        if each:
            rows = sorted(processes, key=lambda p: (-p.memory_bytes, p.pid))
        else:
            rows = list(core_procs.group_processes(processes))
        outside = None if pattern else procs_data.SAMPLE_OUTSIDE
        return render_procs(rows, rows, procs_data.TOTALS, each=each, outside=outside, **options)


class PipedProcsTests(ProcsCommandCase, PlainShapeCase):
    def test_default_view_is_the_plain_form(self) -> None:
        result = self.procs()

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stdout, self.expected(framed=False))
        self.assert_plain_shape(result.stdout)
        self.assertEqual(unindented(result.stdout), ["Memory", "Applications (4 of 4)", "Total"])

    def test_each_is_the_plain_form_with_single_processes(self) -> None:
        result = self.procs("--each")

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.stdout, self.expected(each=True, framed=False))
        self.assert_plain_shape(result.stdout)
        self.assertEqual(unindented(result.stdout), ["Memory", "Processes (7 of 7)", "Total"])

    def test_a_pattern_is_the_plain_form_of_the_matching_rows(self) -> None:
        for args, each in ((("firefox",), False), (("firefox", "--each"), True)):
            with self.subTest(args=args):
                result = self.procs(*args)

                self.assertEqual(result.exit_code, 0, result.output)
                self.assertEqual(
                    result.stdout, self.expected(each=each, pattern="firefox", framed=False)
                )
                self.assert_plain_shape(result.stdout)
                self.assertNotIn("editor", result.stdout)
                self.assertNotIn("Outside processes", result.stdout)

    def test_top_limits_the_rows_and_adds_a_top_row_to_the_total(self) -> None:
        result = self.procs("--top", "2")

        self.assertIn("Applications (2 of 4)", result.stdout)
        self.assertRegex(result.stdout, r"(?m)^  Top 2\s+4\s+")
        self.assertRegex(result.stdout, r"(?m)^  All 4\s+7\s+")

    def test_the_facts_are_those_of_the_frame_in_the_same_order(self) -> None:
        for args in ((), ("--each",), ("firefox",), ("--top", "2")):
            with self.subTest(args=args):
                piped = self.procs(*args)
                framed = self.procs(*args, env=FRAME_ENV)

                self.assertEqual(piped.stdout, plain_from_frame(framed.stdout))

    def test_a_pattern_that_matches_nothing_is_the_same_line_as_before(self) -> None:
        result = self.procs("nothing-like-this")

        self.assertEqual(result.stdout, "No matching processes.\n")

    def test_json_is_unchanged_and_does_not_depend_on_the_environment(self) -> None:
        baseline = self.procs("--json").stdout
        document = json.loads(baseline)
        self.assertEqual(set(document), {"memory", "rows", "totals"})
        for name, env in (("force", COLOUR_ENV), ("plain", JZR_PLAIN_ENV), ("frame", FRAME_ENV)):
            with self.subTest(env=name):
                result = self.procs("--json", env=env)

                self.assertEqual(result.stdout, baseline)
                self.assertNotIn("\x1b", result.stdout)

    def test_no_color_alone_does_not_draw_a_frame_on_a_pipe(self) -> None:
        result = self.procs(env={**PIPE_ENV, "NO_COLOR": "1"})

        self.assertEqual(result.stdout, self.expected(framed=False))


class ForcedProcsTests(ProcsCommandCase):
    def test_force_color_draws_the_coloured_frame_on_a_pipe(self) -> None:
        for args, each in (((), False), (("--each",), True)):
            with self.subTest(args=args):
                result = self.procs(*args, env=COLOUR_ENV)

                self.assertEqual(result.exit_code, 0, result.output)
                self.assertIn("\x1b", result.stdout)
                self.assertEqual(result.stdout, self.expected(each=each, color=True))

    def test_force_color_with_no_color_draws_the_frame_without_colour(self) -> None:
        for args, each in (((), False), (("--each",), True), (("firefox",), False)):
            with self.subTest(args=args):
                result = self.procs(*args, env=FRAME_ENV)

                self.assertNotIn("\x1b", result.stdout)
                self.assertTrue(result.stdout.startswith("╭─ Memory "))
                self.assertEqual(
                    result.stdout,
                    self.expected(each=each, pattern="firefox" if "firefox" in args else None),
                )

    def test_jzr_plain_gives_the_plain_form_even_with_force_color(self) -> None:
        result = self.procs(env=JZR_PLAIN_ENV)

        self.assertEqual(result.stdout, self.expected(framed=False))
        self.assertNotIn("\x1b", result.stdout)

    def test_a_forced_frame_in_an_encoding_without_the_glyphs_uses_ascii(self) -> None:
        result = CliRunner(charset="cp1252").invoke(app, ["host", "procs"], env=FRAME_ENV)

        self.assertIsNone(result.exception, repr(result.exception))
        self.assertEqual(result.stdout, self.expected(ascii=True))


if __name__ == "__main__":
    unittest.main()
