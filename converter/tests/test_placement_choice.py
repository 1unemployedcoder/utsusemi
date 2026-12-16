# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The choices' option pictures in the placement check (`cli.placement`; ui.md section 3, ruling LR-261): a
`CHOICE_PICTURE` shows the EN copy's picture (or our plate) by ui's rule, not by scene coordinates: the options at
their places at the game's scale in the screen's centred band, moved together into the screen (the converter writes
the moved places; ui draws them as given); a choice whose options do not fit the screen together after the move is
a finding. A picture of another size from its chosen source named by a `CHOICE_PICTURE` is checked by that rule, not
reported as outside the check; every name and picture here is invented."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace

import pytest

from utsusemi.bgi import picture_sources as ps
from utsusemi.bgi import profile
from utsusemi.bgi.lower_commands import choice_place
from utsusemi.bgi.resolve import Entry, Resolver
from utsusemi.cli import placement as cp
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir.layout import UnitLayout
from utsusemi.ir.linebreak import Glyph
from utsusemi.ir.pager import Page

SCREEN_W, SCREEN_H = 480, 272  # spec/vram.toml meta.screen
GROUP = "data02xxx.arc"  # the scenario commands' picture group (invented archive name)


def _key(name: str, digit: str) -> str:
    return f"src:{GROUP}/{name}:" + digit * 16


def _entry(name: str, digit: str, w: int, h: int) -> Entry:
    return Entry(GROUP, name, (GROUP,), "screen", "", _key(name, digit), w, h)


def _choice(n: int, at: int) -> ir.Op:
    return ir.op(
        "CHOICE", at, dst=ir.Val(g.ValKind.LWORK, 1), open_yields=2, fade=60, lead=10, tail=10, show_fade=40,
        show_lead=1, show_tail=1, options_fade=50, options_lead=5, options_tail=5, close_hold=20, close_tail=2,
        count=n, options=tuple(ir.TextRef(f"c{k}") for k in range(n)),
    )  # fmt: skip


def _picture(k: int, key: str, x: int, y: int, at: int, kind: str = "choice:en:") -> ir.Op:
    """Option k's picture at the copy's place (x, y) of its 1280 x 960 screen, as the lowering places it."""
    return ir.op("CHOICE_PICTURE", at, option=k, picture=ir.AssetRef(kind + key), place=choice_place(x, y))


def _layouts(*body: ir.Item) -> dict[str, UnitLayout]:
    return {"u": UnitLayout(ir.Unit("u", "0" * 16, (*body, ir.op("END", 999))), (), (), {})}


def _places(layouts: Mapping[str, UnitLayout]) -> list[tuple[int, int]]:
    out = []
    for o in layouts["u"].unit.ops():
        if o.name == "CHOICE_PICTURE":
            v = o["place"]
            assert isinstance(v, int)
            x, y = v & 0xFFFF, v >> 16
            out.append((x - 0x10000 if x & 0x8000 else x, y - 0x10000 if y & 0x8000 else y))
    return out


def _copies(*pictures: tuple[str, str, tuple[int, int], tuple[int, int]]) -> tuple[Resolver, Resolver]:
    """The JP and EN copies' resolvers: per picture its name, key digit, JP size and EN size (source pixels)."""
    jp = Resolver.build([_entry(n, d, *j) for n, d, j, _ in pictures], ())
    en = Resolver.build([_entry(n, chr(ord(d) + 1), *e) for n, d, _, e in pictures], ())
    return jp, en


# An option strip of three states 600 x 60 source px (the copy's) and 603 x 60 (the EN copy's): one state 75 x 22
# canvas px at the game's scale (3/8 of 201 and 60, on the stored lattice)
STRIP = ("opt_a", "1", (600, 60), (603, 60))
OTHER = ("opt_b", "2", (600, 60), (603, 60))


def test_a_choice_picture_of_another_size_is_checked_by_uis_rule_not_reported_outside_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ruling LR-309: `utsusemi lower` failed with `CHOICE_PICTURE shows a picture of another size from its chosen
    source outside the check` for every choice whose option picture pictures.json takes from the EN copy at another
    size. The check follows a CHOICE_PICTURE by ui's rule: a choice that fits is no finding; its pictures count as
    named."""
    rows = [ps.Source(GROUP, n, "screen", ps.Decision("text", None), resized=True) for n, *_ in (STRIP, OTHER)]
    (tmp_path / "pictures.json").write_text(json.dumps(ps.document(rows)), encoding="ascii")
    monkeypatch.setattr(profile, "PROFILE_DIR", tmp_path)
    jp, en = _copies(STRIP, OTHER)
    layouts = _layouts(
        _choice(2, 0x40),
        _picture(0, _key("opt_a", "1"), 160, 300, 0x40),
        _picture(1, _key("opt_b", "2"), 160, 460, 0x40),
    )
    game = SimpleNamespace(units={})
    placed = cp.Placed.of(game, layouts, jp, en)  # type: ignore[arg-type]
    doc, bad = placed.facts(tmp_path)
    assert not [b for b in bad if "outside the check" in b], f"a CHOICE_PICTURE reported outside the check: {bad}"
    assert bad == [], bad
    assert doc["population"] == 2 and doc["named_by_ops"] == 2 and doc["ops_outside_the_check"] == 0


def test_the_move_brings_the_options_together_into_the_screen() -> None:
    """ui's rule (ui.md section 3): the options keep their places to one another; a set past the screen's right or
    bottom edge moves back by its overhang, one past the left or top edge forward; a set wider or taller than the
    screen keeps its left or top edge on the screen's."""
    assert cp.moved([(60, 76, 75, 22), (60, 136, 75, 22)]) == (0, 0)
    assert cp.moved([(10, -30, 75, 22), (10, 30, 75, 22)]) == (0, 30)  # above the screen: moved down
    assert cp.moved([(10, 240, 75, 22), (10, 260, 75, 22)]) == (0, -10)  # below it: moved up
    assert cp.moved([(450, 10, 75, 22)]) == (-45, 0)
    assert cp.moved([(0, -44, 160, 18), (0, 298, 160, 18)]) == (0, 44)  # 360 rows: the top on the screen's


def test_the_converter_writes_the_moved_places_and_a_set_that_fits_is_no_finding() -> None:
    """The places the lowering gives (the copy's at the game's scale in the screen's centred band, signed) are moved
    together into the screen by the options' pictures as ui draws them (the EN copy's, one state at canvas scale):
    the runtime draws the places it is given."""
    jp, en = _copies(STRIP, OTHER)
    inside = _layouts(
        _choice(2, 0x40),
        _picture(0, _key("opt_a", "1"), 160, 300, 0x40),
        _picture(1, _key("opt_b", "2"), 160, 460, 0x40),
    )
    got, doc, bad = cp.choice_places(inside, (jp, en), frozenset())
    assert bad == [] and _places(got) == [(60, 68), (60, 128)] and doc["moved"] == 0
    above = _layouts(
        _choice(2, 0x40),
        _picture(0, _key("opt_a", "1"), 160, 40, 0x40),
        _picture(1, _key("opt_b", "2"), 160, 200, 0x40),
    )
    assert _places(above) == [(60, -29), (60, 31)], "the lowering's places lie partly in the rows the band cuts"
    got, doc, bad = cp.choice_places(above, (jp, en), frozenset())
    assert bad == [] and _places(got) == [(60, 0), (60, 60)] and doc["moved"] == 1


def test_a_choice_whose_options_do_not_fit_the_screen_together_is_a_finding() -> None:
    """A wall of options over the copy's whole screen is 360 rows at the game's scale: moved, its top on the screen's,
    its last rows below the screen's bottom. The finding names the unit, the site and the rows."""
    wall = ("wall", "3", (1278, 50), (1278, 48))  # one state 159 x 18 canvas px
    jp, en = _copies(wall)
    body: list[ir.Item] = [_choice(60, 0x80)]
    body += [_picture(k, _key("wall", "3"), 426 * (k // 20), 48 * (k % 20), 0x80) for k in range(60)]
    got, doc, bad = cp.choice_places(_layouts(*body), (jp, en), frozenset())
    assert len(bad) == 1 and "site 0x80" in bad[0] and "478 x 360" in bad[0], bad
    assert doc["off_screen"] == 1
    assert min(y for _, y in _places(got)) == 0


def test_a_plate_option_is_sized_as_its_siblings_commonest_size_and_a_partial_set_is_drawn_as_texts() -> None:
    """Ruling LR-286 (d): our label on the plate the EN option pictures share is a strip of their commonest size; a
    choice one of whose options has no picture is drawn as its texts (ui.md section 3): no place to check."""
    big = ("opt_c", "4", (900, 90), (900, 90))
    jp, en = _copies(STRIP, OTHER, big)
    siblings = ",".join(_key(n, d) for n, d, *_ in (STRIP, OTHER, big))
    body = [
        _choice(2, 0x40),
        _picture(0, siblings, 1100, 300, 0x40, kind="choiceplate:6869:"),
        _picture(1, siblings, 1100, 460, 0x40, kind="choiceplate:6869:"),
    ]
    got, doc, bad = cp.choice_places(_layouts(*body), (jp, en), frozenset())
    assert bad == [] and _places(got) == [(405, 68), (405, 128)], _places(got)
    partial = _layouts(_choice(2, 0x40), _picture(0, _key("opt_a", "1"), 1270, 300, 0x40))
    got, doc, bad = cp.choice_places(partial, (jp, en), frozenset())
    assert bad == [] and doc["drawn_as_texts"] == 1 and _places(got) == [(476, 68)]


# The owner's decision of 2026-12-13 (PLAN.md, ruling LR-322): a 60-option grid over the copy's whole screen, every
# option the same picture and label, is centre-cropped as the menus' backgrounds are, not moved; it holds only while no
# option's effect can differ (the choice's result never observed).
WALL = ("wall", "3", (1278, 50), (1278, 48))  # one state 159 x 18 canvas px
RESULT = ir.Val(g.ValKind.LWORK, 1)  # `_choice`'s result


def _wall(at: int = 0x80, key: str = _key("wall", "3")) -> list[ir.Item]:
    body: list[ir.Item] = [_choice(60, at)]
    return body + [_picture(k, key, 426 * (k // 20), 48 * (k % 20), at) for k in range(60)]


def _unit(name: str, *body: ir.Item, pages: tuple[Page, ...] = ()) -> UnitLayout:
    return UnitLayout(ir.Unit(name, "0" * 16, (*body, ir.op("END", 999))), pages, (), {})


def _branch(target: str, at: int) -> ir.Op:
    return ir.op("JUMP_IF", at, a=RESULT, cmp=int(g.Cmp.EQ), b=ir.imm(0), target=ir.LabelRef(target))


def _cropped(*units: UnitLayout) -> tuple[dict[str, UnitLayout], frozenset[tuple[int, int]]]:
    return {u.unit.name: u for u in units}, frozenset({(units[0].unit.file_hash, 0x80)})


def test_a_choice_the_owner_had_cropped_keeps_its_places_in_the_band_when_its_options_are_the_same() -> None:
    """The grid stays at its places in the screen's centred band (the crop of the menus' backgrounds), rows above and
    below the screen and all; its result read only by a branch to the next item (the copy's `if` with nothing in
    either arm) and by nothing else before another choice writes it: no finding, counted as cropped."""
    jp, en = _copies(WALL)
    grid = _unit("u", *_wall(), _branch("L1", 0x90), ir.Label("L1"), ir.op("WAIT_CLICK", 0x94))
    other = _unit("v", _choice(1, 0x10), ir.op("SET", 0x14, dst=ir.Val(g.ValKind.LWORK, 2), src=RESULT))
    layouts, cropped = _cropped(grid, other)
    got, doc, bad = cp.choice_places(layouts, (jp, en), cropped)
    assert bad == [], bad
    assert doc["cropped"] == 1 and doc["off_screen"] == 0 and doc["moved"] == 0
    assert min(y for _, y in _places(got)) == -44 and max(y for _, y in _places(got)) == 298, "not moved: the band's"


def test_a_cropped_choice_whose_options_could_differ_is_a_finding() -> None:
    """Not an exemption: the decision holds while the options are the same picture and label and the result is never
    observed. A branch that skips an op, a read past a label (an entry the result may reach), a read after a call, a
    different picture or label: each a finding naming the site."""
    jp, en = _copies(WALL, ("wall2", "5", (1278, 50), (1278, 48)))
    write = ir.op("SET", 0x88, dst=RESULT, src=ir.imm(0))  # another write: what a read past a label or call may not see
    read = ir.op("SET", 0x94, dst=ir.Val(g.ValKind.LWORK, 2), src=RESULT)
    cases: dict[str, tuple[ir.Item, ...]] = {
        "a branch with an arm": (_branch("L1", 0x90), ir.op("WAIT_CLICK", 0x94), ir.Label("L1")),
        "a read past a label": (write, ir.Label("L1"), read),
        "a read after a call": (write, ir.op("CALL", 0x90, unit=ir.UnitRef("v"), mode=0), read),
    }
    for what, tail in cases.items():
        layouts, cropped = _cropped(_unit("u", *_wall(), *tail))
        _, _, bad = cp.choice_places(layouts, (jp, en), cropped)
        assert len(bad) == 1 and "site 0x80" in bad[0] and "result is read" in bad[0], (what, bad)
    elsewhere = _unit("v", ir.op("SET", 0x20, dst=ir.Val(g.ValKind.LWORK, 2), src=RESULT))  # at the unit's start
    layouts, cropped = _cropped(_unit("u", *_wall()), elsewhere)
    _, _, bad = cp.choice_places(layouts, (jp, en), cropped)
    assert len(bad) == 1 and "result is read" in bad[0] and "site 0x20" in bad[0], bad
    mixed = _wall()
    mixed[60] = _picture(59, _key("wall2", "5"), 852, 912, 0x80)
    layouts, cropped = _cropped(_unit("u", *mixed))
    _, _, bad = cp.choice_places(layouts, (jp, en), cropped)
    assert len(bad) == 1 and "pictures or labels differ" in bad[0], bad
    glyph = Glyph("latin", "body", 0x41, 0, 20)
    pages = tuple(Page(f"c{k}", "choice", "en", (glyph,) if k == 7 else ()) for k in range(60))
    layouts, cropped = _cropped(_unit("u", *_wall(), pages=pages))
    _, _, bad = cp.choice_places(layouts, (jp, en), cropped)
    assert len(bad) == 1 and "pictures or labels differ" in bad[0], bad


def test_the_owners_crop_holds_for_its_choice_only() -> None:
    """Another choice that does not fit the screen still fails; a decision naming no choice of the game fails (the
    profile and the game disagree)."""
    jp, en = _copies(WALL)
    layouts, _ = _cropped(_unit("u", *_wall()))
    _, doc, bad = cp.choice_places(layouts, (jp, en), frozenset({(layouts["u"].unit.file_hash, 0x81)}))
    assert len(bad) == 2 and doc["off_screen"] == 1 and doc["cropped"] == 0, bad
    assert any("site 0x81" in b and "no choice" in b for b in bad), bad
