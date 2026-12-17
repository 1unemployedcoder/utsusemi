# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/formats.toml `[pack.*]`, `[script.*]`, `[key.asset]`; resources.md section 2 (packages),
# script.md section 2 (the directory, unit blocks, the script arena), ADR-0025, ADR-0056, ADR-0085, ADR-0090, ruling
# LR-4 (the directory, the curve indices, the font pack's order, the package id).
"""Pass 11, the packs: a package's assets laid out into one pack per class (docs/design/subsystems/converter.md section
4, `pack`; resources.md section 2).

- Asset ids (`[pack]`): dense per class, `class << 27 | index` (`key.asset.index_bits`), in the order of the assets'
  keys (`[key.asset]`, the FNV-1a 64 of the identity), a picture's variant chain at consecutive ids from its first
  level's place (each smaller level right after the one it `follows`: the runtime reaches the level a draw takes from
  the first level's id and index entry alone, ruling LR-83); the script class's asset 0 is the directory and its unit
  blocks (`ir.model.unit_block`) follow in key order, so the unit operand's index is the block's index less one; the
  font class's asset 0 is the glyph table and its atlas pages follow in page order (ruling LR-4); the text class's asset
  0 is the interface text block (`uitext`, formats.toml `[text.ui]`, ruling LR-28), when given, and its asset 1 the save
  list's strings (`savestrings`, `[text.strings]`, ruling LR-74), when given with it, both of which app reads into ui's
  arena at boot, so a package whose two do not fit it beside ui's own buffers fails (`ui_arena`); the ui class's asset
  0 is the interface layout (`uiart`, `[ui.layout]`; one of no pieces when none are given) and the pieces' pictures
  follow it at ids 1 to its count, the class's other assets after them in key order, all of which app reads into ui's
  arena at boot too, so pieces past its art room fail (`art_bytes`); the movie class's
  movies come first in key order and their audio streams after them, so a movie's index, the seen registry's bit,
  depends on the game's movie set alone (ruling LR-35, INV-DATA-3). Two identities with one key fail the build: a save
  stores keys.
- Curves: a curve operand's index is its table's rank by key from 1; a curve whose samples are the linear ramp's is
  index 0 and has no table (ruling LR-4); more tables than the curve type's range fail.
- Unit blocks (`bytecode.block`, with each unit's seen flags): a `PRELOAD` of a callee's block ahead of its `CALL`
  needs the blocks' sizes, which only their encoding gives, so the script's `preloads` (the plan that places them,
  given every block's size in whole sectors) and the encoding iterate to a fixed point: the blocks encoded as given,
  then placed and encoded again until no block's size in sectors changes, at most `ROUNDS` placements (ruling LR-7).
- The directory (`[script.header]` and its sections, each aligned as a unit block's): the files sorted by name hash
  with each one's first seen bit (the seen bits counted in that order), the units in block order, the curve tables,
  the voice mute table in `VOICE_PLAY.character`'s order, the auto table and the speed table; the header's `entry` is
  the unit index of the script's new-game root (a root that is no unit fails the package, ruling LR-134). The script
  arena's floor is computed here, where the blocks' sizes, the calls' modes and their deferrals meet (`ir.calls.measure`
  over the script's call graph: the whole-game replay's when given, else every unit's calls with every unit a root):
  the most arena bytes (whole sectors) of blocks resident at once on any path, each level with the blocks its
  `PRELOAD`s past its `CALL`s' lead-ins may hold (`holding`: at its own items all of them, under a callee those still
  held at its `CALL`, `ir.blocks`), plus the largest block for a stall's read or a lead-in's prefetch (script.md section
  2, ADR-0018; a dropped block whose read still lands is waited for, never priced: vm_ahead.c); a path whose call stack
  or deferrals pass `limits.call_depth` or `limits.deferred` fails the package (the runtime would stop with
  `US_E_VM_STACK`).
- A pack (`[pack.header]`, `[pack.index_entry]`): the header, the index at its end, the data from the next sector,
  every asset from a sector boundary; a class whose data passes `part_max` continues in the next part. An index
  entry's `meta`: a picture's format, the smaller levels of its chain after it and its stored scale
  (`[pack.index_entry]` `meta`), a clip's size class, a unit block's arena sectors, else zero.
- Streamed: a package is gigabytes, so the layout holds no asset's bytes. Each asset is made once for its size and
  index entry and let go (`Part`: a pack's header and index, and its assets' makers), and made again as `Package.write`
  writes the packs one asset at a time; a size that differs the second time fails. `Package.files` makes every pack in
  memory, for a small package (the tests, the synthetic package).
- The package id (`package_id`) is the manifest's (`manifest`): the packs are made with their id and their header CRC
  zeroed, the bytes the manifest hashes (ruling LR-4); `stamp` writes both into a header (`stamped`: every pack of
  `files`).

`reread` reads a package back with the generated decoders (INV-DATA-2, INV-MEM-6, INV-AUD-4)."""

from __future__ import annotations

import bisect
import hashlib
import zlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path

from ..common import ConverterError, fnv1a64
from ..gen import formats as gf
from ..gen import ops as g
from ..gen import params
from ..ir import calls
from ..ir import model as ir
from ..ir.blocks import Leads
from ..ir.curves import CurveTable, sample
from ..ir.preload import Flow
from ..ir.target import Face, Size
from . import bytecode as bc
from .records import Ids

SECTOR = gf.META_SECTOR
SHIFT = gf.KEY_ASSET_INDEX_BITS
CLASSES: Mapping[str, int] = gf.CLASSES
NAMES = {v: k for k, v in CLASSES.items()}
ALIGN = gf.UNIT_BLOCK_SECTION_ALIGN_BYTES
HEADER = gf.PackHeader.FORMAT.size
ENTRY = gf.PackIndexEntry.FORMAT.size
PART_MAX = gf.PACK_PART_MAX_BYTES
DIRECTORY = "directory:script:"  # the script class's asset 0
GLYPHS = "glyphs:font:"  # the font class's asset 0
TEXTS = "texts:text:"  # the text class's asset 0, the interface text block (`uitext`)
STRINGS = "strings:text:"  # its asset 1, the save list's strings (`savestrings`)
LAYOUT = "layout:ui:"  # the ui class's asset 0, the interface layout (`uiart`, formats.toml [ui.layout])
GALLERY = "gallery:ui:"  # the gallery's definition (`uigallery`, formats.toml [ui.gallery]): after the sheets
EMPTY_LAYOUT = gf.UiLayout(count=0, art=0, gallery=0).pack()  # a package without interface pieces
LINEAR = sample("linear", lambda u: u).samples
CURVES_MAX = g.LIMITS["curves"] - 1  # the curve type's range: index 0 is linear
AUTO = gf.SCRIPT_HEADER_AUTO_TABLE_ENTRIES
SMALLER_AT = gf.PACK_INDEX_ENTRY_PICTURE_SMALLER_SHIFT  # a picture's meta: its smaller levels, its stored scale
SCALE_AT = gf.PACK_INDEX_ENTRY_PICTURE_SCALE_SHIFT
ROUNDS = 3  # placements of the unit-block PRELOADs within which the blocks' sizes must settle (ruling LR-7)
# what an asset is, by the header it starts with; the pack makes the first three itself
KINDS = (
    "directory",
    "unit",
    "glyphs",
    "texts",
    "strings",
    "layout",
    "gallery",
    "picture",
    "clip",
    "stream",
    "movie",
    "track",
    "menu",
)
# the kinds the pack makes itself: the directory, the unit blocks, the glyph table, the text class's two, the layout,
# the gallery's definition
MADE = 7
# an asset operand's group (spec/bytecode.toml `class`) -> the kinds its asset may be (the re-read's check)
GROUP_KINDS: Mapping[str, frozenset[str]] = {
    "picture": frozenset({"picture"}),
    "sound": frozenset({"clip", "stream"}),
    "movie": frozenset({"movie"}),
    "track": frozenset({"track"}),
    "menu": frozenset({"menu"}),
    "block": frozenset({"unit"}),
    "any": frozenset(KINDS),
}


class PackError(ConverterError):
    """A package that cannot be laid out or does not read back: an asset of no class or kind, two identities with one
    key, a reference to an asset the package does not hold, a field that does not hold its value."""


def piece_identity(k: int) -> str:
    """The identity of the interface layout's piece `k` (its picture is the ui class's asset k + 1)."""
    return f"piece:ui:{k}"


def sheet_identity(k: int) -> str:
    """The identity of the menus' art picture `k` (`uimenu.sheets`: the ui class's asset after the pieces' pictures)."""
    return f"sheet:ui:{k}"


def page_identity(page: int) -> str:
    """The identity of the font pack's atlas page `page`."""
    return f"page:{page}:"


def key(identity: str) -> int:
    return fnv1a64(identity.encode("ascii"))


@dataclass(frozen=True)
class Asset:
    """An asset of the package: its identity, class (`[pack] classes`), kind (`KINDS`, not the three the pack makes),
    its bytes given the pack's ids (a clip's partner, a movie's audio, a track's curves) and, for a smaller level of a
    picture's variant chain, the level it follows (the next larger: it takes the id after it)."""

    identity: str
    cls: str
    kind: str
    encode: Callable[[Ids], bytes]
    follows: str | None = None


@dataclass(frozen=True)
class UnitIn:
    """A unit of the script: its IR, its laid-out pages, its file's seen flags (its commands and command-less
    statements and where each flag is read, text.md section 7) and the assets a save at one of its resumable sites can
    name besides those it references (`ir.saves`, ruling LR-35)."""

    unit: ir.Unit
    pages: tuple[bc.Page, ...]
    seen: bc.Seen = field(default_factory=bc.Seen)
    saves: tuple[str, ...] = ()


Preloads = Callable[[Mapping[str, int]], Sequence[UnitIn]]


@dataclass(frozen=True)
class Script:
    """The script pack's contents besides the blocks' bytes: the units, every curve table the units and tracks name,
    the characters' identities in `VOICE_PLAY.character` order, the auto table (us per byte per auto-wait setting), the
    speed table (per text speed: glyph interval, fade-in, form feed, us), skip mode's frames per page, the pool floor
    the working-set check assumed, whether every op gets a site (an oracle build), and the plan that places the
    unit-block `PRELOAD`s (`preloads`: the units with them, given each unit's block size in whole sectors' bytes;
    None: the units as given), the call graph of the paths a session can take (`graph`, `ir.calls.Graph`: the
    whole-game replay's; None: every unit's calls, every unit a root) and the unit a new game starts at (`entry`, by
    name: the header's entry; always given)."""

    units: tuple[UnitIn, ...]
    curves: tuple[CurveTable, ...]
    characters: tuple[str, ...]
    auto_table: tuple[int, ...]
    speeds: tuple[tuple[int, int, int], ...]
    skip_frames_per_page: int
    pool_floor_blocks: int
    oracle: bool = False
    preloads: Preloads | None = None
    graph: calls.Graph | None = None
    entry: str = field(kw_only=True)
    extra_entry: str = field(default="", kw_only=True)  # the title's extra root, by name ("": none; ruling LR-210)
    extra_flag: int = field(default=0, kw_only=True)  # the global flag that shows it


@dataclass(frozen=True)
class Font:
    """The font pack's contents: the glyph table, its pages (T4 picture assets) and the glyph id of a glyph."""

    table: bytes
    pages: tuple[bytes, ...]
    glyph: Callable[[Face, Size, int], int]


@dataclass(frozen=True)
class Part:
    """A pack file as laid out: its head (the header with `package_id` and `header_crc32` zero, the index and the
    padding to the data) and its assets' makers and sizes, in index order (see the module text)."""

    name: str
    head: bytes
    makers: tuple[Callable[[], bytes], ...]
    sizes: tuple[int, ...]

    def chunks(self) -> Iterator[bytes]:
        """The file's bytes in pieces: the head, then each asset made and padded to its sector."""
        yield self.head
        for make, size in zip(self.makers, self.sizes, strict=True):
            data = make()
            if len(data) != size:
                raise PackError(f"pack {self.name}: an asset of {len(data)} bytes, laid out with {size}")
            yield data
            yield bytes(-size % SECTOR)


@dataclass(frozen=True)
class Package:
    """A laid-out package: every pack file by name (`Part`: made with `package_id` and `header_crc32` zero), per asset
    id its identity and kind (what the re-read checks the bytes against), its script's calls measured (`ir.calls`: the
    deepest stack, the most deferrals and block bytes at once) with the arena floor they give, and each unit block's
    bytes in the script arena (whole sectors, at the fixed point: what the unit-block plan was placed for)."""

    parts: Mapping[str, Part]
    identities: Mapping[int, str]
    kinds: Mapping[int, str]
    measured: calls.Measure = calls.NOTHING
    arena_floor: int = 0
    arena: Mapping[str, int] = field(default_factory=dict)
    entry: str = ""  # the new-game root's unit block identity, which the header's entry names (ruling LR-134)
    extra: str = ""  # the title's extra root's unit block identity, which the header's extra_entry names ("": none)

    def write(self, out: Path) -> dict[str, str]:
        """Every pack written into `out` one asset at a time; per file the SHA-256 of its bytes (the id and the header
        CRC still zero: the manifest's hash, ruling LR-4)."""
        hashes = {}
        for name, part in sorted(self.parts.items()):
            h = hashlib.sha256()
            with (out / name).open("wb") as f:
                for chunk in part.chunks():
                    f.write(chunk)
                    h.update(chunk)
            hashes[name] = h.hexdigest()
        return hashes

    @cached_property
    def files(self) -> Mapping[str, bytes]:
        """Every pack in memory, the id and the header CRC zero (a small package only: see the module text)."""
        return {name: b"".join(part.chunks()) for name, part in sorted(self.parts.items())}

    def stamped(self, package_id: bytes) -> dict[str, bytes]:
        """The packs in memory as written: the id and the header CRC in every header."""
        return {name: stamp(data, package_id) + data[HEADER:] for name, data in self.files.items()}


def stamp(data: bytes, package_id: bytes) -> bytes:
    """A pack's header with the package id and the header's CRC written in."""
    h = replace(gf.PackHeader.unpack(data), package_id=package_id, header_crc32=0)
    return replace(h, header_crc32=zlib.crc32(h.pack())).pack()


def asset_id(cls: str, index: int) -> int:
    return CLASSES[cls] << SHIFT | index


def _sectors(n: int) -> int:
    return -(-n // SECTOR)


def _arena(blocks: Mapping[str, bytes]) -> dict[str, int]:
    """Each unit block's bytes in the script arena: whole sectors."""
    return {n: _sectors(len(b)) * SECTOR for n, b in blocks.items()}


def _section(recs: Sequence[bytes]) -> bytes:
    data = b"".join(recs)
    return data + bytes(-len(data) % ALIGN)


def _past(name: str, u: ir.Unit, leads: Leads, sizes: Mapping[str, int]) -> list[tuple[int, str, bool]]:
    """The block `PRELOAD`s of unit `name` outside every lead-in of a `CALL` of the same callee, and its
    `PRELOAD_FOR`s (read for a callee's level, never taken by its own `CALL`s): (item, callee, read for a callee)."""
    entered: dict[str, list[int]] = {}
    for k, it in enumerate(u.body):
        if isinstance(it, ir.Op) and it.name == "CALL" and isinstance(it["unit"], ir.UnitRef):
            entered.setdefault(it["unit"].name, []).append(k)
    out = []
    for k, it in enumerate(u.body):
        if isinstance(it, ir.Op) and it.name in ("PRELOAD", "PRELOAD_FOR") and isinstance(it["asset"], ir.AssetRef):
            callee = ir.block_unit(it["asset"].identity)
            if callee is None or callee not in sizes:
                continue
            if it.name == "PRELOAD_FOR" or not any(k in leads(name, c) for c in entered.get(callee, ())):
                out.append((k, callee, it.name == "PRELOAD_FOR"))
    return out


def _held_at(u: ir.Unit, past: Sequence[tuple[int, str, bool]]) -> dict[int, set[str]]:
    """Per `CALL` item of `u`, the callees of the `PRELOAD`s of `past` whose blocks may still be held there: those from
    whose item the unit's flow reaches it passing no `CALL` of their own callee (which takes the block), no `RET` or
    `END`."""
    flow = Flow(u)
    out: dict[int, set[str]] = {}
    for k, callee, for_level in past:
        seen, todo = {k}, [k]
        while todo:
            x = todo.pop()
            it = u.body[x]
            if isinstance(it, ir.Op) and it.name == "CALL":
                out.setdefault(x, set()).add(callee)
                if not for_level and isinstance(it["unit"], ir.UnitRef) and it["unit"].name == callee:
                    continue  # its own CALL takes it (one read for a callee's level stays: under it, that level's)
            for y in flow.succ[x]:  # a RET or an END has none
                if y not in seen:
                    seen.add(y)
                    todo.append(y)
    return out


def holding(units: Mapping[str, ir.Unit], sizes: Mapping[str, int]) -> tuple[dict[str, int], dict[calls.Site, int]]:
    """The blocks the levels may hold read ahead past their `CALL`s' lead-ins (`ir.blocks`; a `PRELOAD` in a lead-in is
    always taken by its `CALL` before any other): per unit, the arena bytes of the distinct blocks its `PRELOAD`s
    outside every lead-in of a `CALL` of the same callee read (its level may hold them all at once), and per `CALL`
    (unit, source offset) those of them that may still be held when it runs (`_held_at`), which lie under its callee."""
    leads = Leads(units)
    held: dict[str, int] = {}
    parked: dict[calls.Site, int] = {}
    for name, u in units.items():
        past = _past(name, u, leads, sizes)
        if not past:
            continue
        held[name] = sum(sizes[c] for c in {c for _, c, _ in past})
        for x, cs in _held_at(u, past).items():
            it = u.body[x]
            assert isinstance(it, ir.Op) and isinstance(it["unit"], ir.UnitRef)
            site = (name, it.src if it.src is not None else -1)
            parked[site] = max(parked.get(site, 0), sum(sizes[c] for c in cs if c != it["unit"].name))
    return held, parked


def arena(script: Script, sizes: Mapping[str, int], deferrals: Mapping[calls.Site, int]) -> tuple[calls.Measure, int]:
    """The script's calls measured and the arena floor (see the module text) from the blocks' arena bytes, the blocks
    each level may hold past its lead-ins (`holding`) and each tail or terminal call's deferrals; a path the runtime's
    tables cannot hold fails."""
    units = {u.unit.name: u.unit for u in script.units}
    graph = script.graph if script.graph is not None else calls.static(units, sorted(units))
    held, parked = holding(units, sizes)
    m = calls.measure(graph, calls.modes(units.values()), sizes, deferrals, held, parked)
    bad = calls.limits(m)
    if bad:
        raise PackError("; ".join(bad))
    return m, m.resident + max(sizes.values(), default=0)


class _Layout:
    """The ids of a package's assets and the curve indices (see the module text)."""

    def __init__(
        self,
        script: Script,
        font: Font,
        assets: Sequence[Asset],
        texts: bool = False,
        strings: bool = False,
        pieces: int = 0,
        sheets: int = 0,
        gallery: bool = False,
    ) -> None:
        by_class: dict[str, list[str]] = {c: [] for c in CLASSES}
        self.kinds: dict[str, str] = {}
        for a in sorted(assets, key=lambda a: a.identity):
            if a.cls not in CLASSES or a.cls in ("script", "font", "text") or a.kind not in KINDS[MADE:]:
                raise PackError(f"asset {key(a.identity):016x}: class {a.cls!r} and kind {a.kind!r}")
            if a.identity in self.kinds:
                raise PackError(f"asset {key(a.identity):016x} given twice")
            self.kinds[a.identity] = a.kind
            by_class[a.cls].append(a.identity)
        self.smaller = _chains(assets, by_class)
        by_class["movie"].sort(key=lambda i: self.kinds[i] != "movie")  # stable: movies first, each part in key order
        names = sorted((u.unit.name for u in script.units), key=lambda n: key(ir.unit_block(n)))
        if len(set(names)) != len(names):
            raise PackError("two units of one name")
        by_class["script"] = [DIRECTORY, *(ir.unit_block(n) for n in names)]
        by_class["font"] = [GLYPHS, *(page_identity(i) for i in range(len(font.pages)))]
        art = [*(piece_identity(k) for k in range(pieces)), *(sheet_identity(k) for k in range(sheets))]
        by_class["ui"] = [LAYOUT, *art, *([GALLERY] if gallery else []), *by_class["ui"]]
        self.kinds[LAYOUT] = "layout"
        if gallery:
            self.kinds[GALLERY] = "gallery"
        self.kinds.update(dict.fromkeys(art, "picture"))
        self.kinds.update(dict.fromkeys(by_class["script"][1:], "unit") | {DIRECTORY: "directory", GLYPHS: "glyphs"})
        self.kinds.update(dict.fromkeys(by_class["font"][1:], "picture"))
        if strings and not texts:
            raise PackError("the save list's strings without the interface text block (the text class's asset 1)")
        if texts:
            by_class["text"] = [TEXTS, STRINGS] if strings else [TEXTS]
            self.kinds[TEXTS] = "texts"
        if strings:
            self.kinds[STRINGS] = "strings"
        self.by_class = by_class
        self.ids = {i: asset_id(c, n) for c, ids in by_class.items() for n, i in enumerate(ids)}
        seen: dict[int, str] = {}
        for identity in self.ids:
            if seen.setdefault(key(identity), identity) != identity:
                raise PackError(f"two asset identities share the key {key(identity):016x}")
        self.units = {n: i for i, n in enumerate(names)}
        tables = sorted({t.identity: t for t in script.curves if t.samples != LINEAR}.values(), key=lambda t: t.key)
        if len(tables) > CURVES_MAX:
            raise PackError(f"{len(tables)} curve tables, the curve type indexes {CURVES_MAX}")
        self.tables = tables
        self.curves = {t.identity: 0 for t in script.curves} | {t.identity: i + 1 for i, t in enumerate(tables)}

    def asset(self, identity: str | None) -> int:
        if identity is None:
            return 0
        if identity not in self.ids:
            raise PackError(f"a reference to asset {key(identity):016x}, which the package does not hold (INV-DATA-2)")
        return self.ids[identity]

    def unit(self, name: str) -> int:
        if name not in self.units:
            raise PackError(f"a call of unit {key(name):016x}, which the package does not hold (INV-DATA-2)")
        return self.units[name]

    def curve(self, identity: str) -> int:
        if identity not in self.curves:
            raise PackError(f"a reference to curve {key(identity):016x}, whose table was not given")
        return self.curves[identity]


def _directory(script: Script, lay: _Layout, blocks: Mapping[str, bytes], floor: int) -> bytes:
    units = sorted(script.units, key=lambda u: lay.units[u.unit.name])
    files = sorted(units, key=lambda u: u.unit.file_hash)
    file_index = {u.unit.name: i for i, u in enumerate(files)}
    firsts = seen_firsts(script)
    file_recs = []
    for u in files:
        rev = bytes.fromhex(u.unit.revision)
        file_recs.append(
            gf.ScriptFile(
                name_hash=u.unit.file_hash, revision=rev, unit=lay.units[u.unit.name], seen_first=firsts[u.unit.name]
            ).pack()
        )
    first = sum(len(u.seen.sites) for u in files)
    unit_recs = [
        gf.ScriptUnit(
            file=file_index[u.unit.name],
            block=lay.asset(ir.unit_block(u.unit.name)),
            block_bytes=len(blocks[u.unit.name]),
        ).pack()
        for u in units
    ]
    curve_recs = [
        gf.ScriptCurve(key=t.key, samples=b"".join(s.to_bytes(2, "little") for s in t.samples)).pack()
        for t in lay.tables
    ]
    char_recs = [gf.ScriptCharacter(key=key(c)).pack() for c in script.characters]
    if len(script.auto_table) != AUTO:
        raise PackError(f"an auto table of {len(script.auto_table)} entries, the header's has {AUTO}")
    auto = _section([v.to_bytes(4, "little") for v in script.auto_table])
    speeds = _section([gf.ScriptSpeed(glyph_us=a, fade_us=b, form_feed_us=c).pack() for a, b, c in script.speeds])
    body = b"".join(_section(s) for s in (file_recs, unit_recs, curve_recs, char_recs))
    at = len(_section([bytes(gf.ScriptHeader.FORMAT.size)])) + len(body)
    if units and script.entry not in lay.units:
        raise PackError("the new-game root is no unit of the script ([script.header] entry, ruling LR-134)")
    if script.extra_entry and (script.extra_entry not in lay.units or not 0 <= script.extra_flag < g.LIMITS["gflag"]):
        raise PackError("the title's extra root is no unit of the script, or its flag no global flag (ruling LR-210)")
    header = gf.ScriptHeader(
        units=len(units),
        files=len(files),
        curves=len(curve_recs),
        characters=len(char_recs),
        seen_bits=first,
        arena_floor=floor,
        pool_floor_blocks=script.pool_floor_blocks,
        auto_table_offset=at,
        speed_table_offset=at + len(auto),
        skip_frames_per_page=script.skip_frames_per_page,
        speeds=len(script.speeds),
        entry=lay.units.get(script.entry, 0),  # a script of no unit: none to name (the runtime refuses it)
        extra_entry=lay.units[script.extra_entry] if script.extra_entry else gf.SCRIPT_HEADER_EXTRA_NONE,
        extra_flag=script.extra_flag if script.extra_entry else 0,
    )
    return _section([header.pack()]) + body + auto + speeds


def _chains(assets: Sequence[Asset], by_class: dict[str, list[str]]) -> dict[str, int]:
    """Each class's identities put in id order (see the module text: by key, a variant chain's levels consecutive after
    its first) and per picture the levels of its chain after it; a level that follows no picture of its class, or two
    levels that follow one, fail."""
    given = {a.identity: a for a in assets}
    after: dict[str, str] = {}
    for a in assets:
        if a.follows is None:
            continue
        up = given.get(a.follows)
        if up is None or up.cls != a.cls or up.kind != "picture" or a.kind != "picture":
            raise PackError(f"asset {key(a.identity):016x} follows {key(a.follows):016x}, no picture of its class")
        if after.setdefault(a.follows, a.identity) != a.identity:
            raise PackError(f"two levels follow asset {key(a.follows):016x}")
    smaller: dict[str, int] = {}
    for c, identities in by_class.items():
        order: list[str] = []
        for first in sorted((i for i in identities if given[i].follows is None), key=key):
            chain = [first]
            while chain[-1] in after:
                chain.append(after[chain[-1]])
            smaller |= {level: len(chain) - 1 - k for k, level in enumerate(chain)}
            order += chain
        if len(order) != len(identities):
            raise PackError(f"class {c}: a variant chain without its first level")
        by_class[c] = order
    return smaller


def _meta(kind: str, data: bytes, smaller: int = 0) -> int:
    if kind == "picture":
        h = gf.AssetPicture.unpack(data)
        if smaller > gf.PACK_INDEX_ENTRY_PICTURE_SMALLER_MAX or h.stored_scale >> (32 - SCALE_AT):
            raise PackError(
                f"a picture of {smaller} smaller levels at scale {h.stored_scale} its index entry cannot say"
            )
        return h.format | smaller << SMALLER_AT | h.stored_scale << SCALE_AT
    if kind == "clip":
        return gf.AssetClip.unpack(data).granules
    if kind == "unit":
        return _sectors(len(data))
    return 0


def _packs(cls: str, items: Sequence[tuple[str, Callable[[], bytes], int]], part_max: int) -> dict[str, Part]:
    """The pack files of one class: its assets (kind, maker and a picture's smaller levels) in id order, split into
    parts below `part_max` bytes; each asset made once here for its size and index entry (see the module text)."""
    sized: list[tuple[Callable[[], bytes], int, int]] = []
    for kind, make, smaller in items:
        data = make()
        sized.append((make, len(data), _meta(kind, data, smaller)))
        del data
    parts: list[list[tuple[Callable[[], bytes], int, int]]] = [[]]
    size = 0
    for it in sized:
        need = _sectors(it[1]) * SECTOR
        if parts[-1] and size + need > part_max:
            parts.append([])
            size = 0
        parts[-1].append(it)
        size += need
    out, first = {}, 0
    for part, assets in enumerate(parts):
        index_at = HEADER
        data_at = _sectors(index_at + ENTRY * len(assets)) * SECTOR
        entries, size = [], 0
        for _, n, meta in assets:
            entries.append(gf.PackIndexEntry(sector=size // SECTOR, size=n, meta=meta).pack())
            size += _sectors(n) * SECTOR
        index = b"".join(entries)
        if data_at + size > gf.META_FAT32_MAX_FILE:
            raise PackError(f"a {cls} pack part of {data_at + size} bytes passes FAT32's limit")
        header = gf.PackHeader(
            class_=CLASSES[cls],
            part=part,
            asset_first=first,
            asset_count=len(assets),
            index_offset=index_at,
            data_offset=data_at,
            package_id=bytes(16),
            index_crc32=zlib.crc32(index),
            header_crc32=0,
        )
        name = gf.PACK_FILE_NAME.format(**{"class": cls, "part": part})
        head = header.pack() + index + bytes(data_at - index_at - len(index))
        out[name] = Part(name, head, tuple(m for m, _, _ in assets), tuple(n for _, n, _ in assets))
        first += len(assets)
    return out


def _blocks(script: Script, resolver: bc.Resolver) -> tuple[Script, dict[str, bytes], dict[calls.Site, int]]:
    """The script with its unit-block `PRELOAD`s placed, its blocks and each tail or terminal call's deferrals, at the
    fixed point (see the module text)."""
    deferrals: dict[calls.Site, int] = {}

    def encode(units: Sequence[UnitIn]) -> dict[str, bytes]:
        out = {}
        deferrals.clear()
        for u in units:
            b = bc.block(u.unit, u.pages, resolver, seen=u.seen, oracle=script.oracle, saves=u.saves)
            out[u.unit.name] = b.data
            deferrals.update(((u.unit.name, src), n) for src, n in b.deferrals)
        return out

    blocks = encode(script.units)
    if script.preloads is None:
        return script, blocks, deferrals
    for _ in range(ROUNDS):
        sizes = _arena(blocks)
        units = tuple(script.preloads(sizes))
        if sorted(u.unit.name for u in units) != sorted(sizes):
            raise PackError("the preload plan returned other units than it was given")
        blocks = encode(units)
        if _arena(blocks) == sizes:
            return replace(script, units=units), blocks, deferrals
    raise PackError(f"the unit blocks' sizes do not settle within {ROUNDS} placements of their PRELOADs")


def ui_arena(texts: int, strings: int, characters: int) -> int:
    """The bytes ui's arena holds once the session's ui is up (app.c `text_asset`, ui.c `us_ui_init`, ui_config.c): the
    interface text block of `texts` bytes and the save list's strings of `strings` bytes, each a DMA buffer of whole
    granules (`runtime.mem.params.dma_align_bytes`), ui's two buffers of a page's glyph records (the run it draws and
    the choice's options: `runtime.text.params.page_glyphs_max` records each) and the voice mutes' bits of `characters`
    characters, every take rounded up to the granule (an upper bound of the arena's alignment between them)."""
    granule = params.RUNTIME_MEM_PARAMS_DMA_ALIGN_BYTES
    records = params.RUNTIME_TEXT_PARAMS_PAGE_GLYPHS_MAX * gf.TextGlyph.FORMAT.size
    takes = (texts, strings, records, records, -(-characters // 8))
    return sum(-(-n // granule) * granule for n in takes)


def art_bytes(layout: bytes, pieces: Sequence[bytes]) -> int:
    """The bytes ui's arena holds for the interface (app.c `art`): the layout table and each piece's picture, each a
    DMA buffer of whole granules."""
    granule = params.RUNTIME_MEM_PARAMS_DMA_ALIGN_BYTES
    return sum(-(-len(b) // granule) * granule for b in (layout, *pieces))


# the gallery's maker (`uigallery.definition`): given an identity's asset id (a music the package lacks: 0), a unit's
# index and a command's global seen bit (None: no command of its file), the [ui.gallery] asset
GalleryMaker = Callable[[Callable[[str | None], int], Callable[[str], int], Callable[[str, int], int | None]], bytes]


@dataclass(frozen=True)
class Interface:
    """The ui class's own assets: the interface layout (`uiart`, its asset 0), its pieces' pictures, the menus' art
    sheets and the gallery's thumbnail sheets after them (`uimenu`, `uigallery`), and the gallery's definition's maker
    (its asset after the sheets; None: no gallery)."""

    layout: bytes = EMPTY_LAYOUT
    pieces: Sequence[bytes] = ()
    sheets: Sequence[bytes] = ()
    gallery: GalleryMaker | None = None


def seen_firsts(script: Script) -> dict[str, int]:
    """Each unit's first seen bit: its file's (`[script.file]` seen_first), the files in name-hash order, each counting
    its seen flags (`_directory`'s order)."""
    out, first = {}, 0
    for u in sorted(script.units, key=lambda u: u.unit.file_hash):
        out[u.unit.name] = first
        first += len(u.seen.sites)
    return out


def _gallery(make: GalleryMaker, script: Script, lay: _Layout) -> bytes:
    """The gallery's definition made with the pack's ids, unit indices and seen bits, within ui's gallery room."""
    firsts = seen_firsts(script)
    sites = {u.unit.name: u.seen.sites for u in script.units}

    def bit(unit: str, src: int) -> int | None:
        own = sites.get(unit, ())
        k = bisect.bisect_left(own, src)
        return firsts[unit] + k if k < len(own) and own[k] == src else None

    def asset(identity: str | None) -> int:
        return lay.ids.get(identity, 0) if identity is not None else 0

    data = make(asset, lay.unit, bit)
    granule = params.RUNTIME_MEM_PARAMS_DMA_ALIGN_BYTES
    if -(-len(data) // granule) * granule > params.RUNTIME_UI_PARAMS_GALLERY_BYTES:
        raise PackError(
            f"the gallery's definition of {len(data)} bytes is larger than ui's gallery room "
            f"(runtime.ui.params.gallery_bytes {params.RUNTIME_UI_PARAMS_GALLERY_BYTES})"
        )
    return data


def build(
    script: Script,
    font: Font,
    assets: Sequence[Asset],
    *,
    texts: bytes | None = None,
    strings: bytes | None = None,
    interface: Interface = Interface(),
    part_max: int = PART_MAX,
) -> Package:
    """The package of a script, a font and the assets, with the interface text block `texts` (`uitext.block`), the
    save list's strings `strings` (`savestrings.block`) and the ui class's own assets `interface` (the layout and its
    pieces' pictures, `uiart.assets`; the sheets; the gallery's maker; see the module text)."""
    need = ui_arena(len(texts or b""), len(strings or b""), len(script.characters))
    if need > params.RUNTIME_UI_PARAMS_TEXTS_BYTES:
        raise PackError(
            f"ui's arena's part of {params.RUNTIME_UI_PARAMS_TEXTS_BYTES} bytes for its texts (runtime.ui.params "
            f"texts_bytes) cannot hold the interface texts and the save list's strings: {need} bytes with ui's own "
            "buffers"
        )
    layout, pieces, sheets, gallery = interface.layout, interface.pieces, interface.sheets, interface.gallery
    if gf.UiLayout.unpack(layout).count != len(pieces):
        raise PackError(
            f"an interface layout of {gf.UiLayout.unpack(layout).count} pieces given {len(pieces)} pictures"
        )
    art = art_bytes(layout, pieces)
    if art > params.RUNTIME_UI_PARAMS_ART_BYTES:
        raise PackError(
            f"ui's arena's art room of {params.RUNTIME_UI_PARAMS_ART_BYTES} bytes (runtime.ui.params.art bytes) cannot "
            f"hold the interface layout and its pieces: {art} bytes"
        )
    lay = _Layout(
        script, font, assets, texts is not None, strings is not None, len(pieces), len(sheets), gallery is not None
    )
    resolver = bc.Resolver(lay.asset, lay.unit, lay.curve, font.glyph)
    script, blocks, deferrals = _blocks(script, resolver)
    sizes = _arena(blocks)
    measured, floor = arena(script, sizes, deferrals)
    ids = Ids(lay.asset, lay.curve)
    made: dict[str, bytes] = {DIRECTORY: _directory(script, lay, blocks, floor), GLYPHS: font.table}
    made |= {ir.unit_block(n): b for n, b in blocks.items()}
    made |= {page_identity(i): p for i, p in enumerate(font.pages)}
    if texts is not None:
        made[TEXTS] = texts
    if strings is not None:
        made[STRINGS] = strings
    made[LAYOUT] = layout
    made |= {piece_identity(k): b for k, b in enumerate(pieces)}
    made |= {sheet_identity(k): b for k, b in enumerate(sheets)}
    if gallery is not None:
        made[GALLERY] = _gallery(gallery, script, lay)
    encoders = {a.identity: a.encode for a in assets}

    def maker(identity: str) -> Callable[[], bytes]:
        if identity in made:
            data = made[identity]
            return lambda: data
        encode = encoders[identity]
        return lambda: encode(ids)

    parts: dict[str, Part] = {}
    for cls, identities in sorted(lay.by_class.items()):
        parts |= _packs(cls, [(lay.kinds[i], maker(i), lay.smaller.get(i, 0)) for i in identities], part_max)
    return Package(
        dict(sorted(parts.items())),
        {v: k for k, v in lay.ids.items()},
        {lay.ids[i]: k for i, k in lay.kinds.items()},
        measured,
        floor,
        sizes,
        ir.unit_block(script.entry) if script.units else "",
        ir.unit_block(script.extra_entry) if script.extra_entry else "",
    )
