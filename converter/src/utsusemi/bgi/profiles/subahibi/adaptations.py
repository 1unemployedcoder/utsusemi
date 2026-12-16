# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work: the conscious differences from the reference the main loop and the owner ruled.
"""The conscious adaptations (`docs/design/testing.md` T-TRACE and T-PIX): each difference from the reference the
port makes on purpose, with the ruling that made it, what it touches (`time`: op times and arguments, which the
converter side of T-TRACE compares; `pixels`: frames, T-PIX; `text`: the shown text) and the ops it covers. A
difference T-TRACE finds is accepted only when an entry that touches `time` covers its op; every other difference
is a finding."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Adaptation:
    """One conscious difference: its id, the ruling, our description, what it touches, the ops it covers."""

    id: str
    ruling: str
    what: str
    touches: frozenset[str]
    ops: frozenset[str] = frozenset()


ADAPTATIONS = (
    Adaptation(
        "camera",
        "design (testing.md T-TRACE, framing H4)",
        "the camera frames each shot of the 480 x 272 screen; the reference shows the whole canvas",
        frozenset({"pixels"}),
        frozenset({"CAMERA"}),
    ),
    Adaptation(
        "layout",
        "design (ADR-0034)",
        "the text is laid out anew for the PSP's faces and windows: pages, rows and name plates differ",
        frozenset({"pixels", "text"}),
        frozenset({"PAGE"}),
    ),
    Adaptation(
        "routing",
        "design (ADR-0023)",
        "each sound is routed by its use and length (clip or stream, its format); the reference plays its files",
        frozenset({"pixels"}),
    ),
    Adaptation(
        "load-latency",
        "W3-R15 (2), W3-R16, W3-R25, W3-R26, W3-R34, W3-R41, W3-R46",
        "the runtime preloads every sound and picture (ADR-0022), so it starts at once; the reference loads it when "
        "the command runs (a bust-shot commit's pictures: its controllers, while the commit waits; a flipbook's "
        "picture: the animation manager, which puts its first pattern's present in the pass of its reply to the "
        "start, so a message typed in that pass presents its first poll there and not in the runtime) and its clock "
        "moves "
        "on by the load time: T-TRACE takes each command's own measured load time, and the controllers' loads a commit "
        "waited through (the background lines of the trace's re-run), out of the reference's clock (exact accounting: "
        "in ms, carried to the reference's next wait that ends at a boundary; a commit's loop on its controllers' "
        "records counts their change from where the batch applied, so a controller's load before its change, a "
        "commit's without wait included, is out of it); where a load ran the script's turn "
        "past the boundary its presenting pass would have ended at, the hand-off pass the reference then ran at once "
        "ends at that boundary on the adjusted clock",
        frozenset({"time"}),
    ),
    Adaptation(
        "primitive-overrun",
        "W3-R20, W3-R22, W3-R23, W3-R26, W3-R30, W3-R33, W3-R34, W3-R36, W3-R37, W3-R55 m5, W3-R61",
        "the runtime's effects and waits end at the times the game's procedures state; the reference's engine "
        "primitives that block until their own time (the filter, and the background's pan and zoom, whose commands "
        "loop on their own motion record while its worker runs the tween, the transition tween, the layer fade, the "
        "timed wait, the snapshot's parameter set, a bust-shot controller's path move or tween, which the commit waits "
        "for, a removal record's fade, which a waiting removal waits for: the background lines of the trace's re-run; "
        "a waiting sprite command's own record's path move: the instruction trace of the trace's re-run) "
        "run on past it, a pass after their end step plus their start's phase in its frame (none to two frames in "
        "the traces, T-TRACE's facts `overrun_frames`): not the game's rhythm: T-TRACE takes the time each such call "
        "ran past its own out of the "
        "reference's clock, in every command (exact accounting, in ms, carried; the transition tween, the layer "
        "fade and the filter present their end state at the first boundary after their start whatever their time, a "
        "frame the runtime holds too when their time ends before it, so only a return past that present is taken "
        "out); a wait the game's procedure loops "
        "itself (its own yields on a counter or a record) is the game's rhythm and is modelled, not taken out. Breaks "
        "where: if the original executable's primitives are frame-stepped like the reference's, the port runs each "
        "transition one or two frames sooner, which cannot be measured (the executable is never run)",
        frozenset({"time"}),
    ),
    Adaptation(
        "hand-off-phase",
        "W3-R23, W3-R26, W3-R31, W3-R43 M1",
        "the original's procedures hand some changes (the window's show and hide, its style, a mode bit, and the "
        "scenario loop a seen flag that differs from the one read before) to the PC "
        "icon panel's thread and wait until it takes them; that thread runs once per frame, so the script sees it one "
        "or two frames later by the threads' order in the frame, machinery the PSP has no counterpart of: the runtime "
        "yields the procedure's own count (one frame per hand-off), and T-TRACE takes the frames beyond the first "
        "that each of the reference's hand-offs took out of its clock (exact accounting, carried; the seen-flag "
        "hand-offs between two matched commands, at most one frame each: more stays in the reference's clock, counted)",
        frozenset({"time"}),
    ),
    Adaptation(
        "silent-pass",
        "W3-R25, W3-R26, W3-R36, W3-R37, W3-R43, W3-R46, W3-R55, W3-R57",
        "a pass of the reference's threads that presents nothing costs its clock 2 ms; where the original hands a "
        "change to one of its own threads (the music stop's monitor, the animation start's manager, a set-up's free of "
        "its slot's animation, a transition's sweep of the slots' animations; a choice's pass before the snapshot for "
        "its save and its save's encode) and that pass "
        "presents nothing, the runtime's hand-off yield takes no time (script.md section 5): T-TRACE takes the "
        "silent pass's ms out of the reference's clock (exact accounting, carried); likewise the animation start's "
        "wait for the manager's reply behind a transition's queue, whose passes crossed boundaries without a "
        "present where the command presented nothing but its own; and a message's typing primitive, polled once per "
        "pass (ruling W3-R46): after a pass that presents nothing the runtime's next poll comes at once, so the "
        "reference's 2 ms passes before its voice's end, before its auto advance falls due and before its return "
        "are taken out per message: the read's own overshoot, the clean advance computed by the same poll model on "
        "the reference's own inputs (its cursor interval among them); the runtime's inputs moving the clean advance "
        "off it leave a remainder, and a message the read does not reproduce, each a finding (ruling W3-R55 B1)",
        frozenset({"time"}),
    ),
    Adaptation(
        "host-pass-tie",
        "W3-R30, W3-R52",
        "the reference's host sometimes runs the script on without the pass the runtime waits for: in skip mode a "
        "pass that presents a message at the same instant as the pass before it, without advancing its clock or its "
        "frame, and in auto mode a plain text call (a line end's form feed) that returns at the ms it was called, with "
        "no pass between (2 of 9 810 line ends in the auto traces; its frame pacing, not the game); the runtime yields "
        "to the next vblank there: the checks take the wait to the next boundary the clean clock makes at each such "
        "event out of the reference's clock (exact accounting, per event, carried)",
        frozenset({"time"}),
    ),
    Adaptation(
        "deadline-late",
        "W3-R23, W3-R43 B2, W3-R55 B2",
        "a wait on a sound's end or the timer's target ends in the runtime at the virtual time its condition becomes "
        "true (script.md section 5); the reference's wait loop ends at the pass that sees it: T-TRACE puts the "
        "deadline at the reference's own (a sound's start plus the length its engine returned, the timer's target) "
        "and takes its own end past it out of its clock (exact accounting, in ms, carried), which its mechanism bounds "
        "(the next pass after a silent one, the next boundary after one that presented: from a ms before to a frame "
        "and a ms after, else a finding); the converter's sound length against the reference's own is checked within "
        "a grain",
        frozenset({"time"}),
    ),
    Adaptation(
        "display-rate",
        "W3-R22, W3-R43 m1, W3-R55 m4",
        "the runtime presents on the PSP's vblank, the reference on its own frame: T-TRACE runs the timeline on the "
        "reference's frame (the oracle's grid); the same session on the PSP's vblank must execute the identical ops "
        "(else the conversion fails), and so must every unit of the whole-game planning run on both grids, and each "
        "compared interval's frame difference between the two grids, but the player's, is counted in the timeline's "
        "facts, the PSP's session given the trace's inputs too (exact accounting, ruling W3-R55 m4)",
        frozenset({"time"}),
    ),
    Adaptation(
        "text-flood-positions",
        "W3-R7",
        "the text-flood's instance positions come from a generator seeded by the site key, fixed per build",
        frozenset({"pixels"}),
    ),
    Adaptation(
        "kohd-leftover-ruby",
        "W3-R8 (B-F5)",
        "the fan translation's leftover Japanese rubies, which match no translated line, are not shown",
        frozenset({"text"}),
    ),
    Adaptation(
        "positioned-text-wrap",
        "W3-R8 (B-F3)",
        "a positioned line too long for its row wraps to the text area's left edge (the original engine's wrap is "
        "not verified)",
        frozenset({"pixels", "text"}),
    ),
    Adaptation(
        "shake-generator",
        "W3-R11",
        "each shake and quake draws from its own generator seeded by the site key (the original seeds once from the "
        "boot clock); their ends are the game's (the counts, the decay, the settle on the motion manager's tick grid: "
        "the ops' docs), which T-TRACE checks (rulings W3-R20, W3-R45)",
        frozenset({"pixels"}),
        frozenset({"SHAKE", "SHAKE_STOP", "QUAKE"}),
    ),
    Adaptation(
        "window-and-background-shakes-drawn",
        "W3-R9 (1)",
        "window and background shakes are drawn; the reference draws nothing for them",
        frozenset({"pixels"}),
        frozenset({"SHAKE"}),
    ),
    Adaptation(
        "masks-on-24-bit-pictures",
        "owner 2026-11-30 (PLAN.md)",
        "a sprite mask applies to a picture without an alpha channel; the reference leaves such a picture unmasked "
        "(analysis note A-5)",
        frozenset({"pixels"}),
    ),
)
