# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: docs/design/subsystems/converter.md section 4 (the incremental cache: an asset's bytes under the
# hash of its inputs, its encoder's version and its parameters).
"""The digest of the code a set of definitions reaches: what the incremental cache keys an encoder's version by, so
that a change to code an asset's encoding does not reach keeps its cache (`psp.package`).

From each root (a module of the converter's package and a top-level name in it) the reach follows names, definition by
definition: a top-level function, class, assignment or type alias reaches every name it uses; a name an import binds
(at the top or inside a function) reaches the definition it names in its module; `alias.name` on a module reaches that
top-level name (through submodules, `alias.sub.name`); a module used other than through an attribute reaches all of
it. A module reached also reaches its packages' and its own top-level statements that bind no name, and the
definitions a decorator other than a known pure one (`PURE`) wraps: what runs on import. A name used only in an
annotation is not followed (the converter's modules do not evaluate annotations), and neither are the imports under
`if TYPE_CHECKING:` nor an import whose name nothing uses (the converter imports nothing for its side effects). Only
the converter's package is followed: another module is a pinned dependency (`converter/uv.lock`, the interpreter), and
a root outside the package (a test's fake) adds nothing. An extension module (`<package>._native`) reaches its C
sources (`<package>/_native*.c`, `.h`) and `converter/setup.py`, its build flags.

The digest is the SHA-256 over every reached statement's syntax tree (`ast.dump`: comments, layout and docstrings do
not count) and every reached C file's bytes, sorted. Data a reached function reads while it runs (a tool's pin, a
profile table) is not code: the caller puts it into its key."""

from __future__ import annotations

import ast
import hashlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ConverterError
from .repo import PACKAGE_DIR as PACKAGE_DIR
from .repo import repo_file

PACKAGE = "utsusemi"
NATIVE = "_native"  # an extension module's last name: `<package>._native`, built from `<package>/_native*.c`
PURE = frozenset({"dataclass", "property", "staticmethod", "classmethod", "cached_property", "cache", "lru_cache"})

Root = tuple[str, str]  # (module, top-level name)
Target = tuple[str, str | None]  # what an import binds: (module, name in it), or (module, None) for the module


class CodeDigestError(ConverterError):
    """A root whose definition the converter's package does not hold."""


@dataclass(frozen=True)
class _Module:
    """A parsed module: its package, its top-level statements, the statements that bind each name, its import
    bindings and the statements reached with the module (see the module text)."""

    name: str
    package: str
    stmts: tuple[ast.stmt, ...]
    defs: dict[str, list[int]] = field(default_factory=dict)
    binds: dict[str, Target] = field(default_factory=dict)
    always: list[int] = field(default_factory=list)


class Reach:
    """The definitions reached from roots (see the module text) in the package `package` in the folder `root`, whose
    extension modules `setup` builds."""

    def __init__(self, package: str = PACKAGE, root: Path = PACKAGE_DIR, setup: Path | None = None) -> None:
        self.package, self.root = package, root
        beside = repo_file("converter/setup.py") if root == PACKAGE_DIR else root.parents[1] / "setup.py"
        self.setup = setup if setup is not None else beside
        self.statements: dict[tuple[str, int], ast.stmt] = {}
        self.natives: set[str] = set()
        self._mods: dict[str, _Module | None] = {}
        self._whole: set[str] = set()

    def digest(self, roots: Iterable[Root]) -> str:
        """The SHA-256 of what the roots reach (see the module text)."""
        for module, name in roots:
            if not self._ours(module):
                continue
            m = self._parse(module)
            if m is None or (name not in m.defs and name not in m.binds):
                raise CodeDigestError(f"no definition {name!r} in module {module!r}")
            self.name(module, name)
        lines = [f"{mod}\0{ast.dump(s)}" for (mod, _), s in self.statements.items()]
        for module in self.natives:
            folder = self.root.joinpath(*module.split(".")[1:-1])
            files = sorted(p for p in folder.iterdir() if p.name.startswith(NATIVE) and p.suffix in (".c", ".h"))
            lines += [f"{p.relative_to(self.root).as_posix()}\0{_sha256(p)}" for p in files]
            lines.append(f"setup.py\0{_sha256(self.setup)}")
        return hashlib.sha256("\n".join(sorted(lines)).encode("utf-8")).hexdigest()

    # ---- modules -----------------------------------------------------------------------------------------------------

    def _ours(self, module: str) -> bool:
        return module == self.package or module.startswith(self.package + ".")

    def _native(self, module: str) -> bool:
        return self._ours(module) and module.rpartition(".")[2] == NATIVE

    def _file(self, module: str) -> tuple[Path, bool] | None:
        """The module's source file and whether it is a package (None: not a Python module of the package)."""
        if not self._ours(module):
            return None
        base = self.root.joinpath(*module.split(".")[1:])
        if (base / "__init__.py").is_file():
            return base / "__init__.py", True
        if base.with_suffix(".py").is_file():
            return base.with_suffix(".py"), False
        return None

    def _is_module(self, module: str) -> bool:
        return self._native(module) or self._file(module) is not None

    def _parse(self, module: str) -> _Module | None:
        if module in self._mods:
            return self._mods[module]
        found = self._file(module)
        if found is None:
            self._mods[module] = None
            return None
        path, is_package = found
        m = _Module(module, module if is_package else module.rpartition(".")[0], _statements(path))
        for i, s in enumerate(m.stmts):
            if _type_checking(s):
                continue
            if isinstance(s, (ast.Import, ast.ImportFrom)):
                for local, target in _imports(s, m.package):
                    if local == "*":
                        m.always.append(i)
                    else:
                        m.binds[local] = target
            elif isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                m.defs.setdefault(s.name, []).append(i)
                if any(_decorator(d) not in PURE for d in s.decorator_list):
                    m.always.append(i)
            elif isinstance(s, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.TypeAlias)):
                targets = (
                    s.targets if isinstance(s, ast.Assign) else [s.name if isinstance(s, ast.TypeAlias) else s.target]
                )
                for name in (n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)):
                    m.defs.setdefault(name, []).append(i)
            elif not _docstring(s):
                m.always.append(i)
        self._mods[module] = m
        return m

    # ---- reaching ----------------------------------------------------------------------------------------------------

    def module(self, module: str) -> None:
        """A module used whole: every top-level statement."""
        if self._native(module):
            self.natives.add(module)
            return
        m = self._parse(module)
        if m is None or module in self._whole:
            return
        self._whole.add(module)
        self._prologue(m)
        for i, s in enumerate(m.stmts):
            if not _type_checking(s) and not _docstring(s):
                self._stmt(m, i)

    def name(self, module: str, name: str) -> None:
        """A top-level name of a module: the statements that bind it, or what its import names."""
        m = self._parse(module)
        if m is None:
            return
        self._prologue(m)
        if name in m.defs:
            for i in m.defs[name]:
                self._stmt(m, i)
        elif name in m.binds:
            self._use(m.binds[name], [])

    def _prologue(self, m: _Module) -> None:
        parts = m.name.split(".")
        for k in range(1, len(parts) + 1):  # its packages run before it
            p = m if k == len(parts) else self._parse(".".join(parts[:k]))
            if p is not None:
                for i in p.always:
                    self._stmt(p, i)

    def _use(self, target: Target, chain: list[str]) -> None:
        """A use of what an import binds, with the attributes taken on it (`alias.a.b`)."""
        module, name = target
        if name is not None:
            if not self._is_module(f"{module}.{name}"):
                self.name(module, name)  # a definition: what its attributes are is inside it
                return
            module = f"{module}.{name}"
        for attr in chain:
            if self._native(module):
                break
            if not self._is_module(f"{module}.{attr}"):
                self.name(module, attr)
                return
            p = self._parse(module)
            if p is not None:
                self._prologue(p)
            module = f"{module}.{attr}"
        self.module(module)

    def _stmt(self, m: _Module, i: int) -> None:
        if (m.name, i) in self.statements:
            return
        s = m.stmts[i]
        self.statements[(m.name, i)] = s
        binds = dict(m.binds)
        for n in ast.walk(s):  # an import inside a function binds its names for the whole statement
            if isinstance(n, (ast.Import, ast.ImportFrom)) and n is not s:
                binds |= {local: t for local, t in _imports(n, m.package) if local != "*"}
        for name, chain in _uses(s, frozenset()):
            if name in binds:
                self._use(binds[name], chain)
            elif name in m.defs:
                self.name(m.name, name)


def digest(roots: Iterable[Root], package: str = PACKAGE, root: Path = PACKAGE_DIR, setup: Path | None = None) -> str:
    """The SHA-256 of the code the roots reach (see the module text)."""
    return Reach(package, root, setup).digest(roots)


# ---- syntax ---------------------------------------------------------------------------------------------------------


def _type_checking(node: ast.stmt) -> bool:
    return isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test)


def _docstring(node: ast.stmt) -> bool:
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def _imports(node: ast.Import | ast.ImportFrom, package: str) -> Iterator[tuple[str, Target]]:
    """(local name, target) of each name an import binds; `*` for a star import."""
    if isinstance(node, ast.Import):
        for a in node.names:
            if a.asname:
                yield a.asname, (a.name, None)
            else:  # `import a.b` binds `a`
                yield a.name.split(".")[0], (a.name.split(".")[0], None)
        return
    module = node.module or ""
    if node.level:
        base = package.split(".")
        module = ".".join(base[: len(base) - (node.level - 1)] + ([node.module] if node.module else []))
    for a in node.names:
        yield ("*", (module, None)) if a.name == "*" else (a.asname or a.name, (module, a.name))


def _decorator(d: ast.expr) -> str:
    while isinstance(d, ast.Call):
        d = d.func
    if isinstance(d, ast.Attribute):
        return d.attr
    return d.id if isinstance(d, ast.Name) else ""


def _children(node: ast.AST) -> Iterator[ast.AST]:
    """The node's children but its annotations (not followed: see the module text)."""
    for name, value in ast.iter_fields(node):
        if name in ("annotation", "returns"):
            continue
        if isinstance(value, ast.AST):
            yield value
        elif isinstance(value, list):
            yield from (v for v in value if isinstance(v, ast.AST))


COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _uses(node: ast.AST, local: frozenset[str]) -> Iterator[tuple[str, list[str]]]:
    """Every global name the node uses (a name its function binds is local there, Python's rule; a comprehension's
    targets are its own) with the attributes taken on it (`name.a.b`: ["a", "b"])."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        a = node.args
        outer = [*getattr(node, "decorator_list", []), *a.defaults, *(d for d in a.kw_defaults if d is not None)]
        for n in outer:  # evaluated where the function is defined
            yield from _uses(n, local)
        body = node.body if isinstance(node.body, list) else [node.body]
        params = {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if x is not None}
        inner = local | params | _bound(body)
        for n in body:
            yield from _uses(n, inner)
    elif isinstance(node, COMPREHENSIONS):
        gens = node.generators
        yield from _uses(gens[0].iter, local)  # evaluated in the enclosing scope
        inner = local | {n.id for g in gens for n in ast.walk(g.target) if isinstance(n, ast.Name)}
        rest: list[ast.AST] = [*(g.iter for g in gens[1:]), *(c for g in gens for c in g.ifs)]
        rest += [node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]
        for n in rest:
            yield from _uses(n, inner)
    elif isinstance(node, ast.Attribute):
        chain: list[str] = []
        base: ast.expr = node
        while isinstance(base, ast.Attribute):
            chain.append(base.attr)
            base = base.value
        if not isinstance(base, ast.Name):
            yield from _uses(base, local)
        elif base.id not in local:
            yield base.id, chain[::-1]
    elif isinstance(node, ast.Name):
        if isinstance(node.ctx, ast.Load) and node.id not in local:
            yield node.id, []
    else:  # a class body's names do not hide globals from its methods or itself: not local
        for child in _children(node):
            yield from _uses(child, local)


def _bound(body: list[ast.stmt] | list[ast.expr]) -> set[str]:
    """The names a function's body binds in its own scope (not in nested functions, classes or comprehensions, nor by
    an import: an import's names resolve through it), less those it declares global or nonlocal."""
    out: set[str] = set()
    declared: set[str] = set()
    todo: list[ast.AST] = list(body)
    while todo:
        n = todo.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
            continue
        if isinstance(n, ast.Lambda):
            continue
        if isinstance(n, COMPREHENSIONS):  # only an assignment expression inside one binds here
            out |= {w.target.id for w in ast.walk(n) if isinstance(w, ast.NamedExpr) and isinstance(w.target, ast.Name)}
            continue
        if isinstance(n, (ast.Global, ast.Nonlocal)):
            declared |= set(n.names)
        elif isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            out.add(n.id)
        elif isinstance(n, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and n.name:
            out.add(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            out.add(n.rest)
        todo.extend(ast.iter_child_nodes(n))
    return out - declared


_PARSED: dict[tuple[str, str], tuple[ast.stmt, ...]] = {}  # (path, SHA-256 of the text) -> its statements


def _statements(path: Path) -> tuple[ast.stmt, ...]:
    """A source file's top-level statements without the docstrings of its classes and functions (they do not change
    what code does), parsed once per content."""
    text = path.read_text(encoding="utf-8")
    key = (str(path), hashlib.sha256(text.encode("utf-8")).hexdigest())
    if key not in _PARSED:
        tree = ast.parse(text, str(path))
        for n in ast.walk(tree):
            if (
                isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and n.body
                and _docstring(n.body[0])
            ):
                n.body = n.body[1:] or [ast.Pass()]
        _PARSED[key] = tuple(tree.body)
    return _PARSED[key]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
