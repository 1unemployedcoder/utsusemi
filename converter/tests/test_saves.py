# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic units only (asset identities invented here).
"""`ir.saves`: the assets a save taken at a resumable site can name (system.md section 1; rulings LR-34, LR-35), on
synthetic units: what a returned callee started, what a caller brought, what an op surely overwrites (a VOICE_PLAY its
channel, rulings LR-45, LR-74), what it may leave (a staged op before its commit, a cross-fade of an object that may
show nothing), and call cycles (ruling LR-84: every unit on one reached, the summaries at their fixed point, a unit the
replay reaches and the analysis does not a failure)."""

from __future__ import annotations

from collections.abc import Mapping

from utsusemi.common import fnv1a64
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import saves

REV = "0123456789abcdef"
FADE_OUT = int(g.ObjFlags.FADE_OUT_SHOWN)
STAGED = int(g.ObjFlags.STAGED)
ONLY = int(g.ObjFlags.ONLY_SHOWN)


def _a(name: str) -> ir.AssetRef:
    return ir.AssetRef(f"src:t/{name}:0123456789abcdef")


def _id(name: str) -> str:
    return _a(name).identity


class _Body:
    def __init__(self, src: int = 0x10) -> None:
        self.items: list[ir.Item] = []
        self.src = src

    def __call__(self, name: str, **operands: ir.Value) -> ir.Op:
        self.src += 1
        o = ir.op(name, self.src, **operands)
        self.items.append(o)
        return o

    def unit(self, name: str) -> ir.Unit:
        return ir.Unit(name, REV, tuple(self.items))


def _set(b: _Body, obj: int, name: str | None, flags: int = 0) -> None:
    b("OBJ_SET", obj=obj, asset=_a(name) if name else None, x=0, y=0, scale=1 << 16, angle=0, origin_x=0, origin_y=0,
      opacity=256, key=0, blend=0, fade=0, flags=flags, stop=0, stop_new=0, free=0, start=0)  # fmt: skip


def _wait(b: _Body) -> None:
    b("WAIT", time=10, flags=0)


def _live(units: list[ir.Unit], root: str = "root") -> Mapping[str, frozenset[str]]:
    return saves.analyse({u.name: u for u in units}, [root]).keys


def test_a_callee_started_picture_and_sound_are_live_after_it_returns() -> None:
    """The returned callee's picture and sound are live at the caller's later wait, so the caller keys them."""
    c = _Body(0x100)
    _set(c, 3, "pic")
    c("SE_PLAY", ch=1, asset=_a("loop"), volume=256, pan=0, flags=0)
    c("MUS_PLAY", ch=0, asset=_a("bgm"), volume=256, fade=0)
    c("RET")
    r = _Body()
    _wait(r)
    r("CALL", unit=ir.UnitRef("callee"), mode=0)
    _wait(r)
    r("END")
    live = _live([r.unit("root"), c.unit("callee")])
    assert {_id("pic"), _id("loop"), _id("bgm")} <= live["root"], "a returned callee's state is not live"
    assert live["callee"] == frozenset(), "the callee has no resumable site"


def test_a_callers_state_is_live_in_its_callee() -> None:
    """Inherited state: what the caller shows when it calls is live at the callee's waits, from every caller."""
    c = _Body(0x100)
    _wait(c)
    c("RET")
    r = _Body()
    r("BG_FADE", asset=_a("bg1"), time=0, curve=ir.CurveRef("linear"))
    r("CALL", unit=ir.UnitRef("callee"), mode=0)
    r("BG_FADE", asset=_a("bg2"), time=0, curve=ir.CurveRef("linear"))
    r("CALL", unit=ir.UnitRef("callee"), mode=0)
    r("END")
    live = _live([r.unit("root"), c.unit("callee")])
    assert {_id("bg1"), _id("bg2")} <= live["callee"], "a caller's state is not live in its callee"


def test_a_surely_overwritten_slot_drops_its_old_value() -> None:
    """OBJ_SET without a fade-out leaves nothing of the old picture; with one, the old picture stays (its outgoing
    layer) until the next change; MUS_PLAY replaces its channel's music, MUS_STOP and VOICE_WAIT clear theirs."""
    r = _Body()
    _set(r, 0, "a")
    _set(r, 0, "b")
    r("MUS_PLAY", ch=0, asset=_a("m1"), volume=256, fade=0)
    r("MUS_PLAY", ch=0, asset=_a("m2"), volume=256, fade=0)
    r("VOICE_PLAY", ch=0, asset=_a("v1"), volume=256, character=0)
    r("VOICE_WAIT", ch=0, flags=0)
    _wait(r)  # site 1
    _set(r, 0, "c", FADE_OUT)
    r("MUS_STOP", ch=0, fade=0, flags=0, hold=0)
    _wait(r)  # site 2
    _set(r, 0, "d")
    _wait(r)  # site 3
    r("END")
    u = r.unit("root")
    seen: list[set[str]] = []

    def visit(k: int, o: ir.Op, f: saves._Frame) -> None:
        if o.name == "WAIT":
            seen.append({a for v in f.state.values() for a in v[1]} - {saves.NONE})

    saves.run(u, {}, saves.summaries({"root": u}), False, visit)
    assert seen[0] == {_id("b"), _id("m2")}, "an overwritten picture, music or a waited voice is still live"
    assert seen[1] == {_id("c"), _id("b")}, "an outgoing layer's picture is not live"
    assert seen[2] == {_id("d")}


def test_what_an_op_may_leave_stays_live() -> None:
    """A staged OBJ_SET changes nothing before its commit (the old picture stays); OBJ_XFADE with only_shown on an
    object that may show nothing may change nothing."""
    r = _Body()
    _set(r, 0, "a")
    _set(r, 0, "b", STAGED)
    _set(r, 1, "y")
    _set(r, 1, None, FADE_OUT)  # nothing shown on object 1, y fading out
    r("OBJ_XFADE", obj=1, asset=_a("x"), origin_x=0, origin_y=0, time=10, flags=ONLY)  # may do nothing: y stays
    _wait(r)
    r("END")
    live = _live([r.unit("root")])["root"]
    assert {_id("a"), _id("b")} <= live, "a staged change dropped the shown picture"
    assert {_id("x"), _id("y")} <= live, "a cross-fade that may change nothing dropped the outgoing picture"


def test_a_voice_play_replaces_its_channels_voice() -> None:
    """A VOICE_PLAY sets its channel to its voice whether it plays, or to none where skip mode or the character's mute
    plays none (rulings LR-45, LR-74: either clears the channel), so a voice a returned callee started on that channel
    is not live at the caller's later wait, and the caller does not key it (seeded: VOICE_PLAY joining the old voice,
    as before ruling LR-74)."""
    callee = _Body(0x100)
    callee("VOICE_PLAY", ch=0, asset=_a("v1"), volume=256, character=0)
    callee("RET")
    root = _Body()
    root("CALL", unit=ir.UnitRef("callee"), mode=0)
    root("VOICE_PLAY", ch=0, asset=_a("v2"), volume=256, character=0)
    _wait(root)
    root("END")
    live = _live([root.unit("root"), callee.unit("callee")])["root"]
    assert _id("v2") in live, "a VOICE_PLAY's own voice not live"
    assert _id("v1") not in live, "a VOICE_PLAY left the earlier voice live on its channel"


def test_a_callee_that_surely_overwrites_kills_in_its_callers_summary() -> None:
    """A callee that sets the music on every returning path replaces the caller's; one that sets it on one path only
    joins it; a callee that never returns ends the caller's path."""
    sure = _Body(0x100)
    sure("MUS_PLAY", ch=0, asset=_a("new"), volume=256, fade=0)
    sure("RET")
    maybe = _Body(0x200)
    maybe("JUMP_IF", a=ir.Val(g.ValKind.GFLAG, 1), cmp=0, b=ir.imm(0), target=ir.LabelRef("skip"))
    maybe("MUS_PLAY", ch=1, asset=_a("other"), volume=256, fade=0)
    maybe.items.append(ir.Label("skip"))
    maybe("RET")
    ends = _Body(0x300)
    ends("END")
    r = _Body()
    r("MUS_PLAY", ch=0, asset=_a("old"), volume=256, fade=0)
    r("MUS_PLAY", ch=1, asset=_a("keep"), volume=256, fade=0)
    r("CALL", unit=ir.UnitRef("sure"), mode=0)
    r("CALL", unit=ir.UnitRef("maybe"), mode=0)
    _wait(r)
    r("CALL", unit=ir.UnitRef("ends"), mode=0)
    r("MUS_PLAY", ch=2, asset=_a("dead"), volume=256, fade=0)
    _wait(r)
    r("END")
    units = [r.unit("root"), sure.unit("sure"), maybe.unit("maybe"), ends.unit("ends")]
    sums = saves.summaries({u.name: u for u in units})
    assert sums["ends"] is None
    live = _live(units)["root"]
    assert live == {_id("new"), _id("keep"), _id("other")}, live


def test_a_call_cycle_reaches_every_unit_on_it() -> None:
    """Ruling LR-84: on a cyclic call graph the analysis reaches every unit a root's calls reach, whatever order its
    names give: a2, which main calls after a1 and which calls main back, keys a1's voice (a returned callee's) at its
    wait (one visit per unit in reversed callees-first order put a2 before main: unreached, its saves refused)."""
    a1 = _Body(0x100)
    a1("VOICE_PLAY", ch=1, asset=_a("v"), volume=256, character=0)
    a1("RET")
    a2 = _Body(0x200)
    _wait(a2)
    a2("JUMP_IF", a=ir.Val(g.ValKind.GFLAG, 1), cmp=0, b=ir.imm(0), target=ir.LabelRef("out"))
    a2("CALL", unit=ir.UnitRef("main"), mode=0)
    a2.items.append(ir.Label("out"))
    a2("RET")
    main = _Body()
    main("CALL", unit=ir.UnitRef("a1"), mode=0)
    main("CALL", unit=ir.UnitRef("a2"), mode=0)
    main("END")
    got = saves.analyse({u.name: u for u in (main.unit("main"), a1.unit("a1"), a2.unit("a2"))}, ["main"])
    assert got.unreached == (), f"units on the call cycle come out unreached: {got.unreached}"
    assert _id("v") in got.keys["a2"], "a returned callee's voice is not live at the cycle's wait"


def test_a_cycles_summaries_reach_their_fixed_point() -> None:
    """Ruling LR-84: the summaries of a call cycle's units are iterated together to their fixed point: y, which plays
    the music and calls x again before it returns, is computed before x's summary exists in callees-first order, so
    one pass took that path for one that never returns and lost the music main's wait must key."""
    x = _Body(0x100)
    x("CALL", unit=ir.UnitRef("y"), mode=0)
    x("RET")
    y = _Body(0x200)
    y("JUMP_IF", a=ir.Val(g.ValKind.GFLAG, 1), cmp=0, b=ir.imm(0), target=ir.LabelRef("done"))
    y("MUS_PLAY", ch=0, asset=_a("m"), volume=256, fade=0)
    y("CALL", unit=ir.UnitRef("x"), mode=0)
    y.items.append(ir.Label("done"))
    y("RET")
    main = _Body()
    main("CALL", unit=ir.UnitRef("x"), mode=0)
    _wait(main)
    main("END")
    units = [main.unit("main"), x.unit("x"), y.unit("y")]
    sums = saves.summaries({u.name: u for u in units})
    assert sums["x"] is not None and sums["y"] is not None, "a cycle's unit taken for one that never returns"
    assert _id("m") in _live(units, "main")["main"], "a cycle's summary lost the music its path through the cycle plays"


def test_units_no_root_reaches_key_nothing() -> None:
    lone = _Body(0x100)
    _set(lone, 0, "a")
    _wait(lone)
    lone("RET")
    r = _Body()
    _wait(r)
    r("END")
    got = saves.analyse({"root": r.unit("root"), "lone": lone.unit("lone")}, ["root"])
    assert got.unreached == ("lone",) and "lone" not in got.keys
    assert got.sites == {("root", 0)}
    # ruling LR-84: a unit the whole-game replay reaches that the analysis does not fails the build, named by its hash
    assert saves.lost(got, ["root"]) == []
    bad = saves.lost(got, ["root", "lone"])
    assert len(bad) == 1, "a unit the replay reaches but the analysis does not passes"
    assert "lone" not in bad[0] and f"{fnv1a64(b'lone'):016x}" in bad[0], bad


def test_the_lights_picture_is_live_while_the_layer_keeps_it() -> None:
    """Ruling LR-40: PARTICLES' picture is a scene effect parameter the save names by key."""
    r = _Body()
    r("PARTICLES", kind=0, interval=4, speed=0, key=7, time=0, picture=_a("light"))
    _wait(r)
    r("END")
    assert _id("light") in _live([r.unit("root")])["root"], "the lights' picture is not live"


def test_a_call_of_a_missing_unit_in_code_no_path_reaches_ends_its_path() -> None:
    """The analysis walks every item, unreached ones too: a call there of a unit that does not exist (the replay fails
    a reached one) ends its path instead of failing the analysis."""
    r = _Body()
    _set(r, 0, "a")
    r("JUMP_IF", a=ir.Val(g.ValKind.GFLAG, 1), cmp=0, b=ir.imm(0), target=ir.LabelRef("skip"))
    r("CALL", unit=ir.UnitRef("nowhere"), mode=0)  # a path the flag never takes
    r.items.append(ir.Label("skip"))
    _wait(r)
    r("END")
    assert _live([r.unit("root")])["root"] == {_id("a")}
