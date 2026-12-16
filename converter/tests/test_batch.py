# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The staged batch on every path (`ir.batch`; spec/bytecode.toml `[limits] staged_batch`, ruling LR-11): the runtime's
scene refuses a staged op beyond its table, so the converter counts the ops each batch holds on every path."""

from __future__ import annotations

from utsusemi.gen import ops as g
from utsusemi.ir import batch, replay
from utsusemi.ir import model as ir

ONE = 1 << 16
A = ir.AssetRef(f"src:p/a:{'0' * 16}")
CURVE = ir.CurveRef("bgi:progress:0")


def obj_set(n: int, obj: int, staged: bool) -> ir.Op:
    return ir.op(
        "OBJ_SET", n, obj=obj, asset=A, x=0, y=0, scale=ONE, angle=0, origin_x=0, origin_y=0, opacity=255, key=16,
        blend=0, fade=0, flags=int(g.ObjFlags.STAGED) if staged else 0, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def walk(*body: ir.Item) -> batch.Batches:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 0xFFFF)))
    seen = batch.Batches({"main": u.body})
    replay.explore({"main": u}, ["main"], {}, seen)
    return seen


def fade(n: int, camera: bool = False) -> ir.Batch:
    commit = ir.op("COMMIT_FADE", n, time=0, curve=CURVE, clear_below=0, frees=0, lead=0)
    cam = ir.op("CAMERA", None, y=0, scale=ONE, time=0, curve=CURVE, flags=int(g.CameraFlags.STAGED))
    return ir.Batch(commit, cam if camera else None)


def test_a_batch_at_the_limit_passes_and_one_more_staged_op_fails_at_its_site() -> None:
    """The limit counts every staged op and a batch's staged camera; an unstaged op takes no slot; a commit empties
    the batch (seeds: a count that skips the camera, never resets, or ignores the limit fails here)."""
    full = [obj_set(k, k % g.LIMITS["objects"], True) for k in range(batch.LIMIT - 1)]
    ok = walk(
        *full,
        obj_set(0x900, 0, False),
        fade(0x901, camera=True),
        *full,
        ir.op("COMMIT_NOW", 0x902, flags=0, tail=0),
        *full,
        fade(0x904),
    )
    assert ok.over == set() and ok.most == batch.LIMIT
    late = walk(*full, obj_set(0x900, 0, True), fade(0x901, camera=True))
    assert late.over == {("main", -1)} and late.most == batch.LIMIT + 1
    over = walk(*full, obj_set(0x900, 0, True), obj_set(0x903, 1, True), fade(0x901))
    assert over.over == {("main", 0x903)}


def test_a_path_that_stages_without_committing_stays_finite() -> None:
    """A loop that stages and never commits fails once and ends (the state is counted to one past the limit)."""
    loop = walk(ir.Label("top"), obj_set(1, 0, True), ir.op("JUMP", 2, target=ir.LabelRef("top")))
    assert loop.over == {("main", 1)} and loop.most == batch.LIMIT + 1
