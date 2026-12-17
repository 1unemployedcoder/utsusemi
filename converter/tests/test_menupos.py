# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic pictures and places only.
"""The owner's places of the menus' buttons (ruling LR-356; ir.menupos, cli.menuart, cli.menureview): the profile's
offsets move a screen's group and single buttons in the converter's menu placement for both sources (the art items in
every state and the gallery's entries' places together); the conversion's check refuses a moved button off the screen
or over another; the menu-review page, served headless on 127.0.0.1, saves into the profile's table exactly what was
moved, and nothing from another page or past the check."""

from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

from utsusemi.bgi import profile_schema
from utsusemi.cli import menuart, menureview
from utsusemi.gen import formats as gf
from utsusemi.ir import menupos
from utsusemi.psp import pack as pk
from utsusemi.psp import target as tg
from utsusemi.psp import uiart, uigallery, uimenu

FONTS = tg.verified_fonts()
ROLES = uimenu.ROLES


def _pic(h: int, w: int, seed: int, margin: int = 0) -> np.ndarray:
    """An invented opaque picture, `margin` px of it transparent on every side."""
    y, x = np.mgrid[0:h, 0:w]
    out = np.stack([(x * 7 + seed) % 200 + 30, (y * 3 + seed) % 200 + 30, (x + y) % 200 + 30, x * 0 + 255], -1)
    out = out.astype(np.uint8)
    if margin:
        out[:margin], out[-margin:], out[:, :margin], out[:, -margin:] = 0, 0, 0, 0
    return out


def _column(roles: tuple[str, ...], x: int, y0: int, step: int, w: int = 60, h: int = 20) -> list[uimenu.Element]:
    return [
        uimenu.Element(r, k, _pic(h, w, 10 * i + k), x, y0 + step * i) for i, r in enumerate(roles) for k in range(2)
    ]


def _screens() -> list[tuple[str, list[uimenu.Element]]]:
    """An invented title (its background and a column), config (a choice of two, a slider) and save screen."""
    title = [uimenu.Element("title_bg", 0, _pic(272, 480, 1), 0, 0)]
    title += _column(("title_new_game", "title_continue", "title_load", "title_exit"), 30, 100, 30)
    config = [uimenu.Element("config_bg", 0, _pic(272, 480, 2), 0, 0)]
    config += [uimenu.Element("config_choice", k, _pic(10, 40, 3 + k), 200 + 60 * v, 40, 3, v)
               for v in range(2) for k in range(2)]  # fmt: skip
    config += [uimenu.Element("config_slider", k, _pic(10, 10, 5), 200, 60, 5, 10 | 12 << 8) for k in range(2)]
    save = [uimenu.Element("save_slot", 0, _pic(24, 280, 6, margin=2), 18, 30 + 30 * r, r) for r in range(3)]
    return [("title", title), ("config", config), ("save", save)]


def _at(screens: list[list[uimenu.Element]], role: str, arg0: int = 0, arg1: int = 0) -> set[tuple[int, int]]:
    return {(e.x, e.y) for es in screens for e in es if e.role == role and e.arg0 == arg0 and e.arg1 == arg1}


def test_offsets_move_a_screens_group_and_single_buttons_in_every_state() -> None:
    """Ruling LR-356: a screen's group offset moves each of its buttons, a button's own offset adds to it, in every
    state of the button (the cursor's one with the drawn one); the backgrounds and other screens stay."""
    offsets = {
        "title": menupos.Move((0, 4), {"title_exit": (3, 0)}),
        "config": menupos.Move((0, 0), {"config_choice:3:1": (-5, 2), "config_slider:5": (0, 7)}),
    }
    got = menuart.place(_screens(), offsets)
    assert _at(got, "title_bg") == {(0, 0)} and _at(got, "config_bg") == {(0, 0)}, "a background moved"
    assert _at(got, "title_new_game") == {(30, 104)}, "the title's group offset was not applied"
    assert _at(got, "title_exit") == {(33, 194)}, "a button's own offset did not add to its group's"
    assert _at(got, "config_choice", 3, 1) == {(255, 42)} and _at(got, "config_choice", 3, 0) == {(200, 40)}, (
        "the choice's value 1 alone should move"
    )
    assert _at(got, "config_slider", 5, 10 | 12 << 8) == {(200, 67)}, "the slider did not move"
    assert _at(got, "save_slot", 1) == {(18, 60)}, "a screen without offsets moved"
    assert len({e.state for es in got for e in es if e.role == "title_exit"}) == 2, "a state was lost"


def test_the_gallerys_entries_move_with_their_screens_offsets() -> None:
    """Ruling LR-356: the CG pages' and the scene replay's entries (the [ui.gallery] places by slot) move with their
    screen's group and their slot's own offset, as the check saw them."""
    grid = uigallery.Grid(((10, 20), (90, 20), (10, 80)), (74, 56))
    offsets = {"gallery": menupos.Move((0, 6), {"gallery_slot:2": (4, 0)})}
    assert menuart.moved_grid("gallery", grid, offsets).places == ((10, 26), (90, 26), (14, 86)), "slots not moved"
    assert menuart.moved_grid("replay", grid, offsets).places == grid.places, "another screen's offsets taken"
    assert [b.key for b in menuart.slot_buttons("gallery", grid)] == ["gallery_slot:0", "gallery_slot:1",
                                                                       "gallery_slot:2"]  # fmt: skip


def test_both_sources_take_their_own_offsets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling LR-356: the full set's menus take the table's `jp` offsets, the EN-only mode's its `en` ones, through to
    the art items the package holds."""
    table = {"jp": {"title": menupos.Move((0, 2))}, "en": {"title": menupos.Move((0, 5))}}
    seen: list[object] = []

    def jp(game_jp: Path, fonts: object, first: int, gallery: object, moves: object = None) -> uimenu.Sheets:
        seen.append(moves)
        return uimenu.Sheets((), ())

    monkeypatch.setattr(menuart, "_jp", jp)
    menuart.build(Path("en"), FONTS, 3, game_jp=Path("jp"), offsets=table)
    assert seen == [table["jp"]], "the full set did not take the jp offsets"
    title = _screens()[0][1]
    monkeypatch.setattr(menuart, "source", lambda game: None)
    monkeypatch.setattr(uimenu, "title", lambda src, labels, fonts: title)
    for name in ("menu", "config", "confirm", "save"):
        monkeypatch.setattr(uimenu, name, lambda *a: [])
    sheets = menuart.build(Path("en"), FONTS, 3, offsets=table)
    items = [gf.UiArt.unpack(b) for b in sheets.items]
    first = [(it.x, it.y) for it in items if it.role == ROLES["title_new_game"]]
    assert first == [(30, 105), (30, 105)], "the EN-only mode's art items did not take the en offsets"


def test_the_check_refuses_a_button_off_the_screen_or_over_another() -> None:
    """Ruling LR-356: the conversion fails offsets that move a button's rectangle off the 480 x 272 screen or that
    move two buttons of a screen against each other until their pictures' opaque boxes overlap; buttons moved together
    keep their places against each other, and a transparent margin is no overlap."""
    with pytest.raises(menupos.MenuPosError, match=r"title_exit at \(30, 253\) 60 x 20 leaves the 480 x 272 screen"):
        menuart.place(_screens(), {"title": menupos.Move((0, 63))})
    menuart.place(_screens(), {"title": menupos.Move((0, 62))})  # the column's end on the screen's last row
    with pytest.raises(menupos.MenuPosError, match="leaves the 480 x 272 screen"):
        menuart.place(_screens(), {"config": menupos.Move((0, 0), {"config_slider:5": (171, 0)})})  # its 10 squares
    with pytest.raises(menupos.MenuPosError, match="save_slot:0 over save_slot:1"):
        menuart.place(_screens(), {"save": menupos.Move((0, 0), {"save_slot:0": (0, 11)})})
    menuart.place(_screens(), {"save": menupos.Move((0, 0), {"save_slot:0": (0, 10)})})  # margins overlap only
    menuart.place(_screens(), {"save": menupos.Move((0, 40))})  # the group together
    bad = menupos.check(menuart.buttons("title", _screens()[0][1]), {"title": menupos.Move((-31, 0))})
    assert bad and all("leaves" in b for b in bad), "a column moved off the left edge passed"


def test_the_table_is_enumerated_and_a_columns_button_moves_sideways_only() -> None:
    """Ruling LR-356: the profile's table holds sources, screens, button keys of that screen and offsets within the
    screen's size, nothing else; a column's single button cannot move up or down (the runtime draws its column at an
    even step); unmoved entries are not written."""
    moved = {"menu": {"group": [0, 12]}, "config": {"buttons": {"config_choice:3:1": [-2, 4]}}}
    ok = {"format": menupos.FORMAT, "sources": {"jp": moved}}
    assert profile_schema.validate(menupos.TABLE, ok) == []
    for bad in (
        {"format": menupos.FORMAT, "sources": {"jp": {"menu": {"buttons": {"menu_save": [0, 3]}}}}},
        {"format": menupos.FORMAT, "sources": {"jp": {"menu": {"buttons": {"save_slot:1": [2, 0]}}}}},
        {"format": menupos.FORMAT, "sources": {"jp": {"menu": {"group": [0, 999]}}}},
        {"format": menupos.FORMAT, "sources": {"jp": {"menu": {"group": [0, 0]}}}},
        {"format": menupos.FORMAT, "sources": {"kr": {}}},
        {"format": menupos.FORMAT, "sources": {"jp": {"menu": {"group": [0, 1], "text": "a line of the game"}}}},
    ):
        assert profile_schema.validate(menupos.TABLE, bad), bad
    doc = menupos.document({"jp": {"menu": menupos.Move((0, 0), {"menu_save": (0, 0), "menu_load": (2, 0)})}})
    assert doc == {"format": menupos.FORMAT, "sources": {"jp": {"menu": {"buttons": {"menu_load": [2, 0]}}}}}


# ---- the page --------------------------------------------------------------------------------------------------------


def _package(tmp: Path) -> Path:
    """A synthetic package's ui pack: a layout with the invented screens' art items after no pieces, their sheets."""
    screens = [es for _, es in _screens()] + [_column(("menu_save", "menu_load"), 0, 40, 17, 100, 16)]
    sheets = uimenu.sheets(screens, 1)
    layout = uiart.with_art(pk.EMPTY_LAYOUT, sheets.items)
    assets = [layout, *sheets.pictures]
    index_at, sector = gf.PackHeader.FORMAT.size, gf.META_SECTOR
    data_at = -(-(index_at + gf.PackIndexEntry.FORMAT.size * len(assets)) // sector) * sector
    index, data = b"", b""
    for a in assets:
        index += gf.PackIndexEntry(sector=len(data) // sector, size=len(a), meta=0).pack()
        data += a + bytes(-len(a) % sector)
    head = gf.PackHeader(class_=gf.CLASSES["ui"], part=0, asset_first=0, asset_count=len(assets), index_offset=index_at,
                         data_offset=data_at, package_id=bytes(16), index_crc32=0, header_crc32=0)  # fmt: skip
    pkg = tmp / "pkg"
    pkg.mkdir()
    blob = head.pack() + index
    (pkg / "ui00.usp").write_bytes(blob + bytes(data_at - len(blob)) + data)
    return pkg


@pytest.fixture
def page(tmp_path: Path) -> Iterator[tuple[menureview.Review, int, Path]]:
    root = tmp_path / "profile"
    root.mkdir()
    review = menureview.Review(menureview.read_layout(_package(tmp_path)), root)
    server = menureview.serve(review)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        yield review, server.server_address[1], root
    finally:
        server.shutdown()
        server.server_close()


def _request(port: int, method: str, path: str, body: object = None, headers: dict[str, str] | None = None
             ) -> tuple[int, bytes]:  # fmt: skip
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    data = None if body is None else json.dumps(body).encode("ascii")
    c.request(method, path, body=data, headers={"Content-Type": "application/json", **(headers or {})})
    r = c.getresponse()
    out = r.status, r.read()
    c.close()
    return out


def test_the_page_lists_the_packages_buttons_where_they_were_before_the_offsets(
    page: tuple[menureview.Review, int, Path],
) -> None:
    """The page's screens are the package's, each button at its art items' place (no conversion record: none
    applied), the in-game menu over the dimmed scene, the title a column; it is served on 127.0.0.1 only."""
    review, port, _ = page
    status, body = _request(port, "GET", "/api/layout")
    assert status == 200
    doc = json.loads(body)
    by = {s["name"]: s for s in doc["screens"]}
    assert sorted(by) == ["config", "menu", "save", "title"]
    assert by["title"]["column"] and by["menu"]["dim"] and not by["config"]["column"]
    title = {b["key"]: (b["x"], b["y"]) for b in by["title"]["buttons"]}
    assert title == {"title_new_game": (30, 100), "title_continue": (30, 130), "title_load": (30, 160),
                     "title_exit": (30, 190)}  # fmt: skip
    slider = next(b for b in by["config"]["buttons"] if b["key"] == "config_slider:5")
    assert (slider["w"], len(slider["shown"])) == (10 + 9 * 12, 10), "a slider's squares all"
    assert _request(port, "GET", "/pic/0.png")[0] == 200
    page_html = _request(port, "GET", "/")[1]
    assert review.token.encode() in page_html
    status, _ = _request(port, "GET", "/api/layout", headers={"Host": "example.org"})
    assert status == 403, "a request naming another host was served"


def test_the_pages_save_writes_exactly_what_was_moved(page: tuple[menureview.Review, int, Path]) -> None:
    """Ruling LR-356: Save writes the profile's table with this source's moved offsets exactly (a zero offset, an
    unmoved screen left out; the other source's table kept), refuses a POST without the page's token, and refuses,
    writing nothing, offsets the conversion's check fails."""
    review, port, root = page
    other = {"en": {"save": menupos.Move((0, 3))}}
    menupos.write(root, other)
    sent = {"screens": {
        "title": {"group": [0, 5], "buttons": {"title_exit": [2, 0], "title_load": [0, 0]}},
        "config": {"group": [0, 0], "buttons": {"config_choice:3:1": [-4, 1]}},
        "menu": {"group": [0, 0], "buttons": {}},
    }}  # fmt: skip
    status, _ = _request(port, "POST", "/api/save", sent)
    assert status == 403, "a POST without the page's token was taken"
    status, body = _request(port, "POST", "/api/save", sent, {"X-Token": review.token})
    assert status == 200, body
    want = {"title": {"group": [0, 5], "buttons": {"title_exit": [2, 0]}},
            "config": {"buttons": {"config_choice:3:1": [-4, 1]}}}  # fmt: skip
    doc = json.loads((root / menupos.TABLE).read_text(encoding="ascii"))
    assert doc == {"format": menupos.FORMAT, "sources": {"jp": want, "en": {"save": {"group": [0, 3]}}}}, doc
    assert json.loads(body)["saved"] == want
    assert profile_schema.validate(menupos.TABLE, doc) == []
    before = (root / menupos.TABLE).read_bytes()
    off = {"screens": {"title": {"group": [0, 80]}}}
    status, body = _request(port, "POST", "/api/save", off, {"X-Token": review.token})
    assert status == 400 and b"leaves the 480 x 272 screen" in body, body
    status, _ = _request(port, "POST", "/api/save", {"screens": {"title": {"buttons": {"title_exit": [0, 3]}}}},
                         {"X-Token": review.token})  # fmt: skip
    assert status == 400, "a column's button moved up or down was saved"
    assert (root / menupos.TABLE).read_bytes() == before, "a refused save wrote the table"


def test_the_page_takes_away_the_offsets_its_package_was_made_with(tmp_path: Path) -> None:
    """A package converted with offsets records them (`<package>/ir/menu_offsets.json`): the page's places are its
    art items' less those, so the profile's offsets start from the places before them."""
    pkg = _package(tmp_path)
    (pkg / "ir").mkdir()
    applied = {"title": menupos.Move((0, -4), {"title_exit": (2, 0)})}
    (pkg / "ir" / menupos.TABLE).write_text(menupos.dumps(menupos.applied("en", applied)), encoding="ascii")
    layout = menureview.read_layout(pkg)
    assert layout.source == "en"
    title = {b.key: (b.x, b.y) for b in layout.buttons() if b.screen == "title"}
    assert title["title_new_game"] == (30, 104) and title["title_exit"] == (28, 194), title


# ---- buttons left out (ruling LR-360) --------------------------------------------------------------------------------


def test_a_left_out_exit_is_gone_in_every_state_and_the_others_keep_their_places() -> None:
    """Ruling LR-360: the title's Exit left out (the PSP's HOME menu leaves the game) is in no state of the art, the
    other buttons keep their places (it is its column's last), and the check no longer weighs it: a group move that
    put it off the screen passes; leaving out a button that is not its column's last fails."""
    gone = {"title": menupos.Move((0, 63), removed=frozenset({"title_exit"}))}
    got = menuart.place(_screens(), gone)
    assert not _at(got, "title_exit"), "the left-out Exit is still in the art"
    assert _at(got, "title_new_game") == {(30, 163)} and _at(got, "title_load") == {(30, 223)}, "the others moved"
    middle = [("title", [e for e in _screens()[0][1] if e.role != "title_exit"]
               + _column(("title_exit",), 30, 130, 0) + _column(("title_config",), 30, 220, 0))]  # fmt: skip
    with pytest.raises(menupos.MenuPosError, match="title_exit not its column's last buttons"):
        menuart.place(middle, {"title": menupos.Move(removed=frozenset({"title_exit"}))})


def test_both_sources_leave_out_their_own_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling LR-360: the EN-only mode's art leaves out the title's Exit its own table names, through to the package's
    art items."""
    title = _screens()[0][1]
    monkeypatch.setattr(menuart, "source", lambda game: None)
    monkeypatch.setattr(uimenu, "title", lambda src, labels, fonts: title)
    for name in ("menu", "config", "confirm", "save"):
        monkeypatch.setattr(uimenu, name, lambda *a: [])
    table = {"en": {"title": menupos.Move(removed=frozenset({"title_exit"}))}}
    roles = {gf.UiArt.unpack(b).role for b in menuart.build(Path("en"), FONTS, 3, offsets=table).items}
    assert ROLES["title_exit"] not in roles and ROLES["title_load"] in roles, "the EN-only mode kept its Exit"
    roles = {gf.UiArt.unpack(b).role for b in menuart.build(Path("en"), FONTS, 3, offsets={}).items}
    assert ROLES["title_exit"] in roles


def test_the_table_leaves_out_only_the_exits_of_their_own_screens() -> None:
    """Ruling LR-360: a screen's `removed` lists only its own buttons of REMOVABLE (the title's and the menu's Exit),
    sorted and once; it is written with the offsets and read back."""
    doc = menupos.document({"jp": {"title": menupos.Move((0, 4), removed=frozenset({"title_exit"}))}})
    assert doc == {"format": menupos.FORMAT, "sources": {"jp": {"title": {"group": [0, 4], "removed": ["title_exit"]}}}}
    assert profile_schema.validate(menupos.TABLE, doc) == []
    assert menupos.from_doc(doc)["jp"]["title"].removed == {"title_exit"}
    for screen, gone in (("title", ["title_new_game"]), ("menu", ["title_exit"]), ("title", []),
                         ("title", ["title_exit", "title_exit"])):  # fmt: skip
        bad = {"format": menupos.FORMAT, "sources": {"jp": {screen: {"removed": gone}}}}
        assert profile_schema.validate(menupos.TABLE, bad), (screen, gone)


def test_the_page_saves_a_left_out_exit_and_no_longer_weighs_it(page: tuple[menureview.Review, int, Path]) -> None:
    """Ruling LR-360: the page lists the title's Exit as one that may be left out; a save that leaves it out with a
    move that would have put it off the screen is written exactly; a button that may not be left out is refused."""
    review, port, root = page
    by = {s["name"]: s for s in json.loads(_request(port, "GET", "/api/layout")[1])["screens"]}
    assert by["title"]["removable"] == ["title_exit"] and by["config"]["removable"] == []
    sent = {"screens": {"title": {"group": [0, 63], "buttons": {}, "removed": ["title_exit"]}}}
    status, body = _request(port, "POST", "/api/save", sent, {"X-Token": review.token})
    assert status == 200, body
    doc = json.loads((root / menupos.TABLE).read_text(encoding="ascii"))
    assert doc["sources"] == {"jp": {"title": {"group": [0, 63], "removed": ["title_exit"]}}}, doc
    bad = {"screens": {"title": {"removed": ["title_load"]}}}
    assert _request(port, "POST", "/api/save", bad, {"X-Token": review.token})[0] == 400
