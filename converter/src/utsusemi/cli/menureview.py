# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""`menu-review`: the menus' button placement page (ruling LR-356), served on 127.0.0.1 only (there is no host
argument). It reads a package's menus' art as the PSP draws it (the ui class's layout: its [ui.art] items after the
pieces', their sheets; the gallery's definition: its entries' places by slot and their thumbnails), takes away the
offsets the conversion applied (`<package>/ir/menu_offsets.json`, `ir.menupos.applied`; a package made before them
has none) to get every button's place before them, and shows each menu screen at 480 x 272 with its buttons as
overlays the owner moves (one, or the screen's whole group), starting from the profile's offsets. Save writes the
offsets (`ir.menupos.write`: validated, atomic; the other source's kept) after the conversion's own check of them
(`ir.menupos.check`: no button off the screen or over another), so a saved table is one the next conversion takes.
Pictures exist only in memory and in the responses. A POST must carry the page's token (made when the server starts)
and name this server as its host, so no other page can write the table. The command prints one document when the
server stops (Ctrl-C): where it served and what was saved."""

from __future__ import annotations

import argparse
import json
import re
import secrets
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import numpy.typing as npt

from .. import common
from ..common import JsonObject, JsonValue
from ..gen import formats as gf
from ..gen import params
from ..ir import menupos
from . import menuart
from .report import Report, UsageError, add_json, path_text

if TYPE_CHECKING:
    from .report import Sub

HOST = "127.0.0.1"
Bytes = npt.NDArray[np.uint8]
ROLE_NAMES = {v: k[len("UI_ART_ROLES_") :].lower() for k, v in vars(gf).items() if k.startswith("UI_ART_ROLES_")}
SECTOR = gf.META_SECTOR


class MenuReviewError(common.ConverterError):
    """A package without the menus' art, or offsets the page sent that the table or the check refuses."""


# ---- the package's menus ------------------------------------------------------------------------------------------


def _ui_asset(package: Path, idx: int) -> bytes:
    """The ui class's asset `idx` of the package (its ui packs in order), read alone."""
    for f in sorted(package.glob("ui0*.usp")):
        with f.open("rb") as fh:
            hd = gf.PackHeader.unpack(fh.read(gf.PackHeader.FORMAT.size))
            if idx >= hd.asset_count:
                idx -= hd.asset_count
                continue
            fh.seek(hd.index_offset + gf.PackIndexEntry.FORMAT.size * idx)
            e = gf.PackIndexEntry.unpack(fh.read(gf.PackIndexEntry.FORMAT.size))
            fh.seek(hd.data_offset + e.sector * SECTOR)
            return fh.read(e.size)
    raise MenuReviewError(f"the package holds no ui asset {idx}")


def _straight(blob: bytes) -> Bytes:
    """A picture asset's first frame in its full frame, straight RGBA (the asset's is premultiplied)."""
    from ..psp import texture

    hd, frames = texture.decode(blob)
    out = np.zeros((hd.full_h, hd.full_w, 4), np.uint8)
    out[hd.crop_y : hd.crop_y + hd.h, hd.crop_x : hd.crop_x + hd.w] = frames[0]
    a = out[..., 3:4].astype(np.uint32)
    rgb = np.where(a > 0, (out[..., :3].astype(np.uint32) * 255 + a // 2) // np.maximum(a, 1), 0)
    out[..., :3] = np.minimum(rgb, 255).astype(np.uint8)
    return out


@dataclass(frozen=True)
class Draw:
    """A picture drawn at a place relative to its button's (or the screen's) top-left."""

    pic: int
    dx: int
    dy: int


@dataclass(frozen=True)
class ButtonView:
    """A button as the page shows it: placed before the offsets (`menupos.Button`), drawn as shown and under the
    cursor."""

    button: menupos.Button
    shown: tuple[Draw, ...]
    cursor: tuple[Draw, ...]


@dataclass(frozen=True)
class ScreenView:
    name: str
    column: bool
    dim: bool  # drawn over the scene dimmed (the in-game menu's and the question's)
    under: tuple[Draw, ...]
    buttons: tuple[ButtonView, ...]


@dataclass
class Layout:
    """The package's menus as the page shows them: the source of its menus, the screens, the pictures by id."""

    source: str
    screens: list[ScreenView]
    pictures: list[Bytes] = field(default_factory=list)

    def buttons(self) -> list[menupos.Button]:
        return [b.button for s in self.screens for b in s.buttons]


def _gallery(d: bytes) -> tuple[gf.UiGallery, list[gf.UiGalleryEntry], list[gf.UiGalleryReplay]]:
    head = gf.UiGallery.unpack(d)
    at, es, rs = gf.UiGallery.FORMAT.size, gf.UiGalleryEntry.FORMAT.size, gf.UiGalleryReplay.FORMAT.size
    entries = [gf.UiGalleryEntry.unpack(d, at + es * k) for k in range(head.entries)]
    at += es * head.entries
    replays = [gf.UiGalleryReplay.unpack(d, at + rs * k) for k in range(head.replays)]
    return head, entries, replays


class _Pictures:
    """The pictures the page serves, each a rectangle of a ui sheet of the package (decoded once), by id."""

    def __init__(self, package: Path) -> None:
        self.package = package
        self.sheets: dict[int, Bytes] = {}
        self.cut: dict[tuple[int, int, int, int, int], int] = {}
        self.pictures: list[Bytes] = []

    def __call__(self, asset: int, sx: int, sy: int, w: int, h: int) -> int:
        k = (asset, sx, sy, w, h)
        if k not in self.cut:
            if asset not in self.sheets:
                self.sheets[asset] = _straight(_ui_asset(self.package, asset))
            self.cut[k] = len(self.pictures)
            self.pictures.append(np.ascontiguousarray(self.sheets[asset][sy : sy + h, sx : sx + w]))
        return self.cut[k]


def _unmoved(applied: menupos.Offsets, k: str, x: int, y: int) -> tuple[int, int]:
    """A button's place before the offsets `applied`."""
    dx, dy = menupos.offset(applied, k)
    return x - dx, y - dy


def _slots(package: Path, at: int, pic: _Pictures, applied: menupos.Offsets) -> dict[str, list[ButtonView]]:
    """The gallery's entries by slot (the CG pages', the scene replay's), each as its first page shows it."""
    out: dict[str, list[ButtonView]] = {"gallery": [], "replay": []}
    if not at:
        return out
    g, entries, replays = _gallery(_ui_asset(package, at))
    sizes = {"gallery": (g.thumb_w, g.thumb_h), "replay": (g.replay_w, g.replay_h)}
    for name, recs in (("gallery", entries), ("replay", replays)):
        w, h = sizes[name]
        first: dict[int, gf.UiGalleryEntry | gf.UiGalleryReplay] = {}
        for r in recs:
            first.setdefault(r.slot, r)
        for slot, r in sorted(first.items()):
            k = menupos.key(f"{name}_slot", slot)
            x, y = _unmoved(applied, k, r.x, r.y)
            shown, cursor = pic(r.sheet, r.sx, r.sy, w, h), pic(r.sheet, r.sx + w + 1, r.sy, w, h)
            b = menupos.Button(name, k, x, y, w, h, (0, 0, w, h))
            out[name].append(ButtonView(b, (Draw(shown, 0, 0),), (Draw(cursor, 0, 0),)))
    return out


def _view(s: menupos.Screen, k: str, states: dict[int, gf.UiArt], pic: _Pictures, applied: menupos.Offsets
          ) -> ButtonView:  # fmt: skip
    """A button of the art items (its states by number) as the page draws it: as shown (state 0) and under the cursor
    (state 1; a slider's squares all, `n` of them `step` apart)."""
    draws = []
    for st in (0, 1):
        it = states.get(st, states[min(states)])
        n, step = ((it.arg1 & 0xFF), it.arg1 >> 8) if ROLE_NAMES[it.role] == "config_slider" else (1, 0)
        p = pic(it.asset, it.sx, it.sy, it.w, it.h)
        draws.append(tuple(Draw(p, step * j, 0) for j in range(max(1, n))))
    first = states[min(states)]
    x, y = _unmoved(applied, k, first.x, first.y)
    w = max(d.dx for d in draws[0]) + first.w
    return ButtonView(menupos.Button(s.name, k, x, y, w, first.h, _box(pic.pictures, draws)), draws[0], draws[1])


def read_layout(package: Path) -> Layout:
    """The package's menus (see the module text): its pictures, its screens with every button at its place before the
    offsets the conversion applied."""
    record = menupos.read_applied(package / "ir" / menupos.TABLE)
    source, applied = record if record is not None else ("jp", {})  # before the record: the full set's (convert's)
    layout = _ui_asset(package, 0)
    head = gf.UiLayout.unpack(layout)
    base = gf.UiLayout.FORMAT.size + gf.UiLayoutItem.FORMAT.size * head.count
    items = [gf.UiArt.unpack(layout, base + gf.UiArt.FORMAT.size * k) for k in range(head.art)]
    if not items:
        raise MenuReviewError("the package's layout holds no menus' art")
    pic = _Pictures(package)
    by_key: dict[str, dict[int, gf.UiArt]] = {}
    for it in items:
        role = ROLE_NAMES.get(it.role, "")
        if role in menupos.SCREEN_OF:
            by_key.setdefault(menupos.key(role, it.arg0, it.arg1), {}).setdefault(it.state, it)
    slots = _slots(package, head.gallery, pic, applied)
    screens = []
    for s in menupos.SCREENS:
        unders = (next((i for i in items if ROLE_NAMES.get(i.role) == r and i.state == 0), None) for r in s.under)
        under = tuple(Draw(pic(u.asset, u.sx, u.sy, u.w, u.h), u.x, u.y) for u in unders if u is not None)
        mine = [_view(s, k, st, pic, applied) for k, st in by_key.items() if menupos.SCREEN_OF[k.split(":")[0]] is s]
        views = tuple(mine + slots.get(s.name, []))
        if views:
            screens.append(ScreenView(s.name, s.column, not s.under, under, views))
    return Layout(source, screens, pic.pictures)


def _box(pictures: Sequence[Bytes], draws: Sequence[Sequence[Draw]]) -> menupos.Box | None:
    """The opaque box of a button's draws in every state, relative to its top-left."""
    boxes = []
    for ds in draws:
        for d in ds:
            lit = np.nonzero(pictures[d.pic][..., 3])
            if lit[0].size:
                x0, y0 = int(lit[1].min()), int(lit[0].min())
                boxes.append((d.dx + x0, d.dy + y0, d.dx + int(lit[1].max()) + 1, d.dy + int(lit[0].max()) + 1))
    if not boxes:
        return None
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


# ---- the review ---------------------------------------------------------------------------------------------------


def offsets_of(body: Any, layout: Layout) -> dict[str, menupos.Move]:
    """The offsets a POST sends (`{"screens": {name: {"group": [dx, dy], "buttons": {key: [dx, dy]}, "removed":
    [key]}}}`), every screen and key one the page shows, every button left out one that may be; refused whole."""
    if not isinstance(body, dict) or set(body) != {"screens"} or not isinstance(body["screens"], dict):
        raise MenuReviewError("not the page's offsets")
    shown = {s.name: {b.button.key for b in s.buttons} for s in layout.screens}
    out: dict[str, menupos.Move] = {}

    def pair(v: Any, at: str) -> tuple[int, int]:
        if not (isinstance(v, list) and len(v) == 2 and all(type(x) is int for x in v)):
            raise MenuReviewError(f"{at}: not two whole numbers")
        return int(v[0]), int(v[1])

    for name, m in body["screens"].items():
        if name not in shown or not isinstance(m, dict) or not set(m) <= {"group", "buttons", "removed"}:
            raise MenuReviewError(f"{str(name)[:24]!r}: not a screen the page shows")
        buttons, gone = m.get("buttons", {}), m.get("removed", [])
        if not isinstance(buttons, dict) or any(k not in shown[name] for k in buttons):
            raise MenuReviewError(f"{name}: a button the page does not show")
        if not isinstance(gone, list) or any(k not in removable(name) for k in gone):
            raise MenuReviewError(f"{name}: a button left out that may not be")
        out[name] = menupos.Move(pair(m.get("group", [0, 0]), f"{name}.group"),
                                 {k: pair(v, f"{name}.{k}") for k, v in buttons.items()}, frozenset(gone))  # fmt: skip
    return out


def removable(screen: str) -> list[str]:
    """Screen `screen`'s buttons the owner may leave out (`menupos.REMOVABLE`)."""
    return [k for k in menupos.REMOVABLE if menupos.SCREEN_OF[k].name == screen]


class Review:
    """The page's state: the package's menus, the profile folder its table is in, the offsets saved."""

    def __init__(self, layout: Layout, root: Path) -> None:
        self.layout = layout
        self.root = root
        self.token = secrets.token_hex(16)
        self.lock = threading.Lock()
        self.saves = 0
        self.pngs: dict[int, bytes] = {}

    def current(self) -> dict[str, menupos.Move]:
        return dict(menupos.read(self.root).get(self.layout.source, {}))

    def listing(self) -> JsonObject:
        """The screens, their buttons (placed before the offsets) and the profile's offsets of this source."""

        def draws(ds: Sequence[Draw]) -> list[JsonValue]:
            return [[d.pic, d.dx, d.dy] for d in ds]

        screens: list[JsonValue] = []
        for s in self.layout.screens:
            buttons: list[JsonValue] = []
            for v in s.buttons:
                b = v.button
                buttons.append({"key": b.key, "x": b.x, "y": b.y, "w": b.w, "h": b.h,
                                "box": list(b.box) if b.box is not None else None,
                                "shown": draws(v.shown), "cursor": draws(v.cursor)})  # fmt: skip
            screens.append({"name": s.name, "column": s.column, "dim": s.dim, "under": draws(s.under),
                            "buttons": buttons, "removable": list[JsonValue](removable(s.name))})  # fmt: skip
        saved = menupos.document({self.layout.source: self.current()})["sources"]
        assert isinstance(saved, dict)
        return {
            "source": self.layout.source,
            "screen": [menupos.W, menupos.H],
            "ask": [
                params.RUNTIME_UI_PARAMS_ART_ASK_X,
                params.RUNTIME_UI_PARAMS_ART_ASK_GAP,
                params.RUNTIME_TEXT_PARAMS_WINDOW_CHOICE_TEXT_H,
            ],
            "screens": screens,
            "offsets": saved.get(self.layout.source, {}),
        }

    def png(self, k: int) -> bytes | None:
        from ..bgi.picture import png_bytes

        if not 0 <= k < len(self.layout.pictures):
            return None
        with self.lock:
            if k not in self.pngs:
                self.pngs[k] = png_bytes(self.layout.pictures[k])
            return self.pngs[k]

    def save(self, body: Any) -> JsonObject:
        """The offsets a POST sends, checked as the conversion checks them and written into the profile's table (this
        source's; the other's kept); refused whole with the problems."""
        offsets = offsets_of(body, self.layout)
        bad = menupos.check(self.layout.buttons(), offsets)
        if bad:
            raise MenuReviewError("; ".join(bad))
        with self.lock:
            table = menupos.read(self.root)
            table[self.layout.source] = offsets
            try:
                doc = menupos.write(self.root, table)
            except menupos.MenuPosError as e:
                raise MenuReviewError(str(e)) from None
            self.saves += 1
        sources = doc["sources"]
        assert isinstance(sources, dict)
        return {"saved": sources.get(self.layout.source, {})}


def handler(review: Review, port: Callable[[], int]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # no request log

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
                from .menureview_page import render

                return self._send(200, render(review.token), "text/html; charset=utf-8")
            if self.path == "/api/layout":
                return self._json(200, review.listing())
            m = re.fullmatch(r"/pic/([0-9]{1,6})\.png", self.path)
            png = review.png(int(m.group(1))) if m else None
            if png is None:
                return self._json(404, {"error": "no such picture"})
            return self._send(200, png, "image/png")

        def do_POST(self) -> None:
            ours = self._ours() and self.headers.get("X-Token") == review.token
            if self.path != "/api/save" or not ours:
                return self._json(403, {"error": "refused: not this page"})
            n = int(self.headers.get("Content-Length") or 0)
            try:
                doc = review.save(json.loads(self.rfile.read(min(n, 1 << 20)) or b"null"))
            except (MenuReviewError, menupos.MenuPosError, ValueError) as e:
                return self._json(400, {"error": str(e)})
            return self._json(200, doc)

    return Handler


def serve(review: Review, port: int = 0) -> ThreadingHTTPServer:
    """The server bound to 127.0.0.1 (port 0: a free one), not yet serving."""
    box: list[ThreadingHTTPServer] = []
    server = ThreadingHTTPServer((HOST, port), handler(review, lambda: box[0].server_address[1]))
    box.append(server)
    return server


def cmd_menu_review(a: argparse.Namespace) -> Report:
    from ..bgi import profile

    package = common.existing(a.package, "the package's pack folder (its ui packs and ir/)", folder=True)
    if not any(package.glob("ui0*.usp")):
        raise UsageError(f"menu-review: {path_text(package)} holds no ui pack")
    root = Path(a.profile).expanduser().resolve() if a.profile else profile.PROFILE_DIR
    menuart.own()
    layout = read_layout(package)
    review = Review(layout, root)
    review.current()  # a table that is not one fails before the page is served
    server = serve(review, a.port)
    url = f"http://{HOST}:{server.server_address[1]}/"
    print(f"menu-review: serving {url} (Ctrl-C stops)", flush=True, file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    saved = menupos.document({layout.source: review.current()})["sources"]
    assert isinstance(saved, dict)
    moved = saved.get(layout.source, {})
    result: JsonObject = {"url": url, "source": layout.source, "screens": len(layout.screens),
                          "buttons": len(layout.buttons()), "saves": review.saves,
                          "screens_moved": len(moved) if isinstance(moved, dict) else 0,
                          "profile": path_text(root)}  # fmt: skip
    return Report(True, result, (f"menu-review: {review.saves} saves, {result['screens_moved']} screens moved",))


def add_menu_review(sub: Sub) -> None:
    s = sub.add_parser(
        "menu-review",
        help="serve the menus' button placement page on 127.0.0.1 (the owner's offsets into the profile's "
        "menu_offsets.json)",
    )
    s.add_argument("--package", required=True, help="a package's pack folder (`convert --out`: its ui packs, ir/)")
    s.add_argument("--port", type=int, default=0, help="the port on 127.0.0.1 (0: a free one)")
    s.add_argument("--profile", help="the game profile folder (default: utsusemi/bgi/profiles/subahibi/)")
    add_json(s)
    s.set_defaults(fn=cmd_menu_review)
