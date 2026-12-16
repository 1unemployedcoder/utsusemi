# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (the measured cases of analysis note A-15 as numbers).
"""The typing primitive's poll model (`ir.textpoll`, analysis note A-15, ruling W3-R46) on the runtime's clock and on
the reference's whole-ms clock (`bgi.msgpolls`), with the note's measured cases as synthetic numbers."""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

from utsusemi.bgi import msgpolls as mp
from utsusemi.gen import ops as g
from utsusemi.ir import textpoll as tp
from utsusemi.ir.clock import Glyphs, Grid

G = Grid(Fraction(1_000_000, 60))  # the oracle's grid (us)
RUN = tp.Cadence(G, 2000)  # the runtime's polls: silent passes at once, a drawless typing poll 2 ms later


def test_instant_text_ends_one_poll_after_its_first_which_waits_for_a_vblank_only_after_a_presenting_step() -> None:
    """Instant text shows every glyph at the first poll and ends at the next: a call whose step presented polls first
    at the next vblank (two vblanks, the typing's two frame yields), one whose step presented nothing at once (one)."""
    t0 = G.time(10) + 4000
    assert tp.typing_end(t0, True, Glyphs(12), 0, 0, RUN) == G.time(12)
    assert tp.typing_end(t0, False, Glyphs(12), 0, 0, RUN) == G.time(11)
    # the reference's clock: its silent pass costs 2 ms, so a call 1 ms before a boundary polls first past it
    assert mp.typing_end(17, False, Glyphs(3), 0, 0) == 34 and mp.typing_end(16, False, Glyphs(3), 0, 0) == 34
    assert mp.typing_end(5, False, Glyphs(3), 0, 0) == 17


def test_a_ruby_reading_on_the_last_glyph_lengthens_the_typing_by_two_polls() -> None:
    """A-15 section 2.2: four glyphs at D = 48, F = 150 from a presented call at 44 967 end at 45 267 without
    readings (295 steps reached at the 18th poll) and at 45 300 with a two-glyph reading over the last glyph (its
    second node at 144 + 36 = 180, shown at step 331, after the 19th poll at 45 284), the observed 333 ms."""
    plain, ruby = Glyphs(4), Glyphs(4, ((3, 1, 2),))
    assert tp.delays(ruby, 48) == [0, 48, 96, 144, 156, 180]
    assert tp.shown_step(plain, 48, 150) == 295 and tp.shown_step(ruby, 48, 150) == 331
    assert mp.typing_end(44_967, True, plain, 48, 150) == 45_267
    assert mp.typing_end(44_967, True, ruby, 48, 150) == 45_300


def test_typing_counts_one_step_past_the_ms_at_each_poll_so_fifty_ms_hold_fifty_three_steps() -> None:
    """Each poll counts the ms since the previous plus one: over a run of vblank polls 50 ms hold 3 polls and 53 steps
    (the fitted rate 118/125 was 50/53); the end comes at the poll after the step count reaches the last node's."""
    glyphs = Glyphs(2)  # nodes at 0 and 9: the last shown at step 9 + 150 + 1 = 160
    end = tp.typing_end(0, True, glyphs, 9, 150, RUN)
    # polls at vblanks 1, 2, ...: steps after poll j = ms(vblank j) + j; 160 first reached at the 10th (167 + 10)
    assert [tp.engine_ms(G.time(j)) + j for j in (9, 10)] == [159, 177] and end == G.time(11)


def test_a_slow_speeds_drawless_polls_count_the_idle_sleep() -> None:
    """At a glyph interval beyond the fade (D > F + 1) the polls between one glyph's end and the next glyph's start
    draw nothing: they come the idle sleep apart, each counting its 2 ms plus one (3 steps), not at a vblank."""
    glyphs = Glyphs(2)  # nodes at 0 and 288, F = 150: steps 152..287 draw nothing
    on_vblanks = tp.typing_end(0, True, glyphs, 288, 150, tp.Cadence(G, G.time(1)))
    idle = tp.typing_end(0, True, glyphs, 288, 150, RUN)
    assert idle < on_vblanks
    ref = mp.typing_end(0, True, glyphs, 288, 150)  # the reference's 2 ms passes: the same rule on its clock
    assert abs(ref - idle / 1000) <= 17


def test_the_unvoiced_advance_returns_the_auto_delay_after_the_typing_at_once_or_on_the_vblanks() -> None:
    """The first poll at or after the voice's end (none: the typing's end) draws the cursor and the advance falls due
    the auto delay later: with silent passes the runtime finds it at once and returns at once; when every pass
    presents, at the first vblank at or after it and the vblank after that."""
    end, a = G.time(20), 450_000
    assert tp.advance(end, None, a, RUN, 500_000) == end + a
    every = tp.advance(end, None, a, RUN, 500_000, presents=lambda t: True)
    assert every == G.yields(G.at(end + a))
    # an auto delay shorter than a frame: the cursor's first picture presents, so the due is found at the next vblank
    assert tp.advance(end, None, 5000, RUN, 500_000) == G.yields(end)


def test_the_reference_advance_in_the_notes_two_regimes() -> None:
    """A-15 section 3.2's decompositions on the reference's clock: silent passes, E 319 187, A 135: T_x 319 188 (the
    2 ms passes from the typing's end at 319 150), T_f 319 324, T_r 319 326 (1 + 1 + 2 ms); every pass presenting, E
    322 302, A 135: T_x 322 317, T_f 322 467, T_r 322 484 (15 + 15 + 17 ms)."""
    assert mp.advance(319_150, 319_187, 135, every=False, interval=500) == 319_326
    assert mp.advance(322_284, 322_302, 135, every=True, interval=500) == 322_484
    # the runtime's clean polls take the silent passes at once: T_x = E, T_r = E + A
    e = 319_187_000
    assert tp.advance(319_150_000, e, 135_000, RUN, 500_000) == e + 135_000


def test_a_cursor_picture_just_before_the_due_holds_the_advance_to_the_next_vblank() -> None:
    """The cursor's picture changes every interval from T_x, each a present: when one lands in the last frame before
    the advance falls due, the due is found at the vblank after it (the note's 5-19 ms cases)."""
    end = G.time(30)
    a = 500_000 + 4000  # due 4 ms after the cursor's second picture
    assert tp.advance(end, None, a, RUN, 500_000) == G.yields(end + 500_000)
    assert tp.advance(end, None, 520_000, RUN, 500_000) == end + 520_000  # due beyond that vblank: at once


def test_an_english_page_types_its_spaces_as_nodes() -> None:
    """Ruling W3-R48: a speed-typed English message types the spaces before its glyphs too (the layout's glyph
    records count them, `Pacing.nodes`: sums per glyph index), so 25 glyphs with 5 spaces among them end where 30
    nodes do; the oracle's JP pacing types its own text and no English space."""
    from utsusemi.bgi.profiles.subahibi import procedures as pr
    from utsusemi.ir import model as ir
    from utsusemi.ir import timeline as tl

    sums = tuple(k + min(k // 5, 5) for k in range(26))  # one space before every fifth glyph from the fifth
    base = tl.Pacing({}, Fraction(45), speeds=pr.speed_table(), text_speed=50)
    body = (
        ir.op("PAGE", 3, page=ir.TextRef("p0"), select=ir.imm(0)),
        ir.op("MSG", 4, reveal_end=ir.imm(25), voice=None, auto_bytes=10, flags=0, pages=1),
        ir.op("END", 99),
    )
    unit = ir.Unit("main", "0123456789abcdef", body)

    def end(pacing: tl.Pacing) -> int:
        return list(tl.Timeline({"main": unit}, pacing, {}).run("main"))[1].us_end

    psp = tp.Cadence(tl.PSP, 2000)
    assert end(base) == tp.typing_end(0, False, Glyphs(25), 48, 150, psp)
    spaced = end(replace(base, nodes={"p0": sums}))
    assert spaced == tp.typing_end(0, False, Glyphs(30), 48, 150, psp) and spaced > end(base)
    assert end(replace(base, nodes={"p0": sums}, msg_glyphs={("main", 4): Glyphs(25)})) == end(base)


def test_the_text_floods_page_types_the_spaces_of_the_page_it_selects() -> None:
    """Ruling W3-R50: the text-flood's `PAGE` shows the page its `select` counts on to (the unit's pages are numbered
    in order, `layout.page_id`), so its message types that page's spaces, not the first page's."""
    from utsusemi.bgi.profiles.subahibi import procedures as pr
    from utsusemi.ir import layout
    from utsusemi.ir import model as ir
    from utsusemi.ir import timeline as tl

    first, third = layout.page_id("main", 0), layout.page_id("main", 2)
    assert layout.selected(first, 2) == third
    sums = tuple(k + min(k // 5, 5) for k in range(26))
    pacing = tl.Pacing({}, Fraction(45), speeds=pr.speed_table(), text_speed=50, nodes={third: sums})
    reg = ir.Val(g.ValKind.REG, 0)
    body = (
        ir.op("SET", 2, dst=reg, src=ir.imm(2)),
        ir.op("PAGE", 3, page=ir.TextRef(first), select=reg),
        ir.op("MSG", 4, reveal_end=ir.imm(25), voice=None, auto_bytes=10, flags=0, pages=1),
        ir.op("END", 99),
    )
    steps = list(tl.Timeline({"main": ir.Unit("main", "0123456789abcdef", body)}, pacing, {}).run("main"))
    assert steps[2].us_end == tp.typing_end(0, False, Glyphs(30), 48, 150, tp.Cadence(tl.PSP, 2000))


def test_a_poll_that_ends_on_a_glyphs_fade_start_draws_nothing() -> None:
    """Ruling W3-R60 (the slow-speed trace's re-run with every pass logged): the step a glyph's delay reaches 0 starts
    its fade at level 0, which draws nothing, so at a glyph interval beyond the fade the drawless poll whose steps end
    exactly on the next glyph's delay presents nothing (the reference's 2 ms passes went on to the next, which drew):
    measured at (4da46bf73c82de74, 0x29cc) at 720 steps, 0x256c at 480, 0x2c5c at 240. A poll that ends on the step a
    glyph is shown (delay + F + 1) draws it."""
    nodes = tp.delays(Glyphs(3), 240)  # 0, 240, 480; F = 150: glyph 0 shown at step 151
    assert not tp._draws(nodes, 150, 237, 240) and tp._draws(nodes, 150, 240, 243)
    assert tp._draws(nodes, 150, 148, 151) and not tp._draws(nodes, 150, 151, 154)


def test_a_ruby_record_is_no_typing_node_and_a_message_types_over_its_pages() -> None:
    """Ruling LR-17: a ruby glyph record types with its base glyph (formats.toml [text.glyph] flags bit 0: no reveal
    delay), so it is no typing node (`cli.timeline.page_nodes`); a MSG over two pages (`pages`) types the rest of its
    first page, and without wait and with no auto wait ahead before the end shows its last page once its first, typed,
    has held for its own 15 nodes' auto delay (rulings LR-94, LR-98) and types it up to `reveal_end`, and ends on its
    last page (seeds: ruby records counted, or the first page's rest dropped, fail here)."""
    from utsusemi.bgi.profiles.subahibi import procedures as pr
    from utsusemi.cli import timeline as ct
    from utsusemi.ir import layout
    from utsusemi.ir import model as ir
    from utsusemi.ir import timeline as tl
    from utsusemi.ir.linebreak import FLAG_RUBY, Glyph

    first, second = layout.page_id("main", 0), layout.page_id("main", 1)
    glyphs = tuple(Glyph("latin", "body", 65, k, 0, FLAG_RUBY if k % 4 == 3 else 0) for k in range(20))
    laid = layout.UnitLayout(
        ir.Unit("main", "0123456789abcdef", (ir.op("END", 99),)),
        (layout.Page(first, "adv", "en", glyphs), layout.Page(second, "adv", "en", glyphs[:8])),
        (),
        {},
    )
    nodes = ct.page_nodes({"main": laid})
    assert nodes[first][-1] == 15 and nodes[second][-1] == 6  # every fourth record a ruby one
    pacing = tl.Pacing({}, Fraction(45), speeds=pr.speed_table(), text_speed=50, nodes=nodes)
    body = (
        ir.op("PAGE", 3, page=ir.TextRef(first), select=ir.imm(0)),
        ir.op("MSG", 4, reveal_end=ir.imm(8), voice=None, auto_bytes=10, flags=0, pages=2),
        ir.op("MSG", 5, reveal_end=ir.imm(8), voice=None, auto_bytes=10, flags=0, pages=1),
        ir.op("END", 99),
    )
    steps = list(tl.Timeline({"main": ir.Unit("main", "0123456789abcdef", body)}, pacing, {}).run("main"))
    psp = tp.Cadence(tl.PSP, 2000)
    one = tp.typing_end(0, False, Glyphs(15), 48, 150, psp)  # the first page's rest; showing the next page draws
    flip = max(one, tp.cadence(0, False, Glyphs(21), 48, 150, psp, 15 * 48), one + 15 * 45_000)
    assert steps[1].us_end == tp.typing_end(flip, True, Glyphs(6), 48, 150, psp)
    assert steps[1].assets.text == frozenset({second})  # it ends on its last page
    alone = (ir.op("PAGE", 3, page=ir.TextRef(second), select=ir.imm(0)), *body[1:])
    alone = (alone[0], replace(alone[1], args=(*alone[1].args[:-1], 1)), *alone[2:])
    control = list(tl.Timeline({"main": ir.Unit("main", "0123456789abcdef", alone)}, pacing, {}).run("main"))
    # the next types nothing on the last page, as after a message of that page alone
    assert steps[2].us_end - steps[2].us == control[2].us_end - control[2].us
