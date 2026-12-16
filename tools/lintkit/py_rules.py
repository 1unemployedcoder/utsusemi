# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Checks over Python (and the language and vocabulary checks over all code): the converter's import
graph, the external-program rule, determinism, the BGI vocabulary, English code
(docs/design/style.md sections 2, 5 and 8)."""

from __future__ import annotations

import ast
import io
import re
import tokenize

from .c_rules import includes
from .core import View, Violation, is_bench, is_engine_c, is_python_scope, is_utsusemi, manifest, py_module, strip_c

# ---- deps: A-DEP-2, L-CR-4 ----------------------------------------------------------------------------

GPL_PATH = re.compile(r"(?:^|[\s\"'(/])(?:tools/patches/|\.tools/[\w.-]+/src\b)")


def _imports(tree: ast.AST, module: str, is_pkg: bool) -> list[tuple[int, str]]:
    """(line, absolute module) of every import."""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [(node.lineno, a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = module.split(".")
                keep = len(parts) - node.level + (1 if is_pkg else 0)
                base = ".".join(parts[:keep] + ([base] if base else []))
            out.append((node.lineno, base))
            out += [(node.lineno, f"{base}.{a.name}") for a in node.names]
    return out


def _parse(view: View, path: str) -> ast.AST | None:
    text = view.text(path)
    if text is None:
        return None
    try:
        return ast.parse(text, filename=path)
    except SyntaxError:
        return None


def check_deps_py(view: View) -> list[Violation]:
    conv = manifest(view).get("converter", {})
    out: list[Violation] = []
    for path in view.files():
        if is_engine_c(path):
            text = view.text(path) or ""
            for line, _, inc in includes(text):
                if GPL_PATH.search(" " + inc):
                    out.append(Violation(path, line, "L-CR-4", f"#include of {inc} reaches into the GPL tool"))
        if not (is_utsusemi(path) and path.endswith(".py")):
            continue
        module = py_module(path)
        tree = _parse(view, path)
        if module is None or tree is None:
            continue
        pkg = module.split(".")[1] if module.count(".") >= 1 else ""
        allowed = set(conv.get(pkg, {}).get("deps", [])) | {pkg}
        for line, target in _imports(tree, module, path.endswith("__init__.py")):
            parts = target.split(".")
            if parts[0] == "utsusemi" and len(parts) > 1 and parts[1] in conv and parts[1] not in allowed:
                out.append(
                    Violation(path, line, "A-DEP-2", f"utsusemi.{pkg} imports utsusemi.{parts[1]} (not in its deps)")
                )
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and GPL_PATH.search(" " + node.value):
                out.append(
                    Violation(path, node.lineno, "L-CR-4", "a path into the GPL tool (tools/patches/, .tools/*/src)")
                )
    return out


# ---- api: P-SUB-1 ---------------------------------------------------------------------------------------


def check_api_py(view: View) -> list[Violation]:
    out: list[Violation] = []
    for path in view.files():
        if not (is_utsusemi(path) and path.endswith(".py")) or path.startswith("converter/src/utsusemi/common/"):
            continue
        tree = _parse(view, path)
        if tree is None:
            continue
        for line, target in _imports(tree, py_module(path) or "", path.endswith("__init__.py")):
            if target == "subprocess" or target.startswith("subprocess."):
                out.append(Violation(path, line, "P-SUB-1", "subprocess outside utsusemi.common (use common.run)"))
    return out


# ---- det: G-DET-1 -----------------------------------------------------------------------------------------

WALL = {
    ("time", "time"),
    ("time", "time_ns"),
    ("datetime", "now"),
    ("datetime", "utcnow"),
    ("datetime", "today"),
    ("date", "today"),
}
# listing calls: (module or None for a Path method, name)
LISTING = {("os", "listdir"), ("os", "scandir"), ("os", "walk"), ("glob", "glob"), ("glob", "iglob")}
PATH_LISTING = {"iterdir", "glob", "rglob"}
ORDER_FREE = {"sorted", "set", "frozenset", "len", "any", "all", "sum", "max", "min"}


def _call_name(node: ast.Call) -> tuple[str, str]:
    f = node.func
    if isinstance(f, ast.Attribute):
        v = f.value
        base = v.id if isinstance(v, ast.Name) else (v.attr if isinstance(v, ast.Attribute) else "")
        return base, f.attr
    return "", f.id if isinstance(f, ast.Name) else ""


def check_det(view: View) -> list[Violation]:
    out: list[Violation] = []
    for path in view.files():
        if not is_python_scope(path):
            continue
        tree = _parse(view, path)
        if tree is None:
            continue
        safe: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_name(node)[1] in ORDER_FREE and not _call_name(node)[0]:
                for a in node.args:
                    safe.add(id(a))
                    if isinstance(a, ast.GeneratorExp | ast.ListComp | ast.SetComp):
                        safe.update(id(g.iter) for g in a.generators)
            if isinstance(node, ast.SetComp):  # a set has no order
                safe.update(id(g.iter) for g in node.generators)
            if isinstance(node, ast.Compare):  # `x in os.listdir(d)` is order-free
                safe.update(id(c) for c in node.comparators)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            base, name = _call_name(node)
            listing = (base, name) in LISTING or (name in PATH_LISTING and base not in ("glob", "re"))
            if (base, name) in WALL:
                msg = f"{base}.{name}() puts the wall clock into an output"
            elif base == "random" and name != "Random":
                msg = f"random.{name}() is unseeded (use random.Random(seed))"
            elif listing and id(node) not in safe:
                msg = f"{name}() in file-system order; sort it"
            else:
                continue
            out.append(Violation(path, node.lineno, "G-DET-1", msg))
    return out


# ---- bgi: A-BGI-1 ------------------------------------------------------------------------------------------

BGI_WORDS = re.compile(r"(?<![A-Za-z0-9])(bgi|buriko|ethornell|compressedbg|bf_movie|\w+\._bp)(?![A-Za-z0-9])", re.I)


def check_bgi(view: View) -> list[Violation]:
    out: list[Violation] = []
    for path in view.files():
        if not (
            path.startswith("engine/") or path.startswith(("converter/src/utsusemi/ir/", "converter/src/utsusemi/psp/"))
        ):
            continue
        text = view.text(path)
        if text is None:
            continue
        for n, line in enumerate(text.split("\n"), 1):
            for m in BGI_WORDS.finditer(line):
                out.append(Violation(path, n, "A-BGI-1", f"BGI vocabulary {m.group(1)!r} in the engine-neutral code"))
    return out


# ---- lang: G-LANG-1 -----------------------------------------------------------------------------------------

LANG_APPROVED: dict[str, str] = {}  # path -> why non-ASCII outside literals is allowed there


def _non_ascii_python(text: str) -> list[int]:
    lines = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type in (tokenize.STRING, tokenize.FSTRING_MIDDLE):
                continue
            if any(ord(c) > 127 for c in tok.string):
                lines.append(tok.start[0])
    except (tokenize.TokenError, SyntaxError):
        return [n for n, line in enumerate(text.split("\n"), 1) if not line.isascii()]
    return sorted(set(lines))


def _non_ascii_shell(text: str) -> list[int]:
    out = []
    for n, line in enumerate(text.split("\n"), 1):
        bare = re.sub(r"'[^']*'|\"(?:[^\"\\\\]|\\\\.)*\"", "", line)
        if not bare.isascii():
            out.append(n)
    return out


def check_lang(view: View) -> list[Violation]:
    out: list[Violation] = []
    for path in view.files():
        if is_bench(path) or path in LANG_APPROVED:
            continue
        text = view.text(path)
        if text is None or text.isascii():
            continue
        if path.endswith((".py", ".pyi")):
            bad = _non_ascii_python(text)
        elif path.endswith((".c", ".h", ".S")):
            code = strip_c(text) if not path.endswith(".S") else text
            # comments count as code here: only literals are exempt
            bad = (
                [n for n, line in enumerate(_literals_blank(text).split("\n"), 1) if not line.isascii()] if code else []
            )
        elif path.endswith((".sh", ".mk")) or path.endswith("Makefile"):
            bad = _non_ascii_shell(text)
        else:
            continue
        out += [
            Violation(path, n, "G-LANG-1", "non-ASCII outside a string literal (code and comments are English)")
            for n in bad
        ]
    return out


def _literals_blank(text: str) -> str:
    """C with only string and character literals blanked (comments kept)."""
    return re.sub(r"\"(?:[^\"\\\\\n]|\\\\.)*\"|'(?:[^'\\\\\n]|\\\\.)*'", lambda m: " " * len(m.group(0)), text)
