# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""T-CODEC, the VM's side (docs/design/testing.md): the bytes the converter's encoder writes are the bytes the
runtime's VM runs, with the converter's meaning. Random synthetic sessions — variables set and computed (wrapping,
flags as booleans), forward branches and bounded loops on them, the virtual clock read into a variable, units called
and returning (by RET or by their code's end), timed waits and frame or hand-off yields — are laid out with the
generated encoder (`utsusemi.gen.ops`) into unit blocks (formats.toml [unit.block], `utsusemi.gen.formats`) and run
by the C VM (engine/tests/test_vm.c `run`, built by tools/engine-check.mk with the host flags and sanitizers), WAIT
and PAUSE timed as play times them. Its trace — every op's unit, word, name, virtual start and end — and its final
variables must equal the converter's own timeline of the same IR (`ir.timeline`, script.md sections 4-5) and the
variables its session stored: two implementations of the control flow and the clock agree on the encoded bytes."""

from __future__ import annotations

import os
import random
import struct
import subprocess
from collections import Counter
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import pytest

from utsusemi.common import runner
from utsusemi.gen import formats
from utsusemi.gen import ops as g
from utsusemi.ir import calls
from utsusemi.ir import model as ir
from utsusemi.ir.clock import Chooser, Pacing
from utsusemi.ir.session import Frame, Session
from utsusemi.ir.timeline import Timeline

ROOT = Path(__file__).resolve().parents[2]
SEED = 20261203
SESSIONS = 40
LWORK = 8  # the work words and flags the programs use (the loop counters above them)
LFLAG = 8
COUNTER = 32
REVISION = "0123456789abcdef"
# each op's class by name, called with its operand words (the ops these sessions use take no list)
_CLASSES: dict[str, Callable[..., g.Op]] = {c.SPEC.name: c for c in g.OPS.values()}


@pytest.fixture(scope="module")
def test_vm(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("engine-check")
    cmd = [
        str(runner.resolve("gmake")),
        "-s",
        f"-j{os.cpu_count() or 1}",  # the engine's sources side by side
        "-f",
        str(ROOT / "tools" / "engine-check.mk"),
        f"OUT={out}",
        f"{out}/host/test_vm",
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return out / "host" / "test_vm"


class _Watched(Timeline):
    """The timeline, holding on to its session for the variables it stored."""

    session: Session | None = None

    def op(self, s: Session, f: Frame, o: ir.Op, chooser: Chooser) -> int:
        self.session = s
        return super().op(s, f, o, chooser)


class _Gen:
    """A random session's units: each op with a source offset of its own (WAIT has a site)."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.src = 0
        self.labels = 0
        self.loops = 0

    def op(self, name: str, **operands: ir.Value) -> ir.Op:
        self.src += 4
        return ir.op(name, self.src, **operands)

    def label(self) -> str:
        self.labels += 1
        return f"L{self.labels}"

    def value(self) -> ir.Val:
        r = self.rng.random()
        if r < 0.4:
            big = self.rng.randrange(1 << ir.VAL_PAYLOAD_BITS)
            return ir.imm(self.rng.choice([0, 1, 2, 7, 100, (1 << ir.VAL_PAYLOAD_BITS) - 1, big]))
        if r < 0.85:
            return ir.Val(g.ValKind.LWORK, self.rng.randrange(LWORK))
        return ir.Val(g.ValKind.LFLAG, self.rng.randrange(LFLAG))

    def var(self) -> ir.Val:
        if self.rng.random() < 0.75:
            return ir.Val(g.ValKind.LWORK, self.rng.randrange(LWORK))
        return ir.Val(g.ValKind.LFLAG, self.rng.randrange(LFLAG))

    def simple(self) -> ir.Op:
        """An op without control flow: a store, a computation, the clock, a wait or a hold."""
        r = self.rng.random()
        if r < 0.25:
            return self.op("SET", dst=self.var(), src=self.value())
        if r < 0.5:
            calc = self.rng.choice(list(g.Calc))
            return self.op("CALC", dst=self.var(), op=int(calc), a=self.value(), b=self.value())
        if r < 0.6:
            return self.op("CLOCK", dst=ir.Val(g.ValKind.LWORK, self.rng.randrange(LWORK)))
        if r < 0.8:
            return self.op("WAIT", time=self.rng.choice([0, 1, 16, 17, 33, 100, 250]), flags=0)
        flags = self.rng.choice([0, int(g.PauseFlags.HANDOFF), int(g.PauseFlags.GATED)])
        return self.op("PAUSE", yields=self.rng.randrange(4), time=self.rng.choice([0, 5, 40]), flags=flags)

    def branch(self) -> list[ir.Item]:
        """A forward JUMP_IF (or JUMP) over one to three ops."""
        end = self.label()
        cmp = int(self.rng.choice(list(g.Cmp)))
        jump = (
            self.op("JUMP_IF", a=self.value(), cmp=cmp, b=self.value(), target=ir.LabelRef(end))
            if self.rng.random() < 0.8
            else self.op("JUMP", target=ir.LabelRef(end))
        )
        return [jump, *(self.simple() for _ in range(self.rng.randint(1, 3))), ir.Label(end)]

    def loop(self) -> list[ir.Item]:
        """A loop of one or two ops run 1 to 4 times on a counter of its own."""
        counter = ir.Val(g.ValKind.LWORK, COUNTER + self.loops)
        self.loops += 1
        top = self.label()
        body = [self.simple() for _ in range(self.rng.randint(1, 2))]
        n = ir.imm(self.rng.randint(1, 4))
        return [
            self.op("SET", dst=counter, src=ir.imm(0)),
            ir.Label(top),
            *body,
            self.op("CALC", dst=counter, op=int(g.Calc.ADD), a=counter, b=ir.imm(1)),
            self.op("JUMP_IF", a=counter, cmp=int(g.Cmp.LT), b=n, target=ir.LabelRef(top)),
        ]

    def body(self, callees: list[str], last: ir.Op) -> tuple[ir.Item, ...]:
        items: list[ir.Item] = []
        for _ in range(self.rng.randint(4, 14)):
            r = self.rng.random()
            if r < 0.55:
                items.append(self.simple())
            elif r < 0.75:
                items += self.branch()
            elif r < 0.85:
                items += self.loop()
            elif callees:
                items.append(self.op("CALL", unit=ir.UnitRef(self.rng.choice(callees)), mode=calls.PUSH))
        return (*items, last)


def _session(rng: random.Random) -> dict[str, ir.Unit]:
    """Three units: u0 the root (ends with END), u1 and u2 called (u1 may call u2), each returning by RET or by
    running off its code's end (its last op then a store), u1 at times ending the session; a CALL whose continuation
    is its unit's end is a tail or a terminal call (ADR-0018)."""
    gen = _Gen(rng)
    names = ["u0", "u1", "u2"]
    units: dict[str, ir.Unit] = {}
    for k, name in enumerate(names):
        if k == 0 or (k == 1 and rng.random() < 0.3):  # u1 may end the session itself: a terminal call at depth one
            last = gen.op("END")
        elif rng.random() < 0.5:
            last = gen.op("RET")
        else:
            last = gen.op("SET", dst=ir.Val(g.ValKind.LWORK, k), src=ir.imm(k))
        units[name] = calls.mark(ir.Unit(name, REVISION, gen.body(names[k + 1 :], last)))  # tail calls as they come
    return units


def _layout(u: ir.Unit, index: dict[str, int]) -> tuple[list[int], dict[int, int]]:
    """The unit's words by the generated encoder, and the word of each body item that is an op."""
    at: dict[int, int] = {}
    labels: dict[str, int] = {}
    pc = 0
    for k, it in enumerate(u.body):
        if isinstance(it, ir.Label):
            labels[it.name] = pc
        else:
            assert isinstance(it, ir.Op)
            at[k] = pc
            pc += 1 + len(it.spec.fixed)
    words: list[int] = []
    for k, it in enumerate(u.body):
        if not isinstance(it, ir.Op):
            continue
        after = at[k] + 1 + len(it.spec.fixed)
        args: dict[str, int] = {}
        for o, v in zip(it.spec.fixed, it.args, strict=True):
            if isinstance(v, ir.Val):
                args[o.name] = v.word
            elif isinstance(v, ir.LabelRef):
                args[o.name] = labels[v.name] - after
            elif isinstance(v, ir.UnitRef):
                args[o.name] = index[v.name]
            else:
                assert isinstance(v, int)
                args[o.name] = v
        words += g.encode(_CLASSES[it.name](**args))
    return words, at


def _block(words: list[int]) -> bytes:
    """A unit block (formats.toml [unit.block]): the header, its code from the section alignment on, no sites,
    no text runs, no seen rows."""
    head = formats.UnitBlock(
        code_words=len(words), site_count=0, pages=0, glyphs=0, asset_keys=0, pairs=0, variants=0, runs=0, seen=0
    ).pack()
    pad = bytes(formats.UNIT_BLOCK_SECTION_ALIGN_BYTES - len(head))
    return head + pad + struct.pack(f"<{len(words)}I", *words)


def _expect(units: dict[str, ir.Unit], at: dict[str, dict[int, int]]) -> list[str]:
    index = {n: k for k, n in enumerate(units)}
    tl = _Watched(units, Pacing(lengths={}, delay_per_byte_ms=Fraction(0)), menus={})
    lines = [f"op {index[s.unit]} {at[s.unit][s.index]} {s.op} {s.us} {s.us_end}" for s in tl.run("u0")]
    assert tl.session is not None
    stored = tl.session.vars
    lines += [f"lwork {i} {v}" for (kind, i), v in sorted(stored.items()) if kind == g.ValKind.LWORK and v != 0]
    lines += [f"lflag {i}" for (kind, i), v in sorted(stored.items()) if kind == g.ValKind.LFLAG and v != 0]
    return lines


def test_sessions_run_as_the_timeline_runs_them(test_vm: Path, tmp_path: Path) -> None:
    rng = random.Random(SEED)
    modes: Counter[int] = Counter()
    for n in range(SESSIONS):
        units = _session(rng)
        modes.update(calls.modes(units.values()).values())
        index = {name: k for k, name in enumerate(units)}
        data = struct.pack("<I", len(units))
        at: dict[str, dict[int, int]] = {}
        for name, u in units.items():
            words, at[name] = _layout(u, index)
            b = _block(words)
            data += struct.pack("<I", len(b)) + b
        f = tmp_path / f"session{n}.bin"
        f.write_bytes(data)
        run = subprocess.run([str(test_vm), "run", str(f)], capture_output=True, text=True, check=False)
        assert run.returncode == 0, run.stdout + run.stderr
        assert run.stdout.splitlines() == _expect(units, at), f"session {n}"
    assert min(modes[calls.PUSH], modes[calls.TAIL], modes[calls.TERMINAL]) > 0, modes  # every mode runs
