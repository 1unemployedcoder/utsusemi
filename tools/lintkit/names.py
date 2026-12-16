# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""G-DATA-2 in the gate (docs/design/style.md#g-data-2; ruling LR-77 and the owner's decision of 2026-12-12: names are
game data, the repository writes them as hashes): a game file's name is found in a file of the repository without
the copies, two ways.

- The denylist, keyed (the owner's decision of 2026-12-13: a keyed hash, the key only on his Mac; an unkeyed hash of
  every name would give the names back to a dictionary). Every game profile's `names.json`
  (`converter/src/utsusemi/bgi/profiles/<game>/names.json`, written from the owner's copies by the data-side
  `tools/gamenames.py names`) lists HMAC-SHA-256(key, the name's UTF-8 in lower case), cut to the width of the
  profile's published hashes, of the names a search must find, and the key's check value (the same HMAC of
  CHECK_MESSAGE). The key is 32 random bytes as 64 hex digits in a file outside the repository, mode 0600: the file
  `$UTSUSEMI_NAMES_KEY` names, else KEY_DEFAULT on the owner's Mac (a fixture tree's own synthetic key at its
  FIXTURE_KEY). With the key the search runs, a list whose check value is another key's is a finding (a wrong key
  never passes quietly), and so is the key's hex or bytes in a file; without it the keyed search is skipped and one
  line says so (the public mode: a public copy checks the forms below). A file named FIXTURE_KEY outside the lint
  fixtures is a finding either way. A token of a file - a span of a run of `[A-Za-z0-9_.-]` from the start of
  one word run (`[A-Za-z0-9_]`) to the end of one, at most the list's `longest` characters - whose hash is listed is
  a finding; on a line with CJK, so is every substring of at most `wide_longest` characters holding a CJK character
  (a name with a non-ASCII character counts wherever it stands). The list leaves out what its search finds anyway: a
  name holding a listed name or a VOICE form as a token, and the English words, numbers and listed words of ours
  that data-check's scan searches only in their longer forms (those forms are listed).
- FORMS, which need no list: a census program file named (`<p>.bpsrc`: the evidence cites `<hash>:<line>`), a census
  citation by a file's name (`<f>.bsc:<line>`, also of a program or an archive), and the game's voice-id forms
  measured on the copies (VOICE: letters, an optional underscore, six digits; `tools/gamenames.py names` counts the
  names each covers). Synthetic voices of the tests use other letter counts (utsusemi.bgi.inventory's voice form
  is wider).

A finding prints a hash of what it found (the FNV-1a 64 of the match in lower case: the repository's name of a game
file, which `tools/gamenames.py name` maps back on the owner's Mac), never the text, and never the key."""

from __future__ import annotations

import hmac
import json
import os
import re
import stat
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .core import FIXTURES, View, Violation

RULE = "G-DATA-2"
NAMES_FORMAT = "utsusemi-names/2"
NAMES_TABLE = re.compile(r"^converter/src/utsusemi/bgi/profiles/[a-z0-9_]+/names\.json$")

KEY_ENV = "UTSUSEMI_NAMES_KEY"  # the key file's path, when given
KEY_DEFAULT = Path.home() / "Projects" / "life" / "psp3000-data" / "names.key"  # the owner's data folder
KEY_SHOWN = f"${KEY_ENV}, else ~/Projects/life/psp3000-data/names.key"  # how a message names it (no home path)
FIXTURE_KEY = "names.key"  # a fixture tree's own synthetic key; outside the lint fixtures such a file is a finding
KEY_BYTES = 32
KEY_HEX = re.compile(r"[0-9a-f]{64}")
CHECK_MESSAGE = b"utsusemi-names-check"

RUN = re.compile(r"[a-z0-9_.\-]+")  # in lower-cased text: the characters an ASCII name of the list is made of
WORD = re.compile(r"[a-z0-9_]+")
NAME = re.compile(r"[a-z0-9_](?:[a-z0-9_.\-]*[a-z0-9_])?")  # an ASCII name the token search finds
CJK = re.compile(r"[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")  # as G-DATA-1's

# the game's voice-id forms, measured on the copies (every voice of the JP copy has 3 to 6 letters, an underscore and
# six digits, some a suffix after them; a few have 3 to 9 letters and six digits and nothing else). Their lookarounds
# are a token's boundaries, so a form found inside a name is found in every occurrence of that name.
VOICE = (
    re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]{3,6}_[0-9]{6}(?![0-9])"),
    re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]{3,9}[0-9]{6}(?![A-Za-z0-9_])"),
)
FORMS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?<![A-Za-z0-9_.\-])[A-Za-z0-9_][A-Za-z0-9_\-]*\.bpsrc(?![A-Za-z0-9_])"),
        "a census program file named: cite <the hash of the program's file name>:<line>",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9_.\-])[A-Za-z0-9_][A-Za-z0-9_.\-]*\.(?:bsc|_bp|arc):[0-9]+"),
        "a census citation by a file's name: cite <the hash of the file's name>:<line>",
    ),
    *((rx, "a token of the game's voice-id form: name a voice by the hash of its name") for rx in VOICE),
)


def fnv1a64(text: str) -> int:
    """The FNV-1a 64 of `text`'s UTF-8 in lower case (lintkit.core.name_hash as a number)."""
    h = 0xCBF29CE484222325
    for b in text.lower().encode("utf-8"):
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def tokens(text: str, longest: int) -> Iterator[tuple[int, str]]:
    """(offset, token in lower case) of every span of a run of `[a-z0-9_.-]` in `text` from a word run's start to a
    word run's end, at most `longest` characters (a run of one word: that word)."""
    low = text.lower()
    if len(low) != len(text):  # a case mapping that changes the length: search the text as it is
        low = text
    for m in RUN.finditer(low):
        run = m.group(0)
        if "." not in run and "-" not in run:
            if len(run) <= longest:
                yield m.start(), run
            continue
        words = [(w.start(), w.end()) for w in WORD.finditer(run)]
        for i, (s, _) in enumerate(words):
            for _, e in words[i:]:
                if e - s > longest:
                    break
                yield m.start() + s, run[s:e]


def wide_spans(text: str, longest: int) -> Iterator[tuple[int, str]]:
    """(offset, substring) of every substring of `text` of at most `longest` characters that holds a CJK character."""
    seen: set[tuple[int, int]] = set()
    for m in CJK.finditer(text):
        p = m.start()
        for s in range(max(0, p - longest + 1), p + 1):
            for e in range(p + 1, min(len(text), s + longest) + 1):
                if (s, e) not in seen:
                    seen.add((s, e))
                    yield s, text[s:e]


class KeyFileError(Exception):
    """The names key cannot be read as given (a path that names no file, another form, a file others can read):
    the check cannot run (lint exits 2). The message never holds the file's content."""


def keyed(key: bytes, text: str, width: int) -> str:
    """A name as the list holds it: HMAC-SHA-256(key, its UTF-8 in lower case), its first `width` bytes, in hex."""
    return hmac.digest(key, text.lower().encode("utf-8"), "sha256")[:width].hex()


def key_check(key: bytes, width: int) -> str:
    """The one value derived from the key the list publishes: HMAC-SHA-256(key, CHECK_MESSAGE), `width` bytes."""
    return hmac.digest(key, CHECK_MESSAGE, "sha256")[:width].hex()


def parse_key(data: bytes, where: str) -> bytes:
    text = data.decode("ascii", "replace").strip().lower()
    if KEY_HEX.fullmatch(text) is None:
        raise KeyFileError(f"{where}: not a names key (64 hex digits, {KEY_BYTES} bytes)")
    return bytes.fromhex(text)


def key_path() -> tuple[Path, bool]:
    """The key file's path and whether it was given ($UTSUSEMI_NAMES_KEY) rather than the default."""
    given = os.environ.get(KEY_ENV)
    return (Path(given).expanduser(), True) if given else (KEY_DEFAULT, False)


def load_key() -> bytes | None:
    """The names key of the owner's Mac (the module text), None when there is none (the public mode). A path given by
    $UTSUSEMI_NAMES_KEY that names no file, a file of another form or one that group or others can read is refused."""
    path, given = key_path()
    if not path.is_file():
        if given:
            raise KeyFileError(f"${KEY_ENV} names no file")
        return None
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise KeyFileError(f"the names key ({KEY_SHOWN}) is readable by group or others: chmod 600 it")
    return parse_key(path.read_bytes(), f"the names key ({KEY_SHOWN})")


@dataclass
class Denylist:
    """The listed keyed hashes of every names.json, the search's bounds, the key (None: the keyed search is skipped),
    and a memo of the tokens already hashed."""

    hashes: frozenset[str]
    longest: int
    wide_longest: int
    key: bytes | None = field(default=None, repr=False)
    width: int = 0  # bytes of a listed hash
    wrong_key: list[str] = field(default_factory=list)  # the tables whose check value is another key's
    skipped: str | None = None  # the one line that says the keyed search did not run, and why
    memo: dict[str, bool] = field(default_factory=dict, repr=False)

    @classmethod
    def from_docs(cls, docs: Sequence[Mapping[str, object]], key: bytes | None, paths: Sequence[str] = ()) -> Denylist:
        hashes: set[str] = set()
        longest = wide = width = 0
        wrong: list[str] = []
        for i, d in enumerate(docs):
            names = d.get("names")
            listed = [str(h) for h in (names if isinstance(names, list) else [])]
            hashes.update(listed)
            check = str(d.get("key_check", ""))
            width = max(width, len(check) // 2, *(len(h) // 2 for h in listed))
            if key is not None and (not check or not hmac.compare_digest(check, key_check(key, len(check) // 2))):
                wrong.append(paths[i] if i < len(paths) else f"table {i}")
            longest = max(longest, _count(d.get("longest")))
            wide = max(wide, _count(d.get("wide_longest")))
        return cls(frozenset(hashes), longest, wide, key, width, wrong)

    def listed(self, token: str) -> bool:
        got = self.memo.get(token)
        if got is None:
            got = self.memo[token] = self._tag(token) in self.hashes
        return got

    def _tag(self, text: str) -> str:
        assert self.key is not None
        return keyed(self.key, text, self.width)

    def find(self, text: str) -> list[tuple[int, int]]:
        """(offset, FNV-1a 64) of every listed name in `text`, in order (none without the key)."""
        if self.key is None or not self.hashes:
            return []
        out = [(at, fnv1a64(t)) for at, t in tokens(text, self.longest) if self.listed(t)]
        if self.wide_longest and CJK.search(text):
            out += [(at, fnv1a64(t)) for at, t in wide_spans(text, self.wide_longest) if self._tag(t) in self.hashes]
        return sorted(out)


def _count(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def forms(text: str) -> list[tuple[int, int, str]]:
    """(offset, FNV-1a 64 of the match, what it is) of every FORMS match in `text`."""
    return sorted((m.start(), fnv1a64(m.group(0)), why) for rx, why in FORMS for m in rx.finditer(text))


def denylist(view: View) -> Denylist:
    """Every game profile's names.json under its key: the repository's under the owner's (load_key), a fixture
    tree's own under its own FIXTURE_KEY."""
    docs, paths = [], []
    # a fixture's own tables under its own key (the repository's tables are keyed under the owner's)
    for path in view.files() if view.is_fixture() else view.ctx_files():
        if NAMES_TABLE.match(path) and (text := view.ctx_text(path)) is not None:
            doc = json.loads(text)
            if isinstance(doc, dict) and doc.get("format") == NAMES_FORMAT:
                docs.append(doc)
                paths.append(path)
    try:
        if view.is_fixture():
            own = view.files()
            key = parse_key(view.data(FIXTURE_KEY), f"{FIXTURE_KEY} of the fixture") if FIXTURE_KEY in own else None
        else:
            key = load_key()
    except KeyFileError as exc:
        from .core import LintError

        raise LintError(f"{RULE}: {exc}") from exc
    deny = Denylist.from_docs(docs, key, paths)
    if key is None and docs:
        deny.skipped = (
            f"{RULE}: the keyed name search skipped: no names key ({KEY_SHOWN}); the name forms were checked "
            "(the public mode, the owner's decision of 2026-12-13)"
        )
    return deny


def key_violations(view: View, deny: Denylist) -> list[Violation]:
    """The tables whose check value is another key's (the search under this key finds nothing of theirs)."""
    return [
        Violation(
            p,
            0,
            RULE,
            f"the names key ({KEY_SHOWN}) does not match the list's check value: the keyed search "
            "cannot run (the key of the list's writer, or tools/gamenames.py names --write)",
        )
        for p in deny.wrong_key
    ]


def _is_key_file(view: View, path: str) -> bool:
    return (
        path.rsplit("/", 1)[-1] == FIXTURE_KEY
        and not path.startswith(FIXTURES)
        and not (view.is_fixture() and path == FIXTURE_KEY)
    )


def leak_violations(view: View, path: str, text: str, deny: Denylist) -> list[Violation]:
    """A names key file outside the lint fixtures, and the key itself (hex in any case, or its bytes) in a file."""
    out: list[Violation] = []
    if _is_key_file(view, path):
        out.append(Violation(path, 0, RULE, "a names key file in the tree (the key lives only outside the repository)"))
    if deny.key is None or (view.is_fixture() and path == FIXTURE_KEY) or path.startswith(FIXTURES):
        return out
    marks = (deny.key.hex(), deny.key.decode("latin-1"))
    for n, line in enumerate(text.split("\n"), 1):
        if marks[0] in line.lower() or marks[1] in line:
            out.append(Violation(path, n, RULE, "the names key in a file (it lives only outside the repository)"))
    return out


def violations(path: str, text: str, deny: Denylist) -> list[Violation]:
    """G-DATA-2 of one file: its path (line 0) and each of its lines."""
    out: list[Violation] = []
    for _, h in deny.find(path):
        out.append(Violation(path, 0, RULE, f"the path holds game name {h:016x} (listed by a game profile)"))
    for n, line in enumerate(text.split("\n"), 1):
        for _, h in deny.find(line):
            out.append(Violation(path, n, RULE, f"game name {h:016x} (listed by a game profile: write its hash)"))
        for _, h, why in forms(line):
            out.append(Violation(path, n, RULE, f"{why} (match {h:016x})"))
    return out
