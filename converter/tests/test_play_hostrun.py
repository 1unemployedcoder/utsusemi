# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (pictures, tones and text built from numbers, the pinned OFL faces).
"""T-HOSTRUN (docs/design/testing.md): the runtime's reading session and the converter's timeline are two independent
implementations of the timing semantics (script.md sections 5-9), and on the same package they must agree. The
synthetic scenario units of `utsusemi.cli.hostrun` (the window and the timers, messages, voices, the scene's objects,
commits and transitions, the effect layers, shakes and the quake, the sounds, a choice, a menu, a wait for a click, a
movie and a call) are built by the converter's back end into a package (`psp.pack`), run by the C host build
(engine/tests/test_play.c `hostrun`, the whole session over the real pack, loader, cache, scene, text and VM) and by
`ir.timeline` with the pacing the package's own headers give; every op's name, virtual start and end must be equal
(INV-SCR-4). The same runs in skip mode reach the variables, the committed scene and the music channels of auto mode at
every CHOICE and at the end (T-SKIP-EQ, INV-SCR-2); and with the loader reading only every few frames, every residency
stall holds the clocks, so the trace is the unstalled one (T-STALL, INV-SCR-9). Skip-read stops at a line not seen
and skips one seen; play's own slots hold their counts. The synthetic package of `utsusemi convert --synthetic`
(T-SYNTH-PKG) runs every op of the spec in the host build."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from fractions import Fraction
from pathlib import Path

import pytest

from utsusemi.cli import hostrun as hr
from utsusemi.cli import synthpkg
from utsusemi.common import runner
from utsusemi.gen import formats as gf
from utsusemi.gen import ops as g
from utsusemi.gen import params
from utsusemi.ir import clock, saves, textpoll
from utsusemi.ir import model as ir
from utsusemi.ir.clock import first_offered
from utsusemi.ir.session import as_int
from utsusemi.ir.timeline import Timeline
from utsusemi.psp import pack as pk
from utsusemi.psp import records, texture
from utsusemi.psp import target as tg
from utsusemi.psp.package import font

ROOT = Path(__file__).resolve().parents[2]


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


# ---- the package and the two runs -------------------------------------------------------------------------------


def _write(package: pk.Package, root_unit: str, folder: Path) -> int:
    """Writes `package` into `folder`; the index of unit `root_unit`."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in package.stamped(bytes(range(16))).items():
        (folder / name).write_bytes(data)
    root = ir.unit_block(root_unit)
    block = next(i for i, ident in package.identities.items() if ident == root)
    return (block & ((1 << gf.KEY_ASSET_INDEX_BITS) - 1)) - 1


def _package(scene: hr.Scene, folder: Path, oracle: bool = False) -> int:
    """Writes the scenario's package into `folder` (with `oracle` every op has a site; each unit's key table also keys
    what its saves can name, `ir.saves`, as the plan has it); the root unit's index."""
    by_name = {u.name: u for u, _ in scene.units}
    added = saves.additions(by_name, saves.analyse(by_name, [scene.units[0][0].name]))
    units = tuple(pk.UnitIn(u, pages, synthpkg.seen_of(u), added[u.name]) for u, pages in scene.units)
    root = scene.units[0][0].name
    script = pk.Script(
        units, hr.curves(), ("character:a",), hr.AUTO, hr.SPEEDS, hr.SKIP_FRAMES, 1000, oracle=oracle, entry=root
    )
    pages = tuple(p for _, ps in scene.units for p in ps)
    package = pk.build(script, font(tg.verified_fonts(), pages or synthpkg._pages()), scene.assets)
    return _write(package, scene.units[0][0].name, folder)


def _hostrun(
    test_play: Path, folder: Path, root: int, mode: str, pump: int = 1
) -> tuple[list[tuple[str, int, int]], list[str]]:
    r = subprocess.run(
        [str(test_play), "hostrun", str(folder), str(root), mode, str(pump)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    lines = [line.split() for line in r.stdout.splitlines()]
    ops = [(x[3], int(x[4]), int(x[5])) for x in lines if x[0] == "op" and x[3] not in hr.VM_OPS]
    return ops, [" ".join(x) for x in lines if x[0] == "state"]


@pytest.mark.parametrize("name", sorted(hr.SCENES))
def test_the_session_runs_as_the_timeline_runs_it(test_play: Path, short_dir: Path, name: str) -> None:
    """INV-SCR-4: the host build's trace is the converter's timeline of the same package, op by op."""
    scene = hr.SCENES[name]()
    root = _package(scene, short_dir)
    got, _ = _hostrun(test_play, short_dir, root, "auto")
    want = hr.expected(scene)
    for k, (a, b) in enumerate(zip(got, want, strict=False)):
        assert a == b, f"{name}: op {k}: runtime {a}, timeline {b}; before: {got[max(0, k - 3) : k]}"
    assert len(got) == len(want), f"{name}: {len(got)} ops run, the timeline {len(want)}"


def _until_player(ops: list[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    """The ops up to the first of the player's waits (skip mode stops there: a choice, a menu, a wait for a click)."""
    k = next((i for i, o in enumerate(ops) if o[0] in ("CHOICE", "MENU", "WAIT_CLICK")), len(ops))
    return ops[:k]


@pytest.mark.parametrize("name", sorted(hr.SCENES))
def test_skip_mode_runs_as_the_timeline_and_reaches_auto_modes_state(
    test_play: Path, short_dir: Path, name: str
) -> None:
    """INV-SCR-2 (T-SKIP-EQ): in skip mode the session runs as the timeline's skip-mode run up to the first of the
    player's waits (script.md section 7: skip_frames_per_page frames a page, the waits skipped, the effect gate), and
    at every CHOICE and at the end it holds the variables, the committed scene and the music channels of auto mode."""
    scene = hr.SCENES[name]()
    root = _package(scene, short_dir)
    auto, auto_states = _hostrun(test_play, short_dir, root, "auto")
    skip, skip_states = _hostrun(test_play, short_dir, root, "skip")
    want = _until_player(hr.expected(scene, skip=2))
    assert _until_player(skip) == want, f"{name}: skip mode's trace"
    assert len(skip) == len(auto) and [o[0] for o in skip] == [o[0] for o in auto]
    assert skip_states == auto_states, f"{name}: the states at the choices and the end"


@pytest.mark.parametrize("name", sorted(hr.SCENES))
def test_a_residency_stall_holds_the_clocks(test_play: Path, short_dir: Path, name: str) -> None:
    """INV-SCR-9 (T-STALL): with the loader reading only every fifth frame, the unit blocks and the assets the ops
    need arrive late; each stall holds the clocks, so every op keeps its virtual start and end, and its side effects
    happen once (the variables at the end are the unstalled run's)."""
    scene = hr.SCENES[name]()
    root = _package(scene, short_dir)
    plain, plain_states = _hostrun(test_play, short_dir, root, "auto")
    stalled, stalled_states = _hostrun(test_play, short_dir, root, "auto", pump=5)
    assert stalled == plain
    assert stalled_states == plain_states


def test_a_confirm_completes_the_typing_and_then_advances(test_play: Path, short_dir: Path) -> None:
    """Without auto mode a confirm during a message's typing shows its page at once, and the next confirm advances
    it (ui.md section 1): with a confirm at every frame the NVL message waiting at the end of the text scene returns
    within three vblanks of its start, where auto mode types and waits much longer."""
    scene = hr.text_scene()
    root = _package(scene, short_dir)
    auto, _ = _hostrun(test_play, short_dir, root, "auto")
    click, _ = _hostrun(test_play, short_dir, root, "click")
    a, c = [o for o in auto if o[0] == "MSG"][-1], [o for o in click if o[0] == "MSG"][-1]
    vblank = clock.VBLANK_US
    assert c[2] - c[1] <= 3 * vblank < a[2] - a[1]


def test_the_synthetic_package_runs_every_op(test_play: Path, short_dir: Path) -> None:
    """T-SYNTH-PKG: the host build runs the synthetic package (`utsusemi convert --synthetic`) from its first op to
    its end, and every op of the spec runs (the every-op unit's, its callee's RET), none jumped over; its pool floor
    is within the PSP's pool, so the runtime's boot takes it (INV-MEM-4)."""
    package = synthpkg.build(tg.verified_fonts())
    script = package.files["script00.usp"]
    header = gf.ScriptHeader.unpack(script[gf.PackHeader.unpack(script).data_offset :])
    assert header.pool_floor_blocks <= params.BUDGET_POOL_BLOCKS
    root = _write(package, synthpkg.every_op_unit().name, short_dir)
    r = subprocess.run(
        [str(test_play), "hostrun", str(short_dir), str(root), "auto", "1"], capture_output=True, text=True, check=False
    )
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    ran = [x.split()[3] for x in r.stdout.splitlines() if x.startswith("op ")]
    missing = sorted({c.SPEC.name for c in g.OPS.values()} - set(ran))
    assert not missing, f"ops that never ran: {missing}"
    assert ran[-1] == "END"


def test_skip_read_stops_at_a_line_not_seen_and_skips_one_seen(test_play: Path, short_dir: Path) -> None:
    """Skip-read (script.md section 7, ADR-0075): with skip unread off, skip mode stops at a message whose command's
    seen flag is not set (the loop's first round: it types and waits for the player), and once the player presses skip
    again it skips the same message, seen, in the next rounds as skip mode skips every one (a page's frames); the
    timeline holds the seen reads' hand-offs of those rounds (ruling W3-R31)."""
    scene = hr.seen_scene()
    root = _package(scene, short_dir)
    read, _ = _hostrun(test_play, short_dir, root, "read")
    skip, _ = _hostrun(test_play, short_dir, root, "skip")
    page = hr.SKIP_FRAMES * clock.VBLANK_US
    msgs = [o[2] - o[1] for o in read if o[0] == "MSG"]
    assert len(msgs) == 3 and all(o[2] - o[1] <= page for o in skip if o[0] == "MSG")
    assert msgs[0] > 2 * page, "the line not seen was skipped"
    assert all(d <= page for d in msgs[1:]), "a line seen was not skipped"
    units = {u.name: u for u, _ in scene.units}
    tl = Timeline(units, hr.pacing(scene), scene.menus, seen=hr.seen_reads(scene))
    for _ in tl.run(scene.units[0][0].name, first_offered):
        pass
    assert tl.seen_handoffs >= 1


def slots_scene(heads: int, tracks: int) -> hr.Scene:
    """Play's own slots at and past their counts (`runtime.play.params` head_slots, small_slots; ruling LR-25):
    `heads` voices preloaded and pinned until their use, one more played that none preloaded, then each of them; and
    `tracks` objects running a looping track each, all at once."""
    s = hr.Scene([])
    b = hr.Body()
    pin = int(g.PreloadFlags.PIN_UNTIL_USED)
    voices = []
    for k in range(heads + 1):
        v, length = hr.clip(f"v{k}", "voice", 2205 + 13 * k, synthpkg.RATE, 300 + 7 * k)  # 50 ms and more
        s.assets.append(v)
        s.lengths[v.identity] = length
        voices.append(v.identity)
    for ident in voices[:heads]:
        b("PRELOAD", asset=ir.AssetRef(ident), deadline=40, flags=pin)
    b("WAIT", time=50, flags=0)
    for ident in [voices[heads], *voices[:heads]]:
        b("VOICE_PLAY", ch=0, asset=ir.AssetRef(ident), volume=256, character=0)
        b("VOICE_WAIT", ch=0, flags=0)
    s.assets.append(hr.picture("o0", "obj", 3))
    for k in range(tracks):
        s.assets.append(hr.track(f"t{k}", True))
        s.tracks[hr.ident(f"t{k}")] = None
        b("OBJ_SET", **hr.obj(k, "o0", fade=0))
        b("OBJ_TRACK", obj=k, track=ir.AssetRef(hr.ident(f"t{k}")), flags=0, stop=0, stop_new=0)
    b("WAIT", time=30, flags=0)
    b("END")
    s.units.append((b.unit("slots"), ()))
    return s


def test_play_s_slots_hold_their_counts_and_refuse_beyond(test_play: Path, short_dir: Path) -> None:
    """Ruling LR-25: with every head slot pinned by a preload, a voice no preload read takes a pinned one (its own use
    reads again: a residency stall, the trace unchanged) and the session runs as the timeline runs it; small_slots
    tracks running at once fit, one more is US_E_MEM_POOL (the package runs more than the runtime holds), never a
    session stalled for ever."""
    heads, small = params.RUNTIME_PLAY_PARAMS_HEAD_SLOTS, params.RUNTIME_PLAY_PARAMS_SMALL_SLOTS
    scene = slots_scene(heads + 1, small)
    root = _package(scene, short_dir)
    got, _ = _hostrun(test_play, short_dir, root, "auto")
    assert got == hr.expected(scene)
    over = short_dir / "over"
    root = _package(slots_scene(1, small + 1), over)
    args = [str(test_play), "hostrun", str(over), str(root), "auto", "1"]
    r = subprocess.run(args, check=False, capture_output=True, text=True)
    assert r.returncode == 1 and "hostrun: US_E_MEM_POOL" in r.stdout, r.stdout[-500:]


def _shown_after_messages(test_play: Path, folder: Path, root: int, mode: str) -> list[int]:
    """The page the window shows after each MSG of a host run (its `text` line's shown page)."""
    r = subprocess.run(
        [str(test_play), "hostrun", str(folder), str(root), mode, "1"], capture_output=True, text=True, check=False
    )
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    lines = [line.split() for line in r.stdout.splitlines()]
    starts = [k for k, x in enumerate(lines) if x[0] == "op" and x[3] == "MSG"]
    return [int(next(x for x in lines[k + 1 :] if x[0] == "text")[2]) for k in starts]


@pytest.mark.parametrize("mode", ["auto", "click", "skip"])
def test_a_message_over_pages_shows_each_page_and_ends_on_its_last(test_play: Path, short_dir: Path, mode: str) -> None:
    """INV-TXT-2 (ruling LR-87; text.md section 5): a message our layout split over pages shows each of them and ends
    on its last, whether auto mode turns the pages, the player's confirm does (each page but the last ends with one,
    then the next page types on) or skip mode shows them at once: after each MSG of the text scene the window shows the
    page its last `PAGE` bound plus the pages less one of every message since. Seed: a runtime that never shows a
    later page (play_msg.c
    without us_text_msg_continue, the defect of record 334) shows the first page after the split messages."""
    scene = hr.text_scene()
    unit, pages = scene.units[0]
    index = {p.id: k for k, p in enumerate(pages)}
    want: list[int] = []
    shown = 0
    for o in unit.body:
        page = o["page"] if isinstance(o, ir.Op) and o.name == "PAGE" else None
        if isinstance(page, ir.TextRef):
            shown = index[page.unit]
        elif isinstance(o, ir.Op) and o.name == "MSG":
            shown += as_int(o["pages"]) - 1  # a message over pages ends on its last, where the next one goes on
            want.append(shown)
    assert max(want) == index[hr.SPLIT[2]]  # a message runs over three pages
    root = _package(scene, short_dir)
    assert _shown_after_messages(test_play, short_dir, root, mode) == want


@pytest.mark.parametrize(("name", "turns", "added"), [("text", 9, 7), ("calls", 1, 1)])
def test_the_pages_turn_where_the_timeline_turns_them(
    test_play: Path, short_dir: Path, name: str, turns: int, added: int
) -> None:
    """INV-TXT-2 (rulings LR-87, LR-94, LR-98): every page turn of a scene's split messages in auto mode comes where
    the timeline turns it, the page and the engine clock's whole ms its typing counts from: each page but the last
    waits its share of its reading unit's auto wait on the one cadence (the text scene: the waiting messages' own, and
    the messages without wait borrowing the next one's), never ends before its typing does nor before the page has
    shown its own text's auto delay once typed, and showing the next page draws. The text scene's turns whose share
    falls short of that delay (the messages without wait borrowing a little of a distant wait, the waiting message of
    2 bytes over three pages, and two waiting messages whose share equals the delay but starts before the page's
    typing ends) add time, and the calls scene's message without wait meets a call before any auto wait, so its turn
    holds for its own text's delay alone (`Timeline.added`). Seeds: the shares by pages instead of nodes, the shares
    counted from each page's typing end, no draw at the turn, a borrowed share without the earlier text on its page,
    the held turn at its typing's end, the own hold counted from the one cadence, the added time given back or taken
    from the wait (each fails here or in the trace)."""
    scene = hr.SCENES[name]()
    root = _package(scene, short_dir)
    r = subprocess.run(
        [str(test_play), "hostrun", str(short_dir), str(root), "auto", "1"], capture_output=True, text=True, check=False
    )
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    got = [(int(x[1]), int(x[2])) for x in (line.split() for line in r.stdout.splitlines()) if x[0] == "turn"]
    units = {u.name: u for u, _ in scene.units}
    tl = Timeline(units, hr.pacing(scene), scene.menus, seen=hr.seen_reads(scene))
    for _ in tl.run(scene.units[0][0].name, first_offered):
        pass
    index = {p.id: k for k, p in enumerate(scene.units[0][1])}
    want = [(index[page], textpoll.engine_ms(t)) for page, t in tl.turns]
    assert len(want) == turns and len(tl.added) == added
    assert got == want


# ---- the player's modes during a message's waits (script.md section 6; analysis note A-15 section 3.3) -------------

ANSWER = 600  # the frames from a mode's input to the player's first answer (engine/tests/us_test_modes.h MD_ANSWER)


def turn_scene() -> hr.Scene:
    """A message over two pages whose first wait is its page turn (ruling LR-87)."""
    s = hr.Scene([])
    b = hr.Body()
    hr.window(b)
    b("PAGE", page=ir.TextRef(hr.SPLIT[1]), select=ir.imm(0))
    b("MSG", pages=2, reveal_end=ir.imm(8), voice=None, auto_bytes=28, flags=hr.WAIT | hr.LINE)
    b("END")
    s.units.append((b.unit("turn"), hr.pages()))
    return s


def _waiting(ops: list[tuple[str, int, int]]) -> int:
    """The index of the text scene's first waiting message (its second MSG) in a trace."""
    return [k for k, o in enumerate(ops) if o[0] == "MSG"][1]


def _frame(t: int) -> int:
    """The first frame whose vblank is at or after virtual time `t` (the frames a stall held come before it: later)."""
    return -(-t // clock.VBLANK_US)


@pytest.mark.parametrize("make", [hr.text_scene, turn_scene], ids=["end", "turn"])
def test_auto_mode_switched_on_during_a_wait_for_the_player_ends_it_as_auto_mode_would(
    test_play: Path, short_dir: Path, make: Callable[[], hr.Scene]
) -> None:
    """Auto mode switched on while a message waits for the player, at its end or at a page turn, gives that wait the
    auto advance (or turn) its typing's end would have had (script.md section 6; the owner's play: the toggle applied
    only from the next message): the run that switches it on there is the run in auto mode from the start, op for
    op."""
    scene = make()
    root = _package(scene, short_dir)
    auto, _ = _hostrun(test_play, short_dir, root, "auto")
    toggled, _ = _hostrun(test_play, short_dir, root, "toggle")
    for k, (a, b) in enumerate(zip(toggled, auto, strict=False)):
        assert a == b, f"op {k}: switched on at the wait {a}, auto mode {b}"
    assert len(toggled) == len(auto)


def test_auto_mode_switched_off_during_its_wait_waits_for_the_player(test_play: Path, short_dir: Path) -> None:
    """Auto mode switched off during a message's auto wait leaves the message waiting for the player (script.md
    section 6): it ends at the player's answer, not where auto mode would have advanced it."""
    root = _package(hr.text_scene(), short_dir)
    auto, _ = _hostrun(test_play, short_dir, root, "auto")
    k = _waiting(auto)
    _, start, end = auto[k]
    n = _frame(start + 3 * (end - start) // 5)  # inside its auto wait: its typing has ended, its advance not come
    off, _ = _hostrun(test_play, short_dir, root, f"o{n}")
    assert off[:k] == auto[:k]
    assert off[k][2] > end + ANSWER // 2 * clock.VBLANK_US, "switched off during the auto wait, it advanced anyway"


def test_a_confirm_during_the_auto_wait_ends_it(test_play: Path, short_dir: Path) -> None:
    """In auto mode the player's confirm during a message's auto wait ends it at once (analysis note A-15 section 3.3:
    input ends the cursor wait), as it ends the wait for the player without auto mode."""
    root = _package(hr.text_scene(), short_dir)
    auto, _ = _hostrun(test_play, short_dir, root, "auto")
    k = _waiting(auto)
    _, start, end = auto[k]
    n = _frame(start + 3 * (end - start) // 5)
    pressed, _ = _hostrun(test_play, short_dir, root, f"x{n}")
    assert pressed[:k] == auto[:k]
    assert pressed[k][2] < end, "a confirm during the auto wait was discarded"


def test_skip_held_during_a_wait_for_the_player_ends_it_and_skips_on(test_play: Path, short_dir: Path) -> None:
    """Skip held (skip unread on) while a message waits for the player ends that wait at once and skips the messages
    after it (analysis note A-15 section 3.3: the skip bit ends the cursor wait; the owner's play: R held did not
    skip)."""
    root = _package(hr.text_scene(), short_dir)
    auto, _ = _hostrun(test_play, short_dir, root, "auto")
    k = _waiting(auto)
    n = _frame(auto[k][2])  # its typing has ended by then: without auto mode it waits for the player
    skip, _ = _hostrun(test_play, short_dir, root, f"k{n}")
    assert skip[:k] == auto[:k]
    assert skip[k][2] < (n + ANSWER // 2) * clock.VBLANK_US, "skip held did not end the wait"
    after = next(o for o in skip[k + 1 :] if o[0] == "MSG")
    assert after[2] - after[1] <= hr.SKIP_FRAMES * clock.VBLANK_US, "the next message was not skipped"


def test_a_held_reading_holds_each_wait_from_its_op_on(test_play: Path, short_dir: Path) -> None:
    """`h<N1>:<N2>:<F>` (tools/window.py's held reading, ruling LR-281: the lights' CPU only bites while the reader
    stays on one line): skip held until N1 ops have run (skip unread on), auto mode off, each wait for the player
    answered at once until N2 ops have run and only after F frames of waiting from then on. The seeds: N2 past the
    session's ops answers at once; N1 past them skips every message; the key released after its ops skips no more."""
    root = _package(hr.text_scene(), short_dir)
    auto, _ = _hostrun(test_play, short_dir, root, "auto")
    k = _waiting(auto)
    quick, _ = _hostrun(test_play, short_dir, root, "h0:100000:120")
    held, _ = _hostrun(test_play, short_dir, root, "h0:0:120")
    assert [o[0] for o in held] == [o[0] for o in quick] == [o[0] for o in auto]
    assert held[k][2] - quick[k][2] >= 115 * clock.VBLANK_US, "the held wait was answered before its 120 frames"
    assert quick[k][2] < auto[k][2], "a wait answered at once came after auto mode's advance"
    skipped, _ = _hostrun(test_play, short_dir, root, "h100000:100000:0")
    after = next(o for o in skipped[k + 1 :] if o[0] == "MSG")
    assert after[2] - after[1] <= hr.SKIP_FRAMES * clock.VBLANK_US, "skip held did not skip the messages"
    released, _ = _hostrun(test_play, short_dir, root, "h4:0:120")  # the key released after 4 ops, before any message
    assert released[k][2] - quick[k][2] >= 115 * clock.VBLANK_US, "the skip key held past its ops"


PINS = 40  # pictures of 12 blocks each: more than the pool's blocks (US_BUDGET_POOL_BLOCKS) pinned at once


def _blob(data: bytes) -> Callable[[records.Ids], bytes]:
    """An asset's bytes, whatever the package's ids."""
    return lambda ids: data


def _pins_scene() -> hr.Scene:
    """PINS canvas-sized pictures, each read ahead with its pin until its use, a use the session's own test of skip
    mode jumps over (as the original's scripts do: a procedure that plays a sequence only outside skip mode)."""
    s = hr.Scene([])
    b = hr.Body()
    skipping = ir.Val(g.ValKind.SYS, int(g.SysVal.SKIPPING))
    for k in range(PINS):
        blob = texture.encode(texture.place([synthpkg._picture(40 + k, 1280, 960)], Fraction(1))).blob()
        s.assets.append(pk.Asset(hr.ident(f"big{k}"), "bg", "picture", _blob(blob)))
        b("PRELOAD", asset=ir.AssetRef(hr.ident(f"big{k}")), deadline=0, flags=int(g.PreloadFlags.PIN_UNTIL_USED))
        b("JUMP_IF", a=skipping, cmp=int(g.Cmp.NE), b=ir.imm(0), target=ir.LabelRef(f"past{k}"))
        b("BG_SET", asset=ir.AssetRef(hr.ident(f"big{k}")))
        b("COMMIT_FADE", time=0, curve=hr.LIN, clear_below=0, frees=0, lead=0)
        b.items.append(ir.Label(f"past{k}"))
        b("WAIT", time=200, flags=0)
    b("END")
    s.units.append((b.unit("pins"), hr.pages()))
    return s


def test_skip_mode_reads_ahead_unpinned(test_play: Path, short_dir: Path) -> None:
    """INV-MEM-3 in skip mode (the whole game's skip check of 2026-12-12: 308 of 733 sessions ended in US_E_MEM_POOL):
    the preload plan bounds the pins at its own pacing, a pin ending at its picture's draw; in skip mode the uses may
    not come (the game's own tests of skip mode jump over them) and the reads fall behind, so skip mode reads ahead
    unpinned and its residency stalls keep it correct (resources.md section 6). Here PINS pictures of the canvas's
    size, each pinned until its draw in auto mode, would pin more than the pool holds in skip mode."""
    scene = _pins_scene()
    root = _package(scene, short_dir)
    auto, _ = _hostrun(test_play, short_dir, root, "auto")
    assert auto == hr.expected(scene)
    skip, _ = _hostrun(test_play, short_dir, root, "skip")
    assert [o[0] for o in skip] == ["PRELOAD", "WAIT"] * PINS
