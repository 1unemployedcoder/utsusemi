# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The decisions over the classifier's in pictures.json (ADR-0088; `bgi.picture_choices`, `picture_sources`): the
owner's choice of a picture's copy, written by the picture-review page into the table's `decided` column, kept by every
align (a check finds no drift, a write does not lose it) and followed by the hints table, which a table behind it fails;
a picture without a choice keeps the class's source (the JP picture while it is listed for review); and the interface's
settlement of the pictures of other dimensions the system programs load (`placement_recheck`). INV-DATA-4: the table
holds hashes and enumerated words only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import synthetic
from utsusemi import cli
from utsusemi.bgi import align, hints, picture_choices, profile, profile_schema, ui
from utsusemi.bgi import interface as bi
from utsusemi.bgi import picture_sources as ps
from utsusemi.bgi.profiles.subahibi import interface as pi
from utsusemi.common import name_hash

GROUP = "data02xxx.arc"


def _h(name: str) -> tuple[str, str]:
    return name_hash(GROUP), name_hash(name)


def _source(name: str, cls: str, review: str | None, category: str = "event_cg") -> ps.Source:
    return ps.Source(GROUP, name, category, ps.Decision(cls, review))


def _table(root: Path, *sources: ps.Source) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    doc = ps.document(sources)
    (root / "pictures.json").write_text(profile.dumps(doc), encoding="ascii")
    return dict(doc)


def _rows(root: Path) -> dict[str, tuple[Any, ...]]:
    """Name hash -> (class, source, review, decided) of the table in `root`."""
    doc = json.loads((root / "pictures.json").read_text(encoding="ascii"))
    assert profile_schema.validate("pictures.json", doc) == []
    return {r[1]: tuple(r[3:]) for r in doc["rows"]}


def test_a_choice_is_the_owners_and_the_rest_keep_the_class_source(tmp_path: Path) -> None:
    """A choice is written beside the class and the review reason, told from the classifier's by `decided`; the other
    rows are byte for byte what they were; a choice taken back gives the row back as the classifier left it."""
    root = tmp_path / "profile"
    before = _table(
        root,
        _source("ev_a", "text", "cg_text"),
        _source("ev_b", "unclassified", "unstable"),
        _source("ev_c", "mosaic", None),
    )
    assert picture_choices.read(root) == {}
    assert picture_choices.write(root, {_h("ev_a"): "en", _h("ev_b"): "jp"}) == 2
    assert _rows(root) == {
        name_hash("ev_a"): ("text", "en", "cg_text", "owner"),
        name_hash("ev_b"): ("unclassified", "jp", "unstable", "owner"),
        name_hash("ev_c"): ("mosaic", "en", None, None),
    }
    assert picture_choices.read(root) == {_h("ev_a"): "en", _h("ev_b"): "jp"}
    picture_choices.write(root, {_h("ev_a"): None, _h("ev_b"): None})
    assert json.loads((root / "pictures.json").read_text(encoding="ascii")) == before
    assert sorted(p.name for p in root.iterdir()) == ["pictures.json"]  # the write is atomic and leaves no part


def test_a_choice_the_table_cannot_hold_is_refused_whole(tmp_path: Path) -> None:
    root = tmp_path / "profile"
    _table(root, _source("ev_a", "text", "cg_text"), _source("sg", "text", "placement_recheck", "ui"))
    was = (root / "pictures.json").read_bytes()
    for bad, why in (
        ({_h("ev_a"): "en", _h("zz"): "en"}, "names no picture"),
        ({_h("ev_a"): "kohd"}, "refused"),
        ({_h("sg"): "en"}, "refused"),  # the interface's own check settles it, never the owner's eye
    ):
        with pytest.raises(picture_choices.ChoicesError, match=why):
            picture_choices.write(root, bad)
        assert (root / "pictures.json").read_bytes() == was
    with pytest.raises(picture_choices.ChoicesError, match=r"pictures\.json"):
        picture_choices.read(tmp_path / "none")


def test_the_schema_tells_who_decided(tmp_path: Path) -> None:
    """`source` follows the class unless the row says who decided otherwise, and only in the two ways there are."""
    g, n = _h("pic")
    doc = ps.document([])
    for row, ok in (
        ([g, n, "event_cg", "text", "en", "cg_text", "owner"], True),
        ([g, n, "event_cg", "text", "jp", "cg_text", "owner"], True),
        ([g, n, "ui", "text", "jp", "placement_recheck", "interface"], True),
        ([g, n, "event_cg", "text", "en", "cg_text", None], False),  # the EN picture, and nobody decided it
        ([g, n, "event_cg", "text", "en", "cg_text", "interface"], False),  # the interface settles its own only
        ([g, n, "ui", "text", "en", "placement_recheck", "owner"], False),
        ([g, n, "event_cg", "text", "fr", "cg_text", "owner"], False),
        ([g, n, "event_cg", "text", "en", "cg_text", "someone"], False),
        ([g, n, "event_cg", "text", "jp", "cg_text"], False),  # no `decided`: an earlier format
    ):
        assert (profile_schema.validate("pictures.json", {**doc, "rows": [row]}) == []) is ok, row
    assert profile_schema.decider("pictures.json") == profile_schema.PICTURE_REVIEW_PAGE
    assert profile_schema.writer("pictures.json") == profile_schema.ALIGN  # the one writer of the table itself
    assert profile_schema.decider("ui.json") is None
    picture_choices.own()


def test_the_choices_go_into_the_sources_and_a_lost_one_is_counted() -> None:
    a, b = _source("ev_a", "text", "cg_text"), _source("ev_b", "unclassified", "unstable")
    got, lost = ps.chosen([a, b], {_h("ev_a"): "en", _h("gone"): "jp"})
    assert [(s.source, s.decided, s.review) for s in got] == [("en", "owner", "cg_text"), ("jp", None, "unstable")]
    assert lost == 1
    again, _ = ps.chosen([a, b], {_h("ev_b"): "jp"})
    assert [s.decided for s in again] == [None, "owner"]


# ---- align over two synthetic copies ------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def game(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("choices")
    jp, en = synthetic.write_copy(root / "jp", "jp"), synthetic.write_copy(root / "en", "en")
    argv = ["align", "--jp", str(jp), "--en", str(en), "--out", str(root / "out")]
    argv += [*synthetic.inventories(jp, en, root / "inventories"), "--openbgi", str(synthetic.fake_openbgi(root / "t"))]
    return {"argv": argv, "jp": jp, "en": en}


def _align(
    game: dict[str, Any], root: Path, capfd: pytest.CaptureFixture[str], *more: str
) -> tuple[int, dict[str, Any]]:
    code = cli.run([*game["argv"], "--profile", str(root), *more, "--json"])
    return code, json.loads(capfd.readouterr().out)["result"]


def test_align_keeps_the_owners_choice(game: dict[str, Any], tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    """The table with a choice is what align makes again (the check data-check and make-psp run finds no drift), and an
    align that writes keeps the choice; a choice of a picture the copies no longer hold apart is never dropped in
    silence."""
    root = tmp_path / "profile"
    assert _align(game, root, capfd)[0] == 0
    ((name, plain),) = _rows(root).items()
    label = (name_hash(GROUP), name)
    assert plain[1] == "jp" and plain[3] is None
    picture_choices.write(root, {label: "en"})
    code, doc = _align(game, root, capfd, "--check")
    assert (code, doc["problems"]) == (0, [])
    code, doc = _align(game, root, capfd)
    assert (code, doc["problems"]) == (0, [])
    assert _rows(root)[name] == (plain[0], "en", plain[2], "owner")
    assert doc["pictures_decided"] == {"owner": {"jp": 0, "en": 1}, "interface": {"jp": 0, "en": 0}}
    table = json.loads((root / "pictures.json").read_text(encoding="ascii"))
    table["rows"].append([*_h("gone"), "ui", "other", "en", "other", "owner"])
    (root / "pictures.json").write_text(profile.dumps(table), encoding="ascii")
    was = (root / "pictures.json").read_bytes()
    code, doc = _align(game, root, capfd)
    assert code == 1 and doc["problems"] == [
        "pictures.json: 1 of the owner's choices names no picture that differs between these copies; not dropped: take "
        "it back on the picture-review page or give the copies it was made on"
    ]
    assert (root / "pictures.json").read_bytes() == was


def test_align_fails_on_hints_behind_the_choice(
    game: dict[str, Any], tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """hints.json names the copy the package takes a picture from, so a choice does nothing until align makes its row
    again (--shown): until then the check data-check and a player's conversion run fails and names the fix, instead of a
    package with the other picture."""
    root = tmp_path / "profile"
    assert _align(game, root, capfd)[0] == 0
    pics = ui.picture_index(game["jp"], align.copy_key(game["jp"]))
    picked = next(p for p in pics.by_name.values() if p.entry.name == "pick_1")
    key = hints.key_hash(picked.key)
    profile.write("hints.json", hints.document([hints.Row(key, "jp", 4, 4, (), ())]), root)
    assert _align(game, root, capfd, "--check")[1]["problems"] == []
    picture_choices.write(root, {_h("pick_1"): "en"})
    behind = [
        "hints.json: 1 shown pictures come from another copy than pictures.json decides (the first: "
        f"{key}); the package would show the other picture: run `utsusemi align --shown` with lower's shown.json"
    ]
    for more in (["--check"], []):
        code, doc = _align(game, root, capfd, *more)
        assert (code, doc["problems"]) == (1, behind), more
    profile.write("hints.json", hints.document([hints.Row(key, "en", 4, 4, (), ())]), root)
    assert _align(game, root, capfd, "--check")[1]["problems"] == []


# ---- the interface's pictures of other dimensions ------------------------------------------------------------------


def _system(name: str, review: str | None = "placement_recheck") -> ps.Source:
    return ps.Source("sys.arc", name, "ui", ps.Decision("text", review), resized=True)


def test_the_interface_settles_the_pictures_it_lays_out() -> None:
    """The automatic re-check (subsystems/converter.md section 2): a picture the port's interface draws is settled on
    the copy whose picture it lays out, one it draws nowhere keeps the JP picture (no placement to misfit); one drawn
    from both copies, one of another archive and one whose name the table holds only as a keyed label stay listed."""
    drawn = {name_hash("sg_menu"): frozenset({"jp"}), name_hash("sg_frame"): frozenset({"en"})}
    drawn[name_hash("sg_both")] = frozenset({"jp", "en"})
    other = ps.Source("data02xxx.arc", "sg_menu", "ui", ps.Decision("text", "placement_recheck"), resized=True)
    keyed = _system("x-0123456789abcdef")
    listed = _system("sg_menu", "cg_text")
    got = ps.laid_out(
        [_system("sg_menu"), _system("sg_frame"), _system("sg_unused"), _system("sg_both"), other, keyed, listed],
        drawn,
        name_hash("sys.arc"),
    )
    assert [(s.source, s.decided) for s in got] == [
        ("jp", "interface"), ("en", "interface"), ("jp", "interface"), ("jp", None), ("jp", None), ("jp", None),
        ("jp", None),
    ]  # fmt: skip
    assert profile_schema.validate("pictures.json", ps.document(got[:6])) == []


def test_the_interfaces_names_are_the_jp_menus_and_the_en_pieces() -> None:
    """The HD mode's interface (rulings LR-330, LR-336): its menus and gallery from the JP copy, its window pieces from
    the EN copy; no picture of the 46 the profile lists stays waiting."""
    drawn = bi.drawn_names()
    assert drawn[pi.JP_TITLE_BACKGROUND] == {"jp"} and drawn[pi.CG_LABEL] == {"jp"}
    assert all(drawn[p.name] == {"en"} for p in pi.PIECES.values())
    doc = json.loads((profile.PROFILE_DIR / "pictures.json").read_text(encoding="ascii"))
    recheck = [r for r in doc["rows"] if r[5] == "placement_recheck"]
    assert len(recheck) >= 1 and all(r[4] == "jp" and r[6] == "interface" for r in recheck)
