# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""INV-CONV-5 (the decoder of CompressedBG pictures and BF_Movie frames keeps its exact output): the decode
digest of utsusemi.bgi.decode_digest on synthetic copies. The inventory's digest equals the definition
restated here (every CompressedBG v1/v2 picture and every BF_Movie frame, in archive order, shadowed entries
included, placeholders and other payloads left out); the order of the items, a changed byte of an output
and a changed byte of a frame's padding each change it; an inventory of another folder, with failures, of
another build of the extension or without a digest is refused; `utsusemi align --check` names the copy
and both values when the profile's decode.json differs from what the current decoder gives; and `utsusemi
align` writing the profile refuses to re-record a digest that differs unless --accept-decode-change."""

from __future__ import annotations

import hashlib
import json
import struct
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import synthetic
from encoders import alpha_blocks_stream, alpha_lz_literals, cbg1_encode, cbg2_encode, dct_stream, dsc_encode
from utsusemi import cli
from utsusemi.bgi import _native, bfmovie, decode_digest, picture, profile
from utsusemi.bgi.arc import Archive, build_archive, sniff
from utsusemi.bgi.inventory import Inventory, run_inventory
from utsusemi.bgi.layers import unwrap
from utsusemi.common import JsonObject

KEY = synthetic.key()
QUANT = bytes(range(1, 129))


def _block(dc: int, ac: int = 0) -> list[int]:
    b = [0] * 64
    b[0], b[9] = dc, ac
    return b


def _cbg2(bpp: int, dc: int) -> bytes:
    planes = 1 if bpp == 8 else 3
    bands = [{c: [_block(dc + 5 * c, 2 - c)] + [_block(-c)] * (planes - 1) for c in range(2)} for _ in range(2)]
    alpha = bytes((x * 5 + y) & 0xFF for y in range(16) for x in range(16)) if bpp == 32 else None
    return cbg2_encode(11, 13, bpp, QUANT, bands, alpha_plane=alpha)


def _movie() -> bytes:
    """A streamed BF_Movie of 12 x 8 (its buffer padded to 16 columns), two frames."""
    w, h = 12, 8
    f0 = dct_stream(
        w, h, 3, [{0: [_block(9)] * 3, 1: [_block(-30, 1)] * 3}], struct.pack("<I", 1) + alpha_lz_literals(bytes(128))
    )
    f1 = dct_stream(
        w, h, 3, [{1: [_block(50)] * 3}], struct.pack("<I", 2) + alpha_blocks_stream(2, 1, {0: bytes(range(64))})
    )
    head = bytearray(0x40)
    head[:16] = bfmovie.BFM_MAGIC
    struct.pack_into("<7I", head, 0x10, 0x10001, w, h, 32, 2, 15, 2)
    first = 0xC0 + 8
    return bytes(head) + QUANT + struct.pack("<2I", first, first + len(f0)) + f0 + f1


def _copy(folder: Path, swap: bool = False) -> Path:
    """Pictures of both versions (one stored twice, so a later copy is shadowed, one DSC-packed), a movie, a
    raw picture and a placeholder archive; `swap` exchanges the contents of the two archives."""
    folder.mkdir(parents=True)
    raw = struct.pack("<HHIII", 2, 1, 24, 0, 0) + bytes(6)  # a raw picture: no item
    first = [("bg0001", _cbg2(24, 20)), ("ev0002", cbg1_encode(bytes(range(60)), 5, 4, 24)), ("mv01", _movie())]
    second = [("bg0001", _cbg2(24, 20)), ("sg01", dsc_encode(_cbg2(32, -40))), ("raw01", raw), ("map01", _cbg2(8, 70))]
    a, b = (second, first) if swap else (first, second)
    (folder / "data02000.arc").write_bytes(build_archive(a))
    (folder / "data02001.arc").write_bytes(build_archive(b))
    (folder / "data09999.arc").write_bytes(bytes(256))  # a placeholder: every byte 0x00
    return folder


def _defined(game: Path) -> tuple[str, dict[str, int]]:
    """The decode digest as its definition states it, computed here without decode_digest."""
    items: list[bytes] = []
    counts: Counter[str] = Counter()
    for p in sorted(game.glob("*.arc")):
        if sniff(p) not in ("ARC20", "PackFile"):
            continue
        with Archive(p) as arc:
            for e in arc.entries:
                data, _, _ = unwrap(arc.read(e))
                if data.startswith(picture.CBG_MAGIC):
                    items.append(hashlib.sha256(_native.cbg_decode(data)).digest())
                    counts["cbg2" if data[0x2E] == 2 else "cbg1"] += 1
                elif bfmovie.is_bfmovie(data):
                    h = bfmovie.parse(data)
                    pad_h, pad_w = (h.height + 7) // 8 * 8, (h.width + 7) // 8 * 8
                    for buf in bfmovie.buffers(data):
                        crop = np.frombuffer(buf, np.uint8).reshape(pad_h, pad_w, 4)[: h.height, : h.width].tobytes()
                        items.append(
                            hashlib.sha256(hashlib.sha256(buf).digest() + hashlib.sha256(crop).digest()).digest()
                        )
                        counts["bf_movie_frames"] += 1
    return hashlib.sha256(b"".join(items)).hexdigest(), dict(counts)


def _inventory(game: Path, out: Path) -> Inventory:
    return run_inventory(game, out, KEY, deep_audio=False, full_movie=False, workers=2)


def test_the_inventory_gives_the_defined_digest(tmp_path: Path) -> None:
    # INV-CONV-5: both kinds and both picture versions, the shadowed copy and the DSC-packed picture counted,
    # the raw picture, the placeholder and the movie's own entry no items
    game = _copy(tmp_path / "game")
    inv = _inventory(game, tmp_path / "out")
    sha, counts = _defined(game)
    assert inv.totals.failures == 0 and inv.totals.shadowed_entries == 1
    assert (inv.decode.sha256, dict(inv.decode.counts)) == (sha, counts)
    assert counts == {"cbg2": 4, "cbg1": 1, "bf_movie_frames": 2}
    doc: Any = inv.doc
    assert doc["decode"] == inv.decode.as_json() | {"decoder": decode_digest.decoder_sha256()}


def test_the_order_of_the_items_changes_the_digest(tmp_path: Path) -> None:
    # INV-CONV-5: the same items in another archive order give the same counts and another digest
    one = _inventory(_copy(tmp_path / "one"), tmp_path / "out1").decode
    two = _inventory(_copy(tmp_path / "two", swap=True), tmp_path / "out2").decode
    assert one.counts == two.counts and one.sha256 != two.sha256


def test_a_changed_byte_of_an_output_changes_the_digest(tmp_path: Path) -> None:
    # INV-CONV-5: one picture's output hash (a byte of the decoded picture) and one byte of a frame's padding
    inv = _inventory(_copy(tmp_path / "game"), tmp_path / "out")
    doc: Any = inv.doc
    records = [dict(r) for r in doc["entries"]]
    assert decode_digest.of_records(records) == inv.decode
    pic = next(r for r in records if r["format"] == "cbg1")
    pic["content_sha256"] = hashlib.sha256(b"another output").hexdigest()
    changed = decode_digest.of_records(records)
    assert changed.counts == inv.decode.counts and changed.sha256 != inv.decode.sha256
    data = _movie()
    buf = bytearray(next(bfmovie.buffers(data)))
    item = decode_digest.frame_item(bytes(buf), 12, 8)
    buf[12 * 4 + 3] ^= 0x01  # the alpha of padded column 12 of row 0: outside the 12 x 8 the output shows
    assert decode_digest.frame_item(bytes(buf), 12, 8) != item
    assert [decode_digest.frame_item(b, 12, 8) for b in bfmovie.buffers(data)] == list(decode_digest.frame_items(data))


def test_a_record_that_did_not_decode_is_no_item_and_a_malformed_one_is_refused() -> None:
    # INV-CONV-5: the inventory lists a failed entry as a failure; a record whose hash is no SHA-256 is an error
    ok: JsonObject = {"status": "ok", "format": "cbg2", "content_sha256": "ab" * 32, "archive": "a.arc", "index": 0}
    failed: JsonObject = {"status": "error", "format": "cbg2", "archive": "a.arc", "index": 1}
    d = decode_digest.of_records([ok, failed])
    assert dict(d.counts) == {"cbg2": 1, "cbg1": 0, "bf_movie_frames": 0}
    assert d.sha256 == hashlib.sha256(bytes.fromhex("ab" * 32)).hexdigest()
    with pytest.raises(decode_digest.DecodeDigestError, match="frame_sha256"):
        decode_digest.of_records([{"status": "ok", "format": "bf_movie", "frame_sha256": ["a frame"]}])


def test_an_inventory_is_taken_only_for_its_folder_complete_and_of_this_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # INV-CONV-5: align takes the digest the current decoder gave for that copy, or refuses the inventory
    game = _copy(tmp_path / "game")
    inv = _inventory(game, tmp_path / "out")
    path = tmp_path / "out" / "inventory.json"
    assert decode_digest.from_inventory(path, game) == inv.decode
    with pytest.raises(decode_digest.DecodeDigestError, match="not of"):
        decode_digest.from_inventory(path, _copy(tmp_path / "other"))
    doc = json.loads(path.read_text(encoding="utf-8"))
    for name, change, reason in (
        ("failed.json", {"failures": [{"archive": "data02000.arc", "name": "x", "error": "y"}]}, "incomplete"),
        ("old.json", {"decode": None}, "no decode digest"),
        ("wide.json", {"decode": doc["decode"] | {"sha256": "0" * 66}}, "not SHA-256"),
    ):
        (tmp_path / name).write_text(json.dumps(doc | change), encoding="utf-8")
        with pytest.raises(decode_digest.DecodeDigestError, match=reason):
            decode_digest.from_inventory(tmp_path / name, game)
    monkeypatch.setattr(decode_digest, "decoder_sha256", lambda: "0" * 64)
    with pytest.raises(decode_digest.DecodeDigestError, match="not the one loaded now"):
        decode_digest.from_inventory(path, game)


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, Any]:
    code = cli.run([*argv, "--json"])
    return code, json.loads(capsys.readouterr().out)


def _align_argv(tmp_path: Path) -> tuple[list[str], Path]:
    """The align command line over synthetic copies (the JP one with a movie and a version 2 picture), and
    its profile folder."""
    jp, en = synthetic.write_copy(tmp_path / "jp", "jp"), synthetic.write_copy(tmp_path / "en", "en")
    (jp / "data02001.arc").write_bytes(build_archive([("mv01", _movie()), ("bg0002", _cbg2(24, 3))]))
    prof = tmp_path / "profile"
    argv = ["align", "--jp", str(jp), "--en", str(en), "--out", str(tmp_path / "out"), "--profile", str(prof)]
    argv += [*synthetic.inventories(jp, en, tmp_path / "inv"), "--openbgi", str(synthetic.fake_openbgi(tmp_path))]
    return argv, prof


def _record(prof: Path, copy: str, sha256: str) -> None:
    """decode.json made to record `sha256` for `copy` (as an earlier decoder would have left it)."""
    table = json.loads((prof / "decode.json").read_text(encoding="ascii"))
    table["copies"][copy]["sha256"] = sha256
    profile.write("decode.json", table, prof)


def test_align_check_names_the_copy_and_both_values(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """INV-CONV-5, the check of every data-check: the profile's decode.json against the digests the
    inventories give; a copy whose digest differs is one problem with the copy and both values."""
    argv, prof = _align_argv(tmp_path)
    code, doc = _run(argv, capsys)
    assert code == 0 and doc["result"]["decode_digests"]["jp"]["counts"] == {"cbg2": 1, "cbg1": 3, "bf_movie_frames": 2}
    table = json.loads((prof / "decode.json").read_text(encoding="ascii"))
    assert table == decode_digest.document(
        {c: decode_digest.CopyDigest(d["counts"], d["sha256"]) for c, d in doc["result"]["decode_digests"].items()}
    )
    now = table["copies"]["jp"]["sha256"]
    recorded = hashlib.sha256(b"what an earlier decoder gave").hexdigest()
    _record(prof, "jp", recorded)
    code, doc = _run([*argv, "--check"], capsys)
    assert (code, doc["result"]["copy_check"]) == (1, "same_copy")
    [problem] = doc["result"]["problems"]
    assert problem.startswith("decode.json: the jp copy decodes to ") and now in problem and recorded in problem
    assert "the decoder's output changed (INV-CONV-5)" in problem
    (prof / "decode.json").unlink()
    code, doc = _run([*argv, "--check"], capsys)
    assert code == 1 and [p[:42] for p in doc["result"]["problems"]] == [
        "decode.json holds no decode digest of the ",
        "decode.json holds no decode digest of the ",
    ]


def test_align_re_records_a_changed_digest_only_when_told(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """INV-CONV-5: regenerating the profile cannot turn a silent change green - once decode.json exists, `align`
    refuses to re-record a digest that differs (the copy and both values; nothing is written) unless
    --accept-decode-change says the decoder's output changed on purpose; the first write needs no option."""
    argv, prof = _align_argv(tmp_path)
    assert _run(argv, capsys)[0] == 0  # the first write: no decode.json yet
    now = json.loads((prof / "decode.json").read_text(encoding="ascii"))["copies"]["en"]["sha256"]
    recorded = hashlib.sha256(b"what an earlier decoder gave").hexdigest()
    _record(prof, "en", recorded)
    before = {p: p.read_bytes() for p in profile.files(prof)}
    code, doc = _run(argv, capsys)
    assert (code, doc["result"]["check"]) == (1, False)
    [problem] = doc["result"]["problems"]
    assert problem.startswith("decode.json: the en copy decodes to ") and now in problem and recorded in problem
    assert problem.endswith("not re-recorded: if the change is on purpose, run align with --accept-decode-change")
    assert {p: p.read_bytes() for p in profile.files(prof)} == before  # nothing written
    code, doc = _run([*argv, "--accept-decode-change"], capsys)
    assert (code, doc["result"]["problems"]) == (0, [])
    assert json.loads((prof / "decode.json").read_text(encoding="ascii"))["copies"]["en"]["sha256"] == now
    assert _run(argv, capsys)[0] == 0  # recorded: the same digest again needs no option
    assert _run([*argv, "--check", "--accept-decode-change"], capsys)[0] == 2  # a check records nothing
