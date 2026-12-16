# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""A copy's source assets as the engine finds them (ADR-0090, INV-DATA-7): the lookup group of every
archive, the entry a name resolves to, the copies it shadows, content hashes and source asset keys.

The rule is the game profile's (profiles/subahibi/archives.py, measured on the reference player): a
command's program names an archive pattern (`data02xxx.arc`: each `x` matches any one character) or one
archive; only the archives it matches are searched, in name order, and inside an archive the first entry
of the name counts. A lookup group is what a load names: a pattern's archives, or one archive - an
archive no pattern matches, and, for an entry whose load names its archive (a movie: the profile's
NAMED_BY_LOAD), that archive alone, a group besides its pattern's. A *shadowed* entry is one that is not
the first of its name in any of its lookup groups: the engine never loads it, it gets no key and is never
packed (the profile names a picture by its key's hash, which `ui.check_keys` finds among the loaded entries').

Source asset key: `src:<archive>/<entry>:<the first 16 hex digits of the SHA-256 of the decoded
content>` (spec/formats.toml `[key.asset]`). The decoded content is a picture's pixels with their header
(`picture.decode_raw_bytes`), any other payload with the archive's storage layers removed
(`layers.unwrap`), and a movie (a plain entry, never unwrapped) as stored. The entry is the copy's own
name when it is an ASCII identifier, else `x-` and the text hash of the name (a few names of the JP copy
are Japanese words, which the published profile must not hold). One key names exactly one content: two
loaded entries with one key, or one entry with two contents, fail (`KeyTable`). Derived assets get their
keys (`<kind>:<parameters>:<source keys>`) with the IR that makes them (waves 3-5).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from ..common import ConverterError, MissingInputError, name_hash, sha256_hex
from ..gen.formats import KEY_ASSET_SOURCE_HASH_HEX
from . import movie
from .arc import Archive, sniff
from .profiles.subahibi import archives as rule

IDENT = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")  # an entry name a key may carry as it is
KEY = re.compile(
    rf"^src:[a-z0-9_.\-]{{1,40}}/(?:[A-Za-z0-9_\-]{{1,40}}|x-[0-9a-f]{{16}}):[0-9a-f]{{{KEY_ASSET_SOURCE_HASH_HEX}}}$"
)


class AssetError(ConverterError):
    """An asset identity that breaks INV-DATA-7: a duplicate key, a key of a shadowed entry, a key the
    copy does not hold."""


@dataclass(frozen=True)
class Located:
    """One entry of a copy: its archive (the file's name), its index there, its name, the lookup groups that
    search its archive (the pattern's first)."""

    archive: str
    index: int
    name: str
    groups: tuple[str, ...]

    @property
    def group(self) -> str:
        """The first lookup group that searches its archive: its pattern, else the archive itself."""
        return self.groups[0]

    @property
    def ref(self) -> str:
        """`<archive>#<index>`, as the inventory names an entry."""
        return f"{self.archive}#{self.index}"


def _matches(pattern: str, archive: str) -> bool:
    p, a = pattern.lower(), archive.lower()
    return len(p) == len(a) and all(x == y or x == rule.WILDCARD for x, y in zip(p, a, strict=True))


def group_of(archive: str) -> str:
    """The first lookup group of an archive: the profile's pattern it matches, else its own name (lowercase)."""
    hits = sorted(p for p in rule.PATTERNS if _matches(p, archive))
    if len(hits) > 1:
        raise AssetError(f"archive {archive} matches several patterns of the profile: {hits}")
    return hits[0] if hits else archive.lower()


def groups_of(archive: str, named: bool) -> tuple[str, ...]:
    """Every lookup group an entry of an archive is searched in: its pattern's, and the archive alone when a
    load names it (no pattern matches it, or `named`: the entry is of a kind the profile's NAMED_BY_LOAD
    lists)."""
    first = group_of(archive)
    return (first, archive.lower()) if named and first != archive.lower() else (first,)


@dataclass(frozen=True)
class Listing:
    """One archive of a copy as the lookup sees it: its file name, its entry names in index order, and per
    entry whether a load names its archive (an entry of a NAMED_BY_LOAD kind)."""

    archive: str
    names: tuple[str, ...]
    named: tuple[bool, ...]


def listing(a: Archive) -> Listing:
    """The lookup's view of an open archive (entry heads read for the kind; nothing decoded)."""
    named = tuple("movie" in rule.NAMED_BY_LOAD and movie.kind(a.head(e, 64)) is not None for e in a.entries)
    return Listing(a.path.name, tuple(e.name for e in a.entries), named)


def _norm(name: str) -> str:
    """A name as the lookup compares it: without case (the catalog refuses two names of one group that
    differ only in case: the profile's NAME_CASE is unmeasured)."""
    return name.lower()


@dataclass(frozen=True)
class Catalog:
    """Every entry of a copy in lookup order (archives by name, entries by index), the entry each
    (group, name) resolves to, and the shadowed copies with the entry loaded in their place."""

    entries: tuple[Located, ...]
    loaded: Mapping[tuple[str, str], Located]
    shadowed: Mapping[Located, Located]

    @classmethod
    def build(cls, archives: Iterable[Listing]) -> Catalog:
        """From the listing of every archive of a copy."""
        if rule.ARCHIVE_ORDER != "name" or rule.ENTRY_ORDER != "first" or rule.NAME_CASE != "unmeasured":
            raise AssetError(
                f"no lookup for the profile's order {rule.ARCHIVE_ORDER}/{rule.ENTRY_ORDER}/{rule.NAME_CASE}"
            )
        entries = tuple(
            Located(a.archive, i, name, groups_of(a.archive, a.named[i]))
            for a in sorted(archives, key=lambda a: a.archive.lower())
            for i, name in enumerate(a.names)
        )
        spellings: dict[tuple[str, str], set[str]] = {}
        for e in entries:
            for g in e.groups:
                spellings.setdefault((g, e.name.lower()), set()).add(e.name)
        clash = sorted({g for (g, _), names in spellings.items() if len(names) > 1})
        if clash:
            raise AssetError(
                f"lookup groups holding two names that differ only in case: {clash}; how the engine compares "
                "case is not measured (profiles/subahibi/archives.py NAME_CASE)"
            )
        loaded: dict[tuple[str, str], Located] = {}
        for e in entries:
            for g in e.groups:
                loaded.setdefault((g, _norm(e.name)), e)
        reached = set(loaded.values())
        shadowed = {e: loaded[(e.group, _norm(e.name))] for e in entries if e not in reached}
        return cls(entries, loaded, shadowed)

    def resolve(self, where: str, name: str) -> Located | None:
        """The entry the engine loads for `name` under an archive pattern or one archive's name."""
        if where.lower() in {p.lower() for p in rule.PATTERNS}:
            return self.loaded.get((group_of(where), _norm(name)))
        if (where.lower(), _norm(name)) in self.loaded:
            return self.loaded[(where.lower(), _norm(name))]
        return next(
            (e for e in self.entries if e.archive.lower() == where.lower() and _norm(e.name) == _norm(name)), None
        )

    def is_loaded(self, e: Located) -> bool:
        return e not in self.shadowed


def scan(game: Path) -> Catalog:
    """The catalog of a copy's folder (archive indices only: nothing is decoded)."""
    out = []
    for p in sorted(Path(game).iterdir()):
        if p.suffix.lower() == ".arc" and p.is_file() and sniff(p) in ("ARC20", "PackFile"):
            with Archive(p) as a:
                out.append(listing(a))
    return Catalog.build(out)


def digest(decoded: bytes) -> str:
    """The content hash of an entry's decoded content (see the module text): SHA-256, lowercase hex."""
    return sha256_hex(decoded)


def entry_label(name: str, text_hash: str) -> str:
    """The entry part of a key: the name when it is an ASCII identifier, else `x-<text hash of it>`."""
    return name if IDENT.match(name) else "x-" + text_hash


def source_key(e: Located, content_sha256: str, text_hash: str) -> str:
    """`src:<archive>/<entry>:<hash>` of a loaded entry (`text_hash`: the name's, for `entry_label`)."""
    if not re.fullmatch(r"[0-9a-f]{64}", content_sha256):
        raise AssetError(f"{e.ref}: not a SHA-256: {content_sha256!r}")
    return f"src:{e.archive.lower()}/{entry_label(e.name, text_hash)}:{content_sha256[:KEY_ASSET_SOURCE_HASH_HEX]}"


@dataclass(frozen=True)
class KeyTable:
    """The source keys of a copy's loaded entries: one key, one content (INV-DATA-7)."""

    by_key: Mapping[str, Located]
    by_entry: Mapping[Located, str]

    @classmethod
    def build(cls, catalog: Catalog, keys: Mapping[Located, str]) -> KeyTable:
        """From the key of each entry; a key given to a shadowed entry, two entries with one key, or a
        key of the wrong form fail."""
        by_key: dict[str, Located] = {}
        for e in sorted(keys, key=lambda x: (x.archive.lower(), x.index)):
            k = keys[e]
            if not catalog.is_loaded(e):
                raise AssetError(f"{e.ref} ({e.name}) is shadowed by {catalog.shadowed[e].ref}: it gets no key")
            if not KEY.match(k):
                raise AssetError(f"{e.ref}: not a source key: {k!r}")
            other = by_key.setdefault(k, e)
            if other is not e:
                raise AssetError(f"key {k} names two entries: {other.ref} and {e.ref}")
        return cls(by_key, dict(keys))


def named(folder: Path, hashed: str) -> Path | None:
    """The file or folder of `folder` whose name hashes to `hashed` (`common.name_hash`), the first in name order;
    None when there is none. The code names a game file only by this hash (ruling LR-77: names are game data)."""
    if not folder.is_dir():
        return None
    return next((p for p in sorted(folder.iterdir()) if name_hash(p.name) == hashed), None)


def system_programs(game: Path) -> Path:
    """The copy's archive of the system programs (the dispatch table, the command handlers; the profile's
    SYSTEM_PROGRAMS)."""
    p = named(game, rule.SYSTEM_PROGRAMS)
    if p is None:
        raise MissingInputError(f"{game}: no archive of the system programs (name hash {rule.SYSTEM_PROGRAMS})")
    return p


def program_names(game: Path) -> dict[str, str]:
    """The copy's system programs' file names by their hashes (the archives of the profile's SYSTEM_PROGRAMS and
    SYSTEM): what a hash the code holds (ruling LR-77) resolves to where a tool needs the name itself."""
    out: dict[str, str] = {}
    for hashed in (rule.SYSTEM_PROGRAMS, rule.SYSTEM):
        p = named(game, hashed)
        if p is not None:
            with Archive(p) as a:
                out.update({name_hash(e.name): e.name for e in a.entries})
    return out
