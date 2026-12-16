# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 9's test helpers (`test_preload`, `test_span`): synthetic pictures and their sizes, the scene ops, a unit and
what it pins walked in order."""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction

from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import residency
from utsusemi.ir.scale import Stored
from utsusemi.ir.target import Tiles

ONE = 1 << 16
A, B, BG, M = (ir.AssetRef(f"src:p/{n}:{'0' * 16}") for n in ("a", "b", "bg", "m"))
CURVE = ir.CurveRef("c")
TILES = Tiles(65536, 126)


class Frames:
    def __init__(self, table: Mapping[str, residency.Frame]) -> None:
        self.table = table

    def get(self, identity: str) -> residency.Frame | None:
        return self.table.get(identity)


FRAMES = Frames(
    {
        A.identity: residency.Frame(1280, 960),  # 480 x 360 at canvas scale: 4 x 3 blocks
        B.identity: residency.Frame(336, 336),  # 126 x 126 at canvas scale: one block
        BG.identity: residency.Frame(1280, 960),
        M.identity: residency.Frame(1280, 960),
    }
)


def stored(p: ir.AssetRef, *chain: Fraction) -> tuple[str, Stored]:
    return p.identity, Stored(p.identity, chain[0], tuple(chain), chain[0], chain[-1])


TABLE = dict(
    [stored(A, Fraction(2), Fraction(1)), stored(B, Fraction(1)), stored(BG, Fraction(1)), stored(M, Fraction(1))]
)


def obj_set(n: int, asset: ir.AssetRef, sc: int = ONE, obj: int = 0, flags: int = 0, blend: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_SET", n, obj=obj, asset=asset, x=0, y=0, scale=sc, angle=0, origin_x=0, origin_y=0, opacity=255,
        key=16, blend=blend, fade=0, flags=flags, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def tween(n: int, sc: int, obj: int = 0, time: int = 100) -> ir.Op:
    return ir.op(
        "OBJ_TWEEN", n, obj=obj, props=int(g.TweenProps.SCALE), x=0, y=0, scale=sc, angle=0, opacity=0,
        time=ir.imm(time), curve_move=CURVE, curve_rot=CURVE, flags=0, stop=0, stop_new=0,
    )  # fmt: skip


def wait_fx(n: int, target: int) -> ir.Op:
    return ir.op("WAIT_FX", n, target=target, flags=0)


def unit(*body: ir.Item) -> ir.Unit:
    return ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 999)))


def pins_of(u: ir.Unit, variants: Mapping[str, Mapping[tuple[str, int], str]] | None = None) -> residency.Pins:
    return residency.Pins({"main": u.body}, {}, variants or {}, [residency.Sizes(FRAMES, TABLE, TILES)])


def states(u: ir.Unit, variants: Mapping[str, Mapping[tuple[str, int], str]] | None = None) -> list[dict[str, int]]:
    """What the unit pins after each body item, walked in order (one path)."""
    p = pins_of(u, variants)
    s = p.start()
    out = []
    for k in range(len(u.body)):
        assert isinstance(s, residency.State)
        new, turn, union = p.advance(s, "main", k)
        got = p.pinned(new, 0, turn)
        out.append(p.pinned(s) | got if union else got)
        s = new
    return out
