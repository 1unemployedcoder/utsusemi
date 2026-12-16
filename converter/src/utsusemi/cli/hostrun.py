# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (pictures, tones and text built here from numbers, the pinned OFL faces).
"""T-HOSTRUN's scenarios (docs/design/testing.md), shared by its test (converter/tests/test_play_hostrun.py) and the
app smoke (T-SMOKE, `appsmoke`): synthetic scenario units — the window and the timers, messages with their typing and
auto advance, voices, the scene's objects with their stops, frees, flipbooks and removal records, commits and
transitions, the effect layers and their held removals, shakes and the quake, the sounds, a choice, a menu, a wait for a
click, a movie and a call, a loop whose commands are read again (the seen reads), tail and terminal calls — with their
assets, and the trace `ir.timeline` predicts for each with the pacing the package's own headers give (`expected`):
every op's name, virtual start and end, which the runtime's must equal (INV-SCR-4)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np

from ..gen import formats as gf
from ..gen import ops as g
from ..gen import params
from ..ir import calls, replay
from ..ir import model as ir
from ..ir.clock import Pacing, first_offered, us
from ..ir.curves import CurveTable, sample
from ..ir.timeline import Timeline
from ..psp import bytecode as bc
from ..psp import mp3, records, texture
from ..psp import pack as pk
from . import synthpkg, timeline

REV = "0123456789abcdef"
VM_OPS = frozenset({"JUMP", "JUMP_IF", "SET", "CALC", "CALL", "RET", "END", "RAND", "CLOCK"})
EASE = "curve:ease"
LINEAR = "curve:linear"
LIN = ir.CurveRef(LINEAR)  # the linear curve: index 0, no table
SPEEDS = ((30000, 50000, 120000), (15000, 40000, 0), (60000, 20000, 90000), (0, 0, 0), (25000, 30000, 100000))
SPEED = params.RUNTIME_PLAY_PARAMS_TEXT_SPEED_DEFAULT  # the player's typing speed at first boot
AUTO = tuple(9000 * (8 - w) for w in range(gf.SCRIPT_HEADER_AUTO_TABLE_ENTRIES))  # us per byte per setting
WAIT = int(g.MsgFlags.WAIT)
LINE = int(g.MsgFlags.LINE_END)
PLATE = int(g.MsgFlags.PLATE)
STAGED = int(g.ObjFlags.STAGED)
POLLED = int(g.WaitFlags.POLLED)
HANDOFF = int(g.PauseFlags.HANDOFF)
RELEASE = int(g.PreloadFlags.RELEASE)
ONE = 1 << 16
SKIP_FRAMES = 2  # the packages' skip_frames_per_page
SPLIT = tuple(f"split/p{n}" for n in range(3))  # consecutive pages one message runs over (`pages`)


# ---- the assets --------------------------------------------------------------------------------------------------


def ident(name: str) -> str:
    return f"src:hostrun/{name}:{REV}"


def picture(name: str, cls: str, seed: int, frames: int = 1, frame_ms: int = 0, fps: int = 0) -> pk.Asset:
    shots = [synthpkg._picture(seed + k, 48, 32) for k in range(frames)]
    pic = texture.encode(texture.place(shots, Fraction(1)), frame_ms=frame_ms, seq_fps=fps)
    return pk.Asset(ident(name), cls, "picture", lambda ids: pic.blob())


def mask(name: str, seed: int) -> pk.Asset:
    """A grey mask (I8: render draws a mask, a rain's or a rule's, from its values; render.md section 3.3)."""
    y, x = np.mgrid[0:32, 0:48]
    grey = ((x * 5 + y * 3 + seed * 11) % 256).astype(np.uint8)
    pic = texture.encode(texture.place([grey], Fraction(1), mask=True))
    return pk.Asset(ident(name), "fx", "picture", lambda ids: pic.blob())


def tone(frames: int, hz: float, rate: int) -> list[int]:
    """A sine of `frames` sample frames at `rate`."""
    return [int(v) for v in np.round(np.sin(2 * np.pi * hz * np.arange(frames) / rate) * 6000)]


def clip(name: str, cls: str, frames: int, rate: int, hz: float) -> tuple[pk.Asset, Fraction]:
    """A tone clip of `frames` sample frames at `rate` (resampled to the package's rate when another) and its play
    length (ms) as the timeline paces a sound: its frames / rate, in general not a whole ms, which its header carries
    in whole us (`duration_us`, ruling LR-66)."""
    length = Fraction(frames * 1000, rate)
    c = records.clip(tone(frames, hz, rate), rate, duration_us=us(length))
    return pk.Asset(ident(name), cls, "clip", c.blob), length


def stream(name: str, cls: str, decoded: int, frames: int, hz: float) -> tuple[pk.Asset, Fraction]:
    """A tone stream at the package's rate whose decoded samples (`decoded`) fall short of its original's `frames`, as
    some of the game's sounds' do (ruling LR-66: the decoded length is not the length the timeline paces), and its
    play length (ms): the original's frames / rate, which its header carries in whole us."""
    length = Fraction(frames * 1000, synthpkg.RATE)
    pcm = np.array(tone(decoded, hz, synthpkg.RATE), dtype=np.int16)[:, None]
    blob = mp3.encode(pcm, synthpkg.RATE, duration_us=us(length)).blob()
    return pk.Asset(ident(name), cls, "stream", lambda ids: blob), length


def track(name: str, loop: bool) -> pk.Asset:
    keys = (
        records.Keyframe(0, 0, 0, ONE, 256, 0, LINEAR),
        records.Keyframe(300, 16 * 40, 16 * 8, ONE // 2, 128, 4500, EASE),
        records.Keyframe(520, 16 * 10, 16 * 4, ONE, 200, 0, LINEAR),
    )
    return pk.Asset(ident(name), "fx", "track", lambda ids: records.track(keys, 0x1F, 1 if loop else None, ids))


@dataclass(frozen=True)
class Scene:
    """A scenario: its units (the first the root) with their pages, the assets, the pacing's lengths, tracks,
    flipbooks and sequences by asset identity, and its menus (its lists and tables filled as the scenario is
    written)."""

    units: list[tuple[ir.Unit, tuple[bc.Page, ...]]]
    assets: list[pk.Asset] = field(default_factory=list)
    lengths: dict[str, Fraction] = field(default_factory=dict)
    tracks: dict[str, int | None] = field(default_factory=dict)
    flipbooks: dict[str, int] = field(default_factory=dict)
    sequences: dict[str, int] = field(default_factory=dict)
    menus: dict[str, replay.Menu] = field(default_factory=dict)


class Body:
    """A unit's body under construction: each op with a source offset of its own, each `CALL`'s mode its
    continuation's (`ir.calls.mark`)."""

    def __init__(self) -> None:
        self.items: list[ir.Item] = []
        self.src = 0x100

    def __call__(self, name: str, **operands: ir.Value) -> None:
        self.src += 4
        if name == "CALL":
            operands.setdefault("mode", calls.PUSH)  # marked in `unit`
        self.items.append(ir.op(name, self.src, **operands))

    def unit(self, name: str) -> ir.Unit:
        return calls.mark(ir.Unit(name, REV, (*self.items,)))


def _glyphs(text: str, y: int) -> tuple[bc.Glyph, ...]:
    return tuple(bc.Glyph("latin", "body", ord(c), 9 * i, y) for i, c in enumerate(text))


def pages() -> tuple[bc.Page, ...]:
    """The scenarios' pages: then a unit's consecutive ADV pages (ids `split/p<n>`, as the layout numbers a unit's
    pages) that one message over several pages runs on (ruling LR-87)."""
    plate = _glyphs("Ay", 0)
    return (
        bc.Page("p0", "adv", "en", _glyphs("Synthetic", 20), speaker=plate),
        bc.Page("p1", "adv", "en", _glyphs("Second-line", 20)),
        bc.Page("p2", "nvl", "en", _glyphs("Novel", 20)),
        bc.Page("c0", "choice", "en", _glyphs("Yes", 0)),
        bc.Page("c1", "choice", "en", _glyphs("No", 0)),
        bc.Page(SPLIT[0], "adv", "en", _glyphs("Split-message-first-page-long", 20)),
        bc.Page(SPLIT[1], "adv", "en", _glyphs("its-second-page-runs", 20)),
        bc.Page(SPLIT[2], "adv", "en", _glyphs("third-pg", 20)),
    )


def obj(n: int, asset: str, **kw: ir.Value) -> dict[str, ir.Value]:
    base: dict[str, ir.Value] = {
        "obj": n, "asset": ir.AssetRef(ident(asset)), "x": 16 * 100, "y": 16 * 50, "scale": ONE, "angle": 0,
        "origin_x": 0, "origin_y": 0, "opacity": 256, "key": 10 + n, "blend": 0, "fade": 0, "flags": 0, "stop": 0,
        "stop_new": 0, "free": 0, "start": 0,
    }  # fmt: skip
    base.update(kw)
    return base


def window(b: Body) -> None:
    b("WINDOW_SHOW", fade=60, lead=1, tail=1, unfade=40, unfade_lead=10, unfade_tail=10)


def text_scene() -> Scene:
    """The window, the timers and the messages: typing, voices, the auto advance, page breaks, a scene override."""
    s = Scene([])
    voice, length = clip("voice", "voice", 17_671, synthpkg.RATE, 330)  # 400.703 ms
    s.assets.append(voice)
    s.lengths[voice.identity] = length
    long_voice, length = clip("long-voice", "voice", 176_417, synthpkg.RATE, 290)  # 4 000.385 ms
    s.assets.append(long_voice)
    s.lengths[long_voice.identity] = length
    b = Body()
    b("MODE", mode=int(g.Mode.SKIP_ALLOWED), value=1, hold=2)
    b("WAIT", time=50, flags=0)
    b("PAUSE", yields=2, time=7, flags=HANDOFF)
    b("PAUSE", yields=1, time=0, flags=int(g.PauseFlags.GATED))
    b("WINDOW_BAR", on=0, fade=30, lead=5, tail=5)
    window(b)
    b("PAGE", page=ir.TextRef("p0"), select=ir.imm(0))
    b("VOICE_PLAY", ch=0, asset=ir.AssetRef(voice.identity), volume=256, character=0)
    b("MSG", pages=1, reveal_end=ir.imm(4), voice=ir.AssetRef(voice.identity), auto_bytes=12, flags=PLATE)
    b("MSG", pages=1, reveal_end=ir.imm(9), voice=None, auto_bytes=9, flags=WAIT | LINE)
    b("PAGE", page=ir.TextRef("p1"), select=ir.imm(0))
    b("TEXT_SPEED", override=1, speed=0, auto_wait=3)
    b("MSG", pages=1, reveal_end=ir.imm(11), voice=None, auto_bytes=11, flags=WAIT)
    b("TEXT_SPEED", override=0, speed=0, auto_wait=3)
    b("PAGE", page=ir.TextRef("p1"), select=ir.imm(0))
    b("MSG", pages=1, reveal_end=ir.imm(5), voice=None, auto_bytes=5, flags=int(g.MsgFlags.INSTANT) | WAIT | LINE)
    split_messages(b, voice.identity, long_voice.identity)
    b("BACKLOG_ADD", page=ir.TextRef("p2"))
    b("VOICE_PLAY", ch=1, asset=ir.AssetRef(voice.identity), volume=200, character=0)
    b("VOICE_WAIT", ch=1, flags=0)
    b("TIMER_BASE", advance=0)
    b("WAIT_UNTIL", time=300, dst=ir.Val(g.ValKind.LWORK, 2))
    b("WINDOW_STYLE", style=int(g.Window.NVL), fade=20, lead=1, tail=1, hold=2)
    window(b)
    b("PAGE", page=ir.TextRef("p2"), select=ir.imm(0))
    b("MSG", pages=1, reveal_end=ir.imm(5), voice=None, auto_bytes=5, flags=WAIT | LINE)
    b("WINDOW_HIDE", fade=40, lead=1, tail=2)
    b("WINDOW_BAR", on=1, fade=30, lead=5, tail=5)
    b("END")
    s.units.append((b.unit("text"), pages()))
    return s


def split_messages(b: Body, voice: str, long_voice: str) -> None:
    """Messages our layout split over pages (ruling LR-87): one that goes on from the first page's text over three pages
    with a voice that ends during its typing, one over two pages with a voice that ends long after its typing (the last
    page's advance counts from the voice's end), one at a scene's slow speed (a glyph interval longer than the fade:
    typing polls that draw nothing) and auto-wait setting, and two without wait, one of them instant (their pages
    borrow a little of a distant auto wait, so each turn holds for its page's own text's delay: added time, ruling
    LR-98)."""
    b("PAGE", page=ir.TextRef(SPLIT[0]), select=ir.imm(0))
    b("VOICE_PLAY", ch=0, asset=ir.AssetRef(voice), volume=256, character=0)
    b("MSG", pages=1, reveal_end=ir.imm(5), voice=ir.AssetRef(voice), auto_bytes=5, flags=0)
    b("MSG", pages=3, reveal_end=ir.imm(6), voice=None, auto_bytes=56, flags=WAIT | LINE)
    b("PAGE", page=ir.TextRef(SPLIT[1]), select=ir.imm(0))
    b("VOICE_PLAY", ch=0, asset=ir.AssetRef(long_voice), volume=256, character=0)
    b("MSG", pages=2, reveal_end=ir.imm(8), voice=ir.AssetRef(long_voice), auto_bytes=28, flags=WAIT | LINE)
    b("PAGE", page=ir.TextRef(SPLIT[0]), select=ir.imm(0))
    b("TEXT_SPEED", override=1, speed=2, auto_wait=6)
    b("VOICE_PLAY", ch=0, asset=ir.AssetRef(long_voice), volume=256, character=0)
    b("MSG", pages=2, reveal_end=ir.imm(20), voice=ir.AssetRef(long_voice), auto_bytes=49, flags=WAIT | LINE)
    b("TEXT_SPEED", override=0, speed=2, auto_wait=6)
    b("PAGE", page=ir.TextRef(SPLIT[0]), select=ir.imm(0))
    b("MSG", pages=2, reveal_end=ir.imm(4), voice=None, auto_bytes=33, flags=0)  # no line end: the page stays
    b("WAIT", time=40, flags=0)
    b("PAGE", page=ir.TextRef(SPLIT[0]), select=ir.imm(0))
    b("MSG", pages=2, reveal_end=ir.imm(3), voice=None, auto_bytes=33, flags=int(g.MsgFlags.INSTANT))
    b("WAIT", time=20, flags=0)
    reading_units(b, voice)


def reading_units(b: Body, voice: str) -> None:
    """Reading units (ruling LR-94): a message without wait over two pages, one without wait on its last page (a
    resumable op inside the unit: a save there keeps the unit's hold), then the waiting message whose auto wait the
    unit's turns share and which gives back the time their shares put it behind, not the time their pages' own holds
    added (ruling LR-98); a waiting message over three pages whose 2 bytes give its turns almost nothing, so each holds
    for its page's own text's delay; and a message without wait that ends its ADV line before a resumable op (a load
    there finds the page its form feed cleared). (A unit that meets the player's wait or a flow the look-ahead cannot
    follow first: `calls_scene`.)"""
    b("PAGE", page=ir.TextRef(SPLIT[0]), select=ir.imm(0))
    b("MSG", pages=2, reveal_end=ir.imm(6), voice=None, auto_bytes=31, flags=0)
    b("MSG", pages=1, reveal_end=ir.imm(12), voice=None, auto_bytes=6, flags=0)
    b("VOICE_PLAY", ch=0, asset=ir.AssetRef(voice), volume=256, character=0)
    b("MSG", pages=1, reveal_end=ir.imm(20), voice=ir.AssetRef(voice), auto_bytes=40, flags=WAIT | LINE)
    b("PAGE", page=ir.TextRef(SPLIT[0]), select=ir.imm(0))
    b("MSG", pages=1, reveal_end=ir.imm(26), voice=None, auto_bytes=26, flags=WAIT)  # a unit of its own
    # three nodes left on its first page and a short wait: each turn holds for its page's own text's delay, past its
    # share (added time, ruling LR-98)
    b("MSG", pages=3, reveal_end=ir.imm(6), voice=None, auto_bytes=2, flags=WAIT)
    b("PAGE", page=ir.TextRef(SPLIT[0]), select=ir.imm(0))
    b("MSG", pages=1, reveal_end=ir.imm(5), voice=None, auto_bytes=5, flags=LINE)
    b("WAIT", time=30, flags=0)


def scene_scene() -> Scene:
    """The objects: set-ups with stops and frees, tweens, cross-fades, tracks, a flipbook, removals with records,
    staged changes and their commits, shakes, the quake and the layer transforms."""
    s = Scene([])
    s.assets.extend([picture("bg0", "bg", 1), picture("bg1", "bg", 2), mask("rule", 6)])
    s.assets.extend([picture(f"o{k}", "obj", 3 + k) for k in range(3)])
    s.assets.append(picture("flip", "obj", 9, frames=3, frame_ms=70))
    s.flipbooks[ident("flip")] = 70
    s.assets.extend([track("track", False), track("loop", True)])
    s.tracks[ident("track")] = 520
    s.tracks[ident("loop")] = None
    b = Body()
    bg0 = ir.AssetRef(ident("bg0"))
    b("CAMERA", y=0, scale=ONE, time=0, curve=LIN, flags=0)
    b("BG_SET", asset=bg0)
    b("COMMIT_FADE", time=200, curve=ir.CurveRef(EASE), clear_below=1, frees=0, lead=30)
    b("OBJ_SET", **obj(0, "o0", fade=150))
    b("OBJ_TWEEN", obj=0, props=0x13, x=16 * 120, y=16 * 60, scale=ONE, angle=0, opacity=180, time=ir.imm(200),
      curve_move=ir.CurveRef(EASE), curve_rot=LIN, flags=0, stop=2, stop_new=1)  # fmt: skip
    b("WAIT_FX", target=0, flags=POLLED)
    b("OBJ_SET", **obj(1, "o1", fade=100))
    b("WAIT_FX", target=1, flags=0)
    b("OBJ_XFADE", obj=1, asset=ir.AssetRef(ident("o2")), origin_x=0, origin_y=0, time=120, flags=0)
    b("OBJ_SET", **obj(2, "flip", fade=80, start=1, free=1))
    b("OBJ_TRACK", obj=2, track=ir.AssetRef(ident("track")), flags=0, stop=1, stop_new=1)
    b("WAIT_FX", target=2, flags=0)
    b("PARTICLES", kind=0, interval=40, speed=0, key=50, time=0, picture=None)  # every pass presents while it is shown
    b("OBJ_SET", **obj(2, "o2", fade=0, free=1))  # frees the running flipbook: two passes, two vblanks
    b("PARTICLES_OFF", time=0, flags=0)
    b("OBJ_SET", **obj(4, "o0", fade=0))
    b("OBJ_REMOVE", obj=4, fade=100, flags=0, stop=0, stop_new=0, free=1)
    b("OBJ_TWEEN", obj=4, props=0x1, x=0, y=0, scale=ONE, angle=0, opacity=0, time=ir.imm(50), curve_move=LIN,
      curve_rot=LIN, flags=0, stop=3, stop_new=2)  # fmt: skip
    b("OBJ_SET", **obj(5, "o0", fade=60))
    b("OBJ_REMOVE", obj=5, fade=60, flags=0, stop=0, stop_new=0, free=1)
    b("WAIT", time=20, flags=0)
    b("OBJ_TWEEN", obj=5, props=0x1, x=0, y=0, scale=ONE, angle=0, opacity=0, time=ir.imm(50), curve_move=LIN,
      curve_rot=LIN, flags=0, stop=3, stop_new=2)  # fmt: skip
    b("OBJ_REMOVE", obj=1, fade=100, flags=0, stop=1, stop_new=2, free=1)
    b("WAIT_FX", target=1, flags=0)
    b("SHAKE", target=0, amplitude=6, segment=ir.imm(2), tick=16, decay=30, angle=0, spread=20, count=3, unit=16,
      distance=0, seed=7, flags=0)  # fmt: skip
    b("WAIT_FX", target=0, flags=0)
    b("OBJ_SET", **obj(3, "o1", fade=90, flags=STAGED))
    b("OBJ_TWEEN", obj=0, props=0x10, x=0, y=0, scale=ONE, angle=0, opacity=90, time=ir.imm(130), curve_move=LIN,
      curve_rot=LIN, flags=STAGED, stop=0, stop_new=0)  # fmt: skip
    b("COMMIT_NOW", flags=int(g.CommitFlags.WAIT | g.CommitFlags.AFTER_RUNNING), tail=2)
    b("OBJ_TRACK", obj=3, track=ir.AssetRef(ident("loop")), flags=0, stop=0, stop_new=0)
    b("SHAKE", target=int(g.Target.BACKGROUND), amplitude=4, segment=ir.imm(1), tick=20, decay=0, angle=0, spread=0,
      count=4, unit=16, distance=0, seed=3, flags=0)  # fmt: skip
    b("SHAKE_STOP", target=int(g.Target.BACKGROUND), settle=60)
    b("WAIT_FX", target=int(g.Target.BACKGROUND), flags=0)
    b("XFORM", target=int(g.Target.BACKGROUND), x=16 * 30, y=16 * 20, scale=ONE * 2, scale_y=ONE * 2, time=200,
      curve_move=ir.CurveRef(EASE), curve_scale=LIN, flags=int(g.XformFlags.SCALE_RECIPROCAL))  # fmt: skip
    b("TINT", target=int(g.Target.SCENE), level=100, time=90, curve=LIN)
    b("WAIT_FX", target=int(g.Target.SCENE), flags=POLLED)
    b("QUAKE", pattern=int(g.Quake.DIAGONAL), amplitude=4096 * 3, frames=4, cycles=3, decay=20, step=16, unit=16,
      seed=5)  # fmt: skip
    b("PAUSE", yields=3, time=0, flags=HANDOFF)
    b("WAIT_FX", target=int(g.Target.SCREEN), flags=0)
    b("OBJ_SCROLL", obj=0, speed=16 * 30, stop=1, stop_new=1)
    b("PAUSE", yields=2, time=0, flags=HANDOFF)
    b("OBJ_REMOVE", obj=3, fade=0, flags=0, stop=1, stop_new=1, free=1)
    b("BG_SET", asset=ir.AssetRef(ident("bg1")))
    b("COMMIT_RULE", mask=ir.AssetRef(ident("rule")), time=150, curve=LIN, soft=0, clear_below=100, frees=3, lead=20)
    b("END")
    s.units.append((b.unit("scene"), pages()))
    return s


def effects_scene() -> Scene:
    """The effect layers, their held removals, the particles' and the rain's presents, the background's changes and
    frame sequence, the moving transitions."""
    s = Scene([])
    s.assets.extend([picture("bg0", "bg", 1), picture("bg1", "bg", 2), mask("mask", 5)])
    s.assets.append(picture("seq", "bg", 7, frames=4, fps=12))
    s.sequences[ident("seq")] = 12
    b = Body()
    bg0, bg1 = ir.AssetRef(ident("bg0")), ir.AssetRef(ident("bg1"))
    b("BG_FADE", asset=bg0, time=100, curve=LIN)
    b("WAIT_FX", target=int(g.Target.BACKGROUND), flags=0)
    b("FILTER", kind=0, color=0x80FF0000, strength=200, time=150, curve=ir.CurveRef(EASE))
    b("WAIT_FX", target=int(g.Target.FILTER), flags=0)
    b("FILTER_OFF", time=100, lead=20, tail=30)
    b("FILTER_OFF", time=100, lead=20, tail=30)
    b("BLUR", level=6, time=80, factor_shift=0)
    b("PAUSE", yields=4, time=0, flags=HANDOFF)
    b("BLUR_OFF", time=0, lead=10, tail=10)
    b("FILTER", kind=1, color=0x80FFFFFF, strength=6, time=1000, curve=LIN)  # its level steps every 166 ms
    b("PAUSE", yields=6, time=0, flags=HANDOFF)  # passes between its steps present nothing
    b("FILTER_OFF", time=0, lead=0, tail=0)
    b("MAGNIFY", x=0, y=0, w=16 * 100, h=16 * 80, level=256, time=60)
    b("MAGNIFY_OFF", time=60, lead=0, tail=0)
    b("PARTICLES", kind=0, interval=40, speed=0, key=50, time=100, picture=None)
    b("PAUSE", yields=3, time=0, flags=HANDOFF)
    b("PARTICLES_OFF", time=50, flags=0)
    b("RAIN", on=1, mask=ir.AssetRef(ident("mask")), color=0x80FFFFFF, amount=4, stage=40, redraw=50, key=60,
      time=80, flags=0)  # fmt: skip
    b("PAUSE", yields=6, time=0, flags=HANDOFF)
    b("RAIN", on=0, mask=ir.AssetRef(ident("mask")), color=0, amount=0, stage=0, redraw=0, key=60, time=40, flags=0)
    b("BG_SEQ", asset=ir.AssetRef(ident("seq")), time=120, lead=30)
    b("PAUSE", yields=5, time=0, flags=HANDOFF)
    b("BG_RULE", asset=bg1, mask=ir.AssetRef(ident("mask")), time=90, curve=LIN, soft=0)
    b("WAIT_FX", target=int(g.Target.BACKGROUND), flags=POLLED)
    b("BG_SET", asset=bg0)
    b("COMMIT_MOVE", mode=int(g.Move.ZOOM_THROUGH), time=180, curve=ir.CurveRef(EASE), scale=ONE * 2, hold=40,
      clear_below=0, frees=0, lead=0)  # fmt: skip
    b("BG_SET", asset=bg1)
    b("COMMIT_MOVE", mode=int(g.Move.SLIDE_H), time=100, curve=LIN, scale=0, hold=0, clear_below=0, frees=0, lead=10)
    b("DIFFUSE", step=0, level=256, time=50, strength=128, flags=0)
    b("DIFFUSE_OFF", time=50, lead=5, tail=5)
    b("END")
    s.units.append((b.unit("effects"), pages()))
    return s


def audio_scene() -> Scene:
    """The sounds (a clip from another rate, a stream whose decoded samples fall short of its length: neither length a
    whole ms, ruling LR-66), a choice with the window's fades (its first option's picture named by a CHOICE_PICTURE,
    the second's not: the options stay their texts, ruling LR-261), a menu, a wait for a click, a movie and a call."""
    s = Scene([])
    option = picture("option", "obj", 13)
    s.assets.append(option)
    se, length = clip("se", "se", 5_530, synthpkg.RATE // 2, 500)  # 250.794 ms, resampled
    s.assets.append(se)
    s.lengths[se.identity] = length
    long_se, length = stream("long-se", "se", synthpkg.RATE // 2, 22_181, 440)  # 502.971 ms, 500 ms decoded
    s.assets.append(long_se)
    s.lengths[long_se.identity] = length
    music = ident("music")
    s.assets.append(synthpkg._stream(music, "music", 3))
    s.assets.append(synthpkg._menu(ident("menu")))
    s.menus[ident("menu")] = replay.Menu((ir.Val(g.ValKind.GFLAG, 1), ir.Val(g.ValKind.GFLAG, 2)))
    movie = ident("movie")
    # its container plays 87.04 ms past its frames / rate, as the game's do (ruling LR-87: the session waits on that)
    s.lengths[movie] = Fraction(synthpkg.MOVIE_FRAMES * 1000, synthpkg.MOVIE_FPS) + Fraction(8704, 100)
    s.assets.append(synthpkg._stream(f"{movie}:audio", "movie", 4))
    s.assets.append(synthpkg._movie(movie, f"{movie}:audio", us(s.lengths[movie])))
    b = Body()
    b("MUS_PLAY", ch=0, asset=ir.AssetRef(music), volume=200, fade=100)
    b("MUS_VOLUME", ch=0, volume=100, time=50)
    b("MUS_STOP", ch=0, fade=200, flags=0, hold=2)
    b("MUS_PLAY", ch=1, asset=ir.AssetRef(music), volume=256, fade=0)
    b("MUS_STOP", ch=1, fade=120, flags=int(g.StopFlags.WAIT), hold=0)
    b("SE_PLAY", ch=0, asset=ir.AssetRef(se.identity), volume=256, pan=0, flags=0)
    b("SE_WAIT", ch=0, fade=0)
    b("SE_PLAY", ch=2, asset=ir.AssetRef(long_se.identity), volume=256, pan=0, flags=0)
    b("SE_WAIT", ch=2, fade=0)
    b("SE_PLAY", ch=1, asset=ir.AssetRef(se.identity), volume=256, pan=-100, flags=0)
    b("SE_STOP", ch=1, fade=30)
    b("MODE", mode=int(g.Mode.CHOICE_FADES_WINDOW), value=1, hold=1)
    window(b)
    b("PAGE", page=ir.TextRef("p0"), select=ir.imm(0))
    b("MSG", pages=1, reveal_end=ir.imm(9), voice=None, auto_bytes=9, flags=WAIT)
    b("CHOICE", dst=ir.Val(g.ValKind.LWORK, 1), open_yields=2, fade=60, lead=10, tail=10, show_fade=40, show_lead=1,
      show_tail=1, options_fade=50, options_lead=5, options_tail=5, close_hold=20, close_tail=2,
      count=2, options=(ir.TextRef("c0"), ir.TextRef("c1")))  # fmt: skip
    b("CHOICE_PICTURE", option=0, picture=ir.AssetRef(option.identity), place=0)
    window(b)
    b("MENU", menu=ir.AssetRef(ident("menu")), dst=ir.Val(g.ValKind.LWORK, 2))
    b("WAIT_CLICK")
    b("CALL", unit=ir.UnitRef("callee"))
    b("MOVIE", asset=ir.AssetRef(movie), skip=int(g.MovieSkip.NEVER), lead=40, tail=60)
    b("SAVE_INFO", kind=0, value=0)
    b("END")
    c = Body()
    c.src = 0x800
    c("WAIT", time=30, flags=0)
    c("RET")
    s.units.extend([(b.unit("audio"), pages()), (c.unit("callee"), ())])
    return s


def seen_scene() -> Scene:
    """The seen reads (ruling W3-R31): a loop runs its commands again, their flags marked by the first round, so the
    scenario loop's hand-off holds a frame where a flag read differs from the one read before; and a message seen
    before is what skip-read skips (script.md section 7)."""
    s = Scene([])
    b = Body()
    window(b)
    b("SET", dst=ir.Val(g.ValKind.LWORK, 0), src=ir.imm(0))
    b.items.append(ir.Label("again"))
    b("PAGE", page=ir.TextRef("p2"), select=ir.imm(0))  # each round shows its page anew, as a script does
    b("WAIT", time=20, flags=0)
    b("MSG", pages=1, reveal_end=ir.imm(3), voice=None, auto_bytes=3, flags=WAIT | LINE)
    b("CALC", dst=ir.Val(g.ValKind.LWORK, 0), op=int(g.Calc.ADD), a=ir.Val(g.ValKind.LWORK, 0), b=ir.imm(1))
    b("JUMP_IF", a=ir.Val(g.ValKind.LWORK, 0), cmp=int(g.Cmp.LT), b=ir.imm(3), target=ir.LabelRef("again"))
    b("PAUSE", yields=1, time=0, flags=HANDOFF)
    b("END")
    s.units.append((b.unit("seen"), pages()))
    return s


def calls_scene() -> Scene:
    """Tail and terminal calls (ADR-0018, ruling LR-64): a library unit called first by a push (its commands' flags are
    seen then), then as another unit's last op but a release (a tail call: that unit's frame replaced, its release and
    its RET's seen read deferred to the library's return, where the flag read differs from the library's last one and
    the scenario loop hands off), then by a unit whose next op ends the session (a terminal call: the library runs as
    the session's root and its return ends the session). The library and its tail caller wait only in ops no save is
    taken in, so every save keys the stack it restores (the deferrals are not saved). First a message without wait over
    two pages whose reading unit meets a call before any message with wait (a flow the look-ahead does not follow):
    its turn holds for its page's own auto delay once typed, added time (rulings LR-94, LR-98)."""
    s = Scene([])
    s.assets.append(picture("rel", "obj", 21))
    released: dict[str, ir.Value] = {"asset": ir.AssetRef(ident("rel")), "deadline": 0, "flags": RELEASE}
    b = Body()
    window(b)
    b("PAGE", page=ir.TextRef(SPLIT[1]), select=ir.imm(0))
    b("MSG", pages=2, reveal_end=ir.imm(4), voice=None, auto_bytes=24, flags=0)
    for callee in ("lib", "via", "last"):
        b("WAIT", time=20, flags=0)
        b("CALL", unit=ir.UnitRef(callee))
    b("END")
    v = Body()
    v.src = 0x600
    v("PAUSE", yields=1, time=10, flags=0)
    v("CALL", unit=ir.UnitRef("lib"))
    v("PRELOAD", **released)
    v("RET")
    t = Body()
    t.src = 0x700
    t("CALL", unit=ir.UnitRef("lib"))
    t("PRELOAD", **released)
    t("END")
    lib = Body()
    lib.src = 0x800
    lib("PAUSE", yields=2, time=30, flags=0)
    lib("RET")
    s.units.extend([(b.unit("calls"), pages()), (v.unit("via"), ()), (t.unit("last"), ()), (lib.unit("lib"), ())])
    return s


def frees_scene() -> Scene:
    """The animation queue's backlog (the crash of 2026-12-12: skip mode's transitions at a session's start, each
    handing the queue more frees than its one pass takes): a transition that frees a running flipbook (two passes),
    then a set-up whose `free` is more than the objects' count and transitions freeing every sprite object below 32
    their clears do not keep, so the queue holds hundreds of messages; a scroll runs throughout, so every pass presents
    and each message ahead of a wait on the queue takes a vblank. Behind the backlog a wait whose capture holds it, a
    flipbook's start and a removal's free with a wait on its record. The session reads its clock at its start and its
    end and keeps their difference (skip mode's clock is not auto mode's: T-SKIP-EQ excludes clocks)."""
    s = Scene([])
    s.assets.extend([picture("bg0", "bg", 1), picture("o0", "obj", 3)])
    s.assets.append(picture("flip", "obj", 9, frames=3, frame_ms=70))
    s.flipbooks[ident("flip")] = 70
    frees: dict[str, ir.Value] = {"time": 0, "curve": LIN, "frees": 32, "lead": 0}
    b = Body()
    b("CLOCK", dst=ir.Val(g.ValKind.LWORK, 7))  # the session's clock read at its start and at its end, their difference
    b("CAMERA", y=0, scale=ONE, time=0, curve=LIN, flags=0)
    b("BG_SET", asset=ir.AssetRef(ident("bg0")))
    b("COMMIT_FADE", time=0, curve=LIN, clear_below=1, frees=0, lead=0)
    b("OBJ_SET", **obj(0, "flip", start=1))
    b("OBJ_SET", **obj(1, "o0"))
    b("OBJ_SET", **obj(2, "o0"))
    b("OBJ_SCROLL", obj=2, speed=16 * 30, stop=0, stop_new=0)  # every pass presents while it runs
    b("COMMIT_FADE", clear_below=11, **frees)  # clears object 0, its running flipbook freed in two passes
    b("OBJ_SET", **obj(1, "o0", free=200))  # 200 frees of an object whose animation does not run
    for _ in range(4):
        b("COMMIT_FADE", clear_below=0, **frees)
    b("WAIT", time=50, flags=0)  # its capture holds the backlog
    b("OBJ_SET", **obj(3, "flip", start=1))  # its start waits for every message ahead of it
    b("COMMIT_FADE", clear_below=0, **frees)
    b("OBJ_REMOVE", obj=1, fade=0, flags=0, stop=0, stop_new=0, free=1)  # its free posted behind the backlog
    b("WAIT_FX", target=1, flags=0)
    b("WAIT", time=50, flags=0)
    b("CLOCK", dst=ir.Val(g.ValKind.LWORK, 8))
    b(
        "CALC",
        dst=ir.Val(g.ValKind.LWORK, 9),
        op=int(g.Calc.SUB),
        a=ir.Val(g.ValKind.LWORK, 8),
        b=ir.Val(g.ValKind.LWORK, 7),
    )
    b("END")
    s.units.append((b.unit("frees"), pages()))
    return s


SCENES: dict[str, Callable[[], Scene]] = {
    "text": text_scene,
    "scene": scene_scene,
    "effects": effects_scene,
    "audio": audio_scene,
    "seen": seen_scene,
    "calls": calls_scene,
    "frees": frees_scene,
}


# ---- the timeline's run -----------------------------------------------------------------------------------------


def curves() -> tuple[CurveTable, ...]:
    """The scenarios' curve tables: the eased one and the linear one (index 0, no table)."""
    return (sample(EASE, lambda u: u * u * (3 - 2 * u)), sample(LINEAR, lambda u: u))


def _factor(tables: tuple[CurveTable, ...]) -> Callable[[str, int, int], int]:
    """The eased factor as the runtime computes it from a curve's table (base's us_base_curve_at)."""
    by = {t.identity: t.samples for t in tables}

    def factor(curve: str, c: int, total: int) -> int:
        samples = by.get(curve) if curve != LINEAR else None  # the linear curve is index 0: no table
        if samples is None or total <= 0 or c >= total:
            return (min(max(c, 0), total) << 16) // max(total, 1)
        x = (max(c, 0) << 24) // total
        i, frac = x >> 16, x & 0xFFFF
        v = samples[i] * 65536 + (samples[i + 1] - samples[i]) * frac
        return (v + 32767) // 65535

    return factor


def pacing(scene: Scene) -> Pacing:
    return Pacing(
        lengths=scene.lengths,
        delay_per_byte_ms=Fraction(AUTO[params.RUNTIME_PLAY_PARAMS_AUTO_WAIT_DEFAULT], 1000),
        tracks=scene.tracks,
        speeds={k: (a // 1000, b // 1000, c // 1000) for k, (a, b, c) in enumerate(SPEEDS)},
        text_speed=SPEED,
        auto_table={w: Fraction(v, 1000) for w, v in enumerate(AUTO)},
        flipbooks=scene.flipbooks,
        sequences=scene.sequences,
        nodes=timeline.nodes_of(p for _, ps in scene.units for p in ps),
        factor=_factor(curves()),
    )


def seen_reads(scene: Scene) -> dict[str, dict[int, tuple[int, ...]]]:
    """The seen reads the package's rows place, as the timeline takes them: per unit and body item, the sources."""
    out: dict[str, dict[int, tuple[int, ...]]] = {}
    for u, _ in scene.units:
        rows: dict[int, list[int]] = {}
        for src, at in synthpkg.seen_of(u).reads:
            rows.setdefault(at, []).append(src)
        out[u.name] = {at: tuple(srcs) for at, srcs in rows.items()}
    return out


def expected(scene: Scene, skip: int = 0) -> list[tuple[str, int, int]]:
    """The scenario's trace by the timeline, from its root unit, with the first option of every choice and menu taken
    (in skip mode with `skip` frames a page) and the package's seen reads: each op but the VM's as (name, virtual
    start us, end us)."""
    units = {u.name: u for u, _ in scene.units}
    tl = Timeline(units, pacing(scene), scene.menus, skip=skip, seen=seen_reads(scene))
    return [(st.op, st.us, st.us_end) for st in tl.run(scene.units[0][0].name, first_offered) if st.op not in VM_OPS]
