# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Our copier on the PSP (tools/linkcp, docs/design/agents.md section 7, lane LOOP): the Mac's side of it.

Why not PSPLink's `cp` (psplinkusb psplink/shell.c cp_cmd; host0: is psplinkusb's usbhostfs): it copies through a
2 KiB buffer, and every 2 KiB read of host0: is one whole USB exchange (usbhostfs/host_driver.c usb_read_data ->
usbhostfs/main.c command_xchg: the command out, the answer in, the data in), so a large file crawls (2.6 MiB/s read
back on 2026-12-10, LR-186); its loop stops silently at the first read that returns nothing or an error and never
looks at sceIoWrite's result, and it ends "done" either way: its reply says nothing of the bytes. The copier, loaded
by PSPLink's `ld` (a PRX started with argv: itself, the job file, the result file, all host0: paths), reads 1 MiB at
a time (usbhostfs carries it in 64 KiB exchanges, HOSTFS_MAX_BLOCK of usbhostfs/usbhostfs.h) on a reader thread while
its main thread writes the block before to the card, checks every read and write, then reads each destination back
from the card for its size and CRC-32 (zlib's), which the Mac compares with the build's; it writes its result file as
it goes, says LINE on its stdout and unloads itself (PSPLink's shell carries on: no reset).

The job file (JOB): its first line FORMAT, then "verify\\t1" (or 0: no read-back), then an item per line, tab
separated: `copy SRC DST` (the whole file, the destination created or truncated) or `patch SRC DST` (SRC's bytes
written at the start of the existing DST, nothing else of it changed: a pack's header). The result file (RESULT):
FORMAT, then per item as it ends "item I STATUS BYTES SIZE CRC COPY_US VERIFY_US" (I the item's place in the job from
0; STATUS "ok" or what failed and the firmware's code, "open-src:0x80010002"; BYTES written; SIZE the destination's
size as read back, -1 unknown; CRC eight hex digits of the CRC-32 of what was read back, the whole file for a copy, the
patched bytes for a patch, "-" without read-back; the two durations in microseconds), last "done ITEMS OK"."""

from __future__ import annotations

import re
import shutil
import subprocess
import time
import zlib
from dataclasses import dataclass
from pathlib import Path

from . import link as lk
from . import ops

FORMAT = "linkcp/1"
JOB, RESULT, PRX = "job.txt", "result.txt", "linkcp.prx"
MODULE = "linkcp"  # its PSP_MODULE_INFO name
LINE = b"linkcp: done"  # its stdout's last line, after the result file is closed
JOB_MAX = 64 * 1024  # bytes of a job file the copier reads (tools/linkcp/main.c JOB_MAX)
WAIT_S = 60.0  # beside the bytes' time at FLOOR: how long a job may take before the Mac gives up on it
FLOOR = 256 * 1024  # bytes a second (well under PSPLink's own cp's 2.6 MiB/s)
GONE_TRIES = 6  # `modlist`s half a second apart for the copier to leave PSPLink's list after its end line
ROW = re.compile(r"item\t(\d+)\t(\S+)\t(\d+)\t(-?\d+)\t([0-9a-f]{8}|-)\t(\d+)\t(\d+)")


@dataclass(frozen=True)
class Item:
    op: str  # "copy" or "patch"
    src: str  # a PSP path (host0:/..., ms0:/...)
    dst: str


@dataclass(frozen=True)
class Done:
    status: str
    nbytes: int
    size: int  # -1: not read back
    crc: str | None  # None: not read back
    copy_us: int
    verify_us: int


def job(items: list[Item], verify: bool) -> str:
    """The job file of `items` (the module text)."""
    for x in items:
        if x.op not in ("copy", "patch") or any(c in f"{x.src}{x.dst}" for c in "\t\n"):
            raise ops.OpsError(f"no copier item: {x}")
    text = "".join([f"{FORMAT}\n", f"verify\t{int(verify)}\n", *(f"{x.op}\t{x.src}\t{x.dst}\n" for x in items)])
    if len(text.encode()) > JOB_MAX:
        raise ops.OpsError(f"a copier job of {len(text.encode())} bytes: the copier reads {JOB_MAX} at most")
    return text


def parse(text: str, items: int) -> list[Done | None]:
    """The result file's items by their place in the job (None: no line for it); OpsError when the file does not end
    with its done line (the copier stopped part way)."""
    lines = text.splitlines()
    if not lines or lines[0] != FORMAT:
        raise ops.OpsError("the copier's result file does not start with its format line")
    out: list[Done | None] = [None] * items
    for line in lines[1:]:
        m = ROW.fullmatch(line)
        if m and int(m.group(1)) < items:
            i, status, n, size, crc, cu, vu = m.groups()
            out[int(i)] = Done(status, int(n), int(size), None if crc == "-" else crc, int(cu), int(vu))
    if not re.fullmatch(rf"done\t{items}\t\d+", lines[-1]):
        raise ops.OpsError(f"the copier's result file ends without its done line ({len(lines) - 1} lines)")
    return out


def crc32(path: Path, limit: int | None = None) -> str:
    """The CRC-32 of a file (of its first `limit` bytes) as the copier prints it."""
    crc, left = 0, limit
    with path.open("rb") as f:
        while left is None or left > 0:
            chunk = f.read(1 << 20 if left is None else min(1 << 20, left))
            if not chunk:
                break
            crc = zlib.crc32(chunk, crc)
            left = None if left is None else left - len(chunk)
    return f"{crc:08x}"


def build(out: Path = lk.ROOT / "build" / "linkcp") -> Path:
    """The copier's PRX, built by its Makefile (tools/psp.mk) when its sources changed."""
    cmd = ["gmake", "-s", "-C", str(lk.ROOT / "tools" / "linkcp"), f"OUT={out}"]
    p = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if p.returncode != 0 or not (out / PRX).is_file():
        raise ops.OpsError(f"the copier did not build: {(p.stdout + p.stderr).strip()[-400:]}")
    return out / PRX


def run(s: ops.Session, port: int, folder: Path, items: list[Item], verify: bool, prx: Path) -> list[Done | None]:
    """`items` done on the PSP by the copier, its PRX, job and result in `folder` (a folder of the link root, host0:);
    the result's items. OpsError when it did not start, did not end with its end line within its time (WAIT_S and
    the source bytes at FLOOR), wrote no whole result, faulted, or stayed loaded."""
    shutil.copyfile(prx, folder / PRX)
    (folder / JOB).write_text(job(items, verify), encoding="utf-8")
    nbytes = sum(_size(folder, x.src) for x in items)
    wait = WAIT_S + nbytes * (2 if verify else 1) / FLOOR
    outs = [lk._connect(port + lk.STDOUT), lk._connect(port + lk.STDERR)]
    try:
        base = f"host0:/{folder.name}/"
        reply = s.sh.command(["ld", base + PRX, base + JOB, base + RESULT])
        if not reply.ok or reply.text.startswith("Failed"):
            raise ops.OpsError(f"PSPLink did not start the copier: {reply.text.strip() or reply.value}")
        seen = lk.follow(s.sh, port, outs, folder / "output.log", wait, False, {LINE: "done"})
    finally:
        for o in outs:
            if o is not None:
                o.close()
    if seen.ended != "done":
        exc = lk.parse_exception(seen.exception)
        why = f"faulted ({exc['cause']} in {exc['thread']})" if exc else f"ended {seen.ended!r}"
        raise ops.OpsError(f"the copier {why} before its end line (`tools/psp.sh exception`, then `reset`)")
    result = folder / RESULT
    done = parse(result.read_text(encoding="utf-8") if result.is_file() else "", len(items))
    _gone(s)
    return done


def _size(folder: Path, src: str) -> int:
    """The bytes of a host0: source in `folder`'s link root (0 for a card source)."""
    if not src.startswith("host0:/"):
        return 0
    p = folder.parent / src.removeprefix("host0:/")
    return p.stat().st_size if p.is_file() else 0


def _gone(s: ops.Session) -> None:
    """The copier left PSPLink's module list (it unloads itself after its end line), else OpsError."""
    for i in range(GONE_TRIES):
        if all(m["name"] != MODULE for m in ops.modules(s.text(["modlist", "v"]))):
            return
        if i + 1 < GONE_TRIES:
            time.sleep(0.5)
    raise ops.OpsError("the copier is still loaded after its end line (`tools/psp.sh reset`)")
