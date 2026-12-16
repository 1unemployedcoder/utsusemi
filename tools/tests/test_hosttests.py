# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/hosttests.py, the gate's runner of the host test programs: every program at once, each bounded. The seed is
a test that never ends (it spins, and a child it started sleeps): it must fail the run, named, within its bound, with
its child; a failing program is named; the outputs print whole, in the order given."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

import hosttests


def _program(folder: Path, name: str, body: str) -> str:
    p = folder / name
    p.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    p.chmod(0o755)
    return str(p)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_spinning_program_fails_named_within_its_bound_with_its_children(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    child = tmp_path / "child.pid"
    ok = _program(tmp_path, "test_ok", "echo first")
    bad = _program(tmp_path, "test_bad", "echo second; exit 3")
    spin = _program(tmp_path, "test_spin", f"echo third; sleep 300 & echo $! > {child}; while :; do :; done")
    t0 = time.monotonic()
    assert hosttests.main(["--timeout", "5", spin]) == 1
    assert time.monotonic() - t0 < 30
    # the programs that end on their own, under a bound no load reaches (a gate beside other lanes' gates, load ~140,
    # once ran `echo` past a 2 s bound)
    assert hosttests.main(["--timeout", "120", ok, bad]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out == [
        "third",
        f"{spin}: T-UNIT-C ran past its 5 s bound: killed with its children ({hosttests.DOC})",
        "first",
        "second",
        f"{bad}: T-UNIT-C exited 3 ({hosttests.DOC})",
    ]
    pid = int(child.read_text(encoding="utf-8"))
    for _ in range(50):
        if not _alive(pid):
            break
        time.sleep(0.05)
    assert not _alive(pid), "the spinning test's child outlived the bound"


def test_programs_that_pass_pass_with_their_arguments(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a = _program(tmp_path, "test_a", 'echo "a $1"')
    b = _program(tmp_path, "test_b", 'echo "b $1"')
    assert hosttests.main(["--jobs", "2", a, b, "--", "media"]) == 0
    assert capsys.readouterr().out.splitlines() == ["a media", "b media"]


def test_usage() -> None:
    assert hosttests.main([]) == 2
    assert hosttests.main(["--jobs", "0", "x"]) == 2
