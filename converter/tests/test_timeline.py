# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 4's clock (utsusemi.ir.timeline) on synthetic IR units, under the VM clock of script.md section 5 (ruling
W3-R22): an op runs in the frame its virtual start falls in; a timed wait ends at its start plus its time, a frame
yield at the next vblank, a yield loop on a condition at the first vblank at or after it (at least one yield), any
other condition at its exact time; effects count from their op's virtual start, never below zero; auto mode
advances a message after its voice and the byte delay; a staged effect starts when its batch applies (the vblank
after the op's step under a transition); WAIT_FX waits for its target's effects; the assets in use; the oracle's
grid and the PSP's run the same ops (the display-rate adaptation)."""

from __future__ import annotations

import itertools
from fractions import Fraction
from functools import partial

import pytest

import tracefiles
from utsusemi.gen import ops as g
from utsusemi.gen import params
from utsusemi.ir import clock
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

PIC, VOICE = ir.AssetRef("src:p/a:0"), ir.AssetRef("src:v/a:0")
PACE = tl.Pacing({VOICE.identity: Fraction(1000)}, Fraction(45))
G = tl.PSP  # the planning run's grid: vblank k at k x 16 680 us
REF = tl.Grid(Fraction(1_000_000, 60))  # the oracle's grid: the reference's 1000 / 60 ms frame
UNFADE = {"unfade": 150, "unfade_lead": 5, "unfade_tail": 5}  # WINDOW_SHOW's fade back of a window a choice faded
NO_OPTIONS = {
    "open_yields": 0,
    "options_fade": 0,
    "options_lead": 0,
    "options_tail": 0,
    "close_hold": 0,
    "close_tail": 0,
}  # CHOICE's
PLATE = int(g.MsgFlags.PLATE)  # the message presents its name plate's frame in ADV (ruling W3-R59)
LINE = int(g.MsgFlags.WAIT | g.MsgFlags.LINE_END)  # a waiting message that ends its line (no continuation mark)


def run(
    *body: ir.Item, pacing: tl.Pacing = PACE, grid: tl.Grid = G, seen: dict[int, tuple[int, ...]] | None = None
) -> list[tl.Step]:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    return list(tl.Timeline({"main": u}, pacing, {}, grid=grid, seen={"main": seen or {}}).run("main"))


def test_an_op_runs_in_the_frame_its_virtual_start_falls_in() -> None:
    """The step rule (floor): the VM step at vblank k runs every op whose virtual start is at or after vblank k and
    before vblank k + 1; a timed wait ends at exactly its start plus its time, so the op after a 100 ms wait runs in
    frame 5 (83 400 <= 100 000 < 100 080 us), not at the vblank at or after it."""
    steps = run(
        ir.op("WAIT", 1, time=100, flags=0), ir.op("WAIT", 2, time=0, flags=0), ir.op("WAIT", 3, time=5, flags=0)
    )
    assert (steps[0].us_end, steps[0].end) == (100_000, 5) and (steps[1].us, steps[1].frame) == (100_000, 5)
    assert (steps[2].us_end, steps[2].end) == (105_000, 6)  # 100 080 <= 105 000: the next frame
    assert [G.frame(t) for t in (0, 16_679, 16_680, 33_359)] == [0, 0, 1, 1]
    assert [REF.time(k) for k in (1, 2, 3)] == [16_667, 33_334, 50_000]  # rounded up to the whole us
    assert all(REF.frame(REF.time(k)) == k and REF.frame(REF.time(k) - 1) == k - 1 for k in range(1, 400))


def test_each_wait_kind_ends_by_its_rule() -> None:
    """script.md section 5: a timed wait (WAIT, PAUSE's time) ends at its start plus its duration; a frame yield
    (PAUSE's yields) at the first vblank after its start, the clock taking that vblank's time; a yield loop on a
    condition (WAIT_FX `polled`) at the first vblank at or after its condition, at least one yield after its start;
    any other condition wait (WAIT_FX, VOICE_WAIT) at the virtual time its condition becomes true."""
    pause = ir.op("PAUSE", 1, yields=1, time=5, flags=0)
    timed = run(ir.op("WAIT", 1, time=7, flags=0), pause, ir.op("PAUSE", 2, yields=0, time=5, flags=0))
    assert [(st.us, st.us_end) for st in timed[:3]] == [(0, 7_000), (7_000, 16_680 + 5_000), (21_680, 26_680)]
    fade, polled = _set(20, 0), int(g.WaitFlags.POLLED)
    plain = run(ir.op("WAIT", 1, time=7, flags=0), fade, ir.op("WAIT_FX", 3, target=0, flags=0))
    assert plain[2].us_end == 27_000  # the fade's exact end (its op at 7 ms, 20 ms)
    loop = run(ir.op("WAIT", 1, time=7, flags=0), fade, ir.op("WAIT_FX", 3, target=0, flags=polled))
    assert loop[2].us_end == G.at(27_000) == 33_360  # the first vblank at or after the end
    done = run(ir.op("WAIT", 1, time=7, flags=0), ir.op("WAIT_FX", 3, target=0, flags=polled))
    assert done[1].us_end == G.yields(7_000) == 16_680  # nothing running: still one yield
    voice = run(ir.op("WAIT", 1, time=7, flags=0), _play(2, VOICE), ir.op("VOICE_WAIT", 3, ch=0, flags=0))
    assert voice[2].us_end == 1_007_000  # the voice starts at its op's virtual time and ends its length later


def test_elapsed_time_counts_from_the_virtual_start_never_below_zero() -> None:
    """render.md section 2 / script.md section 5: an effect's elapsed time is the scene time minus its op's virtual
    start, never below zero (its op runs in the step of the vblank before that start); a shake stopped at its own
    start settles from its first tick (the motion manager's first, 4 ms into the session, applied by vblank 1's pass,
    its wait resuming a vblank later: ruling W3-R45), and a save's offset from the vblank (u16 us, formats.toml save
    `position`) restores every virtual start exactly on either grid."""
    start = 7_000
    assert [clock.elapsed(G.time(k), start) for k in (0, 1, 2)] == [0, 9_680, 26_360]
    shake = ir.op(
        "SHAKE", 2, target=0, amplitude=8, segment=ir.imm(1), tick=4, decay=0, angle=0, spread=0, count=0, unit=16,
        distance=0, seed=0, flags=0,
    )  # fmt: skip
    stop = ir.op("SHAKE_STOP", 3, target=0, settle=0)
    steps = run(ir.op("WAIT", 1, time=7, flags=0), _set(0, 0), shake, stop, ir.op("WAIT_FX", 4, target=0, flags=0))
    assert steps[4].us_end == G.yields(G.at(4_000))  # the pass after the one that applies the grid's first tick
    for grid in (G, REF):
        body = (ir.op("WAIT", 1, time=7, flags=0), ir.op("PAUSE", 2, yields=1, time=5, flags=0), _set(30, 0))
        for st in run(*body, ir.op("WAIT_FX", 4, target=0, flags=0), grid=grid):
            offset = st.us - grid.time(st.frame)
            assert 0 <= offset < 1 << 16 and grid.time(st.frame) + offset == st.us


def test_the_oracle_grid_and_the_psp_vblank_run_the_same_ops() -> None:
    """The display-rate adaptation (ruling W3-R22): a session runs on the oracle's grid and on the PSP's vblank; the
    two must execute the identical op sequence (else the conversion fails) and each compared interval's frame
    difference is counted (ours on the PSP less the oracle's)."""
    body = (ir.op("PAUSE", 1, yields=1, time=0, flags=0), ir.op("PAUSE", 2, yields=0, time=100, flags=0))
    ref, psp = run(*body, grid=REF), run(*body, grid=G)
    assert [st.frame for st in ref] == [0, 1, 7] and [st.frame for st in psp] == [0, 1, 6]
    assert tl.display_rate(ref, psp, [(0, 1), (1, 2)]) == {0: 1, -1: 1}
    # a clock read after 600 yields differs by the grids' drift (10 000 ms vs 10 008 ms) and branches otherwise
    dst = ir.Val(g.ValKind.LWORK, 0)
    split = (
        ir.op("PAUSE", 1, yields=600, time=0, flags=0),
        ir.op("CLOCK", 2, dst=dst),
        ir.op("JUMP_IF", 3, a=dst, cmp=int(g.Cmp.GT), b=ir.imm(10_000), target=ir.LabelRef("late")),
        ir.op("WAIT", 4, time=0, flags=0),
        ir.Label("late"),
    )
    with pytest.raises(tl.TimelineError, match="other ops"):
        tl.display_rate(run(*split, grid=REF), run(*split, grid=G), [(0, 0)])


def _play(src: int, asset: ir.AssetRef, ch: int = 0) -> ir.Op:
    return ir.op("VOICE_PLAY", src, asset=asset, ch=ch, volume=256, character=0)


def test_a_message_advances_after_its_voice_and_the_byte_delay() -> None:
    """script.md section 6, ruling W3-R46: the first poll at or after the voice's end (1000 ms; the passes between
    present nothing, so it comes at once) draws the cursor, the advance falls due 10 bytes x 45 ms later and the call
    returns at once there, then the ADV page's form feed (a yield); the oracle's JP bytes in place of the op's."""
    msg = ir.op("MSG", 2, reveal_end=ir.imm(3), voice=VOICE, auto_bytes=10, flags=LINE, pages=1)
    steps = run(_play(1, VOICE), msg)
    assert steps[1].us_end == G.yields(1_000_000 + 450_000)
    assert steps[1].assets.voice == {VOICE.identity}
    jp = tl.Pacing(PACE.lengths, Fraction(45), msg_bytes={("main", 2): 20})
    assert run(_play(1, VOICE), msg, pacing=jp)[1].us_end == G.yields(1_000_000 + 900_000)


def test_a_message_waits_only_for_its_own_or_a_carried_voice_and_voice_wait_is_per_channel() -> None:
    """Ruling W3-R20, script.md section 6 (census a99abe5292620a89:185-188, :271-288, :73-114;
    200e6c0b8c2c7e73:420-441): a BACKLOG_ADD takes the voice played before it, so the waiting message after it does
    not wait for it (unless the backlog is off); a message without wait carries its voice to the next waiting one,
    whose own voice then does not count; VOICE_WAIT waits for its channel's voice and clears the voice no text has
    taken when it is that channel's."""
    long, short = ir.AssetRef("src:v/b:0"), ir.AssetRef("src:v/c:0")
    pace = tl.Pacing(
        {VOICE.identity: Fraction(1000), long.identity: Fraction(2000), short.identity: Fraction(300)}, Fraction(45)
    )

    def msg(src: int, wait: bool) -> ir.Op:
        flags = LINE if wait else 0
        return ir.op("MSG", src, reveal_end=ir.imm(3), voice=None, auto_bytes=10, flags=flags, pages=1)

    page = ir.op("BACKLOG_ADD", 2, page=ir.TextRef("t"))
    bare = G.yields(G.time(1) + 450_000)  # the typing's end (its first poll at once), the delay, the form feed
    voiced = G.yields(1_000_000 + 450_000)
    assert run(_play(1, VOICE), page, msg(3, True), pacing=pace)[2].us_end == bare
    off = ir.op("MODE", 0, mode=int(g.Mode.BACKLOG_OFF), value=1, hold=0)
    assert run(off, _play(1, VOICE), page, msg(3, True), pacing=pace)[3].us_end == voiced
    assert run(_play(1, VOICE), msg(2, False), msg(3, True), pacing=pace)[2].us_end == voiced
    assert run(_play(1, VOICE), msg(2, False), _play(3, long, 1), msg(4, True), pacing=pace)[3].us_end == voiced
    steps = run(_play(1, VOICE), _play(2, short, 1), ir.op("VOICE_WAIT", 3, ch=1, flags=0), msg(4, True), pacing=pace)
    assert steps[2].us_end == 300_000
    assert steps[3].us_end == G.yields(G.yields(300_000) + 450_000)


def _set(fade: int, flags: int) -> ir.Op:
    return ir.op(
        "OBJ_SET",
        1,
        obj=0,
        asset=PIC,
        x=0,
        y=0,
        scale=0x10000,
        angle=0,
        origin_x=0,
        origin_y=0,
        opacity=256,
        key=16,
        blend=0,
        fade=fade,
        flags=flags,
        stop=0,
        stop_new=0,
        free=0,
        start=0,
    )


def test_staged_effects_start_with_their_batch_and_wait_fx_waits_for_them() -> None:
    """render.md section 3.1: under a transition the batch applies at the vblank after the op's step (a commit at
    5 ms runs in frame 0, its batch applies at vblank 1) and the transition's wait ends its time after the op's
    virtual start; WAIT_FX on the object ends with its fade; the picture is in use from its op."""
    commit = ir.Batch(ir.op("COMMIT_FADE", 3, time=500, curve=ir.CurveRef("c"), clear_below=0, frees=0, lead=0))
    wait = ir.op("WAIT", 1, time=5, flags=0)
    steps = run(wait, _set(600, int(g.ObjFlags.STAGED)), commit, ir.op("WAIT_FX", 4, target=0, flags=0))
    assert steps[2].us_end == 505_000  # the transition's own wait
    assert steps[3].us_end == G.time(1) + 600_000  # the fade from the batch's vblank
    assert PIC.identity in steps[1].assets.pictures
    now = run(wait, _set(300, 0), ir.op("WAIT_FX", 4, target=0, flags=0))
    assert now[2].us_end == 305_000


def test_no_skip_trace_measures_no_pacing_and_convert_says_so(tmp_path: object) -> None:
    """Ruling LR-378: a trace folder without a skip trace (a DATA_OUT made with ORACLE_FROM holds none) measures no
    skip pacing - not 0 frames a page - so convert's check names the missing traces instead of a pacing they do not
    keep; a skip trace keeping the profile's pacing passes, one keeping another fails."""
    import json
    from pathlib import Path

    from utsusemi.bgi import tracecheck as tc
    from utsusemi.cli import convert

    assert isinstance(tmp_path, Path)

    def msg(off: int, f0: int) -> str:
        e = {"ev": "cmd", "file": "Main", "off": f"{off:#x}", "token": "0x140", "t0": 0, "t1": 0, "f0": f0, "f1": f0,
             "args": [{"s": "abcd"}, 0, 0, 1, 1], "ops": []}  # fmt: skip
        return json.dumps(e) + "\n"

    assert tc.skip_pacing([])["skip_frames_per_page"] is None
    empty = tmp_path / "empty"
    (empty / "scene" / "auto").mkdir(parents=True)  # an auto trace alone: no skip trace either
    (empty / "scene" / "auto" / "trace.jsonl").write_text(msg(0x10, 0) + msg(0x20, 3), encoding="utf-8")
    assert convert.skip_pacing_check(empty, 1) == [
        f"skip pacing: {empty} holds no skip trace (--traces names the reference's skip traces; inputs without them "
        "convert without --traces)"
    ]
    run = tmp_path / "traces" / "scene" / "skip"
    run.mkdir(parents=True)
    (run / "summary.json").write_text(json.dumps({"pace": "skip"}), encoding="utf-8")
    (run / "trace.jsonl").write_text(msg(0x10, 0) + msg(0x20, 1) + msg(0x30, 2), encoding="utf-8")
    tracefiles.write(run)
    assert convert.skip_pacing_check(tmp_path / "traces", 1) == []
    assert convert.skip_pacing_check(tmp_path / "traces", 2) == [
        "skip pacing: the traces keep 1 frames a page, the profile 2 (bgi.profiles)"
    ]


def test_trace_events_pacing_and_interval_differences(tmp_path: object) -> None:
    """The converter side of T-TRACE on a synthetic trace: events by site, the delay per byte (a message's auto
    advance over its CP932 bytes), the end of typing, the skip pacing, the matching by site and the comparison in
    presented frames with each command's sound load time taken out of the reference's clock (W3-R15 (2), (4))."""
    import json
    from pathlib import Path

    from utsusemi.bgi import tracecheck as tc
    from utsusemi.bgi import traceclock as tclock
    from utsusemi.bgi import tracecompare as tcmp

    assert isinstance(tmp_path, Path)

    def cmd(off: int, token: int, t0: int, f0: int, wait: int, adv: int, load: int = 0) -> str:
        ops: list[dict[str, object]] = []
        if token == 0x140:  # the typing call returns 20 ms after its frame plus the auto advance
            ops = [
                {"n": "gfx0.text_set_auto_advance", "a": [1, adv], "t": t0},
                {"n": "gfx0.text_set_cursor_interval", "a": [500], "t": t0},
                {"n": "gfx2.text_out_styled", "a": [], "t": t0},
                {"n": "gfx0.text_out", "a": [], "t": t0 + 20 + adv},
            ]
        elif load:
            ops = [{"n": "snd.se_load_ex", "a": [24], "t": t0}, {"n": "snd.se_play", "a": [24], "t": t0 + load}]
        args = [{"s": "abcd"}, 0, 0, wait, 1] if token == 0x140 else [100]
        e = {"ev": "cmd", "file": "Main", "off": f"{off:#x}", "token": f"{token:#x}", "t0": t0, "t1": t0 + load,
             "f0": f0, "f1": f0, "args": args, "ops": ops}  # fmt: skip
        return json.dumps(e) + "\n"

    trace = tmp_path / "trace.jsonl"
    trace.write_text(
        cmd(0x10, 0x140, 0, 0, 1, 180) + cmd(0x20, 0x1A5, 300, 18, 0, 0, load=17) + cmd(0x30, 0x140, 434, 19, 1, 180)
    )
    tracefiles.write(tmp_path)
    evs = list(tc.events(trace))
    assert [(e.file, e.off, e.token, e.text_bytes, e.load_ms) for e in evs][:2] == [
        ("main", 0x10, 0x140, 4, 0),
        ("main", 0x20, 0x1A5, None, 17),
    ]
    assert tc.delay_per_byte([trace]) == (Fraction(45), 2, 2)
    assert tc.skip_pacing([trace])["skip_frames_per_page"] == 19
    steps = [
        tl.Step("main", k, src, "MSG", f, f, tl.Assets())
        for k, (src, f) in enumerate(((0x10, 0), (0x20, 30), (0x30, 36)))
    ]
    ms, unmatched = tclock.match(evs, steps)
    assert unmatched == 0 and [(m.off, m.ref_frame) for m in ms] == [(0x10, 0), (0x20, 17), (0x30, 24)]
    # the first message's advance returns at 200 ms, its silent passes' 3.3 ms past the clean one (ruling W3-R46), so
    # the second command runs in the reference's frame 17 on the adjusted clock; 30 frames against those 17, then 6
    # against 7 once the 17 ms load is taken out too (the carried shift, ruling W3-R26 D; the third command starts at
    # 434 ms, the boundary of 433.33 ms its clock jumped to after its one present, ruling W3-R39); both are beyond the
    # tolerance from the first, the re-anchor (ruling W3-R43 B1)
    ivs = tcmp.anchored(ms, lambda a, b: None)
    assert [(iv.diff, iv.offset) for iv in ivs] == [(13, 13), (-1, 12)] and tcmp.failing(ivs, 1) == ivs


def test_pause_holds_its_yields_and_time_and_auto_mode_counts_from_the_end_of_typing() -> None:
    """PAUSE (W3-R15 (1), W3-R22) holds the script for its yields, then its time; an unvoiced waiting message
    advances the byte delay after its typing's end (its first poll at once, the session's first step presenting
    nothing; ruling W3-R46); a voice a message without wait took is carried to the next waiting message (W3-R20); a
    quake ends at its last step."""
    steps = run(ir.op("PAUSE", 1, yields=2, time=5, flags=0), ir.op("WAIT", 2, time=0, flags=0))
    assert steps[0].us_end == G.time(2) + 5_000 and steps[1].frame == 2
    msg = ir.op("MSG", 3, reveal_end=ir.imm(3), voice=None, auto_bytes=10, flags=LINE, pages=1)
    assert run(msg)[0].us_end == G.yields(G.time(1) + 450_000)
    plain = ir.op("MSG", 2, reveal_end=ir.imm(1), voice=None, auto_bytes=0, flags=0, pages=1)
    steps = run(_play(1, VOICE), plain, msg)
    # the message without wait ends at its first poll's vblank and draws there, so the next one's first poll waits
    assert steps[1].us_end == G.time(1) and steps[2].us_end == G.yields(1_000_000 + 450_000)
    quake = ir.op("QUAKE", 4, pattern=0, amplitude=100, frames=4, cycles=3, decay=0, step=16, unit=16, seed=0)
    steps = run(quake, ir.op("WAIT_FX", 5, target=int(g.Target.SCREEN), flags=0))
    assert steps[1].us_end == (4 * 3 - 1) * 16_000


def test_a_movie_runs_its_inventory_length_and_auto_mode_plans_the_default_setting() -> None:
    """W3-R13: the inventory gives every movie its play length (the resolver's lengths, ms), so MOVIE waits it,
    with its lead before and its tail after (W3-R24, STOP B: the movie procedure's timed waits around the movie); the
    planning pacing is the player's default auto setting (spec), BGI's delay per byte at that setting."""
    from utsusemi.bgi import resolve
    from utsusemi.bgi.profiles.subahibi import procedures

    key = "src:data02102.arc/x-0000000000000001:00000000000000aa"
    res = resolve.Resolver.build(
        [resolve.Entry("data02102.arc", "x", (), "movie", "", key, movie_ms=Fraction(2500))], ()
    )
    lengths = resolve.lengths(res)
    assert lengths == {key: 2500}
    movie = ir.op("MOVIE", 1, asset=ir.AssetRef(key), skip=0, lead=200, tail=200)
    steps = run(movie, pacing=tl.Pacing(lengths, Fraction(45)))
    assert steps[0].us_end == 200_000 + 2_500_000 + 200_000
    k = procedures.auto_ms_per_byte(params.RUNTIME_PLAY_PARAMS_AUTO_WAIT_DEFAULT)
    assert k == 45 and procedures.auto_wait_of(k) == params.RUNTIME_PLAY_PARAMS_AUTO_WAIT_DEFAULT
    assert procedures.auto_ms_per_byte(0) == 90 and procedures.auto_ms_per_byte(7) == Fraction(432, 5)


def test_the_backlog_line_of_a_message_for_the_prefixed_byte() -> None:
    """W3-R15 (6): a message joins the backlog line the procedure builds (each message, unless the backlog is off;
    a line-ending message and a line break close it, and so does a page break unless the window was just cleared),
    and auto mode counts the byte the procedure prefixes when the line's first message opens with a bracket."""
    from utsusemi.bgi import textsrc
    from utsusemi.bgi.lower_emit import Folded

    def msg(src: int, end: bool) -> ir.Op:
        flags = int(g.MsgFlags.WAIT) | (int(g.MsgFlags.LINE_END) if end else 0)
        return ir.op("MSG", src, reveal_end=ir.imm(1), voice=None, auto_bytes=0, flags=flags, pages=1)

    off = ir.op("MODE", 6, mode=int(g.Mode.BACKLOG_OFF), value=1, hold=0)
    body = (msg(1, False), msg(2, False), msg(3, True), msg(4, False), msg(5, False), off, msg(7, False))
    u = ir.Unit("main", "0123456789abcdef", body)
    texts = {1: "\u300cab", 2: "cd", 3: "ef", 4: "gh&", 5: "ij", 7: "kl"}
    # a page break before the fifth message closes the line the fourth opened (the fourth did not end a line)
    assert textsrc.line_firsts(u, [Folded(0x50, 0x141, (), 4)], texts) == {2: 1, 3: 1}
    assert textsrc.line_firsts(u, [], texts) == {2: 1, 3: 1, 5: 4}
    # a line break (0x142) closes the line whatever the window (W3-R20 (vii)), so the second opens its own
    assert textsrc.line_firsts(u, [Folded(0x48, 0x142, (), 1)], texts) == {3: 2, 5: 4}
    assert texts[1].startswith(textsrc.INDENT_OPENERS) and not texts[4].startswith(textsrc.INDENT_OPENERS)


def test_a_message_after_a_show_polls_first_at_once_and_the_plate_presents_in_adv() -> None:
    """Rulings W3-R32, W3-R46, W3-R59, script.md section 6: a MSG whose window was shown since the previous MSG (a
    WINDOW_SHOW of a hidden window, whose hand-off ended at a vblank with nothing drawn since) polls first at once and
    ends its instant typing at the next vblank; in ADV with its plate's bit the message procedure presents the name
    plate's frame first, so its first poll waits for the vblank (without the bit, or in NVL, at once); the next MSG
    polls first at the vblank (the previous one's return drew); a show of a shown window changes nothing; a waiting MSG
    clears an ADV page with a form feed only at a line end (the original's handler drops the line end of a text with the
    continuation mark); with no auto delay its call returns at the vblank after the cursor's first picture."""

    def show(at: int) -> ir.Op:
        return ir.op("WINDOW_SHOW", at, fade=148, lead=0, tail=2, **UNFADE)

    def msg(at: int, flags: int = 0) -> ir.Op:
        return ir.op("MSG", at, reveal_end=ir.imm(1), voice=None, auto_bytes=0, flags=flags, pages=1)

    adv = run(show(1), msg(2, PLATE), show(3), msg(4))  # its plate's bit (ruling W3-R59)
    assert [st.end - st.frame for st in adv[:4]] == [9 + 2, 2, 0, 2]
    assert run(show(1), msg(2))[1].end - run(show(1), msg(2))[1].frame == 1  # without it: no plate's frame
    nvl_bit = run(
        ir.op("WINDOW_STYLE", 1, style=int(g.Window.NVL), fade=148, lead=1, tail=1, hold=1), show(2), msg(3, PLATE)
    )
    assert nvl_bit[2].end - nvl_bit[2].frame == 1  # NVL presents no plate
    nvl = run(ir.op("WINDOW_STYLE", 1, style=int(g.Window.NVL), fade=148, lead=1, tail=1, hold=1), show(2), msg(3))
    assert nvl[2].end - nvl[2].frame == 1
    wait, end = int(g.MsgFlags.WAIT), int(g.MsgFlags.WAIT | g.MsgFlags.LINE_END)
    cont, closed = run(msg(1, wait))[0], run(msg(1, end))[0]
    assert cont.us_end == G.time(2)  # the page stays: the line goes on
    assert closed.us_end == G.time(3)  # the form feed's frame yield


def test_a_message_typed_at_a_speed_counts_its_steps_at_its_polls() -> None:
    """Ruling W3-R46 (analysis note A-15 section 2): 25 glyphs at speed 50 (D = 48, F = 150) are shown at step
    24 x 48 + 151 = 1303; each poll counts the whole ms since the call plus one per poll, the polls on the vblanks:
    after a show in NVL the first poll comes at once (the 75th, at vblank 74, reaches 1235 + 75 = 1310), in ADV at the
    next vblank (the plate presented; the 74th, at vblank 74, reaches 1235 + 74 = 1309), so both end 75 frames after
    the call; instant text after a show ends one frame (NVL) or two (ADV, its plate's bit) after it."""
    from utsusemi.bgi.profiles.subahibi import procedures as pr

    pace = tl.Pacing({}, Fraction(45), speeds=pr.speed_table(), text_speed=4)
    show = ir.op("WINDOW_SHOW", 2, fade=0, lead=0, tail=2, **UNFADE)  # its hand-off ends at a vblank, nothing drawn
    fast = ir.op("TEXT_SPEED", 1, override=1, speed=50, auto_wait=tl.KEEP)
    msg = ir.op("MSG", 3, reveal_end=ir.imm(25), voice=None, auto_bytes=0, flags=0, pages=1)
    plated = ir.op(
        "MSG", 3, reveal_end=ir.imm(25), voice=None, auto_bytes=0, flags=PLATE, pages=1
    )  # its plate's bit (W3-R59)
    assert [-(-G.time(k) // 1000) for k in (73, 74)] == [1218, 1235]
    adv = run(fast, show, plated, pacing=pace)
    assert adv[2].end - adv[2].frame == 75
    nvl = ir.op("WINDOW_STYLE", 1, style=int(g.Window.NVL), fade=0, lead=0, tail=0, hold=0)
    steps = run(nvl, fast, show, msg, pacing=pace)
    assert steps[3].end - steps[3].frame == 75
    assert run(nvl, show, msg, pacing=pace)[2].end - run(nvl, show, msg, pacing=pace)[2].frame == 1
    assert run(show, plated, pacing=pace)[1].end - run(show, plated, pacing=pace)[1].frame == 2


def test_window_mode_and_commit_hand_offs_hold_only_where_the_original_does() -> None:
    """Ruling W3-R16, W3-R22: a window op holds its lead yields, its fade (4 ms ticks polled by frame yields) and its
    tail yields only when it changes the window's state (the session starts hidden, in ADV); a style change holds a
    shown window's hide and its own hold, the same style nothing; a mode op holds only when it changes the bit;
    COMMIT_NOW applies its batch at once (W3-R26) and a waiting one ends `tail` frame yields after its change's
    end (W3-R30; a zero-time change: after it applies, as the original's controller presents the end state in the
    pass its change ends in); a message without wait runs on
    at its typing's end, its first poll at once after a pass that presented nothing (ruling W3-R46); a zoom-through
    holds its ms at the turn."""

    def win(name: str, at: int, fade: int = 148) -> ir.Op:
        return ir.op(name, at, fade=fade, lead=2, tail=1, **(UNFADE if name == "WINDOW_SHOW" else {}))

    def style(at: int, s: int) -> ir.Op:
        return ir.op("WINDOW_STYLE", at, style=s, fade=148, lead=2, tail=1, hold=1)

    steps = run(win("WINDOW_HIDE", 1), win("WINDOW_SHOW", 2), win("WINDOW_SHOW", 3), style(4, 0), style(5, 1))
    assert [st.end - st.frame for st in steps[:5]] == [0, 2 + 9 + 1, 0, 0, 2 + 9 + 1 + 1]
    assert [st.end - st.frame for st in run(style(1, 1), win("WINDOW_HIDE", 2))[:2]] == [1, 0]
    pc = int(g.Mode.PLAYER_CONTROL)
    modes = run(*(ir.op("MODE", k, mode=pc, value=v, hold=1) for k, v in ((1, 1), (2, 0), (3, 0), (4, 1))))
    assert [st.end - st.frame for st in modes[:4]] == [0, 1, 0, 1]
    commit = ir.op("COMMIT_NOW", 2, flags=int(g.CommitFlags.WAIT), tail=1)
    assert run(_set(500, int(g.ObjFlags.STAGED)), commit)[1].us_end == G.yields(500_000)  # the vblank after its end
    assert run(_set(0, int(g.ObjFlags.STAGED)), commit)[1].us_end == G.time(1)  # the vblank after it applies
    assert G.time(25) == 417_000  # a change that ends on a vblank: the frame yield runs to the next one
    assert run(_set(417, int(g.ObjFlags.STAGED)), commit)[1].us_end == G.time(26)
    assert run(commit)[0].us_end == 0  # an empty batch does not wait
    plain = ir.op("MSG", 2, reveal_end=ir.imm(1), voice=None, auto_bytes=0, flags=int(g.MsgFlags.INSTANT), pages=1)
    late = run(ir.op("WAIT", 1, time=5, flags=0), plain)[1]  # from mid-frame: its first poll at once
    assert late.us_end == G.time(1)
    move = ir.op(
        "COMMIT_MOVE",
        1,
        mode=int(g.Move.ZOOM_THROUGH),
        time=100,
        curve=ir.CurveRef("c"),
        scale=0,
        hold=10,
        clear_below=0,
        frees=0,
        lead=0,
    )
    assert run(move)[0].us_end == 110_000


def test_the_window_bar_and_a_commit_after_running_changes() -> None:
    """Ruling W3-R17, W3-R23: WINDOW_BAR holds only when it changes the bar bit (on when a session starts): its lead,
    its fade while the window is shown (else none) and its tail, timed waits on the virtual clock (the original's fade
    primitive blocks until its own time; what the reference's ran past it is taken out of its clock), the fade ending
    no sooner than its end state's present at the first vblank after its start, also without time (W3-R34);
    COMMIT_NOW with after_running first waits for the running changes of the objects its batch changes (not their
    shakes: a yield loop), then applies the batch then (W3-R26: no lead)."""

    def bar(at: int, on: int) -> ir.Op:
        return ir.op("WINDOW_BAR", at, on=on, fade=150, lead=5, tail=5)

    show = ir.op("WINDOW_SHOW", 3, fade=148, lead=0, tail=0, **UNFADE)
    steps = run(bar(1, 1), bar(2, 0), show, bar(4, 1), bar(5, 1))
    hidden = G.yields(5_000) + 5_000  # no fade while hidden, but its end state's present at the next vblank
    faded = G.at(hidden + 148_000)  # the show: its fade (the lowering's whole ticks) from its start, polled
    shown = faded + 160_000  # 5 + 150 + 5 ms, whatever the frames
    assert [st.us_end for st in steps[:5]] == [0, hidden, faded, shown, shown]
    staged, after = int(g.ObjFlags.STAGED), int(g.CommitFlags.AFTER_RUNNING | g.CommitFlags.WAIT)
    commit = ir.op("COMMIT_NOW", 3, flags=after, tail=1)
    first = ir.op("COMMIT_NOW", 2, flags=int(g.CommitFlags.AFTER_RUNNING), tail=1)
    steps = run(_set(500, staged), first, _set(100, staged), commit)
    busy = G.yields(500_000)  # the first change runs until its tail
    assert steps[1].us_end == 0 and steps[3].frame == 0
    assert steps[3].us_end == G.yields(G.at(busy) + 100_000)
    shake = ir.op(
        "SHAKE", 2, target=0, amplitude=1, segment=ir.imm(1), tick=4, decay=0, angle=0, spread=0, count=0, unit=16,
        distance=0, seed=0, flags=0,
    )  # fmt: skip
    endless = run(_set(0, 0), shake, _set(100, staged), commit)[3]  # an endless shake does not hold it
    assert endless.us_end == G.yields(100_000)


def test_stub_entry_states_and_primitive_overrun_in_the_trace_check() -> None:
    """Ruling W3-R17 (4): an object op that meets a state the whole-game replay never met at its site marks its step
    as a stub-entry state. W3-R22: a bracketed command's engine primitive that runs past its own time (the snapshot's
    parameter set has none) has the time it ran past it taken out of the reference's clock (in ms, carried, ruling
    W3-R26 D)."""
    from utsusemi.bgi import tracecheck as tc

    shown = ir.op("OBJ_XFADE", 7, obj=0, asset=PIC, origin_x=0, origin_y=0, time=100, flags=0)
    u = ir.Unit("main", "0123456789abcdef", (shown, ir.op("END", 99)))
    clock = tl.Timeline({"main": u}, PACE, {}, {("main", 7): frozenset({True})})  # the replay: always shown there
    assert [st.stub for st in clock.run("main")] == [True, False]  # a session entered here finds it empty
    stall = (("gfx0.obj_tween_full", (0, 0, 0, 0, 0, 0, 0, 300)), ("gfx0.obj_set_param", (0, 0x7FFF0000, 0, 0)))
    # the tween ends 310 ms after its start at 1 ms (no boundary past 301), the parameter set runs 35 ms (two)
    ev = tc.Event("main", 9, 0x288, 0, 400, 0, 0, (300,), None, stall, ((1, 311), (311, 346)))
    assert [(c.adaptation, c.ms) for c in ev.costs()] == [
        ("primitive-overrun", Fraction(10)),
        ("primitive-overrun", Fraction(35)),
    ]


def test_typing_at_a_scene_speed_and_the_page_break() -> None:
    """Rulings W3-R18 (ii), W3-R46: at a typing speed a MSG's typing ends by the poll model (its glyph interval and
    fade, `test_a_message_typed_at_a_speed_counts_its_steps_at_its_polls`); an override with its own
    auto-wait setting (0x125's kind) takes precedence over one without and brings its auto delay; a page break over
    a shown page holds the script a yield plus the whole frames of the speed's form feed before the next page (the
    oracle: before the messages the original's page breaks precede) and marks the page cleared, so a second break
    before anything is typed holds nothing (W3-R22, census a99abe5292620a89:393)."""
    from utsusemi.bgi.profiles.subahibi import procedures as pr

    speeds = pr.speed_table()
    assert speeds[50] == (48, 150, 84) and speeds[54][2] == 48
    assert speeds[4] == speeds[55] == (0, 0, 0) and speeds[0] == (30, 150, 120)
    pace = tl.Pacing({}, Fraction(45), speeds=speeds, text_speed=4, auto_table={2: Fraction(45), 4: Fraction(0)})

    def speed(on: int, value: int, wait: int = tl.KEEP) -> ir.Op:
        return ir.op("TEXT_SPEED", 1, override=on, speed=value, auto_wait=wait)

    def msg(src: int, glyphs: int, flags: int = 0) -> ir.Op:
        return ir.op("MSG", src, reveal_end=ir.imm(glyphs), voice=None, auto_bytes=10, flags=flags, pages=1)

    page = ir.op("PAGE", 3, page=ir.TextRef("u"), select=ir.imm(0))
    steps = run(speed(1, 50), page, msg(4, 25), pacing=pace)
    assert steps[2].end == 75  # its first poll at once (the session's first step presents nothing)
    steps = run(speed(1, 50), page, msg(4, 25, LINE), pacing=pace)
    feed = 1 + 5  # a form feed from a vblank: to the first vblank at or after its 84 ms, 6 frames on
    back = G.time(75) + 450_000  # the advance's return, mid-frame: the ADV form feed a yield loop to its 84 ms's end
    assert steps[2].us_end == G.polled(back, back + 84_000) == G.yields(back, feed + 1)
    # the scene's override (speed 4: instant, auto wait 4: no delay) wins over the 0x145 kind's speed 50: the cursor's
    # first picture at the typing's end presents, the call returns at the next vblank
    steps = run(speed(1, 50), speed(1, 4, 4), page, msg(4, 25, LINE), pacing=pace)
    assert steps[3].us_end == G.yields(G.time(2))
    steps = run(speed(1, 50), speed(1, 4, 4), speed(0, 4, 4), page, msg(4, 25), pacing=pace)
    assert steps[4].end == 75  # its end returns to the 0x145 kind's
    # a second page over the shown one: a yield and the form feed's 84 ms, 5 whole frames, before it; a third one
    # before anything is typed: nothing (the break cleared the page)
    show = ir.op("WINDOW_SHOW", 2, fade=0, lead=0, tail=0, **UNFADE)
    steps = run(show, speed(1, 50), page, msg(4, 1), page, page, msg(5, 1), pacing=pace)
    assert steps[4].frame == steps[3].end + feed and steps[5].frame == steps[6].frame == steps[4].frame

    # the oracle: the original's page break runs where its seen flag is read, where the script falls through its
    # position (before body item 4 here), at the speed in force there, so a later speed change does not reach it; a
    # jump onto the position skips it
    brk = 0x141
    page_break = tl.Pacing({}, Fraction(45), speeds=speeds, text_speed=4, page_breaks=frozenset({("main", brk)}))
    steps = run(show, speed(1, 50), page, msg(4, 1), msg(5, 1), pacing=page_break, seen={4: (brk,)})
    assert steps[4].frame == steps[3].end + feed
    hidden = run(speed(1, 50), page, msg(4, 1), msg(5, 1), pacing=page_break, seen={3: (brk,)})
    assert hidden[3].frame == hidden[2].end  # a hidden window's page break holds nothing
    instant = run(show, speed(1, 50), page, msg(4, 1), speed(1, 4), msg(5, 1), pacing=page_break, seen={4: (brk,)})
    assert instant[5].frame == instant[3].end + feed  # it ran before the speed change: at speed 50
    jump = ir.op("JUMP", 6, target=ir.LabelRef("over"))
    body = (show, speed(1, 50), page, msg(4, 1), jump, ir.Label("over"), msg(5, 1))
    landed = run(*body, pacing=page_break, seen={5: (brk,)})
    assert landed[5].frame == landed[3].end  # landed on, not run

    # ruling W3-R59: a timed form feed (speed 54: 48 ms) is a yield loop on its end, the first vblank at or after its
    # start plus its time, though nothing was drawn in its step (here 30 ms after the message's return, a WAIT between):
    # the original's text primitive draws the feed's levels at its polls; at an instant speed (no form feed time) the
    # presents rule passes its yield at once
    rest = ir.op("WAIT", 6, time=30, flags=0)
    timed = run(show, speed(1, 54), page, msg(4, 1), rest, page, msg(5, 1), pacing=pace)
    assert timed[5].us == G.polled(timed[4].us_end, timed[4].us_end + 48_000) > G.yields(timed[4].us_end, 3)
    instant = run(show, speed(1, 4), page, msg(4, 1), rest, page, msg(5, 1), pacing=pace)
    assert instant[5].us == instant[4].us_end


def test_a_show_counts_its_fade_from_its_own_start() -> None:
    """Ruling W3-R22 (the phase frame dissolves): a window show's fade loop counts its 4 ms ticks from its own
    virtual start, as the reference's counts them from the command, so a show that starts 7 ms into its frame ends
    a frame later than one that starts with its frame (nothing is taken out of the reference's clock for it)."""
    show = ir.op("WINDOW_SHOW", 2, fade=148, lead=0, tail=3, **UNFADE)
    for g_ in (G, REF):
        early, late = run(show, grid=g_)[0], run(ir.op("WAIT", 1, time=7, flags=0), show, grid=g_)[1]
        assert (early.end, late.end) == (8 + 1 + 3, 9 + 1 + 3)  # 148 ms: polled at vblank 9 or 10


def test_a_message_the_reference_ran_without_auto_advance_is_the_players_wait() -> None:
    """A waiting message whose auto advance the reference had off (not yet in auto mode, a99abe5292620a89:209) ended by
    the trace's input: its interval is the player's, not compared, like a choice's, and the command after it is a
    re-anchor of the offsets (ruling W3-R43 B1)."""
    from utsusemi.bgi import tracecheck as tc
    from utsusemi.bgi import traceclock as tclock
    from utsusemi.bgi import tracecompare as tcmp
    from utsusemi.cli import traces

    def msg(t0: int, auto: int) -> tc.Event:
        prims: tuple[tuple[str, tuple[int, ...]], ...] = (
            ("gfx0.text_set_auto_advance", (auto, 180)),
            ("gfx0.text_set_cursor_interval", (500,)),
            ("gfx2.text_out_styled", ()),
        )
        spans = ((t0, t0), (t0, t0), (t0, 1250))
        return tc.Event("main", t0, 0x140, t0, t0 + 1250, 0, 0, (None, 0, 0, 1, 1), 4, prims, spans)

    evs = [msg(0, 0), msg(2000, 1), msg(4000, 1)]
    steps = [tl.Step("main", k, e.off, "MSG", k * 10, k * 10, tl.Assets()) for k, e in enumerate(evs)]
    ms, _ = tclock.match(evs, steps)
    assert [m.manual for m in ms] == [True, False, False]
    assert [traces.why_trace(frozenset(), a, b) for a, b in itertools.pairwise(ms)] == ["player_wait", None]
    first, second = tcmp.anchored(ms, partial(traces.why_trace, frozenset()))
    assert (first.skipped, first.offset) == ("player_wait", None) and second.skipped is None


def test_a_choice_fades_the_window_and_the_next_show_brings_it_back() -> None:
    """Ruling W3-R23 (STOP-1): `choice_fades_window` is a persistent state (a mode bit, not a flag one choice
    consumes); while it is on a CHOICE first holds its lead, fades a shown window out (none when hidden) and holds its
    tail, timed, and the window is faded (its fade's end state presented at the next vblank even without time,
    W3-R34); then it shows a hidden window as WINDOW_SHOW does, still faded. The next
    WINDOW_SHOW of the shown faded window fades it back (its timed lead, fade back and tail); one of a hidden faded
    window makes it opaque at once and shows it as usual; with the state off a choice only shows a hidden window.
    Ruling W3-R24 (deviation 2): the faded mark is not saved and every session starts unfaded, a loaded one too (the
    original's script driver clears it at every start): a session run after one that ended faded holds no fade back."""
    on = ir.op("MODE", 1, mode=int(g.Mode.CHOICE_FADES_WINDOW), value=1, hold=0)
    show = ir.op("WINDOW_SHOW", 3, fade=148, lead=0, tail=2, **UNFADE)
    hide = ir.op("WINDOW_HIDE", 4, fade=148, lead=1, tail=1)

    def choice(at: int) -> ir.Op:
        window = {"fade": 150, "lead": 5, "tail": 5, "show_fade": 148, "show_lead": 0, "show_tail": 2, **NO_OPTIONS}
        return ir.op("CHOICE", at, dst=ir.Val(g.ValKind.LWORK, 0), **window, count=1, options=(ir.TextRef("o"),))

    # the options window without times: its fade in, the earliest input, its fade out and the ADV plate's present each
    # a frame (`test_a_choice_fades_its_options_window_in_and_out_around_the_input` has the original's numbers)
    steps = run(show, on, choice(5), show, show)
    shown = G.yields(G.polled(0, 148_000), 2)
    assert steps[0].us_end == shown and steps[2].us_end == G.yields(shown + 160_000, 4)  # then the player's wait
    assert steps[3].us_end == steps[3].us + 160_000 and steps[4].us_end == steps[4].us
    steps = run(on, choice(5), hide, show, show)  # hidden: its 10 ms and the present, then its own show, still faded
    faded = G.yields(5_000) + 5_000
    assert steps[1].us_end == G.yields(G.yields(G.polled(faded, faded + 148_000), 2), 4)
    plain = G.yields(G.polled(steps[3].us, steps[3].us + 148_000), 2)
    assert steps[3].us_end == plain and steps[4].us_end == steps[4].us  # opaque at once: no fade back
    assert run(choice(5))[0].us_end == G.yields(shown, 4)  # the state off: only the show
    u = ir.Unit("main", "0123456789abcdef", (show, on, choice(5), ir.op("END", 99)))
    clock_ = tl.Timeline(
        {"main": u, "next": ir.Unit("next", "0123456789abcdef", (show, show, ir.op("END", 99)))}, PACE, {}
    )
    assert list(clock_.run("main"))[-2].op == "CHOICE"  # this session ends with the window faded
    again = list(clock_.run("next"))  # the next session (a load starts one) shows the window and holds no fade back
    assert again[0].us_end == shown and again[1].us_end == again[1].us


def test_a_choice_fades_its_options_window_in_and_out_around_the_input() -> None:
    """Ruling W3-R57 (census 8841e50a96ff1b7a:462-527, the choice procedure): after the message window's
    fade and show a CHOICE holds its options window's lead, fade in (the fade's end state presented no sooner than the
    first vblank after its start) and tail; its options are up then (`Step.ready`: the frame its panel starts in), and
    the earliest input comes at the next vblank (`Step.chosen`); its open yields first, passes of the threads that
    take no time where nothing presents (the original's before its save's snapshot and for its encode); after the
    input the hold, the options window's lead, fade out and tail, then in ADV one frame yield (the name plate's clear
    presents) and the close yields (the hand-off in which the icon panel presents); in NVL only the close yields.
    Skip mode holds all of it (a choice stops skip). The choice clears the page, so a page break after it types no
    form feed (:19-20)."""
    from utsusemi.bgi.profiles.subahibi import procedures as pr

    on = ir.op("MODE", 1, mode=int(g.Mode.CHOICE_FADES_WINDOW), value=1, hold=0)
    show = ir.op("WINDOW_SHOW", 2, fade=148, lead=0, tail=2, **UNFADE)
    numbers = {"open_yields": 2, "fade": 150, "lead": 5, "tail": 5, "show_fade": 148, "show_lead": 0, "show_tail": 2}
    options = {"options_fade": 150, "options_lead": 5, "options_tail": 5, "close_hold": 120, "close_tail": 1}
    choice = ir.op(
        "CHOICE", 3, dst=ir.Val(g.ValKind.LWORK, 0), **numbers, **options, count=1, options=(ir.TextRef("o"),)
    )
    shown = G.yields(G.polled(0, 148_000), 2)
    opened = shown + 160_000 + 160_000  # the message window's 5 + 150 + 5 ms, then the options window's
    got = G.yields(opened)
    closed = got + 120_000 + 160_000
    adv = run(show, on, choice)[2]
    assert (adv.ready, adv.chosen, adv.us_end) == (G.frame(opened), G.frame(got), G.yields(closed, 2))
    nvl = ir.op("WINDOW_STYLE", 4, style=int(g.Window.NVL), fade=0, lead=0, tail=0, hold=0)
    assert run(nvl, show, on, choice)[3].us_end == G.yields(closed, 1)
    u = ir.Unit("main", "0123456789abcdef", (show, on, choice, ir.op("END", 99)))
    skipped = list(tl.Timeline({"main": u}, PACE, {}, skip=1).run("main"))[2]
    assert skipped.us == G.time(G.frame(skipped.us))  # it starts at a vblank, as in auto mode, and holds every wait
    assert skipped.us_end - skipped.us == adv.us_end - adv.us
    assert (pr.CHOICE_OPTIONS_FADE_MS, pr.CHOICE_CLOSE_HOLD_MS, pr.CHOICE_CLOSE_TAIL) == (150, 120, 1)

    pace = tl.Pacing({}, Fraction(45), speeds=pr.speed_table(), text_speed=4)
    page = ir.op("PAGE", 5, page=ir.TextRef("u"), select=ir.imm(0))
    speed = ir.op("TEXT_SPEED", 7, override=1, speed=50, auto_wait=tl.KEEP)

    def msg(at: int) -> ir.Op:
        return ir.op("MSG", at, reveal_end=ir.imm(1), voice=None, auto_bytes=10, flags=0, pages=1)

    steps = run(nvl, show, speed, page, msg(6), on, choice, page, msg(8), pacing=pace)
    assert steps[7].frame == steps[6].end  # no page break into the page the choice cleared
    plain = run(nvl, show, speed, page, msg(6), page, msg(8), pacing=pace)
    assert plain[5].frame > plain[4].end  # without the choice: the break and its form feed


def test_a_hand_off_to_a_game_thread_crosses_a_frame_only_when_its_pass_presents() -> None:
    """Ruling W3-R24 (STOP A, MUS_STOP's hold): a hand-off yield to one of the original's own threads (its music
    monitor, its animation manager) takes one pass of its threads, which waits for the vertical blank only when it
    presents: something drawn since the vblank before it (a window's fade drawn to its last step) or an effect still
    running; else it takes no time. A MUS_STOP without wait holds its hold so on a playing channel and nothing on a
    silent one or with wait (then its fade); a PAUSE with `handoff` holds its yields so."""
    from utsusemi.bgi import curves

    mus = ir.AssetRef("src:m/a:0")
    play = ir.op("MUS_PLAY", 1, ch=0, asset=mus, volume=128, fade=0)
    stop = ir.op("MUS_STOP", 2, ch=0, fade=1000, flags=0, hold=1)
    show = ir.op("WINDOW_SHOW", 3, fade=148, lead=0, tail=0, **UNFADE)  # its fade's last step at a vblank, drawn

    def wait(ms: int) -> ir.Op:
        return ir.op("WAIT", 4, time=ms, flags=0)

    assert [st.us_end - st.us for st in run(play, stop)][:2] == [0, 0]  # nothing drawn: the pass does not present
    assert run(stop)[0].us_end == 0  # a silent channel: nothing, no time
    steps = run(show, play, stop)
    drawn = G.polled(0, 148_000)
    assert steps[2].us == drawn and steps[2].us_end == G.yields(drawn)  # drawn in this frame: to the next vblank
    steps = run(show, wait(5), play, stop)  # still in the frame of the draw
    assert steps[3].us_end == G.yields(drawn + 5_000)
    steps = run(show, wait(20), play, stop)  # a vblank passed since: nothing new drawn, no time
    assert steps[3].us_end == steps[3].us
    waited = ir.op("MUS_STOP", 2, ch=0, fade=1000, flags=int(g.StopFlags.WAIT), hold=0)
    assert run(show, play, waited)[2].us_end == drawn + 1_000_000  # with wait: its fade, no hand-off
    zero = curves.curve_ref(0)
    xform = ir.op(
        "XFORM",
        5,
        target=int(g.Target.BACKGROUND),
        x=0,
        y=0,
        scale=0x10000,
        scale_y=0x10000,
        time=100,
        curve_move=zero,
        curve_scale=zero,
        flags=0,
    )
    pause = ir.op("PAUSE", 6, yields=1, time=0, flags=int(g.PauseFlags.HANDOFF))
    steps = run(xform, wait(50), pause)  # an effect still runs: the pass presents
    assert steps[2].us == 50_000 and steps[2].us_end == G.yields(50_000)
    steps = run(xform, wait(150), pause)  # it ended (and nothing was drawn since the vblank before): no time
    assert steps[2].us_end == steps[2].us == 150_000
