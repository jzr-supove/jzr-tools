"""The small progress window `jzr menu run` shows instead of a console.

The batch runs in a worker thread (`core.menu_jobs.run_batch`); its events
come back through a queue that the Tk main loop polls, so Tk is only ever
touched from the main thread.
"""

from __future__ import annotations

from collections.abc import Sequence
import os
import queue as queue_mod
import subprocess
import threading
import time

from jzr_tools.core import menu_jobs

WIDTH = 460
CLOSE_AFTER_MS = 2500
POLL_MS = 100


def _dpi_aware() -> None:
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        pass


def _temp_left(folder: str, since: float) -> bool:
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    for name in names:
        if name.startswith(menu_jobs.TEMP_PREFIXES):
            try:
                if os.stat(os.path.join(folder, name)).st_mtime >= since:
                    return True
            except OSError:
                continue
    return False


def _show_in_folder(path: str) -> None:
    try:
        subprocess.Popen(["explorer", f"/select,{path}"])  # noqa: S603, S607
    except OSError:
        pass


class _Window:
    def __init__(self, label: str) -> None:
        import tkinter as tk
        from tkinter import ttk

        _dpi_aware()
        self.tk = tk
        self.root = tk.Tk()
        self.root.title("jzr")
        self.root.resizable(False, False)
        style = ttk.Style(self.root)
        if "vista" in style.theme_names():
            style.theme_use("vista")

        frame = ttk.Frame(self.root, padding=16)
        frame.grid(sticky="nsew")
        self.frame = frame
        self.action = ttk.Label(frame, text=label, font=("Segoe UI Semibold", 11))
        self.action.grid(row=0, column=0, columnspan=3, sticky="w")
        self.file = ttk.Label(frame, text="", width=58)
        self.file.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.count = ttk.Label(frame, text="", foreground="#666666")
        self.count.grid(row=2, column=0, columnspan=3, sticky="w")
        self.bar = ttk.Progressbar(frame, mode="indeterminate", length=WIDTH - 32)
        self.bar.grid(row=3, column=0, columnspan=3, sticky="we", pady=(10, 10))
        self.details: object | None = None
        self.buttons = ttk.Frame(frame)
        self.buttons.grid(row=5, column=0, columnspan=3, sticky="e")
        self.ttk = ttk
        self._close_timer: str | None = None

    def set_buttons(self, specs: Sequence[tuple[str, object]]) -> None:
        for child in self.buttons.winfo_children():
            child.destroy()
        for index, (text, command) in enumerate(specs):
            button = self.ttk.Button(self.buttons, text=text, command=command)
            button.grid(row=0, column=index, padx=(8 if index else 0, 0))
            if index == len(specs) - 1:
                button.focus_set()

    def show_details(self, lines: Sequence[str]) -> None:
        # The menu has no --overwrite to offer; say what it means instead.
        lines = [line.replace("target exists (use --overwrite)", "already exists") for line in lines]
        text = self.tk.Text(
            self.frame, height=min(8, max(2, len(lines))), width=58, wrap="word",
            relief="flat", background="#f6f6f6", font=("Segoe UI", 9),
        )
        text.insert("1.0", "\n".join(lines))
        text.configure(state="disabled")
        text.grid(row=4, column=0, columnspan=3, sticky="we", pady=(0, 10))
        self.details = text

    def finish_bar(self) -> None:
        self.bar.stop()
        self.bar.configure(mode="determinate", maximum=100, value=100)

    def close_later(self) -> None:
        self._close_timer = self.root.after(CLOSE_AFTER_MS, self.root.destroy)

        def keep_open(_event: object = None) -> None:
            if self._close_timer is not None:
                self.root.after_cancel(self._close_timer)
                self._close_timer = None

        self.root.bind("<Enter>", keep_open)
        self.root.bind("<Button>", keep_open)

    def present(self) -> None:
        self.root.update_idletasks()
        width = max(WIDTH, self.root.winfo_reqwidth())
        height = self.root.winfo_reqheight()
        x = (self.root.winfo_screenwidth() - width) // 2
        y = (self.root.winfo_screenheight() - height) // 3
        self.root.geometry(f"+{x}+{y}")
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(300, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()


def _finish(window: _Window, results: list[menu_jobs.JobResult]) -> None:
    window.finish_bar()
    done = menu_jobs.summary(results)
    window.action.configure(text=done.title)
    window.file.grid_remove()
    window.count.grid_remove()
    specs: list[tuple[str, object]] = []
    if done.show:
        show = done.show

        def show_and_close() -> None:
            _show_in_folder(show)
            window.root.destroy()

        specs.append(("Show in folder", show_and_close))
    specs.append(("Close", window.root.destroy))
    if done.ok:
        window.set_buttons(specs)
        window.close_later()
    else:
        window.bar.grid_remove()
        window.show_details(done.details)
        window.set_buttons(specs)
    window.root.update_idletasks()


def show_window(label: str, queue: menu_jobs.MenuQueue) -> list[menu_jobs.JobResult]:
    """Run the queued batch with a progress window; return the results."""
    window = _Window(label)
    events: queue_mod.Queue[tuple] = queue_mod.Queue()
    cancel = threading.Event()
    runner = menu_jobs.ProcessRunner()
    results: list[menu_jobs.JobResult] = []
    started = time.time()
    current: dict[str, str] = {}

    def run_one(file: str) -> menu_jobs.JobResult:
        current["file"] = file
        return menu_jobs.run_file(queue.action, file, runner.run)

    def work() -> None:
        try:
            done = menu_jobs.run_batch(queue, run_one, events.put, cancelled=cancel.is_set)
        except Exception as exc:  # noqa: BLE001 - shown in the window, never a traceback
            done = [menu_jobs.JobResult("failed", current.get("file", ""), None, str(exc))]
        events.put(("finished", done))

    def on_cancel() -> None:
        cancel.set()
        window.root.withdraw()
        runner.cancel()
        worker.join(timeout=10)
        file = current.get("file")
        if file:
            folder = os.path.dirname(file) or "."
            # A killed ffmpeg lets go of its file a moment after it ends.
            for _attempt in range(5):
                menu_jobs.cleanup_temp(folder, started)
                if not _temp_left(folder, started):
                    break
                time.sleep(0.2)
        window.root.destroy()

    def poll() -> None:
        try:
            while True:
                event = events.get_nowait()
                kind = event[0]
                if kind == "start":
                    _kind, file, index, total = event
                    window.file.configure(text=os.path.basename(file))
                    window.count.configure(text=f"{index} of {total}" if total > 1 else "")
                elif kind == "finished":
                    results.extend(event[1])
                    window.root.protocol("WM_DELETE_WINDOW", window.root.destroy)
                    _finish(window, results)
                    return
        except queue_mod.Empty:
            pass
        window.root.after(POLL_MS, poll)

    window.file.configure(text="Starting...")
    window.set_buttons([("Cancel", on_cancel)])
    window.root.protocol("WM_DELETE_WINDOW", on_cancel)
    window.bar.start(12)
    window.present()
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    window.root.after(POLL_MS, poll)
    window.root.mainloop()
    return results


def show_failure(message: str) -> None:
    """The window straight in its failed state: nothing was run."""
    window = _Window("jzr")
    window.bar.grid_remove()
    window.action.configure(text="Nothing was done")
    window.show_details([message])
    window.set_buttons([("Close", window.root.destroy)])
    window.present()
    window.root.mainloop()
