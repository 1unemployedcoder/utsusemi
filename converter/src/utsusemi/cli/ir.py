# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""`lower`: pass 1 of the converter over a copy (utsusemi.bgi.lower, settled by the timeline's whole-game replay),
written outside the repository: one IR dump per unit (the unit, its texts, folded commands, derived tracks,
pending operands and the sites that waited for the replay), `lower.json` with the counts the data check reads
(ops, use_min, D3, operand keys) and `shown.json`, the pictures the IR shows (`utsusemi align --shown` scans them for
the profile's framing hints). With `--align`, passes 2 and 3 follow in the same run (`cli.textlayout`: the
texts, the pages with the pinned faces, `text.json`, `layout.json`, `layout-review.md`), and with `--traces` passes
4-7 (`cli.timeline`: `timeline.json`, `shots.json`, `scale.json`, `route.json`): one command, so each pass sees the
passes it runs on."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import tomllib
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..bgi.profiles.subahibi.judgements import KOHD_CROSS_FILES, KOHD_FILE
from ..common import JsonObject, JsonValue, jsonout
from .report import Report, UsageError, add_json, path_text

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..bgi.resolve import Resolver
    from ..ir.plan import Plan
    from ..ir.target import Face, TargetFacts
    from ..ir.xfade import Loader
    from .report import Sub

BYTECODE = common.REPO_ROOT / "spec" / "bytecode.toml"
FONTS = common.REPO_ROOT / ".tools" / "fonts"
# ops a later pass produces, not the lowering (decision D7: their use_min is checked when their producer lands)
LATER = {"PAGE": "ir.layout", "CAMERA": "framing", "PRELOAD": "preload", "PRELOAD_FOR": "convert", "OBJ_MASK": "masks"}


def _unit_doc(name: str, game: Game) -> JsonObject:
    from ..ir import model as ir

    lw = game.units[name]
    return {
        "unit": ir.to_json(lw.unit),
        "texts": [{"id": t.id, "src": t.src, "kind": t.kind, "text": t.text, "speaker": t.speaker} for t in lw.texts],
        "folded": [{"src": f.src, "token": f"0x{f.token:03x}", "args": list(f.args), "at": f.at} for f in lw.folded],
        "tracks": {
            k: {
                "props": t.props,
                "style": t.style,
                "loop": t.loop,
                "keyframes": [[x.time_ms, x.x, x.y, x.scale, x.opacity, x.angle, x.curve] for x in t.keyframes],
            }
            for k, t in sorted(lw.tracks.items())
        },
        "pending": [{"src": p.src, "op": p.op, "what": p.what} for p in lw.pending],
        "awaiting": [{"src": p.src, "op": p.op, "what": p.what} for p in lw.awaiting],
    }


def summarise(game: Game) -> JsonObject:
    """The counts of a lowered game (lower.json)."""
    from ..gen import ops as g
    from ..ir import model as ir

    ops: Counter[str] = Counter()
    keys: Counter[str] = Counter()
    pending: Counter[str] = Counter()
    awaiting: Counter[str] = Counter()
    tweens: Counter[str] = Counter()
    tracks: dict[str, int] = {}
    for lw in game.units.values():
        for o in lw.unit.ops():
            ops[o.name] += 1
            for s in o.symbols():
                if isinstance(s, ir.AssetRef):
                    keys["source" if s.identity.startswith("src:") else s.identity.split(":", 1)[0]] += 1
        pending.update(p.what for p in lw.pending)
        awaiting.update(p.what for p in lw.awaiting)
        tweens.update(lw.tweens)
        tracks.update({k: len(t.keyframes) for k, t in lw.tracks.items()})
    from ..bgi.lower import PENDING, load_coverage

    use_min = {o["name"]: int(o["use_min"]) for o in tomllib.loads(BYTECODE.read_text(encoding="utf-8"))["op"]}
    produced = {o for c in load_coverage().values() for o in c.ops} - set(LATER)
    below = sorted(n for n in produced if ops[n] < use_min[n])
    longest = max(tracks.values(), default=0)
    return {
        "units": len(game.units),
        "skipped": [str(x) for x in game.skipped] or None,
        "anomalies": [
            {"file_hash": f"{common.fnv1a64(f.encode()):016x}", "offset": o, "explanation": w}
            for f, o, w in game.anomalies
        ],
        "ops": dict(sorted(ops.items())),
        "ops_total": sum(ops.values()),
        "use_min_below": list[JsonValue](below),
        "later_passes": dict(LATER),
        "operand_keys": dict(sorted(keys.items())),
        "tweens": dict(sorted(tweens.items())),
        "tracks": len(tracks),
        "longest_track": longest,
        "keyframes_limit": g.LIMITS["keyframes"],
        "track_bytes": sum(8 + 24 * n for n in tracks.values()),
        "pending": dict(sorted(pending.items())),
        "pending_total": sum(pending.values()),
        "pending_waits_for": dict(sorted(_waits(pending, PENDING).items())),
        "awaiting_timeline": dict(sorted(awaiting.items())),
        "awaiting_total": sum(awaiting.values()),
        "seen": _seen_counts(game),
    }


def _seen_counts(game: Game) -> JsonObject:
    """The seen state's units (ruling W3-R31): the lowered files' commands and command-less statements, one seen
    flag each, their sum and the bytes of a bitset of them."""
    commands = sum(len(f.commands) for f in game.flows.values())
    statements = sum(sum(f.commandless) for f in game.flows.values())
    return {
        "commands": commands,
        "commandless_statements": statements,
        "bits": commands + statements,
        "bytes": -(-(commands + statements) // 8),
        "reads": sum(len(lw.seen) for lw in game.units.values()),  # with the specialiser's copies
    }


def _waits(pending: Counter[str], table: dict[str, tuple[str, str]]) -> Counter[str]:
    """Pending sites per what they wait for (a note or a main-loop ruling)."""
    out: Counter[str] = Counter()
    for k, n in pending.items():
        out[table[k][1]] += n
    return out


# the KoHD chapter (the owner's decision of 2026-12-17: the KoHD patch is a box): the scene file the patch translates
# and the files aligned to it across files, which only the patch gives English
KOHD_CHAPTER = frozenset({KOHD_FILE, *KOHD_CROSS_FILES})


def without_kohd(game: Game) -> Game:
    """The game as converted without the KoHD patch (ruling LR-348): its chapter has no entry - the title's extra
    button is gone (`Game.extra`, the plan's extra entry and flag) - while its units stay in the IR, so every other
    check runs as with the patch; no session of the player reaches them."""
    return dataclasses.replace(game, extra="")


def lowered(game_dir: Path, census_dir: Path, entries: Path) -> tuple[Game, Resolver]:
    """Pass 1 over a copy (`bgi.lower`, settled by the timeline's whole-game replay) and the copy's resolver: the
    census's dispatch table, the scenario files and their revisions, the inventory's entries."""
    from ..bgi import census, copyset, lower, resolve
    from ..bgi.profiles.subahibi import interface as pi
    from ..bgi.profiles.subahibi import steam

    census_json = common.existing(census_dir / "census.json", "census")
    doc = jsonout.obj(common.as_json(json.loads(census_json.read_text(encoding="utf-8"))))
    table = {
        int(k, 16): (jsonout.integer(jsonout.obj(v)["args"]), jsonout.integer(jsonout.obj(v)["result"]))
        for k, v in jsonout.obj(doc["dispatch_table"]).items()
    }
    files = [(name, payload) for _, name, payload in census.scenario_entries(game_dir)]
    revisions = {n.lower(): hashlib.sha256(p).hexdigest()[:16] for n, p in files}
    copy = copyset.identify(game_dir)
    resolver = resolve.read_inventory(entries, pi.SPEAKERS, steam.MOVIE_ALIASES if copy == "en" else {})
    game = lower.lower_game(files, lower.signatures(table), resolver, revisions)
    return dataclasses.replace(game, copy=copy), resolver


def cmd_lower(a: argparse.Namespace) -> Report:
    from ..bgi import hints, resolve
    from ..bgi.profiles.subahibi import interface as pi

    game_dir = common.existing(a.game, "game copy", folder=True)
    entries = common.existing(a.inventory, "inventory entries")
    out = common.outside_repo(a.out)
    game, resolver = lowered(game_dir, Path(a.census_dir), entries)
    (out / "units").mkdir(parents=True, exist_ok=True)
    for name in sorted(game.units):
        with (out / "units" / f"{name}.json").open("w", encoding="utf-8") as f:
            common.json_dump(_unit_doc(name, game), f)
    s = summarise(game)
    with (out / "lower.json").open("w", encoding="utf-8") as f:
        common.json_dump(s, f)
    # the pictures the IR shows, whose framing hints `utsusemi align --shown` writes into the profile (hints.json)
    hints.write_shown(out / "shown.json", hints.shown({n: lw.unit for n, lw in game.units.items()}, resolver))
    below = jsonout.items(s["use_min_below"])
    over = jsonout.integer(s["longest_track"]) > jsonout.integer(s["keyframes_limit"])
    unsettled = game.unsettled()
    ok = not below and not over and not unsettled
    passes: JsonObject = {}
    bad: list[str] = []
    if a.traces is not None and a.en_inventory is None:
        raise UsageError("lower: --traces needs --en-inventory (the placement check compares the EN pictures' sizes)")
    if a.traces is not None and a.channels is None:
        raise UsageError("lower: --traces needs --channels (pass 7 stores a sound mono where its channels are equal)")
    if a.traces is not None and a.en_game is None:
        raise UsageError(
            "lower: --traces needs --en-game (pass 8 compares the pictures the port shows, some the EN copy's)"
        )
    if game.copy == "en" and (a.align or a.traces or a.en_game or a.en_inventory):
        raise UsageError("lower: the EN copy alone is the Steam mode: no --align, --traces, --en-game, --en-inventory")
    if game.copy == "en":  # the Steam mode: passes 2 and 3 on the copy's own text (`cli.textlayout.run_text`)
        passes, bad = _passes_2_4(game, (None, Path(a.fonts), game_dir), out, (resolver, None), None)
    elif a.align is not None:
        en = (
            resolve.read_inventory(common.existing(a.en_inventory, "EN inventory entries"), pi.SPEAKERS)
            if a.traces
            else None
        )
        traces = None
        if a.traces is not None:
            copies = (game_dir, common.existing(a.en_game, "EN copy", folder=True))
            traces = (a.traces, Path(a.channels), _pictures(copies, (entries, Path(a.en_inventory))))
        measured = common.existing(a.measured, "measured times") if a.measured else None
        passes, bad = _passes_2_4(
            game, (Path(a.align), Path(a.fonts), game_dir), out, (resolver, en), traces, measured=measured
        )
    lines = [
        f"lower: {s['units']} units, {s['ops_total']} ops, {s['tracks']} tracks (longest {s['longest_track']} "
        f"keyframes, limit {s['keyframes_limit']}), pending {s['pending_total']}, left after the timeline's "
        f"replay {s['awaiting_total']} -> {out}"
    ]
    if below:
        lines.append(f"lower: ops below their use_min: {below}")
    if over:
        lines.append("lower: a track longer than limits.keyframes")
    lines += [
        f"lower: unit {common.fnv1a64(n.encode()):016x} site {p.src:#x}: {p.what} on the timeline replay's paths "
        "(the conversion fails, ruling W3-R2)"
        for n, p in unsettled
    ]
    result: JsonValue = {
        k: s[k]
        for k in ("units", "ops_total", "use_min_below", "tracks", "longest_track", "pending", "awaiting_timeline")
    }
    assert isinstance(result, dict)
    result["out"] = path_text(out)
    result.update(passes)
    lines += bad
    return Report(ok and not bad, result, tuple(lines))


def _pictures(copies: tuple[Path, Path], inventories: tuple[Path, Path], steam: bool = False) -> Loader:
    """The decoded pictures the port shows by source key (the copy the profile's hints table names: `cli.review`'s
    library), for pass 8's cross-fade classes; `steam`: the Steam mode's (the EN copy in both places, its own hints
    table beside the HD mode's)."""
    from ..bgi import profile
    from .review import Library, _sources

    return Library(copies, inventories, _sources(profile.PROFILE_DIR, steam))


def _passes_2_4(
    game: Game,
    paths: tuple[Path | None, Path, Path],
    out: Path,
    resolvers: tuple[Resolver, Resolver | None],
    traces: tuple[str, Path, Loader] | None,
    measured: Path | None = None,
) -> tuple[JsonObject, list[str]]:
    """Passes 2 and 3 (`--align`): the texts and the pages, their counts and checks (cli.textlayout); with
    `--traces` (the traces' folder, the channel measurements and the pictures the port shows), passes 4-8
    (cli.timeline) with the placement check against the EN copy's pictures (cli.placement); `paths`: the alignment
    folder, the fonts' folder, the JP copy's folder; `measured` a hardware run's GE times by site (pass 10)."""
    from . import textlayout, timeline

    resolver, en = resolvers
    align, fonts, copy = paths

    given = common.existing(align, "alignment folder", folder=True) if align is not None else None
    texts, text_doc, bad = textlayout.run_text(game, given)
    layouts, layout_doc, bad2 = textlayout.run_layout(game, texts, fonts)
    use_min = {o["name"]: int(o["use_min"]) for o in tomllib.loads(BYTECODE.read_text(encoding="utf-8"))["op"]}
    pages = jsonout.integer(layout_doc["page_ops"])
    if pages < use_min["PAGE"]:
        bad2.append(f"layout: PAGE used {pages} times, below its use_min")
    textlayout.write(out, text_doc, layout_doc, layouts)
    docs: JsonObject = {"text": text_doc, "layout": layout_doc}
    if traces is not None:
        from ..psp import target

        assert en is not None
        faces = target.verified_fonts(fonts)
        facts = target.PspTarget(faces)
        tdoc, bad3, plan = timeline.run(
            game,
            layouts,
            (resolver, en),
            common.existing(traces[0], "traces folder", folder=True),
            out,
            copy,
            facts,
            (traces[1], traces[2], measured),
        )
        tdoc["text_list"], bad4 = _text_list(plan, faces, facts)
        bad3 += bad4
        timeline.write(out, tdoc)
        docs["timeline"] = tdoc
        bad2 += bad3
    return docs, bad + bad2


def _text_list(plan: Plan, faces: dict[Face, Path], facts: TargetFacts) -> tuple[JsonObject, list[str]]:
    """The package's text side as the back end builds it (`psp.package.text`): the interface texts laid out (the
    characters' names), the atlas of every glyph, every page's display-list bytes, every unit's costliest frames
    with their text against one display list (`psp.package.frames`, rulings LR-29, LR-39, LR-54) and the save list's
    strings (`psp.package.strings`, ruling LR-74); its facts and failures."""
    from ..psp import framelist, listbytes, package, savestrings, textlist

    units = package.script(plan).units
    _, texts, pages = package.text(
        faces, facts, units, plan.names, textlist.fading(plan.speeds), package.save_lines(plan)
    )
    listed = package.frames(plan, units, pages)
    strings = package.strings(plan)
    doc: JsonObject = {
        "page_bytes_most": pages.most,
        "frame_list_bytes_most": listed.most,
        "frame_list_spans_most": listed.spans,
        "frame_list_bytes": listbytes.LIST,
        "frames_over_list": len(listed.over),
        "units_priced": len(plan.frames),
        "glyphs_fading_most": pages.fading,
        "interface_text_block_bytes": len(texts),
        "save_strings": len(savestrings.read(strings)),
        "save_strings_bytes": len(strings),
        "characters_named": sum(1 for n in plan.names if n),
        "characters": len(plan.names),
    }
    return doc, framelist.failures(listed)


def add_lower(sub: Sub) -> None:
    s = sub.add_parser("lower", help="pass 1: lower the copy's scenario files into IR units (outside the repository)")
    s.add_argument("--game", required=True, help="the JP copy's folder")
    s.add_argument("--census-dir", required=True, help="the copy's census folder (census.json: the dispatch table)")
    s.add_argument("--inventory", required=True, help="the copy's inventory entries.csv (the source asset keys)")
    s.add_argument("--out", required=True, help="output folder (outside the repository)")
    s.add_argument(
        "--align", help="the alignment folder (pairs.jsonl, cross-file.jsonl, summary.json): run passes 2 and 3 too"
    )
    s.add_argument("--fonts", default=str(FONTS), help="the pinned fonts' folder (tools/setup.sh --install)")
    s.add_argument(
        "--traces",
        help="the copy's trace folder (the reference's auto and skip traces): run passes 4-8 too (the timeline, the "
        "framing, the stored scale, the routing, the masks and cross-fades)",
    )
    s.add_argument(
        "--channels",
        help="with --traces: the channel measurements of the copy's sounds (`utsusemi channels`' channels.json; "
        "pass 7 stores a sound mono where its channels are equal)",
    )
    s.add_argument(
        "--measured",
        help="a hardware run's GE times by site (`ir.pricing.Measured`, ruling LR-193; JSON outside the repository): "
        "a site measured within the budget takes no remedy",
    )
    s.add_argument(
        "--en-game",
        help="the EN copy's folder (with --traces: pass 8 compares the pictures the port shows, some of them the EN "
        "copy's)",
    )
    s.add_argument(
        "--en-inventory",
        help="the EN copy's inventory entries.csv (with --traces: the placement check of the pictures whose chosen "
        "source has other dimensions; its misfits to placements.json)",
    )
    add_json(s)
    s.set_defaults(fn=cmd_lower)
