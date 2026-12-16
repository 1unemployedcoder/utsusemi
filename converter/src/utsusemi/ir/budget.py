# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: docs/design/subsystems/converter.md section 3 (pass 10's budget part), resources.md sections 2,
# 4-5 (the package, the card, the block pool, the RAM budget), audio.md sections 3 and 5 (clips, the clip allocator,
# the replay slot), text.md section 4 (the atlas region), reconciliation.md R-4...R-11, R-28, R-30, ADR-0005, ADR-0057.
"""Pass 10's budget part (docs/design/subsystems/converter.md section 3; reconciliation.md R-4...R-11): the card, RAM
and pool tables of the package as the back end wrote it, against the specs' limits.

The middle decided every asset (passes 1-9) and sized what it checked by its own rules: the working set (pass 9,
`ir.residency`) takes a picture at its stored scale as 8888 tiles, an upper bound of what the texture encoder's
alpha crop and lossless T8 store (decision D10 of wave 4, ADR-0005); the clip allocator (pass 7, `ir.mixer`) takes a
clip at its route's buffer bytes. The back end's encoders then measured what each asset really is. This pass takes
those measurements (`Asset`, one per asset of the package, from `psp` through the command line: `ir` never imports
`psp`) and:

- the card: per pack class its assets, their bytes and the pack files' bytes (header, index and each asset from a
  sector boundary, `[pack]`), the package's total against the card's free space (`converter.ir.params.card_free_bytes`);
- the pictures: per format (8888, T8, T4, I8) their assets, blocks and bytes, and each working-set picture's blocks
  against the blocks pass 9 took it at: a picture stored larger than pass 9 assumed would make INV-MEM-3's check, which
  ran on the assumed sizes, no bound of the real working set, so it fails the build with its asset;
- the clips: each clip's granules against its route's buffer (pass 7's clip allocator ran on the route's sizes; a clip
  larger than its route fails the build), the voices (clips of class voice: mono and right channels, seconds of
  ADPCM, bytes) and the largest voice against the replay slot (`runtime.audio.params.replay_slot_bytes`, audio.md
  section 5: a voice replayed from the backlog is copied there whole);
- the RAM: the font pack in the text arena's atlas region (`runtime.text.params.atlas_bytes`: the runtime reads the
  glyph table and every atlas page into it, each in whole DMA granules), the script arena's floor (the pack's, from the
  blocks and the calls, ADR-0018) and the cache pool against the working set's floor (`pool_floor_blocks`);
- the pack index: the package's asset count, which the index arena must hold (`runtime.pack.params.assets_max`, whose
  bound data-check checks against this count: `codegen.py --check --data`, R-30).

A broken budget is a failure line naming the asset by the FNV-1a 64 of its key."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from ..common import ConverterError, JsonObject

FORMATS = {0: "8888", 1: "t8", 2: "t4", 3: "i8"}  # formats.toml [asset.picture] format
T4 = 2  # a glyph atlas page
SHOWN = 5  # sites listed per failure class


class BudgetError(ConverterError):
    """An asset record the budget cannot take (a picture without a format the formats name)."""


@dataclass(frozen=True)
class Asset:
    """One asset of the package as the back end wrote it: the FNV-1a 64 of its asset key (hex), its pack class and
    kind, its bytes in the pack; a picture's cache blocks (tiles times frames), its format (`FORMATS`) and the blocks
    pass 9 took it at (None: pass 9 never sized it, as a glyph atlas page); a clip's samples, its granules' bytes, its
    route's buffer bytes per channel (0: no route) and whether it is a stereo sound's right channel."""

    key: str
    cls: str
    kind: str
    size: int
    blocks: int = 0
    fmt: int = -1
    assumed: int | None = None
    samples: int = 0
    granule_bytes: int = 0
    route_bytes: int = 0
    right: bool = False


@dataclass(frozen=True)
class Limits:
    """The specs' limits the tables close against (see the module text), the package's PCM rate and the DMA granule."""

    card_free_bytes: int
    atlas_bytes: int
    replay_slot_bytes: int
    pool_blocks: int
    rate: int
    dma_bytes: int


@dataclass(frozen=True)
class Script:
    """The script pack's figures: the script arena's floor (bytes) and the pool floor the working set was checked at."""

    arena_floor: int
    pool_floor_blocks: int


def _granules(n: int, g: int) -> int:
    return -(-n // g) * g


def _over(rows: list[tuple[str, int, int]], what: str, unit: str) -> list[str]:
    """One failure line per class of excess: the count and the first sites (largest excess first)."""
    if not rows:
        return []
    rows = sorted(rows, key=lambda r: (r[2] - r[1], r[0]))
    shown = ", ".join(f"{k} ({real} {unit}, {assumed} assumed)" for k, assumed, real in reversed(rows[-SHOWN:]))
    return [f"budget: {len(rows)} {what}: {shown}"]


def _card(assets: Sequence[Asset], files: Sequence[tuple[str, int]], limits: Limits) -> tuple[JsonObject, list[str]]:
    """The card: per pack class its assets, their bytes and its files' bytes; the total against the free space."""
    classes: dict[str, dict[str, int]] = {}
    for a in assets:
        row = classes.setdefault(a.cls, {"assets": 0, "bytes": 0, "file_bytes": 0})
        row["assets"] += 1
        row["bytes"] += a.size
    for cls, n in files:
        classes.setdefault(cls, {"assets": 0, "bytes": 0, "file_bytes": 0})["file_bytes"] += n
    total = sum(n for _, n in files)
    payload = sum(a.size for a in assets)
    bad = []
    if total > limits.card_free_bytes:
        bad.append(f"budget: the package's {total} bytes do not fit the card's {limits.card_free_bytes} free bytes")
    return {
        "classes": {c: dict(r) for c, r in sorted(classes.items())},
        "assets": len(assets),
        "asset_bytes": payload,
        "total_bytes": total,
        "files": len(files),
        "padding_bytes": total - payload,
        "padding_pct": round(100 * (total - payload) / total, 2) if total else 0,
        "free_bytes": limits.card_free_bytes,
        "free_share_pct": round(100 * total / limits.card_free_bytes, 1),
        "total_gib": round(total / (1 << 30), 2),
    }, bad


def _pictures(assets: Sequence[Asset]) -> tuple[JsonObject, list[str]]:
    """The pictures per format, and each working-set picture's blocks against pass 9's."""
    formats: dict[str, dict[str, int]] = {}
    over: list[tuple[str, int, int]] = []
    assumed = real = unsized = sized = 0
    for a in assets:
        if a.kind != "picture":
            continue
        if a.fmt not in FORMATS:
            raise BudgetError(f"picture {a.key}: format {a.fmt}")
        row = formats.setdefault(FORMATS[a.fmt], {"assets": 0, "blocks": 0, "bytes": 0})
        row["assets"] += 1
        row["blocks"] += a.blocks
        row["bytes"] += a.size
        if a.assumed is None:
            unsized += a.fmt != T4  # a glyph atlas page is the text arena's, not the pool's
            continue
        sized += 1
        assumed += a.assumed
        real += a.blocks
        if a.blocks > a.assumed:
            over.append((a.key, a.assumed, a.blocks))
    return {
        "by_format": {f: dict(r) for f, r in sorted(formats.items())},
        "working_set_assets": sized,
        "assumed_blocks": assumed,
        "blocks": real,
        "saved_blocks": assumed - real,
        "over_assumed": len(over),
        "unsized": unsized,
    }, _over(over, "pictures stored in more blocks than pass 9's working set took them at", "blocks")


def _clips(assets: Sequence[Asset], limits: Limits) -> tuple[JsonObject, JsonObject, list[str]]:
    """The clips against their routes' buffers, and the voices with the largest against the replay slot."""
    over: list[tuple[str, int, int]] = []
    voices = Counter[str]()
    longest = 0
    for a in assets:
        if a.kind != "clip":
            continue
        voices["clips_all"] += 1
        if a.route_bytes and a.granule_bytes > a.route_bytes:
            over.append((a.key, a.route_bytes, a.granule_bytes))
        if a.cls == "voice":
            voices["right" if a.right else "mono_or_left"] += 1
            voices["bytes"] += a.size
            voices["samples"] += 0 if a.right else a.samples
            longest = max(longest, a.granule_bytes)
    bad = _over(over, "clips larger than the buffer pass 7's clip allocator took them at", "bytes")
    if longest > limits.replay_slot_bytes:
        bad.append(
            f"budget: the largest voice's {longest} bytes do not fit the replay slot's {limits.replay_slot_bytes}"
        )
    clips: JsonObject = {"assets": voices["clips_all"], "over_route": len(over)}
    return (
        clips,
        {
            "clips": voices["mono_or_left"] + voices["right"],
            "stereo": voices["right"],
            "bytes": voices["bytes"],
            "gib": round(voices["bytes"] / (1 << 30), 2),
            "seconds": round(voices["samples"] / limits.rate, 1),
            "largest_bytes": longest,
            "replay_slot_bytes": limits.replay_slot_bytes,
        },
        bad,
    )


def tables(
    assets: Sequence[Asset], files: Sequence[tuple[str, int]], script: Script, limits: Limits
) -> tuple[JsonObject, list[str]]:
    """The budget tables and the failures of a package (see the module text); `files` holds each pack file's class
    and bytes."""
    card, bad = _card(assets, files, limits)
    pictures, bad2 = _pictures(assets)
    clips, voices, bad3 = _clips(assets, limits)
    bad += bad2 + bad3
    font = sum(_granules(a.size, limits.dma_bytes) for a in assets if a.cls == "font")
    if font > limits.atlas_bytes:
        bad.append(
            f"budget: the font pack's {font} bytes do not fit the text arena's atlas region of {limits.atlas_bytes}"
        )
    if script.pool_floor_blocks > limits.pool_blocks:
        bad.append(
            f"budget: the pool floor of {script.pool_floor_blocks} blocks is above the pool's {limits.pool_blocks}"
        )
    doc: JsonObject = {
        "format": "utsusemi-budget/2",
        "card": card,
        "pictures": pictures,
        "clips": clips,
        "voices": voices,
        "font": {"bytes": font, "atlas_bytes": limits.atlas_bytes},
        "script": {"arena_floor": script.arena_floor},
        "pool": {"blocks": limits.pool_blocks, "floor_blocks": script.pool_floor_blocks},
        "index": {"assets": len(assets)},
    }
    return doc, bad
