# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the copy's gallery as the census decompiles its programs (cited below and in
# `profiles/subahibi/interface.py`); ADR-0076 (static evaluation), ADR-0075 (the seen registry).
"""The gallery's definition (ui.md section 2 Gallery; ADR-0076): the copy's two list files, which its gallery program
runs as scenario files when the player opens a page (8ba14d69f5ae208f:11, :123-131), evaluated here statically, and
what the runtime needs to show them as the original does.

- The CG list (`interface.CG_LIST`): per entry a store of its pictures' names into a local array, 0x13c (which pictures
  of the array were seen: `gname_exists` of each name lower-cased, 7984b8d75d0e287d:429-445) and 0x139 (page,
  slot, thumbnail, kind, count, the array, the validity: :358-388), which keeps the seen pictures in order and shows the
  entry when there is one. The original's registry of seen names is filled by every picture load of the scene commands
  (`gname_add` of the name lower-cased, 20248512667d12f9:284, :832, :869, :893 and the like), so a picture is seen once
  any original command that shows it has run: the runtime reads that from the seen registry (ADR-0075: one bit per
  original command, by file and source offset), and the definition gives each picture the commands that show it
  (`sites`): every op of the lowered units with a source offset that names a source picture of that name, itself or as
  a source of a derived picture, but an op that draws nothing (spec/bytecode.toml `draws = "never"`: a preload, a
  choice's option picture).
- The scene replay's list (`interface.REPLAY_LIST`): per entry 0x13a (page, slot, thumbnail, the scene's file, its
  validity, :390-413), the validity a read of a global flag.
- The music room's tracks (`interface.MUSIC_TRACKS`, by the hashes of their names): the entries of the lookup group
  the room plays them from (`interface.MUSIC_GROUP`).

Only names the copy holds are named here (in memory): the definition names each picture by its source key and each
scene by its unit's name, the document `facts` only counts. A list that is not straight-line code of stores and these
commands fails (ADR-0076: revisit if a registration depends on state the converter cannot evaluate)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from ..common import ConverterError, JsonObject, name_hash
from ..ir import model as ir
from ..ir import plan as pl
from . import hints, program, scenario
from .profiles.subahibi import interface as pi
from .resolve import Resolver, derived

SEEN = 0x13C  # the CG list's check of an array of names
CG = 0x139  # a CG entry
REPLAY = 0x13A  # a scene replay entry
GFLAG = 0x0E7  # the read of a global flag (spec/bgi-coverage.toml)
CG_SLOTS = 20  # a CG page's entries (8ba14d69f5ae208f:335, :476)
REPLAY_SLOTS = 8  # a scene replay page's (7984b8d75d0e287d:399)
VIEW = "gallery"  # the derived kind of a viewer picture: the source at canvas scale, whole (ui.md section 2 Gallery)


class GalleryError(ConverterError):
    """A list the converter cannot evaluate, an entry out of its page or twice, a name the copy does not hold."""


@dataclass(frozen=True)
class CgEntry:
    """A CG entry as its list registers it: page, slot, its thumbnail's name, its pictures' names (in memory only)."""

    page: int
    slot: int
    thumb: str
    pictures: tuple[str, ...]


@dataclass(frozen=True)
class ReplayEntry:
    """A scene replay entry: page, slot, its thumbnail's name, its scene's file name and the global flag that unlocks
    it."""

    page: int
    slot: int
    thumb: str
    scene: str
    gflag: int


@dataclass(frozen=True)
class Lists:
    cg: tuple[CgEntry, ...] = ()
    replay: tuple[ReplayEntry, ...] = ()


# ---- the lists, evaluated --------------------------------------------------------------------------------------------

Value = int | str | program.LocalAddr | tuple[str, int]


def _value(e: program.Expr, env: Mapping[tuple[int, int], Value], where: str) -> Value:
    if isinstance(e, program.Const):
        return e.value
    if isinstance(e, program.Text):
        return e.value
    if isinstance(e, program.LocalAddr):
        return e
    if isinstance(e, program.Load):
        got = env.get((e.addr.slot, e.addr.offset))
        if got is None:
            raise GalleryError(f"{where}: a local read before it is stored")
        return got
    if isinstance(e, program.Read) and e.token == GFLAG:
        return ("gflag", e.index)
    if isinstance(e, program.Binary) and e.op in ("add", "sub", "mul"):
        a, b = _value(e.a, env, where), _value(e.b, env, where)
        if isinstance(a, int) and isinstance(b, int):
            return {"add": a + b, "sub": a - b, "mul": a * b}[e.op]
    raise GalleryError(f"{where}: a value the converter does not evaluate ({type(e).__name__})")


def _int(v: Value, where: str) -> int:
    if not isinstance(v, int):
        raise GalleryError(f"{where}: not a number")
    return v


def _text(v: Value, where: str) -> str:
    if not isinstance(v, str):
        raise GalleryError(f"{where}: not a name")
    return v


def _names(base: Value, count: int, env: Mapping[tuple[int, int], Value], where: str) -> tuple[str, ...]:
    """The `count` names of a local array of names from its address (a dword each)."""
    if not isinstance(base, program.LocalAddr):
        raise GalleryError(f"{where}: an array that is not a local's")
    return tuple(_text(env.get((base.slot, base.offset + 4 * k), 0), where) for k in range(count))


def evaluate(p: program.Program, file: str) -> tuple[list[CgEntry], list[ReplayEntry]]:
    """A list file's entries: its stores followed in order, each 0x139 and 0x13a evaluated (see the module text)."""
    env: dict[tuple[int, int], Value] = {}
    cg: list[CgEntry] = []
    replay: list[ReplayEntry] = []
    for s in p.statements:
        where = f"list {file} at {s.offset:#x}"
        if isinstance(s, program.Store):
            env[(s.addr.slot, s.addr.offset)] = _value(s.value, env, where)
        elif isinstance(s, program.Call) and s.token == SEEN:
            continue  # which pictures were seen: the runtime's (the seen registry)
        elif isinstance(s, program.Call) and s.token == CG and len(s.args) == 7:
            page, slot, thumb, _, count, names, _ = (_value(a, env, where) for a in s.args)
            n = _int(count, where)
            cg.append(CgEntry(_int(page, where), _int(slot, where), _text(thumb, where), _names(names, n, env, where)))
        elif isinstance(s, program.Call) and s.token == REPLAY and len(s.args) == 5:
            page, slot, thumb, scene, valid = (_value(a, env, where) for a in s.args)
            if not (isinstance(valid, tuple) and valid[0] == "gflag"):
                raise GalleryError(f"{where}: a replay's validity that is not a global flag's")
            replay.append(ReplayEntry(_int(page, where), _int(slot, where), _text(thumb, where), _text(scene, where),
                                      valid[1]))  # fmt: skip
        elif not isinstance(s, program.Return):
            raise GalleryError(f"{where}: a statement the converter does not evaluate ({type(s).__name__})")
    return cg, replay


def _placed(entries: list[CgEntry] | list[ReplayEntry], slots: int, what: str) -> None:
    seen: set[tuple[int, int]] = set()
    for e in entries:
        if not 0 <= e.slot < slots or e.page < 0 or (e.page, e.slot) in seen:
            raise GalleryError(f"a {what} entry at page {e.page} slot {e.slot}: outside its page or twice")
        seen.add((e.page, e.slot))


def lists(progs: Mapping[str, program.Program]) -> Lists:
    """The copy's lists (see the module text), each entry in page then slot order; a copy without them, none."""
    cg: list[CgEntry] = []
    replay: list[ReplayEntry] = []
    for name, p in sorted(progs.items()):
        if name_hash(name) in (pi.CG_LIST, pi.REPLAY_LIST):
            c, r = evaluate(p, name_hash(name))
            cg += c
            replay += r
    _placed(cg, CG_SLOTS, "CG")
    _placed(replay, REPLAY_SLOTS, "scene replay")
    return Lists(
        tuple(sorted(cg, key=lambda e: (e.page, e.slot))), tuple(sorted(replay, key=lambda e: (e.page, e.slot)))
    )


def thumbnails(
    files: Iterable[tuple[str, bytes]], table: Mapping[int, program.Signature]
) -> frozenset[tuple[str, str]]:
    """The labels of the lists' thumbnails (the hashes of their lookup group and name, as the game profile's
    pictures.json names a picture) among a copy's scenario files (name, decoded payload): the gallery and the scene
    replay draw them, and no command of the scenes shows one."""
    progs = {
        n: program.build(scenario.parse(d), table) for n, d in files if name_hash(n) in (pi.CG_LIST, pi.REPLAY_LIST)
    }
    found = lists(progs)
    names = [e.thumb for e in found.cg] + [e.thumb for e in found.replay]
    return frozenset((pi.GALLERY_GROUP, name_hash(n)) for n in names)


# ---- the definition --------------------------------------------------------------------------------------------------


def _group(resolver: Resolver, h: str) -> str:
    groups = {g for g, _ in resolver.by_name if name_hash(g) == h}
    if len(groups) != 1:
        raise GalleryError(f"the copy has {len(groups)} lookup groups of the gallery's name hash")
    return groups.pop()


def sites(units: Mapping[str, ir.Unit]) -> dict[str, set[tuple[str, int]]]:
    """Per source picture key, the original commands (unit, source offset) whose ops show it (see the module text)."""
    out: dict[str, set[tuple[str, int]]] = {}
    for name, u in units.items():
        for o in u.ops():
            if o.src is None or o.spec.draws == "never":
                continue
            for a in o.symbols():
                if isinstance(a, ir.AssetRef):
                    for k in hints.source_keys(a.identity):
                        out.setdefault(k, set()).add((name, o.src))
    return out


def view(key: str) -> str:
    """The identity of a source picture's viewer picture (canvas scale, whole: the gallery's viewer draws it 1:1)."""
    return derived(VIEW, "", ir.AssetRef(key)).identity


def definition(found: Lists, units: Mapping[str, ir.Unit], resolver: Resolver) -> pl.Gallery | None:
    """The gallery's plan (`ir.plan.Gallery`) from the lists, the lowered units and the copy's resolver; None for a copy
    without lists. A picture no command shows has no sites (never unlocked: `facts` counts them); a picture the copy's
    gallery group does not hold is left out (the original's viewer skips a picture it cannot load, and an entry none of
    whose pictures was seen stays locked); a thumbnail the group does not hold, a scene that is not a unit, or a music
    room with a track the copy lacks fails."""
    if not found.cg and not found.replay:
        return None
    group = _group(resolver, pi.GALLERY_GROUP)
    by_name: dict[str, set[str]] = {}
    for e in resolver.by_key.values():
        by_name.setdefault(e.name.lower(), set()).add(e.key)
    shown = sites(units)
    entries = []
    for c in found.cg:
        contents = []
        for name in c.pictures:
            pic = resolver.by_name.get((group.lower(), name.lower()))
            if pic is None:  # the viewer could not load it (8ba14d69f5ae208f:155-157): never shown, as the original
                continue
            at = sorted({s for k in by_name.get(name.lower(), ()) for s in shown.get(k, ())})
            contents.append(pl.GalleryContent(view(pic.key), tuple(at)))
        entries.append(pl.GalleryEntry(c.page, c.slot, resolver.entry(group, c.thumb, "gallery").key, tuple(contents)))
    replays = []
    for r in found.replay:
        unit = r.scene.lower()
        if unit not in units:
            raise GalleryError(f"a scene replay of file {name_hash(unit)}, which is no unit")
        replays.append(pl.GalleryReplay(r.page, r.slot, resolver.entry(group, r.thumb, "gallery").key, unit, r.gflag))
    group = _group(resolver, pi.MUSIC_GROUP)  # the lookup group the music room plays its tracks from
    music = {name_hash(n): e.key for (g, n), e in resolver.by_name.items() if g == group}
    missing = [h for h in pi.MUSIC_TRACKS if h not in music]
    if missing:
        raise GalleryError(f"the music room's tracks {', '.join(missing)} are no music of the copy")
    return pl.Gallery(
        tuple(entries), tuple(replays), tuple(music[h] for h in pi.MUSIC_TRACKS), pi.GALLERY_FLAG, pi.MUSIC_FLAGS
    )


def facts(g: pl.Gallery | None) -> JsonObject:
    """Counts of the definition (no names): entries (those with no picture the viewer can show), pages, pictures and
    those no command shows, sites, replays, tracks."""
    if g is None:
        return {"entries": 0}
    pictures = [c for e in g.entries for c in e.contents]
    return {
        "entries": len(g.entries),
        "entries_without_pictures": sum(1 for e in g.entries if not e.contents),
        "pages": len({e.page for e in g.entries}),
        "pictures": len(pictures),
        "pictures_never_shown": sum(1 for c in pictures if not c.sites),
        "sites": sum(len(c.sites) for c in pictures),
        "replays": len(g.replays),
        "replay_pages": len({r.page for r in g.replays}),
        "tracks": len(g.tracks),
    }
