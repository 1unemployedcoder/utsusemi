# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 9's unit blocks (`ir.blocks`; script.md section 2, resources.md section 6, ADR-0085, ruling LR-7): a callee's
block `PRELOAD`ed in its caller's lead-in by resources.md section 6's rule at the back end's sizes, the runtime's one
prefetch slot respected, and the blocks' reads priced in the loader's queue (INV-IO-1), each check with its seed."""

from __future__ import annotations

import types
from fractions import Fraction

import pytest

from pinsets import FRAMES, TABLE, TILES
from utsusemi.cli import preload as cp
from utsusemi.common import JsonObject
from utsusemi.gen import ops as g
from utsusemi.ir import blocks, preload, residency, span
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

MIB = 1 << 20


def wait(n: int, ms: int) -> ir.Op:
    return ir.op("WAIT", n, time=ms, flags=0)


def call(n: int, callee: str, mode: int = 0) -> ir.Op:
    return ir.op("CALL", n, unit=ir.UnitRef(callee), mode=mode)


def jump_if(n: int, label: str) -> ir.Op:
    return ir.op("JUMP_IF", n, a=ir.Val(g.ValKind.GFLAG, 1), cmp=int(g.Cmp.EQ), b=ir.imm(1), target=ir.LabelRef(label))


def caller(*body: ir.Item) -> ir.Unit:
    return ir.Unit("main", "0123456789abcdef", body)


SUB = ir.Unit("sub", "0123456789abcdee", (ir.op("RET", 1),))
OTHER = ir.Unit("other", "0123456789abcded", (ir.op("RET", 1),))


def planned(main: ir.Unit, monkeypatch: pytest.MonkeyPatch, other: ir.Unit = OTHER) -> blocks.Blocks:
    """Pass 9's sessions over `main` and its callees at the minimum reading (`cli.preload._plan`), their unit-block
    plan (no loader log: the placement only)."""
    monkeypatch.setattr("utsusemi.cli.timeline.seen_reads", lambda game, layouts: {})
    units = {"main": main, "sub": SUB, "other": other}
    game = types.SimpleNamespace(menus={}, reach=None)
    bodies = {n: u.body for n, u in units.items()}
    pins = residency.Pins(bodies, {}, {}, [residency.Sizes(FRAMES, TABLE, TILES)], clock=span.Clock({}))
    pacing = tl.Pacing({}, Fraction(45))
    plan, _, _, _ = cp._plan(units, (game, {}), pins, pacing, (cp._Played({}, {}, {}), frozenset()))  # type: ignore[arg-type]
    return blocks.Blocks(tuple(plan.blocks), (), {})


def preloads(u: ir.Unit) -> list[tuple[int, str, object]]:
    return [(k, o["asset"].identity, o["deadline"]) for k, o in enumerate(u.body) if isinstance(o, ir.Op) and
            o.name == "PRELOAD" and isinstance(o["asset"], ir.AssetRef)]  # fmt: skip


# ---- where a block's PRELOAD may go -------------------------------------------------------------------------------


def test_a_calls_lead_in_holds_the_items_every_path_from_which_reaches_it_passing_no_other_call() -> None:
    """The runtime's one prefetch slot (script.md section 2): a CALL on the way takes or overwrites it, a return drops
    it. Items 0-3 reach the CALL at 4 on every path (the branch at 1 rejoins at the label); after it, item 5 reaches the
    CALL at 6, but items 7-8 lie where one path ends at the RET (no lead-in of the CALL at 9)."""
    u = caller(
        wait(1, 10),
        jump_if(2, "a"),
        wait(3, 10),
        ir.Label("a"),
        call(4, "sub"),
        wait(5, 10),
        call(6, "other"),
        wait(7, 10),
        jump_if(8, "end"),
        call(9, "sub"),
        ir.Label("end"),
        ir.op("RET", 10),
    )
    leads = blocks.Leads({"main": u})
    assert leads("main", 4) == {0, 1, 2, 3}
    assert leads("main", 6) == {5}  # not 4 (the CALL before it) nor 0-3 (beyond it)
    assert leads("main", 9) == frozenset()  # item 8's other path reaches the RET first


def test_the_capacity_is_the_rule_exactly() -> None:
    """resources.md section 6: needed_us(queued + n) <= ahead exactly when n <= capacity(ahead, queued)."""
    for ahead in (100_000, 275_439, 450_000, 3_000_000):
        for queued in (0, 7, MIB):
            c = blocks.capacity(ahead, queued)
            assert preload.needed_us(queued + c) <= ahead < preload.needed_us(queued + c + 1) or c < 0


# ---- the placement ------------------------------------------------------------------------------------------------


def test_a_callees_block_is_preloaded_at_the_latest_lead_in_item_its_size_allows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ruling LR-7: given the block's bytes, the PRELOAD goes to the latest lead-in item where the rule holds (1 MiB
    needs 275.4 ms: the item 400 ms before the CALL; 2 MiB need 450.9 ms: the item 800 ms before), its deadline the
    least time to the CALL; before the ops pass 9 put at that item, with each later item moved (a seed: the hook placing
    nothing, as the plan did before, leaves the CALL unpreloaded)."""
    main = caller(wait(1, 400), wait(2, 400), wait(3, 400), call(4, "sub"), ir.op("END", 5))
    plan = planned(main, monkeypatch)
    assert [(u.unit, u.index, u.callee, [s.item for s in u.walk]) for u in plan.uses] == [("main", 3, "sub", [2, 1, 0])]
    units, moved = plan.hook({"main": main, "sub": SUB})({"sub": MIB, "main": 2048, "other": 2048})
    assert preloads(units["main"]) == [(2, "unit:sub:", 400)], "no PRELOAD brings the callee's block in before its CALL"
    assert moved["main"] == (0, 1, 2, 4, 5, 6)
    units, _ = plan.hook({"main": main, "sub": SUB})({"sub": 2 * MIB, "main": 2048, "other": 2048})
    assert preloads(units["main"]) == [(1, "unit:sub:", 800)]
    o = units["main"].body[1]
    assert isinstance(o, ir.Op) and o["flags"] == int(g.PreloadFlags.PIN_UNTIL_USED) and o.src is None
    shifted = blocks.Blocks(plan.uses, (), {"main": (0, 3, 4, 5, 6)})  # pass 9 put two ops before item 1
    units, _ = shifted.hook({"main": main, "sub": SUB})({"sub": 2 * MIB})
    assert preloads(units["main"])[0][0] == 3


def test_a_call_with_no_time_since_the_frames_previous_call_is_short(monkeypatch: pytest.MonkeyPatch) -> None:
    """A CALL right after another (or at its frame's start) has no lead-in point: no PRELOAD can serve it with one
    slot (counted, `walked`); a block too large for every point is a short use whose PRELOAD goes to the earliest."""
    main = caller(wait(1, 200), call(2, "other"), call(3, "sub"), ir.op("END", 4))
    plan = planned(main, monkeypatch)
    walks = {u.callee: [s.item for s in u.walk] for u in plan.uses if u.unit == "main"}
    assert walks == {"other": [0], "sub": []}
    assert plan.walked()["calls_without_lead_in"] == 1
    use = next(u for u in plan.uses if u.callee == "other")
    assert use.chosen(MIB) == (use.walk[0], True)  # 200 ms holds no 1 MiB block: short, at the earliest point
    assert use.chosen(10) == (use.walk[0], False)


def test_a_call_right_after_another_is_preloaded_before_the_first_under_its_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ruling LR-102's remedy (script.md section 2: a level's blocks read ahead are a stack; a CALL enters its block
    where it was read and the blocks read before it stay under it): a CALL right after another has no lead-in, so its
    walk goes on past the first CALL into the frame; its PRELOAD goes there, before the first CALL's own, so its block
    is read first and lies under the first callee's (at one item the later-needed first). The seed: the walk stopping at
    the lead-in, as with the one slot, leaves the second CALL short with no PRELOAD."""
    main = caller(wait(1, 400), call(2, "other"), call(3, "sub"), ir.op("END", 4))
    plan = planned(main, monkeypatch)
    units, _ = plan.hook({"main": main, "sub": SUB, "other": OTHER})({"sub": MIB, "main": 2048, "other": 4096})
    got = preloads(units["main"])
    assert [(k, a) for k, a, _ in got] == [(0, "unit:sub:"), (1, "unit:other:")], f"no PRELOAD of the second: {got}"
    assert int(str(got[0][2])) >= int(str(got[1][2])) == 400
    use = next(u for u in plan.uses if u.callee == "sub")
    assert use.walk == () and [s.item for s in use.extended] == [1, 0] and use.calls == (1,)  # the first CALL's point


def test_both_branches_blocks_are_read_before_the_branch_and_each_call_finds_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # INV-IO-1
    """A branch whose two CALLs follow it at once (a condition's, as a choice's or a menu's): neither has a lead-in;
    each walk goes back past the branch, both PRELOADs go before it, and in each session the CALL taken finds its
    block: on top, or under the other's, which the CALL drops (the sessions' loaders run again with the prefetch stack
    per frame, `Blocks.check`; a seed: the one slot of before, where the PRELOAD read last takes the slot, stalls the
    other branch)."""
    monkeypatch.setattr("utsusemi.cli.timeline.seen_reads", lambda game, layouts: {})
    flag = ir.Val(g.ValKind.GFLAG, 5)
    main = caller(
        wait(1, 400),
        ir.op("JUMP_IF", 2, a=flag, cmp=int(g.Cmp.EQ), b=ir.imm(1), target=ir.LabelRef("b")),
        call(3, "sub"),
        ir.op("END", 4),
        ir.Label("b"),
        call(6, "other"),
        ir.op("END", 7),
    )
    units = {"main": main, "sub": SUB, "other": OTHER}
    entries = {"main": frozenset({(((int(g.ValKind.GFLAG), 5), 1),), ()})}
    reach = types.SimpleNamespace(entries=entries, reached={n: frozenset(range(len(u.body))) for n, u in units.items()})
    game = types.SimpleNamespace(menus={}, reach=reach)
    bodies = {n: u.body for n, u in units.items()}
    pins = residency.Pins(bodies, {}, {}, [residency.Sizes(FRAMES, TABLE, TILES)], clock=span.Clock({}))
    played = (cp._Played({}, {}, {}), frozenset[tuple[str, int, str]]())
    plan, sessions, starts, _ = cp._plan(units, (game, {}), pins, tl.Pacing({}, Fraction(45)), played)  # type: ignore[arg-type]
    logs = []
    for points, start in zip(sessions, starts, strict=True):
        log: list[tuple[object, ...]] = []
        preload.check(points, {}, preload.Checked(), {m.asset: m.blocks for m in start}, {}, log)
        logs.append(tuple(log))
    mains = [u for u in plan.blocks if u.unit == "main"]
    assert sorted(u.callee for u in mains) == ["other", "sub"] and all(not u.walk for u in mains)
    sizes = {"main": 2048, "sub": MIB, "other": MIB // 2}
    got = blocks.Blocks(tuple(plan.blocks), tuple(logs), {}).placements(sizes)
    assert got == {("main", 0, "sub"): 400, ("main", 0, "other"): 400}, f"not both before the branch: {got}"
    passes, ends = blocks.passes(sessions, plan.blocks)
    unit_blocks = blocks.Blocks(tuple(plan.blocks), tuple(logs), {}, passes, ends)
    facts, _ = unit_blocks.check(sizes)
    assert facts["stalls"] == facts["start_reads"] == 0 and facts["preloads_past_lead_in"] == 2, facts
    assert facts["late_block_reads"] == 0 and facts["reads_made_late"] == 0 and facts["held_blocks_most"] == 2
    # the runtime's table bounds the blocks held at once (a seed: a table of one)
    assert not any("blocks read ahead at once" in b for b in unit_blocks.check(sizes, 2)[1])
    assert any(
        "hold 2 unit blocks read ahead at once, the runtime's table 1" in b for b in unit_blocks.check(sizes, 1)[1]
    )


def test_a_preload_past_the_lead_in_goes_under_the_blocks_of_the_calls_it_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # INV-IO-1
    """`Blocks.choose`: the first CALL's large block is read from the earliest item, 900 ms ahead; the second
    CALL's small one would fit before the first CALL itself (the first callee runs 500 ms) or 300 ms before it, after
    the first's read, but read there it would lie above the first's and the first CALL would drop it: so it goes no
    later than the first's PRELOAD, at that item and read before it (the later-needed first), and both CALLs find
    their blocks (a seed: a point past the lead-in taken wherever it fits leaves the second CALL without its block: a
    stall, here counted as a start's read, the session showing nothing)."""
    monkeypatch.setattr("utsusemi.cli.timeline.seen_reads", lambda game, layouts: {})
    main = caller(wait(1, 300), wait(2, 300), wait(3, 300), call(4, "other"), call(5, "sub"), ir.op("END", 6))
    other = ir.Unit("other", "0123456789abcded", (wait(1, 500), ir.op("RET", 2)))  # 500 ms from its CALL to the next
    units = {"main": main, "sub": SUB, "other": other}
    game = types.SimpleNamespace(menus={}, reach=None)
    bodies = {n: u.body for n, u in units.items()}
    pins = residency.Pins(bodies, {}, {}, [residency.Sizes(FRAMES, TABLE, TILES)], clock=span.Clock({}))
    played = (cp._Played({}, {}, {}), frozenset[tuple[str, int, str]]())
    plan, sessions, starts, _ = cp._plan(units, (game, {}), pins, tl.Pacing({}, Fraction(45)), played)  # type: ignore[arg-type]
    logs = []
    for points, start in zip(sessions, starts, strict=True):
        log: list[tuple[object, ...]] = []
        preload.check(points, {}, preload.Checked(), {m.asset: m.blocks for m in start}, {}, log)
        logs.append(tuple(log))
    passes, ends = blocks.passes(sessions, plan.blocks)
    unit_blocks = blocks.Blocks(tuple(plan.blocks), tuple(logs), {}, passes, ends)
    sizes = {"main": 2048, "other": 2 * MIB, "sub": 64 << 10}
    placed = unit_blocks.placements(sizes)
    assert placed[("main", 0, "other")] == 900 and ("main", 0, "sub") in placed, placed
    assert unit_blocks.order(sizes)[("main", 0)] == ["sub", "other"]
    facts, bad = unit_blocks.check(sizes)
    assert facts["stalls"] == facts["start_reads"] == 0 and bad == [], (facts, bad)


def test_a_call_right_after_its_levels_entry_is_read_for_that_level_by_its_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # INV-IO-1
    """Ruling LR-188 (`PRELOAD_FOR`): `sub` calls `other` at its first item, so no point of its own frame can read
    `other`'s block; the walk goes on into the frame that entered it, and `main` reads that block for `sub`'s level 600
    ms ahead, before its own PRELOAD of `sub` (the later-needed first); `main`'s CALL of `sub` hands it over and the
    CALL finds it (a seed: no walk into the entering frame leaves the CALL without its block)."""
    monkeypatch.setattr("utsusemi.cli.timeline.seen_reads", lambda game, layouts: {})
    main = caller(wait(1, 600), call(2, "sub"), ir.op("END", 3))
    sub = ir.Unit("sub", "0123456789abcdee", (call(1, "other"), ir.op("RET", 2)))
    units = {"main": main, "sub": sub, "other": OTHER}
    game = types.SimpleNamespace(menus={}, reach=None)
    bodies = {n: u.body for n, u in units.items()}
    pins = residency.Pins(bodies, {}, {}, [residency.Sizes(FRAMES, TABLE, TILES)], clock=span.Clock({}))
    played = (cp._Played({}, {}, {}), frozenset[tuple[str, int, str]]())
    plan, sessions, starts, _ = cp._plan(units, (game, {}), pins, tl.Pacing({}, Fraction(45)), played)  # type: ignore[arg-type]
    logs = []
    for points, start in zip(sessions, starts, strict=True):
        log: list[tuple[object, ...]] = []
        preload.check(points, {}, preload.Checked(), {m.asset: m.blocks for m in start}, {}, log)
        logs.append(tuple(log))
    passes, ends = blocks.passes(sessions, plan.blocks)
    unit_blocks = blocks.Blocks(tuple(plan.blocks), tuple(logs), {}, passes, ends)
    sizes = {"main": 2048, "sub": 2048, "other": MIB}
    entered = [k for k, u in enumerate(unit_blocks.uses) if u.unit == "sub" and u.frame != (0,)]  # sub under main
    assert len(entered) == 1
    step, short = unit_blocks.choose(sizes)[entered[0]]
    assert not short and step is not None, "the CALL right after its level's entry has no read in time"
    facts, _ = unit_blocks.check(sizes)  # sub's own session (its CALL at its start, nothing shown): a start's read
    assert facts["stalls"] == 0 and facts["start_reads"] == 1, facts
    assert unit_blocks.placements_for(sizes) == {("main", 0, "other", "sub"): 600}
    units2, _ = unit_blocks.hook(units)(sizes)
    ops = [o for o in units2["main"].body if isinstance(o, ir.Op) and o.name.startswith("PRELOAD")]
    assert [(o.name, o["asset"]) for o in ops] == [
        ("PRELOAD_FOR", ir.AssetRef("unit:other:")),
        ("PRELOAD", ir.AssetRef("unit:sub:")),
    ]
    assert ops[0]["unit"] == ir.UnitRef("sub") and ops[0]["deadline"] == 600
    assert facts["preloads_for_callee"] == 1


def test_a_preload_never_parts_a_command_and_never_crosses_the_frames_previous_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The walk takes only items that start a source command (`preload.at_command_starts`) and stops at the frame's
    previous CALL, whose callee's points it never enters (a seed: the walk taking points of another frame steps into
    the callee, whose items 2 and 3 share the lead-in's indices)."""
    second = ir.op("SET", 3, dst=ir.Val(g.ValKind.LWORK, 1), src=ir.imm(1))  # command 3's second op
    main = caller(wait(1, 300), call(2, "other"), wait(3, 300), second, call(4, "sub"), ir.op("END", 5))
    other = ir.Unit("other", "0123456789abcded", (*(wait(k, 50) for k in range(1, 4)), ir.op("RET", 4)))
    plan = planned(main, monkeypatch, other)
    use = next(u for u in plan.uses if u.callee == "sub")
    assert [s.item for s in use.walk] == [2]  # item 3 is the second op of command 3; item 1 is the CALL


# ---- the price ----------------------------------------------------------------------------------------------------


LINE = caller(wait(1, 10), wait(2, 10), call(3, "sub"), wait(4, 10))  # the points' items: a CALL at item 2


def pt(index: int, ms: int, enters: str = "", **pins: int) -> preload.Point:
    return preload.Point("main", index, ms * 1000, dict(pins), enters=enters)


def priced(
    points: list[preload.Point], at: list[preload.Placement], sizes: dict[str, int]
) -> tuple[JsonObject, list[str]]:
    """One session's plan over `LINE` with its loader logged, priced at `sizes`."""
    plan = preload.Plan(blocks.Leads({"main": LINE}))
    plan.session(points)
    log: list[tuple[object, ...]] = []
    preload.check(points, preload.at_items(at), preload.Checked(), {}, {}, log)
    return blocks.Blocks(tuple(plan.blocks), (tuple(log),), {}).check(sizes)


def test_a_blocks_read_is_priced_in_the_loaders_queue_and_its_call_finds_it() -> None:  # INV-IO-1
    """INV-IO-1 with the blocks: the PRELOAD the plan places reads in time and the CALL finds the block; a block too
    large for its lead-in is a stall at the CALL once the session has shown something (a seed: 16 MiB in 1 s at the
    planning throughput)."""
    points = [pt(0, 0, x=1), pt(1, 500, x=1), pt(2, 1000, "sub", x=1), pt(3, 1100, x=1)]
    facts, bad = priced(points, [], {"sub": MIB})
    assert bad == [] and facts["preloads"] == 1 and facts["stalls"] == 0 and facts["late_block_reads"] == 0
    facts, bad = priced(points, [], {"sub": 16 * MIB})
    assert facts["short_uses"] == 1 and facts["stalls"] == 1 and facts["start_reads"] == 0
    assert any("no PRELOAD reads in time" in b for b in bad)


def test_a_call_before_anything_is_shown_is_a_start_read() -> None:  # INV-IO-1
    """Ruling W4-R16 S4 (resources.md section 6): before the session's first present a stall is the start's read,
    which the runtime does not count (play.c load_phase); a CALL no PRELOAD serves before anything is shown (no picture
    pinned, no message typed) is counted apart and fails nothing, and the same CALL after a picture shows is a residency
    stall (a seed: the same session with the picture pinned from its start)."""
    points = [pt(0, 0), pt(1, 500), pt(2, 1000, "sub"), pt(3, 1100)]
    facts, bad = priced(points, [], {"sub": 16 * MIB})
    assert facts["stalls"] == 0 and facts["short_uses"] == 0 and bad == [], "a start's read counted as a stall"
    assert facts["start_reads"] == 1
    shown = [pt(0, 0, x=1), pt(1, 500, x=1), pt(2, 1000, "sub", x=1), pt(3, 1100, x=1)]
    facts, bad = priced(shown, [], {"sub": 16 * MIB})
    assert facts["start_reads"] == 0 and facts["stalls"] == 1 and any("residency stall" in b for b in bad)


def test_the_blocks_reads_that_make_a_pictures_read_late_fail() -> None:  # INV-IO-1
    """A picture's read timed alone (2 MiB from 100 ms, due 15 ms after it ends at the planning throughput) is late
    once a block's read due before it (its CALL 175 ms after the PRELOAD) takes the loader first: 290 000 bytes, which
    the rule admits 175 ms ahead, add their read time (a seed for the price: the block's bytes counted in the queue; a
    2 KiB block leaves the picture in time)."""
    read = -(-32 * preload.BLOCK // preload.RATE) // 1000 + 1  # ms
    block = 290_000 / preload.RATE / 1000  # ms
    assert preload.needed_us(290_000) <= 175_000 < (read + 15) * 1000 < (read + block) * 1000
    points = [pt(0, 0), pt(1, 100), pt(2, 275, "sub"), pt(3, 100 + read + 25, x=32)]
    pic = preload.Placement("main", 1, "x", read + 15, 32, False, 32 * preload.BLOCK)
    facts, bad = priced(points, [pic], {"sub": 2048})
    assert facts["reads_made_late"] == 0 and bad == []
    facts, bad = priced(points, [pic], {"sub": 290_000})
    assert facts["preloads"] == 1 and facts["stalls"] == 0
    assert facts["reads_made_late"] == 1 and any("make 1 other reads late" in b for b in bad)


def test_a_second_preload_of_the_block_the_level_holds_reads_nothing() -> None:  # INV-IO-1
    """As the runtime runs it (ruling LR-97; vm_unit.c us_vm_prefetch): a PRELOAD of a block the level holds, read or
    being read, reads nothing. Session 0 alone reads the 1 MiB block from item 0 (950 ms ahead); a second session whose
    walk is item 1 alone (50 ms ahead) adds a PRELOAD there, which session 0 passes too: its block, held, is not read
    again and its CALL finds it; the second session's own read, 50 ms ahead, is short and stalls (a seed: a replay that
    reads the held block again makes session 0 stall too)."""
    points = [pt(0, 0, x=1), pt(1, 900, x=1), pt(2, 950, "sub", x=1), pt(3, 1000, x=1)]
    plan = preload.Plan(blocks.Leads({"main": LINE}))
    plan.session(points)
    log: list[tuple[object, ...]] = []
    preload.check(points, {}, preload.Checked(), {}, {}, log)
    one = blocks.Blocks(tuple(plan.blocks), (tuple(log),), {})
    assert one.placements({"sub": MIB}) == {("main", 0, "sub"): 950} and one.check({"sub": MIB})[0]["stalls"] == 0
    late = one.uses[0].walk[0]
    twice = blocks.Blocks(
        (one.uses[0], blocks.Use(1, "main", 2, 2, 950_000, "sub", (late,), one.uses[0].src)), (tuple(log), ()), {}
    )
    assert twice.placements({"sub": MIB}) == {("main", 0, "sub"): 950, ("main", 1, "sub"): 50}
    facts, bad = twice.check({"sub": MIB})
    assert facts["preloads"] == 2 and facts["stalls"] == 1 and facts["short_uses"] == 1
    assert len([b for b in bad if "residency stall" in b]) == 1  # one CALL site, the second session's


def test_a_call_only_a_flag_reaches_gets_its_preload_from_a_remainder_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling LR-97 (the 226d7b6d… block waits): a CALL on a path a flag decides, which no session from the empty state
    runs, is reached by the whole-game replay; the remainder's session from the state the replay enters the unit with is
    kept for it, so the CALL gets its use and its PRELOAD (a seed: without the remainder for CALLs it has none)."""
    monkeypatch.setattr("utsusemi.cli.timeline.seen_reads", lambda game, layouts: {})
    flag = ir.Val(g.ValKind.GFLAG, 5)
    main = caller(
        wait(1, 400),
        ir.op("JUMP_IF", 2, a=flag, cmp=int(g.Cmp.EQ), b=ir.imm(1), target=ir.LabelRef("b")),
        ir.op("END", 3),
        ir.Label("b"),
        wait(4, 400),
        call(5, "sub"),
        ir.op("END", 6),
    )
    units = {"main": main, "sub": SUB}
    entries = {"main": frozenset({(((int(g.ValKind.GFLAG), 5), 1),), ()})}
    reach = types.SimpleNamespace(entries=entries, reached={"main": frozenset(range(len(main.body))), "sub": {0}})
    game = types.SimpleNamespace(menus={}, reach=reach)
    bodies = {n: u.body for n, u in units.items()}
    pins = residency.Pins(bodies, {}, {}, [residency.Sizes(FRAMES, TABLE, TILES)], clock=span.Clock({}))
    lowered: tuple[object, dict[str, object]] = (game, {})
    played = (cp._Played({}, {}, {}), frozenset[tuple[str, int, str]]())
    plan, _, _, doc = cp._plan(units, lowered, pins, tl.Pacing({}, Fraction(45)), played)  # type: ignore[arg-type]
    uses = [(u.unit, u.index, u.callee) for u in plan.blocks]
    assert ("main", 5, "sub") in uses, f"no session runs the CALL a flag decides: uses {uses}"
    assert doc["remainder_sessions_kept"] == 1 and doc["calls_no_session_runs"] == 0
