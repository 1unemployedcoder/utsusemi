# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the game's scenario main loop as the census decompiles it (cited below); the reference's
# traces, read as outputs.
"""The original's seen flags as T-TRACE follows them on a trace (ruling W3-R31; `docs/design/testing.md` T-TRACE).

Before every token of a scenario file the original's scenario loop reads that token's seen flag (census
33435ef1e4354c2b:11-12, keyed by the file and the token's offset) and, when it differs from the flag it
read before the previous token, hands off to the icon panel's thread (:17-18, sub_07e6,
b566d4fa0f3a2c1c:236-245): a yield until that thread's frame counter moves. After the token runs, while the session
marks (*1272, set at every session start, b566d4fa0f3a2c1c:112), the token's byte range is marked seen
(33435ef1e4354c2b:43-45; a control-flow command sets the range to its own tokens, 0e9dec63fbc73d2b:260-848), so every
token has a flag of its own. The tokens of one statement always run together, so a statement that runs no command
(a store, a jump, a branch or a return of the base machine, `program.commandless`) has one seen state, and each
command has its own (a session may end inside a command's wait). The flags differ along a run only where it jumps
into code already run or leaves it: the hand-offs come there, between commands, where a trace shows the time they
took between one command's end and the next one's start.

`Flow` is a file's statements as the flags see them; `Reads` follows a trace's commands in order through the files'
flows (the statements without a command between two commands: the path the original took) and tells how many
hand-offs the original made before each command. Where a branch's two ways both reach the next command without a
command, the trace does not show which one the original took: the way the timeline's session took between the two
matched commands (`ir.clock.Step.reads`: the same program on the same variables) decides it, and only where there is
no such pair the shortest way stands in (the scenario loop's token reads in the reference's instruction trace show
the original on the session's way, ruling W3-R38). The reference's instruction trace of the scenario loop shows
each token's flag read at the token's own offset just before it runs, at a jump the target's, with no read ahead
(ruling W3-R53). A command the lowering folds has no step in the session, but the session reads its flag where it
runs, so it is on the session's way too (`ways`). The flags a trace starts with are those of its state input
(`database`)."""

from __future__ import annotations

import bisect
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import accumulate

from . import program as pg

CALL = 0x0F0  # call_scenario: the callee runs, then the caller's next statement (0e9dec63fbc73d2b:803-820)


@dataclass(frozen=True)
class Flow:
    """A scenario file's statements as the seen flags see them: each statement's site (its command's or its base
    token's offset), whether it runs no command, the statements that may run after it (the end of the file is
    `len(sites)`), the sites of the file's commands (calls and reads) and the bytes its flags cover."""

    sites: tuple[int, ...]
    commandless: tuple[bool, ...]
    succ: tuple[tuple[int, ...], ...]
    commands: frozenset[int]
    size: int = 0  # the bytes the original registers its flags over: the file's code and strings (`database`)

    @property
    def units(self) -> frozenset[int]:
        """The sites of its seen units: its commands and its command-less statements."""
        return self.commands | {s for s, free in zip(self.sites, self.commandless, strict=True) if free}

    def index(self, off: int) -> int:
        """The statement a token at `off` belongs to (a read inside a statement belongs to it)."""
        return bisect.bisect_left(self.sites, off)

    def path(self, a: int | None, b: int) -> tuple[int, ...] | None:
        """The command-less statements the original runs from after statement `a` (None: the file's start) to
        statement `b`, the shortest way that runs no command; None when there is none."""
        todo: deque[tuple[int, tuple[int, ...]]] = deque((x, ()) for x in ([0] if a is None else self.succ[a]))
        met: set[int] = set()
        while todo:
            k, way = todo.popleft()
            if k == b:
                return way
            if k in met or k >= len(self.sites) or not self.commandless[k]:
                continue
            met.add(k)
            todo.extend((n, (*way, k)) for n in self.succ[k])
        return None

    def tail(self, a: int) -> tuple[int, ...]:
        """The command-less statements from after statement `a` to the file's end (its return), the shortest way."""
        end = len(self.sites)
        got = self.path(a, end)
        return got if got is not None else ()


def flow(p: pg.Program, size: int = 0) -> Flow:
    """The flow of a file's statements (see `Flow`); `size` its code's and strings' bytes."""
    sites = tuple(s.offset for s in p.statements)

    def at(target: int) -> int:
        return bisect.bisect_left(sites, target)

    succ: list[tuple[int, ...]] = []
    commands: set[int] = set()
    for k, s in enumerate(p.statements):
        if isinstance(s, pg.Jump):
            succ.append((at(s.target),))
        elif isinstance(s, pg.Branch):
            succ.append((at(s.target), k + 1))
        elif isinstance(s, pg.Return):
            succ.append((len(sites),))
        else:
            succ.append((k + 1,))
        if isinstance(s, pg.Call):
            commands.add(s.offset)
            exprs: tuple[pg.Expr, ...] = s.args
        else:
            exprs = (s.value,) if isinstance(s, pg.Store) else (s.cond,) if isinstance(s, pg.Branch) else ()
        commands.update(r.offset for x in exprs for r in pg.reads(x))
    return Flow(sites, tuple(pg.commandless(s) for s in p.statements), tuple(succ), frozenset(commands), size)


Way = tuple[tuple[str, int], ...]  # seen units (file, site) in the order they were read


def ways(
    sites: Sequence[tuple[str, int]], hits: Sequence[int | None], reads: Sequence[Way]
) -> list[tuple[Way | None, bool]]:
    """Per traced command (its site, `sites`, in order; the session's step it matched, `hits`, None: none) the seen
    units the timeline's session read on its way to it since the command before it on that way (`reads`: per step,
    the units read since the step before; ruling W3-R38), and whether that command is known: a matched command's
    way ends with its step's reads; a command not matched whose own unit the session read between the previous
    command's way and the next matched command's step (a command the lowering folds: it has no op, and its flag is
    read where it runs) is on the way too, ending at that read. None (and not known) when the way's start is not known:
    the trace's first command, or after a command neither matched nor read (a command of another way or file)."""
    flat = [u for rd in reads for u in rd]
    ends = list(accumulate(len(rd) for rd in reads))
    upto, nxt = [len(flat)] * len(hits), len(flat)  # per command: where the next matched command's way ends
    for k in range(len(hits) - 1, -1, -1):
        upto[k] = nxt
        h = hits[k]
        nxt = nxt if h is None else ends[h]
    out: list[tuple[Way | None, bool]] = []
    pos: int | None = None  # where the way since the last command on it starts in `flat`
    for k, (site, hit) in enumerate(zip(sites, hits, strict=True)):
        if hit is not None:
            out.append((None if pos is None else tuple(flat[pos : ends[hit]]), pos is not None))
            pos = ends[hit]
            continue
        at = None if pos is None else next((i for i in range(pos, upto[k]) if flat[i] == site), None)
        out.append((None, False) if pos is None or at is None else (tuple(flat[pos : at + 1]), True))
        pos = None if at is None else at + 1
    return out


class Reads:
    """The original's seen-flag reads along a trace (an accumulator fed its commands in order, `feed`): the flags it
    starts with (`seen`: per file, the sites seen in its state input), each command's flag and those of the
    command-less statements the original ran since the command before it, the hand-offs where the flag read differs
    from the one read before. A command of a file without a flow, or not one of its commands, is a unit of its own
    with no statements around it."""

    def __init__(self, flows: Mapping[str, Flow], seen: frozenset[tuple[str, int]] = frozenset()) -> None:
        self.flows = flows
        self.start = seen
        self.seen = set(seen)
        self.last = False  # the flag read before the previous unit (session start: none seen, b566d4fa0f3a2c1c:129)
        self.prev: tuple[str, int, int, int] | None = None  # the previous command's file, statement, token, site
        self.calls: list[tuple[str, int]] = []  # the callers' files and call statements
        self.handoffs = 0
        self.ways = 0  # the commands before which the session's way differs from the flows' shortest way

    def fresh(self) -> Reads:
        """A new accumulator with the same flows and the flags it starts with."""
        return Reads(self.flows, self.start)

    def feed(self, file: str, off: int, token: int, way: tuple[tuple[str, int], ...] | None = None) -> int:
        """The hand-offs the original made before the command (`file`, `off`, `token`), then mark it seen; `way`: the
        seen units the timeline's session read from the previous command to this one (None: not known, the flows'
        shortest way stands in)."""
        between = self._between(file, off)
        if way is not None and self._own(file, off, way):
            own = [u for u in way if u != (file, off)]
            self.ways += own != between
            between = own
        units = [*between, (file, off)]
        n = 0
        for u in units:
            flag = u in self.seen
            n += flag != self.last
            self.last = flag
            self.seen.add(u)
        f = self.flows.get(file)
        self.prev = (file, f.index(off), token, off) if f is not None and off in f.commands else None
        self.handoffs += n
        return n

    def _own(self, file: str, off: int, way: tuple[tuple[str, int], ...]) -> bool:
        """Whether the session's `way` can stand for the original's from the previous command to (`file`, `off`): both
        in the same file's flow, it ends at that command, and it runs no other command."""
        f, prev = self.flows.get(file), self.prev
        if f is None or prev is None or prev[0] != file or off not in f.commands or not way or way[-1] != (file, off):
            return False
        return all(u == file and s not in f.commands for u, s in way[:-1])

    def _between(self, file: str, off: int) -> list[tuple[str, int]]:
        """The command-less statements (file, site) the original ran from the previous command to this one."""
        f, prev = self.flows.get(file), self.prev
        if f is None or off not in f.commands or prev is None:
            return []
        b = f.index(off)
        pfile, pk, ptoken, poff = prev
        if pfile == file and pk == b and poff < off:  # the next command of the same statement
            return []
        if pfile == file:
            return [(file, f.sites[k]) for k in f.path(pk, b) or ()]
        pf = self.flows[pfile]
        if self.calls and self.calls[-1][0] == file:  # the callee returned: its tail, then the caller's way on
            _, ck = self.calls.pop()
            way = [(pfile, pf.sites[k]) for k in pf.tail(pk)]
            return way + [(file, f.sites[k]) for k in f.path(ck, b) or ()]
        if ptoken == CALL:
            self.calls.append((pfile, pk))
        return [(file, f.sites[k]) for k in f.path(None, b) or ()]
