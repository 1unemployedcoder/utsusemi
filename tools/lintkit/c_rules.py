# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Checks of the runtime's C (engine/): names, the include graph, firmware API ownership, bans,
header documentation and host tests (docs/design/style.md section 3, architecture.md section 2).

C is read at the level these rules need: comments and literals blanked, preprocessor lines apart,
top-level items split at depth 0 into function definitions and declarations."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from .core import C_EXT, View, Violation, engine_module, is_engine_c, line_of, runtime_modules, strip_c

ATTR = re.compile(r"\bUS_(?:MUST_CHECK|NORETURN|LIKELY|ALIGNED\([^)]*\)|THREADS\([^)]*\))\s*")
_INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*([<"])([^>"]+)[>"]', re.M)
_PP = re.compile(r"^[ \t]*#.*?(?:\\\n.*?)*$", re.M)
PSP_GLOBALS = re.compile(r"^\s*(PSP_MODULE_INFO|PSP_MAIN_THREAD_\w+|PSP_HEAP_SIZE_KB)\s*\(")
MODULE_INFO = "engine/src/sys/psp/module_info.c"
VFPU = "engine/src/base/psp/vfpu.c"


@dataclass(frozen=True)
class Item:
    """A top-level item: a function definition (with its body span) or a declaration."""

    kind: str  # "func" | "decl"
    head: str
    offset: int
    body: tuple[int, int] = (0, 0)


def _blank_pp(code: str) -> str:
    return _PP.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), code)


def _is_signature(head: str) -> bool:
    h = ATTR.sub("", head).strip()
    if not h.endswith(")") or "(" not in h or "=" in h:
        return False
    return not re.match(r"^(typedef|struct|enum|union)\b", h)


def toplevel(code: str) -> list[Item]:
    """Function definitions and declarations at file scope of stripped C (preprocessor blanked)."""
    s = _blank_pp(code)
    items: list[Item] = []
    depth, start, i, n = 0, 0, 0, len(s)
    while i < n:
        c = s[i]
        if c == "{":
            if depth == 0 and _is_signature(s[start:i]):
                j, d = i, 0
                while j < n:
                    d += {"{": 1, "}": -1}.get(s[j], 0)
                    if d == 0:
                        break
                    j += 1
                items.append(Item("func", s[start:i], start, (i, j)))
                start = i = j + 1
                continue
            depth += 1
        elif c == "}":
            depth -= 1
        elif c == ";" and depth == 0:
            if s[start:i].strip():
                items.append(Item("decl", s[start:i], start))
            start = i + 1
        i += 1
    return items


def _skip_ws(head: str, offset: int) -> int:
    return offset + len(head) - len(head.lstrip())


def func_name(head: str) -> str | None:
    m = re.search(r"\b([A-Za-z_]\w*)\s*\([^()]*(?:\([^()]*\)[^()]*)*\)\s*$", ATTR.sub("", head).strip())
    return m.group(1) if m else None


def includes(text: str) -> list[tuple[int, str, str]]:
    """(line, '<' or '"', path) of every #include."""
    return [(line_of(text, m.start()), m.group(1), m.group(2)) for m in _INCLUDE.finditer(text)]


def _engine_files(view: View) -> list[tuple[str, str]]:
    out = []
    for f in view.files():
        if is_engine_c(f):
            t = view.text(f)
            if t is not None:
                out.append((f, t))
    return out


# ---- names: C-NAME-1, C-NAME-2 ----------------------------------------------------------------------


def exempt_headers(view: View, mod: str) -> set[str]:
    """The public headers a module declares besides `<m>.h` (spec/modules.toml runtime.<m>.public_headers,
    justified by its `exemption`; T-SPEC requires both): gen's one header per spec, base's vocabulary."""
    return set(runtime_modules(view).get(mod, {}).get("public_headers", []))


def is_exempt_header(view: View, path: str, mod: str) -> bool:
    return path.startswith(f"engine/src/{mod}/") and path.removeprefix(f"engine/src/{mod}/") in exempt_headers(
        view, mod
    )


def is_public_header(view: View, path: str, mod: str) -> bool:
    return path == f"engine/src/{mod}/{mod}.h" or is_exempt_header(view, path, mod)


def exempt_functions(view: View, mod: str) -> set[str]:
    """The functions a module's exempt public headers declare: they carry the project prefix us_ and
    their own names instead of us_<m>_ (C-NAME-1)."""
    out: set[str] = set()
    for header in sorted(exempt_headers(view, mod)):
        text = view.ctx_text(f"engine/src/{mod}/{header}")
        for it in toplevel(strip_c(text or "")):
            if it.kind == "decl" and _is_signature(it.head) and (name := func_name(it.head)):
                out.add(name)
    return out


def _enumerators(head: str) -> list[str]:
    """The names an enum declaration `head` declares: each item of its braces (split at the commas outside
    parentheses) begins with its enumerator; what follows its `=` is a value, whose names it does not declare."""
    if not re.match(r"typedef\s+enum\b", head) or "{" not in head:
        return []
    body = head[head.index("{") + 1 : head.rfind("}")]
    items, depth, start = [], 0, 0
    for i, ch in enumerate(body):
        depth += 1 if ch in "([" else -1 if ch in ")]" else 0
        if ch == "," and depth == 0:
            items.append(body[start:i])
            start = i + 1
    items.append(body[start:])
    return [m.group(1) for it in items if (m := re.match(r"\s*([A-Za-z_]\w*)", it))]


def _public_header_names(path: str, text: str, mod: str, exempt: bool) -> list[Violation]:
    out = []
    # an exempt header (public_headers) carries the project prefix and its own names (the module's exemption)
    low, up = ("us_", "US_") if exempt else (f"us_{mod}_", f"US_{mod.upper()}_")
    for m in re.finditer(r"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)", text, re.M):
        if not m.group(1).startswith(up):
            out.append(Violation(path, line_of(text, m.start()), "C-NAME-1", f"macro {m.group(1)} lacks {up}"))
    code = strip_c(text)
    for it in toplevel(code):
        head = ATTR.sub("", it.head).strip()
        line = line_of(code, _skip_ws(it.head, it.offset))
        if it.kind == "decl" and head.startswith("typedef"):
            tname = re.findall(r"(\w+)\s*$", head)
            if tname and not (tname[0].startswith(low) and tname[0].endswith("_t")):
                out.append(Violation(path, line, "C-NAME-1", f"type {tname[0]} is not {low}<name>_t"))
            for e in _enumerators(head):
                if not e.startswith(up):
                    out.append(Violation(path, line, "C-NAME-1", f"enum value {e} lacks {up}"))
        elif _is_signature(head) and not head.startswith("static"):
            name = func_name(head)
            if name and not name.startswith(low):
                out.append(Violation(path, line, "C-NAME-1", f"public function {name} is not {low}<verb>_<noun>"))
    return out


def _file_scope_names(path: str, code: str, mod: str, exempt: set[str]) -> list[Violation]:
    out = []
    prefix = f"us_{mod}_"
    for it in toplevel(code):
        head = ATTR.sub("", it.head).strip()
        line = line_of(code, _skip_ws(it.head, it.offset))
        if it.kind == "func":
            name = func_name(head)
            static = head.startswith("static") or head.startswith("inline static")
            # a function its module's exempt public header declares keeps that name (C-NAME-1)
            ok = (
                static or name is None or name.startswith(prefix) or name in exempt or (mod == "app" and name == "main")
            )
            if not ok:
                out.append(Violation(path, line, "C-NAME-1", f"{name} is neither static nor {prefix}<verb>_<noun>"))
            continue
        if pm := PSP_GLOBALS.match(head):
            if path != MODULE_INFO:
                out.append(Violation(path, line, "C-NAME-2", f"{pm.group(1)} outside {MODULE_INFO}"))
            continue
        if re.match(r"^(typedef|extern|struct\s+\w+\s*$|enum\b|union\s+\w+\s*$)", head) or _is_signature(head):
            continue
        if re.match(r"^(?:[A-Z_][A-Z0-9_]*|_Static_assert)\s*\(", head):
            continue  # a file-scope macro use or a static assertion (C11 _Static_assert)
        name_m = re.search(r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\]\s*)*(?:=.*)?$", head, re.S)
        name = name_m.group(1) if name_m else "?"
        if not head.startswith("static"):
            out.append(Violation(path, line, "C-NAME-2", f"non-static file-scope variable {name}"))
        elif not re.search(r"\bconst\b", head.split("=")[0]) and not re.fullmatch(r"s(_\w+)?", name):
            out.append(Violation(path, line, "C-NAME-2", f"file-scope state {name} is not the struct s / s_<what>"))
    return out


def check_names(view: View) -> list[Violation]:
    out: list[Violation] = []
    for path, text in _engine_files(view):
        mod = engine_module(path)
        if mod is None:
            continue
        if is_public_header(view, path, mod):
            out += _public_header_names(path, text, mod, is_exempt_header(view, path, mod))
        if path.endswith(".c"):
            out += _file_scope_names(path, strip_c(text), mod, exempt_functions(view, mod))
    return out


# ---- deps: C-MOD-1, A-DEP-1, C-MOD-2 (system includes) ---------------------------------------------


def _edges(view: View) -> tuple[list[Violation], dict[str, dict[str, tuple[str, int]]]]:
    mods = runtime_modules(view)
    out: list[Violation] = []
    graph: dict[str, dict[str, tuple[str, int]]] = {}
    for path, text in _engine_files(view):
        mod = engine_module(path)
        if mod is None:
            continue
        layer = mods.get(mod, {}).get("layer")
        for line, kind, inc in includes(text):
            if kind == "<":
                if not inc.startswith("psp") or path == VFPU:
                    continue
                if layer != 1:
                    out.append(Violation(path, line, "C-MOD-2", f"PSPSDK header <{inc}> outside layer 1 ({mod})"))
                elif inc not in SDK_HEADERS.get(mod, ()) + SDK_SHARED:
                    msg = (
                        f"PSPSDK header <{inc}> is not one of {mod}'s (its firmware family, architecture.md section 2)"
                    )
                    out.append(Violation(path, line, "C-MOD-2", msg))
                continue
            top = inc.split("/", 1)[0]
            if "/" not in inc or top == mod or top not in mods:
                continue  # own header, or not a module path
            if inc != f"{top}/{top}.h" and inc.removeprefix(f"{top}/") not in exempt_headers(view, top):
                out.append(Violation(path, line, "C-MOD-1", f"{inc} is not a public header of {top}"))
                continue
            graph.setdefault(mod, {}).setdefault(top, (path, line))
    return out, graph


def _cycle(graph: dict[str, dict[str, tuple[str, int]]]) -> list[str] | None:
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(v: str) -> list[str] | None:
        state[v] = 1
        stack.append(v)
        for w in sorted(graph.get(v, {})):
            if state.get(w) == 1:
                return [*stack[stack.index(w) :], w]
            if w not in state and (c := visit(w)):
                return c
        stack.pop()
        state[v] = 2
        return None

    for v in sorted(graph):
        if v not in state and (c := visit(v)):
            return c
    return None


def check_deps_c(view: View) -> list[Violation]:
    out, graph = _edges(view)
    if not graph:
        return out
    mods = runtime_modules(view)
    for m, targets in sorted(graph.items()):
        for d, (path, line) in sorted(targets.items()):
            if d not in mods.get(m, {}).get("deps", []):
                out.append(Violation(path, line, "A-DEP-1", f"{m} includes {d}/{d}.h but {d} is not in its deps"))
            elif mods[d]["layer"] > mods[m]["layer"]:
                out.append(Violation(path, line, "A-DEP-1", f"upward edge {m} (layer {mods[m]['layer']}) -> {d}"))
    cyc = _cycle(graph)
    if cyc:
        path, line = graph[cyc[-2]][cyc[-1]]
        out.append(Violation(path, line, "A-DEP-1", "include cycle " + " -> ".join(cyc)))
    return out


# ---- api: C-MOD-2 (identifiers), C-MEM-2, C-THR-1, C-THR-3, C-ERR-4 ----------------------------------

# Firmware ownership (architecture.md section 2: each layer-1 module is the single owner of its
# firmware family). Identifier prefix -> the one module that may use it, the longer prefix first; a
# firmware call of no family is a violation in every module (a new family is a design decision).
FAMILIES = (
    ("sceKernelDcache", "sys"),
    ("sceKernel", "sys"),
    ("scePower", "sys"),
    ("sceRtc", "sys"),
    ("sceUtilityGetSystemParam", "sys"),
    ("sceUtilityLoadModule", "sys"),
    ("sceUtilityUnloadModule", "sys"),
    ("sceIo", "io"),
    ("sceGum", "gpu"),
    ("sceGu", "gpu"),
    ("sceGe", "gpu"),
    ("sceDisplay", "gpu"),
    ("pspDebugScreen", "gpu"),
    ("sceAudiocodec", "snd"),
    ("sceAudio", "snd"),
    ("sceSas", "snd"),
    ("sceMp3", "snd"),
    ("sceAtrac", "snd"),
    ("sceMpeg", "mpeg"),
    ("scePsmf", "mpeg"),
    ("sceVideocodec", "mpeg"),
    ("sceCtrl", "pad"),
    ("sceUtilitySavedata", "dlg"),
    ("sceUtilityMsgDialog", "dlg"),
)
# the PSPSDK headers (psp/sdk/include of the pinned release) each layer-1 module may include: those
# that declare its family, plus the type headers every one may use
SDK_SHARED = ("psptypes.h", "pspkerneltypes.h")
SDK_HEADERS: dict[str, tuple[str, ...]] = {
    "sys": (
        "pspkernel.h",
        "pspthreadman.h",
        "pspsysmem.h",
        "pspsuspend.h",
        "pspintrman.h",
        "psputils.h",
        "psploadexec.h",
        "pspmodulemgr.h",
        "pspmoduleinfo.h",
        "psppower.h",
        "psprtc.h",
        "psputility.h",
        "psputility_sysparam.h",
        "psputility_modules.h",
        "psputility_avmodules.h",
    ),
    "io": (
        "pspiofilemgr.h",
        "pspiofilemgr_fcntl.h",
        "pspiofilemgr_stat.h",
        "pspiofilemgr_dirent.h",
        "pspiofilemgr_devctl.h",
    ),
    "gpu": ("pspgu.h", "pspgum.h", "pspge.h", "pspdisplay.h", "pspdebug.h"),
    "snd": ("pspaudio.h", "pspaudiocodec.h", "pspsascore.h", "pspmp3.h", "pspatrac3.h"),
    "mpeg": ("pspmpeg.h", "pspmpegbase.h", "pspvideocodec.h"),
    "pad": ("pspctrl.h",),
    "dlg": ("psputility.h", "psputility_savedata.h", "psputility_msgdialog.h"),
}
# firmware names as PSPSDK spells them, `__sceSas*` (the SAS core's) included, matched without the underscores
_IDENT = re.compile(r"\b(?:__)?(sce[A-Z]\w*|pspDebugScreen\w*|us_io_\w+|us_sys_thread_start)\b")


def _owner(name: str) -> str | None:
    for prefix, mod in FAMILIES:
        if name.startswith(prefix):
            return mod
    return None


# the more specific rules first: (matches the name, modules allowed, rule, message)
SPECIFIC: tuple[tuple[Callable[[str], bool], tuple[str, ...], str, str], ...] = (
    (
        lambda n: n.startswith("sceKernelDcache"),
        ("sys",),
        "C-MEM-2",
        "raw {n} outside sys (use us_sys_dma_to_device / _from_device)",
    ),
    (lambda n: n == "sceGuTexImage", ("gpu",), "C-MEM-2", "sceGuTexImage outside gpu (bind through us_gpu_tex_bind)"),
    (lambda n: n == "sceKernelCreateThread", ("sys",), "C-THR-1", "threads are created only by sys"),
    (lambda n: n == "us_sys_thread_start", ("app", "sys"), "C-THR-1", "threads are started only by app"),
    (
        lambda n: n.startswith("us_io_"),
        ("io", "loader", "pack", "diag"),
        "C-THR-3",
        "{n} called from {m} (file IO only from loader, pack at boot, diag)",
    ),
)


def _api_rule(name: str, mod: str, layer: int) -> tuple[str, str] | None:
    """The rule a use of `name` in module `mod` breaks, the most specific first."""
    for match, allowed, rule, msg in SPECIFIC:
        if match(name):
            return (rule, msg.format(n=name, m=mod)) if mod not in allowed else None
    owner = _owner(name)
    if owner is not None and owner != mod:
        return "C-MOD-2", f"{name} belongs to {owner}, used in {mod}"
    if owner is None and name.startswith("sce"):
        where = "outside layer 1" if layer != 1 else f"in {mod}: no module owns its family (architecture.md section 2)"
        return "C-MOD-2", f"firmware call {name} {where}"
    return None


@cache
def sdk_returns(include_dir: str) -> dict[str, bool]:
    """sce function -> whether it returns a value, from the PSPSDK prototypes."""
    out: dict[str, bool] = {}
    proto = re.compile(r"^[ \t]*((?:[A-Za-z_]\w*[ \t\*]+)+)(?:__)?(sce[A-Z]\w*)[ \t]*\(", re.M)
    for h in sorted(Path(include_dir).rglob("*.h")):
        code = strip_c(h.read_text(encoding="utf-8", errors="replace"))
        for m in proto.finditer(code):
            words = [w for w in re.findall(r"\w+", m.group(1)) if w not in ("extern", "static", "inline", "const")]
            if not words or words[0] == "return":
                continue
            # SceVoid is the SDK's own name for void (psptypes.h: typedef void SceVoid)
            out.setdefault(m.group(2), words not in (["void"], ["SceVoid"]) or "*" in m.group(1))
    return out


def _sdk_include() -> str:
    return str(Path(os.environ.get("PSPDEV", str(Path("~/pspdev").expanduser()))) / "psp" / "sdk" / "include")


_DISCARD = re.compile(r"(?:^|[;{}]|\(\s*void\s*\))\s*(?:__)?(sce[A-Z]\w*)\s*\(", re.M)


def check_api_c(view: View) -> list[Violation]:
    mods = runtime_modules(view)
    out: list[Violation] = []
    returns: dict[str, bool] | None = None
    for path, text in _engine_files(view):
        mod = engine_module(path)
        if mod is None or path == VFPU:
            continue
        layer = mods.get(mod, {}).get("layer", -1)
        code = strip_c(text)
        for m in _IDENT.finditer(code):
            hit = _api_rule(m.group(1), mod, layer)
            if hit:
                out.append(Violation(path, line_of(code, m.start()), hit[0], hit[1]))
        if layer == 1:
            returns = returns if returns is not None else sdk_returns(_sdk_include())
            for m in _DISCARD.finditer(_blank_pp(code)):
                if returns.get(m.group(1)):
                    out.append(
                        Violation(
                            path, line_of(code, m.start(1)), "C-ERR-4", f"the result of {m.group(1)} is discarded"
                        )
                    )
    return out


# ---- ban: C-MEM-1, C-ERR-2, C-ERR-3, C-FLT-1 ---------------------------------------------------------

BANS = (
    (
        re.compile(r"\b(malloc|calloc|realloc|free|memalign|strdup)\s*\("),
        "C-MEM-1",
        "{} is not allowed; take memory from the module arena",
    ),
    (re.compile(r"\b(setjmp|longjmp|exit|_exit|abort)\s*\("), "C-ERR-2", "{} is not allowed; return a us_err_t"),
    (re.compile(r"\b(errno)\b"), "C-ERR-2", "{} is not allowed; return a us_err_t"),
    (re.compile(r"\b(assert)\s*\("), "C-ERR-3", "{} from <assert.h>; use US_ASSERT"),
    (re.compile(r"\b(double)\b"), "C-FLT-1", "{} in the runtime (the FPU is single precision)"),
)
BANNED_HEADERS = {"assert.h": "C-ERR-3", "errno.h": "C-ERR-2", "setjmp.h": "C-ERR-2"}


_FMT_OFF = re.compile(r"//\s*clang-format\s+off\b")


def check_ban(view: View) -> list[Violation]:
    from .repo_rules import is_generated

    out: list[Violation] = []
    for path in view.files():  # C-FMT-1 over every C file of the tree
        if path.endswith(C_EXT) and not is_generated(path):
            text = view.text(path) or ""
            for m in _FMT_OFF.finditer(text):
                msg = "a clang-format off region outside a generated file (only G-GEN-1 files hold one)"
                out.append(Violation(path, line_of(text, m.start()), "C-FMT-1", msg))
    for path, text in _engine_files(view):
        for line, kind, inc in includes(text):
            if kind == "<" and inc in BANNED_HEADERS:
                out.append(Violation(path, line, BANNED_HEADERS[inc], f"<{inc}> is not allowed"))
        code = _blank_pp(strip_c(text))
        for rx, rule, msg in BANS:
            for m in rx.finditer(code):
                out.append(Violation(path, line_of(code, m.start()), rule, msg.format(m.group(1))))
    return out


# ---- doc: C-DOC-1, C-ERR-1 -----------------------------------------------------------------------------


def _documented(lines: list[str], first: int) -> bool:
    k = first - 2
    while k >= 0 and re.fullmatch(r"\s*(US_THREADS\([^)]*\)|US_MUST_CHECK|US_NORETURN)\s*", lines[k]):
        k -= 1
    return k >= 0 and lines[k].lstrip().startswith("//")


def check_doc(view: View) -> list[Violation]:
    out: list[Violation] = []
    for path, text in _engine_files(view):
        if not path.endswith(".h"):
            continue
        code = strip_c(text)
        lines = text.split("\n")
        public = (mod := engine_module(path)) is not None and is_public_header(view, path, mod)
        for it in toplevel(code):
            first = line_of(code, _skip_ws(it.head, it.offset))
            head = it.head.strip()
            err = re.match(r"^(?:static\s+)?us_err_t\b", ATTR.sub("", head))
            if it.kind == "decl" and _is_signature(head) and err and "US_MUST_CHECK" not in head:
                out.append(
                    Violation(path, first, "C-ERR-1", f"{func_name(head)} returns us_err_t without US_MUST_CHECK")
                )
            if public and not _documented(lines, first):
                out.append(Violation(path, first, "C-DOC-1", "a public declaration without its comment above it"))
        if public:
            for m in re.finditer(r"^[ \t]*#[ \t]*define[ \t]+(\w+)", text, re.M):
                if not m.group(1).endswith("_H") and not _documented(lines, line_of(text, m.start())):
                    out.append(
                        Violation(path, line_of(text, m.start()), "C-DOC-1", f"macro {m.group(1)} without its comment")
                    )
    return out


# ---- tests: C-TEST-1 -------------------------------------------------------------------------------------


def check_tests_c(view: View) -> list[Violation]:
    mods = runtime_modules(view)
    out: list[Violation] = []
    have = set(view.ctx_files())
    for m, spec in sorted(mods.items()):
        if spec.get("layer") not in (0, 2, 3, 4):
            continue
        logic = [f for f in view.files() if f.startswith(f"engine/src/{m}/") and f.endswith(".c")]
        if logic and f"engine/tests/test_{m}.c" not in have:
            out.append(Violation(logic[0], 1, "C-TEST-1", f"module {m} has logic but no engine/tests/test_{m}.c"))
    return out
