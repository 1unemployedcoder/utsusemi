# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (MSG, PAGE, TEXT_SPEED, the voice ops), script.md section 6 (auto mode),
# analysis note A-15 (the typing primitive).
"""Pass 4's messages (`timeline`; script.md section 6): the text and voice side of `timeline.Timeline` (a mixin over
`effects.Effects`): the voice channels and the voice the next text takes, the page shown and its page breaks, the
typing primitive's poll model of a MSG and its auto advance (`textpoll`, ruling W3-R46), the ADV name plate and line
end, a MSG in skip mode. The module text of `timeline` states the rules; each method states its own."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from fractions import Fraction
from functools import partial

from ..gen import ops as g
from ..gen import params
from . import layout, textpoll
from . import model as ir
from .clock import Glyphs, us
from .effects import Effects
from .session import Session, as_int, flag_of

IDLE_US = params.RUNTIME_PLAY_PARAMS_IDLE_SLEEP_MS * 1000  # a typing poll that draws nothing (`textpoll`)
CURSOR_US = params.RUNTIME_PLAY_PARAMS_CURSOR_INTERVAL_MS * 1000  # the message cursor's pictures (script.md section 6)
KEEP = 0xFFFFFFFF  # TEXT_SPEED's auto_wait that keeps the setting (the override without an auto-wait setting)
# the ops that end the reading unit's scan without an auto wait (ruling LR-94): the player's waits and the end, and the
# flow a straight scan cannot follow (`Messages.ahead`)
UNIT_STOPS = frozenset({"CHOICE", "MENU", "WAIT_CLICK", "END", "JUMP_IF", "CALL", "RET"})


class Messages(Effects):
    """The messages' side of `timeline.Timeline` (a mixin): the sounds and movies the pacing knows no length for."""

    unknown_lengths: set[str]
    turns: list[tuple[str, int]]
    added: list[tuple[str, int, int]]
    units: Mapping[str, ir.Unit]
    labels: Mapping[str, Mapping[str, int]]

    def length(self, asset: ir.Value) -> Fraction:
        """A sound's or movie's play length; one the pacing does not know is 0 and listed (`unknown_lengths`)."""
        if not isinstance(asset, ir.AssetRef):
            return Fraction(0)
        got = self.pacing.lengths.get(asset.identity)
        if got is None:
            self.unknown_lengths.add(asset.identity)
            return Fraction(0)
        return got

    def _voice(self, s: Session, o: ir.Op, staged: bool) -> int:
        """The voice channels' records and the voice the next text takes (script.md section 6)."""
        now, ch = s.t, as_int(o["ch"])
        if o.name == "VOICE_PLAY":
            asset = o["asset"]
            if self.skip:  # skip mode plays no voice, and an earlier line's is not this line's (ruling LR-45)
                s.voices.pop(ch, None)
            elif isinstance(asset, ir.AssetRef):
                s.voices[ch] = (asset.identity, now + us(self.length(asset)))
                s.voice_next, s.voice_next_hold = (ch, s.voices[ch][1]), s.unit_hold
                s.began[("voice", ch)] = now
            return now
        rec = s.voices.pop(ch, None)
        if o.name == "VOICE_STOP" or rec is None:
            return now
        if s.voice_next is not None and s.voice_next[0] == ch:  # VOICE_WAIT clears the voice not yet taken
            s.voice_next = None
        if self.skip:
            return now
        s.hold(rec[1], [(s.began[("voice", ch)], rec[1])])
        return max(now, rec[1])

    def take_voice(self, s: Session) -> None:
        """A text (MSG, BACKLOG_ADD) takes the voice played since the last one, while the backlog records."""
        if not s.modes.get(int(g.Mode.BACKLOG_OFF), 0):
            s.voice_next = None

    def _backlog(self, s: Session, o: ir.Op, staged: bool) -> int:
        self.take_voice(s)
        self.logged(s)
        return s.t

    def _page(self, s: Session, o: ir.Op, staged: bool) -> int:
        """The page shown: its `page` and `select` pages on (the text-flood's page for its count, ruling W3-R50)."""
        page, k = o["page"], s.value(o["select"])
        s.page = None if not isinstance(page, ir.TextRef) else layout.selected(page.unit, k) if k else page.unit
        s.unit_typed = 0  # the text on a page a page break ends is on no page a turn ends (ruling LR-94)
        s.revealed = 0
        return s.t

    def _text_speed(self, s: Session, o: ir.Op, staged: bool) -> int:
        """A scene's typing speed override: with its own auto-wait setting (0x125's kind) it takes precedence over
        one without (0x145's kind); override 0 ends the kind's own."""
        on, speed, wait = as_int(o["override"]) != 0, as_int(o["speed"]), as_int(o["auto_wait"])
        if wait == KEEP:
            s.speed = speed if on else None
        else:
            s.scene = (speed, wait) if on else None
        return s.t

    def _speed(self, s: Session) -> tuple[int, int, int]:
        speed = s.scene[0] if s.scene else s.speed if s.speed is not None else self.pacing.text_speed
        return self.pacing.speeds.get(speed, (0, 0, 0))

    def feed(self, s: Session, held: bool) -> None:
        """A held page break (`page_break`): the original's form feed typed by its text primitive, which fades the page
        over the speed's form feed time (the header's speed table) with a draw at every poll, so a yield loop on its
        end: the first vblank at or after its start plus that time, at least one after its start (the auto traces' 306
        page breaks with a form feed time, at every phase of their start, ruling W3-R59); without that time its one
        yield by the presents rule (the next vblank only when the step presents, else at once; script.md section 5,
        ruling W3-R30); the page cleared, drawn at its end (W3-R24's presents)."""
        if held:
            s.t = self.form_feed(s, s.t, lambda t: self.handoff(s, t, 1))
            s.drawn = max(s.drawn, s.t)

    def form_feed(self, s: Session, t: int, untimed: Callable[[int], int]) -> int:
        """The end of a form feed from `t` at the speed in force (`feed`): a yield loop to the first vblank at or after
        `t` plus its time, at least one; `untimed` without time."""
        ms = self._speed(s)[2]
        return self.grid.polled(t, t + us(Fraction(ms))) if ms > 0 else untimed(t)

    def page_clear(self, s: Session, ops: list[ir.Op]) -> bool:
        """A page break before a `PAGE` that replaces a shown page (`page_break`)."""
        return self.page_break(s) if s.page is not None and any(o.name == "PAGE" for o in ops) else False

    def page_break(self, s: Session) -> bool:
        """Whether a page break holds the script (its form feed, `feed`): the window is shown and its page not cleared
        (census a99abe5292620a89:373-392, the form feed typed by the text primitive, :380); the page is
        cleared then, shown or not (:393)."""
        held = s.window and not s.fed and not self.skip  # skip mode clears the page without typing (:378-380, :389)
        s.fed = True
        return held

    def glyphs(self, s: Session, o: ir.Op, first: tuple[str | None, int], pages: int, reveal: int) -> Glyphs:
        """The glyph nodes a MSG typing in one cadence types from glyph `first[1]` of page `first[0]` up to `reveal`:
        each glyph record but a ruby one, with the spaces typed before it (`Pacing.nodes`, rulings W3-R48, LR-17), or
        the oracle's JP text's with its ruby readings where the pacing gives them (`Pacing.msg_glyphs`); without the
        pages' nodes, each glyph record revealed (on the last of its `pages`)."""
        given = self.pacing.msg_glyphs
        got = given.get((s.stack[-1].unit, o.src or 0)) if given is not None else None
        if got is not None:
            return got
        page, start = first
        if self.pacing.nodes is None or page is None:
            return Glyphs(max(0, reveal - (start if pages == 1 else 0)))
        return Glyphs(self.nodes_on(page, start, reveal))

    def nodes_on(self, page: str, start: int, end: int | None) -> int:
        """The typing nodes of page `page`'s glyph records [start, end) (`Pacing.nodes`; None: to the page's end)."""
        assert self.pacing.nodes is not None
        sums = self.pacing.nodes.get(page, (0,))
        top = len(sums) - 1
        return max(0, sums[top if end is None else min(end, top)] - sums[min(start, top)])

    def split(self, s: Session, o: ir.Op, first: tuple[str | None, int], pages: int, reveal: int) -> list[int] | None:
        """The typing nodes of a MSG over several pages on each of them (rulings LR-17, LR-87): the rest of its first
        page from glyph `first[1]` of page `first[0]`, each later page's, its last page's up to `reveal`; None for a
        message typed in one cadence: one page, no page shown, no pages' nodes, or the oracle's text (the original's
        message spans no pages: `Pacing.msg_glyphs`)."""
        page, start = first
        given = self.pacing.msg_glyphs
        if pages <= 1 or page is None or self.pacing.nodes is None:
            return None
        if given is not None and (s.stack[-1].unit, o.src or 0) in given:
            return None
        last = pages - 1
        return [
            self.nodes_on(layout.selected(page, k) if k else page, 0 if k else start, reveal if k == last else None)
            for k in range(pages)
        ]

    def auto_delay(self, s: Session, o: ir.Op) -> int:
        """A waiting message's auto delay (us, script.md section 6): its bytes (the oracle's where the pacing gives
        them, `Pacing.msg_bytes`, else its `auto_bytes`) x the delay per byte (the scene override's auto-wait setting's
        when it has one, else the player's)."""
        msg_bytes = self.pacing.msg_bytes
        unit = s.stack[-1].unit
        nbytes = msg_bytes.get((unit, o.src or 0), 0) if msg_bytes is not None else as_int(o["auto_bytes"])
        return us(nbytes * self.per_byte(s))

    def per_byte(self, s: Session) -> Fraction:
        """The auto delay per byte (ms): the scene override's auto-wait setting's when it has one, else the player's."""
        pace = self.pacing
        return pace.auto_table.get(s.scene[1], pace.delay_per_byte_ms) if s.scene else pace.delay_per_byte_ms

    def ahead(self, s: Session, pending: int) -> tuple[int, int] | None:
        """The reading unit ahead of the MSG running (ruling LR-94): from the op after it on the straight path (an
        unconditional JUMP followed), the typing nodes the unit still types on a page a turn will end or on the page it
        ends on, up to and with the next MSG with wait, and that MSG's auto delay; None where an op that waits for the
        player, the end or a flow the scan cannot follow comes first (`UNIT_STOPS`). `pending`: the nodes the MSG types
        on its last page (the session's page and revealed records), which a page break before any turn drops."""
        f = s.stack[-1]
        body, labels = self.units[f.unit].body, self.labels[f.unit]
        page, revealed, rest, k, hops = s.page, s.revealed, 0, f.pc, 0
        while k < len(body) and hops <= len(body) and page is not None:
            it = body[k]
            k += 1
            if not isinstance(it, ir.Op):
                continue
            if it.name == "JUMP":
                target = it["target"]
                assert isinstance(target, ir.LabelRef)
                k, hops = labels[target.name], hops + 1
            elif it.name in UNIT_STOPS:
                return None
            elif it.name == "PAGE":
                pg, sel = it["page"], s.value(it["select"])
                if not isinstance(pg, ir.TextRef):
                    return None
                page, revealed, pending = layout.selected(pg.unit, sel) if sel else pg.unit, 0, 0
            elif it.name == "MSG":
                n, reveal = max(1, as_int(it["pages"])), max(0, s.value(it["reveal_end"]))
                for j in range(n):
                    got = self.nodes_on(
                        layout.selected(page, j) if j else page, 0 if j else revealed, reveal if j == n - 1 else None
                    )
                    rest, pending = (rest + pending + got, 0) if j < n - 1 else (rest, pending + got)
                page, revealed = (layout.selected(page, n - 1), reveal) if n > 1 else (page, max(revealed, reveal))
                if flag_of(it) & g.MsgFlags.WAIT:
                    return rest + pending, self.auto_delay(s, it)
        return None

    def paged(
        self,
        s: Session,
        site: int,
        t0: int,
        presented: bool,
        pages: tuple[str, list[int]],
        speed: tuple[int, int],
        delay: int | None,
    ) -> tuple[int, int]:
        """The typing of a MSG over several pages (rulings LR-87, LR-94, LR-98; text.md section 5) from `t0`
        (`presented`: its step presents) at the glyph interval and fade `speed`, on the one cadence over every page's
        nodes (`textpoll.cadence`): each page but the last waits for its share of the reading unit's auto wait, and
        the next page is shown where the one cadence starts that page's first node, plus how far the earlier turns put
        this message behind the one cadence, plus the page's share, but not before the page's typing has ended, and
        not before the page has shown for the auto delay of its own text once typed (a timed wait). The unit's auto
        wait is this message's (`delay`) or, for one without wait (None), the next waiting message's (`ahead`); a
        turn's share is the wait the unit's turns have not yet taken (the time their shares put it behind the one
        cadence) over the nodes still to read, times the nodes read since the unit's last turn (`Session.unit_typed`:
        the earlier messages' text on this page, then this page's), rounded down; where no auto wait follows before the
        player's (`ahead` None) there is nothing to borrow. The page's own hold is those nodes x the delay per byte,
        from the page's typing's end; the time it adds beyond the share's turn is added time (`added`: the unit, the
        MSG's site `site`, us), which no auto wait gives back. A shown page is typed by the primitive from there, its
        first poll at the next vblank (showing it draws); `pages` names the first page and gives each page's typing
        nodes, and each later page's turn joins `turns` (its id and time). The end of the last page's typing, and the
        end of the one cadence's typing moved by the added time (the last page's advance counts from it:
        `textpoll.advance`'s `since`)."""
        clock = textpoll.Cadence(self.grid, IDLE_US)
        presents = partial(self.passes, s)
        interval, fade = speed
        first, split = pages
        whole = Glyphs(sum(split))
        unit = (sum(split[1:]), delay) if delay is not None else self.ahead(s, split[-1])
        if unit is not None and delay is None:
            unit = (sum(split[1:-1]) + unit[0], unit[1])  # the later pages, then the unit after this message
        since = textpoll.cadence(t0, presented, whole, interval, fade, clock)
        end = textpoll.typing_end(t0, presented, Glyphs(split[0]), interval, fade, clock, presents)
        # shift: how far behind the one cadence its turns have put this message; extra: of that, the time the pages'
        # own holds added beyond the shares (ruling LR-98)
        done = shift = extra = 0
        for k in range(1, len(split)):
            seg, s.unit_typed = s.unit_typed + split[k - 1], 0
            done += split[k - 1]
            mark = textpoll.cadence(t0, presented, whole, interval, fade, clock, done * interval)
            share = 0  # no auto wait ahead: nothing to borrow (ruling LR-94)
            if unit is not None:
                rest = unit[0] - (done - split[0])  # the nodes after this turn
                left = max(0, unit[1] - s.unit_hold - (shift - extra))  # the wait the unit's turns have not yet taken
                share = left * seg // (seg + rest) if seg + rest else 0
            lent = max(end, mark + shift + share)  # the share's turn, not before the page's typing has ended
            flip = max(lent, end + us(seg * self.per_byte(s)))  # the page's own text's delay once typed (LR-98)
            if flip > lent:
                extra += flip - lent
                self.added.append((s.stack[-1].unit, site, flip - lent))
            shift = flip - mark
            s.drawn = max(s.drawn, flip)  # the next page bound: a draw
            self.turns.append((layout.selected(first, k), flip))
            end = textpoll.typing_end(flip, self.passes(s, flip), Glyphs(split[k]), interval, fade, clock, presents)
        since += extra  # the added time is no auto wait's to give back
        if delay is None:  # the unit after a message without wait: its last page's text, and the time its shares added
            s.unit_typed = split[-1]
            s.unit_hold += end - since if unit is not None else 0
        return end, since

    def plate(self, s: Session, o: ir.Op) -> bool:
        """Whether a MSG presents its name plate's frame before its typing (census a99abe5292620a89:
        145-153): in ADV with its `plate` bit, or with `plate_open` when it opens the runtime's backlog line (no message
        has joined it since the last entry pushed, `joined`; the converter set the bits by the original's rule on the
        original's text, ruling W3-R59)."""
        f = flag_of(o)
        bit = bool(f & g.MsgFlags.PLATE) or (bool(f & g.MsgFlags.PLATE_OPEN) and not s.joined)
        return s.style == g.Window.ADV and bit

    def joined(self, s: Session, o: ir.Op) -> None:
        """The runtime's backlog line after a MSG (`plate`): it joins the line while the backlog records, and with its
        own `line_end` pushes it, the next message opening a new one."""
        if not s.modes.get(int(g.Mode.BACKLOG_OFF), 0):
            s.joined = not flag_of(o) & g.MsgFlags.LINE_END

    def logged(self, s: Session) -> None:
        """The runtime pushed a backlog entry (a BACKLOG_ADD, a CHOICE's or a MENU's log): its line opens."""
        if not s.modes.get(int(g.Mode.BACKLOG_OFF), 0):
            s.joined = False

    def passes(self, s: Session, t: int) -> bool:
        """Whether the pass of the threads at `t` presents by the session's presents rule, its threads' passes caught
        up to `t` first (`threads`)."""
        self.catch_up(s, t)
        return self.presents(s, t)

    def msg(self, s: Session, o: ir.Op, staged: bool = False) -> int:
        """The typing primitive (`textpoll`, script.md section 6, ruling W3-R46): in ADV a message with its plate's bit
        first draws its name plate's frame (`plate`); its first poll waits for the next vblank when its step presents,
        and its typing ends at the poll after the one that shows its last glyph; without wait the script runs on there,
        with it auto mode returns at the poll after the one that finds the auto delay run out from the first poll at or
        after the message's voice's end; a line end clears an ADV page then. A message over several pages types each
        and waits at each page's end but the last for its share of its reading unit's auto wait (`paged`, rulings
        LR-87, LR-94), each at least its page's own text's auto delay once typed (ruling LR-98); its last page's
        advance counts from where one cadence over all its pages would have ended, moved by the time its turns added
        beyond their shares, and from its voice's end, each less the time the unit's earlier shares put it behind
        (`Session.unit_hold`; the voice's: the hold when it was played), so the unit returns where the original's would
        and every op after it keeps its time, later only by the added time."""
        now, grid = s.t, self.grid
        reveal = s.value(o["reveal_end"])
        pages = max(1, as_int(o["pages"]))
        first = (s.page, s.revealed)
        if pages > 1 and s.page is not None:  # it ends on its last page (ruling LR-17)
            s.page, s.revealed = layout.selected(s.page, pages - 1), 0
        s.revealed = max(s.revealed, reveal)
        s.refresh()
        if self.skip:
            self.joined(s, o)
            return self.skip_msg(s, o)
        if self.plate(s, o):  # the name plate's frame, presented before the typing
            s.drawn = max(s.drawn, now)
        self.joined(s, o)
        interval, fade, _ = self._speed(s)
        interval = 0 if flag_of(o) & g.MsgFlags.INSTANT else interval
        presents = partial(self.passes, s)
        clock = textpoll.Cadence(grid, IDLE_US)
        wait = bool(flag_of(o) & g.MsgFlags.WAIT)
        delay = self.auto_delay(s, o) if wait else None
        presented = self.passes(s, now)
        split = self.split(s, o, first, pages, reveal)
        if split is None or first[0] is None:
            glyphs = self.glyphs(s, o, first, pages, reveal)
            end = since = textpoll.typing_end(now, presented, glyphs, interval, fade, clock, presents)
            s.unit_typed += glyphs.count  # the unit's text on this page (ruling LR-94)
        else:
            end, since = self.paged(s, o.src or 0, now, presented, (first[0], split), (interval, fade), delay)
        own = s.voice_next[1] if s.voice_next is not None else None
        carried = s.carried is not None
        voice = s.carried if carried else own  # the carried voice first (a99abe5292620a89:185)
        voice_hold = s.carried_hold if carried else s.voice_next_hold  # the unit's hold when it was played
        if voice is not None and wait:  # a waiting message ends the carry, one without wait carries (:271-288)
            s.carried = None
        elif voice is not None and own is not None:
            s.carried, s.carried_hold = own, s.voice_next_hold
        self.take_voice(s)
        s.fed = False
        ready = end  # without wait the script runs on when the typing ends
        if delay is not None:  # the unit ends here, timed as the original's (ruling LR-94): its typing's end and its
            # voice's end less the time the unit's turns put them behind (the voice's: those before its play)
            after = partial(self.next_present, s)
            own_end = None if voice is None else voice - voice_hold
            ready = textpoll.advance(end, own_end, delay, clock, CURSOR_US, presents, after, since - s.unit_hold)
            s.unit_end()
        if s.style == g.Window.ADV and self.line_end(s, o):
            # ADV: a line end clears the page after the advance, typing a form feed (census
            # a99abe5292620a89:246-264, `form_feed`); without its time a frame yield (its return drew)
            s.fed = True
            ready = self.form_feed(s, ready, grid.yields)
        ready = self.resumed(s, ready) if wait else ready  # the oracle: the reference's input, where given
        s.drawn = max(s.drawn, ready)  # drawn at the poll it returns at (its `draws`), the page's clear after it
        return ready

    def line_end(self, s: Session, o: ir.Op) -> bool:
        """Whether a MSG ends its line (its `line_end`; for the oracle, the original's text's: `Pacing.line_ends`)."""
        ends = self.pacing.line_ends
        return bool(flag_of(o) & g.MsgFlags.LINE_END) if ends is None else (s.stack[-1].unit, o.src or 0) in ends

    def skip_msg(self, s: Session, o: ir.Op) -> int:
        """A MSG in skip mode (script.md section 7, every line skipped: the reference's forced skip): its page drawn
        at once and presented, then `skip_frames_per_page` frame yields (the original's message procedure draws the
        text without typing, presents and yields, census a99abe5292620a89:183, :229-237); no voice is
        played, so none paces it; after them a line end clears an ADV page without a form feed, a draw of the next
        step (:246, :252-267)."""
        self.take_voice(s)
        s.carried = None
        s.unit_end()  # skip mode holds no turn
        s.fed = self.line_end(s, o) and s.style == g.Window.ADV
        end = self.grid.yields(s.t, self.skip)
        end = self.resumed(s, end) if flag_of(o) & g.MsgFlags.WAIT else end
        s.drawn = max(s.drawn, end if s.fed else s.t)
        return end

    def resumed(self, s: Session, natural: int) -> int:
        """Where a player's wait ends (a choice, a menu, a wait for a click, a waiting message; script.md section 5: at
        the vblank of the input), `natural` its own end (its earliest: the session has run its threads up to it): for
        the oracle, where given for this run of its command (`Pacing.resumes`, `Session.resume`, taken once), at the
        reference's resume frame when that is not before `natural`, else at the first vblank at or after `natural` in
        that frame's place in the cycle of the grid's vblank times (the reference's 17, 17, 16 ms: a session behind
        the reference's clock cannot resume where it did, but its vblanks round as the reference's then; ruling
        W3-R53); a choice's input as far into that frame as the reference's came (its options panel reads it at a pass
        of its threads, ruling W3-R57)."""
        given, s.resume = s.resume, None
        grid = self.grid
        if given is None:
            return natural
        frame, into = given
        if grid.time(frame) + into >= natural:
            return grid.time(frame) + into
        k = grid.frame(grid.at(natural - into))
        return grid.time(k + (frame - k) % grid.period_us.denominator) + into
