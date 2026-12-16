# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (pictures, tones and text built from numbers, the pinned OFL faces).
"""The app smoke's package (docs/design/testing.md T-SMOKE; engine/tests/psp/app/): one package whose sessions run
every op of spec/bytecode.toml, the expected op trace of each session by `ir.timeline` (T-HOSTRUN's statement) and the
frames the test EBOOT compares with its CPU model. The sessions are T-HOSTRUN's scenarios (`hostrun`: text, scene,
effects, audio; their rule masks made the I8 masks the renderer draws, a fact the timeline does not read), a `frames`
unit of our own: the VM's ops, PRELOAD, a solid background, an additive colour filter and its end (the listed frames:
one colour each, which the EBOOT's CPU model computes), a swaying masked object and a voice stop; and a `preload` unit
whose pictures are all preloaded before their use (T-SMOKE's "no stall": the plan names it `nostall`). The wiring plan
runs the text, audio and effects scenarios again through the product's wiring (ui, video, fx: a choice, MENU's screen,
the backlog, a movie and the lights), its screens labelled from the package's interface text block (`psp.uitext`).

    python -m utsusemi.cli.appsmoke OUT     writes OUT/<class>00.usp, OUT/plan.txt (the sessions' units, the listed
                                            frames, the no-stall session), OUT/wire/plan.txt (the wiring plan) and
                                            OUT/expected.txt (per session the ops by the timeline:
                                            `<session> <op> <start us> <end us>`); OUT outside the repository
    python -m utsusemi.cli.appsmoke --check RESULT OUT   compares the EBOOT's trace (RESULT's `app.op=` lines) with
                                            OUT/expected.txt
"""

from __future__ import annotations

import dataclasses
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np

from ..common.repo import outside_repo
from ..gen import formats as gf
from ..gen import ops as g
from ..gen import params
from ..ir import model as ir
from ..psp import framelist, textlist, texture
from ..psp import pack as pk
from ..psp import target as tg
from ..psp.package import text
from . import hostrun as hr
from . import synthpkg

SOLID_RGB = (0x30, 0x50, 0x70)  # the solid background's colour
ADD_ARGB = 0xFF204060  # the additive filter's colour, 0xAARRGGBB as the bytecode has it
FULL = 256  # a level at its full scale
SAMPLE_US = 50_000  # a listed frame lies this far into the WAIT after the change it shows
# the pool floor the header claims: the PSP's pool, as the package plan claims it (the runtime's boot refuses a floor
# above the pool it gets: INV-MEM-4)
POOL_FLOOR_BLOCKS = params.BUDGET_POOL_BLOCKS


def _ident(name: str) -> str:
    return f"src:appsmoke/{name}:{hr.REV}"


MASK = _ident("mask")


def _mask() -> pk.Asset:
    """An I8 rule mask: a grey ramp (the renderer takes only I8 masks; render.md section 3.3 pass 1)."""
    y, x = np.mgrid[0:48, 0:64]
    grey = ((x * 4 + y) % 256).astype(np.uint8)
    pic = texture.encode(texture.place([grey], Fraction(1), mask=True))
    return pk.Asset(MASK, "fx", "picture", lambda ids: pic.blob())


def _solid(name: str = "solid", rgb: tuple[int, int, int] = SOLID_RGB) -> pk.Asset:
    """A background of one opaque colour over the whole canvas, stored at the canvas scale (drawn 1:1)."""
    rgba = np.zeros((g.CANVAS["source_height"], g.CANVAS["source_width"], 4), np.uint8)
    rgba[..., 0], rgba[..., 1], rgba[..., 2], rgba[..., 3] = (*rgb, 255)
    pic = texture.encode(texture.place([rgba], Fraction(g.CANVAS["scale_num"], g.CANVAS["scale_den"])))
    return pk.Asset(_ident(name), "bg", "picture", lambda ids: pic.blob())


def _sprite(name: str = "sprite", seed: int = 11) -> pk.Asset:
    pic = texture.encode(texture.place([synthpkg._picture(seed, 48, 32)], Fraction(1)))
    return pk.Asset(_ident(name), "obj", "picture", lambda ids: pic.blob())


def frames_scene() -> hr.Scene:
    """The `frames` unit: the camera, the VM's ops, the listed frames over a solid background and a filter, the ops
    no T-HOSTRUN scenario runs (PRELOAD, SWAY, OBJ_MASK, VOICE_STOP)."""
    s = hr.Scene([])
    s.assets.extend([_solid(), _sprite(), _mask()])
    solid = ir.AssetRef(_ident("solid"))
    b = hr.Body()
    b("CAMERA", y=0, scale=hr.ONE, time=0, curve=hr.LIN, flags=0)
    b("SET", dst=ir.Val(g.ValKind.LWORK, 1), src=ir.imm(5))
    b("CALC", dst=ir.Val(g.ValKind.LWORK, 2), op=int(g.Calc.ADD), a=ir.Val(g.ValKind.LWORK, 1), b=ir.imm(2))
    b("JUMP_IF", a=ir.Val(g.ValKind.LWORK, 2), cmp=int(g.Cmp.EQ), b=ir.imm(7), target=ir.LabelRef("taken"))
    b("WAIT", time=500, flags=0)  # never runs: the jump is taken
    b.items.append(ir.Label("taken"))
    b("JUMP", target=ir.LabelRef("on"))
    b.items.append(ir.Label("on"))
    b("RAND", dst=ir.Val(g.ValKind.LWORK, 3), n=ir.imm(10))
    b("CLOCK", dst=ir.Val(g.ValKind.LWORK, 4))
    b("PRELOAD", asset=solid, deadline=100, flags=int(g.PreloadFlags.PIN_UNTIL_USED))
    b("BG_FADE", asset=solid, time=0, curve=hr.LIN)
    b("WAIT", time=100, flags=0)  # listed frame 0: the solid colour
    b("FILTER", kind=int(g.Filter.ADD), color=ADD_ARGB, strength=FULL, time=0, curve=hr.LIN)
    b("WAIT", time=100, flags=0)  # listed frame 1: the filter over it
    b("FILTER_OFF", time=0, lead=0, tail=0)
    b("WAIT", time=100, flags=0)  # listed frame 2: the solid colour again
    sprite = hr.obj(0, "sprite")
    sprite["asset"] = ir.AssetRef(_ident("sprite"))
    b("OBJ_SET", **sprite)
    b("SWAY", obj=0, period=4, amplitude=2, speed=1, tick=50, ramp=0, unit=16)
    b("OBJ_MASK", obj=0, mask=ir.AssetRef(MASK), flags=0)
    b("VOICE_STOP", ch=0)
    b("WAIT", time=60, flags=0)
    b("END")
    s.units.append((b.unit("frames"), ()))
    return s


def preload_scene() -> hr.Scene:
    """The `preload` unit: every picture it shows, none of which an earlier session showed, preloaded and landed before
    its use, and the unit blocks of the units it calls: `preload-mid`'s by a PRELOAD, and `preload-leaf`'s, which
    `preload-mid` calls at its first op, read for `preload-mid`'s level by a PRELOAD_FOR (ruling LR-188) and handed
    over at its CALL (a preload plan: no residency stall, T-SMOKE)."""
    s = hr.Scene([])
    s.assets.extend([_solid("solid-preload", (0x60, 0x40, 0x20)), _sprite("sprite-preload", 13)])
    solid = ir.AssetRef(_ident("solid-preload"))
    sprite = ir.AssetRef(_ident("sprite-preload"))
    pin = int(g.PreloadFlags.PIN_UNTIL_USED)
    b = hr.Body()
    b("PRELOAD", asset=solid, deadline=200, flags=pin)
    b("PRELOAD", asset=sprite, deadline=200, flags=pin)
    b("PRELOAD_FOR", asset=ir.AssetRef(ir.unit_block("preload-leaf")), unit=ir.UnitRef("preload-mid"), deadline=200)
    b("PRELOAD", asset=ir.AssetRef(ir.unit_block("preload-mid")), deadline=200, flags=pin)
    b("WAIT", time=300, flags=0)  # the reads land meanwhile
    b("BG_FADE", asset=solid, time=0, curve=hr.LIN)
    o = hr.obj(0, "sprite")
    o["asset"] = sprite
    b("OBJ_SET", **o)
    b("WAIT", time=100, flags=0)
    b("CALL", unit=ir.UnitRef("preload-mid"))
    b("WAIT", time=50, flags=0)
    b("END")
    mid = hr.Body()
    mid("CALL", unit=ir.UnitRef("preload-leaf"))
    mid("RET")
    leaf = hr.Body()
    leaf("WAIT", time=50, flags=0)
    leaf("RET")
    s.units.extend([(b.unit("preload"), ()), (mid.unit("preload-mid"), ()), (leaf.unit("preload-leaf"), ())])
    return s


def _with(op: ir.Item, name: str, value: ir.Value) -> tuple[ir.Value, ...]:
    """`op`'s operands with operand `name` set to `value`."""
    assert isinstance(op, ir.Op)
    k = [o.name for o in ir.spec_of(op.name).fixed].index(name)
    return (*op.args[:k], value, *op.args[k + 1 :])


def _masks_i8(scene: hr.Scene) -> hr.Scene:
    """The scenario with every rule mask and rain mask the I8 mask (the timeline reads none of them)."""
    units = []
    for u, pages in scene.units:
        body = tuple(
            dataclasses.replace(it, args=_with(it, "mask", ir.AssetRef(MASK)))
            if isinstance(it, ir.Op) and it.name in ("COMMIT_RULE", "BG_RULE", "RAIN")
            else it
            for it in u.body
        )
        units.append((dataclasses.replace(u, body=body), pages))
    return dataclasses.replace(scene, units=units)


SCENARIOS = ("text", "scene", "effects", "audio")  # T-HOSTRUN's, sessions 1 ... 4
NOSTALL = 1 + len(SCENARIOS)  # the preload session's index
WIRING = ("text", "audio", "effects")  # the wiring plan's sessions: the backlog; a choice, a menu, a movie; the lights


def sessions() -> list[hr.Scene]:
    """The sessions in the order the EBOOT runs them."""
    return [frames_scene()] + [_masks_i8(hr.SCENES[name]()) for name in SCENARIOS] + [preload_scene()]


def build(out: Path) -> None:
    """Writes the package, the plan and the expected traces into `out` (outside the repository)."""
    out = outside_repo(out)
    scenes = sessions()
    units = tuple(pk.UnitIn(u, pages, synthpkg.seen_of(u)) for s in scenes for u, pages in s.units)
    entry = scenes[0].units[0][0].name  # the first session's root: the new-game root (the plan names every root)
    script = pk.Script(units, hr.curves(), ("character:a",), hr.AUTO, hr.SPEEDS, 2, POOL_FLOOR_BLOCKS, entry=entry)
    assets: dict[str, pk.Asset] = {MASK: _mask()}
    for s in scenes:
        for a in s.assets:
            assets.setdefault(a.identity, a)  # the scenarios share two backgrounds of one content
    fonts = tg.verified_fonts()
    f, texts, pages = text(fonts, tg.PspTarget(fonts), units, script.characters, textlist.fading(script.speeds))
    # the scenarios' small pages: each unit's text, with no render beside it, within one display list (`psp.framelist`)
    alone = {u.unit.name: ((0, 0, 0), (0, 0, 0)) for u in units}
    listed = framelist.check(alone, pages, framelist.list_lines(u.unit for u in units))
    assert not listed.over, framelist.failures(listed)
    package = pk.build(script, f, list(assets.values()), texts=texts)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in package.stamped(bytes(range(16))).items():
        (out / name).write_bytes(data)
    plan: list[str] = []
    expected: list[str] = []
    roots: list[str] = []  # each session's `session <unit>` line
    for k, s in enumerate(scenes):
        root = ir.unit_block(s.units[0][0].name)
        block = next(i for i, ident in package.identities.items() if ident == root)
        roots.append(f"session {(block & ((1 << gf.KEY_ASSET_INDEX_BITS) - 1)) - 1}")
        plan.append(roots[-1])
        ops = hr.expected(s)
        expected += [f"{k} {op} {start} {end}" for op, start, end in ops]
        if k == 0:
            plan += _frames(ops)
    plan.append(f"nostall {NOSTALL}")
    (out / "plan.txt").write_text("\n".join(plan) + "\n", encoding="ascii")
    (out / "expected.txt").write_text("\n".join(expected) + "\n", encoding="ascii")
    wire = ["mode wiring"] + [roots[1 + SCENARIOS.index(name)] for name in WIRING]
    (out / "wire").mkdir(exist_ok=True)
    (out / "wire" / "plan.txt").write_text("\n".join(wire) + "\n", encoding="ascii")


def _abgr(argb: int) -> int:
    return (argb & 0xFF00FF00) | (argb & 0xFF) << 16 | (argb >> 16 & 0xFF)


def _frames(ops: list[tuple[str, int, int]]) -> list[str]:
    """The listed frames of the `frames` session: a time inside each WAIT after a change, and the CPU model's input
    (`fill <abgr>`: one colour; `filter <kind> <abgr> <level> <base abgr>`: fx/model.c's filter over one colour)."""
    base = SOLID_RGB[0] | SOLID_RGB[1] << 8 | SOLID_RGB[2] << 16
    waits = [start for op, start, _ in ops if op == "WAIT"]
    models = [
        f"fill {base:08x}",
        f"filter {int(g.Filter.ADD)} {_abgr(ADD_ARGB):08x} {FULL} {base:08x}",
        f"fill {base:08x}",
    ]
    return [f"frame 0 {t + SAMPLE_US} {m}" for t, m in zip(waits, models, strict=False)]


def check(result: Path, out: Path) -> int:
    """The EBOOT's trace against the timeline's, session by session (VM ops apart, as T-HOSTRUN compares them)."""
    want = [line.split() for line in (out / "expected.txt").read_text(encoding="ascii").splitlines() if line]
    got = []
    for line in result.read_text(encoding="ascii").splitlines():
        if line.startswith("app.op="):
            k, _unit, _pc, op, start, end = line.removeprefix("app.op=").split()
            if op not in hr.VM_OPS:
                got.append([k, op, start, end])
    for n, (a, b) in enumerate(zip(got, want, strict=False)):
        if a != b:
            print(f"appsmoke: op {n}: the EBOOT ran {' '.join(a)}, the timeline {' '.join(b)}")
            return 1
    if len(got) != len(want):
        print(f"appsmoke: the EBOOT ran {len(got)} ops, the timeline {len(want)}")
        return 1
    ran = {line.split()[3] for line in result.read_text(encoding="ascii").splitlines() if line.startswith("app.op=")}
    missing = sorted({c.SPEC.name for c in g.OPS.values()} - ran)
    if missing:
        print(f"appsmoke: ops that never ran: {' '.join(missing)}")
        return 1
    sessions = len({w[0] for w in want})
    print(f"appsmoke: the trace equals the timeline's, {len(got)} ops in {sessions} sessions; every op ran")
    return 0


def main(argv: list[str]) -> int:
    """`OUT` builds, `--check RESULT OUT` compares (see the module text); 2 on other arguments."""
    if len(argv) == 3 and argv[0] == "--check":
        return check(Path(argv[1]), Path(argv[2]))
    if len(argv) == 1:
        build(Path(argv[0]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
