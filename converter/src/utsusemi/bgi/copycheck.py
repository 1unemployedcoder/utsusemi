# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""A player's copies told by the game profile's per-file hashes before anything else runs (`utsusemi make-psp`'s first
step; lane PUBLISH): every scenario file the engine loads, as `census.scenario_entries` reads it, by the FNV-1a 64 of
its name and the SHA-256 of its payload, against the alignment tables the profile was made with -
- the JP copy: exactly the files and the `jp_sha256` of the tables (alignment/en/<file hash>.json);
- the EN copy: exactly the files with an `en_sha256` there, with those hashes (an unpatched Steam copy differs in some
  and lacks others);
- the KoHD patch: its scene file (judgements.KOHD_FILE) of the `kohd_sha256` of its table (alignment/kohd/).
So a wrong copy is refused within seconds, before the inventories. A refusal says how many files differ, are missing
or are extra, with a few of their hashes, never a name. The later checks stay (the decode digests and the tables'
drift, `align --check`)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..common import MissingInputError, name_hash
from . import assets, census


@dataclass(frozen=True)
class Verdict:
    copy: str  # "jp", "en" or "kohd"
    differ: tuple[str, ...]  # file hashes whose payload is another
    missing: tuple[str, ...]  # file hashes the profile has and the copy lacks
    extra: tuple[str, ...]  # file hashes the copy has and the profile does not

    @property
    def ok(self) -> bool:
        return not (self.differ or self.missing or self.extra)

    def text(self, what: str) -> str:
        if self.ok:
            return f"{what}: every scenario file as the profile records it"
        groups = (("differ", self.differ), ("missing", self.missing), ("extra", self.extra))
        parts = [
            f"{len(xs)} {label} ({', '.join(xs[:3])}{', ...' if len(xs) > 3 else ''})" for label, xs in groups if xs
        ]
        return f"{what}: not the copy the profile was made from - scenario files: {'; '.join(parts)}"


def expected(root: Path) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """(JP, EN, KoHD) file hash -> SHA-256, from the profile folder `root`'s alignment tables."""
    jp: dict[str, str] = {}
    en: dict[str, str] = {}
    kohd: dict[str, str] = {}
    tables = sorted((root / "alignment" / "en").glob("*.json"))
    if not tables:
        raise MissingInputError(f"{root}: no alignment tables (the profile the copies are told by)")
    for p in tables:
        doc = json.loads(p.read_text(encoding="ascii"))
        jp[str(doc["file"])] = str(doc["jp_sha256"])
        if doc.get("en_sha256"):
            en[str(doc["file"])] = str(doc["en_sha256"])
    for p in sorted((root / "alignment" / "kohd").glob("*.json")):
        doc = json.loads(p.read_text(encoding="ascii"))
        if doc.get("kohd_sha256"):
            kohd[str(doc["file"])] = str(doc["kohd_sha256"])
    return jp, en, kohd


def found(game: Path) -> dict[str, str]:
    """A copy's loaded scenario files: file hash -> SHA-256 of the payload."""
    return {name_hash(name): hashlib.sha256(payload).hexdigest() for _, name, payload in census.scenario_entries(game)}


def compare(copy: str, want: Mapping[str, str], got: Mapping[str, str]) -> Verdict:
    return Verdict(
        copy,
        tuple(sorted(h for h in want if h in got and got[h] != want[h])),
        tuple(sorted(h for h in want if h not in got)),
        tuple(sorted(h for h in got if h not in want)),
    )


def check(jp: Path | None, en: Path, kohd: Path | None, root: Path, kohd_file: str) -> list[Verdict]:
    """The verdict on each copy given (see the module text)."""
    want_jp, want_en, want_kohd = expected(root)
    out = []
    if jp is not None:
        out.append(compare("jp", want_jp, found(jp)))
    out.append(compare("en", want_en, found(en)))
    if kohd is not None:
        patch = assets.named(kohd, kohd_file)
        got = (
            {kohd_file: hashlib.sha256(patch.read_bytes()).hexdigest()} if patch is not None and patch.is_file() else {}
        )
        out.append(compare("kohd", {kohd_file: want_kohd[kohd_file]} if kohd_file in want_kohd else {}, got))
    return out
