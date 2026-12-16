# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (`CALL`, `RET`, `END`, `[limits]` call_depth and deferred), script.md sections
# 2 and 4 (the call stack, the script arena), ADR-0018 as amended by ruling LR-64.
"""The call structure (ADR-0018, ruling LR-64): each `CALL`'s mode from its continuation, and over the whole-game
replay's paths the deepest call stack, the most deferrals pending at once and the most unit-block bytes resident.

- A `CALL`'s continuation is what its caller runs once the callee returns, through labels and `JUMP`s. Its mode
  (spec/bytecode.toml enums `call_mode`): **tail** when the continuation holds only `PRELOAD … release` ops before a
  `RET` or the body's end (which returns like `RET`), **terminal** when it holds only those before an `END`, **push**
  otherwise. A tail call replaces its caller's frame (no return point; the caller's block is released) and the VM
  defers the continuation's seen reads and releases to the level's return, where they run as the caller would have
  run them; a terminal call clears the call stack and runs the callee as the session's root (its return ends the
  session as the `END` would; the cleared levels never resume, their blocks stay resident until the session ends).
  So the modes change the frames a session holds, never what it runs or when (`mark` writes them into the units; the
  back end's encoder checks each against its code, `psp.bytecode`).
- A call graph (`Graph`): per node its unit and its calls as (the `CALL`'s source offset, the node it enters), and the
  root nodes. The whole-game replay's (`ir.replay`, `Reach.calls`) has a node per unit walk (a unit entered in one
  state: what follows from a call is what that walk's paths do); `static` has a node per unit and every `CALL` of the
  body (a synthetic package's, which no replay walks).
- `measure` walks a graph with the modes (and, where given, each tail or terminal call's deferrals, the units'
  block bytes in the arena and the bytes of the blocks each unit's level may hold read ahead past its calls' lead-ins,
  `ir.blocks`): the deepest stack of return points (a push call adds one, a tail call none, a terminal call starts
  again from none), the most deferrals pending at once (a tail call's are added to its level's, a terminal call's
  replace all), the most block bytes resident at once (a push and a terminal call keep the caller's block, a tail
  call releases it; a level's blocks read ahead count at its own items, and those still held at a call under the
  callee, a tail callee's too), and
  the calls on a cycle that grows any of them (a cycle runs forever: only one of tail calls that defer nothing is
  bounded)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from ..common import ConverterError, fnv1a64
from ..gen import ops as g
from . import model as ir

PUSH, TAIL, TERMINAL = int(g.CallMode.PUSH), int(g.CallMode.TAIL), int(g.CallMode.TERMINAL)
RELEASE = int(g.PreloadFlags.RELEASE)

Site = tuple[str, int]  # (unit, the CALL's source offset)


class CallsError(ConverterError):
    """A call graph the modes cannot describe: a callee that is no unit, a root that is no unit."""


def releases(o: ir.Op) -> bool:
    """Whether `o` is a `PRELOAD` that only releases a pin (`PRELOAD asset, deadline, release`), which a tail or a
    terminal call defers."""
    return o.name == "PRELOAD" and o["flags"] == RELEASE


def kind(body: Sequence[ir.Item], k: int) -> int:
    """The mode of the `CALL` at body item `k` from its continuation (see the module text)."""
    labels = {it.name: i for i, it in enumerate(body) if isinstance(it, ir.Label)}
    j, hops = k + 1, set()
    while j < len(body):
        it = body[j]
        if isinstance(it, ir.Label) or (isinstance(it, ir.Op) and releases(it)):
            j += 1
            continue
        if not isinstance(it, ir.Op):
            return PUSH
        if it.name == "JUMP":
            target = it["target"]
            if j in hops or not isinstance(target, ir.LabelRef) or target.name not in labels:
                return PUSH  # a loop that never returns, or a label the unit's own check refuses
            hops.add(j)
            j = labels[target.name]
            continue
        return TAIL if it.name == "RET" else TERMINAL if it.name == "END" else PUSH
    return TAIL


def mark(unit: ir.Unit) -> ir.Unit:
    """The unit with each `CALL`'s mode its continuation's (`kind`)."""
    body = list(unit.body)
    changed = False
    for k, it in enumerate(body):
        if isinstance(it, ir.Op) and it.name == "CALL" and it["mode"] != (m := kind(body, k)):
            body[k] = ir.op("CALL", it.src, unit=it["unit"], mode=m)
            changed = True
    return replace(unit, body=tuple(body)) if changed else unit


def modes(units: Iterable[ir.Unit]) -> dict[Site, int]:
    """Each `CALL`'s mode by (unit, source offset), as its operand says."""
    out: dict[Site, int] = {}
    for u in units:
        for o in u.ops():
            if o.name == "CALL" and o.src is not None:
                m = o["mode"]
                out[(u.name, o.src)] = m if isinstance(m, int) else PUSH
    return out


@dataclass(frozen=True)
class Graph:
    """Who calls whom (see the module text): per node its unit and its calls (the `CALL`'s source offset, the callee's
    node), and the root nodes."""

    units: tuple[str, ...]
    calls: tuple[tuple[tuple[int, int], ...], ...]
    roots: tuple[int, ...]


def static(units: Mapping[str, ir.Unit], roots: Sequence[str]) -> Graph:
    """The call graph of every `CALL` in the bodies, a node per unit (sorted by name), `roots` the session roots."""
    names = sorted(units)
    at = {n: i for i, n in enumerate(names)}
    calls = []
    for n in names:
        out = set()
        for o in units[n].ops():
            callee = o["unit"] if o.name == "CALL" else None
            if isinstance(callee, ir.UnitRef):
                if callee.name not in at:
                    raise CallsError(f"unit {units[n].file_hash:016x} calls a unit that does not exist")
                out.add((o.src if o.src is not None else -1, at[callee.name]))
        calls.append(tuple(sorted(out)))
    if any(r not in at for r in roots):
        raise CallsError("a session root that is not a unit")
    return Graph(tuple(names), tuple(calls), tuple(sorted({at[r] for r in roots})))


@dataclass(frozen=True)
class Measure:
    """What `measure` found over a graph's paths: the deepest stack of return points, the most deferrals pending at
    once, the most unit-block bytes resident at once (0 without the sizes) and the calls on a cycle that grows any of
    them."""

    deepest: int
    deferred: int
    resident: int
    unbounded: tuple[Site, ...]


NOTHING = Measure(0, 0, 0, ())  # no calls measured


@dataclass
class _Node:
    """One node's measures (an accumulator): the return points above its frame while it runs (`r`), the deepest stack
    after a terminal call within it (`t`), the block bytes from its frame up (`b`), the deferrals it adds on top of its
    level's (`e`) and the most after a terminal call within it (`x`)."""

    r: int = 0
    t: int = 0
    b: int = 0
    e: int = 0
    x: int = 0


def measure(
    graph: Graph,
    mode_of: Mapping[Site, int],
    sizes: Mapping[str, int] | None = None,
    deferrals: Mapping[Site, int] | None = None,
    held: Mapping[str, int] | None = None,
    parked: Mapping[Site, int] | None = None,
) -> Measure:
    """The graph's measures (see the module text) with each call's mode by (unit, source offset) (a call not given is a
    push), the units' block bytes in the arena, each tail or terminal call's deferrals, the bytes each unit's level may
    hold read ahead at its own items and, per call, those still held under its callee."""
    sizes = sizes or {}
    deferrals = deferrals or {}
    held = held or {}
    parked = parked or {}
    done: dict[int, _Node] = {}
    path: list[tuple[int, int, int]] = []  # the nodes being walked with the mode and deferrals of the call into each
    on: dict[int, int] = {}  # a node being walked: its place on `path`
    unbounded: set[Site] = set()

    def cyclic(n: int, unit: str, src: int, m: int, c: int) -> None:
        """A call into node `n` while it is walked: a cycle, bounded only when every call on it is a tail call deferring
        nothing (it runs on, at the same depth, deferrals and bytes, until some path leaves it)."""
        ring = [(mm, cc) for _, mm, cc in path[on[n] + 1 :]] + [(m, c)]
        if any(mm != TAIL or cc for mm, cc in ring):
            unbounded.add((unit, src))

    def walk(n: int) -> _Node:
        unit = graph.units[n]
        own = sizes.get(unit, 0)
        acc = _Node(b=own + held.get(unit, 0))
        for src, callee in graph.calls[n]:
            m = mode_of.get((unit, src), PUSH)
            c = deferrals.get((unit, src), 0) if m != PUSH else 0
            if callee in on:
                cyclic(callee, unit, src, m, c)
                continue
            got = done.get(callee)
            if got is None:
                on[callee] = len(path)
                path.append((callee, m, c))
                got = walk(callee)
                path.pop()
                del on[callee]
                done[callee] = got
            under = parked.get((unit, src), 0)
            if m == PUSH:
                acc.r, acc.b, acc.e = max(acc.r, 1 + got.r), max(acc.b, own + under + got.b), max(acc.e, got.e)
            elif m == TAIL:
                acc.r, acc.b, acc.e = max(acc.r, got.r), max(acc.b, under + got.b), max(acc.e, c + got.e)
            else:  # terminal: the stack starts again from the callee; the cleared levels' blocks stay resident
                acc.t, acc.b, acc.x = max(acc.t, got.r), max(acc.b, own + under + got.b), max(acc.x, c + got.e)
            acc.t, acc.x = max(acc.t, got.t), max(acc.x, got.x)
        return acc

    deepest = deferred = resident = 0
    for root in graph.roots:
        if root not in done:
            on[root] = 0
            path.append((root, PUSH, 0))
            done[root] = walk(root)
            path.pop()
            del on[root]
        got = done[root]
        deepest = max(deepest, got.r, got.t)
        deferred = max(deferred, got.e, got.x)
        resident = max(resident, got.b)
    return Measure(deepest, deferred, resident, tuple(sorted(unbounded)))


def limits(m: Measure) -> list[str]:
    """What a measure breaks of the runtime's tables (`limits.call_depth`, `limits.deferred`), one line each."""
    bad = [f"a call on a cycle that never ends grows the stack: unit {_h(u)} site {src:#x}" for u, src in m.unbounded]
    if m.deepest > g.LIMITS["call_depth"]:
        bad.append(f"the call stack reaches {m.deepest} return points, limits.call_depth is {g.LIMITS['call_depth']}")
    if m.deferred > g.LIMITS["deferred"]:
        bad.append(f"{m.deferred} deferrals pending at once, limits.deferred is {g.LIMITS['deferred']}")
    return bad


def _h(name: str) -> str:
    return f"{fnv1a64(name.encode()):016x}"
