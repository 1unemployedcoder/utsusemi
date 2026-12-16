# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The frame-review page (decision D5 of wave 4, ruling W4-R5, `utsusemi frame-review`): a server on 127.0.0.1 at a
free port over a synthetic shots file and synthetic pictures - the page, its listing (the review groups that need a
decision first, the group counts), a key frame composed at canvas scale, a group's decision written for its every
shot, a shot decided alone kept when its group is decided again, the decisions written into framing.json (validated,
atomic), a POST without the page's token or from another host refused, a decision the schema refuses leaving the
table as it was - and the compositor (`ir.compose`); a host argument is refused."""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

from utsusemi import cli
from utsusemi.bgi import decisions
from utsusemi.cli import review
from utsusemi.ir import compose
from utsusemi.ir.framing import Camera
from utsusemi.ir.placement import Place

ONE = 1 << 16
PIC = "src:p/a:" + "0" * 16
NEEDS, REST = "0123456789abcdef-10", "0123456789abcdef-20"
TWIN, LATER = "0123456789abcdef-10.1", "0123456789abcdef-30"  # TWIN shows what NEEDS shows; LATER fits


def picture(key: str) -> np.ndarray | None:
    """A 64 x 64 opaque red picture for PIC, nothing else."""
    if key != PIC:
        return None
    img = np.zeros((64, 64, 4), dtype=np.uint8)
    img[..., 0], img[..., 3] = 255, 255
    return img


def shots_file(tmp_path: Path) -> Path:
    def shot(name: str, reasons: list[str]) -> dict[str, object]:
        return {
            "name": name, "unit": "0123456789abcdef", "batch": True, "group": None,
            "hint": {"mode": "fixed", "y": 44, "y2": None,
            "time": None}, "decision": None, "band": 196, "pictures": True, "reasons": reasons, "faces": [], "text": [],
            "key_frame": {"bg": None, "bg_xform": [None, None, ONE, ONE], "scene_xform": [None, None, ONE, ONE],
                          "objects": [{"obj": 0, "picture": f"flipbook:2,100:{PIC}", "place": [0, 0, ONE, 0, 0, 0],
                                       "opacity": 256, "key": 16}]},
        }  # fmt: skip

    groups = [
        {"id": "00000000000000aa", "category": "no_face", "rank": 1, "members": [NEEDS, TWIN]},
        {"id": "00000000000000bb", "category": "fitting", "rank": 0, "members": [LATER, REST]},
    ]
    shots = [shot(REST, []), shot(NEEDS, ["no_face"]), shot(TWIN, ["no_face"]), shot(LATER, [])]
    p = tmp_path / "shots.json"
    p.write_text(
        json.dumps({"format": "utsusemi-shots/2", "facts": {}, "groups": groups, "shots": shots}), encoding="utf-8"
    )
    return p


@pytest.fixture
def server(tmp_path: Path) -> Iterator[tuple[str, review.Review, Path]]:
    root = tmp_path / "profile"
    root.mkdir()
    rv = review.Review(*review.read_shots(shots_file(tmp_path)), picture, root)
    srv = review.serve(rv)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}", rv, root
    finally:
        srv.shutdown()
        srv.server_close()


def get(url: str, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {})) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def post(url: str, body: object, headers: dict[str, str]) -> tuple[int, dict[str, object]]:
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_the_page_lists_the_shots_shows_a_key_frame_and_writes_a_decision(
    server: tuple[str, review.Review, Path],
) -> None:
    url, rv, root = server
    code, page = get(url + "/")
    assert code == 200 and "Кадрирование".encode() in page
    token = re.search(rb'const TOKEN = "([0-9a-f]+)"', page)
    assert token is not None
    code, listing = get(url + "/api/shots")
    doc = json.loads(listing)
    assert code == 200 and [g["shot"] for g in doc["groups"]] == [NEEDS, LATER]  # the group that needs one first
    assert doc["progress"] == {"done": 0, "total": 4, "groups_done": 0, "groups": 2, "open": 1}
    code, png = get(url + f"/frame/{TWIN}.png")
    assert code == 200 and png.startswith(b"\x89PNG")
    hdr = {"X-Token": token.group(1).decode()}
    code, reply = post(
        url + "/api/decide", {"decisions": [{"group": "00000000000000aa", "mode": "fixed", "y": 30}]}, hdr
    )
    assert code == 200 and reply["written"] == 2  # deciding the group decides its every shot
    assert decisions.read(root) == {NEEDS: Camera("fixed", 30), TWIN: Camera("fixed", 30)}
    assert reply["progress"] == {"done": 2, "total": 4, "groups_done": 1, "groups": 2, "open": 0}
    rows = [[NEEDS, "fixed", 30, None, None, False], [TWIN, "fixed", 30, None, None, False]]
    assert json.loads((root / "framing.json").read_text(encoding="ascii"))["rows"] == rows
    code, reply = post(url + "/api/decide", {"decisions": [{"group": "00000000000000bb", "mode": "fit", "y": 3}]}, hdr)
    assert code == 400  # a fit's top is 0: the schema refuses it, the table stays
    assert json.loads((root / "framing.json").read_text(encoding="ascii"))["rows"] == rows
    assert rv.written == 2
    for off in ({"mode": "fixed", "y": 200}, {"mode": "pan", "y": 0, "y2": 300, "time": 1000}):
        code, reply = post(url + "/api/decide", {"decisions": [{"group": "00000000000000bb", **off}]}, hdr)
        assert code == 400, f"minor 3: a window off the canvas is refused (offsets 0..88), got {code} {reply}"
    assert json.loads((root / "framing.json").read_text(encoding="ascii"))["rows"] == rows
    assert b"CANVAS_H = 360, SCREEN_H = 272" in page and b"__" not in page  # the spec's sizes, every placeholder filled


def test_a_shot_decided_alone_keeps_its_camera_when_its_group_is_decided_again(
    server: tuple[str, review.Review, Path],
) -> None:
    """Overridable per shot (ruling W4-R5 item 5): a shot's own decision is marked in framing.json and a later
    decision of its group leaves it; the listing shows the group's decision only where its other shots share it."""
    url, rv, root = server
    hdr = {"X-Token": rv.token}
    group = {"group": "00000000000000aa", "mode": "fixed", "y": 30}
    assert post(url + "/api/decide", {"decisions": [group]}, hdr)[0] == 200
    pan = {"shot": TWIN, "mode": "pan", "y": 0, "y2": 80, "time": 2000}
    assert post(url + "/api/decide", {"decisions": [pan]}, hdr)[1]["written"] == 1
    code, reply = post(url + "/api/decide", {"decisions": [{**group, "y": 50}]}, hdr)
    assert code == 200 and reply["written"] == 1  # only NEEDS: TWIN was decided alone
    assert decisions.read_full(root) == (
        {NEEDS: Camera("fixed", 50), TWIN: Camera("pan", 0, 80, 2000)},
        frozenset({TWIN}),
    )
    listed = json.loads(get(url + "/api/shots")[1])["groups"][0]
    assert listed["decision"] == {"mode": "fixed", "y": 50, "y2": None, "time": None}
    assert [m["alone"] for m in listed["members"]] == [False, True]
    assert post(url + "/api/decide", {"decisions": [{**group, "group": "ff"}]}, hdr)[0] == 400  # no such group


def test_a_post_without_the_token_or_from_another_host_is_refused(server: tuple[str, review.Review, Path]) -> None:
    url, _, root = server
    one = {"decisions": [{"group": "00000000000000aa", "mode": "fixed", "y": 30}]}
    assert post(url + "/api/decide", one, {})[0] == 403
    _, page = get(url + "/")
    token = re.search(rb'const TOKEN = "([0-9a-f]+)"', page)
    assert token is not None
    elsewhere = {"X-Token": token.group(1).decode(), "Origin": "http://evil.example"}
    assert post(url + "/api/decide", one, elsewhere)[0] == 403
    assert get(url + "/api/shots", {"Host": "evil.example"})[0] == 403
    assert not (root / "framing.json").exists()


def test_the_command_takes_no_host() -> None:
    assert cli.run(["frame-review", "--host", "0.0.0.0", "--ir", ".", "--jp", ".", "--en", ".", "--jp-inventory", "x",
                    "--en-inventory", "y", "--json"]) == 2  # fmt: skip


def test_the_compositor_draws_the_background_then_objects_by_key_with_opacity() -> None:
    """A red background picture fills the canvas (its centre at the canvas centre, scale one: 1280 x 960 source px is
    the canvas); a half-transparent white object at the top-left blends over it; outside the object the red stays."""
    bg = np.zeros((960, 1280, 4), dtype=np.uint8)
    bg[..., 0], bg[..., 3] = 255, 255
    obj = np.full((80, 80, 4), 255, dtype=np.uint8)  # 30 x 30 canvas px at scale one
    pics = {"bg": bg, "obj": obj}
    layers = [
        compose.Layer("obj", Place(0, 0, ONE, 0, 0, 0), (None, None, ONE, ONE), 128, 16),
        compose.Layer("bg", None, (None, None, ONE, ONE)),
    ]
    out = compose.compose(layers, (None, None, ONE, ONE), pics.get)
    assert out.shape == (360, 480, 4)
    assert tuple(out[200, 300]) == (255, 0, 0, 255)
    assert tuple(out[10, 10]) == (255, 128, 128, 255)


def test_the_library_loads_only_the_still_pictures_the_hints_table_names(tmp_path: Path) -> None:
    """A key the hints table does not hold (a frame sequence's, a mask's) is not decoded: the frame omits it."""
    header = "archive,index,name,group,key\n"
    jp, en = tmp_path / "jp.csv", tmp_path / "en.csv"
    jp.write_text(header + f"a.arc,0,a,g,{PIC}\n", encoding="utf-8")
    en.write_text(header, encoding="utf-8")
    lib = review.Library((tmp_path, tmp_path), (jp, en), {})
    assert lib(PIC) is None and lib("src:p/zz:" + "1" * 16) is None


def test_a_shots_file_whose_groups_do_not_cover_its_shots_is_refused(tmp_path: Path) -> None:
    """The page decides groups: a shot no group holds could never be decided (seeded: one member dropped)."""
    p = shots_file(tmp_path)
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["groups"][0]["members"] = [NEEDS]
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(review.ReviewError, match="do not cover exactly"):
        review.read_shots(p)
