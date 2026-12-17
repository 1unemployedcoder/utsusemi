# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bgi-coverage.toml, the judgements, analysis note A-8, observed, no code.
"""Pass 1's other commands (see `lower`): text, voice and sound, movie, full-screen transitions and background
layers, shakes and sways, filters and effects, system, flow and flags."""

from __future__ import annotations

import json
from functools import cache

from ..common import key_hash
from ..gen import ops as g
from ..gen import params
from ..gen import vram as gv
from ..ir import model as ir
from ..ir.placement import BAND
from . import curves, motion, slots
from .lower_emit import COV, FULL, Emit, LowerError, sort_key
from .profiles.subahibi import procedures, steam
from .resolve import MUSIC, PICTURE, SE, VOICE, Resolver, derived
from .specialize import Array

# ---- the commands --------------------------------------------------------------------------------------------------


def _msg(e: Emit) -> None:
    """0x140: the message, with the command's line-end argument (the displayed text's continuation mark can drop it:
    the layout pass decides, ruling W3-R32)."""
    speaker = e.c.args[1]
    tid = e.text("msg", e.s(1), speaker if isinstance(speaker, str) else "")
    del tid  # the text pass attaches it; layout inserts the PAGE that shows it
    flags = (
        (g.MsgFlags.INSTANT if e.i(3) else 0)
        | (g.MsgFlags.WAIT if e.i(4) else 0)
        | (g.MsgFlags.LINE_END if e.i(5) else 0)
    )
    e.op("MSG", reveal_end=ir.imm(0), voice=e.voice, auto_bytes=0, flags=int(flags), pages=1)
    e.voice = None


def _backlog(e: Emit) -> None:
    speaker = e.c.args[0]
    e.op("BACKLOG_ADD", page=e.text("backlog", e.s(2), speaker if isinstance(speaker, str) else ""))


def _window(e: Emit) -> None:
    """0x151 hides the window over the procedure's 150 ms, 0x153 over its argument, 0x152 shows it over its argument
    (`procedures` WINDOW_*: the op acts only on a state change and waits for its own frames, ruling W3-R16)."""
    if e.c.token == 0x152:
        window_show(e, e.ms(1), always=True)
    else:
        window_hide(e, procedures.WINDOW_FADE_MS if e.c.token == 0x151 else e.ms(1), always=True)


def _window_bar(e: Emit) -> None:
    """0x15e: the PC window's button bar, which the PSP's window does not have: WINDOW_BAR keeps only the procedure's
    time (`procedures` WINDOW_BAR_*, ruling W3-R17); the op itself acts only on a change of the bar bit."""
    on = int(e.i(1) != 0)
    e.op(
        "WINDOW_BAR",
        on=on,
        fade=procedures.WINDOW_BAR_FADE_MS,
        lead=procedures.WINDOW_BAR_LEAD_MS,
        tail=procedures.WINDOW_BAR_TAIL_MS,
    )


def window_show(
    e: Emit, fade: int = procedures.WINDOW_FADE_MS, always: bool = False, tail: int = procedures.WINDOW_SHOW_TAIL
) -> ir.Op | None:
    """The window shown as the original's show procedure does it (W3-R16); a procedure's own show is not emitted
    where the unit's straight code knows the window shown (the op would do nothing on every path)."""
    o = None
    if always or e.window_shown is not True:
        o = e.op(
            "WINDOW_SHOW",
            fade=procedures.window_fade_ms(fade),
            lead=procedures.WINDOW_SHOW_LEAD,
            tail=tail,
            unfade=procedures.WINDOW_UNFADE_MS,
            unfade_lead=procedures.WINDOW_UNFADE_LEAD_MS,
            unfade_tail=procedures.WINDOW_UNFADE_TAIL_MS,
        )
    e.window_shown = True
    return o


def window_hide(e: Emit, fade: int = procedures.WINDOW_FADE_MS, always: bool = False) -> ir.Op | None:
    """The window hidden as the original's hide procedure does it (W3-R16); a procedure's own hide is not emitted
    where the unit's straight code knows the window hidden."""
    o = None
    if always or e.window_shown is not False:
        fade = procedures.window_fade_ms(fade)
        o = e.op("WINDOW_HIDE", fade=fade, lead=procedures.WINDOW_HIDE_LEAD, tail=procedures.WINDOW_HIDE_TAIL)
    e.window_shown = False
    return o


def _voice(e: Emit) -> None:
    if e.c.token == 0x1A5:
        ch, asset, vol = 0, e.asset(VOICE, 1), FULL
    else:
        ch, asset, vol = e.i(1), e.asset(VOICE, 2), e.i(3) * 2
    if key_hash(asset.identity) in steam.BROKEN_VOICES:  # a voice its copy cannot give: the line stays silent
        return
    e.op("VOICE_PLAY", ch=ch, asset=asset, volume=vol, character=e.resolver.character(asset))
    e.voice = asset


def _se(e: Emit) -> None:
    if e.c.token == 0x1A0:
        e.op(
            "SE_PLAY",
            ch=e.i(1),
            asset=e.asset(SE, 2),
            volume=e.i(3) * 2,
            pan=(e.i(4) - 64) * 4,
            flags=int(g.SeFlags.SILENT_IN_SKIP),
        )
    else:
        e.op("SE_PLAY", ch=0, asset=e.asset(SE, 1), volume=e.i(2) * 2, pan=0, flags=0)


_MUS_BASE = {
    0x180: 0,
    0x184: 0,
    0x185: 0,
    0x186: 0,
    0x190: 4,
    0x194: 4,
    0x195: 4,
    0x196: 4,
    0x198: 8,
    0x19C: 8,
    0x19D: 8,
    0x19E: 8,
}


def _mus_play(e: Emit) -> None:
    e.op("MUS_PLAY", ch=_MUS_BASE[e.c.token] + e.i(1), asset=e.asset(MUSIC, 2), volume=e.i(3) * 2, fade=e.ms(4))


def _mus_stop(e: Emit) -> None:
    ch = _MUS_BASE[e.c.token] + e.i(1)
    if e.c.token in (0x184, 0x194, 0x19C):
        e.op("MUS_STOP", ch=ch, fade=COV[e.c.token].fade_ms or 0, flags=0, hold=0)
    elif e.i(3):
        e.op("MUS_STOP", ch=ch, fade=e.ms(2), flags=int(g.StopFlags.WAIT), hold=0)
    else:  # the hand-off to the music monitor (procedures.MUSIC_STOP_HANDOFF, ruling W3-R24)
        e.op("MUS_STOP", ch=ch, fade=e.ms(2), flags=0, hold=procedures.MUSIC_STOP_HANDOFF)


def _mus_volume(e: Emit) -> None:
    e.op("MUS_VOLUME", ch=_MUS_BASE[e.c.token] + e.i(1), volume=e.i(2) * 2, time=e.ms(3))


def _movie(e: Emit) -> None:
    skip = {0: g.MovieSkip.NEVER, 1: g.MovieSkip.ALWAYS, 2: g.MovieSkip.IF_SEEN}.get(e.i(2))
    if skip is None:
        raise e.fail(f"movie skip mode {e.i(2)}")
    lead, tail = procedures.MOVIE_LEAD_MS, procedures.MOVIE_TAIL_MS
    e.op("MOVIE", asset=e.resolver.movie(e.s(1), e.where()), skip=int(skip), lead=lead, tail=tail)


def _batch(e: Emit, commit: ir.Op) -> None:
    e.items.remove(commit)
    e.items.append(ir.Batch(commit))


def _bg_set(e: Emit, n: int) -> ir.AssetRef:
    """A new background, staged or at once: its layer is the picture centred, unscaled (e015f21ba7b8b23e:23-38
    sub_012b; 20248512667d12f9:446-467), which a later zoom starts from."""
    asset = e.asset(PICTURE, n)
    e.layer = motion.default_layer(*e.resolver.size(asset))
    return asset


def _bg_change(e: Emit, n: int) -> None:
    e.op("BG_SET", asset=_bg_set(e, n))


def _mask(e: Emit, n: int) -> ir.AssetRef:
    """A rule mask as the transition takes it: the mask picture itself. The game's procedures hand the engine the
    inverted picture (0x281 and 0x289 through the full-screen transition, 20248512667d12f9:537 sub_1f80 and :565
    sub_2109, which inverts it, :265-268 sub_0dc7; 0x241 through e015f21ba7b8b23e:124 sub_0699 to sub_01f2, :63-66), and
    analysis note A-17 section 5.2 writes the ramp in the picture's own byte m with that inversion folded in (dark
    values change first), which is the byte the runtime's ramp palette reads (ruling LR-67: an inverted asset reversed
    every reveal)."""
    return e.asset(PICTURE, n)


def _soft(e: Emit, mode: int) -> int:
    if mode != 0:
        raise e.fail(f"masking mode {mode}: only 0 occurs (spec/bgi-coverage.toml 0x281)")
    return 0


def _clear(e: Emit) -> dict[str, int]:
    """A full-screen transition's clear (ruling W3-R20): the objects below the engine priority it frees (the game
    has no scrolling background, which would free them all) and the sprite slots whose animation it hands the
    animation manager first (`procedures.ANIMATION_SWEEP`, ruling W3-R34), its fixed wait before its tween none
    until `lower._brackets` gives it (`procedures.TRANSITION_LEADS`); where the transition keeps the staged changes
    (0x288, 0x289), a set-up pending there fails the conversion."""
    if e.c.token in slots.BLACK and "setup-pending" in e.applied():
        e.wait_for("COMMIT_FADE" if e.c.token == 0x288 else "COMMIT_RULE", "setup-at-black")
    return {"clear_below": sort_key(procedures.CLEAR_BELOW_PRIORITY), "frees": procedures.ANIMATION_SWEEP, "lead": 0}


def _t280(e: Emit) -> None:
    _bg_change(e, 1)
    _batch(e, e.op("COMMIT_FADE", time=e.ms(2), curve=curves.curve_ref(0), **_clear(e)))


def _t281(e: Emit) -> None:
    _bg_change(e, 1)
    _batch(
        e,
        e.op(
            "COMMIT_RULE",
            mask=_mask(e, 2),
            time=e.ms(5),
            curve=curves.curve_ref(e.i(4)),
            soft=_soft(e, e.i(3)),
            **_clear(e),
        ),
    )


def _t284(e: Emit) -> None:
    _bg_change(e, 1)
    mode = e.i(2)
    if mode not in g.ENUMS["move"]:
        raise e.fail(f"moving transition mode {mode} is not one the game uses (enums.move)")
    # the two-half moves: each half's closing and opening fixed wait, held at the turn (zoom-through 20248512667d12f9:
    # 378, :385; page flip :400, :407), none without time (:369, :391)
    hold = 2 * procedures.BRACKET_WAIT_MS if mode in (g.Move.ZOOM_THROUGH, g.Move.PAGE_FLIP) and e.ms(3) > 0 else 0
    if mode == g.Move.ZOOM_THROUGH:
        curve, scale = curves.curve_ref(procedures.ZOOM_THROUGH_CURVE), procedures.ZOOM_THROUGH_TURN_SCALE
    else:
        curve, scale = curves.curve_ref(0), 0
    _batch(e, e.op("COMMIT_MOVE", mode=mode, time=e.ms(3), curve=curve, scale=scale, hold=hold, **_clear(e)))


def _t288(e: Emit) -> None:
    e.layer = None  # the transition procedure re-sets the background state (20248512667d12f9:446-467): by path
    _batch(e, e.op("COMMIT_FADE", time=e.ms(1), curve=curves.curve_ref(0), **_clear(e)))


def _t289(e: Emit) -> None:
    e.layer = None
    _batch(
        e,
        e.op(
            "COMMIT_RULE",
            mask=_mask(e, 1),
            time=e.ms(4),
            curve=curves.curve_ref(e.i(3)),
            soft=_soft(e, e.i(2)),
            **_clear(e),
        ),
    )


def _bg_fade(e: Emit) -> int:
    e.op("BG_FADE", asset=_bg_set(e, 1), time=e.ms(2), curve=curves.curve_ref(0))
    return int(g.Target.BACKGROUND)


def _bg_rule(e: Emit) -> int:
    e.op(
        "BG_RULE",
        asset=_bg_set(e, 1),
        mask=_mask(e, 2),
        time=e.ms(4),
        curve=curves.curve_ref(0),
        soft=_soft(e, e.i(3)),
    )
    return int(g.Target.BACKGROUND)


def _bg_seq(e: Emit) -> int:
    if e.i(2) != 1 or e.c.args[2] != 0:
        raise e.fail("a frame sequence other than a BF_Movie without a mask (spec/bgi-coverage.toml 0x242)")
    e.layer = None  # a frame sequence: its layer is not one a zoom starts from (not observed)
    time = e.ms(5)  # the sequence starts before the procedure's fixed wait before its fade (ruling W3-R60)
    lead = procedures.BRACKET_WAIT_MS if time > 0 else 0
    e.op("BG_SEQ", asset=derived("frames", "", e.asset(PICTURE, 1)), time=time, lead=lead)
    return int(g.Target.BACKGROUND)


# ---- filters, effects ------------------------------------------------------------------------------------


def _rgba(r: int, gg: int, b: int, a: int = 255) -> int:
    return a << 24 | r << 16 | gg << 8 | b


_PRESETS = {
    0x390: (g.Filter.BLEND, 0, 0, 0),
    0x391: (g.Filter.BLEND, 255, 255, 255),
    0x392: (g.Filter.ADD, 255, 255, 255),
    0x393: (g.Filter.LUMA, 255, 255, 255),
    0x394: (g.Filter.NEGATIVE, 255, 255, 255),
}


def _filter(e: Emit) -> int:
    if e.c.token == 0x380:
        e.op(
            "FILTER",
            kind=e.i(1),
            color=_rgba(e.i(2), e.i(3), e.i(4)),
            strength=e.i(5),
            time=e.ms(7),
            curve=curves.curve_ref(e.i(6)),
        )
    else:
        k, r, gg, b = _PRESETS[e.c.token]
        e.op("FILTER", kind=int(k), color=_rgba(r, gg, b), strength=FULL, time=e.ms(1), curve=curves.curve_ref(0))
    return int(g.Target.FILTER)


def _off(e: Emit, name: str) -> None:
    """An effect layer's removal (0x348, 0x358, 0x388): its op holds the procedure's fixed waits around its fade, only
    on a shown layer (`procedures`, the removals' note; ruling W3-R61), and is its own wait."""
    time = e.ms(1)
    ms = procedures.BRACKET_WAIT_MS if time > 0 else 0
    e.op(name, time=time, lead=ms, tail=ms)


def _filter_off(e: Emit) -> None:
    _off(e, "FILTER_OFF")


def _blur(e: Emit) -> int:
    level = e.i(1)
    if not 0 <= level <= params.CONVERTER_BGI_PARAMS_BLUR_STRENGTH_MAX:
        raise e.fail(f"blur strength {level} outside 0..converter.bgi.params.blur_strength_max")
    # the runtime tweens the half-width (analysis note A-3); the factor is the width's own until pass 10 chooses one
    e.op("BLUR", level=level, time=e.ms(2), factor_shift=0)
    return int(g.Target.BLUR)


def _blur_off(e: Emit) -> None:
    _off(e, "BLUR_OFF")


def _magnify(e: Emit) -> int:
    e.op(
        "MAGNIFY",
        x=motion.px(e.i(1)),
        y=motion.px(e.i(2)),
        w=motion.px(e.i(3)),
        h=motion.px(e.i(4)),
        level=e.i(5),
        time=e.ms(6),
    )
    e.effect = "magnify"
    return int(g.Target.MAGNIFY)


def _diffuse(e: Emit) -> int:
    """DIFFUSE: the step is the strength's rank among the unit's distinct strengths (ADR-0013: one variant per picture
    and distinct strength; ruling W4-R14: the maps are seeded per unit and strength, so the unit's sites share them),
    the strength itself beside it; pass 8 sets `warp` where the site takes option B (ruling W4-R19). The level fades to
    full over the time (analysis note A-4 section 3.2): the second argument is the sampling switch, bilinear where
    non-zero as the game always passes it; nearest sampling is refused (no site uses it)."""
    if e.i(2) == 0:
        raise e.fail("0x351 with nearest sampling (its second argument 0), which the game never uses (A-4 section 3.2)")
    e.op("DIFFUSE", step=e.diffuse_steps.index(e.i(1)), level=FULL, time=e.ms(3), strength=e.i(1), flags=0)
    e.effect = "diffusion"
    return int(g.Target.DIFFUSION)


def _effect_off(e: Emit) -> None:
    if e.effect is None:
        raise e.fail("0x358 with neither a magnify nor a diffusion before it on this path")
    _off(e, "MAGNIFY_OFF" if e.effect == "magnify" else "DIFFUSE_OFF")


# ---- system, flow, flags --------------------------------------------------------------------------------------------

_SET_KIND = {0x0E0: g.ValKind.LWORK, 0x0E2: g.ValKind.GWORK, 0x0E4: g.ValKind.LFLAG, 0x0E6: g.ValKind.GFLAG}
_MODE = {
    0x114: g.Mode.TIMER_CLICKABLE,
    0x120: g.Mode.PLAYER_CONTROL,
    0x121: g.Mode.SKIP_ALLOWED,
    0x122: g.Mode.LOAD_ALLOWED,
    0x123: g.Mode.SAVE_ALLOWED,
    0x124: g.Mode.FORCE_EFFECTS,
    0x144: g.Mode.BACKLOG_OFF,
    0x16C: g.Mode.CHOICE_FADES_WINDOW,
}


def _set(e: Emit) -> None:
    dst = ir.Val(_SET_KIND[e.c.token], e.i(1))
    e.op("SET", dst=dst, src=e.v(2))


def _mode(e: Emit) -> None:
    """A mode bit (0x16c: whether choices fade the window, which the original tests for truth, 8841e50a96ff1b7a:427)."""
    hold = procedures.MODE_HANDOFF if e.c.token in procedures.MODE_HANDOFF_ON_CHANGE else 0
    value = int(e.i(1) != 0) if e.c.token == 0x16C else e.i(1)
    e.op("MODE", mode=int(_MODE[e.c.token]), value=value, hold=hold)


def _call(e: Emit) -> None:
    e.op("CALL", unit=ir.UnitRef(e.s(1).lower()), mode=int(g.CallMode.PUSH))  # its mode once lowered (`ir.calls.mark`)
    e.window_shown = None  # the callee may show or hide the window


def _result(e: Emit, name: str) -> ir.Val:
    r = e.c.result
    if r is None:
        raise e.fail(f"{name}'s result is used nowhere the lowering keeps it")
    return r


def _rand(e: Emit) -> None:
    e.op("RAND", dst=_result(e, "random"), n=e.v(1))


def _clock(e: Emit) -> None:
    e.op("CLOCK", dst=_result(e, "clock"))


def _wait(e: Emit) -> None:
    e.op("WAIT", time=e.ms(1), flags=int(g.WaitFlags.CLICKABLE))


def _wait_until(e: Emit) -> None:
    r = e.c.result
    if r is None:
        r = ir.Val(g.ValKind.REG, 0)
    e.op("WAIT_UNTIL", time=e.ms(1), dst=r)


def _save_info(e: Emit) -> None:
    t = e.c.token
    if t == 0x11B:
        e.op("SAVE_INFO", kind=int(g.SaveInfo.DATE), value=e.i(1) << 8 | e.i(2))
    else:
        kind = "scene_name" if t == 0x118 else "comment"
        e.text(kind, e.s(1))
        e.op("SAVE_INFO", kind=int(g.SaveInfo.SCENE_NAME if t == 0x118 else g.SaveInfo.COMMENT), value=0)


def _text_speed(e: Emit) -> None:
    if e.c.token == 0x145:
        e.op("TEXT_SPEED", override=e.i(1), speed=e.i(2), auto_wait=0xFFFFFFFF)
    else:
        e.op("TEXT_SPEED", override=e.i(1), speed=e.i(2), auto_wait=e.i(3))


@cache
def _en_choice_pictures() -> frozenset[tuple[str, int, int]]:
    """The choices' options whose EN picture the EN copy holds (profile ui.json `choices`, `en_own`): (file hash,
    source offset, option)."""
    from .profile import PROFILE_DIR

    doc = json.loads((PROFILE_DIR / "ui.json").read_text(encoding="ascii"))
    return frozenset(
        (str(c["file"]), int(c["off"]), int(c["opt"])) for c in doc["choices"] if c.get("en_picture") == "en_own"
    )


@cache
def _plate_options() -> frozenset[tuple[str, int, int]]:
    """The choices' options the profile lists with no EN picture, to be shown on our plate in the copy's look (ui.json
    `choices`, `en_missing`: KoHD's; ruling LR-286 (d)): (file hash, source offset, option)."""
    from .profile import PROFILE_DIR

    doc = json.loads((PROFILE_DIR / "ui.json").read_text(encoding="ascii"))
    return frozenset(
        (str(c["file"]), int(c["off"]), int(c["opt"])) for c in doc["choices"] if c.get("en_picture") == "en_missing"
    )


PLATE_SIBLINGS = 24  # the EN option pictures a plate is the median of: the profile's first, in its order


def _plate_siblings(resolver: Resolver) -> tuple[ir.AssetRef, ...]:
    """The option pictures (their JP source keys, the EN copy's of each name drawn) whose common plate ours lie on: the
    first PLATE_SIBLINGS options the profile lists with an EN picture (ui.json `choices`, `en_own`, by their JP key's
    hash)."""
    from .profile import PROFILE_DIR

    doc = json.loads((PROFILE_DIR / "ui.json").read_text(encoding="ascii"))
    out: list[ir.AssetRef] = []
    for c in doc["choices"]:
        if c.get("en_picture") == "en_own" and len(out) < PLATE_SIBLINGS:
            ref = resolver.by_hash(int(str(c["jp_key"]), 16))
            if ref is None:
                raise LowerError(f"an option picture the profile lists ({c['jp_key']}) is no source the copy holds")
            out.append(ref)
    return tuple(out)


def choice_place(x: int, y: int) -> int:
    """An option picture's place on the screen (CHOICE_PICTURE place, `screen_place`): its place in the copy's screen
    at the game's scale, 3/8 (the canvas), in the screen's centred band of the canvas's rows (the menus' relay, ruling
    LR-261); a place in the rows the band cuts is above or below the screen until the middle moves the choice's options
    together into it, or keeps it there for a choice the owner had cropped (`cli.placement.choice_places`, ui.md
    section 3)."""
    sx = x * 3 // 8
    sy = y * 3 // 8 - BAND  # the centred band: the menus' backgrounds' crop (ruling LR-261)
    if not (0 <= sx < gv.SCREEN[0] and -BAND <= sy < gv.SCREEN[1] + BAND):
        raise LowerError(f"an option picture's place ({x}, {y}) leaves the canvas at the game's scale")
    return screen_place(sx, sy)


def screen_place(x: int, y: int) -> int:
    """CHOICE_PICTURE's place operand of a top-left (x, y) on the screen, px: x in the low half-word, y in the high,
    each signed (spec/bytecode.toml)."""
    return (x & 0xFFFF) | (y & 0xFFFF) << 16


def place_of(place: int) -> tuple[int, int]:
    """`screen_place`'s inverse: the top-left (x, y) a CHOICE_PICTURE place operand holds."""
    x, y = place & 0xFFFF, place >> 16 & 0xFFFF
    return x - (x & 0x8000) * 2, y - (y & 0x8000) * 2


def _choice(e: Emit) -> None:
    n, arr = e.i(1), e.c.args[1]
    if not isinstance(arr, Array):
        raise e.fail("the option array is not a local array")
    options = []
    pictures = []
    en = _en_choice_pictures()
    plates = _plate_options()
    for k in range(n):
        label = arr.at(16 * k + 12)
        if not isinstance(label, str):
            raise e.fail(f"option {k} has no label")
        options.append(e.text("option", label, k=k))
        site = (f"{e.file_hash:016x}", e.c.offset, k)
        if site in en or site in plates:
            cells = dict(arr.cells)
            name, x, y = cells.get(16 * k), cells.get(16 * k + 4), cells.get(16 * k + 8)
            if not (isinstance(name, str) and isinstance(x, int) and isinstance(y, int)):
                raise e.fail(f"option {k}'s picture has no name or place")
            if site in en:  # the EN copy's picture of the option (the owner's decision of 2026-12-12, ruling LR-261)
                pic = derived("choice", "en", e.resolver.asset(PICTURE, name, e.where()))
            else:  # none: our label on the plate the EN pictures share (ruling LR-286 (d))
                pic = derived("choiceplate", label.encode("utf-8").hex(), *_plate_siblings(e.resolver))
            pictures.append((k, pic, choice_place(x, y)))
    e.op(
        "CHOICE",
        dst=_result(e, "the choice"),
        open_yields=procedures.CHOICE_OPEN_YIELDS,
        fade=procedures.CHOICE_FADE_MS,
        lead=procedures.CHOICE_FADE_LEAD_MS,
        tail=procedures.CHOICE_FADE_TAIL_MS,
        show_fade=procedures.window_fade_ms(procedures.WINDOW_FADE_MS),
        show_lead=procedures.WINDOW_SHOW_LEAD,
        show_tail=procedures.WINDOW_SHOW_TAIL,
        options_fade=procedures.CHOICE_OPTIONS_FADE_MS,
        options_lead=procedures.CHOICE_OPTIONS_LEAD_MS,
        options_tail=procedures.CHOICE_OPTIONS_TAIL_MS,
        close_hold=procedures.CHOICE_CLOSE_HOLD_MS,
        close_tail=procedures.CHOICE_CLOSE_TAIL,
        count=n,
        options=tuple(options),
    )
    for k, pic, place in pictures:  # read by the CHOICE as it opens (play_choice.c), nothing of their own
        e.op("CHOICE_PICTURE", option=k, picture=pic, place=place)
    e.window_shown = None  # the choice procedure's own window handling (8841e50a96ff1b7a) is not followed past it


CHAPTER_MENU = derived("menu", "chapter-select")  # its definition: lower.menus (judgement 0x169)


def _menu(e: Emit) -> None:
    """The chapter menu with its own music around it (`procedures.CHAPTER_MENU_MUSIC`, ruling LR-52): MUS_PLAY on BGM
    channel 0 at full level at once, MENU, MUS_STOP of that channel with the procedure's fade and no hold (the fade is
    not handed to a monitor thread); none when the copy lacks the file."""
    music = e.resolver.by_hash(procedures.CHAPTER_MENU_MUSIC)
    if music is not None:
        e.op("MUS_PLAY", ch=_MUS_BASE[0x180], asset=music, volume=FULL, fade=0)
    e.op("MENU", menu=CHAPTER_MENU, dst=_result(e, "the menu"))
    if music is not None:
        stop = procedures.CHAPTER_MENU_MUSIC_FADE_MS
        e.op("MUS_STOP", ch=_MUS_BASE[0x180], fade=stop, flags=0, hold=0)
