# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: docs/design/subsystems/converter.md section 3 (pass 10's budget part), spec/formats.toml
# `[pack.*]`, `[asset.picture]`, `[asset.clip]`; reconciliation.md R-4...R-11.
"""The budget of a converted package (`ir.budget`): every asset measured from the packs as written (`psp.reread.assets`:
its bytes by the pack index, a picture's blocks and format and a clip's samples and granules by its header), each with
what the middle took it at (the blocks pass 9's working set sized a picture at, `ir.residency.Sizes` with the stored
scales and frames the passes used; a clip's buffer by its route, pass 7), into the tables against the specs' limits.
`convert` measures the packs it wrote, mapped in place (`psp.manifest.mapped`: the streamed package is never held in
memory), writes the document as `budget.json` beside them and adds its failures to its own."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from .. import common
from ..gen import formats as gf
from ..gen import params as gp
from ..ir import budget as ib
from ..ir.residency import ResidencyError
from ..psp import reread
from ..psp.pack import NAMES, SHIFT

if TYPE_CHECKING:
    from ..ir.plan import Asset, Plan
    from ..ir.residency import Sizes
    from ..psp.pack import Package

FILE = "budget.json"
LIMITS = ib.Limits(
    card_free_bytes=gp.CONVERTER_IR_PARAMS_CARD_FREE_BYTES,
    atlas_bytes=gp.RUNTIME_TEXT_PARAMS_ATLAS_BYTES,
    replay_slot_bytes=gp.RUNTIME_AUDIO_PARAMS_REPLAY_SLOT_BYTES,
    pool_blocks=gp.BUDGET_POOL_BLOCKS,
    rate=gf.META_PCM_RATE_HZ,
    dma_bytes=gp.RUNTIME_MEM_PARAMS_DMA_ALIGN_BYTES,
)


def _assumed(sizes: Sizes, p: Asset | None) -> int | None:
    """The blocks pass 9's working set took a picture asset at (None: no picture of the plan, or one it cannot size: the
    budget counts those as `unsized`, outside the comparison)."""
    if p is None or p.picture is None:
        return None
    try:
        return sizes.blocks(p.picture.source, p.picture.scale, p.picture.region)
    except (ResidencyError, ValueError):  # no frame to size, or a key no frame lookup reads
        return None


def assets(files: Mapping[str, bytes], package: Package, plan: Plan, sizes: Sizes) -> list[ib.Asset]:
    """Every asset of the package, from its packs' bytes `files`, as `ir.budget` takes it (see the module text)."""
    by = {a.identity: a for a in plan.assets}
    out: list[ib.Asset] = []
    for aid, b in sorted(reread.assets(files).items()):
        identity = package.identities.get(aid, "")
        key, cls, kind = f"{common.fnv1a64(identity.encode('utf-8')):016x}", NAMES[aid >> SHIFT], package.kinds[aid]
        p = by.get(identity)
        if kind == "picture":
            h = gf.AssetPicture.unpack(b)
            out.append(ib.Asset(key, cls, kind, len(b), h.tiles_x * h.tiles_y * h.frames, h.format, _assumed(sizes, p)))
        elif kind == "clip":
            c = gf.AssetClip.unpack(b)
            route = p.route.clip_bytes if p is not None and p.route is not None else 0
            out.append(
                ib.Asset(
                    key,
                    cls,
                    kind,
                    len(b),
                    samples=c.blocks * gf.ASSET_CLIP_ADPCM_BLOCK_SAMPLES,
                    granule_bytes=c.granules * gp.RUNTIME_AUDIO_PARAMS_CLIP_GRANULE_BYTES,
                    route_bytes=route,
                    right=p is not None and p.channel == 1,
                )
            )
        else:
            out.append(ib.Asset(key, cls, kind, len(b)))
    return out


def measure(
    files: Mapping[str, bytes], package: Package, plan: Plan, sizes: Sizes
) -> tuple[common.JsonObject, list[str]]:
    """The budget document of a package, from its packs' bytes `files`, and its failures (`ir.budget.tables`)."""
    packs = [(NAMES[gf.PackHeader.unpack(d).class_], len(d)) for _, d in sorted(files.items())]
    script = ib.Script(package.arena_floor, plan.pool_floor_blocks)
    return ib.tables(assets(files, package, plan, sizes), packs, script, LIMITS)
