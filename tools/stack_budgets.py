# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Measured stack budgets of the code a PSP build calls but does not compile (newlib, libcglue,
libgcc, firmware import stubs): tools/stack_budgets.toml, read by `lint.py stack` (style.md C-VLA-1).

For every function a build's call graph (psp-gcc `-fcallgraph-info=su`, the `.ci` files) reaches
outside its own sources, the worst-case bytes of stack it uses: its frame, measured from the
prologue of the archive member that defines it (every `addiu sp,sp,-N` of the function, summed),
plus the deepest of its callees, followed through the members its link map shows linked by their
R_MIPS_26 relocations (`jal` and tail-call `j`). The gate measures the link probe and the runtime EBOOT
(engine/Makefile, built by the app smoke), so the budgets are those of the members the runtime links.

Firmware import stubs cost 0 bytes by rule, linked or not (`import_stubs`): a function the toolchain's
libraries define only in a `.sceStub.text` section, never as code, is two instructions the module loader
patches into a syscall or a jump, with no prologue, so neither this file nor `lint.py stack` needs a link
map to budget one, and the generated file does not list them. A stub bound to a kernel export runs on the kernel stack;
one bound to a user-mode module (a firmware library loaded into user memory) runs that module's code on
the caller's stack, which no binary of ours shows: the run-time high-water marks bound it (INV-MEM-5,
T-HW-PERF). What a binary does not show either:
- an indirect call (`jalr`) may reach any linked function whose address a linked member takes
  (the startup objects crt0*, crti, crtn, crtbegin and crtend do not count as takers: the addresses
  they take go to the kernel, the main thread's entry, or to the constructor tables), and the
  function reached may itself call through a pointer: the measurement follows those edges to a
  fixed point;
- a function on a cycle of calls (direct or through pointers), with a register-sized frame, or
  calling a function no linked member defines, is unbounded and gets no budget, so `lint.py stack`
  reports any use of it.

    stack_budgets.py --build DIR [--build DIR ...]          rewrite tools/stack_budgets.toml
    stack_budgets.py --check --build DIR [--build DIR ...]  exit 1 if it is not current
    --json   one document {"ok", "violations": [...]} (docs/design/agents.md section 3)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tools" / "stack_budgets.toml"
UNBOUNDED = -1
DOC = "docs/design/style.md#c-vla-1"
SPDX_TAG = "SPDX-" + "License-Identifier"  # built so that REUSE reads no licence expression in this file
STARTUP = re.compile(r"crt0\w*\.o|crt[in]\.o|crtbegin\.o|crtend\.o")

_FUNC = re.compile(r"^[0-9a-f]+ <([^>]+)>:$")
_MEMBER = re.compile(r"^(\S+):\s+file format ")
_INSN = re.compile(r"^\s*[0-9a-f]+:\s+(\S+)\s*(.*)$")
_RELOC = re.compile(r"^\s*[0-9a-f]+: (R_MIPS_\w+)\s+(\S+)")
_LINKED = re.compile(r"(/\S+?\.a)\(([^)]+)\)|(/\S+?\.o)(?![\w(])")
# a function in `psp-objdump -t`: address, the seven flag characters, section, size, name
_SYMBOL = re.compile(r"^[0-9a-f]+ (.{7}) (\S+)\t[0-9a-f]+ (\S+)$")
# a node of a `.ci` file: its name, and the ellipse shape of a function the file calls but does not define
_NODE = re.compile(r'node:\s*\{\s*title:\s*"([^"]+)"\s*label:\s*"[^"]*"(\s*shape\s*:\s*ellipse)?')


@dataclass
class Func:
    key: str  # "name" for a global, "member:name" for a local
    frame: int = 0
    dynamic: bool = False
    calls: set[str] = field(default_factory=set)  # raw names, resolved later
    indirect: bool = False


def pspdev() -> Path:
    return Path(os.environ.get("PSPDEV", str(Path("~/pspdev").expanduser())))


@cache
def import_stubs(dev: Path) -> frozenset[str]:
    """Every firmware import stub of the toolchain at `dev`: a function some library defines in a
    `.sceStub.text` section and no library defines as code. A name both ways (the SDK also ships import
    variants of libraries a build links as code: memcpy, __udivdi3, sceGu*) is not a stub: which one a
    link takes depends on its library order, so it needs its measured budget. 0 bytes of user stack each
    (module docstring)."""
    libs = sorted((dev / "psp" / "sdk" / "lib").glob("*.a")) + sorted((dev / "psp" / "lib").glob("*.a"))
    libs += sorted((dev / "lib" / "gcc" / "psp").glob("*/libgcc.a"))
    stubs: set[str] = set()
    code: set[str] = set()
    for lib in libs:
        res = subprocess.run(
            [str(dev / "bin" / "psp-objdump"), "-t", str(lib)], capture_output=True, text=True, check=True
        )
        for ln in res.stdout.splitlines():
            m = _SYMBOL.match(ln)
            if not m or m.group(1)[6] != "F" or not (m.group(1)[0] == "g" or m.group(1)[1] == "w"):
                continue
            (stubs if m.group(2) == ".sceStub.text" else code).add(m.group(3))
    return frozenset(stubs - code)


def _globals(dev: Path, archive: Path, members: set[str] | None) -> set[str]:
    """The functions an input defines globally (only in its linked members)."""
    res = subprocess.run(
        [str(dev / "bin" / "psp-nm"), "-A", "-g", "--defined-only", str(archive)],
        capture_output=True,
        text=True,
        check=True,
    )
    out = set()
    for ln in res.stdout.splitlines():
        m = re.match(r"^(.*?):(?:([^:]+):)?[0-9a-f]+ [TW] (\S+)$", ln)
        if m and (members is None or m.group(2) in members):
            out.add(m.group(3))
    return out


@dataclass
class _Reader:
    """Parses one archive's `psp-objdump -dr` into functions, their frames and call relocations."""

    glob: set[str]
    funcs: dict[str, Func]
    taken: set[str]
    linked: set[str] | None  # the members of an archive the link map shows; None for an object
    startup: bool = False  # crt0 and friends: their taken addresses are not library callbacks
    member: str = ""
    cur: Func | None = None
    pending: str = ""  # the mnemonic of the instruction a relocation line refers to
    target: str = ""  # the disassembled target <name+off> of that instruction

    def key(self, name: str) -> str:
        return name if name in self.glob else f"{self.member}:{name}"

    def line(self, ln: str) -> None:
        if m := _MEMBER.match(ln):
            self.member, self.cur = m.group(1), None
        elif self.linked is not None and self.member not in self.linked:
            return
        elif m := _FUNC.match(ln):
            k = self.key(m.group(1))
            self.cur = self.funcs.setdefault(k, Func(k))
        elif (m := _RELOC.match(ln)) and self.cur is not None:
            self._reloc(m.group(1), m.group(2))
        elif (m := _INSN.match(ln)) and self.cur is not None:
            self._insn(m.group(1), m.group(2))

    def _insn(self, op: str, args: str) -> None:
        assert self.cur is not None
        self.pending, self.target = op, ""
        if op == "addiu" and (m := re.fullmatch(r"sp,sp,-(\d+)", args)):
            self.cur.frame += int(m.group(1))
        elif op == "subu" and args.startswith("sp,sp,"):
            self.cur.dynamic = True
        elif op == "jalr":
            self.cur.indirect = True
        elif op in ("jal", "j") and (m := re.search(r"<([^>+]+)", args)):
            self.target = m.group(1)

    def _reloc(self, kind: str, sym: str) -> None:
        assert self.cur is not None
        if kind == "R_MIPS_26" and self.pending in ("jal", "j"):
            name = self.target if sym.startswith(".") else sym
            if name:
                self.cur.calls.add(name if name in self.glob else f"{self.member}:{name}")
        elif kind in ("R_MIPS_HI16", "R_MIPS_LO16", "R_MIPS_32") and not sym.startswith(".") and not self.startup:
            self.taken.add(sym)


def linked_inputs(builds: list[Path]) -> dict[Path, set[str] | None]:
    """The toolchain inputs the builds' link maps show: archive -> its linked members, and each
    object outside the builds (crt0, prxexports) -> None. The builds' own objects are measured from
    their .ci files instead."""
    out: dict[Path, set[str] | None] = {}
    for b in builds:
        own = b.resolve()
        for m in sorted(b.rglob("*.map")):
            for a, member, obj in _LINKED.findall(m.read_text(encoding="utf-8", errors="replace")):
                if a:
                    members = out.setdefault(Path(a).resolve(), set())
                    if members is not None:
                        members.add(member)
                elif not Path(obj).resolve().is_relative_to(own):
                    out.setdefault(Path(obj).resolve(), None)
    return out


def measure(dev: Path, linked: dict[Path, set[str] | None]) -> tuple[dict[str, Func], set[str]]:
    funcs: dict[str, Func] = {}
    taken: set[str] = set()
    every = sorted(linked)
    glob = set().union(*(_globals(dev, a, linked[a]) for a in every))  # a call may cross inputs
    for archive in every:
        reader = _Reader(glob, funcs, taken, linked[archive], STARTUP.fullmatch(archive.name) is not None)
        res = subprocess.run(
            [str(dev / "bin" / "psp-objdump"), "-dr", "--no-show-raw-insn", str(archive)],
            capture_output=True,
            text=True,
            check=True,
        )
        for ln in res.stdout.splitlines():
            reader.line(ln)
    return funcs, {t for t in taken if t in funcs}


def _cyclic(edges: dict[str, set[str]]) -> set[str]:
    """Nodes on a cycle of the graph (Tarjan's strongly connected components, iteratively)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: set[str] = set()
    for root in sorted(edges):
        if root in index:
            continue
        index[root] = low[root] = len(index)
        stack.append(root)
        on.add(root)
        work = [(root, iter(sorted(edges[root])))]
        while work:
            v, it = work[-1]
            w = next(it, None)
            if w is None:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    scc = set()
                    while (x := stack.pop()) != v:
                        scc.add(x)
                    scc.add(v)
                    on -= scc
                    if len(scc) > 1 or v in edges[v]:
                        out |= scc
            elif w not in index:
                index[w] = low[w] = len(index)
                stack.append(w)
                on.add(w)
                work.append((w, iter(sorted(edges[w]))))
            elif w in on:
                low[v] = min(low[v], index[w])
    return out


def depths(funcs: dict[str, Func], taken: set[str], wanted: list[str]) -> dict[str, int]:
    """Worst-case depth of each wanted function over the call graph whose edges are the direct calls
    and, from every function with an indirect call, an edge to every address-taken function."""
    edges = {k: (f.calls | (taken if f.indirect else set())) & funcs.keys() for k, f in funcs.items()}
    bad = _cyclic(edges) | {k for k, f in funcs.items() if f.dynamic or not f.calls <= funcs.keys()}
    memo: dict[str, int] = {}

    def depth(k: str) -> int:
        if k not in memo:
            f = funcs.get(k)
            if f is None or k in bad:
                memo[k] = UNBOUNDED
                return UNBOUNDED
            parts = [depth(c) for c in sorted(edges[k])]
            memo[k] = UNBOUNDED if UNBOUNDED in parts else f.frame + max(parts, default=0)
        return memo[k]

    return {w: depth(w) for w in wanted}


def externals(builds: list[Path]) -> list[str]:
    """The functions each build calls but none of its own sources defines: a `.ci` file names a function of
    another source of the same build as a callee too (an ellipse), and that function's own `.ci` holds its frame
    (`lint.py stack` reads it there), so it is the build's own, not an external."""
    names: set[str] = set()
    for b in builds:
        called: set[str] = set()
        own: set[str] = set()
        for ci in sorted(b.rglob("*.ci")):
            for m in _NODE.finditer(ci.read_text(encoding="utf-8", errors="replace")):
                (called if m.group(2) else own).add(m.group(1))
        names |= called - own
    names.discard("__indirect_call")
    return sorted(names)


def render(budgets: dict[str, int], builds: list[str], stubs: frozenset[str]) -> str:
    budgets = {k: v for k, v in budgets.items() if k not in stubs}
    unbounded = sorted(k for k, v in budgets.items() if v == UNBOUNDED)
    lines = [
        f"# {SPDX_TAG}: MIT",
        "# Copyright (c) 2026 The Utsusemi Authors",
        "# GENERATED by tools/stack_budgets.py from the toolchain's archives; do not edit.",
        "# Worst-case stack bytes of external functions the builds call (lint.py stack, style.md C-VLA-1).",
        "# PSPSDK firmware import stubs are 0 bytes by rule and not listed (stack_budgets.import_stubs).",
        f"# Builds: {', '.join(builds)}",
        "",
        "# no budget: on or reaching a cycle of calls (direct or through pointers), a register-sized frame,",
        "# or a call no linked member defines",
        "unbounded = [" + ", ".join(f'"{k}"' for k in unbounded) + "]",
        "",
        "[frames]",
    ]
    lines += [f"{k} = {v}" for k, v in sorted(budgets.items()) if v != UNBOUNDED]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--build", action="append", required=True, help="a psp-gcc build folder with .ci files")
    p.add_argument("--check", action="store_true", help="fail when tools/stack_budgets.toml is not current")
    p.add_argument("--json", action="store_true", help="one JSON document instead of text")
    a = p.parse_args(argv)
    builds = [Path(b) for b in a.build]
    for b in builds:
        if not b.is_dir():
            p.error(f"{b} is not a folder")
    linked = linked_inputs(builds)
    if not linked:
        p.error("no link map (*.map) in the builds: the measurement follows only linked members")
    funcs, taken = measure(pspdev(), linked)
    text = render(depths(funcs, taken, externals(builds)), [b.name for b in builds], import_stubs(pspdev()))
    rel = OUT.relative_to(ROOT).as_posix()
    if a.check:
        stale = not OUT.is_file() or OUT.read_text(encoding="utf-8") != text
        msg = "is not current (run tools/stack_budgets.py)"
        if a.json:
            found = [{"rule": "C-VLA-1", "path": rel, "line": 0, "message": msg, "doc": DOC}] if stale else []
            print(json.dumps({"ok": not stale, "violations": found}, sort_keys=True))
        else:
            print(f"{rel}: C-VLA-1 {msg} ({DOC})" if stale else f"stack_budgets: {rel} is current")
        return 1 if stale else 0
    OUT.write_text(text, encoding="utf-8")
    print(json.dumps({"ok": True, "violations": []}) if a.json else f"stack_budgets: wrote {rel}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
