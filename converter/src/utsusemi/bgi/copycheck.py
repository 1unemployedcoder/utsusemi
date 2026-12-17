# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The KoHD patch told by the game profile's hash before anything else runs (`utsusemi make-psp`'s first step; lane
PUBLISH): its scene file (judgements.KOHD_FILE) of the `kohd_sha256` the profile's KoHD table records
(alignment/kohd/). The JP and EN copies are told by `bgi.copyset` (the mode they make, ruling LR-336). A refusal says
whether the file differs or is missing, by its hash, never a name."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import assets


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


def expected(root: Path) -> dict[str, str]:
    """The KoHD scene file's hash -> SHA-256, from the profile folder `root`'s KoHD tables."""
    out: dict[str, str] = {}
    for p in sorted((root / "alignment" / "kohd").glob("*.json")):
        doc = json.loads(p.read_text(encoding="ascii"))
        if doc.get("kohd_sha256"):
            out[str(doc["file"])] = str(doc["kohd_sha256"])
    return out


def compare(copy: str, want: Mapping[str, str], got: Mapping[str, str]) -> Verdict:
    return Verdict(
        copy,
        tuple(sorted(h for h in want if h in got and got[h] != want[h])),
        tuple(sorted(h for h in want if h not in got)),
        tuple(sorted(h for h in got if h not in want)),
    )


def kohd(folder: Path, root: Path, kohd_file: str) -> Verdict:
    """The verdict on the KoHD patch folder (see the module text)."""
    want = expected(root)
    patch = assets.named(folder, kohd_file)
    got = {kohd_file: hashlib.sha256(patch.read_bytes()).hexdigest()} if patch is not None and patch.is_file() else {}
    return compare("kohd", {kohd_file: want[kohd_file]} if kohd_file in want else {}, got)
