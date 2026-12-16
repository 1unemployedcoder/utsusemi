# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: script.md sections 5-6, render.md section 2 (the time rule).
"""Pass 4's clock records (`timeline`): the pacing the clock runs with, the assets in use after an op, one op on the
clock, the choosers of a session and the virtual clock's arithmetic (script.md section 5, "The VM clock", ruling
W3-R22): integer microseconds from the session's start on a vblank grid (`Grid`: the PSP's vblank of render.md
section 2, 16.68 ms each, or the oracle's frame of the reference); an op runs in the VM step of the vblank its
virtual start falls in (at or after vblank k and before vblank k + 1), so its result is presented at the next
vblank; a time wait of d ends at its start plus d (an `ms` operand is d x 1000 us exactly, a fractional length
rounds up to the us); a frame yield ends at the next vblank after its start; a yield loop on a condition ends at the
first vblank at or after the condition's time, at least one yield after its start; an effect's elapsed time counts
from its op's virtual start, never below zero."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from typing import TYPE_CHECKING

from ..gen import params
from . import model as ir

if TYPE_CHECKING:
    from .presents import Request

VBLANK_MS = Fraction(str(params.CONVERTER_IR_PARAMS_VBLANK_MS))
VBLANK_US = int(VBLANK_MS * 1000)  # 16 680: the runtime's vblank in whole us (exact for the spec's 16.68 ms)
assert VBLANK_US == VBLANK_MS * 1000


@dataclass(frozen=True)
class Glyphs:
    """A message's glyph nodes as the typing primitive reveals them (script.md section 6, analysis note A-15 section
    2.1): its glyphs, and per ruby reading over a word of them the glyph the word starts at, the word's glyphs and the
    reading's glyphs (each reading glyph a node of its own, spread over its word's time)."""

    count: int
    rubies: tuple[tuple[int, int, int], ...] = ()


# A curve's eased factor F (1/65536) at an elapsed time and a total time (ms), by the curve's identity: the front end
# knows the shapes (analysis note A-8 section 3.5; `Pacing.factor`)
Factor = Callable[[str, int, int], int]


# A traced frame sequence (`Pacing.seq_anchors`): its anchor and its frames' decodes and presents after it on the
# reference's engine clock (ms)
SeqAnchor = tuple[int, tuple[int, ...], tuple[int, ...]]


@dataclass(frozen=True)
class Pacing:
    """What the clock needs besides the ops: each sound's and movie's play length in ms by asset identity, the auto
    delay per byte (the header's auto table at the player's setting), each track's length in ms (None: looping),
    per `MSG` (unit, source offset) the bytes auto mode counts where they are not the op's own `auto_bytes` and the
    glyphs it types where they are not the ones it reveals (`Glyphs`: the JP pacing of the oracle, the original's text
    with its ruby readings), the header's speed table (per typing speed: the glyph interval, the glyph fade-in and a
    page break's form feed, ms; the typing primitive counts its steps at its polls, `textpoll`), the player's typing
    speed, the header's auto table (the delay per byte per auto-wait setting, for a scene's override) and, for the
    oracle, the original's page breaks (unit, site: each runs where its seen flag is read, `timeline.Timeline`'s
    `seen`; in place of the `PAGE` ops over a shown page) and the messages that end their line in the original's
    text (in place of the ops' `line_end`, which follows the displayed text's continuation mark); each flipbook's
    interval between its patterns in ms by asset identity (ruling W3-R34); for the oracle's skip-mode run, per site
    (unit, source offset) the occurrences its trace's input ran in normal play (the skip key up, ruling W3-R38); for
    the oracle, the reference's rain redraws in place of the multiples of RAIN's `redraw` (ruling W3-R40): per site and
    occurrence of a traced command, the redraws after its start up to the next one's, each as the vblanks after the one
    the command's start falls in and its offset into that frame (us; `threads`); for the oracle, the reference's
    motion-manager ticks of each traced shake in place of the session's grid (ruling W3-R45): per site and occurrence
    of the shake's command, its ticks in order, each placed likewise (`Ticks`, `effects`); per page id
    the typing nodes before each glyph index, as sums (a glyph record, but a ruby one, which types with its base glyph
    and has no reveal delay of its own, ruling LR-17, and the spaces typed before it, its record's space count,
    formats.toml [text.glyph], each a typing node of the message that reveals the glyph after it, ruling W3-R48; the
    last sum's index is the page's glyph count; None: each glyph record one node); each
    curve's eased factor as the original computes it, for the level steps of the running effects' present requests
    (`presents`, analysis note A-16; None: every curve linear); for the oracle, the reference's resume after each of
    the player's waits (a choice, a menu, a wait for a click, a waiting message it ran with its auto advance off): per
    site and occurrence of its command, the frame of the grid the wait ends at (ruling W3-R53; None: each its own);
    each frame sequence's rate in frames per second by asset identity (a BG_SEQ's frames fall due at its anchor plus
    floor(k x 1000 / fps) ms, ruling W3-R59; the oracle's session too runs its own sequences, ruling W3-R62); for the
    oracle, per site and occurrence of the command that started each traced sequence its anchor and its frames' decodes
    and presents on the reference's engine clock (ms), against which the session checks its own rate (`threads`)."""

    lengths: Mapping[str, Fraction]
    delay_per_byte_ms: Fraction
    tracks: Mapping[str, int | None] = field(default_factory=dict)
    msg_bytes: Mapping[tuple[str, int], int] | None = None
    msg_glyphs: Mapping[tuple[str, int], Glyphs] | None = None
    speeds: Mapping[int, tuple[int, int, int]] = field(default_factory=dict)
    text_speed: int = 0
    auto_table: Mapping[int, Fraction] = field(default_factory=dict)
    page_breaks: frozenset[tuple[str, int]] | None = None
    line_ends: frozenset[tuple[str, int]] | None = None
    flipbooks: Mapping[str, int] = field(default_factory=dict)
    normal_play: Mapping[tuple[str, int], frozenset[int]] = field(default_factory=dict)
    rain_dues: Mapping[tuple[str, int], Mapping[int, tuple[tuple[int, int, int], ...]]] | None = None
    shake_ticks: Mapping[tuple[str, int], Mapping[int, tuple[tuple[int, int], ...]]] | None = None
    nodes: Mapping[str, tuple[int, ...]] | None = None
    factor: Factor | None = None
    resumes: Mapping[tuple[str, int], Mapping[int, tuple[int, int]]] | None = None
    sequences: Mapping[str, int] = field(default_factory=dict)
    seq_anchors: Mapping[tuple[str, int], Mapping[int, SeqAnchor]] | None = None


@dataclass(frozen=True)
class Ticks:
    """A shake's ticks on the motion manager's grid (script.md section 5, ruling W3-R45): the first (us) and the
    spacing (the op's `tick`, us), or the ones given (the oracle's, the reference's own, us in order), the spacing
    continuing after the last; tick k is the k-th (1-based; the 0-th one spacing before the first)."""

    first: int
    step: int
    given: tuple[int, ...] = ()

    def _base(self) -> tuple[int, int]:
        return (self.given[-1], len(self.given)) if self.given else (self.first, 1)

    def at(self, k: int) -> int:
        """Tick k's time (us)."""
        if 1 <= k <= len(self.given):
            return self.given[k - 1]
        base, j = (self.given[0] if self.given else self.first, 1) if k < 1 else self._base()
        return base + (k - j) * self.step

    def after(self, t: int) -> int:
        """The index of the first tick after `t` (us)."""
        k = bisect_right(self.given, t)
        if k < len(self.given):
            return k + 1
        base, j = self._base()
        return j if t < base else j + (t - base) // self.step + 1

    def last(self, span: int) -> int:
        """The time (us) `span` us after the 0-th tick counted in ticks (a whole number of spacings: that tick)."""
        k, rest = divmod(span, self.step)
        return self.at(k) + rest


@dataclass(frozen=True)
class Assets:
    """The assets in use after an op (asset identities): pictures (objects, outgoing layers, the background, a rule
    mask or sequence while its transition runs), music per group (BGM, ambience, the third group: the loops), sound
    effects and the voice while they play, and the text page shown."""

    pictures: frozenset[str] = frozenset()
    bgm: frozenset[str] = frozenset()
    ambience: frozenset[str] = frozenset()
    group8: frozenset[str] = frozenset()
    se: frozenset[str] = frozenset()
    voice: frozenset[str] = frozenset()
    text: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Step:
    """One op on the clock: its unit, body index and source offset, its name, the frame it runs at (the vblank whose
    step runs it: the one its virtual start falls in), the frame its wait's end falls in (its own frame when it does
    not wait), the assets in use after it, its virtual start and wait's end (us), and the seen units (unit, site) the
    session read since the step before it, in order (ruling W3-R31: the way the script took between two commands,
    which T-TRACE's reference side follows) and the timed changes it started but shakes (`presents.Request`, each with
    its start on the session's clock: T-TRACE pairs each with the original's own wait of the same time and places its
    requests on both clocks, testing.md T-TRACE, analysis note A-16, ruling W3-R59)."""

    unit: str
    index: int
    src: int | None
    op: str
    frame: int
    end: int
    assets: Assets
    stub: bool = False  # an object op that met a state the whole-game replay never reaches at its site
    us: int = 0
    us_end: int = 0
    reads: tuple[tuple[str, int], ...] = ()
    levels: tuple[Request, ...] = ()
    ready: int | None = None  # a choice's: the frame its options are up for the player's input in (ruling W3-R55 M2)
    chosen: int | None = None  # a choice's: the frame the player's input came in, its options taken down (W3-R57)
    # the variables of the state the session was entered with that it first read in this step, with their values
    # (`session.Session.entry`; T-TRACE's state check, ruling W3-R62 M1)
    entry: tuple[tuple[tuple[int, int], int], ...] = ()
    # a wait on changes an earlier op may have started: when that wait ended and the changes, each (start, end) in us
    # (`session.Session.hold`; the preload plan's bound, `preload.Bounds`)
    held: tuple[int, tuple[tuple[int, int], ...]] | None = None

    @property
    def ms(self) -> Fraction:
        return Fraction(self.us, 1000)


Chooser = Callable[[str, ir.Op, list[int]], int]  # (unit, CHOICE/MENU op, the results offered) -> the result


def first_offered(unit: str, o: ir.Op, offered: list[int]) -> int:
    """A chooser: the first result offered."""
    del unit, o
    return offered[0]


def cycling() -> Chooser:
    """The planning chooser: at its k-th visit a site takes the k-th result offered (round), so a loop that asks
    again until another answer is given ends."""
    visits: dict[tuple[str, int | None], int] = {}

    def choose(unit: str, o: ir.Op, offered: list[int]) -> int:
        k = visits.get((unit, o.src), 0)
        visits[(unit, o.src)] = k + 1
        return offered[k % len(offered)]

    return choose


class Covering:
    """Choosers whose sessions together take every option of every choice they meet (ruling W4-R18 item 5; an
    accumulator over every unit's sessions): at each visit a site takes the first result offered that no session has
    taken there yet, else the cycling chooser's (`cycling`), so a loop that asks again until another answer is given
    ends. A unit's sessions (`choosers`) run while the last one took a result none had taken and a site its sessions
    met has one left (each session is run before the next chooser is asked for); run callees before their callers
    (`callees_first`), a caller's sessions do not repeat the options its callees' own sessions took. `offered` and
    `taken` hold per choice site (unit, source offset) the results offered and taken; `uncovered` the (site, result)
    pairs offered and never taken: the remainder a flag or the state a caller brings decides."""

    def __init__(self) -> None:
        self.offered: dict[tuple[str, int | None], set[int]] = {}
        self.taken: dict[tuple[str, int | None], set[int]] = {}
        self.sessions = 0
        self._fresh = False

    def choosers(self) -> Iterator[Chooser]:
        """The choosers of one unit's sessions, one per session."""
        met: set[tuple[str, int | None]] = set()
        first = True
        while first or (self._fresh and any(self.offered[x] - self.taken[x] for x in met)):
            first = False
            self.sessions += 1
            self._fresh = False
            yield self._chooser(met)

    def _chooser(self, met: set[tuple[str, int | None]]) -> Chooser:
        visits: dict[tuple[str, int | None], int] = {}

        def choose(unit: str, o: ir.Op, offered: list[int]) -> int:
            site = (unit, o.src)
            met.add(site)
            k = visits.get(site, 0)
            visits[site] = k + 1
            self.offered.setdefault(site, set()).update(offered)
            taken = self.taken.setdefault(site, set())
            got = next((r for r in offered if r not in taken), offered[k % len(offered)])
            if got not in taken:
                self._fresh = True
                taken.add(got)
            return got

        return choose

    def uncovered(self) -> list[tuple[tuple[str, int | None], int]]:
        """The results offered and never taken, by site."""
        return sorted(
            ((site, r) for site, rs in self.offered.items() for r in rs - self.taken.get(site, set())),
            key=lambda x: (x[0][0], -1 if x[0][1] is None else x[0][1], x[1]),
        )


def callees_first(units: Mapping[str, ir.Unit]) -> list[str]:
    """The units' names, each after every unit it calls (directly or through others; a call cycle in name order),
    else in name order: the order `Covering`'s sessions run in."""
    calls = {
        n: sorted({o["unit"].name for o in u.ops() if o.name == "CALL" and isinstance(o["unit"], ir.UnitRef)})
        for n, u in units.items()
    }
    out: list[str] = []
    seen: set[str] = set()
    for root in sorted(units):
        stack = [(root, iter(calls[root]))]
        if root in seen:
            continue
        seen.add(root)
        while stack:
            name, todo = stack[-1]
            nxt = next((c for c in todo if c in calls and c not in seen), None)
            if nxt is None:
                stack.pop()
                out.append(name)
            else:
                seen.add(nxt)
                stack.append((nxt, iter(calls[nxt])))
    return out


def us(ms: Fraction | int) -> int:
    """A duration of `ms` in whole us (rounded up: a wait never ends before its time; none below zero)."""
    return max(0, math.ceil(Fraction(ms) * 1000))


def elapsed(now: int, start: int) -> int:
    """An effect's elapsed time (us) at the scene time `now`: from its op's virtual start, never below zero (an op
    whose virtual start falls later in the frame than the vblank its step runs at has not begun then)."""
    return max(0, now - start)


@dataclass(frozen=True)
class Grid:
    """The vblank grid a session runs on (script.md section 5): vblank k at k x `period_us`, rounded up to the whole
    us (exact for the PSP's 16 680 us; the oracle's 1000 / 60 ms frame of the reference, ruling W3-R22, is not whole).
    The VM step at vblank k runs every op whose virtual start is at or after vblank k and before vblank k + 1 (the
    frame the start falls in: `frame`)."""

    period_us: Fraction

    def time(self, k: int) -> int:
        """Vblank k's time (us)."""
        p = self.period_us
        return -(-k * p.numerator // p.denominator)

    def frame(self, t: int) -> int:
        """The vblank whose VM step runs an op whose virtual start is `t` (us): the last vblank at or before it."""
        p = self.period_us
        return t * p.denominator // p.numerator

    def at(self, t: int) -> int:
        """The time (us) of the first vblank at or after `t`."""
        k = self.frame(t)
        return t if self.time(k) == t else self.time(k + 1)

    def yields(self, t: int, n: int = 1) -> int:
        """The end (us) of `n` frame yields from `t`: each ends at the next vblank after the time it starts."""
        return self.time(self.frame(t) + n) if n > 0 else t

    def polled(self, t: int, cond: int) -> int:
        """The end (us) of a yield loop started at `t` on a condition that holds from `cond` on: the first vblank at
        or after `cond`, at least one yield after `t`."""
        return max(self.yields(t), self.at(cond))

    def whole(self, ms: Fraction) -> int:
        """The whole frames of this grid in a duration of `ms` (the frames a typing time or a form feed holds)."""
        return math.floor(Fraction(ms) * 1000 / self.period_us)


PSP = Grid(Fraction(VBLANK_US))  # the runtime's vblank: the planning run's and the runtime's grid
