# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (the synthetic package of utsusemi.cli.synthpkg, the pinned OFL faces).
"""The packs, the manifest and the re-read (utsusemi.psp.pack, manifest, reread): T-SYNTH-PKG, the synthetic package
with every op of the spec built end to end, written, read back and re-read; the layout rules (ids by key, the
directory and the font pack first, curve indices with linear at 0, parts below the size limit, the arena floor); the
manifest and the package id; and each re-read check failing for its own reason on a package corrupted after it was
written (INV-DATA-2, INV-MEM-6, INV-AUD-4)."""

from __future__ import annotations

import json
import struct
import tracemalloc
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path

import numpy as np
import numpy.typing as npt
import pytest

from utsusemi.cli import synthpkg
from utsusemi.common import JsonObject, jsonout, sha256_hex
from utsusemi.gen import formats as gf
from utsusemi.gen import ops as g
from utsusemi.gen import params
from utsusemi.ir import calls, mixer
from utsusemi.ir import model as ir
from utsusemi.ir.residency import variant_key
from utsusemi.psp import bytecode as bc
from utsusemi.psp import manifest as mf
from utsusemi.psp import pack as pk
from utsusemi.psp import package as pg
from utsusemi.psp import records, reread, savestrings, texture
from utsusemi.psp import target as tg

SHIFT = gf.KEY_ASSET_INDEX_BITS


@pytest.fixture(scope="module")
def package() -> pk.Package:
    return synthpkg.build(tg.verified_fonts())


@pytest.fixture(scope="module")
def written(package: pk.Package, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, JsonObject]:
    out = tmp_path_factory.mktemp("package")
    doc, _ = mf.write(out, package, {"synthetic": "0" * 64}, "c" * 64)
    return out, doc


def _files(out: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(out.glob("*.usp"))}


def _locate(files: dict[str, bytes], aid: int) -> tuple[str, int, int]:
    """(pack name, offset, size) of an asset in the written packs."""
    cls, idx = aid >> SHIFT, aid & ((1 << SHIFT) - 1)
    for name, data in files.items():
        h = gf.PackHeader.unpack(data)
        if h.class_ == cls and h.asset_first <= idx < h.asset_first + h.asset_count:
            e = gf.PackIndexEntry.unpack(data, h.index_offset + pk.ENTRY * (idx - h.asset_first))
            return name, h.data_offset + e.sector * pk.SECTOR, e.size
    raise AssertionError(f"no asset {aid:#x}")


def _patch(files: dict[str, bytes], aid: int, at: int, raw: bytes) -> dict[str, bytes]:
    name, off, _ = _locate(files, aid)
    data = bytearray(files[name])
    data[off + at : off + at + len(raw)] = raw
    return {**files, name: bytes(data)}


def _id(package: pk.Package, identity: str) -> int:
    return next(a for a, i in package.identities.items() if i == identity)


# ---- T-SYNTH-PKG -------------------------------------------------------------------------------------------------


def test_the_synthetic_package_holds_every_op_and_reads_back(
    package: pk.Package, written: tuple[Path, JsonObject]
) -> None:
    # T-SYNTH-PKG, INV-DATA-2, INV-DATA-5, INV-MEM-6, INV-AUD-4: written, read back, re-read clean
    out, doc = written
    files = _files(out)
    assert sorted(files) == sorted(f"{c}00.usp" for c in pk.CLASSES)  # one pack per class, empty ones too
    counts = reread.reread(files, package.identities, package.kinds)
    assert all(counts[c][0] for c in ("script", "font", "ui", "bg", "obj", "fx", "voice", "se", "music", "movie"))
    names = []
    for unit in (_id(package, ir.unit_block(u)) for u in ("synthetic", synthpkg.CALLEE)):
        name, off, size = _locate(files, unit)
        sec = bc.sections(files[name][off : off + size])
        words = [int.from_bytes(sec["code"][i : i + 4], "little") for i in range(0, len(sec["code"]), 4)]
        pc = 0
        while pc < len(words):
            op, pc = g.decode(words, pc)
            names.append(op.SPEC.name)
    assert sorted(set(names)) == sorted(c.SPEC.name for c in g.OPS.values())  # every op of the spec, RET the callee's
    ids = {gf.PackHeader.unpack(d).package_id for d in files.values()}
    assert ids == {bytes.fromhex(str(doc["package_id"]))}
    assert json.loads((out / mf.NAME).read_text()) == doc


def test_the_manifest_hashes_the_packs_without_the_id_and_the_id_is_its_hash(
    package: pk.Package, written: tuple[Path, JsonObject]
) -> None:
    out, doc = written
    files = _files(out)
    assert doc["packs"] == {n: sha256_hex(mf.zeroed(d)) for n, d in files.items()}
    assert doc["packs"] == {n: sha256_hex(d) for n, d in package.files.items()}
    assert bytes.fromhex(str(doc["package_id"])) == mf.package_id(doc)
    other = mf.document({n: sha256_hex(d) for n, d in package.files.items()}, {"synthetic": "1" * 64}, "c" * 64)
    assert other["package_id"] != doc["package_id"]  # every input reaches the id
    assert set(jsonout.obj(doc["tools"])) >= {"lame", "x264", "ffmpeg", "font_latin", "font_cjk"}


def test_a_readers_error_inside_the_mapping_is_the_error_it_raises(tmp_path: Path) -> None:
    """Ruling LR-92: a reader that fails inside `mapped` leaves its slices of the views in its frames, which the
    error's traceback keeps; closing the mapping must not replace the reader's error with a `BufferError`."""
    (tmp_path / "a.usp").write_bytes(bytes(range(256)) * 16)

    def reader(files: Mapping[str, bytes]) -> None:
        head = files["a.usp"][:16]  # a slice of the mapped view, alive in this frame when it raises
        raise reread.RereadError(f"a pack whose header holds {len(head)} bytes the reader refuses")

    with pytest.raises(reread.RereadError, match="the reader refuses"), mf.mapped(tmp_path, ["a.usp"]) as files:
        reader(files)


# ---- layout ------------------------------------------------------------------------------------------------------


def test_ids_follow_the_keys_with_the_directory_and_the_glyph_table_first(package: pk.Package) -> None:
    # a variant chain's smaller levels stand after its first, which takes its key's place (ruling LR-83)
    by_class: dict[int, list[tuple[int, str]]] = {}
    for aid, identity in package.identities.items():
        by_class.setdefault(aid >> SHIFT, []).append((aid & ((1 << SHIFT) - 1), identity))
    chained = 0
    for cls, items in by_class.items():
        names = [i for _, i in sorted(items)]
        if cls == pk.CLASSES["script"]:
            assert names[0] == pk.DIRECTORY and names[1:] == sorted(names[1:], key=pk.key)
        elif cls == pk.CLASSES["font"]:
            assert names == [pk.GLYPHS, *(pk.page_identity(i) for i in range(len(names) - 1))]
        else:
            if cls == pk.CLASSES["ui"]:  # the interface layout, then its pieces, then the class's others (ui.md 2)
                pieces = [n for n in names if n.startswith("piece:ui:")]
                assert names[0] == pk.LAYOUT and names[1 : len(pieces) + 1] == pieces
                names = names[len(pieces) + 1 :]
            firsts = [n for n in names if not n.startswith("half:")]
            assert firsts == sorted(firsts, key=pk.key)
            for k, n in enumerate(names):
                if n.startswith("half:"):
                    chained += 1
                    assert n == variant_key(names[k - 1], 1)
    assert chained >= 1


def test_a_level_that_follows_no_picture_of_its_class_fails() -> None:
    # the seeds of `_chains`: a level that follows nothing given, or another class's picture, and two levels that follow
    # one picture
    font = pk.Font(b"", (), lambda *x: 0)
    pic = pk.Asset("src:a:0", "bg", "picture", lambda ids: b"")
    for bad, want in (
        ([pic, pk.Asset("half:1:src:a:0", "bg", "picture", lambda ids: b"", follows="src:b:0")], "no picture"),
        ([pic, pk.Asset("half:1:src:a:0", "cg", "picture", lambda ids: b"", follows="src:a:0")], "no picture"),
        (
            [
                pic,
                pk.Asset("half:1:src:a:0", "bg", "picture", lambda ids: b"", follows="src:a:0"),
                pk.Asset("crop:1:src:a:0", "bg", "picture", lambda ids: b"", follows="src:a:0"),
            ],
            "two levels follow",
        ),
    ):
        with pytest.raises(pk.PackError, match=want):
            pk._Layout(synthpkg.script(), font, bad)


def test_curves_are_indexed_from_one_by_key_and_linear_is_zero() -> None:
    s = synthpkg.script()
    lay = pk._Layout(s, pk.Font(b"", (), lambda *x: 0), [])
    assert lay.curve(synthpkg.LINEAR) == 0 and lay.curve(synthpkg.EASE) == 1 and len(lay.tables) == 1


def test_a_part_stays_below_the_offset_ppsspp_reads_to() -> None:
    """Ruling LR-64: PPSSPP's file reads fail past 2^31 bytes, so a part's data (at most part_max_bytes) and its header
    and index stay below that offset: the real voices (3.85 GB) run in the gate's stand-in, in parts."""
    index_room = 1 << 20  # a part's header and index: the voices' few thousand entries of 12 bytes, far below this
    assert pk.PART_MAX + index_room < 1 << 31, "pack.part_max_bytes reaches the offset PPSSPP cannot read past"


def test_a_class_past_the_part_size_continues_in_parts() -> None:
    s = synthpkg.script()
    part_max = 1 << 17
    small = pk.build(s, pg.font(tg.verified_fonts(), s.units[0].pages), synthpkg._assets(), part_max=part_max)
    bg = sorted(n for n in small.files if n.startswith("bg"))
    assert len(bg) > 1 and bg == [f"bg{i:02d}.usp" for i in range(len(bg))]
    heads = [gf.PackHeader.unpack(small.files[n]) for n in bg]
    firsts = [sum(h.asset_count for h in heads[:i]) for i in range(len(heads))]
    assert [(h.part, h.asset_first) for h in heads] == list(enumerate(firsts))
    assert all(
        len(small.files[n]) - h.data_offset <= part_max or h.asset_count == 1 for n, h in zip(bg, heads, strict=True)
    )
    reread.reread(small.stamped(bytes(range(16))), small.identities, small.kinds)


def test_a_package_is_laid_out_and_written_one_asset_at_a_time(tmp_path: Path) -> None:
    """Streamed (`pack`'s module text): a package of many large assets is laid out and written with at most a few of
    them in memory at once, and its files are the bytes it lays out (seed: a layout that keeps each asset's bytes
    holds them all)."""
    s = synthpkg.script()
    font = pg.font(tg.verified_fonts(), s.units[0].pages)
    size, count = 1 << 22, 24

    def blob(i: int) -> Callable[[records.Ids], bytes]:
        return lambda ids: bytes([i]) * size

    assets = [*synthpkg._assets(), *(pk.Asset(f"big:{i}:", "music", "stream", blob(i)) for i in range(count))]
    tracemalloc.start()
    try:
        package = pk.build(s, font, assets)
        hashes = package.write(tmp_path)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 4 * size, f"laying out and writing held {peak >> 20} MiB: more than a few of its 4-MiB assets"
    files = _files(tmp_path)
    assert files == package.files and hashes == {n: sha256_hex(d) for n, d in files.items()}


def test_an_asset_whose_size_changes_between_layout_and_write_fails(tmp_path: Path) -> None:
    s = synthpkg.script()
    made: list[int] = []

    def flaky(ids: records.Ids) -> bytes:
        made.append(1)
        return bytes(100 + len(made))

    package = pk.build(
        s,
        pg.font(tg.verified_fonts(), s.units[0].pages),
        [*synthpkg._assets(), pk.Asset("flaky::", "music", "stream", flaky)],
    )
    with pytest.raises(pk.PackError, match="an asset of 102 bytes, laid out with 101"):
        package.write(tmp_path)


def test_the_arena_floor_is_the_most_resident_plus_the_largest_block(package: pk.Package) -> None:
    # script.md section 2, ADR-0018: the synthetic script's root calls its callee (a push, every unit a root without a
    # replay's graph): both blocks resident at once, and the largest again for a stall's read; the root's every-op
    # unit runs PRELOAD of the callee's block after its CALL, outside the lead-in, so its level may hold that block at
    # its own items (`holding`) but under no callee: its own block and that one weigh no more than both blocks
    s = synthpkg.script()
    head = gf.PackHeader.unpack(package.files["script00.usp"])
    directory = gf.ScriptHeader.unpack(package.files["script00.usp"][head.data_offset :])
    sizes = []
    for i in range(1, head.asset_count):
        e = gf.PackIndexEntry.unpack(package.files["script00.usp"], head.index_offset + pk.ENTRY * i)
        sizes.append(-(-e.size // pk.SECTOR) * pk.SECTOR)
    assert len(sizes) == len(s.units) == 2 and package.measured.deepest == 1
    held, parked = pk.holding({u.unit.name: u.unit for u in s.units}, package.arena)
    assert held == {"synthetic": package.arena["callee"]} and parked == {}
    assert package.measured.resident == sum(sizes) and directory.arena_floor == package.arena_floor
    assert package.arena_floor == sum(sizes) + max(sizes)


def test_the_header_names_the_new_game_root_and_the_reread_checks_it(
    package: pk.Package, written: tuple[Path, JsonObject]
) -> None:
    # ruling LR-134: the header's entry is the unit index of the script's new-game root, whatever its block key's
    # rank; the re-read refuses an entry past the units or one naming another unit; a root that is no unit fails
    files = _files(written[0])
    head = gf.PackHeader.unpack(files["script00.usp"])
    directory = gf.ScriptHeader.unpack(files["script00.usp"][head.data_offset :])
    s = synthpkg.script()
    block = _id(package, ir.unit_block(s.entry))
    assert directory.entry == (block & ((1 << SHIFT) - 1)) - 1 and package.entry == ir.unit_block(s.entry)
    assert directory.entry != 0  # the root's block key is not the least: a writer of unit 0 fails above
    directory_id = gf.CLASSES["script"] << SHIFT
    entry_at = 4 * 11  # [script.header] entry: after its eleven u32 fields
    for bad, why in ((2, "the entry, unit 2 of 2"), (0, "is not the new-game root's")):
        with pytest.raises(reread.RereadError, match=why):
            patched = _patch(files, directory_id, entry_at, struct.pack("<I", bad))
            reread.reread(patched, package.identities, package.kinds, package.entry)
    callee = replace(s, units=s.units[1:], curves=(), preloads=None)  # a unit that names no asset
    assert pk.build(replace(callee, entry=s.units[1].unit.name), pk.Font(b"", (), lambda *x: 0), []).files
    with pytest.raises(pk.PackError, match="new-game root is no unit"):
        pk.build(replace(callee, entry="unit:none"), pk.Font(b"", (), lambda *x: 0), [])


def test_the_header_names_the_titles_extra_root_and_the_reread_checks_it(
    package: pk.Package, written: tuple[Path, JsonObject], tmp_path: Path
) -> None:
    # ruling LR-210: the header's extra_entry is the unit index of the title's extra root (the JP copy's extra chapter)
    # and extra_flag the global flag that shows it; none named: extra_none. The re-read refuses an extra entry past the
    # units, one the package does not name, one naming another unit; a root that is no unit fails the package
    files = _files(written[0])
    head = gf.PackHeader.unpack(files["script00.usp"])
    directory = gf.ScriptHeader.unpack(files["script00.usp"][head.data_offset :])
    assert directory.extra_entry == gf.SCRIPT_HEADER_EXTRA_NONE and package.extra == "", "an extra root not named"
    directory_id = gf.CLASSES["script"] << SHIFT
    extra_at = 4 * 12  # [script.header] extra_entry: after its twelve u32 fields
    for bad, why in ((5, "the extra entry, unit 5 of 2"), (0, "is not the title's extra root's")):
        with pytest.raises(reread.RereadError, match=why):
            reread.reread(
                _patch(files, directory_id, extra_at, struct.pack("<I", bad)),
                package.identities,
                package.kinds,
                package.entry,
            )
    s = synthpkg.script()
    extra = s.units[1].unit.name
    named = replace(s, extra_entry=extra, extra_flag=101)
    built = pk.build(named, pg.font(tg.verified_fonts(), s.units[0].pages), synthpkg._assets())
    mf.write(tmp_path, built, {"synthetic": "0" * 64}, "c" * 64)  # the manifest's write re-reads with the extra root
    got = _files(tmp_path)
    head = gf.PackHeader.unpack(got["script00.usp"])
    directory = gf.ScriptHeader.unpack(got["script00.usp"][head.data_offset :])
    block = _id(built, ir.unit_block(extra))
    assert directory.extra_entry == (block & ((1 << SHIFT) - 1)) - 1 and directory.extra_flag == 101, (
        "the header does not name the title's extra root and its flag"
    )
    assert reread.reread(got, built.identities, built.kinds, built.entry, built.extra)
    with pytest.raises(reread.RereadError, match="is not the title's extra root's"):
        reread.reread(got, built.identities, built.kinds, built.entry, built.entry)
    with pytest.raises(pk.PackError, match="extra root is no unit"):
        callee = replace(s, units=s.units[1:], curves=(), preloads=None, entry=extra)  # a unit that names no asset
        pk.build(replace(callee, extra_entry="unit:none", extra_flag=101), pk.Font(b"", (), lambda *x: 0), [])


def test_a_script_beyond_the_runtimes_call_stack_fails() -> None:
    # limits.call_depth (ADR-0018): a chain of push calls one deeper than the VM's stack fails the package; the same
    # chain of tail calls holds no return point
    depth = g.LIMITS["call_depth"] + 1
    font = pk.Font(b"", (), lambda *x: 0)

    def chain(tail: bool) -> tuple[pk.UnitIn, ...]:
        units = []
        for k in range(depth + 1):
            body: list[ir.Item] = [ir.op("WAIT", 0x10, time=1, flags=0)]
            if k < depth:
                body.append(ir.op("CALL", 0x20, unit=ir.UnitRef(f"u{k + 1}"), mode=0))
                if not tail:
                    body.append(ir.op("WAIT", 0x30, time=1, flags=0))
            body.append(ir.op("RET", 0x40))
            units.append(pk.UnitIn(calls.mark(ir.Unit(f"u{k}", synthpkg.REVISION, tuple(body))), ()))
        return tuple(units)

    s = replace(synthpkg.script(), units=chain(False), curves=(), preloads=None, entry="u0")
    with pytest.raises(pk.PackError, match=rf"reaches {depth} return points, limits.call_depth is {depth - 1}"):
        pk.build(s, font, [])
    built = pk.build(replace(s, units=chain(True)), font, [])
    assert built.measured.deepest == 0 and built.measured.unbounded == ()


def test_a_reference_the_package_does_not_hold_fails() -> None:
    s = synthpkg.script()
    with pytest.raises(pk.PackError, match="does not hold"):
        pk.build(s, pg.font(tg.verified_fonts(), s.units[0].pages), [])


# ---- the re-read's checks, each failing for its reason -----------------------------------------------------------


def _word_of(files: dict[str, bytes], package: pk.Package, op: str, operand: str) -> tuple[int, int]:
    """(unit block id, byte offset in it) of an operand word of the every-op unit."""
    unit = _id(package, ir.unit_block("synthetic"))
    name, off, size = _locate(files, unit)
    blob = files[name][off : off + size]
    code = bc.sections(blob)["code"]
    start = blob.index(code)
    words = [int.from_bytes(code[i : i + 4], "little") for i in range(0, len(code), 4)]
    pc = 0
    while pc < len(words):
        got, nxt = g.decode(words, pc)
        if got.SPEC.name == op:
            i = [o.name for o in got.SPEC.fixed].index(operand)
            return unit, start + 4 * (pc + 1 + i)
        pc = nxt
    raise AssertionError(op)


def test_inv_data_2_an_operand_of_another_group_or_kind_or_no_asset(
    package: pk.Package, written: tuple[Path, JsonObject]
) -> None:
    # INV-DATA-2
    files = _files(written[0])
    unit, at = _word_of(files, package, "OBJ_SET", "asset")
    voice = gf.CLASSES["voice"] << SHIFT
    with pytest.raises(reread.RereadError, match="US_E_VM_BAD_OP"):  # the generated decoder: a sound for a picture
        reread.reread(_patch(files, unit, at, struct.pack("<I", voice)), package.identities, package.kinds)
    unit, at = _word_of(files, package, "OBJ_TRACK", "track")
    picture = next(a for a, k in package.kinds.items() if k == "picture" and a >> SHIFT == gf.CLASSES["fx"])
    with pytest.raises(reread.RereadError, match=r"not one of \['track'\]"):  # fx, but a picture
        reread.reread(_patch(files, unit, at, struct.pack("<I", picture)), package.identities, package.kinds)
    with pytest.raises(reread.RereadError, match=r"\(no asset\)"):  # fx, past the class's assets
        reread.reread(_patch(files, unit, at, struct.pack("<I", picture | 999)), package.identities, package.kinds)
    unit, at = _word_of(files, package, "PAGE", "page")
    with pytest.raises(reread.RereadError, match="page 7 of 4"):  # p0, p1 and the choice pages c0, c1
        reread.reread(_patch(files, unit, at, struct.pack("<I", 7)), package.identities, package.kinds)


def test_inv_data_2_a_choice_names_only_choice_pages(package: pk.Package, written: tuple[Path, JsonObject]) -> None:
    # INV-DATA-2, ruling LR-142: ui shows a choice's options from choice pages only (a CHOICE naming another page dies
    # on the product's path with US_E_VM_BAD_OP); the seed: its first option naming the unit's adv page
    files = _files(written[0])
    reread.reread(files, package.identities, package.kinds)
    unit, at = _word_of(files, package, "CHOICE", "count")  # the options follow the count
    with pytest.raises(reread.RereadError, match=r"CHOICE\.options names page 0 of style 0, not a choice's"):
        reread.reread(_patch(files, unit, at + 4, struct.pack("<I", 0)), package.identities, package.kinds)


def test_inv_data_2_ids_inside_asset_headers(package: pk.Package, written: tuple[Path, JsonObject]) -> None:
    # INV-DATA-2: a clip's partner naming a stream
    files = _files(written[0])
    clip = next(a for a, k in package.kinds.items() if k == "clip")
    stream = next(a for a, k in package.kinds.items() if k == "stream")
    with pytest.raises(reread.RereadError, match="partner names"):
        reread.reread(_patch(files, clip, 20, struct.pack("<I", stream)), package.identities, package.kinds)


def test_inv_data_2_a_chain_s_levels_agree_with_their_index_entries(
    package: pk.Package, written: tuple[Path, JsonObject]
) -> None:
    # INV-DATA-2, ruling LR-83: a level's stored scale its index entry does not say, and a next level whose anchor is
    # not its first level's
    files = _files(written[0])
    big = _id(package, synthpkg.asset_name("BG_SET", synthpkg._operand("BG_SET", "asset")).identity)
    with pytest.raises(reread.RereadError, match="does not say its format and stored scale"):
        reread.reread(_patch(files, big, 4, struct.pack("<I", 1 << 14)), package.identities, package.kinds)
    with pytest.raises(reread.RereadError, match="not its half with its frame and anchor"):
        reread.reread(_patch(files, big + 1, 40, struct.pack("<i", 16)), package.identities, package.kinds)


def test_inv_data_2_the_save_strings_name_the_save_info_sites(
    package: pk.Package, written: tuple[Path, JsonObject]
) -> None:
    """The save list's strings (formats.toml [text.strings], ruling LR-74) are the text class's asset 1, each keyed by a
    SAVE_INFO that sets a text (INV-DATA-2); seeded: the key moved off its site."""
    files = _files(written[0])
    sid = (gf.CLASSES["text"] << SHIFT) | 1
    assert package.kinds[sid] == "strings" and package.identities[sid] == savestrings.STRINGS
    name, off, size = _locate(files, sid)
    main = synthpkg.script().units[0].unit
    sites = {(main.file_hash, src) for src, _ in synthpkg._texts_set(main)}
    assert sites and set(savestrings.read(files[name][off : off + size])) == sites
    moved = _patch(files, sid, savestrings.HEAD + 8, struct.pack("<I", 0xFFFFFF))  # the first entry's src
    with pytest.raises(reread.RereadError, match="no SAVE_INFO that sets a text"):
        reread.reread(moved, package.identities, package.kinds)


def test_uis_arena_holds_the_interface_texts_and_the_save_strings() -> None:
    """ui's arena's part for its texts (runtime.ui.params texts_bytes, 256 KiB) holds what app reads into it at boot,
    the interface text block and the
    save list's strings, beside ui's own buffers (two pages of glyph records, the voice mutes' bits; each take in whole
    DMA granules): the real package's 37 025 bytes of the two fit; a package whose strings would not fit fails (seed:
    strings of the arena's size)."""
    records = 2 * params.RUNTIME_TEXT_PARAMS_PAGE_GLYPHS_MAX * gf.TextGlyph.FORMAT.size
    assert pk.ui_arena(30_000, 7_025, 84) == 30_016 + 7_040 + records + 64
    assert pk.ui_arena(30_000, 7_025, 84) <= params.RUNTIME_UI_PARAMS_TEXTS_BYTES
    font = pk.Font(b"", (), lambda *x: 0)
    s = replace(synthpkg.script(), units=(), curves=(), preloads=None)
    room = params.RUNTIME_UI_PARAMS_TEXTS_BYTES - pk.ui_arena(0, 0, len(s.characters))
    assert pk.build(s, font, [], texts=b"", strings=bytes(room)).files  # it fits to the byte
    with pytest.raises(pk.PackError, match="ui's arena's part of 262144 bytes for its texts"):
        pk.build(s, font, [], texts=b"", strings=bytes(room + 1))


def test_save_strings_round_trip_and_refusals() -> None:
    """`savestrings.block` sorts the strings by site and `read` gives them back; a site given twice, an entry past the
    asset, two strings overlapping and bytes that are not UTF-8 are refused (each seeded here)."""
    e_acute = chr(0xE9)
    blob = savestrings.block([(7, [(0x40, "b"), (0x10, "Sc" + e_acute + "ne")]), (3, [(0x99, "first")])])
    assert savestrings.read(blob) == {(3, 0x99): "first", (7, 0x10): "Sc" + e_acute + "ne", (7, 0x40): "b"}
    assert list(savestrings.read(blob)) == [(3, 0x99), (7, 0x10), (7, 0x40)]
    with pytest.raises(savestrings.SaveStringsError, match="two save strings"):
        savestrings.block([(7, [(0x10, "a")]), (7, [(0x10, "b")])])
    head = savestrings.HEAD
    swapped = bytearray(blob)  # the first two entries' keys swapped: out of order
    swapped[head : head + 12], swapped[head + 24 : head + 36] = blob[head + 24 : head + 36], blob[head : head + 12]
    with pytest.raises(savestrings.SaveStringsError, match="not above the one before"):
        savestrings.read(bytes(swapped))
    with pytest.raises(savestrings.SaveStringsError, match="pass the asset"):
        savestrings.read(struct.pack("<I", 99) + blob[4:])
    overlap = bytearray(blob)
    struct.pack_into("<I", overlap, head + savestrings.ENTRY + 12, head)  # the second string inside the entries
    with pytest.raises(savestrings.SaveStringsError, match="overlap"):
        savestrings.read(bytes(overlap))
    bad = bytearray(blob)
    bad[-1] = 0xFF
    with pytest.raises(savestrings.SaveStringsError, match="not UTF-8"):
        savestrings.read(bytes(bad))


def test_inv_mem_6_a_tile_short_of_its_block_a_clip_past_its_class_a_block_past_the_floor(
    package: pk.Package, written: tuple[Path, JsonObject]
) -> None:
    # INV-MEM-6
    files = _files(written[0])
    picture = next(a for a, k in package.kinds.items() if k == "picture" and a >> SHIFT == gf.CLASSES["bg"])
    name, off, _ = _locate(files, picture)
    h = gf.AssetPicture.unpack(files[name], off)
    bigger = replace(h, tiles_y=h.tiles_y + 1).pack()
    with pytest.raises(reread.RereadError, match=r"not whole blocks \(INV-MEM-6\)"):
        reread.reread(_patch(files, picture, 0, bigger), package.identities, package.kinds)
    clip = next(a for a, k in package.kinds.items() if k == "clip")
    name, off, _ = _locate(files, clip)
    held = gf.AssetClip.unpack(files[name], off).granules
    beyond = mixer.REGION // mixer.GRANULE + 1  # a size past the clip region
    for n in (held - 1, beyond):  # fewer granules than its blocks take, or more than the region holds
        with pytest.raises(reread.RereadError, match=rf"in {n} granules \(INV-MEM-6\)"):
            reread.reread(_patch(files, clip, 24, struct.pack("<I", n)), package.identities, package.kinds)
    directory = pk.CLASSES["script"] << SHIFT
    with pytest.raises(reread.RereadError, match=r"above the arena floor \(INV-MEM-6\)"):  # arena_floor at 20
        reread.reread(_patch(files, directory, 20, struct.pack("<I", 1)), package.identities, package.kinds)


def test_a_looping_stream_whose_frames_end_before_its_loops_last_sample(
    package: pk.Package, written: tuple[Path, JsonObject]
) -> None:
    """Ruling LR-13: the runtime decodes sample `loop_end - 1 + decoder_delay` of a looping stream before it jumps back,
    so its frames must hold it (the synthetic music loops to its end); a seed: one frame fewer fails the re-read."""
    files = _files(written[0])
    streams = [a for a, k in package.kinds.items() if k == "stream"]
    heads = {a: gf.AssetStream.unpack(files[_locate(files, a)[0]], _locate(files, a)[1]) for a in streams}
    aid = next(a for a, h in heads.items() if h.loop_start != records.NO_LOOP)
    h = heads[aid]
    assert h.frames * 1152 > h.loop_end - 1 + h.decoder_delay
    short = (h.loop_end - 1 + h.decoder_delay) // 1152
    with pytest.raises(reread.RereadError, match=r"end before its loop's last sample"):
        reread.reread(_patch(files, aid, 8, struct.pack("<I", short)), package.identities, package.kinds)


def test_inv_aud_4_a_clip_or_a_stream_at_another_rate(package: pk.Package, written: tuple[Path, JsonObject]) -> None:
    # INV-AUD-4
    files = _files(written[0])
    for kind in ("clip", "stream"):
        aid = next(a for a, k in package.kinds.items() if k == kind)
        with pytest.raises(reread.RereadError, match=r"at 48000 Hz \(INV-AUD-4\)"):
            reread.reread(_patch(files, aid, 0, struct.pack("<I", 48000)), package.identities, package.kinds)
    assert records.clip([0] * 100, 48000, duration_us=2084).header.rate == gf.META_PCM_RATE_HZ  # resampled (`pcm`)


def test_the_pack_checks_crcs_and_one_package_id(package: pk.Package, written: tuple[Path, JsonObject]) -> None:
    files = _files(written[0])
    bad = bytearray(files["bg00.usp"])
    bad[9] ^= 1  # the header's asset_first
    with pytest.raises(reread.RereadError, match="header CRC"):
        reread.reread({**files, "bg00.usp": bytes(bad)}, package.identities, package.kinds)
    bad = bytearray(files["bg00.usp"])
    bad[pk.HEADER] ^= 1  # the index
    with pytest.raises(reread.RereadError, match="its CRC"):
        reread.reread({**files, "bg00.usp": bytes(bad)}, package.identities, package.kinds)
    other = package.stamped(bytes(range(16)))["bg00.usp"]
    with pytest.raises(reread.RereadError, match="package ids"):
        reread.reread({**files, "bg00.usp": other}, package.identities, package.kinds)


def _picture(package: pk.Package, op: str, operand: str) -> tuple[gf.AssetPicture, list[npt.NDArray[np.uint8]]]:
    aid = _id(package, synthpkg.asset_name(op, synthpkg._operand(op, operand)).identity)
    name, off, size = _locate(dict(package.files), aid)
    return texture.decode(package.files[name][off : off + size])


def test_the_cross_fade_pair_has_one_alpha_and_the_object_mask_is_grey(package: pk.Package) -> None:
    # the render smoke's composites (render.md sections 5 and 9): a class-G pair, an I8 mask of the canvas's size
    old, old_px = _picture(package, "OBJ_SET", "asset")
    new, new_px = _picture(package, "OBJ_XFADE", "asset")
    assert (old.w, old.h, old.crop_x, old.crop_y) == (new.w, new.h, new.crop_x, new.crop_y)
    assert np.array_equal(old_px[0][..., 3], new_px[0][..., 3]) and not np.array_equal(old_px[0], new_px[0])
    mask, mask_px = _picture(package, "OBJ_MASK", "mask")
    assert mask.format == texture.FORMAT_I8 and (mask.w, mask.h) == (g.CANVAS["width"], g.CANVAS["height"])
    assert {0, 255} <= set(np.unique(mask_px[0])) and len(np.unique(mask_px[0])) > 100


def _pictures(assets: list[pk.Asset]) -> dict[str, bytes]:
    """The pictures' bytes, every reference id 1 (enough to encode one picture alone)."""
    ids = records.Ids(lambda identity: 1, lambda curve: 0)
    return {a.identity: a.encode(ids) for a in assets if a.kind == "picture"}


def test_the_shifted_picture_set_is_the_one_an_operand_added_to_call_seeds(monkeypatch: pytest.MonkeyPatch) -> None:
    # the smokes' second picture set (ruling LR-70): the pictures an operand added to CALL seeds, as CALL's `mode` did
    # (PPSSPP measured class G's composite 3 LSB from the exact mix on them, render.md section 9); every picture but the
    # object mask, whose seed is none, differs from the first set's
    first, shifted = _pictures(synthpkg._assets()), _pictures(synthpkg._assets(shifted=True))
    call = next(c for c in g.OPS.values() if c.SPEC.name == synthpkg.SHIFTED_AFTER)
    added = g.Operand("added", "plain", False, type="u32")
    monkeypatch.setattr(call, "SPEC", replace(call.SPEC, fixed=(*call.SPEC.fixed, added)))
    assert _pictures(synthpkg._assets()) == shifted
    mask = synthpkg.asset_name("OBJ_MASK", synthpkg._operand("OBJ_MASK", "mask")).identity
    assert first.keys() == shifted.keys() and [k for k in first if first[k] == shifted[k]] == [mask]


def _meta(files: dict[str, bytes], aid: int) -> int:
    cls, idx = aid >> SHIFT, aid & ((1 << SHIFT) - 1)
    for data in files.values():
        h = gf.PackHeader.unpack(data)
        if h.class_ == cls and h.asset_first <= idx < h.asset_first + h.asset_count:
            return gf.PackIndexEntry.unpack(data, h.index_offset + pk.ENTRY * (idx - h.asset_first)).meta
    raise AssertionError(f"no asset {aid:#x}")


def test_a_chain_s_levels_stand_at_consecutive_ids_its_meta_counting_them(package: pk.Package) -> None:
    # ruling LR-83: the half takes the id after the stored picture; each index entry says its format, the levels after
    # it and its stored scale (formats.toml pack.index_entry meta), so the runtime reaches a level without the others
    big = _id(package, synthpkg.asset_name("BG_SET", synthpkg._operand("BG_SET", "asset")).identity)
    half = _id(package, variant_key(package.identities[big], 1))
    assert half == big + 1
    files = dict(package.files)
    for aid, smaller in ((big, 1), (half, 0)):
        name, off, size = _locate(files, aid)
        hd, _ = texture.decode(files[name][off : off + size])
        assert _meta(files, aid) == hd.format | smaller << 4 | hd.stored_scale << 9
    assert ir.AssetRef(package.identities[half]).key == pk.key(package.identities[half])


# ---- unit-block PRELOADs at the blocks' fixed point (ruling LR-7 item 2) -----------------------------------------


def _block_ops(data: bytes) -> list[g.Op]:
    words = bc.sections(data)["code"]
    code = [int.from_bytes(words[i : i + 4], "little") for i in range(0, len(words), 4)]
    pc, out = 0, []
    while pc < len(code):
        op, pc = g.decode(code, pc)
        out.append(op)
    return out


def test_the_preload_before_a_call_carries_the_callees_final_size(
    package: pk.Package, written: tuple[Path, JsonObject]
) -> None:
    # T-SYNTH-PKG: the plan's PRELOAD of the callee's block before the CALL, its deadline from the block as packed
    files = _files(written[0])
    callee = _id(package, ir.unit_block(synthpkg.CALLEE))
    main = _id(package, ir.unit_block(synthpkg.every_op_unit().name))
    name, off, size = _locate(files, main)
    ops = _block_ops(files[name][off : off + size])
    k = next(i for i, op in enumerate(ops) if type(op).SPEC.name == "CALL")
    pre = ops[k - 1]
    assert isinstance(pre, g.PreloadOp) and pre.asset == callee
    assert pre.deadline == synthpkg.reading_ms(-(-_locate(files, callee)[2] // pk.SECTOR) * pk.SECTOR)


def _looping(waits: int) -> ir.Unit:
    """A unit of `waits` waits that calls itself as its last op (a tail call), then returns."""
    body = [ir.op("WAIT", 0x10 + i, time=1, flags=0) for i in range(waits)]
    call = ir.op("CALL", 0x8000, unit=ir.UnitRef("loop"), mode=int(g.CallMode.TAIL))
    return ir.Unit("loop", synthpkg.REVISION, (*body, call, ir.op("RET", 0x8001)))


def _preloaded(u: pk.UnitIn, deadline: int, extra: int = 0) -> pk.UnitIn:
    """`u` with a PRELOAD of its own block before its CALL (and `extra` more waits in front)."""
    body = list(u.unit.body)
    k = next(i for i, it in enumerate(body) if isinstance(it, ir.Op) and it.name == "CALL")
    pre = ir.op("PRELOAD", None, asset=ir.AssetRef(ir.unit_block("loop")), deadline=deadline, flags=1)
    pad = [ir.op("WAIT", 0x4000 + i, time=1, flags=0) for i in range(extra)]
    return pk.UnitIn(replace(u.unit, body=(*pad, *body[:k], pre, *body[k:])), u.pages)


def test_unit_block_preloads_are_placed_again_until_no_block_changes_its_sectors() -> None:
    # ruling LR-7 item 2: the PRELOAD the plan adds moves the block past a sector, so the plan runs again with the new
    # size and the block holds the deadline of its final size; a plan whose blocks never settle fails after ROUNDS
    font = pk.Font(b"", (), lambda *x: 0)
    r = bc.Resolver(lambda i: 1 << SHIFT, lambda n: 0, lambda c: 0, lambda *x: 0)
    sectors = [-(-len(bc.block(_looping(n), (), r).data) // pk.SECTOR) for n in range(100, 200)]
    with_pre = [
        -(-len(bc.block(_preloaded(pk.UnitIn(_looping(n), ()), 0).unit, (), r).data) // pk.SECTOR)
        for n in range(100, 200)
    ]
    n = 100 + next(i for i, (a, b) in enumerate(zip(sectors, with_pre, strict=True)) if a < b)
    seen: list[int] = []

    def plan(sizes: Mapping[str, int]) -> list[pk.UnitIn]:
        seen.append(sizes["loop"])
        return [_preloaded(unit, sizes["loop"] // pk.SECTOR)]

    unit = pk.UnitIn(_looping(n), ())
    s = replace(synthpkg.script(), units=(unit,), curves=(), preloads=plan, entry="loop")
    pkg = pk.build(s, font, [])
    blk = pkg.files["script00.usp"]
    h = gf.PackHeader.unpack(blk)
    e = gf.PackIndexEntry.unpack(blk, h.index_offset + pk.ENTRY)
    data = blk[h.data_offset + e.sector * pk.SECTOR :][: e.size]
    pre = next(op for op in _block_ops(data) if isinstance(op, g.PreloadOp))
    final = -(-e.size // pk.SECTOR)
    assert seen == [(final - 1) * pk.SECTOR, final * pk.SECTOR] and pre.deadline == final
    growing = replace(s, preloads=lambda sizes: [_preloaded(unit, 0, sizes["loop"] // 16)])
    with pytest.raises(pk.PackError, match="do not settle"):
        pk.build(growing, font, [])


# ---- seen rows in the package (ruling W3-R31) -------------------------------------------------------------------


def test_the_directory_counts_each_files_seen_bits_and_the_rows_read_back(
    package: pk.Package, written: tuple[Path, JsonObject]
) -> None:
    # INV-DATA-2: the rows' pcs are instructions (or the code's end) in order, their bits within their file's
    files = _files(written[0])
    s = synthpkg.script()
    directory = gf.ScriptHeader.unpack(
        package.files["script00.usp"][gf.PackHeader.unpack(package.files["script00.usp"]).data_offset :]
    )
    assert directory.seen_bits == sum(len(u.seen.sites) for u in s.units)
    main = _id(package, ir.unit_block(synthpkg.every_op_unit().name))
    name, off, size = _locate(files, main)
    data = files[name][off : off + size]
    sec = bc.sections(data)
    at = gf.UnitBlock.FORMAT.size + (-gf.UnitBlock.FORMAT.size % bc.ALIGN)
    at += len(sec["code"]) + (-len(sec["code"]) % bc.ALIGN) + len(sec["sites"]) + (-len(sec["sites"]) % bc.ALIGN)
    assert data[at : at + len(sec["seen"])] == sec["seen"] and sec["seen"]
    row = gf.UnitSeen.unpack(sec["seen"])
    bits = len(s.units[0].seen.sites)
    for bad, why in (((row.pc + 1, row.bit), "no instruction"), ((row.pc, bits), "bit past its file's")):
        patched = _patch(files, main, at, gf.UnitSeen(pc=bad[0], bit=bad[1]).pack())
        with pytest.raises(reread.RereadError, match=why):
            reread.reread(patched, package.identities, package.kinds)


def test_a_movies_index_is_its_rank_among_the_movies_whatever_its_streams_keys() -> None:
    """Ruling LR-35 (INV-DATA-3): the seen registry keeps a bit per movie-class index, so the movie class lists the
    movies first in key order and their audio streams after them: a movie's index is its rank by key among the movies,
    which the streams' keys (interleaved with the movies' in key order) do not move."""
    from utsusemi.common import fnv1a64

    movies = [f"src:m/{n}:0123456789abcdef" for n in "abcdefgh"]
    assets = [pk.Asset(m, "movie", "movie", lambda ids: b"") for m in movies]
    assets += [pk.Asset(f"audio::{m}", "movie", "stream", lambda ids: b"") for m in movies]
    lay = pk._Layout(synthpkg.script(), pk.Font(b"", (), lambda *a: 0), assets)
    ranked = sorted(movies, key=lambda m: fnv1a64(m.encode()))
    got = [lay.asset(m) & ((1 << gf.KEY_ASSET_INDEX_BITS) - 1) for m in ranked]
    assert got == list(range(len(movies))), "a movie's index is not its rank among the movies"
    keys = sorted([*movies, *(f"audio::{m}" for m in movies)], key=lambda i: fnv1a64(i.encode()))
    assert [k for k in keys if not k.startswith("audio::")] != keys[: len(movies)]  # the keys do interleave
