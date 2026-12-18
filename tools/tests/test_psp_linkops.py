# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/psp.sh over PSPLink without USB mode (docs/design/agents.md section 7, lane LINKOPS) against the stub link
(tests/linkstub.py: a folder as the card, another as the Mac's host0:): logs fetches what the PSP writes, checked by
size; deploy puts only what changed on the card through our copier (its job run by the stub; the copier itself runs
in PPSSPP in the gate, tools/linkcp/smoke.py), checked by its read-back CRC-32 and a fresh listing, restamps a pack of
the same content, finds the card's names whatever their case (FAT), and keeps a record of it on the card; shot
converts PSPLink's screen file to PNG, and during a run asks the run's own channel instead;
ps and mem read PSPLink's lists. The guard: a command that would take PSPLink away is refused before a byte is sent,
and no command talks to the link while a run holds its lock, another client holds one of its channels or a run folder
is being written. Nothing here starts usbhostfs_pc or touches a PSP; the link root is a temporary folder."""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import psp
from pspkit import link as lk
from pspkit import linkcp
from slicekit import tpix
from tests.linkstub import SCREEN_H, SCREEN_W, Stub, fat_name, pattern, screen_bmp
from tests.test_psp import _pack


@pytest.fixture
def link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Stub, Path, Path]]:
    """The stub with a card folder and a link root of its own (psp.sh's default root pointed there)."""
    card, root = tmp_path / "card", tmp_path / "link"
    (card / "PSP" / "GAME").mkdir(parents=True)
    root.mkdir()
    monkeypatch.setattr(lk, "LINK_ROOT", root)
    prx = tmp_path / "linkcp" / linkcp.PRX  # the stub runs the copier's job itself: no PRX is loaded
    prx.parent.mkdir()
    prx.write_bytes(b"\x7fELF-not-loaded-by-the-stub")
    monkeypatch.setattr(linkcp, "build", lambda out=None: prx)
    stub = Stub(root=root, card=card)
    yield stub, card, root
    stub.close()


def _main(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, Any]]:
    code = psp.main([*argv, "--json"])
    return code, json.loads(capsys.readouterr().out)


def _write(path: Path, data: bytes | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data)
    else:
        path.write_bytes(data)
    return path


# ---- the guard ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "words", [["exit"], ["quit"], ["poweroff"], ["modexec", "@vsh", "x"], ["me", "x"], ["reset", "vsh"], ["r", "game"]]
)
def test_a_command_that_takes_psplink_away_is_refused_before_it_is_sent(
    link: tuple[Stub, Path, Path], words: list[str]
) -> None:
    stub = link[0]
    sh = lk.Shell(stub.port)
    try:
        with pytest.raises(lk.LinkError, match="refused"):
            sh.command(words, timeout=1.0)
    finally:
        sh.close()
    time.sleep(0.1)
    assert stub.commands == []


def test_the_stub_link_outlives_a_client_that_resets_its_connection(link: tuple[Stub, Path, Path]) -> None:
    """A client gone with a reset (a test's socket closed with data unread) is a closed client, as usbhostfs_pc takes
    a failed read: the next client is answered (the gate's tools step of 2026-12-11 lost its stub this way)."""
    import struct

    stub = link[0]
    rude = socket.create_connection(("127.0.0.1", stub.port), timeout=2)
    rude.sendall(lk.encode(["meminfo"]))
    time.sleep(0.2)  # the stub's answer sits unread: the close below sends a reset
    rude.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    rude.close()
    time.sleep(0.2)
    assert lk.answers(stub.port, 2.0) is not None


def test_a_card_mounted_on_the_mac_reaches_no_link_test(
    link: tuple[Stub, Path, Path], capsys: pytest.CaptureFixture[str], no_mounted_card: Path
) -> None:
    """The link tests see no card the Mac mounts (conftest `no_mounted_card`): with a card in the folder they look in,
    `status` reports USB mode and asks the link nothing (the card a PSP mounted made the held-lock test below see no
    lock, record 419's gate runs); the folder they look in is their own and empty (a seed: the Mac's /Volumes)."""
    stub, _, root = link
    assert no_mounted_card == psp.VOLUMES and not any(no_mounted_card.iterdir())
    (no_mounted_card / "CARD" / "PSP").mkdir(parents=True)
    with lk.hold(root, "slice.py hw"):
        code, doc = _main(["status", "--port", str(stub.port)], capsys)
    assert code == 0 and doc["mode"] == "usb" and doc["link"]["busy"] is None


def test_a_held_lock_refuses_every_link_command_and_names_its_holder(
    link: tuple[Stub, Path, Path], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    stub, _, root = link
    with lk.hold(root, "slice.py hw"):
        for argv in (["ps"], ["mem"], ["logs", "--out", str(tmp_path / "o")], ["deploy"], ["reset"], ["exception"]):
            code, doc = _main([*argv, "--port", str(stub.port)], capsys)
            assert code == 1 and "slice.py hw" in doc["error"], argv
        code, doc = _main(["shot", "--out", str(tmp_path / "s.png"), "--port", str(stub.port)], capsys)
        assert code == 1 and "slice.py hw" in doc["error"]
        code, doc = _main(["status", "--port", str(stub.port)], capsys)  # says who holds it, asks the PSP nothing
        assert code == 0 and "slice.py hw" in doc["link"]["busy"] and doc["link"]["psp"] is None
    assert stub.commands == []
    assert lk.held(root) is None
    assert _main(["mem", "--port", str(stub.port)], capsys)[0] == 0  # released


def test_another_client_on_a_channel_refuses_the_link(
    link: tuple[Stub, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """usbhostfs_pc gives a channel to its newest client and closes the one before: a command now would cut off the
    client that holds it (a follower, an open pspsh)."""
    stub = link[0]
    with socket.create_connection(("127.0.0.1", stub.port + lk.STDOUT), timeout=2):
        for _ in range(40):
            if lk.STDOUT in stub.clients:
                break
            time.sleep(0.05)
        code, doc = _main(["ps", "--port", str(stub.port)], capsys)
        assert code == 1 and f"pid {os.getpid()}" in doc["error"] and str(stub.port + lk.STDOUT) in doc["error"]
    assert stub.commands == []


def test_a_run_folder_written_seconds_ago_is_a_live_run(
    link: tuple[Stub, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    stub, _, root = link
    run = root / "20261209-010203"
    _write(run / "run.json", "{}")  # what the Mac staged is not the program writing
    _write(run / "t.prx", b"prx")
    assert _main(["ps", "--port", str(stub.port)], capsys)[0] == 0
    tele = _write(run / "hwlink" / "telemetry.txt", "utsusemi-hwlink/2\n")
    code, doc = _main(["ps", "--port", str(stub.port)], capsys)
    assert code == 1 and "20261209-010203" in doc["error"] and "live" in doc["error"]
    old = tele.stat().st_mtime - 2 * lk.LIVE_S
    os.utime(tele, (old, old))
    assert _main(["ps", "--port", str(stub.port)], capsys)[0] == 0


def test_run_and_slice_hw_hold_the_lock_while_they_run(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stub, _, root = link
    seen: list[Any] = []

    def look() -> None:
        try:
            seen.append((lk.held(root) or {}).get("what"))
        except Exception as exc:  # noqa: BLE001 - recorded for the assertion, the stub's thread must live on
            seen.append(repr(exc))

    stub.on_ld = look
    prx = _write(tmp_path / "b" / "t.prx", b"\x7fELF-not-loaded-by-the-stub")
    doc = psp.run(prx, psp.Start(follow=True, seconds=0.5), port=stub.port, root=root)
    assert doc["started"] and seen == ["psp.sh run --follow"]
    assert lk.held(root) is None


# ---- logs ---------------------------------------------------------------------------------------------------------


def _played(card: Path) -> None:
    """What the PSP wrote on the card after runs, beside what a deploy put there."""
    t1 = card / "PSP" / "GAME" / "t1"
    _write(t1 / "EBOOT.PBP", b"eboot")
    _write(t1 / "results" / "r.txt", "format=subahibi-bench/1\n")
    _write(t1 / "results" / "deep" / "s.txt", "x=1\n")
    _write(t1 / "perf.txt", "frames=2\n" * 40)
    _write(t1 / "diag.txt", "log 1 main save: load refused US_E_SAVE_REVISION 0x00000000\n")  # the error lines
    _write(t1 / "hwlink" / "telemetry.txt", "utsusemi-hwlink/2\n")
    _write(card / "PSP" / "GAME" / "t2" / "crash.txt", "crash\n")
    _write(card / "PSP" / "GAME" / "t2" / "c3pack.bin", b"sectors")


def test_logs_fetch_what_the_psp_wrote_over_the_link_checked_by_size(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stub, card, root = link
    _played(card)
    out = tmp_path / "out"
    code, doc = _main(["logs", "--port", str(stub.port), "--out", str(out)], capsys)
    assert code == 0 and doc["mode"] == "psplink" and doc["short"] == []
    want = [
        "t1/diag.txt",
        "t1/hwlink/telemetry.txt",
        "t1/perf.txt",
        "t1/results/deep/s.txt",
        "t1/results/r.txt",
        "t2/crash.txt",
    ]
    assert doc["fetched"] == want
    for rel in want:
        assert (out / rel).read_bytes() == (card / "PSP" / "GAME" / rel).read_bytes(), rel
    assert not (out / "t1" / "EBOOT.PBP").exists() and not (out / "t2" / "c3pack.bin").exists()
    assert doc["bytes"] == sum((out / r).stat().st_size for r in want) and doc["mib_per_s"] > 0
    copies = [c for c in stub.commands if c[0] == "cp"]
    assert copies and all(c[1].startswith("ms0:/") and c[2].startswith("host0:/") for c in copies)
    assert sorted(p.name for p in root.iterdir()) == [lk.LOCK]  # the link folder it made is gone
    stub.cut.add("/t1/perf.txt")  # the seed: cp's read loop stopped at a read error
    code, doc = _main(["logs", "--port", str(stub.port), "--out", str(out)], capsys)
    assert code == 1 and [s["file"] for s in doc["short"]] == ["t1/perf.txt"]


# ---- deploy -------------------------------------------------------------------------------------------------------


def _build(tmp: Path) -> Path:
    b = tmp / "build"
    _write(b / "PSP" / "GAME" / "t1" / "EBOOT.PBP", b"eboot-1")
    _write(b / "PSP" / "GAME" / "t1" / "media" / "a.mp3", b"media-a" * 100)
    _write(b / "PSP" / "GAME" / "t1" / "voice00.usp", _pack(b"\x01" * 16, b"voices" * 1000))
    return b


def _deploy(stub: Stub, build: Path, man: Path, capsys: pytest.CaptureFixture[str], *more: str) -> tuple[int, Any]:
    argv = ["deploy", "--port", str(stub.port), "--build", str(build), "--manifest", str(man), *more]
    return _main(argv, capsys)


def _copied_by_cp(stub: Stub) -> list[str]:
    """The build files PSPLink's own cp wrote to the card (host0: to ms0:)."""
    return [c[2] for c in stub.commands if c[0] == "cp" and c[1].startswith("host0:/") and c[2].startswith("ms0:/")]


def test_deploy_over_the_link_sends_what_changed_through_the_copier_and_reads_it_back(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stub, card, root = link
    _played(card)
    t1 = card / "PSP" / "GAME" / "t1"
    _write(t1 / "._EBOOT.PBP", b"apple double")
    build, man = _build(tmp_path), tmp_path / "manifest.json"
    code, doc = _deploy(stub, build, man, capsys)
    names = ["PSP/GAME/t1/EBOOT.PBP", "PSP/GAME/t1/media/a.mp3", "PSP/GAME/t1/voice00.usp"]
    assert code == 0 and doc["copied"] == names and doc["verified"] == "crc32" and doc["recorded"]
    assert doc["removed"] == ["PSP/GAME/t1/._EBOOT.PBP"] and doc["short"] == [] and doc["differ"] == []
    assert doc["failed"] == [] and doc["restamped"] == []
    files = [j for j in stub.jobs if not j[2].endswith(psp.RECORD)]
    assert [j[0] for j in files] == ["copy"] * 3 and [j[2] for j in files] == [f"ms0:/{n}" for n in names]
    assert all(j[1].startswith("host0:/") and j[1].endswith(n) for j, n in zip(files, names, strict=True))
    assert [j[2] for j in stub.jobs[3:]] == [f"ms0:/PSP/GAME/t1/{psp.RECORD}"]  # the record, by the copier too
    assert _copied_by_cp(stub) == []  # PSPLink's cp writes no file of the build
    for n in names:
        assert (card / n).read_bytes() == (build / n).read_bytes(), n
    for kept in ("results/r.txt", "perf.txt", "hwlink/telemetry.txt"):
        assert (t1 / kept).is_file(), kept
    assert (card / "PSP" / "GAME" / "t2" / "c3pack.bin").is_file()  # no title of the build: untouched
    record = json.loads((t1 / psp.RECORD).read_text())
    assert record["files"]["PSP/GAME/t1/EBOOT.PBP"] == psp.sha256(build / names[0])
    assert doc["bytes"] == sum((build / n).stat().st_size for n in names) and doc["mib_per_s"] > 0
    assert doc["verify"]["bytes"] == doc["bytes"]
    assert sorted(p.name for p in root.iterdir()) == [lk.LOCK]
    code, doc = _deploy(stub, build, man, capsys)
    assert code == 0 and doc["copied"] == [] and doc["removed"] == []
    (build / names[0]).write_bytes(b"eboot-2")  # a rebuild of one file
    (t1 / "media" / "a.mp3").write_bytes(b"short")  # and the card changed behind the record
    (build / "PSP" / "GAME" / "t1" / "gone.txt").write_text("x")
    code, doc = _deploy(stub, build, man, capsys)
    assert code == 0 and doc["copied"] == [names[0], "PSP/GAME/t1/gone.txt", names[1]]
    (build / "PSP" / "GAME" / "t1" / "gone.txt").unlink()  # a build that drops a file: removed from the card
    code, doc = _deploy(stub, build, man, capsys)
    assert code == 0 and doc["copied"] == [] and doc["removed"] == ["PSP/GAME/t1/gone.txt"]
    assert not (t1 / "gone.txt").exists() and (t1 / "perf.txt").is_file()
    shipped = build / "PSP" / "GAME" / "t1" / "results" / "ship.txt"  # a build file under what the PSP writes
    _write(shipped, "x")
    assert _deploy(stub, build, man, capsys)[1]["copied"] == ["PSP/GAME/t1/results/ship.txt"]
    shipped.unlink()
    code, doc = _deploy(stub, build, man, capsys)
    assert code == 0 and doc["removed"] == [] and (t1 / "results" / "ship.txt").is_file()  # never removed


def _as_the_psp_lists_macs(card: Path) -> None:
    """The card as the PSP lists what macOS wrote in USB mode: each lowercase 8.3 name upper case (`fat_name`)."""
    for p in sorted(card.rglob("*"), key=lambda x: -len(x.parts)):
        if p.name != fat_name(p.name):
            p.rename(p.with_name(fat_name(p.name)))


def test_a_pack_macos_wrote_is_the_builds_whatever_the_case_the_psp_lists(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """LR-186's "card_bytes null" (record 406's deploy, 2026-12-10 13:22): USB mode had written se00.usp, the PSP
    lists it SE00.USP; the build's name looked up among the card's case for case found nothing, so the pack was sent
    again (FAT wrote it over SE00.USP, keeping that name) and the fresh listing still had no se00.usp."""
    stub, card, _ = link
    build, man = tmp_path / "build", tmp_path / "manifest.json"
    _write(build / "PSP" / "GAME" / "t1" / "EBOOT.PBP", b"eboot-1")
    _write(build / "PSP" / "GAME" / "t1" / "se00.usp", _pack(b"\x01" * 16, b"sound" * 1000))
    psp.deploy(card, build, man)  # USB mode: macOS writes the card, and the record
    _as_the_psp_lists_macs(card)
    assert (card / "PSP" / "GAME" / "T1" / "SE00.USP").is_file()
    code, doc = _deploy(stub, build, man, capsys)
    assert code == 0 and doc["short"] == [] and doc["copied"] == [] and doc["restamped"] == []
    assert stub.jobs == [["copy", stub.jobs[0][1], f"ms0:/PSP/GAME/t1/{psp.RECORD}"]]  # only the record


def test_a_folder_macos_made_is_the_builds_folder_whatever_its_case(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stub, card, _ = link
    build, man = _build(tmp_path), tmp_path / "manifest.json"
    psp.deploy(card, build, man)
    _as_the_psp_lists_macs(card)
    assert (card / "PSP" / "GAME" / "T1" / "MEDIA" / "A.MP3").is_file()
    (build / "PSP" / "GAME" / "t1" / "media" / "b.mp3").write_bytes(b"media-b")  # a new file in that folder
    code, doc = _deploy(stub, build, man, capsys)
    assert code == 0 and doc["copied"] == ["PSP/GAME/t1/media/b.mp3"] and doc["short"] == []
    assert not [c for c in stub.commands if c[0] == "mkdir"]  # the folder is there, by another case
    assert (card / "PSP" / "GAME" / "T1" / "MEDIA" / "b.mp3").read_bytes() == b"media-b"


def test_deploy_over_the_link_finds_a_copy_cut_short_or_changed(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The copier's read-back against the build: a copy the card holds short (seeded behind the copier's status) is
    short by the listing and differs by its size and CRC; a changed byte differs by its CRC."""
    stub, card, _ = link
    build, man = _build(tmp_path), tmp_path / "manifest.json"
    stub.cut.add("ms0:/PSP/GAME/t1/media/a.mp3")  # the seeds: a short copy, a changed byte
    stub.flip.add("ms0:/PSP/GAME/t1/EBOOT.PBP")
    code, doc = _deploy(stub, build, man, capsys)
    assert code == 1 and [s["file"] for s in doc["short"]] == ["PSP/GAME/t1/media/a.mp3"]
    assert doc["differ"] == ["PSP/GAME/t1/EBOOT.PBP", "PSP/GAME/t1/media/a.mp3"] and not doc["recorded"]
    assert not (card / "PSP" / "GAME" / "t1" / psp.RECORD).exists()  # no record of a failed deploy
    stub.cut.clear()
    code, doc = _deploy(stub, build, man, capsys, "--size-only")  # no read-back: the changed byte goes unseen
    assert code == 0 and doc["verified"] == "size" and doc["verify"] is None
    assert "PSP/GAME/t1/EBOOT.PBP" in doc["copied"] and "PSP/GAME/t1/media/a.mp3" in doc["copied"]
    assert all(j[0] == "copy" for j in stub.jobs)


def test_deploy_over_the_link_reports_what_the_copier_could_not_do(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    stub, card, _ = link
    build, man = _build(tmp_path), tmp_path / "manifest.json"
    stub.copier_status["ms0:/PSP/GAME/t1/media/a.mp3"] = "write:0x80010024"  # the seed: the card refused a write
    code, doc = _deploy(stub, build, man, capsys)
    assert code == 1 and doc["failed"] == [{"file": "PSP/GAME/t1/media/a.mp3", "status": "write:0x80010024"}]
    assert not (card / "PSP" / "GAME" / "t1" / psp.RECORD).exists()
    stub.copier_status.clear()
    stub.copier_mute = True  # the seed: the copier never says it is done
    monkeypatch.setattr(linkcp, "WAIT_S", 0.5)
    monkeypatch.setattr(linkcp, "FLOOR", 1 << 40)
    code, doc = _main(["deploy", "--port", str(stub.port), "--build", str(build), "--manifest", str(man)], capsys)
    assert code == 1 and "ended 'timeout'" in doc["error"]


def test_full_reads_no_record_so_a_copy_made_beside_the_deploys_is_replaced(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The record is the truth only while every writer keeps it: a file copied to the card by hand in USB mode (the
    r43 set of 2026-12-10, deploy-r43usb.sh's cp) leaves the record of the deploy before; `--full` reads none."""
    stub, card, _ = link
    build, man = _build(tmp_path), tmp_path / "manifest.json"
    assert _deploy(stub, build, man, capsys)[0] == 0
    name = "PSP/GAME/t1/media/a.mp3"
    (card / name).write_bytes(b"MEDIA-A" * 100)  # the seed: same size, other bytes, the record untouched
    code, doc = _deploy(stub, build, man, capsys)
    assert code == 0 and doc["copied"] == []  # the record vouches for it: not looked at
    code, doc = _deploy(stub, build, man, capsys, "--full")
    assert code == 0 and doc["copied"] == sorted(_manifest_names(build)) and doc["recorded"]
    assert (card / name).read_bytes() == (build / name).read_bytes()


def _manifest_names(build: Path) -> list[str]:
    return [str(p.relative_to(build)) for p in sorted((build / "PSP").rglob("*")) if p.is_file()]


def test_a_pack_of_the_same_content_from_another_build_gets_only_its_header_over_the_link(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A rebuild stamps every pack with its package id: a pack whose content the title's record holds at the build's
    size is restamped in place by the copier (its header's bytes, read back), not sent whole."""
    stub, card, _ = link
    build, man = _build(tmp_path), tmp_path / "manifest.json"
    name = "PSP/GAME/t1/voice00.usp"
    assert _deploy(stub, build, man, capsys)[0] == 0
    (build / name).write_bytes(_pack(b"\x02" * 16, b"voices" * 1000))
    stub.jobs.clear()
    code, doc = _deploy(stub, build, man, capsys)
    assert code == 0 and doc["copied"] == [] and doc["restamped"] == [name] and doc["differ"] == []
    assert (card / name).read_bytes() == (build / name).read_bytes()
    assert stub.jobs[0][0] == "patch" and stub.jobs[0][2] == f"ms0:/{name}"
    assert stub.jobs[0][1].endswith(f"/head/{name}") and doc["bytes"] == 0  # the build's header alone; none whole
    (build / name).write_bytes(_pack(b"\x03" * 16, b"voices" * 999 + b"VOICES"))  # new content: sent whole
    code, doc = _deploy(stub, build, man, capsys)
    assert code == 0 and doc["copied"] == [name] and doc["restamped"] == []
    assert (card / name).read_bytes() == (build / name).read_bytes()


def test_usb_deploy_keeps_the_same_record_and_reports_its_speed(tmp_path: Path) -> None:
    build, card, man = _build(tmp_path), tmp_path / "card", tmp_path / "manifest.json"
    (card / "PSP" / "GAME").mkdir(parents=True)
    doc = psp.deploy(card, build, man)
    record = json.loads((card / "PSP" / "GAME" / "t1" / psp.RECORD).read_text())
    assert sorted(record["files"]) == sorted(doc["copied"]) and record["packs"]
    assert doc["bytes"] > 0 and doc["mib_per_s"] > 0


# ---- shot, ps, mem ------------------------------------------------------------------------------------------------


def test_shot_converts_psplinks_screen_file_to_png(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stub, _, root = link
    out = tmp_path / "shot.png"
    code, doc = _main(["shot", "--port", str(stub.port), "--out", str(out)], capsys)
    assert code == 0 and doc["via"] == "scrshot" and doc["pixel_format"] == 3
    px = tpix.read_png(out)
    assert px.shape == (SCREEN_H, SCREEN_W, 4)
    corners = [px[0, 0, :3], px[0, -1, :3], px[-1, 0, :3], px[-1, -1, :3]]
    want = [pattern(0, 0), pattern(SCREEN_W - 1, 0), pattern(0, SCREEN_H - 1), pattern(SCREEN_W - 1, SCREEN_H - 1)]
    assert [tuple(int(v) for v in c) for c in corners] == want
    assert [c[0] for c in stub.commands] == ["scrshot"]
    assert sorted(p.name for p in root.iterdir()) == [lk.LOCK]


def test_shot_during_a_run_asks_the_runs_channel_and_sends_the_link_nothing(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stub, _, root = link
    run = root / "20261209-010203"
    _write(run / "run.json", "{}")
    (run / "hwlink").mkdir()

    def channel() -> None:  # the frame-counter build: looks for dump.req once a second, removes it, writes the dump
        for _ in range(100):
            if (run / "dump.req").exists():
                (run / "dump.req").unlink()
                (run / "hwlink" / "dump_120.bmp").write_bytes(screen_bmp(pattern))
                return
            time.sleep(0.05)

    out = tmp_path / "shot.png"
    with lk.hold(root, "slice.py hw") as h:
        h.note(run=str(run))
        code, doc = _main(["shot", "--port", str(stub.port), "--out", str(out)], capsys)  # not asked for
        assert code == 1 and "--during-run" in doc["error"] and not (run / "dump.req").exists()
        threading.Thread(target=channel, daemon=True).start()
        code, doc = _main(["shot", "--port", str(stub.port), "--out", str(out), "--during-run"], capsys)
    assert code == 0 and doc["via"] == "dump.req" and doc["dump"].endswith("dump_120.bmp")
    assert tuple(int(v) for v in tpix.read_png(out)[0, 0, :3]) == pattern(0, 0)
    assert stub.commands == []


def test_ps_and_mem_read_psplinks_lists(link: tuple[Stub, Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    stub = link[0]
    code, doc = _main(["ps", "--port", str(stub.port)], capsys)
    assert code == 0
    main = doc["threads"][0]
    assert main["uid"] == "0x04A1C001" and main["name"] == "user_main" and main["status"] == "RUNNING"
    assert main["stack_size"] == 0x80000 and main["stack_free"] == 491520 and main["current_priority"] == 32
    assert main["run_clocks"] == 123456 and main["cwd"] == "host0:/20261209-010203/"
    assert doc["threads"][1]["status"] == "WAITING" and doc["threads"][1]["wait_type"] == 3
    ours = doc["modules"][1]
    assert ours["name"] == "Utsusemi" and ours["text_addr"] == "0x08804000" and ours["bss_size"] == 0x200000
    assert [c[:2] for c in stub.commands] == [["thlist", "v"], ["modlist", "v"]]
    code, doc = _main(["mem", "--port", str(stub.port)], capsys)
    assert code == 0 and doc["partitions"][0]["free"] == 24117248
    assert doc["power"]["cpu_mhz"] == 333 and doc["power"]["charge_percent"] == 87
    assert doc["power"]["external_power"] is True and doc["power"]["battery_temp_c"] == 30


def test_the_stream_of_the_programs_output_is_logs_stream(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stub = link[0]

    def talk() -> None:
        stub.client(lk.STDOUT).sendall(b"one\n")

    threading.Thread(target=talk, daemon=True).start()
    argv = ["logs", "--stream", "--port", str(stub.port), "--out", str(tmp_path / "o"), "--seconds", "1"]
    code, doc = _main(argv, capsys)
    assert code == 0 and doc["stdout_bytes"] == 4


def test_a_dry_run_of_a_deploy_over_the_link_says_what_it_would_do_and_writes_nothing(
    link: tuple[Stub, Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stub, card, root = link
    t1 = _write(card / "PSP" / "GAME" / "t1" / "._EBOOT.PBP", b"apple double").parent
    build, man = _build(tmp_path), tmp_path / "manifest.json"
    code, doc = _deploy(stub, build, man, capsys, "--dry-run")
    names = ["PSP/GAME/t1/EBOOT.PBP", "PSP/GAME/t1/media/a.mp3", "PSP/GAME/t1/voice00.usp"]
    assert code == 0 and doc["dry_run"] and doc["copy"] == names and doc["remove"] == ["PSP/GAME/t1/._EBOOT.PBP"]
    assert doc["restamp"] == []
    assert doc["copy_bytes"] == sum((build / n).stat().st_size for n in names)
    assert sorted(p.name for p in t1.iterdir()) == ["._EBOOT.PBP"] and not man.exists()
    assert {c[0] for c in stub.commands} == {"ls"}
    assert sorted(p.name for p in root.iterdir()) == [lk.LOCK]
