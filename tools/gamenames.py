# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""G-DATA-2 (docs/design/style.md; ruling LR-77, the owner's decision of 2026-12-05): no game file name or asset
key in the repository; evidence in the census is cited by hash.

    gamenames.py scan --data DATA_OUT --kohd KOHD [--copy DIR ...] [--json]
    gamenames.py names --data DATA_OUT --kohd KOHD [--copy DIR ...] (--write | --check) [--json]
    gamenames.py name HASH ... --data DATA_OUT --kohd KOHD [--copy DIR ...]
    gamenames.py cite CITATION ... --data DATA_OUT [--json]

scan: the names are every archive, entry, other-file and skipped-file name and every source asset key of the two
inventories (DATA_OUT/jp/inventory/inventory.json, DATA_OUT/en/inventory/inventory.json), every file and folder name
under KOHD (the fan translation's patch folder, which has no inventory) and under each --copy folder (a copy of the
game: also every entry name of each of its archives, read from their indexes), an archive's or a program's name without
its extension (`<a>.arc`, `<p>._bp`: the census folders and the prose name them so), and the census files made from them
(a program decompiled as `<p>.bpsrc`, a scenario file `<s>` as `<s>.bsc`). Every file of the repository (tracked, or
untracked and not ignored) is searched for them, its path and each of its lines, as exact tokens in any case: an
occurrence counts when no ASCII letter, digit or underscore touches either end of it (a name with a non-ASCII character
counts wherever it occurs). A name our own text uses as a word too - an English word (the system word list, WORDS), a
number or a range of numbers (digits, `.` and `-` only), a VOCABULARY entry - is searched only in its longer forms above
(a census file, an asset key, a file with its extension). Every evidence citation of a census program
(`<hash>:<line>[-<line>]`, the hash of the program's file name) must also lie within its census file. One line per
finding, `path:line: G-DATA-2 ...` (line 0: the path itself), the name only as the FNV-1a 64 of its file's name in lower
case (the form a citation and the profile use), path components included. No path is exempt (the design's
text, the plan and the GPL patches were cleaned in lane NAMES, the owner's decision of 2026-12-12).

names: the gate's denylist (lintkit.names, G-DATA-2 in `lint.py data`): the keyed hash of every name of the scan's
set that the gate's token search must find (HMAC-SHA-256 under the names key, the owner's decision of 2026-12-13:
a keyed hash, the key only on his Mac; lintkit.names), leaving out a name holding another listed name or a voice-id form
(lintkit.names.VOICE) as a token (an occurrence of it holds that one). --write writes it into the game profile
(utsusemi.bgi.profile, `names.json`: the hashes, the key's check value, the longest ASCII and the longest wide name in
characters), first making the key when there is none (32 random bytes at `$UTSUSEMI_NAMES_KEY`, else the owner's data
folder's names.key, mode 0600, never printed); --check fails when a name of the copies given is one the gate does not
find (a name added to a copy, a copy not listed when the list was written, another key). Both need the key (--check
without it is a missing input). It prints counts only: the names, the listed hashes, the names each voice form
covers.

name: the names of the scan's set whose FNV-1a 64 is HASH (`<hash>` or a citation `<hash>:<line>`), with what they
are, printed to the terminal: the one command that prints a game name - never run it into a file of the repository,
a log or a report.

cite: the census file a citation names. CITATION is `<FNV-1a 64 of the lower-case file name, 16 hex digits>:<line>`
or `...:<first>-<last>` (the form of a site, ruling LR-77): the file is a program (`<p>._bp`, its census file
`<copy>/census/programs/<archive>/<p>.bpsrc`) or a scenario file (`<s>`, `<copy>/census/decompiled/<archive>/<s>.bsc`)
of the JP copy, else of the EN copy. It prints `DATA_OUT/<copy>/census/cite/<hash>.<bpsrc|bsc>:<line>[-<last>]`, a
link to the census file that it makes on first use: whoever opens it reads the evidence, and nothing printed carries
the name.

Exit 0 clean (every citation resolved, the list current), 1 findings (a citation that names no census file or lies
past its end, a name the gate does not find, a hash no name has), 2 usage, 3 missing input (an inventory, the KoHD
folder, a copy, the census, the word list, the profile's list or the names key for --check).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from utsusemi.bgi import arc, profile, profile_schema
from utsusemi.bgi.profile_schema import HASH_BYTES
from utsusemi.common import JsonObject, JsonValue

from lintkit import names as gate
from lintkit.core import ROOT, Violation, name_hash

WORDS = Path("/usr/share/dict/words")
# names that are our vocabulary too but not in WORDS, by hash (searched, like an English word, only in their longer
# forms): each a common technical word, said here without the word
VOCABULARY = frozenset(
    {
        "c235c1a414791106",  # a program's name: the usual word for a glyph's or a picture's pixel array
    }
)
COPIES = ("jp", "en")
RULE = "G-DATA-2"
WORD_RUN = re.compile(r"[a-z0-9_]+")  # the characters that make a token longer (in lower case)
CITATION = re.compile(r"^([0-9a-f]{16}):(\d+)(?:-(\d+))?$")
HASH = re.compile(r"^[0-9a-f]{16}$")
CITED = re.compile(r"(?<![0-9A-Za-z_])([0-9a-f]{16}):(\d+)(?:-(\d+))?(?![0-9A-Za-z_])")
NUMBER = re.compile(r"^[0-9.\-]+$")  # a name that reads as a number or a range of numbers
PROGRAM_SUFFIX = "._bp"
STEMMED = (".arc", PROGRAM_SUFFIX)  # the files whose name without the extension is a name too


class MissingInputError(Exception):
    """An input the command needs does not exist (exit 3)."""


# ---- the names --------------------------------------------------------------------------------------------


def _inventory_names(path: Path) -> Iterator[str]:
    if not path.is_file():
        raise MissingInputError(f"{path}: no inventory (make data-check writes it)")
    doc = json.loads(path.read_text(encoding="utf-8"))
    for group in ("archives", "other_files", "skipped_files", "entries"):
        for rec in doc.get(group) or []:
            yield str(rec["name"]).rstrip("/")
    for rec in doc.get("entries") or []:
        if rec.get("key"):
            yield str(rec["key"])


def _other_forms(name: str) -> Iterator[str]:
    """The other names a file of the copy goes by: an archive or a program without its extension (as the census
    folders and the prose name them), a program's census file, a scenario file's."""
    low = name.lower()
    for suffix in STEMMED:
        if low.endswith(suffix):
            yield name[: -len(suffix)]
    if low.endswith(PROGRAM_SUFFIX):
        yield name[: -len(PROGRAM_SUFFIX)] + ".bpsrc"
    elif "." not in name and "/" not in name and ":" not in name:
        yield name + ".bsc"


def copy_names(copy: Path) -> Iterator[str]:
    """Every file and folder name under a copy of the game, and every entry name of each of its archives (from the
    archive's index; an archive it cannot read is a missing input, not a copy with fewer names). A hidden file or
    folder (a name starting with a dot: a download tool's records, the Mac's) is not the game's and is skipped."""
    if not copy.is_dir():
        raise MissingInputError(f"{copy}: not a folder (a copy of the game)")
    for p in sorted(copy.rglob("*")):
        if any(part.startswith(".") for part in p.relative_to(copy).parts):
            continue
        yield p.name
        if p.is_file() and arc.sniff(p) in ("ARC20", "PackFile"):
            try:
                with arc.Archive(p) as a:
                    yield from (e.name for e in a.entries)
            except arc.ArchiveError as exc:
                raise MissingInputError(f"{name_hash(p.name)}: an archive of {copy} whose index fails: {exc}") from exc


def load_names(data_out: Path, kohd: Path, words: frozenset[str], copies: tuple[Path, ...] = ()) -> dict[str, str]:
    """Every game name of the copies in lower case, mapped to the name of the file it names (a form of `_other_forms`
    to its file's, a name to itself: a finding and a redaction give the file's hash, the hash a citation and the
    profile use); the English words and VOCABULARY left out (their longer forms stay)."""
    found: set[str] = set()
    for copy in COPIES:
        found.update(_inventory_names(data_out / copy / "inventory" / "inventory.json"))
    if not kohd.is_dir():
        raise MissingInputError(f"{kohd}: not a folder (the KoHD patch folder)")
    found.update(p.name for p in sorted(kohd.rglob("*")))
    for c in copies:
        found.update(copy_names(c))
    files = {n.lower() for n in found if n}
    names = {f.lower(): n.lower() for n in sorted(found) for f in _other_forms(n) if f.lower() not in files}
    names.update((n, n) for n in files)
    return {n: f for n, f in names.items() if not _vocabulary(n, words)}


def _vocabulary(name: str, words: frozenset[str]) -> bool:
    """A name our own text uses as a word too: an English word, a number or a range (digits, `.` and `-` only), a
    VOCABULARY entry. Only its longer forms are searched."""
    return name in words or NUMBER.match(name) is not None or name_hash(name) in VOCABULARY


def load_words(path: Path) -> frozenset[str]:
    if not path.is_file():
        raise MissingInputError(f"{path}: no word list (the English words the scan leaves to their longer forms)")
    return frozenset(w.strip().lower() for w in path.read_text(encoding="utf-8").splitlines() if w.strip())


# ---- the search -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Matcher:
    """Exact-token search for a set of lower-case names, each with the name of the file it names."""

    by_run: dict[str, tuple[str, ...]]  # a name's leading word run -> the names that begin with it
    wide: tuple[str, ...]  # names with a non-ASCII character or no leading word run: plain substrings
    files: dict[str, str]  # a name -> its file's name

    @classmethod
    def build(cls, names: dict[str, str]) -> Matcher:
        by_run: dict[str, list[str]] = {}
        wide: list[str] = []
        for n in names:
            m = WORD_RUN.match(n)
            if n.isascii() and m:
                by_run.setdefault(m.group(0), []).append(n)
            else:
                wide.append(n)
        runs = {k: tuple(sorted(v, key=len, reverse=True)) for k, v in by_run.items()}
        return cls(runs, tuple(sorted(wide)), dict(names))

    def spans(self, line: str) -> list[tuple[int, int, str]]:
        """(start, end, name) of every occurrence of a name in `line` as a token; at one start, the longest."""
        low = line.lower()
        out: list[tuple[int, int, str]] = []
        if len(low) != len(line):  # a case mapping that changes the length: search the line as it is
            low = line
        for m in WORD_RUN.finditer(low):
            for n in self.by_run.get(m.group(0), ()):  # longest first
                end = m.start() + len(n)
                if low.startswith(n, m.start()) and not (end < len(low) and _word_char(low[end])):
                    out.append((m.start(), end, n))
                    break
        for n in self.wide:
            i = low.find(n)
            while i >= 0:
                out.append((i, i + len(n), n))
                i = low.find(n, i + 1)
        return out

    def tokens(self, text: str) -> list[tuple[int, int, str]]:
        """The occurrences of names in `text` that no earlier or longer one holds (a name inside an asset key, a census
        file's name inside its path: the longer form only), in order."""
        out: list[tuple[int, int, str]] = []
        at = 0
        for s, e, n in sorted(self.spans(text), key=lambda x: (x[0], -x[1])):
            if s >= at:
                out.append((s, e, n))
                at = e
        return out

    def find(self, line: str) -> list[str]:
        """The hashes of the files the names in `line` name, each once, in order of first occurrence."""
        return list(dict.fromkeys(self.hash_of(n) for _, _, n in self.tokens(line)))

    def hash_of(self, name: str) -> str:
        """The hash of the file a found name names (citations and the profile name the file so)."""
        return name_hash(self.files.get(name, name))

    def redact(self, text: str) -> str:
        """`text` with every name occurrence (`tokens`) replaced by its file's hash."""
        out, at = [], 0
        for s, e, n in self.tokens(text):
            out += [text[at:s], self.hash_of(n)]
            at = e
        return "".join(out) + text[at:]


def _word_char(c: str) -> bool:
    return c.isascii() and (c.isalnum() or c == "_")


def repo_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=root,
        capture_output=True,
        check=True,
    ).stdout
    return sorted(p for p in out.decode("utf-8").split("\0") if p and (root / p).is_file())


def _text(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")  # a binary file: its ASCII runs are what a name would be


def census_lines(data_out: Path) -> dict[str, int]:
    """The line count of every census program file, by the hash of its program's file name."""
    out: dict[str, int] = {}
    for copy in reversed(COPIES):  # the JP copy's file wins
        for f in sorted((data_out / copy / "census" / "programs").glob("*/*.bpsrc")):
            out[name_hash(f.stem + PROGRAM_SUFFIX)] = _line_count(f)
    return out


def _line_count(path: Path) -> int:
    data = path.read_bytes()
    return data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)


def scan(root: Path, files: list[str], matcher: Matcher, programs: dict[str, int]) -> list[Violation]:
    out: set[Violation] = set()
    for path in files:
        shown = matcher.redact(path)
        for h in matcher.find(path):
            out.add(Violation(shown, 0, RULE, f"the path holds game name {h} (cite it by hash)"))
        for i, line in enumerate(_text((root / path).read_bytes()).split("\n"), 1):
            for h in matcher.find(line):
                out.add(Violation(shown, i, RULE, f"game name {h} (a file or asset of the copies)"))
            for m in CITED.finditer(line):
                h, first, last = m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))
                if h in programs and not 1 <= first <= last <= programs[h]:
                    why_out = f"citation {m.group(0)} lies outside its census file ({programs[h]} lines)"
                    out.add(Violation(shown, i, RULE, why_out))
    return sorted(out)


# ---- names: the gate's denylist ---------------------------------------------------------------------------------

NAMES_REL = "names.json"  # in the game profile (utsusemi.bgi.profile.PROFILE_DIR)


def _voice(name: str) -> bool:
    return any(rx.search(name) for rx in gate.VOICE)


def _holds_another(name: str, names: dict[str, str], wide: list[str]) -> bool:
    """Whether `name` holds another name of the set where the gate's search finds it in a line: an ASCII one as a
    token (lintkit.names.tokens), one with a CJK character anywhere."""
    if any(t != name and t in names for _, t in gate.tokens(name, len(name))):
        return True
    return any(w != name and w in name for w in wide)


def denied(names: dict[str, str]) -> list[str]:
    """The names the gate's list holds (see the module text), sorted: every name but one holding a voice form or
    another name of the set as a token (that one's occurrence is found); a name the token search cannot find - an
    ASCII name with another character than `[a-z0-9_.-]` or such an end, a non-ASCII name without a CJK character -
    stops the list (the search would have to grow first)."""
    wide = [n for n in names if gate.CJK.search(n)]
    out = [n for n in names if not _voice(n) and not _holds_another(n, names, wide)]
    odd = [n for n in out if (gate.NAME.fullmatch(n) is None if n.isascii() else gate.CJK.search(n) is None)]
    if odd:
        raise ValueError(f"{len(odd)} names the gate's search cannot find, e.g. {name_hash(odd[0])}")
    return sorted(out)


def names_doc(names: dict[str, str], key: bytes) -> JsonObject:
    """The profile's names.json: the keyed hashes of `denied` (the width of the profile's published hashes), sorted,
    the key's check value and the search's bounds."""
    listed = denied(names)
    hashes: list[JsonValue] = [gate.keyed(key, n, HASH_BYTES) for n in listed]
    return {
        "format": gate.NAMES_FORMAT,
        "key_check": gate.key_check(key, HASH_BYTES),
        "longest": max((len(n) for n in listed if n.isascii()), default=0),
        "wide_longest": max((len(n) for n in listed if not n.isascii()), default=0),
        "names": sorted(hashes, key=str),
    }


def names_key(make: bool) -> bytes:
    """The names key (lintkit.names.load_key); with `make` and none yet, a new one: 32 random bytes as 64 hex digits,
    created with mode 0600 (never over an existing file), never printed."""
    try:
        key = gate.load_key()
    except gate.KeyFileError as exc:
        if not make or "names no file" not in str(exc):
            raise MissingInputError(str(exc)) from exc
        key = None
    if key is not None:
        return key
    if not make:
        raise MissingInputError(f"no names key ({gate.KEY_SHOWN}): names --write makes it on the owner's Mac")
    path, _ = gate.key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    new = os.urandom(gate.KEY_BYTES)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(new.hex() + "\n")
    return new


def missed(names: dict[str, str], deny: gate.Denylist) -> list[str]:
    """The names a line holding only that name does not fail the gate on (neither listed nor a form), sorted."""
    return sorted(n for n in names if not deny.find(n) and not gate.forms(n))


@dataclass(frozen=True)
class NamesReport:
    names: int  # of the set (the English words and numbers left out)
    listed: int  # hashes of the profile's list (written or read)
    voice: tuple[int, ...]  # the names each voice form covers
    missed: tuple[str, ...]  # hashes of the names the gate does not find (--check)


def names_command(data_out: Path, kohd: Path, copies: tuple[Path, ...], write: bool) -> NamesReport:
    found = load_names(data_out, kohd, load_words(WORDS), copies)
    voice = tuple(sum(1 for n in found if rx.search(n)) for rx in gate.VOICE)
    table = profile.PROFILE_DIR / NAMES_REL
    if not write and not table.is_file():
        raise MissingInputError(f"{table}: no list (gamenames.py names --write writes it)")
    key = names_key(make=write)
    if write:
        doc = names_doc(found, key)
        profile.write(NAMES_REL, doc, profile.PROFILE_DIR)
        listed = doc["names"]
        return NamesReport(len(found), len(listed) if isinstance(listed, list) else 0, voice, ())
    deny = gate.Denylist.from_docs([json.loads(table.read_text(encoding="ascii"))], key, [NAMES_REL])
    if deny.wrong_key:
        raise MissingInputError(f"{NAMES_REL}: its check value is another key's than the names key ({gate.KEY_SHOWN})")
    return NamesReport(len(found), len(deny.hashes), voice, tuple(name_hash(n) for n in missed(found, deny)))


def lookup(names: dict[str, str], hashes: list[str]) -> dict[str, list[str]]:
    """Per hash (a citation's line left out), the names of the set whose FNV-1a 64 it is, a form with its file."""
    by: dict[str, list[str]] = {}
    for n, f in sorted(names.items()):
        by.setdefault(name_hash(n), []).append(n if n == f else f"{n} (a form of {f})")
    return {h: by.get(h.split(":", 1)[0], []) for h in hashes}


# ---- cite -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Resolved:
    citation: str
    link: Path | None  # None: no census file of that hash
    lines: int  # the census file's line count (0 when unresolved)
    within: bool


def census_files(data_out: Path) -> dict[str, tuple[str, Path]]:
    """Every census file by the hash of its game file's name: (copy, path); the JP copy's wins."""
    out: dict[str, tuple[str, Path]] = {}
    for copy in reversed(COPIES):
        census = data_out / copy / "census"
        for f in sorted(census.glob("programs/*/*.bpsrc")):
            out[name_hash(f.stem + PROGRAM_SUFFIX)] = (copy, f)
        for f in sorted(census.glob("decompiled/*/*.bsc")):
            out[name_hash(f.stem)] = (copy, f)
    return out


def resolve(data_out: Path, citations: list[str]) -> list[Resolved]:
    files = census_files(data_out)
    if not files:
        raise MissingInputError(f"{data_out}: no census (make data-check writes DATA_OUT/<copy>/census)")
    out: list[Resolved] = []
    for c in citations:
        m = CITATION.match(c)
        assert m is not None  # parse() checked the form
        h, first, last = m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))
        if h not in files:
            out.append(Resolved(c, None, 0, False))
            continue
        copy, target = files[h]
        link = data_out / copy / "census" / "cite" / f"{h}{target.suffix}"
        if not link.is_symlink():
            link.parent.mkdir(exist_ok=True)
            link.symlink_to(os.path.relpath(target, link.parent))
        n = _line_count(target)
        out.append(Resolved(c, link, n, 1 <= first <= last <= n))
    return out


# ---- command line -----------------------------------------------------------------------------------------


class Options(argparse.Namespace):
    command: str
    data: str
    kohd: str | None
    copy: list[str]
    citations: list[str]
    hashes: list[str]
    write: bool
    check: bool
    json: bool


def parse(argv: list[str]) -> Options:
    p = argparse.ArgumentParser(
        prog="gamenames.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("scan")
    n = sub.add_parser("names")
    w = sub.add_parser("name")
    w.add_argument("hashes", nargs="+", metavar="HASH")
    for q in (s, n, w):
        q.add_argument("--data", required=True)
        q.add_argument("--kohd", required=True)
        q.add_argument("--copy", action="append", default=[])
    for q in (s, n):
        q.add_argument("--json", action="store_true")
    mode = n.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    c = sub.add_parser("cite")
    c.add_argument("citations", nargs="+", metavar="CITATION")
    c.add_argument("--data", required=True)
    c.add_argument("--json", action="store_true")
    opts = p.parse_args(argv, namespace=Options())
    if opts.command == "cite":
        bad = [x for x in opts.citations if not CITATION.match(x)]
        if bad:
            p.error(f"not a citation <16 hex digits>:<line>[-<line>]: {bad[0]!r}")
    if opts.command == "name":
        bad = [x for x in opts.hashes if not (HASH.match(x) or CITATION.match(x))]
        if bad:
            p.error(f"not a hash <16 hex digits> or a citation: {bad[0]!r}")
    return opts


def _scan_command(opts: Options, data_out: Path, copies: tuple[Path, ...]) -> int:
    assert opts.kohd is not None
    matcher = Matcher.build(load_names(data_out, Path(opts.kohd).expanduser(), load_words(WORDS), copies))
    found = scan(ROOT, repo_files(ROOT), matcher, census_lines(data_out))
    if opts.json:
        print(json.dumps({"ok": not found, "violations": [v.as_json() for v in found]}, sort_keys=True))
    else:
        for v in found:
            print(v.text())
        print(f"gamenames: {len(found)} findings", file=sys.stderr)
    return 1 if found else 0


def _names_command(opts: Options, data_out: Path, copies: tuple[Path, ...]) -> int:
    assert opts.kohd is not None
    owned = profile_schema.owned(profile_schema.GAMENAMES, (NAMES_REL,))
    if owned:  # the profile's declared writers (ruling LR-366): names --write writes the tables declared its own
        print(f"gamenames: the profile's declared writers: {owned}", file=sys.stderr)
        return 1
    r = names_command(data_out, Path(opts.kohd).expanduser(), copies, opts.write)
    if opts.json:
        doc = {
            "ok": not r.missed,
            "names": r.names,
            "listed": r.listed,
            "voice": list(r.voice),
            "missed": list(r.missed),
        }
        print(json.dumps(doc, sort_keys=True))
    else:
        for h in r.missed:
            print(f"{h}: a name of the copies the gate does not find (gamenames.py names --write)")
        verb = "wrote" if opts.write else "read"
        voice = ", ".join(str(n) for n in r.voice)
        print(
            f"gamenames: {r.names} names, {verb} {r.listed} hashes, voice forms cover {voice}, {len(r.missed)} missed"
        )
    return 1 if r.missed else 0


def _name_command(opts: Options, data_out: Path, copies: tuple[Path, ...]) -> int:
    assert opts.kohd is not None
    got = lookup(load_names(data_out, Path(opts.kohd).expanduser(), frozenset(), copies), opts.hashes)
    for h, found in got.items():
        print(f"{h}: " + ("; ".join(found) if found else "no name of the copies"))
    return 0 if all(got.values()) else 1


def _cite_command(opts: Options, data_out: Path) -> int:
    done = resolve(data_out, opts.citations)
    if opts.json:
        rows = [
            {"citation": r.citation, "path": str(r.link) if r.link else None, "lines": r.lines, "ok": r.within}
            for r in done
        ]
        print(json.dumps({"ok": all(r.within for r in done), "citations": rows}, sort_keys=True))
    else:
        for r in done:
            if r.link is None:
                print(f"{r.citation}: no census file of that hash")
            else:
                where = r.citation.split(":", 1)[1]
                note = "" if r.within else f" (outside: the file has {r.lines} lines)"
                print(f"{r.link}:{where}{note}")
    return 0 if all(r.within for r in done) else 1


def main(argv: list[str]) -> int:
    try:
        opts = parse(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    data_out = Path(opts.data).expanduser()
    copies = tuple(Path(c).expanduser() for c in getattr(opts, "copy", []))
    try:
        if opts.command == "scan":
            return _scan_command(opts, data_out, copies)
        if opts.command == "names":
            return _names_command(opts, data_out, copies)
        if opts.command == "name":
            return _name_command(opts, data_out, copies)
        return _cite_command(opts, data_out)
    except MissingInputError as exc:
        print(f"gamenames: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
