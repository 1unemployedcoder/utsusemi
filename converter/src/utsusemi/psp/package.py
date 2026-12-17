# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: docs/design/subsystems/converter.md sections 4-5 (the encoders, the incremental cache,
# reproducible builds), spec/formats.toml `[asset.*]`, `[key.asset]`, render.md sections 2, 5, 8.1, 10, audio.md
# sections 3-4, video.md section 1, ADR-0035; rulings LR-2, LR-4, LR-7, LR-12, LR-144.
"""Pass 11 from the package plan (`ir.plan`, ruling LR-7 item 1): every asset of the plan encoded by its recipe, the
script and the font of its units, laid out by `pack` (docs/design/subsystems/converter.md section 4).

- The bytes of a source asset come from `Sources` (the front end's: the decoded picture of the copy the port shows it
  from, a frame sequence's frames, a sound's PCM, a movie's screen frames and its audio); a derived picture's pixels
  from its sources through its kind (`psp.derived`: a baked masked sprite at its placement, a flipbook's patterns, a
  diffused variant's layer at full level, hard light's two terms at the stored scale; a frame sequence's frames), a
  mask as one grey channel (a picture's `mask::` use its grey, ruling LR-26).
- A picture variant is its picture resampled to the variant's scale on the lattice anchored at the plan's anchor (a
  cropped variant: its region), then `texture.encode`d (8888 where the plan says a pass draws it with no palette, the
  lights' picture failing unless it is one tile: rulings LR-74, LR-87); a clip `records.clip` (a stereo clip's channels
  as two clips, a mono route of a stereo source the channels' mean, rounded down); a stream `mp3.encode` (a looping one
  from its loop start); each sound's header with the play length the plan gives (the timeline's, ruling LR-66); a movie
  its screen frames (its aspect: a band's crop, a stretch or a fit with bars, ADR-0035, ruling LR-144) through
  `movie.encode`, its record's crop byte saying which (`CROP`); a track and a menu `records`' (a menu's labels and
  positions are the port's interface's, ruling LR-7 item 4: zero until that lane gives them).
- The encoding runs in worker processes (`workers`; results gathered in the plan's order, converter.md section 5) and
  each asset's bytes without the ids the pack gives (a clip's partner, a movie's audio) go
  to the incremental cache (`cache`: one file per asset under its `keys` name, the SHA-256 of its kind's encoder
  version, the sources' fingerprint and its recipe; a file present is reused, so a re-conversion encodes only what
  changed, and a change to code an asset's encoding does not reach keeps its file); `pack` reads each back and writes
  the ids in (`with_ids`). A picture's smaller variant follows the level above it (`pack.Asset.follows`: consecutive
  ids, ruling LR-83).
- The script: each unit with its pages (`bytecode.Page`), its seen flags (`bytecode.Seen`) and, where the plan gives
  the unit-block preload plan (`ir.plan.Preloads`), its `PRELOAD`s placed at the blocks' fixed point with its seen reads
  re-indexed (a read before an item stays before the `PRELOAD`s inserted there). The font: the glyphs every page and
  every interface text uses in the pinned faces, with the interface text block and every page's display-list bytes
  (`text`: `uitext`, `textlist`); every unit's costliest frames, render's (the plan's, from pass 10) with the text
  they may draw, checked against one display list (`frames`: `framelist`, ruling LR-54); the save list's strings of
  every unit's `SAVE_INFO` ops (`strings`: `savestrings`, ruling LR-74)."""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import fields, is_dataclass, replace
from pathlib import Path
from typing import Protocol

import numpy as np
import numpy.typing as npt

from ..common import REPO_ROOT, ConverterError, codedigest, lifetime, sha256_file
from ..common.runner import pins
from ..gen import formats as gf
from ..ir import calls
from ..ir import model as ir
from ..ir import plan as pl
from ..ir.layout import Page as LaidPage
from ..ir.target import Face, TargetFacts
from . import atlas, derived, framelist, mp3, records, savestrings, textlist, texture, uilabel, uitext
from . import bytecode as bc
from . import movie as mv
from . import pack as pk
from . import target as tg

Bytes = npt.NDArray[np.uint8]
Pcm = npt.NDArray[np.int16]
HARD_LIGHT = "hard-light"  # `ir.prerender.HARD_LIGHT`
# an option picture's states side by side: as shown, under the cursor, pressed (8841e50a96ff1b7a:405-412)
CHOICE_STATES = 3
NO_IDS = records.Ids(lambda _: 0, lambda _: 0)  # an asset's bytes before the pack gives the ids (`with_ids`)
# a movie record's crop byte by its aspect's mode (formats.toml `[asset.movie]` crop; 2: the stretch of ruling LR-144)
CROP = {"crop": 0, "fit": 1, "stretch": 2}


class PackageError(ConverterError):
    """A plan asset the back end cannot encode: a derived kind it does not know, a source the front end does not
    give, a sound whose channels its route does not take."""


class Sources(Protocol):
    """The front end's decoded assets by source key (picklable: the encoding runs in worker processes)."""

    @property
    def fingerprint(self) -> str:
        """What besides a source key decides the bytes the front end gives (its choices and inputs a key does not
        name): the incremental cache's key holds it."""
        ...

    def picture(self, key: str) -> Bytes:
        """Straight RGBA (h, w, 4) of a source picture, from the copy the port shows it from."""
        ...

    def picture_en(self, key: str) -> Bytes:
        """Straight RGBA of the EN copy's picture of a source picture's name (a choice's option: ruling LR-261)."""
        ...

    def frames(self, key: str) -> tuple[list[Bytes], int]:
        """A frame sequence's frames (straight RGBA) and its rate in frames per second."""
        ...

    def sound(self, key: str) -> tuple[Pcm, int, int | None]:
        """A sound's PCM (samples, channels) int16, its rate and its loop start (sample frames; None: no loop)."""
        ...

    def movie(self, key: str, aspect: pl.Aspect, y4m: Path) -> tuple[int, tuple[int, int]]:
        """A movie's screen frames written as YUV4MPEG2 (`aspect`: its band cropped, stretched, or fitted with bars;
        ADR-0035, ruling LR-144): their count and rate."""
        ...

    def movie_audio(self, key: str) -> tuple[Pcm, int]:
        """A movie's audio: PCM (samples, channels) int16 and its rate."""
        ...


# ---- pixels ----------------------------------------------------------------------------------------------------------


def _parts(identity: str) -> tuple[str, str, str]:
    kind, _, rest = identity.partition(":")
    params, _, source = rest.partition(":")
    return kind, params, source


def pixels(identity: str, sources: Sources, mask: bool = False, place: tuple[int, ...] = ()) -> tuple[list[Bytes], int]:
    """A picture's frames (straight RGBA, or a mask's grey (h, w)) and a flipbook's interval (ms; 0 otherwise) from its
    sources through its kind (see the module text); a diffused variant's and a hard light's are made where they are
    placed (`picture_body`)."""
    kind, params, source = _parts(identity)
    if kind == "src":
        rgba = sources.picture(identity)
        return [rgba[..., 0].copy() if mask else rgba], 0
    if kind == "bake-mask":
        pic, msk = source.split(",src:", 1)
        base = sources.picture(pic)
        grey = sources.picture("src:" + msk)[..., 0]
        return [derived.bake_mask(base, grey, derived.Place(*place))], 0
    if kind == "flipbook":
        n, interval = (int(v) for v in params.split(","))
        (frame,), _ = pixels(source, sources)
        return derived.flipbook_frames(frame, n), interval
    if kind == "mask":  # a picture's mask use, where it is drawn as a picture too (ruling LR-26): its grey
        return pixels(source, sources, mask=True)
    if kind == "gallery":  # a viewer picture of the gallery: its source as the scenes show it (ui.md section 2 Gallery)
        return pixels(source, sources)
    if kind == "choice":  # a choice's option picture: the EN copy's (the owner's decision of 2026-12-12, LR-261)
        return [sources.picture_en(source)], 0
    if kind == "choiceplate":  # an option with no EN picture: our label on the EN pictures' plate (LR-286 (d))
        siblings = [sources.picture_en(s) for s in source.split(",")]
        label = bytes.fromhex(params).decode("utf-8")
        return [uilabel.strip(label, siblings, CHOICE_STATES, tg.verified_fonts())], 0
    raise PackageError(f"a picture of derived kind {kind!r} the back end does not know")


def picture_body(a: pl.Asset, sources: Sources, work: Path) -> bytes:
    """A picture variant's asset (see the module text)."""
    r = a.picture
    assert r is not None
    kind, _, source = _parts(r.source)
    seq_fps = 0
    frame_ms = 0
    premultiplied = False
    if kind == "frames":
        frames, seq_fps = sources.frames(source)
    elif kind == "diffuse":
        seed, strength, layer, pic = derived.diffuse_key(r.source)
        (src,), _ = pixels(pic, sources)
        frames, premultiplied = [derived.diffused(src, layer, seed, strength)], True
    elif kind == HARD_LIGHT:
        (src,), _ = pixels(source, sources)
        placed = texture.place([src], r.scale, r.anchor, region=r.region)
        terms = derived.hard_light(placed.frames[0])
        return _needed(r, texture.encode(replace(placed, frames=terms), indexed=not r.direct)).blob()
    else:
        frames, frame_ms = pixels(r.source, sources, r.mask, r.place)
    placed = texture.place(frames, r.scale, r.anchor, mask=r.mask, region=r.region, premultiplied=premultiplied)
    return _needed(r, texture.encode(placed, frame_ms=frame_ms, seq_fps=seq_fps, indexed=not r.direct)).blob()


def _needed(r: pl.Picture, pic: texture.Picture) -> texture.Picture:
    """The picture as the pass that draws it needs it (`ir.plan.Picture`: a direct one is 8888 by its encoding), a
    lights' picture of more than one tile failing (render_effect.c refuses it, ruling LR-87)."""
    if r.one_tile and pic.tiles != 1:
        raise PackageError(f"a lights picture of {pic.tiles} tiles: render's lights draw one 8888 tile (ruling LR-87)")
    return pic


# ---- sounds and movies -----------------------------------------------------------------------------------------------


def _mono(pcm: Pcm) -> Pcm:
    """The channels' mean, rounded down (a route stores a sound mono where its channels are equal: audio.md 3)."""
    if pcm.shape[1] == 1:
        return pcm
    mean: Pcm = (pcm.astype(np.int32).sum(axis=1, keepdims=True) // pcm.shape[1]).astype(np.int16)
    return mean


def _sound(a: pl.Asset, sources: Sources) -> tuple[Pcm, int, int | None]:
    """A clip's or a stream's PCM in its route's channels (a stereo clip's right channel from its source's), its rate
    and its loop start where its route loops."""
    r = a.route
    assert r is not None
    key = _parts(a.identity)[2] if a.derived == pl.RIGHT else a.identity
    pcm, rate, loop = sources.sound(key)
    if r.channels == 1:
        pcm = _mono(pcm)
    elif pcm.shape[1] != r.channels:
        raise PackageError(f"a sound of {pcm.shape[1]} channels routed as {r.channels}")
    return pcm, rate, loop if r.loops else None


def clip_body(a: pl.Asset, sources: Sources, work: Path) -> bytes:
    """A clip asset without its partner's id (see the module text)."""
    pcm, rate, start = _sound(a, sources)
    return records.clip(pcm[:, a.channel], rate, start, duration_us=a.length_us).blob(NO_IDS)


def stream_body(a: pl.Asset, sources: Sources, work: Path) -> bytes:
    """A stream asset: a sound's, or a movie's audio (see the module text)."""
    if a.derived == pl.AUDIO:
        pcm, rate = sources.movie_audio(_parts(a.identity)[2])
        return mp3.encode(pcm, rate, duration_us=a.length_us).blob()
    pcm, rate, start = _sound(a, sources)
    return mp3.encode(pcm, rate, None if start is None else (start, len(pcm)), duration_us=a.length_us).blob()


def movie_body(a: pl.Asset, sources: Sources, work: Path) -> bytes:
    """A movie asset without its audio's id, its screen frames written into `work` while it encodes (see the module
    text)."""
    assert a.movie is not None
    y4m = work / f"{_digest(a.identity)}.y4m"
    try:
        count, fps = sources.movie(a.identity, a.movie.aspect, y4m)
        psmf = mv.encode(y4m, fps, count).psmf
    finally:
        y4m.unlink(missing_ok=True)
    return records.movie(psmf, count, fps, CROP[a.movie.aspect.mode], a.movie.audio, NO_IDS, a.length_us)


# ---- the cache and the ids -------------------------------------------------------------------------------------------

Body = Callable[[pl.Asset, Sources, Path], bytes]
# each heavy kind's encoding and the pinned tools it runs (the front end's decoders and ours), the longest encodes
# first (wall time only: results by identity)
BODIES: Mapping[str, tuple[Body, tuple[str, ...]]] = {
    "movie": (movie_body, ("ffmpeg", "x264")),
    "stream": (stream_body, ("ffmpeg", "lame")),
    "picture": (picture_body, ()),
    "clip": (clip_body, ("ffmpeg",)),
}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _records(a: object) -> list[codedigest.Root]:
    """The classes of a recipe's records (their code is the encoding's too, should a body use a property of one)."""
    out: set[codedigest.Root] = set()
    todo = [a]
    while todo:
        v = todo.pop()
        if is_dataclass(v) and not isinstance(v, type):
            out.add((type(v).__module__, type(v).__qualname__))
            todo += [getattr(v, f.name) for f in fields(v)]
        elif isinstance(v, (tuple, list)):
            todo += list(v)
    return sorted(out)


def keys(heavy: Sequence[pl.Asset], sources: Sources, root: Path = codedigest.PACKAGE_DIR) -> dict[str, str]:
    """Each heavy asset's cache file name by identity: the SHA-256 of its kind's encoder version, the sources'
    fingerprint and its recipe (its identity names its sources' content: formats.toml `[key.asset]`). The version is
    the code its body, the sources' class and its recipe's records reach in the package's sources at `root`
    (`common.codedigest`), the pins of the tools it runs, `converter/uv.lock` and the interpreter: a change to code the
    encoding does not reach keeps the file."""
    lock = sha256_file(REPO_ROOT / "converter" / "uv.lock")
    pinned = pins()
    source = (type(sources).__module__, type(sources).__qualname__)
    versions: dict[tuple[codedigest.Root, ...], str] = {}
    out = {}
    for a in heavy:
        body, tools = BODIES[a.kind]
        roots = ((__name__, body.__name__), source, *_records(a))
        if roots not in versions:
            parts = [codedigest.digest(roots, root=root), *(f"{t} {pinned[t]}" for t in tools), lock, sys.version]
            versions[roots] = _digest("\n".join(parts))
        out[a.identity] = _digest(f"{versions[roots]}\n{sources.fingerprint}\n{a!r}")
    return out


_WORKER: list[tuple[Sources, Path]] = []  # a worker's sources and cache (`_start`)


def _start(sources: Sources, cache: Path) -> None:
    """A worker's start: the sources and the cache, sent once (not with every job)."""
    _WORKER[:] = [(sources, cache)]


def encode_one(job: tuple[pl.Asset, str]) -> tuple[str, int]:
    """One heavy asset encoded into the cache file its key names (a worker's job, after `_start`): its identity and
    its bytes."""
    a, key = job
    sources, cache = _WORKER[0]
    path = cache / f"{key}.bin"
    if not path.is_file():
        data = BODIES[a.kind][0](a, sources, cache)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
    return a.identity, path.stat().st_size


def with_ids(a: pl.Asset, body: bytes, ids: records.Ids) -> bytes:
    """A cached asset with the ids the pack gives: a clip's partner, a movie's audio."""
    if a.kind == "clip" and a.partner is not None:
        h2 = replace(gf.AssetClip.unpack(body), partner=ids.asset(a.partner))
        return h2.pack() + body[gf.AssetClip.FORMAT.size :]
    if a.kind == "movie" and a.movie is not None:
        h3 = replace(gf.AssetMovie.unpack(body), audio=ids.asset(a.movie.audio))
        return h3.pack() + body[gf.AssetMovie.FORMAT.size :]
    return body


def light(a: pl.Asset) -> Callable[[records.Ids], bytes]:
    """A track's or a menu's encoder (no cache: a few bytes)."""
    if a.track is not None:
        t = a.track
        kf = tuple(records.Keyframe(*k) for k in t.keyframes)
        return lambda ids: records.track(kf, t.props, t.loop, ids)
    buttons = tuple(records.Button(0, f, 0, 0) for f in a.menu)
    return lambda ids: records.menu(buttons)


def assets(plan: pl.Plan, sources: Sources, cache: Path, workers: int = 1) -> list[pk.Asset]:
    """The plan's assets for the pack, the heavy ones encoded into the cache first (see the module text)."""
    cache.mkdir(parents=True, exist_ok=True)
    order = list(BODIES)
    heavy = sorted((a for a in plan.assets if a.kind in BODIES), key=lambda a: order.index(a.kind))
    names = keys(heavy, sources)
    jobs = [(a, names[a.identity]) for a in heavy]
    if workers > 1:
        with lifetime.pool(workers, _start, (sources, cache)) as ex:
            done = dict(ex.map(encode_one, jobs, chunksize=4))
    else:
        _start(sources, cache)
        done = dict(map(encode_one, jobs))
    assert set(done) == {a.identity for a in heavy}
    above = {a.picture.next: a.identity for a in plan.assets if a.picture is not None and a.picture.next is not None}
    out: list[pk.Asset] = []
    for a in plan.assets:
        if a.kind in BODIES:
            make = _cached(a, cache / f"{names[a.identity]}.bin")
            out.append(pk.Asset(a.identity, a.cls, a.kind, make, above.get(a.identity)))
        else:
            out.append(pk.Asset(a.identity, a.cls, a.kind, light(a)))
    return out


def _cached(a: pl.Asset, path: Path) -> Callable[[records.Ids], bytes]:
    return lambda ids: with_ids(a, path.read_bytes(), ids)


# ---- the script and the font -----------------------------------------------------------------------------------------


def page(p: LaidPage) -> bc.Page:
    """A laid-out page as the unit block holds it."""
    return bc.Page(
        p.id,
        p.style,
        p.lang,
        tuple(bc.Glyph(g.face, g.size, g.cp, g.x, g.y, g.flags) for g in p.glyphs),
        tuple(bc.Glyph(g.face, g.size, g.cp, g.x, g.y, g.flags) for g in p.speaker),
    )


def unit_in(u: pl.UnitPlan, unit: ir.Unit | None = None, moved: Sequence[int] | None = None) -> pk.UnitIn:
    """A unit of the script (`unit` and `moved`: the same unit with ops inserted, where each old item now starts; its
    calls' modes marked, `ir.calls`)."""
    reads = u.seen_reads if moved is None else tuple((src, moved[k]) for src, k in u.seen_reads)
    run = calls.mark(unit) if unit is not None else u.unit
    return pk.UnitIn(run, tuple(page(p) for p in u.pages), bc.Seen(u.seen_sites, reads), u.saves)


def script(plan: pl.Plan) -> pk.Script:
    """The plan's script (see the module text)."""
    units = tuple(unit_in(u) for u in plan.units)
    preloads = None
    if plan.preloads is not None:
        hook = plan.preloads

        def preloads(sizes: Mapping[str, int]) -> list[pk.UnitIn]:
            placed, moved = hook(sizes)
            return [unit_in(u, placed.get(u.unit.name), moved.get(u.unit.name)) for u in plan.units]

    return pk.Script(
        units,
        plan.curves,
        plan.characters,
        plan.auto_table,
        plan.speeds,
        plan.skip_frames_per_page,
        plan.pool_floor_blocks,
        preloads=preloads,
        graph=plan.graph,
        entry=plan.entry,
        extra_entry=plan.extra_entry,
        extra_flag=plan.extra_flag,
    )


def _atlas(fonts: dict[Face, Path], pages: Sequence[bc.Page]) -> atlas.Atlas:
    return atlas.build(atlas.used((gl.face, gl.size, gl.cp) for p in pages for gl in (*p.glyphs, *p.speaker)), fonts)


def _font(a: atlas.Atlas) -> pk.Font:
    return pk.Font(a.table(), tuple(a.page_asset(i).blob() for i in range(len(a.pages))), a.glyph_id)


def font(fonts: dict[Face, Path], pages: Sequence[bc.Page]) -> pk.Font:
    """The font pack of the glyphs the pages use, in the pinned faces."""
    return _font(_atlas(fonts, pages))


def text(
    fonts: dict[Face, Path],
    target: TargetFacts,
    units: Sequence[pk.UnitIn],
    names: Sequence[str],
    fading: int,
    saves: Sequence[str] = (),
) -> tuple[pk.Font, bytes, textlist.Pages]:
    """The text side of a package: the font pack of the glyphs the units' pages and the interface texts use (the
    characters' `names`, the save strings `saves` in [text.strings] order: `save_lines`), the interface text block
    (`uitext`) and every page's display-list bytes (`textlist`, `fading`: the most glyphs fading at once)."""
    ui = uitext.pages(target, names, saves)
    pages: list[tuple[str | None, bc.Page]] = [(u.unit.name, p) for u in units for p in u.pages]
    pages += [(None, p) for p in ui]
    a = _atlas(fonts, [p for _, p in pages])
    f = _font(a)
    return f, uitext.block(ui, f.glyph), textlist.measure(pages, a, fading)


def strings(plan: pl.Plan) -> bytes:
    """The save list's strings of every unit's `SAVE_INFO` ops (`savestrings`, ruling LR-74)."""
    return savestrings.block((u.unit.file_hash, u.strings) for u in plan.units)


def save_lines(plan: pl.Plan) -> list[str]:
    """The same strings in the asset's order: the save screen's panel lines (`uitext`)."""
    return savestrings.ordered((u.unit.file_hash, u.strings) for u in plan.units)


def frames(plan: pl.Plan, units: Sequence[pk.UnitIn], pages: textlist.Pages) -> framelist.Checked:
    """Every unit's costliest frames (the plan's, render's) with the text they may draw against one display list
    (`framelist`, ruling LR-54)."""
    return framelist.check(plan.frames, pages, framelist.list_lines(u.unit for u in units))


def build(plan: pl.Plan, sources: Sources, fonts: dict[Face, Path], cache: Path, workers: int = 1) -> pk.Package:
    """The package of a plan (see the module text); a unit whose costliest frame passes one display list fails."""
    from .target import PspTarget

    s = script(plan)
    f, texts, pages = text(fonts, PspTarget(fonts), s.units, plan.names, textlist.fading(plan.speeds), save_lines(plan))
    listed = frames(plan, s.units, pages)
    if listed.over:
        raise PackageError("; ".join(framelist.failures(listed)))
    return pk.build(s, f, assets(plan, sources, cache, workers), texts=texts, strings=strings(plan))
