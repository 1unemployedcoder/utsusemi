# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""`picture-review`: the owner's choice between the two copies' pictures (ADR-0088), served on 127.0.0.1 only
(`cli.loopback`). The classifier lists in the profile's pictures.json the pictures that differ and that no measure
settles; this page shows each pair as the PSP shows it (`cli.picviews`: in a scene that shows it, under the owner's
camera), side by side, blinking and as a difference, and writes his choice into that table (`bgi.picture_choices`:
validated, atomic, after every action, so a stopped review goes on where it was). What the page suggests is the policy
he ratified (`suggestion`), shown as such; nothing is written without his action, and a picture without a choice keeps
the JP one.

Not every listed picture is a question. The copy a package takes a picture from is hints.json's, which holds the
pictures the scenes show; the page asks about those only and lists the rest by why no choice changes the PSP
(`aside`): the menus' and gallery's art with its thumbnails (the JP copy's) and the window's (the EN copy's) by the
owner's earlier decisions, the choices' buttons (the EN copy's pictures), an EN picture of other dimensions that does
not fit where the scenes put it (`ir.placement.fits`: the build would fail on it), and the pictures the port shows
nowhere.

It reads the IR folder of `utsusemi lower --traces` (shot-pictures.json, units/), both copies with their inventories,
and the profile; the pictures are decoded and measured in worker processes when the command starts, and exist only in
memory and in the responses. The command prints one document when the server stops (Ctrl-C)."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import secrets
import sys
import threading
from collections import Counter
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import common
from ..common import JsonObject, JsonValue, jsonout, name_hash
from ..gen.vram import SCREEN
from . import loopback, picviews
from .report import Report, UsageError, add_json, path_text

if TYPE_CHECKING:
    from ..bgi.picture_choices import Label
    from ..ir.framing import Camera
    from .report import Sub

SHOT_PICTURES, UNITS = "shot-pictures.json", "units"  # of the IR folder
GROUPS = ("text", "undecided", "mosaic", "size", "rest", "same")  # the page's groups, in its order
ASIDE = ("misfit", "menu", "window", "choice", "unused")  # why a choice would change nothing on the PSP
MOSAIC_REVIEWS = ("en_mosaic", "mosaic_en_signal")
COPIES = ("jp", "en")


class PictureReviewError(common.ConverterError):
    """Inputs that are not one set (a picture an inventory lacks), or a choice the page may not make."""


@dataclass(frozen=True)
class Entry:
    """A copy's picture: where it lies, its source key and its size in source pixels."""

    archive: str
    index: int
    key: str
    width: int
    height: int


@dataclass(frozen=True)
class Item:
    """A listed picture: its id on the page (its label's two hashes), its category and review reason, both copies'
    entries, the distinct views the scenes show it in, the count of those scenes, and why no choice of it changes the
    PSP (one of ASIDE; None: the owner's to decide)."""

    id: str
    label: Label
    category: str
    review: str
    jp: Entry
    en: Entry
    views: tuple[picviews.View, ...]
    scenes: int
    aside: str | None


# ---- the inputs ------------------------------------------------------------------------------------------------------


def read_entries(path: Path) -> dict[Label, Entry]:
    """An inventory's loaded pictures by label (the hashes pictures.json names them by)."""
    out = {}
    with path.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r.get("key") and r.get("width"):
                out[(name_hash(r["group"]), name_hash(r["name"]))] = Entry(
                    r["archive"], int(r["index"]), r["key"], int(r["width"]), int(r["height"])
                )
    return out


def window(camera: Camera | None) -> tuple[int, int]:
    """The canvas rows a camera shows (first, count): a fit the whole canvas, a pan all it passes, no camera yet the
    middle."""
    if camera is None:
        return picviews.View().top, picviews.View().rows
    if camera.mode == "fit":
        return 0, picviews.H
    low, high = sorted((camera.y, camera.y if camera.y2 is None else camera.y2))
    return low, min(high + SCREEN[1], picviews.H) - low


def _view(seen: list[Any], rows: tuple[int, int]) -> picviews.View:
    """A picture a shot shows (`cli.framing.seen`: its identity, placement, background and scene transforms)."""
    identity, place, bg, scene = seen
    kind, params, _ = (*str(identity).split(":", 2), "", "")[:3]
    patterns = int(params.split(",", 1)[0]) if kind == "flipbook" else 1
    at = None if place is None else (place[0], place[1], place[2], place[3], place[4], place[5])
    back, stage = ((x[0], x[1], x[2], x[3]) for x in (bg, scene))
    return picviews.View(at, back, stage, rows[0], rows[1], patterns)


def read_views(ir_dir: Path, cameras: Mapping[str, Camera]) -> dict[str, tuple[tuple[picviews.View, ...], int]]:
    """Per source key the distinct views the shots show it in and the count of those shots."""
    from ..bgi import hints
    from .framing import SEEN_FORMAT

    doc = json.loads((ir_dir / SHOT_PICTURES).read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("format") != SEEN_FORMAT:
        raise PictureReviewError(f"{ir_dir / SHOT_PICTURES} is not what `utsusemi lower --traces` writes")
    views: dict[str, dict[picviews.View, None]] = {}
    scenes: Counter[str] = Counter()
    for shot, seen in doc["shots"].items():
        rows = window(cameras.get(shot))
        here = set()
        for s in seen:
            v = json.loads(s)
            for key in hints.source_keys(v[0]):
                views.setdefault(key, {})[_view(v, rows)] = None
                here.add(key)
        scenes.update(here)
    return {k: (tuple(v), scenes[k]) for k, v in views.items()}


def choice_keys(ir_dir: Path) -> set[str]:
    """The source keys the choices' option pictures name (always drawn from the EN copy: `psp.package.pixels`)."""
    from ..bgi import hints

    out: set[str] = set()
    for p in sorted((ir_dir / UNITS).glob("*.json")):
        for m in re.finditer(r'"choice(?:plate)?:[^"]*"', p.read_text(encoding="utf-8")):
            out.update(hints.source_keys(m.group(0)))
    return out


def thumbnails(jp_game: Path, root: Path) -> frozenset[Label]:
    """The gallery's and the scene replay's thumbnails by label (always drawn from the JP copy: `cli.menuart`), from
    the JP copy's two lists by the dispatch facts of the profile in `root`."""
    from ..bgi import census, dispatch, gallery, program

    table = {t: program.Signature(c.args, c.result) for t, c in dispatch.table("jp", root).items()}
    return gallery.thumbnails([(name, payload) for _, name, payload in census.scenario_entries(jp_game)], table)


def misfits(jp: Entry, en: Entry, views: Sequence[picviews.View]) -> bool:
    """Whether the EN picture, of other dimensions, does not fit a place the scenes show the JP one at (the build's
    placement check, `ir.placement.fits`; a background's is never compared, so it does not fit)."""
    from ..ir.placement import Place, Sizes, fits

    if (jp.width, jp.height) == (en.width, en.height):
        return False
    sizes = Sizes((jp.width, jp.height), (en.width, en.height))
    places = [None if v.place is None else Place(*v.place) for v in views]
    return any(p is None or fits(p, p, sizes) is not None for p in places)


def read_items(
    root: Path, ir_dir: Path, inventories: tuple[Path, Path], thumbs: AbstractSet[Label] = frozenset()
) -> list[Item]:
    """The pictures of the profile's table listed for the owner's eye, in the table's order (the module text);
    `thumbs` the gallery's thumbnails (`thumbnails`)."""
    from ..bgi import decisions, hints, interface, picture_choices
    from ..bgi.profiles.subahibi.interface import SYSTEM_ARCHIVE

    table = hints.read_table(root)
    if table is None:
        raise UsageError("picture-review: the profile has no hints.json (run `utsusemi align --shown`)")
    jp, en = (read_entries(p) for p in inventories)
    views = read_views(ir_dir, decisions.read(root) or {})
    buttons, drawn = choice_keys(ir_dir), interface.drawn_names()
    out = []
    for r in picture_choices.rows(root)[1]:
        label = (str(r[picture_choices.GROUP]), str(r[picture_choices.NAME]))
        review = r[picture_choices.REVIEW]
        if review is None or review == "placement_recheck":  # the class's own, or the interface's to settle
            continue
        if label not in jp or label not in en:
            raise PictureReviewError(f"a picture of pictures.json that the {'EN' if label in jp else 'JP'} copy lacks")
        j, e = jp[label], en[label]
        seen, scenes = views.get(j.key, ((picviews.View(),), 0))
        aside = None
        if hints.key_hash(j.key) in table:
            aside = "misfit" if misfits(j, e, seen) else None
        elif label in thumbs:
            aside = "menu"
        elif label[0] == SYSTEM_ARCHIVE and label[1] in drawn:
            aside = "menu" if "jp" in drawn[label[1]] else "window"
        else:
            aside = "choice" if j.key in buttons else "unused"
        category = str(r[picture_choices.CATEGORY])
        out.append(Item("-".join(label), label, category, str(review), j, e, seen, scenes, aside))
    return out


# ---- the review ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Series:
    """Variants of one illustration decided together: their ids, their group on the page (one of GROUPS), the copy the
    owner's policy suggests and why (a key of the page's strings)."""

    members: tuple[str, ...]
    group: str
    suggestion: str
    because: str


def suggestion(items: Sequence[Item], measured: Sequence[picviews.Measured]) -> tuple[str, str]:
    """The owner's ratified policy on a series, by what the nominal thresholds measured of any of its pictures: the
    same on the PSP, the JP picture; a mosaic the EN picture shows, the JP one; a mosaic only the JP one has, the EN
    one («Английские без мозаики»); a difference on strokes, so of text, the EN one; else the JP HD picture."""
    if all(m.same for m in measured):
        return "jp", "same"
    if any(i.review in MOSAIC_REVIEWS for i in items):
        return "jp", "en_mosaic"
    classes = {m.nominal for m in measured} | ({"text"} if any(i.review == "cg_text" for i in items) else set())
    if "mosaic" in classes:
        return "en", "mosaic"
    return ("en", "text") if "text" in classes else ("jp", "other")


def group_of(items: Sequence[Item], measured: Sequence[picviews.Measured]) -> str:
    """A series's group on the page (one of GROUPS)."""
    reviews = {i.review for i in items}
    if all(m.same for m in measured):
        return "same"
    if "cg_text" in reviews:
        return "text"
    if reviews & set(MOSAIC_REVIEWS) or any(m.nominal == "mosaic" for m in measured):
        return "mosaic"
    if reviews & {"undecided", "other"}:
        return "undecided"
    return "size" if any((i.jp.width, i.jp.height) != (i.en.width, i.en.height) for i in items) else "rest"


def arrange(items: Sequence[Item], measured: Mapping[str, picviews.Measured]) -> list[Series]:
    """The pictures to decide in series, in the page's order: by group, the most visible difference first."""
    by_id = {i.id: i for i in items}
    out = []
    for ids in picviews.series([(i.id, i.category, measured[i.id]) for i in items if i.aside is None]):
        members, found = [by_id[k] for k in ids], [measured[k] for k in ids]
        out.append((max(m.changed for m in found), max(m.peak for m in found), members, found))
    made = [
        (GROUPS.index(g := group_of(members, found)), -changed, -peak, n,
         Series(tuple(i.id for i in members), g, *suggestion(members, found)))
        for n, (changed, peak, members, found) in enumerate(out)
    ]  # fmt: skip
    return [s for *_, s in sorted(made, key=lambda x: x[:4])]


class Review:
    """The server's state (not a record): the pictures, what was measured of them, their series, the profile folder
    and the owner's choices in it, the token."""

    def __init__(
        self, items: Sequence[Item], measured: Mapping[str, picviews.Measured], copies: tuple[Path, Path], root: Path
    ) -> None:
        from ..bgi import picture_choices

        self.items = {i.id: i for i in items}
        self.measured = measured
        self.series = arrange(items, measured)
        self.copies = copies
        self.root = root
        self.to_decide = {i.id: i for i in items if i.aside is None}
        self.by_label = {i.label: i.id for i in self.to_decide.values()}
        self.chosen = self._own(picture_choices.read(root))
        self.written = 0
        self.token = secrets.token_hex(16)
        self.lock = threading.Lock()

    def _own(self, choices: Mapping[Label, str]) -> dict[str, str]:
        return {self.by_label[k]: c for k, c in choices.items() if k in self.by_label}

    def progress(self) -> JsonObject:
        by_copy = Counter(self.chosen.values())
        return {"done": len(self.chosen), "total": len(self.to_decide), **{c: by_copy[c] for c in COPIES}}

    def listing(self) -> JsonObject:
        """What the page shows: the groups, the series with their pictures, the pictures no choice changes, the
        progress. No name of the game: a picture is its label's hashes."""

        def member(k: str) -> JsonObject:
            i, m = self.items[k], self.measured[k]
            size = picviews.W * SCREEN[1]
            return {"id": k, "category": i.category, "review": i.review, "choice": self.chosen.get(k),
                    "scenes": i.scenes, "share": round(100 * m.changed / size, 2), "same": m.same, "cut": m.cut,
                    "fit": max(v.rows for v in i.views) > SCREEN[1]}  # fmt: skip

        series: list[JsonValue] = [
            {
                "group": s.group,
                "suggestion": s.suggestion,
                "because": s.because,
                "members": [member(k) for k in s.members],
            }
            for s in self.series
        ]
        aside: list[JsonValue] = [
            {
                "why": why,
                "pictures": [{"id": i.id, "category": i.category} for i in self.items.values() if i.aside == why],
            }
            for why in ASIDE
        ]
        return {"groups": list[JsonValue](GROUPS), "series": series, "aside": aside, "progress": self.progress()}

    def view(self, k: str, which: str) -> bytes | None:
        m = self.measured.get(k)
        return None if m is None else m.png[("jp", "en", "diff").index(which)]

    def whole(self, k: str, copy: str) -> bytes | None:
        """A copy's whole picture as it is (any listed one's)."""
        from ..bgi.picture import png_bytes

        i = self.items.get(k)
        if i is None:
            return None
        e = i.jp if copy == "jp" else i.en
        return png_bytes(picviews.decode((self.copies[COPIES.index(copy)], e.archive, e.index)))

    def decide(self, body: Any) -> int:
        """The choices a POST sends ({"choices": {id: "jp" | "en" | null}}; null takes one back), each a picture the
        page asks about, merged into the profile's table and written at once; refused whole."""
        from ..bgi import picture_choices

        choices = body.get("choices") if isinstance(body, dict) else None
        if not isinstance(choices, dict) or not choices:
            raise PictureReviewError("no choices")
        if any(k not in self.to_decide for k in choices):
            raise PictureReviewError("a choice of a picture this review does not ask about")
        if any(c not in (*COPIES, None) for c in choices.values()):
            raise PictureReviewError("a choice that is neither copy")
        with self.lock:
            n = picture_choices.write(self.root, {self.to_decide[k].label: c for k, c in choices.items()})
            self.chosen = self._own(picture_choices.read(self.root))
            self.written += n
        return n


def handler(review: Review) -> type[loopback.Page]:
    class Handler(loopback.Page):
        token = review.token

        def get(self) -> None:
            if self.path == "/":
                from .picreview_page import render

                return self.send(200, render(review.token), loopback.HTML)
            if self.path == "/api/list":
                return self.send_json(200, review.listing())
            m = re.fullmatch(r"/(view|whole)/([0-9a-f]{16}-[0-9a-f]{16})/(jp|en|diff)\.png", self.path)
            png = None
            try:
                if m is not None and m.group(1) == "view":
                    png = review.view(m.group(2), m.group(3))
                elif m is not None and m.group(3) in COPIES:
                    png = review.whole(m.group(2), m.group(3))
            except (common.ConverterError, OSError):  # no details: they name files
                return self.send_json(500, {"error": "the picture could not be decoded"})
            if png is None:
                return self.send_json(404, {"error": "no such picture"})
            return self.send(200, png, loopback.PNG)

        def post(self) -> None:
            if self.path != "/api/decide":
                return self.send_json(403, {"error": "refused: not this page"})
            try:
                written = review.decide(self.body(1 << 20))
            except (common.ConverterError, ValueError) as e:
                return self.send_json(400, {"error": str(e)})
            return self.send_json(200, {"written": written, "progress": review.progress()})

    return Handler


def serve(review: Review, port: int = 0) -> ThreadingHTTPServer:
    """The server bound to 127.0.0.1 (port 0: a free one), not yet serving."""
    return loopback.serve(handler(review), port)


# ---- the command -----------------------------------------------------------------------------------------------------


def measure_all(items: Sequence[Item], copies: tuple[Path, Path]) -> dict[str, picviews.Measured]:
    """Every picture to decide decoded and measured (`picviews.run`), in worker processes; a picture that does not
    decode fails the command: the page never lists one it cannot show."""
    from ..common import lifetime

    todo = [i for i in items if i.aside is None]
    jobs = [
        picviews.Job((copies[0], i.jp.archive, i.jp.index), (copies[1], i.en.archive, i.en.index), i.views)
        for i in todo
    ]
    out = {}
    with lifetime.pool(max(1, min(len(jobs), os.cpu_count() or 8))) as ex:
        for n, (i, m) in enumerate(zip(todo, ex.map(picviews.run, jobs), strict=True), start=1):
            out[i.id] = m
            if n % 25 == 0 or n == len(todo):
                print(f"picture-review: {n} of {len(todo)} pictures ready", flush=True, file=sys.stderr)
    return out


def cmd_picture_review(a: argparse.Namespace) -> Report:
    from ..bgi import picture_choices, profile

    picture_choices.own()
    ir_dir = common.existing(a.ir, "the IR folder of `utsusemi lower --traces`", folder=True)
    common.existing(ir_dir / SHOT_PICTURES, f"{SHOT_PICTURES} of `utsusemi lower --traces`")
    common.existing(ir_dir / UNITS, f"{UNITS}/ of `utsusemi lower`", folder=True)
    copies = (common.existing(a.jp, "JP copy", folder=True), common.existing(a.en, "EN copy", folder=True))
    inventories = (
        common.existing(a.jp_inventory, "JP inventory entries"),
        common.existing(a.en_inventory, "EN inventory entries"),
    )
    root = Path(a.profile).expanduser().resolve() if a.profile else profile.PROFILE_DIR
    items = read_items(root, ir_dir, inventories, thumbnails(copies[0], root))
    review = Review(items, measure_all(items, copies), copies, root)
    server = serve(review, a.port)
    loopback.run(server, "picture-review")
    p = review.progress()
    left = jsonout.integer(p["total"]) - jsonout.integer(p["done"])
    aside = Counter(i.aside for i in items if i.aside is not None)
    result: JsonObject = {
        "url": loopback.url(server), "pictures": len(items), "to_decide": p["total"], "series": len(review.series),
        "no_effect": {w: aside[w] for w in ASIDE}, "decided": {c: p[c] for c in COPIES}, "left": left,
        "written": review.written, "profile": path_text(root),
    }  # fmt: skip
    line = (
        f"picture-review: {review.written} choices written; {p['done']} of {p['total']} pictures decided, {left} left"
    )
    return Report(True, result, (line,))


def add_picture_review(sub: Sub) -> None:
    s = sub.add_parser(
        "picture-review",
        help="serve the picture review page on 127.0.0.1 (the owner's choice between the copies' pictures into the "
        "profile's pictures.json)",
    )
    s.add_argument(
        "--ir", required=True, help="the IR folder of `utsusemi lower --traces` (shot-pictures.json, units/)"
    )
    s.add_argument("--jp", required=True, help="the JP copy's folder")
    s.add_argument("--en", required=True, help="the EN copy's folder")
    s.add_argument("--jp-inventory", required=True, help="the JP copy's inventory entries.csv")
    s.add_argument("--en-inventory", required=True, help="the EN copy's inventory entries.csv")
    s.add_argument("--port", type=int, default=0, help="the port on 127.0.0.1 (0: a free one)")
    s.add_argument("--profile", help="the game profile folder (default: utsusemi/bgi/profiles/subahibi/)")
    add_json(s)
    s.set_defaults(fn=cmd_picture_review)
