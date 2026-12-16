# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: render.md section 1 (canvas, camera modes, screen), spec/bytecode.toml `CAMERA`, `XFORM`, the
# object ops' placement operands.
"""Pass 5, part two: the framing (docs/design/subsystems/converter.md section 3; decisions D3 and D4 of wave 4;
ADR-0004, ADR-0026; ruling W4-R5). Each shot (`shots`) gets one camera, chosen from what it shows anywhere on any path:

- The face hints and text regions of its pictures (`Hints`, per picture in its own pixels: the profile's hints table,
  which the front end passes in) are carried onto the canvas at every placement the shot shows them at: an object's
  anchor, origin and scale, the background's transform (the point shown at the canvas centre and the scales; a new
  background shows its centre there at scale one), the scene transform. Rotation is not followed (a hint is a draft).
- The window the camera shows is the screen's height (`TargetFacts.screen`) into the canvas's, at a y offset from 0 to
  their difference. Where the shot shows text in the bottom (ADV) window, that window's panel covers the screen's
  bottom (`runtime.text.params.window.adv.panel_h`), so the faces and picture text should fit the band above it; the
  positioned text of 0x146/0x147 lies inside the window's text area (the layout places it there), so the window's band
  is the screen-space text region a shot has (decision D3; no OCR). A shot that shows no text in that window (the NVL
  window, or none shown) uses the whole screen (ruling W4-R5 item 1).
- The hint: the union of the faces and text regions, centred in the band when an offset holds it whole there (`fixed`
  mode; the offsets run from 0 to the canvas's height less the screen's, so a union low on the canvas may not reach a
  band above the bottom window); else the offset that keeps the most faces whole, then the most text regions whole,
  then the one nearest the centred offset, with the miss recorded for the review (`faces_do_not_fit`,
  `text_does_not_fit`). A shot with pictures and no face or text gets the centred offset and is listed (`no_face`); a
  shot with text regions is listed (`text`, ADR-0026: crop with scroll is the default the owner decides each from).
- The owner's decisions (`Camera` by shot name: the profile's framing.json, written by the frame-review page) replace
  the hint; once there is a decision file, every shot needs one, within the canvas (the build fails otherwise).

The camera is emitted (`emit`, ruling W4-R5 items 2 and 4) as the staged `CAMERA` in the slot of the shot's transition
batch (ADR-0044; INV-SCR-10: it applies with the batch). A session's first shot, before any full-screen transition, has
no batch: its camera is an unstaged `CAMERA` with no time, the first op of the session's root unit, before the session's
first present (no jump to hide: nothing has been presented in that session; a load restores the camera with the scene).
A root another unit also calls runs that op at the call too, so its first shot also starts there (`shots.Observer`):
unseen while no picture shows; a call while one shows links the caller's shot and the root's first shot (`links`), which
then share one camera - one hint from both shots' content, one review group, and the build fails when their cameras
differ (`link_failures`). `fit` scales the canvas's height to the screen's. `pan` is the staged camera at its start,
then an unstaged `CAMERA` tween to its end over its time on the game's move curve (curve 1, analysis note A-8), inserted
as the first op after the shot's transition has ended (after the commit's `WAIT_FX`, or after the commit when it has
none, as the commit itself waits for the transition's end); crop with scroll for a text-bearing picture is this same
pan.

A shot's stable name (`names`, ruling W4-R5 item 3), the key of its decision: its unit's file hash and the source
offset of the command whose transition opens it (a second transition of that command `-2`, ...); a transition no
source command made is named by the source offset of the last source-command op before it and its ordinal among the
shot openings after that op (`<offset>.<n>`; `head.<n>` before the unit's first one); a session's start `start`. Ops
the converter inserts carry no source offset and open no shot, so they never rename one.

The review groups the shots (`groups`, ruling W4-R5 item 5): shots whose key frames show the same composition (the
same pictures at the same placements, opacity and transforms), that show the same pictures at the same placements
anywhere and use the same band share one decision, so one camera is right for all of them; the groups come in the
page's order (`CATEGORIES`: faces that do not fit, text, no face found, fitting), the no-face groups by the class of
their pictures (event and special CGs before backgrounds, `rank`)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import astuple, dataclass, replace
from fractions import Fraction

from ..common import ConverterError, JsonObject, fnv1a64
from ..gen import ops as g
from ..gen import params
from . import model as ir
from .placement import PX_DEN, PX_NUM, Place
from .shots import ONE, Scene, Seen, Shot, ShotId, Xform, opens

SUB = g.CANVAS["subpixels"]  # px per canvas pixel
CANVAS_W, CANVAS_H = g.CANVAS["width"], g.CANVAS["height"]
ADV_PANEL = params.RUNTIME_TEXT_PARAMS_WINDOW_ADV_PANEL_H
MODES = ("fixed", "fit", "pan")
REASONS = ("faces_do_not_fit", "text_does_not_fit", "no_face", "text")  # why a shot needs the owner's look
CATEGORIES = ("faces_do_not_fit", "text", "no_face", "fitting")  # the review's order of the groups
Box = tuple[int, int, int, int]
Span = tuple[Fraction, Fraction]  # top and bottom on the canvas, canvas px


class FramingError(ConverterError):
    """A decision the IR cannot take, or a shot without the owner's camera once the decisions exist."""


@dataclass(frozen=True)
class Hints:
    """A picture's hints: its size (the picture the port shows) and its face boxes and text regions, (x, y, width,
    height) in its own pixels."""

    width: int
    height: int
    faces: tuple[Box, ...]
    text: tuple[Box, ...]


@dataclass(frozen=True)
class Camera:
    """A shot's camera: its mode, the window's top on the canvas (canvas px; `fixed`, `pan`'s start), `pan`'s end
    and its tween's length (ms)."""

    mode: str
    y: int
    y2: int | None = None
    time: int | None = None


@dataclass(frozen=True)
class Framed:
    """One shot framed: its name, the hint, the band's height, the faces' and text's spans on the canvas, whether it
    shows a picture, why it needs the owner's look, the owner's decision (None: none yet) and whether it shows text in
    the bottom window."""

    name: str
    shot: ShotId
    hint: Camera
    band: int
    faces: tuple[Span, ...]
    text: tuple[Span, ...]
    pictures: bool
    reasons: tuple[str, ...]
    decision: Camera | None = None
    adv: bool = False  # it shows text in the bottom window: the band is above its panel

    @property
    def camera(self) -> Camera:
        return self.decision or self.hint


@dataclass(frozen=True)
class Group:
    """Shots the owner decides as one (see the module text): its id (the FNV-1a 64 of what its shots show, hex), its
    category (`CATEGORIES`), its rank among the no-face groups (0 an event or special CG, 1 other pictures, 2 only
    backgrounds) and its shots' names, sorted."""

    id: str
    category: str
    rank: int
    members: tuple[str, ...]


def _span(box: Box, seen: Seen, hints: Hints) -> Span:
    """A box of a picture (its own pixels) as a vertical span on the canvas (canvas px) at a placement."""
    top, bottom = Fraction(box[1] * PX_NUM, PX_DEN), Fraction((box[1] + box[3]) * PX_NUM, PX_DEN)  # px at canvas scale
    if seen.place is not None:
        p: Place = seen.place
        k = Fraction(p.scale, ONE)
        top, bottom = p.y - p.origin_y * k + top * k, p.y - p.origin_y * k + bottom * k
    else:
        top, bottom = _through(top, bottom, seen.bg_xform, Fraction(hints.height * PX_NUM, PX_DEN) / 2)
    top, bottom = _through(top, bottom, seen.scene_xform, Fraction(CANVAS_H * SUB, 2))
    return top / SUB, bottom / SUB


def _through(top: Fraction, bottom: Fraction, xf: Xform, centre: Fraction) -> Span:
    """A layer's transform: its point `y` (default `centre`) shown at the canvas's centre, scaled by its vertical
    scale about it."""
    y = Fraction(xf[1]) if xf[1] is not None else centre
    k = Fraction(xf[3], ONE)
    mid = Fraction(CANVAS_H * SUB, 2)
    return mid + (top - y) * k, mid + (bottom - y) * k


def spans(shot: Shot, hints: Mapping[str, Hints]) -> tuple[list[Span], list[Span], bool]:
    """The shot's face spans and text spans on the canvas (clipped to it, empty ones dropped), and whether it shows
    any picture."""
    faces: set[Span] = set()
    text: set[Span] = set()
    for s in shot.seen:
        h = hints.get(s.picture)
        if h is None:
            continue
        for boxes, out in ((h.faces, faces), (h.text, text)):
            for b in boxes:
                t, bt = _span(b, s, h)
                t, bt = max(t, Fraction(0)), min(bt, Fraction(CANVAS_H))
                if bt > t:
                    out.add((t, bt))
    return sorted(faces), sorted(text), bool(shot.seen)


def choose(faces: Sequence[Span], text: Sequence[Span], band: int, screen_h: int) -> tuple[int, tuple[str, ...]]:
    """The hint's window top (canvas px) and the misses (see the module text)."""
    y_max = CANVAS_H - screen_h
    both = [*faces, *text]
    if not both:
        return y_max // 2, ()
    top, bottom = min(s[0] for s in both), max(s[1] for s in both)
    centred = min(max(_half_up((top + bottom) / 2 - Fraction(band, 2)), 0), y_max)
    lo, hi = max(_ceil(bottom - band), 0), min(_floor(top), y_max)  # the offsets whose band holds the whole union
    if lo <= hi:
        return min(max(centred, lo), hi), ()

    def inside(spans_: Sequence[Span], y: int) -> int:
        return sum(1 for t, b in spans_ if t >= y and b <= y + band)

    best = max(range(y_max + 1), key=lambda y: (inside(faces, y), inside(text, y), -abs(y - centred), -y))
    misses = []
    if inside(faces, best) < len(faces):
        misses.append("faces_do_not_fit")
    if inside(text, best) < len(text):
        misses.append("text_does_not_fit")
    return best, tuple(misses)


def _ceil(v: Fraction) -> int:
    return -int(-v // 1)


def _floor(v: Fraction) -> int:
    return int(v // 1)


def _half_up(v: Fraction) -> int:
    return int((2 * v + 1) // 2)


def _linked(items: Iterable[ShotId], links: Iterable[tuple[ShotId, ShotId]]) -> dict[ShotId, ShotId]:
    """Per shot, the first (sorted) of the shots linked to it, itself included (union-find)."""
    parent = {x: x for x in items}

    def find(x: ShotId) -> ShotId:
        while parent[x] != x:
            x = parent[x]
        return x

    for a, b in links:
        ra, rb = find(a), find(b)
        parent[max(ra, rb)] = min(ra, rb)
    return {x: find(x) for x in parent}


def links(cuts: Iterable[tuple[str, ShotId]]) -> list[tuple[ShotId, ShotId]]:
    """The shots that must share one camera (see the module text): per root called while a picture shows
    (`shots.Observer.cuts`), the root's first shot and the caller's shot."""
    return sorted((ShotId(root, -1), shot) for root, shot in cuts)


def _merged(shots: Mapping[ShotId, Shot], linked: Iterable[tuple[ShotId, ShotId]]) -> dict[ShotId, Shot]:
    """Each shot's content for its camera: what every shot linked to it shows, and text in the bottom window if one
    of them shows it."""
    root = _linked(shots, linked)
    members: dict[ShotId, list[ShotId]] = {}
    for x, r in root.items():
        members.setdefault(r, []).append(x)
    out: dict[ShotId, Shot] = {}
    for shot, content in shots.items():
        together = members[root[shot]]
        if len(together) == 1:
            out[shot] = content
            continue
        m = Shot()
        for other in together:
            m.seen |= shots[other].seen
            m.adv_text = m.adv_text or shots[other].adv_text
        m.key_frame, m.last = content.key_frame, content.last
        out[shot] = m
    return out


def frame(
    shots: Mapping[ShotId, Shot],
    hints: Mapping[str, Hints],
    names: Mapping[ShotId, str],
    screen: tuple[int, int],
    decisions: Mapping[str, Camera] | None,
    linked: Sequence[tuple[ShotId, ShotId]] = (),
) -> tuple[Framed, ...]:
    """Every shot framed (by name), on a `screen` (`TargetFacts.screen`), with the owner's decision where `decisions`
    (framing.json; None: no file yet) has one; shots `linked` (`links`) framed from what they all show."""
    screen_h = screen[1]
    out = []
    for shot, content in _merged(shots, linked).items():
        band = screen_h - ADV_PANEL if content.adv_text else screen_h
        faces, text, pictures = spans(content, hints)
        y, misses = choose(faces, text, band, screen_h)
        reasons = [*misses]
        if pictures and not faces and not text:
            reasons.append("no_face")
        if text:
            reasons.append("text")
        name = names[shot]
        decided = (decisions or {}).get(name)
        out.append(
            Framed(
                name,
                shot,
                Camera("fixed", y),
                band,
                tuple(faces),
                tuple(text),
                pictures,
                tuple(reasons),
                decided,
                content.adv_text,
            )
        )
    return tuple(sorted(out, key=lambda f: f.name))


def link_failures(framed: Sequence[Framed], linked: Sequence[tuple[ShotId, ShotId]]) -> list[str]:
    """The build's failures for linked shots (`links`) whose cameras differ: the root's starting camera would jump the
    caller's shot where it is seen."""
    by = {f.shot: f for f in framed}
    return [
        f"framing: shots {by[a].name} and {by[b].name} must share one camera (a session root called in the second "
        "while a picture shows starts the first there; framing.json)"
        for a, b in linked
        if by[a].camera != by[b].camera
    ]


def decision_failures(framed: Sequence[Framed], decisions: Mapping[str, Camera] | None, screen_h: int) -> list[str]:
    """The build's failures once the owner's decisions exist (decision D4): a shot without one, a decision naming a
    shot the IR does not have, and a decision whose window leaves the canvas."""
    y_max = CANVAS_H - screen_h
    if decisions is None:
        return []
    every = {f.name for f in framed}
    bad = [f"framing: shot {n} has no approved camera (framing.json)" for n in sorted(every - set(decisions))]
    bad += [
        f"framing: framing.json decides shot {n}, which the IR does not have" for n in sorted(set(decisions) - every)
    ]
    return bad + [
        f"framing: framing.json's camera of shot {n} leaves the canvas (offsets 0..{y_max})"
        for n, c in sorted(decisions.items())
        if not 0 <= c.y <= y_max or (c.y2 is not None and not 0 <= c.y2 <= y_max)
    ]


def _camera(c: Camera, y: int, screen_h: int, time: int, curve: ir.CurveRef, flags: int) -> ir.Op:
    scale = (screen_h << 16) // CANVAS_H if c.mode == "fit" else ONE
    return ir.op("CAMERA", None, y=0 if c.mode == "fit" else y * SUB, scale=scale, time=time, curve=curve, flags=flags)


def camera_op(c: Camera, screen_h: int, curve: ir.CurveRef) -> ir.Op:
    """The staged `CAMERA` of a shot's batch (a pan's: at its start)."""
    return _camera(c, c.y, screen_h, 0, curve, int(g.CameraFlags.STAGED))


def start_op(c: Camera, screen_h: int, curve: ir.CurveRef) -> ir.Op:
    """The unstaged `CAMERA` with no time a session's first shot starts with (a pan's: at its start)."""
    return _camera(c, c.y, screen_h, 0, curve, 0)


def pan_op(c: Camera, screen_h: int, move: ir.CurveRef) -> ir.Op:
    """A pan's unstaged `CAMERA` tween to its end over its time on the move curve `move`."""
    if c.y2 is None or not c.time:
        raise FramingError("a pan needs its end and a time (framing.json)")
    return _camera(c, c.y2, screen_h, c.time, move, 0)


def _after_transition(body: Sequence[ir.Item], k: int) -> int:
    """Where the first op after the transition of the batch at `k` goes: past the batch and the commit's own
    `WAIT_FX` (the same source command's)."""
    c = body[k]
    assert isinstance(c, ir.Batch)
    at = k + 1
    while at < len(body) and isinstance(op := body[at], ir.Op) and op.name == "WAIT_FX" and op.src == c.commit.src:
        at += 1
    return at


def emit(
    units: Mapping[str, ir.Unit],
    framed: Sequence[Framed],
    screen_h: int,
    curve: ir.CurveRef,
    move: ir.CurveRef,
) -> tuple[dict[str, ir.Unit], dict[str, tuple[int, ...]]]:
    """The units with each shot's camera (see the module text; `curve` the staged camera's curve, `move` a pan's), and
    per unit that gained ops where each item of its old body (and its end) now starts: at the ops inserted before it,
    so whatever the clock does before an item (its seen reads) it still does before them."""
    at: dict[str, dict[int, Camera]] = {}
    for f in framed:
        at.setdefault(f.shot.unit, {})[f.shot.index] = f.camera
    out = dict(units)
    moved: dict[str, tuple[int, ...]] = {}
    for name, cams in at.items():
        u = units[name]
        body: list[ir.Item] = list(u.body)
        inserts: dict[int, list[ir.Op]] = {}  # old body position -> the ops inserted before it
        for k, cam in cams.items():
            if k < 0:
                inserts.setdefault(0, []).append(start_op(cam, screen_h, curve))
                if cam.mode == "pan":
                    inserts[0].append(pan_op(cam, screen_h, move))
                continue
            b = body[k]
            if not isinstance(b, ir.Batch) or not opens(b.commit):
                raise FramingError(f"unit {u.file_hash:016x} body item {k} is not a shot's transition batch")
            body[k] = replace(b, camera=camera_op(cam, screen_h, curve))
            if cam.mode == "pan":
                inserts.setdefault(_after_transition(body, k), []).append(pan_op(cam, screen_h, move))
        new: list[ir.Item] = []
        where: list[int] = []  # an old item's ops start with the ops inserted before it (as the layout's do)
        for k in range(len(body) + 1):
            where.append(len(new))
            new.extend(inserts.get(k, ()))
            if k < len(body):
                new.append(body[k])
        out[name] = ir.Unit(name, u.revision, tuple(new))
        if inserts:
            moved[name] = tuple(where)
    return out, moved


def names(shots: Mapping[ShotId, Shot], units: Mapping[str, ir.Unit]) -> dict[ShotId, str]:
    """Each shot's stable name (see the module text)."""
    tails: dict[str, dict[int, str]] = {}
    out: dict[ShotId, str] = {}
    for shot in shots:
        u = units[shot.unit]
        if shot.index < 0:
            out[shot] = f"{u.file_hash:016x}-start"
            continue
        if shot.unit not in tails:
            tails[shot.unit] = _tails(u.body)
        tail = tails[shot.unit].get(shot.index)
        if tail is None:
            raise FramingError(f"unit {u.file_hash:016x} body item {shot.index} opens no shot")
        out[shot] = f"{u.file_hash:016x}-{tail}"
    return out


def _tails(body: Sequence[ir.Item]) -> dict[int, str]:
    """The name tail of every batch of a body that opens a shot, by body index (see the module text)."""
    out: dict[int, str] = {}
    last: int | None = None  # the source offset of the last source-command op
    after = 0  # the shot openings no source command made since it
    per_src: dict[int, int] = {}
    for k, it in enumerate(body):
        src = it.commit.src if isinstance(it, ir.Batch) else it.src if isinstance(it, ir.Op) else None
        if isinstance(it, ir.Batch) and opens(it.commit):
            if src is None:
                after += 1
                out[k] = f"{last:x}.{after}" if last is not None else f"head.{after}"
            else:
                n = per_src[src] = per_src.get(src, 0) + 1
                out[k] = f"{src:x}" if n == 1 else f"{src:x}-{n}"
        if src is not None:
            last, after = src, 0
    return out


def category(f: Framed) -> str:
    """A shot's place in the review's order (`CATEGORIES`)."""
    r = set(f.reasons)
    if "faces_do_not_fit" in r:
        return "faces_do_not_fit"
    if r & {"text", "text_does_not_fit"}:
        return "text"
    return "no_face" if "no_face" in r else "fitting"


def composition(f: Framed, content: Shot) -> str:
    """What a group shares, as text (its hash is the group's id; it names pictures, so it is never written): the key
    frame's composed state (the background, its transform, the scene transform, the objects that show a picture by
    sort key: picture, placement, opacity), every picture at every placement the shot shows, and the band."""
    kf: Scene | None = content.key_frame or content.last
    objects = sorted(
        (o.key, o.picture, astuple(o.place), o.opacity) for o in (kf.objects if kf else ()) if o.picture is not None
    )
    key_frame = (kf.bg, kf.bg_xform, kf.scene_xform, objects) if kf else None
    return repr((key_frame, sorted(repr(s) for s in content.seen), f.band))


def groups(
    framed: Sequence[Framed],
    content: Mapping[ShotId, Shot],
    ranks: Mapping[ShotId, int],
    linked: Sequence[tuple[ShotId, ShotId]] = (),
) -> tuple[Group, ...]:
    """The review's groups of the shots (see the module text; linked shots in one group), in the page's order:
    by category, the no-face ones by `ranks` (per shot: 0 an event or special CG shown, 1 other pictures, 2 only
    backgrounds), then the larger first."""
    root = _linked((f.shot for f in framed), linked)
    texts: dict[ShotId, set[str]] = {}
    for f in framed:
        texts.setdefault(root[f.shot], set()).add(composition(f, content[f.shot]))
    by: dict[str, list[Framed]] = {}
    for f in framed:
        by.setdefault("\n".join(sorted(texts[root[f.shot]])), []).append(f)
    ids: dict[str, str] = {}
    out = []
    for text, fs in by.items():
        gid = f"{fnv1a64(text.encode('utf-8')):016x}"
        if ids.setdefault(gid, text) != text:
            raise FramingError(f"two compositions share the group id {gid}")
        cat = min((category(f) for f in fs), key=CATEGORIES.index)
        rank = min(ranks.get(f.shot, 1) for f in fs) if cat == "no_face" else 0
        out.append(Group(gid, cat, rank, tuple(sorted(f.name for f in fs))))
    return tuple(sorted(out, key=lambda x: (CATEGORIES.index(x.category), x.rank, -len(x.members), x.members[0])))


def facts(
    framed: Sequence[Framed], decisions: Mapping[str, Camera] | None, grouped: Sequence[Group], linked: int = 0
) -> JsonObject:
    """The framing's counts (decisions D3, D4; ADR-0026; ruling W4-R5): shots, with a batch, the session starts (and
    those showing pictures), the pairs of shots a root's call links to one camera (`linked`),
    showing pictures, by reason, fitting, the band, the text-bearing ones, those named by an ordinal (a transition no
    source command made), the pans emitted, reviewed and unreviewed (a count, not a failure, until the decisions
    exist), and the review's groups by category with the shots in them."""
    starts = [f for f in framed if f.shot.index < 0]
    return {
        "shots": len(framed),
        "with_batch": len(framed) - len(starts),
        "session_starts": len(starts),
        "session_starts_showing_pictures": sum(1 for f in starts if f.pictures),
        "linked_by_a_root_call": linked,
        "showing_pictures": sum(1 for f in framed if f.pictures),
        "with_faces": sum(1 for f in framed if f.faces),
        "fitting": sum(
            1
            for f in framed
            if f.pictures and not set(f.reasons) & {"faces_do_not_fit", "text_does_not_fit", "no_face"}
        ),
        "adv_band": sum(1 for f in framed if f.adv),
        "reasons": {r: sum(1 for f in framed if r in f.reasons) for r in REASONS},
        "text_bearing_shots": sum(1 for f in framed if f.text),
        "text_cannot_fit": sum(1 for f in framed if "text_does_not_fit" in f.reasons),
        "named_by_ordinal": sum(1 for f in framed if "." in f.name),
        "pans": sum(1 for f in framed if f.camera.mode == "pan"),
        "decisions_file": decisions is not None,
        "reviewed": sum(1 for f in framed if f.decision is not None),
        "unreviewed": sum(1 for f in framed if f.decision is None),
        "groups": {
            "total": len(grouped),
            **{c: sum(1 for x in grouped if x.category == c) for c in CATEGORIES},
        },
        "grouped_shots": {c: sum(len(x.members) for x in grouped if x.category == c) for c in CATEGORIES},
    }
