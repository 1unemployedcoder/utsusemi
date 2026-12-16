# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The synthetic package as the product plays it (ruling LR-142): New game at its entry (the every-op unit), auto mode
on and Confirm pressed (Cancel where a menu offers no button), through engine/tests/test_app_end.c's `product` mode
on the host (the product's threads, ui and render, no test mode, no hook). No op may be refused (a refusal ends the
program with a fatal error's end record); the session runs to its END, but where it stops at a runtime-side place
this test names (RUNTIME_OPEN, each reported to the main loop: what the product's path does not do yet)."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from utsusemi.cli import synthpkg
from utsusemi.common import runner
from utsusemi.psp import target as tg

ROOT = Path(__file__).resolve().parents[2]
# the ops the session may stop at for a runtime-side cause, by name: none. VOICE_PLAY was one (round 37's report): a
# stopped looping clip's voices never ended on the host, whose SAS raised no end flag, so the journal's FREE of its
# buffer and the voice's allocation behind it never ran; the host SAS's end-flag model, on for the product's threads
# (snd_host.h us_snd_host_model; ruling LR-188), ends them as the PSP does
RUNTIME_OPEN: frozenset[str] = frozenset()


@pytest.fixture(scope="module")
def test_app_end(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("engine-check")
    jobs = f"-j{os.cpu_count() or 1}"  # the engine's sources side by side
    cmd = [str(runner.resolve("gmake")), "-s", jobs, "-f", str(ROOT / "tools" / "engine-check.mk"), f"OUT={out}"]
    subprocess.run([*cmd, f"{out}/host/test_app_end"], check=True, capture_output=True, text=True)
    return out / "host" / "test_app_end"


@pytest.fixture
def short_dir() -> Iterator[Path]:
    """A folder whose files' paths fit the runtime's path limit (app.h US_APP_PATH_BYTES): pytest's are longer."""
    with tempfile.TemporaryDirectory(prefix="us-") as d:
        yield Path(d)


def test_the_every_op_unit_plays_as_the_product_without_a_refusal(test_app_end: Path, short_dir: Path) -> None:
    package = synthpkg.build(tg.verified_fonts())
    for name, data in package.stamped(bytes(range(16))).items():
        (short_dir / name).write_bytes(data)
    r = subprocess.run(
        [str(test_app_end), "product", str(short_dir)], check=False, capture_output=True, text=True, timeout=600
    )
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    lines = r.stdout.splitlines()
    end = next(x.split() for x in lines if x.startswith("end "))
    at = next(x.split() for x in lines if x.startswith("at "))
    assert end[1] != "fatal", f"refused on the product's path: {' '.join(end)} at {' '.join(at)}"
    if end[1] != "END":
        assert at[-1] == "stuck" and at[3] in RUNTIME_OPEN, f"the session stopped at {' '.join(at)} ({' '.join(end)})"
