# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the game's message procedure as the census decompiles it (a99abe5292620a89, cited
# where used) and the choice procedure's close (8841e50a96ff1b7a:17-32).
"""The name plate's two bits of a MSG (`msg_flags.plate`, `msg_flags.plate_open`; ruling W3-R59, record 128 M5):
whether a message, in the ADV style, first presents its name plate's frame, decided on the original's text along the
whole-game replay's paths (`ir.replay`, ruling W3-R2) by the original's rule, so that the planning run, the oracle's
sessions and the runtime read bits and never the original's speakers, which the English text partitions otherwise.

The rule (census a99abe5292620a89:145-153): a message with a speaker presents its plate when its speaker
differs from the one the plate shows (sub_0373, :58-65), which it then shows (in NVL only kept, sub_03e1, :67-70); a
message without one presents its plate (drawn empty, sub_0293, :49-56) when it opens its backlog line, no message
having joined the line yet (:149-151). The line is the backlog record a message joins unless the backlog is off
(0x144's setting, sub_0429 returns at once, :74, :437); it is pushed, opening the next one, by a message that ends its
line (:296; a text ending in the continuation mark `&` does not, :332-339), a line break (0x142, sub_177f, :416-418), a
backlog-only line (0x143, :427-433), a page break (0x141, sub_15ff, :377), a hide of a shown ADV window (sub_22d2,
:628-629) and a choice (8841e50a96ff1b7a:18). The plate's speaker is cleared by a message's line end (:301-306), a page
break (:394-399, over a page not cleared: a cleared page was cleared with its speaker), the hide of a shown ADV window
(:628-632) and a choice or the chapter menu (8841e50a96ff1b7a:24-25, called at :517, :699). A style change hides a shown
window first (sub_2756, :711-718).

A site whose ADV visits all decide alike takes `plate` when they present; one met both ways takes `plate_open`: the
runtime presents its plate when the message opens the runtime's own backlog line (no message has joined it since the
session's start or the last entry the runtime pushed: a MSG with `line_end`, a BACKLOG_ADD, a CHOICE's or a MENU's log;
the backlog off, a message joins nothing), allowed only where that equals the original's decision at every visit the
replay meets (else `PlatesError`). The English plates the runtime draws follow the English text: where the original
presents no plate but the English name changes (one original speaker, several English names), the new name is drawn
with the message's first present; where the original presents its plate though the English name is the same (several
speakers, one English name), the plate's frame presents unchanged (`Plates.drawn`, counted)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Hashable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from ..common import ConverterError, JsonObject
from ..gen import ops as g
from ..ir import model as ir

if TYPE_CHECKING:
    from ..ir.layout import UnitLayout
    from ..ir.text import Texts
    from .lower import Game

PAGE_BREAK, LINE_BREAK = 0x141, 0x142  # the folded commands that push the line (and, the page break, clear the plate)
PLATE, PLATE_OPEN = int(g.MsgFlags.PLATE), int(g.MsgFlags.PLATE_OPEN)

__all__ = ["PLATE", "PLATE_OPEN", "Plates", "PlatesError", "State", "bits", "decide"]


class PlatesError(ConverterError):
    """A message whose plate the original presents on one path and not on another where the runtime's own backlog
    line does not decide it alike (no bit can say it)."""


@dataclass(frozen=True)
class State:
    """The message state the rules read: the window style, whether the window is shown, the speaker the original's
    plate shows (None: cleared), whether the original's backlog line is open (no message joined it), whether the
    backlog is off, whether the runtime's backlog line is open and the English name the runtime's plate shows."""

    style: int = int(g.Window.ADV)
    shown: bool = False
    speaker: str | None = None
    open: bool = True
    off: bool = False
    runtime_open: bool = True
    english: str = ""

    def pushed(self) -> State:
        """The original's backlog line pushed (`sub_0429` with its first argument): the next one opens, unless the
        backlog is off (then nothing changes)."""
        return self if self.off else replace(self, open=True)

    def cleared(self) -> State:
        """The original's line pushed and its plate's speaker cleared (the runtime's plate with it)."""
        return replace(self.pushed(), speaker=None, english="")

    def logged(self) -> State:
        """The runtime pushed a backlog entry (a BACKLOG_ADD, a CHOICE's or MENU's log): its line opens, unless the
        backlog is off."""
        return self if self.off else replace(self, runtime_open=True)


@dataclass
class Plates:
    """The rules as a replay observer (`ir.replay.Observer`) over the lowered units (`bodies`): per message site its
    original speaker and whether it ends its line in the original's text (`speakers`), whether it ends its line in the
    runtime's (`line_ends`: the laid-out MSG's `line_end`) and its English name (`english`), and per unit its folded
    page and line breaks by the body index they run before (`breaks`); `met` collects per message site met in ADV the
    (original's decision, the runtime's backlog line open) pairs, `drawn` the English names' cases per site."""

    bodies: Mapping[str, tuple[ir.Item, ...]]
    speakers: Mapping[tuple[str, int], tuple[str, bool]]
    breaks: Mapping[str, Mapping[int, tuple[int, ...]]]
    line_ends: Mapping[tuple[str, int], bool] = field(default_factory=dict)
    english: Mapping[tuple[str, int], str] = field(default_factory=dict)
    met: dict[tuple[str, int], set[tuple[bool, bool]]] = field(default_factory=dict)
    drawn: dict[tuple[str, int], set[str]] = field(default_factory=dict)

    def start(self) -> Hashable:
        return State()

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        assert isinstance(state, State)
        s = state
        if index >= 0:
            it = self.bodies[unit][index]
            for o in it.ops() if isinstance(it, ir.Batch) else [it] if isinstance(it, ir.Op) else []:
                s = self.op(s, unit, o)
        for token in self.breaks.get(unit, {}).get(index + 1, ()):  # falling through into a folded break
            s = s.cleared() if token == PAGE_BREAK else s.pushed()
        return s

    def op(self, s: State, unit: str, o: ir.Op) -> State:
        """The state after the op `o` (and, for a message, its decisions recorded)."""
        n = o.name
        if n == "MSG" and o.src is not None:
            return self.msg(s, (unit, o.src))
        if n == "WINDOW_SHOW":
            return replace(s, shown=True)
        if n in ("WINDOW_HIDE", "WINDOW_STYLE"):
            if n == "WINDOW_STYLE" and o["style"] == s.style:
                return s
            hid = s.cleared() if s.shown and s.style == g.Window.ADV else s
            style = o["style"] if n == "WINDOW_STYLE" else s.style
            assert isinstance(style, int)
            return replace(hid, style=style, shown=False)
        if n in ("CHOICE", "MENU"):  # the choice procedures' close (8841e50a96ff1b7a:517, :699 into sub_00a7)
            return replace(s.cleared().logged(), shown=True)
        if n == "BACKLOG_ADD":
            return s.pushed().logged()
        if n == "MODE" and o["mode"] == g.Mode.BACKLOG_OFF:
            return replace(s, off=o["value"] != 0)
        return s

    def msg(self, s: State, site: tuple[str, int]) -> State:
        """A message: in ADV its original decision and the runtime's line state recorded, and the English plate's case
        (`drawn`: "renamed" where the original presents no plate but the English name changes, "unchanged" where it
        presents its plate over the same English name); then the lines joined and, at a line end, pushed."""
        speaker, ends = self.speakers.get(site, ("", False))
        if s.style == g.Window.ADV:
            decided = speaker != s.speaker if speaker else s.open
            self.met.setdefault(site, set()).add((decided, s.runtime_open))
            name = self.english.get(site, "")
            if name and not decided and name != s.english:
                self.drawn.setdefault(site, set()).add("renamed")
            elif name and decided and name == s.english:
                self.drawn.setdefault(site, set()).add("unchanged")
        name = (self.english.get(site, "") or s.english) if speaker else s.english
        joined = replace(s, speaker=speaker or s.speaker, open=s.open and s.off, english=name)
        joined = replace(joined, runtime_open=s.runtime_open and s.off)
        joined = joined.cleared() if ends else joined
        return replace(joined, runtime_open=True) if self.line_ends.get(site, False) and not s.off else joined


def bits(met: Mapping[tuple[str, int], set[tuple[bool, bool]]]) -> tuple[dict[tuple[str, int], int], Counter[str]]:
    """Per message site met in ADV its plate bits (`PLATE` where every visit presents, `PLATE_OPEN` where the visits
    differ and the runtime's backlog line decides each alike, none where none presents) and the counts; `PlatesError`
    for a site met both ways that the runtime's line does not decide alike."""
    out: dict[tuple[str, int], int] = {}
    counts: Counter[str] = Counter()
    for site, pairs in met.items():
        decisions = {d for d, _ in pairs}
        if decisions == {True}:
            out[site] = PLATE
            counts["plate"] += 1
        elif decisions == {False}:
            counts["none"] += 1
        elif all(d == r for d, r in pairs):
            out[site] = PLATE_OPEN
            counts["plate_open"] += 1
        else:
            raise PlatesError(
                f"a message the original presents its plate at on some paths, not on others, where the runtime's "
                f"backlog line does not decide it alike (site {site[1]:#x}): no bit can say it"
            )
    return out, counts


def decide(game: Game, layouts: Mapping[str, UnitLayout], texts: Texts) -> tuple[dict[str, UnitLayout], JsonObject]:
    """The plate bits of every laid-out MSG (see the module text): the original's rule along the whole-game replay's
    paths over the lowered units, the runtime's backlog line from the laid-out MSGs' `line_end`; the laid-out units
    with the bits set and the facts (the sites by bits, those met in NVL only and those the replay never meets, which
    take no bit; the speaker partitions: original speakers with several English names and English names over several
    original speakers; the English plate's cases, `Plates.drawn`). `PlatesError` as `bits`."""
    from ..ir import replay

    speakers: dict[tuple[str, int], tuple[str, bool]] = {}
    english: dict[tuple[str, int], str] = {}
    breaks: dict[str, dict[int, tuple[int, ...]]] = {}
    for name, lw in game.units.items():
        msgs = {t.src: t for t in lw.texts if t.kind == "msg"}
        for o in lw.unit.ops():
            if o.name == "MSG" and o.src is not None and (t := msgs.get(o.src)) is not None:
                ends = bool(_flags(o) & g.MsgFlags.LINE_END) and not t.text.endswith("&")
                speakers[(name, o.src)] = (t.speaker, ends)
                shown = texts.by_id.get(t.id)
                english[(name, o.src)] = shown.speaker if shown is not None else ""
        at: dict[int, list[int]] = {}
        for f in lw.folded:
            if f.token in (PAGE_BREAK, LINE_BREAK):
                at.setdefault(f.at, []).append(f.token)
        breaks[name] = {k: tuple(v) for k, v in at.items()}
    line_ends = {
        (name, o.src): bool(_flags(o) & g.MsgFlags.LINE_END)
        for name, ul in layouts.items()
        for o in ul.unit.ops()
        if o.name == "MSG" and o.src is not None
    }
    obs = Plates({n: lw.unit.body for n, lw in game.units.items()}, speakers, breaks, line_ends, english)
    replay.explore({n: lw.unit for n, lw in game.units.items()}, game.roots, game.menus, obs)
    set_bits, counts = bits(obs.met)
    nvl = {site for site in speakers if site not in obs.met and site in _styled(game)}
    counts["nvl_only"] = len(nvl)
    counts["never_met"] = len(set(speakers) - set(obs.met) - nvl)
    counts["visits"] = sum(len(v) for v in obs.met.values())
    out = {name: _with_bits(ul, name, set_bits) for name, ul in layouts.items()}
    return out, {"sites": dict(sorted(counts.items())), **_partitions(speakers, english, obs.drawn)}


def _styled(game: Game) -> frozenset[tuple[str, int]]:
    """The message sites the whole-game replay met in any style (`replay.Reach.msg_styles`)."""
    return frozenset(game.reach.msg_styles) if game.reach is not None else frozenset()


def _partitions(
    speakers: Mapping[tuple[str, int], tuple[str, bool]],
    english: Mapping[tuple[str, int], str],
    drawn: Mapping[tuple[str, int], set[str]],
) -> JsonObject:
    """The speaker partitions (record 128 M5) and the English plate's cases (ruling W3-R59), counts only."""
    by_original: dict[str, set[str]] = {}
    by_english: dict[str, set[str]] = {}
    for site, (speaker, _) in speakers.items():
        name = english.get(site, "")
        if speaker and name:
            by_original.setdefault(speaker, set()).add(name)
            by_english.setdefault(name, set()).add(speaker)
    cases = Counter(c for v in drawn.values() for c in v)
    return {
        "speakers": {
            "original": len(by_original),
            "original_with_several_english": sum(len(v) > 1 for v in by_original.values()),
            "english": len(by_english),
            "english_over_several_original": sum(len(v) > 1 for v in by_english.values()),
        },
        "english_plate_sites": {"renamed": cases["renamed"], "unchanged": cases["unchanged"]},
    }


def _with_bits(ul: UnitLayout, name: str, set_bits: Mapping[tuple[str, int], int]) -> UnitLayout:
    """The laid-out unit with each MSG's plate bits set (`set_bits` by site; the others cleared)."""

    def mark(o: ir.Op) -> ir.Op:
        if o.name != "MSG" or o.src is None:
            return o
        flags = _flags(o) & ~(PLATE | PLATE_OPEN) | set_bits.get((name, o.src), 0)
        names = [x.name for x in o.spec.fixed]
        return replace(o, args=tuple(flags if n == "flags" else v for n, v in zip(names, o.args, strict=True)))

    body = tuple(mark(it) if isinstance(it, ir.Op) else it for it in ul.unit.body)
    return replace(ul, unit=replace(ul.unit, body=body))


def _flags(o: ir.Op) -> int:
    v = o["flags"]
    return v if isinstance(v, int) else 0
