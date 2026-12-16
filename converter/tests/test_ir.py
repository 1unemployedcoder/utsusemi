# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The IR model (utsusemi.ir.model): ops built and checked against the generated op table, units and their
rules, site keys, the JSON round trip of inspection dumps; FNV-1a 64 (utsusemi.common)."""

from __future__ import annotations

import re
import tomllib
from fractions import Fraction
from typing import Any

import pytest

from utsusemi.common import REPO_ROOT, fnv1a64
from utsusemi.gen import ops as g
from utsusemi.ir import model as m
from utsusemi.ir.target import Costs, Face, GlyphBox, LineMetrics, Size, TargetFacts, Tiles
from utsusemi.psp.target import PspTarget, psp_costs

REV = "0123456789abcdef"
_W = {
    "open_yields": 0,
    "fade": 0,
    "lead": 0,
    "tail": 0,
    "show_fade": 0,
    "show_lead": 0,
    "show_tail": 0,
    "options_fade": 0,
    "options_lead": 0,
    "options_tail": 0,
    "close_hold": 0,
    "close_tail": 0,
}  # CHOICE's windows


def _obj_set(src: int | None = 0x40, asset: m.AssetRef | None = None, staged: int = g.ObjFlags.STAGED) -> m.Op:
    return m.op(
        "OBJ_SET",
        src,
        obj=3,
        asset=asset or m.AssetRef("src:pics/a:0123456789abcdef"),
        x=16 * 240,
        y=-16 * 8,
        scale=0x10000,
        angle=-4500,
        origin_x=0,
        origin_y=0,
        opacity=256,
        key=0x0105,
        blend=g.Blend.ALPHA,
        fade=300,
        flags=staged,
        stop=0,
        stop_new=0,
        free=0,
        start=0,
    )


def test_fnv1a64_reference_values() -> None:
    assert fnv1a64(b"") == 0xCBF29CE484222325
    assert fnv1a64(b"a") == 0xAF63DC4C8601EC8C
    assert fnv1a64(b"foobar") == 0x85944171F73967E8


def test_op_built_by_operand_names_in_spec_order() -> None:
    o = _obj_set()
    assert o.name == "OBJ_SET" and o.src == 0x40
    assert [x.name for x in o.spec.fixed] == [
        "obj", "asset", "x", "y", "scale", "angle", "origin_x", "origin_y", "opacity", "key", "blend", "fade", "flags",
        "stop", "stop_new", "free", "start",
    ]  # fmt: skip
    assert o["x"] == 3840 and o["angle"] == -4500
    assert list(o.symbols()) == [m.AssetRef("src:pics/a:0123456789abcdef")]


@pytest.mark.parametrize(
    ("build", "reason"),
    [
        (lambda: m.op("OBJ_FOO"), "unknown op"),
        (lambda: m.op("WAIT", time=5), "missing"),
        (lambda: m.op("WAIT", time=5, flags=0, extra=1), "unknown operands"),
        (lambda: m.op("BG_SET", asset=7), "not a AssetRef"),
        (lambda: m.op("JUMP", target=3), "not a LabelRef"),
        (lambda: m.op("CALL", unit="lib", mode=0), "not a UnitRef"),  # type: ignore[arg-type]
        (lambda: m.op("COMMIT_FADE", time=300, curve=1, clear_below=0, frees=0, lead=0), "not a CurveRef"),
        (lambda: m.op("WINDOW_STYLE", style=2, fade=0, lead=0, tail=0, hold=0), "outside its type enum:window"),
        (lambda: m.op("MODE", mode=9, value=1, hold=0), "outside its type enum:mode"),
        (lambda: m.op("WAIT", time=5, flags=8), "outside its type flags:wait_flags"),  # 0x1, 0x2, 0x4 defined
        (lambda: m.op("OBJ_REMOVE", obj=63, fade=0, flags=0, stop=0, stop_new=0, free=0), "outside its type target"),
        (lambda: m.op("TINT", target=g.Target.BACKGROUND, level=257, time=0, curve=m.CurveRef("c")), "level"),
        (lambda: m.op("WAIT", time=-1, flags=0), "outside its type ms"),
        (lambda: m.op("SET", dst=m.imm(1), src=m.imm(2)), "not a writable variable"),
        (lambda: m.op("SET", dst=m.Val(g.ValKind.LFLAG, 2048), src=m.imm(1)), "index 2048"),
        (lambda: m.op("SET", dst=m.Val(g.ValKind.REG, 0), src=m.imm(1 << 28)), "28-bit payload"),
        (lambda: m.op("SET", dst=m.Val(g.ValKind.REG, 0), src=m.Val(g.ValKind.SYS, 9)), "system value"),
        (lambda: m.op("CHOICE", dst=m.Val(g.ValKind.LWORK, 0), **_W, count=3, options=(m.TextRef("a"),)), "count"),
        (lambda: m.op("CHOICE", dst=m.Val(g.ValKind.LWORK, 0), **_W, count=1, options=(1,)), "not a tuple of text"),  # type: ignore[arg-type]
    ],
)
def test_op_refused(build: object, reason: str) -> None:
    with pytest.raises(m.IrError, match=reason):
        build()  # type: ignore[operator]


def test_operand_types_come_from_the_spec() -> None:
    spec = tomllib.loads((REPO_ROOT / "spec" / "bytecode.toml").read_text(encoding="utf-8"))
    for raw in spec["op"]:
        gen = m.spec_of(raw["name"])
        fixed = [o for o in raw["operands"] if o["type"] != "list"]
        assert [(o.name, o.type) for o in gen.fixed] == [(o["name"], o["type"]) for o in fixed]
        lists = [o for o in raw["operands"] if o["type"] == "list"]
        assert gen.list_type == (lists[0]["of"] if lists else "")


def test_site_kinds_are_the_formats_spec() -> None:
    spec = tomllib.loads((REPO_ROOT / "spec" / "formats.toml").read_text(encoding="utf-8"))
    doc = next(f["doc"] for f in spec["key"]["site"]["fields"] if f["name"] == "kind")
    listed = {
        name: int(n) for n, names in re.findall(r"(\d) ([A-Z_]+(?: or [A-Z_]+)*)", doc) for name in names.split(" or ")
    }
    assert listed == dict(m.SITE_KINDS)


def _unit(body: tuple[m.Item, ...]) -> m.Unit:
    return m.Unit("synthetic_scene", REV, body)


def test_unit_site_keys_curves_and_batches() -> None:
    curve = m.CurveRef("synthetic:curve:1")
    msg = m.op("MSG", 0x10, reveal_end=m.imm(4), voice=None, auto_bytes=12, flags=g.MsgFlags.WAIT, pages=1)
    fade = m.op("COMMIT_FADE", 0x20, time=500, curve=curve, clear_below=0, frees=0, lead=0)
    u = _unit(
        (
            m.Label("top"),
            _obj_set(),
            msg,
            m.Batch(fade),
            m.op("JUMP", 0x30, target=m.LabelRef("top")),
        )
    )
    assert u.file_hash == fnv1a64(b"synthetic_scene")
    assert u.site_key(msg) == m.SiteKey(u.file_hash, REV, 0x10, 1)
    assert u.site_key(fade) is None
    assert u.curves() == (curve,)
    assert [o.name for o in u.ops()] == ["OBJ_SET", "MSG", "COMMIT_FADE", "JUMP"]


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ((m.Label("a"), m.Label("a")), "labels defined twice"),
        ((m.op("JUMP", 1, target=m.LabelRef("nowhere")),), "undefined label"),
        ((m.op("WAIT_CLICK"),), "without its source offset"),
        ((m.op("CALL", unit=m.UnitRef("x"), mode=0),), "without its source offset"),
        ((m.op("WAIT", 8, time=1, flags=0), m.op("WAIT_CLICK", 8)), "two ops with a site"),
        ((m.op("WAIT_CLICK", 9), m.op("WAIT_CLICK", 9)), "two ops with a site"),
        # INV-SCR-5: the runtime finds a site by its source offset alone, a CALL's (kind 7) and a SAVE_INFO's too
        (
            (
                m.op("MSG", 7, pages=1, reveal_end=m.imm(0), voice=None, auto_bytes=0, flags=0),
                m.op("CALL", 7, unit=m.UnitRef("x"), mode=0),
            ),
            "two ops with a site",
        ),
        ((m.op("SAVE_INFO", 6, kind=0, value=0), m.op("WAIT_CLICK", 6)), "two ops with a site"),
        # a BACKLOG_ADD keys its line as a message does (kind 1, ruling LR-53): each from its own command (LR-55)
        ((m.op("BACKLOG_ADD", 5, page=m.TextRef("t")), m.op("WAIT_CLICK", 5)), "two ops with a site"),
    ],
)
def test_unit_rules(body: tuple[m.Item, ...], reason: str) -> None:
    with pytest.raises(m.IrError, match=reason):
        _unit(body)


def test_batch_slots() -> None:
    fade = m.op("COMMIT_FADE", 1, time=0, curve=m.CurveRef("c"), clear_below=0, frees=0, lead=0)
    with pytest.raises(m.IrError, match="commits with"):
        m.Batch(m.op("WAIT", 1, time=0, flags=0))
    with pytest.raises(m.IrError, match="staged CAMERA"):
        m.Batch(fade, camera=m.op("CAMERA", y=0, scale=0x10000, time=0, curve=m.CurveRef("c"), flags=0))
    assert [o.name for o in m.Batch(fade).ops()] == ["COMMIT_FADE"]


def test_json_round_trip() -> None:
    u = _unit(
        (
            m.Label("l0"),
            _obj_set(),
            m.op("SET", 4, dst=m.Val(g.ValKind.LFLAG, 7), src=m.Val(g.ValKind.SYS, g.SysVal.SKIPPING)),
            m.op("CALL", 5, unit=m.UnitRef("library_scene"), mode=0),
            m.op("CHOICE", 6, dst=m.Val(g.ValKind.LWORK, 0), **_W, count=2, options=(m.TextRef("t1"), m.TextRef("t2"))),
            m.Batch(
                m.op(
                    "COMMIT_RULE",
                    7,
                    mask=m.AssetRef("src:masks/m:00"),
                    time=900,
                    curve=m.CurveRef("c4"),
                    soft=0,
                    clear_below=0,
                    frees=0,
                    lead=0,
                ),
            ),
            m.op("JUMP_IF", 8, a=m.Val(g.ValKind.LWORK, 0), cmp=g.Cmp.EQ, b=m.imm(1), target=m.LabelRef("l0")),
        )
    )
    doc = m.to_json(u)
    back = m.from_json(doc)
    assert back == u and m.to_json(back) == doc
    doc2 = dict(doc, file_hash="0" * 16)
    with pytest.raises(m.IrError, match="file hash"):
        m.from_json(doc2)


class _Facts:
    """A target with a fixed advance, as the layout tests will use (synthetic)."""

    def has_glyph(self, face: Face, code_point: int) -> bool:
        return code_point < 0x80

    def glyph_advance(self, face: Face, size: Size, code_point: int) -> int:
        return 7 * 64

    def glyph_box(self, face: Face, size: Size, code_point: int) -> GlyphBox:
        return GlyphBox(0, -10 * 64, 6 * 64, 3 * 64)

    def kerning(self, face: Face, size: Size, left: int, right: int) -> int:
        return 0

    def line_metrics(self, face: Face, size: Size) -> LineMetrics:
        return LineMetrics(12 * 64, 3 * 64, 18 * 64)

    def screen(self) -> tuple[int, int]:
        return 480, 272

    def tiles(self) -> Tiles:
        return Tiles(65536, 126)

    def costs(self) -> Costs:
        return psp_costs()

    def stored_crop(
        self, alpha: Any, scale: Fraction, anchor: tuple[int, int], region: tuple[int, int, int, int] | None
    ) -> tuple[int, int, int, int]:
        return PspTarget({}).stored_crop(alpha, scale, anchor, region)

    def frame_col(self, origin_px: int, scale: Fraction) -> int:
        return PspTarget({}).frame_col(origin_px, scale)


def test_target_facts_is_a_structural_protocol() -> None:
    facts: TargetFacts = _Facts()
    assert facts.glyph_advance("latin", "body", 0x41) == 448
