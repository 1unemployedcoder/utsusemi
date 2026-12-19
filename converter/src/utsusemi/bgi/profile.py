# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The game profile machinery (docs/design/profile.md, INV-DATA-4): the validating writer, the key of the
text hashes and the searches that keep a profile publishable - identifiers, hashes, offsets and
coordinates, and our own words, never game text or pictures (PLAN.md, the open-source rule); the schemas
of its tables are utsusemi.bgi.profile_schema. The profile of Subarashiki Hibi lives in profiles/subahibi/:

- judgements/: the meanings of the scenario commands (written by hand from the evidence).
- alignment/en/<hash>.json, alignment/kohd/<hash>.json (the hash of the file's name): the EN <-> JP
  alignment of every text unit, per scenario file (written by `utsusemi align`): scenario offsets, the
  voice IDs' hashes and keyed text hashes on both sides; alignment/summary.json: its coverage and the key's check value.
- ui.json: the UI-visible strings and pictures the port must render (written by `utsusemi align`), the
  pictures named by their source asset keys' hashes (utsusemi.bgi.assets; ruling LR-77).
- pictures.json: the class, the source copy and the review reason of every picture that differs between
  the copies (written by `utsusemi align`, utsusemi.bgi.picture_sources, ADR-0088), with the owner's choices
  (written into it by the picture-review page, utsusemi.bgi.picture_choices, and kept by align).
- decode.json: per copy, the decode digest (utsusemi.bgi.decode_digest, INV-CONV-5) and the count of its
  items of each kind (written by `utsusemi align` from the two copies' inventories).
- archives.py: how the engine finds an entry among the archives (the precedence of ADR-0090, measured).

`utsusemi align` is the one command that writes into the repository, and only there (`write`): every
table passes `profile_schema.validate` first, its own enumerated, typed schema with no field a text or a
piece of the key could occupy; no other file may be written at all. tests/test_profile.py proves it on
every file of that folder (ASCII only, every table valid, no string of judgements/ equal to a text the
tables hash); `utsusemi align --check` (make data-check) also searches the game's texts for every string
there.

The text hashes are keyed (docs/design/profile.md section 3, R-13; INV-DATA-4): a short line is guessable
from an unkeyed hash, so every hash of a game string the profile holds (a unit's text, a readme option,
a non-ASCII entry name) is `HMAC-SHA-256(key, utf-8(text))`, its first HASH_BYTES bytes, where
`key = SHA-256("utsusemi-profile-key-v1" || the decoded bytes of every scenario file of the JP copy,
concatenated in the order of their names compared in lower case)`. Whoever owns the game derives the same
key from the copy (`derive_key`); the profile publishes only the check value
`HMAC-SHA-256(key, "utsusemi-profile-check")` (its first HASH_BYTES bytes, `ProfileKey.check_value`), by
which `align --check` tells a wrong copy from a drift. The key exists only in memory, and there only
inside an HMAC object of the standard library that is copied for every hash: `ProfileKey` has no
attribute or method that yields the key's bytes, cannot be pickled, and is no JSON value; `derive_key`
takes nothing but `ScenarioFile`s (a scenario file's decoded bytes). The search for a leaked secret
(`secret_forms`, `find_secrets`, a backstop behind the schemas) re-derives the secrets from those files
and finds any piece of FRAGMENT bytes of them, raw or hex, and any base64 of a piece of 8 bytes or more.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import hmac
import itertools
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import NoReturn

import numpy as np

from ..common import ConverterError, JsonObject
from . import scenario
from .profile_schema import HASH, HASH_BYTES, SHA256, validate

PROFILE_DIR = Path(__file__).resolve().parent / "profiles" / "subahibi"


class ProfileError(ConverterError):
    """A profile file that is not content-free (it would hold a field a text could sit in), or a key
    derived from anything but the JP copy's scenario files."""


# ---- the key of the text hashes (the module text; docs/design/profile.md section 3) -------------------------

KEY_DOMAIN = b"utsusemi-profile-key-v1"
CHECK_MESSAGE = b"utsusemi-profile-check"


@dataclass(frozen=True, repr=False)
class ScenarioFile:
    """One scenario file of the JP copy as the key takes it: its name and its decoded bytes (the archive's
    storage layers removed). Never written: it is no JSON value, so the profile writer refuses it."""

    name: str
    payload: bytes

    def __post_init__(self) -> None:
        if not (isinstance(self.payload, bytes) and scenario.is_scenario(self.payload)):
            raise ProfileError(f"{self.name}: not the decoded bytes of a scenario file")

    def __repr__(self) -> str:
        return f"ScenarioFile({self.name!r}, {len(self.payload)} bytes)"


class ProfileKey:
    """The key of the profile's text hashes (`derive_key`), held inside an HMAC object that every hash
    copies: it leaves this object only as HMAC tags cut to HASH_BYTES. No attribute or method yields the
    key's bytes; the object cannot be pickled; its representation shows the check value."""

    __slots__ = ("_mac",)
    _mac: hmac.HMAC

    def __init__(self, mac: hmac.HMAC) -> None:
        self._mac = mac

    def text_hash(self, text: str) -> str:
        """The published hash of a game string: HMAC-SHA-256(key, utf-8(text)), its first HASH_BYTES bytes."""
        m = self._mac.copy()
        m.update(text.encode("utf-8"))
        return m.digest()[:HASH_BYTES].hex()

    def check_value(self) -> str:
        """The one value derived from the key the profile publishes (alignment/summary.json)."""
        m = self._mac.copy()
        m.update(CHECK_MESSAGE)
        return m.digest()[:HASH_BYTES].hex()

    def __reduce__(self) -> NoReturn:
        raise ProfileError("the profile key is never serialised")

    def __repr__(self) -> str:
        return f"ProfileKey(check {self.check_value()})"


def _ordered(files: Iterable[ScenarioFile]) -> list[ScenarioFile]:
    """The key's input in its order; anything but `ScenarioFile`s, no file, or two names that differ only in
    case is refused."""
    items = list(files)
    if not items or not all(isinstance(f, ScenarioFile) for f in items):
        raise ProfileError("the profile key is derived from the JP copy's scenario files (ScenarioFile) only")
    order = sorted(items, key=lambda f: f.name.lower())
    twice = sorted({a.name for a, b in itertools.pairwise(order) if a.name.lower() == b.name.lower()})
    if twice:
        raise ProfileError(f"two scenario files of one name (the key's order is by name): {twice}")
    return order


def _key_bytes(order: list[ScenarioFile]) -> bytes:
    h = hashlib.sha256(KEY_DOMAIN)
    for f in order:
        h.update(f.payload)
    return h.digest()


def derive_key(files: Iterable[ScenarioFile]) -> ProfileKey:
    """The key from every scenario file of the JP copy (the module text)."""
    return ProfileKey(hmac.new(_key_bytes(_ordered(files)), digestmod=hashlib.sha256))


# ---- the search for a leaked secret (a backstop behind the schemas) -----------------------------------------

FRAGMENT = 6  # bytes: the shortest piece of a secret the search finds raw or in hex
Forms = Mapping[str, tuple[bytes, bool]]


def secret_forms(files: Iterable[ScenarioFile]) -> Forms:
    """What must never appear in a published file, by name, re-derived from the key's input: the key, its
    two HMAC pads (their key part), the check value's whole tag and the SHA-256 of the key's input (the
    scenario bytes concatenated, no domain); with each, whether its first HASH_BYTES bytes are secret too
    (the check tag's are the published check value)."""
    order = _ordered(files)
    secret = _key_bytes(order)
    joined = hashlib.sha256()
    for f in order:
        joined.update(f.payload)
    return {  # the pads past the key's 32 bytes are the constants 0x36 and 0x5c: only the key part is secret
        "key": (secret, True),
        "key xor ipad": (bytes(b ^ 0x36 for b in secret), True),
        "key xor opad": (bytes(b ^ 0x5C for b in secret), True),
        "check tag": (hmac.new(secret, CHECK_MESSAGE, hashlib.sha256).digest(), False),
        "sha256 of the key input": (joined.digest(), True),
    }


def fragments(secret: bytes, prefix_secret: bool) -> list[bytes]:
    """Every byte string a piece of `secret` would show in a file: each FRAGMENT-byte window raw, in hex
    (both cases) and in base64 (both alphabets; any base64 of a piece of 8 bytes or more holds one of these
    at its 3-byte grouping). Without `prefix_secret` the windows inside the published first HASH_BYTES
    bytes are left out (a check tag)."""
    first = 0 if prefix_secret else max(0, HASH_BYTES - FRAGMENT + 1)
    out: set[bytes] = set()
    for o in range(first, len(secret) - FRAGMENT + 1):
        w = secret[o : o + FRAGMENT]
        out |= {w, w.hex().encode(), w.hex().upper().encode(), base64.b64encode(w), base64.urlsafe_b64encode(w)}
    return sorted(out)


def _grams(data: bytes, n: int) -> np.ndarray:
    """Every n-byte window of `data` (n <= 8) as one little-endian 64-bit number, exactly."""
    a = np.frombuffer(data, dtype=np.uint8).astype(np.uint64)
    m = len(a) - n + 1
    if m <= 0:
        return np.zeros(0, dtype=np.uint64)
    v = a[:m].copy()
    for k in range(1, n):
        v |= a[k : k + m] << np.uint64(8 * k)
    return v


def _finder(forms: Forms) -> Callable[[bytes], set[str]]:
    """A search of a file's bytes for every fragment of every secret (the names of those found): each
    window's first bytes as a number looked up among the fragments', then the whole fragment compared."""
    table: dict[int, dict[int, list[tuple[bytes, str]]]] = {}
    for name, (sec, pre) in forms.items():
        for f in fragments(sec, pre):
            n = min(len(f), 8)
            table.setdefault(n, {}).setdefault(int.from_bytes(f[:n], "little"), []).append((f, name))
    keys = {n: np.array(sorted(t), dtype=np.uint64) for n, t in table.items()}

    def find(data: bytes) -> set[str]:
        names: set[str] = set()
        for n, by_prefix in table.items():
            v = _grams(data, n)
            if not len(v):
                continue
            idx = np.minimum(np.searchsorted(keys[n], v), len(keys[n]) - 1)
            for i in np.nonzero(keys[n][idx] == v)[0]:
                names |= {name for f, name in by_prefix[int(v[i])] if data.startswith(f, int(i))}
        return names

    return find


def find_secrets_in(forms: Forms, blobs: Iterable[tuple[str, bytes]]) -> list[str]:
    """`<name>: <secret name>` for every named byte string holding a piece of a secret."""
    find = _finder(forms)
    return [f"{name}: {s}" for name, data in blobs for s in sorted(find(data))]


def find_secrets(forms: Forms, paths: Iterable[Path]) -> list[str]:
    """`<path>: <secret name>` for every file holding a piece of a secret."""
    return find_secrets_in(forms, ((str(p), p.read_bytes()) for p in paths))


# ---- the writer ----------------------------------------------------------------------------------------------


def dumps(doc: JsonObject) -> str:
    """The canonical rendering of a profile JSON file: an alignment table's rows one per line."""
    if "rows" in doc and "columns" in doc:
        head = {k: v for k, v in doc.items() if k != "rows"}
        lines = ["{"] + [f" {json.dumps(k)}: {json.dumps(v)}," for k, v in head.items()] + [' "rows": [']
        table_rows = doc["rows"]
        rows = [json.dumps(r, separators=(",", ":")) for r in (table_rows if isinstance(table_rows, list) else [])]
        lines += [f"  {r}," for r in rows[:-1]] + ([f"  {rows[-1]}"] if rows else [])
        return "\n".join([*lines, " ]", "}"]) + "\n"
    return json.dumps(doc, indent=1, sort_keys=False) + "\n"


def write(rel: str, doc: JsonObject, root: Path = PROFILE_DIR) -> None:
    """Write a profile file after validating it (the only writes into the repository)."""
    bad = validate(rel, doc)
    if bad:
        raise ProfileError(f"profile file {rel} is not content-free: {bad[:5]}")
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dumps(doc), encoding="ascii")


def files(root: Path = PROFILE_DIR) -> list[Path]:
    """Every file of the profile (the Python sources and the tables), caches left out."""
    return sorted(p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def rel(p: PurePath, root: PurePath = PROFILE_DIR) -> str:
    """A profile file's name as the schemas and the writers know it (profile_schema.TABLES): its path in the profile
    folder with forward slashes on every system (on Windows a path's own string has backslashes, ruling LR-373)."""
    return p.relative_to(root).as_posix()


def _strings(v: object, out: list[str]) -> None:
    if isinstance(v, dict):
        for k, x in v.items():
            out.append(k)
            _strings(x, out)
    elif isinstance(v, list):
        for x in v:
            _strings(x, out)
    elif isinstance(v, str):
        out.append(v)


def _source_strings(p: Path) -> list[tuple[str, int]]:
    """(string constant, line) of a Python source of the profile."""
    tree = ast.parse(p.read_text(encoding="utf-8"))
    return [(n.value, n.lineno) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def literals(root: Path = PROFILE_DIR, tables: Mapping[str, object] | None = None) -> list[str]:
    """Every string in the profile: the string constants of its Python sources and every string of its
    JSON files (values and keys) - with `tables`, of those documents (about to be written) instead."""
    out: list[str] = []
    for p in files(root):
        if p.suffix == ".py":
            out += [s for s, _ in _source_strings(p)]
        elif p.suffix == ".json" and tables is None:
            _strings(json.loads(p.read_text(encoding="utf-8")), out)
    for doc in (tables or {}).values():
        _strings(doc, out)
    return out


def hashed_quotations(key: ProfileKey, docs: Iterable[object], root: Path = PROFILE_DIR) -> list[str]:
    """`<file>:<line>` of every string constant of the profile's Python sources (our words) whose keyed hash
    one of `docs` (the tables) holds: a quotation of a game text (docs/design/profile.md section 2). Needs
    the key, so it runs where the JP copy is (align, make data-check); the strings are never printed."""
    strings: list[str] = []
    for d in docs:
        _strings(d, strings)
    hashes = {s for s in strings if HASH.match(s)}
    out = []
    for p in files(root):
        if p.suffix == ".py":
            out += [f"{rel(p, root)}:{line}" for s, line in _source_strings(p) if key.text_hash(s) in hashes]
    return sorted(out)


def find_text(strings: list[str], texts: list[str], min_text: int = 12, min_literal: int = 24) -> list[tuple[str, str]]:
    """(profile string, game text) pairs where a game text of at least `min_text` characters occurs
    in a profile string, or a profile string of at least `min_literal` characters with a space in it
    occurs in a game text (shorter strings are identifiers and words, not text). Hashes are skipped: the
    tables' schemas admit nothing else of that form."""
    cand = sorted({s for s in strings if not (HASH.match(s) or SHA256.match(s))})
    by_prefix: dict[str, set[str]] = {}
    for text in texts:
        t = (text or "").strip()
        if len(t) >= min_text:
            by_prefix.setdefault(t[:min_text], set()).add(t)
    hits = []
    for s in cand:
        for i in range(len(s) - min_text + 1):
            for t in by_prefix.get(s[i : i + min_text], ()):
                if s.startswith(t, i):
                    hits.append((s, t))
    corpus = "\x00".join(t for t in texts if t)
    for s in cand:
        if len(s) >= min_literal and " " in s and s in corpus:
            hits.append((s, "(inside a game text)"))
    return hits
