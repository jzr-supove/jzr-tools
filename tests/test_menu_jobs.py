"""Job logic behind the Explorer menu's progress window (`jzr_tools.core.menu_jobs`).

Nothing here opens a window, runs jzr, waits for real time or touches the
registry. Queues live in temporary folders; the clock and the sleep used by
`run_batch` are fakes, so settling takes no real time.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

from jzr_tools.core import explorer_menu
from jzr_tools.core.menu_jobs import (
    JobResult,
    MenuQueue,
    cleanup_temp,
    read_result,
    run_batch,
    run_file,
    summary,
    windowless_python,
)


def made(source: str, output: str) -> JobResult:
    return JobResult(status="made", source=source, output=output, message="")


def failed(source: str, message: str) -> JobResult:
    return JobResult(status="failed", source=source, output=None, message=message)


def skipped(source: str, message: str) -> JobResult:
    return JobResult(status="skipped", source=source, output=None, message=message)


class WindowlessPythonTests(unittest.TestCase):
    def test_uses_pythonw_beside_python_when_it_exists(self) -> None:
        python = os.path.join("C:\\", "Program Files", "Py", "python.exe")

        result = windowless_python(python, exists=lambda path: str(path).lower().endswith("pythonw.exe"))

        self.assertEqual(
            os.path.normcase(result),
            os.path.normcase(os.path.join("C:\\", "Program Files", "Py", "pythonw.exe")),
        )

    def test_checks_the_file_beside_the_interpreter(self) -> None:
        asked: list[str] = []
        python = os.path.join("C:\\", "Py", "python.exe")

        windowless_python(python, exists=lambda path: asked.append(str(path)) or False)

        self.assertEqual(
            [os.path.normcase(p) for p in asked],
            [os.path.normcase(os.path.join("C:\\", "Py", "pythonw.exe"))],
        )

    def test_matches_the_python_name_ignoring_case(self) -> None:
        python = os.path.join("C:\\", "Py", "Python.EXE")

        result = windowless_python(python, exists=lambda path: True)

        self.assertEqual(
            os.path.normcase(result),
            os.path.normcase(os.path.join("C:\\", "Py", "pythonw.exe")),
        )

    def test_keeps_python_when_there_is_no_pythonw(self) -> None:
        python = os.path.join("C:\\", "Py", "python.exe")

        self.assertEqual(windowless_python(python, exists=lambda path: False), python)

    def test_leaves_other_program_names_alone(self) -> None:
        program = os.path.join("C:\\", "Tools", "jzr.exe")

        self.assertEqual(windowless_python(program, exists=lambda path: True), program)


class ReadResultTests(unittest.TestCase):
    SRC = r"C:\my pictures\holiday photo.png"

    def test_a_result_line_means_made_and_names_the_output(self) -> None:
        out = r"C:\my pictures\holiday photo.webp"

        result = read_result(
            self.SRC,
            ["image", "convert", self.SRC, "--to", "webp"],
            0,
            f"{self.SRC} -> {out} (308 B)\n1 converted\n",
            "",
        )

        self.assertEqual(result.status, "made")
        self.assertEqual(result.source, self.SRC)
        self.assertEqual(result.output, out)

    def test_a_compress_line_with_a_size_summary_still_gives_the_output(self) -> None:
        out = r"C:\my pictures\holiday photo_compressed.png"

        result = read_result(
            self.SRC,
            ["image", "compress", self.SRC],
            0,
            f"{self.SRC} -> {out} (1.1 kB -> 810 B, -24%, kept 400x300)\n1 compressed\n",
            "",
        )

        self.assertEqual(result.status, "made")
        self.assertEqual(result.output, out)

    def test_a_skip_line_is_skipped_even_though_jzr_exits_0(self) -> None:
        result = read_result(
            self.SRC,
            ["image", "convert", self.SRC, "--to", "webp"],
            0,
            f"skip {self.SRC}: target exists (use --overwrite)\n1 skipped\n",
            "",
        )

        self.assertEqual(result.status, "skipped")
        self.assertEqual(result.source, self.SRC)
        self.assertEqual(result.message, "target exists (use --overwrite)")

    def test_a_skip_line_on_stderr_is_skipped(self) -> None:
        result = read_result(
            self.SRC,
            ["image", "convert", self.SRC, "--to", "webp"],
            0,
            "1 skipped\n",
            f"skip {self.SRC}: target exists (use --overwrite)\n",
        )

        self.assertEqual(result.status, "skipped")
        self.assertEqual(result.message, "target exists (use --overwrite)")

    def test_a_fail_line_on_stderr_is_failed_with_its_reason(self) -> None:
        result = read_result(
            self.SRC,
            ["image", "convert", self.SRC, "--to", "webp"],
            1,
            "1 failed\n",
            f"fail {self.SRC}: not a readable image\n",
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.message, "not a readable image")

    def test_a_fail_line_is_failed_with_its_reason(self) -> None:
        result = read_result(
            self.SRC,
            ["image", "convert", self.SRC, "--to", "webp"],
            1,
            f"fail {self.SRC}: not a readable image\n1 failed\n",
            "",
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.message, "not a readable image")

    def test_the_fail_line_wins_over_noise_on_stderr(self) -> None:
        result = read_result(
            self.SRC,
            ["image", "resize", self.SRC],
            1,
            f"fail {self.SRC}: not a readable image\n",
            "warning: something else\n",
        )

        self.assertEqual(result.message, "not a readable image")

    def test_a_usage_error_gives_the_last_line_of_stderr(self) -> None:
        stderr = (
            "Usage: jzr image convert [OPTIONS] FILE...\n"
            "Try 'jzr image convert --help' for help.\n"
            "\n"
            "Error: Invalid value for 'FILE': File 'x.png' does not exist.\n"
            "\n"
        )

        result = read_result(self.SRC, ["image", "convert", "x.png"], 2, "", stderr)

        self.assertEqual(result.status, "failed")
        self.assertEqual(
            result.message, "Error: Invalid value for 'FILE': File 'x.png' does not exist."
        )

    def test_a_non_zero_exit_with_no_output_names_the_exit_code(self) -> None:
        result = read_result(self.SRC, ["video", "compress", self.SRC], 3, "", "")

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.message, "jzr exited with code 3")

    def test_pdf_text_prints_no_line_so_exit_0_means_made_at_the_dash_o_path(self) -> None:
        pdf = r"C:\my docs\annual report.pdf"
        argv = explorer_menu.action_argv("pdf-markdown", pdf)

        result = read_result(pdf, argv, 0, "", "")

        self.assertEqual(result.status, "made")
        self.assertEqual(result.output, r"C:\my docs\annual report.md")

    def test_pdf_text_with_a_non_zero_exit_is_a_failure(self) -> None:
        pdf = r"C:\my docs\annual report.pdf"
        argv = explorer_menu.action_argv("pdf-markdown", pdf)

        result = read_result(pdf, argv, 1, "", "Error: password required\n")

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.message, "Error: password required")


class RunFileTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="jzr jobs ")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_a_missing_file_fails_without_running_anything(self) -> None:
        calls: list[list[str]] = []
        missing = str(self.folder / "gone.png")

        result = run_file("image-jpg", missing, lambda argv: calls.append(argv) or (0, "", ""))

        self.assertEqual(calls, [])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.source, missing)
        self.assertEqual(result.message, "file not found")

    def test_runs_the_action_argv_and_reads_the_result(self) -> None:
        source = self.folder / "a photo.png"
        source.write_bytes(b"x")
        out = str(self.folder / "a photo.jpg")
        calls: list[list[str]] = []

        def execute(argv: list[str]) -> tuple[int, str, str]:
            calls.append(list(argv))
            return 0, f"{source} -> {out} (1 B)\n1 converted\n", ""

        result = run_file("image-jpg", str(source), execute)

        self.assertEqual(calls, [explorer_menu.action_argv("image-jpg", str(source))])
        self.assertEqual(result.status, "made")
        self.assertEqual(result.output, out)

    def test_a_failing_run_is_reported_as_failed(self) -> None:
        source = self.folder / "bad.png"
        source.write_bytes(b"x")

        result = run_file(
            "image-jpg",
            str(source),
            lambda argv: (1, f"fail {source}: not a readable image\n1 failed\n", ""),
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.message, "not a readable image")


class CleanupTempTests(unittest.TestCase):
    SINCE = 1_700_000_000

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="jzr cleanup ")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def make(self, name: str, mtime: float) -> Path:
        path = self.folder / name
        path.write_bytes(b"x")
        os.utime(path, (mtime, mtime))
        return path

    def test_removes_temp_files_made_since_the_job_started(self) -> None:
        new = self.make(".jzr-tmp-abc123.webp", self.SINCE + 5)
        at_start = self.make(".jzr-tmp-exact", self.SINCE)

        removed = cleanup_temp(self.folder, self.SINCE)

        self.assertFalse(new.exists())
        self.assertFalse(at_start.exists())
        self.assertEqual({Path(p).name for p in removed}, {new.name, at_start.name})

    def test_keeps_temp_files_older_than_the_job(self) -> None:
        old = self.make(".jzr-tmp-old.webp", self.SINCE - 60)

        removed = cleanup_temp(self.folder, self.SINCE)

        self.assertTrue(old.exists())
        self.assertEqual(list(removed), [])

    def test_removes_temp_names_without_the_leading_dot_too(self) -> None:
        video = self.make("jzr-tmp-2187772a7dd6fadc.mp4", self.SINCE + 5)

        removed = cleanup_temp(self.folder, self.SINCE)

        self.assertFalse(video.exists())
        self.assertEqual([Path(p).name for p in removed], [video.name])

    def test_never_touches_other_files(self) -> None:
        keep = [
            self.make("photo.png", self.SINCE + 5),
            self.make("my-jzr-tmp-notes.png", self.SINCE + 5),
            self.make(".jzr-other", self.SINCE + 5),
            self.make("notes.jzr-tmp-x", self.SINCE + 5),
        ]

        removed = cleanup_temp(self.folder, self.SINCE)

        self.assertEqual(list(removed), [])
        self.assertTrue(all(path.exists() for path in keep))


class MenuQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="jzr queue ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def queue(self, action: str = "image-jpg") -> MenuQueue:
        return MenuQueue(self.root, action)

    def test_take_returns_entries_oldest_first(self) -> None:
        queue = self.queue()
        files = [rf"C:\my pictures\photo {n}.png" for n in (3, 1, 2, 10, 4)]
        for file in files:
            queue.add(file)

        self.assertEqual(queue.take(), files)

    def test_names_survive_the_round_trip_unchanged(self) -> None:
        queue = self.queue()
        name = "C:\\fotos\\caf\u00e9 \u65e5\u672c & 100%.png"
        queue.add(name)

        self.assertEqual(queue.take(), [name])

    def test_take_drains_the_queue(self) -> None:
        queue = self.queue()
        queue.add("a.png")

        self.assertEqual(queue.take(), ["a.png"])
        self.assertEqual(queue.take(), [])
        self.assertEqual(queue.pending(), 0)

    def test_pending_counts_entries_not_taken_yet(self) -> None:
        queue = self.queue()
        self.assertEqual(queue.pending(), 0)

        queue.add("a.png")
        queue.add("b.png")
        self.assertEqual(queue.pending(), 2)

        queue.take()
        queue.add("c.png")
        self.assertEqual(queue.pending(), 1)

    def test_taking_the_lock_does_not_count_as_a_pending_entry(self) -> None:
        queue = self.queue()

        self.assertTrue(queue.try_lock())

        self.assertEqual(queue.pending(), 0)
        self.assertEqual(queue.take(), [])

    def test_two_queue_objects_on_one_folder_share_the_entries(self) -> None:
        first, second = self.queue(), self.queue()
        first.add("a.png")

        self.assertEqual(second.pending(), 1)
        self.assertEqual(second.take(), ["a.png"])
        self.assertEqual(first.pending(), 0)

    def test_only_one_of_two_objects_gets_the_lock(self) -> None:
        first, second = self.queue(), self.queue()

        self.assertTrue(first.try_lock())
        self.assertFalse(second.try_lock())

    def test_unlocking_lets_the_other_object_take_the_lock(self) -> None:
        first, second = self.queue(), self.queue()
        first.try_lock()
        second.try_lock()

        first.unlock()

        self.assertTrue(second.try_lock())

    def test_the_same_object_can_lock_again_after_unlocking(self) -> None:
        queue = self.queue()
        self.assertTrue(queue.try_lock())
        queue.unlock()

        self.assertTrue(queue.try_lock())

    def test_actions_have_separate_queues_and_locks(self) -> None:
        jpg, compress = self.queue("image-jpg"), self.queue("image-compress")
        jpg.add("a.png")

        self.assertTrue(jpg.try_lock())
        self.assertTrue(compress.try_lock())
        self.assertEqual(compress.pending(), 0)
        self.assertEqual(jpg.pending(), 1)


class FakeTime:
    """A clock that only moves when `sleep` is called."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []
        self.on_sleep: list = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if len(self.sleeps) > 500:
            raise AssertionError("run_batch kept sleeping and never settled")
        self.now += seconds
        if self.on_sleep:
            self.on_sleep.pop(0)()


class RunBatchTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="jzr batch ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.time = FakeTime()
        self.events: list[tuple] = []
        self.ran: list[str] = []
        self.cancel = False
        self.queue = MenuQueue(self.root, "image-jpg")
        self.assertTrue(self.queue.try_lock())

    def run_one(self, file: str) -> JobResult:
        self.ran.append(file)
        return made(file, file + ".out")

    def batch(self, run_one=None, queue=None, settle: float = 0.4) -> list[JobResult]:
        return run_batch(
            queue or self.queue,
            run_one or self.run_one,
            lambda event: self.events.append(tuple(event)),
            settle=settle,
            clock=self.time.clock,
            sleep=self.time.sleep,
            cancelled=lambda: self.cancel,
        )

    def test_runs_each_queued_file_in_order_and_returns_the_results(self) -> None:
        for name in ("a.png", "b.png", "c.png"):
            self.queue.add(name)

        results = self.batch()

        self.assertEqual(self.ran, ["a.png", "b.png", "c.png"])
        self.assertEqual([r.source for r in results], ["a.png", "b.png", "c.png"])
        self.assertTrue(all(r.status == "made" for r in results))

    def test_events_alternate_start_and_result_for_each_file(self) -> None:
        self.queue.add("a.png")
        self.queue.add("b.png")

        results = self.batch()

        self.assertEqual(
            self.events,
            [
                ("start", "a.png", 1, 2),
                ("result", results[0]),
                ("start", "b.png", 2, 2),
                ("result", results[1]),
            ],
        )

    def test_waits_for_quiet_before_the_first_file_starts(self) -> None:
        self.queue.add("a.png")
        started_at: list[float] = []

        def run_one(file: str) -> JobResult:
            started_at.append(self.time.now)
            return made(file, "out")

        self.batch(run_one)

        self.assertGreaterEqual(started_at[0] - 1000.0, 0.4 - 1e-9)

    def test_an_entry_arriving_during_the_wait_extends_the_wait_and_joins_the_batch(self) -> None:
        self.queue.add("a.png")
        late = MenuQueue(self.root, "image-jpg")
        self.time.on_sleep.append(lambda: late.add("late.png"))
        queue_at_start: list[str] = []

        def run_one(file: str) -> JobResult:
            self.ran.append(file)
            queue_at_start.append(str(self.time.now))
            return made(file, "out")

        self.batch(run_one)

        self.assertEqual(self.ran, ["a.png", "late.png"])
        self.assertEqual(self.events[0], ("start", "a.png", 1, 2))
        # A full quiet period has to pass after the late entry arrived.
        first_start = float(queue_at_start[0])
        arrival = 1000.0 + self.time.sleeps[0]
        self.assertGreaterEqual(first_start - arrival, 0.4 - 1e-9)

    def test_files_added_while_running_are_picked_up_and_the_total_grows(self) -> None:
        self.queue.add("a.png")
        self.queue.add("b.png")
        other = MenuQueue(self.root, "image-jpg")

        def run_one(file: str) -> JobResult:
            self.ran.append(file)
            if file == "a.png":
                other.add("c.png")
            return made(file, "out")

        results = self.batch(run_one)

        self.assertEqual(self.ran, ["a.png", "b.png", "c.png"])
        self.assertEqual(len(results), 3)
        starts = [event[1:] for event in self.events if event[0] == "start"]
        self.assertEqual(
            starts, [("a.png", 1, 2), ("b.png", 2, 2), ("c.png", 3, 3)]
        )

    def test_a_file_queued_twice_runs_once(self) -> None:
        self.queue.add("a.png")
        self.queue.add("a.png")
        self.queue.add("b.png")

        results = self.batch()

        self.assertEqual(self.ran, ["a.png", "b.png"])
        self.assertEqual(len(results), 2)
        self.assertEqual(self.events[0], ("start", "a.png", 1, 2))

    def test_a_file_queued_again_while_it_runs_is_not_run_a_second_time(self) -> None:
        self.queue.add("a.png")
        other = MenuQueue(self.root, "image-jpg")

        def run_one(file: str) -> JobResult:
            self.ran.append(file)
            other.add("a.png")
            return made(file, "out")

        self.batch(run_one)

        self.assertEqual(self.ran, ["a.png"])

    def test_cancelling_stops_before_the_next_file(self) -> None:
        for name in ("a.png", "b.png", "c.png"):
            self.queue.add(name)

        def run_one(file: str) -> JobResult:
            self.ran.append(file)
            self.cancel = True
            return made(file, "out")

        results = self.batch(run_one)

        self.assertEqual(self.ran, ["a.png"])
        self.assertEqual([r.source for r in results], ["a.png"])
        self.assertNotIn(("start", "b.png", 2, 3), self.events)

    def test_cancelling_before_the_start_runs_nothing(self) -> None:
        self.queue.add("a.png")
        self.cancel = True

        results = self.batch()

        self.assertEqual(self.ran, [])
        self.assertEqual(results, [])

    def test_the_lock_is_released_at_the_end(self) -> None:
        self.queue.add("a.png")

        self.batch()

        self.assertTrue(MenuQueue(self.root, "image-jpg").try_lock())

    def test_the_lock_is_released_after_a_cancel(self) -> None:
        self.queue.add("a.png")
        self.cancel = True

        self.batch()

        self.assertTrue(MenuQueue(self.root, "image-jpg").try_lock())

    def test_an_entry_arriving_just_after_the_unlock_is_processed_when_the_lock_is_free(self) -> None:
        root = self.root
        ran = self.ran

        class LateArrival(MenuQueue):
            fired = False

            def unlock(self) -> None:
                super().unlock()
                if not LateArrival.fired:
                    LateArrival.fired = True
                    self.add("late.png")

        queue = LateArrival(root, "image-jpg")
        self.queue.unlock()
        self.assertTrue(queue.try_lock())
        queue.add("a.png")

        results = self.batch(queue=queue)

        self.assertEqual(ran, ["a.png", "late.png"])
        self.assertEqual([r.source for r in results], ["a.png", "late.png"])
        self.assertTrue(MenuQueue(root, "image-jpg").try_lock())

    def test_an_entry_arriving_after_the_unlock_is_left_to_whoever_took_the_lock(self) -> None:
        root = self.root
        newcomer = MenuQueue(root, "image-jpg")
        self.addCleanup(newcomer.unlock)

        class Handover(MenuQueue):
            def unlock(self) -> None:
                super().unlock()
                self.add("late.png")
                assert newcomer.try_lock()

        queue = Handover(root, "image-jpg")
        self.queue.unlock()
        self.assertTrue(queue.try_lock())
        queue.add("a.png")

        results = self.batch(queue=queue)

        self.assertEqual(self.ran, ["a.png"])
        self.assertEqual([r.source for r in results], ["a.png"])
        self.assertEqual(newcomer.pending(), 1)
        self.assertFalse(MenuQueue(root, "image-jpg").try_lock())

    def test_a_result_that_is_not_made_does_not_stop_the_batch(self) -> None:
        self.queue.add("a.png")
        self.queue.add("b.png")

        def run_one(file: str) -> JobResult:
            self.ran.append(file)
            return failed(file, "boom") if file == "a.png" else made(file, "out")

        results = self.batch(run_one)

        self.assertEqual(self.ran, ["a.png", "b.png"])
        self.assertEqual([r.status for r in results], ["failed", "made"])


class SummaryTests(unittest.TestCase):
    def test_one_made_file_is_named_after_its_output(self) -> None:
        result = summary([made(r"C:\d\a.png", r"C:\d\a.webp")])

        self.assertTrue(result.ok)
        self.assertEqual(result.title, "Done: a.webp")
        self.assertEqual(str(result.show), r"C:\d\a.webp")
        self.assertEqual(list(result.details), [])

    def test_several_made_files_are_counted_and_show_the_last_output(self) -> None:
        result = summary(
            [
                made(r"C:\d\a.png", r"C:\d\a.webp"),
                made(r"C:\d\b.png", r"C:\d\b.webp"),
                made(r"C:\d\c.png", r"C:\e\c.webp"),
            ]
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.title, "Done: 3 files")
        self.assertEqual(str(result.show), r"C:\e\c.webp")

    def test_a_mixed_batch_counts_each_kind_in_the_title(self) -> None:
        result = summary(
            [
                made(r"C:\d\a.png", r"C:\d\a.webp"),
                failed(r"C:\d\bad.png", "not a readable image"),
                made(r"C:\d\b.png", r"C:\d\b.webp"),
                skipped(r"C:\d\c.png", "target exists (use --overwrite)"),
            ]
        )

        self.assertFalse(result.ok)
        self.assertEqual(result.title, "2 made, 1 failed, 1 skipped")

    def test_details_list_each_problem_by_file_name_only(self) -> None:
        result = summary(
            [
                made(r"C:\d\a.png", r"C:\d\a.webp"),
                failed(r"C:\my dir\bad pic.png", "not a readable image"),
                skipped(r"C:\d\c.png", "target exists (use --overwrite)"),
            ]
        )

        self.assertEqual(
            list(result.details),
            [
                "bad pic.png: not a readable image",
                "c.png: target exists (use --overwrite)",
            ],
        )

    def test_show_is_the_last_output_even_when_the_last_file_failed(self) -> None:
        result = summary(
            [
                made(r"C:\d\a.png", r"C:\d\a.webp"),
                made(r"C:\d\b.png", r"C:\d\b.webp"),
                failed(r"C:\d\c.png", "boom"),
            ]
        )

        self.assertEqual(str(result.show), r"C:\d\b.webp")

    def test_nothing_made_means_nothing_to_show(self) -> None:
        result = summary([failed(r"C:\d\a.png", "boom"), skipped(r"C:\d\b.png", "exists")])

        self.assertFalse(result.ok)
        self.assertIsNone(result.show)
        self.assertIn("1 failed", result.title)
        self.assertIn("1 skipped", result.title)
        self.assertNotIn("made", result.title)

    def test_a_single_failure_is_not_ok_and_is_listed(self) -> None:
        result = summary([failed(r"C:\d\a.png", "file not found")])

        self.assertFalse(result.ok)
        self.assertEqual(list(result.details), ["a.png: file not found"])


if __name__ == "__main__":
    unittest.main()
