# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/linkguard.py (ruling LR-140): the guard records every connection to the ports it opened and its check fails on
one; the channels a stub binds are ports the system gave."""

from __future__ import annotations

import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import linkguard as lg
from pspkit import link as lk


def test_a_base_whose_channels_would_pass_the_last_port_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """The system may give the shell's port so near the last port (65535) that a channel above it would lie past it:
    that base is one whose channels are not free, and another is tried (seeded: the first port the system gives is
    the last one; a gate's tools step once failed there with an OverflowError)."""
    real = socket.socket
    given = []

    class Last(real):  # type: ignore[misc,valid-type]
        def getsockname(self) -> tuple[str, int]:
            got: tuple[str, int] = super().getsockname()
            given.append(got[1])
            return ("127.0.0.1", lg.PORT_MAX) if len(given) == 1 else got

    monkeypatch.setattr(socket, "socket", Last)  # the module linkguard binds with
    base, socks = lg.bind_channels()
    for s in socks.values():
        s.close()
    assert len(given) >= 2 and base + max(lg.CHANNELS) <= lg.PORT_MAX


def test_the_guard_records_each_connection_and_its_check_fails_on_one(tmp_path: Path) -> None:
    base, socks = lg.bind_channels()
    record = tmp_path / "link.record"
    record.write_text("", encoding="ascii")
    assert lg.check(record) == [] and lg.main(["check", str(record)]) == 0
    stop = threading.Event()
    t = threading.Thread(target=lg.serve, args=(socks, record, stop), daemon=True)
    t.start()
    for ch in (lk.SHELL, lk.STDERR):  # the seed: what a test probing the guarded default port does
        with socket.create_connection(("127.0.0.1", base + ch), timeout=2):
            pass
    for _ in range(50):
        if len(record.read_text(encoding="ascii").splitlines()) == 2:
            break
        stop.wait(0.05)
    stop.set()
    t.join(2)
    for s in socks.values():
        s.close()
    got = lg.check(record)
    assert [x.split("port ")[1].split()[0] for x in got] == [str(base + lk.SHELL), str(base + lk.STDERR)]
    assert lg.main(["check", str(record)]) == 1


def test_the_channels_are_ports_the_system_gave_side_by_side() -> None:
    base, socks = lg.bind_channels()
    try:
        assert {ch: s.getsockname()[1] for ch, s in socks.items()} == {ch: base + ch for ch in lg.CHANNELS}
        assert base not in (10000, 20000)  # the default and the owner's live base are never chosen by a test
    finally:
        for s in socks.values():
            s.close()


def test_the_guard_ends_once_its_gate_is_gone(tmp_path: Path) -> None:
    """The gate's SIGKILL runs no exit trap: the guard watches the gate's process and ends within a tick of its end
    (the seed: a guard that serves on after its gate, which the old guard did, fails the bound)."""
    gate = subprocess.Popen(["sleep", "60"])
    port, record = tmp_path / "link.port", tmp_path / "link.record"
    tool = Path(lg.__file__).resolve()
    guard = subprocess.Popen([sys.executable, "-I", "-B", str(tool), "serve", str(port), str(record), str(gate.pid)])
    try:
        for _ in range(200):
            if port.is_file():
                break
            time.sleep(0.05)
        assert port.is_file() and guard.poll() is None
        gate.kill()
        gate.wait()  # reaped: gone, as a gate's shell is once its parent reaps it
        t0 = time.monotonic()
        assert guard.wait(5) == 0 and time.monotonic() - t0 < 1.0
    finally:
        for p in (gate, guard):
            if p.poll() is None:
                p.kill()
