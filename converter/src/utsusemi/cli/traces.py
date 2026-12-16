# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The oracle's checks of pass 4 (`docs/design/testing.md` T-TRACE, script.md section 7), run by `utsusemi lower
--align --traces` through `timeline.run`: T-TRACE's converter side on the auto traces (`trace_check`) and the skip
check on the skip traces (`skip_check`), each by T-TRACE's criterion (`bgi.tracecompare`: every compared command's frame
offset from its last re-anchor within the tolerance, ruling W3-R43 B1), T-TRACE with each voiced advance's model voice
end against the reference's own and each deadline's end past it (`traceclock.Shift`, B2), the message timing constants
the auto traces show, the display-rate accounting and the facts (counts and hashes, no game text)."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from fractions import Fraction
from functools import partial
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING

from ..common import JsonObject, JsonValue
from ..ir.threads import ThreadsError
from .timeline import PLAYER_WAITS, hashed, jp_pacing, session, unit_ops, waiting

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..bgi.profiles.subahibi.adaptations import Adaptation
    from ..bgi.tracecheck import Event
    from ..bgi.traceclock import Match, Shift
    from ..bgi.tracecompare import Interval
    from ..bgi.traceinputs import RainDues, Resumes, SeqAnchors, ShakeTicks
    from ..ir.layout import UnitLayout
    from ..ir.timeline import Pacing, Step

# a compared recording: its scene, its choices, its events, the player's text speed it ran at (None: the game's own) and
# the variables its scene was entered with (`traceinputs.state`)
Recording = tuple[str, list[object], list["Event"], int | None, dict[tuple[int, int], int]]
# the trace's inputs to the oracle's session: the rain's redraws, the shakes' ticks, its clock's origin (us), the
# frames its player's waits end at and the frame sequences its session checks against its own (ruling W3-R62)
Given = tuple["RainDues | None", "ShakeTicks | None", int, "Resumes | None", "SeqAnchors | None"]


def recordings(
    paths: Sequence[Path], layouts: Mapping[str, object], counts: Counter[str]
) -> tuple[list[Recording], list[str]]:
    """The traces by scene and player text speed (ruling W3-R43 m4; a trace at a slow speed, ruling W3-R59, is another
    run of its scene, not a cross-check): each is compared once, from its longest recording (the first by path among
    equals); every other recording of it is a determinism cross-check: its commands' sites (file, offset, token) must
    be the compared one's, in order, as far as the shorter runs (a difference fails; their times may differ from the
    first player's wait on, the trace's input). The compared recordings (scene, the trace's choices, the events of the
    laid-out units, the text speed its summary states, `text_speed`, the state its scene was entered with,
    `traceinputs.state`) and the failures; `counts` gets the scenes, the compared runs, the recordings, the
    cross-checks, the traces of no laid-out unit and the compared traces' clock counts (`tracecheck.events`)."""
    from ..bgi import tracecheck, traceinputs

    by: dict[tuple[str, int | None], list[tuple[int, int, list[object], list[Event], Counter[str], Path]]] = {}
    for k, path in enumerate(paths):
        summary = json.loads((path.parent / "summary.json").read_text(encoding="utf-8"))
        scene = str(summary.get("scene", "")).lower()
        counts["recordings"] += 1
        if scene not in layouts:
            counts["traces_without_a_unit"] += 1
            continue
        clock: Counter[str] = Counter()
        evs = [e for e in tracecheck.events(path, clock) if e.file in layouts]
        speed = summary.get("text_speed")
        key = (scene, speed if isinstance(speed, int) else None)
        by.setdefault(key, []).append((-len(evs), k, list(summary.get("choices") or []), evs, clock, path.parent))
    out: list[Recording] = []
    bad: list[str] = []
    for (scene, speed), rs in by.items():
        _, _, choices, evs, clock, folder = min(rs, key=lambda r: (r[0], r[1]))
        counts.update(clock)
        out.append((scene, choices, evs, speed, traceinputs.state(folder)))
        bad += _applied(scene, speed, evs)
        for _, _, _, other, _, _ in (r for r in rs if r[3] is not evs):
            counts["determinism_cross_checks"] += 1
            if any((a.file, a.off, a.token) != (b.file, b.off, b.token) for a, b in zip(evs, other, strict=False)):
                bad.append(f"T-TRACE: two recordings of scene {hashed(scene)} ran other commands (determinism)")
    counts["scenes"] = len({scene for scene, *_ in out})
    counts["compared_runs"] = len(out)
    return out, bad


def _applied(scene: str, speed: int | None, evs: Sequence[Event]) -> list[str]:
    """A trace run at a player text speed (`speed`, written with the scene's state) whose game typed a message before
    its first speed command fails: the game applies the speed it holds at a speed command (an override's own, or the
    player's where one ends, census a99abe5292620a89:441-455), and before it the engine types at the speed
    it set at boot, where the oracle's session types at the player's."""
    from ..bgi import tracecheck

    if speed is None:
        return []
    ends = [k for k, e in enumerate(evs) if e.token in tracecheck.SPEED]
    first = next((k for k, e in enumerate(evs) if e.token == tracecheck.MSG), None)
    if first is not None and (not ends or first < ends[0]):
        return [f"T-TRACE: trace {hashed(scene)} at text speed {speed} types a message before its game applies it"]
    return []


class Tally:
    """A check's facts over its traces (an accumulator fed each trace's intervals and shift, `add`): the counts, the
    intervals (`bgi.tracecompare`), each trace's drift, the shift's ms per adaptation and its boundary waits, the voice
    checks' differences, the checks that fail."""

    def __init__(self) -> None:
        self.counts: Counter[str] = Counter()
        self.found: list[Interval] = []
        self.drifts: list[JsonValue] = []
        self.carried: dict[str, Fraction] = {}
        self.voices: Counter[int] = Counter()
        self.sound_ends: Counter[int] = Counter()
        self.late: Counter[int] = Counter()
        self.checks: list[tuple[str, int, str, Fraction]] = []
        self.stubs: list[JsonValue] = []  # the intervals not compared for a stub-entry state, listed (W3-R17 (4))
        self.opening: Counter[str] = Counter()  # the opening runs' unmatched commands at kept sites by unit hash

    def add(self, scene: str, ivs: list[Interval], shift: Shift) -> None:
        """One trace's intervals and carried shift (`traceclock.Shift`)."""
        from ..bgi import traceclock, traceinputs
        from ..bgi import tracecompare as tcmp

        self.found += ivs
        self.drifts.append({"trace": hashed(scene), **tcmp.drift(ivs, hashed)})
        for a, cost in shift.ms.items():
            self.carried[a] = self.carried.get(a, Fraction(0)) + cost
        self.counts.update(boundary_waits=shift.waits, intervals=len(ivs))
        self.counts.update(f"not_compared_{iv.skipped}" for iv in ivs if iv.skipped)
        self.stubs += [
            {"file_hash": hashed(iv.opens.file), "src": f"{iv.opens.off:#x}", "frames": iv.diff}
            for iv in ivs
            if iv.skipped == "stub_entry_state"
        ]
        self.counts.update({f"seen_gaps_{k}": n for k, n in shift.gaps.items()})
        # the player's waits and how many of the commands after them the session resumed into the reference's frame,
        # or into its place in the cycle of the grid's vblank times (ruling W3-R53)
        waits = [_resumed(iv.opens, iv.closes) for iv in ivs if traceinputs.player_wait(iv.opens)]
        cycle = traceclock.ORACLE.period_us.denominator
        self.counts.update(
            player_waits=len(waits),
            player_waits_at_frame=sum(d == 0 for d in waits),
            player_waits_in_phase=sum(d % cycle == 0 for d in waits),
        )
        self.counts.update({f"msg_advance_{k}": n for k, n in shift.polls.items()})
        self.voices += shift.voices
        self.sound_ends += shift.sound_ends
        self.late += shift.late
        self.checks += shift.checks

    def facts(self, tolerance: int) -> JsonObject:
        """The criterion's facts (`tracecompare.facts`), each trace's drift, the shift's (ruling W3-R26 D: the ms per
        adaptation, the deadlines' absorbed and released ms, ruling W3-R43 B2) and the checks by kind with examples."""
        from ..bgi import tracecompare as tcmp

        kinds: Counter[str] = Counter(k for _, _, k, _ in self.checks)
        examples: dict[str, list[JsonValue]] = {}
        for file, off, kind, ms in self.checks:
            got = examples.setdefault(kind, [])
            if len(got) < 5:
                got.append({"file_hash": hashed(file), "src": f"{off:#x}", "ms": round(float(ms), 1)})
        return {
            **dict(sorted(self.counts.items())),
            **tcmp.facts(self.found, tolerance, hashed),
            "drift": self.drifts,
            "stub_entry_intervals": self.stubs,
            # the traces' commands before their scenes' first ones at sites the units hold, by unit (`tracepath`)
            "opening_run_units": dict(sorted(self.opening.items())),
            "shift_ms": {a: int(self.carried[a]) for a in sorted(self.carried)},
            "checks": {k: {"n": n, "examples": examples[k]} for k, n in sorted(kinds.items())},
            # per sound play the converter's length less the one the reference's engine returned, and per absolute
            # deadline the reference's own end past its own (ms, floor; ruling W3-R55 B2)
            "sound_end_converter_less_reference_ms": {str(d): n for d, n in sorted(self.sound_ends.items())},
            "deadline_late_reference_ms": {str(d): n for d, n in sorted(self.late.items())},
        }


# The per-event checks that fail (`traceclock.Shift.checks` by kind; rulings W3-R43 B2, W3-R55 B1, B2); a seen-flag
# gap's frames beyond one per hand-off stay in the reference's clock, for the comparison (W3-R43 M1), not a failure
FAILING = (
    ("voice-end", "voiced advances whose model voice end is beyond the voice tolerance of the reference's own"),
    ("sound-end", "sound plays whose converter length is beyond the voice tolerance of the one the reference returned"),
    ("msg-unreproduced", "messages whose return the reference-side poll model does not reproduce"),
    ("msg-remainder", "message typings or advances the runtime's inputs move off the read's own (a remainder)"),
    ("msg-late", "message advances whose booked overshoot is beyond a grain and a frame"),
    ("deadline-late", "absolute deadlines the reference's own end passed outside its mechanism (-1 ms to a frame + 1)"),
)


def failures(name: str, doc: JsonObject) -> list[str]:
    """A check's failures from its facts: the commands beyond the tolerance from their last re-anchor (ruling W3-R43
    B1) and each failing per-event check (`FAILING`)."""
    findings = doc["findings"]
    checks = doc["checks"]
    assert isinstance(findings, int) and isinstance(checks, dict)
    bad = [f"{name}: {findings} matched commands lie beyond the tolerance from their last re-anchor"] * bool(findings)
    bad += [f"{name}: {_n(checks[kind])} {what}" for kind, what in FAILING if kind in checks]
    return bad


def _n(entry: JsonValue) -> int:
    assert isinstance(entry, dict)
    n = entry["n"]
    assert isinstance(n, int)
    return n


def on_path(
    name: str, run: tuple[str, list[Event], list[Step], list[Match]], game: Game, kept: frozenset[tuple[str, int]],
    tally: Tally,
) -> list[str]:  # fmt: skip
    """A trace's failures where its session left the reference's path or was entered with a state the whole-game
    replay never enters its scene with (`bgi.tracepath`, ruling W3-R62 B1, M1; `run`: its scene, its commands, its
    session's steps and the matches; `kept`: the sites the laid-out units hold an op for); the facts to `tally`."""
    from ..bgi import tracepath

    scene, evs, steps, ms = run
    bad, opening = tracepath.departed(name, scene, evs, ms, kept, tally.counts, hashed)
    tally.opening += opening
    entries = game.reach.entries.get(scene, frozenset()) if game.reach is not None else frozenset()
    return bad + tracepath.state_failures(name, scene, steps, ms, entries, tally.counts, hashed)


def kept_sites(layouts: Mapping[str, UnitLayout]) -> frozenset[tuple[str, int]]:
    """The sites (unit, source offset) the laid-out units hold an op for."""
    return frozenset((n, o.src) for n, ul in layouts.items() for o in unit_ops(ul.unit) if o.src is not None)


def why_trace(timed: frozenset[str], a: Match, b: Match) -> str | None:
    """Why T-TRACE does not compare the interval `a` opens (`tracecompare.Why`): the player's time (a choice, a menu, a
    wait for a click, or a message the reference ran with its auto advance off: not yet in auto mode,
    a99abe5292620a89:209),
    a state the whole-game replay never reaches at its site (ruling W3-R17 (4)), or an adaptation that touches time
    covering every op of its site but the wait (`timed`); None: compared."""
    from ..bgi import skipcheck

    if set(a.ops) & set(PLAYER_WAITS) or a.manual:
        return "player_wait"
    if a.stub:
        return "stub_entry_state"
    return "adaptation" if skipcheck.covered(a, timed) else None


def trace_check(
    game: Game,
    layouts: Mapping[str, UnitLayout],
    pacing_en: object,
    data_jp: Path,
    start: frozenset[tuple[str, int]] = frozenset(),
) -> tuple[JsonObject, list[str]]:
    """T-TRACE, the converter's side (testing.md): per scene (`recordings`) the JP-paced timeline of its auto trace's
    scene on the oracle's grid (the reference's frame, ruling W3-R22) against the trace, matched by site, by T-TRACE's
    criterion (the module text); the messages' byte counts against the ones the trace's auto advance implies; the same
    session on the PSP's vblank executes the same ops, and its intervals' frame differences are counted (the
    display-rate adaptation). Each session and the reference's seen-flag reads start with the flags `start` (the
    traces' state input, W3-R31)."""
    from ..bgi import msgpolls, seen, tracecheck, traceclock
    from ..bgi import tracecompare as tcmp
    from ..bgi.profiles.subahibi import procedures
    from ..bgi.traceinputs import player_wait
    from ..gen import tests as gt
    from ..ir import timeline as tl

    assert isinstance(pacing_en, tl.Pacing)
    pacing = jp_pacing(game, layouts, pacing_en)
    oracle = tl.Grid(Fraction(1_000_000, gt.CHECK_T_TRACE_REFERENCE_FPS))  # the reference's frame (us)
    tol = gt.CHECK_T_TRACE_TIME_TOLERANCE_FRAMES
    why = partial(why_trace, _timed())
    auto = tracecheck.trace_files(data_jp, "auto")
    (measured, bad), sounds = msgpolls.check(auto, pacing.msg_glyphs or {}), sound_lengths(layouts, pacing)
    tally, rate, sites, over = Tally(), Counter[int](), set[tuple[str, int]](), Counter[tuple[str, int]]()
    loads = bytes_differ = 0
    scenes, bad2 = recordings(auto, layouts, tally.counts)
    kept = kept_sites(layouts)
    for scene, choices, evs, speed, variables in scenes:
        own = tracecheck.trace_delay(evs)  # the trace's own auto setting (its commonest delay per byte)
        if own is not None and procedures.auto_wait_of(own) is None:
            tally.counts["traces_with_an_unknown_setting"] += 1
            continue
        paced = replace(pacing, delay_per_byte_ms=own or pacing_en.delay_per_byte_ms)
        paced = paced if speed is None else replace(paced, text_speed=speed)  # its own text speed (ruling W3-R59)
        run = partial(session, game, layouts, paced, oracle, scene, (choices, start, 0, variables), len(evs))
        shift = traceclock.Shift(sounds, glyphs=pacing.msg_glyphs, reads=seen.Reads(game.flows, start))
        try:
            steps, ms, unmatched, shift, given = _matched(evs, run, shift)
        except (tl.TimelineError, ThreadsError) as err:  # the session's own rule does not fit the trace's inputs
            bad.append(f"T-TRACE: trace {hashed(scene)}: {err}")
            continue
        bad += on_path("T-TRACE", (scene, evs, steps, ms), game, kept, tally)
        ivs = tcmp.anchored(ms, why)
        # the same session on the PSP's vblank, given the trace's inputs too, its frames counted over the compared
        # intervals the player's time does not open (ruling W3-R55 m4)
        psp = session(game, layouts, paced, tl.PSP, scene, (choices, start, 0, variables), len(evs), on_psp(given))
        pairs = [(iv.opens.step, iv.closes.step) for iv in ivs if iv.skipped is None and not player_wait(iv.opens)]
        try:
            rate += tl.display_rate(steps, psp, pairs)
        except tl.TimelineError as err:
            bad.append(f"T-TRACE: trace {hashed(scene)}: {err}")
        sites.update((e.file, e.off) for e in evs)
        loads += sum(e.load_ms for e in evs)
        over += tracecheck.overrun_frames(evs)
        reads = shift.reads
        assert reads is not None
        tally.counts.update(seen_handoffs_reference=reads.handoffs, seen_ways=reads.ways, traces=1)
        tally.counts.update(commands=len(evs), matched=len(ms), unmatched=unmatched)
        with_bytes, differ = _msg_bytes(evs, pacing.msg_bytes or {}, own or pacing_en.delay_per_byte_ms)
        tally.counts["msgs_with_bytes"] += with_bytes
        bytes_differ += differ
        tally.add(scene, ivs, shift)
    doc: JsonObject = {
        "comparison": COMPARISON,
        "tolerance_frames": tol,
        "voice_tolerance_ms": str(traceclock.VOICE_TOLERANCE),
        "late_bound_ms": str(traceclock.LATE_BOUND),
        "reference_fps": gt.CHECK_T_TRACE_REFERENCE_FPS,
        "load_latency_ms": loads,  # the sound and picture load time taken out of the reference's clock (W3-R15 (2))
        **measured,
        # the display-rate adaptation (W3-R22): per compared interval, its frames on the PSP's vblank less the oracle's
        "display_rate_frames": {str(d): n for d, n in sorted(rate.items())},
        "adaptations": [
            {"id": a.id, "ruling": a.ruling, "touches": list[JsonValue](sorted(a.touches))} for a in _adaptations()
        ],
        "sites_timed": len(sites),  # distinct command sites the auto traces time (start and end on the clock)
        # per tween and layer fade call, the frames it ran past its end state's present (-1: before; ruling W3-R55 m5)
        "overrun_frames": {
            p: {str(k): n for (q, k), n in sorted(over.items()) if q == p} for p in tracecheck.PRESENTS_END
        },
        "msg_bytes_differ": bytes_differ,
        **tally.facts(tol),
        "voice_end_model_less_reference_ms": {str(d): n for d, n in sorted(tally.voices.items())},
    }
    bad += bad2 + failures("T-TRACE", doc)
    if bytes_differ:
        bad.append(f"T-TRACE: {bytes_differ} messages count other bytes than the reference's auto advance implies")
    return doc, bad


COMPARISON = (
    "frames of the reference's 1000 / fps grid: ours in the frame each op's virtual start falls in (the oracle's grid, "
    "W3-R22), the reference's events in the frame they run in on its clock adjusted by the carried shift (its "
    "machinery taken out in ms and carried to its next wait that ends at a boundary, W3-R26 D); every compared "
    "command at its frame offset from the last re-anchor (the trace's first matched command, the end of an interval "
    "not compared), ours less the reference's, within the tolerance (W3-R43 B1)"
)


def _timed() -> frozenset[str]:
    """The ops of the conscious adaptations that touch time."""
    return frozenset(op for a in _adaptations() if "time" in a.touches for op in a.ops)


def _adaptations() -> tuple[Adaptation, ...]:
    from ..bgi.profiles.subahibi.adaptations import ADAPTATIONS

    return ADAPTATIONS


def skip_check(
    game: Game,
    layouts: Mapping[str, UnitLayout],
    pacing_en: object,
    data_jp: Path,
    frames: int,
    start: frozenset[tuple[str, int]] = frozenset(),
) -> tuple[JsonObject, list[str]]:
    """The timeline's skip-mode run (script.md section 7, ruling W3-R17 (6); `bgi.skipcheck`): per scene
    (`recordings`) its skip trace's scene in skip mode with `frames` frames per page (the skip traces' measured
    `skip_frames_per_page`), the JP pacing and the trace's choices and normal-play moments on the reference's frame
    grid, against the trace: the messages' pacing on both clocks and the intervals by T-TRACE's criterion (the module
    text; ruling W3-R38); the intervals not compared, by reason."""
    from ..bgi import seen, skipcheck, tracecheck, traceclock
    from ..gen import tests as gt
    from ..ir import timeline as tl

    assert isinstance(pacing_en, tl.Pacing)
    pacing = jp_pacing(game, layouts, pacing_en)
    oracle = tl.Grid(Fraction(1_000_000, gt.CHECK_T_TRACE_REFERENCE_FPS))
    units = {name: ul.unit for name, ul in layouts.items()}
    waits = frozenset(
        (n, o.src)
        for n, u in units.items()
        for o in unit_ops(u)
        if o.name == "MSG" and waiting(o) and o.src is not None
    )
    tally, gaps, timed, kept = Tally(), Counter[int](), _timed(), kept_sites(layouts)
    scenes, bad = recordings(tracecheck.trace_files(data_jp, "skip"), layouts, tally.counts)
    for scene, choices, evs, _, variables in scenes:
        # the game's own reads of the skip key: the commands in normal play (ruling W3-R40)
        reads, starts = skipcheck.game_reads(evs), skipcheck.normal_starts(evs)
        normal = skipcheck.normal_play(evs, starts, units)
        played = replace(pacing, normal_play=normal)
        run = partial(session, game, layouts, played, oracle, scene, (choices, start, frames, variables), len(evs))
        shift = traceclock.Shift({}, skip=True, reads=seen.Reads(game.flows, start), normal=starts)
        try:
            steps, ms, unmatched, shift, _ = _matched(evs, run, shift)
        except (tl.TimelineError, ThreadsError) as err:  # the session's own rule does not fit the trace's inputs
            bad.append(f"skip check: trace {hashed(scene)}: {err}")
            continue
        bad += on_path("skip check", (scene, evs, steps, ms), game, kept, tally)
        assert shift.reads is not None
        ivs = skipcheck.intervals(ms, skipcheck.changes(reads), timed)
        pace, gap = skipcheck.pacing(ivs, waits)
        tally.counts.update(pace)
        gaps += gap
        tally.counts.update(normal_play=sum(len(v) for v in normal.values()), seen_ways=shift.reads.ways, traces=1)
        tally.counts.update(commands=len(evs), matched=len(ms), unmatched=unmatched)
        tally.add(scene, ivs, shift)
    msgs = tally.counts.pop("msgs", 0)
    ours, ref = tally.counts.pop("frames_ours", 0), tally.counts.pop("frames_reference", 0)
    doc: JsonObject = {
        "frames_per_page": frames,
        "tolerance_frames": gt.CHECK_T_TRACE_TIME_TOLERANCE_FRAMES,
        **tally.facts(gt.CHECK_T_TRACE_TIME_TOLERANCE_FRAMES),
        "msgs": msgs,
        "msgs_per_frame": {
            "ours": round(msgs / ours, 3) if ours else 0,
            "reference": round(msgs / ref, 3) if ref else 0,
        },
        "frames": {"ours": ours, "reference": ref},
        "after_a_waiting_msg_differs": {str(d): n for d, n in sorted(gaps.items())},
    }
    return doc, bad + failures("skip check", doc)


def _resumed(a: Match, b: Match) -> int:
    """The frames by which the session's resume after the player's wait `a` misses the reference's (`b` the command
    after it): at a choice whose input the trace shows, the input's frame (ruling W3-R55 M2), else `b`'s."""
    return b.ref_frame - b.ours_frame if a.wait is None else a.wait[3] - a.wait[2]


def on_psp(given: Given) -> Given:
    """The trace's inputs to the oracle's session for its run on the PSP's vblank (the display-rate accounting, ruling
    W3-R55 m4): the rain's redraws and the shakes' ticks as they are (anchored at the commands, frames after the one
    each starts in) and the clock's origin at the PSP's vblank at or before it; the player's waits end at their own
    (the reference's resumes are frames of the oracle's grid, and the intervals the player's time opens are not
    counted)."""
    from ..ir import timeline as tl

    dues, ticks, origin, _, seqs = given
    return dues, ticks, tl.PSP.time(tl.PSP.frame(origin)), None, seqs


def _matched(
    evs: list[Event], run: Callable[[Given], list[Step]], shift: Shift
) -> tuple[list[Step], list[Match], int, Shift, Given]:
    """A trace's commands `evs` matched to the oracle's session of its scene (`run`, given the reference's rain redraws
    and its shakes' ticks, or None, its clock's origin, us, and the frames its player's waits end at, or None) with the
    carried shift `shift`. The session's clock starts where the reference's engine clock stood, so that its vblanks
    fall in the reference's 3-frame cycle of whole-ms instants (17, 17, 16 ms) as the reference's do (ruling W3-R52):
    at the vblank of the frame its first command starts in on the adjusted clock, and where its first matched command
    then falls in another frame than the reference's, it runs anew from the frame that puts them together; so after
    each of the player's waits, which it ends where the next matched command starts in the reference's frame, or behind
    the reference's clock in that frame's place in the cycle (`traceinputs.resumes`, ruling W3-R53). Where the trace
    shows the rain or a shake, its redraws and ticks on the adjusted clock, anchored at the matched commands, are given
    to the session, and where it shows a frame sequence, the sequence, which the session checks against its own (its
    frames are its own, ruling W3-R62), and the commands matched anew with a fresh shift (`traceinputs.dues`,
    `traceinputs.shake_ticks`, `traceinputs.seq_anchors`, rulings W3-R40, W3-R45, W3-R59). The steps, the matches, the
    commands unmatched, the shift and the inputs the session was given."""
    from ..bgi import traceclock, traceinputs
    from ..bgi.tracecheck import frame_of

    oracle = traceclock.ORACLE
    k = frame_of(evs[0].instant(evs[0].t0)) if evs else 0
    given: Given = (None, None, oracle.time(k), None, None)
    steps = run(given)
    ms, unmatched = traceclock.match(evs, steps, shift=shift)
    behind = ms[0].ref_frame - ms[0].ours_frame if ms else 0
    away = any(traceinputs.player_wait(a) and _resumed(a, b) for a, b in pairwise(ms))
    if shift.redraws or shift.ticks or shift.sequences or behind or away:
        dues = traceinputs.dues(evs, ms, shift.redraws) if shift.redraws else None
        ticks = traceinputs.shake_ticks(evs, ms, shift.ticks) if shift.ticks else None
        seqs = traceinputs.seq_anchors(evs, ms, shift.sequences) if shift.sequences else None
        given = (dues, ticks, oracle.time(k + behind), traceinputs.resumes(evs, ms, steps) or None, seqs)
        steps, shift = run(given), shift.fresh()
        ms, unmatched = traceclock.match(evs, steps, shift=shift)
    return steps, ms, unmatched, shift, given


def sound_lengths(layouts: Mapping[str, UnitLayout], pacing: Pacing) -> dict[tuple[str, int], Fraction]:
    """Each sound command's sound length (ms) by its site (unit, source offset): the anchors of the absolute deadlines
    T-TRACE compares (`traceclock.Shift`, ruling W3-R23)."""
    from ..ir import model as ir

    out: dict[tuple[str, int], Fraction] = {}
    for name, ul in layouts.items():
        for it in ul.unit.body:
            for o in it.ops() if isinstance(it, ir.Batch) else [it] if isinstance(it, ir.Op) else []:
                asset = o["asset"] if o.name in ("SE_PLAY", "VOICE_PLAY") else None
                if isinstance(asset, ir.AssetRef) and o.src is not None and asset.identity in pacing.lengths:
                    out[(name, o.src)] = pacing.lengths[asset.identity]
    return out


def _msg_bytes(evs: Sequence[object], jp: Mapping[tuple[str, int], int], k: Fraction) -> tuple[int, int]:
    """The waiting messages whose auto advance the trace shows, and how many of them count other bytes than the
    JP pacing gives (`jp_bytes`), at the trace's delay per byte `k`."""
    from ..bgi import tracecheck

    n = differ = 0
    for e in evs:
        assert isinstance(e, tracecheck.Event)
        adv = e.prim(tracecheck.AUTO_ADVANCE)
        if e.token == tracecheck.MSG and adv and adv[:1] == (1,) and (e.file, e.off) in jp:
            n += 1
            differ += Fraction(adv[1]) != jp[(e.file, e.off)] * k
    return n, differ
