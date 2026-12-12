"""The jzr submenu in the Windows Explorer right-click menu.

The menu is a classic cascading verb written for each file extension under
``HKEY_CURRENT_USER\\Software\\Classes\\SystemFileAssociations``, so it needs
no admin rights. On Windows 11 it shows under "Show more options".

Registry access goes through a small ``Registry`` object, so everything
here can run against an in-memory stand-in; ``WinRegistry`` is the real one.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import os
from pathlib import PureWindowsPath
from typing import Protocol

from jzr_tools.core import images, media, office

BASE = r"Software\Classes\SystemFileAssociations"
VERB = "jzr"


class UnknownAction(Exception):
    """No menu action has this id."""


class Registry(Protocol):
    """Keys and string values below HKEY_CURRENT_USER, paths with backslashes."""

    def create_key(self, path: str) -> None: ...

    def set_value(self, path: str, name: str, value: str) -> None: ...

    def get_value(self, path: str, name: str) -> str | None: ...

    def subkeys(self, path: str) -> list[str]: ...

    def delete_tree(self, path: str) -> None: ...


@dataclass(frozen=True)
class Action:
    id: str
    label: str
    extensions: frozenset[str]
    argv: Callable[[str], list[str]]
    hidden: frozenset[str] = frozenset()


def _markdown_argv(file: str) -> list[str]:
    path = PureWindowsPath(file)
    return ["pdf", "text", file, "--markdown", "-o", str(path.with_suffix(".md"))]


def _fixed(*words: str, after: Sequence[str] = ()) -> Callable[[str], list[str]]:
    return lambda file: [*words, file, *after]


_IMAGES = frozenset(images.SUPPORTED_EXTENSIONS)
_VIDEOS = frozenset(media.VIDEO_EXTENSIONS)
_AUDIO = frozenset(media.AUDIO_EXTENSIONS)
_DOCS = frozenset(office.WORD | office.SLIDES)

ACTIONS: tuple[Action, ...] = (
    Action("image-jpg", "Convert to JPG", _IMAGES,
           _fixed("image", "convert", after=("--to", "jpg")), frozenset({"jpg", "jpeg"})),
    Action("image-png", "Convert to PNG", _IMAGES,
           _fixed("image", "convert", after=("--to", "png")), frozenset({"png"})),
    Action("image-webp", "Convert to WebP", _IMAGES,
           _fixed("image", "convert", after=("--to", "webp")), frozenset({"webp"})),
    Action("image-compress", "Compress", _IMAGES, _fixed("image", "compress")),
    Action("image-half", "Resize to 50%", _IMAGES,
           _fixed("image", "resize", after=("--percent", "50"))),
    Action("image-strip", "Remove metadata", frozenset({"jpg", "jpeg", "png", "webp"}),
           _fixed("image", "strip")),
    Action("video-mp4", "Convert to MP4", _VIDEOS,
           _fixed("video", "convert", after=("--to", "mp4")), frozenset({"mp4"})),
    Action("video-compress", "Compress", _VIDEOS, _fixed("video", "compress")),
    Action("video-gif", "Make GIF", _VIDEOS, _fixed("video", "gif")),
    Action("video-mp3", "Extract audio (MP3)", _VIDEOS,
           _fixed("video", "convert", after=("--to", "mp3"))),
    Action("audio-mp3", "Convert to MP3", _AUDIO,
           _fixed("audio", "convert", after=("--to", "mp3")), frozenset({"mp3"})),
    Action("audio-m4a", "Convert to M4A", _AUDIO,
           _fixed("audio", "convert", after=("--to", "m4a")), frozenset({"m4a"})),
    Action("audio-flac", "Convert to FLAC", _AUDIO,
           _fixed("audio", "convert", after=("--to", "flac")), frozenset({"flac"})),
    Action("pdf-compress", "Compress", frozenset({"pdf"}), _fixed("pdf", "compress")),
    Action("pdf-markdown", "Extract text (Markdown)", frozenset({"pdf"}), _markdown_argv),
    Action("doc-pdf", "Convert to PDF", _DOCS, _fixed("doc", "convert", after=("--to", "pdf"))),
)

_BY_ID = {action.id: action for action in ACTIONS}


def find_action(action_id: str) -> Action:
    action = _BY_ID.get(action_id)
    if action is None:
        raise UnknownAction(f"no menu action is called {action_id!r}")
    return action


def action_argv(action_id: str, file: str) -> list[str]:
    """The jzr arguments (without the program name) that run one action on ``file``."""
    return find_action(action_id).argv(file)


def command_line(python: str, action_id: str) -> str:
    return f'"{python}" -m jzr_tools menu run {action_id} "%1"'


def entries(python: str) -> dict[str, list[tuple[str, str, str]]]:
    """Per extension (``.png``), its sub-entries: (key name, label, command line).

    Key names start with a two-digit number so Explorer, which sorts them,
    keeps the menu order.
    """
    result: dict[str, list[tuple[str, str, str]]] = {}
    for ext in sorted(set().union(*(a.extensions for a in ACTIONS))):
        actions = [a for a in ACTIONS if ext in a.extensions and ext not in a.hidden]
        if actions:
            result["." + ext] = [
                (f"{n:02d}-{a.id}", a.label, command_line(python, a.id))
                for n, a in enumerate(actions, start=1)
            ]
    return result


def _menu_key(ext: str) -> str:
    return f"{BASE}\\{ext}\\shell\\{VERB}"


def _installed_types(registry: Registry) -> list[str]:
    """Extensions whose ``shell\\jzr`` key is the jzr menu (MUIVerb ``jzr``)."""
    return [
        ext
        for ext in registry.subkeys(BASE)
        if registry.get_value(_menu_key(ext), "MUIVerb") == VERB
    ]


def remove(registry: Registry) -> int:
    """Delete the jzr menu from every file type; return how many had it."""
    found = _installed_types(registry)
    for ext in found:
        registry.delete_tree(_menu_key(ext))
    return len(found)


def install(registry: Registry, python: str) -> int:
    """Write the menu, replacing any earlier one; return the number of file types."""
    remove(registry)
    wanted = entries(python)
    for ext, items in wanted.items():
        root = _menu_key(ext)
        registry.delete_tree(root)
        registry.create_key(root)
        registry.set_value(root, "MUIVerb", VERB)
        registry.set_value(root, "SubCommands", "")
        for key, label, command in items:
            sub = f"{root}\\shell\\{key}"
            registry.set_value(sub, "MUIVerb", label)
            registry.set_value(sub + "\\command", "", command)
    return len(wanted)


@dataclass(frozen=True)
class MenuStatus:
    installed: bool
    file_types: int
    program: str | None
    program_exists: bool


def _program(command: str) -> str | None:
    if command.startswith('"'):
        end = command.find('"', 1)
        return command[1:end] if end > 0 else None
    return command.split(" ", 1)[0] or None


def status(registry: Registry) -> MenuStatus:
    found = _installed_types(registry)
    program = None
    for ext in found:
        shell = _menu_key(ext) + "\\shell"
        for key in registry.subkeys(shell):
            command = registry.get_value(f"{shell}\\{key}\\command", "")
            if command:
                program = _program(command)
                break
        if program:
            break
    return MenuStatus(
        installed=bool(found),
        file_types=len(found),
        program=program,
        program_exists=bool(program) and os.path.exists(program),
    )


class WinRegistry:
    """``Registry`` on HKEY_CURRENT_USER through ``winreg`` (Windows only)."""

    def __init__(self) -> None:
        import winreg

        self._winreg = winreg

    def create_key(self, path: str) -> None:
        self._winreg.CreateKey(self._winreg.HKEY_CURRENT_USER, path).Close()

    def set_value(self, path: str, name: str, value: str) -> None:
        winreg = self._winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    def get_value(self, path: str, name: str) -> str | None:
        winreg = self._winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                value, _kind = winreg.QueryValueEx(key, name)
        except FileNotFoundError:
            return None
        return value if isinstance(value, str) else None

    def subkeys(self, path: str) -> list[str]:
        winreg = self._winreg
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except FileNotFoundError:
            return []
        names: list[str] = []
        with key:
            index = 0
            while True:
                try:
                    names.append(winreg.EnumKey(key, index))
                except OSError:
                    break
                index += 1
        return names

    def delete_tree(self, path: str) -> None:
        winreg = self._winreg
        for child in self.subkeys(path):
            self.delete_tree(f"{path}\\{child}")
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
        except FileNotFoundError:
            pass


def notify_explorer() -> None:
    """Tell Explorer that file associations changed, so the menu updates now."""
    import ctypes

    shcne_assocchanged = 0x08000000
    ctypes.windll.shell32.SHChangeNotify(shcne_assocchanged, 0, None, None)  # type: ignore[attr-defined]
