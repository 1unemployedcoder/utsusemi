# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 1's shakes, quakes, sways, background pans and zooms, keyframed motion, particles, rain, draw style 7 and
the engine priorities (rulings W3-R9, W3-R11; analysis notes A-9, A-10, A-11, A-13, A-14), on synthetic token
streams (no game data)."""

from __future__ import annotations

import math
from dataclasses import replace

import pytest

from test_lower import ADD, ENTRIES, LIGHT, LOCAL, STORE, Asm, _setup, lower_one
from utsusemi.bgi import lower, motion, paths
from utsusemi.bgi.lower_emit import LowerError
from utsusemi.bgi.profiles.subahibi import procedures as pr
from utsusemi.bgi.resolve import Resolver
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir


def _ops(lw: lower.Lowered, name: str) -> list[ir.Op]:
    return [o for o in lw.unit.ops() if o.name == name]


def _sprite(s: int, pic: str, prio: int = 0, fade: int = 0) -> list[int | str]:
    """0x300's arguments: sprite, picture, mask, x, y, z, origin, angle, position scaling, -, style, transparency,
    priority, fade, -."""
    return [s, pic, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, prio, fade, 0]


# ---- shakes -------------------------------------------------------------------------------------------------------


def test_shake_carries_the_games_waveform() -> None:
    """W3-R11: SHAKE's operands from the game's procedure: segment 257 - speed ticks of 4 ms, the base angle
    negated for a negative strength, no spread for directions 0-3, count and damping as given, the canvas size of
    a source pixel, a seed from the site key (stable, distinct per site); a finite shake's WAIT_FX is clickable;
    0x237 settles the slot's shake."""
    a = Asm()
    _setup(a, 0, "bs01", 0)
    a.call(0x236, 0, 245, -10, 50, 1, 6, 1).call(0x236, 0, 250, 10, 0, 0, 3, 0).call(0x237, 0, 200, 1)
    lw = lower_one(a)
    first, second = _ops(lw, "SHAKE")
    obj = g.LIMITS["sprites"]
    assert (first["target"], first["amplitude"], first["segment"], first["tick"]) == (obj, 10, ir.imm(12), 4)
    assert (first["decay"], first["angle"], first["spread"], first["count"]) == (50, -45 * 100, 0, 6)
    assert (first["unit"], first["distance"], first["flags"]) == (motion.px(1), 0, 0)
    assert first["seed"] != second["seed"] and first["seed"] == _ops(lower_one(a), "SHAKE")[0]["seed"]
    waits = _ops(lw, "WAIT_FX")
    assert [(w["target"], w["flags"]) for w in waits] == [(obj, g.WaitFlags.CLICKABLE), (obj, 0)]  # 0x236, 0x237
    (stop,) = _ops(lw, "SHAKE_STOP")
    assert (stop["target"], stop["settle"]) == (obj, 200)


def test_an_endless_shake_never_waits() -> None:
    """W3-R11 Q-B (sub_0526): a shake with no count and no damping returns without waiting whatever its wait
    argument, so the lowering emits no WAIT_FX and INV-SCR-11's check accepts it; with a count it waits."""
    a = Asm()
    _setup(a, 0, "bs01", 0)
    a.call(0x236, 0, 256, 10, 0, 0, 0, 1)
    lw = lower_one(a)  # INV-SCR-11: check_blocking ran inside lower_unit
    assert _ops(lw, "SHAKE") and not _ops(lw, "WAIT_FX")
    b = Asm()
    _setup(b, 0, "bs01", 0)
    b.call(0x236, 0, 256, 10, 0, 0, 1, 1)
    assert _ops(lower_one(b), "WAIT_FX")


def test_depth_shake_window_scene_and_a_computed_speed() -> None:
    """Direction 6 shakes in depth (the flag, the projection distance, 45 degrees of spread about 90); 0x232 shakes
    the window, 0x230 the scene; a speed the run computes becomes a CALC of 257 - speed into the register SHAKE
    reads as its segment; direction 5 is refused."""
    a = Asm()
    _setup(a, 6, "bs01", 0)
    a.call(0x236, 6, 235, 1, 0, 6, 0, 0).call(0x232, 256, -30, 0, 4, 100, 1).call(0x230, 230, 10, 0, 4, 0, 0)
    a.line().push(140).push(3).t(0x0E0)
    a.line().push(0).push(0).push(3).push(0).push(10).push(3).t(0x0E1).push(1).t(0x238)
    lw = lower_one(a)
    depth, window, scene, sprite = _ops(lw, "SHAKE")
    assert depth["flags"] == g.ShakeFlags.DEPTH and depth["distance"] == motion.D
    assert (depth["angle"], depth["spread"]) == (90 * 100, 45 * 100)
    assert window["target"] == g.Target.WINDOW and window["angle"] == -90 * 100 and window["count"] == 100
    assert scene["target"] == g.Target.SCENE
    (calc,) = [o for o in _ops(lw, "CALC") if o.src == sprite.src]
    reg = ir.Val(g.ValKind.REG, g.LIMITS["regs"] - 1)
    assert calc["dst"] == reg and calc["a"] == ir.imm(257) and calc["b"] == ir.Val(g.ValKind.LWORK, 3)
    assert sprite["segment"] == reg and sprite["target"] == 1
    with pytest.raises(LowerError, match="direction 5"):
        lower_one(Asm().call(0x236, 0, 256, 1, 0, 5, 0, 0))


def test_a_style_change_stops_the_window_shake() -> None:
    """W3-R11 Q-S: SHAKE_STOP(window, 0) before a WINDOW_STYLE that changes the style; none before one that keeps
    it; the first in a unit waits for the timeline (its previous style is by path)."""
    lw = lower_one(Asm().call(0x158, 1).call(0x158, 1).call(0x158, 0))
    seq = [o.name for o in lw.unit.ops() if o.name != "RET"]
    assert seq == ["SHAKE_STOP", "WINDOW_STYLE", "WINDOW_STYLE", "SHAKE_STOP", "WINDOW_STYLE"]
    assert all(o["target"] == g.Target.WINDOW and o["settle"] == 0 for o in _ops(lw, "SHAKE_STOP"))
    assert [p.what for p in lw.awaiting] == ["style-change-by-path"]


def test_the_message_show_holds_its_procedures_tail_in_every_style() -> None:
    """W3-R28 S2, W3-R32: the message procedure's own show holds the show procedure's tail (the closing wait and the
    hand-off) in every style, with nothing left for the timeline (the name plate's frame belongs to the message, a
    runtime rule)."""
    for a in (Asm().call(0x140, "line", "who", 0, 1, 1), Asm().call(0x158, 1).call(0x140, "line", "who", 0, 1, 1)):
        lw = lower_one(a)
        (show,) = _ops(lw, "WINDOW_SHOW")
        assert show["tail"] == pr.WINDOW_SHOW_TAIL == 2
        assert not [p for p in lw.awaiting if p.op == "WINDOW_SHOW"]


# ---- quakes and sways ----------------------------------------------------------------------------------------------


def test_quake_presets_and_the_procedures_wait() -> None:
    """0x3f1's presets (amplitude by strength; frequency, count, damping by direction) and 0x3f0's explicit
    operands become the procedure's 50 ms wait, QUAKE (A-9 section 3.2: the peak amplitude * 2048, floor(62 /
    frequency) steps per cycle, the 16 ms step) and WAIT_FX on the screen."""
    lw = lower_one(Asm().call(0x3F1, 0, 1).call(0x3F0, 3, 20, 50, 10, 10))
    assert [o.name for o in lw.unit.ops() if o.name != "RET"] == ["WAIT", "QUAKE", "WAIT_FX"] * 2
    assert _ops(lw, "WAIT")[0]["time"] == 50
    preset, explicit = _ops(lw, "QUAKE")
    assert (preset["pattern"], preset["amplitude"], preset["frames"]) == (0, 200 * 2048, 3)
    assert (preset["cycles"], preset["decay"], preset["step"], preset["unit"]) == (12, 30, 16, motion.px(1))
    assert (explicit["pattern"], explicit["amplitude"], explicit["frames"], explicit["cycles"]) == (3, 20 * 2048, 1, 10)
    assert all(w["target"] == g.Target.SCREEN for w in _ops(lw, "WAIT_FX"))


def test_sway_per_ten_thousand() -> None:
    """0x23c / 0x23d: amplitude and speed per ten thousand as 16.16 (muldiv), 4 ms ticks, the ramp."""
    lw = lower_one(Asm().call(0x23C, 1, 200, 300, 12000, 0).call(0x23D, 0, 30, 1000, 10000, 2000))
    sprite, bust = _ops(lw, "SWAY")
    assert (sprite["obj"], sprite["period"], sprite["amplitude"], sprite["speed"]) == (1, 200, 1966, 78643)
    assert (bust["obj"], bust["amplitude"], bust["speed"], bust["tick"], bust["ramp"]) == (32, 6553, 65536, 4, 2000)


# ---- background pans and zooms (A-10, D3 (c)) ---------------------------------------------------------------


def test_pan_then_zoom_are_checked_xforms() -> None:
    """0x248: BG_FADE of its picture, XFORM at once to the start and over the duration to the end (the picture
    point at the canvas centre, scale one), TINT; 0x24c after it: XFORM to the rectangle's centre with unequal
    scales for a non-4:3 rectangle, linear centre, the scale curve reciprocal; both checked at every vblank."""
    lw = lower_one(
        Asm().call(0x248, "bg01", 0, 0, 0, 100, 0, 0, 0, 0, 1500, 1).call(0x24C, 240, 0, 160, 160, 1, 2, 0, 0, 500, 0)
    )
    start, end, zoom = _ops(lw, "XFORM")
    assert (start["x"], start["y"], start["time"]) == (motion.px(640), motion.px(480), 0)
    assert (end["x"], end["scale"], end["scale_y"], end["time"]) == (motion.px(740), motion.ONE, motion.ONE, 1500)
    assert (zoom["x"], zoom["y"]) == (motion.px(320), motion.px(80))
    assert (zoom["scale"], zoom["scale_y"]) == ((1280 << 16) // 160, (960 << 16) // 160)
    assert zoom["flags"] == g.XformFlags.SCALE_RECIPROCAL and zoom["curve_move"] == ir.CurveRef("bgi:curve:0")
    assert [t["level"] for t in _ops(lw, "TINT")] == [0, 2] and not lw.awaiting


def test_a_zoom_without_a_known_start_waits_and_the_check_bites() -> None:
    """A zoom whose layer the straight code has not set waits for the timeline (`layer-start`); the check fails a
    lerp in the scale itself where the reference eases the reciprocal (D3 (c))."""
    lw = lower_one(Asm().call(0x24C, 64, 48, 640, 480, 1, 0, 0, 0, 200, 1))
    assert [p.what for p in lw.awaiting] == ["layer-start"]
    a, b = motion.default_layer(1280, 960), motion.Layer(640 << 15, 480 << 15, motion.ONE * 8, motion.ONE * 8)
    ref = motion.layer_reference(a, b, "zoom", 0, 1000)
    assert motion.xform_fits(ref, 0, 0, True, 1000) and not motion.xform_fits(ref, 0, 0, False, 1000)


# ---- keyframed motion (A-11) --------------------------------------------------------------------------------------


def test_spline_and_two_point_path() -> None:
    """A-11 section 3.3: the natural spline passes through every knot and is linear on two points."""
    ys = [0, 100 << 16, -50 << 16, 20 << 16]
    assert [paths.spline(ys, float(i)) for i in range(3)] == ys[:3]  # the last point: the path gives it exactly
    assert paths.spline([0, 10 << 16], 0.25) == math.trunc(0.25 * (10 << 16))
    mid = paths.spline([0, 1 << 16, 0], 0.5)
    assert 0 < mid < 1 << 16


def _array(a: Asm, base: int, elements: list[tuple[int, int, int, int, int, int, list[tuple[int, int, int]]]]) -> Asm:
    for j, (k, ang, level, mc, rc, dur, pts) in enumerate(elements):
        at = j * 280
        words = [k, ang, level, mc, rc, dur] + [v for p in pts for v in (*p, 0)]
        for w, v in enumerate(words):
            a.line().t(LOCAL, base).push(at + 4 * w).t(ADD).push(v).t(STORE, 2)
    return a


def test_keyframes_loop_track() -> None:
    """0x30e: a looping track of the first pass from the sprite's state and one steady period; the loop keyframe
    and the last hold the same values; the period is the durations plus one frame per timed element; angle and
    opacity driven; only a looping array on a shown sprite is lowered."""
    a = Asm(frame=620)
    a.call(0x300, *_sprite(1, "fb01", 5))
    _array(a, 16, [(1, -2, 0, 0, 0, 1000, [(0, 0, 0)]), (1, 2, 128, 0, 0, 1000, [(0, 40, 0)])])
    a.line().push(1).t(LOCAL, 16).push(2).push(1).t(0x30E)
    lw = lower_one(a)
    (op,) = _ops(lw, "OBJ_TRACK")
    ref = op["track"]
    assert isinstance(ref, ir.AssetRef)
    tr = lw.tracks[ref.identity]
    period = 2000 + 2 * motion.VBLANK_MS
    assert tr.style == motion.LOOP and tr.props & g.TweenProps.ANGLE and tr.props & g.TweenProps.OPACITY
    loop, last = tr.keyframes[tr.loop], tr.keyframes[-1]
    assert (loop.time_ms, last.time_ms) == (round(period), 2 * round(period))
    assert (
        (loop.x, loop.y, loop.opacity, loop.angle)
        == (last.x, last.y, last.opacity, last.angle)
        == (
            motion.px(640),
            motion.px(480 + 40),
            128,
            200,
        )
    )
    assert (tr.keyframes[0].angle, tr.keyframes[0].opacity) == (0, 256)
    assert min(k.angle for k in tr.keyframes) == -200
    with pytest.raises(LowerError, match="not observed"):
        lower_one(Asm(frame=620).line().push(0).t(LOCAL, 16).push(1).push(1).t(0x30E))


# ---- particles, rain, draw style 7, engine priorities ----------------------------------------------------------


def test_particles_and_rain_from_their_configuration() -> None:
    """A-14: 0x3c7's amount as the birth interval of the procedure's table, the particle layer at engine priority
    7; the rain's colour (255 - transparency as alpha), drops per stage, a stage of 1000 / 62 ms and priority
    16 + n, its redraw every 50 ms (the engine frame driver's, OpenBGI docs/dev/particle_rain.md; ruling W3-R40); a
    start without its configuration, a light speed or a view angle the game never uses fail."""
    lw = lower_one(Asm().call(0x3C7, 0, 18).call(0x3C0, 1).call(0x3C1, 0))
    (p,) = _ops(lw, "PARTICLES")
    assert (p["interval"], p["speed"], p["key"], p["time"]) == (4, 0, 7, 1) and _ops(lw, "PARTICLES_OFF")
    assert p["picture"] == ir.AssetRef(LIGHT.key), "PARTICLES does not name the lights' picture (ruling LR-40)"
    twice = Resolver.build((*ENTRIES, replace(LIGHT, name="lu", key="src:pictures.arc/lu:00000000000000f2")), ())
    for res in (Resolver.build(tuple(x for x in ENTRIES if x != LIGHT), ()), twice):
        with pytest.raises(LowerError, match="pictures of 45x43 with alpha"):
            lower_one(Asm().call(0x3C7, 0, 18).call(0x3C0, 1), res=res)
    rain = Asm().call(0x3D2, 255, 255, 255, 200).call(0x3D4, 0).call(0x3D6, 10).call(0x3D8, 30).call(0x3D0, 1, 0, 0)
    rained = lower_one(rain.call(0x3D0, 0, 0, 500))
    (r,) = _ops(rained, "RAIN")[:1]
    assert (r["color"], r["amount"], r["stage"], r["redraw"], r["key"]) == (0x37FFFFFF, 10, 16, 50, 46)
    assert _ops(rained, "RAIN")[1]["redraw"] == 0  # a stop carries none
    # the procedures wait in the engine's layer fade of every start and stop (census 84ee5e219b1e0fa0:604,
    # :614, :761, :767): WAIT_FX on the layer after each (ruling W3-R34's end-state present)
    assert [w["target"] for w in _ops(lw, "WAIT_FX")] == [g.Target.PARTICLES] * 2
    assert [w["target"] for w in _ops(rained, "WAIT_FX")] == [g.Target.RAIN] * 2
    with pytest.raises(LowerError, match="no 0x3c7"):
        lower_one(Asm().call(0x3C0, 1))
    with pytest.raises(LowerError, match="view angle"):
        lower_one(Asm().call(0x3D2, 1, 2, 3, 4).call(0x3D4, 1).call(0x3D6, 1).call(0x3D8, 1).call(0x3D0, 1, 0, 0))


def test_hard_light_and_engine_priorities() -> None:
    """A-13: draw style 7 is blend hard_light; a sort key is the engine priority: 16 + a bust-shot's priority, 16
    + a sprite's after the game's remapping (32..59 to 32 more, 60 and above to 47 more)."""
    a = Asm().call(0x2C0, 0, "bs01", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 7, 3, 500, 1)
    a.call(0x300, *_sprite(2, "fb01", 33)).call(0x300, *_sprite(3, "fb01", 60))
    sets = _ops(lower_one(a), "OBJ_SET")
    assert sets[0]["blend"] == g.Blend.HARD_LIGHT and [s["key"] for s in sets] == [19, 81, 123]
    assert pr.sprite_priority(31) == 47 and not lower.PENDING


def test_a_layers_removal_holds_its_procedures_waits_itself_and_a_page_flip_holds_at_its_turn() -> None:
    """Ruling W3-R61: the removals of the filter (0x388) and the blur (0x348; the magnify's or diffusion's, 0x358, by
    the same rule) block in the engine's layer fade whatever their wait argument, which their procedure reads and drops,
    and wait their fixed 5 ms before and after it only inside their test that the layer exists (census
    84ee5e219b1e0fa0:541-549, :348-356): the op holds those waits as its `lead` and `tail` (none without
    time) and is its own wait (INV-SCR-11: the blocking command carries its op's own wait), so neither a PAUSE nor a
    WAIT_FX is emitted with it. W3-R34: the page flip (0x284 mode 6) holds its procedure's two fixed waits between its
    halves (20248512667d12f9:400, :407) as the zoom-through does (:378, :385), none without time (:391); a
    slide holds none."""
    lw = lower_one(Asm().call(0x388, 500, 0).call(0x388, 0, 1).call(0x348, 300, 1))
    offs = [(o.name, o["time"], o["lead"], o["tail"]) for o in lw.unit.ops() if o.name.endswith("_OFF")]
    ms = pr.BRACKET_WAIT_MS
    assert offs == [("FILTER_OFF", 500, ms, ms), ("FILTER_OFF", 0, 0, 0), ("BLUR_OFF", 300, ms, ms)]
    assert not _ops(lw, "WAIT_FX") and not _ops(lw, "PAUSE")
    moves = _ops(lower_one(Asm().call(0x284, "bg01", 6, 500).call(0x284, "bg01", 6, 0).call(0x284, "bg01", 0, 500)),
                 "COMMIT_MOVE")  # fmt: skip
    assert [(m["mode"], m["hold"]) for m in moves] == [(6, 2 * pr.BRACKET_WAIT_MS), (6, 0), (0, 0)]


def test_a_diffusion_fades_to_full_level_its_second_argument_the_sampling() -> None:
    """Analysis note A-4 section 3.2: 0x351 fades its level to 256 over its time; its second argument is the sampling
    switch (non-zero bilinear: the game passes 1 at every site), not a level (record 359's leaked pins, traced: every
    DIFFUSE was lowered to level 1 of 256, a warp too faint to see that drew none of the variants pass 9 preloaded);
    nearest sampling, which the game never uses, is refused."""
    (d,) = _ops(lower_one(Asm().call(0x351, 256, 1, 1500, 0)), "DIFFUSE")
    assert (d["level"], d["time"], d["strength"]) == (256, 1500, 256), "lower: a diffusion fades to full level"
    with pytest.raises(LowerError, match="sampling"):
        lower_one(Asm().call(0x351, 256, 0, 1500, 0))
