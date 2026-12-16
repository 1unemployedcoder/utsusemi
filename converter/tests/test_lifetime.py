# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""utsusemi.common.lifetime: a pool's workers end with the process that started them. A command holding a pool of
workers busy on long jobs is stopped from outside; afterwards no process it started may run. The seed is the plain
ProcessPoolExecutor, whose workers a SIGKILL of their parent leaves running under launchd: the check sees them (and
then ends them itself)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

COMMAND = """
import os, sys, time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import Pool
from pathlib import Path

from utsusemi.common import lifetime


def job(folder):
    Path(folder, str(os.getpid())).touch()
    time.sleep(120)


if __name__ == "__main__":
    folder, kind = sys.argv[1], sys.argv[2]
    if kind == "plain":
        with ProcessPoolExecutor(2) as ex:
            list(ex.map(job, [folder] * 2))
    elif kind == "lifetime":
        with lifetime.pool(2) as ex:
            list(ex.map(job, [folder] * 2))
    else:
        with lifetime.sigterm_exits(), Pool(2, lifetime.worker) as pool:
            pool.map(job, [folder] * 2, chunksize=1)
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False).stdout
    return bool(out.strip()) and not out.strip().startswith("Z")


def _started(tmp_path: Path, kind: str) -> tuple[subprocess.Popen[bytes], list[int]]:
    """The command with its pool's two workers busy, and every process it started (the workers, multiprocessing's
    helpers)."""
    (tmp_path / "command.py").write_text(COMMAND, encoding="utf-8")
    folder = tmp_path / "pids"
    folder.mkdir()
    p = subprocess.Popen([sys.executable, "-I", "-B", str(tmp_path / "command.py"), str(folder), kind])
    deadline = time.monotonic() + 60
    while len(sorted(folder.iterdir())) < 2:
        assert time.monotonic() < deadline and p.poll() is None, "the pool's workers never started"
        time.sleep(0.05)
    kids = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True, check=False).stdout.split()
    pids = sorted({int(x) for x in kids} | {int(f.name) for f in sorted(folder.iterdir())})
    return p, pids


def _left(pids: list[int], within_s: float) -> list[int]:
    deadline = time.monotonic() + within_s
    while any(_alive(x) for x in pids) and time.monotonic() < deadline:
        time.sleep(0.1)
    return [x for x in pids if _alive(x)]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals (SIGKILL, SIGTERM): Windows has neither")
def test_a_plain_pool_outlives_a_sigkill_of_its_parent_the_seed(tmp_path: Path) -> None:
    p, pids = _started(tmp_path, "plain")
    p.kill()
    p.wait()
    left = _left(pids, 3.0)
    for x in left:
        os.kill(x, signal.SIGKILL)  # the seed's own leftovers
    assert left, "the check sees no worker left: it could not see a leak either"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals (SIGKILL, SIGTERM): Windows has neither")
@pytest.mark.parametrize("kind", ["lifetime", "mp"])
def test_the_workers_end_within_seconds_of_a_sigkill_of_their_parent(tmp_path: Path, kind: str) -> None:
    p, pids = _started(tmp_path, kind)
    p.kill()
    p.wait()
    left = _left(pids, 3.0)
    for x in left:
        os.kill(x, signal.SIGKILL)
    assert left == [], f"{len(left)} of {len(pids)} processes outlived their parent"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals (SIGKILL, SIGTERM): Windows has neither")
@pytest.mark.parametrize("kind", ["lifetime", "mp"])
def test_a_sigterm_stops_the_command_at_once_and_everything_it_started(tmp_path: Path, kind: str) -> None:
    p, pids = _started(tmp_path, kind)
    t0 = time.monotonic()
    p.terminate()
    code = p.wait(30)
    left = _left(pids, 3.0)
    for x in left:
        os.kill(x, signal.SIGKILL)
    assert code == 128 + signal.SIGTERM and time.monotonic() - t0 < 10  # not after its jobs' two minutes
    assert left == [], f"{len(left)} of {len(pids)} processes outlived the command"
