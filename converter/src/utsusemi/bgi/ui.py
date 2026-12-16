# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The UI-visible strings and pictures the port must render (part of `utsusemi align`).

The scenario's own texts are aligned by utsusemi.bgi.align; what the player sees beyond the message
window is listed here, per item with what the port will need:

- the options of every picture-button choice (0x168): the JP picture and the EN copy's picture of
  the same name (identical, its own version, or missing), the EN label (kept by the game for the
  backlog), and for the fan translation of `fd29ee12a979cb69` its labels and the option strings its readme
  gives (the chapter's choice is pictures only; the readme is read at convert time);
- the scene names (0x118) and save comments (0x11c) a save slot shows;
- the lines kept only for the backlog (0x143), which the game shows as pictures;
- every picture of the JP copy against the EN copy's picture of the same name in the same lookup
  group (decoded pixel hashes), by category and, for the system UI, by name prefix; the pictures that differ or
  are missing are listed by their source asset keys.

The document names a file by the hash of its name and a picture by the hash of its source asset key, a name
prefix by its hash too (utsusemi.common.name_hash and key_hash; ruling LR-77: names are game data). Every picture
is named by its source asset key (utsusemi.bgi.assets, ADR-0090): the entry the engine
loads for the name in its lookup group, with the hash of its decoded pixels; shadowed copies are never
indexed, and `check_keys` fails a key hash of ui.json the copies do not hold as loaded entries (INV-DATA-7).

`build` returns a content-free document (offsets, hashes, counts, enum values) for the game
profile (profile/ui.json) and `render_markdown` its reading with the texts (outside the repository).
"""

from __future__ import annotations

import os
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from ..common import JsonObject, JsonValue, as_json_object, key_hash, name_hash
from . import assets, picture
from .align import Result
from .arc import Archive, Entry, sniff
from .inventory import classify_picture
from .layers import unwrap
from .profile import ProfileKey
from .profile_schema import IDENT
from .profiles.subahibi.archives import PATTERNS

# the lookup group of the pictures a scenario command shows (the choice buttons among them)
PICTURE_GROUP = next(p for p, what in PATTERNS.items() if what == "picture")


class UiError(assets.AssetError):
    """A key of ui.json that the copies do not hold as a loaded entry (INV-DATA-7)."""


@dataclass(frozen=True)
class Picture:
    """A loaded picture of a copy: its entry, category, depth, decoded-pixel hash and source key."""

    entry: assets.Located
    category: str
    bpp: int
    sha256: str
    key: str


@dataclass(frozen=True)
class Pictures:
    """Every loaded picture of a copy by (lookup group, name in lower case), and the key table."""

    by_name: Mapping[tuple[str, str], Picture]
    catalog: assets.Catalog
    keys: assets.KeyTable

    def get(self, name: str | None, group: str = PICTURE_GROUP) -> Picture | None:
        return self.by_name.get((group, name.lower())) if name else None


NEEDS = {
    "en_picture": "the EN copy has its own picture: use it (at 3/8)",
    "render_en_text": "only the JP picture exists: draw the EN text on the button",
    "jp_picture": "the picture is the same in both copies",
    "render_text": "the port draws the EN text itself (save dialog / backlog)",
    "jp_text": "no EN text: the JP original is shown",
}


def _decoded_hash(job: tuple[Archive, Entry]) -> tuple[int, str] | None:
    a, e = job
    data, _, _ = unwrap(a.read(e))
    if not (data.startswith(picture.CBG_MAGIC) or picture.raw_header(data) is not None):
        return None
    raw = picture.decode_raw_bytes(data)  # header (size, depth) + pixels: the picture as shown
    hdr = picture.raw_header(raw)
    if hdr is None:
        raise picture.PictureError(f"{a.path.name}#{e.index}: decoded picture has an inconsistent size")
    return hdr[2], assets.digest(raw)


def picture_index(game: Path, key: ProfileKey, workers: int | None = None) -> Pictures:
    """Every loaded picture of a copy (entries starting as CompressedBG or DSC-packed; a DSC payload
    counts when it is a picture) with the hash of its decoded pixels - the pixels, not the stored bytes:
    the copies encode the same picture with other keys - and its source key (a non-ASCII name labelled by
    its hash under the profile's `key`). A shadowed copy (the same name earlier in its lookup group) is not
    indexed: the engine never loads it."""
    archives = [
        Archive(p)
        for p in sorted(Path(game).iterdir())
        if p.suffix.lower() == ".arc" and sniff(p) in ("ARC20", "PackFile")
    ]
    catalog = assets.Catalog.build(assets.listing(a) for a in archives)
    at = {(e.archive, e.index): e for e in catalog.entries}
    jobs = [
        (a, e)
        for a in archives
        for e in a.entries
        if catalog.is_loaded(at[(a.path.name, e.index)])
        and ((h := a.head(e, 32)).startswith(picture.CBG_MAGIC) or h.startswith(b"DSC FORMAT 1.00"))
    ]
    with ThreadPoolExecutor(workers or max(4, os.cpu_count() or 8)) as ex:
        results = list(ex.map(_decoded_hash, jobs, chunksize=8))
    out: dict[tuple[str, str], Picture] = {}
    for (a, e), r in zip(jobs, results, strict=True):
        if r is None:
            continue
        loc = at[(a.path.name, e.index)]
        cat, _ = classify_picture(e.name, a.path.name, r[0])
        out[(loc.group, e.name.lower())] = Picture(
            loc, cat, r[0], r[1], assets.source_key(loc, r[1], key.text_hash(e.name))
        )
    for a in archives:
        a.close()
    return Pictures(out, catalog, assets.KeyTable.build(catalog, {p.entry: p.key for p in out.values()}))


def differing(jp: Pictures, en: Pictures) -> list[tuple[assets.Located, assets.Located, str]]:
    """(JP entry, EN entry, category) of every picture both copies load under one name in one lookup group
    with other decoded pixels, in name order (what utsusemi.bgi.picture_sources classifies)."""
    return [
        (j.entry, e.entry, j.category)
        for gn, j in sorted(jp.by_name.items())
        if (e := en.by_name.get(gn)) is not None and e.sha256 != j.sha256
    ]


def check_keys(doc: JsonObject, jp: Pictures, en: Pictures) -> list[str]:
    """The key hashes a ui.json document names that the copies do not hold as loaded entries: a key of a
    shadowed entry, of content the copy does not hold, or of no entry (INV-DATA-7)."""
    bad = []
    held = {"jp": {key_hash(p.key) for p in jp.by_name.values()}, "en": {key_hash(p.key) for p in en.by_name.values()}}
    items = [x for field in ("choices", "kohd_choice", "pictures_not_identical") for x in _objs(doc.get(field))]
    refs = [(side, item.get(f"{side}_key")) for item in items for side in ("jp", "en")]
    only = doc.get("en_only_pictures")
    refs += [("en", k) for k in (only if isinstance(only, list) else [])]
    for side, key in refs:
        if key is None:
            continue
        if not isinstance(key, str):
            bad.append(f"ui.json: {side} key {key!r} is not a string")
        elif key not in held[side]:
            bad.append(f"ui.json: {side} key hash {key} names no entry the copy loads")
    return bad


def safe_name(name: str, key: ProfileKey) -> str:
    """A picture name as the profile may keep it: the copy's own ASCII name, else `x-` and its keyed hash
    (a few names in the JP copy are Japanese words)."""
    return name if IDENT.match(name) else "x-" + key.text_hash(name)


def _status(j: Picture | None, e: Picture | None) -> str:
    if j is None:
        return "jp_missing"
    if e is None:
        return "en_missing"
    return "identical" if j.sha256 == e.sha256 else "en_own"


def _key(p: Picture | None) -> str | None:
    return key_hash(p.key) if p else None


def _prefix(name: str) -> str:
    return re.sub(r"\d+$", "", name.lower()) or name.lower()


def build(res: Result, jp_pics: Pictures, en_pics: Pictures) -> JsonObject:
    """The content-free UI list (ui.json of the profile) from the alignment and both copies' pictures."""
    text_hash = res.key.text_hash
    choices: list[dict[str, object]] = []
    for p in res.pairs:
        if p.kind != "choice" or p.copy != "en":
            continue
        u = p.jp[0]
        e = p.en[0] if p.en else None
        jpic, epic = jp_pics.get(u.picture), en_pics.get(u.picture)
        st = _status(jpic, epic)
        if e and e.picture != u.picture:
            st = "en_picture_named_otherwise"
            epic = en_pics.get(e.picture)
        need = "en_picture" if st == "en_own" else ("render_en_text" if e and e.text else "jp_text")
        choices.append(
            {
                "file": name_hash(p.file),
                "off": u.off,
                "opt": u.opt,
                "jp_key": _key(jpic),
                "en_key": _key(epic),
                "jp_label": text_hash(u.text or ""),
                "en_label": text_hash(e.text) if e and e.text else None,
                "en_picture": st,
                "needs": need,
            }
        )
    kohd_items: list[dict[str, object]] = []
    if res.kohd is not None:
        readme = res.readme_option_hashes
        for p in res.pairs:
            if p.kind != "choice" or p.copy != "kohd":
                continue
            u = p.jp[0]
            k = p.en[0] if p.en else None
            lab = text_hash(k.text) if k and k.text else None
            jpic, epic = jp_pics.get(u.picture), en_pics.get(u.picture)
            opt = readme[u.opt] if u.opt is not None and u.opt < len(readme) else None
            kohd_items.append(
                {
                    "file": name_hash(p.file),
                    "off": u.off,
                    "opt": u.opt,
                    "jp_key": _key(jpic),
                    "en_key": _key(epic),
                    "jp_label": text_hash(u.text or ""),
                    "kohd_label": lab,
                    "readme_option": opt,
                    "readme_equals_label": bool(lab and opt == lab),
                    "en_picture": _status(jpic, epic),
                    "needs": "render_en_text",
                }
            )
    # save-slot strings and backlog-only lines: their EN text from the alignment
    strings: dict[str, Counter[str]] = defaultdict(Counter)
    for p in res.pairs:
        if p.copy != "en" or p.kind not in ("scene_name", "save_comment", "backlog") or not p.jp:
            continue
        has = bool(p.en) and any((x.text or "").strip() for x in p.en)
        blank = not any((x.text or "").strip() for x in p.jp)
        c = strings[p.kind]
        c["jp"] += 1
        c["jp_blank"] += blank
        c["en_text"] += has
        c["needs:" + ("render_text" if has else ("none" if blank else "jp_text"))] += 1
    # every picture of the JP copy against the EN copy's
    by_cat: dict[str, Counter[str]] = defaultdict(Counter)
    by_prefix: dict[str, Counter[str]] = defaultdict(Counter)
    listed = []
    for gn, jpic in sorted(jp_pics.by_name.items()):
        epic = en_pics.by_name.get(gn)
        st = _status(jpic, epic)
        by_cat[jpic.category][st] += 1
        if jpic.category == "ui":
            by_prefix[name_hash(_prefix(gn[1]))][st] += 1
        if st != "identical":
            listed.append({"jp_key": _key(jpic), "en_key": _key(epic), "category": jpic.category, "en": st})
    en_only = sorted(key_hash(p.key) for gn, p in en_pics.by_name.items() if gn not in jp_pics.by_name)
    for gn, epic in en_pics.by_name.items():
        if gn not in jp_pics.by_name:
            by_cat[epic.category]["en_only"] += 1
    return as_json_object(
        {
            "format": "utsusemi-ui/2",
            "needs": sorted(NEEDS),
            "choices": choices,
            "choice_totals": dict(sorted(Counter(f"{c['en_picture']}/{c['needs']}" for c in choices).items())),
            "kohd_choice": kohd_items,
            "save_and_backlog_strings": {k: dict(sorted(v.items())) for k, v in sorted(strings.items())},
            "pictures_by_category": {k: dict(sorted(v.items())) for k, v in sorted(by_cat.items())},
            "ui_pictures_by_prefix": {k: dict(sorted(v.items())) for k, v in sorted(by_prefix.items())},
            "pictures_not_identical": listed,
            "en_only_pictures": en_only,
        }
    )


def _obj(v: JsonValue) -> JsonObject:
    if not isinstance(v, dict):
        raise UiError(f"the UI list holds {type(v).__name__} where an object belongs")
    return v


def _objs(v: JsonValue) -> list[JsonObject]:
    return [_obj(x) for x in v] if isinstance(v, list) else []


def render_markdown(doc: JsonObject, res: Result) -> str:
    """The UI list with the labels (outside the repository)."""
    texts: dict[str, str] = {}
    for p in res.pairs:
        if p.kind == "choice":
            for u in (*p.jp, *p.en):
                if u.text:
                    texts[res.key.text_hash(u.text)] = u.text
    md = [
        "# UI-visible strings and pictures",
        "",
        "Generated by `utsusemi align` from the copies (do not edit); the content-free list is profile/ui.json.",
        "",
        "## What the port needs",
        "",
    ]
    md += [f"- `{k}`: {v}" for k, v in sorted(NEEDS.items())]
    md += [
        "",
        "## Choices (0x168)",
        "",
        f"Totals (EN picture / needs): {doc['choice_totals']}",
        "",
        "| file | offset | option | JP picture | EN picture | needs | JP label | EN label |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in _objs(doc["choices"]):
        md.append(
            f"| {c['file']} | 0x{c['off']:x} | {c['opt']} | {c['jp_key']} | {c['en_picture']} | {c['needs']} | "
            f"{texts.get(str(c['jp_label']), '')} | {texts.get(str(c['en_label']), '') if c['en_label'] else ''} |"
        )
    if doc["kohd_choice"]:
        md += [
            "",
            "## KoHD choice (the fan translation; options from the patch readme at convert time)",
            "",
            "| offset | option | JP picture | EN copy picture | KoHD label | readme option equals the label |",
            "|---|---|---|---|---|---|",
        ]
        for c in _objs(doc["kohd_choice"]):
            md.append(
                f"| 0x{c['off']:x} | {c['opt']} | {c['jp_key']} | {c['en_picture']} | "
                f"{texts.get(str(c['kohd_label']), '') if c['kohd_label'] else ''} | {c['readme_equals_label']} |"
            )
    md += ["", "## Save-slot strings and backlog-only lines", ""]
    md += [f"- {k}: {v}" for k, v in _obj(doc["save_and_backlog_strings"]).items()]
    md += [
        "",
        "## Pictures: JP copy against the EN copy (same name)",
        "",
        "| category | identical | EN own version | EN missing | EN only |",
        "|---|---|---|---|---|",
    ]
    for k, vv in _obj(doc["pictures_by_category"]).items():
        v = _obj(vv)
        md.append(
            f"| {k} | {v.get('identical', 0)} | {v.get('en_own', 0)} | {v.get('en_missing', 0)} "
            f"| {v.get('en_only', 0)} |"
        )
    md += [
        "",
        "### System UI by name prefix (hashed)",
        "",
        "| prefix | identical | EN own version | EN missing |",
        "|---|---|---|---|",
    ]
    for k, vv in _obj(doc["ui_pictures_by_prefix"]).items():
        v = _obj(vv)
        md.append(f"| {k} | {v.get('identical', 0)} | {v.get('en_own', 0)} | {v.get('en_missing', 0)} |")
    return "\n".join(md) + "\n"
