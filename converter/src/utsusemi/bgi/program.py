# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Format facts: OpenBGI docs/dev/formats/scenario.md (base tokens: `local`, `load`/`store`/`store2`, `jcc`,
# frames, `args`, the library compiler style); observed: the census's stack simulation and OpenBGI's
# decompiler output as a black box, checked against the JP copy's token streams.
"""A scenario file's token stream as statements: the stack machine evaluated into expression trees, the
first step of the lowering (`docs/design/subsystems/converter.md` section 2, `spec/bgi-coverage.toml`
`[[base]]`: the base machine is compiled away).

The machine, as the format documentation states it: `push v` an immediate, `str` a string, `addr` a code
address, `local n` the address of the local at frame - n; `load s` pops an address and pushes a dword
(`s` = 2 at every site of the game; a byte load, `s` = 0, never occurs and is refused); `store s` pops a
value then an address, `store2 s` an address then a value; `jmp` pops its target; `jcc c` pops its target
and a value and jumps when the value is zero (`c` = 0, every site of the game) or non-zero (`c` = 1);
`args n` reverses the top n values; a command pops its first argument first. Every scenario file of the
game is one function in the library style (a `line` token before every statement; arguments pushed right
to left; unary minus as `x * -1`): the frame prologue `push_fp; push N; add; set_fp`, `addr H; try`, the
body, `endtry`, the epilogue `push_fp; push N; sub; set_fp; ret`.

Values are tracked as expressions: constants fold (`add`, `sub`, `mul`, as the census folds them), a
local's address plus constants stays an address (option and keyframe arrays), the read commands of work
words and flags with a constant index become variable reads, every other command's result is the result
of its call. A statement ends at a `line` token or after `jmp`, `jcc`, `ret`, `endtry`; data left on the
stack then belongs to the statement's last command (a handler that pops in a subroutine, as the census
and the decompiler count it). The calls stay in token order; a call whose result an expression uses is
still a statement of its own, before the statement that uses it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace

from ..common import ConverterError
from . import scenario


class ProgramError(ConverterError):
    """A token stream the statement builder cannot read, with the offset."""


# ---- expressions ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Const:
    """An immediate (signed 32-bit)."""

    value: int


@dataclass(frozen=True)
class Text:
    """A string operand (a file name or a line of text; never printed: it is game data)."""

    value: str


@dataclass(frozen=True)
class LocalAddr:
    """The address of the local at frame - `slot`, plus a byte offset."""

    slot: int
    offset: int


@dataclass(frozen=True)
class CodeAddr:
    """A code address (a byte offset in the token stream)."""

    offset: int


@dataclass(frozen=True)
class Read:
    """A read of a work word or flag with a constant index: the reading command's token, the index and its site (the
    command's token offset)."""

    token: int
    index: int
    offset: int = 0


@dataclass(frozen=True)
class Result:
    """The value a command returned: the offset of its call."""

    offset: int


@dataclass(frozen=True)
class Load:
    """A dword loaded from a local's address."""

    addr: LocalAddr


@dataclass(frozen=True)
class Binary:
    """An arithmetic or comparison token over two values that did not fold (`op` its mnemonic)."""

    op: str
    a: Expr
    b: Expr


@dataclass(frozen=True)
class Opaque:
    """A value the builder does not model (a non-constant address, an unknown token's result)."""

    why: str


Expr = Const | Text | LocalAddr | CodeAddr | Read | Result | Load | Binary | Opaque

# the read commands of work words and flags (spec/bgi-coverage.toml: lwork, gwork, lflag, gflag)
READS = (0x0E1, 0x0E3, 0x0E5, 0x0E7)
_FOLD = {0x20: lambda a, b: a + b, 0x21: lambda a, b: a - b, 0x22: lambda a, b: a * b}
COMPARE = {0x30: "eq", 0x31: "ne", 0x32: "le", 0x33: "ge", 0x34: "lt", 0x35: "gt"}
_ARITH = {0x20: "add", 0x21: "sub", 0x22: "mul"}


def s32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v >= 1 << 31 else v


def fold(tok: int, a: Expr, b: Expr) -> Expr:
    """add/sub/mul of a (below) and b (on top): constants fold; a local's address plus or minus a constant
    stays an address; anything else is a `Binary` node."""
    if isinstance(a, Const) and isinstance(b, Const):
        return Const(s32(_FOLD[tok](a.value, b.value)))
    if tok == 0x20 and isinstance(a, LocalAddr) and isinstance(b, Const):
        return LocalAddr(a.slot, a.offset + b.value)
    if tok == 0x20 and isinstance(b, LocalAddr) and isinstance(a, Const):
        return LocalAddr(b.slot, b.offset + a.value)
    if tok == 0x21 and isinstance(a, LocalAddr) and isinstance(b, Const):
        return LocalAddr(a.slot, a.offset - b.value)
    return Binary(_ARITH[tok], a, b)


# ---- statements ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Call:
    """A command call: its token offset (the site), token and arguments in call order."""

    offset: int
    token: int
    args: tuple[Expr, ...]


@dataclass(frozen=True)
class Store:
    """A dword stored to a local's address."""

    offset: int
    addr: LocalAddr
    value: Expr


@dataclass(frozen=True)
class Jump:
    """`jmp` to a code offset."""

    offset: int
    target: int


@dataclass(frozen=True)
class Branch:
    """`jcc`: continue at `target` when `cond` is zero (`if_zero`) or non-zero."""

    offset: int
    cond: Expr
    target: int
    if_zero: bool


@dataclass(frozen=True)
class Return:
    """The end of the function (`endtry`, then the epilogue and `ret`)."""

    offset: int


Statement = Call | Store | Jump | Branch | Return


def reads(e: Expr) -> list[Read]:
    """The read commands an expression runs, in the order the machine runs them (the operand below first)."""
    if isinstance(e, Read):
        return [e]
    if isinstance(e, Binary):
        return reads(e.a) + reads(e.b)
    return []


def commandless(s: Statement) -> bool:
    """Whether a statement runs no command: a store, jump, branch or return of the base machine whose values read no
    work word or flag. In the original every token carries its own seen flag (census 33435ef1e4354c2b:12,
    :43-45: read before it runs, its byte range marked after), so such a statement has a seen state of its own: a jump
    into code already run reaches it seen between commands not seen (ruling W3-R31, `bgi.seen`)."""
    if isinstance(s, Call):
        return False
    if isinstance(s, Store):
        return not reads(s.value)
    if isinstance(s, Branch):
        return not reads(s.cond)
    return True


@dataclass(frozen=True)
class Program:
    """A file's statements in token order, the code offsets jumps name, the frame size and the leftover data
    no command took (kind, offset), as the census lists them."""

    statements: tuple[Statement, ...]
    targets: frozenset[int]
    frame: int
    anomalies: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Signature:
    """What the dispatch table says of a token: the values it pops and pushes."""

    args: int
    result: int


_BOUNDARY_AFTER = (0x18, 0x19, 0x1B, 0x1F)  # jmp, jcc, ret, endtry
_MARKERS = (scenario.LINE, scenario.LINEINFO, scenario.SRCINFO)
_PUSH_FP, _SET_FP, _JMP, _RET, _TRY, _ENDTRY = 0x10, 0x11, 0x18, 0x1B, 0x1E, 0x1F
_REFUSED_BASE = {0x1A: "call", 0x1C: "callfn", 0xF2: "rawcall", 0x1D: "setret"}


class _Builder:
    """The state of one file's evaluation (see `build`)."""

    def __init__(self, f: scenario.ScnFile, table: Mapping[int, Signature]) -> None:
        self.f = f
        self.table = table
        self.out: list[Statement] = []
        self.stack: list[Expr | None] = []  # None: a value no argument may take (endtry's result)
        self.last: int | None = None  # index in out of the statement's last command call
        self.pending_args: int | None = None
        self.targets: set[int] = set()
        self.anomalies: list[tuple[str, int]] = []
        self.frame = 0
        self.cuts: set[int] = set()  # token offsets where a statement may start (the stack is empty)

    def boundary(self, at: int) -> None:
        extra = [v for v in self.stack if v is not None and not isinstance(v, Result)]
        if extra:
            if self.last is not None:
                c = self.out[self.last]
                assert isinstance(c, Call)
                self.out[self.last] = replace(c, args=c.args + tuple(reversed(extra)))
            else:
                self.anomalies.append(("leftover_data_unattributed", at))
        self.stack.clear()
        self.last = None

    def pop(self, n: int, at: int) -> list[Expr]:
        if len(self.stack) < n:
            raise ProgramError(f"stack underflow at {at:#x}")
        vals = self.stack[len(self.stack) - n :]
        del self.stack[len(self.stack) - n :]
        if any(v is None for v in vals):
            raise ProgramError(f"a function's return value used as a value at {at:#x}")
        return [v for v in vals if v is not None]

    def step(self, t: scenario.Token) -> None:
        tok, at = t.token, t.offset
        if not self.stack and self.pending_args is None:
            self.cuts.add(at)
        if tok in _MARKERS:
            self.boundary(at)
            return
        if tok == scenario.ARGS:
            n = self.pending_args = t.operands[0]
            if n:
                self.stack[-n:] = self.stack[-n:][::-1]
            return
        if tok in _REFUSED_BASE:
            raise ProgramError(f"base token {_REFUSED_BASE[tok]} at {at:#x}: no file of the game uses it")
        if tok >= 0x40:
            self.command(t)
        else:
            self.base(t)
        self.pending_args = None
        if tok in _BOUNDARY_AFTER:
            self.boundary(at)

    def command(self, t: scenario.Token) -> None:
        sig = self.table.get(t.token)
        if sig is None:
            raise ProgramError(f"token {t.token:#x} at {t.offset:#x} is not in the dispatch table")
        n = self.pending_args if self.pending_args is not None else sig.args
        args = tuple(reversed(self.pop(n, t.offset)))  # the first argument was on top
        if t.token in READS and len(args) == 1 and isinstance(args[0], Const):
            self.stack.append(Read(t.token, args[0].value, t.offset))
            return
        self.out.append(Call(t.offset, t.token, args))
        self.last = len(self.out) - 1
        self.stack.extend([Result(t.offset)] * sig.result)

    def base(self, t: scenario.Token) -> None:
        tok, at, st = t.token, t.offset, self.stack
        if tok == scenario.PUSH:
            st.append(Const(s32(t.operands[0])))
        elif tok == scenario.STR:
            text = self.f.string_at(t.operands[0])
            if text is None:
                raise ProgramError(f"string operand outside the table at {at:#x}")
            st.append(Text(text))
        elif tok == scenario.LOCAL:
            st.append(LocalAddr(t.operands[0], 0))
        elif tok == scenario.ADDR:
            st.append(CodeAddr(t.operands[0]))
        elif tok in _FOLD or tok in COMPARE or tok == 0x3A:
            self.operator(tok, at)
        elif tok == scenario.LOAD:
            self.load(t)
        elif tok in (scenario.STORE, scenario.STORE2):
            self.store(t)
        else:
            self.flow(t)

    def operator(self, tok: int, at: int) -> None:
        if tok == 0x3A:  # lnot
            (a,) = self.pop(1, at)
            self.stack.append(Binary("eq", a, Const(0)))
            return
        a, b = self.pop(2, at)
        self.stack.append(fold(tok, a, b) if tok in _FOLD else Binary(COMPARE[tok], a, b))

    def flow(self, t: scenario.Token) -> None:
        tok, at = t.token, t.offset
        if tok == _JMP:
            (target,) = self.pop(1, at)
            self.out.append(Jump(at, self.code(target, at)))
        elif tok == scenario.JCC:
            cond, target = self.pop(2, at)
            if t.operands[0] not in (0, 1):
                raise ProgramError(f"jcc {t.operands[0]} at {at:#x}")
            self.out.append(Branch(at, cond, self.code(target, at), t.operands[0] == 0))
        elif tok == _ENDTRY:
            self.out.append(Return(at))
            self.stack.append(None)
        elif tok == _TRY:
            self.pop(1, at)  # the handler's address: the interpreter's error scope, nothing to run
        elif tok not in (_PUSH_FP, _SET_FP, _RET):  # the frame prologue and epilogue (checked by `build`)
            raise ProgramError(f"base token {tok:#x} at {at:#x}: no file of the game uses it")

    def code(self, v: Expr, at: int) -> int:
        if not isinstance(v, CodeAddr):
            raise ProgramError(f"a jump at {at:#x} to a computed address")
        self.targets.add(v.offset)
        return v.offset

    def load(self, t: scenario.Token) -> None:
        if t.operands[0] != 2:
            raise ProgramError(f"load {t.operands[0]} at {t.offset:#x}: only dword loads occur in the game")
        (addr,) = self.pop(1, t.offset)
        if not isinstance(addr, LocalAddr):
            raise ProgramError(f"a load at {t.offset:#x} from a computed address")
        self.stack.append(Load(addr))

    def store(self, t: scenario.Token) -> None:
        if t.operands[0] != 2:
            raise ProgramError(f"store {t.operands[0]} at {t.offset:#x}: only dword stores occur in the game")
        a, b = self.pop(2, t.offset)
        addr, value = (a, b) if t.token == scenario.STORE else (b, a)
        if not isinstance(addr, LocalAddr):
            raise ProgramError(f"a store at {t.offset:#x} to a computed address")
        self.out.append(Store(t.offset, addr, value))


def _frame(f: scenario.ScnFile) -> int:
    """The frame size of the prologue `push_fp; push N; add; set_fp` (and its epilogue before `ret`)."""
    toks = f.tokens
    head = [t.token for t in toks[:4]]
    tail = [t.token for t in toks[-5:]]
    if head != [_PUSH_FP, scenario.PUSH, 0x20, _SET_FP] or tail != [_PUSH_FP, scenario.PUSH, 0x21, _SET_FP, _RET]:
        raise ProgramError("not one library-style function (frame prologue / epilogue)")
    n = toks[1].operands[0]
    if toks[-4].operands[0] != n:
        raise ProgramError("the epilogue frees another frame size than the prologue allocates")
    others = [t.offset for t in toks[4:-5] if t.token in (_PUSH_FP, _SET_FP, _RET)]
    if others:
        raise ProgramError(f"a second frame or return at {others[0]:#x}")
    return n


def build(f: scenario.ScnFile, table: Mapping[int, Signature]) -> Program:
    """The statements of a parsed scenario file (see the module text)."""
    frame = _frame(f)
    b = _Builder(f, table)
    b.frame = frame
    for t in f.tokens[4:-5]:
        b.step(t)
    b.boundary(len(f.code))
    bad = sorted(x for x in b.targets if x not in b.cuts | {f.tokens[-5].offset})
    if bad:
        raise ProgramError(f"a jump into the middle of a statement at {bad[0]:#x}")
    return Program(tuple(b.out), frozenset(b.targets), frame, tuple(b.anomalies))
