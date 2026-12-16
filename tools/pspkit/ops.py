# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The PSP's files, screen and lists over PSPLink, without USB mode (docs/design/agents.md section 7, lane LINKOPS):
the facts of psplinkusb's shell (BSD-3-Clause, tools/versions.toml [psplinkusb]; psplink/shellcmd.h names the
commands, psplink/shell.c runs them on the PSP with kernel rights) this file is written from, then the commands.

`ls PATH` prints "Listing directory PATH" and a row per entry, "." and ".." included: the mode ("d" or "-", then
rwx three times), the size "%8d" of an int (a file of 2 GiB or more prints negative: FAT32's sizes are its low 32
bits), the creation date "DD-MM-YYYY HH:MM" and the name (list_dir); for a path that is no folder it prints nothing
(or "Could not open directory") and still ends done. `cp SRC DST` copies one whole file through the PSP in 2 KiB
blocks (DST opened O_TRUNC; DST a folder: the source's name in it), says "cp SRC -> DST" first and ends done even when
a read failed part way (its loop stops at the first short read) or a write failed (sceIoWrite's result is not looked
at): a copy is checked by its size, never by the command's end. `rm FILE` removes argv[0] only, whatever the count,
and ends done whether or not it removed it: it says "rm FILE" when it did. `mkdir DIR` fails on an existing folder,
`rmdir DIR` on a non-empty one. `scrshot FILE [PRI]` writes the frame buffer on screen as a 24-bit BMP, 480 x 272,
bottom-up, blue green red (psplink/bitmap.c), saying "frame_addr ..., frame_width W, pixel_format F output FILE"
(F: 0 565, 1 5551, 2 4444, 3 8888); it allocates 512 KiB from partition 4 for it. `thlist v` prints every thread
(print_threadinfo), `modlist v` every module (print_modinfo), `meminfo` the partitions, `power` the battery and the
clocks. The PSP holds no digest command: a file is checked by its size (a deploy's by our copier's read-back CRC-32,
pspkit.linkcp). The card is FAT: a path finds an entry whatever the case of its letters (pspkit.put.fold).
Paths are absolute with their device (ms0:, host0:): a word with ':' is not joined to the shell's folder
(util.c handlepath); a command is at most 16 words of 4 KiB in all, a path 1 KiB (MAXPATHLEN)."""

from __future__ import annotations

import re
import shutil
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any

import numpy as np
from utsusemi.bgi.picture import png_bytes

from . import link as lk

GAME = "ms0:/PSP/GAME/"
ROW = re.compile(r"([d-])[rwx-]{9} +(-?\d+) \d\d-\d\d-\d{4} \d\d:\d\d (.*)")
COPY_FLOOR = 64 * 1024  # bytes a second a copy's timeout allows for (well under any measured rate)
COPY_SLACK_S = 60.0
BMP_HEAD = 54
DUMP_WAIT_S = 10.0  # the frame-counter build's writer looks for dump.req once a second (two at most), then the picture


class OpsError(lk.LinkError):
    pass


@dataclass(frozen=True)
class Entry:
    name: str
    size: int
    folder: bool


def listing(text: str) -> list[Entry] | None:
    """`ls PATH`'s entries without "." and ".."; None when PATH is no folder."""
    if "Listing directory " not in text or "Could not open directory" in text:
        return None
    out = []
    for line in text.splitlines():
        m = ROW.fullmatch(line)
        if m and m.group(3) not in (".", ".."):
            out.append(Entry(m.group(3), int(m.group(2)) % (1 << 32), m.group(1) == "d"))
    return out


def rate(nbytes: int, seconds: float) -> dict[str, Any]:
    return {
        "bytes": nbytes,
        "seconds": round(seconds, 3),
        "mib_per_s": round(nbytes / seconds / (1 << 20), 3) if seconds > 0 else None,
    }


class Session:
    """One short PSPLink shell session: a command's whole conversation with the PSP, closed at its end."""

    def __init__(self, port: int) -> None:
        self.sh = lk.Shell(port)

    def __enter__(self) -> Session:
        return self

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        self.sh.close()

    def text(self, words: list[str], timeout: float = 10.0) -> str:
        reply = self.sh.command(words, timeout)
        if not reply.ok:
            raise OpsError(f"`{' '.join(words)}` failed on the PSP: {reply.text.strip() or reply.value}")
        return reply.text

    def ls(self, path: str) -> list[Entry] | None:
        return listing(self.text(["ls", path]))

    def tree(self, path: str) -> tuple[dict[str, int], set[str]] | None:
        """Every file under the folder `path` (relative path: size) and every folder under it; None when it is none."""
        top = self.ls(path)
        if top is None:
            return None
        files: dict[str, int] = {}
        folders: set[str] = set()
        todo = [("", top)]
        while todo:
            rel, entries = todo.pop()
            for e in entries:
                name = f"{rel}{e.name}"
                if not e.folder:
                    files[name] = e.size
                    continue
                folders.add(name)
                todo.append((f"{name}/", self.ls(f"{path}{name}/") or []))
        return files, folders

    def cp(self, src: str, dst: str, size: int) -> float:
        """Copies `src` to `dst` through the PSP; the seconds it took. OpsError when the PSP refused it (its end done
        says nothing of the bytes: check the size)."""
        start = time.monotonic()
        reply = self.sh.command(["cp", src, dst], COPY_SLACK_S + size / COPY_FLOOR)
        if not reply.ok or "Couldn't open" in reply.text:
            raise OpsError(f"cp {src} -> {dst} failed on the PSP: {reply.text.strip() or reply.value}")
        return time.monotonic() - start

    def mkdir(self, path: str) -> None:
        self.text(["mkdir", path])

    def rm(self, path: str) -> bool:
        """Whether `rm` removed the file (it ends done either way)."""
        return f"rm {path}" in self.text(["rm", path])

    def rmdir(self, path: str) -> bool:
        return self.sh.command(["rmdir", path]).ok


def fetch(port: int, root: Path, out: Path, names: tuple[str, ...]) -> dict[str, Any]:
    """What the PSP writes in each title's folder (`names`, files or folders) copied by the PSP into `out`, which a
    link in the link root (`root`, host0:) names for the session; each file checked by its size on the card."""
    stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-logs"
    out.mkdir(parents=True, exist_ok=True)
    via = root / stamp
    via.symlink_to(out.resolve(), target_is_directory=True)
    fetched: list[str] = []
    short: list[dict[str, Any]] = []
    total, seconds = 0, 0.0
    try:
        with Session(port) as s:
            for title in [t for t in s.ls(GAME) or [] if t.folder]:
                base = f"{GAME}{title.name}/"
                for rel, size in sorted(_written(s, base, names).items()):
                    dest = out / title.name / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    name = f"{title.name}/{rel}"
                    fetched.append(name)
                    try:
                        seconds += s.cp(base + rel, f"host0:/{stamp}/{name}", size)
                    except OpsError as exc:
                        short.append({"file": name, "card_bytes": size, "got_bytes": None, "error": str(exc)})
                        continue
                    got = dest.stat().st_size if dest.is_file() else 0
                    total += got
                    if got != size:
                        short.append({"file": name, "card_bytes": size, "got_bytes": got})
    finally:
        via.unlink()
    return {"mode": "psplink", "out": str(out), "fetched": sorted(fetched), "short": short, "verified": "size"} | rate(
        total, seconds
    )


def _written(s: Session, base: str, names: tuple[str, ...]) -> dict[str, int]:
    """The files of `names` in the title folder `base` (relative path: size)."""
    out: dict[str, int] = {}
    for e in s.ls(base) or []:
        if e.name not in names:
            continue
        if not e.folder:
            out[e.name] = e.size
            continue
        tree = s.tree(f"{base}{e.name}/")
        out.update({f"{e.name}/{k}": v for k, v in (tree[0] if tree else {}).items()})
    return out


# ---- the screen ---------------------------------------------------------------------------------------------------


def png_of_bmp(data: bytes) -> bytes:
    """A 24-bit BMP (PSPLink's screen file, the frame-counter build's dump) as an RGBA PNG."""
    if len(data) < BMP_HEAD or data[:2] != b"BM":
        raise OpsError("not a BMP")
    offset = struct.unpack_from("<I", data, 10)[0]
    w, h = struct.unpack_from("<ii", data, 18)
    bpp = struct.unpack_from("<H", data, 28)[0]
    stride = (w * 3 + 3) & ~3
    if bpp != 24 or w <= 0 or h == 0 or len(data) < offset + stride * abs(h):
        raise OpsError(f"a BMP of {w} x {h}, {bpp} bits a pixel, {len(data)} bytes: not a whole 24-bit picture")
    rows = np.frombuffer(data, np.uint8, stride * abs(h), offset).reshape(abs(h), stride)[:, : w * 3]
    rgb = rows.reshape(abs(h), w, 3)[:, :, ::-1]
    if h > 0:  # bottom-up, the format's own order
        rgb = rgb[::-1]
    return png_bytes(np.concatenate([rgb, np.full((abs(h), w, 1), 255, np.uint8)], axis=2))


def shot(port: int, root: Path, out: Path) -> dict[str, Any]:
    """The screen through PSPLink's `scrshot` into a folder of the link root, then as PNG into `out`."""
    folder = root / f"{time.strftime('%Y%m%d-%H%M%S')}-shot"
    folder.mkdir()
    try:
        with Session(port) as s:
            reply = s.sh.command(["scrshot", f"host0:/{folder.name}/screen.bmp"], 30.0)
        bmp = folder / "screen.bmp"
        if not reply.ok or not bmp.is_file():
            raise OpsError(f"scrshot failed on the PSP: {reply.text.strip() or reply.value}")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(png_of_bmp(bmp.read_bytes()))
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    fmt = re.search(r"frame_width (\d+), pixel_format (\d+)", reply.text)
    return {
        "out": str(out),
        "via": "scrshot",
        "frame_width": int(fmt.group(1)) if fmt else None,
        "pixel_format": int(fmt.group(2)) if fmt else None,
    }


def shot_from_channel(run: Path, out: Path, wait: float = DUMP_WAIT_S) -> dict[str, Any]:
    """During a run of the frame-counter build: its channel's dump.req in the run folder (the build's writer looks for
    it once a second, removes it and writes hwlink/dump_<frame>.bmp: engine/tests/psp/perf/README.md), the new picture
    as PNG into `out`; nothing goes over PSPLink's shell."""
    seen = set((run / "hwlink").glob("dump_*.bmp"))
    req = run / "dump.req"
    req.write_bytes(b"")
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        new = sorted(set((run / "hwlink").glob("dump_*.bmp")) - seen)
        if new and not req.exists() and _whole(new[-1]):
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(png_of_bmp(new[-1].read_bytes()))
            return {"out": str(out), "via": "dump.req", "dump": str(new[-1])}
        time.sleep(0.2)
    req.unlink(missing_ok=True)
    raise OpsError(
        f"the run in {run} wrote no dump within {wait:g} s of dump.req (it ended, or is no frame-counter build)"
    )


def _whole(bmp: Path) -> bool:
    """Whether a BMP being written holds as many bytes as its header says."""
    data = bmp.read_bytes()
    return len(data) >= BMP_HEAD and len(data) >= struct.unpack_from("<I", data, 2)[0]


# ---- the lists ----------------------------------------------------------------------------------------------------


def _hex(v: str) -> str:
    return f"0x{int(v, 16):08X}"


def _fields(block: str, specs: tuple[tuple[str, tuple[str, ...]], ...]) -> dict[str, Any]:
    """The numbers of `block` its patterns find: a key ending "_hex" kept as 0x%08X text, else an int (a hex number
    by its 0x)."""
    out: dict[str, Any] = {}
    for pattern, keys in specs:
        m = re.search(pattern, block)
        if m is None:
            continue
        for key, v in zip(keys, m.groups(), strict=True):
            if key.endswith("_hex"):
                out[key[:-4]] = _hex(v)
                continue
            n = int(v, 16) if v.startswith("0x") else int(v)
            out[key] = n % (1 << 32)  # a u32 printed "%d" (run clocks) reads back unsigned
    return out


THREAD = (
    (r"Attr: (0x[0-9A-Fa-f]+)", ("attr_hex",)),
    (r"Status: (\d+)/", ("status_code",)),
    (r"Entry: 0x([0-9A-Fa-f]+)", ("entry_hex",)),
    (
        r"Stack: 0x([0-9A-Fa-f]+) - StackSize (0x[0-9A-Fa-f]+) - GP: 0x([0-9A-Fa-f]+)",
        ("stack_hex", "stack_size", "gp_hex"),
    ),
    (r"InitPri: (-?\d+) - CurrPri: (-?\d+) - WaitType (-?\d+)", ("initial_priority", "current_priority", "wait_type")),
    (
        r"WaitId: 0x([0-9A-Fa-f]+) - WakeupCount: (-?\d+) - ExitStatus: 0x([0-9A-Fa-f]+)",
        ("wait_id_hex", "wakeup_count", "exit_status_hex"),
    ),
    (
        r"RunClocks: (-?\d+) - IntrPrempt: (-?\d+) - ThreadPrempt: (-?\d+)",
        ("run_clocks", "interrupt_preemptions", "thread_preemptions"),
    ),
    (r"ReleaseCount: (-?\d+), StackFree: (-?\d+)", ("release_count", "stack_free")),
)
MODULE = (
    (
        r"Entry: 0x([0-9A-Fa-f]+) - GP: 0x([0-9A-Fa-f]+) - TextAddr: 0x([0-9A-Fa-f]+)",
        ("entry_hex", "gp_hex", "text_addr_hex"),
    ),
    (
        r"TextSize: (0x[0-9A-Fa-f]+) - DataSize: (0x[0-9A-Fa-f]+) BssSize: (0x[0-9A-Fa-f]+)",
        ("text_size", "data_size", "bss_size"),
    ),
)


def threads(text: str) -> list[dict[str, Any]]:
    """`thlist v`'s threads (print_threadinfo): uid, name, status names and the numbers of THREAD, the folder."""
    out = []
    for block in re.split(r"(?m)^(?=UID: )", text):
        m = re.match(r"UID: (0x[0-9A-Fa-f]+) - Name: (.*)", block)
        if m is None:
            continue
        t: dict[str, Any] = {"uid": _hex(m.group(1)), "name": m.group(2).strip()} | _fields(block, THREAD)
        status = re.search(r"Status: \d+/([A-Z ]*)- Entry", block)
        t["status"] = status.group(1).strip() if status else ""
        cwd = re.search(r"(?m)^Current Dir: (.*)$", block)
        t["cwd"] = cwd.group(1).strip() if cwd else None
        out.append(t)
    return out


def modules(text: str) -> list[dict[str, Any]]:
    """`modlist v`'s modules (print_modinfo): uid, attributes, name, the numbers of MODULE, the segments."""
    out = []
    for block in re.split(r"(?m)^(?=UID: )", text):
        m = re.match(r"UID: (0x[0-9A-Fa-f]+) Attr: ([0-9A-Fa-f]+) - Name: (.*)", block)
        if m is None:
            continue
        segs = [
            {"addr": _hex(a), "size": int(z, 16)}
            for a, z in re.findall(r"Segment \d+: Addr 0x([0-9A-Fa-f]+) - Size 0x([0-9A-Fa-f]+)", block)
        ]
        mod = {"uid": _hex(m.group(1)), "attr": f"0x{int(m.group(2), 16):04X}", "name": m.group(3).strip()}
        out.append(mod | _fields(block, MODULE) | {"segments": segs})
    return out


# PSPLink's own modules (psplinkusb: psplink/main.c PSPLINK, usbhostfs/usbhostfs.h USBHostFS, psplink_user/main.c
# PSPLINK_USER, usbgdb/main.c GDBServer); the kernel lists modules in their load order, PSPLink's after the system's
PSPLINK_MODULES = ("PSPLINK", "USBHostFS", "PSPLINK_USER", "GDBServer")


GONE_TRIES = 6  # `modlist`s, half a second apart, for an unloaded module to leave PSPLink's list (its unload follows
# its end line by the libc end and the kernel's stop: milliseconds)


def module_uid(reply: str) -> str | None:
    """The module id `ld`'s reply names ("Load/Start <path> UID: 0x%08X ...": psplink/shell.c ldstart_cmd)."""
    m = re.search(r"UID: (0x[0-9A-Fa-f]{8})", reply)
    return f"0x{int(m.group(1), 16):08X}" if m else None


def gone(sh: lk.Shell, uid: str | None) -> bool:
    """Whether the module `uid` has left PSPLink's module list (asked GONE_TRIES times at most)."""
    for i in range(GONE_TRIES):
        if uid is not None and all(m["uid"] != uid for m in modules(sh.command(["modlist", "v"]).text)):
            return True
        if i + 1 < GONE_TRIES:
            time.sleep(0.5)
    return False


def still_loaded(sh: lk.Shell, name: str) -> bool:
    """Whether a module named `name` is in PSPLink's list: a previous run of the program that parked or hung, which
    only `tools/psp.sh reset` frees (a second load beside it is refused)."""
    return any(m["name"] == name for m in modules(sh.command(["modlist", "v"]).text))


def end_of(
    sh: lk.Shell, port: int, outs: list[Any], log: Path, seconds: float, uid: str | None, echo: bool = False
) -> tuple[lk.Follow, bool | None]:
    """A started program's end as PSPLink's shell sees it (ruling LR-257): its output followed into `log` to its end
    line (lk.ENDS: it unloaded itself, or parked), an exception print, PSPLink's prompt (it reset: the program exited),
    or `seconds`; with the unload's line, whether its module `uid` has left PSPLink's list (the hand-over: the shell
    carries on as before the run); None after any other end."""
    seen = lk.follow(sh, port, outs, log, seconds, echo)
    return seen, (gone(sh, uid) if seen.ended == "unloaded" else None)


def left(mods: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The modules loaded after PSPLink's own (`modlist`'s order is the load order): what a previous program left
    loaded (its own module when it did not unload, the firmware libraries it loaded and did not unload); None when the
    list holds none of PSPLink's (the order cannot be read)."""
    last = max((i for i, m in enumerate(mods) if m["name"] in PSPLINK_MODULES), default=None)
    if last is None:
        return None
    return [{"name": m["name"], "uid": m["uid"]} for m in mods[last + 1 :] if m["name"] not in PSPLINK_MODULES]


def power(text: str) -> dict[str, Any]:
    """`power`'s lines (power_cmd): mains, battery, charge, volts, temperature and the CPU's and bus's clocks."""
    kv = {k.strip().lower(): v.strip() for k, sep, v in (line.partition(":") for line in text.splitlines()) if sep}

    def yes(key: str) -> bool | None:
        return kv[key] == "yes" if key in kv else None

    def num(key: str, pattern: str) -> float | None:
        m = re.match(pattern, kv.get(key, ""))
        return float(m.group(1)) if m else None

    charge = re.match(r"(\d+)% \((\d+)h(\d+)m\)", kv.get("charge", ""))
    doc: dict[str, Any] = {
        "external_power": yes("external power"),
        "battery": kv["battery"] == "present" if "battery" in kv else None,
        "low_charge": yes("low charge"),
        "charging": yes("charging"),
        "charge_percent": int(charge.group(1)) if charge else None,
        "charge_minutes": int(charge.group(2)) * 60 + int(charge.group(3)) if charge else None,
        "volts": num("volts", r"([\d.]+)V"),
    }
    for key, name, pattern in (
        ("battery temp", "battery_temp_c", r"(-?\d+) deg C"),
        ("cpu speed", "cpu_mhz", r"(\d+) MHz"),
        ("bus speed", "bus_mhz", r"(\d+) MHz"),
    ):
        v = num(key, pattern)
        doc[name] = int(v) if v is not None else None
    return doc


def ps(port: int) -> dict[str, Any]:
    """The PSP's threads and modules (`thlist v`, `modlist v`) in one session."""
    with Session(port) as s:
        return {"threads": threads(s.text(["thlist", "v"])), "modules": modules(s.text(["modlist", "v"]))}


def mem(port: int) -> dict[str, Any]:
    """The PSP's memory partitions (`meminfo`) and its power and clocks (`power`) in one session."""
    with Session(port) as s:
        return {"partitions": lk.meminfo(s.text(["meminfo"])), "power": power(s.text(["power"]))}
