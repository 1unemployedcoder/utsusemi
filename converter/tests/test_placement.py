# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 4's placement check (utsusemi.ir.placement) on synthetic placements and units: the chosen picture of
another size fits where its part on the canvas equals the laid-out picture's within the extent tolerance (a spill
over the scene or a gap is a misfit, a difference off the canvas is not), a motion is checked at its ends and where
an edge meets a canvas border, a rotated or scrolling placement or a converter-made asset is never compared, and
the timeline feeds it every placement it shows (a staged op when its batch applies, a transition's clear dropping
the staged moves of the objects it frees); pictures.json lists a misfit for review (`placement`)."""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import pytest

from utsusemi.bgi import picture_sources as ps
from utsusemi.bgi import profile_schema
from utsusemi.common import ConverterError, name_hash
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import placement as pl
from utsusemi.ir import timeline as tl

ONE = pl.ONE
W, H = pl.CANVAS  # px
PIC, OTHER = ir.AssetRef("src:p/a:0"), ir.AssetRef("src:p/b:0")
PACE = tl.Pacing({}, Fraction(45))


def at(x: int, y: int, scale: int = ONE, angle: int = 0, ox: int = 0, oy: int = 0) -> pl.Place:
    return pl.Place(x, y, scale, angle, ox, oy)


def test_the_chosen_picture_fits_where_its_part_on_the_canvas_is_the_laid_out_ones() -> None:
    """A source pixel is 6 px at scale one (16 subpixels x 3/8). A wider chosen picture inside the canvas spills
    over the scene beside the laid-out one, a narrower one leaves a gap: misfits. A difference beyond a canvas
    border is not seen (the 1281- and 1280-pixel wide screens: the laid-out picture 0.375 canvas px past the right
    border, the chosen one ending on it); a difference within the tolerance (half a canvas pixel) fits."""
    assert pl.edges(at(160, 320, ox=16), (10, 20)) == tuple(Fraction(v) for v in (144, 320, 204, 440))
    screen = pl.Sizes((1281, 6320), (1280, 6320))
    assert pl.fits(at(0, 5568), at(0, 5568), screen) is None
    assert pl.fits(at(0, 5568), at(0, -41280), screen) is None  # scrolled up through the canvas
    button = pl.Sizes((100, 40), (120, 40))
    assert pl.fits(at(800, 800), at(800, 800), button) == "canvas"  # 20 source px = 7.5 canvas px of spill
    assert pl.fits(at(800, 800), at(800, 800), pl.Sizes((120, 40), (100, 40))) == "canvas"  # a gap
    assert pl.fits(at(W - 600, 800), at(W - 600, 800), button) is None  # the extra width falls off the canvas
    assert pl.fits(at(800, 800), at(800, 800), pl.Sizes((100, 40), (101, 40))) is None  # 6 px, within 8
    assert pl.fits(at(800, 800), at(800, 800), pl.Sizes((100, 40), (102, 40))) == "canvas"  # 12 px
    assert pl.fits(at(800, 800, scale=ONE // 2), at(800, 800, scale=ONE // 2), pl.Sizes((100, 40), (102, 40))) is None
    assert pl.fits(at(-2000, 800), at(-2000, 800), button) is None  # both wholly off the canvas: nothing seen
    with pytest.raises(pl.PlacementError):
        pl.Sizes((0, 40), (10, 40))


def test_a_motion_is_checked_at_its_ends_and_where_an_edge_meets_a_border() -> None:
    """Both ends fit (the picture wholly off the canvas on the left, then its extra width past the right border),
    yet on the way the extra width crosses the canvas: the crossing point decides. A rotated placement, a moved
    origin and a scrolling or converter-made picture are never compared."""
    button = pl.Sizes((100, 40), (120, 40))
    assert pl.fits(at(-2000, 800), at(-2000, 800), button) is None
    assert pl.fits(at(W - 600, 800), at(W - 600, 800), button) is None
    assert pl.fits(at(-2000, 800), at(W - 600, 800), button) == "canvas"  # the spill crosses the canvas
    same = pl.Sizes((100, 40), (100, 40))
    assert pl.fits(at(-2000, 800), at(W - 600, 800), same) is None
    assert pl.fits(at(800, 800, angle=100), at(800, 800, angle=100), same) == "rotated"
    with pytest.raises(pl.PlacementError):
        pl.fits(at(800, 800), at(800, 800, ox=6), same)


def _set(n: int, asset: ir.AssetRef, x: int, y: int, flags: int = 0, obj: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_SET", n, obj=obj, asset=asset, x=x, y=y, scale=ONE, angle=0, origin_x=0, origin_y=0, opacity=256, key=16,
        blend=0, fade=0, flags=flags, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip


def _tween(n: int, x: int, flags: int = 0, time: int = 100, obj: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_TWEEN", n, obj=obj, props=int(g.TweenProps.X), x=x, y=0, scale=0, angle=0, opacity=0, time=ir.imm(time),
        curve_move=ir.CurveRef("c"), curve_rot=ir.CurveRef("c"), flags=flags, stop=0, stop_new=0,
    )  # fmt: skip


def _commit(n: int, clear_below: int = 0) -> ir.Op:
    return ir.op("COMMIT_FADE", n, time=0, curve=ir.CurveRef("c"), clear_below=clear_below, frees=0, lead=0)


Tracks = dict[str, tuple[int, tuple[tuple[int, int, int, int], ...]]]


def _run(watched: dict[str, pl.Sizes | None], *body: ir.Item, tracks: Tracks | None = None) -> pl.Placements:
    obs = pl.Placements(watched, tracks or {})
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    list(tl.Timeline({"main": u}, PACE, {}, placements=obs).run("main"))
    return obs


def test_the_timeline_shows_the_check_every_placement() -> None:
    """Every placement of a watched picture the session shows, distinct: its set, a tween's motion, a track's
    keyframes; a tween of an object that shows another picture is not its placement; a staged move counts when its
    batch applies, and a transition's clear drops the staged moves of the objects it frees (their pictures go)."""
    button = pl.Sizes((100, 40), (120, 40))
    obs = _run({PIC.identity: button}, _set(1, PIC, -2000, 800), _tween(2, W - 600), _set(3, OTHER, 0, 0), _tween(4, 0))
    assert [(s.start.x, s.end.x, s.misfit) for s in obs.shown.values()] == [
        (-2000, -2000, None),
        (-2000, W - 600, "canvas"),
    ]
    assert obs.met == {("main", 1, "OBJ_SET")} and set(obs.misfits()) == {PIC.identity}
    staged = int(g.ObjFlags.STAGED)
    obs = _run({PIC.identity: button}, _set(1, PIC, W - 600, 800), _tween(2, 800, flags=staged), _commit(3))
    assert [(s.start.x, s.end.x) for s in obs.shown.values()] == [(W - 600, W - 600), (W - 600, 800)]
    dropped = _run(
        {PIC.identity: button}, _set(1, PIC, W - 600, 800), _tween(2, 800, flags=staged), _commit(3, clear_below=0xFFFF)
    )
    assert [(s.start.x, s.end.x) for s in dropped.shown.values()] == [(W - 600, W - 600)]
    at_once = _run({PIC.identity: button}, _set(1, PIC, -2000, 800), _tween(2, W - 600, time=0))
    assert [(s.start.x, s.end.x, s.misfit) for s in at_once.shown.values()][-1] == (W - 600, W - 600, None)
    track = ir.AssetRef("track:1,0,2,x:")
    obs = _run(
        {PIC.identity: button},
        _set(1, PIC, W - 600, 800),
        ir.op("OBJ_TRACK", 2, obj=0, track=track, flags=0, stop=0, stop_new=0),
        tracks={track.identity: (int(g.TweenProps.X), ((W - 600, 0, 0, 0), (800, 0, 0, 0)))},
    )  # fmt: skip
    assert [(s.start.x, s.end.x, s.misfit) for s in obs.shown.values()][-1] == (W - 600, 800, "canvas")


def test_a_scroll_and_a_converter_made_asset_are_misfits() -> None:
    """A scrolling object wraps at the picture's width; a converter-made asset (a flipbook of the picture's
    frames, `Sizes` None) is drawn from frames of the laid-out size: neither is compared."""
    same = pl.Sizes((100, 40), (100, 41))
    scroll = ir.op("OBJ_SCROLL", 2, obj=0, speed=16, stop=0, stop_new=0)
    assert [s.misfit for s in _run({PIC.identity: same}, _set(1, PIC, 0, 0), scroll).shown.values()][-1] == "scroll"
    flip = ir.AssetRef("flipbook:2,100:src:p/a:0")
    assert [s.misfit for s in _run({flip.identity: None}, _set(1, flip, 0, 0)).shown.values()] == ["derived"]


def _h(group: str, name: str) -> tuple[str, str]:
    """A picture as pictures.json and placements.json name it: the hashes of its lookup group and label (LR-77)."""
    return name_hash(group), name_hash(name)


def test_a_misfit_is_listed_for_review_in_pictures_json() -> None:
    """`utsusemi align --placements` (picture_sources.placed): a misfit whose decision takes the EN picture is
    listed for review (`placement`, the JP picture until the owner decides); one listed for another reason keeps
    it; a misfit naming no such picture is counted; the schema takes the pair (text, placement) only."""
    text = ps.Source("data02xxx.arc", "pic_a", "screen", ps.Decision("text", None))
    unstable = ps.Source("data02xxx.arc", "pic_b", "screen", ps.Decision("unclassified", "unstable", ("x",)))
    got, unmatched = ps.placed([text, unstable], {_h("data02xxx.arc", "pic_a"), _h("data02xxx.arc", "pic_b")})
    assert [(s.cls, s.review, s.source) for s in got] == [
        ("text", "placement", "jp"),
        ("unclassified", "unstable", "jp"),
    ]
    assert unmatched == 1
    doc = ps.document(got)
    assert profile_schema.validate("pictures.json", doc) == []
    bad = doc | {"rows": [[*_h("data02xxx.arc", "pic"), "event_cg", "unclassified", "jp", "placement", None]]}
    assert profile_schema.validate("pictures.json", bad)  # only a class that takes the EN picture


def test_a_picture_the_ports_interface_lays_out_waits_for_its_layout() -> None:
    """W3-R29 (4): a picture whose decision takes the EN picture, of other dimensions, outside the scenario
    commands' picture group (the system programs load it; the port's interface lays it out) is listed for an
    automatic re-check (`placement_recheck`, the JP picture until the interface's layout settles it); one of the
    same size, one in the scenario group (the timeline checks it) and one listed for another reason keep theirs."""
    other_size = ps.Source("pictures.arc", "sg_a", "ui", ps.Decision("text", None), resized=True)
    same_size = ps.Source("pictures.arc", "sg_b", "ui", ps.Decision("text", None))
    scenario = ps.Source("data02xxx.arc", "pic_a", "screen", ps.Decision("text", None), resized=True)
    listed = ps.Source("pictures.arc", "sg_c", "ui", ps.Decision("unclassified", "unstable", ("x",)), resized=True)
    got = ps.awaiting_layout([other_size, same_size, scenario, listed])
    assert [(s.review, s.source) for s in got] == [
        ("placement_recheck", "jp"), (None, "en"), (None, "en"), ("unstable", "jp")
    ]  # fmt: skip
    assert profile_schema.validate("pictures.json", ps.document(got)) == []


def test_align_records_the_misfits_and_keeps_them(tmp_path: Path) -> None:
    """`utsusemi align --placements` takes the misfits from `utsusemi lower`'s placements.json; without it the ones
    the profile's pictures.json lists stay listed (as decode.json keeps its digests); another document is refused."""
    from utsusemi.cli import data
    from utsusemi.cli.placement import PLACEMENTS_FORMAT

    text = ps.Source("data02xxx.arc", "pic_a", "screen", ps.Decision("text", None))
    other = ps.Source("data02xxx.arc", "pic_b", "screen", ps.Decision("text", None))
    listed, _ = ps.placed([text, other], {_h("data02xxx.arc", "pic_a")})
    (tmp_path / "pictures.json").write_text(json.dumps(ps.document(listed)), encoding="ascii")
    assert data._misfits(None, tmp_path) == {_h("data02xxx.arc", "pic_a")}
    found = tmp_path / "placements.json"
    found.write_text(json.dumps({"format": PLACEMENTS_FORMAT, "rows": [[*_h("data02xxx.arc", "pic_b"), "canvas"]]}))
    assert data._misfits(str(found), tmp_path) == {_h("data02xxx.arc", "pic_b")}
    found.write_text(json.dumps({"format": "other", "rows": []}))
    with pytest.raises(ConverterError):
        data._misfits(str(found), tmp_path)
    assert data._misfits(None, tmp_path / "empty") == set()


def test_the_owners_choice_of_a_picture_that_does_not_fit_fails_naming_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A picture the owner took from the EN copy joins the check whatever its class; where it does not fit, the check
    fails by its own line and leaves it out of placements.json, so `align --placements` never turns his decision over;
    one that fits, and one he left on the JP copy, are no finding. A picture the interface lays out is no member, and an
    op that shows one fails."""
    from types import SimpleNamespace

    from utsusemi.bgi import profile
    from utsusemi.bgi.resolve import Entry, Resolver
    from utsusemi.cli import placement as cp
    from utsusemi.ir.layout import UnitLayout

    group = "data02xxx.arc"
    names = ("wide", "same", "left", "menu")

    def entry(n: str, digit: str, w: int) -> Entry:
        return Entry(group, n, (group,), "sprite", "", f"src:{group}/{n}:" + digit * 16, w, 40)

    jp = Resolver.build([entry(n, "1", 400) for n in names], ())
    en = Resolver.build([entry(n, "2", 401 if n == "same" else 300) for n in names], ())
    unstable = ps.Decision("unclassified", "unstable")
    sources = [ps.Source(group, n, "sprite", unstable, True) for n in names[:3]]
    chosen, _ = ps.chosen(sources, {_h(group, "wide"): "en", _h(group, "same"): "en", _h(group, "left"): "jp"})
    menu = ps.Source(group, "menu", "ui", ps.Decision("text", "placement_recheck"), True, (ps.INTERFACE, "jp"))
    (tmp_path / "pictures.json").write_text(json.dumps(ps.document([*chosen, menu])), encoding="ascii")
    monkeypatch.setattr(profile, "PROFILE_DIR", tmp_path)
    refs = {n: ir.AssetRef(jp.by_name[(group, n)].key) for n in names}
    body = [_set(1, refs["wide"], 0, 0), _set(2, refs["same"], 0, 0), _set(3, refs["left"], 0, 0)]

    def check(*ops: ir.Op) -> tuple[dict[str, object], list[str]]:
        layouts = {"u": UnitLayout(ir.Unit("u", "0" * 16, (*ops, ir.op("END", 999))), (), (), {})}
        placed = cp.Placed.of(SimpleNamespace(units={}), layouts, jp, en)  # type: ignore[arg-type]
        places = pl.ObjectPlaces()
        for o in ops:
            placed.observer.op(places, "u", o)
        return placed.facts(tmp_path)  # type: ignore[return-value]

    doc, bad = check(*body)
    assert len(bad) == 1 and "the owner chose its EN picture, which does not fit" in bad[0], bad
    assert (doc["population"], doc["chosen_by_the_owner"], doc["misfits"]) == (2, 2, 1)
    assert json.loads((tmp_path / "placements.json").read_text(encoding="utf-8"))["rows"] == []
    assert doc["awaiting_interface_layout"] == 0
    _, bad = check(_set(1, refs["menu"], 0, 0))
    assert len(bad) == 1 and "placement_recheck" in bad[0], bad
