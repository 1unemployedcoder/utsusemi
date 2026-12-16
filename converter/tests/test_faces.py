# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The face hints (decisions D2 and D3 of wave 4, ruling W4-R4): the converter's own multi-block LBP cascade
evaluator (utsusemi.bgi.cascade) on a synthetic cascade the test builds - exact detection, the grouping rule, the
pyramid, the file's refusals -, the pinned cascade's refusal on a hash mismatch (utsusemi.bgi.faces), the picture's
preparation, the text regions of an EN picture chosen for its text (picture_sources.text_regions), the shown-picture
list and the hints table with its schema, and align's drift check on it (two runs that differ fail)."""

from __future__ import annotations

import hashlib
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from utsusemi.bgi import cascade, faces, hints, profile_schema
from utsusemi.bgi import picture_sources as ps
from utsusemi.bgi.resolve import Entry, Resolver
from utsusemi.cli import data
from utsusemi.common import JsonObject, JsonValue, MissingInputError
from utsusemi.ir import framing
from utsusemi.ir import model as ir

FULL = "-1 " * 7 + "-1"  # every category: the left leaf


def cascade_xml(
    stumps: list[tuple[int, str, str, str]],
    features: list[str],
    *,
    size: int = 6,
    threshold: str = "0.5",
    feature_type: str = "LBP",
    stages: int | None = None,
) -> str:
    """A one-stage cascade file: each stump (feature, its 8 category words, left leaf, right leaf)."""
    weak = "".join(
        f"<_><internalNodes>0 -1 {f} {words}</internalNodes><leafValues>{left} {right}</leafValues></_>"
        for f, words, left, right in stumps
    )
    rects = "".join(f"<_><rect>{r}</rect></_>" for r in features)
    return (
        '<?xml version="1.0"?><opencv_storage><cascade><stageType>BOOST</stageType>'
        f"<featureType>{feature_type}</featureType><height>{size}</height><width>{size}</width>"
        "<featureParams><maxCatCount>256</maxCatCount></featureParams>"
        f"<stageNum>{1 if stages is None else stages}</stageNum><stages><_><maxWeakCount>{len(stumps)}</maxWeakCount>"
        f"<stageThreshold>{threshold}</stageThreshold><weakClassifiers>{weak}</weakClassifiers></_></stages>"
        f"<features>{rects}</features></cascade></opencv_storage>"
    )


# code 0: every outer block darker than the centre block; only category 0 takes the left leaf
CODE0 = "1 " + "0 " * 7
BRIGHT_CENTRE = cascade_xml([(0, CODE0.strip(), "1.0", "-1.0")], ["0 0 2 2"])


def spot(w: int = 20, h: int = 20, at: tuple[int, int] = (10, 10)) -> cascade.Gray:
    """A black picture with one 2 x 2 white square at `at` (x, y)."""
    img = np.zeros((h, w), dtype=np.uint8)
    img[at[1] : at[1] + 2, at[0] : at[0] + 2] = 255
    return img


def parsed(tmp_path: Path, text: str) -> cascade.Cascade:
    p = tmp_path / "c.xml"
    p.write_text(text, encoding="ascii")
    return cascade.parse(p)


def test_a_window_is_a_hit_exactly_where_its_code_takes_the_left_leaf(tmp_path: Path) -> None:
    """The stump's feature is the window's 3 x 3 grid of 2 x 2 blocks; code 0 means every outer block's sum is below
    the centre's. Only the window whose centre block is the white square has it: one hit, at (8, 8); a flat picture
    gives every block the centre's sum (every bit set), so no hit."""
    c = parsed(tmp_path, BRIGHT_CENTRE)
    assert cascade.windows(c, spot()) == [(8, 8)]
    assert cascade.windows(c, np.full((20, 20), 90, dtype=np.uint8)) == []
    # the bit order: code 2 is the bottom-left block alone at or above the centre (bit 1)
    code2 = cascade_xml([(0, "4 " + "0 " * 7, "1.0", "-1.0")], ["0 0 2 2"])
    img = spot()
    img[12:14, 8:10] = 255  # the block below-left of the centre block of the window at (8, 8)
    assert cascade.windows(parsed(tmp_path, code2), img) == [(8, 8)]


def test_detect_maps_the_hits_back_and_groups_them(tmp_path: Path) -> None:
    """At scale one the window steps two pixels; the hit's box is the window's. With a scale step that leaves no
    second scale, the one hit is the result when one neighbour is enough, and nothing when more are needed."""
    c = parsed(tmp_path, BRIGHT_CENTRE)
    assert cascade.detect(c, spot(), Fraction(5), 0, 1) == ((8, 8, 6, 6),)
    assert cascade.detect(c, spot(), Fraction(5), 1, 1) == ()
    assert cascade.detect(c, spot(at=(9, 10)), Fraction(5), 0, 1) == ()  # (7, 8) is off the two-pixel grid
    with pytest.raises(cascade.CascadeError):
        cascade.detect(c, spot(), Fraction(1), 0, 1)


def test_detect_scans_a_smaller_copy_at_the_next_scale(tmp_path: Path) -> None:
    """A 4 x 4 white square is the bright centre of a window at half size: the scale-2 copy (bilinear, centres
    aligned) shows it as a 2 x 2 square, and the hit maps back to a 12-pixel box at twice its position. Windows
    below the smallest size are not scanned (scale one), and the scan stops where the window no longer fits."""
    img = np.zeros((20, 20), dtype=np.uint8)
    img[12:16, 12:16] = 255
    half = cascade.resize(img, 10, 10)
    assert half[6:8, 6:8].min() == 255 and int(half.sum()) == 4 * 255
    c = parsed(tmp_path, BRIGHT_CENTRE)
    assert cascade.detect(c, img, Fraction(2), 0, 7) == ((8, 8, 12, 12),)


def test_the_grouping_keeps_groups_above_the_neighbours_and_drops_a_box_inside_a_stronger_one() -> None:
    """Boxes whose edges differ by at most a fifth of their mean smaller side are one group; a group's box is the
    mean, rounded half up; a weaker group inside a stronger one's box grown by a fifth is dropped."""
    a = [(100, 100, 50, 50), (104, 102, 50, 50), (98, 101, 51, 51)]
    far = [(300, 300, 40, 40)]
    assert cascade.group(a + far, 2) == ((101, 101, 50, 50),)
    assert cascade.group(a + far, 0) == ((101, 101, 50, 50), (300, 300, 40, 40))
    strong = [(200, 200, 100, 100)] * 5
    weak = [(210, 220, 40, 40)] * 2
    assert cascade.group(strong + weak, 1) == ((200, 200, 100, 100),)


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (cascade_xml([(0, CODE0.strip(), "1", "-1")], ["0 0 2 2"], feature_type="HAAR"), "featureType"),
        (cascade_xml([(0, CODE0.strip(), "1", "-1")], ["0 0 3 3"]), "leaves the window"),
        (cascade_xml([(1, CODE0.strip(), "1", "-1")], ["0 0 2 2"]), "does not exist"),
        (cascade_xml([(0, "1 0 0", "1", "-1")], ["0 0 2 2"]), "categorical stump"),
        (cascade_xml([(0, CODE0.strip(), "one", "-1")], ["0 0 2 2"]), "not a number"),
        (cascade_xml([(0, CODE0.strip(), "1", "-1")], ["0 0 2 2"], stages=2), "stageNum"),
        ("<opencv_storage>", "not XML"),
    ],
)
def test_a_file_the_evaluator_does_not_take_is_refused_with_its_reason(tmp_path: Path, text: str, why: str) -> None:
    with pytest.raises(cascade.CascadeError, match=why):
        parsed(tmp_path, text)


def _pinned(tmp_path: Path, content: str, sha: str | None = None) -> tuple[Path, Path]:
    folder = tmp_path / "faces"
    folder.mkdir()
    (folder / "x.xml").write_text(content, encoding="ascii")
    digest = sha or hashlib.sha256(content.encode()).hexdigest()
    versions = tmp_path / "versions.toml"
    versions.write_text(
        f'[face_cascade]\nfile = "x.xml"\nrelease = "4433ab1ae1166ea75acfe99eb0f18709dac329a0"\nsha256 = "{digest}"\n',
        encoding="ascii",
    )
    return folder, versions


def test_the_pinned_cascade_is_refused_when_its_sha256_differs(tmp_path: Path) -> None:
    folder, versions = _pinned(tmp_path, BRIGHT_CENTRE)
    assert faces.load(folder, versions).width == 6
    (folder / "x.xml").write_text(BRIGHT_CENTRE.replace("1.0", "0.9", 1), encoding="ascii")
    with pytest.raises(faces.FacesError, match="SHA-256"):
        faces.load(folder, versions)
    (folder / "x.xml").unlink()
    with pytest.raises(MissingInputError, match=r"setup\.sh --install"):
        faces.load(folder, versions)


def test_the_real_pin_names_the_detectors_commit() -> None:
    p = faces.pin()
    assert p.release.startswith(faces.DETECTOR.split("-")[2]) and len(p.sha256) == 64


def test_a_picture_is_prepared_over_grey_and_equalised() -> None:
    """Transparency is mid grey before the luma; equalisation spreads the values present from 0 to 255."""
    rgba = np.zeros((2, 2, 4), dtype=np.uint8)
    rgba[0, 0] = (255, 255, 255, 255)  # white
    rgba[0, 1] = (0, 0, 0, 255)  # black
    # [1, :] transparent: the grey behind it
    g = faces.gray(rgba)
    assert g[0, 0] == 255 and g[0, 1] == 0 and g[1, 0] == g[1, 1]
    assert 0 < g[1, 0] < 255
    flat = np.full((3, 3), 77, dtype=np.uint8)
    assert (faces.equalise(flat) == flat).all()


def test_text_regions_are_the_changed_cells_grouped_into_boxes() -> None:
    """Two separate changed patches give two boxes on the 8-pixel cell grid; a change below a cell's count of
    pixels gives none; a picture of other size is compared on the top-left overlap."""
    jp = np.zeros((64, 64, 4), dtype=np.uint8)
    jp[..., 3] = 255
    en = jp.copy()
    en[9:14, 3:20, :3] = 255  # rows 1, columns 0-2 of the cell grid
    en[40:42, 40:42, :3] = 255  # 4 pixels: a cell's minimum
    en[60, 60, :3] = 255  # one pixel: below it
    assert ps.text_regions(jp, en) == ((0, 8, 24, 8), (40, 40, 8, 8))
    wider = np.zeros((64, 80, 4), dtype=np.uint8)
    wider[..., 3] = 255
    wider[:64, :64] = en
    assert ps.text_regions(jp, wider) == ((0, 8, 24, 8), (40, 40, 8, 8))


def test_the_shown_list_is_every_source_picture_an_op_names_but_rule_masks() -> None:
    pic, mask, derived = "src:a.arc/p:" + "0" * 16, "src:a.arc/m:" + "1" * 16, "src:a.arc/q:" + "2" * 16

    def entry(k: str, cat: str) -> Entry:
        return Entry("a.arc", k.split("/")[1].split(":")[0], ("a.arc",), cat, "", k, 10, 10)

    light = "src:a.arc/l:" + "3" * 16
    opt = "src:a.arc/o:" + "4" * 16  # a choice's option picture: a shown category, but the interface's
    res = Resolver.build(
        [
            entry(pic, "sprite"),
            entry(mask, "rule_mask"),
            entry(derived, "event_cg"),
            entry(light, "ui"),
            entry(opt, "sprite"),
        ],
        (),
    )
    ops = (
        ir.op(
            "OBJ_SET",
            None,
            obj=0,
            asset=ir.AssetRef(pic),
            x=0,
            y=0,
            scale=1 << 16,
            angle=0,
            origin_x=0,
            origin_y=0,
            opacity=255,
            key=0,
            blend=0,
            fade=0,
            flags=0,
            stop=0,
            stop_new=0,
            free=0,
            start=0,
        ),
        ir.op("BG_SET", None, asset=ir.AssetRef(f"flipbook:2,100:{derived}")),
        # the lights' picture is the particle layer's texture, never a shot's picture (ruling LR-40)
        ir.op("PARTICLES", None, kind=0, interval=4, speed=0, key=7, time=0, picture=ir.AssetRef(light)),
        # a choice's option picture is the interface's, never a shot's picture (ruling LR-261)
        ir.op("CHOICE_PICTURE", None, option=0, picture=ir.AssetRef(f"choice:en:{opt}"), place=0),
    )
    unit = ir.Unit("u", "0" * 16, (*ops, ir.Batch(_commit_rule(mask))))
    assert hints.shown({"u": unit}, res) == (pic, derived), "a rule mask, the lights' or an option's picture shown"


def _commit_rule(mask: str) -> ir.Op:
    return ir.op(
        "COMMIT_RULE",
        None,
        mask=ir.AssetRef(mask),
        time=0,
        curve=ir.CurveRef("c"),
        soft=0,
        clear_below=0,
        frees=0,
        lead=0,
    )


def _table(*rows: hints.Row) -> JsonObject:
    return hints.document(rows)


ROW = hints.Row("00000000000000aa", "jp", 1280, 960, ((10, 20, 30, 30),), ())


def test_the_hints_table_is_numbers_and_hashes_only() -> None:
    doc = _table(ROW, hints.Row("00000000000000bb", "en", 640, 480, (), ((0, 8, 24, 8),)))
    assert profile_schema.validate("hints.json", doc) == []
    first, second = ROW.as_json(), doc["rows"][1] if isinstance(doc["rows"], list) else None
    assert isinstance(first, list)
    text_box: JsonValue = [["face", 0, 1, 1]]
    for bad in (
        [[*first[:4], text_box, []]],  # a string where a number goes
        [second, first],  # out of key order
        [["not-a-hash", *first[1:]]],
    ):
        assert profile_schema.validate("hints.json", {**doc, "rows": bad}) != []
    assert profile_schema.validate("hints.json", {**doc, "detector": "another"}) != []


def test_align_check_fails_when_a_second_run_gives_other_hints(tmp_path: Path) -> None:
    """Seed of the determinism check (R15): the table a run would write differs from the recorded one by one box -
    align --check reports hints.json drifted; equal tables pass; the owner's framing.json is no table of align's."""
    from utsusemi.bgi import profile

    root = tmp_path / "profile"
    (root / "alignment").mkdir(parents=True)
    (root / "alignment" / "summary.json").write_text('{"profile_key_check": "k"}', encoding="ascii")
    profile.write("hints.json", _table(ROW), root)
    (root / "framing.json").write_text("{}", encoding="ascii")
    summary: JsonObject = {"profile_key_check": "k"}
    tables: dict[str, JsonObject] = {"alignment/summary.json": summary, "hints.json": _table(ROW)}
    (root / "alignment" / "summary.json").write_text(profile.dumps(tables["alignment/summary.json"]), encoding="ascii")
    bad, copy = data._drift(tables, root, "k", {})
    assert (bad, copy) == ([], "same_copy")
    moved = hints.Row(ROW.key, ROW.source, ROW.width, ROW.height, ((11, 20, 30, 30),), ())
    bad, _ = data._drift({**tables, "hints.json": _table(moved)}, root, "k", {})
    assert bad == ["hints.json drifted: not what this copy aligns to (run `utsusemi align` without --check)"]


def test_lower_refuses_a_hints_table_that_is_not_its_ir() -> None:
    """Seed of pass 5's coverage check (R15): a shown picture without a row, and a row of no shown picture, each fail
    with the fix; no table at all fails; the table of exactly the shown pictures passes."""
    shown = ["src:a.arc/p:" + "0" * 16, "src:a.arc/q:" + "1" * 16]
    hp, hq = hints.key_hash(shown[0]), hints.key_hash(shown[1])
    h = framing.Hints(1, 1, (), ())
    assert hints.coverage({hp: h, hq: h}, shown) == []
    assert hints.coverage({hp: h}, shown) == [
        f"hints.json: shown picture {hq} has no row (run `utsusemi align --shown` with lower's shown.json)"
    ]
    assert hints.coverage({hp: h, hq: h, "00000000000000ff": h}, shown) == [
        "hints.json: row 00000000000000ff is no shown picture (run `utsusemi align --shown` with lower's shown.json)"
    ]
    assert len(hints.coverage(None, shown)) == 1
