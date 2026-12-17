# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (pictures, tones and text built here from numbers, the pinned OFL faces).
"""T-SAVE-RT (docs/design/testing.md): a save taken while the session waits in a resumable op, loaded into a fresh
session after a fresh boot, continues as the uninterrupted run (INV-SCR-3, script.md section 10). The C host build
(engine/tests/test_play.c `hostrun ... <save at>`) runs a synthetic package the converter's back end writes, quick-saves
and saves the system data on dlg's in-memory card at the n-th resumable op whose wait a frame meets, boots everything
anew but the card, loads the system data, starts a fresh session, quick-loads into it and runs on; for every such op
of every scenario, in auto and click mode (and with the loader reading only every fifth frame, so the resume's reads
of the call stack's blocks and the scene's tracks stall), the remaining trace (every op's name, virtual start and end),
the state every later resumable op captures (the save's own sections: the position, the scene with the session's
timing state, the info), the window's text at every message (its page rebuilt from the ops before the resume op) and
the backlog's voices at the end (the line open at the save keeping the voices its messages took before the resume op,
INV-TXT-1) equal the uninterrupted run's. The one exception is the design's (ADR-0050): the line's voice restarts from
its beginning at a load, so where it was played before the resume op the session keeps the restarted voice's later end
(the captures) and auto mode's advance waits for it. The save scenario holds resumable ops that start between vblanks,
while the original's own threads hold state (a removal record, the animation queue, a running flipbook, a shake or a
sway on the motion manager's tick grid, the rain's redraws, a frame sequence), with the step presenting at the op's
start and without, inside a called unit, with a staged batch pending and effects running; the converter's timeline
counts those states over the same session (`Timeline.resumable`). The packages are production builds (ruling LR-35):
the site tables hold only the ops whose kind has a site key, a CALL's keying its return point (kind 7), so the saves
inside the called unit are taken at depth one; and each unit's key table keys what its saves can name (`ir.saves`): the
picture and the sound the called unit starts before it returns are live at the caller's later waits, which name
neither, and a capture that cannot key them offers no save there."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from test_play_hostrun import _package
from utsusemi.cli.hostrun import (
    LIN,
    ONE,
    SCENES,
    STAGED,
    Body,
    Scene,
    clip,
    ident,
    mask,
    obj,
    pacing,
    pages,
    picture,
    track,
    window,
)
from utsusemi.cli.synthpkg import RATE
from utsusemi.common import runner
from utsusemi.gen import ops as g
from utsusemi.ir import clock, saves, threads
from utsusemi.ir import model as ir
from utsusemi.ir.clock import first_offered
from utsusemi.ir.timeline import Timeline

ROOT = Path(__file__).resolve().parents[2]
RESUMABLE = frozenset({"MSG", "CHOICE", "MENU", "WAIT", "WAIT_CLICK"})
WAIT = int(g.MsgFlags.WAIT)
LINE = int(g.MsgFlags.LINE_END)


@pytest.fixture
def short_dir() -> Iterator[Path]:
    """A folder whose files' paths fit the runtime's path limit (io.h US_IO_PATH_BYTES): pytest's are longer."""
    with tempfile.TemporaryDirectory(prefix="us-") as d:
        yield Path(d)


@pytest.fixture(scope="module")
def test_play(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("engine-check")
    cmd = [
        str(runner.resolve("gmake")),
        "-s",
        f"-j{os.cpu_count() or 1}",  # the engine's sources side by side
        "-f",
        str(ROOT / "tools" / "engine-check.mk"),
        f"OUT={out}",
        f"{out}/host/test_play",
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return out / "host" / "test_play"


# ---- the save scenario ----------------------------------------------------------------------------------------------


def save_scene() -> Scene:
    """Resumable waits in the states a save must carry: between vblanks, a running flipbook, a removal's record and the
    animation queue, a shake and a sway on the tick grid, a staged batch, a running tween and a filter's fade, the
    rain's redraws, a frame sequence, a looping track, messages on an NVL page with a choice between them, waits
    inside a called unit."""
    s = Scene([])
    s.assets.extend([picture("bg0", "bg", 1), picture("o0", "obj", 3), picture("o1", "obj", 4)])
    s.assets.extend([mask("mask", 5), picture("seq", "bg", 7, frames=4, fps=12)])
    s.assets.append(picture("flip", "obj", 9, frames=3, frame_ms=70))
    s.flipbooks[ident("flip")] = 70
    s.assets.append(track("loop", True))
    s.tracks[ident("loop")] = None
    s.sequences[ident("seq")] = 12
    b = Body()
    b("BG_SET", asset=ir.AssetRef(ident("bg0")))
    b("COMMIT_FADE", time=60, curve=LIN, clear_below=1, frees=0, lead=0)
    b("WAIT", time=7, flags=0)  # the next wait starts between vblanks
    b("WAIT", time=40, flags=0)
    b("OBJ_SET", **obj(2, "flip", fade=40, start=1))
    b("WAIT", time=100, flags=0)  # a running flipbook
    b("PARTICLES", kind=0, interval=40, speed=0, key=50, time=0, picture=None)  # every pass presents: one a vblank
    b("OBJ_REMOVE", obj=2, fade=60, flags=0, stop=0, stop_new=0, free=1)
    b("WAIT", time=30, flags=0)  # its removal's record, its fade running
    b("WAIT", time=40, flags=0)  # the record has posted the free of the running animation: the queue holds it
    b("PARTICLES_OFF", time=0, flags=0)
    b("WAIT", time=50, flags=int(g.WaitFlags.CLICKABLE))
    b("OBJ_SET", **obj(0, "o0", fade=80))
    b("SHAKE", target=0, amplitude=5, segment=ir.imm(2), tick=16, decay=10, angle=0, spread=30, count=6, unit=16,
      distance=0, seed=9, flags=0)  # fmt: skip
    b("SWAY", obj=0, period=40, amplitude=ONE // 2, speed=ONE // 4, tick=20, ramp=60, unit=16)
    b("WAIT", time=45, flags=0)  # a shake and a sway on the motion manager's grid
    b("OBJ_SET", **obj(3, "o1", fade=0))
    b("OBJ_TRACK", obj=3, track=ir.AssetRef(ident("loop")), flags=0, stop=0, stop_new=0)
    b("WAIT", time=30, flags=0)  # a looping track running: a load reads it in before the scene runs it on
    b("OBJ_TWEEN", obj=0, props=0x3, x=16 * 140, y=16 * 70, scale=ONE, angle=0, opacity=256, time=ir.imm(300),
      curve_move=LIN, curve_rot=LIN, flags=0, stop=0, stop_new=0)  # fmt: skip
    b("OBJ_SET", **obj(1, "o1", fade=90, flags=STAGED))
    b("FILTER", kind=0, color=0x80FF0000, strength=180, time=200, curve=LIN)
    b("WAIT", time=60, flags=0)  # a tween and a filter running, a staged batch pending
    b("COMMIT_NOW", flags=int(g.CommitFlags.WAIT), tail=1)
    b("RAIN", on=1, mask=ir.AssetRef(ident("mask")), color=0x80FFFFFF, amount=4, stage=40, redraw=50, key=60,
      time=40, flags=0)  # fmt: skip
    b("WAIT", time=70, flags=0)  # the rain's redraws
    b("RAIN", on=0, mask=ir.AssetRef(ident("mask")), color=0, amount=0, stage=0, redraw=0, key=60, time=0, flags=0)
    b("BG_SEQ", asset=ir.AssetRef(ident("seq")), time=80, lead=20)
    b("WAIT", time=90, flags=0)  # a frame sequence
    b("SHAKE_STOP", target=0, settle=20)
    window(b)
    b("WINDOW_STYLE", style=int(g.Window.NVL), fade=20, lead=1, tail=1, hold=1)
    window(b)
    b("PAGE", page=ir.TextRef("p2"), select=ir.imm(0))
    b("MSG", pages=1, reveal_end=ir.imm(2), voice=None, auto_bytes=2, flags=WAIT | LINE)
    b("MSG", pages=1, reveal_end=ir.imm(4), voice=None, auto_bytes=2, flags=WAIT)
    b("CHOICE", dst=ir.Val(g.ValKind.LWORK, 3), open_yields=1, fade=0, lead=0, tail=0, show_fade=0, show_lead=0,
      show_tail=0, options_fade=20, options_lead=0, options_tail=0, close_hold=10, close_tail=1,
      count=2, options=(ir.TextRef("c0"), ir.TextRef("c1")))  # fmt: skip
    b("MSG", pages=1, reveal_end=ir.imm(5), voice=None, auto_bytes=1, flags=WAIT | LINE)
    b("CALL", unit=ir.UnitRef("inner"))
    b("WAIT", time=25, flags=0)  # the inner unit's picture and sound live: keyed by this unit (ir.saves)
    b("END")
    c = Body()
    c.src = 0x900
    c("WAIT", time=35, flags=0)  # a wait at depth one
    c("OBJ_REMOVE", obj=0, fade=40, flags=0, stop=1, stop_new=1, free=0)
    c("WAIT", time=20, flags=0)
    _late(s, c)
    c("RET")
    # the save unit's cross-fade pair table (render.md section 9): a load's prepare forgets the scene's copy and the
    # resume takes the running block's anew (us_play_block_sections at its keys)
    pair = ir.Pair(ir.AssetRef(ident("o0")), ir.AssetRef(ident("o1")), 0)
    s.units.extend([(replace(b.unit("save"), pairs=(pair,)), pages()), (c.unit("inner"), ())])  # Scene is frozen
    return s


def _late(s: Scene, c: Body) -> None:
    """A picture and a sound the called unit starts before it returns, which its caller never names (ruling LR-35)."""
    s.assets.append(picture("late", "obj", 11))
    late_se, length = clip("late_se", "se", 13_241, RATE, 440)  # 300.249 ms
    s.assets.append(late_se)
    s.lengths[late_se.identity] = length
    c("OBJ_SET", **obj(4, "late", fade=30))
    c("SE_PLAY", ch=2, asset=ir.AssetRef(late_se.identity), volume=200, pan=0, flags=0)


def skip_voice_scene() -> Scene:
    """A voice played in a called unit while skip is forbidden, then, skip running again, a skipped VOICE_PLAY on its
    channel: an earlier line's voice is not one a save carries (ruling LR-45), so the caller's waits, whose block keys
    only its own assets, are saved."""
    s = Scene([])
    v1, length1 = clip("v1", "voice", 17_671, RATE, 330)  # 400.703 ms
    v2, length2 = clip("v2", "voice", 13_259, RATE, 440)  # 300.658 ms
    s.assets.extend([v1, v2])
    s.lengths[v1.identity] = length1
    s.lengths[v2.identity] = length2
    b = Body()
    b("MODE", mode=int(g.Mode.SKIP_ALLOWED), value=0, hold=1)  # the callee's line plays as a player hears it
    window(b)
    b("PAGE", page=ir.TextRef("p0"), select=ir.imm(0))
    b("CALL", unit=ir.UnitRef("voiced"))
    b("MODE", mode=int(g.Mode.SKIP_ALLOWED), value=1, hold=1)  # skip runs again: the key is held
    b("VOICE_PLAY", ch=0, asset=ir.AssetRef(v2.identity), volume=256, character=0)
    b("PAGE", page=ir.TextRef("p1"), select=ir.imm(0))
    b("MSG", pages=1, reveal_end=ir.imm(5), voice=ir.AssetRef(v2.identity), auto_bytes=5, flags=WAIT | LINE)
    b("WAIT", time=40, flags=0)
    b("END")
    c = Body()
    c.src = 0x900
    c("PAGE", page=ir.TextRef("p1"), select=ir.imm(0))  # its own page: a loaded backlog finds its line in its block
    c("VOICE_PLAY", ch=0, asset=ir.AssetRef(v1.identity), volume=256, character=0)
    c("MSG", pages=1, reveal_end=ir.imm(4), voice=ir.AssetRef(v1.identity), auto_bytes=4, flags=WAIT | LINE)
    c("RET")
    s.units.extend([(b.unit("skipvoice"), pages()), (c.unit("voiced"), pages())])
    return s


def tail_scene() -> Scene:
    """Saves inside a tail-called unit and inside a terminal call's callee (ADR-0018, ruling LR-64): the root pushes a
    unit that waits and tail-calls another as its last op (that one's waits are saved at depth one, the root's return
    point the only one, its caller's frame replaced), then pushes a unit whose next op ends the session (its callee's
    waits are saved at depth zero: it runs as the session's root, and its return ends the session after the load
    too)."""
    s = Scene([])
    s.assets.append(picture("tail_obj", "obj", 13))
    b = Body()
    window(b)
    b("CALL", unit=ir.UnitRef("head"))
    b("WAIT", time=25, flags=0)
    b("CALL", unit=ir.UnitRef("stop"))
    b("END")
    h = Body()
    h.src = 0x900
    h("WAIT", time=30, flags=0)
    h("CALL", unit=ir.UnitRef("tail"))  # its last op: a tail call
    h("RET")
    t = Body()
    t.src = 0xA00
    t("WAIT", time=35, flags=0)  # depth one: the root's return point, head's frame replaced
    t("OBJ_SET", **obj(1, "tail_obj", fade=20))
    t("WAIT", time=20, flags=0)
    t("RET")
    p = Body()
    p.src = 0xB00
    p("CALL", unit=ir.UnitRef("rooted"))  # the session ends after it: a terminal call
    p("END")
    r = Body()
    r.src = 0xC00
    r("WAIT", time=40, flags=0)  # depth zero
    r("RET")
    s.units.extend(
        [(b.unit("tailroot"), ()), (h.unit("head"), ()), (t.unit("tail"), ()), (p.unit("stop"), ()),
         (r.unit("rooted"), ())]
    )  # fmt: skip
    return s


SAVE_SCENES = {**SCENES, "save": save_scene, "tail": tail_scene}


# ---- the runs -------------------------------------------------------------------------------------------------------


@dataclass
class Run:
    """A host run's output: its lines after the save's (all of them without one), the captures its frames met, the
    restarted voice's shift (us)."""

    lines: list[str]
    captures: int
    shift: int
    backlog: tuple[str, str]  # the backlog before the save and once found again after the load
    pairs: tuple[int, int]  # after the load: the scene's pair table's entries and the running block's
    end: str  # the backlog's voices at the run's end (each entry's site key and voices)


def _run(test_play: Path, folder: Path, root: int, mode: str, pump: int, save_at: int = 0) -> Run:
    """A host run; with `save_at` it saves and loads at that capture (one beyond them: it only counts them)."""
    args = [str(test_play), "hostrun", str(folder), str(root), mode, str(pump)] + ([str(save_at)] if save_at else [])
    r = subprocess.run(args, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    out = r.stdout.splitlines()
    captures = next(int(x.split()[1]) for x in out if x.startswith("captures "))
    shift = next((int(x.split()[1]) for x in out if x.startswith("loaded ")), 0)
    ready = next((int(x.split()[2]) for x in out if x.startswith("loaded ")), 0)
    pairs = next(((int(x.split()[3]), int(x.split()[4])) for x in out if x.startswith("loaded ")), (0, 0))
    lines = [x for x in out if x.split()[0] in ("op", "cap", "text", "state", "saved")]
    backlog = tuple(x.split(maxsplit=2)[2] for x in out if x.startswith(("backlog saved ", "backlog loaded ")))
    end = next(x.split()[-1] for x in out if x.startswith("backlog end "))
    if 0 < save_at <= captures:
        assert any(x.startswith("saved ") and x.endswith(" US_OK") for x in out), out[-5:]
        assert len(backlog) == 2, out[-5:]
        assert ready > 0, "the restore read the call stack again: the load's prepare left none of it in place"
    return Run(lines, captures, shift, (backlog[0], backlog[1]) if len(backlog) == 2 else ("", ""), pairs, end)


def _resumed(run: list[str]) -> tuple[list[str], list[str]]:
    """The lines before the save and after it (the resumed op's lines first)."""
    k = next(i for i, x in enumerate(run) if x.startswith("saved "))
    return run[:k], run[k + 1 :]


def _names(lines: list[str]) -> list[str]:
    return [x.split()[3] for x in lines if x.startswith("op ")]


def _waits(lines: list[str]) -> int:
    """The resumable ops of a run whose wait a frame meets: those ending at or after the vblank after their start."""
    out = 0
    for x in lines:
        f = x.split()
        if f[0] == "op" and f[3] in RESUMABLE:
            start, end = int(f[4]), int(f[5])
            out += end >= (start // clock.VBLANK_US + 1) * clock.VBLANK_US
    return out


def _round_trips(test_play: Path, short_dir: Path, scene: Scene, name: str, mode: str) -> int:
    """T-SAVE-RT over one scenario in one mode (see the test below); how many loads restarted the line's voice."""
    root = _package(scene, short_dir)
    plain = _run(test_play, short_dir, root, mode, 1)
    counted = _run(test_play, short_dir, root, mode, 1, save_at=10_000)
    assert counted.captures == _waits(plain.lines), f"{name} {mode}: a resumable op a frame meets takes no save"
    shifted = 0
    resumed_pairs = 0
    for k in range(1, counted.captures + 1):
        run = _run(test_play, short_dir, root, mode, 5 if k % 3 == 0 else 1, save_at=k)
        before, after = _resumed(run.lines)
        assert run.backlog[0] == run.backlog[1], f"{name} {mode} save {k}: the backlog across the load"
        # INV-TXT-1: the line open at the save keeps the voices its messages took before the resume op (the page
        # rebuild's), so the backlog's voices at the end are the uninterrupted run's. (Not in skip mode: there a MSG
        # pushes its line before the frames its skip holds, where a save is taken, and the resumed MSG pushes it again,
        # an entry twice: open, found 2026-12-13.)
        assert mode == "skip" or run.end == plain.end, f"{name} {mode} save {k}: the backlog's voices at the end"
        assert run.pairs[0] == run.pairs[1], f"{name} {mode} save {k}: the scene's pair table after the load"
        resumed_pairs += run.pairs[1]
        assert plain.lines[: len(before)] == before, f"{name} {mode} save {k}: the run before the save"
        rest = plain.lines[len(before) :]
        shifted += run.shift != 0
        if run.shift == 0:
            assert after == rest, f"{name} {mode} save {k}: {after[:6]} against {rest[:6]}"
            continue
        # the line's voice restarted: the same ops; in click mode the same trace and text, its later end captured
        assert _names(after) == _names(rest), f"{name} {mode} save {k}: the ops after a voice restart"
        if mode == "click":
            assert [x for x in after if not x.startswith("cap ")] == [x for x in rest if not x.startswith("cap ")]
    assert name != "save" or resumed_pairs > 0, f"{name} {mode}: no load resumed in the unit with a pair table"
    return shifted


@pytest.mark.parametrize("name", sorted(SAVE_SCENES))
@pytest.mark.parametrize("mode", ["auto", "click"])
def test_a_load_continues_as_the_uninterrupted_run(test_play: Path, short_dir: Path, name: str, mode: str) -> None:
    """INV-SCR-3 (T-SAVE-RT): at every resumable op a frame meets (each one takes a save), save, boot anew, load and
    run on: the trace, the captured states and the window's text from the resumed op on are the uninterrupted run's,
    the line's voice excepted (ADR-0050), which the text scenario restarts where it was played before its message."""
    shifted = _round_trips(test_play, short_dir, SAVE_SCENES[name](), name, mode)
    assert (name == "text") == (shifted > 0), f"{name} {mode}: {shifted} loads restarted the line's voice"


@pytest.mark.parametrize("name", ["frees", "skipvoice", "text"])
def test_a_load_continues_in_skip_mode(test_play: Path, short_dir: Path, name: str) -> None:
    """T-SAVE-RT in skip mode: every resumable op a frame meets takes a save and its load continues as the
    uninterrupted run; a skipped VOICE_PLAY clears its channel, so after a voice a called unit played the caller's
    waits are saved although its block keys only its own assets (ruling LR-45). (Scenarios without a CHOICE: a choice
    stops skip until the key is pressed anew, which the held key of this harness never is, while a load starts
    unlatched as after the menu's presses.) The frees scenario's captures hold the animation queue's backlog, hundreds
    of messages (the crash of 2026-12-12)."""
    scene = skip_voice_scene() if name == "skipvoice" else SAVE_SCENES[name]()
    assert _round_trips(test_play, short_dir, scene, name, "skip") == 0  # skip mode plays no voice


def test_the_save_scenario_holds_every_state_a_save_carries() -> None:
    """The save scenario's resumable ops start with every state of the original's own threads a save must carry
    (ir.threads.SAVED, counted by the timeline's planning run of the same session), with the step presenting at the
    op's start and without."""
    scene = save_scene()
    units = {u.name: u for u, _ in scene.units}
    tl = Timeline(units, pacing(scene), scene.menus)
    for _ in tl.run(scene.units[0][0].name, first_offered):
        pass
    got = tl.resumable
    missing = [k for k in threads.SAVED if got[k] == 0]
    assert not missing, f"no resumable op starts with {missing}: {dict(got)}"
    assert got["starts"] > got["presented"], "every resumable op's step presents at its start"
    added = saves.additions(units, saves.analyse(units, [scene.units[0][0].name]))["save"]
    assert {ident("late"), ident("late_se")} <= set(added), "the caller keys no state its callee started"


@pytest.mark.parametrize("mode", ["auto", "click"])
def test_back_to_the_last_choice_runs_on_from_that_choice(test_play: Path, short_dir: Path, mode: str) -> None:
    """System.md section 1 (ruling LR-38): play takes the in-RAM last choice at each CHOICE's start; at the session's
    end, going back to it (save's request, through the prepare) resumes at the last CHOICE, and the ops, the window's
    text and the states from there on are the uninterrupted run's from that CHOICE on. (Not their times: the seen
    registry, system state that no game load restores, now holds those lines as seen, so the scenario loop's hand-offs
    fall elsewhere, as in the original.)"""

    def timeless(lines: list[str]) -> list[str]:
        out = []
        for x in lines:
            f = x.split()
            if f[0] == "op":
                out.append(" ".join(f[:4]))
            elif f[0] in ("text", "state"):
                out.append(x)
        return out

    root = _package(save_scene(), short_dir, oracle=True)
    plain = _lines(test_play, [str(short_dir), str(root), mode, "1"])
    out = _lines(test_play, [str(short_dir), str(root), mode, "1", "choice"])
    assert "choice US_OK" in out, out[-6:]
    last = max(i for i, x in enumerate(plain) if x.startswith("op ") and x.split()[3] == "CHOICE")
    after = timeless(out[out.index("choice US_OK") + 1 :])
    assert after == timeless(plain[last:]), f"{after[:4]} against {timeless(plain[last:])[:4]}"


# ---- a load into a running session, refused (ruling LR-35) -----------------------------------------------------------


def refuse_scene(picture_name: str, root: str) -> Scene:
    """Two roots: `xsave`, whose first wait holds an object showing picture `picture_name` (a save is taken there), and
    `yrun` with a called unit `yin`, a running session whose waits at depth zero and one a load is tried at. Both
    packages hold both pictures; only the picture `xsave` shows is in its block's key table. `root` is listed first."""
    s = Scene([])
    s.assets.extend([picture("bg0", "bg", 1), picture("pa", "obj", 3), picture("pb", "obj", 4)])
    x = Body()
    x("BG_SET", asset=ir.AssetRef(ident("bg0")))
    x("OBJ_SET", **obj(0, picture_name, fade=0))
    x("WAIT", time=60, flags=0)
    x("WAIT", time=60, flags=0)
    x("END")
    y = Body()
    y.src = 0x500
    window(y)
    y("PAGE", page=ir.TextRef("p2"), select=ir.imm(0))
    y("MSG", pages=1, reveal_end=ir.imm(3), voice=None, auto_bytes=3, flags=WAIT | LINE)
    y("WAIT", time=40, flags=0)
    y("CALL", unit=ir.UnitRef("yin"))
    y("WAIT", time=30, flags=0)
    y("END")
    z = Body()
    z.src = 0x900
    z("WAIT", time=35, flags=0)
    z("WAIT", time=20, flags=0)
    z("RET")
    units = {"xsave": (x.unit("xsave"), ()), "yrun": (y.unit("yrun"), pages()), "yin": (z.unit("yin"), ())}
    s.units.append(units.pop(root))
    s.units.extend(units.values())
    return s


def _lines(test_play: Path, args: list[str]) -> list[str]:
    r = subprocess.run([str(test_play), "hostrun", *args], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    return r.stdout.splitlines()


@pytest.mark.parametrize("pump", [1, 5])
@pytest.mark.parametrize("load_at", [1, 3, 4])
def test_a_load_whose_key_another_build_lost_is_refused_and_the_session_runs_on(
    test_play: Path, short_dir: Path, pump: int, load_at: int
) -> None:
    """T-SAVE-RT, INV-SYS-8: a save taken under one package build, loaded into a running session of another build of
    the same revisions whose unit lost the key of a picture the save's scene shows, passes every check but the key's:
    the prepare reads the save's call stack over the session's blocks, looks the keys up, refuses the load with
    US_E_SAVE_REVISION and reads the session's blocks back; the session (at depth zero or inside a called unit, the
    loader reading every frame or every fifth) runs on with the uninterrupted run's trace, captures and text. The same
    save into a build that kept the key is applied (the refusal is the key's)."""
    a, b, kept = short_dir / "a", short_dir / "b", short_dir / "k"
    root_x = _package(refuse_scene("pa", "xsave"), a, oracle=True)
    root_y = _package(refuse_scene("pb", "yrun"), b, oracle=True)
    root_k = _package(refuse_scene("pa", "yrun"), kept, oracle=True)
    plain = [x for x in _lines(test_play, [str(b), str(root_y), "auto", str(pump)]) if x.split()[0] in KEPT]
    out = _lines(test_play, [str(a), str(root_x), "auto", str(pump), "1", str(b), str(root_y), str(load_at)])
    assert "saved 1 US_OK" in out and "refused US_E_SAVE_REVISION" in out, out[-6:]
    after = out[out.index("booted") + 1 :]
    assert [x for x in after if x.split()[0] in KEPT] == plain, f"load at {load_at}: the session ran on otherwise"
    control = _lines(test_play, [str(a), str(root_x), "auto", str(pump), "1", str(kept), str(root_k), str(load_at)])
    assert "applied US_OK" in control and not any(x.startswith("refused") for x in control), control[-6:]


KEPT = ("op", "cap", "text", "state")
