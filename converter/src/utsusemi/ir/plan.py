# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: docs/design/subsystems/converter.md sections 3-4 (the passes' results the back end encodes),
# spec/formats.toml `[pack]` classes, `[key.asset]`, `[asset.*]`, `[script.*]`, render.md sections 5, 8.1, 9-10,
# audio.md sections 3-4, video.md section 1, ADR-0020, ADR-0035, ADR-0090; rulings LR-4, LR-7, LR-12, LR-144.
"""The package plan: the middle's hand-off to the back end (docs/design/subsystems/converter.md sections 3-4; ruling
LR-7 item 1). Passes 1-9 decide what every asset of the package is; the back end (`psp`) only encodes. The plan holds:

- every asset the units name, by identity (`[key.asset]`), with its pack class (LR-4 #5, the front end's: a picture by
  its category, a sound by its use, a movie, a track and a menu by kind), its kind (`picture`, `clip`, `stream`,
  `movie`, `track`, `menu`), the kind of its derived key (empty for a source asset) and its recipe:
  - a picture (`Picture`): the picture whose pixels it shows (a source or derived picture of the IR), the scale it is
    stored at (of canvas scale), the region of that picture it holds (a crop chain's level; None: the whole), the point
    its lattice is anchored at (`anchors`: the origin its draws give it most often, a background's at its top-left
    corner; a diffused variant the canvas's top-left, render.md sections 8.1, 10; its header records it, so the
    runtime places it exactly from any origin, ruling LR-84), whether it is a mask (I8), a baked masked sprite's
    placement, the next smaller variant of its chain (`next`: the pack gives it the next id, ruling LR-83) and what a
    pass that draws it needs (rulings LR-74, LR-87): a picture
    a pass draws with no palette is stored 8888 whatever its colours (`direct`: a hard-light picture's two terms,
    render_draw.c and fx.c load none for them; `PARTICLES`' light picture, render_effect.c), and the light picture as
    one tile (`one_tile`: render_effect.c refuses another, so the back end fails it). Each level of a stored picture's
    chain (`ir.scale`) is an asset of its own: the whole picture (`ir.residency.variant_key`) or, in a crop chain, the
    region that level stores (`ir.crop.key`, ruling W4-R19); the ops name a picture's chain by its level 0's key
    (`level0`, `renamed`: a crop chain whose level 0 is cropped is named by that crop's key wherever the units name the
    picture, ruling LR-51; a whole level 0 is the picture's own key, as pass 9's `PRELOAD`s already name it); a picture
    the stored scales do not hold (one only a dropped staged batch names) is stored at canvas scale (`unsized`, as the
    working set sizes it);
  - a sound: its route (`ir.route.Route`: clip or stream, channels, loop and lead) and its play length in whole us
    (`length_us`: the timeline's, `ir.clock.us` of its pacing length, the original's sample frames / rate, whatever
    its decoded samples hold; a movie and its audio stream the movie's, its source container's duration; rulings LR-66,
    LR-87); a stereo clip is two clips, the right
    channel's `clip-r::<key>` its partner (`channel` 1);
  - a movie (`Movie`): how its 4:3 frame fills the 16:9 screen (`Aspect`: ADR-0035, ruling LR-144: the owner's choice
    at the framing review, a band's crop, a stretch or a fit with bars; until he chooses, the crop of the frame's middle
    band, which `Plan.provisional` counts) and its audio stream `audio::<key>` (class movie);
  - a track (`Track`) and a menu (its buttons' enabling global flags).
- per unit (`UnitPlan`): the IR unit as the runtime runs it, its laid-out pages, its file's seen flags (the sites
  sorted, each read with the body item it stands before, re-indexed to the final body: ruling LR-12), the assets its
  saves can name that it does not reference (`ir.saves`: a state a returned callee or a caller started, ruling LR-35)
  and the save list's strings its `SAVE_INFO` ops set (`ir.text.save_strings`, ruling LR-74);
- the curve tables the units and tracks name, the characters in `VOICE_PLAY.character` order (and their names, which the
  interface texts show: `names`), the auto and speed
  tables, skip mode's frames per page, the pool floor the working-set check assumed (`pool_floor_blocks`);
- the unit-block preload hook (`Preloads`, ruling LR-12): given each unit's block size in whole sectors' bytes, the
  units with the `PRELOAD`s of their callees' blocks (`ir.model.unit_block`, ruling LR-4 #8) and, per unit that gained
  ops, where each old body item now starts (`ir.preload.insert`'s shape, so the seen reads follow): pass 9's
  (`ir.blocks.Hook`; the blocks' sizes come from the back end: the fixed point of ruling LR-7 item 2), with the plan it
  places from (`blocks`), which prices the placed reads at the final sizes (`ir.blocks.Blocks.check`)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import TYPE_CHECKING

from ..common import ConverterError
from ..gen import ops as g
from ..gen import params
from . import crop as cr
from . import model as ir
from .clock import us
from .curves import CurveTable
from .residency import variant_key

if TYPE_CHECKING:
    from .blocks import Blocks
    from .calls import Graph
    from .layout import Page
    from .route import Route
    from .scale import Stored

KINDS = ("picture", "clip", "stream", "movie", "track", "menu")
DIFFUSE = "diffuse"  # a diffused variant's kind (`ir.prerender.DIFFUSE`): stored at canvas scale, fixed to the canvas
BAKE = "bake-mask"  # a baked masked sprite's kind (its placement is its OBJ_SET's)
RIGHT = "clip-r"  # a stereo clip's right channel (formats.toml `[key.asset]`)
HARD_LIGHT = (
    "hard-light"  # a hard-light picture's kind (`ir.prerender.HARD_LIGHT`): its two terms, drawn with no palette
)
AUDIO = "audio"  # a movie's audio stream
ORIGIN_OPS = ("OBJ_SET", "OBJ_XFADE")  # the ops that give the picture they name its origin
BG_OPS = ("BG_SET", "BG_FADE", "BG_RULE", "BG_SEQ")  # the ops that draw the picture they name from its top-left corner
SUBPIXELS = g.CANVAS["subpixels"]  # px per canvas pixel
PLACE = ("x", "y", "scale", "angle", "origin_x", "origin_y")


class PlanError(ConverterError):
    """A package the plan cannot describe: an asset of no class, a sound without its route or its play length, a baked
    mask at two placements, a unit without its layout."""


@dataclass(frozen=True)
class Picture:
    """A picture asset's recipe (see the module text)."""

    source: str
    scale: Fraction
    anchor: tuple[int, int] = (0, 0)
    region: tuple[int, int, int, int] | None = None
    mask: bool = False
    place: tuple[int, ...] = ()  # a baked masked sprite's OBJ_SET placement (`PLACE`)
    next: str | None = None
    direct: bool = False  # stored 8888 whatever its colours: a pass draws it with no palette (see the module text)
    one_tile: bool = False  # stored as one tile: the lights' picture (render_effect.c)


ASPECTS = ("crop", "stretch", "fit")
# the band's first source row a crop may start at: a whole band inside the frame, on the 4:2:0 chroma grid (even rows)
BAND_MAX = (g.CANVAS["source_height"] - params.CONVERTER_PSP_PARAMS_MOVIE_CROP_ROWS) & ~1


@dataclass(frozen=True)
class Aspect:
    """How a 4:3 movie fills the 16:9 screen (ADR-0035, ruling LR-144): `crop` keeps the band of
    `converter.psp.params.movie_crop_rows` source rows from row `band` (None: the frame's middle, the default),
    `stretch` scales the whole frame to the screen, `fit` scales it to `movie_fit_width` columns with black bars."""

    mode: str = "crop"
    band: int | None = None

    def problem(self) -> str | None:
        """Why the encoder cannot make it (None: it can): a mode of none of ASPECTS, a band with another mode than
        crop, or a band that is not an even row from 0 to BAND_MAX."""
        if self.mode not in ASPECTS:
            return f"an aspect {self.mode!r:.20}"
        if self.band is None:
            return None
        if self.mode != "crop":
            return f"a band with a {self.mode}"
        if type(self.band) is not int or not 0 <= self.band <= BAND_MAX or self.band % 2:
            return f"a band at row {self.band!r:.20} (an even row 0..{BAND_MAX})"
        return None


@dataclass(frozen=True)
class Movie:
    """A movie's recipe: how its frame fills the screen and its audio stream's identity."""

    aspect: Aspect
    audio: str


@dataclass(frozen=True)
class Track:
    """A track asset: the properties it drives, the keyframe its loop restarts at (None: it does not loop) and its
    keyframes (time ms, x px, y px, scale 16.16, opacity, angle, curve identity)."""

    props: int
    loop: int | None
    keyframes: tuple[tuple[int, int, int, int, int, int, str], ...]


@dataclass(frozen=True)
class Asset:
    """One asset of the package (see the module text)."""

    identity: str
    cls: str
    kind: str
    derived: str = ""
    picture: Picture | None = None
    route: Route | None = None
    channel: int = 0
    movie: Movie | None = None
    track: Track | None = None
    menu: tuple[int, ...] = ()
    partner: str | None = None  # a clip's right channel
    length_us: int = 0  # a sound's or movie's play length (us), the timeline's


@dataclass(frozen=True)
class UnitPlan:
    """A unit as the runtime runs it, its laid-out pages, its file's seen flags (the sites sorted, and each read (site,
    body item it stands before) in the order the reads run), the assets a save at one of its resumable sites can name
    that it does not reference itself, sorted (`ir.saves`, ruling LR-35), and the save list's strings its `SAVE_INFO`
    ops set (source offset, text), sorted (ruling LR-74)."""

    unit: ir.Unit
    pages: tuple[Page, ...]
    seen_sites: tuple[int, ...] = ()
    seen_reads: tuple[tuple[int, int], ...] = ()
    saves: tuple[str, ...] = ()
    strings: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class GalleryContent:
    """A picture of a CG entry: its viewer picture's identity (`gallery::<source key>`: the source at canvas scale,
    whole, 8888) and the original commands that show it, (unit, source offset) each, sorted: it is seen once one of
    them ran (the seen registry's bits, ADR-0075; ui.md section 2 Gallery)."""

    picture: str
    sites: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class GalleryEntry:
    """A CG entry: its page, its slot, its thumbnail's source key (a strip of three states), its pictures in order."""

    page: int
    slot: int
    thumb: str
    contents: tuple[GalleryContent, ...]


@dataclass(frozen=True)
class GalleryReplay:
    """A scene replay entry: page, slot, thumbnail's source key, the unit its session starts at, the global flag that
    unlocks it."""

    page: int
    slot: int
    thumb: str
    unit: str
    gflag: int


@dataclass(frozen=True)
class Gallery:
    """The gallery's definition (ADR-0076; the front end's): the CG entries and the scene replays by page
    then slot, the music room's tracks (each a music's source key), the global flag that shows the title's Extra button
    and those either of which shows the music room's."""

    entries: tuple[GalleryEntry, ...]
    replays: tuple[GalleryReplay, ...]
    tracks: tuple[str, ...]
    open_flag: int
    music_flags: tuple[int, ...]

    def pictures(self) -> tuple[str, ...]:
        """The viewer pictures' identities, sorted, each once."""
        return tuple(sorted({c.picture for e in self.entries for c in e.contents}))


def gallery_pictures(g: Gallery | None, cls: Callable[[str], str]) -> list[Asset]:
    """The viewer pictures of the gallery as picture assets: each its source at canvas scale, whole, stored 8888 (ui
    draws it 1:1 with no palette: ui_menuart.c us_ui_picture_rect), in its source's class."""
    if g is None:
        return []
    return [Asset(p, cls(p), "picture", kind_of(p), Picture(p, Fraction(1), direct=True)) for p in g.pictures()]


# given each unit's block bytes (whole sectors), the units with their unit-block PRELOADs and, per unit that gained
# ops, where each item of its old body (and its end) now starts
Preloads = Callable[[Mapping[str, int]], tuple[Mapping[str, ir.Unit], Mapping[str, Sequence[int]]]]


@dataclass(frozen=True)
class Plan:
    """The package plan (see the module text)."""

    units: tuple[UnitPlan, ...]
    assets: tuple[Asset, ...]
    curves: tuple[CurveTable, ...]
    characters: tuple[str, ...]
    auto_table: tuple[int, ...]
    speeds: tuple[tuple[int, int, int], ...]
    skip_frames_per_page: int
    pool_floor_blocks: int
    preloads: Preloads | None = None
    unsized: tuple[str, ...] = ()  # pictures stored at canvas scale for want of a stored scale
    provisional: tuple[str, ...] = ()  # movies on the default crop the owner has not reviewed (ADR-0035, LR-144)
    names: tuple[str, ...] = ()  # each character's name as its name plate shows it, in `characters`' order ("": none)
    graph: Graph | None = (
        None  # the whole-game replay's call graph (`ir.calls`): the arena floor's and the limits' paths
    )
    # per unit render's costliest frames' display list (`psp.framelist` over pass 10's frames, ruling LR-54): with the
    # message window shown and of any frame, each (bytes, list-memory spans, source offset of a site drawing it)
    frames: Mapping[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = field(default_factory=dict)
    blocks: Blocks | None = None  # pass 9's unit-block plan, which `preloads` places from (`ir.blocks`)
    entry: str = ""  # the unit a new game starts at, the front end's new-game root ([script.header] entry, LR-134)
    extra_entry: str = ""  # the title's extra chapter's root ([script.header] extra_entry, LR-210; "": none)
    extra_flag: int = 0  # the global flag that shows it ([script.header] extra_flag)
    gallery: Gallery | None = None  # the gallery's definition (ADR-0076; None: the copy has none)

    def counts(self) -> dict[str, dict[str, int]]:
        """Per class, the assets per kind."""
        out: dict[str, Counter[str]] = {}
        for a in self.assets:
            out.setdefault(a.cls, Counter())[a.kind] += 1
        return {c: dict(sorted(k.items())) for c, k in sorted(out.items())}


def anchors(
    units: Iterable[ir.Unit], paired: Collection[str] = ()
) -> tuple[dict[str, tuple[int, int]], dict[str, int]]:
    """Each picture's anchor (the point its lattice is anchored at, px): the origin its draws give it most often (ties:
    the least), a background op's draw counting as its top-left corner (0, 0); a picture of a cross-fade pair (`paired`)
    by its object ops alone (the pair's lattice: both pictures anchored alike from their origins, render.md section 9).
    The runtime places a picture from the anchor its header records whatever origin a draw gives it (ruling LR-84), so
    the anchor only chooses which draws land on the pixel grid. Per picture drawn with several origins how many it has.
    A picture no op names is anchored at its top-left corner (no entry: (0, 0))."""
    seen: dict[str, Counter[tuple[int, int]]] = {}
    for u in units:
        for o in u.ops():
            if o.name in ORIGIN_OPS:
                asset, ox, oy = o["asset"], o["origin_x"], o["origin_y"]
                if isinstance(asset, ir.AssetRef) and isinstance(ox, int) and isinstance(oy, int):
                    seen.setdefault(asset.identity, Counter())[(ox, oy)] += 1
            elif o.name in BG_OPS:
                asset = o["asset"]
                if isinstance(asset, ir.AssetRef) and asset.identity not in paired:
                    seen.setdefault(asset.identity, Counter())[(0, 0)] += 1
    out = {p: min(c.items(), key=lambda kv: (-kv[1], kv[0]))[0] for p, c in seen.items()}
    return out, {p: len(c) for p, c in sorted(seen.items()) if len(c) > 1}


def kind_of(identity: str) -> str:
    """The kind of an identity's derived key (empty for a source asset)."""
    kind = identity.split(":", 1)[0]
    return "" if kind == "src" else kind


def named(units: Iterable[ir.Unit]) -> dict[str, set[str]]:
    """Every asset the units name with the groups of the operands that name it (`picture`, `mask` for a picture
    operand named `mask`, `sound`, `movie`, `track`, `menu`; a pair or variant table's pictures `picture`); the
    `PRELOAD`s' assets are named elsewhere or are variants and unit blocks the plan makes."""
    out: dict[str, set[str]] = {}
    for u in units:
        for o in u.ops():
            for x, v in zip(o.spec.fixed, o.args, strict=False):
                if x.type == "asset" and x.ref != "any" and isinstance(v, ir.AssetRef):
                    out.setdefault(v.identity, set()).add("mask" if x.name == "mask" else x.ref)
        for p in u.pairs:
            out.setdefault(p.old.identity, set()).add("picture")
            out.setdefault(p.new.identity, set()).add("picture")
        for var in u.variants:
            out.setdefault(var.asset.identity, set()).add("picture")
            out.setdefault(var.variant.identity, set()).add("picture")
    return out


def _bake_places(units: Iterable[ir.Unit]) -> dict[str, tuple[int, ...]]:
    """Each baked masked sprite's placement (its OBJ_SET's): one key, one content (ADR-0090)."""
    out: dict[str, set[tuple[int, ...]]] = {}
    for u in units:
        for o in u.ops():
            a = o["asset"] if o.name == "OBJ_SET" else None
            if isinstance(a, ir.AssetRef) and kind_of(a.identity) == BAKE:
                vals = [o[k] for k in PLACE]
                if not all(isinstance(v, int) for v in vals):
                    raise PlanError("a baked masked sprite placed by a variable")
                out.setdefault(a.identity, set()).add(tuple(v for v in vals if isinstance(v, int)))
    bad = sorted(k for k, v in out.items() if len(v) > 1)
    if bad:
        raise PlanError(f"{len(bad)} baked masked sprites at two placements: one key names two contents")
    return {k: next(iter(v)) for k, v in out.items()}


def pictures(
    units: Sequence[ir.Unit], stored: Mapping[str, Stored], cls: Callable[[str], str]
) -> tuple[list[Asset], list[str]]:
    """Every picture asset the units need (see the module text): each named picture's chain, each level whole or its
    crop chain's region, and the pictures stored at canvas scale for want of a stored scale."""
    names = named(units)
    at, _ = anchors(units, {q.identity for u in units for p in u.pairs for q in (p.old, p.new)})
    places = _bake_places(units)
    lights = {
        o["picture"].identity
        for u in units
        for o in u.ops()
        if o.name == "PARTICLES" and isinstance(o["picture"], ir.AssetRef)
    }
    out: list[Asset] = []
    unsized: list[str] = []
    for p in sorted(k for k, groups in names.items() if groups & {"picture", "mask"}):
        mask = "mask" in names[p]
        derived = kind_of(p)
        direct, one_tile = p in lights or derived == HARD_LIGHT, p in lights
        anchor = (0, 0) if derived == DIFFUSE else at.get(p, (0, 0))
        st = stored.get(p)
        if st is None and derived != DIFFUSE:
            unsized.append(p)
        chain, regions, keys = _levels(p, st)
        c = cls(p)
        place = places.get(p, ())
        for k, s in enumerate(chain):
            nxt = keys[k + 1] if k + 1 < len(chain) else None
            pic = Picture(p, s, anchor, regions[k], mask, place, nxt, direct, one_tile)
            out.append(Asset(keys[k], c, "picture", derived, pic))
    return out, unsized


def _levels(
    p: str, st: Stored | None
) -> tuple[tuple[Fraction, ...], list[tuple[int, int, int, int] | None], list[str]]:
    """A named picture's chain: its levels' scales, regions and keys. A crop chain's level stores its region, its key
    the crop's (ruling W4-R19); a whole level its variant's; a diffused variant, or a picture with no stored scale, one
    whole level at canvas scale."""
    if st is None or kind_of(p) == DIFFUSE:
        return (Fraction(1),), [None], [p]
    regions = [st.region(k) for k in range(len(st.chain))]
    return st.chain, regions, [variant_key(p, k) if r is None else cr.key(p, r, k) for k, r in enumerate(regions)]


def level0(units: Iterable[ir.Unit], stored: Mapping[str, Stored]) -> dict[str, str]:
    """The pictures the units name whose chain's level 0 is cropped, each with that level's key: the name the ops give
    the chain (ruling LR-51: the ops name the chain's level-0 asset under the key the plan gives it; the runtime reaches
    the level a draw takes from its id, ruling LR-83, and pass 9's `PRELOAD`s name the same key)."""
    out: dict[str, str] = {}
    for p, groups in sorted(named(units).items()):
        if groups & {"picture", "mask"}:
            top = _levels(p, stored.get(p))[2][0]
            if top != p:
                out[p] = top
    return out


def renamed(unit: ir.Unit, keys: Mapping[str, str]) -> ir.Unit:
    """The unit naming each picture of `keys` by its level 0's key (`level0`): in its ops (a batch's too), its pair
    table and its variant table (both kept sorted); the rest as given."""
    if not keys:
        return unit

    def ref(v: ir.AssetRef) -> ir.AssetRef:
        return ir.AssetRef(keys.get(v.identity, v.identity))

    def op(o: ir.Op) -> ir.Op:
        args = tuple(ref(v) if isinstance(v, ir.AssetRef) else v for v in o.args)
        return o if args == o.args else replace(o, args=args)

    def item(it: ir.Item) -> ir.Item:
        if isinstance(it, ir.Op):
            return op(it)
        if isinstance(it, ir.Batch):
            return ir.Batch(op(it.commit), None if it.camera is None else op(it.camera))
        return it

    return replace(
        unit,
        body=tuple(item(it) for it in unit.body),
        pairs=tuple(sorted(replace(p, old=ref(p.old), new=ref(p.new)) for p in unit.pairs)),
        variants=tuple(sorted(replace(v, asset=ref(v.asset), variant=ref(v.variant)) for v in unit.variants)),
    )


def sounds(
    routes: Mapping[str, Route],
    cls: Callable[[str], str],
    aspect: Callable[[str], Aspect | None],
    lengths: Mapping[str, Fraction],
) -> list[Asset]:
    """Every sound and movie asset by its route (audio.md sections 3-4): a clip (a stereo one with its right channel
    as its partner), a stream, a movie with its audio stream (`aspect`: the owner's choice by the movie's key, None
    while he has not made it: the middle band's crop, ruling LR-144; one the encoder cannot make fails), each sound with
    its play length (`lengths`: the timeline's pacing lengths in ms by identity, `ir.clock.Pacing.lengths`; a sound
    without one fails)."""
    out: list[Asset] = []
    for key, r in sorted(routes.items()):
        if key not in lengths:
            raise PlanError(f"a sound routed as {r.path!r} without its play length ({_h(key)})")
        n = us(lengths[key])
        if r.path == "movie":
            audio = f"{AUDIO}::{key}"
            chosen = aspect(key) or Aspect()
            if (why := chosen.problem()) is not None:
                raise PlanError(f"movie {_h(key)}: {why}")
            out.append(Asset(key, "movie", "movie", "", movie=Movie(chosen, audio), length_us=n))
            out.append(Asset(audio, "movie", "stream", AUDIO, route=r, length_us=n))
        elif r.path == "clip" and r.channels == 2:
            right = f"{RIGHT}::{key}"
            out.append(Asset(key, cls(key), "clip", kind_of(key), route=r, partner=right, length_us=n))
            out.append(Asset(right, cls(key), "clip", RIGHT, route=r, channel=1, length_us=n))
        elif r.path in ("clip", "stream"):
            out.append(Asset(key, cls(key), r.path, kind_of(key), route=r, length_us=n))
        else:
            raise PlanError(f"a sound routed as {r.path!r}")
    return out


def others(
    names: Mapping[str, set[str]], tracks: Mapping[str, Track], menus: Mapping[str, tuple[int, ...]]
) -> list[Asset]:
    """The track and menu assets the units name (class fx and ui: LR-4 #4)."""
    out: list[Asset] = []
    for key, groups in sorted(names.items()):
        if "track" in groups:
            if key not in tracks:
                raise PlanError(f"a track {key.split(':', 1)[0]}:... the lowering did not give")
            out.append(Asset(key, "fx", "track", kind_of(key), track=tracks[key]))
        if "menu" in groups:
            if key not in menus:
                raise PlanError("a menu without its definition")
            out.append(Asset(key, "ui", "menu", kind_of(key), menu=menus[key]))
    return out


def check(plan: Plan) -> list[str]:
    """What the plan cannot hand over: an asset a unit names that the plan does not hold (INV-DATA-2 would fail at the
    pack), two recipes for one identity, a class the pack does not have, a picture also drawn as a mask."""
    from ..gen import formats as gf

    held: Counter[str] = Counter(a.identity for a in plan.assets)
    bad = [f"plan: asset {_h(k)} has {n} recipes" for k, n in sorted(held.items()) if n > 1]
    bad += [f"plan: asset {_h(a.identity)} of class {a.cls!r}" for a in plan.assets if a.cls not in gf.CLASSES]
    bad += [f"plan: asset {_h(a.identity)} of kind {a.kind!r}" for a in plan.assets if a.kind not in KINDS]
    names = named(u.unit for u in plan.units)
    preloaded = {
        o["asset"].identity
        for u in plan.units
        for o in u.unit.ops()
        if o.name == "PRELOAD" and isinstance(o["asset"], ir.AssetRef)
    }
    bad += [
        f"plan: asset {_h(k)} is drawn as a picture and as a mask (one asset, one format)"
        for k, groups in sorted(names.items())
        if {"picture", "mask"} <= groups
    ]
    if plan.units and plan.entry not in {u.unit.name for u in plan.units}:
        bad.append("plan: the new-game root is no unit of the plan ([script.header] entry, ruling LR-134)")
    if plan.extra_entry and plan.extra_entry not in {u.unit.name for u in plan.units}:
        bad.append("plan: the title's extra root is no unit of the plan ([script.header] extra_entry, ruling LR-210)")
    blocks = {ir.unit_block(u.unit.name) for u in plan.units}
    bad += [
        f"plan: asset {_h(k)}, which a unit names, has no recipe"
        for k in sorted((set(names) | preloaded) - set(held) - blocks)
    ]
    return bad


def magnify(units: Iterable[ir.Unit], room: tuple[int, int]) -> list[str]:
    """The `MAGNIFY` ops whose rectangle the runtime's magnify copy cannot hold (render.md section 8, ruling LR-85):
    `room` its columns and rows (spec/vram.toml `meta.magnify_stride_px`, `magnify_rows`); a rectangle of w x h canvas
    pixels at a fractional offset (a quake, a pan, a camera y in sixteenths) straddles ceil(w) + 1 columns and ceil(h)
    + 1 rows, which must fit (the camera's scale not counted)."""
    sub = SUBPIXELS
    bad = []
    for u in units:
        for o in u.ops():
            w, h = (o["w"], o["h"]) if o.name == "MAGNIFY" else (0, 0)
            assert isinstance(w, int) and isinstance(h, int)  # px operands are immediates (ir.model)
            if -(-w // sub) + 1 > room[0] or -(-h // sub) + 1 > room[1]:
                bad.append(
                    f"magnify: {_h(u.name)}:{o.src:#x}: a rectangle of {w / sub:.4f} x {h / sub:.4f} canvas px "
                    f"straddles more than the magnify copy's {room[0]} x {room[1]} pixels (render.md section 8)"
                )
    return bad


def _h(identity: str) -> str:
    from ..common import fnv1a64

    return f"{fnv1a64(identity.encode('ascii')):016x}"


def characters(speakers: int) -> tuple[str, ...]:
    """The voice mute table's identities in `VOICE_PLAY.character` order: the copy's `speakers` speakers, in its
    config's buttons' order (ruling LR-286 (c))."""
    return tuple(f"speaker:{k}" for k in range(speakers))


def auto_us(ms_per_byte: Sequence[Fraction]) -> tuple[int, ...]:
    """The auto table (us per byte per auto-wait setting) of the delays per byte in ms, exactly."""
    out = []
    for v in ms_per_byte:
        us = v * 1000
        if us.denominator != 1:
            raise PlanError(f"an auto delay per byte of {v} ms is no whole number of us")
        out.append(int(us))
    return tuple(out)
