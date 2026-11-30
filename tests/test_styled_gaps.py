"""The styled form of `jzr jwt`, `jzr data convert -o`, `jzr pdf text` failures,
`jzr agent skill` and the shell line of `jzr completion install` / `remove`.

Every run is made three ways, like the other styled-output tests: piped (no
colour variables), with JZR_PLAIN=1 (must equal piped even when colour is
forced), and as a terminal (FORCE_COLOR=1 with NO_COLOR=1: styled, no escape
codes, no width limit). FORCE_COLOR alone must add codes and nothing else.
The expected styled text is built with the pieces of
``jzr_tools.terminal.Terminal``, from values read out of the piped run
(whose bytes ``test_piped_output`` pins), so a command has to use the shared
helpers rather than draw its own look.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import test_completion_install_cli as cic  # noqa: E402
import test_jwt_cli as jwt_cli  # noqa: E402
import test_piped_output as po  # noqa: E402
import test_styled_output as st  # noqa: E402
from jzr_tools.cli import app  # noqa: E402
from jzr_tools.core.display import display_width  # noqa: E402
from jzr_tools.terminal import Terminal  # noqa: E402

T = Terminal(styled=True, color=False, ascii=False, width=None)
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
STYLED_ENV = {"FORCE_COLOR": "1", "NO_COLOR": "1"}
PLAIN_ENV = {"JZR_PLAIN": "1", "FORCE_COLOR": "1"}
SWITCHES = ("FORCE_COLOR", "NO_COLOR", "JZR_PLAIN")
MARKS = "✓✗!·↷"

NOW = jwt_cli.NOW
SECRET = jwt_cli.SECRET
make_token = jwt_cli.make_token
NOT_CHECKED = jwt_cli.NOTE


class Ways(st.Styled):
    """Runs one command piped, plain-forced, coloured and as a terminal."""

    def ways(self, args, *, input=None, env=None, styled_form: bool | None = True):  # noqa: A002, ANN001, ANN201
        """The piped and the styled result, after the checks that hold for every command.

        - JZR_PLAIN=1 (with FORCE_COLOR=1) prints exactly what the pipe does;
        - FORCE_COLOR=1 alone adds escape codes and, stripped, is the NO_COLOR output
          (``styled_form=False`` for runs that have no styled form: then it adds none);
        - the exit code is the same in all four.
        """
        env = env or {}
        piped = self.piped(args, input=input, env=env)
        plain = self.run_jzr(" ".join(args), args, input=input, env={**PLAIN_ENV, **env})
        self.expect(plain, piped.stdout, piped.stderr, piped.exit_code)
        styled = self.styled(args, input=input, env=env)
        coloured = self.run_jzr(" ".join(args), args, input=input, env={"FORCE_COLOR": "1", **env})
        if styled_form:
            self.assertIn("\x1b", coloured.stdout + coloured.stderr, "FORCE_COLOR added no colour")
        elif styled_form is False:
            self.assertEqual(piped.stdout, coloured.stdout, "forced colour changed stdout")
            self.assertEqual(piped.stderr, coloured.stderr, "forced colour changed stderr")
        self.assertEqual(styled.stdout, ANSI.sub("", coloured.stdout), "coloured stdout")
        self.assertEqual(styled.stderr, ANSI.sub("", coloured.stderr), "coloured stderr")
        self.assertEqual(piped.exit_code, styled.exit_code, "styled exit code")
        self.assertEqual(piped.exit_code, coloured.exit_code, "coloured exit code")
        return piped, styled

    def at_width(self, args, columns, *, env=None, input=None):  # noqa: A002, ANN001, ANN201
        """Run as a real terminal ``columns`` wide (colour off)."""
        with (
            mock.patch("jzr_tools.terminal._is_terminal", return_value=True),
            mock.patch(
                "jzr_tools.terminal.shutil.get_terminal_size",
                return_value=os.terminal_size((columns, 24)),
            ),
        ):
            return self.run_jzr(
                " ".join(args), args, input=input, env={"NO_COLOR": "1", **(env or {})}
            )

    def assert_fits(self, text: str, columns: int) -> None:
        for line in text.splitlines():
            self.assertLessEqual(display_width(line), columns - 1, f"{line!r} is too wide")


# --- 1. jzr jwt ----------------------------------------------------------------


def claim_rows(piped_stdout: str) -> list[tuple[str, str]]:
    """Time rows read from the plain claim lines, without the status word."""
    rows = []
    for line in piped_stdout.splitlines():
        match = re.match(r"^(exp|iat|nbf)  (.*)$", line)
        if match:
            value = re.sub(r"   (not expired|expired|not yet valid)$", "", match.group(2))
            rows.append((match.group(1), value))
    return rows


class JwtStyledTests(Ways):
    def setUp(self) -> None:
        super().setUp()
        clock = mock.patch("jzr_tools.core.timestamp.now", return_value=NOW * 1_000_000)
        clock.start()
        self.addCleanup(clock.stop)

    def lines(self, result) -> list[str]:  # noqa: ANN001
        return result.stdout.splitlines()

    def test_header_payload_and_times_are_three_cards_in_order(self) -> None:
        piped, styled = self.ways(["jwt", make_token()])
        header = T.card("Header", [("alg", "HS256"), ("typ", "JWT")])
        payload = T.card("Payload", [("sub", "123"), ("exp", "1795348800"), ("iat", "1795255200")])
        times = T.card(
            "Times",
            [
                ("exp", "2026-11-22T12:00:00Z (in 1 day)"),
                ("iat", "2026-11-21T10:00:00Z (2 hours ago)"),
                ("nbf", "not present"),
            ],
        )
        out = styled.stdout
        for card in (header, payload, times):
            self.assertIn(card, out)
        self.assertLess(out.index(header), out.index(payload))
        self.assertLess(out.index(payload), out.index(times))
        self.assertEqual(0, styled.exit_code)

    def test_the_styled_view_has_no_raw_json_block_and_no_plain_headings(self) -> None:
        piped, styled = self.ways(["jwt", make_token()])
        self.assertTrue(piped.stdout.startswith("Header\n{\n"), "the plain form changed")
        self.assertNotIn("{", styled.stdout)
        self.assertNotIn('"alg"', styled.stdout)
        self.assertFalse(
            any(line in ("Header", "Payload") for line in styled.stdout.splitlines()),
            "a bare heading line is left over from the plain form",
        )
        self.assertNotIn("   not expired", styled.stdout)

    def test_strings_are_shown_as_they_are_and_other_values_as_compact_json(self) -> None:
        payload = {
            "sub": "Zoë",
            "aud": ["a", "b"],
            "admin": True,
            "gone": None,
            "ratio": 1.5,
            "obj": {"x": 1, "y": "é"},
            "exp": jwt_cli.EXP,
        }
        _, styled = self.ways(["jwt", make_token(payload)])
        rows = [
            ("sub", "Zoë"),
            ("aud", '["a", "b"]'),
            ("admin", "true"),
            ("gone", "null"),
            ("ratio", "1.5"),
            ("obj", '{"x": 1, "y": "é"}'),
            ("exp", str(jwt_cli.EXP)),
        ]
        self.assertIn(T.card("Payload", rows), styled.stdout)

    def test_rows_follow_the_token_order_not_alphabetical(self) -> None:
        token = make_token(
            {"z": "last?", "a": "first?", "exp": jwt_cli.EXP}, {"typ": "JWT", "alg": "HS256"}
        )
        _, styled = self.ways(["jwt", token])
        self.assertIn(T.card("Header", [("typ", "JWT"), ("alg", "HS256")]), styled.stdout)
        self.assertIn(
            T.card("Payload", [("z", "last?"), ("a", "first?"), ("exp", str(jwt_cli.EXP))]),
            styled.stdout,
        )

    def test_an_empty_object_is_one_row_that_says_so(self) -> None:
        token = make_token({}, {"alg": "none"})
        piped, styled = self.ways(["jwt", token])
        # The plain form still prints the objects as JSON.
        self.assertTrue(piped.stdout.startswith("Header\n"), piped.stdout)
        self.assertIn("(empty)", styled.stdout)
        titles = [line for line in styled.stdout.splitlines() if "Payload" in line]
        self.assertEqual(1, len(titles), styled.stdout)
        self.assertEqual(0, styled.exit_code)

    def test_the_times_card_uses_the_values_of_the_plain_claim_lines(self) -> None:
        cases = {
            "all three": {"exp": NOW - 60, "iat": NOW - 3600, "nbf": NOW + 7200},
            "text instead of a number": {"exp": "soon", "iat": NOW},
            "out of range": {"exp": 10**30},
            "none": {"sub": "x"},
        }
        for name, payload in cases.items():
            with self.subTest(name):
                piped, styled = self.ways(["jwt", make_token(payload)])
                rows = claim_rows(piped.stdout)
                self.assertEqual(["exp", "iat", "nbf"], [key for key, _ in rows])
                self.assertIn(T.card("Times", rows), styled.stdout)

    def test_time_problems_are_named_in_the_value(self) -> None:
        _, styled = self.ways(["jwt", make_token({"exp": "soon", "nbf": 10**30})])
        self.assertIn('"soon" (not a number)', styled.stdout)
        self.assertIn("(out of range)", styled.stdout)

    def test_an_expired_token_gets_a_fail_line_and_still_exits_zero(self) -> None:
        piped, styled = self.ways(["jwt", make_token({"sub": "9", "exp": NOW - 60})])
        self.assertEqual(0, styled.exit_code)
        self.assertIn(T.status("fail", "token expired"), self.lines(styled))
        self.assertNotIn("   expired", styled.stdout)
        # The status line comes after the cards.
        self.assertLess(styled.stdout.index("Times"), styled.stdout.index("token expired"))

    def test_a_token_that_is_not_yet_valid_gets_a_warn_line(self) -> None:
        _, styled = self.ways(["jwt", make_token({"exp": jwt_cli.EXP, "nbf": NOW + 7200})])
        self.assertIn(T.status("warn", "not yet valid"), self.lines(styled))
        self.assertNotIn(T.mark("fail"), styled.stdout)
        self.assertEqual(0, styled.exit_code)

    def test_a_good_token_has_no_fail_or_warn_status_line(self) -> None:
        _, styled = self.ways(["jwt", make_token()])
        self.assertNotIn("token expired", styled.stdout)
        self.assertNotIn("not yet valid", styled.stdout)
        for line in self.lines(styled):
            self.assertFalse(line.startswith((T.mark("fail"), T.mark("warn"))), line)
        for line in self.lines(styled):
            if line.startswith(T.mark("ok")):
                self.assertEqual(T.status("ok", "not expired"), line)

    def test_no_secret_gives_a_warn_line_on_stderr(self) -> None:
        piped, styled = self.ways(["jwt", make_token()])
        self.assertEqual(NOT_CHECKED + "\n", piped.stderr)
        self.assertEqual(T.status("warn", NOT_CHECKED) + "\n", styled.stderr)

    def test_signature_lines_keep_their_marks_and_the_note_goes_away_with_a_secret(self) -> None:
        token = make_token()
        for secret, word, mark, code in (
            (SECRET, "valid", "ok", 0),
            ("other", "INVALID", "fail", 1),
        ):
            with self.subTest(word):
                _, styled = self.ways(
                    ["jwt", token, "--secret-env", "JWT_SECRET"], env={"JWT_SECRET": secret}
                )
                self.assertIn(T.status(mark, f"signature {word}"), self.lines(styled))
                self.assertEqual("", styled.stderr)
                self.assertEqual(code, styled.exit_code)
                self.assertTrue(styled.stdout.rstrip("\n").endswith(f"signature {word}"))

    def test_require_valid_names_the_reason_with_a_fail_mark_on_stderr(self) -> None:
        expired = make_token({"sub": "9", "exp": NOW - 60})
        piped, styled = self.ways(["jwt", expired, "--require-valid"])
        self.assertEqual(1, styled.exit_code)
        self.assertIn("not valid: expired\n", piped.stderr)
        self.assertIn(T.status("fail", "not valid: expired") + "\n", styled.stderr)
        self.assertIn(T.status("warn", NOT_CHECKED) + "\n", styled.stderr)
        self.assertNotIn("not valid: expired", styled.stdout)
        # The stdout view is the same as without the flag.
        _, without = self.ways(["jwt", expired])
        self.assertEqual(without.stdout, styled.stdout)
        self.assertEqual(0, without.exit_code)

    def test_require_valid_lists_every_reason_in_one_fail_line(self) -> None:
        token = make_token({"exp": NOW - 60, "nbf": NOW + 7200})
        _, styled = self.ways(
            ["jwt", token, "--require-valid", "--secret-env", "JWT_SECRET"],
            env={"JWT_SECRET": "other"},
        )
        self.assertEqual(1, styled.exit_code)
        self.assertEqual(
            T.status("fail", "not valid: expired, not yet valid, signature invalid") + "\n",
            styled.stderr,
        )

    def test_a_good_token_passes_require_valid_quietly(self) -> None:
        _, styled = self.ways(
            ["jwt", make_token(), "--require-valid", "--secret-env", "JWT_SECRET"],
            env={"JWT_SECRET": SECRET},
        )
        self.assertEqual(0, styled.exit_code)
        self.assertEqual("", styled.stderr)

    def test_a_token_that_cannot_be_decoded_is_a_fail_line_on_stderr(self) -> None:
        for token in ("abc.def", "a.b.c"):
            with self.subTest(token):
                piped, styled = self.ways(["jwt", token])
                self.assertEqual(1, styled.exit_code)
                self.assertEqual("", styled.stdout)
                self.assertEqual(jwt_cli.DECODE_FAILED + "\n", piped.stderr)
                self.assertEqual(T.status("fail", jwt_cli.DECODE_FAILED) + "\n", styled.stderr)

    def test_the_token_is_read_from_stdin_in_the_styled_form_too(self) -> None:
        _, styled = self.ways(["jwt"], input=make_token() + "\n")
        self.assertIn(T.card("Header", [("alg", "HS256"), ("typ", "JWT")]), styled.stdout)

    def test_json_output_is_not_styled(self) -> None:
        token = make_token({"sub": "9", "exp": NOW - 60})
        piped, styled = self.ways(["jwt", token, "--json"], styled_form=None)
        self.assertEqual(piped.stdout, styled.stdout)
        document = json.loads(styled.stdout)
        self.assertEqual("expired", document["claims"]["exp"]["status"])
        self.assertEqual(0, styled.exit_code)
        for mark in MARKS + "╭│":
            self.assertNotIn(mark, styled.stdout)

    def test_json_exit_codes_do_not_change(self) -> None:
        expired = make_token({"exp": NOW - 60})
        _, styled = self.ways(["jwt", expired, "--json", "--require-valid"], styled_form=None)
        self.assertEqual(1, styled.exit_code)
        json.loads(styled.stdout)

    def test_a_long_value_is_cut_to_the_terminal_width(self) -> None:
        token = make_token({"sub": "x" * 300, "exp": jwt_cli.EXP})
        result = self.at_width(["jwt", token], 60)
        self.assertEqual(0, result.exit_code, result.stderr)
        self.assertIn("Payload", result.stdout)
        self.assertNotIn("x" * 300, result.stdout)
        self.assertIn("xxxxx", result.stdout)
        self.assert_fits(result.stdout, 60)


# --- 2. jzr data convert -o ------------------------------------------------------


def wrote(piped_stderr: str) -> tuple[str, str]:
    """The target and the bracketed detail of the plain ``wrote X (detail)`` line."""
    match = re.match(r"^wrote (\S+?)(?: \((.*)\))?$", piped_stderr.splitlines()[0])
    assert match, f"no wrote line in {piped_stderr!r}"
    return match.group(1), match.group(2) or ""


CSV_NOTE = "CSV cells were kept as text; --types reads numbers, true/false and empty cells"


class DataConvertStyledTests(Ways):
    def setUp(self) -> None:
        super().setUp()
        self.put("rows.csv", "name,age\nAda,36\nGrace,45\n")
        self.put("a.json", '{"a": 1}')
        self.put("broken.json", '{"a": ')

    def test_the_wrote_line_becomes_the_ok_result_line_on_stderr(self) -> None:
        piped, styled = self.ways(["data", "convert", "a.json", "-o", "a.yaml", "--overwrite"])
        self.assertTrue(piped.stderr.startswith("wrote a.yaml ("), piped.stderr)
        target, detail = wrote(piped.stderr)
        self.assertEqual("", styled.stdout)
        self.assertEqual(T.result("ok", "a.json", target, detail) + "\n", styled.stderr)
        self.assertEqual(0, styled.exit_code)
        self.assertEqual("a: 1\n", (self.work / "a.yaml").read_text(encoding="utf-8"))

    def test_the_line_starts_with_the_mark_and_has_source_arrow_target_detail(self) -> None:
        _, styled = self.ways(["data", "convert", "a.json", "-o", "a.yaml", "--overwrite"])
        self.assertRegex(styled.stderr, r"\A✓ a\.json → a\.yaml  \S.*\n\Z")
        self.assertNotIn("wrote", styled.stderr)

    def test_notes_become_warn_lines_after_the_result_line(self) -> None:
        piped, styled = self.ways(
            ["data", "convert", "rows.csv", "--to", "json", "-o", "rows.json", "--overwrite"]
        )
        self.assertEqual(f"note: {CSV_NOTE}", piped.stderr.splitlines()[1])
        target, detail = wrote(piped.stderr)
        self.assertEqual(
            T.result("ok", "rows.csv", target, detail) + "\n" + T.status("warn", CSV_NOTE) + "\n",
            styled.stderr,
        )

    def test_notes_alone_are_warn_lines_when_the_data_goes_to_stdout(self) -> None:
        piped, styled = self.ways(["data", "convert", "rows.csv", "--to", "yaml"])
        self.assertEqual(piped.stdout, styled.stdout)
        self.assertEqual(f"note: {CSV_NOTE}\n", piped.stderr)
        self.assertEqual(T.status("warn", CSV_NOTE) + "\n", styled.stderr)
        self.assertEqual(0, styled.exit_code)

    def test_data_on_stdout_without_notes_prints_nothing_on_stderr(self) -> None:
        piped, styled = self.ways(["data", "convert", "a.json", "--to", "yaml"], styled_form=False)
        self.assertEqual("a: 1\n", styled.stdout)
        self.assertEqual("", piped.stderr)
        self.assertEqual("", styled.stderr)

    def test_an_excel_file_keeps_its_row_and_cell_counts_in_the_detail(self) -> None:
        self.put("list.json", '[{"a": 1, "b": "x"}]')
        piped, styled = self.ways(["data", "convert", "list.json", "--to", "xlsx", "--overwrite"])
        target, detail = wrote(piped.stderr)
        self.assertEqual("list.xlsx", target)
        self.assertRegex(detail, r"1 sheet, 1 row")
        self.assertEqual("", styled.stdout)
        self.assertEqual(T.result("ok", "list.json", target, detail) + "\n", styled.stderr)

    def test_standard_input_is_the_source(self) -> None:
        piped, styled = self.ways(
            ["data", "convert", "--from", "json", "--to", "yaml", "-o", "s.yaml", "--overwrite"],
            input='{"a": 1}',
        )
        _, detail = wrote(piped.stderr)
        self.assertRegex(styled.stderr, r"\A✓ <?stdin>? → s\.yaml  " + re.escape(detail) + r"\n\Z")

    def test_an_error_is_a_fail_result_line_for_the_label(self) -> None:
        piped, styled = self.ways(["data", "convert", "broken.json", "--to", "yaml"])
        self.assertEqual(1, styled.exit_code)
        self.assertEqual("", styled.stdout)
        label, error = piped.stderr.rstrip("\n").split(": ", 1)
        self.assertEqual("broken.json", label)
        self.assertEqual(T.result("fail", "broken.json", detail=error) + "\n", styled.stderr)
        self.assertTrue(styled.stderr.startswith(T.mark("fail") + " broken.json"))

    def test_an_error_with_an_output_file_writes_nothing(self) -> None:
        _, styled = self.ways(["data", "convert", "broken.json", "-o", "out.yaml", "--overwrite"])
        self.assertEqual(1, styled.exit_code)
        self.assertTrue(styled.stderr.startswith(T.mark("fail") + " broken.json"), styled.stderr)
        self.assertFalse((self.work / "out.yaml").exists())

    def test_an_error_on_standard_input_names_stdin(self) -> None:
        piped, styled = self.ways(["data", "convert", "--from", "json", "--to", "yaml"], input="")
        self.assertEqual(1, styled.exit_code)
        label, error = piped.stderr.rstrip("\n").split(": ", 1)
        self.assertEqual(T.result("fail", label, detail=error) + "\n", styled.stderr)

    def test_usage_errors_stay_exactly_as_they_are(self) -> None:
        self.put("rows.json", "[]")
        for args in (
            ["data", "convert", "rows.csv", "--to", "json", "-o", "rows.json"],
            ["data", "convert", "rows.csv"],
            ["data", "convert", "missing.csv", "--to", "json"],
        ):
            with self.subTest(args=args):
                piped, styled = self.ways(args, styled_form=False)
                self.assertEqual(2, styled.exit_code)
                self.assertEqual(piped.stderr, styled.stderr)
                self.assertEqual("", styled.stdout)

    def test_a_long_line_is_cut_to_the_terminal_width(self) -> None:
        name = "long-" + "n" * 60 + ".json"
        self.put(name, '{"a": 1}')
        result = self.at_width(["data", "convert", name, "-o", "out.yaml", "--overwrite"], 40)
        self.assertEqual(0, result.exit_code, result.stderr)
        self.assertTrue(result.stderr.startswith(T.mark("ok")), result.stderr)
        self.assert_fits(result.stderr, 40)


# --- 3. jzr pdf text failures ---------------------------------------------------------


class PdfTextStyledTests(Ways):
    def fails(self, args):  # noqa: ANN001, ANN201
        piped, styled = self.ways(["pdf", "text", *args])
        self.assertEqual(1, styled.exit_code)
        self.assertEqual("", styled.stdout)
        name, message = piped.stderr.rstrip("\n").split(": ", 1)
        self.assertEqual(args[0], name)
        self.assertEqual(T.result("fail", name, detail=message) + "\n", styled.stderr)
        self.assertTrue(styled.stderr.startswith(T.mark("fail") + f" {name}"), styled.stderr)
        return message

    def test_a_scanned_pdf_is_a_fail_result_line(self) -> None:
        self.put("scan.pdf", po.fx.with_image(2))
        message = self.fails(["scan.pdf"])
        self.assertEqual("no selectable text; the PDF may be scanned (there is no OCR)", message)

    def test_a_blank_pdf_and_markdown_fail_the_same_way(self) -> None:
        self.put("blank.pdf", po.fx.blank([(200, 200)]))
        self.fails(["blank.pdf"])
        self.fails(["blank.pdf", "--markdown"])

    def test_other_failures_are_fail_lines_too(self) -> None:
        self.put("plain.pdf", po.fx.not_a_pdf())
        self.put("locked.pdf", po.fx.encrypted(2))
        self.assertEqual("damaged or not a PDF", self.fails(["plain.pdf"]))
        self.assertIn("encrypted PDFs are not supported", self.fails(["locked.pdf"]))

    def test_a_failure_with_an_output_file_writes_nothing(self) -> None:
        self.put("scan.pdf", po.fx.with_image(1))
        self.fails(["scan.pdf", "-o", "out.txt"])
        self.assertFalse((self.work / "out.txt").exists())

    def test_the_failure_line_is_cut_to_the_terminal_width(self) -> None:
        self.put("scan.pdf", po.fx.with_image(1))
        result = self.at_width(["pdf", "text", "scan.pdf"], 40)
        self.assertEqual(1, result.exit_code)
        self.assertTrue(result.stderr.startswith(T.mark("fail") + " scan.pdf"), result.stderr)
        self.assert_fits(result.stderr, 40)

    def test_usage_errors_keep_their_form_and_exit_code(self) -> None:
        self.put("two.pdf", po.fx.marked(2))
        piped, styled = self.ways(["pdf", "text", "two.pdf", "--pages", "9"], styled_form=False)
        self.assertEqual(2, styled.exit_code)
        self.assertEqual(piped.stderr, styled.stderr)

    def test_success_prints_the_same_text_on_stdout(self) -> None:
        self.put("two.pdf", po.fx.text_pdf(["alpha", "beta"]))
        piped, styled = self.ways(["pdf", "text", "two.pdf"], styled_form=False)
        self.assertEqual(0, styled.exit_code)
        self.assertIn("alpha", styled.stdout)
        self.assertEqual(piped.stdout, styled.stdout)
        self.assertEqual("", styled.stderr)


# --- 4a. jzr agent skill ------------------------------------------------------------------


def skill_rows(piped_stdout: str) -> tuple[list[tuple[str, str]], str]:
    """The ``name: description`` rows of the plain list, and its last (hint) line."""
    *rows, hint = piped_stdout.splitlines()
    return [tuple(row.split(": ", 1)) for row in rows], hint  # type: ignore[misc]


class AgentSkillStyledTests(Ways):
    HINT = "Print one with: jzr agent skill NAME"

    def test_the_list_is_a_framed_table_titled_skills(self) -> None:
        piped, styled = self.ways(["agent", "skill"])
        rows, hint = skill_rows(piped.stdout)
        self.assertEqual(self.HINT, hint)
        self.assertGreaterEqual(len(rows), 2)
        lines = styled.stdout.splitlines()
        self.assertTrue(lines[0].startswith("╭"), lines[0])
        self.assertIn("Skills", lines[0])
        self.assertTrue(any(line.startswith("╰") for line in lines), styled.stdout)
        header = next(line for line in lines if "Name" in line and "Description" in line)
        self.assertLess(header.index("Name"), header.index("Description"))
        for name, description in rows:
            with self.subTest(name):
                row = [line for line in lines if name in line]
                self.assertEqual(1, len(row), (name, styled.stdout))
                self.assertIn(description, row[0])
                self.assertNotIn(f"{name}: ", styled.stdout)
        self.assertEqual(0, styled.exit_code)
        self.assertEqual("", styled.stderr)

    def test_the_rows_keep_the_order_of_the_plain_list(self) -> None:
        piped, styled = self.ways(["agent", "skill"])
        rows, _ = skill_rows(piped.stdout)
        positions = [styled.stdout.index(name) for name, _ in rows]
        self.assertEqual(sorted(positions), positions)

    def test_an_info_hint_follows_the_table(self) -> None:
        _, styled = self.ways(["agent", "skill"])
        lines = styled.stdout.splitlines()
        self.assertEqual(T.status("info", self.HINT), lines[-1])
        bottom = max(i for i, line in enumerate(lines) if line.startswith("╰"))
        self.assertLess(bottom, len(lines) - 1)
        self.assertEqual(1, styled.stdout.count(self.HINT))

    def test_descriptions_are_cut_to_the_terminal_width(self) -> None:
        piped, _ = self.ways(["agent", "skill"])
        rows, _ = skill_rows(piped.stdout)
        self.assertTrue(all(len(description) > 80 for _, description in rows))
        result = self.at_width(["agent", "skill"], 80)
        self.assertEqual(0, result.exit_code)
        self.assert_fits(result.stdout, 80)
        self.assertIn("Skills", result.stdout)
        for name, description in rows:
            self.assertIn(name, result.stdout)
            self.assertNotIn(description, result.stdout)
        self.assertIn(self.HINT, result.stdout)

    def test_one_skill_and_its_path_are_not_styled(self) -> None:
        piped, _ = self.ways(["agent", "skill"])
        name = skill_rows(piped.stdout)[0][0][0]
        for args in (
            ["agent", "skill", name],
            ["agent", "skill", name, "--path"],
            ["agent", "skill", "--path"],
        ):
            with self.subTest(args=args):
                p, s = self.ways(args, styled_form=False)
                self.assertEqual(p.stdout, s.stdout)
                self.assertEqual(0, s.exit_code)
        self.assertNotIn("╭", self.styled(["agent", "skill", name]).stdout)

    def test_an_unknown_skill_is_still_a_usage_error(self) -> None:
        piped, styled = self.ways(["agent", "skill", "nope"], styled_form=False)
        self.assertEqual(2, styled.exit_code)
        self.assertEqual(piped.stderr, styled.stderr)


# --- 4b. jzr completion install / remove: the Shell line ---------------------------------------


class CompletionShellLineTests(cic.CompletionInstallCase):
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

    def runs(self, steps: list[list[str]]):  # noqa: ANN201
        """The steps run piped, plain-forced, styled and coloured, each in a fresh home."""
        found = {}
        for name, env in (
            ("piped", {}),
            ("plain", PLAIN_ENV),
            ("styled", STYLED_ENV),
            ("coloured", {"FORCE_COLOR": "1"}),
        ):
            self.reset()
            found[name] = [self.go(env, *args) for args in steps]
        self.assertEqual(found["piped"], found["plain"], "JZR_PLAIN=1 differs from piped")
        for out, err, _ in found["styled"]:
            self.assertNotIn("\x1b", out + err)
        self.assertTrue(any("\x1b" in out + err for out, err, _ in found["coloured"]))
        self.assertEqual(
            found["styled"],
            [(ANSI.sub("", out), ANSI.sub("", err), code) for out, err, code in found["coloured"]],
        )
        return found["piped"], found["styled"]

    def shell_lines(self, text: str) -> list[str]:
        return [line for line in text.splitlines() if "Shell:" in line]

    def test_install_and_remove_mark_the_shell_line_with_info(self) -> None:
        steps = [["install"], ["remove"]]
        piped, styled = self.runs(steps)
        for index in range(len(steps)):
            with self.subTest(step=steps[index]):
                self.assertEqual(
                    ["Shell: bash (parent process)"], self.shell_lines(piped[index][0])
                )
                self.assertEqual(piped[index][0].splitlines()[0], "Shell: bash (parent process)")
                self.assertEqual(
                    T.status("info", "Shell: bash (parent process)"),
                    styled[index][0].splitlines()[0],
                )
                self.assertEqual(
                    [T.status("info", "Shell: bash (parent process)")],
                    self.shell_lines(styled[index][0]),
                )
                self.assertEqual(piped[index][2], styled[index][2])
                self.assertEqual(piped[index][0].count("\n"), styled[index][0].count("\n"))

    def test_dry_run_marks_the_shell_line_too(self) -> None:
        piped, styled = self.runs([["install", "--dry-run"], ["remove", "--dry-run"]])
        for index in range(2):
            with self.subTest(step=index):
                self.assertEqual(
                    T.status("info", piped[index][0].splitlines()[0]),
                    styled[index][0].splitlines()[0],
                )
                self.assertTrue(piped[index][0].startswith("Shell: bash"))

    def test_every_shell_of_a_run_gets_its_own_marked_line(self) -> None:
        self.ancestors = self.launchers(self.ancestor("bash.exe"))
        self.pwsh = "C:/Program Files/PowerShell/7/pwsh.exe"
        windows_ps = "C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
        self.profiles[self.pwsh] = self.home / "Documents" / "PowerShell" / "profile.ps1"
        self.profiles[windows_ps] = self.home / "Documents" / "WindowsPowerShell" / "profile.ps1"
        self.on_path = [self.pwsh, windows_ps]
        piped, styled = self.runs([["install", "powershell"]])
        plain_lines = self.shell_lines(piped[0][0])
        self.assertEqual(2, len(plain_lines), piped[0][0])
        self.assertEqual(
            [T.status("info", line) for line in plain_lines], self.shell_lines(styled[0][0])
        )
        self.assertEqual(piped[0][2], styled[0][2])

    def test_a_powershell_parent_process_line_is_marked(self) -> None:
        pwsh = "C:/Program Files/PowerShell/7/pwsh.exe"
        self.ancestors = self.launchers(self.ancestor("pwsh.exe", pwsh))
        self.profiles[pwsh] = self.home / "Documents" / "PowerShell" / "profile.ps1"
        piped, styled = self.runs([["install"]])
        self.assertEqual(
            "Shell: powershell (pwsh.exe, parent process)", piped[0][0].splitlines()[0]
        )
        self.assertEqual(
            T.status("info", "Shell: powershell (pwsh.exe, parent process)"),
            styled[0][0].splitlines()[0],
        )

    def test_a_named_shell_is_marked(self) -> None:
        piped, styled = self.runs([["install", "zsh"]])
        self.assertTrue(piped[0][0].startswith("Shell: zsh"), piped[0][0])
        self.assertEqual(
            T.status("info", piped[0][0].splitlines()[0]), styled[0][0].splitlines()[0]
        )

    def test_the_marked_line_is_cut_to_a_narrow_terminal(self) -> None:
        self.reset()
        quiet = {name: None for name in SWITCHES}
        with (
            mock.patch("jzr_tools.terminal._is_terminal", return_value=True),
            mock.patch(
                "jzr_tools.terminal.shutil.get_terminal_size",
                return_value=os.terminal_size((20, 24)),
            ),
        ):
            result = self.runner.invoke(
                app,
                ["completion", "install", "--dry-run"],
                env={**self.env, **quiet, "NO_COLOR": "1"},
            )
        first = result.stdout.splitlines()[0]
        self.assertTrue(first.startswith(T.mark("info") + " Shell: bash"), first)
        self.assertLessEqual(display_width(first), 19)


if __name__ == "__main__":
    unittest.main()
