# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 5 over a lowered and laid-out game (`utsusemi lower --traces`, before pass 4's clock runs, so the clock and
its oracle checks run on the units with their cameras): the shots on every path of the whole-game replay
(`ir.shots`), the camera of each (`ir.framing`) from the profile's hints (hints.json, which must cover exactly the
pictures the IR shows; a converter-made picture takes its source picture's through its kind's geometry, ruling W4-R13)
and the owner's decisions (framing.json, once it exists), the `CAMERA` ops in the transition
batches, at the start of the session roots and, for a pan, after its transition. Writes `shots.json` outside the
repository (each shot: its name, its review group, the hint, the owner's decision, the band, why it needs a look, the
faces' and text's spans, its key frame - which names pictures, so never in the repository - and the review's groups in
the page's order) and returns the facts for `timeline.json`."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import astuple, replace
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject, JsonValue

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..bgi.resolve import Resolver
    from ..ir import model as ir
    from ..ir.framing import Framed, Group, Hints
    from ..ir.layout import UnitLayout
    from ..ir.shots import Scene, Shot, ShotId
    from ..ir.target import TargetFacts

SHOTS_FORMAT = "utsusemi-shots/2"
SEEN_FORMAT = "utsusemi-shot-pictures/1"  # per shot what it shows (`seen`), the Steam mode's cameras carried by it
CGS = frozenset({"event_cg", "special_cg"})  # the no-face groups shown first (ruling W4-R5 item 5)


def run(
    game: Game,
    layouts: Mapping[str, UnitLayout],
    resolver: Resolver,
    target: TargetFacts,
    out: Path,
    root: Path | None = None,
) -> tuple[dict[str, UnitLayout], JsonObject, list[str]]:
    """Pass 5 (see the module text): the layouts with the cameras, the facts and the failures; `root` the profile
    folder (default: the game profile's)."""
    from ..bgi import curves, decisions, hints, profile
    from ..ir import framing, replay, shots

    root = root or profile.PROFILE_DIR
    units = {n: ul.unit for n, ul in layouts.items()}
    tracks = {
        k: (t.props, tuple((x.x, x.y, x.scale, x.angle) for x in t.keyframes))
        for lw in game.units.values()
        for k, t in lw.tracks.items()
    }
    obs = shots.Observer({n: u.body for n, u in units.items()}, game.roots, tracks)
    replay.explore(units, game.roots, game.menus, obs)
    steam = game.copy == "en"  # the Steam mode (`bgi.copyset`): its own tables beside the HD mode's
    table = hints.read_table(root)
    if steam:
        extra = hints.read_table(root, hints.STEAM_TABLE)
        bad = hints.steam_coverage(table, extra, hints.shown(units, resolver))
        table = {**(table or {}), **(extra or {})}
    else:
        bad = hints.coverage(table, hints.shown(units, resolver))
    by_picture, kinds = picture_hints({s.picture for sh in obs.shots.values() for s in sh.seen}, table or {})
    decided = decisions.read(root, decisions.STEAM_TABLE if steam else decisions.TABLE)
    names = framing.names(obs.shots, units)
    screen_h = target.screen()[1]
    linked = framing.links(obs.cuts)
    framed = framing.frame(obs.shots, by_picture, names, target.screen(), decided, linked)
    found = framing.decision_failures(framed, decided, screen_h)
    if steam:  # a shot no decision of the owner's reaches keeps the default rule: listed, not failed (ruling LR-336)
        undecided = [f.name for f in framed if decided is None or f.name not in decided]
        found = [b for b in found if not b.endswith("has no approved camera (framing.json)")]
        kinds["steam_default_framed"] = {"shots": len(undecided), "names": list[JsonValue](undecided)}
    bad += framing.link_failures(framed, linked) + found
    grouped = framing.groups(framed, obs.shots, ranks(obs.shots, resolver), linked)
    doc = framing.facts(framed, decided, grouped, len(linked)) | kinds
    try:
        with_cameras, moved = framing.emit(units, framed, screen_h, curves.curve_ref(0), curves.curve_ref(1))
    except framing.FramingError as e:
        return dict(layouts), doc, [*bad, f"framing: {e}"]
    _write(out, framed, obs.shots, game, grouped, doc)
    return {n: _moved(ul, with_cameras[n], moved.get(n)) for n, ul in layouts.items()}, doc, bad


def picture_hints(seen: Iterable[str], table: Mapping[str, Hints]) -> tuple[dict[str, Hints], JsonObject]:
    """The hints of the pictures the shots show (`bgi.hints.shown_hints`: a converter-made picture's from its source
    picture's, ruling W4-R13) and the facts' counts: the converter-made pictures hinted so, per kind, and the pictures
    that keep no hint, per kind, with their key hashes (a frame sequence, a picture outside the still classes)."""
    from ..bgi import hints
    from ..bgi.assets import KEY

    out: dict[str, Hints] = {}
    derived: dict[str, int] = {}
    none: dict[str, list[str]] = {}
    for p in sorted(seen):
        got = hints.shown_hints(p, table)
        if isinstance(got, str):
            none.setdefault(got, []).append(hints.key_hash(p))
            continue
        out[p] = got
        if not KEY.fullmatch(p):
            kind = p.split(":", 1)[0]
            derived[kind] = derived.get(kind, 0) + 1
    unhinted: JsonObject = {
        k: {"pictures": len(v), "assets": list[JsonValue](sorted(v))} for k, v in sorted(none.items())
    }
    return out, {"derived_hinted": dict(sorted(derived.items())), "unhinted": unhinted}


def ranks(content: Mapping[ShotId, Shot], resolver: Resolver) -> dict[ShotId, int]:
    """Per shot, its rank among the no-face groups (`framing.Group`): 0 when it shows an event or special CG, 2 when it
    shows only backgrounds, else 1 (the pictures' categories, of every source picture a shown asset names)."""
    from ..bgi.hints import source_keys

    out: dict[ShotId, int] = {}
    for shot, c in content.items():
        cats = {e.category for s in c.seen for k in source_keys(s.picture) if (e := resolver.by_key.get(k)) is not None}
        out[shot] = 0 if cats & CGS else 2 if cats and cats <= {"background"} else 1
    return out


def _moved(ul: UnitLayout, unit: ir.Unit, moved: Sequence[int] | None) -> UnitLayout:
    """A layout with its unit's cameras; where ops were inserted, its items' indices moved with them."""
    if moved is None:
        return replace(ul, unit=unit)
    return replace(ul, unit=unit, index=tuple(moved[k] for k in ul.index))


def _scene(s: Scene | None) -> JsonValue:
    """A key frame (the scene then): background, its transform, the scene transform, the objects."""
    if s is None:
        return None
    return {
        "bg": s.bg,
        "bg_xform": list(s.bg_xform),
        "scene_xform": list(s.scene_xform),
        "objects": [
            {"obj": o.obj, "picture": o.picture, "place": list(astuple(o.place)), "opacity": o.opacity, "key": o.key}
            for o in s.objects
            if o.picture is not None
        ],
    }


def _camera(c: object) -> JsonValue:
    from ..ir.framing import Camera

    return None if not isinstance(c, Camera) else {"mode": c.mode, "y": c.y, "y2": c.y2, "time": c.time}


def _shot(f: Framed, content: Shot, unit_hash: int, group: str | None) -> JsonObject:
    return {
        "name": f.name,
        "unit": f"{unit_hash:016x}",
        "batch": f.shot.index >= 0,
        "group": group,
        "hint": _camera(f.hint),
        "decision": _camera(f.decision),
        "band": f.band,
        "pictures": f.pictures,
        "reasons": list[JsonValue](f.reasons),
        "faces": [[round(float(t), 2), round(float(b), 2)] for t, b in f.faces],
        "text": [[round(float(t), 2), round(float(b), 2)] for t, b in f.text],
        "key_frame": _scene(content.key_frame or content.last),
    }


def _write(
    out: Path,
    framed: tuple[Framed, ...],
    content: Mapping[ShotId, Shot],
    game: Game,
    grouped: Sequence[Group],
    facts: JsonObject,
) -> None:
    of = {n: x.id for x in grouped for n in x.members}
    doc: JsonObject = {
        "format": SHOTS_FORMAT,
        "facts": facts,
        "groups": [
            {"id": x.id, "category": x.category, "rank": x.rank, "members": list[JsonValue](x.members)} for x in grouped
        ],
        "shots": [_shot(f, content[f.shot], game.units[f.shot.unit].unit.file_hash, of.get(f.name)) for f in framed],
    }
    with (out / "shots.json").open("w", encoding="utf-8") as fh:
        common.json_dump(doc, fh)
    with (out / "shot-pictures.json").open("w", encoding="utf-8") as fh:  # names pictures: outside the repository
        common.json_dump(
            {"format": SEEN_FORMAT, "shots": {f.name: list[JsonValue](seen(content[f.shot])) for f in framed}}, fh
        )


def seen(content: Shot) -> list[str]:
    """What a shot shows (`ir.shots.Seen`: each picture at its placement with the transforms then), each as one
    canonical JSON string, sorted (`bgi.steammap.Content`)."""
    import json

    return sorted(
        json.dumps(
            [s.picture, list(astuple(s.place)) if s.place is not None else None, list(s.bg_xform), list(s.scene_xform)],
            separators=(",", ":"),
        )
        for s in content.seen
    )
