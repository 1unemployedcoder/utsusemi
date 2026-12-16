# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""A deploy over PSPLink (docs/design/agents.md section 7, lanes LINKOPS and LOOP): the build's card tree put on the
card by the PSP itself, with no USB mode. The files go through our copier (pspkit.linkcp: large blocks, every read and
write checked, each destination read back from the card for its size and CRC-32, compared here with the build's), not
PSPLink's `cp`, which crawls in 2 KiB exchanges and ends done whatever its writes did; `cp` only fetches the titles'
records (small; a record cut short reads as none).

The card's names: FAT finds a name whatever the case of its letters, and the PSP's driver lists a lowercase 8.3 name
macOS wrote (a pack, an eight-letter title folder: USB mode's deploys) upper case, macOS having marked its case only in
the short entry's flags. Every comparison of the card's names with the build's folds case (`fold`); LR-186's
"card_bytes null" after a whole copy was the build's se00.usp looked for among the card's SE00.USP.

Only what changed is sent, and the card cannot be hashed without reading it whole, so the card keeps a record of each
deployed title (RECORD in its folder: the manifest's digests of its files, a pack's taken with its package id and
header CRC zeroed, and its packs' ids; written by every deploy, USB mode's too), which is the truth of what the card
holds: a file is left as it is when the card lists it at the build's size and the record holds the build's digest and
(a pack) its package id; a pack whose content the record holds at the build's size but under another package id (a
rebuild stamps every pack anew, the 3.6 GB of voice packs rarely change) gets only its header written in place
(`restamp`: the copier's patch of the build's header bytes, read back); anything else is copied whole. A deploy removes
a title's record before it changes the title and writes it again only once every file is checked, so a deploy cut
short leaves no record and the next one copies that title whole (as the first deploy of a title does). The checks: the
copier's status and read-back (size and CRC-32 of each copy, of each patched header) against the build, then a fresh
listing of every file of the build's titles at its build size; with `verify` off (sizes only) the copier reads
nothing back. Removed: the files the title's record lists that the build no longer has (never what the PSP writes,
`keep`) and macOS's `._*` files; only inside the build's titles."""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import linkcp, ops

RECORD = "deployed.json"


def fold(rel: str) -> str:
    """A card path as FAT compares names: whatever the case of its letters."""
    return rel.lower()


def records(entries: dict[str, str], packs: dict[str, str]) -> dict[str, dict[str, dict[str, str]]]:
    """Per title folder (PSP/GAME/<title>) the record a deploy leaves in it: its files' digests and its packs' ids."""
    out: dict[str, dict[str, dict[str, str]]] = {}
    for kind, items in (("files", entries), ("packs", packs)):
        for rel, value in items.items():
            title = "/".join(Path(rel).parts[:3])
            out.setdefault(title, {"files": {}, "packs": {}})[kind][rel] = value
    return out


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class Card:
    """The build's titles on the card, every path folded (`fold`): sizes, the card's own names and folders by a
    listing, digests and pack ids by the titles' records."""

    sizes: dict[str, int]
    names: dict[str, str]
    folders: set[str]
    files: dict[str, str]
    packs: dict[str, str]


def survey(s: ops.Session, titles: list[str], rec: Path | None = None) -> Card:
    """The card's state of `titles`; with `rec` (a host0: folder of the link root) their records read too."""
    card = Card({}, {}, set(), {}, {})
    for t in titles:
        tree = s.tree(f"ms0:/{t}/")
        if tree is None:
            continue
        card.folders |= {fold(t)} | {fold(f"{t}/{d}") for d in tree[1]}
        card.sizes.update({fold(f"{t}/{k}"): v for k, v in tree[0].items()})
        card.names.update({fold(f"{t}/{k}"): f"{t}/{k}" for k in tree[0]})
        record = next((k for k in tree[0] if fold(k) == fold(RECORD)), None)
        if rec is None or record is None:
            continue
        dest = rec / t / RECORD
        dest.parent.mkdir(parents=True, exist_ok=True)
        s.cp(f"ms0:/{t}/{record}", f"host0:/{rec.parent.name}/{rec.name}/{t}/{RECORD}", tree[0][record])
        try:
            doc = json.loads(dest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # a record cut short is none: the title is copied whole
        for kind, into in (("files", card.files), ("packs", card.packs)):
            into.update({fold(k): v for k, v in doc.get(kind, {}).items() if fold(k).startswith(fold(f"{t}/"))})
    return card


def plan(entries: dict[str, str], packs: dict[str, str], sizes: dict[str, int], card: Card) -> tuple[list[str], ...]:
    """What a deploy sends (the module text): the files it copies whole and the packs it restamps."""
    copy: list[str] = []
    restamp: list[str] = []
    for r in sorted(entries):
        k = fold(r)
        same = card.sizes.get(k) == sizes[r] and card.files.get(k) == entries[r]
        if same and card.packs.get(k) == packs.get(r):
            continue
        (restamp if same and r in packs else copy).append(r)
    return copy, restamp


def _folders(s: ops.Session, rels: list[str], folders: set[str]) -> None:
    """The folders of `rels` below their titles' made where the card has none (by any case)."""
    for r in rels:
        parts = Path(r).parts
        for i in range(3, len(parts)):
            folder = "/".join(parts[:i])
            if fold(folder) not in folders:
                s.mkdir(f"ms0:/{folder}")
                folders.add(fold(folder))


def _removals(entries: dict[str, str], card: Card, keep: Callable[[str], bool]) -> list[str]:
    """What a deploy removes: the files the titles' records list that the build no longer has (never what the PSP
    writes) and macOS's `._*` files, where the card holds them (by the card's names)."""
    have = {fold(r) for r in entries}
    dropped = [k for k in sorted(set(card.files) - have) if not keep(card.names.get(k, k))]
    junk = [k for k in sorted(card.sizes) if Path(k).name.startswith("._")]
    return [card.names[k] for k in dropped + junk if k in card.names]


def _remove(s: ops.Session, rels: list[str]) -> list[str]:
    removed = []
    for r in rels:
        if not s.rm(f"ms0:/{r}"):
            continue
        removed.append(r)
        parts = Path(r).parts
        for i in range(len(parts) - 1, 3, -1):  # the folders the removal emptied, below the title's
            if not s.rmdir("ms0:/" + "/".join(parts[:i])):
                break
    return removed


def _checked(
    rels: list[str], done: list[linkcp.Done | None], expect: dict[str, tuple[str, int, int]], verify: bool
) -> tuple[list[dict[str, Any]], list[str]]:
    """The copier's items against the build: those it did not finish (with its status), and those whose read-back
    differs from the build's CRC-32, bytes or size (`expect`: per file the CRC, the bytes the item writes, the size)."""
    failed, differ = [], []
    for r, d in zip(rels, done, strict=True):
        crc, nbytes, size = expect[r]
        if d is None or d.status != "ok":
            failed.append({"file": r, "status": d.status if d else "no result"})
        elif d.nbytes != nbytes or (verify and (d.crc != crc or d.size != size)):
            differ.append(r)
    return failed, differ


@dataclass(frozen=True)
class Build:
    """The card tree to deploy: its folder, the manifest's digests and pack ids, what is never removed, and a pack
    header's bytes (the part a restamp writes)."""

    folder: Path
    entries: dict[str, str]
    packs: dict[str, str]
    keep: Callable[[str], bool]
    head: int


def deploy(
    port: int, root: Path, build: Build, copier: Path, verify: bool = True, dry: bool = False, full: bool = False
) -> dict[str, Any]:
    """`build` put on the card over PSPLink (the module text), the link root `root` serving it as host0: and the
    copier's PRX `copier`; `dry`: only what it would send and remove, the card left as it is; `full`: the titles'
    records not read (every file sent whole, as a title's first deploy does): after files reached the card another way
    than a deploy (a copy in USB mode by hand), whose records no longer tell what the card holds."""
    entries, packs = build.entries, build.packs
    sizes = {r: (build.folder / r).stat().st_size for r in entries}
    titles = sorted(records(entries, packs))
    start = time.monotonic()
    work = root / f"{time.strftime('%Y%m%d-%H%M%S')}-deploy"
    work.mkdir()
    (work / "tree").symlink_to(build.folder.resolve(), target_is_directory=True)
    host = f"host0:/{work.name}"
    try:
        with ops.Session(port) as s:
            if s.ls(ops.GAME) is None:
                raise ops.OpsError(f"{ops.GAME} is no folder on the card")
            card = survey(s, titles, None if full else work / "record")
            copy, restamp = plan(entries, packs, sizes, card)
            gone = _removals(entries, card, build.keep)
            if dry:
                return {"mode": "psplink", "dry_run": True, "files": len(entries), "copy": copy} | {
                    "copy_bytes": sum(sizes[r] for r in copy),
                    "restamp": restamp,
                    "remove": gone,
                }
            for t in titles:  # a deploy cut short from here on leaves the title without a record
                if fold(f"{t}/{RECORD}") in card.names:
                    s.rm(f"ms0:/{card.names[fold(f'{t}/{RECORD}')]}")
            _folders(s, copy, card.folders)
            items = [linkcp.Item("copy", f"{host}/tree/{r}", f"ms0:/{r}") for r in copy]
            expect = {r: (linkcp.crc32(build.folder / r), sizes[r], sizes[r]) for r in copy}
            for r in restamp:  # the build's header bytes, written over the card's
                head = work / "head" / r
                head.parent.mkdir(parents=True, exist_ok=True)
                with (build.folder / r).open("rb") as f:  # its header alone: a voice pack is gigabytes
                    head.write_bytes(f.read(build.head))
                items.append(linkcp.Item("patch", f"{host}/head/{r}", f"ms0:/{r}"))
                expect[r] = (linkcp.crc32(head), build.head, sizes[r])
            done = linkcp.run(s, port, work, items, verify, copier) if items else []
            failed, differ = _checked(copy + restamp, done, expect, verify)
            removed = _remove(s, gone)
            after = survey(s, titles).sizes
            short = [
                {"file": r, "card_bytes": after.get(fold(r)), "build_bytes": sizes[r]}
                for r in sorted(entries)
                if after.get(fold(r)) != sizes[r]
            ]
            recorded = not (short or failed or differ) and _record(s, port, work, entries, packs, copier)
    finally:
        (work / "tree").unlink()
        shutil.rmtree(work, ignore_errors=True)
    copies = [d for r, d in zip(copy + restamp, done, strict=True) if d is not None and r in copy]
    return {
        "mode": "psplink",
        "files": len(entries),
        "copied": copy,
        "restamped": restamp,
        "removed": removed,
        "failed": failed,
        "short": short,
        "differ": differ,
        "recorded": recorded,
        "verified": "crc32" if verify else "size",
        "verify": ops.rate(sum(d.nbytes for d in copies), sum(d.verify_us for d in copies) / 1e6) if verify else None,
        "seconds_total": round(time.monotonic() - start, 3),
    } | ops.rate(sum(d.nbytes for d in copies), sum(d.copy_us for d in copies) / 1e6)  # the copier's own clock


def _record(s: ops.Session, port: int, work: Path, entries: dict[str, str], packs: dict[str, str], prx: Path) -> bool:
    """Each title's record written to the card by the copier and read back; whether every one is whole."""
    items, expect = [], {}
    for t, doc in records(entries, packs).items():
        new = work / "new" / t / RECORD
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        items.append(linkcp.Item("copy", f"host0:/{work.name}/new/{t}/{RECORD}", f"ms0:/{t}/{RECORD}"))
        expect[t] = (linkcp.crc32(new), new.stat().st_size, new.stat().st_size)
    done = linkcp.run(s, port, work, items, True, prx)  # the files job's job and result files replaced
    failed, differ = _checked(list(expect), done, expect, True)
    return not failed and not differ
