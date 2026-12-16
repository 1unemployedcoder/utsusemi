# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (made-up words, the fixed-advance target of test_layout).
"""Every message's page on every path (ruling LR-245, lane LAYSKIP): the layout follows a unit's jumps, so a message
on a branch only skip mode takes (a `JUMP_IF` on the system value `skipping`) starts from the page that branch shows,
not from the body order's; a blank NVL row past the page's end starts the next message's page; and the converter's
check (`ir.pageflow.check`) walks every path of a laid-out unit, both sides of every branch, with the runtime's text
state and fails a message that shows no page, types past its page, types below what is shown, or meets its page in
a state that differs by the path."""

from __future__ import annotations

from test_layout import FACTS, FH, REV, _msg, _texts, _unit
from utsusemi.gen import ops as g
from utsusemi.ir import layout as lay
from utsusemi.ir import linebreak as lb
from utsusemi.ir import model as m
from utsusemi.ir import pageflow as pf
from utsusemi.ir import text as tx

NVL = m.op("WINDOW_STYLE", 0x10, style=g.Window.NVL, fade=0, lead=0, tail=0, hold=0)
SKIPPING = m.Val(g.ValKind.SYS, int(g.SysVal.SKIPPING))


def _skip_jump(src: int, label: str) -> m.Op:
    """The original's branch taken only while skipping (`JUMP_IF skipping != 0`)."""
    return m.op("JUMP_IF", src, a=SKIPPING, cmp=int(g.Cmp.NE), b=m.imm(0), target=m.LabelRef(label))


def _jump(label: str) -> m.Op:
    return m.op("JUMP", None, target=m.LabelRef(label))


def _names(ul: lay.UnitLayout) -> list[str]:
    return [f"{o.name}:{o.src:#x}" if o.src is not None else o.name for o in ul.unit.ops()]


def _glyphs(ul: lay.UnitLayout) -> dict[str, int]:
    return {p.id: len(p.glyphs) for p in ul.pages}


def _skip_only_unit() -> tuple[m.Unit, tx.Texts]:
    """The shape of record 461's site: an ADV page, the NVL style, a branch taken only while skipping over the reading
    branch's NVL page (which jumps past the skip branch) to the skip branch's own message."""
    u = _unit(
        _msg(0x8),
        NVL,
        _skip_jump(0x14, "Lskip"),
        _msg(0x20),
        _msg(0x28),
        _jump("Lend"),
        m.Label("Lskip"),
        _msg(0x30),
        m.Label("Lend"),
        m.op("END", 0x40),
    )
    return u, _texts(s8="Before the style.", s20="Read one.", s28="Read two.", s30="Skipped.")


def test_a_message_only_skip_mode_reaches_starts_the_page_its_branch_shows() -> None:
    """Record 461 (US_E_VM_BAD_OP in 15 skip-mode sessions): the skip branch's message continued, in body order, the
    reading branch's NVL page, which the skip branch never shows; on its path the bound page was the ADV page before the
    style change, so it typed past that page's end. Its branch shows no page since the style change: it opens
    its own."""
    u, texts = _skip_only_unit()
    ul = lay.layout_unit(u, texts, [], FACTS)  # INV-CONV-6
    names = _names(ul)
    at = names.index("MSG:0x30")
    assert names[at - 1] == "PAGE:0x30", f"the skip branch's message shows no page of its own: {names}"
    msg = next(o for o in ul.unit.ops() if o.name == "MSG" and o.src == 0x30)
    page = [o for o in ul.unit.ops() if o.name == "PAGE"][-1]["page"]
    assert isinstance(page, m.TextRef)
    assert msg["reveal_end"] == m.imm(_glyphs(ul)[page.unit]) == m.imm(len("Skipped."))
    # its path brought no page (the style change closed it): starting one changes nothing that path shows
    assert ul.pending == () and "flow.page_by_path" not in ul.counts
    # the reading branch is laid out as before: one NVL page accumulating both messages
    assert names[names.index("MSG:0x20") - 1] == "PAGE:0x20" and names[names.index("MSG:0x28") - 1] == "MSG:0x20"
    assert pf.check(ul.unit, _glyphs(ul)) == []


def test_the_check_finds_the_body_order_layout_of_the_skip_branch() -> None:
    """Seed: the body-order layout this lane replaced (the skip branch's message continuing the reading branch's page,
    no PAGE of its own) is what the check fails, on the skip path only, for the claimed reason."""
    u, texts = _skip_only_unit()
    ul = lay.layout_unit(u, texts, [], FACTS)
    body = [it for it in ul.unit.body if not (isinstance(it, m.Op) and it.name == "PAGE" and it.src == 0x30)]
    reading = sum(len(t) - t.count(" ") for t in ("Read one.", "Read two."))
    body = [
        m.op("MSG", 0x30, reveal_end=m.imm(reading + 8), voice=None, auto_bytes=0, flags=it["flags"], pages=1)
        if isinstance(it, m.Op) and it.name == "MSG" and it.src == 0x30
        else it
        for it in body
    ]
    got = pf.check(m.Unit("u", ul.unit.revision, tuple(body)), _glyphs(ul))
    assert [(src, what.split(" (")[0]) for src, what in got] == [(0x30, "types past its page's end")], got


def test_a_blank_row_past_the_nvl_pages_end_starts_the_next_messages_page() -> None:
    """Record 461's second class (found by the check on the real package, the reading branch of the same unit): two
    line breaks after a full NVL page; the second blank row opened a page no PAGE showed, so the messages after it
    revealed on a page the runtime never bound (their text never appeared). The blank row now ends the page and the
    next message starts the next page with its PAGE."""
    lines = lb.WINDOWS["nvl"].lines
    msgs = [_msg(0x100 + 8 * k) for k in range(lines)]
    texts = _texts(**{f"s{0x100 + 8 * k:x}": f"Line {k}." for k in range(lines)}, s200="After the gap.")
    u = _unit(NVL, *msgs, _msg(0x200), m.op("END", 0x210))
    brk = [lay.Directive(lines + 1, 0x1F0, "line_break"), lay.Directive(lines + 1, 0x1F8, "line_break")]
    ul = lay.layout_unit(u, texts, brk, FACTS)  # INV-CONV-6
    names = _names(ul)
    assert names[names.index("MSG:0x200") - 1] == "PAGE:0x200", f"the message after the gap shows no page: {names}"
    after = next(o for o in ul.unit.ops() if o.src == 0x200 and o.name == "MSG")
    assert after["reveal_end"] == m.imm(len("Afterthegap.")) and after["pages"] == 1
    assert [len(p.glyphs) for p in ul.pages][1] == len("Afterthegap.")  # no blank row carried to the page's top
    assert ul.counts["nvl.blank_row_page"] == 1
    assert pf.check(ul.unit, _glyphs(ul)) == []


def test_a_merge_whose_paths_bring_different_pages_resets_the_page_at_its_next_message() -> None:
    """A label two paths reach with different pages (the skip branch's message and the reading branch's continue
    different NVL rows): the next message that would continue a page starts its own on every path, listed pending
    `page-by-path` and counted; one whose page a page break or a style change closes first is not (the paths agree
    again). INV-CONV-6."""
    texts = _texts(s20="One.", s28="Two.", s30="Skip.", s38="Both.", s48="Last.")
    u = _unit(
        NVL,
        _msg(0x20, g.MsgFlags.WAIT),
        _skip_jump(0x24, "Lskip"),
        _msg(0x28, g.MsgFlags.WAIT),
        _jump("Lend"),
        m.Label("Lskip"),
        _msg(0x30, g.MsgFlags.WAIT),
        m.Label("Lend"),
        _msg(0x38),
        m.op("END", 0x40),
    )
    ul = lay.layout_unit(u, texts, [], FACTS)
    names = _names(ul)
    assert names[names.index("MSG:0x38") - 1] == "PAGE:0x38", names
    # the skip branch's message too: its jump left a row the reading branch's message then continued
    assert ul.pending == ((0x30, "page-by-path"), (0x38, "page-by-path")) and ul.counts["flow.page_by_path"] == 2
    assert pf.check(ul.unit, _glyphs(ul)) == []
    closed = lay.layout_unit(u, texts, [lay.Directive(8, 0x34, "page_break")], FACTS)
    assert closed.pending == ((0x30, "page-by-path"),) and closed.counts["flow.page_by_path"] == 1
    assert pf.check(closed.unit, _glyphs(closed)) == []


def test_a_loop_that_shows_a_message_on_an_open_page_gives_each_round_its_page() -> None:
    """A backward jump bringing its label another page than the walk gave it (a loop typing a message on an open NVL
    page): each round's message starts its own page (text.md section 6: the converter gives each round its page), found
    by walking the unit again with the loop's label merged."""
    texts = _texts(s20="Before.", s30="Again.")
    count = m.Val(g.ValKind.LWORK, 1)
    u = _unit(
        NVL,
        _msg(0x20),
        m.Label("Lloop"),
        _msg(0x30),
        m.op("CALC", 0x34, dst=count, op=int(g.Calc.ADD), a=count, b=m.imm(1)),
        m.op("JUMP_IF", 0x38, a=count, cmp=int(g.Cmp.LT), b=m.imm(3), target=m.LabelRef("Lloop")),
        m.op("END", 0x40),
    )
    ul = lay.layout_unit(u, texts, [], FACTS)
    names = _names(ul)
    assert names[names.index("MSG:0x30") - 1] == "PAGE:0x30", names
    assert pf.check(ul.unit, _glyphs(ul)) == []


def _laid(*items: m.Item) -> m.Unit:
    return m.Unit("u", "0123456789abcdef", items)


def _page(src: int, n: int) -> m.Op:
    return m.op("PAGE", src, page=m.TextRef(lay.page_id(f"{FH:016x}", n)), select=m.imm(0))


def _shown(src: int, reveal: int, pages: int = 1) -> m.Op:
    flags = int(g.MsgFlags.WAIT | g.MsgFlags.LINE_END)
    return m.op("MSG", src, reveal_end=m.imm(reveal), voice=None, auto_bytes=0, flags=flags, pages=pages)


GLYPHS = {lay.page_id(f"{FH:016x}", k): n for k, n in enumerate((10, 20, 5))}


def test_the_check_fails_each_class_on_its_path_and_passes_what_the_runtime_shows() -> None:
    """INV-CONV-6, seeded per class: no page bound, a reveal past the page's end, a reveal below what the page shows,
    a page state that differs by the path, a state other than the order of ops gives (the runtime's page restore and
    backlog read the ops in order: text.md section 6), a page left by a CALL of a unit that shows text; a laid-out
    unit the runtime shows (a page per branch, a message over two pages, an empty message, the text-flood's selected
    page and computed reveal) passes."""
    ok = _laid(
        _page(0x10, 0),
        _shown(0x10, 4),
        _skip_jump(0x14, "La"),
        _shown(0x18, 10),
        _jump("Lend"),
        m.Label("La"),
        _page(0x20, 1),
        _shown(0x20, 5, pages=2),
        _shown(0x28, 5),
        m.Label("Lend"),
        m.op("CALL", 0x2C, unit=m.UnitRef("quiet"), mode=int(g.CallMode.PUSH)),
        m.op("END", 0x30),
    )
    assert pf.check(ok, GLYPHS, lambda n: n == "talks") == []
    reg = m.Val(g.ValKind.REG, 7)
    flood = _laid(
        m.op("CALC", 0x8, dst=reg, op=int(g.Calc.SUB), a=m.Val(g.ValKind.LWORK, 2), b=m.imm(1)),
        m.op("PAGE", 0x8, page=m.TextRef(lay.page_id(f"{FH:016x}", 0)), select=reg),
        m.Label("Lhead"),
        m.op("MSG", 0x10, reveal_end=reg, voice=None, auto_bytes=0, flags=0, pages=1),
        m.op("JUMP_IF", 0x14, a=m.Val(g.ValKind.LWORK, 2), cmp=int(g.Cmp.GT), b=m.imm(0), target=m.LabelRef("Lhead")),
        m.op("MSG", 0x18, reveal_end=reg, voice=None, auto_bytes=0, flags=0, pages=1),
        m.op("END", 0x20),
    )
    assert pf.check(flood, GLYPHS) == []
    cases = [
        ("shows no page", _laid(_shown(0x10, 0), m.op("END", 0x20))),
        ("types past its page's end", _laid(_page(0x10, 2), _shown(0x10, 6), m.op("END", 0x20))),
        ("types below what its page shows", _laid(_page(0x10, 0), _shown(0x10, 8), _shown(0x18, 4), m.op("END", 0x20))),
        (
            "meets its page in a state that differs by the path",
            _laid(
                _page(0x10, 0),
                _shown(0x10, 4),
                _skip_jump(0x14, "Lb"),
                _shown(0x18, 6),
                m.Label("Lb"),
                _shown(0x20, 8),
                m.op("END", 0x30),
            ),
        ),
        (  # one path only, but the order of ops gives the message another page (a load's restore would show that one)
            "meets its page in another state than the order of its unit's ops gives",
            _laid(
                _page(0x08, 1),
                _shown(0x08, 3),
                _jump("La"),
                _page(0x10, 0),
                _shown(0x10, 4),
                m.Label("La"),
                _shown(0x20, 6),
                m.op("END", 0x30),
            ),
        ),
        (
            "shows no page",
            _laid(
                _page(0x10, 0),
                _shown(0x10, 4),
                m.op("CALL", 0x14, unit=m.UnitRef("talks"), mode=int(g.CallMode.PUSH)),
                _shown(0x18, 6),
                m.op("RET", 0x1C),
            ),
        ),
    ]  # the last: a CALL of a unit that shows text leaves the unit's page unbound for the message after it
    for what, u in cases:
        got = pf.check(u, GLYPHS, lambda n: n == "talks")
        assert got and all(w.startswith(what) for _, w in got), (what, got)


def test_the_conversion_lists_each_message_a_path_shows_wrongly_by_its_unit_and_site() -> None:
    """INV-CONV-6 in pass 3 (`cli.textlayout.path_findings`, run by `run_layout`, which fails the conversion on any):
    every laid-out unit checked, a CALL of a unit with messages leaving the caller's page unbound; units by hash,
    sites by offset (seeded: the body-order layout of the skip branch, a message after a talking unit's CALL)."""
    from utsusemi.cli.textlayout import path_findings
    from utsusemi.common import fnv1a64

    u, texts = _skip_only_unit()
    good = lay.layout_unit(u, texts, [], FACTS)
    assert path_findings({"u": good}) == []
    seeded = [it for it in good.unit.body if not (isinstance(it, m.Op) and it.name == "PAGE" and it.src == 0x30)]
    bad = lay.UnitLayout(m.Unit("u", REV, tuple(seeded)), good.pages, (), {})
    got = path_findings({"u": bad})
    assert got == [
        f"layout: unit {fnv1a64(b'u'):016x} site 0x30: the message types below what its page shows "
        f"(8 after 15 on {FH:016x}/p0) on a path through its unit (INV-CONV-6)"
    ], got
    call = m.op("CALL", 0x38, unit=m.UnitRef("v"), mode=int(g.CallMode.PUSH))
    after = _laid(_page(0x10, 0), _shown(0x10, 4), call, _shown(0x40, 6), m.op("END", 0x48))
    pages = (lay.Page(lay.page_id(f"{FH:016x}", 0), "adv", "en", ()),)
    quiet = lay.UnitLayout(m.Unit("v", REV, (m.op("RET", 0x1),)), (), (), {})
    talks = lay.UnitLayout(m.Unit("v", REV, (_page(0x1, 0), _shown(0x1, 0), m.op("RET", 0x2))), pages, (), {})
    caller = lay.UnitLayout(after, (lay.Page(lay.page_id(f"{FH:016x}", 0), "adv", "en", ()),), (), {})
    assert [x for x in path_findings({"u": caller, "v": quiet}) if "site 0x40" in x and "types past" in x]
    assert any("site 0x40: the message shows no page" in x for x in path_findings({"u": caller, "v": talks}))
