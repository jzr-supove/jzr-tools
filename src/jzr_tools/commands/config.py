"""``jzr config``: show and change jzr's settings."""

from __future__ import annotations

import json
from typing import NoReturn

import click

from jzr_tools.terminal import KeyValueReport, echo_note, echo_status


def _fail(message: object, code: int = 1) -> NoReturn:
    click.echo(str(message), err=True)
    raise click.exceptions.Exit(code)


def _word(value: str | bool) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def _note_problems() -> None:
    from jzr_tools.core import config

    found = config.load()
    for problem in found.problems:
        echo_note(problem)
    for name in found.unknown:
        echo_note(f"{found.path}: unknown setting {name}")


@click.group(invoke_without_command=True)
@click.option("--json", "as_json", is_flag=True, help="Print the settings as JSON.")
@click.pass_context
def app(ctx: click.Context, as_json: bool) -> None:
    """Show and change jzr's settings.

    Without a command, lists every setting with its value and where that
    comes from. An environment variable wins over the settings file, and the
    file over the default.
    """
    if ctx.invoked_subcommand is not None:
        if as_json:
            raise click.UsageError("--json goes with `jzr config` alone.")
        return

    from jzr_tools.core import config

    path = config.config_path()
    exists = path.exists()
    found = config.values()
    if as_json:
        settings = [
            {
                "key": item.key,
                "value": item.value,
                "source": item.source,
                "default": config.SETTINGS[item.key].default,
            }
            for item in found
        ]
        document = {"file": str(path), "exists": exists, "settings": settings}
        click.echo(json.dumps(document, indent=2, ensure_ascii=False))
    else:
        report = KeyValueReport("Settings")
        report.row("file", str(path) if exists else f"{path} (not there yet)")
        for item in found:
            report.row(item.key, f"{_word(item.value)} ({item.source})")
        report.close()
    _note_problems()


def _key(ctx: click.Context, param: click.Parameter, value: str) -> str:
    from jzr_tools.core import config

    if value not in config.SETTINGS:
        _fail(f"unknown setting {value}. Settings: {', '.join(config.SETTINGS)}", 2)
    return value


def _complete_key(ctx: click.Context, param: click.Parameter, incomplete: str) -> list[str]:
    from jzr_tools.core import config

    return [key for key in config.SETTINGS if key.startswith(incomplete)]


@app.command(name="set")
@click.argument("key", callback=_key, shell_complete=_complete_key)
@click.argument("value")
def set_command(key: str, value: str) -> None:
    """Save VALUE for the setting KEY.

    `jzr config` lists the settings. Comments and order in the file are kept.
    """
    from jzr_tools.core import config

    try:
        parsed = config.parse_value(key, value)
    except config.ConfigError as error:
        _fail(error, 2)
    try:
        path = config.set_value(key, parsed)
    except config.ConfigError as error:
        _fail(error)
    echo_status("ok", f"{key} = {_word(parsed)} in {path}")
    _note_variable(key)


def _note_variable(key: str) -> None:
    """Say when an environment variable keeps a saved setting from counting."""
    from jzr_tools.core import config

    item = next(item for item in config.values() if item.key == key)
    if item.source not in ("config", "default"):
        echo_note(f"{item.source} is set and wins over the file")


@app.command()
@click.argument("key", callback=_key, shell_complete=_complete_key)
def unset(key: str) -> None:
    """Go back to the default for the setting KEY."""
    from jzr_tools.core import config

    try:
        removed = config.unset_value(key)
    except config.ConfigError as error:
        _fail(error)
    default = _word(config.SETTINGS[key].default)
    path = config.config_path()
    if removed:
        echo_status("ok", f"{key} is back to {default}, removed from {path}")
    else:
        echo_status("info", f"{key} is not set in {path}; it is {default}")


@app.command()
def path() -> None:
    """Print where the settings file is."""
    from jzr_tools.core import config

    click.echo(str(config.config_path()))


@app.command()
def edit() -> None:
    """Open the settings file in your editor.

    The editor is $VISUAL, $EDITOR or the system's. A file that is not there
    yet starts with every setting in it, commented out.
    """
    from jzr_tools.core import config

    try:
        file = config.ensure_file()
    except config.ConfigError as error:
        _fail(error)
    click.edit(filename=str(file))
    _note_problems()
