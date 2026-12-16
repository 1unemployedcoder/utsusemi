# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Ruling W3-R43 m7: the coverage map lists every op a command lowers to (`spec/bgi-coverage.toml`, decision `op`),
and the lowering fails when a command emits an op outside its entry's `ops`: a waiting sprite set-up with a fade lowers
to OBJ_SET, its WAIT_FX and the manager's clear (a PAUSE, ruling W3-R37), which its entry lists; the same entry
without PAUSE (as the map had it before the check) fails the conversion naming the op."""

from __future__ import annotations

from dataclasses import replace

import pytest

from test_lower import Asm, lower_one
from test_lower_effects import _sprite
from utsusemi.bgi import lower, lower_emit


def _waiting_setup() -> Asm:
    args = _sprite(1, "fb01", 5, 300)
    args[15] = 1  # its wait argument
    return Asm().call(0x300, *args)


def test_the_coverage_entry_lists_every_op_its_command_emits() -> None:
    lw = lower_one(_waiting_setup())
    emitted = {o.name for o in lw.unit.ops()} - {"RET"}
    assert emitted == {"OBJ_SET", "WAIT_FX", "PAUSE"}
    assert emitted <= set(lower_emit.COV[0x300].ops)


def test_an_op_outside_the_entry_fails_the_conversion(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(lower_emit.COV, 0x300, replace(lower_emit.COV[0x300], ops=("OBJ_SET", "WAIT_FX")))
    with pytest.raises(lower.LowerError, match="outside the coverage entry's ops: PAUSE"):
        lower_one(_waiting_setup())
