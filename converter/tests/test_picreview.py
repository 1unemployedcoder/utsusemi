# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The picture-review page (`utsusemi picture-review`, ADR-0088; `cli.picreview`, `cli.picviews`) over invented
pictures: each pair rendered where a shot puts it under the owner's camera, what is measured there, the series of one
illustration's variants, the owner's policy as a suggestion that writes nothing, the pictures no choice changes told
from the questions, a choice written into pictures.json after every action and taken up again by a new server, and the
loopback server's refusals (no token, another host, a picture it does not ask about)."""

from __future__ import annotations

import csv
import http.client
import json
import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from encoders import cbg1_encode
from utsusemi import cli
from utsusemi.bgi import decisions, hints, picture_choices, profile
from utsusemi.bgi import picture_sources as ps
from utsusemi.bgi.arc import build_archive
from utsusemi.bgi.profiles.subahibi import interface as pi
from utsusemi.cli import picreview, picreview_page, picviews
from utsusemi.common import name_hash
from utsusemi.ir.framing import Camera

ONE = 1 << 16
GROUP, ARCHIVE = "data02xxx.arc", "data02000.arc"
PIC_W, PIC_H = 64, 48  # an invented picture; at BIG it covers the 480 x 360 canvas
BIG = [None, None, 20 * ONE, 20 * ONE]
PLAIN = [None, None, ONE, ONE]


def flat(level: int = 120, w: int = PIC_W, h: int = PIC_H) -> np.ndarray:
    out = np.zeros((h, w, 4), np.uint8)
    out[..., :3], out[..., 3] = level, 255
    return out


def marked(box: tuple[int, int, int, int], level: int = 250, base: np.ndarray | None = None) -> np.ndarray:
    """A picture with the box (x, y, w, h) at another level."""
    out = (flat() if base is None else base).copy()
    x, y, w, h = box
    out[y : y + h, x : x + w, :3] = level
    return out


# ---- what a pair looks like on the PSP -------------------------------------------------------------------------------


def test_a_pair_is_measured_where_the_shot_and_the_camera_put_it() -> None:
    """One source pixel is 7.5 canvas pixels here (BIG), and the resampler blurs a mark's edge by less than half of
    one on each side. A mark in the picture's middle is seen by the default camera;
    one in its top rows lies above the window, so the pair looks the same on the PSP and says why; a camera moved up
    shows it; of two views the one that shows the difference stands for the pair."""
    xf = (None, None, 20 * ONE, 20 * ONE)
    middle, top = picviews.View(bg=xf), picviews.View(bg=xf, top=0)
    m = picviews.measure(flat(), marked((30, 20, 4, 4)), [middle])
    assert 30**2 <= m.changed <= 37.5**2 and m.peak > 120 and not m.same and not m.cut
    edge = marked((10, 0, 8, 3))  # canvas rows 0 to 22; the middle window starts at row 44
    m = picviews.measure(flat(), edge, [middle])
    assert m.same and m.cut and m.changed == 0
    m = picviews.measure(flat(), edge, [middle, top])
    assert not m.same and m.changed > 1000
    m = picviews.measure(flat(), flat(124), [middle])
    assert m.same and not m.cut  # four levels everywhere: nothing to see


def test_an_object_lies_at_its_placement_over_grey_and_a_flipbook_shows_its_pattern() -> None:
    place = (160, 320, ONE, 0, 0, 0)  # canvas (10, 20); 64 x 48 source pixels are 24 x 18 there
    got = picviews.on_canvas(flat(200), picviews.View(place=place))
    assert got.shape == (360, 480, 3) and tuple(got[25, 20]) == (200, 200, 200)
    assert tuple(got[100, 100]) == (picviews.GREY,) * 3
    strip = np.concatenate([flat(10), flat(240)], axis=1)
    view = picviews.View(place=place, patterns=2)
    assert [int(picviews.on_canvas(strip, view, k)[25, 20, 0]) for k in (0, 1)] == [10, 240]


def _measured(jp: np.ndarray, en: np.ndarray) -> picviews.Measured:
    return picviews.measure(jp, en, [picviews.View(bg=(None, None, 20 * ONE, 20 * ONE))])


def test_variants_of_one_illustration_make_a_series_and_others_do_not() -> None:
    """The same picture with the same spot changed (another level of it: a variant) is one series; the same spot on
    another picture, another spot on the same picture, another category, and a pair that looks the same on the PSP are
    series of their own."""
    spot, other = (30, 20, 6, 6), (5, 20, 6, 6)
    art = marked((0, 24, 64, 24), 40)
    pairs = {
        "a": ("event_cg", _measured(art, marked(spot, base=art))),
        "b": ("event_cg", _measured(art, marked(spot, 230, art))),
        "moved": ("event_cg", _measured(art, marked(other, base=art))),
        "elsewhere": ("event_cg", _measured(flat(), marked(spot))),
        "sprite": ("sprite", _measured(art, marked(spot, base=art))),
        "same": ("event_cg", _measured(art, art)),
    }
    got = picviews.series([(k, c, m) for k, (c, m) in pairs.items()])
    assert got == [["a", "b"], ["moved"], ["elsewhere"], ["sprite"], ["same"]]


def _item(review: str, k: str = "0", size: int = PIC_W) -> picreview.Item:
    e = picreview.Entry(ARCHIVE, 0, "src:p/a:" + "0" * 16, PIC_W, PIC_H)
    en = picreview.Entry(ARCHIVE, 0, "src:p/a:" + "1" * 16, size, PIC_H)
    label = ("0" * 16, k * 16)
    return picreview.Item("-".join(label), label, "event_cg", review, e, en, (picviews.View(),), 1, None)


def _nominal(nominal: str, peak: int = 200) -> picviews.Measured:
    return picviews.Measured(nominal, 100, peak, peak, b"", b"", (b"", b"", b""))


@pytest.mark.parametrize(
    ("review", "nominal", "peak", "want", "group"),
    [
        ("cg_text", "text", 200, ("en", "text"), "text"),
        ("unstable", "text", 200, ("en", "text"), "rest"),
        ("unstable", "mosaic", 200, ("en", "mosaic"), "mosaic"),
        ("en_mosaic", "unclassified", 200, ("jp", "en_mosaic"), "mosaic"),
        ("mosaic_en_signal", "mosaic", 200, ("jp", "en_mosaic"), "mosaic"),
        ("undecided", "unclassified", 200, ("jp", "other"), "undecided"),
        ("unstable", "unclassified", 200, ("jp", "other"), "rest"),
        ("cg_text", "text", 10, ("jp", "same"), "same"),
    ],
)
def test_the_suggestion_is_the_owners_policy(
    review: str, nominal: str, peak: int, want: tuple[str, str], group: str
) -> None:
    """The ratified policy: only the text differs, the EN picture; a mosaic the EN one lacks, the EN one; else the JP HD
    (and where the PSP shows no difference at all)."""
    items, measured = [_item(review)], [_nominal(nominal, peak)]
    assert picreview.suggestion(items, measured) == want
    assert picreview.group_of(items, measured) == group


def test_a_series_takes_its_strongest_evidence() -> None:
    """One variant measured as a mosaic speaks for the series (the same place of the same illustration), and a mosaic
    in the EN picture speaks against it whatever the others measured."""
    both = [_item("unstable", "1"), _item("unstable", "2")]
    assert picreview.suggestion(both, [_nominal("unclassified"), _nominal("mosaic")]) == ("en", "mosaic")
    mixed = [_item("unstable", "1"), _item("en_mosaic", "2")]
    assert picreview.suggestion(mixed, [_nominal("mosaic"), _nominal("unclassified")]) == ("jp", "en_mosaic")


def test_the_camera_gives_the_rows_shown() -> None:
    assert picreview.window(None) == (44, 272)
    assert picreview.window(Camera("fixed", 30)) == (30, 272)
    assert picreview.window(Camera("pan", 80, 10, 1000)) == (10, 342)
    assert picreview.window(Camera("fit", 0)) == (0, 360)


# ---- the command's inputs, over invented copies ----------------------------------------------------------------------

TEXT, TWIN, PLAIN_PIC, WIDE = "ev_text", "ev_twin", "ev_same", "ev_wide"
MENU, THUMB, BUTTON, UNUSED = "sg_m", "th", "op_a", "zz"
SHOWN = (TEXT, TWIN, PLAIN_PIC, WIDE)


def _pictures() -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Per name the JP and the EN picture."""
    spot = marked((30, 20, 6, 6))
    return {
        TEXT: (flat(), spot),
        TWIN: (flat(122), marked((30, 20, 6, 6), base=flat(122))),
        PLAIN_PIC: (flat(), flat(122)),
        WIDE: (flat(), flat(w=40)),  # the EN picture of another size
        MENU: (flat(), spot),
        THUMB: (flat(), spot),
        BUTTON: (flat(), spot),
        UNUSED: (flat(), spot),
    }


def _key(name: str) -> str:
    return f"src:{ARCHIVE}/{name}:" + "0" * 16


class Copies:
    """Two invented copies, their inventories, the IR folder and the profile the command reads."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.profile, self.ir = root / "profile", root / "ir"
        self.games = (root / "jp", root / "en")
        self.inventories = (root / "jp.csv", root / "en.csv")
        for p in (self.profile, self.ir / "units", *self.games):
            p.mkdir(parents=True)
        pics = _pictures()
        groups = dict.fromkeys(pics, GROUP) | {MENU: "sys.arc"}
        monkeypatch.setattr(pi, "SYSTEM_ARCHIVE", name_hash("sys.arc"))
        monkeypatch.setattr("utsusemi.bgi.interface.drawn_names", lambda: {name_hash(MENU): frozenset({"jp"})})
        for side, (game, inventory) in enumerate(zip(self.games, self.inventories, strict=True)):
            stored = []
            with inventory.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["archive", "index", "name", "group", "key", "width", "height"])
                for k, (name, pair) in enumerate(pics.items()):
                    img = pair[side]
                    bgr = img[..., [2, 1, 0]].tobytes()
                    stored.append((name, cbg1_encode(bgr, img.shape[1], img.shape[0], 24)))
                    w.writerow([ARCHIVE, k, name, groups[name], _key(name), img.shape[1], img.shape[0]])
            (game / ARCHIVE).write_bytes(build_archive(stored))
        sources = [
            ps.Source(groups[n], n, "event_cg", ps.Decision("text", "cg_text")) if n == TEXT
            else ps.Source(groups[n], n, "event_cg", ps.Decision("unclassified", "unstable"))
            for n in pics
        ]  # fmt: skip
        sources.append(ps.Source(GROUP, "settled", "event_cg", ps.Decision("mosaic", None)))  # no question of it
        profile.write(picture_choices.TABLE, ps.document(sources), self.profile)
        rows = [hints.Row(hints.key_hash(_key(n)), "jp", PIC_W, PIC_H, (), ()) for n in SHOWN]
        profile.write(hints.TABLE, hints.document(rows), self.profile)
        shot = "0123456789abcdef-10"
        decisions.write({shot: Camera("fixed", 44)}, self.profile)
        seen = [json.dumps([_key(n), None, BIG, PLAIN]) for n in SHOWN]
        doc = {"format": "utsusemi-shot-pictures/1", "shots": {shot: seen}}
        (self.ir / picreview.SHOT_PICTURES).write_text(json.dumps(doc), encoding="utf-8")
        (self.ir / "units" / "u.json").write_text(json.dumps({"a": f"choice:en:{_key(BUTTON)}"}), encoding="utf-8")

    def items(self) -> list[picreview.Item]:
        return picreview.read_items(self.profile, self.ir, self.inventories, {(name_hash(GROUP), name_hash(THUMB))})

    def review(self) -> picreview.Review:
        items = self.items()
        measured = {
            i.id: picviews.run(
                picviews.Job((self.games[0], ARCHIVE, i.jp.index), (self.games[1], ARCHIVE, i.en.index), i.views)
            )
            for i in items
            if i.aside is None
        }
        return picreview.Review(items, measured, self.games, self.profile)


def _id(name: str, group: str = GROUP) -> str:
    return f"{name_hash(group)}-{name_hash(name)}"


@pytest.fixture
def copies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Copies:
    return Copies(tmp_path, monkeypatch)


def test_only_the_pictures_a_choice_changes_are_asked_about(copies: Copies) -> None:
    """The scenes' pictures (hints.json holds them) are the questions, but one whose EN picture would not fit its place;
    a menu's, a gallery's thumbnail, a choice's button and one shown nowhere are told apart by why; a class's own source
    is no question."""
    got = {i.id: i.aside for i in copies.items()}
    assert got == {
        _id(TEXT): None, _id(TWIN): None, _id(PLAIN_PIC): None, _id(WIDE): "misfit", _id(MENU, "sys.arc"): "menu",
        _id(THUMB): "menu", _id(BUTTON): "choice", _id(UNUSED): "unused",
    }  # fmt: skip


@pytest.fixture
def server(copies: Copies) -> Iterator[tuple[picreview.Review, int, Copies]]:
    review = copies.review()
    srv = picreview.serve(review)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield review, srv.server_address[1], copies
    finally:
        srv.shutdown()
        srv.server_close()


def ask(port: int, method: str, path: str, body: object = None, **headers: str) -> tuple[int, bytes]:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        c.request(method, path, None if body is None else json.dumps(body), headers)
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


def test_the_page_lists_shows_and_saves_every_action(server: tuple[picreview.Review, int, Copies]) -> None:
    review, port, copies = server
    code, page = ask(port, "GET", "/")
    token = re.search(rb'const TOKEN = "([0-9a-f]+)"', page)
    assert code == 200 and token is not None and b"__" not in page
    doc = json.loads(ask(port, "GET", "/api/list")[1])
    assert [(s["group"], s["suggestion"], [m["id"] for m in s["members"]]) for s in doc["series"]] == [
        ("text", "en", [_id(TEXT), _id(TWIN)]), ("same", "jp", [_id(PLAIN_PIC)]),
    ]  # fmt: skip
    assert doc["progress"] == {"done": 0, "total": 3, "jp": 0, "en": 0}
    assert {x["why"]: len(x["pictures"]) for x in doc["aside"] if x["pictures"]} == {
        "misfit": 1,
        "menu": 2,
        "choice": 1,
        "unused": 1,
    }
    assert picture_choices.read(copies.profile) == {}  # a suggestion is shown, never written
    for k in review.items:
        paths = [f"/whole/{k}/{c}.png" for c in ("jp", "en")]
        paths += [f"/view/{k}/{c}.png" for c in ("jp", "en", "diff")] if k in review.to_decide else []
        for p in paths:
            code, png = ask(port, "GET", p)
            assert code == 200 and png.startswith(b"\x89PNG"), p
    ours = {"X-Token": token.group(1).decode()}
    body = {"choices": {_id(TEXT): "en", _id(TWIN): "en"}}
    code, reply = ask(port, "POST", "/api/decide", body, **ours)
    assert code == 200 and json.loads(reply) == {"written": 2, "progress": {"done": 2, "total": 3, "jp": 0, "en": 2}}
    want = {(name_hash(GROUP), name_hash(n)): "en" for n in (TEXT, TWIN)}
    assert picture_choices.read(copies.profile) == want  # on the disk at once
    again = copies.review()  # a review started later goes on where this one was
    assert again.chosen == {_id(TEXT): "en", _id(TWIN): "en"} and again.progress()["done"] == 2
    code, reply = ask(port, "POST", "/api/decide", {"choices": {_id(TEXT): None, _id(PLAIN_PIC): "jp"}}, **ours)
    assert json.loads(reply)["progress"] == {"done": 2, "total": 3, "jp": 1, "en": 1}


def test_what_is_not_this_page_or_not_a_question_is_refused(server: tuple[picreview.Review, int, Copies]) -> None:
    review, port, copies = server
    before = (copies.profile / picture_choices.TABLE).read_bytes()
    good = {"choices": {_id(TEXT): "en"}}
    ours = {"X-Token": review.token}
    for headers in ({}, {"X-Token": "0" * 32}, {**ours, "Origin": "http://evil.example"}, {**ours, "Host": "evil"}):
        assert ask(port, "POST", "/api/decide", good, **headers)[0] == 403, headers
    assert ask(port, "GET", "/api/list", **{"Host": "evil.example"})[0] == 403
    assert ask(port, "GET", f"/whole/{_id(TEXT)}/jp.png", **{"Origin": "http://evil.example"})[0] == 403
    refused: tuple[object, ...] = (
        {"choices": {_id(TEXT): "en", _id(UNUSED): "en"}},  # one of them is no question: refused whole
        {"choices": {_id(WIDE): "en"}},  # an EN picture that would not fit its place
        {"choices": {_id(TEXT): "kohd"}},
        {"choices": {}},
        ["choices"],
        None,
    )
    for bad in refused:
        assert ask(port, "POST", "/api/decide", bad, **ours)[0] == 400, bad
    assert ask(port, "POST", "/api/other", good, **ours)[0] == 403
    for path in ("/view/../x/jp.png", f"/view/{_id(UNUSED)}/jp.png", f"/whole/{_id(TEXT)}/diff.png", "/nothing"):
        assert ask(port, "GET", path)[0] == 404, path
    assert (copies.profile / picture_choices.TABLE).read_bytes() == before and review.written == 0


def test_the_command_prints_one_document_when_stopped(
    copies: Copies, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`picture-review --json` end to end, its pictures measured in worker processes, the server stopped at once."""
    import schema
    from utsusemi.cli import loopback

    monkeypatch.setattr(loopback, "run", lambda server, _command: server.server_close())
    monkeypatch.setattr(picreview, "thumbnails", lambda _game, _root: frozenset())  # test_gallery's, over a list file
    argv = ["picture-review", "--ir", str(copies.ir), "--jp", str(copies.games[0]), "--en", str(copies.games[1])]
    argv += ["--jp-inventory", str(copies.inventories[0]), "--en-inventory", str(copies.inventories[1])]
    assert cli.run([*argv, "--profile", str(copies.profile), "--json"]) == 0
    out = capfd.readouterr()
    doc = json.loads(out.out)
    assert schema.validate(doc, "picture-review") == []
    r = doc["result"]
    assert (r["pictures"], r["to_decide"], r["series"], r["left"], r["written"]) == (8, 3, 2, 3, 0)
    assert "picture-review: 3 of 3 pictures ready" in out.err
    assert cli.run([*argv, "--host", "0.0.0.0", "--json"]) == 2  # loopback only: no host argument
    assert cli.run([*argv[:1], "--ir", str(copies.profile), *argv[3:], "--json"]) == 3  # no shots there


# ---- the page's text -------------------------------------------------------------------------------------------------


def test_the_pages_text_holds_every_word_the_server_and_the_script_use() -> None:
    """Every group, reason, category and suggestion the server sends has its Russian words, every key the script reads
    exists, and no word of the text is one of the project's own terms."""
    from utsusemi.bgi.profile_schema import PICTURE_CATEGORIES, PICTURE_REVIEW

    s: dict[str, Any] = dict(picreview_page.strings())
    assert set(s["group"]) == set(s["about"]) == set(picreview.GROUPS)
    assert set(s["aside_group"]) == set(picreview.ASIDE)
    assert set(s["why"]) == set(PICTURE_REVIEW) - {"placement_recheck"}
    assert set(s["because"]) == {"text", "mosaic", "en_mosaic", "other", "same"}
    used = set(re.findall(r"\bS\.(\w+)", picreview_page.PAGE))
    assert used <= set(s), used - set(s)
    assert {"jp", "en"} <= set(s) and set(s) - used <= {"jp", "en"}, set(s) - used
    assert set(s["category"]) <= set(PICTURE_CATEGORIES)
    words = [v for v in s.values() if isinstance(v, str)]
    words += [w for v in s.values() if isinstance(v, dict) for w in v.values()]
    text = "\n".join(words).lower()
    for term in ("classifier", "классификатор", "порог", "placement", "hints", "cg_", "профил", "шот"):
        assert term not in text, term
