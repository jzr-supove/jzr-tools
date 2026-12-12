"""The small progress window `jzr menu run` shows instead of a console.

It is drawn in the jzr style (see ``menu_theme``): dark, JetBrains Mono,
one green accent, square markers. The batch runs in a worker thread
(`core.menu_jobs.run_batch`); its events come back through a queue that
the Tk main loop polls, so Tk is only touched from the main thread.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
import math
import os
import queue as queue_mod
import subprocess
import threading
import time

from jzr_tools import menu_theme
from jzr_tools.core import menu_jobs

C = menu_theme.COLORS
WIDTH = 440
PAD = 18
CLOSE_AFTER_MS = 2500
POLL_MS = 100
FRAME_MS = 16


def _dpi_aware() -> None:
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        pass


def _add_font_private(path: str) -> int:
    import ctypes

    fr_private = 0x10
    return int(ctypes.windll.gdi32.AddFontResourceExW(path, fr_private, 0))  # type: ignore[attr-defined]


def _colorref(hex_colour: str) -> int:
    red, green, blue = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return red | green << 8 | blue << 16


def _dark_title_bar(root: object) -> None:
    """Dark title bar, in the jzr bar colour where Windows 11 allows it."""
    try:
        import ctypes

        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())  # type: ignore[attr-defined]
        dwm = ctypes.windll.dwmapi  # type: ignore[attr-defined]
        for attribute, value in (
            (20, 1),  # DWMWA_USE_IMMERSIVE_DARK_MODE
            (35, _colorref(C["bar"])),  # DWMWA_CAPTION_COLOR
            (34, _colorref(C["border"])),  # DWMWA_BORDER_COLOR
            (36, _colorref(C["muted"])),  # DWMWA_TEXT_COLOR
        ):
            data = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))
    except (AttributeError, OSError):
        pass


def _no_caption_buttons(root: object) -> None:
    """Drop minimise, maximise and close: the window's own buttons end it."""
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnd = user32.GetParent(root.winfo_id())  # type: ignore[attr-defined]
        gwl_style = -16
        ws_sysmenu, ws_minimizebox, ws_maximizebox = 0x80000, 0x20000, 0x10000
        style = user32.GetWindowLongW(hwnd, gwl_style)
        user32.SetWindowLongW(hwnd, gwl_style, style & ~(ws_sysmenu | ws_minimizebox | ws_maximizebox))
        # SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_FRAMECHANGED: redraw the frame.
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x1 | 0x2 | 0x4 | 0x20)
    except (AttributeError, OSError):
        pass


def _show_in_folder(path: str) -> None:
    try:
        subprocess.Popen(["explorer", f"/select,{path}"])  # noqa: S603, S607
    except OSError:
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


def _rounded(canvas: object, x0: float, y0: float, x1: float, y1: float, r: float, **kw: object) -> int:
    points = [
        x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
        x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
    ]
    return canvas.create_polygon(points, smooth=True, **kw)  # type: ignore[attr-defined]


class _Bar:
    """A slim rounded track; a green segment slides until it is filled."""

    HEIGHT = 6

    def __init__(self, parent: object, tk: object, width: int) -> None:
        self.width = width
        self.canvas = tk.Canvas(  # type: ignore[attr-defined]
            parent, width=width, height=self.HEIGHT + 2, bg=C["bg"], highlightthickness=0, bd=0
        )
        y = self.HEIGHT / 2 + 1
        cap = self.HEIGHT / 2
        self.y, self.cap = y, cap
        self.canvas.create_line(cap, y, width - cap, y, fill=C["track"], width=self.HEIGHT, capstyle="round")
        self.segment = self.canvas.create_line(cap, y, cap, y, fill=C["accent"], width=self.HEIGHT, capstyle="round")
        self.phase = 0.0
        self.running = False

    def start(self) -> None:
        self.running = True
        self._step()

    def _step(self) -> None:
        if not self.running:
            return
        span = self.width * 0.28
        travel = self.width - 2 * self.cap + span
        self.phase = (self.phase + 0.012) % 1.0
        # Ease in and out so the segment slows at the ends.
        eased = 0.5 - 0.5 * math.cos(self.phase * math.pi)
        head = self.cap + eased * travel
        x0 = max(self.cap, head - span)
        x1 = min(self.width - self.cap, head)
        self.canvas.coords(self.segment, x0, self.y, max(x0, x1), self.y)
        # A round cap draws a lone dot for a zero-length line: hide it at the ends.
        self.canvas.itemconfigure(self.segment, state="normal" if x1 - x0 > 2 else "hidden")
        self.canvas.after(FRAME_MS, self._step)

    def fill(self) -> None:
        self.running = False
        self.canvas.coords(self.segment, self.cap, self.y, self.width - self.cap, self.y)
        self.canvas.itemconfigure(self.segment, state="normal")


class _Button:
    """A flat button with 6 px corners; the primary one is green."""

    def __init__(
        self, parent: object, tk: object, text: str, command: Callable[[], None],
        font: tuple, primary: bool,
    ) -> None:
        import tkinter.font as tkfont

        measure = tkfont.Font(font=font).measure(text)
        width, height = measure + 28, 30
        self.canvas = tk.Canvas(  # type: ignore[attr-defined]
            parent, width=width, height=height, bg=C["bg"], highlightthickness=0, bd=0, cursor="hand2"
        )
        if primary:
            fill, outline, ink, hover = C["accent"], C["accent"], C["on_accent"], menu_theme.ACCENT_HOVER
        else:
            fill, outline, ink, hover = C["bg"], C["border"], C["text"], menu_theme.GHOST_HOVER
        self.shape = _rounded(self.canvas, 1, 1, width - 1, height - 1, 6, fill=fill, outline=outline)
        self.canvas.create_text(width / 2, height / 2, text=text, fill=ink, font=font)
        self.canvas.bind("<Enter>", lambda _e: self.canvas.itemconfigure(self.shape, fill=hover))
        self.canvas.bind("<Leave>", lambda _e: self.canvas.itemconfigure(self.shape, fill=fill))
        self.canvas.bind("<ButtonRelease-1>", lambda _e: command())
        self.command = command


class _Window:
    def __init__(self, label: str) -> None:
        import tkinter as tk

        _dpi_aware()
        family = menu_theme.load_font(add=_add_font_private)
        self.tk = tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("jzr")
        self.root.resizable(False, False)
        self.root.configure(bg=C["bg"])
        try:
            self.root.iconbitmap(default=str(menu_theme.icon_file()))
        except (tk.TclError, OSError):
            pass
        medium = f"{family} Medium" if family == menu_theme.FONT_FAMILY else family
        self.font_title = (medium, 11)
        self.font_text = (family, 9)
        self.font_button = (family, 9)

        body = tk.Frame(self.root, bg=C["bg"], padx=PAD, pady=PAD - 2)
        body.pack(fill="both", expand=True)
        self.body = body
        inner = WIDTH - 2 * PAD

        head = tk.Frame(body, bg=C["bg"])
        head.pack(fill="x")
        self.mark = tk.Canvas(head, width=10, height=10, bg=C["bg"], highlightthickness=0, bd=0)
        _rounded(self.mark, 0, 0, 10, 10, 3, fill=C["accent"], outline=C["accent"])
        self.title = tk.Label(head, text=label, font=self.font_title, fg=C["text"], bg=C["bg"], anchor="w")
        self.title.pack(side="left")

        line = tk.Frame(body, bg=C["bg"])
        line.pack(fill="x", pady=(8, 0))
        self.line = line
        self.file = tk.Label(line, text="", font=self.font_text, fg=C["text"], bg=C["bg"], anchor="w")
        self.file.pack(side="left")
        self.count = tk.Label(line, text="", font=self.font_text, fg=C["muted"], bg=C["bg"], anchor="e")
        self.count.pack(side="right")

        self.bar = _Bar(body, tk, inner)
        self.bar.canvas.pack(pady=(12, 16))
        self.details: object | None = None
        self.buttons = tk.Frame(body, bg=C["bg"])
        self.buttons.pack(fill="x")
        self._close_timer: str | None = None

    def set_file(self, name: str, count: str) -> None:
        width_chars = 44 if count else 52
        shown = name if len(name) <= width_chars else name[: width_chars - 3] + "..."
        self.file.configure(text=shown)
        self.count.configure(text=count)

    def set_title(self, text: str, marked: bool = False) -> None:
        self.title.configure(text=text)
        if marked:
            self.mark.pack(side="left", padx=(0, 9), before=self.title)
        else:
            self.mark.pack_forget()

    def set_buttons(self, specs: Sequence[tuple[str, Callable[[], None], bool]]) -> None:
        for child in self.buttons.winfo_children():
            child.destroy()
        for text, command, primary in reversed(specs):
            button = _Button(self.buttons, self.tk, text, command, self.font_button, primary)
            button.canvas.pack(side="right", padx=(8, 0))
        if specs:
            default = next((c for _t, c, p in specs if p), specs[-1][1])
            self.root.bind("<Return>", lambda _e: default())
        self.root.bind("<Escape>", lambda _e: self.root.event_generate("<<Close>>"))

    def show_rows(self, rows: Sequence[tuple[str, str]]) -> None:
        """An inset panel: a coloured square and a line per row; text can be copied."""
        tk = self.tk
        panel = tk.Frame(self.body, bg=C["panel"], padx=10, pady=8)
        text = tk.Text(
            panel, height=min(8, max(1, len(rows))), width=48, wrap="word", bd=0,
            highlightthickness=0, bg=C["panel"], fg=C["text"], font=self.font_text,
            selectbackground=C["track"], inactiveselectbackground=C["track"],
            spacing1=2, spacing3=2, cursor="arrow",
        )
        for index, (colour, line) in enumerate(rows):
            tag = f"m{index}"
            text.tag_configure(tag, foreground=colour)
            text.insert("end", "■  ", tag)
            text.insert("end", line + ("\n" if index < len(rows) - 1 else ""))
        text.configure(state="disabled")
        text.pack(fill="x")
        panel.pack(fill="x", pady=(12, 14), before=self.buttons)
        self.details = panel

    def finish(self) -> None:
        self.bar.fill()

    def hide_progress(self) -> None:
        self.line.pack_forget()
        self.bar.canvas.pack_forget()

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
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.deiconify()
        _dark_title_bar(self.root)
        _no_caption_buttons(self.root)
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(300, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def refit(self) -> None:
        self.root.update_idletasks()
        self.root.geometry(f"{max(WIDTH, self.root.winfo_reqwidth())}x{self.root.winfo_reqheight()}")


def _rows(results: Sequence[menu_jobs.JobResult]) -> list[tuple[str, str]]:
    problems = [
        (menu_theme.marker(r.status), f"{os.path.basename(r.source)}: {_plain(r.message)}")
        for r in results
        if r.status != "made"
    ]
    made = [
        (menu_theme.marker("made"), os.path.basename(r.output or r.source))
        for r in results
        if r.status == "made"
    ]
    return problems + made


def _plain(message: str) -> str:
    # The menu has no --overwrite to offer; say what it means instead.
    return message.replace("target exists (use --overwrite)", "already exists")


def _finish(window: _Window, results: list[menu_jobs.JobResult]) -> None:
    done = menu_jobs.summary(results)
    close = window.root.destroy
    show = done.show

    def show_and_close() -> None:
        if show:
            _show_in_folder(show)
        close()

    if done.ok:
        window.finish()
        window.line.pack_forget()
        window.set_title(done.title, marked=True)
        window.set_buttons([("Close", close, False), ("Show in folder", show_and_close, True)])
        window.close_later()
    else:
        window.hide_progress()
        window.set_title(done.title)
        window.show_rows(_rows(results))
        specs: list[tuple[str, Callable[[], None], bool]] = []
        if show:
            specs.append(("Show in folder", show_and_close, False))
        specs.append(("Close", close, True))
        window.set_buttons(specs)
    window.root.bind("<<Close>>", lambda _e: close())
    window.refit()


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
                if event[0] == "start":
                    _kind, file, index, total = event
                    window.set_file(os.path.basename(file), f"{index} of {total}" if total > 1 else "")
                elif event[0] == "finished":
                    results.extend(event[1])
                    window.root.protocol("WM_DELETE_WINDOW", window.root.destroy)
                    _finish(window, results)
                    return
        except queue_mod.Empty:
            pass
        window.root.after(POLL_MS, poll)

    window.set_file("Starting...", "")
    window.set_buttons([("Cancel", on_cancel, False)])
    window.root.bind("<<Close>>", lambda _e: on_cancel())
    window.root.protocol("WM_DELETE_WINDOW", on_cancel)
    window.present()
    window.bar.start()
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    window.root.after(POLL_MS, poll)
    window.root.mainloop()
    return results


def show_failure(message: str) -> None:
    """The window straight in its failed state: nothing was run."""
    window = _Window("Nothing was done")
    window.hide_progress()
    window.show_rows([(menu_theme.marker("failed"), message)])
    window.set_buttons([("Close", window.root.destroy, True)])
    window.root.bind("<<Close>>", lambda _e: window.root.destroy())
    window.present()
    window.root.mainloop()
