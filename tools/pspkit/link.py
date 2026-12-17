# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""PSPLink from the Mac (docs/design/agents.md section 7): the facts of psplinkusb (BSD-3-Clause, tools/versions.toml
[psplinkusb]) this file is written from, then the client.

The host's server, `usbhostfs_pc [-b BASE] ROOT`, serves ROOT as the PSP's host0: and forwards PSPLink's channels to
TCP ports on 127.0.0.1: the shell at BASE (default 10000), the PSP program's stdout at BASE+2 and its stderr at BASE+3,
one client per channel (a new connection replaces the old one; output for a channel nobody holds is dropped). A shell
command is its words, each ended by a NUL, then the byte 0x01; PSPLink answers in frames, 0xFF ... 0xFE: text (first
byte below 0x80, lines ending "\\r\\n"), then 0xFF 0xFD (done) or 0xFF 0xFC (failed) with the command's value,
"0x%08X"; 0xFF 0xFB names the shell's folder (with 0xFD it is the prompt PSPLink prints once it has (re)started).
`ld PATH ARGS...` loads and starts a module (an ELF or a PRX, not a PBP) with argv PATH ARGS...; `exprint` prints the
current exception again; `meminfo` the memory partitions; `reset` restarts PSPLink, which reloads itself (and does so
when the program exits: the card's psplink.ini `resetonexit=1`; every user thread suspended where it stands, then a
reboot from the card: psplink/main.c exit_reset, psplinkReset). A program it started therefore never exits: it gives
back what it holds and unloads itself, and PSPLink's shell carries on (ruling LR-257; pspkit.ops.end_of). An
exception in the program is printed on the shell channel at once: `Exception - <cause>`, `Thread ID`, `Th Name`,
`Module ID`, `Mod Name`, `EPC`, `Cause`, `BadVAddr`, `Status`, `Address` (EPC less the module's text address), then the
registers as `name:0x%08X` four to a line;
the thread stays asleep (psplink/exception.c, debug.c).

The guard (lane LINKOPS; docs/design/agents.md section 7). `exit`/`quit` ends PSPLink for the XMB (psplink/shell.c
exit_cmd answers CMD_EXITSHELL, on which the shell thread calls psplinkExitShell, sceKernelExitVSHVSH: psplink/main.c),
`poweroff` puts the PSP in standby, `modexec`/`me` LoadExecs another program in its place and `reset KEY` reboots it
into another mode; Shell refuses them all before a byte is sent (the bare `reset` reloads PSPLink in place). A new
connection to a channel's port makes usbhostfs_pc close the client before it (usbhostfs_pc/main.c, its accept loop),
so a command must never open one another client holds; and a run is never disturbed: `hold` takes the link's lock
(LOCK in the link root, flock: a holder's death releases it), which a run (`psp.sh run`, `slice.py hw`) keeps for its
length and every other link command for its one short session, and refuses while any client holds a channel (lsof:
nothing is sent on the port to find out) or a run folder was written within LIVE_S (a program writing its channel,
whoever started it)."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import select
import signal
import socket
import struct
import subprocess
import time
import tomllib
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

ROOT = Path(__file__).resolve().parents[2]
# the base port the tools use unless told (usbhostfs_pc's -b option): UTSUSEMI_LINK_PORT, else usbhostfs_pc's default
# 10000; the owner's live link may sit on either, so the gate points it at ports of its own guard (tools/linkguard.py,
# ruling LR-140) and a test talks only to the ports its stub opened
BASE_PORT = int(os.environ.get("UTSUSEMI_LINK_PORT", "10000"))
SHELL, STDOUT, STDERR = 0, 2, 3  # the channels (usbhostfs/usbhostfs.h ASYNC_*): port BASE + channel
LINK_ROOT = Path.home() / "Projects" / "life" / "psp3000-data" / "out" / "psp" / "link"  # host0:, outside the repo
PSPLINK = ROOT / ".tools" / "psplinkusb"  # tools/build-psplink.sh's build
CARD = PSPLINK / "card" / "PSP" / "GAME" / "PSPLINK"
BEGIN, END, DONE, FAILED, CWD = 0xFF, 0xFE, 0xFD, 0xFC, 0xFB
# the commands that take PSPLink away (the module text; psplink/shellcmd.h names and synonyms), refused by Shell
LEAVES = {
    "exit": "ends PSPLink for the XMB",
    "quit": "ends PSPLink for the XMB",
    "poweroff": "puts the PSP in standby",
    "modexec": "starts another program in PSPLink's place",
    "me": "starts another program in PSPLink's place",
}
RESETS = ("reset", "r")  # with an argument: a reboot into another mode
LOCK = "link.lock"  # in the link root: the link's lock and its holder (pid, what, since, run)
# a run folder written this recently is a live run: the frame-counter build writes its telemetry at least once a second
# (engine/tests/us_test_hwlink.h HL_FLUSH_FRAMES), a followed run's output.log as it comes
LIVE_S = 10.0
LIVE_RUNS = 3  # the latest run folders looked at
STAGED = (
    "run.json",
    "pad.txt",
    "end.json",
)  # with the program (.prx): what the Mac writes into a run folder (end.json:
# how a followed run ended, written after it)
LSOF = "/usr/sbin/lsof"

# PSPLink's modules as its source loads them (bootstrap/main.c, psplink/main.c and util.c, usbhostfs/main.c): when,
# and the stack of the kernel thread each keeps running (sceKernelCreateThread's size there).
MODULES = (
    ("EBOOT.PBP", "the loader: unloaded once psplink.prx has started", 0),
    ("psplink.prx", "resident: the shell (thread PspLink)", 64 * 1024),
    ("usbhostfs.prx", "resident: host0: over USB (thread USBThread)", 64 * 1024),
    ("usbgdb.prx", "loaded by the shell's `debug` command only", 0),
    ("psplink_user.prx", "loaded only with psplink.ini pluser=1 (the card's: 0)", 0),
)


class LinkError(Exception):
    pass


def pspdev() -> Path:
    pins = tomllib.loads((ROOT / "tools" / "versions.toml").read_text(encoding="utf-8"))
    return Path(pins["pspdev"]["prefix"]).expanduser()


def tool(name: str) -> Path:
    """A tool of the pinned PSPDEV release (usbhostfs_pc, psp-addr2line, psp-nm)."""
    return pspdev() / "bin" / name


# ---- the shell --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reply:
    ok: bool  # the command ended done (0xFD), not failed
    text: str  # its text frames, "\r" dropped
    value: str  # the value of its last frame ("0x%08X")


def split_frames(buf: bytes) -> tuple[list[bytes], bytes]:
    """The complete frames in `buf` (each without its 0xFF and 0xFE) and the rest after the last."""
    out: list[bytes] = []
    while True:
        start = buf.find(bytes([BEGIN]))
        if start < 0:
            return out, b""
        end = buf.find(bytes([END]), start + 1)
        if end < 0:
            return out, buf[start:]
        out.append(buf[start + 1 : end])
        buf = buf[end + 1 :]


def encode(words: Sequence[str]) -> bytes:
    return b"".join(w.encode() + b"\0" for w in words) + b"\x01"


def leaves(words: Sequence[str]) -> str | None:
    """What `words` would do to PSPLink when it is a command that takes it away (the module text), else None."""
    if words and words[0] in LEAVES:
        return LEAVES[words[0]]
    if len(words) > 1 and words[0] in RESETS:
        return "reboots the PSP into another mode (the bare `reset` reloads PSPLink in place)"
    return None


class Shell:
    """PSPLink's shell channel (port BASE)."""

    def __init__(self, port: int = BASE_PORT, timeout: float = 3.0) -> None:
        try:
            self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        except OSError as exc:
            raise LinkError(f"no PSPLink server on port {port} (tools/psp.sh run starts usbhostfs_pc)") from exc
        self.rest = b""

    def close(self) -> None:
        self.sock.close()

    def frames(self, timeout: float) -> list[bytes]:
        """The frames that arrive within `timeout` seconds of waiting (none: nothing arrived)."""
        ready, _, _ = select.select([self.sock], [], [], timeout)
        if not ready:
            return []
        data = self.sock.recv(65536)
        if not data:
            raise LinkError("the PSPLink server closed the shell channel")
        got, self.rest = split_frames(self.rest + data)
        return got

    def command(self, words: Sequence[str], timeout: float = 10.0, until: str | None = None) -> Reply:
        """Sends a command and collects its frames to its done or failed frame, or (`until`) to the first text frame
        holding that text (`reset` ends with none); LinkError when neither comes within `timeout` seconds, or at once
        for a command that takes PSPLink away (`leaves`), which is never sent."""
        why = leaves(words)
        if why is not None:
            raise LinkError(f"`{' '.join(words)}` refused: it {why} (docs/design/agents.md section 7)")
        self.sock.sendall(encode(words))
        text: list[str] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for f in self.frames(max(0.0, deadline - time.monotonic())):
                if f and f[0] in (DONE, FAILED):
                    return Reply(f[0] == DONE, "".join(text), f[1:].decode(errors="replace"))
                if f and f[0] < 0x80:
                    text.append(f.decode(errors="replace").replace("\r", ""))
                    if until is not None and until in text[-1]:
                        return Reply(True, "".join(text), "")
        raise LinkError(f"the PSP did not answer `{words[0]}` within {timeout:g} s (PSPLink running, USB connected?)")


def meminfo(text: str) -> list[dict[str, int]]:
    """`meminfo`'s table: per partition its number, base, size, total free and largest free block (bytes)."""
    rows = []
    for line in text.splitlines():
        m = re.match(r"\s*(\d+)\s*\|\s*0x([0-9A-Fa-f]+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|", line)
        if m:
            n, base, size, total, largest = m.groups()
            rows.append(
                {
                    "partition": int(n),
                    "base": int(base, 16),
                    "size": int(size),
                    "free": int(total),
                    "largest": int(largest),
                }
            )
    return rows


def answers(port: int = BASE_PORT, timeout: float = 3.0) -> dict[str, Any] | None:
    """The PSP's memory partitions when PSPLink answers on `port`, else None (no server, no PSP on its USB)."""
    try:
        sh = Shell(port, timeout)
    except LinkError:
        return None
    try:
        reply = sh.command(["meminfo"], timeout)
    except (LinkError, OSError):
        return None
    finally:
        sh.close()
    return {"partitions": meminfo(reply.text)}


# ---- the server ---------------------------------------------------------------------------------------------------


def _state(root: Path) -> Path:
    return root / "usbhostfs.json"


def server(root: Path = LINK_ROOT) -> dict[str, Any] | None:
    """The usbhostfs_pc psp.sh started for `root` (its pid, port and log) while it runs."""
    path = _state(root)
    if not path.is_file():
        return None
    doc: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    ps = subprocess.run(["ps", "-p", str(doc["pid"]), "-o", "comm="], capture_output=True, text=True, check=False)
    return doc if ps.stdout.strip().endswith("usbhostfs_pc") else None


def server_start(root: Path = LINK_ROOT, port: int = BASE_PORT, exe: Path | None = None) -> dict[str, Any]:
    """Starts usbhostfs_pc serving `root` as host0: on `port` (detached, its output in root/usbhostfs.log) unless one
    of psp.sh's already does; waits until its shell port takes connections."""
    running = server(root)
    if running is not None:
        return running
    root.mkdir(parents=True, exist_ok=True)
    log = root / "usbhostfs.log"
    cmd = [str(exe or tool("usbhostfs_pc")), "-b", str(port), str(root)]
    with log.open("ab") as f:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=f, stderr=f, start_new_session=True)
    doc = {"pid": proc.pid, "port": port, "root": str(root), "log": str(log)}
    _state(root).write_text(json.dumps(doc), encoding="utf-8")
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return doc
        except OSError:
            if proc.poll() is not None:
                raise LinkError(f"usbhostfs_pc exited at once (see {log})") from None
            time.sleep(0.1)
    raise LinkError(f"usbhostfs_pc takes no connection on port {port} (see {log})")


def server_stop(root: Path = LINK_ROOT) -> bool:
    doc = server(root)
    _state(root).unlink(missing_ok=True)
    if doc is None:
        return False
    os.kill(int(doc["pid"]), signal.SIGTERM)
    return True


# ---- the guard ----------------------------------------------------------------------------------------------------


class BusyError(LinkError):
    """The link is in use: a run holds its lock, another client holds a channel, or a run folder is being written;
    `run` the run's folder where one is known (its holder's record, or the folder being written)."""

    def __init__(self, why: str, run: Path | None = None) -> None:
        super().__init__(why)
        self.run = run


def clients(port: int) -> list[str]:
    """The processes holding a connection to usbhostfs_pc's `port` ("pid N (command)"), as lsof reads the system's
    sockets: nothing is sent on the port. LinkError when lsof cannot answer (the guard does not guess)."""
    try:
        p = subprocess.run(
            [LSOF, "-nP", f"-iTCP@127.0.0.1:{port}", "-sTCP:ESTABLISHED", "-Fpcn"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise LinkError(f"{LSOF} does not run ({exc}): the link's guard cannot see the channels' clients") from exc
    if p.returncode not in (0, 1) or (p.returncode == 1 and p.stderr.strip()):
        raise LinkError(f"{LSOF} failed: {p.stderr.strip()}")
    out, pid, cmd = set(), "", ""
    for line in p.stdout.splitlines():
        if line.startswith("p"):
            pid = line[1:]
        elif line.startswith("c"):
            cmd = line[1:]
        elif line.startswith("n") and line.endswith(f"->127.0.0.1:{port}"):  # the client's end, not the server's
            out.add(f"pid {pid} ({cmd})")
    return sorted(out)


def live_run(root: Path, now: float) -> tuple[Path, float] | None:
    """The run folder under `root` (staged by `stage`: it holds run.json) a program wrote within LIVE_S seconds of
    `now` (a time of the same file system's clock: `hold` gives the mtime of the record it has just written), and how
    many seconds before; None when no run is live. A run that ended (run_end) is not live however fresh its last line
    (ruling LR-178: the guard refused a reset because the park line itself was 0 s old). What staging wrote (STAGED)
    is not the program's; symlinks (a run's package) are not followed."""
    for run in sorted(p.parent for p in root.glob("*/run.json"))[-LIVE_RUNS:]:
        if run_end(run) is not None:
            continue  # its program ended (unloaded, parked or exited): its last line was written as it ended
        written = (d / n for d, _, names in run.walk() for n in names)
        newest = max((_mtime(p) for p in written if not _staged(p, run)), default=0.0)
        if now - newest < LIVE_S:
            return run, max(0.0, now - newest)
    return None


def _staged(path: Path, run: Path) -> bool:
    """A file `stage` (or run's --pad) put in the run folder: its program, run.json, pad.txt."""
    return path.parent == run and (path.name in STAGED or path.suffix == ".prx")


def _mtime(path: Path) -> float:
    try:
        return path.lstat().st_mtime
    except FileNotFoundError:  # removed while looked at (the program took its dump.req)
        return 0.0


def _record(text: str) -> dict[str, Any]:
    try:
        doc = json.loads(text)
    except ValueError:
        return {"what": "another process (its record not yet written)"}
    return doc if isinstance(doc, dict) else {"what": "another process"}


def _who(doc: dict[str, Any]) -> str:
    run = f", run folder {doc['run']}" if doc.get("run") else ""
    return f"{doc.get('what', '?')} (pid {doc.get('pid', '?')}, since {doc.get('since', '?')}{run})"


def held(root: Path = LINK_ROOT) -> dict[str, Any] | None:
    """The record of the process holding the link's lock under `root`, None when it is free."""
    path = root / LOCK
    if not path.is_file():
        return None
    with path.open("r", encoding="utf-8") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return _record(path.read_text(encoding="utf-8"))
    return None


def busy(root: Path, port: int | None) -> str | None:
    """Why the link may not be used now (None: free): `hold` tried and let go at once, nothing sent to the PSP."""
    try:
        with hold(root, "a look at the link", port):
            return None
    except BusyError as exc:
        return str(exc)


def _in_use(root: Path, port: int | None, now: float) -> BusyError | None:
    if port is not None:
        for ch in (SHELL, STDOUT, STDERR):
            taken = clients(port + ch)
            if taken:
                return BusyError(
                    f"port {port + ch} (PSPLink's channel {ch}) is held by {', '.join(taken)}: usbhostfs_pc would "
                    "close that client for this one"
                )
    live = live_run(root, now)
    if live is not None:
        return BusyError(
            f"a run is live: {live[0]} was written {live[1]:.0f} s ago (a program writing its channel); wait for its "
            f"end ({LIVE_S:g} s quiet)",
            live[0],
        )
    return None


@dataclass
class Hold:
    """The link's lock as held by this process, and the record its holders' refusals name."""

    file: IO[str]
    doc: dict[str, Any]

    def note(self, **more: str) -> None:
        """Adds to the record (a run its folder, once staged)."""
        self.doc.update(more)
        self.file.seek(0)
        self.file.truncate()
        self.file.write(json.dumps(self.doc))
        self.file.flush()


@contextmanager
def hold(root: Path, what: str, port: int | None = None) -> Iterator[Hold]:
    """The link's lock under `root` for `what` until the block ends (a run's length, or a command's one session);
    BusyError at once when another process holds it, a client holds one of the channels of `port`, or a run is
    live."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / LOCK).open("a+", encoding="utf-8") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            f.seek(0)
            doc = _record(f.read())
            raise BusyError(f"the link is held by {_who(doc)}", Path(doc["run"]) if doc.get("run") else None) from None
        h = Hold(f, {"pid": os.getpid(), "what": what, "since": time.strftime("%Y-%m-%d %H:%M:%S")})
        h.note()
        refused = _in_use(root, port, (root / LOCK).stat().st_mtime)
        if refused is not None:
            raise refused
        yield h


# ---- the program --------------------------------------------------------------------------------------------------


def pbp_psp(pbp: bytes) -> bytes:
    """The PSP program (DATA.PSP) of an EBOOT.PBP: "\\0PBP", a version, then eight section offsets, the seventh's."""
    if pbp[:4] != b"\0PBP" or len(pbp) < 40:
        raise LinkError("not an EBOOT.PBP")
    offs = struct.unpack_from("<8I", pbp, 8)
    return pbp[offs[6] : offs[7]]


def load_segments(elf: bytes) -> list[tuple[int, int, int]]:
    """An ELF32's LOAD segments as (vaddr, memsz, paddr)."""
    if elf[:4] != b"\x7fELF":
        raise LinkError("not an ELF")
    (phoff,) = struct.unpack_from("<I", elf, 0x1C)
    phentsize, phnum = struct.unpack_from("<HH", elf, 0x2A)
    out = []
    for i in range(phnum):
        p_type, _, vaddr, paddr, _, memsz = struct.unpack_from("<6I", elf, phoff + i * phentsize)
        if p_type == 1:
            out.append((vaddr, memsz, paddr))
    return out


def module_name(prx: bytes) -> str | None:
    """The name a PRX's module info gives its module (PSP_MODULE_INFO: two bytes of attributes, two of version, then
    the name in 28 bytes), the info at the file offset its first LOAD segment's physical address holds (psp-prxgen's
    layout; bit 31 the kernel flag); None for an ELF without one."""
    try:
        segs = load_segments(prx)
    except (LinkError, struct.error):
        return None
    if not segs:
        return None
    off = segs[0][2] & 0x7FFFFFFF
    raw = prx[off + 4 : off + 32].split(b"\0")[0]
    return raw.decode("ascii") if raw and raw.isascii() and raw.decode("ascii").isprintable() else None


def resident(card: Path = CARD) -> list[dict[str, Any]]:
    """PSPLink's modules as built: the memory each takes once loaded (its LOAD segment), whether it is a kernel module
    (the PRX's module-info offset carries bit 31: the kernel partition, not the program's) and when it is loaded."""
    out = []
    for name, when, stack in MODULES:
        path = card / name
        if not path.is_file():
            continue
        data = path.read_bytes()
        prx = pbp_psp(data) if name.endswith(".PBP") else data
        segs = load_segments(prx)
        out.append(
            {
                "module": name,
                "bytes": sum(m for _, m, _ in segs),
                "kernel": bool(segs and segs[0][2] & 0x80000000),
                "thread_stack_bytes": stack,
                "loaded": when,
            }
        )
    return out


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class Run:
    folder: Path  # LINK_ROOT/<stamp>: host0:/<stamp>/
    prx: str  # its host0: path
    args: list[str]
    elf: Path | None  # the ELF the PRX was made from (symbols), when found
    doc: dict[str, Any] = field(default_factory=dict)


def _matching_prx(pbp: Path, psp: bytes) -> Path | None:
    """The PRX beside an EBOOT.PBP that is its program byte for byte (tools/psp.mk keeps <name>.prx and <name>.elf)."""
    return next((p for p in sorted(pbp.parent.glob("*.prx")) if p.read_bytes() == psp), None)


def _fresh(root: Path, suffix: str) -> Path:
    """A new run folder under `root`, named by the date and time it is made (to the second) and `suffix`: a name a
    run made in the same second holds waits for the next second, so each name is its own run's time."""
    while (folder := root / (time.strftime("%Y%m%d-%H%M%S") + suffix)).exists():
        time.sleep(0.05)
    folder.mkdir(parents=True, exist_ok=False)
    return folder


def stage(program: Path, root: Path = LINK_ROOT, package: str | None = None, suffix: str = "") -> Run:
    """A run folder under `root` (host0:; `_fresh`, `suffix`: a session window's `-w<name>`): the program's PRX (an
    EBOOT.PBP's own program, or a .prx), the package as its argv[1] (a PSP path given as it is; a Mac folder linked
    into the run folder and named by its host0: path) and run.json (the PRX's and the ELF's SHA-256: an exception is
    mapped only with the ELF the PRX came from)."""
    folder = _fresh(root, suffix)
    stamp = folder.name
    data = program.read_bytes()
    if program.suffix.upper() == ".PBP":
        psp = pbp_psp(data)
        prx = _matching_prx(program, psp)
        name = prx.name if prx is not None else "program.prx"
    else:
        psp, prx, name = data, program, program.name
    (folder / name).write_bytes(psp)
    elf = prx.with_suffix(".elf") if prx is not None and prx.with_suffix(".elf").is_file() else None
    args = []
    if package is not None:
        if ":" in package.split("/")[0]:
            args.append(package if package.endswith("/") else package + "/")
        else:
            (folder / "package").symlink_to(Path(package).resolve(), target_is_directory=True)
            args.append(f"host0:/{stamp}/package/")
    run = Run(folder, f"host0:/{stamp}/{name}", args, elf)
    run.doc = {
        "program": str(program),
        "prx": run.prx,
        "module": module_name(psp),
        "prx_sha256": hashlib.sha256(psp).hexdigest(),
        "args": args,
        "elf": str(elf) if elf else None,
        "elf_sha256": sha256(elf) if elf else None,
    }
    (folder / "run.json").write_text(json.dumps(run.doc, indent=1), encoding="utf-8")
    return run


def latest_run(root: Path = LINK_ROOT) -> dict[str, Any] | None:
    runs = sorted(p for p in root.glob("*/run.json") if p.is_file())
    return dict(json.loads(runs[-1].read_text(encoding="utf-8")), folder=str(runs[-1].parent)) if runs else None


# ---- an exception -------------------------------------------------------------------------------------------------


def parse_exception(text: str) -> dict[str, Any] | None:
    """PSPLink's exception print (see the module text) as fields and registers; None when the text holds none."""
    if "Exception - " not in text:
        return None
    fields: dict[str, str] = {}
    regs: dict[str, int] = {}
    for line in text[text.index("Exception - ") :].splitlines():
        m = re.match(r"\s*([A-Za-z][A-Za-z ]*?)\s+- (.*)$", line)
        if m and m.group(1) not in fields:
            fields[m.group(1)] = m.group(2).strip()
        for name, value in re.findall(r"\b([a-z][a-z0-9]):0x([0-9A-Fa-f]{8})\b", line):
            regs[name] = int(value, 16)

    def num(key: str) -> int | None:
        v = fields.get(key, "")
        return int(v, 16) if re.fullmatch(r"0x[0-9A-Fa-f]+", v) else None

    return {
        "cause": fields.get("Exception", ""),
        "thread": fields.get("Th Name", ""),
        "module": fields.get("Mod Name", ""),
        "epc": num("EPC"),
        "badvaddr": num("BadVAddr"),
        "offset": num("Address"),  # EPC less the module's text address
        "regs": regs,
    }


Runner = Callable[[Sequence[str]], str]


def _run(cmd: Sequence[str]) -> str:
    return subprocess.run(list(cmd), capture_output=True, text=True, check=True).stdout


def _rel(path: str) -> str:
    return path.removeprefix(str(ROOT) + "/")


def where(elf: Path, offset: int, run: Runner = _run) -> list[dict[str, str]]:
    """The function and file:line of a module offset, the inlined chain innermost first (psp-addr2line -f -i)."""
    lines = run([str(tool("psp-addr2line")), "-f", "-i", "-C", "-e", str(elf), f"{offset:#x}"]).splitlines()
    return [{"function": f, "at": _rel(a.split(" (")[0])} for f, a in zip(lines[::2], lines[1::2], strict=False)]


def symbols(elf: Path, run: Runner = _run) -> list[tuple[int, str]]:
    """The ELF's defined symbols by address (psp-nm -n)."""
    out = []
    for line in run([str(tool("psp-nm")), "-n", "--defined-only", str(elf)]).splitlines():
        x = line.split()
        if len(x) == 3:
            out.append((int(x[0], 16), x[2]))
    return out


def symbolize(exc: dict[str, Any], elf: Path, run: Runner = _run) -> dict[str, Any]:
    """The exception mapped to the ELF the PRX was made from (linked at 0, as PSPLink's `Address` counts): EPC and the
    return address as function and file:line, BadVAddr as a symbol and offset when it lies in the module."""
    if exc["offset"] is None or exc["epc"] is None:
        return {"error": "the exception names no module offset (the fault lies outside a loaded module)"}
    text = exc["epc"] - exc["offset"]
    size = max((v + m for v, m, _ in load_segments(elf.read_bytes())), default=0)
    out: dict[str, Any] = {"text_address": f"{text:#010x}", "epc": where(elf, exc["offset"], run)}
    ra = exc["regs"].get("ra")
    if ra is not None and text <= ra < text + size:
        out["ra"] = where(elf, ra - text - 8, run)  # the call's own line: ra is the return past its delay slot
    bad = exc["badvaddr"]
    if bad is not None and text <= bad < text + size:
        syms = [s for s in symbols(elf, run) if s[0] <= bad - text]
        out["badvaddr"] = f"{syms[-1][1]}+{bad - text - syms[-1][0]:#x}" if syms else f"module+{bad - text:#x}"
    elif bad is not None:
        out["badvaddr"] = "outside the module"
    return out


def mapped(exc: dict[str, Any], elf: str | None, elf_sha256: str | None, run: Runner = _run) -> dict[str, Any]:
    """`symbolize` with the run's ELF, refused when it is unknown or has changed since the run."""
    doc = {
        **{k: v for k, v in exc.items() if k != "regs"},
        "regs": {k: f"{v:#010x}" for k, v in exc["regs"].items()},
    }
    for k in ("epc", "badvaddr", "offset"):
        doc[k] = f"{exc[k]:#010x}" if exc[k] is not None else None
    if elf is None or not Path(elf).is_file():
        doc["symbols"] = {"error": "no ELF of the program (give --elf)"}
    elif elf_sha256 is not None and sha256(Path(elf)) != elf_sha256:
        doc["symbols"] = {"error": f"{elf} changed since the run (rebuilt): its symbols are not the program's"}
    else:
        doc["symbols"] = symbolize(exc, Path(elf), run)
    return doc


# ---- following a run ----------------------------------------------------------------------------------------------


def listening(port: int) -> bool:
    """Whether a server takes connections on `port` (psp.sh's usbhostfs_pc, one the owner started, a test's stub)."""
    s = _connect(port)
    if s is None:
        return False
    s.close()
    return True


def _connect(port: int) -> socket.socket | None:
    try:
        return socket.create_connection(("127.0.0.1", port), timeout=3.0)
    except OSError:
        return None


@dataclass
class Follow:
    """What a followed run saw: the program's output lines, an exception print, how it ended."""

    lines: int = 0
    exception: str = ""
    ended: str = ""


# The lines a link run ends with (engine/tests/psp/linkend.h: the Check 3 program's, engine/hwtest/unload.c, and the
# frame-counter build's, engine/tests/psp/perf/main.c): it gave back everything and unloaded itself (PSPLink's shell
# carries on, no reset needed), or it parked because a thread of it could still run (only `reset` frees what is left).
# --follow ends on either (rulings LR-169, LR-178, LR-257).
UNLOADED = b"check3: link run unloaded"
PARKED = b"check3: link run parked"
HWLINK_UNLOADED = b"hwlink: link run unloaded"
HWLINK_PARKED = b"hwlink: link run parked"
ENDS = {UNLOADED: "unloaded", PARKED: "parked", HWLINK_UNLOADED: "unloaded", HWLINK_PARKED: "parked"}
END_FILE = "end.json"  # how a followed run ended, written into its folder by run


def run_end(run: Path) -> str | None:
    """How the run in folder `run` ended: what --follow saw (end.json: "unloaded", "parked", "exit", "exception"),
    else its output's last line when that is an end line (a run followed by another tool); None when nothing says it
    ended."""
    end = run / END_FILE
    if end.is_file():
        doc = json.loads(end.read_text(encoding="utf-8"))
        return str(doc.get("ended")) if doc.get("ended") in ("unloaded", "parked", "exit", "exception") else None
    out = run / "output.log"
    if not out.is_file():
        return None
    with out.open("rb") as f:
        f.seek(max(0, out.stat().st_size - 256))
        lines = f.read().splitlines()
    return ENDS.get(lines[-1].strip()) if lines else None


def follow(
    sh: Shell,
    port: int,
    outs: Iterable[socket.socket | None],
    log: Path,
    seconds: float,
    echo: bool,
    ends: dict[bytes, str] | None = None,
) -> Follow:
    """Streams the program's stdout and stderr (the sockets in `outs`, opened before its start) into `log` (and the
    terminal with `echo`) and watches the shell for an exception print or PSPLink's prompt (it restarted: the program
    exited, or a reset) and the output for an end line (`ends`, by default `ENDS`: the program unloaded itself, or
    parked; our copier's, pspkit.linkcp), until one of them, `seconds` (0: no limit) or an interrupt."""
    ends = ENDS if ends is None else ends
    keep = max(len(line) for line in ends)
    socks = [s for s in outs if s is not None]
    seen = Follow()
    deadline = time.monotonic() + seconds if seconds > 0 else float("inf")
    exc_text: list[str] = []
    quiet_since = 0.0
    tail = b""  # the output's last bytes, for an end line split across reads
    with log.open("ab") as f:
        try:
            while time.monotonic() < deadline:
                ready, _, _ = select.select([sh.sock, *socks], [], [], 0.25)
                for s in ready:
                    if s is sh.sock:
                        data = s.recv(65536)
                        if not data:
                            seen.ended = "server closed"
                            return seen
                        frames, sh.rest = split_frames(sh.rest + data)
                        for fr in frames:
                            if fr and fr[0] < 0x80:
                                exc_text.append(fr.decode(errors="replace").replace("\r", ""))
                                quiet_since = time.monotonic()
                            elif fr and fr[0] == CWD and not exc_text:
                                seen.ended = "exit"  # PSPLink's prompt after its restart
                                return seen
                        continue
                    data = s.recv(65536)
                    if not data:
                        socks.remove(s)
                        continue
                    f.write(data)
                    f.flush()
                    seen.lines += data.count(b"\n")
                    if echo:
                        os.write(1, data)
                    tail = tail[-keep:] + data
                    for line, ended in ends.items():
                        if line in tail:
                            seen.ended = ended
                            return seen
                if exc_text and time.monotonic() - quiet_since > 0.5:
                    text = "".join(exc_text)
                    if "Exception - " in text:
                        seen.exception, seen.ended = text, "exception"
                        return seen
                    exc_text.clear()
            seen.ended = "timeout"
        except KeyboardInterrupt:
            seen.ended = "interrupted"
    return seen
