# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bgi-coverage.toml, analysis notes A-9, A-10, A-14, the game's own procedures as the
# census decompiles them (profiles/subahibi/procedures.py, cited as program:line; game behaviour, not GPL code).
"""Pass 1's shakes, quakes and sways (ruling W3-R11), background pans and zooms (A-10, D3 (c)), particles and
rain (A-14) - see `lower`.

- Shakes (0x230 scene, 0x232 window, 0x236 a bust-shot, 0x238 a sprite) become SHAKE with the game's segment
  waveform (`procedures` SHAKE_*): the segment length 257 - speed ticks (a CALC where the run computes the speed),
  the direction's base angle (negated for a negative strength) and spread, the depth flag and the projection
  distance for direction 6; an endless shake (no count, no damping) never waits, any other's WAIT_FX is clickable
  (`shake_waits`). Stops (0x233, 0x237) become SHAKE_STOP.
- Quakes (0x3f0, 0x3f1 with its presets) become the procedure's 50 ms wait, QUAKE (A-9 section 3.2: the peak in
  1/4096 units, floor(rate / frequency) steps per cycle, the 16 ms step) and WAIT_FX on the screen.
- Sways (0x23c, 0x23d) become SWAY: per ten thousand as 16.16, 4 ms ticks.
- The seed of a SHAKE or QUAKE is the low 32 bits of the FNV-1a 64 of its site key (formats.toml `[key.site]`
  packed, kind 0: site kinds of these ops are wave 5's, ruling W3-R3 N2): fixed per build.
- 0x248 pans the two-position background (A-10 section 3.2): XFORM at once to the start, then over the duration
  to the end, TINT likewise; 0x24c zooms the layered background (section 3.4): XFORM with both scales, the centre
  linear (curve 0), the scales reciprocal on the site's scale curve. Each is checked against the reference at
  every vblank (`motion.xform_fits`) from the layer the unit's straight code last set; a zoom whose start the
  straight code does not know waits for the timeline (`layer-start`).
- Particles (0x3c7 configures, 0x3c0 starts) and rain (0x3d2..0x3d8 configure, 0x3d0 starts or stops) take the
  configuration their unit's code set before them; a start without it fails the conversion."""

from __future__ import annotations

import struct

from ..common import fnv1a64, name_hash
from ..gen import ops as g
from ..ir import model as ir
from . import curves, motion
from .lower_emit import Emit, bust_obj, sort_key
from .profiles.subahibi import archives as rule
from .profiles.subahibi import procedures as pr
from .resolve import PICTURE

SHAKES = frozenset({0x230, 0x232, 0x236, 0x238})
SHAKE_REG = g.LIMITS["regs"] - 1  # the register a computed segment length is formed in, read by the next op
_SHAKE_TARGET = {0x230: int(g.Target.SCENE), 0x232: int(g.Target.WINDOW)}


def seed(e: Emit) -> int:
    """The low 32 bits of the FNV-1a 64 of the current command's site key (formats.toml `[key.site]`, kind 0)."""
    key = struct.pack("<Q8sIB3x", e.file_hash, bytes.fromhex(e.revision), e.c.offset, 0)
    return fnv1a64(key) & 0xFFFFFFFF


def _shake_args(e: Emit) -> tuple[int, int]:
    """(target, the 1-based position of the speed argument) of a shake command."""
    t = e.c.token
    if t == 0x236:
        return bust_obj(e.i(1)), 2
    if t == 0x238:
        return e.i(1), 2
    return _SHAKE_TARGET[t], 1


def shake_waits(e: Emit) -> bool:
    """Whether a shake command's procedure waits (sub_0526, 84ee5e219b1e0fa0:102-115): its wait argument set, and a
    count or a damping (an endless shake returns at once)."""
    _, k = _shake_args(e)
    return bool(e.i(k + 5)) and (e.i(k + 4) > 0 or e.i(k + 2) > 0)


def _shake(e: Emit) -> int:
    target, k = _shake_args(e)
    strength, damping, direction, count = e.i(k + 1), e.i(k + 2), e.i(k + 3), e.i(k + 4)
    if direction not in pr.SHAKE_DIRECTIONS or direction == 5 or (k == 1 and direction > 4):
        raise e.fail(f"shake direction {direction} (the game uses 0-4 and 6)")
    base, spread, depth, _plane = pr.SHAKE_DIRECTIONS[direction]
    speed = e.c.args[k - 1]
    if isinstance(speed, ir.Val):
        reg = ir.Val(g.ValKind.REG, SHAKE_REG)
        e.op("CALC", dst=reg, op_=int(g.Calc.SUB), a=ir.imm(pr.SHAKE_SEGMENT_TICKS), b=speed)
        segment: ir.Val = reg
    else:
        segment = ir.imm(pr.SHAKE_SEGMENT_TICKS - e.i(k))
    if depth and e.c.token != 0x236:
        raise e.fail("a depth shake on a sprite (not observed: a sprite's position may be unscaled)")
    e.op(
        "SHAKE",
        target=target,
        amplitude=abs(strength),
        segment=segment,
        tick=pr.SHAKE_TICK_MS,
        decay=damping,
        angle=motion.angle(base if strength >= 0 else -base),
        spread=motion.angle(spread),
        count=max(count, 0),
        unit=motion.px(1),
        distance=motion.D if depth else 0,
        seed=seed(e),
        flags=int(g.ShakeFlags.DEPTH) if depth else 0,
    )
    return target


def _shake_stop(e: Emit) -> int:
    if e.c.token == 0x233:
        target, settle = int(g.Target.WINDOW), e.ms(1)
    else:
        target, settle = bust_obj(e.i(1)), e.ms(2)
    e.op("SHAKE_STOP", target=target, settle=settle)
    return target


def _quake(e: Emit) -> int:
    if e.c.token == 0x3F1:
        d, s = e.i(1), e.i(2)
        amp, freq = pr.QUAKE_PRESET_AMPLITUDE[s], pr.QUAKE_PRESET_FREQUENCY[d]
        count, damping = pr.QUAKE_PRESET_COUNT[d], pr.QUAKE_PRESET_DAMPING[d]
    else:
        d, amp, freq, count, damping = e.i(1), e.i(2), e.i(3), e.i(4), e.i(5)
    frames = pr.QUAKE_RATE // freq
    if frames < 1 or count < 1:
        raise e.fail(f"a quake of {frames} frames per cycle and {count} cycles (the engine's quake needs both)")
    e.op("WAIT", time=pr.QUAKE_WAIT_MS, flags=0)
    e.op(
        "QUAKE",
        pattern=d,
        amplitude=amp * pr.QUAKE_AMPLITUDE_UNIT,
        frames=frames,
        cycles=count,
        decay=damping,
        step=pr.QUAKE_STEP_MS,
        unit=motion.px(1),
        seed=seed(e),
    )
    return int(g.Target.SCREEN)


def _per(v: int) -> int:
    return v * 0x10000 // pr.SWAY_PER  # muldiv(v, 0x10000, 10000), v >= 0


def _sway(e: Emit) -> None:
    obj = bust_obj(e.i(1)) if e.c.token == 0x23D else e.i(1)
    e.op(
        "SWAY",
        obj=obj,
        period=e.i(2),
        amplitude=_per(e.i(3)),
        speed=_per(e.i(4)),
        tick=pr.SWAY_TICK_MS,
        ramp=e.ms(5),
        unit=motion.px(1),
    )


def window_style(e: Emit) -> None:
    """0x158: a style change hides a shown window and hands the new layout over (`procedures` WINDOW_*, the op's
    operands, ruling W3-R16) and stops the window's shake at once (a99abe5292620a89:711-714, ruling W3-R11 Q-S);
    where the unit's straight code does not know the previous style the timeline's replay decides by path from the
    (style, window shake may run) pairs it met before the site: the stop where some path changes the style while a
    shake may run, none where some path keeps the style while one may run (BGI stops nothing then), and the site
    waits where both happen; where no path may have a shake running the stop follows BGI's rule (it stops nothing
    either way)."""
    style = e.i(1)
    change = e.window_style != style
    if e.window_style is None:
        before = e.style_before.get(e.c.offset) if e.style_before is not None else None
        if before is None:
            e.wait_for("SHAKE_STOP", "style-change-by-path")  # the static lowering: the replay has not run
        else:
            needed = any(s != style and shake for s, shake in before)  # a change while a window shake may run
            harmful = any(s == style and shake for s, shake in before)  # no change while one may run: BGI keeps it
            if needed and harmful:
                e.wait_for("SHAKE_STOP", "style-change-by-path")
            change = needed or (not harmful and any(s != style for s, _ in before))
    if change:
        e.op("SHAKE_STOP", target=int(g.Target.WINDOW), settle=0)
    e.op(
        "WINDOW_STYLE",
        style=style,
        fade=pr.window_fade_ms(pr.WINDOW_FADE_MS),
        lead=pr.WINDOW_HIDE_LEAD,
        tail=pr.WINDOW_HIDE_TAIL,
        hold=pr.WINDOW_STYLE_HOLD,
    )
    if e.window_style is None:
        e.window_shown = None  # a change hides the window, the same style keeps it: by path
    elif e.window_style != style:
        e.window_shown = False
    e.window_style = style


# ---- background pans and zooms -------------------------------------------------------------------------------


def _xform(e: Emit, layer: motion.Layer, t: int, curve: int, scale_curve: int, flags: int) -> None:
    e.op(
        "XFORM",
        target=int(g.Target.BACKGROUND),
        x=motion.px16(layer.cx),
        y=motion.px16(layer.cy),
        scale=layer.sx,
        scale_y=layer.sy,
        time=t,
        curve_move=curves.curve_ref(curve),
        curve_scale=curves.curve_ref(scale_curve),
        flags=flags,
    )


def _bg_pan(e: Emit) -> int:
    if e.i(9) != 0:
        raise e.fail(f"0x248 mode {e.i(9)} (the layered set-up; only mode 0 occurs)")
    name, t, curve = e.name(1), e.ms(10), e.i(8)
    if name is not None:
        e.op("BG_FADE", asset=e.asset(PICTURE, 1), time=0, curve=curves.curve_ref(0))
    a, b = motion.pan_layer(e.i(2), e.i(3)), motion.pan_layer(e.i(5), e.i(6))
    if t > 0:
        if not motion.xform_fits(motion.layer_reference(a, b, "pan", curve, t), curve, 0, False, t):
            raise e.fail("the pan's XFORM leaves the reference by more than the tolerance (D3 (c))")
        _xform(e, a, 0, 0, 0, 0)
    _xform(e, b, t, curve, 0, 0)
    e.op("TINT", target=int(g.Target.BACKGROUND), level=e.i(4), time=0, curve=curves.curve_ref(0))
    if e.i(7) != e.i(4):
        e.op("TINT", target=int(g.Target.BACKGROUND), level=e.i(7), time=t, curve=curves.curve_ref(0))
    e.layer = b
    return int(g.Target.BACKGROUND)


def _bg_zoom(e: Emit) -> int:
    x, y, w, h, smooth, t, scale_curve = e.i(1), e.i(2), e.i(3), e.i(4), e.i(5), e.ms(9), e.i(8)
    if smooth != 1 or w < 2 or h < 2:
        raise e.fail("a zoom without smoothing or onto a rectangle under two pixels (not observed)")
    b = motion.Layer(
        (x << 16) + (w << 15), (y << 16) + (h << 15), (motion.SCREEN_W << 16) // w, (motion.SCREEN_H << 16) // h
    )
    if e.layer is None:
        e.wait_for("XFORM", "layer-start")
    elif t > 0:
        ref = motion.layer_reference(e.layer, b, "zoom", scale_curve, t)
        if not motion.xform_fits(ref, 0, scale_curve, True, t):
            raise e.fail("the zoom's XFORM leaves the reference by more than the tolerance (D3 (c))")
    _xform(e, b, t, 0, scale_curve, int(g.XformFlags.SCALE_RECIPROCAL))
    e.op("TINT", target=int(g.Target.BACKGROUND), level=e.i(6), time=t, curve=curves.curve_ref(0))
    e.layer = b
    return int(g.Target.BACKGROUND)


# ---- particles and rain --------------------------------------------------------------------------------------


def _particles(e: Emit) -> int | None:
    if e.c.token == 0x3C7:
        if e.i(1) != 0 or not 0 <= e.i(2) < len(pr.PARTICLE_BIRTH_MS):
            raise e.fail("a light speed other than 0 or an amount outside 0..21 (the procedure's checks)")
        e.particles = (e.i(1), e.i(2))
        e.fold()
        return None
    if e.particles is None:
        raise e.fail("0x3c0 with no 0x3c7 before it in its unit (the configuration would come from another file)")
    speed, amount = e.particles
    e.op(
        "PARTICLES",
        kind=int(g.Particles.LIGHTS),
        interval=pr.PARTICLE_BIRTH_MS[amount],
        speed=speed,
        key=sort_key(pr.PARTICLE_PRIORITY),
        time=e.ms(1),
        picture=_light_picture(e),
    )
    return int(g.Target.PARTICLES)


def _light_picture(e: Emit) -> ir.AssetRef:
    """The lights' picture (analysis note A-18 section 3.5; ruling LR-40): the one picture with alpha of the profile's
    size in the system pictures' archive; another count fails."""
    w, h = pr.LIGHT_PICTURE_PX
    got = [
        x
        for x in e.resolver.by_key.values()
        if name_hash(x.archive) == rule.SYSTEM_PICTURES and (x.width, x.height) == (w, h) and x.bpp != 24
    ]
    if len(got) != 1:
        raise e.fail(f"{len(got)} pictures of {w}x{h} with alpha in the system pictures' archive: the lights' is one")
    return ir.AssetRef(got[0].key)


def _particles_off(e: Emit) -> int:
    e.op("PARTICLES_OFF", time=e.ms(1), flags=0)
    return int(g.Target.PARTICLES)


def _rain(e: Emit) -> int:
    if not e.i(1):
        e.op("RAIN", on=0, mask=None, color=0, amount=0, stage=0, redraw=0, key=0, time=e.ms(3), flags=0)
        return int(g.Target.RAIN)
    need = (0x3D2, 0x3D4, 0x3D6, 0x3D8)
    if any(t not in e.rain for t in need):
        raise e.fail("0x3d0 without its unit's 0x3d2, 0x3d4, 0x3d6 and 0x3d8 before it")
    (r, gg, b, transparency), (view,), (per_stage,), (prio,) = (e.rain[t] for t in need)
    if view != 0:
        raise e.fail(f"a rain view angle {view} (only 0 occurs; RAIN carries no angle)")
    mask = e.name(2)
    e.op(
        "RAIN",
        on=1,
        mask=e.asset(PICTURE, 2) if mask else None,
        color=(255 - transparency) << 24 | r << 16 | gg << 8 | b,
        amount=per_stage,
        stage=pr.RAIN_STAGE_MS,
        redraw=pr.RAIN_REDRAW_MS,
        key=sort_key(pr.OBJECT_PRIORITY_BASE + prio),
        time=e.ms(3),
        flags=0,
    )
    return int(g.Target.RAIN)


LOWER = {
    0x230: _shake,
    0x232: _shake,
    0x236: _shake,
    0x238: _shake,
    0x233: _shake_stop,
    0x237: _shake_stop,
    0x3F0: _quake,
    0x3F1: _quake,
    0x23C: _sway,
    0x23D: _sway,
    0x248: _bg_pan,
    0x24C: _bg_zoom,
    0x3C0: _particles,
    0x3C7: _particles,
    0x3C1: _particles_off,
    0x3D0: _rain,
}
