# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""A PSPLink link without a PSP, for the link tests (test_psp_link.py, test_psp_linkops.py): a server on ports the
system gives (ruling LR-140) that speaks PSPLink's shell protocol as usbhostfs_pc forwards it (the shell at BASE, the
program's stdout at BASE+2, stderr at BASE+3), with a folder standing in for the card (ms0:) and another for the Mac's
host0: (the link root). The PSP side of each command is as psplinkusb's psplink/shell.c has it: `ls` prints "Listing
directory <path>", then a row per entry, "." and ".." included (list_dir: mode, size "%8d", creation date, name), and
nothing for a path that is no folder; `cp` copies a whole file (O_TRUNC, into a folder by the source's name) and says
"cp <src> -> <dst>" first; `rm` always ends done and says "rm <path>" only for a file it removed; `mkdir` and `rmdir`
fail on an existing or a non-empty folder; `scrshot` writes the screen as a 24-bit BMP, 480 x 272, bottom-up, blue
green red (psplink/bitmap.c). The card is a FAT volume as the PSP's driver serves it: a path finds an entry whatever the
case of its letters, and an entry keeps the name it has (a lowercase 8.3 name macOS wrote is listed upper case,
`fat_name`). `ld` of our copier (tools/linkcp: pspkit.linkcp's job and result files) runs its job here in its place
and ends with its end line on the stdout channel. Faults to seed: a copy cut short (cp's read loop stops silently at
a read error; the copier's write that left the card short) or one byte changed on its way."""

from __future__ import annotations

import contextlib
import select
import socket
import struct
import threading
import time
import zlib
from collections.abc import Callable
from pathlib import Path

import linkguard as lg
from pspkit import link as lk

THLIST = """<Thread List (2 entries)>
UID: 0x04A1C001 - Name: user_main
Attr: 0x80004000 - Status: 1/RUNNING - Entry: 0x08804128
Stack: 0x09F7F000 - StackSize 0x00080000 - GP: 0x08A2B9F0
InitPri: 32 - CurrPri: 32 - WaitType 0
WaitId: 0x00000000 - WakeupCount: 0 - ExitStatus: 0x800201A4
RunClocks: 123456 - IntrPrempt: 7 - ThreadPrempt: 3
ReleaseCount: 0, StackFree: 491520
Current Dir: host0:/20261209-010203/
UID: 0x04A1C3F1 - Name: us_loader
Attr: 0x80000000 - Status: 4/WAITING - Entry: 0x0880A000
Stack: 0x09F3F000 - StackSize 0x00010000 - GP: 0x08A2B9F0
InitPri: 40 - CurrPri: 40 - WaitType 3
WaitId: 0x04A1D005 - WakeupCount: 0 - ExitStatus: 0x800201A4
RunClocks: 9876 - IntrPrempt: 0 - ThreadPrempt: 1
ReleaseCount: 0, StackFree: 60000
"""
MODLIST = """<Module List (2 modules)>
UID: 0x00F1D00D Attr: 1007 - Name: sceSystemMemoryManager
Entry: 0x00000000 - GP: 0x88016E90 - TextAddr: 0x88000000
TextSize: 0x0000A000 - DataSize: 0x00001000 BssSize: 0x00000400
Segment 0: Addr 0x88000000 - Size 0x0000B400

UID: 0x04A1B2C3 Attr: 0000 - Name: Utsusemi
Entry: 0x08804128 - GP: 0x08A2B9F0 - TextAddr: 0x08804000
TextSize: 0x000A0000 - DataSize: 0x00010000 BssSize: 0x00200000
Segment 0: Addr 0x08804000 - Size 0x002B0000

"""
POWER = """External Power: yes
Battery       : present
Low Charge    : no
Charging      : yes
Charge        : 87% (05h12m)
Volts         : 4.123V
Battery Temp  : 30 deg C
CPU Speed     : 333 MHz
Bus Speed     : 166 MHz
"""
SCREEN_W, SCREEN_H = 480, 272
# the line the Check 3 program ends a link run with once it has given everything back (engine/hwtest/unload.c)
UNLOADED = b"check3: link run unloaded"
COPIER = "linkcp.prx"  # our copier's module file (tools/linkcp), whose job the stub runs itself


def fat_name(name: str) -> str:
    """The name the PSP lists for an entry macOS wrote: an all-lowercase 8.3 name gets no long name (macOS marks its
    case in the short entry's flags, which the PSP's driver does not read), so it is listed upper case."""
    stem, _, ext = name.partition(".")
    short = 0 < len(stem) <= 8 and len(ext) <= 3 and "." not in ext
    return name.upper() if short and name == name.lower() else name


def resolve(base: Path, rest: str) -> Path:
    """The path `rest` names under `base` as FAT finds it: each part the existing entry whose name equals it whatever
    the case of its letters, else the part as given."""
    p = base
    for part in (x for x in rest.split("/") if x):
        match = next((e for e in sorted(p.iterdir()) if e.name.lower() == part.lower()), None) if p.is_dir() else None
        p = match if match is not None else p / part
    return p


def screen_bmp(rgb: Callable[[int, int], tuple[int, int, int]]) -> bytes:
    """psplink/bitmap.c's file of a screen whose pixel (x, y) from the top left is `rgb(x, y)`."""
    size = SCREEN_W * SCREEN_H * 3
    head = b"BM" + struct.pack(
        "<IIIIIIHHIIIIII", 54 + size, 0, 54, 40, SCREEN_W, SCREEN_H, 1, 24, 0, size, 2834, 2834, 0, 0
    )
    rows = bytearray()
    for y in range(SCREEN_H - 1, -1, -1):
        for x in range(SCREEN_W):
            r, g, b = rgb(x, y)
            rows += bytes((b, g, r))
    return head + bytes(rows)


def pattern(x: int, y: int) -> tuple[int, int, int]:
    """A screen whose corners differ: red top left, green top right, blue bottom left, white bottom right."""
    right, bottom = x >= SCREEN_W // 2, y >= SCREEN_H // 2
    return [[(255, 0, 0), (0, 255, 0)], [(0, 0, 255), (255, 255, 255)]][bottom][right]


class Stub:
    """A PSPLink link without a PSP: answers the shell's commands, and after `ld` writes `output` on the stdout channel
    and then `fault` (an exception print) on the shell channel. `mute`: answers nothing. `card` and `host`: the folders
    ms0: and host0: name. `cut` and `flip`: destination paths whose copy the stub cuts to half or changes a byte of.
    `on_ld`: called (in the stub's thread) as `ld` arrives."""

    def __init__(
        self,
        fault: str = "",
        output: bytes = b"",
        mute: bool = False,
        root: Path | None = None,
        rows: str = "",
        perf: str = "",
        card: Path | None = None,
        on_ld: Callable[[], None] | None = None,
    ) -> None:
        self.fault, self.output, self.mute = fault, output, mute
        # set after the start: `mods` the PSP's module list in load order (name, uid), which `ld` adds the program to
        # (Utsusemi) and an output holding the unload line takes it from again unless `stay`; None: the canned MODLIST
        self.mods: list[tuple[str, int]] | None = None
        self.stay = False
        # after `ld`: `rows` written as the program's telemetry under `root`, `perf` as its perf.txt before them
        self.root, self.rows, self.perf = root, rows, perf
        self.card, self.on_ld = card, on_ld
        self.cut: set[str] = set()
        self.flip: set[str] = set()
        # set after the start: PSPLink's restart when a program exits (psplink.ini resetonexit=1): (seconds after the
        # program's last telemetry row at which it exits, the restart's length); meanwhile the shell answers until the
        # restart begins, then nothing, and a program loaded before the restart is over is lost with it; the restart
        # ends with PSPLink's prompt on the shell (its folder, then done). None: programs never exit
        self.exit_restart: tuple[float, float] | None = None
        # set after the start: the program's own end as a link run ends (ruling LR-257): (seconds after its last
        # telemetry row, its end line on the stdout channel); an unload's line takes its module from `mods` (unless
        # `stay`), a park's leaves it. None: no end line
        self.end_line: tuple[float, bytes] | None = None
        self.down = False  # PSPLink is restarting
        self.lost_until = 0.0  # a load before this moment (time.monotonic) is lost to the coming restart
        self.copier_mute = False  # a seed: the copier never says it is done
        self.copier_status: dict[str, str] = {}  # a seed: the status the copier reports for a destination
        self.jobs: list[list[str]] = []  # the copier's items as it ran them (op, src, dst)
        self.commands: list[list[str]] = []
        # ports the system gives (ruling LR-140): never the default's or the owner's live link's
        self.port, self.listeners = lg.bind_channels()
        self.clients: dict[int, socket.socket] = {}
        self.stop = False
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def frame(self, text: str, kind: int | None = None) -> bytes:
        body = (bytes([kind]) if kind is not None else b"") + text.replace("\n", "\r\n").encode()
        return b"\xff" + body + b"\xfe"

    def done(self, text: str = "", ok: bool = True) -> bytes:
        return (self.frame(text) if text else b"") + self.frame("0x00000000", lk.DONE if ok else lk.FAILED)

    def path(self, name: str) -> Path | None:
        """The stand-in file a PSP path names (ms0: the card folder as FAT finds it, host0: the link root), None for
        another device."""
        dev, _, rest = name.partition(":")
        if dev == "ms0" and self.card is not None:
            return resolve(self.card, rest)
        base = {"host0": self.root}.get(dev)
        return None if base is None else base / rest.lstrip("/")

    def reply(self, words: list[str]) -> bytes:
        cmd, args = words[0], words[1:]
        files = {"ls": self.ls, "cp": self.cp, "mkdir": self.mkdir, "rm": self.rm, "rmdir": self.rmdir}
        if cmd in files:
            return files[cmd](args)
        if cmd == "meminfo":
            table = "Memory Partitions:\nN  |    BASE    |   SIZE   | TOTALFREE |  MAXFREE  | ATTR |\n"
            table += "2  | 0x08800000 | 25165824 |  24117248 |  24117248 | 000F |\n"
            return self.done(table)
        if cmd == "ld":
            return self.ld(words)
        if cmd == "exprint":
            return self.done(self.fault or "No exception occurred\n")
        if cmd == "reset":
            return self.frame("Resetting psplink\n")
        if cmd == "scrshot":
            return self.scrshot(args)
        canned = {"thlist": THLIST, "modlist": MODLIST if self.mods is None else self.modlist(), "power": POWER}
        if cmd in canned:
            return self.done(canned[cmd])
        return self.frame("unknown\n", None) + self.frame("0x80000000", lk.FAILED)

    def ld(self, words: list[str]) -> bytes:
        """`ld`'s reply: the program loaded and started (our copier, whose job `copier` runs after it, or Utsusemi)."""
        name, uid = ("linkcp", 0x04A1C0FE) if words[1].endswith(COPIER) else ("Utsusemi", 0x04A1B2C3)
        if self.mods is not None and name == "Utsusemi":
            self.mods.append((name, uid))
        return self.frame(f"Load/Start {words[1]} UID: 0x{uid:08X} Name: {name}\n") + self.frame(
            f"0x{uid:08X}", lk.DONE
        )

    def modlist(self) -> str:
        """`modlist v` of `mods`, each block as print_modinfo prints it (psplink/shell.c)."""
        rows = [f"<Module List ({len(self.mods or [])} modules)>\n"]
        for name, uid in self.mods or []:
            rows += [
                f"UID: 0x{uid:08X} Attr: 0000 - Name: {name}\n",
                "Entry: 0x00000000 - GP: 0x00000000 - TextAddr: 0x08804000\n",
                "TextSize: 0x00001000 - DataSize: 0x00000100 BssSize: 0x00000100\n",
                "Segment 0: Addr 0x08804000 - Size 0x00001200\n\n",
            ]
        return "".join(rows)

    def ls(self, args: list[str]) -> bytes:
        p = self.path(args[0])
        if p is None or not p.is_dir():
            return self.done()  # handlepath's check failed: nothing printed, the command still done
        name = args[0] if args[0].endswith("/") else args[0] + "/"
        rows = [f"Listing directory {name}\n", "drwxrwxrwx        0 09-12-2026 23:00 .\n"]
        rows.append("drwxrwxrwx        0 09-12-2026 23:00 ..\n")
        for e in sorted(p.iterdir()):
            size = 0 if e.is_dir() else e.stat().st_size
            size = size - (1 << 32) if size >= 1 << 31 else size  # "%8d" of an int
            rows.append(f"{'drwxrwxrwx' if e.is_dir() else '-rw-rw-rw-'} {size:8d} 09-12-2026 23:00 {e.name}\n")
        return self.done("".join(rows))

    def cp(self, args: list[str]) -> bytes:
        src, dst = self.path(args[0]), self.path(args[1])
        if src is None or dst is None or not src.is_file():
            return self.done(ok=False)
        name = args[1]
        if dst.is_dir():
            dst, name = dst / src.name, name.rstrip("/") + "/" + src.name
        if not dst.parent.is_dir():
            return self.done(f"cp {args[0]} -> {name}\nCouldn't open destination file {name}, 0x80010002\n", False)
        data = src.read_bytes()
        if any(name.endswith(c) for c in self.cut):
            data = data[: len(data) // 2]
        if any(name.endswith(f) for f in self.flip) and data:
            data = bytes([data[0] ^ 1]) + data[1:]
        dst.write_bytes(data)
        return self.done(f"cp {args[0]} -> {name}\n")

    def mkdir(self, args: list[str]) -> bytes:
        p = self.path(args[0])
        if p is None or p.exists() or not p.parent.is_dir():
            return self.done(ok=False)
        p.mkdir()
        return self.done(f"mkdir {args[0]}\n")

    def rm(self, args: list[str]) -> bytes:
        p = self.path(args[0])  # argv[0] only, as rm_cmd reads it whatever the count
        if p is None or not p.is_file():
            return self.done()
        p.unlink()
        return self.done(f"rm {args[0]}\n")

    def rmdir(self, args: list[str]) -> bytes:
        p = self.path(args[0])
        if p is None or not p.is_dir() or any(p.iterdir()):
            return self.done(ok=False)
        p.rmdir()
        return self.done(f"rmdir {args[0]}\n")

    def scrshot(self, args: list[str]) -> bytes:
        p = self.path(args[0])
        if p is None or not p.parent.is_dir():
            return self.done("Could not open file for writing\n")
        p.write_bytes(screen_bmp(pattern))
        return self.done(f"frame_addr 0x44000000, frame_width 512, pixel_format 3 output {args[0]}\n")

    def serve(self) -> None:
        bufs: dict[int, bytes] = {}
        while not self.stop:
            socks = list(self.listeners.values()) + list(self.clients.values())
            ready, _, _ = select.select(socks, [], [], 0.05)
            for s in ready:
                ch = next((c for c, sock in self.listeners.items() if sock is s), None)
                if ch is not None:
                    if ch in self.clients:  # usbhostfs_pc's rule: a new client replaces the old one
                        self.clients.pop(ch).close()
                    self.clients[ch], _ = s.accept()
                    bufs[ch] = b""
                    continue
                ch = next((c for c, cl in self.clients.items() if cl is s), None)
                try:
                    data = s.recv(4096) if ch is not None else b""
                except OSError:  # the client reset its connection (it closed with frames unread): its session ends
                    data = b""
                if ch is None or not data:
                    if ch is not None:
                        self.clients.pop(ch)
                    s.close()
                    continue
                bufs[ch] += data
                while ch == lk.SHELL and b"\x01" in bufs[ch]:
                    cmd, bufs[ch] = bufs[ch].split(b"\x01", 1)
                    words = [w.decode() for w in cmd.split(b"\0") if w]
                    self.commands.append(words)
                    try:
                        if not self.mute and not self.down:
                            s.sendall(self.reply(words))
                        if words[0] == "ld" and not self.down:
                            self.after_ld()
                    except OSError:
                        pass  # the client has gone

    def copier(self, words: list[str]) -> None:
        """Our copier's job (pspkit.linkcp: `copy` a whole file, `patch` a file's first bytes in place; with verify,
        each destination read back from the card: its size and the CRC-32 of the bytes the item covers), its result
        file written as it goes and its end line on the stdout channel."""
        job, result = self.path(words[2]), self.path(words[3])
        assert job is not None and result is not None
        lines = job.read_text().splitlines()
        verify = lines[1] == "verify\t1"
        items = [x.split("\t") for x in lines[2:]]
        rows, ok = ["linkcp/1"], 0
        for i, (op, src_name, dst_name) in enumerate(items):
            self.jobs.append([op, src_name, dst_name])
            src, dst = self.path(src_name), self.path(dst_name)
            status = self.copier_status.get(dst_name, "ok")
            if src is None or dst is None or not src.is_file():
                status = "open-src:0x80010002"
            elif op == "patch" and not dst.is_file():
                status = "open-dst:0x80010002"
            data = src.read_bytes() if status == "ok" and src is not None else b""
            if status == "ok" and dst is not None:
                if any(dst_name.endswith(c) for c in self.cut):
                    data = data[: len(data) // 2]
                if any(dst_name.endswith(f) for f in self.flip) and data:
                    data = bytes([data[0] ^ 1]) + data[1:]
                if op == "copy":
                    dst.write_bytes(data)
                else:
                    with dst.open("r+b") as f:
                        f.write(data)
            size, crc = -1, "-"
            if verify and status == "ok" and dst is not None:
                card = dst.read_bytes()
                size, covered = len(card), card if op == "copy" else card[: len(data)]
                crc = f"{zlib.crc32(covered):08x}"
            ok += status == "ok"
            rows.append(f"item\t{i}\t{status}\t{len(data)}\t{size}\t{crc}\t1000\t500")
        rows.append(f"done\t{len(items)}\t{ok}")
        result.write_text("\n".join(rows) + "\n")
        out = self.clients.get(lk.STDOUT)
        if out is not None and not self.copier_mute:
            out.sendall(f"linkcp: done {ok}/{len(items)}\n".encode())

    def after_ld(self) -> None:
        if self.commands[-1][1].endswith(COPIER):
            self.copier(self.commands[-1])
            return
        if self.on_ld is not None:
            self.on_ld()
        if time.monotonic() < self.lost_until:
            return  # loaded while the program before it exits: the restart takes it away
        if self.root is not None and self.rows:
            stamp = self.commands[-1][1].split("/")[1]  # host0:/<stamp>/<prx>
            tele = self.root / stamp / "hwlink" / "telemetry.txt"
            tele.parent.mkdir(parents=True)
            if self.perf:
                (self.root / stamp / "perf.txt").write_text(self.perf)
            threading.Thread(target=self.write_rows, args=(tele,), daemon=True).start()
        out = self.clients.get(lk.STDOUT)
        if out is not None and self.output:
            out.sendall(self.output)
        if self.mods is not None and UNLOADED in self.output and not self.stay:
            self.mods.remove(("Utsusemi", 0x04A1B2C3))  # the program unloaded itself after its end line
        if self.fault:
            time.sleep(0.2)
            self.clients[lk.SHELL].sendall(self.frame(self.fault))
            self.clients[lk.SHELL].sendall(self.frame("0x00000000:0x8C820000", 0xF8))

    def write_rows(self, tele: Path) -> None:
        with tele.open("w") as f:
            for row in self.rows.splitlines(keepends=True):
                f.write(row)
                f.flush()
                time.sleep(0.02)
        if self.end_line is not None:
            gap, line = self.end_line
            time.sleep(gap)
            if self.mods is not None and lk.ENDS.get(line) == "unloaded" and not self.stay:
                self.mods.remove(("Utsusemi", 0x04A1B2C3))  # the module gone before its line reaches the Mac
            out = self.clients.get(lk.STDOUT)
            if out is not None:
                with contextlib.suppress(OSError):
                    out.sendall(line + b"\n")
        if self.exit_restart is not None:
            gap, length = self.exit_restart
            self.lost_until = time.monotonic() + gap + length
            time.sleep(gap)
            self.down = True
            time.sleep(length)
            self.down = False
            shell = self.clients.get(lk.SHELL)
            if shell is not None:  # none holds the shell: the prompt is dropped, as usbhostfs_pc drops it
                with contextlib.suppress(OSError):
                    shell.sendall(self.frame("host0:/>", lk.CWD) + self.done())

    def client(self, ch: int, timeout_s: float = 10.0) -> socket.socket:
        """The client of channel `ch` once one has connected (a test's talk waits for it: a busy Mac accepts late)."""
        deadline = time.monotonic() + timeout_s
        while ch not in self.clients:
            assert time.monotonic() < deadline, f"no client on channel {ch} within {timeout_s} s"
            time.sleep(0.01)
        return self.clients[ch]

    def close(self) -> None:
        self.stop = True
        self.thread.join()
        for s in list(self.listeners.values()) + list(self.clients.values()):
            s.close()
