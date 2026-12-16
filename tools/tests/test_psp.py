# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/psp.sh (docs/design/agents.md section 7; brief D4) against a folder standing in for the card:
deploy copies only what differs, removes only what a deploy put there (a file of the previous manifest
the build dropped, every `._*` file) and keeps everything the PSP wrote (results, crash.txt, traces)
and any file no manifest lists; a pack is hashed with its package id and header CRC zeroed, so a rebuild of the same
content rewrites only its header (ruling LR-4); verify finds a changed or missing file and a pack header of another
build or a bad CRC; status reads the stand-in's free space; logs fetches results. Nothing here writes a real card."""

from __future__ import annotations

import json
import zlib
from dataclasses import replace
from pathlib import Path

from utsusemi.common import sha256_hex
from utsusemi.gen import formats as gf
from utsusemi.psp import manifest as mf

import psp


def _build(tmp: Path) -> Path:
    b = tmp / "build"
    (b / "PSP" / "GAME" / "t1" / "media").mkdir(parents=True)
    (b / "PSP" / "GAME" / "t1" / "EBOOT.PBP").write_bytes(b"eboot-1")
    (b / "PSP" / "GAME" / "t1" / "media" / "a.mp3").write_bytes(b"media-a")
    (b / "PSP" / "GAME" / "t2").mkdir(parents=True)
    (b / "PSP" / "GAME" / "t2" / "EBOOT.PBP").write_bytes(b"eboot-2")
    return b


def _card(tmp: Path) -> Path:
    c = tmp / "card"
    (c / "PSP" / "GAME" / "t1" / "results").mkdir(parents=True)
    (c / "PSP" / "GAME" / "t1" / "results" / "r.txt").write_text("format=subahibi-bench/1\n")
    (c / "PSP" / "GAME" / "t1" / "media").mkdir()
    (c / "PSP" / "GAME" / "t1" / "media" / "old.mp3").write_bytes(b"stale")
    (c / "PSP" / "GAME" / "t1" / "._EBOOT.PBP").write_bytes(b"apple double")
    (c / "PSP" / "GAME" / "t1" / "crash.txt").write_text("crash\n")
    (c / "PSP" / "GAME" / "t1" / "traces").mkdir()
    (c / "PSP" / "GAME" / "t1" / "traces" / "t.bin").write_bytes(b"trace")
    return c


def test_deploy_copies_only_what_differs_and_keeps_results(tmp_path: Path) -> None:
    build, card, man = _build(tmp_path), _card(tmp_path), tmp_path / "manifest.json"
    first = psp.deploy(card, build, man)
    assert sorted(first["copied"]) == ["PSP/GAME/t1/EBOOT.PBP", "PSP/GAME/t1/media/a.mp3", "PSP/GAME/t2/EBOOT.PBP"]
    assert first["removed"] == ["PSP/GAME/t1/._EBOOT.PBP"]
    t1 = card / "PSP" / "GAME" / "t1"
    for kept in ("results/r.txt", "crash.txt", "traces/t.bin", "media/old.mp3"):  # the PSP's, or no manifest's
        assert (t1 / kept).is_file(), kept
    files = json.loads(man.read_text())["files"]
    assert files["PSP/GAME/t1/EBOOT.PBP"] == psp.sha256(build / "PSP" / "GAME" / "t1" / "EBOOT.PBP")
    second = psp.deploy(card, build, man)
    assert second["copied"] == [] and second["removed"] == []


def test_deploy_removes_only_what_the_previous_manifest_put_there(tmp_path: Path) -> None:
    """The critic's case (M8): a build that drops a file removes that file and nothing the PSP wrote."""
    build, card, man = _build(tmp_path), _card(tmp_path), tmp_path / "manifest.json"
    psp.deploy(card, build, man)
    (build / "PSP" / "GAME" / "t1" / "media" / "a.mp3").unlink()
    third = psp.deploy(card, build, man)
    assert third["removed"] == ["PSP/GAME/t1/media/a.mp3"]
    t1 = card / "PSP" / "GAME" / "t1"
    for kept in ("results/r.txt", "crash.txt", "traces/t.bin", "media/old.mp3", "EBOOT.PBP"):
        assert (t1 / kept).is_file(), kept


def test_verify_finds_a_changed_and_a_missing_file(tmp_path: Path) -> None:
    build, card, man = _build(tmp_path), _card(tmp_path), tmp_path / "manifest.json"
    psp.deploy(card, build, man)
    assert psp.verify(card, man) == {"volume": str(card), "files": 3, "missing": [], "differ": []}
    (card / "PSP" / "GAME" / "t1" / "EBOOT.PBP").write_bytes(b"corrupt")
    (card / "PSP" / "GAME" / "t2" / "EBOOT.PBP").unlink()
    found = psp.verify(card, man)
    assert found["differ"] == ["PSP/GAME/t1/EBOOT.PBP"] and found["missing"] == ["PSP/GAME/t2/EBOOT.PBP"]
    assert psp.main(["verify", "--volume", str(card), "--manifest", str(man), "--json"]) == 1


def test_status_and_logs_on_a_stand_in(tmp_path: Path) -> None:
    card = _card(tmp_path)
    doc = psp.status(psp.find_volume(str(card)))
    assert doc["mode"] == "usb" and doc["volume"] == str(card) and doc["free_bytes"] > 0
    assert psp.find_volume(str(tmp_path / "nothing")) is None
    got = psp.logs(card, tmp_path / "out")
    assert got["fetched"] == ["t1/results", "t1/crash.txt", "t1/traces"]
    assert (tmp_path / "out" / "t1" / "results" / "r.txt").is_file()
    assert (tmp_path / "out" / "t1" / "traces" / "t.bin").is_file()


def test_the_check3_folder_keeps_its_pack_file_and_fetches_only_its_results(tmp_path: Path) -> None:
    """The Check 3 program's card folder (engine/hwtest, staged by `make` beside the bench's): the test file it
    writes beside its EBOOT once (c3pack.bin, 1 GiB on the card) survives every deploy and is never fetched; its
    results are."""
    build, card, man = _build(tmp_path), _card(tmp_path), tmp_path / "manifest.json"
    c3 = build / "PSP" / "GAME" / "utsusemi_check3"
    c3.mkdir()
    (c3 / "EBOOT.PBP").write_bytes(b"check3")
    (c3 / "bgm_a.mp3").write_bytes(b"media")
    first = psp.deploy(card, build, man)
    assert "PSP/GAME/utsusemi_check3/EBOOT.PBP" in first["copied"]
    on_card = card / "PSP" / "GAME" / "utsusemi_check3"
    (on_card / "c3pack.bin").write_bytes(b"sectors")  # what the program writes
    (on_card / "results").mkdir()
    (on_card / "results" / "check3_20261204_120000.txt").write_text("c3.done=1\n")
    (c3 / "bgm_a.mp3").unlink()  # a rebuild that drops a file
    second = psp.deploy(card, build, man)
    assert second["removed"] == ["PSP/GAME/utsusemi_check3/bgm_a.mp3"]
    assert (on_card / "c3pack.bin").is_file()
    got = psp.logs(card, tmp_path / "out")
    assert "utsusemi_check3/results" in got["fetched"]
    assert not (tmp_path / "out" / "utsusemi_check3" / "c3pack.bin").exists()


def _pack(package_id: bytes, body: bytes) -> bytes:
    """A pack file of one build: its header stamped with the id and the header CRC, the body after it."""
    h = gf.PackHeader(
        class_=gf.CLASSES["voice"],
        part=0,
        asset_first=0,
        asset_count=0,
        index_offset=psp.HEADER,
        data_offset=gf.META_SECTOR,
        package_id=package_id,
        index_crc32=0,
        header_crc32=0,
    )
    h = replace(h, header_crc32=zlib.crc32(h.pack()))
    return h.pack() + body


def test_a_rebuilt_pack_of_the_same_content_gets_its_header_rewritten_not_copied(tmp_path: Path) -> None:
    # ruling LR-4: the manifest's hash leaves the id out; a rebuild (another id) of one pack rewrites its header only
    build, card, man = _build(tmp_path), _card(tmp_path), tmp_path / "manifest.json"
    name = "PSP/GAME/t1/voice00.usp"
    (build / name).write_bytes(_pack(b"\x01" * 16, b"voices" * 1000))
    psp.deploy(card, build, man)
    assert json.loads(man.read_text())["files"][name] == sha256_hex(mf.zeroed((build / name).read_bytes()))
    (build / name).write_bytes(_pack(b"\x02" * 16, b"voices" * 1000))
    again = psp.deploy(card, build, man)
    assert again["copied"] == [] and again["restamped"] == [name]
    assert (card / name).read_bytes() == (build / name).read_bytes()
    assert psp.verify(card, man)["differ"] == []
    (build / name).write_bytes(_pack(b"\x03" * 16, b"voiced" * 1000))  # new content: copied whole
    assert psp.deploy(card, build, man)["copied"] == [name]


def test_verify_finds_a_pack_of_another_build_a_bad_header_crc_and_a_changed_byte(tmp_path: Path) -> None:
    build, card, man = _build(tmp_path), _card(tmp_path), tmp_path / "manifest.json"
    name = "PSP/GAME/t1/voice00.usp"
    data = _pack(b"\x01" * 16, b"voices" * 1000)
    (build / name).write_bytes(data)
    psp.deploy(card, build, man)
    for bad in (
        _pack(b"\x09" * 16, b"voices" * 1000),  # the same content stamped by another build
        replace(gf.PackHeader.unpack(data), header_crc32=0).pack() + data[psp.HEADER :],  # the header CRC zeroed
        data[:-1] + b"x",  # a data byte
    ):
        (card / name).write_bytes(bad)
        assert psp.verify(card, man)["differ"] == [name]
