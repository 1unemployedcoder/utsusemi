# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The owner's cameras carried from the HD mode's shots to the Steam mode's (ruling LR-336; the owner, LR-337: every
screen he framed is the same in both copies, so the cameras are taken from his decisions, mapped by content).

The two copies' scenario files are two builds of one game: the EN copy's token streams lack the JP HD copy's added
voices and ruby and differ in places, so a site's source offset differs between them. A shot is named by its unit's
file hash and the source offset of the command that opens it (`ir.framing.names`): a JP shot's name is carried to the
EN copy through the two files' token streams aligned (`offsets`: each JP token matched to its EN token, `difflib` over
the tokens with their operands, strings left out), and the EN shot of the carried name takes the JP shot's camera only
when it shows the same pictures at the same places (`Content`): each JP picture mapped to the EN picture of the same
content (`same_picture`: equal bytes, or the same size with pixels that differ only where text or a mosaic differs, by
a thumbnail measure). An EN shot no JP decision reaches so - its site has no JP counterpart, or its content differs -
keeps the default framing rule (the hints) and is listed, as is a JP decision that reaches no EN shot. A movie's aspect
is carried to the EN movie that plays at the same site (the EN copy's movie archive, `steam.MOVIE_ALIASES`)."""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from . import scenario

# a shot name: the unit's file hash, then `start`, `<hex offset>`, `<hex offset>.<n>` or `head.<n>`
_NAME = re.compile(r"^([0-9a-f]{16})-(start|head\.\d+|[0-9a-f]+(?:\.\d+)?)$")


def offsets(jp: scenario.ScnFile, en: scenario.ScnFile) -> dict[int, int]:
    """Each JP token's source offset -> its EN token's, where the two token streams match (their operands compared but
    a string's, which differ by language)."""

    def sig(f: scenario.ScnFile) -> list[tuple[int, tuple[int, ...]]]:
        return [(t.token, () if t.token == scenario.STR else t.operands) for t in scenario.iter_tokens(f)]

    a, b = list(scenario.iter_tokens(jp)), list(scenario.iter_tokens(en))
    sm = difflib.SequenceMatcher(None, sig(jp), sig(en), autojunk=False)
    out: dict[int, int] = {}
    for i, j, n in sm.get_matching_blocks():
        for k in range(n):
            out[a[i + k].offset] = b[j + k].offset
    return out


def carry_name(name: str, units: Mapping[str, Mapping[int, int]]) -> str | None:
    """A JP shot's name as the EN copy's shot at the same site would be named (None: its site has no EN token)."""
    m = _NAME.match(name)
    if m is None:
        return None
    unit, tail = m.group(1), m.group(2)
    if tail == "start" or tail.startswith("head."):
        return name
    off, dot, n = tail.partition(".")
    en = units.get(unit, {}).get(int(off, 16))
    return None if en is None else f"{unit}-{en:x}{dot}{n}"


@dataclass(frozen=True)
class Carried:
    """The cameras carried: per EN shot name the JP shot whose camera it takes, the EN shots that take none (the
    default rule) with why, and the JP decisions that reach no EN shot."""

    taken: Mapping[str, str]  # EN shot -> JP shot
    default: Mapping[str, str]  # EN shot -> "no_site" | "content"
    dropped: tuple[str, ...]  # JP shots decided, whose camera no EN shot takes
    by_content: frozenset[str] = frozenset()  # the EN shots of `taken` matched by content alone (no site match)


# a shot's content: what it shows, each picture at its placement (`ir.shots.Seen` as JSON: picture, place, transforms)
Content = frozenset[str]


def carry(
    jp: Mapping[str, Content],
    en: Mapping[str, Content],
    units: Mapping[str, Mapping[int, int]],
    to_en: Callable[[str], str | None],
    camera: Callable[[str], object] = lambda name: name,
) -> Carried:
    """The JP shots' cameras carried to the EN shots (the module text); `to_en` a JP seen picture (as in `Content`) as
    the EN copy shows the same content (None: no EN picture of the same content); `camera` a JP shot's camera (equal
    values: the same camera). An EN shot whose site maps to no JP shot of the same content takes, by content alone, the
    camera of the JP shots of its unit that show exactly what it shows, when it shows a picture and they all have one
    camera (the site alignment can miss a site, as a token stream's matching can pair the wrong one of two alike)."""
    taken: dict[str, str] = {}
    default: dict[str, str] = {}
    by_site: dict[str, str] = {}
    mapped: dict[str, frozenset[str] | None] = {}
    for name in sorted(jp):
        got = {to_en(s) for s in jp[name]}
        mapped[name] = None if None in got else frozenset(g for g in got if g is not None)
        carried = carry_name(name, units)
        if carried is not None and carried in en:
            by_site.setdefault(carried, name)
    by_unit: dict[tuple[str, frozenset[str]], list[str]] = {}
    for name, m in mapped.items():
        if m:
            by_unit.setdefault((name.split("-", 1)[0], m), []).append(name)
    alone: set[str] = set()
    for name in sorted(en):
        src = by_site.get(name)
        if src is not None and mapped[src] == en[name]:
            taken[name] = src
            continue
        alike = by_unit.get((name.split("-", 1)[0], frozenset(en[name])), []) if en[name] else []
        if alike and len({repr(camera(j)) for j in alike}) == 1:
            taken[name] = alike[0]
            alone.add(name)
            continue
        default[name] = "no_site" if src is None else "content"
    dropped = tuple(sorted(set(jp) - set(taken.values())))
    return Carried(taken, default, dropped, frozenset(alone))


def thumbnail_distance(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> float:
    """The mean absolute difference of two thumbnails of equal shape (grey levels 0-255)."""
    total = n = 0.0
    for ra, rb in zip(a, b, strict=True):
        for x, y in zip(ra, rb, strict=True):
            total += abs(x - y)
            n += 1
    return total / n if n else 0.0
