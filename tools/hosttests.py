# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The gate's host test programs (tools/check.sh host-tests and av-media; docs/design/testing.md T-UNIT-C) run at once,
each bounded: a program that runs past its bound is killed with every process it started (its own process group) and
named, so a test that spins fails the step instead of hanging the gate.

    hosttests.py [--jobs N] [--timeout S] PROGRAM... [-- ARG...]

Every PROGRAM runs with the ARGs (none: none), at most N at once (default: the Mac's cores), each for at most S seconds
(default TIMEOUT_S). Their outputs are printed whole, one program after another in the order given; then one line per
program that failed (`PROGRAM: T-UNIT-C …`: its exit, or the bound it ran past). Exit 0 when every program exited 0,
1 otherwise, 2 usage."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

TIMEOUT_S = 120  # a host test program's bound: each takes seconds; a forked child has its own (us_test.h)
DOC = "docs/design/testing.md#t-unit-c"


@dataclass(frozen=True)
class Result:
    """A program's end: its exit status (negative: the signal that ended it), whether its bound ended it, its output."""

    program: str
    status: int
    timed_out: bool
    output: str

    def failure(self, timeout_s: int) -> str | None:
        """The program's failure line, None when it passed."""
        if self.timed_out:
            return f"{self.program}: T-UNIT-C ran past its {timeout_s} s bound: killed with its children ({DOC})"
        if self.status < 0:
            return f"{self.program}: T-UNIT-C ended by signal {-self.status} ({DOC})"
        if self.status != 0:
            return f"{self.program}: T-UNIT-C exited {self.status} ({DOC})"
        return None


def run_one(program: str, args: list[str], timeout_s: float, work: Path) -> Result:
    """`program` with `args` in a process group of its own, its output (stdout and stderr) into a file in the folder
    `work`; past `timeout_s` the whole group is killed."""
    log = work / "output.log"
    with log.open("wb") as f:
        p = subprocess.Popen(
            [program, *args], stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True
        )
        try:
            status, timed_out = p.wait(timeout_s), False
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)  # the program and every child it forked
            status, timed_out = p.wait(), True
        except BaseException:
            os.killpg(p.pid, signal.SIGKILL)  # the runner itself stopped: nothing it started outlives it
            raise
    return Result(program, status, timed_out, log.read_text(encoding="utf-8", errors="replace"))


def run(programs: list[str], args: list[str], jobs: int, timeout_s: int) -> list[Result]:
    """Every program's result, in the order given."""
    with tempfile.TemporaryDirectory(prefix="utsusemi-hosttests.") as tmp, ThreadPoolExecutor(jobs) as ex:
        work = Path(tmp)
        futures = []
        for i, prog in enumerate(programs):
            (work / str(i)).mkdir()
            futures.append(ex.submit(run_one, prog, args, timeout_s, work / str(i)))
        return [f.result() for f in futures]


def main(argv: list[str]) -> int:
    jobs, timeout_s = os.cpu_count() or 1, TIMEOUT_S
    args: list[str] = []
    if "--" in argv:
        argv, args = argv[: argv.index("--")], argv[argv.index("--") + 1 :]
    while argv[:1] in (["--jobs"], ["--timeout"]) and len(argv) >= 2 and argv[1].isdigit():
        if argv[0] == "--jobs":
            jobs = int(argv[1])
        else:
            timeout_s = int(argv[1])
        argv = argv[2:]
    if not argv or jobs < 1 or timeout_s < 1 or any(a.startswith("-") for a in argv):
        print(__doc__, file=sys.stderr)
        return 2
    results = run(argv, args, jobs, timeout_s)
    for r in results:
        sys.stdout.write(r.output)
    failed = [line for r in results if (line := r.failure(timeout_s)) is not None]
    for line in failed:
        print(line)
    print(f"host tests: {len(results)} programs, {len(failed)} failed", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
