# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The oracle session's clock origin (ruling W3-R52): a session's virtual clock may start at a vblank other than 0, so
that T-TRACE's oracle session runs on the reference's engine clock, whose whole-ms vblank instants (17, 17, 16 ms) the
typing primitive's step count follows (`Timeline.run`'s `origin`, `cli.traces._matched`); and after each of the
player's waits it resumes at the reference's frame (ruling W3-R53: `Pacing.resumes`, `traceinputs.resumes`)."""

from __future__ import annotations

from fractions import Fraction

from utsusemi.bgi import tracecheck as tc
from utsusemi.bgi import traceclock as tclock
from utsusemi.bgi import tracecompare as tcmp
from utsusemi.bgi.profiles.subahibi import procedures as pr
from utsusemi.cli import traces
from utsusemi.ir import clock as ck
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl
from utsusemi.ir.session import Frame, Session

ORACLE = tclock.ORACLE


def _typed(origin: int) -> list[tl.Step]:
    """A session of one message of 38 glyphs typed at speed 50 (glyph interval 48 ms, fade 150 ms) from `origin`."""
    msg = ir.op("MSG", 1, reveal_end=ir.imm(38), voice=None, auto_bytes=10, flags=0, pages=1)
    u = ir.Unit("main", "0123456789abcdef", (msg, ir.op("END", 99)))
    pace = tl.Pacing({}, Fraction(45), speeds=pr.speed_table(), text_speed=50)
    return list(tl.Timeline({"main": u}, pace, {}, grid=ORACLE).run("main", origin=origin))


def test_a_session_from_another_origin_types_on_that_origins_whole_ms_cycle() -> None:
    """The typing primitive counts the engine's whole ms at its polls (analysis note A-15 section 2.1, `textpoll`):
    vblank k reads ceil(k x 50 / 3) ms, so the same message polls 17, 17, 16 ms apart or 16, 17, 17 ms apart as its
    session's clock starts at vblank 0 or 2; the 38 glyphs end one poll later from vblank 2 (1 850 ms instead of
    1 833.334). The session's steps start at the origin, its frames counted from vblank 0."""
    zero, two = _typed(0), _typed(ORACLE.time(2))
    assert zero[0].us == 0 and two[0].us == ORACLE.time(2) and two[0].frame == 2
    assert zero[0].us_end - zero[0].us == 1_833_334
    assert two[0].us_end - two[0].us == 1_850_000


def test_a_shake_grid_counts_from_the_sessions_start() -> None:
    """The motion manager's grid runs every `tick` ms of the session's clock from its start (script.md section 5),
    whatever the origin: a shake 20 ms into a session from vblank 2 ticks first 4 ms after the origin, as one 20 ms
    into a session from 0 ticks first at 4 ms."""
    clock = tl.Timeline({}, tl.Pacing({}, Fraction(45)), {}, grid=ORACLE)
    for origin in (0, ORACLE.time(2)):
        s = Session([Frame("main", 0)], {}, origin)
        s.t = origin + 20_000
        assert clock.shake_grid(s, 4000).at(1) == origin + 4000


def _event(off: int, t0: int) -> tc.Event:
    return tc.Event("main", off, 0x110, t0, t0, 0, 0, (0,), None, (), ())


def test_the_oracle_session_starts_at_the_frame_of_its_first_command() -> None:
    """`cli.traces._matched`: the session runs from the vblank of the frame the trace's first command starts in (the
    shift is zero there), and where its first matched command then falls in another frame than the reference's, it
    runs anew from the frame that puts them together."""
    origins: list[int] = []

    def run(given: traces.Given, at_frame: int = 0) -> list[ck.Step]:
        origins.append(given[2])
        first = ORACLE.frame(given[2]) + at_frame
        return [ck.Step("main", 0, 2, "WAIT", first, first, ck.Assets(), us=ORACLE.time(first))]

    evs = [_event(2, 32_000)]  # frame 1920
    _, ms, _, _, _ = traces._matched(evs, run, tclock.Shift({}))
    assert origins == [ORACLE.time(1920)] and ms[0].ours_frame == ms[0].ref_frame == 1920
    origins.clear()
    _, ms, _, _, _ = traces._matched(evs, lambda g: run(g, 1), tclock.Shift({}))
    assert origins == [ORACLE.time(1920), ORACLE.time(1919)] and ms[0].ours_frame == ms[0].ref_frame


def _clicked(resumes: dict[tuple[str, int], dict[int, tuple[int, int]]] | None) -> list[ck.Step]:
    """A session of a 20 ms wait, a wait for a click (site 2) and a wait of no time, with the oracle's resumes."""
    body = (ir.op("WAIT", 1, time=20, flags=0), ir.op("WAIT_CLICK", 2), ir.op("WAIT", 3, time=0, flags=0))
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    pace = tl.Pacing({}, Fraction(45), resumes=resumes)
    return list(tl.Timeline({"main": u}, pace, {}, grid=ORACLE).run("main"))


def test_a_players_wait_ends_at_the_references_resume_frame_or_in_its_place_in_the_cycle() -> None:
    """Ruling W3-R53 (`Pacing.resumes`, `Messages.resumed`): a wait for the player ends at the vblank after its start
    (the earliest input), the oracle's at the frame given for its site's run, the reference's resume; a frame before
    its own end (the session's clock behind the reference's) gives the first vblank at or after its own end in that
    frame's place in the cycle of the reference's vblank times (17, 17, 16 ms: three frames); another run of the site
    or none given: its own end."""
    own = _clicked(None)
    assert [st.frame for st in own[:3]] == [0, 1, 2] and own[1].end == 2  # from 20 ms to vblank 2 (33.334 ms)
    later = _clicked({("main", 2): {1: (7, 0)}})
    assert later[1].end == 7 and later[2].us == ORACLE.time(7)
    behind = _clicked({("main", 2): {1: (1, 0)}})
    assert behind[1].end == 4 and behind[1].end % 3 == 1  # vblank 2 is its own; frame 1's place: 4
    assert _clicked({("main", 2): {2: (7, 0)}})[1].end == 2 and _clicked({("main", 3): {1: (7, 0)}})[1].end == 2
    # a choice's input as far into its frame as the reference's (ruling W3-R57), also in the place in the cycle
    into = _clicked({("main", 2): {1: (7, 9_000)}})
    assert (into[1].end, into[2].us) == (7, ORACLE.time(7) + 9_000)
    assert _clicked({("main", 2): {1: (1, 9_000)}})[2].us == ORACLE.time(4) + 9_000


def test_the_resumes_put_the_command_after_each_players_wait_into_the_references_frame() -> None:
    """`traceinputs.resumes` and `cli.traces._matched` (ruling W3-R53): after a run, each matched command that opens the
    player's time gets the frame its wait should end at, where the session's wait ended plus the frames the next
    command lies behind the reference's, by its site and occurrence; the session runs anew with them where any such
    next command fell elsewhere, and the facts count the waits whose next command it put into the reference's frame
    and into its place in the cycle."""
    ends: list[dict[tuple[str, int], dict[int, tuple[int, int]]] | None] = []

    def run(given: traces.Given) -> list[ck.Step]:
        ends.append(given[3])
        f0 = ORACLE.frame(given[2])
        end = (given[3] or {}).get(("main", 2), {}).get(1, (f0 + 2, 0))[0]
        mk = ck.Step
        return [
            mk("main", 0, 1, "WAIT", f0, f0, ck.Assets(), us=ORACLE.time(f0)),
            mk("main", 1, 2, "WAIT_CLICK", f0, end, ck.Assets(), us=ORACLE.time(f0)),
            mk("main", 2, 3, "WAIT", end, end, ck.Assets(), us=ORACLE.time(end)),
        ]

    evs = [_event(1, 32_000), _event(2, 32_000), _event(3, 32_500)]  # frames 1920, 1920, 1950
    _, ms, _, _, _ = traces._matched(evs, run, tclock.Shift({}))
    assert ends == [None, {("main", 2): {1: (1950, 0)}}]  # it ended at 1922; the next command lay 28 frames behind
    assert [m.ours_frame for m in ms] == [m.ref_frame for m in ms] == [1920, 1920, 1950]
    tally = traces.Tally()
    tally.add("main", tcmp.anchored(ms, lambda a, b: None), tclock.Shift({}))
    assert [tally.counts[f"player_waits{k}"] for k in ("", "_at_frame", "_in_phase")] == [1, 1, 1]


def test_the_oracle_session_starts_with_the_variables_its_traces_scene_was_entered_with(tmp_path: object) -> None:
    """Ruling W3-R60 (trace 10 at (2269f56de7c8d3fc, 0x36570)): a trace's scene is entered with a playthrough's state
    (`player`: the flags and work words written into the machine at its first command, `state-in.txt` beside the
    trace); the oracle's session starts with them (`traceinputs.state`, `cli.timeline.session`), so a branch on a local
    flag the state sets goes the reference's way; without them the session took the other branch and the trace's tail
    was not compared. Global flags and work at 160 (32 + 256 bytes), local flags and work at 0x15010 + 31664 (256 + 1024
    bytes); work words are signed."""
    from pathlib import Path
    from types import SimpleNamespace

    from utsusemi.bgi import player, traceinputs
    from utsusemi.cli import timeline as ctl
    from utsusemi.gen import ops as g

    folder = Path(str(tmp_path))
    glob = bytearray(player.GLOBAL_REGION[1])
    glob[0] = 0b100  # global flag 2
    glob[32 + 4 * 3 : 32 + 4 * 4] = (-5).to_bytes(4, "little", signed=True)  # global work 3
    local = bytearray(player.LOCAL_REGION[1])
    local[0] = 0b10  # local flag 1
    (folder / traceinputs.STATE_IN).write_text(
        player.format_state({player.GLOBAL_REGION[0]: bytes(glob), player.LOCAL_REGION[0]: bytes(local), 36: b"\1\0"})
    )
    variables = traceinputs.state(folder)
    assert variables == {(int(g.ValKind.GFLAG), 2): 1, (int(g.ValKind.GWORK), 3): -5, (int(g.ValKind.LFLAG), 1): 1}
    assert traceinputs.state(folder / "none") == {}
    body = (
        ir.op("JUMP_IF", 1, a=ir.Val(g.ValKind.LFLAG, 1), cmp=int(g.Cmp.NE), b=ir.imm(0), target=ir.LabelRef("set")),
        ir.op("WAIT", 2, time=100, flags=0),
        ir.Label("set"),
        ir.op("WAIT", 3, time=100, flags=0),
        ir.op("END", 4),
    )
    layouts = {"main": SimpleNamespace(unit=ir.Unit("main", "0123456789abcdef", body))}
    game = SimpleNamespace(units={}, menus={}, met_shown={})
    pace = tl.Pacing({}, Fraction(45))

    def sites(state: dict[tuple[int, int], int]) -> list[int | None]:
        steps = ctl.session(game, layouts, pace, ORACLE, "main", ([], frozenset(), 0, state), 4)  # type: ignore[arg-type]
        return [st.src for st in steps if st.op == "WAIT"]

    assert sites(variables) == [3] and sites({}) == [2, 3]
