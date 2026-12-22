"""The user's settings: which tools jzr runs, what it updates, how it prints.

They live in ``config.toml`` in jzr's config folder, which nobody has to have.
An environment variable wins over the file, and the file over the default.
Only the user's own file is read, never one in the current folder: a folder
that was downloaded must not be able to name programs for jzr to run.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path

from jzr_tools.core.paths import config_dir

__all__ = [
    "SETTINGS",
    "Config",
    "ConfigError",
    "Setting",
    "Value",
    "config_path",
    "ensure_file",
    "get",
    "load",
    "parse_value",
    "set_value",
    "template",
    "unset_value",
    "values",
]

_FILE_NAME = "config.toml"
_TRUE = frozenset({"true", "on", "yes", "1"})
_FALSE = frozenset({"false", "off", "no", "0"})


class ConfigError(Exception):
    """A setting cannot be read or saved; the text is meant for the user."""


@dataclass(frozen=True)
class Setting:
    key: str
    default: str | bool
    # The words it takes; empty for true or false.
    choices: tuple[str, ...]
    # Whether it takes the path of a program too.
    path: bool
    # Environment variables that win over the file; the first one set counts.
    variables: tuple[str, ...]
    help: str

    @property
    def allowed(self) -> str:
        """What it takes, in words."""
        if not self.choices:
            return "true or false"
        words = ", ".join(self.choices)
        return f"{words} or a full path" if self.path else words


SETTINGS: dict[str, Setting] = {
    setting.key: setting
    for setting in (
        Setting(
            "tools.ffmpeg",
            "auto",
            ("auto", "system", "jzr"),
            True,
            ("JZR_FFMPEG", "JZR_FFPROBE"),
            "Which ffmpeg to run: auto (jzr's own copy, then the system's), system, jzr or a path.",
        ),
        Setting(
            "tools.yt-dlp",
            "auto",
            ("auto", "system", "jzr"),
            True,
            ("JZR_YTDLP",),
            "Which yt-dlp to run: auto (jzr's own copy, then the system's), system, jzr or a path.",
        ),
        Setting(
            "tools.libreoffice",
            "auto",
            ("auto",),
            True,
            ("JZR_SOFFICE",),
            "Which LibreOffice to run: auto or the path of its soffice program.",
        ),
        Setting(
            "updates.check",
            True,
            (),
            False,
            ("JZR_NO_UPDATE_CHECK",),
            "Say when a newer jzr is out.",
        ),
        Setting("updates.yt-dlp", True, (), False, (), "Update yt-dlp about once a week."),
        Setting(
            "output.plain",
            False,
            (),
            False,
            ("JZR_PLAIN",),
            "Print plain lines on a terminal too.",
        ),
    )
}


@dataclass(frozen=True)
class Value:
    key: str
    value: str | bool
    # "default", "config" or the name of the variable it comes from.
    source: str


@dataclass(frozen=True)
class Config:
    path: Path
    # Only what is set and fits.
    values: Mapping[str, str | bool]
    problems: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()


# --- reading ---------------------------------------------------------------------------


def config_path(environ: Mapping[str, str] | None = None) -> Path:
    """Where the settings are kept, whether or not the file exists."""
    return config_dir(environ) / _FILE_NAME


def _is_full_path(text: str) -> bool:
    return os.path.isabs(text) or text == "~" or text.startswith(("~/", "~\\"))


def _fits(setting: Setting, value: object) -> bool:
    if not setting.choices:
        return isinstance(value, bool)
    if not isinstance(value, str):
        return False
    return value in setting.choices or (setting.path and _is_full_path(value))


def _shown(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _flat(document: Mapping[str, object]) -> dict[str, object]:
    """The settings of a parsed file by dotted name; tables are one level deep."""
    found: dict[str, object] = {}
    for name, value in document.items():
        if isinstance(value, Mapping):
            found.update({f"{name}.{inner}": item for inner, item in value.items()})
        else:
            found[name] = value
    return found


@lru_cache(maxsize=4)
def _parse(path: Path, _stamp: tuple[int, int, int]) -> Config:
    import tomllib

    try:
        document = tomllib.loads(path.read_bytes().decode("utf-8-sig"))
    except OSError as error:
        return Config(path, {}, (f"{path}: cannot be read ({error.strerror or error})",))
    except ValueError as error:  # not TOML, or not UTF-8
        return Config(path, {}, (f"{path}: not valid TOML ({error})",))

    values: dict[str, str | bool] = {}
    problems = []
    unknown = []
    for key, value in _flat(document).items():
        setting = SETTINGS.get(key)
        if setting is None:
            unknown.append(key)
        elif _fits(setting, value):
            values[key] = value  # type: ignore[assignment]
        else:
            problems.append(f'{path}: {key} is "{_shown(value)}"; use {setting.allowed}')
    return Config(path, values, tuple(problems), tuple(unknown))


def load(environ: Mapping[str, str] | None = None) -> Config:
    """Read the settings. Never raises: what is wrong with the file is in ``problems``."""
    path = config_path(environ)
    try:
        status = path.stat()
    except FileNotFoundError:
        return Config(path, {})
    except OSError as error:
        return Config(path, {}, (f"{path}: cannot be read ({error.strerror or error})",))
    return _parse(path, (status.st_mtime_ns, status.st_size, status.st_ino))


def get(key: str, environ: Mapping[str, str] | None = None) -> str | bool:
    """The setting from the file, or its default; variables are the caller's to look at."""
    return load(environ).values.get(key, SETTINGS[key].default)


def _from_variable(setting: Setting, text: str) -> str | bool:
    if setting.choices:
        return text
    # Anything but 0 turns the variable on; JZR_NO_UPDATE_CHECK turns its setting off.
    return (text != "0") != setting.variables[0].startswith("JZR_NO_")


def values(environ: Mapping[str, str] | None = None) -> list[Value]:
    """Every setting with its value and where that comes from."""
    environ = os.environ if environ is None else environ
    config = load(environ)
    found = []
    for key, setting in SETTINGS.items():
        variable = next((name for name in setting.variables if environ.get(name)), None)
        if variable is not None:
            found.append(Value(key, _from_variable(setting, environ[variable]), variable))
        elif key in config.values:
            found.append(Value(key, config.values[key], "config"))
        else:
            found.append(Value(key, setting.default, "default"))
    return found


# --- changing --------------------------------------------------------------------------


def _setting(key: str) -> Setting:
    try:
        return SETTINGS[key]
    except KeyError:
        raise ConfigError(f"unknown setting {key}. Settings: {', '.join(SETTINGS)}") from None


def parse_value(key: str, text: str) -> str | bool:
    """Read what a user typed for ``key``."""
    setting = _setting(key)
    word = text.strip().lower()
    if not setting.choices:
        if word in _TRUE or word in _FALSE:
            return word in _TRUE
    elif word in setting.choices:
        return word
    elif setting.path and _is_full_path(text):
        if not os.path.exists(os.path.expanduser(text)):
            raise ConfigError(f"{key}: there is nothing at {text}; use {setting.allowed}")
        return text
    raise ConfigError(f'{key} cannot be "{text}"; use {setting.allowed}')


def _document(path: Path):  # noqa: ANN202 - tomlkit's type, imported only here
    import tomlkit
    from tomlkit.exceptions import TOMLKitError

    try:
        return tomlkit.parse(path.read_bytes().decode("utf-8-sig"))
    except FileNotFoundError:
        return tomlkit.document()
    except OSError as error:
        raise ConfigError(f"{path}: cannot be read ({error.strerror or error})") from error
    except (TOMLKitError, ValueError) as error:
        raise ConfigError(f"{path}: not valid TOML ({error})") from error


def _write(path: Path, text: str) -> None:
    """Replace the file in one step; a symbolic link stays and its target changes."""
    import tempfile

    target = Path(os.path.realpath(path))
    temporary = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".config-", suffix=".tmp")
        with os.fdopen(handle, "wb") as stream:
            stream.write(text.encode("utf-8"))
        os.replace(temporary, target)
    except OSError as error:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)
        raise ConfigError(f"cannot write {path}: {error.strerror or error}") from error


def set_value(key: str, value: str | bool, environ: Mapping[str, str] | None = None) -> Path:
    """Save one setting, leaving the rest of the file as it is written."""
    import tomlkit

    _setting(key)
    path = config_path(environ)
    document = _document(path)
    table, name = key.split(".", 1)
    if table not in document:
        document[table] = tomlkit.table()
    section = document[table]
    if not isinstance(section, Mapping):
        raise ConfigError(f"{path}: {table} is not a table")
    section[name] = value  # type: ignore[index]
    _write(path, tomlkit.dumps(document))
    return path


def unset_value(key: str, environ: Mapping[str, str] | None = None) -> bool:
    """Take one setting out of the file; ``False`` when it was not there."""
    import tomlkit

    _setting(key)
    path = config_path(environ)
    document = _document(path)
    table, name = key.split(".", 1)
    section = document.get(table)
    if not isinstance(section, Mapping) or name not in section:
        return False
    del section[name]  # type: ignore[attr-defined]
    _write(path, tomlkit.dumps(document))
    return True


def ensure_file(environ: Mapping[str, str] | None = None) -> Path:
    """The settings file, made from :func:`template` when there is none."""
    path = config_path(environ)
    if not os.path.lexists(path):
        _write(path, template())
    return path


def template() -> str:
    """A file with every setting in it, commented out."""
    lines = ["# Settings of jzr. Take the # off a line to change it.", ""]
    table = None
    for key, setting in SETTINGS.items():
        head, name = key.split(".", 1)
        if head != table:
            if table is not None:
                lines.append("")
            lines.append(f"[{head}]")
            table = head
        default = _shown(setting.default)
        lines.append(f"# {setting.help}")
        lines.append(f"# {name} = {default}" if not setting.choices else f'# {name} = "{default}"')
    return "\n".join(lines) + "\n"
