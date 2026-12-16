# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Checks over psp-gcc's output: thread affinity and libc reach over the call graph (C-THR-2,
C-THR-4), the stack of each thread (C-VLA-1), and the link map without pthread (C-THR-4, ADR-0089).

Input: the `.ci` files of `-fcallgraph-info=su` (thread checks read an analysis build without
inlining, so every source call is an edge; the stack check reads the real build), the sources for
the US_THREADS and owner annotations, `spec/modules.toml` [meta.threads] and [meta.callbacks],
tools/stack_budgets.toml for code without `.ci` data (the PSPSDK's firmware import stubs at 0 bytes by
stack_budgets.import_stubs, linked or not), and the link maps."""

from __future__ import annotations

import os
import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from stack_budgets import import_stubs

from .c_rules import toplevel
from .core import LintError, View, Violation, engine_module, is_engine_c, line_of, load_toml, manifest, strip_c

_NODE = re.compile(r'node:\s*\{\s*title:\s*"([^"]+)"\s*label:\s*"([^"]*)"(\s*shape\s*:\s*ellipse)?')
# an edge's label is the call's location; a call the compiler made itself (a struct cleared or copied, a loop
# turned into memset or memcpy) has none, and is an edge all the same
_EDGE = re.compile(r'edge:\s*\{\s*sourcename:\s*"([^"]+)"\s*targetname:\s*"([^"]+)"(?:\s*label:\s*"([^"]*)")?')
_THREADS = re.compile(r"US_THREADS\(([^)]*)\)\s*([A-Za-z_][\w\s\*]*?)\b([A-Za-z_]\w*)\s*\(")
_OWNER = re.compile(r"\b([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*;\s*//\s*owner:\s*(\w+)")  # C-CMT-1: line comments only


@dataclass
class Node:
    name: str
    where: str = ""  # file:line:col of its definition
    frame: int | None = None
    dynamic: bool = False
    external: bool = True


@dataclass
class Graph:
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: list[tuple[str, str, str]] = field(default_factory=list)  # caller, callee, file:line:col

    def callees(self, f: str) -> list[str]:
        return sorted({d for c, d, _ in self.edges if c == f})


def read_graph(build: Path) -> Graph:
    g = Graph()
    for ci in sorted(build.rglob("*.ci")):
        text = ci.read_text(encoding="utf-8", errors="replace")
        for m in _NODE.finditer(text):
            name, label, ext = m.group(1), m.group(2), bool(m.group(3))
            parts = label.split("\\n")
            node = g.nodes.setdefault(name, Node(name))
            if not ext:
                node.external = False
                node.where = parts[1] if len(parts) > 1 else ""
                fm = re.search(r"(\d+) bytes \((\w+)", label)
                if fm:
                    node.frame = int(fm.group(1))
                    node.dynamic = fm.group(2) == "dynamic"
        g.edges += [(m.group(1), m.group(2), m.group(3) or "") for m in _EDGE.finditer(text)]
    return g


def _site(g: Graph, caller: str, where: str) -> str:
    """Where a call is: its own location, or for a call the compiler made, its caller's definition."""
    return where or (g.nodes[caller].where if caller in g.nodes else "")


def _view_file(files: list[str], src: str) -> str | None:
    """The view's file a compiler path names: the path itself or its tail, by whole path components (psp-gcc writes
    the absolute path it compiled), the longest when several fit; never by the base name alone, which two files may
    share."""
    return max((f for f in files if src == f or src.endswith("/" + f)), key=len, default=None)


def _locate(view: View, where: str) -> tuple[str, int]:
    """A compiler location (file:line:col) as a path of the view and a line."""
    file, _, rest = where.partition(":")
    line = int(rest.split(":")[0]) if rest.split(":")[0].isdigit() else 0
    return _view_file(view.files(), file) or file, line


def _norm(t: str) -> str:
    return t.strip().removeprefix("us_")


def _short(name: str) -> str:
    """A call-graph title without its file qualifier (psp-gcc names a static function file.c:name)."""
    return name.rsplit(":", 1)[-1]


def threads_of(view: View) -> dict[str, dict[str, Any]]:
    t: dict[str, dict[str, Any]] = manifest(view).get("meta", {}).get("threads", {})
    if not t:
        raise LintError("spec/modules.toml has no [meta.threads]")
    return t


# A function's key: its name, or for a static function (two files may each have one of a name) `<file>:<name>`, the
# file a path of the view; psp-gcc titles a static function's node `<its source path>:<name>`.
def _fkey(path: str, name: str, static: bool) -> str:
    return f"{path}:{name}" if static else name


def node_keys(view: View, g: Graph) -> dict[str, str]:
    """Each call-graph node's function key (_fkey), a static function's file found by its path's tail."""
    files = [f for f in view.files() if is_engine_c(f)]
    out: dict[str, str] = {}
    for n in g.nodes:
        src, sep, name = n.rpartition(":")
        if not sep:
            out[n] = n
            continue
        found = _view_file(files, src) or src
        out[n] = _fkey(found, name, True)
    return out


def read_annotations(view: View) -> tuple[dict[str, set[str]], dict[str, str], dict[str, tuple[str, str]]]:
    """(function key -> its US_THREADS set, owner-annotated field -> thread, function key -> (defining file,
    name))."""
    universe = {_norm(t) for t in threads_of(view)}
    ann: dict[str, set[str]] = {}
    owner: dict[str, str] = {}
    defined: dict[str, tuple[str, str]] = {}
    for path in view.files():
        if not is_engine_c(path):
            continue
        text = view.text(path) or ""
        for m in _THREADS.finditer(text):
            names = {_norm(x) for x in m.group(1).split(",") if x.strip()}
            key = _fkey(path, m.group(3), bool(re.search(r"\bstatic\b", m.group(2))))
            ann[key] = universe if "any" in names else names
        for m in _OWNER.finditer(text):
            owner[m.group(1)] = _norm(m.group(2))
        for it in toplevel(strip_c(text)):
            if it.kind == "func":
                head = it.head.strip()
                fm = re.search(r"\b([A-Za-z_]\w*)\s*\([^()]*\)\s*$", head)
                if fm:
                    static = bool(re.search(r"\bstatic\b", head[: fm.start()]))
                    defined[_fkey(path, fm.group(1), static)] = (path, fm.group(1))
    return ann, owner, defined


def thread_sets(
    g: Graph, ann: dict[str, set[str]], entries: dict[str, str], keys: dict[str, str]
) -> dict[str, set[str]]:
    """Each function's threads: its annotation, else every thread of a caller (to a fixed point);
    a thread's entry function (spec/modules.toml [meta.threads] `entry`) runs on that thread. `keys`: node_keys."""
    ts = {n: set(ann.get(keys[n], set())) for n in g.nodes}
    for fn, thread in entries.items():
        if fn in g.nodes and fn not in ann:
            ts[fn].add(thread)
    changed = True
    while changed:
        changed = False
        for c, d, _ in g.edges:
            if d not in ts or keys[d] in ann:
                continue
            add = ts.get(c, set()) - ts[d]
            if add:
                ts[d] |= add
                changed = True
    return ts


@cache
def libc_symbols(pspdev: str) -> frozenset[str]:
    """The functions newlib defines (libc.a, libm.a of the toolchain)."""
    out: set[str] = set()
    nm = Path(pspdev) / "bin" / "psp-nm"
    for lib in ("libc.a", "libm.a"):
        path = Path(pspdev) / "psp" / "lib" / lib
        if not path.exists():
            raise LintError(f"{path} is missing (PSPDEV)")
        res = subprocess.run([str(nm), "-g", "--defined-only", str(path)], capture_output=True, text=True, check=True)
        out |= {ln.split()[-1] for ln in res.stdout.splitlines() if re.match(r"^[0-9a-f]+ [TW] ", ln)}
    return frozenset(out)


def _pspdev() -> str:
    return os.environ.get("PSPDEV", str(Path("~/pspdev").expanduser()))


def check_thr(view: View, build: Path | None) -> list[Violation]:
    if build is None:
        return []
    g = read_graph(build)
    ann, owner, defined = read_annotations(view)
    entries = {str(s["entry"]): _norm(t) for t, s in threads_of(view).items() if s.get("entry")}
    keys = node_keys(view, g)
    ts = thread_sets(g, ann, entries, keys)
    out: list[Violation] = []
    for c, d, where in g.edges:
        allowed = ann.get(keys.get(d, d))
        if allowed is not None and not ts.get(c, set()) <= allowed:
            extra = ", ".join(sorted(ts[c] - allowed))
            path, line = _locate(view, _site(g, c, where))
            msg = f"{_short(c)} runs on {extra}, which {_short(d)}'s US_THREADS does not allow"
            out.append(Violation(path, line, "C-THR-2", msg))
    key_ts: dict[str, set[str]] = {}
    for n, s in ts.items():
        key_ts.setdefault(keys[n], set()).update(s)
    for key, (path, fname) in sorted(defined.items()):
        text = strip_c(view.text(path) or "")
        for it in toplevel(text):
            if it.kind != "func" or not re.search(rf"\b{re.escape(fname)}\s*\([^()]*\)\s*$", it.head.strip()):
                continue
            body = text[it.body[0] : it.body[1]]
            for fld, thread in owner.items():
                f = re.escape(fld)
                rx = rf"(?:\.|->){f}\s*(?:[-+*/|&^]?=(?!=)|\+\+|--)|US_STORE_REL\(\s*&[^,]*?(?:\.|->){f}\b"
                for m in re.finditer(rx, body):
                    if not key_ts.get(key, set()) <= {thread}:
                        line = line_of(text, it.body[0] + m.start())
                        out.append(
                            Violation(
                                path, line, "C-THR-2", f"{fname} writes {fld} (owner: {thread}) from another thread"
                            )
                        )
    libc = libc_symbols(_pspdev())
    for c, d, where in g.edges:
        if d in libc and (ts.get(c, set()) - {"main"}):
            path, line = _locate(view, _site(g, c, where))
            others = ", ".join(sorted(ts[c] - {"main"}))
            how = "" if where else " (a call the compiler generated)"
            msg = f"{_short(c)} calls libc {d}{how} and runs on {others} (libc only from us_main)"
            out.append(Violation(path, line, "C-THR-4", msg))
    return out


# ---- stack: C-VLA-1 ------------------------------------------------------------------------------------------

BUDGETS = "tools/stack_budgets.toml"


def _budgets(view: View) -> tuple[dict[str, int], set[str]]:
    """(measured budgets, functions measured as unbounded) of tools/stack_budgets.toml."""
    text = view.ctx_text(BUDGETS)
    if text is None:
        return {}, set()
    doc = tomllib.loads(text)
    return {k: int(v) for k, v in doc.get("frames", {}).items()}, set(doc.get("unbounded", []))


def _cycle_from(g: Graph, start: str) -> list[str] | None:
    path: list[str] = []
    on: set[str] = set()
    done: set[str] = set()

    def visit(v: str) -> list[str] | None:
        path.append(v)
        on.add(v)
        for w in g.callees(v):
            if w in on:
                return [*path[path.index(w) :], w]
            if w not in done and not g.nodes.get(w, Node(w)).external and (c := visit(w)):
                return c
        on.discard(v)
        done.add(v)
        path.pop()
        return None

    return visit(start)


def _frames(view: View, g: Graph) -> list[Violation]:
    """Per function: no dynamic frame, no frame over the limit (spec/tests.toml check.C-VLA-1), no recursion."""
    frame_max = int(load_toml(view, "spec/tests.toml")["check"]["C-VLA-1"]["frame_bytes"])
    out = []
    for n in g.nodes.values():
        if n.external:
            continue
        path, line = _locate(view, n.where)
        if n.dynamic:
            out.append(Violation(path, line, "C-VLA-1", f"{n.name} has a dynamic frame (VLA or alloca)"))
        if n.frame is not None and n.frame > frame_max:
            out.append(Violation(path, line, "C-VLA-1", f"{n.name} has a {n.frame}-byte frame (at most {frame_max})"))
        if (cyc := _cycle_from(g, n.name)) and cyc[0] == n.name:
            out.append(Violation(path, line, "C-VLA-1", "recursion " + " -> ".join(cyc)))
    return out


@dataclass
class _Depth:
    """Worst-case stack depth from a function down, following [meta.callbacks] for indirect calls
    and the measured budgets for code without call-graph data."""

    view: View
    g: Graph
    budgets: dict[str, int]
    callbacks: dict[str, Any]
    memo: dict[str, int] = field(default_factory=dict)
    missing: set[str] = field(default_factory=set)

    unbounded: set[str] = field(default_factory=set)
    stubs: frozenset[str] = frozenset()  # firmware import stubs: 0 bytes, no budget needed

    def of(self, f: str, seen: frozenset[str] = frozenset()) -> int:
        if f in self.memo:
            return self.memo[f]
        node = self.g.nodes.get(f, Node(f))
        if node.external:
            if f != "__indirect_call" and f not in self.budgets and f not in self.stubs:
                self.missing.add(f)
            return 0 if f == "__indirect_call" else self.budgets.get(f, 0)
        callees = list(self.g.callees(f))
        if "__indirect_call" in callees:
            mod = engine_module(_locate(self.view, node.where)[0]) or ""
            callees += [
                c["function"] for c in self.callbacks.values() if c.get("from") == mod and c["function"] in self.g.nodes
            ]
        best = max((self.of(c, seen | {f}) for c in callees if c not in seen), default=0)
        self.memo[f] = (node.frame or 0) + best
        return self.memo[f]


def check_stack(view: View, build: Path | None) -> list[Violation]:
    if build is None:
        return []
    g = read_graph(build)
    callbacks = manifest(view).get("meta", {}).get("callbacks", {})
    budgets, unbounded = _budgets(view)
    depth = _Depth(view, g, budgets, callbacks, unbounded=unbounded, stubs=import_stubs(Path(_pspdev())))
    out = _frames(view, g)
    for tname, spec in threads_of(view).items():
        entry = spec.get("entry")
        if not entry:
            continue  # no body module yet (T-SPEC requires the entry once it exists)
        if entry not in g.nodes:
            msg = f"thread {tname}'s entry {entry} is not in the call graph of the build (is it defined?)"
            out.append(Violation("spec/modules.toml", 0, "C-VLA-1", msg))
            continue
        total = depth.of(entry)
        if total > int(spec["stack_bytes"]):
            path, line = _locate(view, g.nodes[entry].where)
            msg = f"thread {tname} needs {total} bytes of stack, it has {spec['stack_bytes']}"
            out.append(Violation(path, line, "C-VLA-1", msg))
    out += [
        Violation(BUDGETS, 0, "C-VLA-1", f"{f} has an unbounded stack (recursion; tools/stack_budgets.py)")
        if f in depth.unbounded
        else Violation(BUDGETS, 0, "C-VLA-1", f"no measured stack budget for {f} (tools/stack_budgets.py)")
        for f in sorted(depth.missing)
    ]
    return out


# ---- link: C-THR-4 (the link map, INV-PROV-2) ------------------------------------------------------------------

_MEMBER = re.compile(r"(\S*?(libpthread|libpthreadglue)\.a)\(([^)]+)\)")


def check_link(view: View, maps: list[Path]) -> list[Violation]:
    out: list[Violation] = []
    texts: list[tuple[str, str]] = [(str(m), m.read_text(encoding="utf-8", errors="replace")) for m in maps]
    texts += [(f, view.text(f) or "") for f in view.files() if f.endswith(".map")]
    for name, text in texts:
        seen: set[str] = set()
        for n, line in enumerate(text.split("\n"), 1):
            for m in _MEMBER.finditer(line):
                key = f"{m.group(2)}.a({m.group(3)})"
                if key not in seen:
                    seen.add(key)
                    out.append(Violation(name, n, "C-THR-4", f"the EBOOT links {key} (LGPL pthread; ADR-0089)"))
    return out


def map_inputs(paths: list[str]) -> list[Path]:
    out = []
    for p in paths:
        path = Path(p)
        if not path.is_file():
            raise LintError(f"link map {p} does not exist")
        out.append(path)
    return out
