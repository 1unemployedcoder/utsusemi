# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Session windows made from the host's own runs (tools/window.py `skip`, `hold`): runs whose input is the player's,
not the timeline's, so their steps are the host run's ops (test_play.c `hostrun <root> <mode> 1 plan`, the mode of
engine/tests/us_test_modes.h the frame-counter build's pad script repeats), with the run's files (RUN/runs/<name>:
steps.jsonl, hostrun.txt, run.json, pad.txt, predicted.json empty: nothing priced; RUN/sites.json the spec's budget).

`skip` (ruling LR-248): New game's session from the title with the whole game's skip check's key for some minutes;
its host run with the same key must pass. `hold` (ruling LR-281: the lights' CPU only bites while the reader stays on
one line of their scene, which auto mode never does): a session from its root, skipped (the skip check's `held` key,
skip unread on) to a margin of ops before a target op, read on with each wait answered at once, and from the target
op on each wait for the player held some frames before its answer, auto mode off; QUIT at the end of the last held
line. The target's op count comes from the host's auto run, then from the skipped run itself (skip may take other
branches before it: the read-only system values); the held run is the skipped run until the target. Units by hash,
numbers only."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import hostrun as hr
from . import package as pkg
from . import window as wn
from . import windowcheck as wc

HUGE = 1 << 30  # an op count no run reaches


@dataclass(frozen=True)
class Host:
    """The host test program and the package its runs read."""

    exe: Path
    package: Path


def host_run(h: Host, root: int, mode: str, frames: int, out: Path) -> hr.Run:
    """One host run of session `root` with `mode` for at most `frames` frames, its output kept in `out`."""
    plan = out.with_suffix(".plan")
    plan.write_text(f"frames {frames}\n", encoding="utf-8")
    cmd = [str(h.exe), "hostrun", str(h.package), str(root), mode, "1", "plan", str(plan)]
    with out.open("w", encoding="utf-8") as f:
        subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, check=False)
    return hr.parse(out.read_text(encoding="utf-8").splitlines())


def op_count(run: hr.Run, unit: int, word: int) -> int | None:
    """The op count (every op, the VM's own too: the pad script's `op` anchor's) at the end of the first op of `unit`
    at `word`; None when the run has none."""
    return next((k + 1 for k, o in enumerate(run.ops) if o[0] == unit and o[1] == word), None)


def write_run(folder: Path, steps: Sequence[dict[str, Any]], meta: dict[str, Any], pad: str) -> None:
    """A run's files (see the module text)."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "steps.jsonl").open("w", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in steps)
    (folder / "run.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    (folder / "predicted.json").write_text("{}\n", encoding="utf-8")
    (folder / "pad.txt").write_text(pad, encoding="utf-8")
    wn.sites_budget(folder.parents[1])  # the budget the runs' frames are judged by: the spec's (nothing priced)


def _steps(run: hr.Run, units: dict[str, str], n: int) -> list[dict[str, Any]]:
    return [
        {"u": units.get(str(u), "?"), "src": None, "op": name, "us": s, "end": e} for u, _, name, s, e in run.ops[:n]
    ]


def units_of(d: pkg.Directory) -> dict[str, str]:
    return {str(i): f"{h:016x}" for h, i in sorted(d.units.items(), key=lambda kv: kv[1])}


def skip(h: Host, out: Path, mode: str, minutes: float, margin_us: int) -> dict[str, Any]:
    """The skip run (see the module text): RUN/runs/skip-<mode>; its host doc."""
    d = pkg.directory(h.package)
    folder = out / "runs" / f"skip-{mode}"
    folder.mkdir(parents=True, exist_ok=True)
    end_us = int(minutes * 60e6)
    quit_frames = -(-end_us // wn.VBLANK_US)
    root = d.header.entry
    run = host_run(h, root, mode, quit_frames + 600, folder / "hostrun.txt")
    units = units_of(d)
    n = sum(1 for o in run.ops if o[4] <= end_us - margin_us)
    meta = {"k": folder.name, "root": units[str(root)], "root_index": root, "units": units, "vars": [],
            "end_us": end_us, "minutes": round(minutes + wn.BOOT_S / 60.0, 2), "steps": n, "windows": [],
            "from_title": True, "mode": mode}  # fmt: skip
    write_run(folder, _steps(run, units, n), meta, wc.skip_script(mode, quit_frames, quit_frames + 4200))
    doc = {"run": folder.name, "end": run.end, "panic": run.panic, "ops": len(run.ops), "steps": n,
           "stalls": run.stalls, "clip_misses": run.clip_misses}  # fmt: skip
    doc["ok"] = not run.panic and run.end in ("US_OK", "US_E_WATCHDOG") and n > 0
    (folder / "host.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


@dataclass(frozen=True)
class Hold:
    """A held reading: the run's name, the session's root (its unit's hash), the target op (its word in the root's
    unit), the ops before it at which skipping stops, the frames each line is held, the lines held, the frames a run
    may take at most."""

    name: str
    root: str
    word: int
    margin: int
    frames: int
    lines: int
    cap: int


def hold_script(root: int, skip_until: int, hold_from: int, frames: int, quit_ops: int, limit: int) -> str:
    """The held reading's pad script (us_test_hwlink.h; test_play.c `hostrun h<n1>:<n2>:<f>` the same): a first boot,
    the session directly at `root`, the skip check's `held` key until `skip_until` ops, each wait answered at once and
    from `hold_from` ops on only after `frames` frames of waiting, QUIT at op `quit_ops` and at frame `limit`."""
    lines = ["utsusemi-pad/1", "# a held reading (tools/window.py hold): skipped to the target, each line then held",
             "boot first", f"session {root}", f"skip held {skip_until}", "wait 0 CONFIRM",
             f"hold {hold_from} {frames}", f"op {quit_ops} QUIT", f"frame {limit} QUIT"]  # fmt: skip
    return "\n".join(lines) + "\n"


def hold(h: Host, out: Path, spec: Hold) -> dict[str, Any]:
    """The held reading (see the module text): RUN/runs/<name>; its host doc (the target's op counts, the held lines'
    lengths, the QUIT op), ok when the target is reached and every line was held its frames."""
    d = pkg.directory(h.package)
    folder = out / "runs" / spec.name
    folder.mkdir(parents=True, exist_ok=True)
    root = d.units[int(spec.root, 16)]
    doc: dict[str, Any] = {"run": spec.name, "root": spec.root, "root_index": root, "word": spec.word, "ok": False}
    auto = host_run(h, root, "auto", spec.cap, folder / "host-auto.txt")
    target = op_count(auto, root, spec.word)
    if target is None:
        return doc | {"error": "the auto run never reaches the target op"}
    until = max(1, target - spec.margin)
    skipped = host_run(h, root, f"h{until}:{HUGE}:{spec.frames}", spec.cap, folder / "host-skipped.txt")
    at = op_count(skipped, root, spec.word)
    if at is None:
        return doc | {"error": "the skipped run never reaches the target op", "target_auto": target}
    run = host_run(h, root, f"h{until}:{at}:{spec.frames}", spec.cap, folder / "hostrun.txt")
    least = (spec.frames - 1) * wn.VBLANK_US
    held = [k + 1 for k, o in enumerate(run.ops) if k + 1 > at and o[2] == "MSG" and o[4] - o[3] >= least]
    doc |= {"target_auto": target, "skip_until": until, "hold_from": at, "held_lines": len(held), "ops": len(run.ops),
            "end": run.end, "panic": run.panic, "stalls": run.stalls, "clip_misses": run.clip_misses}  # fmt: skip
    if len(held) < spec.lines:
        return doc | {"error": f"{len(held)} lines held of {spec.lines}"}
    quit_ops = held[spec.lines - 1]
    end_us = run.ops[quit_ops - 1][4]
    units = units_of(d)
    meta = {"k": spec.name, "root": spec.root, "root_index": root, "units": units, "vars": [], "end_us": end_us,
            "minutes": round(end_us / 6e7 + wn.BOOT_S / 60.0, 2), "steps": quit_ops, "windows": [],
            "hold": {"skip_until": until, "hold_from": at, "frames": spec.frames, "quit_ops": quit_ops}}  # fmt: skip
    limit = -(-end_us // wn.VBLANK_US) * 2 + 3600  # its virtual end twice over and a minute: a skipped run's frames
    pad = hold_script(root, until, at, spec.frames, quit_ops, limit)
    write_run(folder, _steps(run, units, quit_ops), meta, pad)
    held_s = [round((run.ops[k - 1][4] - run.ops[k - 1][3]) / 1e6, 1) for k in held[: spec.lines]]
    doc |= {"quit_ops": quit_ops, "held_s": held_s, "end_us": end_us}
    doc["ok"] = not run.panic and run.end in ("US_OK", "US_E_WATCHDOG")
    (folder / "host.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc
