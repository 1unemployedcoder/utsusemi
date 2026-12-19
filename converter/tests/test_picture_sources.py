# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The picture classification of ADR-0088 (utsusemi.bgi.picture_sources) on synthetic pictures built here
from seeded noise: each class, and the confusions that matter - a text change is never called a mosaic
(strokes on a texture, strokes on a flat field), a mosaic never text, a mosaic the EN picture has is never
`mosaic`, and what the measures leave undecided stays unclassified - and the decision's rules (the acceptor-
critic's seeds of wave 1): an edit of line art in a CG is listed for review, a JP mosaic with an EN mosaic
signal is not `mosaic`, a class that a moved threshold changes is unstable, pictures of other sizes are
compared on their overlap at two alignments, and every measure is decided in integers. Nothing is read from
a game."""

import dataclasses
import random
from fractions import Fraction
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest

import synthetic
from encoders import cbg1_encode
from utsusemi.bgi import picture_sources as ps
from utsusemi.bgi import profile_schema, ui
from utsusemi.bgi.arc import build_archive
from utsusemi.common import name_hash

H, W = 192, 256


def _rand(seed: int, shape: tuple[int, ...]) -> np.ndarray:
    """Seeded uniform numbers in [0, 1) (random.Random: the gate's G-DET-1 rule)."""
    rng = random.Random(seed)
    return np.array([rng.random() for _ in range(int(np.prod(shape)))]).reshape(shape)


def _blur(x: np.ndarray, r: int) -> np.ndarray:
    for axis in (0, 1):
        c = np.cumsum(np.pad(x, [(r + 1, r) if a == axis else (0, 0) for a in range(x.ndim)], mode="edge"), axis=axis)
        x = (
            np.take(c, range(2 * r + 1, c.shape[axis]), axis=axis)
            - np.take(c, range(c.shape[axis] - 2 * r - 1), axis=axis)
        ) / (2 * r + 1)
    return x


def _rgba(rgb: np.ndarray) -> np.ndarray:
    out = np.empty((*rgb.shape[:2], 4), dtype=np.uint8)
    out[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    out[..., 3] = 255
    return out


def texture(seed: int, r: int = 2) -> np.ndarray:
    """A picture with detail at a few pixels' scale (a stand-in for a drawn scene)."""
    noise = _rand(seed, (H, W, 3))
    t = _blur(noise, r)
    return _rgba((t - t.min()) / (t.max() - t.min()) * 255)


def smooth(seed: int) -> np.ndarray:
    """A picture without strong edges (a soft gradient)."""
    t = _blur(_blur(_rand(seed, (H, W, 3)), 24), 24)
    ramp = np.linspace(40, 160, W)[None, :, None]
    return _rgba(ramp + (t - t.mean()) * 200)


def field(h: int = H, w: int = W, colour: tuple[int, int, int] = (90, 60, 120)) -> np.ndarray:
    """A flat field of one colour (a UI button's face)."""
    return _rgba(np.broadcast_to(np.array(colour, dtype=float), (h, w, 3)).copy())


def noisy(img: np.ndarray, seed: int, amp: int = 3) -> np.ndarray:
    """The re-encoding of a lossy picture, roughly: every channel off by up to `amp`."""
    n = np.floor(_rand(seed, (*img.shape[:2], 3)) * (2 * amp + 1)).astype(int) - amp
    out = img.copy()
    out[..., :3] = np.clip(img[..., :3].astype(int) + n, 0, 255).astype(np.uint8)
    return out


def strokes(img: np.ndarray, box: tuple[int, int, int, int], seed: int, value: int = 250) -> np.ndarray:
    """Glyph-like strokes (2 px wide, horizontal, vertical and diagonal segments) inside box (x0, y0, x1, y1)."""
    rng = random.Random(seed)
    out = img.copy()
    x0, y0, x1, y1 = box
    for _ in range(40):
        x, y = rng.randrange(x0, x1 - 12), rng.randrange(y0, y1 - 12)
        n = rng.randrange(5, 12)
        dx, dy = rng.choice([(1, 0), (0, 1), (1, 1)])
        for k in range(n):
            out[y + k * dy : y + k * dy + 2, x + k * dx : x + k * dx + 2, :3] = value
    return out


def outline(img: np.ndarray, x: int, y: int, w: int, h: int, value: int = 20) -> np.ndarray:
    """A drawn outline: the 2 px border of a rectangle (line art, not text)."""
    out = img.copy()
    for ys, xs in ((slice(y, y + 2), slice(x, x + w)), (slice(y + h - 2, y + h), slice(x, x + w))):
        out[ys, xs, :3] = value
    for ys, xs in ((slice(y, y + h), slice(x, x + 2)), (slice(y, y + h), slice(x + w - 2, x + w))):
        out[ys, xs, :3] = value
    return out


def mosaic(img: np.ndarray, box: tuple[int, int, int, int], size: int, equal_every: int = 0) -> np.ndarray:
    """Every grid cell (size, aligned at box's corner) inside box replaced by its mean colour; with
    `equal_every`, every that many cells (not in the first column) take their left neighbour's colour (a
    mosaic whose share of steps between neighbours is lower)."""
    out = img.copy()
    x0, y0, x1, y1 = box
    for top in range(y0, y1 - size + 1, size):
        for left in range(x0, x1 - size + 1, size):
            cell = out[top : top + size, left : left + size, :3]
            cell[...] = cell.reshape(-1, 3).mean(axis=0).round().astype(np.uint8)
    k = 0
    for top in range(y0, y1 - size + 1, size) if equal_every else ():
        for left in range(x0 + size, x1 - size + 1, size):
            k += 1
            if k % equal_every == 0:
                out[top : top + size, left : left + size, :3] = out[top, left - size, :3]
    return out


def _class(jp: np.ndarray, en: np.ndarray) -> str:
    return ps.classify(ps.measure(jp, en))


def _m(changed: int, cells: int, on: int, jp: ps.Grid | None, en: ps.Grid | None) -> ps.Measures:
    """Measures built directly: `on` changed pixels on strokes at every reach."""
    return ps.Measures(changed, cells, tuple((r, on) for r in ps.REACHES), jp, en)


def test_identical_text_mosaic_other_unclassified() -> None:
    """Each class on one synthetic pair."""
    base = texture(1)
    assert _class(base, noisy(base, 2)) == "identical"  # only re-encoding noise
    box = (40, 50, 200, 110)
    assert _class(strokes(base, box, 3), strokes(base, box, 4)) == "text"  # other glyphs in one place
    jp = noisy(mosaic(base, (37, 29, 37 + 16 * 8, 29 + 16 * 6), 16), 5, amp=2)
    assert _class(jp, noisy(base, 6, amp=2)) == "mosaic"  # the JP mosaic, the EN picture without it
    soft = smooth(7)
    en = soft.copy()
    yy, xx = np.mgrid[:H, :W]
    blob = ((yy - 90) / 50.0) ** 2 + ((xx - 120) / 70.0) ** 2 <= 1  # an elliptical area
    en[blob, :3] = np.clip(soft[blob, :3].astype(int) + 80, 0, 255).astype(np.uint8)
    assert _class(soft, en) == "other"  # a large flat area recoloured: neither text nor mosaic
    with pytest.raises(ps.PictureSourceError):
        ps.measure(base, base[:, :200].copy())  # pictures of other sizes are not one pair (see the size rule)


def test_the_confusions_that_matter() -> None:
    """A text change is never a mosaic, a mosaic never text, an EN-side mosaic never `mosaic`."""
    base = texture(11)
    flat = base.copy()
    flat[60:140, 30:230, :3] = (90, 60, 120)  # a flat field in both copies
    box = (34, 64, 226, 136)
    assert _class(flat, strokes(flat, box, 12)) == "text"  # EN text on a flat JP field
    assert _class(strokes(flat, box, 13), strokes(flat, box, 14)) == "text"
    for size in (12, 16, 24):  # mosaics of the cell sizes the copies use, at offsets of their own
        jp = noisy(mosaic(base, (21, 13, 21 + size * 9, 13 + size * 6), size), 15, amp=2)
        assert _class(jp, noisy(base, 16, amp=2)) == "mosaic", size
    en = mosaic(base, (21, 13, 21 + 16 * 9, 13 + 16 * 6), 16)
    assert _class(base, en) == "other"  # the EN picture adds a mosaic: listed for review, never EN by default


def test_a_jp_mosaic_with_an_en_mosaic_signal_is_not_mosaic() -> None:
    """Critic M3: a mosaic verdict looks at the EN side too - a JP mosaic where the EN picture shows a mosaic
    (here one of another cell size elsewhere in the changed region) is unclassified, listed for review, never
    EN."""
    base = texture(11)
    jp = noisy(mosaic(base, (13, 13, 13 + 16 * 8, 13 + 16 * 5), 16), 22, amp=2)
    en = noisy(mosaic(base, (150, 100, 150 + 12 * 8, 100 + 12 * 7), 12), 23, amp=2)
    m = ps.measure(jp, en)
    assert ps._mosaic(m.jp_grid, ps.NOMINAL) == "yes" and ps._mosaic(m.en_grid, ps.NOMINAL) == "yes"
    assert ps.base_class(m) == ("unclassified", "mosaic_en_signal")
    assert ps.decide([m], "event_cg") == ps.Decision("unclassified", "mosaic_en_signal")
    assert ps.decide([m], "event_cg").source == "jp"


def test_what_is_undecided_stays_unclassified() -> None:
    """The decision between the thresholds (measures built directly): a weak mosaic, few mosaic cells, a share
    of stroke pixels between OTHER_BELOW and TEXT_FROM; an EN mosaic signal is never EN."""
    grid = ps.Grid(16, 0, 0, Fraction(1, 2), ps.MOSAIC_CELLS + 4, 100, 10, 10)
    assert ps.classify(_m(1000, 20, 1000, grid, None)) == "mosaic"
    few = ps.Grid(16, 0, 0, Fraction(1, 2), ps.MOSAIC_WEAK, 100, 10, 10)
    assert ps.base_class(_m(1000, 20, 1000, few, None)) == ("unclassified", "undecided")
    weak = ps.Grid(16, 0, 0, Fraction(1, 2), ps.MOSAIC_CELLS, 100, 5, 10)  # half the flat neighbours step: undecided
    assert ps.classify(_m(1000, 20, 1000, weak, None)) == "unclassified"
    flat_art = ps.Grid(16, 0, 0, Fraction(1, 2), ps.MOSAIC_CELLS, 100, 1, 10)  # flat-colour art: equal next door
    assert ps.classify(_m(1000, 20, 1000, flat_art, None)) == "text"
    assert ps.base_class(_m(1000, 20, 750, None, None)) == ("unclassified", "undecided")
    assert ps.base_class(_m(1000, 20, 500, None, None)) == ("other", "other")
    assert ps.base_class(_m(1000, 20, 1000, None, grid)) == ("other", "en_mosaic")
    assert ps.base_class(_m(1000, 20, 1000, None, weak)) == ("unclassified", "en_mosaic")
    assert ps.base_class(_m(1000, 20, 1000, grid, weak)) == ("unclassified", "mosaic_en_signal")
    assert ps.classify(_m(3, 0, 0, None, None)) == "identical"
    with pytest.raises(ps.PictureSourceError):
        ps.measure(np.zeros((4, 4, 3), dtype=np.uint8), np.zeros((4, 4, 3), dtype=np.uint8))


def test_a_class_a_moved_threshold_changes_is_unstable() -> None:
    """Critic M4 (the stability rule): a class is final only if every threshold of PERTURBATIONS, moved to
    either end of its range one at a time, keeps it; otherwise unclassified, listed with what changed it."""
    base = texture(1)
    box = (37, 29, 37 + 16 * 9, 29 + 16 * 6)
    jp = noisy(mosaic(base, box, 16, equal_every=3), 5, amp=2)  # a mosaic with fewer steps between neighbours
    m = ps.measure(jp, noisy(base, 6, amp=2))
    assert m.jp_grid is not None and ps.STEP_SHARE <= m.jp_grid.step_share < Fraction(4, 5)
    assert ps.classify(m) == "mosaic"  # what the class alone said: the EN picture
    d = ps.decide([m], "event_cg")
    assert (d.cls, d.review, d.flips, d.source) == ("unclassified", "unstable", ("step_share=0.8: unclassified",), "jp")
    strong = noisy(mosaic(base, box, 16), 5, amp=2)
    assert ps.decide([ps.measure(strong, noisy(base, 6, amp=2))], "event_cg") == ps.Decision("mosaic", None)
    near_text = _m(1000, 20, 920, None, None)  # 0.92 on strokes: text, but not at TEXT_FROM's upper end
    assert ps.decide([near_text], "caption").flips == ("text_from=0.95: unclassified",)
    reach = ps.Measures(1000, 20, ((3, 700), (6, 950), (10, 990)), None, None)  # strokes measured at each reach
    assert ps.decide([reach], "caption").flips == ("stroke_reach=3: unclassified",)


def test_every_threshold_joins_the_stability_rule_and_a_measuring_one_measures_again() -> None:
    """W3-C7 (audit 34 #10): every threshold of the classification is moved to both ends of its range, one at a
    time - the measuring ones (CHANGED, CELL, MIN_CHANGED, EDGE, STEP_EDGE, CALM, FLAT, STEP, the grid range) by
    measuring the pair
    again, the deciding ones (OTHER_BELOW, MOSAIC_WEAK, STEP_SHARE and the five of wave 1) on the measures. A
    re-encoding whose noise lies between CHANGED's lower end and CHANGED is `identical` nominally and changed at
    the lower end: unstable, listed with that threshold; a clear mosaic and a clear text change stay what they
    are under every perturbation; a share of stroke pixels just below OTHER_BELOW and a grid of MOSAIC_WEAK - 1
    mosaic cells flip at the deciding thresholds' ends."""
    fields = {f.name for f in dataclasses.fields(ps.Thresholds)}
    assert {name for name, _ in ps.RANGES} == fields  # no threshold left out of the rule
    constants = {n.lower() for n, v in vars(ps).items() if n.isupper() and type(v) in (int, Fraction)}
    assert constants == fields  # nor a threshold constant out of the record (W3-R29: CELL, MIN_CHANGED)
    assert all(len(ends) == 2 and min(ends) < getattr(ps.NOMINAL, n) < max(ends) for n, ends in ps.RANGES)
    lo = min(dict(ps.RANGES)["changed"])
    base = texture(1)
    en = base.copy()
    en[40:120, 40:200, :3] = np.clip(base[40:120, 40:200, :3].astype(int) + (lo + ps.CHANGED) // 2, 0, 255)
    en[40:120, 40:200, :3] = np.where(base[40:120, 40:200, :3] > 200, base[40:120, 40:200, :3], en[40:120, 40:200, :3])
    assert ps.classify(ps.measure(base, en)) == "identical"
    d = ps.decide_pair(base, en, "caption")
    assert (d.cls, d.review, d.source) == ("unclassified", "unstable", "jp")
    assert [f.split(":")[0] for f in d.flips] == [f"changed={lo}"]
    box = (37, 29, 37 + 16 * 9, 29 + 16 * 6)
    clear = noisy(mosaic(base, box, 16), 5, amp=2)
    assert ps.decide_pair(clear, noisy(base, 6, amp=2), "event_cg") == ps.Decision("mosaic", None)
    words = (40, 50, 200, 110)
    assert ps.decide_pair(strokes(base, words, 3), strokes(base, words, 4), "caption") == ps.Decision("text", None)
    below = ps.OTHER_BELOW - Fraction(1, 50)  # 0.58 on strokes: other, undecided once OTHER_BELOW moves down
    flips = ps.decide([_m(1000, 20, int(below * 1000), None, None)], "ui").flips
    assert flips == (f"other_below={ps._text(min(dict(ps.RANGES)['other_below']))}: unclassified",)
    few = ps.Grid(16, 0, 0, Fraction(1, 2), ps.MOSAIC_WEAK - 1, 100, 10, 10)  # one cell short of a weak signal
    flips = ps.decide([_m(1000, 20, 1000, few, None)], "caption").flips
    assert flips == (f"mosaic_weak={min(dict(ps.RANGES)['mosaic_weak'])}: unclassified",)


def test_pictures_of_other_sizes_are_compared_on_their_overlap() -> None:
    """Critic M4: pictures whose sizes differ are measured on their overlap aligned at the top-left corner and
    centred; the class is taken only if both agree; an event or special CG of other sizes is listed for review."""
    jp = strokes(field(96, 128), (8, 8, 120, 88), 31)
    en = strokes(field(96, 160), (8, 8, 150, 88), 32)  # a wider EN button with other text on the same face
    assert ps.decide_pair(jp, en, "ui") == ps.Decision("text", None)
    same = strokes(field(96, 128), (8, 8, 60, 88), 33)
    wider = field(96, 160)
    wider[:, :128] = same  # the same picture at the top-left, wider: top-left identical, centred not
    assert ps.decide_pair(same, wider, "ui") == ps.Decision("unclassified", "size_disagrees")
    assert ps.decide_pair(jp, en, "event_cg") == ps.Decision("unclassified", "size_cg")
    (tl_j, tl_e), (c_j, c_e) = ps.overlaps(np.zeros((10, 20, 4), np.uint8), np.zeros((14, 16, 4), np.uint8))
    assert tl_j.shape == tl_e.shape == c_j.shape == c_e.shape == (10, 16, 4)


def test_measures_are_decided_in_integers() -> None:
    """subsystems/converter.md section 5 (critic m8): no floating point reaches a decision. A grid cell whose
    mean absolute deviation is exactly FLAT is flat ("at most FLAT"); computed in floating point its
    deviation came out a rounding step above FLAT, and the cell was not flat."""
    size, n = 12, 100  # a 10 x 10 interior
    inner = np.full((n, 3), 20, dtype=np.int32)
    for c, (k, d) in enumerate(((1, 92), (92, 72), (90, 31))):
        inner[:k, c] += d
    p = np.zeros((size, size, 4), dtype=np.int32)
    p[..., 3] = 255
    p[1 : size - 1, 1 : size - 1, :3] = inner.reshape(size - 2, size - 2, 3)
    assert np.abs(inner * n - inner.sum(axis=0)).sum() == ps.FLAT * 3 * n * n  # exactly at the limit
    b = inner.astype(np.float64)
    assert np.abs(b - b.mean(axis=0)).mean() > ps.FLAT  # the floating-point deviation: above it
    flat, sums = ps._cell_means(p, size, 0, 0)
    assert bool(flat[0, 0]) and sums.dtype == np.int64
    m = ps.measure(texture(1), noisy(texture(1), 2))
    assert all(isinstance(x, int) for x in (m.changed_pixels, m.changed_cells, *(c for _, c in m.on_strokes)))
    fields = [ps.NOMINAL, *(t for _, t in ps.PERTURBATIONS)]
    assert all(isinstance(v, (int, Fraction)) for t in fields for v in vars(t).values())


def _picture(img: np.ndarray) -> bytes:
    """A synthetic picture as a CompressedBG entry (B G R, lossless)."""
    return cbg1_encode(np.ascontiguousarray(img[..., 2::-1]).tobytes(), img.shape[1], img.shape[0], 24)


def test_line_art_in_a_cg_is_listed_for_review(tmp_path: Path) -> None:
    """Critic M2: an outline moved by 3 px and two short drawn lines are changes on strokes - `text` by the
    measures - in an event or special CG listed for review (the JP picture), in a caption the EN picture."""
    key = synthetic.key()
    base = texture(41, r=4)
    moved = outline(base, 60, 40, 90, 70), outline(base, 63, 40, 90, 70)
    lines = base.copy(), outline(outline(base, 30, 30, 40, 4), 150, 120, 4, 40)
    jp, en = tmp_path / "jp", tmp_path / "en"
    jp.mkdir()
    en.mkdir()
    names = [("ev0002", moved), ("sp0001", lines), ("scene26", moved)]
    (jp / "data02000.arc").write_bytes(build_archive([(n, _picture(pair[0])) for n, pair in names]))
    (en / "data02000.arc").write_bytes(build_archive([(n, _picture(pair[1])) for n, pair in names]))
    jp_pics, en_pics = ui.picture_index(jp, key, workers=2), ui.picture_index(en, key, workers=2)
    got = {
        s.name: (s.category, s.cls, s.review, s.source)
        for s in ps.classify_copies(jp, en, ui.differing(jp_pics, en_pics), key)
    }
    assert got == {
        "ev0002": ("event_cg", "text", "cg_text", "jp"),
        "sp0001": ("special_cg", "text", "cg_text", "jp"),
        "scene26": ("caption", "text", None, "en"),
    }


def test_the_profile_document_and_the_review_list(tmp_path: Path) -> None:
    """pictures.json holds the hashes of the lookup group and the label only and passes its schema; a non-ASCII name's
    label is its keyed hash; the review list (outside the repository) names what is listed for review, with its
    reason."""
    key = synthetic.key()
    jp, en = tmp_path / "jp", tmp_path / "en"
    jp.mkdir()
    en.mkdir()
    a, b = synthetic.picture(1), synthetic.picture(2)
    name = chr(0x7D75)  # one CJK character: an entry name the profile may hold only as a keyed hash
    (jp / "data02000.arc").write_bytes(build_archive([("pic_a", a), (name, a)]))
    (en / "data02000.arc").write_bytes(build_archive([("pic_a", b), (name, synthetic.picture(3))]))

    jp_pics, en_pics = ui.picture_index(jp, key, workers=2), ui.picture_index(en, key, workers=2)
    pairs = ui.differing(jp_pics, en_pics)
    sources = ps.classify_copies(jp, en, pairs, key)
    assert sorted(s.name for s in sources) == sorted(["pic_a", "x-" + key.text_hash(name)])
    assert all(
        s.group == "data02xxx.arc" and s.source == profile_schema.picture_source(s.cls, s.review) for s in sources
    )
    doc = ps.document(sources)
    assert profile_schema.validate("pictures.json", doc) == []
    g, n = name_hash("data02xxx.arc"), name_hash("pic")  # the table names a picture by hashes (ruling LR-77)
    rows = cast(list[list[Any]], doc["rows"])
    assert sorted(r[:2] for r in rows) == sorted([g, name_hash(s.name)] for s in sources)
    bad_rows = [
        [g, "pic", "ui", "text", "en", None, None],  # a name, not its hash
        ["data02xxx.arc", n, "ui", "text", "en", None, None],  # a lookup group, not its hash
        [g, n, "ui", "text", "jp", None, None],  # not the class's source
        [g, n, "ui", "text", "en", "cg_text", None],  # listed for review, yet the EN picture
        [g, n, "ui", "text", "jp", "cg_text", None],  # the CG reason outside the CGs
        [g, n, "event_cg", "mosaic", "jp", "unstable", None],  # not a pair a decision gives
        [g, n, "a category", "text", "en", None, None],
    ]
    for row in bad_rows:
        assert profile_schema.validate("pictures.json", doc | {"rows": [row]}), row
    good = [g, n, "event_cg", "unclassified", "jp", "unstable", None]
    assert profile_schema.validate("pictures.json", doc | {"rows": [good]}) == []
    flips = ("step_share=0.8: unclassified",)
    review = ps.review_markdown(
        [ps.Source("data02xxx.arc", "pic_b", "event_cg", ps.Decision("unclassified", "unstable", flips))]
    )
    assert "| data02xxx.arc | pic_b | event_cg | unclassified | unstable | step_share=0.8: unclassified | - |" in review
