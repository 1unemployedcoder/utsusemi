# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (pictures, tones and text built here from numbers, the pinned OFL faces).
"""The synthetic package (docs/design/testing.md T-SYNTH-PKG): a script that runs every op of spec/bytecode.toml
(generated from the spec, so a new op joins it), each asset operand naming an asset of a kind its group admits,
invented pictures (a variant chain among them; I8 masks for the operands named `mask`, as the package plan makes them,
the object mask a grey one of the canvas's size; the cross-fade's new picture the size of the set-up's, so the pair's
alpha is identical, class G; a picture wider than the canvas, which a scroll wraps, OBJ_SCROLL), clips (a looping one,
a stereo pair), a stream (at another rate), a movie (a few frames of a moving bar through the movie encoder), a keyframe
track and a menu, two pages with a name plate laid out in the pinned faces, curve tables (one linear), characters and
the directory's tables, its pool floor the PSP's pool, the save list's strings of its SAVE_INFO ops that set a text
(our words, one not ASCII), the interface layout with an invented frame and backdrop relaid as the copy's art is
(`psp.uiart`), built by the back end into a package (`utsusemi convert --synthetic`); with `--shifted`
its second picture set (SHIFTED_AFTER), on which the smokes run too."""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Iterator, Mapping
from fractions import Fraction
from math import ceil
from pathlib import Path
from typing import Any

import numpy as np

from ..gen import formats as gf
from ..gen import ops as g
from ..gen import params
from ..ir import model as ir
from ..ir.clock import us
from ..ir.curves import sample
from ..ir.residency import variant_key
from ..ir.target import Face
from ..psp import bytecode as bc
from ..psp import movie, mp3, records, savestrings, texture, uiart
from ..psp import pack as pk
from ..psp.package import text

PAGE_IDS = ("p0", "p1")
# the CHOICE's option pages: choice style, as the converter lays a choice's options out (ui shows only those, and the
# re-read refuses another: ruling LR-142)
CHOICE_IDS = ("c0", "c1")
REVISION = "0123456789abcdef"
RATE = gf.META_PCM_RATE_HZ
EASE = "curve:ease"
LINEAR = "curve:linear"
CALLEE = "callee"
MOVIE_FPS, MOVIE_FRAMES = 25, 50  # the synthetic movie: two seconds (an 8-frame one decodes no picture in PPSSPP)
OTHER_RATE = 48000  # the music stream's source rate: the encoder resamples it (`psp.pcm`)
FOLDED = 0xFFF  # the source offset of a command the synthetic unit folds (no op)
# an op's picture class by the op's prefix (the rest fx); the other groups' classes by the kind they become
PICTURE_CLASS = {"BG_": "bg", "OBJ_": "obj"}
# a picture operand taking another's size: the cross-fade's new picture the set-up's (identical alpha: render.md
# section 9's class G, the composite the render smoke draws)
SAME_SIZE = {("OBJ_XFADE", "asset"): ("OBJ_SET", "asset")}
# the picture operands that are masks: grey I8 pictures fixed to the canvas (OBJ_MASK, render.md section 5)
MASKS = frozenset({("OBJ_MASK", "mask")})
# a picture no operand names, wider than the canvas (source pixels): what a scroll wraps (OBJ_SCROLL's doc)
WIDE = "picture:wide"
WIDE_W = 1400
# the second picture set the smokes also run on (ruling LR-70): every operand of an op after this one seeded one higher
# (the wide picture's seed too), as an operand added to it moves them -- CALL's `mode` would (UNSEEDED keeps it out),
# giving the pictures on which PPSSPP measured class G's composite 3 LSB from the exact mix (render.md section 9: its
# weighted passes then rounded down without the blend product's lift)
SHIFTED_AFTER = "CALL"


def asset_name(op: str, operand: g.Operand) -> ir.AssetRef:
    """The synthetic identity of an op's asset operand: its group as the archive, the op and operand as the entry."""
    return ir.AssetRef(f"src:{operand.ref}/{op.lower()}.{operand.name}:{REVISION}")


def _value(o: g.Operand, op: str, asset: Callable[[str, g.Operand], ir.Value]) -> Any:
    """A valid IR value of an operand's type (symbols named after the op)."""
    symbols: dict[str, Any] = {
        "text": ir.TextRef(PAGE_IDS[1]),
        "label": ir.LabelRef("end"),
        "unit": ir.UnitRef(CALLEE),
        "curve": ir.CurveRef(EASE),
    }
    if o.type == "asset":
        return asset(op, o)
    if o.type in symbols:
        return symbols[o.type]
    kinds: dict[str, Any] = {
        "val": ir.imm(3),
        "var": ir.Val(g.ValKind.LWORK, 1),
        "range": o.lo,
        "enum": min(g.ENUMS[o.ref]) if o.kind == "enum" else 0,
    }
    return kinds.get(o.kind, 0)  # flags, target, plain: zero


# the operands the every-op unit's run needs other than `_value`'s (the runtime refuses or waits forever otherwise): the
# branch not taken (its two values are equal), the player's control kept (`MODE` 0 is player control), the page shown
# itself (`select` is added to it), the message revealing no more than that page's two glyphs, the layer transforms on
# a layer (an object is no target of theirs)
RUNS: dict[str, dict[str, Any]] = {
    "JUMP_IF": {"cmp": int(g.Cmp.NE)},
    "MODE": {"value": 1},
    "PAGE": {"select": ir.imm(0)},
    "MSG": {"reveal_end": ir.imm(2)},
    "XFORM": {"target": int(g.Target.BACKGROUND)},
    "TINT": {"target": int(g.Target.SCENE)},
}


def every_op_unit(name: str = "synthetic", asset: Callable[[str, g.Operand], ir.Value] = asset_name) -> ir.Unit:
    """A unit whose run runs every op of the spec but `RET` (which runs in the callee its `CALL` reaches): the ops in
    opcode order, each with its own source offset, `JUMP_IF` not taken (its comparison false) and `JUMP` last, onto a
    label `end` right after it and the `END` there, so no op is jumped over; every label operand names `end`. `asset`
    gives each asset operand its value."""
    body: list[ir.Item] = []
    last: list[ir.Item] = []
    for src, cls in enumerate(sorted(g.OPS.values(), key=lambda c: c.SPEC.code)):
        spec = cls.SPEC
        args = {g._ident(o.name): _value(o, spec.name, asset) for o in spec.fixed}
        if spec.list_name:
            items = tuple(ir.TextRef(i) for i in CHOICE_IDS)
            args[spec.list_name] = items
            args[g._ident(spec.count_name)] = len(items)
        args.update(RUNS.get(spec.name, {}))
        if spec.name == "JUMP":
            last.append(ir.op(spec.name, 0x100 + src, **args))
        elif spec.name not in ("RET", "END"):
            body.append(ir.op(spec.name, 0x100 + src, **args))
    body += [*last, ir.Label("end"), ir.op("END", 0x1000)]
    return ir.Unit(name, REVISION, tuple(body))


BLOCK_OPS = ("PRELOAD", "PRELOAD_FOR")  # the ops whose asset is the callee's unit block in the synthetic package


def _package_asset(op: str, o: g.Operand) -> ir.Value:
    """The asset each operand of the synthetic package names: `PRELOAD` and `PRELOAD_FOR` the callee's block (a unit
    block is an asset), the rest `asset_name`'s."""
    return ir.AssetRef(ir.unit_block(CALLEE)) if op in BLOCK_OPS else asset_name(op, o)


def _picture(seed: int, w: int, h: int) -> np.ndarray:
    """Straight RGBA: a gradient with a transparent border and a soft edge, varied by `seed`."""
    y, x = np.mgrid[0:h, 0:w]
    rgba = np.stack([(x * 7 + seed * 31) % 256, (y * 5 + seed * 17) % 256, (x + y + seed) % 256, np.zeros_like(x)], -1)
    rgba[..., 3] = np.clip(np.minimum(np.minimum(x, w - 1 - x), np.minimum(y, h - 1 - y)) * 64, 0, 255)
    return rgba.astype(np.uint8)


def _length_us(frames: int, rate: int) -> int:
    """A synthetic sound's play length as its header carries it: its own frames / rate in whole us (ruling LR-66)."""
    return us(Fraction(frames * 1000, rate))


def _tone(seconds: float, hz: float, rate: int = RATE) -> list[int]:
    t = np.arange(int(seconds * rate))
    return [int(v) for v in np.round(np.sin(2 * np.pi * hz * t / rate) * 6000)]


def _canvas_mask(identity: str, cls: str) -> pk.Asset:
    """A grey mask of the source screen's size at canvas scale (I8): diagonal bands of transparent (0), ramps and full
    (255) values."""
    h, w = g.CANVAS["source_height"], g.CANVAS["source_width"]
    y, x = np.mgrid[0:h, 0:w]
    values = np.clip((x + 2 * y) % 400 - 72, 0, 255).astype(np.uint8)
    pic = texture.encode(texture.place([values], Fraction(1), mask=True))
    return pk.Asset(identity, cls, "picture", lambda ids: pic.blob())


# operands added to the spec after the pictures' seeds were chosen that name no asset: the seeds (each asset's place
# among the operands) do not move with them, so an operand that names no asset leaves the test pictures as they were
# (seed stability only, ruling LR-75; SHIFTED_AFTER's set is the one such an operand would give)
UNSEEDED = frozenset({("CALL", "mode")})


def _assets(shifted: bool = False) -> list[pk.Asset]:
    """The assets of every asset operand of the every-op unit and the ones they name; `shifted` the second picture set
    (SHIFTED_AFTER)."""
    out: list[pk.Asset] = []
    operands = [
        (cls.SPEC.name, o)
        for cls in sorted(g.OPS.values(), key=lambda c: c.SPEC.code)
        for o in cls.SPEC.fixed
        if (cls.SPEC.name, o.name) not in UNSEEDED
    ]
    after = ir.spec_of(SHIFTED_AFTER).code
    seeds = {(op, o.name): i + int(shifted and ir.spec_of(op).code > after) for i, (op, o) in enumerate(operands)}
    for op, o in operands:
        seed = seeds[(op, o.name)]
        if o.type != "asset" or op in BLOCK_OPS:
            continue
        identity = asset_name(op, o).identity
        if o.ref == "picture" and o.name == "mask" and (op, o.name) not in MASKS:
            out.append(_mask(identity, seed))
        elif o.ref == "picture":
            cls = next((c for p, c in PICTURE_CLASS.items() if op.startswith(p)), "fx")
            size = seeds[SAME_SIZE.get((op, o.name), (op, o.name))]
            if (op, o.name) in MASKS:
                out.append(_canvas_mask(identity, cls))
            else:
                out += _chain(identity, cls, seed) if op == "BG_SET" else [_still(identity, cls, seed, size)]
        elif o.ref == "sound" and op == "MUS_PLAY":
            out.append(_stream(identity, "music", seed, OTHER_RATE))
        elif o.ref == "sound":
            out += _clips(identity, "se" if op == "SE_PLAY" else "voice", seed, stereo=op == "SE_PLAY")
        elif o.ref == "movie":
            audio = f"{identity}:audio"
            out += [_stream(audio, "movie", seed), _movie(identity, audio)]
        elif o.ref == "track":
            out.append(_track(identity))
        elif o.ref == "menu":
            out.append(_menu(identity))
    wide = texture.encode(texture.place([_picture(len(operands) + int(shifted), WIDE_W, 30)], Fraction(1)))
    out.append(pk.Asset(WIDE, "obj", "picture", lambda ids: wide.blob()))
    return out


def _operand(op: str, name: str) -> g.Operand:
    return next(o for o in ir.spec_of(op).fixed if o.name == name)


def _still(identity: str, cls: str, seed: int, size: int) -> pk.Asset:
    """A still picture coloured by `seed`, 40 + `size` source pixels wide (its alpha depends on its size alone)."""
    pic = texture.encode(texture.place([_picture(seed, 40 + size, 30)], Fraction(1)))
    return pk.Asset(identity, cls, "picture", lambda ids: pic.blob())


def _mask(identity: str, seed: int) -> pk.Asset:
    """An I8 mask (render.md section 3.3: the renderer draws masks as I8): a grey ramp varied by `seed`."""
    y, x = np.mgrid[0:30, 0 : 40 + seed]
    grey = ((x * 4 + y + seed * 9) % 256).astype(np.uint8)
    pic = texture.encode(texture.place([grey], Fraction(1), mask=True))
    return pk.Asset(identity, "fx", "picture", lambda ids: pic.blob())


def _chain(identity: str, cls: str, seed: int) -> list[pk.Asset]:
    """A picture with a variant chain: its half follows the stored picture (the next id, ruling LR-83)."""
    big, half = texture.chain([_picture(seed, 300, 140)], [Fraction(1), Fraction(1, 2)])
    small = variant_key(identity, 1)
    return [
        pk.Asset(identity, cls, "picture", lambda ids: big.blob()),
        pk.Asset(small, cls, "picture", lambda ids: half.blob(), follows=identity),
    ]


def _clips(identity: str, cls: str, seed: int, *, stereo: bool) -> list[pk.Asset]:
    """A looping clip (a stereo pair: its right channel's clip as its partner)."""
    lt, rt = _tone(0.3, 300 + seed), _tone(0.3, 450 + seed)
    left = records.clip(lt, RATE, loop_start=1000, duration_us=_length_us(len(lt), RATE))
    if not stereo:
        return [pk.Asset(identity, cls, "clip", left.blob)]
    right = records.clip(rt, RATE, loop_start=1000, duration_us=_length_us(len(rt), RATE))
    partner = f"clip-r::{identity}"
    return [
        pk.Asset(identity, cls, "clip", lambda ids: left.blob(ids, partner)),
        pk.Asset(partner, cls, "clip", right.blob),
    ]


def _stream(identity: str, cls: str, seed: int, rate: int = RATE) -> pk.Asset:
    tone = np.array(_tone(0.5, 220 + seed, rate), dtype=np.int16)[:, None]
    blob = mp3.encode(tone, rate, (0, len(tone)), duration_us=_length_us(len(tone), rate)).blob()
    return pk.Asset(identity, cls, "stream", lambda ids: blob)


def _frames(count: int) -> Iterator[bytes]:
    """4:2:0 frames of the screen's size: a grey ramp with a bright bar moving across it."""
    w, h = movie.W, movie.H
    ramp = np.tile(np.linspace(32, 160, w).astype(np.uint8), (h, 1))
    chroma = bytes([128]) * (w * h // 2)
    for k in range(count):
        y = ramp.copy()
        y[:, (k * 24) % w : (k * 24) % w + 16] = 235
        yield y.tobytes() + chroma


def _movie(identity: str, audio: str, duration_us: int = MOVIE_FRAMES * 1_000_000 // MOVIE_FPS) -> pk.Asset:
    """The synthetic movie, playing `duration_us` (its frames / rate unless a scenario gives its container another)."""
    fps, count = (MOVIE_FPS, 1), MOVIE_FRAMES
    with tempfile.TemporaryDirectory(prefix="utsusemi-synthetic-") as tmp:
        source = Path(tmp) / "movie.y4m"
        movie.y4m(source, _frames(count), fps)
        psmf = movie.encode(source, fps, count).psmf
    return pk.Asset(identity, "movie", "movie", lambda ids: records.movie(psmf, count, fps, 0, audio, ids, duration_us))


def _track(identity: str) -> pk.Asset:
    keys = (
        records.Keyframe(0, 0, 0, 1 << 16, 256, 0, LINEAR),
        records.Keyframe(500, 16 * 40, 16 * 8, 1 << 15, 128, 4500, EASE),
    )
    return pk.Asset(identity, "fx", "track", lambda ids: records.track(keys, 0x1F, 0, ids))


def _menu(identity: str) -> pk.Asset:
    buttons = (records.Button(0, 1, 100, 60), records.Button(1, 2, 100, 120))
    return pk.Asset(identity, "ui", "menu", lambda ids: records.menu(buttons))


def _pages() -> tuple[bc.Page, ...]:
    plate = (bc.Glyph("latin", "body", ord("A"), 0, 0), bc.Glyph("latin", "body", ord("y"), 11, 0))
    text = tuple(bc.Glyph("latin", "body", ord(c), 9 * i, 20) for i, c in enumerate("Synthetic"))
    jp = (bc.Glyph("cjk", "body", 0x3042, 0, 18), bc.Glyph("cjk", "small", 0x3044, 16, 18, 1))
    return (
        bc.Page(PAGE_IDS[0], "adv", "en", text, speaker=plate),
        bc.Page(PAGE_IDS[1], "nvl", "jp", jp),
        *choice_pages(),
    )


def choice_pages() -> tuple[bc.Page, ...]:
    """The CHOICE's option pages (CHOICE_IDS): one line of our words each, choice style."""
    return tuple(
        bc.Page(i, "choice", "en", tuple(bc.Glyph("latin", "body", ord(c), 9 * k, 20) for k, c in enumerate(word)))
        for i, word in zip(CHOICE_IDS, ("Yes", "No"), strict=True)
    )


def seen_of(u: ir.Unit, folded: tuple[tuple[int, int], ...] = ()) -> bc.Seen:
    """A unit's seen flags as the front end gives them: one per op's source offset, read before its op, and the
    `folded` ones (source offset, body index) that run no op (`bytecode.Seen`)."""
    reads = sorted([(o.src, i) for i, o in enumerate(u.body) if isinstance(o, ir.Op) and o.src is not None] + [*folded])
    return bc.Seen(
        tuple(sorted({src for src, _ in reads})), tuple((src, i) for src, i in sorted(reads, key=lambda r: r[1]))
    )


def reading_ms(nbytes: int) -> int:
    """The time to read `nbytes` at the preload plan's throughput (`converter.ir.params.preload_mib_s`), whole ms up."""
    rate = Fraction(str(params.CONVERTER_IR_PARAMS_PRELOAD_MIB_S)) * (1 << 20) / 1000
    return ceil(nbytes / rate)


def with_preloads(units: tuple[pk.UnitIn, ...], sizes: Mapping[str, int]) -> tuple[pk.UnitIn, ...]:
    """The units with a `PRELOAD` of the callee's block (pinned until used) before each `CALL`, its deadline the
    block's reading time (`reading_ms`); the seen reads before the `CALL` stay before the `PRELOAD`."""
    out = []
    for u in units:
        body: list[ir.Item] = []
        moved: list[int] = []  # each old body index's new one
        for it in u.unit.body:
            moved.append(len(body))
            if isinstance(it, ir.Op) and it.name == "CALL" and isinstance(it["unit"], ir.UnitRef):
                name = it["unit"].name
                body.append(
                    ir.op(
                        "PRELOAD",
                        None,
                        asset=ir.AssetRef(ir.unit_block(name)),
                        deadline=reading_ms(sizes[name]),
                        flags=int(g.PreloadFlags.PIN_UNTIL_USED),
                    )
                )
            body.append(it)
        moved.append(len(body))
        reads = tuple((src, moved[at]) for src, at in u.seen.reads)
        unit = ir.Unit(u.unit.name, u.unit.revision, tuple(body), u.unit.pairs, u.unit.variants)
        out.append(pk.UnitIn(unit, u.pages, bc.Seen(u.seen.sites, reads)))
    return tuple(out)


def script() -> pk.Script:
    """The synthetic script: the every-op unit (one command it folds read before its last label), its new-game root,
    and the unit it calls, whose `RET` returns to it, a `PRELOAD` of the callee's block placed before the `CALL`
    (`with_preloads`, at the blocks' fixed point)."""
    callee = ir.Unit(CALLEE, REVISION, (ir.op("RET", 0),))
    main = every_op_unit(asset=_package_asset)
    end = next(i for i, it in enumerate(main.body) if isinstance(it, ir.Label))
    units = (
        pk.UnitIn(main, _pages(), seen_of(main, ((FOLDED, end),))),
        pk.UnitIn(callee, (), seen_of(callee)),
    )
    curves = (sample(EASE, lambda u: u * u * (3 - 2 * u)), sample(LINEAR, lambda u: u))
    auto = tuple(9000 * (8 - w) for w in range(gf.SCRIPT_HEADER_AUTO_TABLE_ENTRIES))
    speeds = ((30000, 150000, 400000), (15000, 150000, 300000), (0, 0, 0))
    chars = ("character:a", "character:b")
    pool = params.BUDGET_POOL_BLOCKS  # the PSP's pool, which the package plan's working-set check assumes too
    preloads = lambda sizes: with_preloads(units, sizes)  # noqa: E731
    return pk.Script(units, curves, chars, auto, speeds, 2, pool, preloads=preloads, entry=main.name)


def strings(units: tuple[pk.UnitIn, ...]) -> bytes:
    """The save list's strings of the units' SAVE_INFO ops that set a text: ours, the kind's name and a letter that is
    not ASCII (`savestrings`)."""
    return savestrings.block(
        (u.unit.file_hash, [(src, f"Synth{chr(0xE9)}tic {kind.name.lower()}") for src, kind in _texts_set(u.unit)])
        for u in units
    )


def _texts_set(u: ir.Unit) -> list[tuple[int, g.SaveInfo]]:
    """A unit's SAVE_INFO ops that set a text: (source offset, kind)."""
    return [
        (o.src, g.SaveInfo(o["kind"]))
        for o in u.ops()
        if o.name == "SAVE_INFO" and o.src is not None and isinstance(o["kind"], int) and o["kind"] != g.SaveInfo.DATE
    ]


def interface() -> tuple[bytes, list[bytes]]:
    """The interface layout and its pieces: an invented ADV frame and NVL backdrop, opaque (their alpha border cut off),
    relaid as the copy's art is (each with a stretch band)."""

    def opaque(seed: int, w: int, h: int) -> np.ndarray:
        rgba = _picture(seed, w + 8, h + 8)[4:-4, 4:-4].copy()
        rgba[..., 3] = 255
        return rgba

    text = (0xFF102030, 0xFFE0F0FF)  # dark text, a light shadow: as the copy's art takes them
    return uiart.assets(
        {"adv_frame": (opaque(5, 600, 140), (30, 90), text), "nvl_frame": (opaque(6, 600, 400), (40, 200), text)}
    )


def build(fonts: dict[Face, Path], shifted: bool = False) -> pk.Package:
    """The synthetic package (see the module text), with the interface text block (the characters named by their
    identities) and the save list's strings; `shifted` with the second picture set (SHIFTED_AFTER)."""
    from ..psp import target as tg
    from ..psp import textlist

    s = script()
    f, texts, _ = text(fonts, tg.PspTarget(fonts), s.units, s.characters, textlist.fading(s.speeds))
    return pk.build(s, f, _assets(shifted), texts=texts, strings=strings(s.units), interface=pk.Interface(*interface()))
