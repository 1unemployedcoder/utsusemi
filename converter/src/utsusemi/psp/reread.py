# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/formats.toml (every struct of a package), spec/bytecode.toml (the generated decoder),
# docs/design/invariants.md INV-DATA-2, INV-MEM-6, INV-AUD-4; ruling LR-4.
"""The package's re-read: the packs as written, read back with the generated decoders, every reference resolved
(docs/design/invariants.md; the pack writer's check, `pack`).

- The packs: each file's name its header's class and part, the parts of a class numbered from 0 with their first
  assets in sequence, the header and index CRCs (zlib's CRC32, the runtime's), one package id in every pack, the index
  at the header's end, the data from a sector boundary, every asset inside its file.
- INV-DATA-2: every instruction of every unit block decodes (the generated decoder refuses an asset id of a class
  its operand's group does not name) and every label lands on an instruction; an asset operand names an asset the
  package holds whose kind its group admits (`pack.GROUP_KINDS`), a text operand a page of the unit, a unit operand a
  unit, a curve operand a table; the site table's pcs are instructions; the seen rows sorted by pc, each at an
  instruction or the code's end with a bit inside its file's (`[script.file]` seen_first up to the next file's); the
  pages' glyphs and the runs lie in the glyph section and every glyph id in the glyph table; a CHOICE's options are
  choice pages (ui shows no other: ruling LR-142); the speaker a run; each
  asset key is the key of the asset it names; the pair and variant tables name pictures. The directory's files and
  units name each other and the unit blocks, and its header's entry names a unit, the new-game root's when the writer
  says which (ruling LR-134); the ids inside asset headers (a clip's partner, a movie's audio) name
  assets of their kind; a picture's index entry says its header's format and stored scale, and a variant chain's
  smaller levels follow it at the next ids, each counting one level fewer, at half the scale of the one before (within
  the rounding of a 16.16 scale), with the same frame and anchor (ruling LR-83); a track's curves name tables; a
  glyph lies on an atlas page; the save list's strings are UTF-8, sorted by key, each keyed by a `SAVE_INFO` that sets
  a scene name or a comment (its unit's file and its site's source offset); the ui class's asset 0 is the interface
  layout, each piece at most once, its pieces' pictures at ids 1 to its count, each one 8888 frame at native scale.
- INV-MEM-6: a picture's tiles are whole blocks from a sector boundary, its pixels within its tiles' payload; a clip's
  blocks within its granules and those within the clip region; a unit block within the arena floor.
- INV-AUD-4: every clip and stream at the package's one rate.
- A looping stream's frames hold its loop's last sample after the decoder's delay (ruling LR-13: the runtime decodes
  sample `loop_end - 1 + decoder_delay` before it jumps back).

A failure names the pack class, the asset index and what failed; `reread` returns per class the asset count and the
bytes."""

from __future__ import annotations

import zlib
from collections.abc import Mapping
from dataclasses import replace
from fractions import Fraction

from ..common import ConverterError
from ..gen import formats as gf
from ..gen import ops as g
from ..gen import vram as gv
from ..ir import mixer
from . import bytecode as bc
from . import resample as rs
from . import savestrings
from .mp3 import SAMPLES_PER_FRAME as MP3_FRAME_SAMPLES
from .pack import CLASSES, ENTRY, GROUP_KINDS, HEADER, NAMES, SCALE_AT, SECTOR, SHIFT, SMALLER_AT, key

BLOCK = gf.META_BLOCK
RATE = gf.META_PCM_RATE_HZ
PAYLOAD = {0: gf.META_TILE_8888_PAYLOAD_PX, 1: gf.META_TILE_T8_PAYLOAD_PX, 3: gf.META_TILE_T8_PAYLOAD_PX}
T4 = 2
PAGE = (gf.META_PAGE_T4_WIDTH_PX, gf.META_PAGE_T4_HEIGHT_PX)
NO_LOOP = 0xFFFFFFFF


class RereadError(ConverterError):
    """A package that does not read back as written (see the module text)."""


def _entries(data: bytes, h: gf.PackHeader) -> list[tuple[int, int, int]]:
    """A pack's assets as (offset in its file, bytes, the index entry's meta), by its index."""
    index = data[h.index_offset : h.index_offset + ENTRY * h.asset_count]
    got = (gf.PackIndexEntry.unpack(index, ENTRY * i) for i in range(h.asset_count))
    return [(h.data_offset + e.sector * SECTOR, e.size, e.meta) for e in got]


def assets(files: Mapping[str, bytes]) -> dict[int, bytes]:
    """Every asset by id, sliced from the pack files by their headers and indices, unchecked (`reread` checks the packs
    first; `cli.budget` measures a package by it, before its packs are stamped with the package id)."""
    out: dict[int, bytes] = {}
    for name in sorted(files):
        data = files[name]
        h = gf.PackHeader.unpack(data)
        for i, (at, size, _) in enumerate(_entries(data, h)):
            out[h.class_ << SHIFT | h.asset_first + i] = data[at : at + size]
    return out


def _files(files: Mapping[str, bytes], metas: dict[int, int]) -> dict[int, bytes]:
    """Every asset by id, from the pack files (the pack-level checks), its index entry's meta into `metas`."""
    out: dict[int, bytes] = {}
    metas.clear()
    ids: set[bytes] = set()
    parts: dict[int, list[gf.PackHeader]] = {}
    for name in sorted(files):
        data = files[name]
        h = gf.PackHeader.unpack(data)
        where = f"pack {name}"
        if name != gf.PACK_FILE_NAME.format(**{"class": NAMES.get(h.class_, "?"), "part": h.part}):
            raise RereadError(f"{where}: its header says class {h.class_} part {h.part}")
        if zlib.crc32(replace(h, header_crc32=0).pack()) != h.header_crc32:
            raise RereadError(f"{where}: the header CRC")
        index = data[h.index_offset : h.index_offset + ENTRY * h.asset_count]
        if h.index_offset != HEADER or len(index) != ENTRY * h.asset_count or zlib.crc32(index) != h.index_crc32:
            raise RereadError(f"{where}: the index at {h.index_offset} or its CRC")
        if h.data_offset % SECTOR or h.data_offset < HEADER + len(index):
            raise RereadError(f"{where}: data at {h.data_offset}")
        ids.add(h.package_id)
        parts.setdefault(h.class_, []).append(h)
        end = h.data_offset
        for i, (at, size, meta) in enumerate(_entries(data, h)):
            if at < end or at + size > len(data):
                raise RereadError(f"{where}: asset {h.asset_first + i} at {at}, {size} bytes")
            end = at + size
            out[h.class_ << SHIFT | h.asset_first + i] = data[at:end]
            metas[h.class_ << SHIFT | h.asset_first + i] = meta
    if len(ids) != 1 or bytes(16) in ids:
        raise RereadError(f"package ids {sorted(i.hex() for i in ids)}: one, not zero, in every pack")
    for cls, hs in parts.items():
        first = 0
        for n, h in enumerate(sorted(hs, key=lambda h: h.part)):
            if h.part != n or h.asset_first != first:
                raise RereadError(f"{NAMES[cls]} part {h.part}: first asset {h.asset_first}, not {first}")
            first += h.asset_count
    return out


class _Check:
    def __init__(
        self, assets: dict[int, bytes], metas: dict[int, int], identities: Mapping[int, str], kinds: Mapping[int, str]
    ) -> None:
        self.assets, self.metas, self.identities, self.kinds = assets, metas, identities, kinds
        self.entry = ""  # the new-game root's unit block identity ("": not checked)
        self.extra = ""  # the title's extra root's unit block identity ("": none named)
        self.save_texts: dict[int, set[int]] = {}  # per unit block the source offsets of its text-setting SAVE_INFOs
        if set(assets) != set(kinds) or set(assets) != set(identities):
            raise RereadError("the packs do not hold the assets the writer laid out")

    def fail(self, aid: int, what: str) -> RereadError:
        return RereadError(f"{NAMES.get(aid >> SHIFT, '?')} asset {aid & ((1 << SHIFT) - 1)}: {what}")

    def ref(self, aid: int, want: frozenset[str], where: int, what: str, none: bool = True) -> None:
        if aid == 0 and none:
            return
        if aid not in self.kinds or self.kinds[aid] not in want:
            got = self.kinds.get(aid, "no asset")
            raise self.fail(where, f"{what} names {aid:#x} ({got}), not one of {sorted(want)} (INV-DATA-2)")

    def of(self, kind: str) -> list[int]:
        return sorted(a for a, k in self.kinds.items() if k == kind)


def _directory(c: _Check, aid: int) -> tuple[gf.ScriptHeader, int, dict[int, int], dict[int, int]]:
    b = c.assets[aid]
    h = gf.ScriptHeader.unpack(b)
    at = -(-gf.ScriptHeader.FORMAT.size // bc.ALIGN) * bc.ALIGN
    starts = []
    for size, count in (
        (gf.ScriptFile.FORMAT.size, h.files),
        (gf.ScriptUnit.FORMAT.size, h.units),
        (gf.ScriptCurve.FORMAT.size, h.curves),
        (gf.ScriptCharacter.FORMAT.size, h.characters),
    ):
        starts.append(at)
        at += size * count + (-(size * count) % bc.ALIGN)
    files = [gf.ScriptFile.unpack(b, starts[0] + gf.ScriptFile.FORMAT.size * i) for i in range(h.files)]
    units = [gf.ScriptUnit.unpack(b, starts[1] + gf.ScriptUnit.FORMAT.size * i) for i in range(h.units)]
    keys = [gf.ScriptCurve.unpack(b, starts[2] + gf.ScriptCurve.FORMAT.size * i).key for i in range(h.curves)]
    blocks = c.of("unit")
    if h.units != len(blocks) or h.files != h.units or h.curves > g.LIMITS["curves"] - 1:
        raise c.fail(aid, f"{h.units} units, {h.files} files, {h.curves} curves for {len(blocks)} unit blocks")
    if not h.entry < h.units:
        raise c.fail(aid, f"the entry, unit {h.entry} of {h.units} (ruling LR-134)")
    if c.entry and c.identities[blocks[h.entry]] != c.entry:
        raise c.fail(aid, f"the entry, unit {h.entry}, is not the new-game root's (ruling LR-134)")
    none = gf.SCRIPT_HEADER_EXTRA_NONE
    if h.extra_entry != none and not (h.extra_entry < h.units and h.extra_flag < g.LIMITS["gflag"]):
        raise c.fail(aid, f"the extra entry, unit {h.extra_entry} of {h.units}, flag {h.extra_flag} (ruling LR-210)")
    if (h.extra_entry != none) != bool(c.extra) or (c.extra and c.identities[blocks[h.extra_entry]] != c.extra):
        raise c.fail(aid, f"the extra entry, unit {h.extra_entry}, is not the title's extra root's (ruling LR-210)")
    if h.auto_table_offset != at or h.speed_table_offset < at + 4 * gf.SCRIPT_HEADER_AUTO_TABLE_ENTRIES:
        raise c.fail(aid, "the auto and speed tables' offsets")
    if h.speed_table_offset + gf.ScriptSpeed.FORMAT.size * h.speeds > len(b):
        raise c.fail(aid, "the speed table passes the directory's end")
    hashes = [f.name_hash for f in files]
    if hashes != sorted(hashes) or [f.seen_first for f in files] != sorted(f.seen_first for f in files):
        raise c.fail(aid, "the files are not sorted by name hash with their seen bits in that order")
    for i, u in enumerate(units):
        if u.block != blocks[i] or u.block_bytes != len(c.assets[u.block]) or files[u.file].unit != i:
            raise c.fail(aid, f"unit {i}: its block, its size or its file (INV-DATA-2)")
        if -(-u.block_bytes // SECTOR) * SECTOR > h.arena_floor:
            raise c.fail(aid, f"unit {i}: a block of {u.block_bytes} bytes above the arena floor (INV-MEM-6)")
    if keys != sorted(keys):
        raise c.fail(aid, "the curve tables are not sorted by key")
    ends = [f.seen_first for f in files[1:]] + [h.seen_bits]
    if any(f.seen_first > end for f, end in zip(files, ends, strict=True)):
        raise c.fail(aid, f"a file's seen bits past the {h.seen_bits} of the header")
    bits = {u.block: ends[u.file] - files[u.file].seen_first for u in units}
    return h, h.curves, bits, {u.block: files[u.file].name_hash for u in units}


def _layout(c: _Check, aid: int) -> None:
    """The interface layout (formats.toml `[ui.layout]`): the ui class's asset 0, each piece once, piece k's picture the
    class's asset k + 1, one 8888 frame at native scale (the runtime draws it 1:1)."""
    b = c.assets[aid]
    hd = gf.UiLayout.unpack(b)
    head = gf.UiLayout.FORMAT.size
    size = gf.UiLayoutItem.FORMAT.size
    art = gf.UiArt.FORMAT.size
    if (
        aid != CLASSES["ui"] << SHIFT
        or hd.count > gf.UI_LAYOUT_PIECES_MAX
        or hd.art > gf.UI_ART_MAX
        or len(b) != head + size * hd.count + art * hd.art
    ):
        raise c.fail(aid, f"an interface layout of {hd.count} pieces and {hd.art} art items in {len(b)} bytes")
    if hd.gallery:  # the gallery's definition: an asset of its own kind in the ui class
        c.ref(aid + hd.gallery, frozenset({"gallery"}), aid, "the gallery's definition", none=False)
    pieces = [gf.UiLayoutItem.unpack(b, head + size * k).piece for k in range(hd.count)]
    if len(set(pieces)) != len(pieces) or any(p >= gf.UI_LAYOUT_PIECES_MAX for p in pieces):
        raise c.fail(aid, f"the interface layout's pieces {pieces}: each known and at most once")
    for k in range(hd.count):
        c.ref(aid + 1 + k, frozenset({"picture"}), aid, f"piece {k}", none=False)
        h = gf.AssetPicture.unpack(c.assets[aid + 1 + k])
        if h.format != 0 or h.frames != 1 or h.stored_scale != rs.scale16(rs.NATIVE):
            raise c.fail(aid + 1 + k, "an interface piece that is not one 8888 frame at native scale")
    for k in range(hd.art):  # the menus' art: rectangles of ui pictures, each inside its picture's full frame
        it = gf.UiArt.unpack(b, head + size * hd.count + art * k)
        pic = (CLASSES["ui"] << SHIFT) + it.asset
        c.ref(pic, frozenset({"picture"}), aid, f"art item {k}", none=False)
        h = gf.AssetPicture.unpack(c.assets[pic])
        if h.format != 0 or h.frames != 1 or it.sx + it.w > h.full_w or it.sy + it.h > h.full_h or not it.w or not it.h:
            raise c.fail(aid, f"art item {k}: a rectangle outside its picture, or a picture not one 8888 frame")


def _gallery_rect(c: _Check, aid: int, sheet: int, sx: int, sy: int, w: int, h: int, what: str) -> None:
    """A thumbnail's two states (side by side, 1 px apart) inside its sheet: a ui picture of one 8888 frame."""
    pic = (CLASSES["ui"] << SHIFT) + sheet
    c.ref(pic, frozenset({"picture"}), aid, what, none=False)
    p = gf.AssetPicture.unpack(c.assets[pic])
    if p.format != 0 or p.frames != 1 or sx + 2 * w + 1 > p.full_w or sy + h > p.full_h or not w or not h:
        raise c.fail(aid, f"{what}: a thumbnail outside its sheet, or a sheet not one 8888 frame")


def _gallery(c: _Check, aid: int, units: int, bits: int) -> None:
    """The gallery's definition (formats.toml `[ui.gallery]`): its records in its bytes, every entry and replay on its
    page's grid (its thumbnail inside its sheet, its place on the screen, its contents inside the run), every viewer
    picture one 8888 frame at canvas scale (its alpha crop drawn as such), every seen bit inside the directory's, every
    replay's unit a unit and its flag a global flag, every track's music a sound (or none)."""
    b = c.assets[aid]
    hd = gf.UiGallery.unpack(b)
    sizes = (gf.UiGalleryEntry.FORMAT.size, gf.UiGalleryReplay.FORMAT.size, gf.UiGalleryContent.FORMAT.size,
             gf.UiGalleryTrack.FORMAT.size)  # fmt: skip
    at = [gf.UiGallery.FORMAT.size]
    for n, s in zip((hd.entries, hd.replays, hd.contents, hd.tracks), sizes, strict=True):
        at.append(at[-1] + n * s)
    if len(b) != at[-1] + 4 * hd.bits:
        raise c.fail(aid, f"a gallery of {hd.entries} entries and {hd.bits} bits in {len(b)} bytes")
    screen_w, screen_h = gv.SCREEN
    gflags = g.LIMITS["gflag"]
    if not (hd.open_flag < gflags and hd.music_flag < gflags and hd.music_flag2 < gflags):
        raise c.fail(aid, "a gallery flag beyond the global flags")
    for k in range(hd.entries):
        e = gf.UiGalleryEntry.unpack(b, at[0] + sizes[0] * k)
        _gallery_rect(c, aid, e.sheet, e.sx, e.sy, hd.thumb_w, hd.thumb_h, f"gallery entry {k}")
        bad = e.page >= hd.pages or e.first + e.contents > hd.contents
        if bad or e.x < 0 or e.y < 0 or e.x + hd.thumb_w > screen_w or e.y + hd.thumb_h > screen_h:
            raise c.fail(aid, f"gallery entry {k}: off its pages, its contents' run or the screen")
    for k in range(hd.replays):
        r = gf.UiGalleryReplay.unpack(b, at[1] + sizes[1] * k)
        _gallery_rect(c, aid, r.sheet, r.sx, r.sy, hd.replay_w, hd.replay_h, f"gallery replay {k}")
        bad = r.page >= hd.replay_pages or r.unit >= units or r.gflag >= gflags
        if bad or r.x < 0 or r.y < 0 or r.x + hd.replay_w > screen_w or r.y + hd.replay_h > screen_h:
            raise c.fail(aid, f"gallery replay {k}: off its pages or the screen, or no unit or flag")
    for k in range(hd.contents):
        ct = gf.UiGalleryContent.unpack(b, at[2] + sizes[2] * k)
        c.ref(ct.picture, frozenset({"picture"}), aid, f"gallery picture {k}", none=False)
        p = gf.AssetPicture.unpack(c.assets[ct.picture])
        if p.format != 0 or p.frames != 1 or p.stored_scale != rs.scale16(Fraction(1)):
            raise c.fail(aid, f"gallery picture {k}: not one 8888 frame at canvas scale")
        if ct.first_bit + ct.bit_count > hd.bits:
            raise c.fail(aid, f"gallery picture {k}: its seen bits outside the run")
    for k in range(hd.bits):
        if int.from_bytes(b[at[4] + 4 * k : at[4] + 4 * k + 4], "little") >= bits:
            raise c.fail(aid, f"gallery seen bit {k} beyond the directory's {bits}")
    for k in range(hd.tracks):
        tr = gf.UiGalleryTrack.unpack(b, at[3] + sizes[3] * k)
        if tr.stream:
            c.ref(tr.stream, frozenset({"clip", "stream"}), aid, f"gallery track {k}", none=False)


def _texts(c: _Check, aid: int, glyphs: int) -> None:
    """The interface text block (formats.toml `[text.ui]`): a unit block's layout of pages (style 3) and their glyphs
    only, every glyph in the font and every page's glyphs inside the block."""
    hd = gf.UnitBlock.unpack(c.assets[aid])
    if hd.code_words or hd.site_count or hd.seen or hd.runs or hd.asset_keys or hd.pairs or hd.variants:
        raise c.fail(aid, "an interface text block holds more than pages and glyphs")
    sec = bc.sections(c.assets[aid])
    size = gf.TextGlyph.FORMAT.size
    for i in range(hd.pages):
        p = gf.TextPage.unpack(sec["pages"], i * gf.TextPage.FORMAT.size)
        if p.style != bc.STYLES["choice"] or p.speaker != bc.NO_SPEAKER or p.first_glyph + p.glyphs > hd.glyphs:
            raise c.fail(aid, f"interface text {i}: its style, name plate or glyphs")
    if any(gf.TextGlyph.unpack(sec["glyphs"], k * size).glyph >= glyphs for k in range(hd.glyphs)):
        raise c.fail(aid, "an interface text's glyph outside the font (INV-DATA-2)")


def _strings(c: _Check, aid: int, files: Mapping[int, int]) -> None:
    """The save list's strings (formats.toml `[text.strings]`): the format's (`savestrings.read`), each keyed by a
    `SAVE_INFO` that sets a text (INV-DATA-2: `files` each unit block's file hash)."""
    try:
        strings = savestrings.read(c.assets[aid])
    except savestrings.SaveStringsError as e:
        raise c.fail(aid, str(e)) from None
    sites = {(files[block], src) for block, srcs in c.save_texts.items() for src in srcs}
    for file, src in strings:
        if (file, src) not in sites:
            raise c.fail(aid, f"a save string at {file:016x}:{src:#x}, no SAVE_INFO that sets a text (INV-DATA-2)")


def _unit(c: _Check, aid: int, units: int, curves: int, glyphs: int, bits: int) -> None:
    sec = bc.sections(c.assets[aid])
    words = [int.from_bytes(sec["code"][i : i + 4], "little") for i in range(0, len(sec["code"]), 4)]
    hd = gf.UnitBlock.unpack(c.assets[aid])
    starts: list[int] = []
    labels: list[int] = []
    texts: set[int] = set()  # the pcs of the SAVE_INFOs that set a text
    pc = 0
    while pc < len(words):
        try:
            op, nxt = g.decode(words, pc)
        except g.OpsError as e:
            raise c.fail(aid, f"word {pc}: {e} (INV-DATA-2)") from None
        starts.append(pc)
        spec = op.SPEC
        if isinstance(op, g.SaveInfoOp) and op.kind != g.SaveInfo.DATE:
            texts.add(pc)
        for o in spec.fixed:
            v = getattr(op, g._ident(o.name))
            what = f"word {pc}: {spec.name}.{o.name}"
            if o.kind == "asset":
                c.ref(v, GROUP_KINDS[o.ref], aid, what)
            elif o.type == "text" and v != bc.NO_TEXT and not v < hd.pages:
                raise c.fail(aid, f"{what} = page {v} of {hd.pages} (INV-DATA-2)")
            elif o.type == "unit" and not v < units:
                raise c.fail(aid, f"{what} = unit {v} of {units} (INV-DATA-2)")
            elif o.type == "curve" and not v <= curves:
                raise c.fail(aid, f"{what} = curve {v} of {curves} tables (INV-DATA-2)")
            elif o.kind == "label":
                labels.append(nxt + v)
        if spec.list_name:
            _options(c, aid, sec, hd.pages, pc, op)
        pc = nxt
    _rows(c, aid, sec, set(starts), labels, len(words), bits)
    sites = [gf.UnitSite.unpack(sec["sites"], i) for i in range(0, len(sec["sites"]), gf.UnitSite.FORMAT.size)]
    c.save_texts[aid] = {s.src for s in sites if s.pc in texts}
    _text(c, aid, sec, hd, glyphs)
    for i in range(0, len(sec["asset_keys"]), gf.UnitAssetKey.FORMAT.size):
        k = gf.UnitAssetKey.unpack(sec["asset_keys"], i)
        c.ref(k.asset, GROUP_KINDS["any"], aid, "an asset key", none=False)
        if key(c.identities[k.asset]) != k.key:
            raise c.fail(aid, f"asset key {k.key:016x} names an asset of another key (INV-DATA-2)")
    pictures = GROUP_KINDS["picture"]
    for i in range(0, len(sec["pairs"]), gf.UnitPair.FORMAT.size):
        p = gf.UnitPair.unpack(sec["pairs"], i)
        c.ref(p.from_, pictures, aid, "a pair", none=False)
        c.ref(p.to, pictures, aid, "a pair", none=False)
    for i in range(0, len(sec["variants"]), gf.UnitVariant.FORMAT.size):
        v = gf.UnitVariant.unpack(sec["variants"], i)
        c.ref(v.asset, pictures, aid, "a variant entry", none=False)
        c.ref(v.variant, pictures, aid, "a variant entry", none=False)


def _options(c: _Check, aid: int, sec: Mapping[str, bytes], pages: int, pc: int, op: g.Op) -> None:
    """A CHOICE's options: each a page of the unit, and a choice's (ui shows a choice's options from choice pages only:
    ruling LR-142)."""
    spec = op.SPEC
    for v in getattr(op, spec.list_name):
        if not v < pages:
            raise c.fail(aid, f"word {pc}: {spec.name}.{spec.list_name} names a page past {pages} (INV-DATA-2)")
        style = gf.TextPage.unpack(sec["pages"], v * gf.TextPage.FORMAT.size).style
        if style != bc.STYLES["choice"]:
            raise c.fail(
                aid, f"word {pc}: {spec.name}.{spec.list_name} names page {v} of style {style}, not a choice's"
            )


def _rows(c: _Check, aid: int, sec: Mapping[str, bytes], at: set[int], labels: list[int], end: int, bits: int) -> None:
    """The labels, the site table and the seen rows against the instructions' pcs (`at`; `end` the code's end)."""
    sites = [gf.UnitSite.unpack(sec["sites"], i) for i in range(0, len(sec["sites"]), gf.UnitSite.FORMAT.size)]
    if any(t not in at for t in labels) or any(s.pc not in at for s in sites):
        raise c.fail(aid, "a label or a site that is no instruction (INV-DATA-2)")
    seen = [gf.UnitSeen.unpack(sec["seen"], i) for i in range(0, len(sec["seen"]), gf.UnitSeen.FORMAT.size)]
    if [r.pc for r in seen] != sorted(r.pc for r in seen) or any(r.pc not in at and r.pc != end for r in seen):
        raise c.fail(aid, "a seen row out of pc order or at no instruction (INV-DATA-2)")
    if any(not r.bit < bits for r in seen):
        raise c.fail(aid, f"a seen row's bit past its file's {bits} (INV-DATA-2)")


def _text(c: _Check, aid: int, sec: Mapping[str, bytes], hd: gf.UnitBlock, glyphs: int) -> None:
    runs = [gf.TextRun.unpack(sec["runs"], i) for i in range(0, len(sec["runs"]), gf.TextRun.FORMAT.size)]
    pages = [gf.TextPage.unpack(sec["pages"], i) for i in range(0, len(sec["pages"]), gf.TextPage.FORMAT.size)]
    spans = [(p.first_glyph, p.glyphs) for p in pages] + [(r.first_glyph, r.glyphs) for r in runs]
    if any(f + n > hd.glyphs for f, n in spans) or any(
        p.speaker != bc.NO_SPEAKER and p.speaker >= len(runs) for p in pages
    ):
        raise c.fail(aid, "a page or run past the glyphs, or a speaker that is no run (INV-DATA-2)")
    size = gf.TextGlyph.FORMAT.size
    if any(gf.TextGlyph.unpack(sec["glyphs"], i).glyph >= glyphs for i in range(0, len(sec["glyphs"]), size)):
        raise c.fail(aid, "a glyph id past the font's glyph table (INV-DATA-2)")


def _picture(c: _Check, aid: int) -> None:
    b = c.assets[aid]
    h = gf.AssetPicture.unpack(b)
    tiles = h.tiles_x * h.tiles_y * h.frames
    if h.format == T4:
        fits = (h.tiles_x, h.tiles_y, h.frames) == (1, 1, 1) and h.w <= PAGE[0] and h.h <= PAGE[1]
    else:
        side = PAYLOAD.get(h.format, 0)
        fits = side > 0 and h.w <= h.tiles_x * side and h.h <= h.tiles_y * side
    whole = len(b) == h.tile_offset + tiles * BLOCK and (not tiles or h.tile_offset % SECTOR == 0)
    if not fits or not whole:
        raise c.fail(
            aid, f"a picture of {h.w} x {h.h} in {tiles} tiles of format {h.format}: not whole blocks (INV-MEM-6)"
        )
    palette = h.palette_offset + 4 * gf.ASSET_PICTURE_T8_PALETTE_COLOURS
    if (h.format == 1) != (h.palette_offset != 0) or (h.palette_offset and palette > h.opaque_mask_offset):
        raise c.fail(aid, "a palette where the format has none, or over the opaque-tile mask")
    meta = c.metas[aid]
    smaller = meta >> SMALLER_AT & gf.PACK_INDEX_ENTRY_PICTURE_SMALLER_MAX
    if meta & 0xF != h.format or meta >> SCALE_AT != h.stored_scale:
        raise c.fail(aid, f"its index entry's meta {meta:#x} does not say its format and stored scale (INV-DATA-2)")
    if smaller:
        nxt = aid + 1
        if c.kinds.get(nxt) != "picture" or c.metas[nxt] >> SMALLER_AT & gf.PACK_INDEX_ENTRY_PICTURE_SMALLER_MAX != (
            smaller - 1
        ):
            raise c.fail(aid, f"its chain's next level is not the picture after it with {smaller - 1} after it")
        n = gf.AssetPicture.unpack(c.assets[nxt])
        if abs(n.stored_scale - -(-h.stored_scale // 2)) > 1 or (n.src_w, n.src_h, n.anchor_x, n.anchor_y) != (
            h.src_w,
            h.src_h,
            h.anchor_x,
            h.anchor_y,
        ):
            raise c.fail(aid, "its chain's next level is not its half with its frame and anchor (INV-DATA-2)")


def _clip(c: _Check, aid: int) -> None:
    b = c.assets[aid]
    h = gf.AssetClip.unpack(b)
    if h.rate != RATE:
        raise c.fail(aid, f"a clip at {h.rate} Hz (INV-AUD-4)")
    data = h.blocks * gf.ASSET_CLIP_ADPCM_BLOCK_BYTES
    if len(b) != gf.AssetClip.FORMAT.size + data or h.channels != 1:
        raise c.fail(aid, f"a clip of {h.blocks} blocks in {len(b)} bytes, {h.channels} channels")
    if h.granules * mixer.GRANULE < data or h.granules * mixer.GRANULE > mixer.REGION:
        raise c.fail(aid, f"a clip of {data} bytes in {h.granules} granules (INV-MEM-6)")
    if h.loop_start_block != NO_LOOP and not h.loop_start_block < h.blocks:
        raise c.fail(aid, "a loop start past the clip")
    c.ref(h.partner, frozenset({"clip"}), aid, "partner")


def _stream(c: _Check, aid: int) -> None:
    b = c.assets[aid]
    h = gf.AssetStream.unpack(b)
    if h.rate != RATE:
        raise c.fail(aid, f"a stream at {h.rate} Hz (INV-AUD-4)")
    if not gf.AssetStream.FORMAT.size <= h.index_offset <= h.data_offset <= len(b):
        raise c.fail(aid, "a stream's index or data past its end")
    if h.loop_start != NO_LOOP and h.frames * MP3_FRAME_SAMPLES <= h.loop_end - 1 + h.decoder_delay:
        raise c.fail(aid, f"a stream whose {h.frames} frames end before its loop's last sample (ruling LR-13)")


def _other(c: _Check, aid: int, kind: str, curves: int) -> None:
    b = c.assets[aid]
    if kind == "movie":
        mv = gf.AssetMovie.unpack(b)
        if mv.psmf_offset < gf.AssetMovie.FORMAT.size or mv.psmf_offset + mv.psmf_size != len(b):
            raise c.fail(aid, "a movie's PSMF outside it")
        c.ref(mv.audio, frozenset({"stream"}), aid, "audio")
    elif kind == "track":
        tr = gf.AssetTrack.unpack(b)
        size = gf.AssetTrackItem.FORMAT.size
        if len(b) != gf.AssetTrack.FORMAT.size + size * tr.count:
            raise c.fail(aid, f"a track of {tr.count} keyframes in {len(b)} bytes")
        items = [gf.AssetTrackItem.unpack(b, gf.AssetTrack.FORMAT.size + size * i) for i in range(tr.count)]
        if any(k.curve > curves for k in items):
            raise c.fail(aid, "a keyframe's curve past the tables (INV-DATA-2)")
    elif kind == "menu":
        mn = gf.AssetMenu.unpack(b)
        if len(b) != gf.AssetMenu.FORMAT.size + gf.AssetMenuItem.FORMAT.size * mn.buttons:
            raise c.fail(aid, f"a menu of {mn.buttons} buttons in {len(b)} bytes")


def _glyphs(c: _Check, aid: int) -> int:
    b = c.assets[aid]
    size = gf.FontGlyph.FORMAT.size
    pages = sum(1 for a in c.kinds if a >> SHIFT == CLASSES["font"]) - 1
    if len(b) % size:
        raise c.fail(aid, "a glyph table of partial records")
    for i in range(len(b) // size):
        gl = gf.FontGlyph.unpack(b, size * i)
        rects = (
            (gl.page, gl.x, gl.y, gl.w, gl.h),
            (gl.shadow_page, gl.shadow_x, gl.shadow_y, gl.shadow_w, gl.shadow_h),
        )
        for page, x, y, w, h in rects:
            if w and (page >= pages or x + w > PAGE[0] or y + h > PAGE[1]):
                raise c.fail(aid, f"glyph {i} off its atlas page (INV-DATA-2)")
    return len(b) // size


def reread(
    files: Mapping[str, bytes],
    identities: Mapping[int, str],
    kinds: Mapping[int, str],
    entry: str = "",
    extra: str = "",
) -> dict[str, list[int]]:
    """The re-read of a package (see the module text): per class its asset count and bytes; `entry` the unit block
    identity the header's entry must name (the new-game root's, ruling LR-134; "": the entry only within the units);
    `extra` the one its extra_entry must name (the title's extra root's, ruling LR-210; "": none)."""
    metas: dict[int, int] = {}
    c = _Check(_files(files, metas), metas, identities, kinds)
    c.entry = entry
    c.extra = extra
    directory = CLASSES["script"] << SHIFT
    glyph_table = CLASSES["font"] << SHIFT
    if kinds.get(directory) != "directory" or kinds.get(glyph_table) != "glyphs":
        raise RereadError("the script pack's asset 0 is no directory or the font pack's no glyph table")
    if kinds.get(CLASSES["ui"] << SHIFT) != "layout":
        raise RereadError("the ui pack's asset 0 is no interface layout")
    glyphs = _glyphs(c, glyph_table)
    hd, curves, bits, file_of = _directory(c, directory)
    for aid in sorted(kinds):
        kind = kinds[aid]
        if kind == "unit":
            _unit(c, aid, hd.units, curves, glyphs, bits[aid])
        elif kind == "texts":
            _texts(c, aid, glyphs)
        elif kind == "layout":
            _layout(c, aid)
        elif kind == "gallery":
            _gallery(c, aid, hd.units, hd.seen_bits)
        elif kind == "picture":
            _picture(c, aid)
        elif kind == "clip":
            _clip(c, aid)
        elif kind == "stream":
            _stream(c, aid)
        elif kind in ("movie", "track", "menu"):
            _other(c, aid, kind, curves)
    for aid in c.of("strings"):  # once every unit's SAVE_INFO sites are known
        _strings(c, aid, file_of)
    out = {name: [0, 0] for name in CLASSES}
    for aid, b in c.assets.items():
        out[NAMES[aid >> SHIFT]][0] += 1
        out[NAMES[aid >> SHIFT]][1] += len(b)
    return out
