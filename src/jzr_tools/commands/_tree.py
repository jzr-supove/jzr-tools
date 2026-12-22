"""The commands an AI agent may want, found by walking the Click tree.

Shared by the agent skill and the MCP server, so neither keeps its own list.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import click

from jzr_tools.cli import app as root

# `agent` is how agents get here, `version` is not a job, `update` changes jzr
# itself, `config` is the user's own to decide, `killport` is `port kill`.
LEFT_OUT = frozenset({"agent", "version", "update", "config", "killport"})
# Jobs agents already do well with standard tools (mv, uuidgen, openssl rand,
# shuf, sha256sum, date, base64, diff -u, jq). The CLI keeps them; the skills
# and the MCP server leave them out, so no agent session pays to read about
# them. In the agent bench every rename run used ls and mv, never jzr.
AGENT_LEFT_OUT = frozenset(
    {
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
    }
)
# The group of commands that are not in one.
TOP_LEVEL = "tools"
# Top-level commands that are listed as a group of their own.
OWN_GROUP = frozenset({"download", "transcript"})


@dataclass(frozen=True)
class Entry:
    """One command that can be run."""

    names: tuple[str, ...]
    command: click.Command

    @property
    def path(self) -> str:
        return " ".join(self.names)

    @property
    def group(self) -> str:
        if len(self.names) > 1 or self.names[0] in OWN_GROUP:
            return self.names[0]
        return TOP_LEVEL


def context(
    command: click.Command, name: str, parent: click.Context | None, **extra: object
) -> click.Context:
    """A context as Click makes one when the command is run."""
    return click.Context(
        command, info_name=name, parent=parent, **{**command.context_settings, **extra}
    )


def _walk(group: click.Group, ctx: click.Context, names: tuple[str, ...]) -> Iterator[Entry]:
    for name in group.list_commands(ctx):
        command = group.get_command(ctx, name)
        if command is None or command.hidden or (not names and name in LEFT_OUT):
            continue
        path = (*names, name)
        if isinstance(command, click.Group):
            yield from _walk(command, context(command, name, ctx), path)
        else:
            yield Entry(path, command)


def entries() -> list[Entry]:
    """Every command, in the order `jzr --help` lists them; never the user's bindings."""
    return list(_walk(root, context(root, "jzr", None), ()))
