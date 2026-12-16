# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""P-DATA-1 / P-ERR-1 in the converter's modules (docs/design/reconciliation.md R-31): the measurement
the rework closes module by module. Not a gate step until every module is closed (R-31).

    conformance.py [MODULE ...] [--json]

MODULE is a module of converter/src/utsusemi/ as a dotted name (`bgi.inventory`, `psp.h264`); without
one, every module except the generated `gen` package is measured. One line per finding,
`path:line: RULE message (docs/design/style.md#anchor)`, then a count per module; `--json` prints
`{"ok", "violations", "modules": {module: {"dict_records", "mutable_dataclasses", "builtin_errors"}}}`.
Exit 0 when the measured modules have no finding, 1 otherwise, 2 on usage.

What is counted (docs/design/style.md P-DATA-1, P-ERR-1):
- `dict_records` (P-DATA-1): a parameter or return annotation of a function that is or contains
  `dict[str, Any]`, `Dict[str, Any]` or `Mapping[str, Any]`, or a module-level alias of one of them
  (`Json = dict[str, Any]`): a record without declared fields. A JSON value typed as such (`JsonValue`,
  a union of the JSON types) is not a record and is not counted.
- `mutable_dataclasses` (P-DATA-1): a `@dataclass` without `frozen=True`.
- `builtin_errors` (P-ERR-1): `raise` of a builtin exception class (ValueError, RuntimeError, ...);
  a module raises its own `XxxError` (derived from `utsusemi.common.ConverterError`). `assert` (an
  internal invariant, not a reported failure) is not counted.
"""

from __future__ import annotations

import ast
import builtins
import json
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "converter" / "src" / "utsusemi"
DOC = "docs/design/style.md"
RECORD_TYPES = ("dict[str, Any]", "Dict[str, Any]", "Mapping[str, Any]", "dict[str, typing.Any]")
BUILTIN_ERRORS = frozenset(n for n, v in vars(builtins).items() if isinstance(v, type) and issubclass(v, BaseException))
KINDS = ("dict_records", "mutable_dataclasses", "builtin_errors")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    kind: str
    message: str

    def text(self) -> str:
        return f"{self.path}:{self.line}: {self.rule} {self.message} ({DOC}#{self.rule.lower()})"


def _record_aliases(tree: ast.Module) -> set[str]:
    """Module-level names bound to a record type (`Json = dict[str, Any]`)."""
    out = set()
    for node in tree.body:
        target: ast.expr | None = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        if isinstance(target, ast.Name) and any(t in ast.unparse(value) for t in RECORD_TYPES):
            out.add(target.id)
    return out


def _is_record(annotation: ast.expr | None, aliases: set[str]) -> bool:
    if annotation is None:
        return False
    text = ast.unparse(annotation)
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        text = annotation.value  # a quoted annotation
    names = {n.id for n in ast.walk(ast.parse(text, mode="eval")) if isinstance(n, ast.Name)}
    return any(t in text for t in RECORD_TYPES) or bool(names & aliases)


def _dataclass_frozen(deco: ast.expr) -> bool | None:
    """None: not a dataclass decorator; else whether it says frozen=True."""
    if isinstance(deco, ast.Name | ast.Attribute):
        return False if ast.unparse(deco).endswith("dataclass") else None
    if isinstance(deco, ast.Call) and ast.unparse(deco.func).endswith("dataclass"):
        return any(
            k.arg == "frozen" and isinstance(k.value, ast.Constant) and k.value.value is True for k in deco.keywords
        )
    return None


def measure_source(path: str, source: str) -> list[Finding]:
    """The findings of one module's source."""
    tree = ast.parse(source)
    aliases = _record_aliases(tree)
    out: list[Finding] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            a = node.args
            params = [
                *a.posonlyargs,
                *a.args,
                *a.kwonlyargs,
                *([a.vararg] if a.vararg else []),
                *([a.kwarg] if a.kwarg else []),
            ]
            for p in params:
                if _is_record(p.annotation, aliases):
                    out.append(
                        Finding(
                            path, p.lineno, "P-DATA-1", "dict_records", f"{node.name}({p.arg}) takes a dict as a record"
                        )
                    )
            if _is_record(node.returns, aliases):
                out.append(
                    Finding(path, node.lineno, "P-DATA-1", "dict_records", f"{node.name} returns a dict as a record")
                )
        elif isinstance(node, ast.ClassDef):
            for deco in node.decorator_list:
                if _dataclass_frozen(deco) is False:
                    out.append(
                        Finding(
                            path, node.lineno, "P-DATA-1", "mutable_dataclasses", f"dataclass {node.name} is not frozen"
                        )
                    )
        elif isinstance(node, ast.Raise) and node.exc is not None:
            exc = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            if isinstance(exc, ast.Name) and exc.id in BUILTIN_ERRORS:
                out.append(Finding(path, node.lineno, "P-ERR-1", "builtin_errors", f"raises the builtin {exc.id}"))
    return sorted(out, key=lambda f: (f.line, f.kind, f.message))


def modules(package: Path | None = None) -> dict[str, Path]:
    """Dotted module name -> source file (of PACKAGE by default), the generated `gen` package and the game
    profiles' data left out."""
    package = package or PACKAGE
    out = {}
    for p in sorted(package.rglob("*.py")):
        rel = p.relative_to(package).with_suffix("")
        parts = rel.parts[:-1] if rel.name == "__init__" else rel.parts
        if not parts or parts[0] == "gen" or "profiles" in parts:
            continue
        out[".".join(parts)] = p
    return out


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    wanted = [a for a in argv if a != "--json"]
    known = modules()
    unknown = [m for m in wanted if m not in known or m.startswith("-")]
    if unknown:
        print(f"conformance: no such module: {', '.join(unknown)}", file=sys.stderr)
        print(__doc__, file=sys.stderr)
        return 2
    counts: dict[str, dict[str, int]] = {}
    findings: list[Finding] = []
    for name in wanted or list(known):
        path = known[name]
        got = measure_source(str(path.relative_to(ROOT)), path.read_text(encoding="utf-8"))
        findings += got
        counts[name] = {k: sum(1 for f in got if f.kind == k) for k in KINDS}
    if as_json:
        doc = {
            "ok": not findings,
            "violations": [
                {"rule": f.rule, "path": f.path, "line": f.line, "message": f.message, "doc": f"{DOC}#{f.rule.lower()}"}
                for f in findings
            ],
            "modules": counts,
        }
        print(json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True))
    else:
        for f in findings:
            print(f.text())
        for name, c in counts.items():
            if any(c.values()):
                print(f"{name}: " + ", ".join(f"{k} {v}" for k, v in c.items()))
        total = {k: sum(c[k] for c in counts.values()) for k in KINDS}
        print("conformance: " + ", ".join(f"{k} {v}" for k, v in total.items()) + f" over {len(counts)} modules")
    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
