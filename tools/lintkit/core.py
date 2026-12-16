# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""File views, the violation record, the rule table and the scoping every check shares.

A check reads files through a View: the repository (every tracked or untracked-but-not-ignored
file, the lint fixtures left out) or a fixture (one file standing for a path of the repository, or
a `*.tree` folder standing for part of it). Context the checks consult (the specs, the design
documents, the Stage 0 results, the list of existing files) comes from the repository; a fixture
tree's own files take precedence.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = "tools/lint_fixtures/"
SCAN_EXCLUDED = (FIXTURES,)

STYLE = "docs/design/style.md"
TESTING = "docs/design/testing.md"

# every rule a check of lint.py reports, with the subcommands that report it
RULES: dict[str, tuple[str, ...]] = {
    "C-NAME-1": ("names",),
    "C-NAME-2": ("names",),
    "C-MOD-1": ("deps",),
    "A-DEP-1": ("deps",),
    "C-MOD-2": ("deps", "api"),
    "A-DEP-2": ("deps",),
    "L-CR-4": ("deps",),
    "C-ERR-4": ("api",),
    "C-MEM-2": ("api",),
    "C-THR-1": ("api",),
    "C-THR-3": ("api",),
    "P-SUB-1": ("api",),
    "C-FMT-1": ("ban",),
    "C-MEM-1": ("ban",),
    "C-ERR-2": ("ban",),
    "C-ERR-3": ("ban",),
    "C-FLT-1": ("ban",),
    "G-DET-1": ("det",),
    "G-DATA-1": ("data",),
    "G-DATA-2": ("data",),
    "L-CR-3": ("data",),
    "P-TEST-1": ("data",),
    "G-GEN-1": ("prov",),
    "G-SPDX-1": ("prov",),
    "L-CR-2": ("prov",),
    "C-CMT-1": ("prov",),
    "L-CR-5": ("prov",),
    "G-LANG-1": ("lang",),
    "D-FACT-1": ("cite",),
    "G-WHY-1": ("adr",),
    "A-ADR-1": ("adr",),
    "D-ADR-1": ("adr",),
    "D-LINK-1": ("links",),
    "A-BGI-1": ("bgi",),
    "G-SIZE-1": ("size",),
    "C-DOC-1": ("doc",),
    "C-ERR-1": ("doc",),
    "C-TEST-1": ("tests",),
    "D-MOD-1": ("tests",),
    "C-THR-2": ("thr",),
    "C-THR-4": ("thr", "link"),
    "C-VLA-1": ("stack",),
    "T-SPEC": ("coverage",),
    "T-DATA-CENSUS": ("coverage",),
}


def name_hash(name: str) -> str:
    """A game file's or asset's name as the repository writes it (ruling LR-77): the FNV-1a 64 of its UTF-8 in lower
    case, 16 hex digits (utsusemi.common.name_hash)."""
    h = 0xCBF29CE484222325
    for b in name.lower().encode("utf-8"):
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


# names that begin with digits and go on with a hyphen or letters (D-FACT-1 identifiers): only these (a game file's name
# is written as its hash, G-DATA-2)
DIGIT_NAMES = frozenset({"3D", "2D", "16-bit-alias"})
HASH16 = re.compile(r"[0-9a-f]{16}")  # a site's or a game name's FNV-1a 64 (G-DATA-2): an identifier, not a number


def digit_name(word: str) -> bool:
    """A D-FACT-1 identifier that begins with digits: a listed name, or a 16-hex-digit hash."""
    return word in DIGIT_NAMES or HASH16.fullmatch(word) is not None


def doc_of(rule: str) -> str:
    """The document anchor a rule's message cites."""
    if rule.startswith("T-"):
        return f"{TESTING}#{rule.lower()}"
    return f"{STYLE}#{rule.lower()}"


@dataclass(frozen=True, order=True)
class Violation:
    path: str
    line: int
    rule: str
    message: str

    @property
    def doc(self) -> str:
        return doc_of(self.rule)

    def text(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: {self.rule} {self.message} ({self.doc})"

    def as_json(self) -> dict[str, Any]:
        return {"rule": self.rule, "path": self.path, "line": self.line, "message": self.message, "doc": self.doc}


class LintError(Exception):
    """A check cannot run (missing input, malformed spec): exit 2, not a violation."""


# what a check says about itself that is no violation (a part it could not run and why), each once; lint.py prints
# them on stderr, one line each, and in its --json document
NOTES: list[str] = []


def note(text: str) -> None:
    if text not in NOTES:
        NOTES.append(text)


# ---- views ----------------------------------------------------------------------------------------


def _decode(data: bytes) -> str | None:
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


class View:
    """Files to check and the context they are checked against."""

    root = ROOT

    def __init__(self, files: dict[str, bytes] | None, overlay: dict[str, bytes] | None = None) -> None:
        self._files = files  # None: the repository's files
        self._overlay = overlay or {}
        self._repo_files: list[str] | None = None

    # the files to check
    def files(self) -> list[str]:
        if self._files is not None:
            return sorted(self._files)
        return [f for f in self.repo_files() if not f.startswith(SCAN_EXCLUDED)]

    def data(self, path: str) -> bytes:
        if self._files is not None and path in self._files:
            return self._files[path]
        if path in self._overlay:
            return self._overlay[path]
        return (ROOT / path).read_bytes()

    def text(self, path: str) -> str | None:
        return _decode(self.data(path))

    # context: the repository, under the fixture's own files
    def repo_files(self) -> list[str]:
        if self._repo_files is None:
            out = subprocess.run(
                ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                cwd=ROOT,
                capture_output=True,
                check=True,
            ).stdout
            self._repo_files = sorted(p for p in out.decode("utf-8").split("\0") if p and (ROOT / p).is_file())
        return self._repo_files

    def ctx_exists(self, path: str) -> bool:
        if (self._files is not None and path in self._files) or path in self._overlay:
            return True
        return (ROOT / path).exists()

    def ctx_text(self, path: str) -> str | None:
        if (self._files is not None and path in self._files) or path in self._overlay:
            return self.text(path)
        p = ROOT / path
        return _decode(p.read_bytes()) if p.is_file() else None

    def ctx_files(self) -> list[str]:
        """Every file of the repository, with the fixture's files added."""
        extra = list(self._files or {}) + list(self._overlay)
        return sorted(set(self.repo_files()) | set(extra))

    def is_fixture(self) -> bool:
        return self._files is not None


def repo_view() -> View:
    return View(None)


_FIXTURE_PATH = re.compile(r"lint-path:\s*(\S+)")


def fixture_view(fixture: Path) -> View:
    """A fixture: one file whose first lines name the repository path it stands for
    (`lint-path: <path>`), or a `*.tree` folder whose files stand at their relative paths."""
    if fixture.is_dir():
        files = {str(p.relative_to(fixture)): p.read_bytes() for p in sorted(fixture.rglob("*")) if p.is_file()}
        return View(files)
    data = fixture.read_bytes()
    head = data[:400].decode("utf-8", "replace")
    m = _FIXTURE_PATH.search(head)
    if not m:
        raise LintError(f"{fixture}: a fixture file names its repository path (lint-path: <path>) in its first lines")
    return View({m.group(1): data})


# ---- shared readers ---------------------------------------------------------------------------------


def load_toml(view: View, path: str) -> dict[str, Any]:
    text = view.ctx_text(path)
    if text is None:
        raise LintError(f"{path} is missing")
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise LintError(f"{path}: {exc}") from exc


def manifest(view: View) -> dict[str, Any]:
    return load_toml(view, "spec/modules.toml")


def runtime_modules(view: View) -> dict[str, dict[str, Any]]:
    m: dict[str, dict[str, Any]] = manifest(view).get("runtime", {})
    return m


def line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def strip_c(text: str) -> str:
    """C source with comments, string and character literals blanked (newlines and columns kept)."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            j = min(j + 1, n)
            out.append(c + " " * (j - i - 2) + c if j - i >= 2 else c)
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


# ---- scoping (docs/design/style.md status paragraph; the brief's rule scope) -------------------------

C_EXT = (".c", ".h")
CODE_EXT = (".c", ".h", ".S", ".py", ".pyi", ".sh")


def is_engine_c(path: str) -> bool:
    return path.startswith("engine/") and path.endswith(C_EXT)


def engine_module(path: str) -> str | None:
    m = re.match(r"engine/src/([a-z0-9_]+)/", path)
    return m.group(1) if m else None


def is_bench(path: str) -> bool:
    return path.startswith("bench/")


def is_source(path: str) -> bool:
    """A source file: carries the provenance line (C, Python, shell, make)."""
    return path.endswith(CODE_EXT) or Path(path).name == "Makefile" or path.endswith(".mk")


def is_python_scope(path: str) -> bool:
    """The Python the generic rules apply to (converter sources and tests, repository tools)."""
    return path.endswith((".py", ".pyi")) and path.startswith(("converter/src/", "converter/tests/", "tools/"))


def is_utsusemi(path: str) -> bool:
    return path.startswith("converter/src/utsusemi/")


def py_module(path: str) -> str | None:
    """converter/src/utsusemi/a/b.py -> utsusemi.a.b (packages: their __init__)."""
    if not (path.startswith("converter/src/") and path.endswith(".py")):
        return None
    parts = path[len("converter/src/") : -3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def iter_lines(text: str) -> Iterable[tuple[int, str]]:
    return enumerate(text.split("\n"), 1)
