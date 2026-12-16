# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""T-TRACE's criterion (utsusemi.bgi.tracecompare; ruling W3-R43 B1) for both checks, T-TRACE's
(`cli.traces.why_trace`) and the skip check's (`bgi.skipcheck.intervals`): every compared command at its frame offset
from the last re-anchor within the tolerance. The power tests: a systematic one-frame error per op fails each check,
and so does each seeded error class of the wave-3 critic (report 105: S1 every message's typing end a frame late, S2
PAUSE's time dropped, S5 every shake ending a frame late, S6 COMMIT_NOW's tail a frame longer, S7 the window fades'
lead dropped), each of which keeps every interval within the tolerance, so that comparing interval lengths passed it."""

from __future__ import annotations

from collections.abc import Iterator
from fractions import Fraction
from functools import partial

import pytest

from utsusemi.bgi import skipcheck
from utsusemi.bgi import traceclock as tclock
from utsusemi.bgi import tracecompare as tcmp
from utsusemi.cli import traces
from utsusemi.gen import ops as g
from utsusemi.ir import effects, textpoll
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl
from utsusemi.ir.session import Session

REF = tl.Grid(Fraction(1_000_000, 60))  # the oracle's grid: the reference's 1000 / 60 ms frame
PACE = tl.Pacing({}, Fraction(45))
WAIT = int(g.MsgFlags.WAIT | g.MsgFlags.LINE_END)
UNFADE = {"unfade": 150, "unfade_lead": 5, "unfade_tail": 5}


def both(ms: list[tclock.Match]) -> tuple[list[tcmp.Interval], list[tcmp.Interval]]:
    """The intervals by T-TRACE's rule and by the skip check's (no key-up moment, no adaptation's op)."""
    return tcmp.anchored(ms, partial(traces.why_trace, frozenset())), skipcheck.intervals(ms, [], frozenset())


def test_a_systematic_one_frame_error_per_op_fails_both_checks() -> None:
    """Each op a frame later than the one before it on our clock than on the reference's: every interval is within the
    tolerance (the per-interval comparison passed it), the offsets from the re-anchor grow by a frame per op and fail
    from the second frame on; a player's wait re-anchors (its closing command at offset zero again)."""

    def m(k: int, ours: int, ref: int, ops: tuple[str, ...] = ("WAIT",)) -> tclock.Match:
        return tclock.Match("main", k, 0x110, ops, ours, ref * 17, Fraction(ref * 50, 3), False)

    ms = [m(k, 2 * k, k) for k in range(6)]
    for ivs in both(ms):
        assert [iv.diff for iv in ivs] == [1] * 5 and [iv.offset for iv in ivs] == [1, 2, 3, 4, 5]
        assert tcmp.failing(ivs, 1) == ivs[1:] and tcmp.onsets(ivs, 1) == [ivs[1]]
    waited = [*ms[:3], m(3, 6, 3, ("CHOICE",)), m(4, 8, 4), m(5, 10, 5)]
    for ivs in both(waited):
        assert [iv.offset for iv in ivs] == [1, 2, 3, None, 1] and tcmp.failing(ivs, 1) == ivs[1:3]
    facts = tcmp.facts(both(ms)[0], 1, str)
    assert facts["findings"] == 4 and facts["offset_frames"] == {"1": 1, "2": 1, "3": 1, "4": 1, "5": 1}
    assert facts["classes"] == {"0x110 WAIT": {"net": 5, "frames": {"+1": 5}, "compared": 5}}
    assert tcmp.drift(both(ms)[0], str) == {"last": 5, "extreme": 5, "at": {"file_hash": "main", "src": "0x5"}}


def _msg(src: int) -> ir.Op:
    return ir.op("MSG", src, reveal_end=ir.imm(3), voice=None, auto_bytes=4, flags=WAIT, pages=1)


def _set(src: int) -> ir.Op:
    return ir.op(
        "OBJ_SET", src, obj=0, asset=ir.AssetRef("src:p/a:0"), x=0, y=0, scale=0x10000, angle=0, origin_x=0,
        origin_y=0, opacity=256, key=16, blend=0, fade=100, flags=int(g.ObjFlags.STAGED), stop=0, stop_new=0, free=0,
        start=0,
    )  # fmt: skip


def _shake(src: int) -> ir.Op:
    return ir.op(
        "SHAKE", src, target=int(g.Target.BACKGROUND), amplitude=4, segment=ir.imm(2), tick=10, decay=0, angle=0,
        spread=0, count=2, unit=1, seed=0, flags=0, distance=0,
    )  # fmt: skip


def _body(seed: str, seeded: bool) -> list[ir.Item]:
    """Eight repeats of the seed class's ops, `seeded` with the critic's error where it is an operand."""
    out: list[ir.Item] = []
    for k in range(8):
        at = 10 * k + 1
        if seed == "S1":
            out.append(_msg(at))
        elif seed == "S2":  # the game's 5 ms bracket; seeded: its time dropped
            out += [
                ir.op("PAUSE", at, yields=0, time=0 if seeded else 5, flags=0),
                ir.op("WAIT", at + 1, time=20, flags=0),
            ]
        elif seed == "S5":
            out += [_shake(at), ir.op("WAIT_FX", at + 1, target=int(g.Target.BACKGROUND), flags=0)]
        elif seed == "S6":
            out += [_set(at), ir.op("COMMIT_NOW", at + 1, flags=int(g.CommitFlags.WAIT), tail=2 if seeded else 1)]
        else:  # S7: the window's show and hide, seeded without their lead
            lead = 0 if seeded else 1
            out += [ir.op("WINDOW_SHOW", at, fade=148, lead=lead, tail=1, **UNFADE)]
            out += [ir.op("WINDOW_HIDE", at + 1, fade=148, lead=lead, tail=1)]
    return out


def _steps(body: list[ir.Item]) -> list[tl.Step]:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 999)))
    return list(tl.Timeline({"main": u}, PACE, {}, grid=REF).run("main"))


@pytest.mark.parametrize("seed", ["S1", "S2", "S5", "S6", "S7"])
def test_each_of_the_critics_seeded_error_classes_fails_both_checks(seed: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Report 105's seeds, each a model error of at most a frame per op of its class: the session run with it against
    the session run without it (the reference's frames, on its grid) keeps every interval within the tolerance, and
    fails both checks by the offsets from the re-anchor."""
    reference = _steps(_body(seed, False))
    if seed == "S1":  # every message's typing a frame later
        typing_end = textpoll.typing_end

        def typed_later(t0: int, presented: bool, *rest: object, **kw: object) -> int:
            clock = rest[3]
            assert isinstance(clock, textpoll.Cadence)
            return clock.grid.yields(typing_end(t0, presented, *rest, **kw))  # type: ignore[arg-type]

        monkeypatch.setattr(textpoll, "typing_end", typed_later)
    elif seed == "S5":  # every shake ends up to a frame later (16 ms: its end at most one vblank later)
        later = effects.Effects.shake_ms

        def late(self: effects.Effects, s: Session, o: ir.Op) -> Fraction | None:
            end = later(self, s, o)
            return None if end is None else end + 16

        monkeypatch.setattr(effects.Effects, "shake_ms", late)
    ours = _steps(_body(seed, True))
    assert [(st.src, st.op) for st in ours] == [(st.src, st.op) for st in reference]
    ms = [
        tclock.Match("main", o.src or 0, 0x110, (o.op,), o.frame, int(r.ms), r.ms, False)
        for o, r in zip(ours, reference, strict=True)
    ]
    for ivs in both(ms):
        assert all(abs(iv.diff) <= 1 for iv in ivs) and any(iv.diff for iv in ivs)  # the interval lengths pass it
        assert tcmp.failing(ivs, 1)


def test_the_whole_game_planning_run_executes_the_same_ops_on_both_grids(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling W3-R43 m1: the display-rate assertion (W3-R22) runs on the whole-game planning run, every unit on the
    PSP's vblank and on the oracle's grid; a unit whose two runs execute other ops is named (seeded as the critic's
    S4: the PSP-grid run drops its MODE steps)."""
    from utsusemi.cli import timeline as ctl

    mode = ir.op("MODE", 2, mode=int(g.Mode.PLAYER_CONTROL), value=1, hold=1)
    units = {
        "main": ir.Unit("main", "0123456789abcdef", (ir.op("WAIT", 1, time=30, flags=0), mode, ir.op("END", 3))),
        "other": ir.Unit("other", "0123456789abcdef", (ir.op("WAIT", 1, time=5, flags=0), ir.op("END", 2))),
    }
    *_, differ = ctl.planning_run(units, PACE, {}, {})
    assert differ == []
    run = tl.Timeline.run

    def dropping(self: tl.Timeline, root: str, chooser: tl.Chooser) -> Iterator[tl.Step]:
        return (st for st in run(self, root, chooser) if not (self.grid == tl.PSP and st.op == "MODE"))

    monkeypatch.setattr(tl.Timeline, "run", dropping)
    *_, differ = ctl.planning_run(units, PACE, {}, {})
    assert differ == ["main"]
