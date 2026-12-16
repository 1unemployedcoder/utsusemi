# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 10 over a lowered game (`utsusemi lower --traces`, in `cli.timeline` after pass 9, on the units the runtime
runs): every frame of every path of the whole-game replay priced (`ir.cost.Cost` over the working set's scene model
and `ir.draws`' geometry, the stored scales of pass 6, the option-B diffusion sites of pass 8 and the pictures' alpha
crops pass 8 decodes, which the culling reads: `ir.cull`), render.md section 6's remedies (`ir.pricing.finish`;
`ir.remedy`: the pairs moved to class X go into the units' pair tables, the blur factors into their `BLUR` ops), the
frames over the budget with no remedy left and the sites whose live lights or streaks exceed the runtime's caps, which
fail; each pair moved to class X with the site that moved it and its error area; the 20 most
expensive frames (`converter.ir.params.cost_top_frames`, distinct frames, each at the first site of the game that shows
it) and the stacks of the five most expensive (`cost_check3_frames`) that Check 3 item 3 replays. The frames the replay
puts over the budget are priced again frame by frame on the minimum-reading sessions of the units that hold them
(`ir.clocked`, ruling LR-51: callees first, choosers that together take every option, as pass 9 runs them), and the
remedies run once more on those prices. Writes `cost.json`
outside the repository (hashes and numbers: per frame its site by unit file hash and offset, its price, its passes, its
pictures by key hash with their covered pixels as priced and their bounds, and for Check 3 item 3's replay (ruling
LR-50) each picture's placement, its draw scale and screen rectangles at the ends of its motions (none where the replay
does not follow its placement), and the passes' parameters: the blur's widest width and factor shift, the filter's
kind, the window's style, the rule's mask, the lights' birth interval), and each `BLUR` op given a factor with the
frame that took it (its site, the op's, the blur's width there, the frame's price at the width's own factor and with
it: render.md section 7's look difference, listed for the owner), every site the PSP measured over the budget with
its outcome (remedied toward the measured overshoot, accepted, failed: `measured_over`; one with none fails, ruling
LR-273), those the lights tip over apart, accepted provisionally until the owner's decision on them (`owner_pending`,
ruling LR-297), and the sites whose runs missed vblanks that were not the GE's, for the engine (`engine_misses`), and
returns the layouts with the pair tables and factors, the facts for timeline.json, the failures and per unit render's
costliest frames' display list
(`psp.framelist.Listed`, the observer that prices the same frames: ruling LR-54)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject, JsonValue, jsonout

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..bgi.resolve import Resolver
    from ..ir import model as ir
    from ..ir.clock import Pacing, Step
    from ..ir.clocked import Clocked
    from ..ir.cost import Cost, Drawn, Site, Stack
    from ..ir.layout import UnitLayout
    from ..ir.pricing import Measured, Priced, Result, Run
    from ..ir.scale import Stored
    from ..ir.target import TargetFacts
    from ..ir.xfade import Alpha, Klass
    from ..psp.framelist import Listed

COST_FORMAT = "utsusemi-cost/1"
MEASURED_FORMAT = "utsusemi-measured/4"
# the current measured-times file of the PSP runs (lane COSTLOOP's, outside the repository): what a refused earlier one
# names (ruling LR-273)
MEASURED_CURRENT = Path.home() / "Projects" / "life" / "psp3000-data" / "out" / "costloop" / "measured.json"
TO_MEASURE_FORMAT = "utsusemi-to-measure/1"
SITE_PRICES_FORMAT = "utsusemi-site-prices/1"
Frames = dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]]  # `ir.plan.Plan.frames`
METHODS = ("G", "C", "X", "X")  # a pair's class by its method (`ir.model.Pair`: class X in either order)


def run(
    game: Game,
    layouts: Mapping[str, UnitLayout],
    resolvers: tuple[Resolver, Resolver],
    tables: tuple[
        Mapping[str, Stored], frozenset[tuple[str, int]], Callable[[str], Alpha | None], Mapping[tuple[str, str], Klass]
    ],
    out: Path,
    target: TargetFacts,
    pacing: Pacing,
    measured: Path | None = None,
) -> tuple[dict[str, UnitLayout], JsonObject, list[str], Frames]:
    """Pass 10 (see the module text); `tables` the stored scales (pass 6), the diffusion sites that take option B
    (pass 8), the pictures' alpha crops and the pairs' classes (pass 8), `pacing` the minimum-reading pacing (pass 9's
    clock), `measured` a hardware run's GE times by site (`_measured`; ruling LR-193)."""
    from ..gen import params
    from ..ir import cost, cull, draws, pricing, remedy, replay, residency, scale
    from ..psp import framelist
    from .preload import frames_of, scene_tables

    units = {n: ul.unit for n, ul in layouts.items()}
    stored, warp, alphas, klasses = tables
    bodies, tracks, variants = scene_tables(game, units)
    frames = frames_of(game, resolvers)
    sizes = residency.Sizes(frames, stored, target.tiles())
    costs = target.costs()
    culler = cull.Culler(frames, sizes, cull.Opacity(alphas), target.screen(), costs.cell_px, target.tiles().payload_px)
    geometry = draws.Draws(bodies, tracks, {}, target.screen())  # placements followed, no picture watched
    try:
        pins = residency.Pins(bodies, tracks, variants, [sizes], warp=warp)
        observer = framelist.Listed(units, pins, (frames, sizes), warp, costs, (geometry, culler))
        replay.explore(units, game.roots, game.menus, observer)
    except (residency.ResidencyError, cost.CostError, scale.ScaleError) as e:
        return dict(layouts), {}, [f"cost: {e}"], {}
    times = _measured(measured, observer) if measured is not None else None
    shares = _shares(observer, klasses)
    res = pricing.finish(observer, measured=times, shares=shares)
    clock = None
    if res.stacks_over and observer.culling is not None:
        clock = _clocked(game, layouts, observer, res, pacing)
        res = pricing.finish(observer, clock.culled, times, shares)
    rewritten = remedy.with_factors(remedy.moved_to_x(units, res.moved), res.factors)
    ranked = _ranked(res)
    top = ranked[: params.CONVERTER_IR_PARAMS_COST_TOP_FRAMES]
    five = top[: params.CONVERTER_IR_PARAMS_COST_CHECK3_FRAMES]
    methods = _methods(rewritten)
    doc = _facts(res, top, five, costs.budget_ms)
    doc["clock"] = {
        "frames_over": len(clock.failing) if clock else 0,  # (site, stack) the replay put over the budget
        "frames_met": len(clock.met) if clock else 0,  # those a session ran with the replay's geometry
        "frames_priced": clock.frames if clock else 0,  # vblanks priced on the clock
        "sessions": clock.sessions if clock else 0,
    }
    rows: list[JsonValue] = [
        {**_row(site, priced, st, methods), **_placed(observer, st, res)} for site, priced, st in top
    ]
    moved = _moved(res, observer, klasses)
    factors = [
        {**_site(site), "blur": _site((at[0], observer.sites[at[0]][at[1]])), "width": w, "ge_ms_own": _ms(own),
         "ge_ms": _ms(given)}
        for at, (site, own, given, w) in sorted(res.factor_frames.items(), key=lambda kv: (kv[1][0], kv[0]))
    ]  # fmt: skip
    ruled: list[JsonValue] = [
        {**_site(site), "psp_p99_ms": p, "model_ms": _ms(res.worst[site][0].ge)} for site, p in res.measured.items()
    ]
    doc["measured_sites_ruled"] = len(ruled)
    doc["bands"] = dict(sorted(Counter(v[0] for v in res.bands.values()).items()))
    doc["accepted_by_owner"] = dict(sorted(Counter(cause for cause, _ in res.accepted.values()).items()))
    doc["pairs_kept_original"] = len(res.kept)
    accepted: list[JsonValue] = [
        {**_site(site), "cause": cause, "ge_ms": _ms(res.worst[site][0].ge), "what": why}
        for site, (cause, why) in sorted(res.accepted.items())
    ]
    over_rows: list[JsonValue] = [
        {**_site(site), "outcome": o, "class": res.bands[site][1], "measured_ms": t, "model_ms": b, "target_ms": g}
        for site, (o, t, b, g) in sorted(res.over_sites.items())
    ]
    doc["measured_over"] = dict(sorted(Counter(v[0] for v in res.over_sites.values()).items()))
    doc["owner_pending"] = len(res.pending)
    pending: list[JsonValue] = [
        {**_site(site), "reason": reason, "ge_ms": _ms(res.worst[site][0].ge), "what": why}
        for site, (reason, why) in sorted(res.pending.items())
    ]
    engine = _engine(times, res)
    doc["engine_misses_sites"] = len(engine)
    _to_measure(out, res)
    _site_prices(out, observer, clock.culled if clock is not None else observer.culled)
    with (out / "cost.json").open("w", encoding="utf-8") as f:
        body = {"format": COST_FORMAT, "facts": doc, "frames": rows, "moved_to_x": list(moved), "blur_factors": factors,
                "measured": ruled, "accepted_by_owner": accepted, "measured_over": over_rows,
                "owner_pending": pending, "engine_misses": engine}  # fmt: skip
        common.json_dump(body, f)
    bad = [
        f"cost: unit {_h(u)} site {src:#x}: a frame {why} [{res.causes[(u, src)]}]" for (u, src), why in res.failed[:50]
    ]
    bad += [
        f"cost: unit {_h(u)} site {src:#x}: measured over the budget and neither remedied nor accepted (ruling LR-273)"
        for u, src in pricing.unlisted(res)
    ]
    if len(res.failed) > 50:
        bad.append(f"cost: {len(res.failed) - 50} more frames over the budget")
    bad += [f"cost: unit {_h(u)} site {src:#x}: {why} (render.md section 8)" for (u, src), why in res.over_cap]
    lists = {n: (u.window, u.any) for n, u in observer.lists.items()}
    return {n: replace(ul, unit=rewritten[n]) for n, ul in layouts.items()}, doc, bad, lists


def _engine(measured: Measured | None, res: Result) -> list[JsonValue]:
    """The sites whose runs missed vblanks that were not the GE's over the budget (its CPU's frame, or a list handed
    over late: another thread's time), for the engine's lane (ruling LR-273): no GE remedy recovers them. Per site its
    class and price, and per run that missed there its name, its frames there and those misses; by site."""
    by: dict[Site, list[JsonValue]] = {}
    for r in measured.runs if measured is not None else ():
        for site, (frames, n) in sorted(r.other.items()):
            by.setdefault(site, []).append([r.name, frames, n])
    return [
        {**_site(site), "class": res.bands[site][1] if site in res.bands else None,
         "model_ms": _ms(res.worst[site][0].ge) if site in res.worst else None, "runs": runs}
        for site, runs in sorted(by.items())
    ]  # fmt: skip


def _shares(observer: Cost, klasses: Mapping[tuple[str, str], Klass]) -> dict[tuple[str, str, str], float]:
    """Per pair the error area of the approximation in the order pass 8 chose for it over its common frame (render.md
    section 9; `_moved`'s error), what the owner's threshold reads (ruling LR-207)."""
    from ..ir import xfade

    out: dict[tuple[str, str, str], float] = {}
    for unit, table in observer.pairs.items():
        for (old, new), pair in table.items():
            k = klasses.get((old, new))
            if k is None:
                continue
            x0, y0, x1, y1 = k.frame
            area = (x1 - x0) * (y1 - y0)
            error = k.beyond_new if pair.x_method == xfade.OLD_OVER else k.beyond_old
            out[(unit, old, new)] = error / 65025 / area if area > 0 else 1.0
    return out


def _to_measure(out: Path, res: Result) -> None:
    """`to_measure.json` (ruling LR-200; hashes and numbers): every site whose modelled verdict its class's error can
    reverse, for the session-window selector: its unit file's hash (the session's root the cost pass's clock starts
    there), its offset, its costliest frame's class and price, the true time's bounded range (ms), most expensive
    first."""
    rows: list[JsonValue] = [
        {**_site(site), "root": _h(site[0]), "class": cls, "model_ms": ge, "low_ms": lo, "high_ms": hi}
        for site, (verdict, cls, ge, lo, hi) in sorted(res.bands.items(), key=lambda kv: (-kv[1][2], kv[0]))
        if verdict == "measure"
    ]
    with (out / "to_measure.json").open("w", encoding="utf-8") as f:
        common.json_dump({"format": TO_MEASURE_FORMAT, "sites": rows}, f)


def _site_prices(out: Path, observer: Cost, culled: Callable[[Stack, Site], list[Drawn]]) -> None:
    """`site_prices.json` (ruling LR-201; hashes and numbers), what `tools/bands.py` fits against the runs' measured
    times: per site its costliest frame before any remedy, its class (`ir.pricing.frame_class`), price (ms), the
    class-C pairs it draws ([unit, old, new] hashes) and the `BLUR` op its blur comes from ([unit, offset]), so that a
    run which drew one of them otherwise is left out of the fit."""
    from ..ir import cost as ic
    from ..ir import pricing

    methods = {(u, o, n): p.method for u, t in observer.pairs.items() for (o, n), p in t.items()}
    initial = pricing.Pricing(observer.costs, methods, culled)
    rows: list[JsonValue] = []
    for site, stacks in sorted(observer.at.items()):
        st = max(stacks, key=lambda x: (initial.price(x, site).ge, repr(x)))
        pairs: list[JsonValue] = [
            [_h(f.unit), _h(f.old), _h(f.new)] for f in st.fades if methods.get((f.unit, f.old, f.new)) == ic.C
        ]
        blur: JsonValue = None
        if st.blur_at is not None:
            blur = [_h(st.blur_at[0]), observer.sites[st.blur_at[0]][st.blur_at[1]]]
        rows.append({**_site(site), "class": pricing.frame_class(st), "model_ms": _ms(initial.price(st, site).ge),
                     "pairs": pairs, "blur": blur})  # fmt: skip
    with (out / "site_prices.json").open("w", encoding="utf-8") as f:
        common.json_dump({"format": SITE_PRICES_FORMAT, "sites": rows}, f)


def _measured(path: Path, observer: Cost) -> Measured:
    """Hardware runs' GE times by site (JSON outside the repository, `utsusemi-measured/4`, `tools/sitetimes.py`: per
    run its name, per site its unit file's hash, source offset, its bound's p99 and the GE's own in ms, its frames, its
    misses, those that were the GE's over the budget (`ge_missed`) and their median time (`ge_missed_ms`); the pairs
    the run drew in class X as [unit, old, new] hashes; the `BLUR` ops it drew with a factor as [unit, offset]; and
    `bands`, per class of frame the model's error [p05, p95] against the runs, ruling LR-200) as pass 10 reads them, by
    the units' and pictures' names. An earlier format (its frames put to sites by another attribution, its misses
    absent: lane COSTLOOP) is refused, naming where the new one lies."""
    import json

    from ..ir.pricing import Measured

    doc = expanded(json.loads(path.read_text(encoding="utf-8")))
    if not isinstance(doc, dict) or doc.get("format") != MEASURED_FORMAT or not isinstance(doc.get("runs"), list):
        raise common.ConverterError(measured_refused(path, doc.get("format") if isinstance(doc, dict) else None))
    bands = {str(k): (float(v[0]), float(v[1])) for k, v in doc.get("bands", {}).items()}
    runs = []
    for r in doc["runs"]:
        rows = []
        for x in r["sites"]:
            ge = int(x["ge_missed"])
            longest = x["ge_missed_ms"]
            if ge and longest is None:
                raise common.ConverterError(f"{path}: a site's GE misses without their time ({x['file_hash']})")
            other = (int(x["frames"]), int(x["missed"]) - ge)
            gp = float(x["ge_p99_ms"]) if x["ge_p99_ms"] is not None else 0.0
            rows.append((str(x["file_hash"]), int(x["src"]), (float(x["p99_ms"]), gp), ge, longest, other))
        moved = [(str(u), str(o), str(n)) for u, o, n in r.get("moved", [])]
        factors = [(str(h), int(src)) for h, src in r.get("factors", [])]
        runs.append(_run((rows, moved, factors), observer, str(r.get("run", ""))))
    return Measured(tuple(runs), bands)


def compact(doc: common.JsonObject) -> common.JsonObject:
    """A measured-times document as the profile ships it (`utsusemi-measured/5`, profile_schema MEASURED): the same
    runs, sites and bands, every site a row of its run's index and SITE_FIELDS (one line each as the profile renders a
    table); nothing else (the calibration and the prices' file name are tools/bands.py's working facts, which pass 10
    does not read)."""
    from ..bgi.profile_schema import MEASURED_COLUMNS, SITE_FIELDS
    from ..bgi.profile_schema import MEASURED_FORMAT as SHIPPED

    if doc.get("format") != MEASURED_FORMAT or not isinstance(doc.get("runs"), list):
        raise common.ConverterError(f"measured times: format {doc.get('format')!r}, not {MEASURED_FORMAT}")
    runs: list[JsonValue] = []
    rows: list[JsonValue] = []
    for i, r in enumerate(jsonout.items(doc["runs"])):
        run = jsonout.obj(r)
        runs.append({"run": run.get("run", ""), "moved": run.get("moved", []), "factors": run.get("factors", [])})
        rows += [[i, *(jsonout.obj(x)[k] for k in SITE_FIELDS)] for x in jsonout.items(run["sites"])]
    return {
        "format": SHIPPED,
        "columns": list[JsonValue](MEASURED_COLUMNS),
        "bands": doc.get("bands", {}),
        "runs": runs,
        "rows": rows,
    }


def expanded(doc: object) -> object:
    """A shipped document (`compact`) as `_measured` reads the tools' one; any other document as it is."""
    from ..bgi.profile_schema import MEASURED_FORMAT as SHIPPED
    from ..bgi.profile_schema import SITE_FIELDS

    if not (isinstance(doc, dict) and doc.get("format") == SHIPPED):
        return doc
    runs: list[dict[str, object]] = [{**r, "sites": []} for r in doc["runs"]]
    for row in doc["rows"]:
        runs[row[0]]["sites"].append(dict(zip(SITE_FIELDS, row[1:], strict=True)))
    return {"format": MEASURED_FORMAT, "runs": runs, "bands": doc.get("bands", {})}


def measured_refused(path: Path, got: object) -> str:
    """Why a measured-times file is refused (`_measured`, tools/package.py, tools/data-check.sh): its format, and where
    the current one of the same PSP runs lies."""
    return (
        f"{path}: {got or 'no format'}, not {MEASURED_FORMAT}: its frames were put to sites by another attribution and "
        f"it carries no misses (lane COSTLOOP); the {MEASURED_FORMAT} file of the same runs is {MEASURED_CURRENT} "
        "(tools/sitetimes.py writes one)"
    )


MeasuredRow = tuple[str, int, tuple[float, float], int, "float | None", tuple[int, int]]


def _run(
    run: tuple[list[MeasuredRow], list[tuple[str, str, str]], list[tuple[str, int]]], observer: Cost, name: str
) -> Run:
    """One run of a measured-times document (`_measured`): its sites with their bound's and the GE's p99, their GE
    misses and those misses' median time and the misses that were not the GE's, moved pairs and factored blurs by
    hash."""
    from ..ir import model as irm
    from ..ir.pricing import Run

    rows, moved_rows, factor_rows = run
    units = {_h(u): u for u in observer.units}
    pairs = {(_h(u), _h(o), _h(n)): (u, o, n) for u, t in observer.pairs.items() for o, n in t}
    known = [((units[h], src), p, n, t, other) for h, src, p, n, t, other in rows if h in units]
    sites = {site: p[0] for site, p, _, _, _ in known}
    ge_p99 = {site: p[1] for site, p, _, _, _ in known if p[1]}
    misses = {site: n for site, _, n, _, _ in known if n}
    median = {site: float(t) for site, _, n, t, _ in known if n and t is not None}
    others = {site: other for site, _, _, _, other in known if other[1]}
    moved = frozenset(pairs[k] for k in moved_rows if k in pairs)
    want = {(units[h], src) for h, src in factor_rows if h in units}
    blurs = frozenset(
        (u, i) for u in observer.units for i, src in enumerate(observer.sites[u]) if (u, src) in want and
        isinstance(o := observer.units[u].body[i], irm.Op) and o.name == "BLUR"
    )  # fmt: skip
    return Run(sites, moved, blurs, misses=misses, over_ms=median, ge_p99=ge_p99, other=others, name=name)


def _clocked(game: Game, layouts: Mapping[str, UnitLayout], observer: Cost, res: Result, pacing: Pacing) -> Clocked:
    """The replay's frames over the budget on the minimum-reading sessions of the units that hold them (see the module
    text)."""
    from ..bgi import motion
    from ..ir import clocked
    from ..ir import timeline as tl
    from .timeline import seen_reads

    tracks = {
        k: clocked.Track(
            t.props,
            t.loop if t.style & motion.LOOP else None,
            tuple((x.time_ms, x.x, x.y, x.scale, x.opacity, x.angle) for x in t.keyframes),
        )
        for lw in game.units.values()
        for k, t in lw.tracks.items()
    }
    out = clocked.Clocked(observer, res.stacks_over, tracks)
    units = {n: ul.unit for n, ul in layouts.items()}
    holding = {u for (u, _), _ in res.stacks_over}
    timeline = tl.Timeline(units, pacing, game.menus, seen=seen_reads(game, layouts))
    cover = tl.Covering()
    for name in (n for n in tl.callees_first(units) if n in holding):
        for chooser in cover.choosers():
            out.session(_items(timeline.run(name, chooser)))
    return out


def _items(steps: Iterable[Step]) -> list[tuple[str, int, int]]:
    """A session's body items with their virtual starts (an item that runs several ops: once)."""
    out: list[tuple[str, int, int]] = []
    for st in steps:
        if not out or out[-1][:2] != (st.unit, st.index):
            out.append((st.unit, st.index, st.us))
    return out


def _moved(res: Result, observer: Cost, klasses: Mapping[tuple[str, str], Klass]) -> list[JsonObject]:
    """Every pair the GE remedy moved to class X (render.md section 9: each listed with its error), by the site of the
    frame that moved it: its unit's file hash, its pictures' key hashes, its class before, the order it takes and its
    error area, the source pixels where the picture beneath shows at the wrong weight in that order (the sum of
    alpha_beneath * (1 - alpha_on_top), `ir.xfade.Klass`), beside its common frame's source pixels."""
    from ..ir import xfade

    out: list[JsonObject] = []
    for key in sorted(
        {k for keys in res.moved.values() for k in keys}, key=lambda k: (res.moved_at.get(k, ("", -1)), k)
    ):
        unit, old, new = key
        pair = observer.pairs.get(unit, {}).get((old, new))
        k = klasses.get((old, new))
        if pair is None or k is None:
            continue
        x0, y0, x1, y1 = k.frame
        error = k.beyond_new if pair.x_method == xfade.OLD_OVER else k.beyond_old
        site = res.moved_at.get(key, (unit, -1))
        out.append(
            {
                **_site(site),
                "unit_hash": _h(unit),
                "old": _h(old),
                "new": _h(new),
                "class": METHODS[pair.method],
                "order": "old over new" if pair.x_method == xfade.OLD_OVER else "new over old",
                "error_px": round(error / 65025),
                "frame_px": (x1 - x0) * (y1 - y0),
            }
        )
    return out


def _ranked(res: Result) -> list[tuple[Site, Priced, Stack]]:
    """Each distinct frame once, at the first site (in the game's order of units and offsets) whose costliest frame it
    is, most expensive first."""
    seen: set[Stack] = set()
    out: list[tuple[Site, Priced, Stack]] = []
    for site, (priced, st) in sorted(res.worst.items(), key=lambda kv: (-kv[1][0].ge, kv[0])):
        if st not in seen:
            seen.add(st)
            out.append((site, priced, st))
    return out


def _methods(units: Mapping[str, ir.Unit]) -> dict[tuple[str, str, str], int]:
    return {(n, p.old.identity, p.new.identity): p.method for n, u in units.items() for p in u.pairs}


def _facts(
    res: Result,
    top: list[tuple[Site, Priced, Stack]],
    five: list[tuple[Site, Priced, Stack]],
    budget: float,
) -> JsonObject:
    prices = [p for p, _ in res.worst.values()]
    lights = res.bounds.get("lights", {})
    streaks = res.bounds.get("streaks", {})
    return {
        "budget_ms": budget,
        "frames": res.frames,
        "sites": len(res.worst),
        "worst_ms": _ms(top[0][1].ge) if top else 0,
        "culled_frames": res.culled,
        "over_budget_sites": len(res.failed),
        "over_budget_by_cause": dict(sorted(Counter(res.causes.values()).items())),
        "over_cap_sites": len(res.over_cap),
        "moved_to_x": {why: len(keys) for why, keys in sorted(res.moved.items())},
        "blur_factor_sites": len(res.factors),
        "effects_cpu_peak_ms": _ms(max((p.effects_cpu for p in prices), default=0.0)),
        "light_sites": len(lights),
        "lights_bound_max": max(lights.values(), default=0),
        "rain_sites": len(streaks),
        "streaks_bound_max": max(streaks.values(), default=0),
        "unsized_pictures": res.unsized,
        "top_ms": [_ms(p.ge) for _, p, _ in top],
        "check3": [{**_site(site), "ge_ms": _ms(p.ge)} for site, p, _ in five],
    }


def _row(site: Site, priced: Priced, st: Stack, methods: Mapping[tuple[str, str, str], int]) -> JsonObject:
    """A frame's stack as Check 3 item 3 replays it (hashes and numbers: each picture's pixels as priced and their
    bound)."""
    d = priced.drawn
    return {
        **_site(site),
        "ge_ms": _ms(priced.ge),
        "effects_cpu_ms": _ms(priced.effects_cpu),
        "layers": [
            {"kind": x.kind, "asset": _h(x.picture), "px": n, "px_bound": x.px, "draws": x.draws}
            for x, n in zip(st.layers, d.layers, strict=True)
        ],
        "cross_fades": [
            {
                "old": _h(f.old),
                "new": _h(f.new),
                "class": METHODS[methods.get((f.unit, f.old, f.new), 2)],
                "px": n,
                "px_bound": f.px,
                "box_px": f.box,
            }
            for f, n in zip(st.fades, d.fades, strict=True)
        ],
        "masked": [{"asset": _h(p), "px": n} for (p, _, _, _), n in zip(st.masked, d.masked, strict=True)],
        "passes": [{"pass": name, "ms": ms} for name, ms in st.passes],
        "lights": st.lights,
        "streaks": st.streaks,
    }


def _placed(observer: Listed, st: Stack, res: Result) -> JsonObject:
    """A frame's placements and pass parameters for Check 3 item 3 (ruling LR-50; see the module text): per layer and
    per cross-fade (its incoming picture) the draw scale and the screen rectangles [x0, y0, x1, y1] (px) at the ends of
    its motions, None where the replay does not follow the placement."""
    from ..ir import cost, cull
    from ..ir import model as irm

    seen = observer.seen.get(st)
    if seen is None or observer.culling is None:
        return {}
    s, fx, _, _ = seen.key
    culler = observer.culling[1]
    scales = observer.scales(s)
    rows = [(x.picture, x.obj, x.followed, x.px, x.scale) for x in st.layers]
    rows += [(f.new, f.obj, True, f.px, f.scale) for f in st.fades]
    g1, p1 = seen.geo
    draws = None
    if g1 is not None and p1 is not None:
        geo = cull.Geo(g1, p1, fx.diffuse is not None)
        draws = cull.draws_of(s, geo, {f.obj: f.unit for f in st.fades}, rows, culler)

    def placed(k: int, picture: str, obj: int | None) -> JsonObject:
        size = culler.frame(picture)
        combos = draws[k].combos if draws is not None else None
        rects: JsonValue = None
        if combos is not None and size is not None:
            rects = [[round(ax[0]), round(ay[0]), round(ax[0] + ax[1] * size[0]), round(ay[0] + ay[1] * size[1])]
                     for ax, ay, _ in combos]  # fmt: skip
        return {"scale": _ms(float(scales.get((obj, picture), 1))), "rects": rects}

    blur: JsonValue = None
    if fx.blur is not None:
        shift = 0
        if fx.blur_at is not None:
            o = observer.units[fx.blur_at[0]].body[fx.blur_at[1]]
            given = cost._int(o, "factor_shift") if isinstance(o, irm.Op) else 0
            shift = cost.SHIFT if fx.blur_at in res.factors else given
        blur = {"width": cost.width(fx.blur[1]), "factor_shift": shift}
    rule = fx.bg_rule or s.rule
    return {
        "placements": [placed(k, x.picture, x.obj) for k, x in enumerate(st.layers)],
        "cross_fade_placements": [placed(len(st.layers) + k, f.new, f.obj) for k, f in enumerate(st.fades)],
        "pass_parameters": {
            "blur": blur,
            "filter_kind": fx.filter,
            "window_style": fx.window[1] if fx.window[0] else None,
            "rule_mask": _h(rule) if rule else None,
            "lights_interval_ms": seen.interval,
        },
    }


def _site(site: Site) -> JsonObject:
    return {"file_hash": _h(site[0]), "src": f"{site[1]:#x}"}


def _ms(v: float) -> float:
    return round(v, 3)


def _h(name: str) -> str:
    return f"{common.fnv1a64(name.encode()):016x}"
