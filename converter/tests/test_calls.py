# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The call structure (utsusemi.ir.calls, ADR-0018 as amended by ruling LR-64): each CALL's mode from its continuation
(tail when only releases stand before a RET or the body's end, terminal before an END, push otherwise), the encoder's
check of the mode against the code with the deferrals it counts (psp.bytecode), the whole-game replay's call graph
(ir.replay), the measures over a graph (the deepest stack, the most deferrals, the most block bytes; a cycle that grows
one is unbounded) and the middle's failure above limits.call_depth (cli.timeline), the timeline's frames (a tail or
terminal caller's flow runs as nothing; the stack's depth)."""

from __future__ import annotations

from fractions import Fraction

import pytest

from utsusemi.cli.timeline import call_facts
from utsusemi.gen import ops as g
from utsusemi.ir import calls, replay
from utsusemi.ir import model as ir
from utsusemi.ir.clock import Chooser, Pacing
from utsusemi.ir.session import Frame, Session
from utsusemi.ir.timeline import Timeline
from utsusemi.psp import bytecode as bc

REV = "0123456789abcdef"
PUSH, TAIL, TERMINAL = calls.PUSH, calls.TAIL, calls.TERMINAL
REL = int(g.PreloadFlags.RELEASE)


def call(unit: str, src: int = 0x20) -> ir.Op:
    return ir.op("CALL", src, unit=ir.UnitRef(unit), mode=PUSH)


def wait(src: int) -> ir.Op:
    return ir.op("WAIT", src, time=10, flags=0)


def release(asset: str = "src:a/b:0") -> ir.Op:
    return ir.op("PRELOAD", None, asset=ir.AssetRef(asset), deadline=0, flags=REL)


def unit(name: str, *body: ir.Item) -> ir.Unit:
    return ir.Unit(name, REV, tuple(body))


def kind_of(*after: ir.Item) -> int:
    u = unit("u", call("v"), *after)
    return calls.kind(u.body, 0)


# ---- modes ------------------------------------------------------------------------------------------------------


def test_a_calls_mode_is_its_continuations() -> None:
    assert kind_of(ir.op("RET", 0x30)) == TAIL
    assert kind_of() == TAIL  # the body's end returns like RET
    assert kind_of(release(), ir.Label("x"), release(), ir.op("RET", 0x30)) == TAIL  # releases and labels pass
    assert (
        kind_of(ir.op("JUMP", 0x30, target=ir.LabelRef("end")), wait(0x40), ir.Label("end"), ir.op("RET", 0x50)) == TAIL
    )
    assert kind_of(release(), ir.op("END", 0x30)) == TERMINAL
    assert kind_of(wait(0x30), ir.op("RET", 0x40)) == PUSH  # the caller runs on
    pin = ir.op("PRELOAD", None, asset=ir.AssetRef("src:a/b:0"), deadline=5, flags=int(g.PreloadFlags.PIN_UNTIL_USED))
    assert kind_of(pin, ir.op("RET", 0x30)) == PUSH  # a pin is no release
    assert kind_of(ir.Label("top"), ir.op("JUMP", 0x30, target=ir.LabelRef("top"))) == PUSH  # a loop never returns
    one = ir.Batch(ir.op("COMMIT_NOW", 0x30, flags=0, tail=0))
    assert kind_of(one, ir.op("RET", 0x40)) == PUSH


def test_mark_writes_the_modes_and_modes_reads_them() -> None:
    u = unit("u", call("a", 0x10), wait(0x11), call("b", 0x12), release(), ir.op("END", 0x13))
    marked = calls.mark(u)
    assert calls.modes([marked]) == {("u", 0x10): PUSH, ("u", 0x12): TERMINAL}
    assert calls.mark(marked) is marked  # nothing to change: the same unit


# ---- the encoder's check ----------------------------------------------------------------------------------------


def _resolver() -> bc.Resolver:
    return bc.Resolver(lambda i: 1 << 27, lambda n: 0, lambda c: 0, lambda *x: 0)


def test_the_encoder_checks_each_mode_and_counts_the_deferrals() -> None:
    # tail: a release, a label with rows before it (the encoder's JUMP separates them), rows at the RET
    u = calls.mark(unit("u", wait(0x10), call("v", 0x11), release(), ir.Label("x"), ir.op("RET", 0x12)))
    seen = bc.Seen((0x10, 0x11, 0x12), ((0x10, 0), (0x11, 3), (0x12, 4)))  # before the WAIT, the label, the RET
    b = bc.block(u, (), _resolver(), seen=seen)
    assert b.deferrals == ((0x11, 3),)  # the release, the row before the label (at the JUMP), the row at the RET
    # a seed: the mode the operand says is not the code's
    wrong = unit("u", wait(0x10), ir.op("CALL", 0x11, unit=ir.UnitRef("v"), mode=PUSH), ir.op("RET", 0x12))
    with pytest.raises(bc.BytecodeError, match=r"says mode 0, its continuation's is 1"):
        bc.block(wrong, (), _resolver())
    claimed = unit("u", ir.op("CALL", 0x11, unit=ir.UnitRef("v"), mode=TAIL), wait(0x12), ir.op("RET", 0x13))
    with pytest.raises(bc.BytecodeError, match=r"says mode 1, its continuation's is 0"):
        bc.block(claimed, (), _resolver())


# ---- graphs and their measures ------------------------------------------------------------------------------------


def _graph(edges: dict[str, list[tuple[int, str]]], roots: list[str]) -> calls.Graph:
    names = sorted(edges)
    at = {n: i for i, n in enumerate(names)}
    return calls.Graph(
        tuple(names), tuple(tuple(sorted((s, at[c]) for s, c in edges[n])) for n in names), tuple(at[r] for r in roots)
    )


def test_push_tail_and_terminal_calls_measured() -> None:
    # r pushes a, a tail-calls b (deferring 2), b pushes c, c terminal-calls d (deferring 3), d pushes e
    g_ = _graph({"r": [(1, "a")], "a": [(2, "b")], "b": [(3, "c")], "c": [(4, "d")], "d": [(5, "e")], "e": []}, ["r"])
    modes = {("r", 1): PUSH, ("a", 2): TAIL, ("b", 3): PUSH, ("c", 4): TERMINAL, ("d", 5): PUSH}
    sizes = {"r": 100, "a": 200, "b": 300, "c": 400, "d": 500, "e": 600}
    m = calls.measure(g_, modes, sizes, {("a", 2): 2, ("c", 4): 3})
    # depth: r, b, c (a replaced by b) is two return points; after c's terminal call d and e: one
    assert m.deepest == 2 and m.unbounded == ()
    # deferrals: a's 2 until b's level returns; c's terminal call drops them and defers its own 3
    assert m.deferred == 3
    # bytes: r + b + c + d + e (a released, the cleared levels' blocks stay)
    assert m.resident == 100 + 300 + 400 + 500 + 600
    pushed = calls.measure(g_, dict.fromkeys(modes, PUSH), sizes)
    assert pushed.deepest == 5 and pushed.resident == sum(sizes.values()) and pushed.deferred == 0


def test_a_cycle_that_grows_the_stack_is_unbounded() -> None:
    loop = _graph({"r": [(1, "a")], "a": [(2, "b")], "b": [(3, "a")]}, ["r"])
    tails = {("r", 1): PUSH, ("a", 2): TAIL, ("b", 3): TAIL}
    assert calls.measure(loop, tails).unbounded == ()  # tail calls deferring nothing: a loop at one depth
    assert calls.measure(loop, tails, deferrals={("b", 3): 1}).unbounded == (("b", 3),)  # each round defers more
    assert calls.measure(loop, {**tails, ("a", 2): PUSH}).unbounded == (("b", 3),)  # each round pushes
    bad = calls.limits(calls.measure(loop, {**tails, ("a", 2): PUSH}))
    assert bad == ["a call on a cycle that never ends grows the stack: unit " + calls._h("b") + " site 0x3"]


def test_static_graph_and_the_limits() -> None:
    units = {"r": unit("r", call("a", 1), ir.op("END", 2)), "a": unit("a", wait(1), ir.op("RET", 2))}
    g_ = calls.static(units, ["r"])
    assert g_.units == ("a", "r") and g_.calls == ((), ((1, 0),)) and g_.roots == (1,)
    with pytest.raises(calls.CallsError):
        calls.static({"r": unit("r", call("nowhere", 1))}, ["r"])
    deep = calls.Measure(g.LIMITS["call_depth"] + 1, g.LIMITS["deferred"] + 1, 0, ())
    assert len(calls.limits(deep)) == 2 and calls.limits(calls.Measure(g.LIMITS["call_depth"], 0, 0, ())) == []


# ---- the replay's graph and the middle's check ---------------------------------------------------------------------


def _chain(n: int, tail: bool) -> dict[str, ir.Unit]:
    """u0 calls u1 ... u<n>, each a push (a wait after it) or a tail call; u<n> waits."""
    out = {}
    for k in range(n + 1):
        body: list[ir.Item] = [wait(0x10)]
        if k < n:
            body += [call(f"u{k + 1}")] + ([] if tail else [wait(0x30)])
        out[f"u{k}"] = calls.mark(unit(f"u{k}", *body, ir.op("RET", 0x40)))
    return out


def test_the_replays_graph_has_a_node_per_walk_and_the_middle_fails_above_the_call_depth() -> None:
    depth = g.LIMITS["call_depth"]
    units = _chain(depth + 1, tail=False)
    reach = replay.explore(units, ["u0"], {})
    assert reach.calls is not None and len(reach.calls.units) == depth + 2 and len(reach.calls.roots) == 1
    doc, bad = call_facts(units, reach)
    assert doc == {"push": depth + 1, "tail": 0, "terminal": 0, "deepest": depth + 1}
    assert bad == [f"timeline: the call stack reaches {depth + 1} return points, limits.call_depth is {depth}"]
    units = _chain(depth + 1, tail=True)
    doc, bad = call_facts(units, replay.explore(units, ["u0"], {}))
    assert doc["deepest"] == 0 and doc["tail"] == depth + 1 and bad == []


# ---- the timeline's frames ----------------------------------------------------------------------------------------


def test_the_timeline_runs_a_tail_callers_flow_as_nothing_and_tracks_the_depth() -> None:
    lib = unit("lib", wait(0x10), ir.op("RET", 0x11))
    caller = calls.mark(unit("a", call("lib", 0x20), release(), ir.op("JUMP", 0x21, target=ir.LabelRef("x")),
                             ir.Label("x"), ir.op("RET", 0x22)))  # fmt: skip
    root = unit("r", call("a", 0x30), wait(0x31), ir.op("END", 0x32))
    units = {"r": root, "a": caller, "lib": lib}
    depths: list[int] = []

    class Watched(Timeline):
        def op(self, s: Session, f: Frame, o: ir.Op, chooser: Chooser) -> int:
            depths.append(s.depth())
            return super().op(s, f, o, chooser)

    tl = Watched(units, Pacing(lengths={}, delay_per_byte_ms=Fraction(0)), {})
    steps = [(st.unit, st.op) for st in tl.run("r")]
    # a's JUMP and RET run but take no step; its release does, at lib's return
    assert steps == [("r", "CALL"), ("a", "CALL"), ("lib", "WAIT"), ("lib", "RET"), ("a", "PRELOAD"), ("r", "WAIT"),
                     ("r", "END")]  # fmt: skip
    # r's CALL at depth 0, a's at 1, lib inside a's level (a replaced) at 1, back in r at 0
    assert depths[:4] == [0, 1, 1, 1] and depths[-1] == 0
    terminal = calls.mark(unit("a", call("lib", 0x20), ir.op("END", 0x21)))
    tl = Watched({**units, "a": terminal}, Pacing(lengths={}, delay_per_byte_ms=Fraction(0)), {})
    depths.clear()
    assert [st.op for st in tl.run("r")] == ["CALL", "CALL", "WAIT", "RET"]  # the session ends in a's END
    assert depths == [0, 1, 0, 0, -1]  # lib runs as the session's root; a's END after it: the runtime holds no frame


def test_the_blocks_a_level_holds_read_ahead_count_at_its_items_and_under_the_callees_they_outlive() -> None:
    """Ruling LR-102's remedy (script.md section 2): a level may hold blocks read ahead past its calls' lead-ins
    (`psp.pack.holding`): all of them at its own items, and under a callee those still held at its call, a tail
    callee's too (its own block given back). The most resident counts them (a seed: without them the floor misses the
    parked blocks)."""
    units = {
        "a": ir.Unit("a", "0123456789abcdef", (ir.op("CALL", 1, unit=ir.UnitRef("b"), mode=PUSH), ir.op("END", 2))),
        "b": ir.Unit("b", "0123456789abcdee", (ir.op("CALL", 1, unit=ir.UnitRef("c"), mode=TAIL),)),
        "c": ir.Unit("c", "0123456789abcded", (ir.op("RET", 1),)),
    }
    graph = calls.static(units, ["a"])
    sizes = {"a": 100, "b": 200, "c": 400}
    plain = calls.measure(graph, calls.modes(units.values()), sizes)
    assert plain.resident == 100 + 400  # b's block given back as c enters
    held = {"a": 1000, "b": 50}  # a holds 1000 at its own items, 30 of them still at its CALL of b
    got = calls.measure(graph, calls.modes(units.values()), sizes, None, held, {("a", 1): 30, ("b", 1): 50})
    assert got.resident == max(100 + 1000, 100 + 30 + 50 + 400)  # its own items; under b and its tail callee c
    assert calls.measure(graph, calls.modes(units.values()), sizes, None, {}, {("a", 1): 900}).resident == 1400
