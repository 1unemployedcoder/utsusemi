# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Ruling LR-69 (LR-67): a full-screen commit (`clear_below` not zero) clears the background unless its batch sets a
new one, as the runtime's scene does and the reference shows; every scene model of the converter agrees: the working
set drops the old background after the commit (its commit frame still draws it into the snapshot), the draws and the
diffusion see no background afterwards, a new shot does not carry it into its framing hints, and the frames after
price the clear pass where no background is drawn."""

from __future__ import annotations

from fractions import Fraction

import pinsets as ps
import test_cost as tc
import test_framing as tf
import test_prerender as tp
import test_scale as tsc
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import pricing, shots


def full(n: int, clear_below: int = 17) -> ir.Batch:
    """A full-screen fade that sets no background."""
    return ir.Batch(ir.op("COMMIT_FADE", n, time=0, curve=ps.CURVE, clear_below=clear_below, frees=0, lead=0))


def keyed(n: int, asset: ir.AssetRef, obj: int, key: int) -> ir.Op:
    o = ps.obj_set(n, asset, obj=obj)
    names = [x.name for x in o.spec.fixed]
    return ir.op("OBJ_SET", n, **dict(zip(names, o.args, strict=True)) | {"key": key})


def bg_on(n: int, asset: ir.AssetRef) -> tuple[ir.Op, ir.Op]:
    return ir.op("BG_SET", n, asset=asset), ir.op("COMMIT_NOW", n, flags=0, tail=0)


def test_the_working_set_drops_the_background_a_full_screen_commit_clears() -> None:
    """residency: the commit's item pins the scene before the batch too (the snapshot), the items after do not pin the
    cleared background; a BG_SET in the batch pins the new one."""
    got = ps.states(ps.unit(*bg_on(1, ps.BG), keyed(2, ps.B, 1, 40), full(3), ir.op("WAIT", 4, time=10, flags=0)))
    assert ps.BG.identity not in got[-1], "background clear: the working set keeps a background the commit cleared"
    assert got[-1] == {ps.B.identity: 1}
    new = ir.Batch(ir.op("COMMIT_FADE", 4, time=0, curve=ps.CURVE, clear_below=17, frees=0, lead=0))
    got = ps.states(ps.unit(*bg_on(1, ps.BG), ir.op("BG_SET", 3, asset=ps.M), new, ir.op("WAIT", 5, time=10, flags=0)))
    assert ps.M.identity in got[-1] and ps.BG.identity not in got[-1]


def test_the_draws_see_no_background_after_a_full_screen_commit() -> None:
    """draws: a scene zoom after the clear draws the object it kept, not the cleared background."""
    zoom = tsc.xform(5, 2 * tsc.ONE, 2 * tsc.ONE, int(g.Target.SCENE))
    d = tsc.walk(*bg_on(1, tsc.A), tsc.obj_set(3, tsc.B, key=40), full(4), zoom)
    assert tsc.scales(d, tsc.A) == {Fraction(1)}, "background clear: a draw of the cleared background after the commit"
    assert Fraction(2) in tsc.scales(d, tsc.B)


def test_a_new_shot_does_not_carry_the_cleared_background() -> None:
    """shots: the shot a full-screen commit opens shows only what the batch and the objects above the clear show."""
    found, _ = tf.walk(*bg_on(1, tf.A), tf.obj_set(3, tf.B, key=200), tf.fade(4, 100))
    assert tf.pictures(found[shots.ShotId("main", 3)]) == {tf.B.identity}, (
        "background clear: the new shot's framing hints carry the background the commit cleared"
    )


def test_a_diffusion_after_a_full_screen_commit_varies_no_cleared_background() -> None:
    """prerender: a diffusion that starts after the clear shows no background, so it makes no variant of it."""
    w, _, _ = tp.run(ir.op("BG_FADE", 1, asset=tp.A, time=0, curve=tp.CURVE), full(2, 100), tp.on(3))
    shown = {p for v in w.shown.values() for p, _ in v}
    assert tp.A.identity not in shown, "background clear: the diffusion varies a background the commit cleared"


def test_the_frames_after_a_full_screen_commit_price_the_clear_not_the_background() -> None:
    """cost: the transition's frames draw the scene after the batch: no background layer, the clear pass (render.md
    section 3.3); the commit frame still draws the old scene with the background into SNAP."""
    u = ps.unit(*tc.bg_on(0), keyed(2, ps.B, 1, 40), tc.fade(3, 17))
    c = tc.walk(u)
    pr = pricing.Pricing(tc.COSTS, {})
    got = sorted(round(pr.price(st).ge, 6) for st in c.at[("main", 3)])
    want = sorted(
        [tc.ms(tc.SMALL, tc.COSTS.clear_ms, tc.COSTS.composite_ms), tc.ms(tc.SCREEN + tc.SMALL, tc.COSTS.copy_ms)]
    )
    assert got == want, "background clear: the transition's frames price the cleared background, not the clear pass"
