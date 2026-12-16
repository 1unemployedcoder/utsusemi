# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (pictures, tones and frames built here from numbers, the pinned OFL faces).
"""The package plan, the middle's hand-off to the back end (`ir.plan`, `psp.package`; ruling LR-7 item 1): every asset
a unit names gets one recipe the back end encodes (each kind of picture, clip, stream, movie, track and menu), the
variants link down their chain, the ids the pack gives are written in after the cache, a cached encode gives the
bytes of a clean one, and the unit-block preload hook settles with the seen reads kept before the PRELOADs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from utsusemi.cli import synthpkg
from utsusemi.gen import formats as gf
from utsusemi.gen import ops as g
from utsusemi.ir import blocks
from utsusemi.ir import crop as cr
from utsusemi.ir import model as ir
from utsusemi.ir import plan as pl
from utsusemi.ir import route as rt
from utsusemi.ir.curves import sample
from utsusemi.ir.layout import Page
from utsusemi.ir.linebreak import Glyph
from utsusemi.ir.residency import variant_key
from utsusemi.ir.scale import Region, Stored
from utsusemi.psp import manifest as mf
from utsusemi.psp import pack as pk
from utsusemi.psp import package as pg
from utsusemi.psp import records, texture
from utsusemi.psp import target as tg

H16 = "0123456789abcdef"
A, B, C, F, H, M, S = (f"src:p/{n}:{H16}" for n in "abcfhms")
V, E, L, MU, MV = (f"src:s/{n}:{H16}" for n in ("v", "e", "l", "mu", "mv"))
BAKE, FLIP, SEQ = f"bake-mask:10,20:{B},{M}", f"flipbook:2,100:{F}", f"frames::{S}"
MASKED, HARD = f"mask::{A}", f"hard-light::{H}"  # an OBJ_MASK of a picture also drawn (ruling LR-26)
DIFFUSED, DIFFUSED_C = (f"diffuse:0000000000000007,24,bg:{k}" for k in (A, C))
TRACK, MENU = "track:x:", "menu:test:"
C_REGION = (4, 2, 40, 30)  # C's crop chain crops its level 0 (ruling LR-51)
C0 = cr.key(C, C_REGION, 0)
AUTO = gf.SCRIPT_HEADER_AUTO_TABLE_ENTRIES
PICTURES = {"BG_SEQ": SEQ, "OBJ_SET": BAKE, "OBJ_XFADE": FLIP, "BG_": A}
SOUNDS = {"MSG": V, "VOICE_PLAY": V, "SE_PLAY": E, "MUS_PLAY": L, "MOVIE": MV}
# the timeline's play lengths (ms; the inventory's frames / rate): V, E and MU a few frames past their decoded samples
LENGTHS = {
    V: Fraction(11032 * 1000, 44100),
    E: Fraction(5513 * 1000, 22050),
    L: Fraction(11025 * 1000, 44100),
    MU: Fraction(11030 * 1000, 44100),
    MV: Fraction(16075, 100),  # its container plays past its 4 frames at 25 fps (ruling LR-87)
}


def asset(op: str, o: g.Operand) -> ir.Value:
    """The identity each asset operand of the every-op unit names (one of each kind)."""
    if op in synthpkg.BLOCK_OPS:
        return ir.AssetRef(ir.unit_block(synthpkg.CALLEE))
    if o.name == "mask":
        return ir.AssetRef(MASKED if op == "OBJ_MASK" else M)
    if o.ref == "picture":
        return ir.AssetRef(next((v for k, v in PICTURES.items() if op.startswith(k)), A))
    return ir.AssetRef({"track": TRACK, "menu": MENU}.get(o.ref) or SOUNDS[op])


class Fake:
    """Synthetic sources (`psp.package.Sources`): numbers only; the aspect each movie was asked for (`aspects`)."""

    fingerprint = "synthetic"
    aspects: dict[str, object] = {}  # noqa: RUF012 - the record of every instance's calls, read by the tests

    def picture(self, key: str) -> np.ndarray:
        w, h = {M: (128, 96), F: (80, 30)}.get(key, (64, 48))
        y, x = np.mgrid[0:h, 0:w]
        seed = sum(key.encode())
        rgba = np.stack([(x * 7 + seed) % 256, (y * 5 + seed) % 256, (x + y) % 256, (x * 3 + y) % 256], -1)
        return rgba.astype(np.uint8)

    def picture_en(self, key: str) -> np.ndarray:
        return self.picture(key)

    def frames(self, key: str) -> tuple[list[np.ndarray], int]:
        return [self.picture(key) // (k + 1) for k in range(3)], 15

    def sound(self, key: str) -> tuple[np.ndarray, int, int | None]:
        rate, channels, loop = {E: (22050, 2, None), L: (44100, 1, 3000)}.get(key, (44100, 1, None))
        t = np.arange(rate // 4)
        tone = np.round(np.sin(2 * np.pi * (300 + 50 * np.arange(channels)) * t[:, None] / rate) * 5000)
        return tone.astype(np.int16), rate, loop

    def movie(self, key: str, aspect: pl.Aspect, y4m: Path) -> tuple[int, tuple[int, int]]:
        from utsusemi.psp import movie

        Fake.aspects[key] = aspect
        return movie.y4m(y4m, synthpkg._frames(4), (25, 1)), (25, 1)

    def movie_audio(self, key: str) -> tuple[np.ndarray, int]:
        return self.sound(E)[0], 48000


def _route(use: str, path: str, channels: int, loops: bool = False) -> rt.Route:
    n = 11025 if path == "clip" else 44100
    if not loops:
        return rt.Route(use, path, "adpcm" if path == "clip" else "mp3", channels, n, False, rt.clip_bytes(n))
    lp = rt.align(3000, n - 3000)
    return rt.Route(use, path, "adpcm", channels, n, True, rt.clip_bytes(lp.lead + lp.intro + lp.resampled), lp)


def _stored(p: str, *chain: Fraction, regions: tuple[Region | None, ...] = ()) -> tuple[str, Stored]:
    return p, Stored(p, chain[0], tuple(chain), chain[0], chain[-1], regions)


def make_plan(preloads: pl.Preloads | None = None, rename: bool = True) -> pl.Plan:
    main = synthpkg.every_op_unit(asset=asset)
    extra_ops = (
        ir.op("OBJ_SET", 1, obj=3, asset=ir.AssetRef(HARD), x=0, y=0, scale=1 << 16, angle=0, origin_x=8,
              origin_y=4, opacity=255, key=16, blend=int(g.Blend.HARD_LIGHT), fade=0, flags=0, stop=0, stop_new=0,
              free=0, start=0),
        ir.op("MUS_PLAY", 2, ch=0, asset=ir.AssetRef(MU), volume=256, fade=0),
        ir.op("OBJ_SET", 3, obj=4, asset=ir.AssetRef(C), x=0, y=0, scale=1 << 16, angle=0, origin_x=0, origin_y=0,
              opacity=255, key=17, blend=0, fade=0, flags=0, stop=0, stop_new=0, free=0, start=0),
        ir.op("PRELOAD", 4, asset=ir.AssetRef(C0), deadline=0, flags=int(g.PreloadFlags.PIN_UNTIL_USED)),
        ir.op("END", 5),
    )  # fmt: skip
    extra = ir.Unit(
        "extra",
        H16,
        extra_ops,
        pairs=(ir.Pair(ir.AssetRef(A), ir.AssetRef(C), 0),),
        variants=(
            ir.Variant(ir.AssetRef(A), 0, ir.AssetRef(DIFFUSED)),
            ir.Variant(ir.AssetRef(C), 0, ir.AssetRef(DIFFUSED_C)),
        ),
    )
    callee = ir.Unit(synthpkg.CALLEE, H16, (ir.op("RET", 0),))
    units = [main, extra, callee]
    stored = dict(
        [
            _stored(A, Fraction(2), Fraction(1), Fraction(1, 2), regions=(None, (2, 2, 20, 16), None)),
            _stored(BAKE, Fraction(1)),
            _stored(FLIP, Fraction(1)),
            _stored(SEQ, Fraction(1, 2)),
            _stored(HARD, Fraction(1, 2)),
            _stored(M, Fraction(1)),
            _stored(C, Fraction(1), Fraction(1, 2), regions=(C_REGION, None)),  # its level 0 cropped (ruling LR-51)
        ]
    )
    routes = {
        V: _route("VOICE_PLAY", "clip", 1),
        E: _route("SE_PLAY", "clip", 2),
        L: _route("MUS_PLAY", "clip", 1, loops=True),
        MU: _route("MUS_PLAY", "stream", 1),
        MV: rt.Route("MOVIE", "movie", "mp3", 2, 0, False),
    }
    pictures, unsized = pl.pictures(units, stored, lambda k: "obj" if "bake" in k else "fx")
    if rename:
        top = pl.level0(units, stored)
        main, extra, callee = (pl.renamed(u, top) for u in units)
    track = pl.Track(int(g.TweenProps.X), None, ((0, 0, 0, 1 << 16, 256, 0, "curve:a"), (500, 16, 0, 1 << 16, 256, 0,
                                                                                          "curve:b")))  # fmt: skip
    others = pl.others(pl.named(units), {TRACK: track}, {MENU: (3, 4)})
    sounds = pl.sounds(routes, lambda k: "voice" if k == V else "se", lambda _: None, LENGTHS)
    glyphs = tuple(Glyph("latin", "body", ord(c), 9 * i, 20) for i, c in enumerate("Plan"))
    pages = (
        Page(synthpkg.PAGE_IDS[0], "adv", "en", glyphs),
        Page(synthpkg.PAGE_IDS[1], "nvl", "en", glyphs[:2]),
        *(Page(i, "choice", "en", glyphs[:2]) for i in synthpkg.CHOICE_IDS),
    )
    call = next(i for i, it in enumerate(main.body) if isinstance(it, ir.Op) and it.name == "CALL")
    seen = synthpkg.seen_of(main, ((0xFFF, call),))
    curves = (
        sample("curve:a", lambda u: u * u),
        sample("curve:b", lambda u: u),
        sample(synthpkg.EASE, lambda u: u * u * (3 - 2 * u)),
    )
    return pl.Plan(
        (
            pl.UnitPlan(main, pages, seen.sites, seen.reads),
            pl.UnitPlan(extra, ()),
            pl.UnitPlan(callee, ()),
        ),
        tuple(sorted([*pictures, *sounds, *others], key=lambda a: a.identity)),
        curves,
        pl.characters(2),
        pl.auto_us([Fraction(45 * (4 - w), 2) if w < 5 else Fraction(9, 5) for w in range(AUTO)]),
        ((30000, 150000, 400000),),
        2,
        1000,
        preloads,
        tuple(unsized),
        entry=main.name,
    )


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[pl.Plan, pk.Package, Path]:
    plan = make_plan()
    cache = tmp_path_factory.mktemp("cache")
    package = pg.build(plan, Fake(), tg.verified_fonts(), cache)
    out = tmp_path_factory.mktemp("package")
    mf.write(out, package, {}, "digest")  # written, read back, re-read: INV-DATA-2, INV-MEM-6, INV-AUD-4
    return plan, package, cache


def _blob(package: pk.Package, identity: str) -> bytes:
    aid = next(a for a, i in package.identities.items() if i == identity)
    cls, idx = aid >> pk.SHIFT, aid & ((1 << pk.SHIFT) - 1)
    for data in package.files.values():
        h = gf.PackHeader.unpack(data)
        if h.class_ == cls and h.asset_first <= idx < h.asset_first + h.asset_count:
            e = gf.PackIndexEntry.unpack(data, h.index_offset + pk.ENTRY * (idx - h.asset_first))
            at = h.data_offset + e.sector * pk.SECTOR
            return data[at : at + e.size]
    raise AssertionError("no such asset")


def _id(package: pk.Package, identity: str) -> int:
    return next(a for a, i in package.identities.items() if i == identity)


def test_a_picture_a_pass_draws_with_no_palette_is_marked_8888() -> None:
    """Rulings LR-74, LR-87: the plan marks `direct` (stored 8888) every level of a hard-light picture and of
    `PARTICLES`' light picture, the light picture `one_tile` too, and no other picture (seeded: either not marked)."""
    plan = make_plan()
    lit = {
        o["picture"].identity
        for u in plan.units
        for o in u.unit.ops()
        if o.name == "PARTICLES" and isinstance(o["picture"], ir.AssetRef)
    }
    pics = {a.identity: a.picture for a in plan.assets if a.picture is not None}
    lights = [p for p in pics.values() if p.source in lit]
    assert lights and all(p.direct and p.one_tile for p in lights), "the lights' picture not stored 8888"
    hard = [p for p in pics.values() if p.source == HARD]
    assert hard and all(p.direct and not p.one_tile for p in hard), "a hard-light picture not stored 8888"
    others = [p for p in pics.values() if p.source not in lit and p.source != HARD]
    assert others and not any(p.direct or p.one_tile for p in others)


def test_every_named_asset_has_one_recipe_and_the_plan_says_what_it_cannot_hand_over() -> None:
    """`ir.plan.check`: an asset a unit names with no recipe, or two recipes for one identity, is listed (seeds: a
    check that forgets the PRELOADs' assets or the tables' pictures fails here)."""
    plan = make_plan()
    assert pl.check(plan) == [] and plan.unsized == (MASKED,)  # no stored scale: canvas scale, listed
    kinds = {a.identity: (a.cls, a.kind) for a in plan.assets}
    assert kinds[variant_key(A, 2)] == ("fx", "picture") and kinds[cr.key(A, (2, 2, 20, 16), 1)] == ("fx", "picture")
    assert kinds[f"clip-r::{E}"] == ("se", "clip") and kinds[f"audio::{MV}"] == ("movie", "stream")
    assert (kinds[TRACK], kinds[MENU], kinds[MV]) == (("fx", "track"), ("ui", "menu"), ("movie", "movie"))


def test_a_plan_whose_new_game_root_is_no_unit_fails_the_check() -> None:
    """The header's entry (ruling LR-134): the plan names the unit a new game starts at, and a root that is none of
    its units is listed (the pack would have no unit to write)."""
    plan = make_plan()
    for entry in ("", "unit:none"):
        bad = pl.check(replace(plan, entry=entry))
        assert len(bad) == 1 and "new-game root is no unit" in bad[0]


def test_a_plan_whose_titles_extra_root_is_no_unit_fails_the_check() -> None:
    """The header's extra entry (ruling LR-210): none named passes; a unit of the plan passes; a root that is none of
    its units is listed."""
    plan = make_plan()
    assert pl.check(replace(plan, extra_entry=plan.entry, extra_flag=101)) == []
    bad = pl.check(replace(plan, extra_entry="unit:none", extra_flag=101))
    assert len(bad) == 1 and "extra root is no unit" in bad[0], "a title extra root outside the plan passes"


def test_a_plan_without_a_named_asset_or_with_two_recipes_fails_the_check() -> None:
    plan = make_plan()
    rest = tuple(a for a in plan.assets if a.identity not in (DIFFUSED, f"audio::{MV}"))
    bad = pl.check(replace(plan, assets=rest))
    assert len(bad) == 1 and "has no recipe" in bad[0]  # the variant table's picture; a movie's audio is no operand
    twice = pl.check(replace(plan, assets=(*plan.assets, plan.assets[0])))
    assert any("has 2 recipes" in b for b in twice)


def test_a_crop_chain_cropped_at_level_0_is_named_by_its_crop_key_wherever_the_units_name_it(
    built: tuple[pl.Plan, pk.Package, Path],
) -> None:
    """Ruling LR-51 (LR-27's naming gap): a crop chain whose level 0 is cropped stores no whole picture, so the ops, the
    pair and variant tables and the saves name the chain by level 0's crop key, the key pass 9's PRELOADs name; the
    pack holds every reference (INV-DATA-2) and level 0 carries its region's offset in the full picture. The seed
    (R15): the plan of the units as the passes leave them names the picture, which no asset holds."""
    plan, package, _ = built
    extra = next(u.unit for u in plan.units if u.unit.name == "extra")
    named = [o["asset"] for o in extra.ops() if o.name == "PRELOAD" or (o.name == "OBJ_SET" and o["obj"] == 4)]
    assert named == [ir.AssetRef(C0)] * 2  # the object's and pass 9's PRELOAD's: one key
    assert [p.new for p in extra.pairs] == [ir.AssetRef(C0)]
    assert [v.asset for v in extra.variants] == [ir.AssetRef(C0), ir.AssetRef(A)]  # re-sorted by the new key
    assert pl.level0([u.unit for u in plan.units], {}) == {}  # no stored crop: the picture's own key
    top = gf.AssetPicture.unpack(_blob(package, C0))
    assert (top.full_w, top.full_h) == (64 * 3 // 8, 48 * 3 // 8) and top.crop_x > 0 and top.w < top.full_w  # a crop
    assert _id(package, variant_key(C, 1)) == _id(package, C0) + 1 and C not in package.identities.values()
    raw = make_plan(rename=False)
    assert pl.check(raw) == [f"plan: asset {pl._h(C)}, which a unit names, has no recipe"], (
        "plan: a picture named by its source key where its chain's level 0 is cropped is held"
    )


def test_the_package_of_a_plan_encodes_every_kind_by_its_recipe(built: tuple[pl.Plan, pk.Package, Path]) -> None:
    """Each picture variant's next smaller one takes the next id, a crop chain's level holds its region, a mask is I8, a
    hard-light asset its two terms, a flipbook its patterns and interval, a frame sequence its rate, a stereo clip its
    right channel, a movie its audio, a menu its flags (seeds: the ids left zero, the crop's region dropped, the mask
    as 8888 or inverted, or the right channel's samples the left's fail here)."""
    plan, package, _ = built
    top = gf.AssetPicture.unpack(_blob(package, A))
    crop = gf.AssetPicture.unpack(_blob(package, cr.key(A, (2, 2, 20, 16), 1)))  # level 1: its crop chain's region
    assert _id(package, cr.key(A, (2, 2, 20, 16), 1)) == _id(package, A) + 1
    assert _id(package, variant_key(A, 2)) == _id(package, A) + 2
    assert (crop.stored_scale, crop.full_w) == (1 << 16, top.full_w // 2) and crop.w < top.w // 2  # its region only
    r = next(a.picture for a in plan.assets if a.identity == M)
    assert r is not None
    mask, (grey,) = texture.decode(_blob(package, M))
    as_is = texture.place([Fake().picture(M)[..., 0]], r.scale, r.anchor, mask=True).frames[0]
    assert mask.format == texture.FORMAT_I8 and np.array_equal(grey, as_is), (
        "rule mask polarity: a rule mask's texels are not its picture's byte, the m of A-17 5.2's ramp (ruling LR-67)"
    )
    assert gf.AssetPicture.unpack(_blob(package, MASKED)).format == texture.FORMAT_I8
    assert gf.AssetPicture.unpack(_blob(package, HARD)).frames == 2
    flip = gf.AssetPicture.unpack(_blob(package, FLIP))
    assert (flip.frames, flip.frame_ms) == (2, 100)
    assert gf.AssetPicture.unpack(_blob(package, SEQ)).seq_fps == 15
    diffused = gf.AssetPicture.unpack(_blob(package, DIFFUSED))
    assert (diffused.full_w, diffused.full_h) == (480, 360)
    left, right = _blob(package, E), _blob(package, f"clip-r::{E}")
    assert gf.AssetClip.unpack(left).partner == _id(package, f"clip-r::{E}")
    assert left[gf.AssetClip.FORMAT.size :] != right[gf.AssetClip.FORMAT.size :]
    assert gf.AssetClip.unpack(_blob(package, L)).loop_start_block != records.NO_LOOP
    assert gf.AssetMovie.unpack(_blob(package, MV)).audio == _id(package, f"audio::{MV}")
    menu = _blob(package, MENU)
    assert [gf.AssetMenuItem.unpack(menu, 16 + 16 * i).enable_gflag for i in range(2)] == [3, 4]


def test_each_sound_plays_for_the_timelines_length(built: tuple[pl.Plan, pk.Package, Path]) -> None:
    """Ruling LR-66: a clip's and a stream's header carry the play length the timeline paces in whole us (`ir.clock.us`
    of the inventory's frames / rate), not their decoded samples' (E's source decodes 5 512 of its 5 513 frames, V's
    and MU's 11 025 of 11 032 and 11 030); a stereo clip's right channel and a movie's audio stream carry their sound's
    and movie's, and so does the movie's own header (ruling LR-87: its container's duration, which the session waits on,
    not its frames / fps); a sound the timeline has no length for fails the plan, a movie record without a length
    fails its writer."""
    _, package, _ = built
    clip = {k: gf.AssetClip.unpack(_blob(package, k)).duration_us for k in (V, E, f"clip-r::{E}")}
    assert clip == {V: 250_159, E: 250_023, f"clip-r::{E}": 250_023}
    stream = {k: gf.AssetStream.unpack(_blob(package, k)).duration_us for k in (MU, f"audio::{MV}")}
    assert stream == {MU: 250_114, f"audio::{MV}": 160_750}
    movie = gf.AssetMovie.unpack(_blob(package, MV))
    assert movie.duration_us == 160_750 and movie.frames * 1_000_000 * movie.fps_den == 160_000 * movie.fps_num
    with pytest.raises(records.RecordError, match="a movie of 0 us"):
        records.movie(b"", 1, (25, 1), 0, "a", pg.NO_IDS, 0)
    with pytest.raises(pl.PlanError, match="without its play length"):
        pl.sounds({V: _route("VOICE_PLAY", "clip", 1)}, lambda _: "voice", lambda _: None, {})


def test_a_movie_the_owner_has_not_reviewed_is_cropped_to_its_middle_band(
    built: tuple[pl.Plan, pk.Package, Path],
) -> None:
    """Ruling LR-144 (the owner's decision of 2026-12-07, PLAN.md): a 4:3 movie fills the 16:9 screen with the crop of
    its frame's middle band unless the owner chose otherwise at the framing review: its record says crop (0), and its
    frames are asked for the middle band's crop (red before LR-144: fit with bars, 1)."""
    _, package, _ = built
    assert gf.AssetMovie.unpack(_blob(package, MV)).crop == 0, "an unreviewed movie is not cropped"
    assert Fake.aspects[MV] == pl.Aspect("crop", None), "its frames are not the middle band's crop"


def test_the_owners_aspect_reaches_the_record_and_one_the_encoder_cannot_make_fails_the_plan() -> None:
    """ADR-0035, ruling LR-144: the owner's aspect per movie (a band's crop, a stretch, a fit with bars) is the movie's
    recipe and its record's crop byte (0 crop, 1 fit, 2 stretch); an aspect of no known mode, a band with a stretch or a
    fit, an odd band (the 4:2:0 chroma grid) or one past the frame's last whole band fails the plan."""
    route = {MV: rt.Route("MOVIE", "movie", "mp3", 2, 0, False)}
    chosen = {"crop": pl.Aspect("crop", 40), "stretch": pl.Aspect("stretch"), "fit": pl.Aspect("fit")}

    def owner(aspect: pl.Aspect) -> Callable[[str], pl.Aspect]:
        return lambda _: aspect

    for mode, aspect in chosen.items():
        movie = next(a for a in pl.sounds(route, lambda _: "x", owner(aspect), LENGTHS) if a.kind == "movie")
        assert movie.movie == pl.Movie(aspect, f"audio::{MV}")
        assert pg.CROP[mode] == {"crop": 0, "fit": 1, "stretch": 2}[mode]
    assert pl.BAND_MAX == 234  # (960 - 725) source rows, the even row at or below
    bad = [pl.Aspect("zoom"), pl.Aspect("stretch", 0), pl.Aspect("fit", 2), pl.Aspect("crop", 41),
           pl.Aspect("crop", -2), pl.Aspect("crop", pl.BAND_MAX + 2)]  # fmt: skip
    for aspect in bad:
        with pytest.raises(pl.PlanError, match=r"movie [0-9a-f]{16}: an? "):
            pl.sounds(route, lambda _: "x", owner(aspect), LENGTHS)
    assert pl.Aspect("crop", pl.BAND_MAX).problem() is None and pl.Aspect("crop", 0).problem() is None


def test_a_cached_encode_gives_the_bytes_of_a_clean_one(
    built: tuple[pl.Plan, pk.Package, Path], tmp_path: Path
) -> None:
    """converter.md section 4: a re-conversion takes what the cache holds; the bytes equal a clean encode's (T-REPRO's
    cache clause; seed: a cache keyed without the recipe, so a changed recipe reuses a stale file, fails here)."""
    plan, package, cache = built
    fonts = tg.verified_fonts()
    assert pg.build(plan, Fake(), fonts, cache).files == package.files  # every file a cache hit
    assert pg.build(plan, Fake(), fonts, tmp_path / "clean").files == package.files
    assert pg.build(plan, Fake(), fonts, tmp_path / "two", workers=2).files == package.files  # in workers
    a = next(x for x in plan.assets if x.identity == A)
    assert a.picture is not None
    other = replace(a, picture=replace(a.picture, anchor=(1, 1)))
    assert pg.keys([other], Fake())[A] != pg.keys([a], Fake())[A]  # another recipe, another file
    elsewhere = Fake()
    elsewhere.fingerprint = "other"  # the sources' choices a key does not name (the copy a picture is shown from)
    assert pg.keys([a], elsewhere)[A] != pg.keys([a], Fake())[A]


def test_the_unit_block_preload_hook_settles_and_keeps_the_seen_reads_before_its_preloads(
    built: tuple[pl.Plan, pk.Package, Path],
) -> None:
    """Ruling LR-12: the plan's hook places a PRELOAD of the callee's block before the CALL given the blocks' sizes; the
    pack iterates to the fixed point, and a seen read that stood before the CALL stays before the PRELOAD (seed: reads
    not re-indexed fail here)."""

    def hook(sizes: object) -> tuple[dict[str, ir.Unit], dict[str, list[int]]]:
        assert isinstance(sizes, dict)
        out = {}
        moved = {}
        for u in make_plan().units:
            body: list[ir.Item] = []
            where: list[int] = []
            for it in u.unit.body:
                where.append(len(body))
                if isinstance(it, ir.Op) and it.name == "CALL":
                    block = ir.unit_block(synthpkg.CALLEE)
                    body.append(ir.op("PRELOAD", None, asset=ir.AssetRef(block), deadline=sizes[synthpkg.CALLEE] // 99,
                                      flags=int(g.PreloadFlags.PIN_UNTIL_USED)))  # fmt: skip
                body.append(it)
            where.append(len(body))
            out[u.unit.name] = ir.Unit(u.unit.name, u.unit.revision, tuple(body), u.unit.pairs, u.unit.variants)
            moved[u.unit.name] = where
        return out, moved

    plan = make_plan(hook)
    s = pg.script(plan)
    placed = s.preloads(dict.fromkeys((u.unit.name for u in plan.units), 4096)) if s.preloads else []
    main = next(u for u in placed if u.unit.name == "synthetic")
    pre = next(i for i, it in enumerate(main.unit.body) if isinstance(it, ir.Op) and it.name == "PRELOAD")
    assert (0xFFF, pre) in main.seen.reads  # the read before the CALL now stands before its PRELOAD
    old = next(u for u in plan.units if u.unit.name == "synthetic")
    later = [(src, k) for src, k in old.seen_reads if k > pre]
    assert later and [(src, k + 1) for src, k in later] == [r for r in main.seen.reads if r[1] > pre + 1]
    package = pg.build(plan, Fake(), tg.verified_fonts(), built[2])  # the fixed point; every asset cached
    assert package.files != built[1].files and package.files["script00.usp"] != built[1].files["script00.usp"]


def test_pass_9s_unit_block_hook_settles_through_the_packs_fixed_point(built: tuple[pl.Plan, pk.Package, Path]) -> None:
    """Pass 9's hook (`ir.blocks`, ruling LR-7) at the pack's fixed point: the callee's PRELOAD goes before the lead-in
    item its block's size allows (1 s before the CALL: ample), with its deadline, the seen read before the CALL stays
    before the CALL, and the package records each block's arena bytes, which the price reads."""
    main = make_plan().units[0]
    call = next(i for i, it in enumerate(main.unit.body) if isinstance(it, ir.Op) and it.name == "CALL")
    step = blocks.Step(0, call - 1, 0, 1_000_000, blocks.capacity(1_000_000, 0))
    use = blocks.Use(0, main.unit.name, call, 1, 1_000_000, synthpkg.CALLEE, (step,))
    plan_blocks = blocks.Blocks((use,), ((),), {})
    plan = make_plan(plan_blocks.hook({u.unit.name: u.unit for u in make_plan().units}))
    package = pg.build(plan, Fake(), tg.verified_fonts(), built[2])  # every asset cached
    s = pg.script(plan)
    assert s.preloads is not None
    placed = {u.unit.name: u for u in s.preloads(package.arena)}
    body = placed[main.unit.name].unit.body
    o = body[call - 1]
    assert isinstance(o, ir.Op) and o.name == "PRELOAD" and o["asset"] == ir.AssetRef(ir.unit_block(synthpkg.CALLEE))
    nxt = body[call + 1]
    assert o["deadline"] == 1000 and isinstance(nxt, ir.Op) and nxt.name == "CALL"
    assert (0xFFF, call + 1) in placed[main.unit.name].seen.reads  # the read before the CALL follows it
    facts, bad = plan_blocks.check(package.arena)
    assert bad == [] and facts["preloads"] == 1 and facts["stalls"] == 0
    assert set(package.arena) == {u.unit.name for u in plan.units} and all(
        b % 2048 == 0 for b in package.arena.values()
    )


def test_the_plan_states_its_saves_and_its_speed_tables_fades() -> None:
    """Rulings LR-35 and LR-29: the plan's facts count the resumable and CALL sites and the keys the units add for
    their saves, and state the longest glyph fade, the shortest interval of a fading speed and the most glyphs fading
    at once; a speed that fades with no interval (a whole page at once) fails (seeded)."""
    from utsusemi.cli import plan as cplan

    plan = replace(make_plan(), speeds=((30000, 150000, 400000), (5000, 150000, 40000), (0, 0, 0)))
    doc = cplan.facts(plan)
    assert doc["speeds"] == {"fade_ms_most": 150, "fading_interval_ms_least": 5, "glyphs_fading_most": 30}
    saves = doc["saves"]
    assert isinstance(saves, dict) and saves["call_sites"] == 1 and saves["keys_added"] == 0
    assert cplan.speed_check(plan.speeds) == []
    assert cplan.speed_check(((0, 150000, 0),)) == [
        "plan: typing speed 0 fades its glyphs in with no interval between them (ruling LR-29)"
    ], "a speed fading a whole page at once passes"


def test_a_mask_key_decodes_its_source_as_one_grey_channel() -> None:
    """Ruling LR-26: `mask::<key>`, a picture's mask use, is its source's grey (the first channel, as a mask's)."""
    (grey,), interval = pg.pixels(f"mask::{A}", Fake())
    assert interval == 0 and np.array_equal(grey, Fake().picture(A)[..., 0]), (
        "package: a mask key's pixels are its grey"
    )


def test_a_picture_drawn_as_a_background_more_often_is_anchored_at_its_corner() -> None:
    """Ruling LR-84 (render.md section 10): a background op draws its picture from its top-left corner, so it counts
    as origin (0, 0) among the picture's draws; a picture of a cross-fade pair keeps its object ops' origin (the pair's
    lattice). The header records the anchor, so the runtime places either draw exactly; the choice puts the most draws
    on the pixel grid. Seeds: the background ops not counted (the object's origin wins), or counted for a paired
    picture."""

    def obj(src: int, asset: str) -> ir.Op:
        return ir.op("OBJ_SET", src, obj=1, asset=ir.AssetRef(asset), x=3840, y=5754, scale=1 << 16, angle=0,
                     origin_x=3840, origin_y=5754, opacity=255, key=16, blend=0, fade=0, flags=0, stop=0, stop_new=0,
                     free=0, start=0)  # fmt: skip

    bg = [ir.op("BG_SET", 10 + k, asset=ir.AssetRef(A)) for k in range(2)]
    unit = ir.Unit("u", H16, (obj(1, A), *bg, obj(2, B), ir.op("END", 20)))
    at, several = pl.anchors([unit])
    assert at[A] == (0, 0) and at[B] == (3840, 5754) and several == {A: 2}
    paired, _ = pl.anchors([unit], {A})
    assert paired[A] == (3840, 5754)


def test_a_magnify_rectangle_the_copy_cannot_hold_fails() -> None:
    """Ruling LR-85 (spec/vram.toml magnify_stride_px, magnify_rows): a rectangle of w x h canvas pixels straddles
    ceil(w) + 1 columns and ceil(h) + 1 rows at a fractional offset; seeds: one row too many, one column too many."""

    def mag(w: int, h: int) -> ir.Unit:
        op = ir.op("MAGNIFY", 7, x=0, y=0, w=w, h=h, level=256, time=0)
        return ir.Unit("m", H16, (op, ir.op("END", 8)))

    room = (160, 114)
    assert pl.magnify([mag(159 * 16, 113 * 16)], room) == []
    assert pl.magnify([mag(150 * 16, 112 * 16 + 8)], room) == []  # 112.5 rows: 114 straddled
    tall = pl.magnify([mag(150 * 16, 113 * 16 + 1)], room)
    assert len(tall) == 1 and "straddles more than the magnify copy's 160 x 114" in tall[0]
    assert len(pl.magnify([mag(159 * 16 + 1, 100 * 16)], room)) == 1
