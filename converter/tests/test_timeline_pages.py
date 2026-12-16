# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Rulings LR-87, LR-94, LR-98 (text.md section 5; INV-TXT-2): a message our layout splits over pages keeps the
original's one voice and its total time. Auto mode types each page and, at each page's end but the last, waits for the
page's share of its reading unit's auto wait (the wait not yet held over the nodes still to read, times the nodes read
since the unit's last turn, rounded down; the rest is the last page's), then shows the next page; the last page's
advance counts from where one cadence over every page's nodes would have ended, so the message returns where the
one-page message's advance returns, whether its voice ends before that typing end, after its last page's typing, or
between the two. A message without wait borrows the next waiting message's auto wait, which gives the time back. Every
turn also holds the page, once typed, for its own text's auto delay; where that is longer than the share's turn (or
no auto wait follows before the player's wait) the excess is added time, which no auto wait gives back."""

from __future__ import annotations

from fractions import Fraction

import pytest

from utsusemi.bgi.profiles.subahibi import procedures as pr
from utsusemi.gen import ops as g
from utsusemi.ir import layout
from utsusemi.ir import model as ir
from utsusemi.ir import textpoll as tp
from utsusemi.ir import timeline as tl
from utsusemi.ir.clock import Glyphs

PAGES = [layout.page_id("main", k) for k in range(3)]
ONE = layout.page_id("main", 3)  # one page holding as many nodes as the three
SHORT = [layout.page_id("main", k) for k in range(4, 7)]  # 5, 40 and 10 nodes
NODES = {PAGES[0]: tuple(range(31)), PAGES[1]: tuple(range(21)), PAGES[2]: tuple(range(9)), ONE: tuple(range(59))}
NODES |= {SHORT[0]: tuple(range(6)), SHORT[1]: tuple(range(41)), SHORT[2]: tuple(range(11))}
VOICE = ir.AssetRef("src:v/a:0")
WAIT = int(g.MsgFlags.WAIT)
PSP = tp.Cadence(tl.PSP, 2000)
CURSOR = 500_000
last_turns: list[tuple[str, int]] = []  # the last run's page turns (`Timeline.turns`)
last_added: list[tuple[str, int, int]] = []  # ... and the time its turns added (`Timeline.added`)


def _run(page: str, pages: int, reveal: int, nbytes: int, voice_ms: int | None, flags: int = WAIT) -> tl.Step:
    """The steps of a session that waits 50 ms (nothing then presents at the message's start), shows `page`, plays
    the voice (`voice_ms` long; None: none) and runs the message; the message's step (its page turns in last_turns,
    the time they added in last_added)."""
    lengths = {} if voice_ms is None else {VOICE.identity: Fraction(voice_ms)}
    pacing = tl.Pacing(lengths, Fraction(45), speeds=pr.speed_table(), text_speed=0, nodes=NODES)
    body: list[ir.Item] = [
        ir.op("WAIT", 1, time=50, flags=0),
        ir.op("PAGE", 2, page=ir.TextRef(page), select=ir.imm(0)),
    ]
    if voice_ms is not None:
        body.append(ir.op("VOICE_PLAY", 3, asset=VOICE, ch=0, volume=256, character=0))
    voice = VOICE if voice_ms is not None else None
    body.append(ir.op("MSG", 4, reveal_end=ir.imm(reveal), voice=voice, auto_bytes=nbytes, flags=flags, pages=pages))
    body.append(ir.op("END", 99))
    clock = tl.Timeline({"main": ir.Unit("main", "0123456789abcdef", tuple(body))}, pacing, {})
    steps = list(clock.run("main"))
    last_turns[:] = clock.turns
    last_added[:] = clock.added
    return next(st for st in steps if st.op == "MSG")


@pytest.mark.parametrize("voice_ms", [None, 300, 2_000, 5_000])
def test_a_message_over_pages_returns_where_the_one_page_message_returns(voice_ms: int | None) -> None:
    """At the player's speed 0 (a glyph interval of 30 ms within the 150 ms fade, so every typing poll draws) the
    three pages' 30, 20 and 8 nodes with 80 bytes (3.6 s: every share outlasts its page's own delay once typed, so no
    turn adds time) return where one page of 58 nodes does: no voice, a voice that ends during the typing (300 ms),
    one that ends between the one cadence's typing end and the last page's (2 s), one that ends after every page's
    typing (5 s). Seed: the last page's advance counted from its own typing end returns later (no voice, 300 ms) or
    earlier (5 s: the shares already waited were taken from the delay)."""
    paged = _run(PAGES[0], 3, 8, 80, voice_ms)
    assert len(last_turns) == 2 and not last_added
    one = _run(ONE, 1, 58, 80, voice_ms)
    assert paged.us == one.us
    assert paged.us_end == one.us_end
    assert paged.assets.text == frozenset({PAGES[2]})  # it ends on its last page


def test_each_page_but_the_last_waits_its_share_of_the_auto_delay() -> None:
    """Each page but the last waits for its share of the auto delay (its typing nodes over the message's, rounded
    down): the next page is shown where the one cadence starts its first node plus the shares so far, but not before
    the page's typing has ended nor before the page has shown its own text's auto delay once typed (ruling LR-98), and
    it is typed from there (showing it draws, so its first poll waits for the next vblank). With 80 bytes (3.6 s) the
    shares decide when pages 2 and 3 show; with 2 bytes (90 ms) the pages' own text does (30 x 45 ms, then 20 x 45 ms
    after each page's typing): the excess is added time, which the last page's advance does not take back, so the
    message returns after the one-page message. Seeds: shares by pages instead of nodes, the remainder on the first
    page, the shares counted from each page's typing end, no draw at the turn, no own hold, or the excess given back
    fail here."""
    t0 = 50_000
    since = tp.cadence(t0, False, Glyphs(58), 30, 150, PSP)
    for nbytes in (80, 2):
        delay = nbytes * 45_000
        end = tp.typing_end(t0, False, Glyphs(30), 30, 150, PSP)
        done = shift = extra = 0  # how far the turns have put the message behind the one cadence; the time they added
        turns, added = [], []
        for before, n in ((30, 20), (20, 8)):
            share = (delay - (shift - extra)) * before // (58 - done)
            done += before
            mark = tp.cadence(t0, False, Glyphs(58), 30, 150, PSP, done * 30)
            lent = max(end, mark + shift + share)
            flip = max(lent, end + before * 45_000)
            assert (flip > lent) == (nbytes == 2) == (lent == end)  # 2 bytes: the share's turn at the typing's end
            if flip > lent:
                extra += flip - lent
                added.append(("main", 4, flip - lent))
            shift = flip - mark
            turns.append(flip)
            end = tp.typing_end(flip, True, Glyphs(n), 30, 150, PSP)
        got = _run(PAGES[0], 3, 8, nbytes, None)
        assert last_turns == list(zip(PAGES[1:], turns, strict=True))
        assert last_added == added
        assert got.us_end == tp.advance(end, None, delay, PSP, CURSOR, since=since + extra)
    assert got.us_end > _run(ONE, 1, 58, 2, None).us_end


def test_the_added_time_is_no_part_of_the_wait_the_next_turn_shares() -> None:
    """A turn's share is the wait the shares have not yet taken (the time they put the message behind the one cadence),
    the added time not counted: with 72 bytes (3.24 s) over 5, 40 and 10 nodes the first turn's share (3.24 s x 5 / 55)
    ends before the first page has shown its own 5 x 45 ms once typed, so the turn holds for that and adds the excess;
    the second turn's share is 3.24 s less the first share, times 40 over 50, and outlasts its page's own delay, so it
    decides that turn; the last page's advance counts from the one cadence's end moved by the added time, so the
    message returns that much later than its wait alone would. Seeds: the excess taken from the wait, the shares
    counted nominally (not by the time they put the message behind), or the excess given back at the advance, fail
    here."""
    t0, delay = 50_000, 72 * 45_000
    end = tp.typing_end(t0, False, Glyphs(5), 30, 150, PSP)
    shift = extra = 0
    turns, added = [], []
    for done, before, rest, n in ((5, 5, 50, 40), (45, 40, 10, 10)):
        share = (delay - (shift - extra)) * before // (before + rest)
        mark = tp.cadence(t0, False, Glyphs(55), 30, 150, PSP, done * 30)
        lent = max(end, mark + shift + share)
        flip = max(lent, end + before * 45_000)
        if flip > lent:
            extra += flip - lent
            added.append(("main", 4, flip - lent))
        shift = flip - mark
        turns.append((flip, lent))
        end = tp.typing_end(flip, True, Glyphs(n), 30, 150, PSP)
    assert turns[0][0] > turns[0][1] and turns[1][0] == turns[1][1]  # the own hold, then the share decides
    got = _run(SHORT[0], 3, 10, 72, None)
    assert last_turns == list(zip(SHORT[1:], [flip for flip, _ in turns], strict=True))
    assert last_added == added and len(added) == 1
    since = tp.cadence(t0, False, Glyphs(55), 30, 150, PSP)
    assert got.us_end == tp.advance(end, None, delay, PSP, CURSOR, since=since + extra)
    assert got.us_end > tp.advance(end, None, delay, PSP, CURSOR, since=since)  # the excess is not given back


def _steps(*body: ir.Item, voice_ms: int | None = None) -> tuple[list[tl.Step], tl.Timeline]:
    """A session's steps over `body` (after a 50 ms wait) and its timeline (its turns, its added holds)."""
    lengths = {} if voice_ms is None else {VOICE.identity: Fraction(voice_ms)}
    pacing = tl.Pacing(lengths, Fraction(45), speeds=pr.speed_table(), text_speed=0, nodes=NODES)
    items = (ir.op("WAIT", 1, time=50, flags=0), *body, ir.op("END", 99))
    clock = tl.Timeline({"main": ir.Unit("main", "0123456789abcdef", items)}, pacing, {})
    return list(clock.run("main")), clock


def _page(src: int, page: str) -> ir.Op:
    return ir.op("PAGE", src, page=ir.TextRef(page), select=ir.imm(0))


def _msg(src: int, reveal: int, pages: int, flags: int, nbytes: int = 60) -> ir.Op:
    return ir.op("MSG", src, reveal_end=ir.imm(reveal), voice=None, auto_bytes=nbytes, flags=flags, pages=pages)


def test_a_message_without_wait_and_no_auto_wait_ahead_holds_for_its_own_text() -> None:
    """Rulings LR-94, LR-98: a message without wait whose reading unit meets the player's wait (here the end) before
    any message with wait has nothing to borrow, so each turn holds the page, once typed, for the auto delay of the
    nodes read on it (30 x 45 ms), added time the timeline lists (`added`: unit, site, the time beyond the turn at the
    page's typing's end or the one cadence's next node). Seeds: the turn at the typing's end (the step-1 rule), the
    hold counted from the one cadence's next node (the step-2 rule: the page then shows for less than its delay) or
    the added time not listed fail here."""
    steps, clock = _steps(_page(2, PAGES[0]), _msg(4, 20, 2, 0))
    end = tp.typing_end(50_000, False, Glyphs(30), 30, 150, PSP)
    lent = max(end, tp.cadence(50_000, False, Glyphs(50), 30, 150, PSP, 30 * 30))
    flip = end + 30 * 45_000
    assert clock.turns == [(PAGES[1], flip)], "the page must show its own text's auto delay once typed"
    assert clock.added == [("main", 4, flip - lent)]
    assert steps[2].us_end == tp.typing_end(flip, True, Glyphs(20), 30, 150, PSP)


@pytest.mark.parametrize("nbytes", [0, 10])
def test_a_turn_holds_at_least_its_own_texts_delay_and_the_excess_is_added_time(nbytes: int) -> None:
    """Ruling LR-98: every turn holds the larger of its borrowed share and the auto delay of its page's own text after
    the page's typing; the excess is added time (`added`), which no auto wait gives back. The unit runs from a message
    without wait (30 nodes on its first page, 10 on its last) to a waiting message (10 more nodes) with no auto wait
    (0 bytes: the share is nothing, and the page turned at its typing's end, the STOP of record 348) or 10 bytes
    (450 ms: a share of 450 ms x 30 / 50, short of 30 x 45 ms). The page shows for 1.35 s once typed, the excess is
    listed with the message's site, and the unit ends that much later than the same text on one page where its wait
    covers what the borrowed share put it behind (10 bytes). Seeds: no own hold, the hold counted from the one
    cadence's next node, the excess given back by the waiting message, the excess not listed (each fails here)."""
    unit = (_page(2, PAGES[0]), _msg(4, 10, 2, 0), _msg(6, 20, 1, WAIT, nbytes))
    steps, clock = _steps(*unit)
    end = tp.typing_end(50_000, False, Glyphs(30), 30, 150, PSP)
    mark = tp.cadence(50_000, False, Glyphs(40), 30, 150, PSP, 30 * 30)
    lent = max(end, mark + nbytes * 45_000 * 30 // 50)
    flip = end + 30 * 45_000
    assert clock.turns == [(PAGES[1], flip)], "the page must show its own text's auto delay once typed"
    assert clock.added == [("main", 4, flip - lent)]
    if nbytes:  # the borrowed time is given back, the excess is not
        one = _steps(_page(2, ONE), _msg(4, 40, 1, 0), _msg(6, 50, 1, WAIT, nbytes))[0]
        assert steps[3].us_end == one[3].us_end + flip - lent


def test_a_message_without_wait_borrows_the_next_auto_wait_and_the_unit_ends_where_one_page_would() -> None:
    """Ruling LR-94: the reading unit runs from the message without wait (30 nodes on its first page, 10 on its last)
    to the next waiting message (10 more on that page, 60 bytes: 2.7 s). Its turn holds for 2.7 s x 30 / 50 (longer
    than the page's own 30 x 45 ms once typed, so it adds no time), the waiting message's advance gives back the time
    the turn put the unit behind the one cadence, so it returns where the same text typed on one page (40 nodes, then
    10) returns, and the earlier no-wait text on the first page counts in the turn's share (6 nodes before it:
    2.7 s x 30 / 50 still, its own part 24); a page break before the waiting message drops the last page's text from
    the unit (2.7 s x 30 / 38 for 8 nodes on the next page). Seeds: no give-back, the earlier text not counted, the
    dropped text counted (each fails here)."""
    unit = (_page(2, PAGES[0]), _msg(4, 10, 2, 0), _msg(6, 20, 1, WAIT))
    steps, clock = _steps(*unit)
    end = tp.typing_end(50_000, False, Glyphs(30), 30, 150, PSP)
    flip = max(end, tp.cadence(50_000, False, Glyphs(40), 30, 150, PSP, 30 * 30) + 2_700_000 * 30 // 50)
    assert clock.turns == [(PAGES[1], flip)] and flip > end and clock.added == []
    one = _steps(_page(2, ONE), _msg(4, 40, 1, 0), _msg(6, 50, 1, WAIT))[0]
    assert steps[3].us_end == one[3].us_end  # the unit's end: the waiting message's return
    assert steps[2].us_end - steps[2].us > one[2].us_end - one[2].us  # the paged message took longer
    earlier = _steps(_page(2, PAGES[0]), _msg(3, 6, 1, 0), _msg(4, 10, 2, 0), _msg(6, 20, 1, WAIT))[1]
    end = tp.typing_end(50_000, False, Glyphs(6), 30, 150, PSP)
    end24 = tp.typing_end(end, False, Glyphs(24), 30, 150, PSP)
    mark = tp.cadence(end, False, Glyphs(34), 30, 150, PSP, 24 * 30)
    assert earlier.turns == [(PAGES[1], max(end24, mark + 2_700_000 * 30 // 50))]
    broken = _steps(*unit[:2], _page(5, PAGES[2]), _msg(6, 8, 1, WAIT))[1]
    end = tp.typing_end(50_000, False, Glyphs(30), 30, 150, PSP)
    mark = tp.cadence(50_000, False, Glyphs(40), 30, 150, PSP, 30 * 30)
    assert broken.turns == [(PAGES[1], max(end, mark + 2_700_000 * 30 // 38))]


@pytest.mark.parametrize("voice", ["none", "carried", "own"])
def test_the_unit_ends_where_one_page_would_whatever_its_voice(voice: str) -> None:
    """Ruling LR-94: the unit's waiting message times its advance as the original's, from its typing's end and its
    voice's end each less the time the unit's turns put them behind: a voice played before the message without wait
    (carried to the waiting message, 5 s: it ends long after the typing) was not put behind, one played between them
    (the waiting message's own) was, and either way the unit returns where the same text on one page does (60 bytes:
    the share outlasts the page's own delay). Seed: the turns' time taken out of the delay alone (a carried voice's
    unit then ends seconds early) fails here."""
    play = ir.op("VOICE_PLAY", 3, asset=VOICE, ch=0, volume=256, character=0)
    ends = []
    for page, first, last, pages in ((PAGES[0], 10, 20, 2), (ONE, 40, 50, 1)):
        body = [_page(2, page), _msg(4, first, pages, 0), _msg(6, last, 1, WAIT)]
        if voice != "none":
            body.insert(1 if voice == "carried" else 2, play)
        steps = _steps(*body, voice_ms=None if voice == "none" else 5_000)[0]
        ends.append([st for st in steps if st.op == "MSG"][1].us_end)
    assert ends[0] == ends[1]


def test_the_last_pages_advance_counts_from_the_one_cadence_or_the_voice() -> None:
    """`textpoll.advance`'s `since`: where the voice ended before the typing's end the delay and the cursor's pictures
    count from the later of `since` and the voice's end; where it ends after, from the first poll at or after it; with
    `since` at the typing's end (one page) the advance is the one-page rule."""
    grid = tl.PSP
    end = grid.time(100)
    assert tp.advance(end, None, 300_000, PSP, CURSOR, since=end) == tp.advance(end, None, 300_000, PSP, CURSOR)
    early = tp.advance(end, None, 300_000, PSP, CURSOR, since=end - 200_000)
    assert early == tp.advance(end - 200_000, None, 300_000, PSP, CURSOR)
    voice = end - 50_000
    assert tp.advance(end, voice, 300_000, PSP, CURSOR, since=end - 200_000) == voice + 300_000
    late = end + 400_000
    assert tp.advance(end, late, 300_000, PSP, CURSOR, since=end - 200_000) == tp.advance(
        end, late, 300_000, PSP, CURSOR
    )
