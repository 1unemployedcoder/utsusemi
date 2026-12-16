# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Inventory classification rules and the per-entry examination, on synthetic archives."""

import struct
from pathlib import Path
from typing import Any

import pytest

import synthetic
from encoders import cbg1_encode, dsc_encode, fake_vorbis_ogg
from utsusemi import cli
from utsusemi.bgi import inventory, sound
from utsusemi.bgi.arc import Archive, build_archive

KEY = synthetic.key()


@pytest.mark.parametrize(
    "name,archive,bpp,expected",
    [
        ("map999", "data09990.arc", 8, ("rule_mask", "transition_map")),
        ("test_mask", "data09995.arc", 8, ("rule_mask", "mask")),
        ("SGTest000", "pictures.arc", 32, ("ui", "system")),
        ("bg9001a", "data09910.arc", 24, ("background", "base")),
        ("bg9037a_l", "data09995.arc", 24, ("background", "large")),
        ("ev9002b2", "data09930.arc", 32, ("event_cg", "variant")),
        ("ev9001_l", "data09930.arc", 24, ("event_cg", "large")),
        ("sp9300d", "data09940.arc", 32, ("special_cg", "variant")),
        ("dayxx0101", "data09940.arc", 32, ("date_card", "")),
        ("tum99-98", "data09997.arc", 24, ("caption", "")),
        ("xy9001", "data09920.arc", 32, ("sprite", "base")),
        ("xyz9000k_l", "data09921.arc", 32, ("sprite", "large")),
        ("logo9", "data09999.arc", 32, ("screen", "")),
        ("9-9_9999_99-9", "data09999.arc", 32, ("screen", "")),
        ("swirlswirl", "data09995.arc", 32, ("effect", "")),
    ],
)
def test_classify_picture(name: str, archive: str, bpp: int, expected: tuple[str, str]) -> None:
    assert inventory.classify_picture(name, archive, bpp) == expected


@pytest.mark.parametrize(
    "name,archive,expected",
    [
        ("sevoice9", "data03199.arc", ("system_voice", "")),
        ("qx_000001", "data04099.arc", ("voice", "qx")),
        ("bgm999", "data05009.arc", ("bgm", "")),
        ("se999", "data03899.arc", ("se", "")),
        ("noise9", "data05019.arc", ("se", "")),
        ("other", "data09999.arc", ("audio_other", "")),
    ],
)
def test_classify_audio(name: str, archive: str, expected: tuple[str, str]) -> None:
    assert inventory.classify_audio(name, archive) == expected


def test_examine_entries(tmp_path: Path) -> None:
    px = bytes(range(48))  # 4 x 4 x 24 bits
    raw32 = struct.pack("<HHIII", 2, 1, 32, 0, 0) + bytes([1, 2, 3, 0, 4, 5, 6, 255])
    bw = sound.build_bw(fake_vorbis_ogg(2, 44100, 4410), frames=4410, rate=44100, channels=2, loop=1, loop_start=0)
    items = [
        ("bg9001a", cbg1_encode(px, 4, 4, 24)),
        ("SGIcon", dsc_encode(raw32)),
        ("bgm999", bw),
        ("mystery", b"\x01\x02\x03 unknown payload"),
    ]
    p = tmp_path / "data05001.arc"
    p.write_bytes(build_archive(items))
    with Archive(p) as a:
        recs = [inventory.examine(a, e, deep_audio=False, full_movie=False) for e in a.entries]
    bg, ui, bgm, bad = recs
    assert (bg["format"], bg["category"], bg["width"], bg["bpp"], bg["status"]) == ("cbg1", "background", 4, 24, "ok")
    assert (ui["layers"], ui["format"], ui["category"], ui["alpha_min"], ui["transparent_frac"]) == (
        "DSC",
        "raw-picture",
        "ui",
        0,
        0.5,
    )
    assert ui["bbox"] == [1, 0, 2, 1]
    assert (bgm["category"], bgm["loop_flag"], bgm["duration_s"], bgm["ogg_pages"]) == ("bgm", 1, 0.1, 4)
    assert bad["status"] == "error" and "unidentified payload" in str(bad["error"]) and bad["category"] == "undecoded"


def test_run_inventory_reports_failures_and_dummies(tmp_path: Path) -> None:
    game = tmp_path / "game"
    game.mkdir()
    (game / "data01001.arc").write_bytes(build_archive([("broken", b"CompressedBG___\0" + bytes(40))]))
    (game / "data98000.arc").write_bytes(bytes(4096))
    (game / "notes.txt").write_text("x")
    r = inventory.run_inventory(game, tmp_path / "out", KEY, deep_audio=False, full_movie=False, workers=2)
    assert r.totals.entries == 1 and r.totals.failures == 1
    assert r.skipped_files == ("data98000.arc",)
    doc: Any = r.doc
    assert doc["other_files"][0]["kind"] == "text"
    assert (tmp_path / "out" / "failures.csv").read_text().count("\n") == 2
    assert "broken" in (tmp_path / "out" / "summary.md").read_text()


def test_inventory_command_prints_its_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The command line end to end: the summary line, and exit status 1 when an entry failed."""
    game = tmp_path / "game"
    game.mkdir()
    (game / "data01001.arc").write_bytes(build_archive([("broken", b"CompressedBG___\0" + bytes(40))]))
    with pytest.raises(SystemExit) as stop:
        jp = str(synthetic.write_copy(tmp_path / "jp", "jp"))  # the key's scenario files (--jp)
        cli.main(["inventory", "--game", str(game), "--jp", jp, "--out", str(tmp_path / "out"), "--workers", "1"])
    assert stop.value.code == 1
    out = capsys.readouterr().out
    assert "inventory: 1 archives, 1 entries, 0 decoded, 1 failures" in out


def _broken_sound() -> bytes:
    """A BW sound whose Ogg stream has a page with a wrong CRC."""
    ogg = bytearray(fake_vorbis_ogg(2, 44100, 4410))
    second = ogg.index(b"OggS", 4)
    ogg[second + 22] ^= 0x01  # a bit of the second page's CRC field
    return sound.build_bw(bytes(ogg), frames=4410, rate=44100, channels=2, loop=0, loop_start=0)


def test_skip_audio_leaves_sounds_undecoded_and_says_why(tmp_path: Path) -> None:
    game = tmp_path / "game"
    game.mkdir()
    px = bytes(range(48))
    (game / "data04071.arc").write_bytes(
        build_archive([("qx_000001", _broken_sound()), ("bg9001a", cbg1_encode(px, 4, 4, 24))])
    )
    full = inventory.run_inventory(game, tmp_path / "full", KEY, deep_audio=False, full_movie=False, workers=2)
    assert full.totals.failures == 1 and "CRC" in full.failures[0].error
    assert full.not_consumed is None
    r = inventory.run_inventory(
        game,
        tmp_path / "out",
        KEY,
        deep_audio=False,
        full_movie=False,
        workers=2,
        skip_audio="audio comes from elsewhere",
    )
    t = r.totals
    assert (t.entries, t.decoded, t.failures, t.not_consumed) == (2, 1, 0, 1)
    doc: Any = r.doc
    voice = next(e for e in doc["entries"] if e["name"] == "qx_000001")
    assert (voice["status"], voice["format"], voice["category"], voice["reason"]) == (
        "not-consumed",
        "bw",
        "voice",
        "audio comes from elsewhere",
    )
    assert doc["not_consumed"] == {"reason": "audio comes from elsewhere", "by_category": {"voice": 1}}
    assert r.not_consumed == {"voice": 1}
    md = (tmp_path / "out" / "summary.md").read_text()
    assert "not consumed (not decoded): 1" in md and "audio comes from elsewhere" in md
