# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 7 over a lowered game (`utsusemi lower --traces`, in `cli.timeline`): the route of every sound the IR plays
(`ir.route`) from the inventory's sound facts and the channel measurements of `utsusemi channels` (its
channels.json: a sound is stored mono where its channels are equal, audio.md section 3), and the mixer simulated
over the planning run (normal play, auto mode) and a skip-mode run of every unit (`ir.mixer`). Writes `route.json`
outside the repository (the routes by the asset's key hash, the degrade stops with their sites) and returns the facts
for timeline.json and the failures."""

from __future__ import annotations

import json
from collections.abc import Mapping
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject, JsonValue
from ..gen import params

if TYPE_CHECKING:
    from ..bgi.resolve import Resolver
    from ..ir import model as ir
    from ..ir import timeline as tl
    from ..ir.mixer import Mixer
    from ..ir.replay import Menu
    from ..ir.route import Route, Sound
    from ..ir.timeline import Pacing

ROUTE_FORMAT = "utsusemi-route/1"
META_SLOT = params.RUNTIME_AUDIO_PARAMS_STREAM_META_BYTES  # a stream decoder's slot for its header and frame index
CLIP_LOADS = params.RUNTIME_AUDIO_PARAMS_CLIP_TAGS  # the runtime's clip load entries (the mixer's clip tags)


def sounds(resolver: Resolver, channels: Path) -> dict[str, Sound]:
    """Each sound's facts by asset (the inventory's frames, rate, loop; mono where the measurement finds the channels
    equal; the sample frames its decode gives, the measurement's, ruling LR-85); a sound the measurement does not cover
    is left out (the routing fails if the IR plays it), one it covers without the decoded length fails."""
    from ..ir.route import RouteError, Sound

    measured = json.loads(common.existing(channels, "channel measurements").read_text(encoding="utf-8"))
    out: dict[str, Sound] = {}
    for e in resolver.by_key.values():
        m = measured.get(e.archive, {}).get("entries", {}).get(e.name) if e.rate else None
        if m is None:
            continue
        if "frames" not in m:
            raise RouteError("a channel measurement without the decoded length (utsusemi channels measures it)")
        channels_of = 1 if m.get("equal") else e.channels
        out[e.key] = Sound(e.frames, e.rate, channels_of, int(m["frames"]), e.loop_start if e.loop else None)
    return out


def uses(units: Mapping[str, ir.Unit]) -> set[tuple[str, str]]:
    """The (op, asset) pairs of every sound the IR plays."""
    from ..ir import model as ir
    from ..ir.route import USES

    return {
        (o.name, a.identity)
        for u in units.values()
        for o in u.ops()
        if o.name in USES and isinstance(a := o["asset"], ir.AssetRef)
    }


def prepare(
    units: Mapping[str, ir.Unit], resolver: Resolver, channels: Path
) -> tuple[dict[str, Route] | None, list[str]]:
    """The routes (None, with the failure, when one cannot be given)."""
    from ..ir import route

    try:
        return route.routes(uses(units), sounds(resolver, channels)), []
    except route.RouteError as e:
        return None, [f"route: {e}"]


def skip_run(
    units: Mapping[str, ir.Unit],
    pacing: Pacing,
    menus: Mapping[str, Menu],
    seen: Mapping[str, Mapping[int, tuple[int, ...]]],
    frames: int,
    mixer: Mixer,
) -> None:
    """Every unit on the clock in skip mode (`frames` per page) with the planning pacing, fed to `mixer`."""
    from ..ir import timeline as tl

    clock = tl.Timeline(units, pacing, menus, skip=frames, seen=seen)
    for name in sorted(units):
        mixer.session()
        for st in clock.run(name, tl.cycling()):
            feed(mixer, units, st)
    mixer.close()


def feed(mixer: Mixer, units: Mapping[str, ir.Unit], st: tl.Step) -> None:
    """One step of a timeline to the mixer (its audio ops)."""
    from ..ir import mixer as mx
    from ..ir import model as ir

    if st.op in mx.OPS:
        o = units[st.unit].body[st.index]
        assert isinstance(o, ir.Op)
        mixer.step(st.unit, o, st.us, st.us_end, st.index)


def _mixed(m: Mixer) -> JsonObject:
    return {
        "sessions": m.sessions,
        "peak": dict(m.peak),
        "degrade_stops": len(m.degrades),
        "degrade_stops_of_tails": sum(1 for d in m.degrades if d.tail),
        "degrade_sites": len({d.site for d in m.degrades}),
        "attack_fade_ins": len(m.attacks),
        "attack_sites": len(set(m.attacks)),
        "rises_from_silence": len(m.rises),  # steep, of a clip already playing: stepped (ruling LR-13; expected 0)
        "rise_sites": len(set(m.rises)),
        "instant_changes": len(m.instants),
        "instant_sites": len(set(m.instants)),
        "steep_ramps": len(m.steeps),
        "steep_ramp_sites": len(set(m.steeps)),
        "failures": len(m.failures),
    }


def finish(out: Path, routes: Mapping[str, Route], normal: Mixer, skip: Mixer) -> tuple[JsonObject, list[str]]:
    """The facts (decision D7; R-6, R-30), `route.json` and the failures of both runs: besides the mixer's, a stream
    whose header and frame index exceed the runtime's decoder slot (`runtime.audio.params.stream_meta_bytes`, ruling
    LR-34) and more clip loads in use at once than the runtime's load entries (`runtime.audio.params.clip_tags`: a
    play beyond them sounds nothing)."""
    from ..ir import route as rt

    paths = ("stream", "clip", "movie")
    loops = [r.loop for r in routes.values() if r.loop is not None]
    metas = {
        a: rt.meta_bytes(_stream_samples(a, r, normal)) for a, r in routes.items() if r.path in ("stream", "movie")
    }
    entries = CLIP_LOADS
    doc: JsonObject = {
        "sounds": len(routes),
        "routes": {p: sum(1 for r in routes.values() if r.path == p) for p in paths},
        "by_use": {
            u: {p: n for p in paths if (n := sum(1 for r in routes.values() if r.use == u and r.path == p))}
            for u in sorted({r.use for r in routes.values()})
        },
        "mono": sum(1 for r in routes.values() if r.channels == 1),
        "stereo": sum(1 for r in routes.values() if r.channels == 2),
        "sas_loops": len(loops),
        "music_loops_as_clips": sum(1 for r in routes.values() if r.use == "MUS_PLAY" and r.path == "clip"),
        "sas_loop_error_max": round(float(max((x.error for x in loops), default=0)), 6),
        # the longest stream's header and frame index, which the runtime's decoder slot holds (ruling LR-34)
        "stream_meta_bytes_most": max(metas.values(), default=0),
        "stream_meta_bytes": META_SLOT,
        "streams_over_meta_slot": sum(1 for n in metas.values() if n > META_SLOT),
        "clip_load_entries": entries,
        "normal": _mixed(normal),
        "skip": _mixed(skip),
    }

    def h(s: str) -> str:
        return f"{common.fnv1a64(s.lower().encode('ascii')):016x}"

    table: dict[str, JsonValue] = {
        f"{common.fnv1a64(a.encode('ascii')):016x}": {
            "use": r.use,
            "path": r.path,
            "format": r.format,
            "channels": r.channels,
            "samples": r.samples,
            "loops": r.loops,
            "clip_bytes": r.clip_bytes,
            "loop": None
            if r.loop is None
            else {"lead": r.loop.lead, "intro": r.loop.intro, "body": r.loop.body, "resampled": r.loop.resampled},
        }
        for a, r in routes.items()
    }
    stops: list[JsonValue] = [
        {"unit": h(d.site.unit), "src": f"{d.site.src:#x}", "family": d.family, "channel": d.channel, "tail": d.tail}
        for d in sorted(set(normal.degrades), key=lambda d: (d.site, d.family, d.channel))
    ]
    with (out / "route.json").open("w", encoding="utf-8") as f:
        body = {"format": ROUTE_FORMAT, "facts": doc, "routes": dict(sorted(table.items())), "degrade": stops}
        common.json_dump(body, f)
    bad = [
        f"route: stream {common.fnv1a64(a.encode('ascii')):016x}: its header and frame index take {n} bytes, above "
        f"the runtime's decoder slot of {META_SLOT} (runtime.audio.params.stream_meta_bytes, ruling LR-34)"
        for a, n in sorted(metas.items())
        if n > META_SLOT
    ]
    bad += [
        f"route: {m.peak['clip_loads']} clip loads in use at once{mode}, above the runtime's {entries} load entries "
        f"(runtime.audio.params.clip_tags)"
        for m, mode in ((normal, ""), (skip, " (skip mode)"))
        if m.peak["clip_loads"] > entries
    ]
    return doc, [*bad, *normal.failures, *(f"{x} (skip mode)" for x in skip.failures)]


def _stream_samples(asset: str, r: Route, normal: Mixer) -> int:
    """A stream's samples at 44.1 kHz: its route's; a movie's audio from the movie's length."""
    from ..ir import route as rt

    if r.path != "movie":
        return r.samples
    ms = Fraction(normal.lengths.get(asset, 0))
    return -(-ms.numerator * rt.RATE // (ms.denominator * 1000))
