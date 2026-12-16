# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The bytecode of spec/bytecode.toml as the generators see it (ops, operand kinds, enums, flags,
limits) and its T-SPEC checks: required fields and their types, unique names and codes, operand types
that resolve, list operands last and counted by an earlier operand, ranges inside the limits."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from lintkit.core import Violation

from .model import Spec, Specs, violation

WAITS = ("none", "player", "time", "condition")
STAGED = ("flag", "always")
DRAWS = ("op", "change", "end", "deferred", "never")  # when an op draws (the header of spec/bytecode.toml)
VAR_KINDS = ("lflag", "gflag", "lwork", "gwork", "reg")  # the writable kinds of val_kind


@dataclass(frozen=True)
class Operand:
    name: str
    type: str  # the spec's type text: u32, level, enum:cmp, flags:msg_flags, list
    base: str  # the word type: u32 or i32
    kind: str  # plain | range | enum | flags | label | val | var | target | asset | list
    ref: str  # the enum or flag set (enum, flags), or the list element type
    lo: int
    hi: int
    count: str  # list: the operand that holds the element count
    doc: str


@dataclass(frozen=True)
class Op:
    name: str
    code: int
    waits: str
    resumable: bool
    staged: str
    draws: str
    adr: str
    use_min: int
    doc: str
    operands: tuple[Operand, ...]

    @property
    def fixed(self) -> tuple[Operand, ...]:
        return tuple(o for o in self.operands if o.kind != "list")

    @property
    def list(self) -> Operand | None:
        return next((o for o in self.operands if o.kind == "list"), None)

    @property
    def lower(self) -> str:
        return self.name.lower()

    @property
    def camel(self) -> str:
        """The Python class name: JUMP_IF -> JumpIfOp (the suffix keeps ops apart from enums)."""
        return "".join(p.capitalize() for p in self.name.split("_")) + "Op"


@dataclass(frozen=True)
class Bytecode:
    ops: tuple[Op, ...]
    enums: dict[str, dict[str, int]]
    flags: dict[str, dict[str, int]]
    limits: dict[str, int]
    types: dict[str, dict[str, Any]]
    groups: dict[str, tuple[str, ...]]  # types.asset.classes: an asset operand's group -> the pack classes it names


def _v(spec: Spec, needle: str, check: str, msg: str) -> Violation:
    return violation(spec.path, spec.line(needle), check, msg)


def _operand(raw: Any, op: str, doc: dict[str, Any], spec: Spec) -> tuple[Operand | None, list[Violation]]:
    types, enums, flags = doc.get("types", {}), doc.get("enums", {}), doc.get("flags", {})
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not isinstance(raw.get("type"), str):
        return None, [_v(spec, f'"{op}"', "required", f"{op}: an operand without name and type")]
    name, t, odoc = raw["name"], raw["type"], str(raw.get("doc", ""))
    if t == "list":
        of, count = raw.get("of"), raw.get("count")
        if of not in types or not isinstance(count, str):
            return None, [_v(spec, f'"{op}"', "operand-type", f"{op}.{name}: list needs `of` (a type) and `count`")]
        return Operand(name, t, types[of]["word"], "list", str(of), 0, 0, count, odoc), []
    kind, ref, lo, hi = "plain", "", 0, 0
    if t.startswith("enum:"):
        ref = t[5:]
        kind = "enum" if ref in enums else ""
    elif t.startswith("flags:"):
        ref = t[6:]
        kind = "flags" if ref in flags else ""
    elif t in types:
        rng = types[t].get("range")
        kind = {"label": "label", "val": "val", "var": "var", "target": "target", "asset": "asset"}.get(t, "plain")
        if rng is not None:
            kind, lo, hi = "range", int(rng[0]), int(rng[1])
    else:
        kind = ""
    if not kind:
        return None, [_v(spec, f'"{op}"', "operand-type", f"{op}.{name}: type {t!r} resolves to nothing")]
    if kind == "asset":  # the group of pack classes the operand may name (ruling LR-4)
        ref = str(raw.get("class", ""))
        if ref not in types[t].get("classes", {}):
            return None, [_v(spec, f'"{op}"', "operand-type", f"{op}.{name}: class {ref!r} is no group of types.asset")]
    base = "u32" if kind in ("enum", "flags") else str(types[t]["word"])
    return Operand(name, t, base, kind, ref, lo, hi, "", odoc), []


def _op(raw: Any, doc: dict[str, Any], spec: Spec) -> tuple[Op | None, list[Violation]]:
    need = {"name": str, "code": int, "waits": str, "draws": str, "adr": str, "use_min": int, "doc": str}
    name = raw.get("name", "?") if isinstance(raw, dict) else "?"
    for key, typ in need.items():
        if not isinstance(raw, dict) or not isinstance(raw.get(key), typ) or isinstance(raw.get(key), bool):
            return None, [_v(spec, f'"{name}"', "required", f"op {name}: {key} missing or not {typ.__name__}")]
    bad: list[Violation] = []
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", raw["name"]):
        bad.append(_v(spec, f'"{name}"', "name", f"op {name}: names are UPPER_SNAKE"))
    if not 0 < raw["code"] <= 0xFF:
        bad.append(_v(spec, f'"{name}"', "enum-range", f"op {name}: code {raw['code']:#x} is not an 8-bit opcode"))
    if raw["waits"] not in WAITS or raw.get("staged", "flag") not in STAGED or raw["draws"] not in DRAWS:
        bad.append(_v(spec, f'"{name}"', "enum-range", f"op {name}: waits/staged/draws out of their range"))
    if raw["use_min"] < 0:
        bad.append(_v(spec, f'"{name}"', "enum-range", f"op {name}: use_min below zero"))
    if not isinstance(raw.get("resumable", False), bool):
        bad.append(_v(spec, f'"{name}"', "required", f"op {name}: resumable is not a boolean"))
    operands: list[Operand] = []
    for o in raw.get("operands", []):
        opnd, why = _operand(o, name, doc, spec)
        bad += why
        if opnd:
            operands.append(opnd)
    bad += _operand_rules(spec, name, operands, raw.get("staged", ""), doc)
    op = Op(
        raw["name"],
        raw["code"],
        raw["waits"],
        bool(raw.get("resumable", False)),
        str(raw.get("staged", "")),
        raw["draws"],
        raw["adr"],
        raw["use_min"],
        raw["doc"],
        tuple(operands),
    )
    return (op if not bad else None), bad


def _operand_rules(spec: Spec, op: str, ops: list[Operand], staged: str, doc: dict[str, Any]) -> list[Violation]:
    bad = []
    names = [o.name for o in ops]
    if len(set(names)) != len(names):
        bad.append(_v(spec, f'"{op}"', "unique-name", f"op {op}: two operands share a name"))
    lists = [i for i, o in enumerate(ops) if o.kind == "list"]
    if lists and (lists != [len(ops) - 1] or ops[-1].count not in names[:-1]):
        bad.append(
            _v(spec, f'"{op}"', "operand-list", f"op {op}: a list operand comes last, counted by an earlier one")
        )
    if staged == "flag" and not any(o.kind == "flags" and "staged" in doc["flags"][o.ref] for o in ops):
        bad.append(_v(spec, f'"{op}"', "operand-type", f"op {op}: staged = flag without a flags operand with `staged`"))
    return bad


def bytecode(specs: Specs) -> tuple[Bytecode, list[Violation]]:
    spec = specs["bytecode"]
    doc = spec.doc
    bad: list[Violation] = []
    ops: list[Op] = []
    for raw in doc.get("op", []):
        op, why = _op(raw, doc, spec)
        bad += why
        if op:
            ops.append(op)
    for key in ("name", "code"):
        seen: dict[Any, str] = {}
        for op in ops:
            v = getattr(op, key)
            if v in seen:
                bad.append(_v(spec, f'"{op.name}"', f"unique-{key}", f"ops {seen[v]} and {op.name} share {key} {v}"))
            seen[v] = op.name
    enums = {k: dict(v) for k, v in doc.get("enums", {}).items()}
    flags = {k: dict(v) for k, v in doc.get("flags", {}).items()}
    for kind, sets in (("enum", enums), ("flags", flags)):
        for name, members in sets.items():
            vals = list(members.values())
            if len(set(vals)) != len(vals) or any(not isinstance(x, int) or x < 0 for x in vals):
                bad.append(_v(spec, f"{name} ", "unique-code", f"{kind} {name}: values unique non-negative integers"))
            if kind == "flags" and any(x & (x - 1) or x == 0 for x in vals):
                bad.append(_v(spec, f"{name} ", "enum-range", f"flags {name}: every value is one bit"))
    limits = {k: v for k, v in doc.get("limits", {}).items() if isinstance(v, int)}
    curve = doc.get("types", {}).get("curve", {}).get("range")
    if curve is not None and curve[1] != limits.get("curves", 0) - 1:
        bad.append(_v(spec, "curve ", "enum-range", f"type curve range {curve} disagrees with limits.curves"))
    groups = {k: tuple(v) for k, v in doc.get("types", {}).get("asset", {}).get("classes", {}).items()}
    pack = specs["formats"].doc.get("pack", {}).get("classes", {})
    for group, named in groups.items():
        if not named or any(c not in pack for c in named) or len(set(named)) != len(named):
            bad.append(_v(spec, "classes = ", "enum-range", f"asset group {group}: pack classes, each once"))
    bc = Bytecode(tuple(ops), enums, flags, limits, dict(doc.get("types", {})), groups)
    return bc, bad
