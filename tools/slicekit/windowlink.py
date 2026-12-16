# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""A session window's run over PSPLink (tools/window.py hw; pspkit.link): PSPLink answering, the frame-counter build
staged with the run's pad script, then loaded and followed on one shell connection held for the whole run, with the
program's stdout and stderr open from before its start (output.log). A previous run of the build still loaded (it
parked or hung) refuses the load: only `tools/psp.sh reset` frees it. The start is awaited (its telemetry's first
bytes; PSPLink's prompt meanwhile means a reset took the load away), the telemetry followed to its end row, then the
program's own end as a link run ends (ruling LR-257, pspkit.ops.end_of): its line that it gave everything back and
unloaded itself, and its module gone from PSPLink's list, after which PSPLink's shell carries on as before the run
and the next run loads at once; never an exit, which PSPLink turns into a reset (the skip window of 2026-12-12 left
PSPLink silent that way: ruling LR-256). A run that never starts is reported so, with why; an end that does not hand
the PSP back within the wait (the program parked, or never said its end) is reported with the run (its `handover`),
not as its failure: the run's result is its session's, and the next run's load refuses while the module stays.
Nothing here holds game data."""

from __future__ import annotations

import json
import select
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import hw


@dataclass(frozen=True)
class Link:
    """The link's base port, the seconds PSPLink may take to answer or restart, the seconds a loaded program may take to
    start, and the program's argv[1] (the package's folder: on the card, or the Mac's)."""

    port: int
    wait: float
    start_wait: float
    package: str


# a run's folder, its channel, its telemetry and the facts of its hand-over: its doc (written with them)
Judge = Callable[[Path, Path, hw.Telemetry, dict[str, Any]], dict[str, Any]]


def run(
    lk: Any, held: Any, folder: Path, eboot: Path, link: Link, judge: Judge, log: Callable[[str], None]
) -> dict[str, Any]:
    """One run (see the module text): `lk` pspkit.link, `held` its hold, `folder` the run's (RUN/runs/<name>)."""
    deadline = time.monotonic() + link.wait
    while lk.answers(link.port) is None:
        if time.monotonic() > deadline:
            return {"run": folder.name, "ran": False, "ok": False, "error": "PSPLink does not answer"}
        time.sleep(2.0)
    staged = lk.stage(eboot, lk.LINK_ROOT, link.package, time.strftime("%Y%m%d-%H%M%S") + f"-w{folder.name}")
    held.note(run=str(staged.folder))
    (staged.folder / "pad.txt").write_text((folder / "pad.txt").read_text(encoding="utf-8"), encoding="utf-8")
    outs = [lk._connect(link.port + lk.STDOUT), lk._connect(link.port + lk.STDERR)]  # before the start: all of it
    sh = lk.Shell(link.port)
    try:
        return _follow(lk, (sh, outs), staged, folder, link, (judge, log))
    finally:
        sh.close()
        for s in outs:
            if s is not None:
                s.close()


def _follow(
    lk: Any,
    conn: tuple[Any, list[Any]],
    staged: Any,
    folder: Path,
    link: Link,
    how: tuple[Judge, Callable[[str], None]],
) -> dict[str, Any]:
    """The program loaded, its start awaited, followed to its end and its exit, judged (see the module text)."""
    from pspkit import ops

    sh, outs = conn
    judge, log = how
    meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    tele = staged.folder / hw.TELEMETRY
    module = staged.doc["module"]
    if ops.still_loaded(sh, module):
        return {"run": folder.name, "ran": False, "ok": False, "folder": str(staged.folder),
                "error": f"a previous run of {module} is still loaded (it parked or hung): `tools/psp.sh reset` first "
                "(docs/design/agents.md section 7)"}  # fmt: skip
    reply = sh.command(["ld", staged.prx, *staged.args])
    if not reply.ok or reply.text.startswith("Failed"):
        return {
            "run": folder.name,
            "ran": False,
            "ok": False,
            "error": reply.text.strip(),
            "folder": str(staged.folder),
        }
    log(f"run {folder.name}: loaded ({meta['minutes']} min)")
    uid = ops.module_uid(reply.text)
    why = await_start(lk, sh, tele, link.start_wait)
    output = staged.folder / "output.log"
    if why:
        seen, gone = ops.end_of(sh, link.port, outs, output, link.wait, uid)  # its end before the next run
        return {"run": folder.name, "started": False, "ok": False, "error": why, "folder": str(staged.folder),
                "ended": seen.ended, "unloaded": gone}  # fmt: skip
    t = hw.Telemetry()
    for line in hw.tail(tele, float(meta["minutes"]) * 60.0 + 120.0):
        t.add(line)
    seen, gone = ops.end_of(sh, link.port, outs, output, link.wait, uid)
    extra: dict[str, Any] = {"ended": seen.ended, "unloaded": gone}  # "unloaded": its end line, then its module gone
    if not gone:  # the batch's hand-over, not this run's result: the next run's load refuses while the module stays
        extra["handover"] = f"the program did not unload itself within {link.wait:g} s of the run's end ({seen.ended})"
    return judge(folder, staged.folder, t, extra)


def await_start(lk: Any, sh: Any, tele: Path, seconds: float) -> str:
    """Why a loaded program has not started ("" once its telemetry has begun): PSPLink's prompt came (it restarted:
    the load went with it), or no telemetry within `seconds`."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if tele.is_file() and tele.stat().st_size > 0:
            return ""
        ready, _, _ = select.select([sh.sock], [], [], 0.25)
        if ready:
            data = sh.sock.recv(65536)
            frames, sh.rest = lk.split_frames(sh.rest + data)
            if not data or any(fr and fr[0] == lk.CWD for fr in frames):
                return "PSPLink restarted after the load: the program was lost (the run before it exiting)"
    return f"no telemetry {seconds:g} s after the load: the program did not start"
