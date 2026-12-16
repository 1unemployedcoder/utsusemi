# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (`[limits] staged_batch`, each op's `staged`, `COMMIT_NOW`), render.md section
# 3.1 (the commit protocol), ADR-0044, ruling LR-11.
"""The staged batch's size on every path (ADR-0044, render.md section 3.1; spec/bytecode.toml `[limits] staged_batch`,
ruling LR-11). The runtime's scene holds at most `staged_batch` staged ops until the commit that applies them and
refuses one more, so the converter follows every path of the whole-game replay (`replay.Observer`), counting the ops
that wait for their batch (`BG_SET`, an op whose `staged` flag is set, a batch's staged `CAMERA`) from a session's
start or the last commit (a transition's batch, a `COMMIT_NOW`), and records the most a batch holds (one past the limit
at most) and every op that would join a full one (`Batches.over`: its unit and source offset, -1 for an op no source
command made)."""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence

from ..gen import ops as g
from . import model as ir

LIMIT = g.LIMITS["staged_batch"]
STAGED = 0x1  # every staged flag's bit (spec/bytecode.toml [flags] obj_flags, camera_flags, mask_flags)


def staged(o: ir.Op) -> bool:
    """Whether an op waits for its batch: one staged by its spec, or one with its `staged` flag set."""
    if o.spec.staged == "always":
        return True
    flags = o["flags"] if o.spec.staged == "flag" else 0
    return isinstance(flags, int) and bool(flags & STAGED)


class Batches:
    """The replay observer over the units' bodies (see the module text): its state the ops the batch holds (counted up
    to one past the limit, so a path that stages without committing stays finite)."""

    def __init__(self, bodies: Mapping[str, Sequence[ir.Item]]) -> None:
        self.bodies = bodies
        self.most = 0
        self.over: set[tuple[str, int]] = set()

    def start(self) -> Hashable:
        return 0

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        assert isinstance(state, int)
        if index < 0:
            return state
        it = self.bodies[unit][index]
        if isinstance(it, ir.Batch):
            if it.camera is not None:
                self._join(state, unit, it.camera)
            return 0
        if not isinstance(it, ir.Op):
            return state
        if it.name == "COMMIT_NOW":
            return 0
        return self._join(state, unit, it) if staged(it) else state

    def _join(self, held: int, unit: str, o: ir.Op) -> int:
        if held >= LIMIT:
            self.over.add((unit, -1 if o.src is None else o.src))
        n = min(held + 1, LIMIT + 1)
        self.most = max(self.most, n)
        return n
