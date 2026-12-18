# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""`convert`: a package built by the back end (pass 11: bytecode, packs, manifest; `utsusemi.psp`) into a folder
outside the repository, re-read before the command reports it (INV-DATA-2, INV-MEM-6, INV-AUD-4).

`--synthetic` builds the gate's synthetic package (`cli.synthpkg`, testing.md T-SYNTH-PKG; T-REPRO-SYNTH builds it
twice under two hash seeds), `--shifted` with its second picture set (the smokes run on both). With the copies, the
middle runs as `lower` runs it (pass 1, the texts and pages, passes 5-10 on the replay's paths into `<out>/ir`, the
placement check on its planning run; the oracle's checks are data-check's, `lower --traces`), hands the back end
its package plan (`cli.plan`, ruling LR-7 item 1) and the EN copy's interface art (`bgi.interface`, relaid by
`psp.uiart`), and the back end encodes every asset through the incremental cache
(`--cache`, default `<out>/cache`; `--workers` processes; a file stays valid while the code its kind's encoding reaches
is unchanged) and writes the packs and the manifest into `<out>` one asset at a time (`psp.package`, `psp.manifest`);
the manifest names the copies' archives by the FNV-1a 64 of their names with their SHA-256 (the inventories'). Then pass
10's budget part measures the package as written against the specs' limits and what the middle took each asset at
(`cli.budget`, `ir.budget`) into `<out>/budget.json`. A pass's failed check, a broken budget included, fails the
command, which still writes and re-reads the package (testing.md T-REPRO converts twice under two hash seeds and
compares the packs byte for byte). `--middle FILE` keeps the middle's lowered game, layouts, resolver and plan,
pickled, in FILE outside the repository: the tools' timeline of the package (tools/slicekit/expect.py) reads them there
instead of running the middle a second time (tools/package.py).

The copies make the mode (`bgi.copyset`, ruling LR-336), told by the game profile's hashes before any work: the HD mode
takes the JP copy with the EN copy (every input above); the Steam mode the EN copy alone (`--game`, `--census-dir`,
`--inventory` and `--channels` of the EN copy), whose own scenes, text, pictures, sound and movies the package is made
of: its texts are its own (`textlayout.run_text` without an alignment), the owner's cameras and the pictures' hints its
own profile tables (framing-steam.json, hints-steam.json; a shot no camera reaches keeps the default rule, listed in
`ir/timeline` facts), the skip pacing the JP reference's (`profiles.subahibi.steam`), and no KoHD chapter (the copy has
none: no title entry). A copy the profile does not know, a set of copies that makes no mode, or an inventory whose
pictures are not its copy's is refused (exit 1)."""

from __future__ import annotations

import argparse
import json
import os
import pickle
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonValue
from .report import Report, UsageError, add_json, path_text

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ..bgi.lower import Game
    from ..bgi.resolve import Resolver
    from ..ir.layout import UnitLayout
    from ..ir.plan import Plan
    from ..ir.residency import Sizes
    from ..ir.target import Face
    from ..psp.pack import Package
    from .report import Sub

FONTS = common.REPO_ROOT / ".tools" / "fonts"
COPY_ARGS = ("game", "en_game", "census_dir", "inventory", "en_inventory", "align", "channels")
# the Steam mode's inputs (the EN copy alone, `bgi.copyset`): its folder, census, inventory and channels
STEAM_ARGS = ("game", "census_dir", "inventory", "channels")


def cmd_convert(a: argparse.Namespace) -> Report:
    from ..psp import manifest
    from ..psp import target as tg
    from . import synthpkg

    given = [k for k in COPY_ARGS if getattr(a, k) is not None]
    if a.synthetic == bool(given) or (given and sorted(given) not in (sorted(COPY_ARGS), sorted(STEAM_ARGS))):
        raise UsageError(
            f"convert: --synthetic, or the HD mode's inputs ({', '.join('--' + k for k in COPY_ARGS)}), or the Steam "
            f"mode's ({', '.join('--' + k for k in STEAM_ARGS)})"
        )
    if a.shifted and not a.synthetic:
        raise UsageError("convert: --shifted only with --synthetic")
    out = common.outside_repo(a.out)
    fonts = tg.verified_fonts(common.existing(a.fonts, "pinned fonts' folder", folder=True))
    if not a.synthetic:
        _mode(a)
        return _copies(a, out, fonts)
    out.mkdir(parents=True, exist_ok=True)
    package = synthpkg.build(fonts, a.shifted)
    doc, classes = manifest.write(out, package, {}, manifest.converter_digest())
    return _report(out, doc, package, classes, {}, ())


def _mode(a: argparse.Namespace) -> None:
    """The mode of the copies given, told by the profile's hashes before any work (`bgi.copyset`: a copy it does not
    know, a set that makes no mode, or an inventory whose pictures are not the copy's, is refused): `a.steam` true in
    the Steam mode, where the EN copy stands in both
    places the HD mode gives its two copies (its folder and inventory as `en_game` and `en_inventory`: every picture,
    sound and movie the port takes is the EN copy's)."""
    from ..bgi import copyset

    game = common.existing(a.game, "game copy", folder=True)
    en = common.existing(a.en_game, "EN copy", folder=True) if a.en_game is not None else None
    a.steam = copyset.mode(game, en) is copyset.Mode.STEAM
    if a.steam:
        a.en_game, a.en_inventory = a.game, a.inventory
    inventories = (("en", a.inventory),) if a.steam else (("jp", a.inventory), ("en", a.en_inventory))
    for label, entries in inventories:  # the pictures too (a folder of mixed archives)
        copyset.check_decode(label, common.existing(entries, "inventory entries").with_name("inventory.json"))


def _copies(a: argparse.Namespace, out: Path, fonts: dict[Face, Path]) -> Report:
    """The copies' conversion (see the module text)."""
    from ..bgi import interface, sources
    from ..bgi.profile import PROFILE_DIR
    from ..psp import framelist, manifest, package, textlist, uiart
    from ..psp import pack as pk
    from ..psp import target as tg
    from . import budget, menuart
    from .preload import use_min, vm_param

    t0 = time.monotonic()
    ir_out = out / "ir"
    ir_out.mkdir(parents=True, exist_ok=True)
    plan, bad, sizes, made_of = middle(a, ir_out)
    if a.middle:  # the tools' timeline reads it (tools/slicekit/expect.py `kept`)
        sys.setrecursionlimit(max(sys.getrecursionlimit(), 100_000))  # the IR's nesting, pickled
        with common.outside_repo(a.middle).open("wb") as fh:
            pickle.dump((*made_of, plan), fh, protocol=pickle.HIGHEST_PROTOCOL)
    t1 = time.monotonic()
    copies = sources.Copies.read(
        (Path(a.game), Path(a.en_game)), (Path(a.inventory), Path(a.en_inventory)), PROFILE_DIR
    )
    cache = common.outside_repo(a.cache) if a.cache else out / "cache"
    workers = a.workers or max(1, (os.cpu_count() or 2) // 2)
    built = package.assets(plan, copies, cache, workers)
    t2 = time.monotonic()
    s = package.script(plan)
    target = tg.psp_target(Path(a.fonts))
    f, texts, pages = package.text(
        fonts, target, s.units, plan.names, textlist.fading(plan.speeds), package.save_lines(plan)
    )
    layout, pieces = uiart.assets(
        {r: (p.rgba, p.stretch, p.text) for r, p in interface.pieces(Path(a.en_game)).items()}
    )
    # the menus' art after the pieces (ruling LR-261): the full set's from the JP copy (rulings LR-330, LR-336), with
    # the gallery's when the copy has one (ADR-0076); its buttons where the owner placed them (ruling LR-356: the
    # profile's menu offsets, the record of those applied beside the IR for the menu-review page)
    game_jp = None if a.steam else Path(a.game)  # the Steam mode: the EN copy's menus (menuart's EN set), no gallery
    moves = menuart.offsets(PROFILE_DIR, ir_out, game_jp)
    menus = menuart.build(Path(a.en_game), fonts, 1 + len(pieces), plan.gallery, game_jp=game_jp, offsets=moves)
    first_sheet = 1 + len(pieces) + len(menus.pictures)
    gal = menuart.gallery_art(game_jp, copies.picture, plan.gallery, first_sheet, moves.get("jp", {}))
    ui = pk.Interface(
        uiart.with_art(layout, menus.items, gal.index if gal is not None else 0),
        pieces,
        menus.pictures + (gal.pictures if gal is not None else ()),
        gal.make if gal is not None else None,
    )
    pkg = pk.build(s, f, built, texts=texts, strings=package.strings(plan), interface=ui)
    bad = [*bad, *framelist.failures(package.frames(plan, s.units, pages))]
    blocks: common.JsonObject = {}
    if plan.blocks is not None:  # the unit blocks' reads priced at the final sizes (`ir.blocks`)
        blocks, bad7 = plan.blocks.check(pkg.arena, vm_param("prefetch_blocks_max"))
        bad = [*bad, *bad7]
        made, least = blocks["preloads_for_callee"], use_min("PRELOAD_FOR")
        if isinstance(made, int) and made < least:  # its producer is the unit blocks' plan (decision D7 of wave 3)
            bad.append(f"preload: PRELOAD_FOR used {made} times, below its use_min {least}")
    t3 = time.monotonic()
    inputs = _inputs(Path(a.inventory), None if a.steam else Path(a.en_inventory))
    doc, classes = manifest.write(out, pkg, inputs, manifest.converter_digest())
    with manifest.mapped(out, pkg.parts) as files:  # the packs as written, in place
        tables, bad6 = budget.measure(files, pkg, plan, sizes)
    with (out / budget.FILE).open("w", encoding="utf-8") as fh:
        common.json_dump(tables, fh)
    bad = [*bad, *bad6]
    voices = None
    if a.check3_voices:  # Check 3 item 7 (a)'s lines, onto the card (ruling LR-50)
        from ..psp import voicelines

        voices = voicelines.write(plan, copies, common.outside_repo(a.check3_voices))
    t4 = time.monotonic()
    seconds = {"middle": t1 - t0, "encode": t2 - t1, "pack": t3 - t2, "write": t4 - t3}
    report = _report(out, doc, pkg, classes, {k: round(v) for k, v in seconds.items()}, bad, plan)
    report.result["unit_blocks"] = blocks
    if voices is not None:
        report.result["check3_voices"] = voices
    return report


def middle(
    a: argparse.Namespace, ir_out: Path
) -> tuple[Plan, list[str], Sizes, tuple[Game, Mapping[str, UnitLayout], Resolver]]:
    """Passes 1-10 over the copies as `lower --align --traces` runs them (the placement check with them: its misfits to
    `ir_out/placements.json`), without the oracle's checks, the plan, the pictures' sizes in blocks as pass 9's working
    set took them (the budget's comparison, `cli.budget`), and what the plan was made from (the lowered game, its
    layouts, the resolver: `--middle`)."""
    from ..bgi import resolve
    from ..bgi.profiles.subahibi import interface as pi
    from ..bgi.profiles.subahibi import pacing, steam
    from ..ir import residency
    from ..psp import target
    from . import plan, preload, textlayout, timeline
    from .ir import _pictures, lowered, without_kohd

    game_dir = common.existing(a.game, "game copy", folder=True)
    entries = common.existing(a.inventory, "inventory entries")
    en_entries = common.existing(a.en_inventory, "EN inventory entries")
    no_kohd = bool(getattr(a, "no_kohd", False))
    game, resolver = lowered(game_dir, Path(a.census_dir), entries)
    if no_kohd:  # the KoHD chapter without its entry (ruling LR-348)
        game = without_kohd(game)
    bad = [f"lower: unit {common.fnv1a64(n.encode()):016x} site {p.src:#x}: {p.what}" for n, p in game.unsettled()]
    align = None if a.steam else common.existing(a.align, "alignment folder", folder=True)
    texts, _, bad2 = textlayout.run_text(game, align, not no_kohd)
    layouts, _, bad3 = textlayout.run_layout(game, texts, Path(a.fonts))
    en = resolver if a.steam else resolve.read_inventory(en_entries, pi.SPEAKERS)
    copies = (game_dir, common.existing(a.en_game, "EN copy", folder=True))
    inputs = (Path(a.channels), _pictures(copies, (entries, en_entries), a.steam))
    facts = target.psp_target(Path(a.fonts))
    measured = common.existing(a.measured, "measured times") if getattr(a, "measured", None) else None
    layouts, _, bad4, (stored, routes, lists, blocks) = timeline.passes_5_10(
        game, layouts, (resolver, en), ir_out, facts, inputs, measured=measured
    )
    # the profile's pacing (a player's conversion has no reference traces; the Steam mode takes the JP reference's,
    # `profiles.subahibi.steam`); the HD mode's reference skip traces, when given, must keep the same
    frames = steam.SKIP_FRAMES_PER_PAGE if a.steam else pacing.SKIP_FRAMES_PER_PAGE
    if not a.steam and getattr(a, "traces", None):
        bad4 = [*bad4, *skip_pacing_check(common.existing(a.traces, "traces folder", folder=True), frames)]
    planned, bad5 = plan.build(game, layouts, resolver, (stored, routes or {}, lists, blocks), frames)
    with (ir_out / "plan.json").open("w", encoding="utf-8") as f:
        common.json_dump(plan.facts(planned), f)
    sizes = residency.Sizes(preload.frames_of(game, (resolver, en)), stored, facts.tiles())
    return planned, bad + bad2 + bad3 + bad4 + bad5, sizes, (game, layouts, resolver)


def skip_pacing_check(traces: Path, frames: int) -> list[str]:
    """The reference's skip traces under `traces` against the profile's pacing `frames` (`profiles.subahibi.pacing`):
    a folder without a skip trace measures none (ruling LR-378: a DATA_OUT made with ORACLE_FROM holds no traces, and
    its package converts without --traces), else the pacing they keep must be the profile's."""
    from ..bgi import tracecheck

    kept = tracecheck.skip_pacing(tracecheck.trace_files(traces, "skip"))["skip_frames_per_page"]
    if kept is None:
        return [
            f"skip pacing: {traces} holds no skip trace (--traces names the reference's skip traces; inputs without "
            "them convert without --traces)"
        ]
    return (
        []
        if kept == frames
        else [f"skip pacing: the traces keep {kept} frames a page, the profile {frames} (bgi.profiles)"]
    )


def _inputs(primary: Path, en: Path | None) -> dict[str, str]:
    """The copies' archives by the FNV-1a 64 of their names, with their SHA-256 (the inventories'): the JP and the EN
    copy's in the HD mode, the EN copy's alone in the Steam mode (`en` None, `primary` the EN copy's)."""
    out: dict[str, str] = {}
    for which, entries in (("jp", primary), ("en", en)) if en is not None else (("en", primary),):
        doc = json.loads(entries.with_name("inventory.json").read_text(encoding="utf-8"))
        for x in doc["archives"]:
            if x.get("sha256"):
                out[f"{which}:{common.fnv1a64(str(x['name']).encode('utf-8')):016x}"] = str(x["sha256"])
    return out


def _report(
    out: Path,
    doc: common.JsonObject,
    package: Package,
    classes: dict[str, list[int]],
    seconds: dict[str, int],
    bad: tuple[str, ...] | list[str],
    plan: Plan | None = None,
) -> Report:
    from . import plan as cplan

    packs = len(package.parts)
    m = package.measured
    result: common.JsonObject = {
        "out": path_text(out),
        "package_id": doc["package_id"],
        "packs": packs,
        "calls": {
            "deepest": m.deepest,
            "deferred": m.deferred,
            "resident_bytes": m.resident,
            "arena_floor": package.arena_floor,
        },
        "classes": {c: {"assets": n, "bytes": b} for c, (n, b) in sorted(classes.items())},
    }
    if plan is not None:
        result |= {"seconds": dict(seconds), "plan": cplan.facts(plan), "middle_failures": len(bad)}
        result["findings"] = list[JsonValue](bad)  # the failed checks' lines (sites as hashes), as prose prints them
    total = sum(b for _, b in classes.values())
    lines = (
        f"convert: {sum(n for n, _ in classes.values())} assets, {total} bytes in {packs} packs, "
        f"package {doc['package_id']} -> {out}",
        f"convert: calls: deepest stack {m.deepest}, deferrals {m.deferred} at most, unit blocks {m.resident} bytes "
        f"at most, arena floor {package.arena_floor} bytes (ADR-0018)",
        *bad,
    )
    return Report(not bad, result, lines)


def add_convert(sub: Sub) -> None:
    s = sub.add_parser("convert", help="build a package with the back end into a folder outside the repository")
    s.add_argument("--synthetic", action="store_true", help="the gate's synthetic package (T-SYNTH-PKG)")
    s.add_argument(
        "--shifted", action="store_true", help="with --synthetic: its second picture set (cli.synthpkg SHIFTED_AFTER)"
    )
    s.add_argument("--game", help="the JP copy's folder (the Steam mode: the EN copy's, given alone)")
    s.add_argument("--en-game", help="the EN copy's folder (the HD mode)")
    s.add_argument("--census-dir", help="the JP copy's census folder (census.json; the Steam mode: the EN copy's)")
    s.add_argument(
        "--inventory",
        help="the JP copy's inventory entries.csv (inventory.json beside it; the Steam mode: the EN copy's)",
    )
    s.add_argument("--en-inventory", help="the EN copy's inventory entries.csv (inventory.json beside it)")
    s.add_argument("--align", help="the alignment folder (pairs.jsonl, cross-file.jsonl, summary.json)")
    s.add_argument(
        "--traces",
        help="the JP copy's trace folder: the reference's skip traces' pacing, checked against the profile's "
        "(bgi.profiles.subahibi.pacing; without it the profile's value is taken as it is)",
    )
    s.add_argument("--channels", help="the copy's sounds' channel measurements (`utsusemi channels`' channels.json)")
    s.add_argument(
        "--measured",
        help="a hardware run's GE times by site (`ir.pricing.Measured`, ruling LR-193; JSON outside the repository): "
        "a site measured within the budget takes no remedy",
    )
    s.add_argument(
        "--out",
        required=True,
        help="output folder (outside the repository): the packs, manifest.json, budget.json, ir/",
    )
    s.add_argument("--cache", help="the incremental cache's folder (outside the repository; default: <out>/cache)")
    s.add_argument("--workers", type=int, help="encoding processes (default: half the CPU count)")
    s.add_argument(
        "--check3-voices",
        help="the Check 3 program's folder on the card (outside the repository): write item 7 (a)'s voice lines as MP3 "
        "from their source into its voices/ (psp.voicelines)",
    )
    s.add_argument("--fonts", default=str(FONTS), help="the pinned fonts' folder (tools/setup.sh --install)")
    s.add_argument(
        "--no-kohd",
        action="store_true",
        help="without the KoHD patch: its chapter has no entry (no title button; its units, unreachable, keep every "
        "other check; the text pass does not compare its counts)",
    )
    s.add_argument(
        "--middle",
        help="keep the middle (game, layouts, resolver, plan) pickled in this file outside the repository, for the "
        "tools' timeline (tools/slicekit/expect.py), which then does not run it again",
    )
    add_json(s)
    s.set_defaults(fn=cmd_convert)
