# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 8's masks over a lowered game (`utsusemi lower --traces`, in `cli.timeline` after pass 5 and before pass 6, so
the stored scales see the pictures the runtime composes): every masked sprite classified still or moving under its
mask on every path of the whole-game replay (`ir.masks.Watch`), the moving ones rewritten to their picture and an
`OBJ_MASK` (`ir.masks.emit`), one placement per baked asset checked. Writes `masks.json` outside the repository (each
masked set-up by its unit's file hash and source offset: still or moving and why) and returns the layouts with the
rewritten units, the facts for timeline.json and the failures."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject, JsonValue

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..bgi.resolve import Resolver
    from ..ir.layout import UnitLayout

MASKS_FORMAT = "utsusemi-masks/1"
BYTECODE = common.REPO_ROOT / "spec" / "bytecode.toml"


def run(
    game: Game, layouts: Mapping[str, UnitLayout], resolver: Resolver, out: Path
) -> tuple[dict[str, UnitLayout], JsonObject, list[str]]:
    """Pass 8's masks (see the module text)."""
    from ..ir import masks, replay
    from .framing import _moved

    units = {n: ul.unit for n, ul in layouts.items()}
    tracks = {
        k: (t.props, tuple((x.x, x.y, x.scale, x.angle) for x in t.keyframes))
        for lw in game.units.values()
        for k, t in lw.tracks.items()
    }
    bakes = {k: v for lw in game.units.values() for k, v in lw.bakes.items()}
    watch = masks.Watch({n: u.body for n, u in units.items()}, tracks)
    replay.explore(units, game.roots, game.menus, watch)
    bad = [
        f"masks: unit {_h(s.unit)} site {s.src:#x}: a masked sprite shown during {why} (no note says whether its "
        "mask moves with the scene there)"
        for s, v in sorted(watch.unsure.items())
        for why in sorted(v)
    ]
    try:
        rewritten, moved = masks.emit(units, sorted(watch.moving), bakes)
    except masks.MasksError as e:
        return dict(layouts), {}, [*bad, f"masks: {e}"]
    again = masks.Watch({n: u.body for n, u in rewritten.items()}, tracks)  # the rewrite checked on its own result
    replay.explore(rewritten, game.roots, game.menus, again)
    bad += masks.left_baked(again) + masks.bake_keys(rewritten)
    opaque = frozenset(e.key for e in resolver.by_key.values() if e.bpp == 24)
    doc = masks.facts(watch, rewritten, bakes, opaque)
    use_min = {o["name"]: int(o["use_min"]) for o in tomllib.loads(BYTECODE.read_text(encoding="utf-8"))["op"]}
    used = sum(1 for u in rewritten.values() for o in u.ops() if o.name == "OBJ_MASK")
    if used < use_min["OBJ_MASK"]:  # the pass is its producer (decision D7 of wave 3: checked where it lands)
        bad.append(f"masks: OBJ_MASK used {used} times, below its use_min")
    sites: list[JsonValue] = [
        [_h(s.unit), f"{s.src:#x}", "moving" if s in watch.moving else "still", [*sorted(watch.moving.get(s, ()))]]
        for s in sorted(watch.sites)
    ]
    with (out / "masks.json").open("w", encoding="utf-8") as f:
        common.json_dump({"format": MASKS_FORMAT, "facts": doc, "sites": sites}, f)
    return {n: _moved(ul, rewritten[n], moved.get(n)) for n, ul in layouts.items()}, doc, bad


def _h(name: str) -> str:
    return f"{common.fnv1a64(name.encode()):016x}"
