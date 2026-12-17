# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The package plan of a lowered game (`ir.plan`; ruling LR-7 item 1), built by `cli.timeline.run` after passes 1-10
from what the front end knows: each asset's pack class by its inventory category (ruling LR-4 #5: an event or special
CG `cg`, a sprite `obj`, a background `bg`, a system picture `ui`, any other picture `fx`; a voice `voice`, a sound
effect `se`, a BGM `music`; a derived picture or sound takes its first source's), the tracks the lowering derived, the
menus' enabling flags, the curve tables (`bgi.curves`), the characters (the voice prefixes, `VOICE_PLAY.character`'s
order), the auto and speed tables (the original's procedures, ms to us exactly), each sound's play length (the
timeline's, `bgi.resolve.lengths`, ruling LR-66), each unit's seen flags (its file's seen units sorted, `Lowered.seen`
re-indexed to the final body, ruling LR-12), the assets each unit's saves can name that it does not reference
(`ir.saves` from the game's roots, ruling LR-35; a unit the replay reaches that the analysis does not fails, ruling
LR-84), skip mode's frames per page and the pool floor the working-set check assumed. A movie's aspect is the owner's
choice at the framing review (ADR-0035, ruling LR-144; the profile's framing.json, `bgi.decisions`): until he makes it,
the crop of its frame's middle band, counted provisional."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from ..common import JsonObject
from ..gen import formats as gf
from ..gen import vram as gv

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..bgi.resolve import Resolver
    from ..ir import model as ir
    from ..ir.blocks import Blocks
    from ..ir.layout import UnitLayout
    from ..ir.plan import Aspect, Asset, Plan, Track, UnitPlan
    from ..ir.route import Route
    from ..ir.scale import Stored
    from .cost import Frames

PICTURE_CLASSES = {"event_cg": "cg", "special_cg": "cg", "sprite": "obj", "background": "bg", "ui": "ui"}
SOUND_CLASSES = {"voice": "voice", "system_voice": "voice", "se": "se", "bgm": "music"}


def build(
    game: Game,
    layouts: Mapping[str, UnitLayout],
    resolver: Resolver,
    tables: tuple[Mapping[str, Stored], Mapping[str, Route], Frames, Blocks],
    skip_frames_per_page: int,
) -> tuple[Plan, list[str]]:
    """The plan (see the module text; `tables` the stored scales with the hard-light assets, the routes, render's
    costliest frames' display lists per unit, `cli.cost`, and pass 9's unit-block plan, `ir.blocks`, whose hook places
    the callees' `PRELOAD`s once the back end gives the blocks' sizes) and what it cannot hand over
    (`ir.plan.check`)."""
    from ..bgi import curves, decisions, gallery, resolve
    from ..bgi.profiles.subahibi import procedures
    from ..gen import params
    from ..ir import plan as pl
    from ..ir import saves

    stored, routes, lists, blocks = tables
    names = sorted(layouts)
    units = [layouts[n].unit for n in names]
    found = saves.analyse({n: layouts[n].unit for n in names}, game.roots)
    added = saves.additions({n: layouts[n].unit for n in names}, found)
    lost = saves.lost(found, [n for n, items in game.reach.reached.items() if items] if game.reach is not None else [])
    cls = _classes(resolver)
    pictures, unsized = pl.pictures(units, stored, cls)
    # the ops name a crop chain whose level 0 is cropped by that crop's key (ruling LR-51), as do its saves
    top = pl.level0(units, stored)
    layouts = {n: replace(layouts[n], unit=pl.renamed(layouts[n].unit, top)) for n in names}
    added = {n: tuple(sorted(top.get(k, k) for k in keys)) for n, keys in added.items()}
    units = [layouts[n].unit for n in names]
    aspects = decisions.read_movies()
    sounds = pl.sounds(routes, cls, chosen(aspects), resolve.lengths(resolver))
    menus = {k: tuple(v.payload for v in m.buttons) for k, m in game.menus.items()}
    others = pl.others(pl.named(units), tracks(game), menus)
    # the gallery's definition and its viewer pictures (ADR-0076; ui.md section 2 Gallery): sites from the lowered
    # units; the Steam mode (the EN copy lowered, `bgi.copyset`) has none yet: the EN copy's gallery (its own pages,
    # buttons and flags) is a follow-up, so its title offers no Extra (a conscious compromise, ruling LR-336)
    units_by = {n: lw.unit for n, lw in game.units.items()}
    shown = gallery.definition(game.gallery, units_by, resolver) if game.copy == "jp" else None
    others += pl.gallery_pictures(shown, cls)
    refs = {s.identity for u in units for s in u.curves()}
    refs |= {kf[6] for a in others if a.track is not None for kf in a.track.keyframes}
    unit_plans = tuple(unit_plan(game, layouts, n, added[n]) for n in names)
    extra_entry, extra_flag = title_extra(game)
    plan = pl.Plan(
        unit_plans,
        tuple(sorted([*pictures, *sounds, *others], key=lambda a: a.identity)),
        tuple(curves.table(curves.index_of(_ref(r))) for r in sorted(refs)),
        pl.characters(len(resolver.speakers)),
        pl.auto_us([procedures.auto_ms_per_byte(w) for w in range(procedures.AUTO_WAIT_SETTINGS)]),
        tuple((a * 1000, b * 1000, c * 1000) for _, (a, b, c) in sorted(procedures.speed_table().items())),
        skip_frames_per_page,
        params.BUDGET_POOL_BLOCKS,
        unsized=tuple(unsized),
        provisional=unreviewed(sounds, aspects),
        names=character_names(layouts, len(resolver.speakers)),
        graph=game.reach.calls if game.reach is not None else None,
        frames=lists,
        preloads=blocks.hook({u.unit.name: u.unit for u in unit_plans}),
        blocks=blocks,
        entry=game.entry,
        extra_entry=extra_entry,
        extra_flag=extra_flag,
        gallery=shown,
    )
    room = (gv.MAGNIFY_STRIDE_PX, gv.MAGNIFY_ROWS)  # the magnify copy (spec/vram.toml, ruling LR-85)
    return plan, pl.check(plan) + pl.magnify(units, room) + speed_check(plan.speeds) + lost


def title_extra(game: Game) -> tuple[str, int]:
    """The script header's extra_entry and extra_flag (ruling LR-210): the lowered game's extra root and the profile's
    flag that shows it; ("", 0) when the copy holds none."""
    from ..bgi.profiles.subahibi import procedures

    return game.extra, (procedures.TITLE_EXTRA_FLAG if game.extra else 0)


def chosen(aspects: Mapping[str, Aspect]) -> Callable[[str], Aspect | None]:
    """The owner's aspect of a movie by its key (`aspects`: framing.json's, by the key's hash; None: not chosen)."""
    from ..common import key_hash

    return lambda key: aspects.get(key_hash(key))


def unreviewed(assets: Sequence[Asset], aspects: Mapping[str, Aspect]) -> tuple[str, ...]:
    """The movies among `assets` the owner has not chosen an aspect for (on the default crop: provisional)."""
    from ..common import key_hash

    return tuple(a.identity for a in assets if a.kind == "movie" and key_hash(a.identity) not in aspects)


def character_names(layouts: Mapping[str, UnitLayout], count: int) -> tuple[str, ...]:
    """Each character's name in `VOICE_PLAY.character` order, as the pages show it: the name plate most of the messages
    that speak its voices carry (ties: the first in order; none: ""), for the voice mute table's interface texts
    (formats.toml `[text.ui]` characters)."""
    from ..ir import model as ir
    from ..ir.linebreak import SPACES_SHIFT

    voices: dict[str, int] = {}
    for ul in layouts.values():
        for o in ul.unit.ops():
            if o.name == "VOICE_PLAY" and isinstance(o["asset"], ir.AssetRef) and isinstance(o["character"], int):
                voices.setdefault(o["asset"].identity, o["character"])
    seen: list[Counter[str]] = [Counter() for _ in range(count)]
    for ul in layouts.values():
        pages = {p.id: p for p in ul.pages}
        shown = None
        for o in ul.unit.ops():
            if o.name == "PAGE" and isinstance(o["page"], ir.TextRef):
                shown = pages.get(o["page"].unit)
            elif o.name == "MSG" and isinstance(v := o["voice"], ir.AssetRef) and shown is not None and shown.speaker:
                k = voices.get(v.identity)
                if k is not None and 0 <= k < count:
                    seen[k]["".join(" " * (g.flags >> SPACES_SHIFT) + chr(g.cp) for g in shown.speaker)] += 1
    return tuple(max(sorted(c), key=lambda n: c[n]) if c else "" for c in seen)


def speed_check(speeds: Sequence[tuple[int, int, int]]) -> list[str]:
    """The typing speeds (glyph interval, fade, form feed; us) whose glyphs fade in with no interval between them: a
    whole page would fade at once, beyond what text's draw is sized for (ruling LR-29)."""
    return [
        f"plan: typing speed {k} fades its glyphs in with no interval between them (ruling LR-29)"
        for k, (gi, f, _) in enumerate(speeds)
        if f and not gi
    ]


def _ref(identity: str) -> ir.CurveRef:
    from ..ir import model as ir

    return ir.CurveRef(identity)


def _classes(resolver: Resolver) -> Callable[[str], str]:
    """An identity's pack class by its first source key's inventory category (see the module text)."""
    from ..bgi import hints
    from ..ir import plan as pl

    def cls(identity: str) -> str:
        keys = hints.source_keys(identity)
        e = resolver.by_key.get(keys[0]) if keys else None
        if e is None:
            raise pl.PlanError(f"asset {identity.split(':', 1)[0]}:... names no source of the inventory")
        return SOUND_CLASSES.get(e.category) or PICTURE_CLASSES.get(e.category, "fx")

    return cls


def tracks(game: Game) -> dict[str, Track]:
    """The lowering's tracks as the plan's (each keyframe's curve by its identity)."""
    from ..bgi import curves, motion
    from ..ir import plan as pl

    return {
        k: pl.Track(
            t.props,
            t.loop if t.style & motion.LOOP else None,
            tuple((x.time_ms, x.x, x.y, x.scale, x.opacity, x.angle, curves.identity(x.curve)) for x in t.keyframes),
        )
        for lw in game.units.values()
        for k, t in lw.tracks.items()
    }


def unit_plan(game: Game, layouts: Mapping[str, UnitLayout], name: str, saves: tuple[str, ...]) -> UnitPlan:
    """A unit's plan: the unit as the runtime runs it, its pages, its file's seen flags (ruling LR-12), the assets its
    saves can name that it does not reference (`ir.saves.additions`, ruling LR-35) and its save list's strings (ruling
    LR-74)."""
    from ..ir import calls
    from ..ir import plan as pl

    ul = layouts[name]
    flow = game.flows.get(name)
    sites = tuple(sorted(flow.units)) if flow is not None else ()
    reads = tuple((src, ul.index[k]) for src, k in game.units[name].seen)
    return pl.UnitPlan(
        calls.mark(ul.unit), ul.pages, sites, reads, saves, tuple(sorted(ul.strings.items()))
    )  # the modes of the unit as passes 5-10 left it


def facts(plan: Plan) -> JsonObject:
    """The plan's counts for timeline.json: per class its assets per kind, the units, curve tables and characters,
    the pictures stored at canvas scale for want of a stored scale, the movies on the default crop the owner has not
    reviewed,
    whether the unit-block preload plan is given, and the saves (ruling LR-35): the resumable sites (each captures:
    every asset live there is keyed by its unit's block, every `CALL` has a site keying its return point), the
    `CALL` sites, the keys the units add for their saves and their bytes; the speed table's fades against its glyph
    intervals; the gallery's counts (`bgi.gallery.facts`)."""
    from ..bgi import gallery
    from ..psp import textlist

    added = [len(u.saves) for u in plan.units]
    fading = [(f, gi) for gi, f, _ in plan.speeds if f]  # the typing speeds whose glyphs fade in (us)
    ops = [o for u in plan.units for o in u.unit.ops()]
    return {
        "saves": {
            "resumable_sites": sum(1 for o in ops if o.spec.resumable),
            "call_sites": sum(1 for o in ops if o.name == "CALL"),
            "units_adding_keys": sum(1 for n in added if n),
            "keys_added": sum(added),
            "most_keys_added_by_one_unit": max(added, default=0),
            "key_bytes_added": sum(added) * gf.UnitAssetKey.FORMAT.size,
        },
        # the speed table against text's draw (ruling LR-29): the longest glyph fade, the shortest glyph interval of a
        # speed that fades, the most glyphs of one page fading at once (a fade over the interval, rounded up)
        "speeds": {
            "fade_ms_most": max((f for f, _ in fading), default=0) // 1000,
            "fading_interval_ms_least": min((gi for _, gi in fading), default=0) // 1000,
            "glyphs_fading_most": textlist.fading(plan.speeds),
        },
        "assets": len(plan.assets),
        "classes": {c: dict(k) for c, k in plan.counts().items()},
        "units": len(plan.units),
        "curves": len(plan.curves),
        "characters": len(plan.characters),
        "unsized": len(plan.unsized),
        "provisional_movies": len(plan.provisional),
        "unit_block_preloads": plan.preloads is not None,
        "gallery": gallery.facts(plan.gallery),  # its entries, pictures (those no command shows), replays, tracks
    }
