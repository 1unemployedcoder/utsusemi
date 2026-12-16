# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The binary layouts of spec/formats.toml and the static VRAM map of spec/vram.toml, with their T-SPEC
checks: struct sizes and natural alignment, VRAM regions disjoint and inside the total, allocations
inside their region and disjoint (INV-MEM-2)."""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from lintkit.core import Violation

from .model import Spec, Specs, violation

SCALARS = {"u8": 1, "u16": 2, "u32": 4, "u64": 8, "i8": 1, "i16": 2, "i32": 4, "i64": 8}
ALIASES = {"px": "i32"}  # item field types that name a bytecode operand type
_TYPE = re.compile(r"^([ui](?:8|16|32|64))(?:\[(\d+)\])?$")


@dataclass(frozen=True)
class Field:
    name: str
    scalar: str  # u8 .. i64
    count: int  # 1, or the array length
    offset: int
    doc: str
    value: Any  # a fixed value (magic, version) or None

    @property
    def size(self) -> int:
        return SCALARS[self.scalar] * self.count

    @property
    def is_array(self) -> bool:
        return self.count > 1


@dataclass(frozen=True)
class Struct:
    name: str  # dotted: key.site, asset.track.item
    size: int
    fields: tuple[Field, ...]


def _check(spec: Spec, needle: str, check: str, msg: str) -> Violation:
    return violation(spec.path, spec.line(needle), check, msg)


def _item_fields(raw: list[Any]) -> list[dict[str, Any]]:
    """`item` rows are "name [note] type" strings: "time_ms u32", "label text-id u32", "pad u8[6]"."""
    out = []
    for row in raw:
        words = str(row).split()
        out.append({"name": words[0], "type": ALIASES.get(words[-1], words[-1])})
    return out


def _struct(name: str, size: Any, rows: list[Any], spec: Spec) -> tuple[Struct | None, list[Violation]]:
    bad: list[Violation] = []
    fields: list[Field] = []
    offset = 0
    names: set[str] = set()
    for row in rows:
        fname, ftype = str(row.get("name", "")), str(row.get("type", ""))
        m = _TYPE.match(ftype)
        if not fname or not m:
            # a field of no known type: the offsets and the size after it mean nothing
            return None, [_check(spec, f"[{name}]", "struct-type", f"{name}: field {fname or '?'} has type {ftype!r}")]
        if fname in names:
            bad.append(_check(spec, f"[{name}]", "unique-name", f"{name}: field {fname} twice"))
        names.add(fname)
        f = Field(fname, m.group(1), int(m.group(2) or 1), offset, str(row.get("doc", "")), row.get("value"))
        if offset % SCALARS[f.scalar]:
            bad.append(_check(spec, f"[{name}]", "struct-align", f"{name}.{fname} at {offset} is not aligned"))
        offset += f.size
        fields.append(f)
    if not isinstance(size, int) or offset != size:
        bad.append(_check(spec, f"[{name}]", "struct-size", f"{name}: fields sum to {offset} bytes, size is {size}"))
    widest = max((SCALARS[f.scalar] for f in fields), default=1)
    if isinstance(size, int) and size % widest:
        bad.append(_check(spec, f"[{name}]", "struct-align", f"{name}: size {size} is not a multiple of {widest}"))
    return (Struct(name, offset, tuple(fields)) if not bad else None), bad


def _tables(node: Any, prefix: str) -> Iterator[tuple[str, dict[str, Any]]]:
    if isinstance(node, dict):
        if "size" in node and "fields" in node and isinstance(node["fields"], list):
            yield prefix, node
        for k, v in node.items():
            if isinstance(v, dict):
                yield from _tables(v, f"{prefix}.{k}" if prefix else k)


def structs(specs: Specs) -> tuple[list[Struct], list[Violation]]:
    """Every struct of formats.toml in file order (a table with `size` and a `fields` list of
    tables; its `item` as `<name>.item`); `[save.*]` records are free-form, not structs."""
    spec = specs["formats"]
    out: list[Struct] = []
    bad: list[Violation] = []
    for name, table in _tables(spec.doc, ""):
        rows = table["fields"]
        if rows and not isinstance(rows[0], dict):
            continue
        s, why = _struct(name, table["size"], rows, spec)
        bad += why
        if s:
            out.append(s)
        item = table.get("item")
        if isinstance(item, dict):
            s, why = _struct(f"{name}.item", item.get("size"), _item_fields(item.get("fields", [])), spec)
            bad += why
            if s:
                out.append(s)
    return out, bad


# ---- VRAM ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Region:
    name: str
    offset: int
    bytes: int


@dataclass(frozen=True)
class Alloc:
    name: str
    region: str
    at: int
    bytes: int
    lives: str


def vram(specs: Specs) -> tuple[list[Region], list[Alloc], list[Violation]]:
    spec = specs["vram"]
    doc = spec.doc
    bad: list[Violation] = []
    total = doc.get("meta", {}).get("total_bytes")
    regions = [Region(n, int(r["offset"]), int(r["bytes"])) for n, r in doc.get("region", {}).items()]
    allocs = [
        Alloc(str(a["name"]), str(a["region"]), int(a["at"]), int(a["bytes"]), str(a.get("lives", "")))
        for a in doc.get("alloc", [])
    ]
    if not isinstance(total, int):
        return regions, allocs, [_check(spec, "total_bytes", "vram-total", "meta.total_bytes is not an integer")]
    for r in regions:
        if r.offset < 0 or r.bytes <= 0 or r.offset + r.bytes > total:
            bad.append(_check(spec, f"{r.name} ", "vram-inside", f"region {r.name} is not inside {total} bytes"))
    bad += _overlaps(spec, [(r.name, r.offset, r.bytes) for r in regions], "vram-disjoint", "regions")
    by_name = {r.name: r for r in regions}
    names: set[str] = set()
    for a in allocs:
        if a.name in names:
            bad.append(_check(spec, f'"{a.name}"', "unique-name", f"allocation {a.name} twice"))
        names.add(a.name)
        reg = by_name.get(a.region)
        if reg is None:
            bad.append(_check(spec, f'"{a.name}"', "vram-region", f"allocation {a.name} names no region {a.region}"))
        elif a.at < 0 or a.at + a.bytes > reg.bytes:
            bad.append(_check(spec, f'"{a.name}"', "vram-alloc-inside", f"allocation {a.name} leaves {a.region}"))
    for r in regions:
        own = [(a.name, a.at, a.bytes) for a in allocs if a.region == r.name]
        bad += _overlaps(spec, own, "vram-alloc-disjoint", f"allocations of {r.name}")
    return regions, allocs, bad


def _overlaps(spec: Spec, spans: list[tuple[str, int, int]], check: str, what: str) -> list[Violation]:
    out = []
    ordered = sorted(spans, key=lambda s: (s[1], s[0]))
    for (n1, o1, b1), (n2, o2, _) in itertools.pairwise(ordered):
        if o1 + b1 > o2:
            out.append(_check(spec, f"{n2}", check, f"{what}: {n1} and {n2} overlap"))
    return out
