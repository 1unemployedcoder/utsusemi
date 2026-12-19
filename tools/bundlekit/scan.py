# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The search of a finished bundle before it may leave this Mac: every file, its path and its content, for what the
public release's audit (tools/publish.py) and the gate (lintkit.names) look for:

- G-DATA-2: the game's names under the names key (without the key there is no search and no bundle), and their forms;
- secrets: the token forms, a file a secret lives in, the names key's hex or bytes;
- the owner's personal data (publish.owner_terms: his name, mail, home path, machine names, the private terms file) and
  the forms of anybody's (a home folder's path, a purchase detail, a session link).

A file is searched as text, or a binary's bytes as characters (the runs of ASCII in it), and again as the UTF-16 runs of
ASCII a Windows program holds its strings in. What is not searched: a name in CJK characters inside a binary file.

A finding of any kind fails the bundle, with one exception, counted apart (`Report.upstream`) and never silent: a
game's name, a name's form or a form of anybody's personal data in a file that is byte for byte a member of a pinned
public archive (or its bytecode, compiled in this run from that source): a word of CPython's that a game file happens
to be named by, or the home folder of the machine CPython was built on. Those bytes were public before this project
read them, so they carry nothing of it. The owner's own terms, secrets and the key are findings there too."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import publish
from lintkit import names as gate

from .assemble import Item, repo_paths

WIDE = re.compile(rb"(?:[\x20-\x7e]\x00){4,}")  # ASCII in UTF-16LE
UPSTREAM = "upstream:"
ANYBODY = ("G-DATA-2", "FORM")  # the kinds a pinned public file is excused of


@dataclass
class Report:
    files: int = 0
    findings: list[str] = field(default_factory=list)
    upstream: Counter[str] = field(default_factory=Counter)  # an excused finding's kind and class -> how often


def denylist(root: Path) -> gate.Denylist:
    """The repository's names.json lists under the owner's key; refused without it or under another key."""
    key = gate.load_key()
    if key is None:
        raise publish.MissingInputError(f"no names key ({gate.KEY_SHOWN}): a bundle is finished on the owner's Mac")
    paths = [p for p in repo_paths(root, "converter/src/utsusemi/bgi/profiles") if gate.NAMES_TABLE.match(p)]
    deny = gate.Denylist.from_docs([json.loads((root / p).read_text(encoding="utf-8")) for p in paths], key, paths)
    if deny.wrong_key or not deny.hashes:
        raise publish.MissingInputError(f"the names key ({gate.KEY_SHOWN}) is not the one the lists were written with")
    return deny


def texts(data: bytes) -> list[str]:
    """A file's content as the search reads it (see the module text)."""
    try:
        return [data.decode("utf-8")]
    except UnicodeDecodeError:
        wide = "\n".join(m.group(0)[::2].decode("ascii") for m in WIDE.finditer(data))
        return [data.decode("latin-1"), wide]


class Scanner:
    def __init__(self, deny: gate.Denylist, terms: publish.Terms) -> None:
        assert deny.key is not None
        self.deny = deny
        self.marks = (deny.key.hex(), deny.key.decode("latin-1"))
        self.owner = [(cls, publish._word_rx(term)) for cls, term in terms.classes()]

    def _line(self, line: str) -> list[tuple[str, str]]:
        """(kind, class) of every finding of one line or path, never the value."""
        out = [("G-DATA-2", f"game name {h:016x}") for _, h in self.deny.find(line)]
        out += [("FORM", f"{why.split(':')[0]} (match {h:016x})") for _, h, why in gate.forms(line)]
        out += [("SECRET", what) for what, rx in publish.SECRET_FORMS if rx.search(line)]
        if self.marks[0] in line.lower() or self.marks[1] in line:
            out.append(("SECRET", "the names key"))
        out += [("PRIVACY", cls) for cls, rx in self.owner if rx.search(line)]
        return out + [("FORM", what) for what, rx in publish.PRIVACY_FORMS if rx.search(line)]

    def scan(self, files: Mapping[str, Item]) -> Report:
        rep = Report(files=len(files))
        for path, item in sorted(files.items()):
            found = [(0, *f) for f in self._line(path)]
            if publish.SECRET_FILES.search(path) or path.rsplit("/", 1)[-1] == gate.FIXTURE_KEY:
                found.append((0, "SECRET", "a file a secret lives in"))
            for text in texts(item.data):
                for n, line in enumerate(text.split("\n"), 1):
                    found += [(n, *f) for f in self._line(line)]
            for n, kind, what in found:
                if kind in ANYBODY and item.origin.startswith(UPSTREAM):
                    rep.upstream[f"{kind} {what.split(' (match')[0]}"] += 1
                else:
                    rep.findings.append(f"{path}:{n}: {kind} {what}")
        return rep
