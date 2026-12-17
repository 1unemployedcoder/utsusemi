# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""`frame-review`: the framing review page (decision D5 of wave 4, ruling W4-R5), served on 127.0.0.1 only (there is no
host argument). It reads the shots of `utsusemi lower --traces` (`shots.json`, outside the repository: the shots the
build places a camera for, in review groups), composes each group's key frame at canvas scale (`ir.compose`) from the
copies' pictures (the picture the port shows: the profile's hints.json names the copy) and writes the owner's decisions
into the profile's framing.json (`bgi.decisions`: validated, atomic). A group's decision is written for every shot of
the group but those the owner decided alone; a shot's decision is its own from then on (ruling W4-R5 item 5). The
movies' tab lists the JP copy's movies with their frames and writes the owner's aspect per movie into the same table
(`cli.review_movies`; ADR-0035, ruling LR-144). Pictures exist only in memory and in the responses. A POST must carry
the page's token (made when the server starts) and name this server as its host, so no other page can write the
table. The command prints one document when the server stops (Ctrl-C): where it served and what was decided."""

from __future__ import annotations

import argparse
import csv
import json
import re
import secrets
import sys
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import common
from ..common import JsonObject, JsonValue, jsonout
from ..gen import ops as gen_ops
from ..gen.vram import SCREEN
from .report import Report, UsageError, add_json, path_text

if TYPE_CHECKING:
    from ..ir.compose import Layer, Rgba
    from ..ir.framing import Camera
    from ..ir.plan import Aspect
    from .report import Sub
    from .review_movies import MovieView

HOST = "127.0.0.1"
SHOTS_FORMAT = "utsusemi-shots/2"
_SOURCE_KEY = re.compile(r"src:[a-z0-9_.\-]{1,40}/(?:[A-Za-z0-9_\-]{1,40}|x-[0-9a-f]{16}):[0-9a-f]{16}")
CACHE = 64  # decoded pictures kept in memory


Y_MAX = gen_ops.CANVAS["height"] - SCREEN[1]  # the window's lowest top on the canvas (canvas px; render.md section 1)


class ReviewError(common.ConverterError):
    """A shots file that is not one, or a decision the page sent that the table refuses."""


@dataclass(frozen=True)
class ShotView:
    """One shot as the page lists it (a row of shots.json: each takes a camera, a batch's or a session start's)."""

    name: str
    hint: JsonObject
    band: int
    reasons: tuple[str, ...]
    text: int
    key_frame: JsonObject | None


@dataclass(frozen=True)
class GroupView:
    """A review group (`ir.framing.Group`): its id, category, rank and shots; its first shot stands for it (they
    share their key frame, hint and band)."""

    id: str
    category: str
    rank: int
    members: tuple[str, ...]

    @property
    def needs(self) -> bool:
        return self.category != "fitting"


def read_shots(path: Path) -> tuple[list[ShotView], list[GroupView]]:
    """The shots and the review's groups in the page's order."""
    doc = jsonout.obj(json.loads(path.read_text(encoding="utf-8")))
    if doc.get("format") != SHOTS_FORMAT:
        raise ReviewError(f"{path} is not a shots file of `utsusemi lower --traces`")
    out = []
    for r in jsonout.items(doc["shots"]):
        s = jsonout.obj(r)
        kf = s.get("key_frame")
        out.append(
            ShotView(
                str(s["name"]),
                jsonout.obj(s["hint"]),
                jsonout.integer(s["band"]),
                tuple(str(x) for x in jsonout.items(s["reasons"])),
                len(jsonout.items(s["text"])),
                jsonout.obj(kf) if isinstance(kf, dict) else None,
            )
        )
    groups = [
        GroupView(
            str(d["id"]),
            str(d["category"]),
            jsonout.integer(d["rank"]),
            tuple(str(m) for m in jsonout.items(d["members"])),
        )
        for d in (jsonout.obj(x) for x in jsonout.items(doc["groups"]))
    ]
    names = {v.name for v in out}
    if sorted(m for g in groups for m in g.members) != sorted(names) or any(not g.members for g in groups):
        raise ReviewError(f"{path}: its groups do not cover exactly its shots")
    return out, groups


def layers(kf: JsonObject | None) -> tuple[list[Layer], tuple[int | None, int | None, int, int]]:
    """A key frame's layers (a derived picture drawn as its first source picture) and the scene transform."""
    from ..ir.compose import Layer
    from ..ir.placement import Place

    if kf is None:
        return [], (None, None, 1 << 16, 1 << 16)

    def xform(v: JsonValue) -> tuple[int | None, int | None, int, int]:
        a = jsonout.items(v)
        return (
            None if a[0] is None else jsonout.integer(a[0]),
            None if a[1] is None else jsonout.integer(a[1]),
            jsonout.integer(a[2]),
            jsonout.integer(a[3]),
        )

    def source(p: str) -> str | None:
        m = _SOURCE_KEY.search(p)
        return m.group(0) if m else None

    out = []
    bg = kf.get("bg")
    if isinstance(bg, str) and (k := source(bg)) is not None:
        out.append(Layer(k, None, xform(kf["bg_xform"])))
    for o in jsonout.items(kf["objects"]):
        d = jsonout.obj(o)
        k = source(str(d["picture"]))
        if k is not None:
            place = Place(*(jsonout.integer(v) for v in jsonout.items(d["place"])))
            out.append(
                Layer(
                    k, place, (None, None, 1 << 16, 1 << 16), jsonout.integer(d["opacity"]), jsonout.integer(d["key"])
                )
            )
    return out, xform(kf["scene_xform"])


class Library:
    """Decoded pictures by source key, the copy the profile's hints table names (a small cache, not a record): only
    the still pictures the timeline shows, the hints table's rows (`sources`: key hash -> copy)."""

    def __init__(self, copies: tuple[Path, Path], inventories: tuple[Path, Path], sources: Mapping[str, str]) -> None:
        self.copies = copies
        self.jp: dict[str, tuple[str, int, str, str]] = {}
        self.en: dict[tuple[str, str], tuple[str, int]] = {}
        for which, path in zip(("jp", "en"), inventories, strict=True):
            with path.open(encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    if not row.get("key"):
                        continue
                    if which == "jp":
                        self.jp[row["key"]] = (row["archive"], int(row["index"]), row["group"], row["name"].lower())
                    else:
                        self.en[(row["group"], row["name"].lower())] = (row["archive"], int(row["index"]))
        self.sources = sources
        self.cache: OrderedDict[str, Rgba | None] = OrderedDict()
        self.lock = threading.Lock()

    def __call__(self, key: str) -> Rgba | None:
        with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
        img = self._decode(key)
        with self.lock:
            self.cache[key] = img
            while len(self.cache) > CACHE:
                self.cache.popitem(last=False)
        return img

    def _decode(self, key: str) -> Rgba | None:
        from ..bgi import hints, picture
        from ..bgi.arc import Archive
        from ..bgi.layers import unwrap

        jp = self.jp.get(key)
        source = self.sources.get(hints.key_hash(key))
        if jp is None or source is None:  # not a still picture the timeline shows (a frame sequence, a mask)
            return None
        where: tuple[str, int] | None = (jp[0], jp[1])
        copy = self.copies[0]
        if source == "en":
            where, copy = self.en.get((jp[2], jp[3])), self.copies[1]
        if where is None:
            return None
        with Archive(copy / where[0]) as a:
            data, _, _ = unwrap(a.read(a.entries[where[1]]))
        return picture.decode(data).rgba


def _camera(c: Camera | None) -> JsonValue:
    return None if c is None else {"mode": c.mode, "y": c.y, "y2": c.y2, "time": c.time}


class Review:
    """The server's state (not a record): the shots, the groups, the loader, the profile folder, the decisions (and
    the shots decided alone), the movies with their frames' source and the aspect chosen per movie, the token."""

    def __init__(
        self,
        shots: list[ShotView],
        groups: list[GroupView],
        load: Callable[[str], Rgba | None],
        root: Path,
        movies: tuple[list[MovieView], Callable[[MovieView, int], bytes]] | None = None,
    ) -> None:
        from ..bgi import decisions

        self.movies, self.grab = movies or ([], lambda _m, _t: b"")
        self.by_movie = {m.id: m for m in self.movies}
        self.aspects: dict[str, Aspect] = decisions.read_movies(root)
        self.shots = shots
        self.by_name = {s.name: s for s in shots}
        self.groups = groups
        self.by_group = {g.id: g for g in groups}
        self.load = load
        self.root = root
        decided, alone = decisions.read_full(root) or ({}, frozenset())
        self.decided: dict[str, Camera] = dict(decided)
        self.alone: set[str] = set(alone)
        self.written = 0
        self.token = secrets.token_hex(16)
        self.lock = threading.Lock()

    def _done(self, g: GroupView) -> bool:
        return all(m in self.decided for m in g.members)

    def progress(self) -> JsonObject:
        return {
            "done": sum(1 for s in self.shots if s.name in self.decided),
            "total": len(self.shots),
            "groups_done": sum(1 for g in self.groups if self._done(g)),
            "groups": len(self.groups),
            "open": sum(1 for g in self.groups if g.needs and not self._done(g)),
        }

    def listing(self) -> JsonObject:
        rows: list[JsonValue] = []
        for g in self.groups:
            first = self.by_name[g.members[0]]
            common = {self.decided.get(m) for m in g.members if m not in self.alone}
            rows.append(
                {
                    "id": g.id,
                    "category": g.category,
                    "needs": g.needs,
                    "shot": first.name,
                    "hint": first.hint,
                    "decision": _camera(common.pop()) if len(common) == 1 else None,
                    "band": first.band,
                    "reasons": list[JsonValue](first.reasons),
                    "text": first.text,
                    "members": [
                        {"name": m, "decision": _camera(self.decided.get(m)), "alone": m in self.alone}
                        for m in g.members
                    ],
                }
            )
        return {"groups": rows, "progress": self.progress()}

    def frame(self, name: str) -> bytes | None:
        from ..bgi.picture import png_bytes
        from ..ir.compose import compose

        s = self.by_name.get(name)
        if s is None:
            return None
        ls, scene = layers(s.key_frame)
        return png_bytes(compose(ls, scene, self.load))

    def decide(self, body: Any) -> int:
        """The decisions a POST sends - each for a group (`group`: every shot of it but those decided alone) or for
        one shot (`shot`: decided alone from then on) -, merged into the table and written (validated, atomic);
        refused whole."""
        from ..bgi import decisions
        from ..ir.framing import Camera

        items = body.get("decisions") if isinstance(body, dict) else None
        if not isinstance(items, list) or not items:
            raise ReviewError("no decisions")
        with self.lock:
            new: dict[str, Camera] = {}
            alone = set(self.alone)
            for d in items:
                if not isinstance(d, dict):
                    raise ReviewError("a decision that is not an object")
                y, y2, t = d.get("y"), d.get("y2"), d.get("time")
                if type(y) is not int or not all(v is None or type(v) is int for v in (y2, t)):
                    raise ReviewError("a decision's offsets are not whole numbers")
                if not all(v is None or 0 <= v <= Y_MAX for v in (y, y2)):  # the build would fail it (`ir.framing`)
                    raise ReviewError(f"a decision's window leaves the canvas (offsets 0..{Y_MAX})")
                cam = Camera(str(d.get("mode")), y, y2, t)
                if d.get("group") in self.by_group:
                    new.update((m, cam) for m in self.by_group[str(d["group"])].members if m not in alone)
                elif d.get("shot") in self.by_name:
                    new[str(d["shot"])] = cam
                    alone.add(str(d["shot"]))
                else:
                    raise ReviewError("a decision for a group or shot this review does not list")
            merged = {**self.decided, **new}
            try:
                decisions.write(merged, self.root, alone, self.aspects)
            except decisions.DecisionsError as e:
                raise ReviewError(str(e)) from None
            self.decided, self.alone = merged, alone
            self.written += len(new)
        return len(new)

    def decide_movie(self, body: Any) -> int:
        """A movie's aspect a POST sends (`review_movies.decision`), merged into the table and written (validated,
        atomic, the cameras kept); refused whole."""
        from ..bgi import decisions
        from .review_movies import MovieReviewError, decision

        try:
            movie, aspect = decision(body, self.by_movie)
        except MovieReviewError as e:
            raise ReviewError(str(e)) from None
        with self.lock:
            merged = {**self.aspects, movie: aspect}
            try:
                decisions.write(self.decided, self.root, self.alone, merged)
            except decisions.DecisionsError as e:
                raise ReviewError(str(e)) from None
            self.aspects = merged
            self.written += 1
        return 1

    def movie_get(self, path: str) -> tuple[int, bytes, str] | None:
        """The movies' GETs (None: not one of theirs): the listing (`/api/movies`) and a frame at a moment
        (`/movie/<id>/<ms>.png`); a status, a body and its type."""
        from .review_movies import listing

        if path == "/api/movies":
            return 200, common.json_dumps(listing(self.movies, self.aspects)).encode("ascii"), "application/json"
        m = re.fullmatch(r"/movie/([0-9a-f]{16})/([0-9]{1,8})\.png", path)
        if m is None:
            return None
        view = self.by_movie.get(m.group(1))
        if view is None:
            return 404, b'{"error": "no such movie"}', "application/json"
        try:
            return 200, self.grab(view, int(m.group(2))), "image/png"
        except (common.ConverterError, OSError):  # no details (they name files)
            return 500, b'{"error": "the movie\'s frame could not be decoded"}', "application/json"


def handler(review: Review, port: Callable[[], int]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # no request log: paths name shots only, but the console stays quiet

        def _send(self, code: int, body: bytes, kind: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, doc: JsonObject) -> None:
            self._send(code, common.json_dumps(doc).encode("ascii"), "application/json")

        def _ours(self) -> bool:
            here = f"{HOST}:{port()}"
            origin = self.headers.get("Origin")
            return self.headers.get("Host") == here and origin in (None, f"http://{here}")

        def do_GET(self) -> None:
            if not self._ours():
                return self._json(403, {"error": "not this server's host"})
            if self.path == "/":
                from .review_page import render

                return self._send(200, render(review.token), "text/html; charset=utf-8")
            if self.path == "/api/shots":
                return self._json(200, review.listing())
            if (movies := review.movie_get(self.path)) is not None:
                return self._send(*movies)
            m = re.fullmatch(r"/frame/([0-9a-f]{16}-[0-9a-z.\-]{1,24})\.png", self.path)
            try:
                png = review.frame(m.group(1)) if m else None
            except (common.ConverterError, OSError):  # a picture that does not decode: no details (they name files)
                return self._json(500, {"error": "the key frame could not be composed"})
            if png is None:
                return self._json(404, {"error": "no such shot"})
            return self._send(200, png, "image/png")

        def do_POST(self) -> None:
            ours = self._ours() and self.headers.get("X-Token") == review.token
            if self.path not in ("/api/decide", "/api/movie") or not ours:
                return self._json(403, {"error": "refused: not this page"})
            n = int(self.headers.get("Content-Length") or 0)
            decide = review.decide if self.path == "/api/decide" else review.decide_movie
            try:
                written = decide(json.loads(self.rfile.read(min(n, 1 << 22)) or b"null"))
            except (ReviewError, ValueError) as e:
                return self._json(400, {"error": str(e)})
            return self._json(200, {"written": written, "progress": review.progress()})

    return Handler


def serve(review: Review, port: int = 0) -> ThreadingHTTPServer:
    """The server bound to 127.0.0.1 (port 0: a free one), not yet serving."""
    box: list[ThreadingHTTPServer] = []
    server = ThreadingHTTPServer((HOST, port), handler(review, lambda: box[0].server_address[1]))
    box.append(server)
    return server


def cmd_frame_review(a: argparse.Namespace) -> Report:
    from ..bgi import decisions, hints, profile, profile_schema
    from . import review_movies

    owned = profile_schema.owned(profile_schema.FRAME_REVIEW, (decisions.TABLE,))
    if owned:  # the profile's declared writers (ruling LR-366): the page writes the tables declared its own
        raise ReviewError(f"the profile's declared writers: {owned}")

    ir_dir = common.existing(a.ir, "the IR folder of `utsusemi lower --traces`", folder=True)
    shots, groups = read_shots(common.existing(ir_dir / "shots.json", "shots.json of `utsusemi lower --traces`"))
    root = Path(a.profile).expanduser().resolve() if a.profile else profile.PROFILE_DIR
    table = hints.read_table(root)
    if table is None:
        raise UsageError("frame-review: the profile has no hints.json (run `utsusemi align --shown`)")
    inventories = (
        common.existing(a.jp_inventory, "JP inventory entries"),
        common.existing(a.en_inventory, "EN inventory entries"),
    )
    copies = (common.existing(a.jp, "JP copy", folder=True), common.existing(a.en, "EN copy", folder=True))
    sources = _sources(root)
    movies = review_movies.read(copies[0], inventories[0])
    review = Review(shots, groups, Library(copies, inventories, sources), root, (movies, review_movies.grab))
    server = serve(review, a.port)
    url = f"http://{HOST}:{server.server_address[1]}/"
    print(f"frame-review: serving {url} (Ctrl-C stops)", flush=True, file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    p = review.progress()
    result: JsonObject = {"url": url, "shots": p["total"], "groups": p["groups"],
                          "needs_decision": sum(1 for g in groups if g.needs), "approved": p["done"],
                          "groups_approved": p["groups_done"], "written": review.written,
                          "movies": len(movies), "movies_decided": sum(1 for m in movies if m.id in review.aspects),
                          "profile": path_text(root)}  # fmt: skip
    return Report(
        True, result, (f"frame-review: {review.written} decisions written, {p['done']} of {p['total']} approved",)
    )


def _sources(root: Path, steam: bool = False) -> dict[str, str]:
    """Per key hash of the hints table, the copy its row names; `steam`: with the Steam mode's table beside it
    (hints-steam.json: the EN pictures only its timeline shows, `bgi.copyset`)."""
    out: dict[str, str] = {}
    for name in ("hints.json", "hints-steam.json") if steam else ("hints.json",):
        doc = jsonout.obj(json.loads((root / name).read_text(encoding="ascii")))
        out.update({str(r[0]): str(r[1]) for r in jsonout.items(doc["rows"]) if isinstance(r, list)})
    return out


def add_frame_review(sub: Sub) -> None:
    s = sub.add_parser(
        "frame-review",
        help="serve the framing review page on 127.0.0.1 (the owner's cameras and movie aspects into the profile's "
        "framing.json)",
    )
    s.add_argument("--ir", required=True, help="the IR folder of `utsusemi lower --traces` (shots.json)")
    s.add_argument("--jp", required=True, help="the JP copy's folder")
    s.add_argument("--en", required=True, help="the EN copy's folder")
    s.add_argument("--jp-inventory", required=True, help="the JP copy's inventory entries.csv")
    s.add_argument("--en-inventory", required=True, help="the EN copy's inventory entries.csv")
    s.add_argument("--port", type=int, default=0, help="the port on 127.0.0.1 (0: a free one)")
    s.add_argument("--profile", help="the game profile folder (default: utsusemi/bgi/profiles/subahibi/)")
    add_json(s)
    s.set_defaults(fn=cmd_frame_review)
