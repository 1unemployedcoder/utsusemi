# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/psp.sh's PSPLink side (pspkit.link; docs/design/agents.md section 7) against a stub link: a server on local
ports that speaks PSPLink's shell protocol as usbhostfs_pc forwards it (the shell at BASE, the program's stdout at
BASE+2, stderr at BASE+3) with no PSP behind it. run stages an EBOOT's own program and starts it with the package as
argv[1]; --follow streams its output and stops at the exception print, which is mapped to the symbols of the ELF the
program came from (the pinned psp-addr2line and psp-nm on a small ELF psp-gcc links here), and refused once that ELF
has been rebuilt; status reads the memory partitions; reset waits for PSPLink's return; a server with no PSP behind it
gives the XMB's steps. Nothing here starts usbhostfs_pc or touches a PSP."""

from __future__ import annotations

import socket
import struct
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

import psp
from pspkit import link as lk
from tests.linkstub import Stub

C_SOURCE = """\
int g_table[16];
int deep(int *p) {
    return p[3] + 1;
}
int caller(int *p) {
    return deep(p) * 2;
}
"""


@pytest.fixture
def program(tmp_path: Path) -> tuple[Path, Path]:
    """A build folder as tools/psp.mk leaves it: t.elf (linked at 0, with debug lines), t.prx and an EBOOT.PBP whose
    program is t.prx (here the ELF's bytes stand in for psp-prxgen's output)."""
    build = tmp_path / "build"
    build.mkdir()
    (build / "t.c").write_text(C_SOURCE)
    gcc = lk.tool("psp-gcc")
    subprocess.run(
        [
            str(gcc),
            "-g",
            "-O1",
            "-G0",
            "-nostdlib",
            "-nostartfiles",
            "-Wl,-e,caller",
            "-Wl,-Ttext=0",
            "-o",
            str(build / "t.elf"),
            str(build / "t.c"),
        ],
        check=True,
    )
    prx = (build / "t.elf").read_bytes()
    (build / "t.prx").write_bytes(prx)
    sfo = b"SFO-STUB"
    head = 40
    offs = [head, head + len(sfo)] + [head + len(sfo)] * 4 + [head + len(sfo), head + len(sfo) + len(prx)]
    (build / "EBOOT.PBP").write_bytes(b"\0PBP" + struct.pack("<I", 0x10000) + struct.pack("<8I", *offs) + sfo + prx)
    return build / "EBOOT.PBP", build / "t.elf"


def _addr(elf: Path, name: str) -> int:
    return next(a for a, n in lk.symbols(elf) if n == name)


def _fault(elf: Path, text: int = 0x08804000) -> str:
    """PSPLink's print of a load in `deep` from 4 bytes into g_table, called from `caller`."""
    deep, caller, table = _addr(elf, "deep"), _addr(elf, "caller"), _addr(elf, "g_table")
    return (
        "Exception - Bus error (data)\nThread ID - 0x04A1C001\nTh Name   - user_main\nModule ID - 0x04A1B2C3\n"
        f"Mod Name  - Utsusemi\nEPC       - 0x{text + deep:08X}\nCause     - 0x1000001C\n"
        f"BadVAddr  - 0x{text + table + 4:08X}\nStatus    - 0x20088613\nAddress   - 0x{deep:08X}\n"
        "zr:0x00000000 at:0x00000000 v0:0x00000001 v1:0x00000000\n"
        f"t8:0x00000000 t9:0x00000000 k0:0x00000000 k1:0x00000000\ngp:0x00000000 sp:0x09FFFF00 fp:0x00000000 "
        f"ra:0x{text + caller + 12:08X}\n"
    )


@pytest.fixture
def stub_factory() -> Iterator[list[Stub]]:
    made: list[Stub] = []
    yield made
    for s in made:
        s.close()


def test_frames_split_and_commands_encode_as_psplink_reads_them() -> None:
    frames, rest = lk.split_frames(b"\xffhello\r\n\xfe\xff\xfd0x00000000\xfe\xffpart")
    assert frames == [b"hello\r\n", b"\xfd0x00000000"] and rest == b"\xffpart"
    assert lk.encode(["ld", "host0:/r/t.prx", "ms0:/x/"]) == b"ld\0host0:/r/t.prx\0ms0:/x/\0\x01"


def test_status_reads_the_partitions_and_the_build(
    stub_factory: list[Stub], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lk, "LINK_ROOT", tmp_path)  # the link's lock and runs: never the owner's link folder
    stub = Stub()
    stub_factory.append(stub)
    doc = psp.status(None, stub.port, tmp_path)
    assert doc["mode"] == "psplink"
    assert doc["link"]["psp"]["partitions"] == [
        {"partition": 2, "base": 0x08800000, "size": 25165824, "free": 24117248, "largest": 24117248}
    ]
    assert doc["link"]["server"] is None  # not one psp.sh started
    assert psp.main(["status", "--port", str(stub.port), "--json"]) == 0


def test_a_server_without_a_psp_gives_the_xmb_steps(stub_factory: list[Stub], program: tuple[Path, Path]) -> None:
    stub = Stub(mute=True)
    stub_factory.append(stub)
    doc = psp.run(program[0], port=stub.port, root=program[0].parent.parent / "link", wait=0.5)
    assert doc["mode"] == "xmb" and "XMB" in doc["instructions"]
    assert psp._ok("run", doc) is False


def test_run_stages_the_eboots_program_and_starts_it_with_the_package(
    stub_factory: list[Stub], program: tuple[Path, Path], tmp_path: Path
) -> None:
    stub = Stub()
    stub_factory.append(stub)
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    pad = tmp_path / "fault.txt"
    pad.write_text("utsusemi-pad/1\ntitle 60 FAULT\n")
    doc = psp.run(program[0], psp.Start(str(pkg), pad), port=stub.port, root=tmp_path / "link")
    assert doc["started"] and doc["elf"] == str(program[1])
    run = Path(doc["run"])
    assert (run / "pad.txt").read_bytes() == pad.read_bytes()
    assert (run / "t.prx").read_bytes() == (program[0].parent / "t.prx").read_bytes()
    assert (run / "package").resolve() == pkg.resolve()
    assert stub.commands[-1] == ["ld", f"host0:/{run.name}/t.prx", f"host0:/{run.name}/package/"]
    doc = psp.run(program[0], psp.Start("ms0:/PSP/GAME/utsusemi"), port=stub.port, root=tmp_path / "link2")
    assert stub.commands[-1][2] == "ms0:/PSP/GAME/utsusemi/"


def test_follow_streams_the_output_and_maps_the_exception(
    stub_factory: list[Stub], program: tuple[Path, Path], tmp_path: Path
) -> None:
    eboot, elf = program
    stub = Stub(fault=_fault(elf), output=b"hwlink: session 1\nhwlink: dump 120\n")
    stub_factory.append(stub)
    doc = psp.run(eboot, psp.Start(follow=True, seconds=10), port=stub.port, root=tmp_path / "link")
    assert doc["ended"] == "exception" and doc["output_lines"] == 2
    assert (Path(doc["run"]) / "output.log").read_bytes() == stub.output
    exc = doc["exception"]
    assert exc["cause"] == "Bus error (data)" and exc["module"] == "Utsusemi"
    sym = exc["symbols"]
    assert sym["text_address"] == "0x08804000"
    assert sym["epc"][0]["function"] == "deep" and sym["epc"][0]["at"].endswith("t.c:3")
    assert sym["ra"][-1]["function"] == "caller"  # the outermost frame of the return address
    assert sym["badvaddr"] == "g_table+0x4"
    assert psp._ok("run", doc) is False  # an exception is a finding


def test_follow_ends_where_a_link_run_parks(
    stub_factory: list[Stub], program: tuple[Path, Path], tmp_path: Path
) -> None:
    """Lane HITCHGE step 3 (ruling LR-169): the Check 3 program's link run never exits (it stays parked so PSPLink keeps
    the PSP: engine/hwtest/main.c); its park line ends --follow at once, not at its time limit."""
    eboot, _ = program
    stub = Stub(output=b"check3: item 12\ncheck3: link run parked\n")  # engine/hwtest/main.c leave()
    stub_factory.append(stub)
    t0 = time.monotonic()
    doc = psp.run(eboot, psp.Start(follow=True, seconds=8), port=stub.port, root=tmp_path / "link")
    assert doc["ended"] == "parked" and doc["output_lines"] == 2, doc["ended"]
    assert time.monotonic() - t0 < 5.0


# the PSP's modules after PSPLink's start, in load order (the night's `ps`, 2026-12-10, abridged)
PSPLINK_UP = [("sceSystemMemoryManager", 0x002B8647), ("sceKernelLibrary", 0x03D83B27), ("PSPLINK", 0x0423BA71),
              ("USBHostFS", 0x0422B21D)]  # fmt: skip


def synthetic_prx(path: Path, name: str) -> Path:
    """An ELF laid out as psp-prxgen lays a PRX: its first LOAD segment's physical address the file offset of its module
    info (attributes, version, then the module's name in 28 bytes)."""
    info = 0x60
    head = (
        b"\x7fELF\x01\x01\x01"
        + bytes(9)
        + struct.pack("<HHIIIIIHHHHHH", 0xFFA0, 8, 1, 0, 52, 0, 0, 52, 32, 1, 40, 0, 0)
    )
    ph = struct.pack("<8I", 1, info, 0, info, 64, 64, 5, 16)
    body = struct.pack("<HBB", 0, 1, 1) + name.encode().ljust(28, b"\0") + bytes(32)
    path.write_bytes(head + ph + bytes(info - len(head) - len(ph)) + body)
    return path


def test_module_name_reads_a_prxs_module_info(program: tuple[Path, Path], tmp_path: Path) -> None:
    assert lk.module_name(synthetic_prx(tmp_path / "u.prx", "Utsusemi").read_bytes()) == "Utsusemi"
    assert lk.module_name(program[1].read_bytes()) is None  # an ELF with no module info
    assert lk.module_name(b"not an elf") is None


def test_follow_ends_where_a_link_run_unloads_and_its_module_is_gone(stub_factory: list[Stub], tmp_path: Path) -> None:
    """Ruling LR-178: the Check 3 program's link run gives everything back and unloads itself (engine/hwtest/unload.c);
    its end line ends --follow, PSPLink's module list confirms the module gone, and the next run needs no reset."""
    prx = synthetic_prx(tmp_path / "u.prx", "Utsusemi")
    stub = Stub(output=b"check3: item 12\ncheck3: link run unloaded\n")
    stub.mods = list(PSPLINK_UP)
    stub_factory.append(stub)
    root = tmp_path / "link"
    t0 = time.monotonic()
    doc = psp.run(prx, psp.Start(follow=True, seconds=8), port=stub.port, root=root)
    assert doc["ended"] == "unloaded" and doc["unloaded"] is True and doc["left"] == [], doc
    assert time.monotonic() - t0 < 5.0 and psp._ok("run", doc)
    assert lk.run_end(Path(doc["run"])) == "unloaded"
    with lk.hold(root, "the next command at once"):  # the end line 0 s old is no live run
        pass
    again = psp.run(prx, psp.Start(follow=True, seconds=8), port=stub.port, root=tmp_path / "link2")
    assert again["started"] and again["unloaded"] is True


def test_a_run_that_parks_or_whose_module_stays_is_a_finding(stub_factory: list[Stub], tmp_path: Path) -> None:
    prx = synthetic_prx(tmp_path / "u.prx", "Utsusemi")
    stay = Stub(output=b"check3: link run unloaded\n")
    parked = Stub(output=b"check3: link run parked\n")
    stay.mods, stay.stay, parked.mods = list(PSPLINK_UP), True, list(PSPLINK_UP)
    stub_factory += [stay, parked]
    doc = psp.run(prx, psp.Start(follow=True, seconds=8), port=stay.port, root=tmp_path / "a")
    assert doc["ended"] == "unloaded" and doc["unloaded"] is False and not psp._ok("run", doc)
    doc = psp.run(prx, psp.Start(follow=True, seconds=8), port=parked.port, root=tmp_path / "b")
    assert doc["ended"] == "parked" and doc["unloaded"] is False and not psp._ok("run", doc)
    assert lk.run_end(Path(doc["run"])) == "parked"


def test_run_reports_what_a_previous_program_left_and_refuses_its_own_still_loaded(
    stub_factory: list[Stub], tmp_path: Path
) -> None:
    """Ruling LR-178: the bench's first try found snd's modules unloadable; a link run lists the modules loaded after
    PSPLink's own, and refuses to start a second copy of a program still loaded (it parked or hung)."""
    prx = synthetic_prx(tmp_path / "u.prx", "Utsusemi")
    lib, own = Stub(), Stub()
    lib.mods = [*PSPLINK_UP, ("sceAudiocodec_Driver", 0x111)]
    own.mods = [*PSPLINK_UP, ("sceAudiocodec_Driver", 0x111), ("Utsusemi", 0x222)]
    stub_factory += [lib, own]
    doc = psp.run(prx, port=lib.port, root=tmp_path / "a")
    assert doc["started"] and doc["left"] == [{"name": "sceAudiocodec_Driver", "uid": "0x00000111"}]
    doc = psp.run(prx, port=own.port, root=tmp_path / "b")
    assert not doc["started"] and "reset" in doc["error"] and not any(c[0] == "ld" for c in own.commands)
    assert not psp._ok("run", doc)


def test_the_guard_tells_an_ended_run_from_a_live_one(tmp_path: Path) -> None:
    """Ruling LR-178: the guard refused a reset because the park line itself was 0 s old; a run whose output ends with
    an end line (or whose end --follow recorded) is over, one still writing is live."""
    run = tmp_path / "20261210-054200"
    run.mkdir()
    (run / "run.json").write_text("{}")
    (run / "output.log").write_bytes(b"check3: item 12\ncheck3: link run parked\n")
    with lk.hold(tmp_path, "a reset"):
        pass
    (run / "output.log").write_bytes(b"check3: item 12\n")
    with pytest.raises(lk.BusyError, match="a run is live"), lk.hold(tmp_path, "a reset"):
        pass
    (run / "end.json").write_text('{"ended": "exit", "unloaded": null}')
    with lk.hold(tmp_path, "a reset"):
        pass


def test_exception_is_refused_with_an_elf_rebuilt_since_the_run(
    stub_factory: list[Stub], program: tuple[Path, Path], tmp_path: Path
) -> None:
    eboot, elf = program
    stub = Stub(fault=_fault(elf))
    stub_factory.append(stub)
    root = tmp_path / "link"
    psp.run(eboot, port=stub.port, root=root)
    doc = psp.exception(None, stub.port, root)
    assert doc["exception"]["symbols"]["epc"][0]["function"] == "deep"
    elf.write_bytes(elf.read_bytes() + b"\0")  # a rebuild
    doc = psp.exception(None, stub.port, root)
    assert "changed since the run" in doc["exception"]["symbols"]["error"]
    assert psp.exception(str(elf), stub.port, root)["exception"]["symbols"]["epc"][0]["function"] == "deep"


def test_the_stub_serves_on_after_a_client_resets(stub_factory: list[Stub]) -> None:
    """A client that closes with the stub's frames unread resets its connection (psp.run closes its shell right after
    `ld`, before a fault the stub prints 0.2 s later): that client's session ends, the stub's server goes on and the
    next client's `exprint` is answered. The reset is forced (SO_LINGER 0: close sends RST), not left to timing."""
    stub = Stub()
    stub_factory.append(stub)
    sh = lk.Shell(stub.port)
    assert sh.command(["exprint"], timeout=3.0).ok  # the stub holds this client now
    sh.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    sh.close()
    deadline = time.monotonic() + 10.0
    while lk.SHELL in stub.clients and stub.thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)  # until the stub has met the reset: the client dropped, or its server thread dead
    assert stub.thread.is_alive(), "the stub's server thread died on the client's reset"
    sh = lk.Shell(stub.port)
    try:
        assert sh.command(["exprint"], timeout=3.0).ok
    finally:
        sh.close()


def test_no_exception_and_reset(stub_factory: list[Stub], tmp_path: Path) -> None:
    stub = Stub()
    stub_factory.append(stub)
    assert psp.exception(None, stub.port, tmp_path) == {"exception": None}
    assert psp.reset(stub.port, tmp_path) == {"reset": True, "back": True}
    assert ["reset"] in stub.commands


def test_live_logs_write_both_channels(stub_factory: list[Stub], tmp_path: Path) -> None:
    stub = Stub()
    stub_factory.append(stub)

    def talk() -> None:
        stub.client(lk.STDOUT).sendall(b"one\ntwo\n")
        stub.client(lk.STDERR).sendall(b"bad\n")

    threading.Thread(target=talk, daemon=True).start()
    doc = psp.live_logs(tmp_path / "out", 1.0, stub.port)
    assert doc["stdout_bytes"] == 8 and doc["stderr_bytes"] == 4
    assert (tmp_path / "out" / "stdout.log").read_bytes() == b"one\ntwo\n"


def test_the_resident_modules_of_the_build_read_from_their_headers(program: tuple[Path, Path], tmp_path: Path) -> None:
    card = tmp_path / "card"
    card.mkdir()
    (card / "psplink.prx").write_bytes(program[1].read_bytes())
    (card / "EBOOT.PBP").write_bytes(program[0].read_bytes())
    rows = {r["module"]: r for r in lk.resident(card)}
    segs = lk.load_segments(program[1].read_bytes())
    assert rows["psplink.prx"]["bytes"] == sum(m for _, m, _ in segs) > 0
    assert rows["psplink.prx"]["thread_stack_bytes"] == 64 * 1024
    assert rows["EBOOT.PBP"]["bytes"] == rows["psplink.prx"]["bytes"]  # the loader's program, read from its PBP
    assert rows["psplink.prx"]["kernel"] is False  # a user ELF: no module-info kernel bit


def test_slice_hw_runs_the_opening_through_the_link_and_compares_it_as_it_arrives(
    stub_factory: list[Stub], program: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tools/slice.py hw end to end against the stub: the build staged with its pad script, started with the package
    on the card, its telemetry (written by the stub as the PSP would, row by row) compared with the timeline, then its
    end as a link run ends (ruling LR-257): its unload's line and its module gone from PSPLink's list."""
    import json

    import slice as sl
    from slicekit import package as pkg

    root = tmp_path / "link"
    monkeypatch.setattr(lk, "LINK_ROOT", root)
    monkeypatch.setattr(pkg, "directory", lambda _p: type("D", (), {"units": {0xAA: 3}})())
    run = tmp_path / "run"
    run.mkdir()
    steps = [
        {"u": "00000000000000aa", "src": 16, "op": "BG_SET", "us": 0, "end": 0},
        {"u": "00000000000000aa", "src": 20, "op": "WAIT", "us": 0, "end": 100000},
    ]
    (run / "steps.jsonl").write_text("".join(json.dumps(x) + "\n" for x in steps))
    rows = "utsusemi-hwlink/1\nsystem 0 0\nframe 0 1 0 0 0 0 0 0 0 0 0 5 1\nop 3 0 BG_SET 0 0\nop 3 4 WAIT 0 100000\n"
    rows += "frame 1 1 16683 2 3 4 0 0 0 5 0 9 5\nend 1\n"
    holders: list[object] = []
    stub = Stub(root=root, rows=rows, on_ld=lambda: holders.append((lk.held(root) or {}).get("what")))
    stub.mods, stub.end_line = [], (0.1, lk.HWLINK_UNLOADED)
    stub_factory.append(stub)
    (tmp_path / "pkg").mkdir()
    argv = ["hw", "--package", str(tmp_path / "pkg"), "--out", str(run), "--eboot", str(program[0])]
    argv += ["--on-card", "ms0:/PSP/GAME/utsusemi", "--port", str(stub.port), "--seconds", "10", "--json"]
    assert sl.main(argv) == 0
    assert holders == ["slice.py hw"] and lk.held(root) is None  # the link's lock held for the run (lane LINKOPS)
    doc = json.loads((run / "hw.json").read_text())
    assert doc["ok"] and doc["trace"]["equal"] and doc["frames"]["session_frames"] == 2 and doc["start"] == "first boot"
    folder = Path(doc["channel"])
    assert (folder / "pad.txt").read_text().splitlines()[-2] == "op 2 QUIT"  # the timeline's two ops
    assert ["ld", f"host0:/{folder.name}/t.prx", "ms0:/PSP/GAME/utsusemi/"] in stub.commands
    assert doc["ended"] == "unloaded" and doc["unloaded"] and stub.commands[-1] == ["modlist", "v"]


def test_slice_hw_says_a_fatal_stop_at_once_and_keeps_the_end_record(
    stub_factory: list[Stub],
    program: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Lane HWRUN2: the r38 run's fatal stop at its first CHOICE was read as a pad script that gave no answer; a stop
    row is now said at once, as a divergence is, and hw.json carries perf.txt's counters and end record (why the run
    ended, its error, its last op's unit and word)."""
    import json

    import slice as sl
    from slicekit import package as pkg

    root = tmp_path / "link"
    monkeypatch.setattr(lk, "LINK_ROOT", root)
    monkeypatch.setattr(pkg, "directory", lambda _p: type("D", (), {"units": {0xAA: 3}})())
    run = tmp_path / "run"
    run.mkdir()
    steps = [
        {"u": "00000000000000aa", "src": 16, "op": "BG_SET", "us": 0, "end": 0},
        {"u": "00000000000000aa", "src": 20, "op": "CHOICE", "us": 0, "end": 100000},
    ]
    (run / "steps.jsonl").write_text("".join(json.dumps(x) + "\n" for x in steps))
    rows = "utsusemi-hwlink/1\nframe 0 1 0 0 0 0 0 0 0 0 0 5 1\nop 3 0 BG_SET 0 0\nstop US_E_VM_BAD_OP -:0\n"
    perf = "frames=2\nend=fatal\nerror=US_E_VM_BAD_OP\nunit=3\nword=0\n"
    stub = Stub(root=root, rows=rows, perf=perf)
    stub_factory.append(stub)
    (tmp_path / "pkg").mkdir()
    argv = ["hw", "--package", str(tmp_path / "pkg"), "--out", str(run), "--eboot", str(program[0])]
    argv += ["--on-card", "ms0:/PSP/GAME/utsusemi", "--port", str(stub.port), "--seconds", "10", "--json"]
    assert sl.main(argv) == 1
    assert "slice.py hw: stopped: US_E_VM_BAD_OP -:0" in capsys.readouterr().err
    doc = json.loads((run / "hw.json").read_text())
    assert not doc["ok"] and doc["frames"]["stops"] == ["US_E_VM_BAD_OP -:0"]
    assert doc["perf"]["end"] == "fatal" and doc["perf"]["error"] == "US_E_VM_BAD_OP" and doc["perf"]["unit"] == "3"


def test_two_runs_staged_in_one_second_get_their_own_folders(tmp_path: Path) -> None:
    """A run folder is named by the second it is made and its suffix (a session window's `-w<name>`): a second run of
    the same window staged in that second waits for the next one instead of failing on the taken name (the window
    batch's re-run, test_window), and each name stays its run's own time."""
    prx = tmp_path / "program.prx"
    prx.write_bytes(b"\x7fELF")
    first = lk.stage(prx, tmp_path / "link", None, "-w1")
    second = lk.stage(prx, tmp_path / "link", None, "-w1")
    assert first.folder != second.folder and first.folder.is_dir() and second.folder.is_dir()
    assert first.folder.name.endswith("-w1") and second.folder.name.endswith("-w1")
    assert first.folder.name < second.folder.name and second.prx == f"host0:/{second.folder.name}/program.prx"
