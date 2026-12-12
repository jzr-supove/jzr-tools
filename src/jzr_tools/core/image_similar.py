"""Group images that show the same picture or were shot close together.

Two images are linked when their perceptual hashes differ in at most a few
bits (a copy, resized or re-saved), or, when a duration is given, when one
was taken at most that long after the other. A group is every image reachable
through links. Nothing here reads files: it works on ``Scores`` made with
their hash. It does not import Pillow.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
import re

from jzr_tools.core.image_measure import Scores, taken_text

DEFAULT_DISTANCE = 8

_DURATION_FORMS = "use seconds (10), 10s, 2m, 1h or [H:]MM:SS"
_WITH_UNIT = re.compile(r"(\d+(?:\.\d+)?|\.\d+)([smh])")
_UNITS = {"s": 1, "m": 60, "h": 3600}


def parse_duration(text: str) -> float:
    """Seconds from ``10``, ``2.5``, ``10s``, ``2m``, ``1h`` or ``[H:]MM:SS[.fff]``."""
    value = text.strip().lower()
    match = _WITH_UNIT.fullmatch(value)
    if match is not None:
        return float(match.group(1)) * _UNITS[match.group(2)]

    from jzr_tools.core.media import parse_time

    try:
        return float(parse_time(value))
    except ValueError:
        raise ValueError(f"--within: {text!r} is not a duration; {_DURATION_FORMS}") from None


@dataclass(frozen=True)
class Group:
    """Images linked to each other, the best first."""

    members: tuple[Scores, ...]
    linked_by: tuple[str, ...]

    @property
    def best(self) -> Scores:
        return self.members[0]

    @property
    def first_taken(self) -> datetime | None:
        times = [member.taken for member in self.members if member.taken is not None]
        return min(times) if times else None

    @property
    def last_taken(self) -> datetime | None:
        times = [member.taken for member in self.members if member.taken is not None]
        return max(times) if times else None


@dataclass(frozen=True)
class Grouping:
    """Every image read: in a group, or alone."""

    groups: tuple[Group, ...]
    alone: tuple[Scores, ...]
    no_capture_time: tuple[Path, ...]


def _moments(items: Sequence[Scores], within: float | None) -> list[datetime | None]:
    """The time each image is compared by.

    With ``within``, and when every image that has a time also has its UTC
    offset, times are compared in UTC; otherwise as local clock times.
    """
    timed = [item for item in items if item.taken is not None]
    use_offsets = (
        within is not None and bool(timed) and all(item.offset is not None for item in timed)
    )
    moments: list[datetime | None] = []
    for item in items:
        if item.taken is None:
            moments.append(None)
        elif use_offsets:
            moments.append(item.taken - (item.offset or timedelta(0)))
        else:
            moments.append(item.taken)
    return moments


def _path_key(item: Scores) -> str:
    return str(item.path)


def group_images(
    items: Sequence[Scores],
    *,
    distance: int = DEFAULT_DISTANCE,
    within: float | None = None,
) -> Grouping:
    """Link ``items`` by look (hash distance) and, with ``within`` seconds, by time."""
    count = len(items)
    moments = _moments(items, within)
    parent = list(range(count))

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    edges: list[tuple[int, int, str]] = []
    for first in range(count):
        mine = items[first].hash
        if mine is None:
            continue
        for second in range(first + 1, count):
            other = items[second].hash
            if other is not None and (mine ^ other).bit_count() <= distance:
                edges.append((first, second, "look"))

    if within is not None:
        timed = sorted(
            (index for index in range(count) if moments[index] is not None),
            key=lambda index: (moments[index], _path_key(items[index])),
        )
        for earlier, later in zip(timed, timed[1:]):
            gap = (moments[later] - moments[earlier]).total_seconds()  # type: ignore[operator]
            if gap <= within:
                edges.append((earlier, later, "time"))

    for first, second, _ in edges:
        parent[root(first)] = root(second)

    kinds: dict[int, set[str]] = {}
    for first, _, kind in edges:
        kinds.setdefault(root(first), set()).add(kind)
    members: dict[int, list[int]] = {}
    for index in range(count):
        members.setdefault(root(index), []).append(index)

    def by_time(index: int) -> tuple[bool, datetime, str]:
        moment = moments[index]
        return (moment is None, moment or datetime.min, _path_key(items[index]))

    def by_sharpness(index: int) -> tuple[bool, float, bool, datetime, str]:
        sharpness = items[index].sharpness
        return (sharpness is None, -(sharpness or 0.0), *by_time(index))

    groups: list[tuple[tuple[bool, datetime, str], Group]] = []
    alone: list[int] = []
    for key, indexes in members.items():
        if len(indexes) < 2:
            alone.extend(indexes)
            continue
        ordered = sorted(indexes, key=by_sharpness)
        times = [moments[index] for index in indexes if moments[index] is not None]
        earliest = min(times) if times else None
        smallest = min(_path_key(items[index]) for index in indexes)
        sort_key = (earliest is None, earliest or datetime.min, smallest)
        linked_by = tuple(kind for kind in ("look", "time") if kind in kinds.get(key, set()))
        groups.append((sort_key, Group(tuple(items[index] for index in ordered), linked_by)))

    groups.sort(key=lambda pair: pair[0])
    return Grouping(
        groups=tuple(group for _, group in groups),
        alone=tuple(items[index] for index in sorted(alone, key=by_time)),
        no_capture_time=tuple(sorted((item.path for item in items if item.taken is None), key=str)),
    )


def _file_dict(item: Scores) -> dict[str, object]:
    return {
        "path": str(item.path),
        "taken": taken_text(item.taken),
        "sharpness": None if item.sharpness is None else round(item.sharpness, 1),
        "hash": None if item.hash is None else f"{item.hash:016x}",
    }


def grouping_as_dict(grouping: Grouping) -> dict[str, object]:
    """The JSON object of ``image similar --json``."""
    return {
        "groups": [
            {
                "linked_by": list(group.linked_by),
                "first_taken": taken_text(group.first_taken),
                "last_taken": taken_text(group.last_taken),
                "best": str(group.best.path),
                "files": [_file_dict(member) for member in group.members],
            }
            for group in grouping.groups
        ],
        "alone": [_file_dict(item) for item in grouping.alone],
        "no_capture_time": [str(path) for path in grouping.no_capture_time],
    }


def best_paths(grouping: Grouping) -> list[Path]:
    """The images to keep: each group's best, then every image in no group."""
    return [group.best.path for group in grouping.groups] + [item.path for item in grouping.alone]


def _count(number: int, word: str) -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def _time_range(group: Group) -> str | None:
    first, last = group.first_taken, group.last_taken
    if first is None or last is None:
        return None
    first, last = first.replace(microsecond=0), last.replace(microsecond=0)
    if first == last:
        return f"{first:%H:%M:%S}"
    if first.date() != last.date():
        return f"{first:%Y-%m-%d %H:%M:%S}-{last:%Y-%m-%d %H:%M:%S}"
    return f"{first:%H:%M:%S}-{last:%H:%M:%S}"


def _member_lines(members: Sequence[Scores], *, mark_best: bool) -> list[str]:
    width = max(len(str(member.path)) for member in members)
    lines = []
    for position, member in enumerate(members):
        sharpness = "-" if member.sharpness is None else f"{member.sharpness:.0f}"
        line = f"  {str(member.path).ljust(width)}  sharpness {sharpness}"
        if mark_best and position == 0 and member.sharpness is not None:
            line += "  sharpest"
        lines.append(line)
    return lines


def group_lines(grouping: Grouping, *, show_alone: bool, within_given: bool) -> list[str]:
    """The text of ``image similar``: one block per group, then a summary line."""
    lines: list[str] = []
    for number, group in enumerate(grouping.groups, start=1):
        parts = [_count(len(group.members), "image")]
        span = _time_range(group)
        if span is not None:
            parts.append(span)
        parts.append("by " + " and ".join(reversed(group.linked_by)))
        lines.append(f"group {number}: " + ", ".join(parts))
        lines.extend(_member_lines(group.members, mark_best=True))

    if show_alone and grouping.alone:
        lines.append("alone:")
        lines.extend(_member_lines(grouping.alone, mark_best=False))

    total = sum(len(group.members) for group in grouping.groups) + len(grouping.alone)
    summary = (
        f"{_count(total, 'image')}: {_count(len(grouping.groups), 'group')}, "
        f"{len(grouping.alone)} alone"
    )
    if within_given and grouping.no_capture_time:
        summary += f", {len(grouping.no_capture_time)} had no capture time"
    lines.append(summary)
    return lines
