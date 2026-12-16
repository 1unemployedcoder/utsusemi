# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""A file's statements specialised into straight code over the IR's control flow (the first half of pass 1,
`docs/design/subsystems/converter.md` section 2: constant folding, the base machine compiled away).

BGI's locals live in the interpreter's frame; the bytecode has none (script.md section 4: flags, work words,
transient registers). Every local is evaluated at conversion where its value is known there: constants and
strings stored into option or keyframe arrays, loop counters that start and step by constants. The code is
specialised by those known values (online partial evaluation): a branch whose condition is known is resolved
(a loop with a constant bound unrolls), a program point is emitted once per distinct set of known values of
the locals still read after it, and a branch on a value only the run knows (a flag, a choice's result) becomes
`JUMP_IF`. A local that receives such a value becomes a variable: a local work word the game never uses
(saved with the game, so a local that lives across a wait survives a resume). A local read before any store
reads 0: observed on the reference (a pass counter of one scene that is incremented before its first store
counts its passes from 1 in every trace that runs it; the format documentation is silent on a frame's initial
contents); a local the run keeps is set to 0 in its variable when the unit starts. A command whose result an
expression uses writes it to that local's variable, or to a register when a branch consumes it at once.

The output is a sequence of labels, the IR's control and variable ops (`JUMP`, `JUMP_IF`, `SET`, `CALC`,
`RET`) and command calls whose arguments are evaluated (integers, strings, array snapshots, or a variable
the run fills); the command lowering (`lower`) turns each call into its ops. Where the original runs a command
(a call, a read of a work word or flag, the skip state) or a command-less statement (a store, a jump, a branch or
a return of the base machine, `program.commandless`), a `Mark` names its site, in the order the original runs
them: each carries a seen flag in the original, which the seen state follows (ruling W3-R31, `bgi.seen`).
"""

from __future__ import annotations

import bisect
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass

from ..common import ConverterError
from ..gen import ops as g
from ..ir import model as ir
from . import program as pg


class SpecializeError(ConverterError):
    """A value the conversion needs that only the run knows, or code the specialiser cannot bound."""


@dataclass(frozen=True)
class Array:
    """A local array passed to a command: its known cells (byte offset from the address passed -> value)."""

    cells: tuple[tuple[int, int | str], ...]

    def at(self, offset: int) -> int | str:
        for k, v in self.cells:
            if k == offset:
                return v
        raise SpecializeError(f"array cell {offset} was never set")


Arg = int | str | Array | ir.Val


@dataclass(frozen=True)
class SCall:
    """A command call with its evaluated arguments, and the variable its result goes to (None: unused)."""

    offset: int
    token: int
    args: tuple[Arg, ...]
    result: ir.Val | None


@dataclass(frozen=True)
class Mark:
    """An original command (a call: just before it, after the reads of its arguments) or command-less statement that
    runs here: its site, for the seen state (ruling W3-R31)."""

    offset: int


Item = SCall | ir.Op | ir.Label | Mark

_READ_KIND = {0x0E1: g.ValKind.LWORK, 0x0E3: g.ValKind.GWORK, 0x0E5: g.ValKind.LFLAG, 0x0E7: g.ValKind.GFLAG}
CHOICE_TOKEN = 0x168  # its handler also stores the result in local work 0 (the judgement of 0x168)
OPTION_BYTES = 16  # an option of 0x168's array: picture, x, y, label (four dwords; the judgement of 0x168)
SKIPPING_TOKEN = 0x12C  # folded: the read-only system value "skipping" (spec/bgi-coverage.toml)
_NEGATE = {"eq": "ne", "ne": "eq", "lt": "ge", "ge": "lt", "gt": "le", "le": "gt"}
_CALC = {"add": g.Calc.ADD, "sub": g.Calc.SUB, "mul": g.Calc.MUL}
SPECIALISATIONS_MAX = 1024  # emitted copies of one statement before the specialiser gives up


class _Dyn:
    """The value of a local only the run knows (it lives in the local's variable)."""

    def __repr__(self) -> str:
        return "DYN"


DYN = _Dyn()
Cell = tuple[int, int]
Value = int | str | _Dyn


def _stored(p: pg.Program) -> dict[int, set[int]]:
    stored: dict[int, set[int]] = {}
    for s in p.statements:
        if isinstance(s, pg.Store):
            stored.setdefault(s.addr.slot, set()).add(s.addr.offset)
    return stored


def _reads(e: pg.Expr, stored: Mapping[int, set[int]], out: set[Cell]) -> None:
    """The cells an expression reads (an array passed reads every stored cell of its slot from its address on)."""
    if isinstance(e, pg.Load):
        out.add((e.addr.slot, e.addr.offset))
    elif isinstance(e, pg.LocalAddr):
        out.update((e.slot, o) for o in stored.get(e.slot, ()) if o >= e.offset)
    elif isinstance(e, pg.Binary):
        _reads(e.a, stored, out)
        _reads(e.b, stored, out)


def _call_reads(s: pg.Call, stored: Mapping[int, set[int]]) -> set[Cell]:
    r: set[Cell] = set()
    n_opt = s.args[0] if s.token == CHOICE_TOKEN and s.args else None
    for a in s.args:
        if isinstance(a, pg.LocalAddr) and isinstance(n_opt, pg.Const):
            end = a.offset + OPTION_BYTES * n_opt.value  # a choice reads its count of options only
            r.update((a.slot, o) for o in stored.get(a.slot, ()) if a.offset <= o < end)
        else:
            _reads(a, stored, r)
    return r


def _flow(p: pg.Program, index_of: Mapping[int, int]) -> tuple[list[set[Cell]], list[Cell | None], list[list[int]]]:
    """Per statement: the cells it reads, the cell it overwrites, its successors."""
    stored = _stored(p)
    n = len(p.statements)
    gen: list[set[Cell]] = []
    kill: list[Cell | None] = []
    succ: list[list[int]] = []
    for i, s in enumerate(p.statements):
        r: set[Cell] = set()
        k: Cell | None = None
        nxt = [i + 1]
        if isinstance(s, pg.Call):
            r = _call_reads(s, stored)
        elif isinstance(s, pg.Store):
            _reads(s.value, stored, r)
            k = (s.addr.slot, s.addr.offset)
        elif isinstance(s, pg.Branch):
            _reads(s.cond, stored, r)
            nxt = [i + 1, index_of[s.target]]
        elif isinstance(s, pg.Jump):
            nxt = [index_of[s.target]]
        elif isinstance(s, pg.Return):
            nxt = []
        gen.append(r)
        kill.append(k)
        succ.append([j for j in nxt if j < n])
    return gen, kill, succ


def _live_cells(p: pg.Program, index_of: Mapping[int, int]) -> list[frozenset[Cell]]:
    """Per statement, the local cells a later statement may read before overwriting them."""
    gen, kill, succ = _flow(p, index_of)
    live: list[set[Cell]] = [set() for _ in gen]
    changed = True
    while changed:
        changed = False
        for i in range(len(gen) - 1, -1, -1):
            out: set[Cell] = set().union(*(live[j] for j in succ[i]))
            k = kill[i]
            if k is not None and k not in gen[i]:
                out.discard(k)
            new = gen[i] | out
            if new != live[i]:
                live[i] = new
                changed = True
    return [frozenset(x) for x in live]


# command arguments (token, 1-based) that may be a variable the run fills (a `val` operand of their op; a shake's
# speed feeds SHAKE.segment, ruling W3-R11)
VAL_ARGS = frozenset(
    {(0x0E0, 2), (0x0E2, 2), (0x0E4, 2), (0x0E6, 2), (0x0A0, 1), (0x230, 1), (0x232, 1), (0x236, 2), (0x238, 2)}
)
# folded inputs of the text and layout passes (spec/bgi-coverage.toml): a value only the run knows is recorded as
# such for those passes, so it does not force its local to be a constant
LAYOUT_INPUTS = frozenset({0x141, 0x142, 0x146, 0x147, 0x14B, 0x14C})


def _needed_slots(p: pg.Program) -> frozenset[int]:
    """The local slots whose values the conversion needs as constants: they reach a command argument that is not
    a variable operand, or an array passed to a command, directly or through stores into such slots. Every
    other local is kept in its variable (its loop is not unrolled, its code not copied)."""

    def slots_of(e: pg.Expr, out: set[int]) -> None:
        if isinstance(e, pg.Load):
            out.add(e.addr.slot)
        elif isinstance(e, pg.LocalAddr):
            out.add(e.slot)
        elif isinstance(e, pg.Binary):
            slots_of(e.a, out)
            slots_of(e.b, out)

    needed: set[int] = set()
    flows: list[tuple[int, set[int]]] = []
    for s in p.statements:
        if isinstance(s, pg.Call):
            for k, a in enumerate(s.args, 1):
                if (s.token, k) not in VAL_ARGS and s.token not in LAYOUT_INPUTS:
                    slots_of(a, needed)
        elif isinstance(s, pg.Store):
            src: set[int] = set()
            slots_of(s.value, src)
            flows.append((s.addr.slot, src))
    changed = True
    while changed:
        changed = False
        for dst, src in flows:
            if dst in needed and not src <= needed:
                needed |= src
                changed = True
    return frozenset(needed)


class _Spec:
    """The specialiser of one file (see `specialize`)."""

    def __init__(self, p: pg.Program, spare: tuple[int, ...]) -> None:
        self.p = p
        self.offsets = [s.offset for s in p.statements]
        self.index_of = {t: bisect.bisect_left(self.offsets, t) for t in p.targets}
        self.targets = set(self.index_of.values())
        self.live = _live_cells(p, self.index_of)
        self.needed = _needed_slots(p)
        self.spare = list(spare)
        self.vars: dict[Cell, ir.Val] = {}
        self.out: list[Item] = []
        self.labels: dict[tuple[int, frozenset[tuple[Cell, Value]]], str] = {}
        self.copies: dict[int, int] = {}
        self.queue: deque[tuple[int, dict[Cell, Value], str]] = deque()
        self.emitted: set[str] = set()
        self.result_cells = {
            s.value.offset: s.addr for s in p.statements if isinstance(s, pg.Store) and isinstance(s.value, pg.Result)
        }
        self.reg = 0
        self.pending: dict[int, int] = {}  # call offset -> its index in out, while no value took its result
        self.init: list[ir.Op] = []  # the zeroing of the kept locals' variables at the unit's start
        self.negatives: list[int] = []  # stores of a negative constant into a kept local (ruling N3: counted)

    # ---- program points ----------------------------------------------------------------------------------------

    def key(self, idx: int, env: dict[Cell, Value]) -> tuple[int, frozenset[tuple[Cell, Value]]]:
        live = self.live[idx] if idx < len(self.live) else frozenset()
        return idx, frozenset((c, v) for c, v in env.items() if c in live)

    def label(self, idx: int, env: dict[Cell, Value]) -> str:
        k = self.key(idx, env)
        name = self.labels.get(k)
        if name is None:
            n = self.copies.get(idx, 0)
            if n >= SPECIALISATIONS_MAX:
                at = self.offsets[idx] if idx < len(self.offsets) else -1
                raise SpecializeError(f"more than {SPECIALISATIONS_MAX} specialisations of the statement at {at:#x}")
            self.copies[idx] = n + 1
            base = f"L{self.offsets[idx]:x}" if idx < len(self.offsets) else "Lend"
            name = base if n == 0 else f"{base}_{n}"
            self.labels[k] = name
            self.queue.append((idx, dict(env), name))
        return name

    def var(self, cell: Cell) -> ir.Val:
        v = self.vars.get(cell)
        if v is None:
            if not self.spare:
                raise SpecializeError("no local work word left for a local the run computes")
            v = ir.Val(g.ValKind.LWORK, self.spare.pop())
            self.vars[cell] = v
        return v

    def scratch(self) -> ir.Val:
        v = ir.Val(g.ValKind.REG, self.reg)
        self.reg = (self.reg + 1) % g.LIMITS["regs"]
        return v

    # ---- values --------------------------------------------------------------------------------------------------

    def value(self, e: pg.Expr, env: dict[Cell, Value], results: dict[int, ir.Val], at: int) -> Arg:
        if isinstance(e, pg.Const):
            return e.value
        if isinstance(e, pg.Text):
            return e.value
        if isinstance(e, pg.LocalAddr):
            cells = []
            for (slot, off), v in sorted(env.items()):
                if slot == e.slot and off >= e.offset:
                    if isinstance(v, _Dyn):
                        raise SpecializeError(f"an array the run computes is passed at {at:#x}")
                    cells.append((off - e.offset, v))
            return Array(tuple(cells))
        if isinstance(e, pg.Read):
            self.out.append(Mark(e.offset))  # the read command runs here (its own seen flag)
            return ir.Val(_READ_KIND[e.token], e.index)
        if isinstance(e, pg.Result):
            if e.offset not in results:
                k = self.pending.get(e.offset)
                if k is None:
                    raise SpecializeError(f"the result of the call at {e.offset:#x} is used at {at:#x} but not kept")
                c = self.out[k]
                assert isinstance(c, SCall)
                r = self.scratch()  # a result no local takes feeds the statement right after (INV-SCR-6 checks)
                self.out[k] = SCall(c.offset, c.token, c.args, r)
                results[e.offset] = r
            return results[e.offset]
        if isinstance(e, pg.Load):
            cell = (e.addr.slot, e.addr.offset)
            v = env.get(cell, 0)  # a local read before any store reads 0 (observed: the traces, see the module text)
            return self.var(cell) if isinstance(v, _Dyn) else v
        if isinstance(e, pg.Binary) and e.op in _CALC:
            a, b = self.value(e.a, env, results, at), self.value(e.b, env, results, at)
            if isinstance(a, int) and isinstance(b, int):
                return pg.s32({"add": a + b, "sub": a - b, "mul": a * b}[e.op])
            dst = self.scratch()
            self.out.append(ir.op("CALC", at, dst=dst, op_=_CALC[e.op], a=self.val(a, at), b=self.val(b, at)))
            return dst
        raise SpecializeError(f"a value the conversion cannot evaluate at {at:#x} ({type(e).__name__})")

    def val(self, v: Arg, at: int) -> ir.Val:
        """A value as a tagged operand (an immediate must fit the payload: no negative immediates, N3)."""
        if isinstance(v, ir.Val):
            return v
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 1 << ir.VAL_PAYLOAD_BITS:
            return ir.imm(v)
        raise SpecializeError(f"value {v!r} at {at:#x} is not an immediate the bytecode holds (ruling N3)")

    # ---- the walk ----------------------------------------------------------------------------------------------

    def run(self) -> list[Item]:
        # the frame starts zeroed (see the module text): every local the run keeps starts as 0 in its variable
        env: dict[Cell, Value] = {}
        kept = sorted(
            {(s.addr.slot, s.addr.offset) for s in self.p.statements if isinstance(s, pg.Store)}
            - {c for c in self.all_cells() if c[0] in self.needed}
        )
        for cell in kept:
            env[cell] = DYN
            self.init.append(ir.op("SET", None, dst=self.var(cell), src=ir.imm(0)))
        self.label(0, env)
        while self.queue:
            idx, env, name = self.queue.popleft()
            if name in self.emitted:
                continue
            self.emitted.add(name)
            self.out.append(ir.Label(name))
            if len(self.out) == 1:
                self.out.extend(self.init)
            self.block(idx, env)
        return _tidy(self.out)

    def all_cells(self) -> set[Cell]:
        return {(s.addr.slot, s.addr.offset) for s in self.p.statements if isinstance(s, pg.Store)}

    def block(self, idx: int, env: dict[Cell, Value]) -> None:
        results: dict[int, ir.Val] = {}
        first = True
        st = self.p.statements
        while True:
            if idx >= len(st):
                self.out.append(ir.op("RET", None))
                return
            if idx in self.targets and not first:
                name = self.label(idx, env)
                if name in self.emitted:
                    self.out.append(ir.op("JUMP", None, target=ir.LabelRef(name)))
                    return
                self.emitted.add(name)
                self.out.append(ir.Label(name))
                results = {}
            first = False
            s = st[idx]
            if pg.commandless(s):  # its own seen flag (ruling W3-R31)
                self.out.append(Mark(s.offset))
            if isinstance(s, pg.Call):
                self.call(s, env, results)
            elif isinstance(s, pg.Store):
                self.store(s, env, results)
            elif isinstance(s, pg.Jump):
                self.out.append(ir.op("JUMP", None, target=ir.LabelRef(self.label(self.index_of[s.target], env))))
                return
            elif isinstance(s, pg.Branch):
                taken = self.branch(s, env, results)
                if taken is True:
                    idx = self.index_of[s.target]
                    first = False
                    continue
            elif isinstance(s, pg.Return):
                self.out.append(ir.op("RET", None))
                return
            idx += 1

    def call(self, s: pg.Call, env: dict[Cell, Value], results: dict[int, ir.Val]) -> None:
        if s.token == SKIPPING_TOKEN:
            self.out.append(Mark(s.offset))
            results[s.offset] = ir.Val(g.ValKind.SYS, g.SysVal.SKIPPING)
            return
        args = tuple(self.value(a, env, results, s.offset) for a in s.args)
        self.out.append(Mark(s.offset))  # the command runs here, after the reads its arguments make
        dst: ir.Val | None = None
        if s.token == CHOICE_TOKEN:
            dst = ir.Val(g.ValKind.LWORK, 0)
        elif s.offset in self.result_cells:
            a = self.result_cells[s.offset]
            dst = self.var((a.slot, a.offset))
        if dst is not None:
            results[s.offset] = dst
        else:
            self.pending[s.offset] = len(self.out)
        self.out.append(SCall(s.offset, s.token, args, dst))

    def store(self, s: pg.Store, env: dict[Cell, Value], results: dict[int, ir.Val]) -> None:
        cell = (s.addr.slot, s.addr.offset)
        v = self.value(s.value, env, results, s.offset)
        if isinstance(v, int | str) and (s.addr.slot in self.needed or isinstance(v, str)):
            env[cell] = v
            return
        if isinstance(v, Array):
            raise SpecializeError(f"an address stored into a local at {s.offset:#x}")
        env[cell] = DYN
        dst = self.var(cell)
        if isinstance(v, int) and v < 0 and -v < 1 << ir.VAL_PAYLOAD_BITS:
            # a negative constant: the bytecode's immediates are unsigned (ruling N3), CALC wraps (i32)
            self.negatives.append(s.offset)
            self.out.append(ir.op("SET", s.offset, dst=dst, src=ir.imm(0)))
            self.out.append(ir.op("CALC", s.offset, dst=dst, op_=g.Calc.SUB, a=dst, b=ir.imm(-v)))
        elif v != dst:
            self.out.append(ir.op("SET", s.offset, dst=dst, src=self.val(v, s.offset)))

    def branch(self, s: pg.Branch, env: dict[Cell, Value], results: dict[int, ir.Val]) -> bool | None:
        """True when the branch is taken for certain, False when it is not, None when the run decides."""
        c = s.cond
        if not (isinstance(c, pg.Binary) and c.op in _NEGATE):
            raise SpecializeError(f"a branch at {s.offset:#x} on a value that is not a comparison")
        a, b = self.value(c.a, env, results, s.offset), self.value(c.b, env, results, s.offset)
        if isinstance(a, int) and isinstance(b, int):
            holds = {
                "eq": a == b,
                "ne": a != b,
                "lt": a < b,
                "le": a <= b,
                "gt": a > b,
                "ge": a >= b,
            }[c.op]
            return holds != s.if_zero
        op = _NEGATE[c.op] if s.if_zero else c.op
        target = self.label(self.index_of[s.target], env)
        self.out.append(
            ir.op(
                "JUMP_IF",
                s.offset,
                a=self.val(a, s.offset),
                cmp=int(g.Cmp[op.upper()]),
                b=self.val(b, s.offset),
                target=ir.LabelRef(target),
            )
        )
        return None


def _tidy(items: list[Item]) -> list[Item]:
    """Drop a `JUMP` to the label right after it and every label nothing jumps to (but the first)."""
    out: list[Item] = []
    for i, it in enumerate(items):
        if (
            isinstance(it, ir.Op)
            and it.name == "JUMP"
            and i + 1 < len(items)
            and isinstance(items[i + 1], ir.Label)
            and it["target"] == ir.LabelRef(items[i + 1].name)  # type: ignore[union-attr]
        ):
            continue
        out.append(it)
    used = {s.name for it in out if isinstance(it, ir.Op) for s in it.symbols() if isinstance(s, ir.LabelRef)}
    return [it for k, it in enumerate(out) if not isinstance(it, ir.Label) or it.name in used or k == 0]


def specialize(p: pg.Program, spare: tuple[int, ...]) -> list[Item]:
    """The specialised code of a file's statements; `spare` are the local work words the game never uses, the
    variables of the locals the run computes (taken from the end)."""
    return _Spec(p, spare).run()
