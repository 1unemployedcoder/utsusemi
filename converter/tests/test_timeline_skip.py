# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 4's skip mode (utsusemi.ir.timeline with `skip`) on synthetic IR units, under script.md sections 5 and 7
(rulings W3-R16, W3-R17 (6)): a skipped wait ends at once and the clock does not move; frame yields and hand-off
yields pass by their rules; the effect gate gives visual ops no time; audio is collapsed; a message shows its page
for `skip_frames_per_page` frames; and the comparison with a synthetic skip trace (utsusemi.bgi.skipcheck)."""

from __future__ import annotations

from fractions import Fraction

import tracefiles
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

PIC, VOICE, SE = ir.AssetRef("src:p/a:0"), ir.AssetRef("src:v/a:0"), ir.AssetRef("src:s/a:0")
MOVIE = ir.AssetRef("src:m/a:0")
PACE = tl.Pacing(
    {VOICE.identity: Fraction(1000), SE.identity: Fraction(800), MOVIE.identity: Fraction(5000)}, Fraction(45)
)
G = tl.PSP
WAIT = int(g.MsgFlags.WAIT | g.MsgFlags.LINE_END)  # a waiting message that ends its line


def run(*body: ir.Item, skip: int = 1) -> list[tl.Step]:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    return list(tl.Timeline({"main": u}, PACE, {}, skip=skip).run("main"))


def _msg(src: int, flags: int = WAIT) -> ir.Op:
    return ir.op("MSG", src, reveal_end=ir.imm(3), voice=None, auto_bytes=10, flags=flags, pages=1)


def _set(src: int, fade: int) -> ir.Op:
    return ir.op(
        "OBJ_SET", src, obj=0, asset=PIC, x=0, y=0, scale=0x10000, angle=0, origin_x=0, origin_y=0, opacity=256,
        key=16, blend=0, fade=fade, flags=0, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def test_skip_mode_ends_skipped_waits_at_once_and_keeps_frame_yields() -> None:
    """script.md section 5, the time and condition rows' skip column: WAIT, a gated PAUSE, WAIT_FX, VOICE_WAIT,
    SE_WAIT, a MUS_STOP's fade and WAIT_UNTIL end at once, the clock standing (a transition's time and hold too, but
    for its end state's present: the next test); an ungated PAUSE holds its yields and time (a hand-off the original
    yields in skip mode too); MODE's hold and a window op's frames are held while its fade ends at once; WINDOW_BAR's
    lead and tail end at once, not
    its fade (the original filters it by the effect switch alone); a commit's change takes no time, so COMMIT_NOW
    with wait holds only its tail yields after it applies."""
    gated, plain = int(g.PauseFlags.GATED), 0
    steps = run(
        ir.op("WAIT", 1, time=500, flags=0),
        ir.op("PAUSE", 2, yields=2, time=5, flags=gated),
        _set(4, 300),
        ir.op("WAIT_FX", 5, target=0, flags=0),
        ir.op("SE_PLAY", 6, ch=0, asset=SE, volume=256, pan=0, flags=0),
        ir.op("SE_WAIT", 7, ch=0, fade=0),
        ir.op("MUS_STOP", 8, ch=0, fade=1000, flags=int(g.StopFlags.WAIT), hold=0),
        ir.op("WAIT_UNTIL", 9, time=700, dst=ir.Val(g.ValKind.LWORK, 0)),
    )
    assert all(st.us_end == 0 for st in steps[:-1])  # the clock never moved
    held = run(
        ir.op("PAUSE", 1, yields=2, time=5, flags=plain),
        ir.op("MODE", 2, mode=int(g.Mode.SAVE_ALLOWED), value=1, hold=1),
    )
    assert held[0].us_end == G.time(2) + 5_000 and held[1].us_end == G.time(3)
    show = ir.op("WINDOW_SHOW", 1, fade=148, lead=1, tail=2, unfade=150, unfade_lead=5, unfade_tail=5)
    assert run(show)[0].us_end == G.time(3)  # lead 1 + tail 2 frame yields; the fade at once
    bar = ir.op("WINDOW_BAR", 2, on=0, fade=150, lead=5, tail=5)
    assert run(show, bar)[1].us_end == G.time(3) + 150_000  # the fade held, its lead and tail not
    staged = ir.op(
        "OBJ_SET", 1, obj=0, asset=PIC, x=0, y=0, scale=0x10000, angle=0, origin_x=0, origin_y=0, opacity=256,
        key=16, blend=0, fade=300, flags=int(g.ObjFlags.STAGED), stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip
    commit = ir.op("COMMIT_NOW", 2, flags=int(g.CommitFlags.WAIT), tail=1)
    assert run(staged, commit)[1].us_end == G.time(1)  # its tail after the instant change


def _move(src: int, mode: int, time: int, hold: int = 0) -> ir.Op:
    return ir.op(
        "COMMIT_MOVE",
        src,
        mode=mode,
        time=time,
        curve=ir.CurveRef("c"),
        scale=0x10000,
        hold=hold,
        clear_below=0,
        frees=0,
        lead=0,
    )


def test_a_transition_without_time_holds_its_end_states_present() -> None:
    """Ruling W3-R33 (a): the original's transition tween presents its end state even without time and returns
    after that present (census 20248512667d12f9:337, a tween call per half of the two-half moves,
    :377-408): a COMMIT_FADE, COMMIT_RULE or COMMIT_MOVE whose time is zero (skip mode, the effect gate, or a zero
    time in auto mode) ends at the vblank its batch applies at, two for a two-half move (zoom_through, page_flip)
    with its hold; nothing is drawn since that vblank, so a clickable WAIT after it passes at once (its hand-off
    yield by the presents rule); a timed transition in auto mode ends at its time as before."""
    fade = ir.op("COMMIT_FADE", 1, time=500, curve=ir.CurveRef("c"), clear_below=0, frees=0, lead=0)
    rule = ir.op("COMMIT_RULE", 1, mask=PIC, time=500, curve=ir.CurveRef("c"), soft=0, clear_below=0, frees=0, lead=0)
    zoom, slide = _move(1, int(g.Move.ZOOM_THROUGH), 1000, 10), _move(1, int(g.Move.SLIDE_H), 1000)
    flip = _move(1, int(g.Move.PAGE_FLIP), 1000)
    assert [run(t)[0].us_end for t in (fade, rule, zoom, slide, flip)] == [G.time(k) for k in (1, 1, 2, 1, 2)]
    pause = ir.op("PAUSE", 0, yields=0, time=5, flags=0)  # from 5 ms into frame 0: the vblank after the step
    wait = ir.op("WAIT", 2, time=500, flags=int(g.WaitFlags.CLICKABLE))
    assert [st.us_end for st in run(pause, fade, wait)[1:3]] == [G.time(1), G.time(1)]
    zero = ir.op("COMMIT_FADE", 1, time=0, curve=ir.CurveRef("c"), clear_below=0, frees=0, lead=0)
    u = ir.Unit("main", "0123456789abcdef", (zero, fade, ir.op("END", 99)))
    auto = list(tl.Timeline({"main": u}, PACE, {}).run("main"))
    assert [st.us_end for st in auto[:2]] == [G.time(1), G.time(1) + 500_000]


def test_a_clickable_wait_yields_once_in_skip_mode_by_the_presents_rule() -> None:
    """W3-R28 S4 (a), W3-R32: the original's key-watching wait (0x110, census 7984b8d75d0e287d:149-155)
    yields once before it sees the skip key, a hand-off yield (script.md section 5): to the next vblank when the
    step presents (here after an object's picture is shown), at once when nothing was drawn; a WAIT that watches no
    keys (the quake's) ends at once."""
    clickable = int(g.WaitFlags.CLICKABLE)
    quiet = run(ir.op("WAIT", 1, time=500, flags=clickable), ir.op("WAIT", 2, time=500, flags=0))
    assert [(st.us, st.us_end) for st in quiet[:2]] == [(0, 0), (0, 0)]
    drawn = run(_set(1, 0), ir.op("WAIT", 2, time=500, flags=clickable), ir.op("WAIT", 3, time=500, flags=0))
    assert [st.us_end for st in drawn[1:3]] == [G.time(1), G.time(1)]


def test_a_skipped_message_shows_its_page_for_the_pacing_frames_and_audio_is_collapsed() -> None:
    """script.md section 7: a message, waiting or not, shows its page at once and holds `skip_frames_per_page` frame
    yields (the original draws without typing, presents and yields, census a99abe5292620a89:183, :229-237), paced by no
    voice (skip mode plays none); an ADV page is then cleared without a form feed, a draw of the next step, so a
    hand-off yield there crosses a vblank (MUS_STOP on a playing channel); a page break costs nothing (it clears the
    page without typing, :378-389); a sound effect silent in skip mode is not played; a movie its skip rule lets
    skip mode skip holds nothing, the clock standing."""
    steps = run(ir.op("VOICE_PLAY", 1, ch=0, asset=VOICE, volume=256, character=0), _msg(2), _msg(3, 0), skip=2)
    assert [st.us_end for st in steps[1:3]] == [G.time(2), G.time(4)] and not steps[1].assets.voice
    play = ir.op("MUS_PLAY", 1, ch=0, asset=PIC, volume=256, fade=0)
    stop = ir.op("MUS_STOP", 3, ch=0, fade=1000, flags=0, hold=1)
    assert run(play, _msg(2), stop)[2].us_end == G.time(2)  # the clear drawn at vblank 1: the hand-off crosses
    assert run(play, _msg(2, 0), stop)[2].us_end == G.time(1)  # no clear after a message without wait: at once
    silent = ir.op("SE_PLAY", 1, ch=0, asset=SE, volume=256, pan=0, flags=int(g.SeFlags.SILENT_IN_SKIP))
    assert not run(silent)[0].assets.se
    movie = ir.op("MOVIE", 1, asset=MOVIE, skip=int(g.MovieSkip.ALWAYS), lead=200, tail=200)
    assert run(movie)[0].us_end == 0
    page = ir.op("PAGE", 1, page=ir.TextRef("t"), select=ir.imm(0))
    breaks = tl.Pacing(PACE.lengths, Fraction(45), page_breaks=frozenset({("main", 0x141)}))
    u = ir.Unit("main", "0123456789abcdef", (page, _msg(2, 0), page, _msg(4), ir.op("END", 99)))
    shown = ir.op("WINDOW_SHOW", 0, fade=148, lead=0, tail=0, unfade=0, unfade_lead=0, unfade_tail=0)
    u = ir.Unit("main", "0123456789abcdef", (shown, *u.body))
    got = list(tl.Timeline({"main": u}, breaks, {}, skip=1, seen={"main": {3: (0x141,)}}).run("main"))
    assert [st.us for st in got if st.op == "MSG"] == [0, G.time(1)]  # the page break held nothing


def test_skip_check_matches_a_skip_trace_and_leaves_out_the_key_up_moments(tmp_path: object) -> None:
    """utsusemi.bgi.skipcheck on a synthetic skip trace: the game's own reads of the skip key (its procedures'
    check_skip returns, and a waiting engine primitive that returned before its time ran out, a read of skipping;
    ruling W3-R40), the commands in normal play by them (a command's own first read; without one the game's next read,
    or normal play before the game's first read); the intervals compared in frames (the reference's filter without time
    in skip mode presents its end state at the first boundary after its start, the script's wait as the timeline holds
    it, W3-R34; only a run past it would be the primitive overrun taken out of its clock, `traceclock.Shift` with
    `skip`), an interval that meets a change of the game's read not compared (a key-up moment), the pacing counted over
    the compared intervals."""
    import json
    from pathlib import Path

    from utsusemi.bgi import skipcheck
    from utsusemi.bgi import tracecheck as tc
    from utsusemi.bgi import traceclock as tclock

    assert isinstance(tmp_path, Path)

    def cmd(off: int, token: int, t0: int, t1: int, ops: list[dict[str, object]] | None = None) -> str:
        args = [{"s": "ab"}, 0, 0, 1, 1] if token == 0x140 else [500, 1]
        e = {"ev": "cmd", "file": "Main", "off": f"{off:#x}", "token": f"{token:#x}", "t0": t0, "t1": t1, "f0": 0,
             "f1": 0, "args": args, "ops": ops or []}  # fmt: skip
        return json.dumps(e) + "\n"

    def read(t: int, r: int) -> dict[str, object]:
        return {"n": "sys.check_skip", "a": [], "t": t, "r": r}

    show = [read(31000, 1), {"n": "gfx0.filter_show", "a": [1, 1], "t": 31000}]
    cut = [read(31600, 0), {"n": "sys.wait_time_key", "a": [500, 1, 113], "t": 31600, "t1": 31620}]  # cut at 20 ms
    trace = tmp_path / "trace.jsonl"
    trace.write_text(
        cmd(0x8, 0x110, 30900, 30984) + cmd(0x10, 0x140, 30984, 31000, [read(30984, 1)])
        + cmd(0x20, 0x391, 31000, 31017, show) + cmd(0x30, 0x140, 31017, 31034, [read(31017, 1)])
        + cmd(0x40, 0x140, 31600, 31634, cut) + cmd(0x48, 0x110, 31634, 31634)
        + cmd(0x50, 0x140, 31634, 31650, [read(31634, 1)])
    )  # fmt: skip
    tracefiles.write(tmp_path)
    evs = list(tc.events(trace))
    reads = skipcheck.game_reads(evs)
    assert reads == [(30984, 1), (31000, 1), (31017, 1), (31600, 0), (31620, 1), (31634, 1)]
    starts = skipcheck.normal_starts(evs)  # before the first read; by its own read; 0x48: the next read, skipping
    assert sorted(off for _, off, _ in starts) == [0x8, 0x40]
    assert skipcheck.normal_play(evs, starts) == {("main", 0x8): frozenset({1}), ("main", 0x40): frozenset({1})}
    assert skipcheck.changes(reads) == [(31017, 31600), (31600, 31620)]
    evs = [e for e in evs if e.off != 0x48]
    sites = (
        (0x8, "WAIT", 0),
        (0x10, "MSG", 0),
        (0x20, "FILTER", 1),
        (0x30, "MSG", 2),
        (0x40, "MSG", 3),
        (0x50, "MSG", 4),
    )
    steps = [tl.Step("main", k, src, op, f, f, tl.Assets()) for k, (src, op, f) in enumerate(sites)]
    ms, unmatched = tclock.match(evs, steps, shift=tclock.Shift({}, skip=True, normal=starts))
    ivs = skipcheck.intervals(ms, skipcheck.changes(reads))
    assert unmatched == 0 and [(iv.ours, iv.ref, iv.skipped) for iv in ivs][1:] == [
        (1, 1, None),
        (1, 1, None),  # the filter's 17 ms in the reference end at its end state's present
        (1, 35, "key_up"),  # the game's read changes from 31017 ms to 31600 ms
        (1, 2, "key_up"),  # and again by the wait cut at 31620 ms
    ]
    pace, gaps = skipcheck.pacing(ivs, frozenset({("main", 0x10), ("main", 0x30)}))
    assert pace["msgs"] == 1 and pace["one_frame_ours"] == pace["one_frame_reference"] == 1 and gaps == {0: 1}


def test_a_zero_time_hide_of_a_shown_adv_window_holds_a_frame_and_a_show_none() -> None:
    """Ruling W3-R28 S1: with no time for the fade (skip mode) the original's fade loop still runs one 4 ms tick
    (census a99abe5292620a89:1295-1297); a hide of a shown ADV window presents its cleared page first
    (:622-637), so the tick crosses a vblank, and a style change hides through the same procedure (:714); a show
    presents nothing first (:586-597) and an NVL hide clears no page: no frame of their own beyond lead and tail."""

    def win(name: str, at: int) -> ir.Op:
        return ir.op(name, at, fade=148, lead=1, tail=1, **({"unfade": 150, "unfade_lead": 5, "unfade_tail": 5}
                                                            if name == "WINDOW_SHOW" else {}))  # fmt: skip

    show, hide = run(win("WINDOW_SHOW", 1), win("WINDOW_HIDE", 2))[:2]
    assert show.us_end == G.time(2) and hide.us_end == G.time(5)  # show: lead + tail; hide: lead + tick + tail
    style = ir.op("WINDOW_STYLE", 3, style=int(g.Window.NVL), fade=148, lead=1, tail=1, hold=1)
    changed = run(win("WINDOW_SHOW", 1), style)[1]
    assert changed.us_end == G.time(2 + 4)  # the ADV hide with its tick, then the hold
    nvl = run(ir.op("WINDOW_STYLE", 1, style=int(g.Window.NVL), fade=148, lead=1, tail=1, hold=1),
              win("WINDOW_SHOW", 2), win("WINDOW_HIDE", 3))[2]  # fmt: skip
    assert (nvl.us, nvl.us_end) == (G.time(3), G.time(5))  # an NVL hide: lead + tail only


def test_a_skip_traces_key_up_commands_run_in_normal_play_and_what_they_start_runs_on() -> None:
    """Rulings W3-R38, W3-R40: the oracle's skip-mode session runs in normal play the occurrences the game ran so by its
    own reads of the skip key (`Pacing.normal_play`, from `skipcheck.normal_play`): a WAIT there holds its time, the
    same site's other occurrence does not; a change staged there keeps its time, which a later commit's wait holds in
    skip mode (the original's procedure read the key and stored the time for the commit that runs it)."""
    from dataclasses import replace

    from utsusemi.bgi import skipcheck
    from utsusemi.bgi import tracecheck as tc

    def ev(off: int, t0: int) -> tc.Event:
        return tc.Event("main", off, 0x110, t0, t0, 0, 0, (0,), None, (), ())

    played = skipcheck.normal_play([ev(1, 100), ev(1, 1620), ev(2, 1700)], frozenset({("main", 1, 1620)}))
    assert played == {("main", 1): frozenset({2})}
    v = ir.Val(g.ValKind.LWORK, 1)
    loop = (
        ir.Label("top"),
        ir.op("CALC", 3, dst=v, op_=g.Calc.ADD, a=v, b=ir.imm(1)),
        ir.op("WAIT", 1, time=500, flags=0),
        ir.op("JUMP_IF", 4, a=v, cmp=int(g.Cmp.LT), b=ir.imm(2), target=ir.LabelRef("top")),
        ir.op("END", 99),
    )
    u = ir.Unit("main", "0123456789abcdef", loop)
    steps = list(tl.Timeline({"main": u}, replace(PACE, normal_play=played), {}, skip=1).run("main"))
    waits = [st for st in steps if st.op == "WAIT"]
    assert [w.us_end - w.us for w in waits] == [0, 500_000]  # the second occurrence ran with the key up
    staged = ir.op(
        "OBJ_SET", 5, obj=0, asset=PIC, x=0, y=0, scale=0x10000, angle=0, origin_x=0, origin_y=0, opacity=256,
        key=16, blend=0, fade=300, flags=int(g.ObjFlags.STAGED), stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip
    commit = ir.op("COMMIT_NOW", 6, flags=int(g.CommitFlags.WAIT), tail=1)
    u = ir.Unit("main", "0123456789abcdef", (staged, commit, ir.op("END", 99)))
    pace = replace(PACE, normal_play={("main", 5): frozenset({1})})
    held = list(tl.Timeline({"main": u}, pace, {}, skip=1).run("main"))
    assert held[1].us_end >= 300_000  # the change keeps its time; the commit waits for it in skip mode


def test_a_folded_query_of_skipping_in_normal_play_puts_its_branch_in_normal_play() -> None:
    """Ruling W3-R62 B1 (the skip trace of (9ccb7abf9a94fa6c, 0x9fcc), where the session left the reference's path): the
    game's query of skipping is folded into the `sys.skipping` operand of the JUMP_IF that consumes it (spec
    bgi-coverage.toml 0x12c); where the game's own read there was 0 (the trace's key-up), its branch runs in normal play
    at the same occurrence and takes the reference's way (here the hold at 3), not the skip mode's jump over it."""
    from dataclasses import replace

    from utsusemi.bgi import skipcheck
    from utsusemi.bgi import tracecheck as tc

    def ev(off: int, token: int, t0: int) -> tc.Event:
        return tc.Event("main", off, token, t0, t0, 0, 0, (0,), None, (), ())

    skipping = ir.Val(g.ValKind.SYS, g.SysVal.SKIPPING)
    body = (
        ir.op("JUMP_IF", 2, a=skipping, cmp=int(g.Cmp.NE), b=ir.imm(0), target=ir.LabelRef("over")),
        ir.op("WAIT", 3, time=500, flags=0),
        ir.Label("over"),
        ir.op("WAIT", 4, time=100, flags=0),
        ir.op("END", 99),
    )
    u = ir.Unit("main", "0123456789abcdef", body)
    evs = [ev(1, skipcheck.SKIP_QUERY, 100), ev(3, 0x110, 100), ev(4, 0x110, 600)]
    played = skipcheck.normal_play(evs, frozenset({("main", 1, 100), ("main", 3, 100)}), {"main": u})
    assert played == {("main", 2): frozenset({1}), ("main", 3): frozenset({1})}  # the query's read: its consumer's
    steps = list(tl.Timeline({"main": u}, replace(PACE, normal_play=played), {}, skip=1).run("main"))
    assert [st.src for st in steps if st.op == "WAIT"] == [3, 4]  # the reference's way
    alone = skipcheck.normal_play(evs, frozenset({("main", 1, 100), ("main", 3, 100)}))
    steps = list(tl.Timeline({"main": u}, replace(PACE, normal_play=alone), {}, skip=1).run("main"))
    assert [st.src for st in steps if st.op == "WAIT"] == [4]  # without it: skip mode's jump, off the trace's path


def test_the_skip_check_fails_by_t_traces_criterion() -> None:
    """Ruling W3-R38, W3-R43 B1: each compared interval's closing command fails when its frame offset from the last
    re-anchor is beyond the tolerance; an interval not compared (a key-up moment, or one whose site's ops but the wait
    an adaptation that touches time covers) re-anchors at its closing command."""
    from utsusemi.bgi import skipcheck
    from utsusemi.bgi import traceclock as tclock
    from utsusemi.bgi import tracecompare as tcmp

    def m(ops: tuple[str, ...], ours: int, ref: int, t: int) -> tclock.Match:
        return tclock.Match("main", t, 0x110, ops, ours, t, Fraction(ref * 50, 3), False)

    ms = [m(("WAIT",), 0, 0, 0), m(("WAIT",), 3, 1, 100), m(("WAIT",), 4, 3, 200), m(("MOVIE", "WAIT_FX"), 5, 4, 300),
          m(("WAIT",), 9, 5, 400), m(("WAIT",), 10, 6, 500), m(("WAIT",), 11, 6, 600)]  # fmt: skip
    ivs = skipcheck.intervals(ms, [(450, 480)], frozenset({"MOVIE"}))
    assert [(iv.skipped, iv.offset) for iv in ivs] == [
        (None, 2),  # 3 frames against 1
        (None, 1),  # the interval itself 1 against 2
        (None, 1),
        ("adaptation", None),  # the movie's interval is the adaptation's: its closing command re-anchors
        ("key_up", None),  # the game's read changed within it: a re-anchor
        (None, 1),  # from the last re-anchor
    ]
    assert tcmp.failing(ivs, 1) == [ivs[0]] and skipcheck.covered(ms[3], frozenset({"MOVIE"}))


def test_a_skipped_voice_play_clears_its_channel() -> None:
    """Ruling LR-45 (the runtime's voice op): skip mode plays no voice, and an earlier line's voice is not this line's:
    a VOICE_PLAY in skip mode clears its channel's record, so a voice the key-up moment played stops being in use (and
    a VOICE_WAIT on the channel then waits for nothing); the voice not yet taken stays as it was."""
    from dataclasses import replace

    first = ir.op("VOICE_PLAY", 1, ch=0, asset=VOICE, volume=256, character=0)
    second = ir.op("VOICE_PLAY", 2, ch=0, asset=VOICE, volume=256, character=0)
    u = ir.Unit("main", "0123456789abcdef", (first, second, ir.op("VOICE_WAIT", 3, ch=0, flags=0), ir.op("END", 99)))
    pace = replace(PACE, normal_play={("main", 1): frozenset({1})})  # the first runs with the key up
    steps = list(tl.Timeline({"main": u}, pace, {}, skip=1).run("main"))
    assert steps[0].assets.voice == {VOICE.identity}, "the key-up moment's voice did not play"
    assert not steps[1].assets.voice, "a skipped VOICE_PLAY left the earlier line's voice on its channel"
