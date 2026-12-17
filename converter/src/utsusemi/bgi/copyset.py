# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Which copies a conversion is given, told by the game profile's hashes (ruling LR-336, the owner's modes of LR-337).

The port is made in one of two modes, each from its own set of the owner's copies:
- `HD` ("HD + Steam"): the JP Full Voice HD copy (the scenes, pictures, sound and movies), the EN Steam copy (its text
  and some pictures) and the KoHD fan translation (the extra chapter's English);
- `STEAM` ("Steam"): the EN Steam copy alone - its own scenes, text, pictures, sound and movies; no KoHD chapter (the
  copy has none).

A copy is told by the SHA-256 of its scenario files (the payloads the engine loads, `census.scenario_entries`) against
the ones the game profile's alignment tables record for the JP and the EN copy (`jp_sha256`, `en_sha256`): a copy is
JP or EN when every scenario file it holds is that copy's and it holds every one of them. Anything else - another
revision, a mixed folder, a copy given in the other's place - is refused before any work, naming the copy and how many
of its files differ (never a file's name: ruling LR-77)."""

from __future__ import annotations

import csv
import enum
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path

from ..common import ConverterError, key_hash, name_hash
from . import census
from .profile import PROFILE_DIR


class CopyError(ConverterError):
    """A copy the profile does not know, or a set of copies that makes no mode."""


class Mode(enum.Enum):
    """The conversion's mode (the module text)."""

    HD = "hd"
    STEAM = "steam"


def scenario_hashes(game: Path) -> dict[str, str]:
    """The copy's scenario files: the name hash of each -> the SHA-256 of its payload."""
    return {name_hash(name): hashlib.sha256(payload).hexdigest() for _, name, payload in census.scenario_entries(game)}


def known(profile: Path = PROFILE_DIR) -> dict[str, tuple[dict[str, str], frozenset[str]]]:
    """Per copy ("jp", "en") the scenario files the profile's alignment tables record (name hash -> SHA-256) and the
    files only that copy holds which no table records (the alignment summary's `jp_only_files`, `en_only_files`)."""
    shas: dict[str, dict[str, str]] = {"jp": {}, "en": {}}
    for table in sorted((profile / "alignment").glob("*/*.json")):
        doc = json.loads(table.read_text(encoding="utf-8"))
        for label in shas:
            sha = doc.get(f"{label}_sha256")
            if isinstance(sha, str):
                shas[label][str(doc["file"])] = sha
    summary = json.loads((profile / "alignment" / "summary.json").read_text(encoding="utf-8"))
    return {
        label: (files, frozenset(str(f) for f in summary.get(f"{label}_only_files", [])) - set(files))
        for label, files in shas.items()
    }


def which(hashes: Mapping[str, str], profile: Path = PROFILE_DIR) -> tuple[str | None, str]:
    """The copy ("jp" or "en") whose scenario files `hashes` are, else None; and why not, in words (no names): every
    file the profile records of that copy, of its recorded SHA-256, and no other file but those only it holds."""
    why: list[str] = []
    for label, (files, own) in known(profile).items():
        differ = sum(1 for f, sha in files.items() if f in hashes and hashes[f] != sha)
        missing = sum(1 for f in files if f not in hashes)
        other = sum(1 for f in hashes if f not in files and f not in own)
        if not differ and not missing and not other:
            return label, ""
        why.append(
            f"{label.upper()}: {differ} of its {len(files)} scenario files differ, {missing} missing, {other} not its"
        )
    return None, "; ".join(why)


def identify(game: Path, profile: Path = PROFILE_DIR) -> str:
    """The label ("jp" or "en") of a copy's folder (the module text), else CopyError."""
    label, why = which(scenario_hashes(game), profile)
    if label is None:
        raise CopyError(f"{game}: not a copy this game profile knows ({why})")
    return label


def mode_of(primary: str, second: str | None) -> Mode:
    """The mode of a set of copies told apart (`identify`): the primary copy's label and the second copy's (None: no
    second copy given). HD for the JP copy with the EN copy, STEAM for the EN copy alone; every other set is refused
    (CopyError)."""
    if second is None:
        if primary == "en":
            return Mode.STEAM
        raise CopyError("the JP copy alone makes no mode: the HD mode needs the EN copy beside it (and the KoHD patch)")
    if primary != "jp":
        raise CopyError("the EN copy is the only copy of the Steam mode: give no second copy beside it")
    if second != "en":
        raise CopyError("the second copy of the HD mode must be the EN copy, not another JP copy")
    return Mode.HD


def mode(game: Path, en_game: Path | None, profile: Path = PROFILE_DIR) -> Mode:
    """The mode of the copies given (`game` the primary copy, `en_game` the EN copy beside it in HD mode): `mode_of`
    their labels (`identify`); an unknown copy is refused first."""
    return mode_of(identify(game, profile), identify(en_game, profile) if en_game is not None else None)


def check_decode(label: str, inventory: Path, profile: Path = PROFILE_DIR) -> None:
    """The copy's pictures as its inventory decoded them (`inventory.json`'s decode digest, INV-CONV-5) are the ones
    the profile records for that copy (decode.json): a folder whose scenario files are the copy's but whose pictures
    are not (a mixed folder) is refused (CopyError)."""
    doc = json.loads(inventory.read_text(encoding="utf-8"))
    got = doc.get("decode", {}).get("sha256") if isinstance(doc, dict) else None
    want = json.loads((profile / "decode.json").read_text(encoding="ascii"))["copies"][label]["sha256"]
    if got != want:
        raise CopyError(f"{inventory}: the {label.upper()} copy's pictures decode to {got}, the profile's to {want}")


def steam_inventory_problems(inventory: Path, profile: Path = PROFILE_DIR) -> list[str]:
    """Why the Steam mode's inventory of the EN copy (a folder with inventory.json and entries.csv, every sound
    decoded) is not the copy's own, in words (empty: it is): its pictures must decode as the profile records
    (`check_decode`), and its failures must be exactly the copy's own broken voices (profiles.subahibi.steam
    .BROKEN_VOICES, by the hash of their asset keys) - one implementation for data-check (tools/steamprofile.py) and a
    player's conversion (`utsusemi make-psp --version steam`)."""
    from .profiles.subahibi import steam

    try:
        check_decode("en", inventory / "inventory.json", profile)
    except CopyError as exc:
        return [str(exc)]
    with (inventory / "entries.csv").open(encoding="utf-8", newline="") as f:
        failed = sorted(key_hash(r["key"]) for r in csv.DictReader(f) if r["status"] == "error")
    if set(failed) != steam.BROKEN_VOICES:
        return [f"the inventory's failures {failed} are not the copy's own broken voices"]
    return []
