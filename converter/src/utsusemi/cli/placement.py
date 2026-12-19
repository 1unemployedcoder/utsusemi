# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 4's placement check over a copy (`utsusemi lower --traces`, `cli.timeline`; utsusemi.ir.placement): the
pictures whose chosen source has other dimensions than the JP picture, watched on every placement the planning
runs show. The population is every picture of the game profile's pictures.json whose source is the EN picture (by its
class, or by the owner's choice on the picture-review page) or that is listed for `placement` (the check's own result),
and whose EN entry differs in size from the JP entry (both inventories). A misfit sends the picture back to review:
`placements.json` (outside the repository) lists the misfits, `utsusemi align --placements` records them in
pictures.json (review `placement`, the JP picture until the owner decides), and the check fails while pictures.json
records other misfits than it finds. The owner's own choice is never turned over so: where it does not fit, the check
fails naming it, until he takes the JP picture. A picture of other dimensions that the port's own interface lays out
(review `placement_recheck`) is settled by that layout in align (`picture_sources.laid_out`); an op that shows one
fails the check. Pictures are named by their JP asset key's hash only.

A choice's option pictures (`CHOICE_PICTURE`: the EN copy's picture of the option, or our label on the plate the EN
option pictures share; ruling LR-261, LR-286 (d)) are not placed by scene coordinates but by ui's rule (ui.md
section 3): each option at its place in the copy's screen at the game's scale in the screen's centred band (the
lowering's), the choice's options moved together into the screen by one offset (`moved`), the move keeping a set
wider or taller than the screen at its left or top edge. The middle applies that rule once (`choice_places`, passes
5-10 as `lower` and `convert` run them) and writes the moved places, which ui draws as given; a choice whose options
do not fit the screen together is a finding, whatever the size of their pictures from either copy. The sizes are the
pictures as the package stores them (one state of three side by side, at canvas scale on the stored lattice), from
the EN inventory; a choice one of whose options has no picture is drawn as its texts (INV-SCR-12) and has no places
to check. So the check follows a CHOICE_PICTURE naming a picture of the population by that rule: it is no op outside
the check.

A choice the owner had cropped as the menus' backgrounds are (the profile's `interface.CROPPED_CHOICES`: PLAN.md, his
decision of 2026-12-13 on the 60-option grid, ruling LR-322) keeps the lowering's places in the band
(`ir.placement.BAND`, the one crop of a picture over the copy's whole screen), its options off the screen cut and the
cursor resting only on those wholly on it (ui). It is not exempt: the crop holds only while the options are the same
picture and label, one at least lies wholly on the screen and the choice's result is never observed (`crop_problems`,
from the IR); a crop naming no choice of the game fails too."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject, JsonValue, name_hash
from ..gen import vram as gv

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ..bgi.lower import Game
    from ..bgi.resolve import Resolver
    from ..ir import model as ir
    from ..ir.layout import UnitLayout
    from ..ir.placement import Placements, Sizes

PLACEMENTS_FORMAT = "utsusemi-placement-misfits/1"  # placements.json, the input of `utsusemi align --placements`
SHOWS = ("OBJ_SET", "OBJ_XFADE")  # the ops whose picture the check follows on the scene (an object's)
CHOICES = ("CHOICE_PICTURE",)  # the ops whose picture ui's rule places (`choice_places`), not the scene's coordinates


@dataclass(frozen=True)
class Member:
    """One picture of the population: its pictures.json label (lookup group, name), category, JP asset key, sizes,
    whether pictures.json records it as a misfit and whether the owner chose its EN picture."""

    group: str
    name: str
    category: str
    key: str
    sizes: Sizes
    recorded: bool
    chosen: bool = False


class Placed:
    """The check over one lowered game (not a record): the population, the ops that name its pictures (unit,
    source offset, op name; any op but an object's picture op and a choice's option picture op is outside the check)
    and the population keys they name, the profile's problems and the timeline's observer."""

    def __init__(
        self,
        members: tuple[Member, ...],
        named: tuple[frozenset[tuple[str, int | None, str]], frozenset[str]],
        problems: list[str],
        observer: Placements,
    ) -> None:
        self.members = members
        self.named, self.named_keys = named
        self.problems = problems
        self.observer = observer
        self.awaiting = 0  # pictures.json's pictures the interface's layout left unsettled (placement_recheck)

    @classmethod
    def of(cls, game: Game, layouts: Mapping[str, UnitLayout], jp: Resolver, en: Resolver) -> Placed:
        from ..bgi import profile
        from ..bgi.picture_sources import OWNER
        from ..bgi.profile_schema import PICTURE_COLUMNS
        from ..ir import model as ir
        from ..ir.placement import Placements, Sizes

        doc = json.loads((profile.PROFILE_DIR / "pictures.json").read_text(encoding="ascii"))
        col = {c: i for i, c in enumerate(PICTURE_COLUMNS)}
        # pictures.json names a picture by the hashes of its lookup group and label (ruling LR-77)
        jp_names = {(name_hash(g), name_hash(n)): x for (g, n), x in jp.by_name.items()}
        en_names = {(name_hash(g), name_hash(n)): x for (g, n), x in en.by_name.items()}
        members, problems = [], []
        laid_out: set[str] = set()  # the pictures the port's interface lays out: no op of the scenario shows one
        awaiting = 0
        for r in doc["rows"]:
            group, name, review, decided = (r[col[c]] for c in ("group", "name", "review", "decided"))
            if review == "placement_recheck":
                awaiting += decided is None
                if (j := jp_names.get((group, name))) is not None:
                    laid_out.add(j.key)
                continue
            if r[col["source"]] != "en" and review != "placement":
                continue
            j, e = jp_names.get((group, name)), en_names.get((group, name))
            if j is None or e is None:
                problems.append(f"placement: a picture of pictures.json that the {'EN' if j else 'JP'} inventory lacks")
                continue
            if (j.width, j.height) != (e.width, e.height):
                sizes = Sizes((j.width, j.height), (e.width, e.height))
                chosen = decided == OWNER and r[col["source"]] == "en"
                members.append(Member(group, name, r[col["category"]], j.key, sizes, review == "placement", chosen))
        keys = {m.key: m.sizes for m in members}
        watched: dict[str, Sizes | None] = dict(keys)
        named: set[tuple[str, int | None, str]] = set()
        named_keys: set[str] = set()
        for unit, ul in layouts.items():
            for it in ul.unit.body:
                for o in it.ops() if isinstance(it, ir.Batch) else [it] if isinstance(it, ir.Op) else []:
                    if o.name == "PRELOAD":  # it loads the picture ahead of the op that shows it (pass 9)
                        continue
                    for a in o.symbols():
                        if not isinstance(a, ir.AssetRef):
                            continue
                        if any(k in a.identity for k in laid_out):
                            problems.append(
                                f"placement: unit {_h(unit)} site {o.src or 0:#x}: {o.name} shows a picture "
                                "pictures.json lists as laid out by the port's interface (placement_recheck)"
                            )
                        held = [a.identity] if a.identity in keys else [k for k in keys if k in a.identity]
                        if held:
                            named.add((unit, o.src, o.name))
                            named_keys.update(held)
                            watched.setdefault(a.identity, None)  # a converter-made asset holding one: not compared
        tracks = {
            k: (t.props, tuple((x.x, x.y, x.scale, x.angle) for x in t.keyframes))
            for lw in game.units.values()
            for k, t in lw.tracks.items()
        }
        placed = cls(tuple(members), (frozenset(named), frozenset(named_keys)), problems, Placements(watched, tracks))
        placed.awaiting = awaiting
        return placed

    def facts(self, out: Path) -> tuple[JsonObject, list[str]]:
        """The check's facts (counts, misfits by their JP key's hash) and failures, after the planning runs; the
        misfits to `out/placements.json`."""
        obs = self.observer
        by_key = {m.key: m for m in self.members}
        found: dict[str, str] = {}  # population key -> the first misfit's reason
        for identity, shown in sorted(obs.misfits().items()):
            for k in by_key:
                if k in identity:
                    found.setdefault(k, shown[0].misfit or "")
        outside = sorted(n for n in self.named if n[2] not in SHOWS + CHOICES)
        unmet = sorted(n for n in self.named - obs.met if n[2] in SHOWS)
        recorded = {m.key for m in self.members if m.recorded}
        chosen = {m.key for m in self.members if m.chosen} - recorded  # the owner's: failed here, not turned over
        misfits = {k: r for k, r in sorted(found.items()) if k not in chosen}
        rows: list[JsonValue] = [[by_key[k].group, by_key[k].name, r] for k, r in misfits.items()]
        with (out / "placements.json").open("w", encoding="utf-8") as f:
            common.json_dump({"format": PLACEMENTS_FORMAT, "columns": ["group", "name", "reason"], "rows": rows}, f)
        shown_keys = {k for s in obs.shown.values() for k in by_key if k in s.picture}
        bad = list(self.problems)
        site = "placement: unit {} site {:#x}: {} {} a picture of another size from its chosen source {}"
        bad += [
            site.format(_h(u), src or 0, op, "shows", "outside the check (it follows objects)")
            for u, src, op in outside
        ]
        bad += [
            site.format(_h(u), src or 0, op, "of", "that the planning runs never reach (its placement is unchecked)")
            for u, src, op in unmet
        ]
        bad += [
            f"placement: picture {_h(k)} does not fit a placement the timeline shows ({found[k]}): record it, "
            "`utsusemi align --placements <out>/placements.json` (the JP picture until the owner decides)"
            for k in sorted(set(misfits) - recorded)
        ]
        bad += [
            f"placement: picture {_h(k)}: the owner chose its EN picture, which does not fit a placement the timeline "
            f"shows ({found[k]}): the JP picture is the one that fits (`utsusemi picture-review`)"
            for k in sorted(set(found) & chosen)
        ]
        bad += [
            f"placement: picture {_h(k)} is recorded as a misfit but fits every placement the timeline shows: "
            "re-record with `utsusemi align --placements <out>/placements.json`"
            for k in sorted(recorded - set(found))
        ]
        named_keys = self.named_keys
        doc: JsonObject = {
            "population": len(self.members),
            "population_by_category": dict(sorted(Counter(m.category for m in self.members).items())),
            "named_by_ops": len(named_keys),
            "not_named_by_group": dict(
                sorted(Counter(m.group for m in self.members if m.key not in named_keys).items())
            ),
            "pictures_shown": len(shown_keys),
            "placements_shown": len(obs.shown),
            "ops_outside_the_check": len(outside),
            "ops_placed_by_ui": sum(1 for n in self.named if n[2] in CHOICES),  # ui's rule: `choice_places`
            "ops_not_reached": len(unmet),
            "misfits": len(found),
            "misfits_by_reason": dict(sorted(Counter(found.values()).items())),
            "misfit_pictures": [_h(k) for k in sorted(found)],
            "recorded": len(recorded),
            "chosen_by_the_owner": sum(1 for m in self.members if m.chosen),
            "awaiting_interface_layout": self.awaiting,
        }
        return doc, bad


Box = tuple[int, int, int, int]  # an option picture on the screen: its top-left (x, y) and one state's width, height


def moved(boxes: Sequence[Box]) -> tuple[int, int]:
    """ui's rule for a choice's options (see the module text): the one offset that brings their boxes together into the
    screen; a set past the screen's right or bottom edge moves back by its overhang, then one past its left or top edge
    forward to it (so a set wider or taller than the screen keeps its left or top edge on the screen's)."""
    w, h = gv.SCREEN
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[0] + b[2] for b in boxes), max(b[1] + b[3] for b in boxes)
    return max(min(0, w - x1), -x0), max(min(0, h - y1), -y0)


def option_size(picture: str, copies: tuple[Resolver, Resolver]) -> tuple[int, int] | None:
    """One state of an option picture as the package stores it (see the module text), px: a `choice` asset is the EN
    copy's picture of its source's name (`psp.package`), a `choiceplate` the strip of its siblings' commonest size
    (`psp.uilabel.commonest`); the plan stores either at canvas scale on the lattice anchored at its top-left (no object
    op draws it: `ir.plan`), whose frame `psp.resample.lattice` gives, and ui draws a third of its width. None: a source
    the EN copy does not hold."""
    from fractions import Fraction

    from ..bgi.hints import source_keys
    from ..psp import resample, uilabel
    from ..psp.package import CHOICE_STATES

    jp, en = copies

    def shape(key: str) -> tuple[int, int, int] | None:  # the EN picture's (rows, columns, channels), as decoded
        e = jp.by_key.get(key)  # the EN entry of the same lookup groups and name, as `bgi.sources` reads it
        other = en.by_name.get((e.groups[0].lower(), e.name.lower())) if e is not None and e.groups else None
        if e is None or other is None or other.groups != e.groups or not (other.width and other.height):
            return None
        return other.height, other.width, 4

    kind, keys = picture.split(":", 1)[0], source_keys(picture)
    shapes = [shape(k) for k in keys]
    if kind not in ("choice", "choiceplate") or not shapes or None in shapes or (kind == "choice" and len(keys) != 1):
        return None
    rows, cols = uilabel.commonest([s for s in shapes if s is not None])[:2]
    canvas = Fraction(1)
    return resample.lattice(cols, 0, canvas).frame // CHOICE_STATES, resample.lattice(rows, 0, canvas).frame


def choice_places(
    layouts: Mapping[str, UnitLayout],
    copies: tuple[Resolver, Resolver],
    cropped: frozenset[tuple[int, int]] | None = None,
) -> tuple[dict[str, UnitLayout], JsonObject, list[str]]:
    """ui's rule applied to every choice whose options are all pictures (see the module text): the layouts with each
    such choice's CHOICE_PICTURE places moved together into the screen (the ops right after the CHOICE, as play reads
    them), the facts (choices, options, those moved, those off the screen, those drawn as texts, those the owner had
    cropped) and the failures: a choice whose options do not fit the screen together, an option picture the EN copy does
    not hold, a cropped choice whose options could differ (`crop_problems`) and a crop naming no such choice. `cropped`:
    the choices the owner had cropped by file hash and site (default the profile's of the JP copy,
    `interface.CROPPED_CHOICES`; the Steam mode gives the EN copy's)."""
    from dataclasses import replace

    from ..bgi.lower_commands import place_of, screen_place
    from ..bgi.profiles.subahibi import interface
    from ..ir import model as ir

    w, h = gv.SCREEN
    crops = interface.CROPPED_CHOICES["jp"] if cropped is None else cropped
    met: set[tuple[int, int]] = set()
    counts: Counter[str] = Counter()
    bad: list[str] = []
    out: dict[str, UnitLayout] = {}
    for unit, ul in layouts.items():
        body = list(ul.unit.body)
        changed = False
        for k, it in enumerate(body):
            if not (isinstance(it, ir.Op) and it.name == "CHOICE"):
                continue
            end = k + 1
            while end < len(body) and isinstance(op := body[end], ir.Op) and op.name in CHOICES:
                end += 1
            pics = [o for o in body[k + 1 : end] if isinstance(o, ir.Op)]
            if not pics:
                continue
            counts["choices"] += 1
            counts["options"] += len(pics)
            site = f"placement: unit {_h(unit)} site {it.src or 0:#x}: CHOICE_PICTURE"
            if sorted(_int(o["option"]) for o in pics) != list(range(_int(it["count"]))):
                counts["drawn_as_texts"] += 1  # an option without a picture: ui draws the options as their texts
                continue
            sizes = [option_size(_asset(o["picture"]), copies) for o in pics]
            boxes = [(*place_of(_int(o["place"])), *s) for o, s in zip(pics, sizes, strict=True) if s is not None]
            if len(boxes) != len(pics):
                bad.append(f"{site}: an option picture whose source the EN copy does not hold")
                continue
            if (ul.unit.file_hash, it.src) in crops:  # the menus' backgrounds' crop: the band's places, not moved
                met.add((ul.unit.file_hash, it.src or 0))
                counts["cropped"] += 1
                bad += [f"{site}: {why}" for why in crop_problems(layouts, unit, k, boxes)]
                continue
            dx, dy = moved(boxes)
            if dx or dy:
                counts["moved"] += 1
                changed = True
                for j, (o, (x, y, *_)) in enumerate(zip(pics, boxes, strict=True), start=k + 1):
                    place = screen_place(x + dx, y + dy)
                    body[j] = ir.op(o.name, o.src, option=o["option"], picture=o["picture"], place=place)
            wide = max(b[0] + b[2] for b in boxes) - min(b[0] for b in boxes)
            tall = max(b[1] + b[3] for b in boxes) - min(b[1] for b in boxes)
            if wide > w or tall > h:
                counts["off_screen"] += 1
                bad.append(
                    f"{site}: the choice's {len(pics)} options take {wide} x {tall} px at the game's scale, more than "
                    f"the screen's {w} x {h}: moved into it, some lie off it (ui.md section 3)"
                )
        out[unit] = replace(ul, unit=replace(ul.unit, body=tuple(body))) if changed else ul
    bad += [
        f"placement: file {f:016x} site {at:#x}: CHOICE_PICTURE: the owner's crop ({CROP_DECISION}) names no choice "
        "drawn with pictures"
        for f, at in sorted(crops - met)
    ]
    keys = ("choices", "options", "moved", "off_screen", "drawn_as_texts", "cropped")
    return out, {k: counts[k] for k in keys}, bad


CROP_DECISION = "PLAN.md, the owner's decision of 2026-12-13, ruling LR-322"
BOUNDS = ("CALL", "JUMP", "RET", "END")  # ops past which a read cannot be traced back to a write in its own unit


def crop_problems(layouts: Mapping[str, UnitLayout], unit: str, at: int, boxes: Sequence[Box]) -> list[str]:
    """Why the owner's crop of the choice at `layouts[unit].unit.body[at]` does not hold (empty: it holds): he had it
    cropped because its options are the same and do not change the story (see the module text), so every option must
    show the same picture and label, at least one must lie wholly on the screen (ui lets the cursor rest only on those),
    and the choice's result must never be observed. That last holds when every read of its variable in the game is
    traced back, within its own straight-line code (no label, call or jump between), to a write: one by another op, or
    this choice's own when the read is a branch to the item after it (both outcomes go on alike). A read that cannot be
    traced so (it may see this choice's result through a label, a call or a unit's start) fails."""
    from ..ir import model as ir

    w, h = gv.SCREEN
    ul = layouts[unit]
    body = ul.unit.body
    choice = body[at]
    assert isinstance(choice, ir.Op)
    pics = [o for o in body[at + 1 : at + 1 + len(boxes)] if isinstance(o, ir.Op)]
    pages = {p.id: p.glyphs for p in ul.pages}
    options = choice["options"]
    labels = {pages.get(t.unit) for t in options if isinstance(t, ir.TextRef)} if isinstance(options, tuple) else set()
    out = []
    if len({_asset(o["picture"]) for o in pics}) != 1 or len(labels) > 1:
        out.append(f"a choice the owner had cropped ({CROP_DECISION}) whose options' pictures or labels differ")
    if not any(x >= 0 and y >= 0 and x + bw <= w and y + bh <= h for x, y, bw, bh in boxes):
        out.append(f"a choice the owner had cropped ({CROP_DECISION}) with no option wholly on the screen")
    var = choice["dst"]
    for name, other in layouts.items():
        items = other.unit.body
        for i, it in enumerate(items):
            if not (isinstance(it, ir.Op) and _reads(it, var)):
                continue
            writer = _writer(items, i, var)
            own = name == unit and writer == at
            if (writer is not None and not own) or (own and _no_op_branch(items, i)):
                continue
            out.append(
                f"a choice the owner had cropped ({CROP_DECISION}) whose result is read at unit {_h(name)} site "
                f"{it.src or 0:#x}: a hidden option's effect may differ"
            )
    return out


def _reads(o: ir.Op, var: ir.Value) -> bool:
    return any(f.type == "val" and v == var for f, v in zip(o.spec.fixed, o.args, strict=False))


def _writes(o: ir.Op, var: ir.Value) -> bool:
    return any(f.type == "var" and v == var for f, v in zip(o.spec.fixed, o.args, strict=False))


def _writer(items: Sequence[ir.Item], i: int, var: ir.Value) -> int | None:
    """The index of the write of `var` the read at `items[i]` sees in its own straight-line code, None: none there."""
    from ..ir import model as ir

    for j in range(i - 1, -1, -1):
        it = items[j]
        if isinstance(it, ir.Label):
            return None
        for o in reversed(list(it.ops()) if isinstance(it, ir.Batch) else [it] if isinstance(it, ir.Op) else []):
            if _writes(o, var):
                return j
            if o.name in BOUNDS:
                return None
    return None


def _no_op_branch(items: Sequence[ir.Item], i: int) -> bool:
    """Whether `items[i]` is a conditional jump to a label among those right after it: both outcomes go on there."""
    from ..ir import model as ir

    o = items[i]
    if not (isinstance(o, ir.Op) and o.name == "JUMP_IF"):
        return False
    target = o["target"]
    for it in items[i + 1 :]:
        if not isinstance(it, ir.Label):
            return False
        if isinstance(target, ir.LabelRef) and it.name == target.name:
            return True
    return False


def _int(v: ir.Value) -> int:
    assert isinstance(v, int), v
    return v


def _asset(v: ir.Value) -> str:
    from ..ir import model as ir

    assert isinstance(v, ir.AssetRef), v
    return v.identity


def _h(text: str) -> str:
    return f"{common.fnv1a64(text.encode()):016x}"
