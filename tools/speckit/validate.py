# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""T-SPEC (docs/design/testing.md): schema validation of every spec/*.toml — the `format` field,
required fields and their types, unique names and codes, enum ranges — the layout checks of
speckit/layout.py (INV-MEM-2), the derived values of speckit/derive.py (ruling C1), and the generated
RAM budget: every arena of the manifest plus the script arena estimate fit the application RAM at
boot with a cache pool left (INV-MEM-4, the build-time part)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lintkit.core import Violation

from . import derive, layout, ops
from .model import Spec, Specs, violation

SEVERITIES = ("retry", "recover", "fatal")


def _v(spec: Spec, needle: str, check: str, msg: str) -> Violation:
    return violation(spec.path, spec.line(needle), check, msg)


def check_format(specs: Specs) -> list[Violation]:
    out = []
    for spec in specs.all():
        want = f"utsusemi-{spec.stem}/1"
        if spec.doc.get("meta", {}).get("format") != want:
            out.append(_v(spec, "format", "format", f"meta.format is not {want!r}"))
    return out


# ---- errors ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Error:
    name: str
    family: str
    n: int
    code: int  # -(family << 8 | n)
    severity: str
    message: str
    hint: str


def errors(specs: Specs) -> tuple[list[Error], dict[str, int], list[Violation]]:
    spec = specs["errors"]
    fams = dict(spec.doc.get("family", {}))
    bad = []
    if len(set(fams.values())) != len(fams) or any(not isinstance(v, int) or not 0 < v <= 0x7F for v in fams.values()):
        bad.append(_v(spec, "[family]", "unique-code", "families are unique integers 1..0x7f"))
    out: list[Error] = []
    seen: dict[Any, str] = {}
    for raw in spec.doc.get("error", []):
        name = raw.get("name", "?")
        ok = (
            isinstance(name, str)
            and re.fullmatch(r"US_E_[A-Z0-9_]+", name)
            and raw.get("family") in fams
            and isinstance(raw.get("n"), int)
            and 0 < raw["n"] <= 0xFF
            and raw.get("severity") in SEVERITIES
            and isinstance(raw.get("message"), str)
            and isinstance(raw.get("hint"), str)
        )
        if not ok:
            bad.append(
                _v(
                    spec,
                    f'"{name}"',
                    "required",
                    f"error {name}: name US_E_*, family, n 1..255, severity, message, hint",
                )
            )
            continue
        code = -(fams[raw["family"]] << 8 | raw["n"])
        for key in (name, code):
            if key in seen:
                bad.append(_v(spec, f'"{name}"', "unique-code", f"errors {seen[key]} and {name} collide"))
            seen[key] = name
        out.append(Error(name, raw["family"], raw["n"], code, raw["severity"], raw["message"], raw["hint"]))
    return out, fams, bad


# ---- modules and the RAM budget -------------------------------------------------------------------------


@dataclass(frozen=True)
class Arena:
    module: str  # a runtime module, or "shared:<name>"
    bytes: int
    kind: str  # fixed | shared | estimate
    note: str


@dataclass(frozen=True)
class Budget:
    app_ram: int
    code_image: int
    libc_heap: int
    arenas: tuple[Arena, ...]
    block: int

    @property
    def before_pool(self) -> int:
        return self.code_image + self.libc_heap + sum(a.bytes for a in self.arenas)

    @property
    def pool(self) -> int:
        return self.app_ram - self.before_pool

    @property
    def pool_blocks(self) -> int:
        return self.pool // self.block


def budget(specs: Specs) -> tuple[Budget, list[Violation]]:
    spec = specs["modules"]
    meta = spec.doc.get("meta", {})
    shared = meta.get("shared", {})
    script = {f["name"] for f in specs["formats"].doc.get("script", {}).get("header", {}).get("fields", [])}
    bad: list[Violation] = []
    arenas: list[Arena] = []
    for name, m in spec.doc.get("runtime", {}).items():
        ram = m.get("ram_bytes")
        if isinstance(ram, int) and not isinstance(ram, bool):
            if ram:
                arenas.append(Arena(name, ram, "fixed", str(m.get("ram_doc", m.get("doc", "")))))
        elif isinstance(ram, str) and ram.startswith("shared:") and ram[7:] in shared:
            if name not in shared[ram[7:]].get("users", []):
                bad.append(_v(spec, f"[runtime.{name}]", "budget", f"{name} uses shared:{ram[7:]} but is not a user"))
        elif isinstance(ram, str) and ram.startswith("header:") and ram[7:] in script:
            est = [v for k, v in m.get("params", {}).items() if k.endswith("_estimate_bytes")]
            if len(est) != 1:
                bad.append(
                    _v(spec, f"[runtime.{name}]", "budget", f"{name}: header arena without one *_estimate_bytes")
                )
            else:
                arenas.append(Arena(name, int(est[0]), "estimate", f"script header {ram[7:]}"))
        else:
            bad.append(
                _v(
                    spec,
                    f"[runtime.{name}]",
                    "budget",
                    f"{name}: ram_bytes {ram!r} is not bytes, shared or header",
                )
            )
    for sname, s in shared.items():
        arenas.append(Arena(f"shared:{sname}", int(s["bytes"]), "shared", str(s.get("why", ""))))
    b = Budget(
        int(meta.get("app_ram_bytes", 0)),
        int(meta.get("code_image_max_bytes", 0)),
        int(meta.get("libc_heap_bytes", 0)),
        tuple(arenas),
        int(specs["formats"].doc.get("meta", {}).get("block", 1)),
    )
    if b.pool_blocks <= 0:
        bad.append(
            _v(spec, "app_ram_bytes", "budget", f"the arenas need {b.before_pool} of {b.app_ram} bytes: no pool")
        )
    return b, bad


def check_modules(specs: Specs) -> list[Violation]:
    spec = specs["modules"]
    doc = spec.doc
    rt = doc.get("runtime", {})
    threads = set(doc.get("meta", {}).get("threads", {})) | {"any"}
    bad = []
    for name, m in rt.items():
        need = {"layer": int, "deps": list, "threads": list, "licence": str, "source": str, "adr": list, "doc": str}
        missing = [k for k, t in need.items() if not isinstance(m.get(k), t)]
        if missing:
            bad.append(_v(spec, f"[runtime.{name}]", "required", f"runtime.{name}: {', '.join(missing)} missing"))
            continue
        if not 0 <= m["layer"] <= 5:
            bad.append(_v(spec, f"[runtime.{name}]", "enum-range", f"runtime.{name}: layer {m['layer']} is not 0..5"))
        if "public_headers" in m and not (
            isinstance(m["public_headers"], list) and m["public_headers"] and isinstance(m.get("exemption"), str)
        ):
            bad.append(
                _v(
                    spec,
                    f"[runtime.{name}]",
                    "required",
                    f"runtime.{name}: public_headers needs its exemption (C-NAME-1)",
                )
            )
        for d in m["deps"]:
            if d not in rt or rt[d].get("layer", 99) > m["layer"]:
                bad.append(_v(spec, f"[runtime.{name}]", "deps", f"runtime.{name}: dep {d} is unknown or above it"))
        for t in m["threads"]:
            if t not in threads:
                bad.append(_v(spec, f"[runtime.{name}]", "deps", f"runtime.{name}: thread {t} is not in meta.threads"))
    for tname, t in doc.get("meta", {}).get("threads", {}).items():
        if (
            t.get("module") not in rt
            or not isinstance(t.get("stack_bytes"), int)
            or not isinstance(t.get("priority"), int)
        ):
            bad.append(_v(spec, tname, "required", f"thread {tname}: module, priority, stack_bytes"))
        elif (specs.root / "engine" / "src" / str(t["module"])).is_dir() and not isinstance(t.get("entry"), str):
            # lint.py thr and stack start from the entry: without one they would skip the thread silently
            msg = f"thread {tname}: its body module {t['module']} exists, so it names its entry function"
            bad.append(_v(spec, tname, "thread-entry", msg))
    conv = doc.get("converter", {})
    for name, c in conv.items():
        for d in c.get("deps", []):
            if d not in conv:
                bad.append(_v(spec, f"[converter.{name}]", "deps", f"converter.{name}: dep {d} is unknown"))
    return bad


def check_all(specs: Specs, data_out: Path | None = None) -> list[Violation]:
    out = check_format(specs)
    out += ops.bytecode(specs)[1]
    out += layout.structs(specs)[1]
    out += layout.vram(specs)[2]
    out += errors(specs)[2]
    out += check_modules(specs)
    out += budget(specs)[1]
    out += derive.derived(specs, data_out)[1]
    classes = specs["formats"].doc.get("pack", {}).get("classes", {})
    bits = specs["formats"].doc.get("key", {}).get("asset", {}).get("class_bits", 0)
    if len(set(classes.values())) != len(classes) or any(not 0 < v < (1 << bits) for v in classes.values()):
        out.append(
            _v(specs["formats"], "classes", "enum-range", "pack.classes are unique and fit key.asset.class_bits")
        )
    return sorted(set(out))
