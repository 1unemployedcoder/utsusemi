# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (hand-built asset records, the synthetic package of utsusemi.cli.synthpkg).
"""Pass 10's budget part (utsusemi.ir.budget, utsusemi.cli.budget; reconciliation.md R-4...R-11, R-21): the card,
picture, clip, voice, font, pool and index tables of a package from its assets as the back end wrote them, against the
specs' limits; each broken budget failing for its own reason (a seeded error per check); the measurement of a real
package's assets from its packs, equal to the re-read's counts per class."""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from utsusemi.cli import budget as cb
from utsusemi.cli import synthpkg
from utsusemi.common import fnv1a64, jsonout
from utsusemi.gen import formats as gf
from utsusemi.gen import params as gp
from utsusemi.ir import budget as ib
from utsusemi.ir import plan as pl
from utsusemi.ir import residency
from utsusemi.psp import manifest as mf
from utsusemi.psp import pack as pk
from utsusemi.psp import reread
from utsusemi.psp import target as tg

LIMITS = ib.Limits(card_free_bytes=10_000, atlas_bytes=256, replay_slot_bytes=128, pool_blocks=8, rate=28, dma_bytes=64)
SCRIPT = ib.Script(arena_floor=4096, pool_floor_blocks=8)
FILES = [("bg", 3000), ("voice", 2000), ("voice", 1000), ("font", 400)]


def _assets() -> list[ib.Asset]:
    return [
        ib.Asset("a0", "bg", "picture", 900, blocks=4, fmt=0, assumed=4),  # 8888: as pass 9 took it
        ib.Asset("a1", "bg", "picture", 300, blocks=1, fmt=1, assumed=4),  # lossless T8: 3 blocks fewer
        ib.Asset("a2", "bg", "picture", 100, blocks=1, fmt=3, assumed=1),  # a rule mask (I8)
        ib.Asset("v0", "voice", "clip", 1200, samples=56, granule_bytes=64, route_bytes=64),
        ib.Asset("v1", "voice", "clip", 600, samples=28, granule_bytes=64, route_bytes=64),
        ib.Asset("v2", "voice", "clip", 600, samples=28, granule_bytes=64, route_bytes=64, right=True),
        ib.Asset("f0", "font", "glyphs", 70),
        ib.Asset("f1", "font", "picture", 100, blocks=1, fmt=2),  # an atlas page: the text arena's, never pass 9's
    ]


def test_the_tables_of_a_package_within_its_budgets() -> None:
    doc, bad = ib.tables(_assets(), FILES, SCRIPT, LIMITS)
    assert bad == []
    card = jsonout.obj(doc["card"])
    assert (card["assets"], card["asset_bytes"], card["total_bytes"], card["files"]) == (8, 3870, 6400, 4)
    assert card["padding_bytes"] == 6400 - 3870 and card["free_share_pct"] == 64.0
    assert jsonout.obj(card["classes"])["voice"] == {"assets": 3, "bytes": 2400, "file_bytes": 3000}
    pictures = jsonout.obj(doc["pictures"])
    assert jsonout.obj(pictures["by_format"])["t8"] == {"assets": 1, "blocks": 1, "bytes": 300}
    assert (pictures["assumed_blocks"], pictures["blocks"], pictures["saved_blocks"]) == (9, 6, 3)
    assert (pictures["working_set_assets"], pictures["unsized"], pictures["over_assumed"]) == (3, 0, 0)
    voices = jsonout.obj(doc["voices"])
    # the right channel counts as a clip and a stereo voice, but not twice in the seconds: (56 + 28) / 28 Hz
    assert (voices["clips"], voices["stereo"], voices["seconds"], voices["largest_bytes"]) == (3, 1, 3.0, 64)
    assert doc["font"] == {"bytes": 128 + 128, "atlas_bytes": 256}  # each asset in whole DMA granules
    assert doc["index"] == {"assets": 8} and doc["pool"] == {"blocks": 8, "floor_blocks": 8}


@pytest.mark.parametrize(
    ("seed", "claim"),
    [
        (lambda a, s, lim: (a, s, replace(lim, card_free_bytes=6399)), "do not fit the card's 6399 free bytes"),
        (
            lambda a, s, lim: ([replace(a[0], blocks=5), *a[1:]], s, lim),
            "1 pictures stored in more blocks than pass 9's working set took them at: a0 (5 blocks, 4 assumed)",
        ),
        (
            lambda a, s, lim: ([*a[:3], replace(a[3], granule_bytes=128), *a[4:]], s, lim),
            "1 clips larger than the buffer pass 7's clip allocator took them at: v0 (128 bytes, 64 assumed)",
        ),
        (lambda a, s, lim: (a, s, replace(lim, replay_slot_bytes=63)), "the largest voice's 64 bytes do not fit"),
        (lambda a, s, lim: (a, s, replace(lim, atlas_bytes=255)), "the font pack's 256 bytes do not fit"),
        (
            lambda a, s, lim: (a, replace(s, pool_floor_blocks=9), lim),
            "the pool floor of 9 blocks is above the pool's 8",
        ),
    ],
)
def test_each_broken_budget_fails_for_its_own_reason(seed: object, claim: str) -> None:
    assert callable(seed)
    a, s, lim = seed(_assets(), SCRIPT, LIMITS)
    _, bad = ib.tables(a, FILES, s, lim)
    assert len(bad) == 1 and claim in bad[0], bad


def test_a_picture_of_an_unknown_format_is_refused() -> None:
    with pytest.raises(ib.BudgetError, match="format 9"):
        ib.tables([ib.Asset("x", "bg", "picture", 1, blocks=1, fmt=9)], FILES, SCRIPT, LIMITS)


@pytest.fixture(scope="module")
def package() -> pk.Package:
    return synthpkg.build(tg.verified_fonts())


def test_a_packages_assets_measured_from_its_packs(package: pk.Package, tmp_path: Path) -> None:
    plan = pl.Plan((), (), (), (), (), (), 1, gp.BUDGET_POOL_BLOCKS)
    sizes = residency.Sizes(_NoFrames(), {}, tg.psp_target().tiles())
    doc, bad = cb.measure(package.files, package, plan, sizes)
    _, counted = mf.write(tmp_path, package, {"synthetic": "0" * 64}, "c" * 64)  # the re-read's counts per class
    with mf.mapped(tmp_path, package.parts) as files:  # as `convert` measures: the packs it wrote, mapped in place
        assert cb.measure(files, package, plan, sizes) == (doc, bad), "budget: the written packs measure as in memory"
    classes = jsonout.obj(jsonout.obj(doc["card"])["classes"])
    for cls, (n, size) in counted.items():
        row = jsonout.obj(classes[cls]) if cls in classes else {"assets": 0, "bytes": 0}
        assert (row["assets"], row["bytes"]) == (n, size), cls
    assert jsonout.obj(doc["card"])["total_bytes"] == sum(len(d) for d in package.files.values())
    pictures = jsonout.obj(jsonout.obj(doc["pictures"])["by_format"])
    assert {"8888", "t4"} <= pictures.keys()
    measured = {a.key: a for a in cb.assets(package.files, package, plan, sizes)}
    for aid, b in reread.assets(package.files).items():
        if package.kinds[aid] == "picture":
            h = gf.AssetPicture.unpack(b)
            key = f"{fnv1a64(package.identities[aid].encode()):016x}"
            assert measured[key].blocks == h.tiles_x * h.tiles_y * h.frames
    assert bad == []  # the synthetic package fits every budget; no plan asset, so no picture compared


class _NoFrames:
    def get(self, identity: str) -> residency.Frame | None:
        return None


class _Fixed(residency.Sizes):
    """Pass 9's sizes as a test gives them: `blocks` for every picture, or none it can size."""

    def __init__(self, blocks: int | None) -> None:
        super().__init__(_NoFrames(), {}, tg.psp_target().tiles())
        self.fixed = blocks

    def blocks(self, picture: str, scale: Fraction, region: tuple[int, int, int, int] | None = None) -> int:
        if self.fixed is None:
            raise residency.ResidencyError(f"picture {picture!r} has no frame to size")
        return self.fixed


def test_a_picture_is_compared_with_the_blocks_pass_9_took_it_at(package: pk.Package) -> None:
    aid = next(a for a, k in sorted(package.kinds.items()) if k == "picture" and a >> pk.SHIFT == gf.CLASSES["bg"])
    identity = package.identities[aid]
    key = f"{fnv1a64(identity.encode()):016x}"
    asset = pl.Asset(identity, "bg", "picture", picture=pl.Picture(identity, Fraction(1)))
    plan = pl.Plan((), (asset,), (), (), (), (), 1, gp.BUDGET_POOL_BLOCKS)
    real = next(a for a in cb.assets(package.files, package, plan, _Fixed(None)) if a.key == key)
    assert real.assumed is None  # a picture pass 9 cannot size stays outside the comparison, counted
    assert (
        jsonout.integer(jsonout.obj(cb.measure(package.files, package, plan, _Fixed(None))[0]["pictures"])["unsized"])
        >= 1
    )
    doc, bad = cb.measure(package.files, package, plan, _Fixed(real.blocks))
    assert bad == [] and jsonout.obj(doc["pictures"])["working_set_assets"] == 1
    _, bad = cb.measure(
        package.files, package, plan, _Fixed(real.blocks - 1)
    )  # the seed: stored larger than pass 9 took it
    assert len(bad) == 1 and f"working set took them at: {key} ({real.blocks} blocks" in bad[0], bad
