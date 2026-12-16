# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The gate's guard of the owner's live PSPLink (ruling LR-140). Every link tool takes its default port from
UTSUSEMI_LINK_PORT (pspkit.link.BASE_PORT, else usbhostfs_pc's 10000), and the owner's Mac may run a live link on it.
The gate (tools/check.sh) points UTSUSEMI_LINK_PORT at ports this guard opened, where it records every connection;
its `link` step then fails on any: a test that reached them probed the default port instead of its own stub's, which
outside the gate is the owner's PSP. A test's stub binds its ports the same way (`bind_channels`): ports the system
gives, never one the test did not open.

    linkguard.py serve PORT_FILE RECORD GATE   bind a base port and its channels, write the base into PORT_FILE once
                                               they listen, append `<port> <peer>` to RECORD for each connection until
                                               killed or until the process GATE (the gate's shell) is gone
    linkguard.py check RECORD                  exit 1 with a line per recorded connection, 0 when there is none

The gate stops the guard when it ends (its exit trap stops everything it started); the watch of GATE also ends it
after a SIGKILL of the gate, which runs no trap, within a select tick (`TICK_S`), so no guard outlives its gate.
"""

from __future__ import annotations

import os
import select
import socket
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pspkit import link as lk

CHANNELS = (lk.SHELL, lk.STDOUT, lk.STDERR)
PORT_MAX = 65535  # the last TCP port
TICK_S = 0.2  # how often the guard looks for its stop and its gate


def bind_channels(tries: int = 50) -> tuple[int, dict[int, socket.socket]]:
    """A base port whose channels (`CHANNELS`, base + channel) listen on 127.0.0.1, the shell's port given by the
    system (port 0) and the others next to it; another base where one of those is taken or would lie past the last
    port."""
    for _ in range(tries):
        socks: dict[int, socket.socket] = {}
        try:
            first = socket.socket()
            socks[lk.SHELL] = first
            first.bind(("127.0.0.1", 0))
            base = first.getsockname()[1] - lk.SHELL
            if base + max(CHANNELS) > PORT_MAX:  # a port the system gave near the last: a channel would lie past it
                raise OSError(f"channels of base {base} past port {PORT_MAX}")
            for ch in CHANNELS:
                if ch != lk.SHELL:
                    s = socket.socket()
                    socks[ch] = s
                    s.bind(("127.0.0.1", base + ch))
            for s in socks.values():
                s.listen(4)
            return base, socks
        except OSError:
            for s in socks.values():
                s.close()
    raise OSError(f"no base port with free channels in {tries} tries")


def alive(pid: int) -> bool:
    """Whether the process `pid` still runs (a process of another user under that id: the one watched is gone)."""
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def serve(
    socks: dict[int, socket.socket], record: Path, stop: threading.Event | None = None, gate: int | None = None
) -> None:
    """Each connection to `socks` appended to `record` as `<port> <peer port>`, then closed; until `stop` is set or
    the process `gate` is gone."""
    while (stop is None or not stop.is_set()) and (gate is None or alive(gate)):
        ready, _, _ = select.select(list(socks.values()), [], [], TICK_S)
        for s in ready:
            conn, peer = s.accept()
            with record.open("a", encoding="ascii") as f:
                f.write(f"{s.getsockname()[1]} {peer[1]}\n")
            conn.close()


def check(record: Path) -> list[str]:
    """The connections `record` holds, a failure line each."""
    lines = record.read_text(encoding="ascii").splitlines() if record.is_file() else []
    return [
        f"{record}: a connection to the guarded link port {line.split()[0]} (ruling LR-140: a test probed the default "
        "link port, not its own stub's)"
        for line in lines
    ]


def main(argv: list[str]) -> int:
    if len(argv) == 4 and argv[0] == "serve" and argv[3].isdigit():
        base, socks = bind_channels()
        record = Path(argv[2])
        record.write_text("", encoding="ascii")
        tmp = Path(argv[1] + ".tmp")
        tmp.write_text(f"{base}\n", encoding="ascii")
        tmp.replace(argv[1])  # the port file appears only once every channel listens
        serve(socks, record, gate=int(argv[3]))
        return 0
    if len(argv) == 2 and argv[0] == "check":
        bad = check(Path(argv[1]))
        for line in bad:
            print(line)
        return 1 if bad else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
