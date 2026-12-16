# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The public release (the owner's decisions of 2026-12-13, a fresh history, and of 2026-12-17: a private repository
first, the owner's nick and GitHub noreply address as the author, PLAN.md not shipped).

    publish.py export --out DIR [--from worktree|REV] [--author "NAME <EMAIL>"] [--committer "NAME <EMAIL>"]
                      [--update --message TEXT] [--terms FILE] [--dry-run] [--json]
    publish.py audit --tree DIR [--terms FILE] [--json]

export writes a NEW git repository in DIR (outside this repository; DIR empty, absent, or an earlier export) holding
this repository's files - by default the working tree's tracked and untracked-but-not-ignored files, the gate's view;
`--from REV` a commit's tree - minus what tools/release.toml excludes, audits it, and only then makes its one commit.
With --update, DIR is an earlier export that was published: its history is kept, its tree replaced by this one, and
the audited tree becomes one new commit on top (--message says what changed); the published history is never
rewritten. The commit's author and committer come from the flags; their defaults are placeholders, which only
--dry-run accepts.

The audit (also `audit --tree DIR` on an export):
- G-DATA-2 keyed and by its forms, and the provenance rules (G-SPDX-1, G-GEN-1, L-CR-2, C-CMT-1, L-CR-5): the
  export's own tools/lint.py data prov and tools/reuse_lint.py run in DIR under the names key (the release audit needs
  it: no key, no export);
- secrets: private-key blocks, the token forms of the common hosted services, a password or token assigned a
  literal, the files a secret lives in (a key, a keystore, an env file, a names key outside the lint fixtures), the
  names key's hex or bytes;
- licences: every file's licence - its SPDX header, else REUSE.toml's annotation, else a licence text (LICENSES/),
  a third-party notice (third-party-licenses/) or the release's own licence files - every licence named has its text
  in LICENSES/, GPL-2.0-only only in tools/patches/openbgi/;
- privacy: the owner's personal data - his name and e-mail (this repository's git identity and its history's
  authors), a home folder path (/Users/<name>, /home/<name>, C:\\Users\\<name>), this Mac's names, his GitHub handle
  (outside AUTHORS, where his decision of 2026-12-17 puts his nick), the names of his copies' folders and a
  purchase detail (an order or receipt number), an agent session link, a path into the owner's decision records - in
  every file's path and lines and in the commit's identity. A store's name as the name of an edition (the HD
  edition's download) is product information, not a purchase detail. A finding
  prints its file, line and class, never the value; the values are read on this Mac (git, scutil, an optional terms
  file of `class<TAB>term` lines, default TERMS) and never written anywhere.
It also counts the citations of commits of the private history (a 7-hex id in parentheses), which a reader of the
published repository cannot open: reported, not a failure (README says what they are).

Exit 0 exported (or audited) clean; 1 the audit found something (nothing committed); 2 usage; 3 missing input (the
names key, the source revision).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lintkit import names as gate

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "tools/release.toml"
MARKER = "utsusemi-export"  # in DIR/.git: an export this tool made, which a later export may replace
PLACEHOLDER = "Utsusemi Release <release@example.invalid>"
TERMS = Path.home() / "Projects" / "life" / "psp3000-data" / "publish" / "terms.txt"
MESSAGE = "Utsusemi: the engine, the converter and their tools\n"
FIXTURES = "tools/lint_fixtures/"
PUBLIC_MAIL = frozenset(
    {"gmail.com", "googlemail.com", "icloud.com", "me.com", "mac.com", "outlook.com", "hotmail.com", "live.com"}
    | {"yahoo.com", "proton.me", "protonmail.com", "mail.ru", "yandex.ru", "ya.ru", "users.noreply.github.com"}
)
IDENTITY = re.compile(r"^([^<>]+?)\s*<([^<>\s]+@[^<>\s]+)>$")


class UsageError(Exception):
    """A flag or a folder the export refuses (exit 2)."""


class MissingInputError(Exception):
    """An input the export needs does not exist (exit 3)."""


@dataclass(frozen=True, order=True)
class Finding:
    path: str
    line: int
    kind: str  # SECRET, LICENCE, PRIVACY, EXCLUDE, or a lint rule
    what: str  # the class, never the value

    def text(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: {self.kind} {self.what}"


# ---- the files --------------------------------------------------------------------------------------------------


def glob_rx(glob: str) -> re.Pattern[str]:
    """A release glob as a regular expression over a whole path (`**/` any folders, `**` anything, `*` in a folder)."""
    rx, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            rx, i = rx + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            rx, i = rx + ".*", i + 2
        elif glob[i] == "*":
            rx, i = rx + "[^/]*", i + 1
        else:
            rx, i = rx + re.escape(glob[i]), i + 1
    return re.compile(rx + r"\Z")


@dataclass(frozen=True)
class Exclude:
    path: str
    reason: str
    keep: tuple[str, ...] = ()

    def matches(self, path: str) -> bool:
        return glob_rx(self.path).match(path) is not None and not any(glob_rx(k).match(path) for k in self.keep)


def load_release(root: Path) -> list[Exclude]:
    doc = tomllib.loads((root / RELEASE).read_text(encoding="utf-8"))
    out = []
    for e in doc.get("exclude", []):
        if not str(e.get("reason", "")).strip():
            raise UsageError(f"{RELEASE}: an exclusion without its reason ({e.get('path')})")
        out.append(Exclude(str(e["path"]), str(e["reason"]), tuple(str(k) for k in e.get("keep", []))))
    return out


def _git(root: Path, *args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], cwd=root, input=data, capture_output=True, check=True).stdout


@dataclass(frozen=True)
class Source:
    head: str
    dirty: bool
    files: dict[str, tuple[bytes, bool]]  # path -> (bytes, executable)


def source(root: Path, rev: str) -> Source:
    """This repository's files: the working tree's (tracked, or untracked and not ignored) or a commit's tree."""
    head = _git(root, "rev-parse", "HEAD").decode().strip()
    dirty = bool(_git(root, "status", "--porcelain", "--untracked-files=normal").strip())
    files: dict[str, tuple[bytes, bool]] = {}
    if rev == "worktree":
        listed = _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z").decode().split("\0")
        for p in sorted(x for x in listed if x):
            f = root / p
            if f.is_symlink():
                raise UsageError(f"{p}: a symbolic link (the export copies files only)")
            if f.is_file():
                files[p] = (f.read_bytes(), os.access(f, os.X_OK))
        return Source(head, dirty, files)
    try:
        listing = _git(root, "ls-tree", "-r", "-z", rev).decode().split("\0")
    except subprocess.CalledProcessError as exc:
        raise MissingInputError(f"{rev}: no such revision") from exc
    for row in (r for r in listing if r):
        meta, path = row.split("\t", 1)
        mode, kind, sha = meta.split()
        if kind != "blob" or mode == "120000":
            raise UsageError(f"{path}: not a plain file in {rev} (mode {mode})")
        files[path] = (_git(root, "cat-file", "blob", sha), mode == "100755")
    return Source(_git(root, "rev-parse", rev).decode().strip(), False, files)


def select(files: Iterable[str], excludes: list[Exclude]) -> tuple[list[str], dict[str, str]]:
    """The files the release holds, and each left out with its reason."""
    kept, out = [], {}
    for p in sorted(files):
        hit = next((e for e in excludes if e.matches(p)), None)
        if hit is None:
            kept.append(p)
        else:
            out[p] = hit.reason
    return kept, out


def prepare(out: Path, root: Path, update: bool) -> str | None:
    """DIR outside this repository; absent, empty, or an earlier export: replaced, or with --update its files removed
    and its history kept. The head commit an update goes on top of (None: a new repository)."""
    out = out.resolve()
    if out == root or root in out.parents or out in root.parents:
        raise UsageError(f"{out}: inside (or around) this repository; the export goes outside it")
    ours = (out / ".git" / MARKER).is_file()
    if update:
        if not ours:
            raise UsageError(f"{out}: --update needs an earlier export (its .git/{MARKER})")
        head = _git(out, "rev-parse", "HEAD").decode().strip()
        for child in sorted(out.iterdir()):
            if child.name != ".git":
                shutil.rmtree(child) if child.is_dir() else child.unlink()
        return head
    if out.exists():
        if not out.is_dir():
            raise UsageError(f"{out}: not a folder")
        if any(out.iterdir()):
            if not ours:
                raise UsageError(f"{out}: a folder with files that no export made; give an empty or new one")
            shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    return None


def write_tree(out: Path, src: Source, kept: list[str]) -> None:
    for p in kept:
        data, exe = src.files[p]
        f = out / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        f.chmod(0o755 if exe else 0o644)
    if not (out / ".git").is_dir():
        _git(out, "init", "-q", "-b", "main")
        (out / ".git" / MARKER).write_text("made by tools/publish.py export\n", encoding="ascii")
    _git(out, "read-tree", "--empty")  # the index is exactly the release's files
    _git(out, "add", "-f", "--pathspec-from-file=-", "--pathspec-file-nul", data="\0".join(kept).encode())


# ---- the audit --------------------------------------------------------------------------------------------------


def tree_files(tree: Path) -> list[str]:
    return sorted(p for p in _git(tree, "ls-files", "-z").decode().split("\0") if p)


def _text(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def lint_findings(tree: Path, key: Path) -> tuple[list[Finding], list[str]]:
    """The export's own lint.py data prov in DIR under the names key: G-DATA-2 keyed and by its forms, G-DATA-1, the
    provenance rules. Its notes come back too (a skipped keyed search would be one: the audit refuses it)."""
    env = {**os.environ, gate.KEY_ENV: str(key), "PYTHONDONTWRITEBYTECODE": "1"}
    cmd = [sys.executable, "-I", "-B", str(tree / "tools" / "lint.py"), "data", "prov", "--json"]
    run = subprocess.run(cmd, cwd=tree, env=env, capture_output=True, text=True, check=False)
    if run.returncode not in (0, 1):
        raise MissingInputError(f"the export's lint.py could not run (exit {run.returncode}): {run.stderr.strip()}")
    doc = json.loads(run.stdout)
    found = [Finding(v["path"], int(v["line"]), v["rule"], v["message"]) for v in doc["violations"]]
    reuse = tree / "tools" / "reuse_lint.py"  # the gate's REUSE check (its analyze step), on the export as it is
    cmd = [sys.executable, "-I", "-B", str(reuse), "--quiet"]
    if not reuse.is_file():
        found.append(Finding("tools/reuse_lint.py", 0, "G-SPDX-1", "the export has no REUSE check"))
    elif subprocess.run(cmd, cwd=tree, env=env, capture_output=True, check=False).returncode != 0:
        found.append(Finding("<tree>", 0, "G-SPDX-1", "reuse lint: not REUSE-compliant (run tools/reuse_lint.py)"))
    return found, [str(n) for n in doc.get("notes", [])]


SECRET_FORMS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("a private key block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("an AWS access key id", re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])")),
    ("a GitHub token", re.compile(r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})")),
    ("a Slack token", re.compile(r"(?<![A-Za-z0-9])xox[abprs]-[A-Za-z0-9-]{10,}")),
    ("an API key of a model service", re.compile(r"(?<![A-Za-z0-9])sk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}")),
    ("a Google API key", re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}")),
    (
        "a password or token assigned a literal",
        re.compile(
            r"(?i)(?<![A-Za-z0-9])(?:password|passwd|secret|token|api[_-]?key)\b\s*[:=]\s*[\"'][A-Za-z0-9_\-+/=.]{12,}[\"']"
        ),
    ),
)
SECRET_FILES = re.compile(
    r"(?:^|/)(?:\.env(?:\..*)?|\.netrc|\.npmrc|\.pypirc|id_(?:rsa|dsa|ecdsa|ed25519)|credentials\.json|"
    r"[^/]*\.(?:pem|p12|pfx|keychain|keystore|jks|gpg|asc))\Z"
)


def secrets(tree: Path, files: list[str], key: bytes) -> list[Finding]:
    out: list[Finding] = []
    marks = (key.hex(), key.decode("latin-1"))
    for p in files:
        if SECRET_FILES.search(p) or (p.rsplit("/", 1)[-1] == gate.FIXTURE_KEY and not p.startswith(FIXTURES)):
            out.append(Finding(p, 0, "SECRET", "a file a secret lives in"))
        text = _text((tree / p).read_bytes())
        for n, line in enumerate(text.split("\n"), 1):
            for what, rx in SECRET_FORMS:
                if rx.search(line):
                    out.append(Finding(p, n, "SECRET", what))
            if marks[0] in line.lower() or marks[1] in line:
                out.append(Finding(p, n, "SECRET", "the names key"))
    return out


# the tag is split so that REUSE does not read this pattern as a licence expression
SPDX = re.compile("SPDX-" + r"License-Identifier:\s*([A-Za-z0-9.+\- ()]+?)\s*(?:-->|\*/|$)")
LICENCE_FILES = {"LICENSE": "MIT"}


def _annotations(tree: Path) -> list[tuple[re.Pattern[str], str]]:
    p = tree / "REUSE.toml"
    if not p.is_file():
        return []
    doc = tomllib.loads(p.read_text(encoding="utf-8"))
    out = []
    for a in doc.get("annotations", []):
        paths = a["path"] if isinstance(a["path"], list) else [a["path"]]
        out += [(glob_rx(g), str(a["SPDX-License-Identifier"])) for g in paths]
    return out


def licence_of(tree: Path, path: str, notes: list[tuple[re.Pattern[str], str]]) -> str | None:
    if path in LICENCE_FILES:
        return LICENCE_FILES[path]
    if path.startswith("LICENSES/"):
        return "licence text"
    if path.startswith("third-party-licenses/"):
        return "third-party notice" if not path.endswith("README.md") else "MIT"
    head = _text((tree / path).read_bytes()[:4096]).split("\n")[:12]
    for line in head:
        m = SPDX.search(line)
        if m:
            return m.group(1).strip()
    return next((lic for rx, lic in notes if rx.match(path)), None)


def licences(tree: Path, files: list[str]) -> tuple[Counter[str], list[Finding]]:
    notes = _annotations(tree)
    count: Counter[str] = Counter()
    out: list[Finding] = []
    texts = {p.removeprefix("LICENSES/").removesuffix(".txt") for p in files if p.startswith("LICENSES/")}
    for p in files:
        lic = licence_of(tree, p, notes)
        if lic is None:
            out.append(Finding(p, 0, "LICENCE", "no licence: no SPDX header and no REUSE.toml annotation"))
            continue
        count[lic] += 1
        for ident in re.findall(r"[A-Za-z0-9.+-]+", lic):
            if ident in ("AND", "OR", "WITH") or lic in ("licence text", "third-party notice", "notice"):
                continue
            if ident not in texts:
                out.append(Finding(p, 0, "LICENCE", f"{ident} has no licence text in LICENSES/"))
        if "GPL" in lic and not p.startswith(("tools/patches/openbgi/", FIXTURES)):
            out.append(Finding(p, 0, "LICENCE", "a GPL file outside tools/patches/openbgi/"))
    for need in ("LICENSE", "NOTICE", "README.md"):
        if need not in files:
            out.append(Finding(need, 0, "LICENCE", "the release's own file is missing"))
    return count, out


# ---- privacy ---------------------------------------------------------------------------------------------------


@dataclass
class Terms:
    """The owner's personal data by class (read on this Mac, never written or printed)."""

    by_class: dict[str, set[str]] = field(default_factory=dict)

    def add(self, cls: str, term: str) -> None:
        term = term.strip()
        if len(term) >= 3:
            self.by_class.setdefault(cls, set()).add(term.lower())

    def classes(self) -> Iterator[tuple[str, str]]:
        for cls, terms in sorted(self.by_class.items()):
            for t in sorted(terms):
                yield cls, t


def _quiet(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def owner_terms(root: Path, terms_file: Path | None) -> Terms:
    t = Terms()
    people = {
        (_quiet("git", "-C", str(root), "config", "user.name"), _quiet("git", "-C", str(root), "config", "user.email"))
    }
    log = _quiet("git", "-C", str(root), "log", "--format=%an%x09%ae%n%cn%x09%ce")
    people |= {tuple(r.split("\t", 1)) for r in log.splitlines() if "\t" in r}  # type: ignore[misc]
    for name, mail in people:
        if mail.endswith(("@anthropic.com", "@users.noreply.github.com")):
            continue  # an agent's or a public noreply identity, not the owner's personal data
        t.add("name", name)
        for word in name.split():
            if len(word) >= 4:
                t.add("name", word)
        t.add("e-mail", mail)
        local, _, domain = mail.partition("@")
        t.add("e-mail", local)
        if domain and domain not in PUBLIC_MAIL:
            t.add("e-mail", domain)
    home = Path.home()
    t.add("home path", str(home))
    for host in (_quiet("scutil", "--get", "ComputerName"), _quiet("scutil", "--get", "LocalHostName")):
        if host and host.lower() not in ("localhost", "macbook", "mac"):
            t.add("machine name", host)
    host = _quiet("hostname", "-s")
    if host and host.lower() != "localhost":
        t.add("machine name", host)
    if terms_file is not None and terms_file.is_file():
        for row in terms_file.read_text(encoding="utf-8").splitlines():
            if "\t" in row and not row.startswith("#"):
                cls, term = row.split("\t", 1)
                t.add(cls.strip(), term)
    return t


PRIVACY_FORMS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("home path", re.compile(r"/(?:Users|home)/(?!Shared\b)[A-Za-z0-9_][A-Za-z0-9._-]*")),
    ("home path", re.compile(r"(?i)[A-Z]:\\+Users\\+(?!Public\b)[A-Za-z0-9_][A-Za-z0-9._-]*")),
    ("agent session link", re.compile(r"claude\.ai/code/session|(?<![A-Za-z0-9_])session_[0-9A-Za-z]{20,}")),
    ("a path into the owner's decision records", re.compile(r"psp3000-data/out/stage\d|out/stage2/\d")),
    (
        "a purchase detail",
        re.compile(r"(?i)\b(?:order|receipt|invoice|transaction)\s*(?:no\.?|number|id|#)\s*[:#]?\s*[A-Z0-9-]{6,}"),
    ),
)
# where a class is the owner's decision, by path: his nick in AUTHORS (2026-12-17: the nick and the noreply address)
ALLOWED = {("handle", "AUTHORS")}


def _word_rx(term: str) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def privacy(tree: Path, files: list[str], terms: Terms) -> list[Finding]:
    rxs = [(cls, _word_rx(term)) for cls, term in terms.classes()]
    rxs += list(PRIVACY_FORMS)
    out: set[Finding] = set()
    for p in files:
        for cls, rx in rxs:
            if (cls, p) not in ALLOWED and rx.search(p):
                out.add(Finding(p, 0, "PRIVACY", cls))
        text = _text((tree / p).read_bytes())
        for n, line in enumerate(text.split("\n"), 1):
            for cls, rx in rxs:
                if (cls, p) not in ALLOWED and rx.search(line):
                    out.add(Finding(p, n, "PRIVACY", cls))
    return sorted(out)


def identity_findings(author: str, committer: str, terms: Terms, dry_run: bool) -> list[Finding]:
    out = []
    for role, ident in (("author", author), ("committer", committer)):
        m = IDENTITY.match(ident)
        if m is None:
            out.append(Finding("<commit>", 0, "USAGE", f"the {role} is not `NAME <EMAIL>`"))
            continue
        if ident == PLACEHOLDER and not dry_run:
            out.append(Finding("<commit>", 0, "USAGE", f"the {role} is the placeholder: give --{role} (or --dry-run)"))
        for cls, term in terms.classes():
            if cls in ("name", "e-mail", "home path", "machine name") and _word_rx(term).search(ident):
                out.append(Finding("<commit>", 0, "PRIVACY", f"the {role} holds the owner's {cls}"))
    return out


CITED_COMMIT = re.compile(r"\((?:[^()]*[ ,;])?([0-9a-f]{7})(?:[ ,;][^()]*)?\)")


def commit_citations(tree: Path, files: list[str]) -> int:
    n = 0
    for p in files:
        if p.endswith((".md", ".toml", ".py", ".c", ".h", ".sh")):
            n += sum(
                1 for m in CITED_COMMIT.finditer(_text((tree / p).read_bytes())) if re.search(r"[a-f]", m.group(1))
            )
    return n


@dataclass
class Audit:
    files: int
    lint: list[Finding]
    notes: list[str]
    secrets: list[Finding]
    licences: Counter[str]
    licence_findings: list[Finding]
    privacy: list[Finding]
    identity: list[Finding]
    excluded_present: list[Finding]
    commit_citations: int

    def findings(self) -> list[Finding]:
        return sorted(
            self.lint + self.secrets + self.licence_findings + self.privacy + self.identity + self.excluded_present
        )

    def ok(self) -> bool:
        return not self.findings() and not self.notes

    def as_json(self) -> dict[str, object]:
        return {
            "files": self.files,
            "g_data_2_and_provenance": len(self.lint),
            "notes": self.notes,
            "secrets": len(self.secrets),
            "licences": dict(sorted(self.licences.items())),
            "licence_findings": len(self.licence_findings),
            "privacy": dict(sorted(Counter(f.what for f in self.privacy).items())),
            "identity": len(self.identity),
            "excluded_present": len(self.excluded_present),
            "commit_citations": self.commit_citations,
            "findings": [f.text() for f in self.findings()],
        }


def audit(tree: Path, terms: Terms, excludes: list[Exclude], author: str, committer: str, dry_run: bool) -> Audit:
    key_file, _ = gate.key_path()
    key = gate.load_key()
    if key is None:
        raise MissingInputError(f"no names key ({gate.KEY_SHOWN}): the release audit runs G-DATA-2 keyed")
    files = tree_files(tree)
    lint, notes = lint_findings(tree, key_file)
    count, lic = licences(tree, files)
    present = [Finding(p, 0, "EXCLUDE", e.reason[:60]) for p in files for e in excludes if e.matches(p)]
    return Audit(
        files=len(files),
        lint=lint,
        notes=notes,
        secrets=secrets(tree, files, key),
        licences=count,
        licence_findings=lic,
        privacy=privacy(tree, files, terms),
        identity=identity_findings(author, committer, terms, dry_run),
        excluded_present=present,
        commit_citations=commit_citations(tree, files),
    )


# ---- the commit and the command line ----------------------------------------------------------------------------


def commit(tree: Path, author: str, committer: str, message: str = MESSAGE, parent: str | None = None) -> str:
    """The commit of the audited index - the one commit, or with `parent` one commit on top of it; its tree must be
    the audited one."""
    want = _git(tree, "write-tree").decode().strip()
    a, c = IDENTITY.match(author), IDENTITY.match(committer)
    assert a is not None and c is not None
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": a.group(1),
        "GIT_AUTHOR_EMAIL": a.group(2),
        "GIT_COMMITTER_NAME": c.group(1),
        "GIT_COMMITTER_EMAIL": c.group(2),
    }
    subprocess.run(["git", "commit", "-q", "-F", "-"], cwd=tree, env=env, input=message.encode(), check=True)
    sha = _git(tree, "rev-parse", "HEAD").decode().strip()
    parents = _git(tree, "rev-list", "--parents", "-n", "1", "HEAD").decode().split()[1:]
    if _git(tree, "rev-parse", "HEAD^{tree}").decode().strip() != want or parents != ([parent] if parent else []):
        raise RuntimeError("the commit is not the audited tree as the one new commit")
    return sha


class Options(argparse.Namespace):
    command: str
    out: str
    tree: str
    rev: str
    author: str
    committer: str | None
    update: bool
    message: str | None
    terms: str | None
    dry_run: bool
    json: bool


def parse(argv: list[str]) -> Options:
    p = argparse.ArgumentParser(
        prog="publish.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="command", required=True)
    e = sub.add_parser("export")
    e.add_argument("--out", required=True)
    e.add_argument("--from", dest="rev", default="worktree")
    e.add_argument("--author", default=PLACEHOLDER)
    e.add_argument("--committer", default=None)
    e.add_argument("--dry-run", action="store_true")
    e.add_argument("--update", action="store_true")
    e.add_argument("--message", default=None)
    a = sub.add_parser("audit")
    a.add_argument("--tree", required=True)
    for q in (e, a):
        q.add_argument("--terms", default=None)
        q.add_argument("--json", action="store_true")
    opts = p.parse_args(argv, namespace=Options())
    if opts.command == "export" and opts.update and not (opts.message or "").strip():
        p.error("--update needs --message (what the new commit changes)")
    return opts


def _report(doc: dict[str, object], audited: Audit, as_json: bool) -> None:
    if as_json:
        print(json.dumps(doc, sort_keys=True))
        return
    for f in audited.findings():
        print(f.text())
    for n in audited.notes:
        print(f"note: {n}")
    a = audited.as_json()
    print(
        f"publish: {a['files']} files; G-DATA-2 and provenance {a['g_data_2_and_provenance']}, secrets {a['secrets']}, "
        f"licence findings {a['licence_findings']}, privacy {sum(Counter(f.what for f in audited.privacy).values())}, "
        f"identity {a['identity']}, excluded present {a['excluded_present']}; licences {a['licences']}; "
        f"citations of private-history commits {a['commit_citations']}",
        file=sys.stderr,
    )


def main(argv: list[str]) -> int:
    try:
        opts = parse(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    terms_file = Path(opts.terms).expanduser() if opts.terms else TERMS
    try:
        terms = owner_terms(ROOT, terms_file)
        excludes = load_release(ROOT)
        if opts.command == "audit":
            tree = Path(opts.tree).expanduser().resolve()
            got = audit(tree, terms, excludes, PLACEHOLDER, PLACEHOLDER, True)
            _report({"ok": got.ok(), "audit": got.as_json()}, got, opts.json)
            return 0 if got.ok() else 1
        if gate.load_key() is None:
            raise MissingInputError(f"no names key ({gate.KEY_SHOWN}): the release audit runs G-DATA-2 keyed")
        out = Path(opts.out).expanduser()
        src = source(ROOT, opts.rev)
        kept, dropped = select(src.files, excludes)
        parent = prepare(out, ROOT, opts.update)
        write_tree(out.resolve(), src, kept)
        committer = opts.committer or opts.author
        got = audit(out.resolve(), terms, excludes, opts.author, committer, opts.dry_run)
        message = opts.message.strip() + "\n" if opts.message else MESSAGE
        sha = commit(out.resolve(), opts.author, committer, message, parent) if got.ok() else None
        doc = {
            "ok": got.ok(),
            "dry_run": opts.dry_run,
            "source": {"head": src.head, "dirty": src.dirty, "from": opts.rev},
            "excluded": dropped,
            "audit": got.as_json(),
            "commit": sha,
            "out": str(out.resolve()),
        }
        _report(doc, got, opts.json)
        if not opts.json:
            print(
                f"publish: {'committed ' + sha if sha else 'NOT committed (the findings above)'} in {out.resolve()}",
                file=sys.stderr,
            )
        return 0 if got.ok() else 1
    except UsageError as exc:
        print(f"publish: {exc}", file=sys.stderr)
        return 2
    except (MissingInputError, gate.KeyFileError) as exc:
        print(f"publish: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
