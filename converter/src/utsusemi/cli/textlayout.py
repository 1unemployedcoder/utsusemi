# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Passes 2 and 3 (`ir.text`, `ir.layout`) over a lowered game, run by `utsusemi lower --align`: the texts from
the alignment's documents, the pages with the pinned faces' metrics (`psp.target`), the counts the data check
reads (`text.json`, `layout.json`, cross-checked with the alignment's summary) and the layout review with the
texts (`layout-review.md`): all outside the repository."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject, JsonValue, jsonout

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..ir import model as ir
    from ..ir.layout import Directive, UnitLayout
    from ..ir.text import Texts


def kohd_classes() -> dict[str, str]:
    """A text id's file hash -> its class, for the files the fan translation covers (the profile's alignment/kohd
    tables): the file it translates, the files aligned to that one across files."""
    from ..bgi.profiles.subahibi.judgements import KOHD_CROSS_FILES, KOHD_FILE

    return {KOHD_FILE: "kohd_file"} | dict.fromkeys(KOHD_CROSS_FILES, "kohd_cross_file")


def _file_counts(texts: Texts, names: Mapping[str, str]) -> dict[str, Counter[str]]:
    """Message origins per file class: the fan-translated files by their class (`kohd_classes`), every other file
    as `aligned`."""
    out: dict[str, Counter[str]] = {}
    for t in texts.by_id.values():
        if t.kind != "msg":
            continue
        cls = names.get(t.id.split(":", 1)[0], "aligned")
        out.setdefault(cls, Counter())[t.origin] += 1
    return out


def cross_check(
    texts: Texts, names: Mapping[str, str], summary: JsonObject, kohd: bool = True
) -> tuple[JsonObject, list[str]]:
    """The text pass's message counts against the alignment summary's (EN, the KoHD file, the files aligned to it
    across files, JP fallback, unmatched). Without the KoHD patch (`kohd` False, ruling LR-348: its chapter is not
    converted) the two KoHD counts are not compared, every other one is."""
    from ..bgi.profiles.subahibi.judgements import KOHD_CROSS_FILES

    by = _file_counts(texts, names)
    kinds = jsonout.obj(summary["by_kind"])
    msg = jsonout.obj(kinds["aligned/msg"])
    aligned = by.get("aligned", Counter())
    unmatched = sum(len(r.translated) for r in texts.unmatched if r.kind == "msg")
    pairs: dict[str, tuple[int, int]] = {
        "en": (aligned["en"], jsonout.integer(msg["jp_units_1:1"]) + jsonout.integer(msg["jp_units_n:m"])),
        "jp_fallback_and_blank": (aligned["jp"] + aligned["blank"], jsonout.integer(msg["jp_only"])),
        "unmatched_en_units": (unmatched, jsonout.integer(msg["en_only"])),
    }
    if kohd:
        part = jsonout.obj(summary["kohd"])
        pairs["kohd_file"] = (by.get("kohd_file", Counter())["kohd"], _jp_units(part["counts"]))
        cross = sum(_jp_units(jsonout.obj(part[f])["counts"]) for f in KOHD_CROSS_FILES)
        pairs["kohd_cross_files"] = (by.get("kohd_cross_file", Counter())["kohd"], cross)
    doc: JsonObject = {k: {"pass": a, "alignment": b} for k, (a, b) in pairs.items()}
    if not kohd:
        doc |= dict.fromkeys(("kohd_file", "kohd_cross_files"), "absent: no KoHD patch")
    bad = [f"text: {k}: the pass has {a}, the alignment summary {b}" for k, (a, b) in pairs.items() if a != b]
    return doc, bad


def _jp_units(counts: JsonValue) -> int:
    return jsonout.integer(jsonout.obj(jsonout.obj(counts)["msg"])["jp_units"])


def run_text(game: Game, align_dir: Path | None, kohd: bool = True) -> tuple[Texts, JsonObject, list[str]]:
    """Pass 2 over the lowered game (see the module text); without an alignment folder (the Steam mode, the lowered
    copy the English release: `bgi.copyset`) every unit shows its own text (`textsrc.own_rows`); `kohd`: whether the
    KoHD patch was converted (the HD mode)."""
    from ..bgi import textsrc
    from ..ir import text as tx

    if align_dir is None:
        own = [s for lw in game.units.values() for s in textsrc.sources(lw.texts)]
        texts = tx.attach(own, textsrc.own_rows(own))
        doc: JsonObject = {
            "counts": dict(texts.counts),
            "msg_by_file_class": {k: dict(sorted(v.items())) for k, v in sorted(_file_counts(texts, {}).items())},
            "cross_check": {},
            "undecoded_units": len(texts.undecoded),
        }
        bad = [f"text: unit {u}: a character the copy's decoder could not read" for u in texts.undecoded]
        return texts, doc, bad
    files = textsrc.read_rows(
        [common.existing(align_dir / "pairs.jsonl", "alignment pairs"), align_dir / "cross-file.jsonl"]
    )
    names = kohd_classes()
    sources = [s for lw in game.units.values() for s in textsrc.sources(lw.texts)]
    rubies = [r for name, lw in sorted(game.units.items()) for r in textsrc.rubies(lw.unit, lw.folded, files.get(name))]
    texts = tx.attach(sources, textsrc.chosen_rows(files), rubies)
    if not kohd:  # the KoHD chapter's units, unreachable without the patch, show nothing (ruling LR-354)
        texts = tx.blank_files(texts, frozenset(names))
    summary = jsonout.obj(common.as_json(json.loads((align_dir / "summary.json").read_text(encoding="utf-8"))))
    checked, bad = cross_check(texts, names, summary, kohd)
    doc = {
        "counts": dict(texts.counts),
        "msg_by_file_class": {k: dict(sorted(v.items())) for k, v in sorted(_file_counts(texts, names).items())},
        "cross_check": checked,
        "undecoded_units": len(texts.undecoded),
    }
    return texts, doc, bad


def own_places(unit: ir.Unit, dirs: Sequence[Directive], texts: Texts) -> Texts:
    """The Steam mode's texts of a unit with their cursor placements (`bgi.copyset`): the lowered copy is the English
    release, whose own placement directives (`textsrc.directives` with the copy "en") the layout gives a translated
    unit only as the unit's own placement (`ir.layout`: a translation takes its own, an original line the directive's),
    so each cursor directive becomes the placement of the next message of the unit, as the alignment's rows give a
    translated unit the English release's own placement in the HD mode."""
    from ..ir import model as irm

    msgs = [(k, it.src) for k, it in enumerate(unit.body) if isinstance(it, irm.Op) and it.name == "MSG"]
    by = dict(texts.by_id)
    for d in dirs:
        if d.kind != "cursor" or d.place is None:
            continue
        nxt = next((src for k, src in msgs if k >= d.at and src is not None), None)
        tid = f"{unit.file_hash:016x}:{nxt:x}" if nxt is not None else None
        t = by.get(tid) if tid is not None else None
        if t is not None and t.place is None:
            by[t.id] = replace(t, place=d.place)
    return replace(texts, by_id=by)


def first_without_page(ul: UnitLayout) -> int | None:
    """The source offset of a laid-out unit's first `MSG` when no `PAGE` of the unit precedes it (ruling LR-53: its
    lines would not be found from its block; `ir.layout`'s module text), else None."""
    for o in ul.unit.ops():
        if o.name == "PAGE":
            return None
        if o.name == "MSG":
            return o.src if o.src is not None else -1
    return None


def path_findings(layouts: Mapping[str, UnitLayout]) -> list[str]:
    """INV-CONV-6 over every laid-out unit (`ir.pageflow.check`, ruling LR-245): each message some path through its unit
    shows wrongly (no page, past its page, below what its page shows, a page state that differs by the path or from
    the one the order of its unit's ops gives)."""
    from ..ir import pageflow

    talks = {n for n, ul in layouts.items() if any(o.name == "MSG" for o in ul.unit.ops())}
    out: list[str] = []
    for name, ul in sorted(layouts.items()):
        glyphs = {p.id: len(p.glyphs) for p in ul.pages}
        for src, what in pageflow.check(ul.unit, glyphs, talks.__contains__):
            h = common.fnv1a64(name.encode())
            out.append(
                f"layout: unit {h:016x} site {src:#x}: the message {what} on a path through its unit (INV-CONV-6)"
            )
    return out


def run_layout(game: Game, texts: Texts, fonts: Path) -> tuple[dict[str, UnitLayout], JsonObject, list[str]]:
    """Pass 3 over the lowered game with the pinned faces (see the module text)."""
    from ..bgi import lower, plates, textsrc
    from ..ir import layout as lay
    from ..ir import replay
    from ..ir import text as tx
    from ..psp import target

    facts = target.psp_target(fonts)
    if game.reach is None:
        raise common.ConverterError("the layout needs the timeline's replay (lower_game with settle)")
    entry = replay.layout_styles({n: lw.unit for n, lw in game.units.items()}, game.reach)
    out: dict[str, UnitLayout] = {}
    counts: Counter[str] = Counter()
    pending: Counter[str] = Counter()
    glyphs: dict[str, int] = {}
    most = (0, "")
    bad: list[str] = []
    counts["msg.first_without_page"] = 0
    for name in sorted(game.units):
        lw = game.units[name]
        sources = {t.src: t.text for t in lw.texts if t.kind == "msg"}
        dirs, pend = textsrc.directives(lw.folded, lw.unit, texts, sources, game.copy)
        shown = texts if game.copy == "jp" else own_places(lw.unit, dirs, texts)
        ul = lay.layout_unit(lw.unit, shown, dirs, facts, *entry[name])
        ul = replace(ul, strings=tx.save_strings(lw.unit, texts))  # the save list's strings (ruling LR-74)
        lower.check_registers(ul.unit)  # INV-SCR-6 again: the layout computes the text-flood's reveal in a register
        out[name] = ul
        if (src := first_without_page(ul)) is not None:  # ruling LR-53
            counts["msg.first_without_page"] += 1
            bad.append(
                f"layout: unit {common.fnv1a64(name.encode()):016x} site {src:#x}: its first message shows no page of "
                "its own (its text continues a caller's page), so its backlog line is not found from its block "
                "(ruling LR-53)"
            )
        counts.update(ul.counts)
        pending.update(w for _, w in [*ul.pending, *pend])
        counts.update(f"pages.{p.style}" for p in ul.pages)
        glyphs[name] = sum(len(p.glyphs) for p in ul.pages)
        for p in ul.pages:  # a page's records with its name plate's: what the window copies and draws (LR-24)
            most = max(most, (len(p.glyphs) + len(p.speaker), name))
    paths = path_findings(out)  # every message's page on every path of its unit (INV-CONV-6)
    counts["msg.path_findings"] = len(paths)
    bad += paths
    largest = max(glyphs, key=lambda n: (glyphs[n], n))
    doc: JsonObject = {
        "counts": dict(sorted(counts.items())),
        "pending": dict(sorted(pending.items())),
        "pending_total": sum(pending.values()),
        # the glyph records of the unit with the most (text.md section 3 cites it through the data-check facts)
        "largest_unit": {"file_hash": f"{common.fnv1a64(largest.encode()):016x}", "glyphs": glyphs[largest]},
        "page_ops": sum(1 for ul in out.values() for o in ul.unit.ops() if o.name == "PAGE"),
        # the largest page in records, its name plate's included (ruling LR-24: the bound text's batched draw is sized
        # for is runtime.text.params.page_glyphs_max), and the glyph colours a page's records use: one, the window
        # style's first (`psp.bytecode`), so a page's glyph pass changes colour nowhere (ruling LR-29)
        "largest_page": {"file_hash": f"{common.fnv1a64(most[1].encode()):016x}", "records": most[0]},
        "glyph_colours_per_page": 1,
    }
    try:  # the MSGs' plate bits, the original's rule on the replay's paths (ruling W3-R59)
        out, doc["plates"] = plates.decide(game, out, texts)
    except plates.PlatesError as err:
        return out, doc, [*bad, f"layout: {err}"]
    return out, doc, bad


def review(layouts: Mapping[str, UnitLayout]) -> str:
    """The layout review (with the texts: outside the repository only): per unit its pages, each row as text."""
    lines = ["# Layout review (game text: never copy into the repository)", ""]
    for name, ul in sorted(layouts.items()):
        lines.append(f"## {name} ({len(ul.pages)} pages)")
        for p in ul.pages:
            rows: dict[tuple[int, int], list[str]] = {}
            for gl in p.glyphs:
                rows.setdefault((gl.y, gl.flags), []).append(chr(gl.cp))
            body = " / ".join("".join(v) for _, v in sorted(rows.items()))
            lines.append(f"- `{p.id}` {p.style} {p.lang}: {body}")
        lines.append("")
    return "\n".join(lines) + "\n"


def write(out: Path, text_doc: JsonObject, layout_doc: JsonObject, layouts: Mapping[str, UnitLayout]) -> None:
    for name, doc in (("text.json", text_doc), ("layout.json", layout_doc)):
        with (out / name).open("w", encoding="utf-8") as f:
            common.json_dump(doc, f)
    (out / "layout-review.md").write_text(review(layouts), encoding="utf-8")
