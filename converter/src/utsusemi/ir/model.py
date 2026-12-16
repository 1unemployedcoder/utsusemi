# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The IR (docs/design/subsystems/converter.md sections 1 and 3): units of ops whose vocabulary is the
bytecode's own (spec/bytecode.toml through the generated utsusemi.gen.ops: op names, operand names and
operand types), with symbolic operands where the back end resolves them later.

- Symbolic operands: an asset by its identity string (formats.toml `[key.asset]`, ADR-0090), a text unit
  by its id, a label of the unit, a unit by its name, a curve by its identity (formats.toml `[key.curve]`:
  the key is the FNV-1a 64 of it; never an index). Tagged values and variables are `Val`. Everything else
  is the integer the bytecode word carries, checked against its type as the generated validator checks it.
- A unit is one source scenario file (script.md section 2): its name, the FNV-1a 64 of the name, the
  revision (the first 8 bytes of the SHA-256 of the decoded source, as hex) and its body: ops, labels and
  batches. Every op carries the offset of the source command it came from (`src`), so a site key
  (formats.toml `[key.site]`, ADR-0017) exists for every op whose kind has one.
- A batch is a full-screen transition's commit with the slot a later pass fills (ADR-0044): the `CAMERA`
  of the framing (wave 4). The changes staged before it stay in place in the body with their `staged`
  flag; the particle and rain layers' deletion is the commit's own (its doc: a full-screen transition
  deletes them with its batch, after its clear), not a slot (ruling W3-R38).
- A unit's pair table (formats.toml `[unit.pair]`, render.md section 9): the cross-fading pairs `ir.xfade`
  foresaw for the unit's ops, each with its method and difference box, sorted by (old, new) picture.
- A unit's variant table (formats.toml `[unit.variant]`, render.md section 8.1): the diffused variant `ir.prerender`
  gives each picture its diffusions show at each step, sorted by (picture, step), one entry each.
- No numeric encoding happens here (that is `psp.bytecode`): a dump is JSON for inspection (`to_json`,
  `from_json`), written outside the repository.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import cast

from ..common import ConverterError, JsonObject, JsonValue, fnv1a64
from ..gen import ops as g


class IrError(ConverterError):
    """An IR op or unit that breaks the bytecode's vocabulary or the IR's own rules, with the op and where."""


# ---- symbolic operands -----------------------------------------------------------------------------------


@dataclass(frozen=True, order=True)
class AssetRef:
    """An asset by its identity string (formats.toml `[key.asset]`: `src:<archive>/<entry>:<hash>` for a
    source asset, `<kind>:<parameters>:<source keys>` for a derived one)."""

    identity: str

    @property
    def key(self) -> int:
        return fnv1a64(self.identity.encode("ascii"))


@dataclass(frozen=True, order=True)
class TextRef:
    """A text unit by its id (the text pass attaches the text, the layout pass makes it pages)."""

    unit: str


@dataclass(frozen=True, order=True)
class LabelRef:
    """A label of the same unit (a `Label` item of its body)."""

    name: str


@dataclass(frozen=True, order=True)
class UnitRef:
    """A unit by its name (`CALL`)."""

    name: str


@dataclass(frozen=True, order=True)
class CurveRef:
    """A curve by its identity (formats.toml `[key.curve]`: the key is the FNV-1a 64 of the identity)."""

    identity: str

    @property
    def key(self) -> int:
        return fnv1a64(self.identity.encode("ascii"))


VAL_PAYLOAD_BITS = 28  # spec/bytecode.toml [types] val: kind (bits 28..31) | payload (bits 0..27)


@dataclass(frozen=True, order=True)
class Val:
    """A tagged value (`val`) or variable (`var`): an immediate, a flag, a work word, a register or a
    read-only system value."""

    kind: g.ValKind
    payload: int

    @property
    def word(self) -> int:
        return int(self.kind) << VAL_PAYLOAD_BITS | self.payload


def imm(v: int) -> Val:
    return Val(g.ValKind.IMM, v)


Symbol = AssetRef | TextRef | LabelRef | UnitRef | CurveRef
Value = int | Val | Symbol | tuple[TextRef, ...] | None

# the operand types whose value is symbolic, and the class it must be (None allowed where the type has a
# "none": asset 0, text 0xFFFFFFFF)
_SYMBOLIC: dict[str, tuple[type, bool]] = {
    "asset": (AssetRef, True),
    "text": (TextRef, True),
    "label": (LabelRef, False),
    "unit": (UnitRef, False),
    "curve": (CurveRef, False),
}


def spec_of(name: str) -> g.OpSpec:
    """The generated spec of an op by name; an unknown op fails."""
    spec = _SPECS.get(name)
    if spec is None:
        raise IrError(f"unknown op {name!r} (spec/bytecode.toml)")
    return spec


_SPECS: dict[str, g.OpSpec] = {cls.SPEC.name: cls.SPEC for cls in g.OPS.values()}


def _check_val(v: object, writable: bool, where: str) -> None:
    if not isinstance(v, Val):
        raise IrError(f"{where}: {v!r} is not a tagged value")
    limit = g.VAL_LIMITS.get(v.kind)
    if writable and v.kind not in g.WRITABLE:
        raise IrError(f"{where}: {v.kind.name} is not a writable variable")
    if limit is not None and not 0 <= v.payload < limit:
        raise IrError(f"{where}: {v.kind.name} index {v.payload} outside 0..{limit - 1}")
    if v.kind == g.ValKind.SYS and v.payload not in g.SYS_VALUES:
        raise IrError(f"{where}: system value {v.payload} does not exist")
    if v.kind == g.ValKind.IMM and not 0 <= v.payload < 1 << VAL_PAYLOAD_BITS:
        raise IrError(f"{where}: immediate {v.payload} does not fit the {VAL_PAYLOAD_BITS}-bit payload")


def _check_int(o: g.Operand, v: object, where: str) -> None:
    if not isinstance(v, int) or isinstance(v, bool):
        raise IrError(f"{where}: {v!r} is not an integer ({o.type})")
    lo, hi = (-(1 << 31), (1 << 31) - 1) if o.signed else (0, (1 << 32) - 1)
    if o.kind == "range":
        lo, hi = o.lo, o.hi
    ok = lo <= v <= hi
    if o.kind == "enum":
        ok = v in g.ENUMS[o.ref]
    elif o.kind == "flags":
        ok = v >= 0 and v & ~g.FLAG_MASKS[o.ref] == 0
    elif o.kind == "target":
        ok = 0 <= v < g.LIMITS["objects"] or v in g.TARGETS
    if not ok:
        raise IrError(f"{where}: {v} is outside its type {o.type}")


def check_operand(op: str, o: g.Operand, v: object) -> None:
    """One operand value against its spec type (symbolic types by class, the rest as the decoder checks)."""
    where = f"{op}.{o.name}"
    sym = _SYMBOLIC.get(o.type)
    if sym is not None:
        cls, none_ok = sym
        if not (isinstance(v, cls) or (v is None and none_ok)):
            raise IrError(f"{where}: {v!r} is not a {cls.__name__}{' or None' if none_ok else ''} ({o.type})")
    elif o.kind in ("val", "var"):
        _check_val(v, o.kind == "var", where)
    else:
        _check_int(o, v, where)


# ---- ops, labels, batches ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Op:
    """One op: its name, its operands in the spec's order (a list op's items last, as one tuple) and the
    source offset of the command it came from (None for an op no source command made)."""

    name: str
    args: tuple[Value, ...]
    src: int | None = None

    def __post_init__(self) -> None:
        spec = spec_of(self.name)
        want = len(spec.fixed) + (1 if spec.list_name else 0)
        if len(self.args) != want:
            raise IrError(f"{self.name}: {len(self.args)} operands, the spec has {want}")
        for o, v in zip(spec.fixed, self.args, strict=False):
            check_operand(self.name, o, v)
        if spec.list_name:
            items = self.args[-1]
            count = self.args[[o.name for o in spec.fixed].index(spec.count_name)]
            if not isinstance(items, tuple) or not all(isinstance(i, TextRef) for i in items):
                raise IrError(f"{self.name}.{spec.list_name}: not a tuple of {spec.list_type} references")
            if count != len(items):
                raise IrError(f"{self.name}.{spec.count_name} = {count}, {len(items)} items")
        if self.src is not None and not 0 <= self.src < 1 << 32:
            raise IrError(f"{self.name}: source offset {self.src} does not fit u32")

    @property
    def spec(self) -> g.OpSpec:
        return spec_of(self.name)

    def __getitem__(self, operand: str) -> Value:
        names = [o.name for o in self.spec.fixed]
        if operand in names:
            return self.args[names.index(operand)]
        if operand == self.spec.list_name:
            return self.args[-1]
        raise IrError(f"{self.name} has no operand {operand!r}")

    def symbols(self) -> Iterator[Symbol]:
        for v in self.args:
            if isinstance(v, tuple):
                yield from v
            elif isinstance(v, AssetRef | TextRef | LabelRef | UnitRef | CurveRef):
                yield v


def op(name: str, at: int | None = None, /, **operands: Value) -> Op:
    """An op from its operands by name, `at` the source offset of its command (a name Python reserves takes
    a trailing underscore, as in utsusemi.gen.ops); an operand missing or unknown fails."""
    spec = spec_of(name)
    names = [o.name for o in spec.fixed] + ([spec.list_name] if spec.list_name else [])
    given = {k[:-1] if k.endswith("_") and k[:-1] in names else k: v for k, v in operands.items()}
    unknown = sorted(set(given) - set(names))
    missing = [n for n in names if n not in given]
    if unknown or missing:
        raise IrError(f"{name}: unknown operands {unknown}, missing {missing}")
    return Op(name, tuple(given[n] for n in names), at)


@dataclass(frozen=True)
class Label:
    """A jump target inside a unit."""

    name: str


def unit_block(name: str) -> str:
    """The identity of a unit's block, an asset of the script class (ADR-0090's grammar: `unit:<unit name>:`) that a
    `PRELOAD` ahead of the `CALL` entering the unit names (ruling LR-4; the back end's `psp.bytecode` encodes it)."""
    return f"unit:{name}:"


def block_unit(identity: str) -> str | None:
    """The unit whose block an asset identity names (`unit_block`'s inverse), None for any other asset."""
    if identity.startswith("unit:") and identity.endswith(":") and len(identity) > 6:
        return identity[5:-1]
    return None


COMMITS = ("COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE", "COMMIT_NOW")


@dataclass(frozen=True)
class Batch:
    """A commit with its slot (ADR-0044, render.md section 3.1): the commit op and the staged `CAMERA` the
    framing pass gives it (wave 4)."""

    commit: Op
    camera: Op | None = None

    def __post_init__(self) -> None:
        if self.commit.name not in COMMITS:
            raise IrError(f"a batch commits with {self.commit.name}, not one of {COMMITS}")
        if self.camera is not None and (
            self.camera.name != "CAMERA" or not _flag(self.camera, "flags") & g.CameraFlags.STAGED
        ):
            raise IrError("a batch's camera slot holds a staged CAMERA")

    def ops(self) -> Iterator[Op]:
        """Its ops in the order they run: the staged camera, then the commit."""
        if self.camera is not None:
            yield self.camera
        yield self.commit


def _flag(o: Op, name: str) -> int:
    v = o[name]
    return v if isinstance(v, int) else 0


Item = Op | Label | Batch

# formats.toml [unit.pair] method: GE two-pass, GE coverage box, the approximation old over new, new over old
PAIR_METHODS = (0, 1, 2, 3)
X_METHODS = (2, 3)  # the approximation's two orders (render.md section 9, class X)


@dataclass(frozen=True, order=True)
class Variant:
    """A variant table entry (formats.toml `[unit.variant]`, render.md section 8.1): the picture, the `DIFFUSE` step
    and the diffused variant the scene draws for it at that step."""

    asset: AssetRef
    step: int
    variant: AssetRef


@dataclass(frozen=True, order=True)
class Pair:
    """A pair table entry (formats.toml `[unit.pair]`, render.md section 9): the old and the new picture, the method
    (0 the GE two-pass composite of identical alpha, 1 the GE coverage composite of the difference box, 2 the listed
    approximation with the old picture over the new one, 3 with the new picture over the old one), for method 1 the box
    in swizzle blocks of the pair's lattice at its stored scale, counted from the lattice's column 0 (x0, y0, x1, y1,
    the last two exclusive; zero otherwise), and the approximation's order the pair takes when the GE remedy moves it
    to class X or its pictures are off one lattice (`x_method`, 2 or 3: pass 8's choice from the pictures,
    `ir.xfade.compare`)."""

    old: AssetRef
    new: AssetRef
    method: int
    box: tuple[int, int, int, int] = (0, 0, 0, 0)
    x_method: int = 2

    def __post_init__(self) -> None:
        if self.method not in PAIR_METHODS:
            raise IrError(f"a pair's method {self.method} is not one of {PAIR_METHODS}")
        if self.x_method not in X_METHODS or (self.method in X_METHODS and self.method != self.x_method):
            raise IrError(f"a pair's approximation order {self.x_method} is not one of {X_METHODS} or not its method")
        x0, y0, x1, y1 = self.box
        if self.method == 1 and not (x0 < x1 and y0 < y1):
            raise IrError(f"a difference box {self.box} that holds no block")
        if self.method != 1 and self.box != (0, 0, 0, 0):
            raise IrError("a box on a pair whose method has none")


# formats.toml [key.site] `kind`: the op kind class of a site key (doc of the field; checked by the tests); a `CALL`'s
# site keys the return point after it (kind 7, a save's call stack, ruling LR-35); a `BACKLOG_ADD` keys its backlog
# line as a message does (kind 1), so a loaded backlog finds the line again (ruling LR-53)
SITE_KINDS: Mapping[str, int] = {
    "MSG": 1,
    "BACKLOG_ADD": 1,
    "CHOICE": 2,
    "MENU": 3,
    "WAIT": 4,
    "WAIT_CLICK": 5,
    "SAVE_INFO": 6,
    "CALL": 7,
}


@dataclass(frozen=True, order=True)
class SiteKey:
    """formats.toml `[key.site]`: (file, revision, src, kind) - no sub-index, no table index (ADR-0017)."""

    file: int
    revision: str
    src: int
    kind: int


# ---- units -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Unit:
    """One source scenario file's ops (script.md section 2)."""

    name: str
    revision: str  # the first 8 bytes of the SHA-256 of the decoded source, lowercase hex
    body: tuple[Item, ...]
    pairs: tuple[Pair, ...] = ()  # the pair table (`ir.xfade`)
    variants: tuple[Variant, ...] = ()  # the variant table (`ir.prerender`)
    file_hash: int = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "file_hash", fnv1a64(self.name.lower().encode("ascii")))
        if len(self.revision) != 16 or any(c not in "0123456789abcdef" for c in self.revision):
            raise IrError(f"unit {self.name}: revision {self.revision!r} is not 16 lowercase hex digits")
        check_unit(self)

    def ops(self) -> Iterator[Op]:
        """Every op of the body in order, a batch's ops where the batch stands."""
        for it in self.body:
            if isinstance(it, Op):
                yield it
            elif isinstance(it, Batch):
                yield from it.ops()

    def curves(self) -> tuple[CurveRef, ...]:
        """The unit's curve-table references, sorted by identity."""
        return tuple(sorted({s for o in self.ops() for s in o.symbols() if isinstance(s, CurveRef)}))

    def site_key(self, o: Op) -> SiteKey | None:
        """The site key of an op whose kind has one (formats.toml [key.site]), else None."""
        kind = SITE_KINDS.get(o.name)
        if kind is None or o.src is None:
            return None
        return SiteKey(self.file_hash, self.revision, o.src, kind)


def check_unit(u: Unit) -> None:
    """The IR's own rules: labels defined once and every label reference defined; every op that has a site
    kind carries its source offset; at most one op with a site kind per source command (INV-SCR-5: the runtime finds a
    site by its source offset alone, `[unit.site]`); the pair table sorted by (old, new), each pair once; the variant
    table sorted by (picture, step), each once."""
    vkeys = [(v.asset, v.step) for v in u.variants]
    if vkeys != sorted(set(vkeys)):
        raise IrError(f"unit {u.name}: the variant table is not sorted by (picture, step) with each once")
    keys = [(p.old, p.new) for p in u.pairs]
    if keys != sorted(set(keys)):
        raise IrError(f"unit {u.name}: the pair table is not sorted by (old, new) with each pair once")
    labels = [it.name for it in u.body if isinstance(it, Label)]
    dup = sorted({n for n in labels if labels.count(n) > 1})
    if dup:
        raise IrError(f"unit {u.name}: labels defined twice: {dup}")
    sited: set[int | None] = set()
    for o in u.ops():
        for s in o.symbols():
            if isinstance(s, LabelRef) and s.name not in labels:
                raise IrError(f"unit {u.name}: {o.name} at {o.src} jumps to undefined label {s.name!r}")
        if o.name in SITE_KINDS and o.src is None:
            raise IrError(f"unit {u.name}: {o.name} without its source offset (no site key)")
        if o.name in SITE_KINDS:
            if o.src in sited:
                raise IrError(f"unit {u.name}: source command at {o.src:#x} yields two ops with a site")
            sited.add(o.src)


# ---- JSON for inspection dumps ---------------------------------------------------------------------------


def _value_json(v: Value) -> JsonValue:
    if isinstance(v, bool) or v is None or isinstance(v, int):
        return v
    if isinstance(v, Val):
        return {"val": v.kind.name.lower(), "n": v.payload}
    if isinstance(v, tuple):
        return [_value_json(x) for x in v]
    tag = {AssetRef: "asset", TextRef: "text", LabelRef: "label", UnitRef: "unit", CurveRef: "curve"}[type(v)]
    return {tag: _symbol_text(v)}


def _symbol_text(v: Symbol) -> str:
    if isinstance(v, AssetRef | CurveRef):
        return v.identity
    if isinstance(v, TextRef):
        return v.unit
    return v.name


def op_json(o: Op) -> JsonObject:
    spec = o.spec
    names = [x.name for x in spec.fixed] + ([spec.list_name] if spec.list_name else [])
    return {"op": o.name, "src": o.src, "args": {n: _value_json(v) for n, v in zip(names, o.args, strict=True)}}


def item_json(it: Item) -> JsonObject:
    if isinstance(it, Label):
        return {"label": it.name}
    if isinstance(it, Batch):
        return {
            "batch": {
                "commit": op_json(it.commit),
                "camera": op_json(it.camera) if it.camera is not None else None,
            }
        }
    return op_json(it)


def to_json(u: Unit) -> JsonObject:
    """A unit as a JSON document (an inspection dump; outside the repository, it names the file)."""
    doc: JsonObject = {
        "name": u.name,
        "file_hash": f"{u.file_hash:016x}",
        "revision": u.revision,
        "body": [item_json(it) for it in u.body],
    }
    if u.pairs:
        doc["pairs"] = [[p.old.identity, p.new.identity, p.method, list(p.box), p.x_method] for p in u.pairs]
    if u.variants:
        doc["variants"] = [[v.asset.identity, v.step, v.variant.identity] for v in u.variants]
    return doc


_SYMBOL_TAGS: dict[str, type] = {"asset": AssetRef, "text": TextRef, "label": LabelRef, "unit": UnitRef}


def _value_from(v: JsonValue, where: str) -> Value:
    if v is None or (isinstance(v, int) and not isinstance(v, bool)):
        return v
    if isinstance(v, list):
        return tuple(_text_from(x, where) for x in v)
    if isinstance(v, dict) and len(v) == 2 and isinstance(v.get("val"), str) and isinstance(v.get("n"), int):
        try:
            kind = g.ValKind[str(v["val"]).upper()]
        except KeyError:
            raise IrError(f"{where}: unknown value kind {v['val']!r}") from None
        return Val(kind, cast(int, v["n"]))
    if isinstance(v, dict) and len(v) == 1:
        ((tag, text),) = v.items()
        if isinstance(text, str):
            if tag == "curve":
                return CurveRef(text)
            if tag in _SYMBOL_TAGS:
                ref: Value = _SYMBOL_TAGS[tag](text)
                return ref
    raise IrError(f"{where}: not an IR operand: {v!r}")


def _text_from(v: JsonValue, where: str) -> TextRef:
    x = _value_from(v, where)
    if not isinstance(x, TextRef):
        raise IrError(f"{where}: a list item is not a text reference")
    return x


def op_from_json(d: JsonValue) -> Op:
    if not isinstance(d, dict) or not isinstance(d.get("op"), str) or not isinstance(d.get("args"), dict):
        raise IrError(f"not an IR op: {d!r}")
    name = str(d["op"])
    src = d.get("src")
    if src is not None and not isinstance(src, int):
        raise IrError(f"{name}: source offset {src!r}")
    args = cast(dict[str, JsonValue], d["args"])
    return op(name, src, **{k: _value_from(v, f"{name}.{k}") for k, v in args.items()})


def item_from_json(d: JsonValue) -> Item:
    if isinstance(d, dict) and set(d) == {"label"} and isinstance(d["label"], str):
        return Label(d["label"])
    if isinstance(d, dict) and set(d) == {"batch"} and isinstance(d["batch"], dict):
        b = d["batch"]
        if set(b) != {"commit", "camera"}:
            raise IrError(f"not an IR batch: {b!r}")
        cam = b.get("camera")
        return Batch(op_from_json(b.get("commit")), op_from_json(cam) if cam is not None else None)
    return op_from_json(d)


def from_json(d: JsonValue) -> Unit:
    """The unit of a dump (to_json), checked as it is built."""
    if not isinstance(d, dict) or not isinstance(d.get("body"), list):
        raise IrError("not an IR unit document")
    name, rev = d.get("name"), d.get("revision")
    if not isinstance(name, str) or not isinstance(rev, str):
        raise IrError("an IR unit document without its name and revision")
    pairs = tuple(_pair_from(x) for x in cast(list[JsonValue], d.get("pairs", [])))
    variants = tuple(_variant_from(x) for x in cast(list[JsonValue], d.get("variants", [])))
    u = Unit(name, rev, tuple(item_from_json(x) for x in cast(list[JsonValue], d["body"])), pairs, variants)
    if d.get("file_hash") != f"{u.file_hash:016x}":
        raise IrError(f"unit {name}: the file hash of the dump is not the name's")
    return u


def _variant_from(d: JsonValue) -> Variant:
    if not (isinstance(d, list) and len(d) == 3 and isinstance(d[0], str) and isinstance(d[1], int)):
        raise IrError(f"not a variant table entry: {d!r}")
    if not isinstance(d[2], str):
        raise IrError(f"not a variant table entry: {d!r}")
    return Variant(AssetRef(d[0]), d[1], AssetRef(d[2]))


def _pair_from(d: JsonValue) -> Pair:
    if not (isinstance(d, list) and len(d) == 5 and isinstance(d[0], str) and isinstance(d[1], str)):
        raise IrError(f"not a pair table entry: {d!r}")
    box = d[3]
    if not (isinstance(d[2], int) and isinstance(box, list) and len(box) == 4 and all(isinstance(v, int) for v in box)):
        raise IrError(f"not a pair table entry: {d!r}")
    if not isinstance(d[4], int):
        raise IrError(f"not a pair table entry: {d!r}")
    b = cast(list[int], box)
    return Pair(AssetRef(d[0]), AssetRef(d[1]), d[2], (b[0], b[1], b[2], b[3]), d[4])
