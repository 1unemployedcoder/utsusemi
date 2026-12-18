# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The connected PSP (docs/design/agents.md section 7; brief D4), the logic behind tools/psp.sh.

    psp.py status [--volume DIR] [--port N] [--json]
    psp.py deploy [--volume DIR | --port N [--size-only | --dry-run] [--full]] [--build DIR] [--manifest FILE] [--json]
    psp.py verify [--volume DIR] [--manifest FILE] [--json]
    psp.py logs   [--volume DIR | --port N] --out DIR [--json]
    psp.py logs   --stream --out DIR [--seconds S] [--port N] [--json]
    psp.py shot   --port N --out FILE [--during-run] [--json]
    psp.py ps | mem   --port N [--json]
    psp.py run    PROGRAM [--package PKG] [--pad FILE] [--follow] [--seconds S] [--port N] [--json]
    psp.py reset | exception [--elf ELF] | stop   [--port N] [--json]

The card is the volume a PSP in USB mode mounts (`/Volumes/<name>` holding `PSP/`; --volume names
another folder, e.g. a stand-in for the tests), or, with --port, the PSP's own ms0: through PSPLink (lane LINKOPS).
The build folder is the card tree `make` stages (default build/deploy, holding PSP/GAME/<title>/: `make` stages the
bench's titles and the Check 3 program's utsusemi_check3 there; any folder of that shape, its files links or copies,
e.g. a package's packs and an EBOOT). deploy writes the build manifest (the SHA-256 of
every file of the card tree, build/deploy-manifest.json), copies to the card only the files whose
hash differs, and removes only what a deploy put there: the files the previous manifest lists that
the new build no longer has, and every `._*` file macOS left in a deployed title's folder. What the
PSP writes (a title's `results/`, `crash.txt`, `traces/`; the frame-counter build's `perf.txt`, `diag.txt`,
`flash.log` and `hwlink/`) and any file no manifest lists (the Check 3 program's 1 GiB `c3pack.bin` beside its
EBOOT) stay. The card is written only by the PSP, through the adapter's reader path (PLAN.md risk 7): in USB mode, or
by our copier under PSPLink. A pack (spec/formats.toml `[pack]`, a
`.usp` file) is hashed as the converter's manifest hashes it, with its package id and header CRC zeroed (ruling
LR-4, `utsusemi.psp.manifest.zeroed`), and its package id is recorded beside it: a rebuild changes every pack's id,
so a pack whose content is the card's gets only its header rewritten in place, and a change to one class re-copies
only that class (resources.md section 2). Every deploy leaves in each title's folder the record of what it put there
(pspkit.put RECORD), which a deploy over PSPLink reads in place of hashing the card (pspkit.put has the rules: our
copier, tools/linkcp, sending what changed and restamping a pack of the same content, the card's names whatever their
case, the record, the copier's read-back CRC-32 and the fresh listing, the MiB/s). verify hashes the card against the
manifest, a pack's header too: its package id the build's and its header CRC its own. logs copies everything the PSP
writes from every title into --out; with --port the PSP copies it to the Mac itself, each file checked by its size
(pspkit.ops); --stream follows the running program's stdout and stderr through PSPLink into --out (stdout.log,
stderr.log) for --seconds (0: until interrupted). shot writes the PSP's screen as PNG (PSPLink's `scrshot`); ps the
threads and modules, mem the memory partitions and the power and clocks (one JSON document each).

PSPLink (pspkit.link; its card folder from tools/build-psplink.sh, which the owner starts from the XMB, then connects
the USB cable): the Mac side is the PSPDEV release's usbhostfs_pc, which run starts once (detached) serving the owner's
data folder psp3000-data/out/psp/link/ as the PSP's host0:. status adds whether PSPLink answers (with the PSP's memory
partitions, `meminfo`) and PSPLink's resident modules as built. run stages PROGRAM (an EBOOT.PBP, whose own program is
taken from it, or a .prx) into a run folder there and starts it (`ld`), with --package PKG as its argv[1] (a PSP path
such as ms0:/PSP/GAME/<folder>/ as given; a Mac folder linked into the run folder, read over USB) and --pad FILE as the
pad.txt beside it, after listing the modules loaded after PSPLink's own (`left`: what a previous program left loaded)
and refusing to start a second copy of a program still loaded (it parked or hung: reset first); --follow then streams
its output into the run folder and watches until it exits, an exception, the Check 3 program's end line (pspkit.link
ENDS: `unloaded`, it gave everything back and unloaded itself, which PSPLink's module list then confirms, so the next
run needs no reset; `parked`, only a reset frees it), --seconds or an interrupt, and records how it ended in the run
folder (end.json, which tells the guard the run is over). PSPLink's memory layout is not the product's: a run is for
behaviour, not for measurements (PLAN.md risk 8). reset restarts PSPLink (which ends the program); exception prints the
current exception with EPC, the return address and BadVAddr mapped to our symbols (psp-addr2line and psp-nm on the ELF
the run's PRX was made from, refused when that ELF has been rebuilt since); stop ends the usbhostfs_pc run started.
Without PSPLink run prints how to start the title from the XMB. The guard (pspkit.link): a run holds the link's lock for
its length, every other command for its one short session, none polls, and none starts while another holds it, another
client holds one of PSPLink's channels or a run folder is being written (status then says who, and asks the PSP nothing;
shot --during-run takes the screen from the running frame-counter build's own channel instead); no command takes PSPLink
away (`exit`, `poweroff`, `modexec`, `reset KEY`: only `reset`). Exit 0 ok, 1 a finding (no card, a mismatch, no link, a
busy link, an exception), 2 usage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import select
import shutil
import subprocess
import sys
import time
import zlib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from utsusemi.gen import formats as gf
from utsusemi.psp.manifest import zeroed

from pspkit import link as lk
from pspkit import linkcp, ops
from pspkit import put as pt

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "deploy"
MANIFEST = ROOT / "build" / "deploy-manifest.json"
# what the PSP writes in a title's folder, never removed: the bench's and Check 3's results, the crash record, the
# traces, and the frame-counter build's counters, diag's newest log lines (the errors with their raw codes: the owner's
# pass of 2026-12-18 came back without them), recorder dumps and debug channel (engine/tests/psp/perf/README.md)
FETCH = ("results", "crash.txt", "traces", "perf.txt", "diag.txt", "flash.log", "hwlink")
PACK = Path(gf.PACK_FILE_NAME).suffix  # a pack file's suffix (formats.toml [pack] file_name)
HEADER = gf.PackHeader.FORMAT.size
RECORD = pt.RECORD  # each deployed title's record on the card (pspkit.put)
SHORT, BAD = "short pack", "bad header crc"  # marks no digest or package id equals


class PspError(Exception):
    pass


def is_pack(path: Path) -> bool:
    return path.suffix == PACK


def sha256(path: Path) -> str:
    """A file's SHA-256; a pack's with its package id and header CRC zeroed (as the converter's manifest, LR-4)."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        if is_pack(path):
            head = f.read(HEADER)
            if len(head) < HEADER:
                return SHORT
            h.update(zeroed(head))
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def header(path: Path) -> bytes:
    """A pack's header bytes."""
    with path.open("rb") as f:
        return f.read(HEADER)


def stamp(head: bytes) -> str:
    """A pack header's package id when its CRC is its own, else a mark that matches no id."""
    if len(head) < HEADER:
        return SHORT
    h = gf.PackHeader.unpack(head)
    if zlib.crc32(replace(h, header_crc32=0).pack()) != h.header_crc32:
        return BAD
    return h.package_id.hex()


VOLUMES = Path("/Volumes")  # where the Mac mounts a PSP card in USB mode (the tests point it at a folder of theirs)


def find_volume(given: str | None) -> Path | None:
    """The PSP card: the folder `given` (holding PSP/), else the first volume under VOLUMES that holds PSP/."""
    if given:
        p = Path(given).expanduser()
        return p if (p / "PSP").is_dir() else None
    vols = sorted(p for p in VOLUMES.glob("*") if (p / "PSP").is_dir())
    return vols[0] if vols else None


def manifest(build: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Every file of the card tree under build/PSP/GAME, relative to build, with its SHA-256 (`sha256`), and every
    pack with its package id."""
    root = build / "PSP" / "GAME"
    if not root.is_dir():
        raise PspError(f"{root} does not exist (run make)")
    files = sorted(p for p in root.rglob("*") if p.is_file() and not p.name.startswith("._"))
    ids = {str(p.relative_to(build)): stamp(header(p)) for p in files if is_pack(p)}
    bad = sorted(k for k, v in ids.items() if v in (SHORT, BAD))
    if bad:
        raise PspError(f"packs of the build without a valid header: {bad}")
    return {str(p.relative_to(build)): sha256(p) for p in files}, ids


def _titles(entries: dict[str, str]) -> list[str]:
    return sorted({"/".join(Path(k).parts[:3]) for k in entries})


def _psplink_build() -> dict[str, Any]:
    """PSPLink's card folder as tools/build-psplink.sh built it: its commit and resident modules."""
    stamp = lk.PSPLINK / "STAMP"
    commit = (
        next((x[7:] for x in stamp.read_text().splitlines() if x.startswith("commit=")), "") if stamp.is_file() else ""
    )
    return {"commit": commit, "card": str(lk.CARD) if lk.CARD.is_dir() else None, "resident": lk.resident()}


def status(volume: Path | None, port: int = lk.BASE_PORT, root: Path = lk.LINK_ROOT) -> dict[str, Any]:
    doc: dict[str, Any] = {"mode": "none", "volume": None, "free_bytes": None}
    if volume is not None:
        doc = {"mode": "usb", "volume": str(volume), "free_bytes": shutil.disk_usage(volume).free}
    why = lk.busy(root, port) if volume is None else None
    psp = lk.answers(port) if volume is None and why is None else None  # a busy link is asked nothing
    if psp is not None:
        doc["mode"] = "psplink"
    elif why is not None:
        doc["mode"] = "busy"
    doc["link"] = {"server": lk.server(root), "port": port, "psp": psp, "busy": why, "last_run": _last_run(root)}
    doc["psplink"] = _psplink_build()
    return doc


def _last_run(root: Path) -> dict[str, Any] | None:
    """The latest run folder and how its program ended (pspkit.link.run_end: None while nothing says it ended)."""
    last = lk.latest_run(root)
    return None if last is None else {"folder": last["folder"], "ended": lk.run_end(Path(last["folder"]))}


def _psp_written(rel: Path | str) -> bool:
    """A path under what the PSP writes in a title's folder (PSP/GAME/<title>/<results|crash.txt|traces>)."""
    parts = Path(rel).parts
    return len(parts) > 3 and parts[3] in FETCH


def _read(manifest_path: Path) -> tuple[dict[str, str], dict[str, str]]:
    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    return doc["files"], doc.get("packs", {})


def _previous(manifest_path: Path) -> dict[str, str]:
    return _read(manifest_path)[0] if manifest_path.is_file() else {}


def _prune(folder: Path, stop: Path) -> None:
    """Remove the folders a removal left empty, up to (not including) the title's folder."""
    while folder != stop and stop in folder.parents and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent


def _copy(src: Path, dest: Path) -> float:
    """A file copied to the card and flushed to it (the system's cache would flatter the rate); the seconds."""
    start = time.monotonic()
    shutil.copyfile(src, dest)
    with dest.open("rb") as f:
        os.fsync(f.fileno())
    return time.monotonic() - start


def deploy(volume: Path, build: Path, manifest_path: Path = MANIFEST) -> dict[str, Any]:
    entries, packs = manifest(build)
    previous = _previous(manifest_path)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"files": entries, "packs": packs}
    manifest_path.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    titles = pt.records(entries, packs)
    for t in titles:  # a deploy cut short leaves the title without a record (pspkit.put)
        (volume / t / RECORD).unlink(missing_ok=True)
    copied, restamped, removed = [], [], []
    seconds, nbytes = 0.0, 0
    for name, digest in entries.items():
        dest = volume / name
        if dest.is_file() and sha256(dest) == digest:
            if name in packs and header(dest) != header(build / name):  # the same content of another build: its id
                with dest.open("r+b") as f:
                    f.write(header(build / name))
                restamped.append(name)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        seconds += _copy(build / name, dest)
        copied.append(name)
        nbytes += dest.stat().st_size
    dropped = [Path(r) for r in sorted(set(previous) - set(entries))]
    junk = [p.relative_to(volume) for t in _titles(entries) for p in sorted((volume / t).rglob("._*")) if p.is_file()]
    for rel in dropped + junk:
        p = volume / rel
        if _psp_written(rel) or not p.is_file():
            continue
        p.unlink()
        removed.append(str(rel))
        _prune(p.parent, volume / Path(*rel.parts[:3]))
    for t, record in titles.items():
        (volume / t / RECORD).write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "volume": str(volume),
        "files": len(entries),
        "copied": copied,
        "restamped": restamped,
        "removed": removed,
        "manifest": str(manifest_path),
    } | ops.rate(nbytes, seconds)


def verify(volume: Path, manifest_path: Path = MANIFEST) -> dict[str, Any]:
    if not manifest_path.is_file():
        raise PspError(f"{manifest_path} does not exist (run psp.sh deploy)")
    entries, packs = _read(manifest_path)
    missing = [r for r in entries if not (volume / r).is_file()]
    differ = [
        r
        for r in entries
        if (volume / r).is_file()
        and (sha256(volume / r) != entries[r] or (r in packs and stamp(header(volume / r)) != packs[r]))
    ]
    return {"volume": str(volume), "files": len(entries), "missing": missing, "differ": differ}


def logs(volume: Path, out: Path) -> dict[str, Any]:
    fetched = []
    for title in sorted((volume / "PSP" / "GAME").glob("*")):
        for name in FETCH:
            src = title / name
            if src.exists():
                dest = out / title.name / name
                if src.is_dir():
                    shutil.copytree(src, dest, dirs_exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, dest)
                fetched.append(str(dest.relative_to(out)))
    return {"volume": str(volume), "out": str(out), "fetched": fetched}


XMB = (
    "PSPLink is not reachable: copy the build with `tools/psp.sh deploy` (USB mode), put the card back "
    "into the adapter, and start the title from the XMB (Game > Memory Stick); or start PSPLink on the PSP "
    "(its card folder: tools/build-psplink.sh), connect the USB cable and run again."
)


@dataclass(frozen=True)
class Start:
    """What run starts the program with (see the module text)."""

    package: str | None = None  # its argv[1]
    pad: Path | None = None  # the pad script put beside it
    follow: bool = False
    seconds: float = 0.0  # how long --follow follows (0: no limit)
    echo: bool = False  # --follow's output to the terminal too


def run(
    program: Path,
    start: Start = Start(),
    port: int = lk.BASE_PORT,
    root: Path = lk.LINK_ROOT,
    wait: float = 3.0,
) -> dict[str, Any]:
    """`program` started on the PSP through PSPLink (see the module text; `wait`: how long PSPLink has to answer);
    without PSPLink the XMB's steps. The link's lock is held from the start to the end of the following."""
    if not program.is_file():
        raise PspError(f"{program} does not exist")
    with lk.hold(root, "psp.sh run --follow" if start.follow else "psp.sh run", port) as h:
        return _run(program, start, port, root, wait, h)


def _run(program: Path, start: Start, port: int, root: Path, wait: float, h: lk.Hold) -> dict[str, Any]:
    package, pad, follow, seconds, echo = start.package, start.pad, start.follow, start.seconds, start.echo
    if not lk.listening(port):
        lk.server_start(root, port)
    if lk.answers(port, wait) is None:
        return {"mode": "xmb", "instructions": XMB}
    staged = lk.stage(program, root, package)
    h.note(run=str(staged.folder))
    if pad is not None:  # the program's pad script (the frame-counter build's channel reads pad.txt beside it)
        (staged.folder / "pad.txt").write_bytes(pad.read_bytes())
    outs = [lk._connect(port + lk.STDOUT), lk._connect(port + lk.STDERR)] if follow else []
    sh = lk.Shell(port)
    try:
        doc: dict[str, Any] = {
            "mode": "psplink",
            "run": str(staged.folder),
            "program": staged.prx,
            "module": staged.doc["module"],
            "args": staged.args,
            "elf": str(staged.elf) if staged.elf else None,
            "server": lk.server(root) or "not started by psp.sh (its host0: must be the link folder)",
        }
        # what a previous program left loaded (ruling LR-178): reported; its own module still there refuses the start
        doc["left"] = ops.left(ops.modules(sh.command(["modlist", "v"]).text))
        if any(m["name"] == staged.doc["module"] for m in doc["left"] or []):
            doc.update({"started": False, "reply": ""})
            doc["error"] = (
                f"a previous run of {staged.doc['module']} is still loaded (it parked or hung): `tools/psp.sh reset` "
                "first (docs/design/agents.md section 7)"
            )
            return doc
        reply = sh.command(["ld", staged.prx, *staged.args])
        started = reply.ok and not reply.text.startswith("Failed")
        doc.update({"started": started, "reply": reply.text.strip()})
        if started and follow:
            # unloaded: the module gone from PSPLink's list confirms it; parked: only `reset` frees it
            log, uid = staged.folder / "output.log", ops.module_uid(reply.text)
            seen, gone = ops.end_of(sh, port, outs, log, seconds, uid, echo)
            doc.update({"ended": seen.ended, "output_lines": seen.lines, "exception": None})
            exc = lk.parse_exception(seen.exception)
            if exc is not None:
                doc["exception"] = lk.mapped(exc, staged.doc["elf"], staged.doc["elf_sha256"])
            if seen.ended in ("unloaded", "parked"):
                doc["unloaded"] = bool(gone)
            end = {"ended": seen.ended, "unloaded": doc.get("unloaded")}
            (staged.folder / lk.END_FILE).write_text(json.dumps(end), encoding="utf-8")
    finally:
        sh.close()
        for s in outs:
            if s is not None:
                s.close()
    return doc


def live_logs(out: Path, seconds: float, port: int = lk.BASE_PORT, echo: bool = False) -> dict[str, Any]:
    """The running program's stdout and stderr through PSPLink into out/stdout.log and out/stderr.log; refused while
    another client holds those channels (usbhostfs_pc would close it for this one). It sends PSPLink nothing."""
    taken = lk.clients(port + lk.STDOUT) + lk.clients(port + lk.STDERR)
    if taken:
        raise lk.BusyError(
            f"the program's output channels (ports {port + lk.STDOUT}, {port + lk.STDERR}) are held by {taken}"
        )
    socks = {name: lk._connect(port + ch) for name, ch in (("stdout", lk.STDOUT), ("stderr", lk.STDERR))}
    if not any(socks.values()):
        raise PspError("no PSPLink server (tools/psp.sh run starts one)")
    out.mkdir(parents=True, exist_ok=True)
    got = dict.fromkeys(socks, 0)
    files = {name: (out / f"{name}.log").open("ab") for name in socks}
    deadline = time.monotonic() + seconds if seconds > 0 else float("inf")
    try:
        while time.monotonic() < deadline and any(socks.values()):
            live = [s for s in socks.values() if s is not None]
            ready, _, _ = select.select(live, [], [], 0.25)
            for name, s in socks.items():
                if s is None or s not in ready:
                    continue
                data = s.recv(65536)
                if not data:
                    socks[name] = None
                    continue
                files[name].write(data)
                files[name].flush()
                got[name] += len(data)
                if echo:
                    os.write(1 if name == "stdout" else 2, data)
    except KeyboardInterrupt:
        pass
    finally:
        for f in files.values():
            f.close()
    return {"mode": "psplink", "out": str(out), "stdout_bytes": got["stdout"], "stderr_bytes": got["stderr"]}


def reset(port: int = lk.BASE_PORT, root: Path = lk.LINK_ROOT) -> dict[str, Any]:
    """PSPLink restarted (it reloads itself; the program ends), then waited for until it answers again."""
    with lk.hold(root, "psp.sh reset", port):
        sh = lk.Shell(port)
        try:
            sh.command(["reset"], timeout=10.0, until="Resetting psplink")
        finally:
            sh.close()
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            time.sleep(1.0)
            if lk.answers(port) is not None:
                return {"reset": True, "back": True}
    return {"reset": True, "back": False}


def exception(elf: str | None, port: int = lk.BASE_PORT, root: Path = lk.LINK_ROOT) -> dict[str, Any]:
    """The current exception (`exprint`) mapped to the run's ELF (the latest run's, or `elf`)."""
    with lk.hold(root, "psp.sh exception", port):
        sh = lk.Shell(port)
        try:
            reply = sh.command(["exprint"])
        finally:
            sh.close()
    exc = lk.parse_exception(reply.text)
    if exc is None:
        return {"exception": None}
    last = lk.latest_run(root) or {}
    if elf is not None:
        return {"exception": lk.mapped(exc, elf, None)}
    return {"exception": lk.mapped(exc, last.get("elf"), last.get("elf_sha256")), "run": last.get("folder")}


def stop(port: int = lk.BASE_PORT, root: Path = lk.LINK_ROOT) -> dict[str, Any]:
    """The usbhostfs_pc psp.sh started, ended (host0: and every channel go with it)."""
    with lk.hold(root, "psp.sh stop", port):
        return {"stopped": lk.server_stop(root)}


# ---- over PSPLink without USB mode (lane LINKOPS; pspkit.ops, pspkit.put) ---------------------------------------


def link_logs(out: Path, port: int, root: Path = lk.LINK_ROOT) -> dict[str, Any]:
    """What the PSP writes, copied by the PSP itself to the Mac (pspkit.ops.fetch)."""
    with lk.hold(root, "psp.sh logs", port):
        return ops.fetch(port, root, out, FETCH)


def link_deploy(
    build: Path,
    port: int,
    root: Path = lk.LINK_ROOT,
    manifest_path: Path = MANIFEST,
    how: str = "crc32",
    copier: Path | None = None,
    full: bool = False,
) -> dict[str, Any]:
    """The build put on the card by the PSP itself (pspkit.put, through our copier: `copier`, else its PRX built by
    pspkit.linkcp), and its manifest written as USB mode's deploy does; `how`: "crc32" (the copier reads each copy
    back from the card: its size and CRC-32), "size" (sizes alone) or "dry" (only what it would do); `full`: the card's
    records not read (pspkit.put)."""
    with lk.hold(root, "psp.sh deploy", port):
        entries, packs = manifest(build)
        prx = copier or (Path(linkcp.PRX) if how == "dry" else linkcp.build())  # a dry run loads nothing
        doc = pt.deploy(
            port, root, pt.Build(build, entries, packs, _psp_written, HEADER), prx, how == "crc32", how == "dry", full
        )
    if how == "dry":
        return doc
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps({"files": entries, "packs": packs}, indent=1, sort_keys=True) + "\n", "utf-8")
    return doc | {"manifest": str(manifest_path)}


def link_shot(out: Path, port: int, root: Path = lk.LINK_ROOT, during_run: bool = False) -> dict[str, Any]:
    """The screen as PNG (pspkit.ops.shot). While a run holds the link only when asked (`during_run`): from the
    frame-counter build's own channel (its dump.req: nothing goes over PSPLink's shell), else with `scrshot` beside
    the run when no client holds the shell."""
    try:
        with lk.hold(root, "psp.sh shot", port):
            return ops.shot(port, root, out)
    except lk.BusyError as exc:
        busy = exc
    if not during_run:
        raise lk.BusyError(f"{busy} (`shot --during-run` takes the screen during a run)")
    if busy.run is not None and (busy.run / "hwlink").is_dir():
        return ops.shot_from_channel(busy.run, out)
    taken = lk.clients(port + lk.SHELL)
    if taken:
        raise lk.BusyError(f"{busy}; the run has no frame-dump channel and PSPLink's shell is held by {taken}")
    return ops.shot(port, root, out)


def link_list(command: str, port: int, root: Path = lk.LINK_ROOT) -> dict[str, Any]:
    """`ps` (threads and modules) or `mem` (memory partitions, power and clocks) in one short session."""
    with lk.hold(root, f"psp.sh {command}", port):
        return ops.ps(port) if command == "ps" else ops.mem(port)


def _ok(cmd: str, doc: dict[str, Any]) -> bool:
    if cmd == "verify":
        return not doc["missing"] and not doc["differ"]
    if cmd == "deploy" and doc.get("mode") == "psplink" and not doc.get("dry_run"):
        return not doc["short"] and not doc["differ"] and not doc["failed"] and bool(doc["recorded"])
    if cmd == "logs" and doc.get("mode") == "psplink":
        return not doc.get("short")
    if cmd == "status":
        return bool(doc["mode"] != "none")
    if cmd == "run":  # a run that parked, or whose module stayed, leaves PSPLink needing a reset: a finding
        ok = doc["mode"] == "psplink" and bool(doc["started"]) and doc.get("exception") is None
        return ok and doc.get("unloaded") is not False
    if cmd == "reset":
        return bool(doc["back"])
    if cmd == "exception":
        return doc["exception"] is None
    return True


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="psp.sh", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    cmds = ["status", "deploy", "verify", "logs", "shot", "ps", "mem", "run", "reset", "exception", "stop"]
    p.add_argument("command", choices=cmds)
    p.add_argument("program", nargs="?", help="run: an EBOOT.PBP or a .prx")
    p.add_argument("--volume")
    p.add_argument("--build", default=str(BUILD))
    p.add_argument("--out", help="logs: the folder; shot: the PNG file")
    p.add_argument("--manifest", default=str(MANIFEST))
    p.add_argument("--package", help="run: the program's argv[1] (a PSP path, or a Mac folder served over USB)")
    p.add_argument("--follow", action="store_true", help="run: stream its output and wait for its end")
    p.add_argument("--pad", help="run: a pad script put beside the program as pad.txt (the frame-counter build's)")
    p.add_argument("--seconds", type=float, default=0.0, help="run --follow, logs --stream: how long (0: no limit)")
    p.add_argument(
        "--port",
        type=int,
        help="usbhostfs_pc's base port (default UTSUSEMI_LINK_PORT, else 10000); "
        "deploy and logs: given, over PSPLink instead of USB mode",
    )
    p.add_argument("--stream", action="store_true", help="logs: follow the running program's stdout and stderr")
    p.add_argument("--size-only", action="store_true", help="deploy --port: the copier reads nothing back (sizes)")
    p.add_argument("--dry-run", action="store_true", help="deploy --port: what it would copy and remove, nothing more")
    p.add_argument("--full", action="store_true", help="deploy --port: the card's records not read: every file sent")
    p.add_argument("--during-run", action="store_true", help="shot: while a run holds the link (see the text)")
    p.add_argument("--elf", help="exception: the ELF of the program that faulted (default: the latest run's)")
    p.add_argument("--json", action="store_true")
    return p


def _out(o: argparse.Namespace, what: str) -> Path:
    if not o.out:
        raise PspError(f"{o.command} needs --out {what}")
    return Path(o.out).expanduser()


def _dispatch(o: argparse.Namespace) -> dict[str, Any]:
    port = o.port if o.port is not None else lk.BASE_PORT
    root = lk.LINK_ROOT  # read now: the tests point it at a folder of their own
    link = o.port is not None  # deploy and logs: over PSPLink only when the port is given
    simple = {
        "status": lambda: status(find_volume(o.volume), port, root),
        "reset": lambda: reset(port, root),
        "exception": lambda: exception(o.elf, port, root),
        "stop": lambda: stop(port, root),
        "ps": lambda: link_list("ps", port, root),
        "mem": lambda: link_list("mem", port, root),
        "shot": lambda: link_shot(_out(o, "FILE (a PNG)"), port, root, o.during_run),
    }
    if o.command in simple:
        return simple[o.command]()
    if o.command == "run":
        start = Start(o.package, Path(o.pad) if o.pad else None, o.follow, o.seconds, not o.json)
        return run(Path(o.program), start, port, root)
    if o.command == "logs" and o.stream:
        return live_logs(_out(o, "DIR"), o.seconds, port, echo=not o.json)
    if link and o.command == "logs":
        return link_logs(_out(o, "DIR"), port, root)
    if link and o.command == "deploy":
        how = "dry" if o.dry_run else "size" if o.size_only else "crc32"
        return link_deploy(Path(o.build), port, root, Path(o.manifest), how, full=o.full)
    volume = find_volume(o.volume)
    if volume is None:
        raise PspError("no PSP volume (USB mode: /Volumes/<name>/PSP; or --volume DIR; over PSPLink: --port N)")
    if o.command == "deploy":
        return deploy(volume, Path(o.build), Path(o.manifest))
    if o.command == "verify":
        return verify(volume, Path(o.manifest))
    return logs(volume, _out(o, "DIR"))


def main(argv: list[str]) -> int:
    try:
        o = _parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    if o.command == "run" and not o.program:
        print("psp: run needs PROGRAM (an EBOOT.PBP or a .prx)", file=sys.stderr)
        return 2
    try:
        doc = _dispatch(o)
    except (PspError, lk.LinkError, OSError, subprocess.SubprocessError) as exc:
        doc = {"error": str(exc)}
        print(json.dumps({"ok": False, **doc}, sort_keys=True) if o.json else f"psp: {exc}")
        return 1
    ok = _ok(o.command, doc)
    print(
        json.dumps({"ok": ok, **doc}, sort_keys=True)
        if o.json
        else "\n".join(f"{k}: {v}" for k, v in sorted(doc.items()))
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
