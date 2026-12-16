# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (PAGE, MSG, JUMP, JUMP_IF, CALL), text.md sections 2 and 6.
"""The paths through a unit's body that pass 3 (`layout`) follows and its check walks (INV-CONV-6, ruling LR-245):
every message is laid out on the page the paths that reach it show, and the check proves it on the laid-out unit.

- Page ids: a unit's window page `n` is `<unit>/p<n>`, its place in the unit's pages (`page_id`); `PAGE.select` and a
  message's `pages` count on from a page (`selected`).
- Flow: a `JUMP` goes to its label, a `JUMP_IF` to its label or on (both sides: the layout and the check have no
  variables, so a branch on any value, the system value `skipping` among them, is taken both ways), `RET` and `END` end
  the unit's path, and control falls past every other item (`ENDS`, `target`).
- The layout's walk (`Paths`): the layout lays a unit out in body order, and the runtime finds a message's page again
  in body order too (a load's page restore and the backlog walk back to the nearest `PAGE` before it, text.md section
  6); a path that jumps to a label never saw the page body order carries there (record 461: a message on a branch only
  skip mode takes, after the style change, typed on the reading branch's page). So a message is laid out on a page it
  continues only where every path that reaches it brings that page as body order has it: `Paths` keeps, per label,
  the page each forward jump brought (a key: None where the next message starts a page whatever came, `MERGED` where
  the walk was merged already), and a label whose jumps' keys differ from body order's is merged (`arrive`): the
  layout's next message starts a page of its own, which every path then shows alike. A backward jump's key is compared
  with what its label was given; a label it differs from is merged in the next walk (`conflicts`), until no new one
  appears. The pages a merged label's paths bring are told with it (whether the merge changes what a path shows).
- The check (`check`) walks every path of a laid-out unit from its start with the runtime's text state (text.md
  section 6): the page bound (none at the unit's start: ruling LR-53; none after a `CALL` of a unit that shows text,
  whose pages are its own) and the glyphs its messages revealed; `PAGE` binds its page (the text-flood's page selected
  by a variable is that page's own state), a `MSG` reveals up to its `reveal_end` on its last page. A message fails
  where a path reaches it with no page bound, where it types past its page's end (or onto a page the unit lacks),
  where it would type below what its page already shows (its text would never appear), where two paths reach it
  with different page states (its glyphs were laid out for one of them), and where the paths' state is not the one
  the unit's ops give in their order (a load's page restore and the backlog read them so). A reveal a register
  computes (the text-flood's) is checked for its page only."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Mapping
from dataclasses import dataclass, field
from typing import Final

from ..gen import ops as g
from . import model as ir

ENDS = frozenset({"JUMP", "RET", "END"})  # the ops control never falls past
MERGED: Final = "merged"  # the page key of a walk merged already (`Paths`)

# the page a path shows: a page id, the text-flood's page selected by a variable (its first page's id), or none
Shown = str | tuple[str, str] | None
Revealed = int | None  # the glyphs a path's messages revealed on its page; None: a register computed them


def page_id(unit: str, n: int) -> str:
    """The id of a unit's page `n` (from 0, in order: PAGE's `select` counts on from its page)."""
    return f"{unit}/p{n}"


def selected(page: str, k: int) -> str:
    """The page `k` after the page `page` of the same unit (PAGE's `select`, the text-flood's page for its count)."""
    unit, _, n = page.rpartition("/p")
    return page_id(unit, int(n) + k)


def target(it: ir.Item) -> str | None:
    """The label a `JUMP` or `JUMP_IF` goes to; None for every other item."""
    if isinstance(it, ir.Op) and it.name in ("JUMP", "JUMP_IF"):
        t = it["target"]
        assert isinstance(t, ir.LabelRef)
        return t.name
    return None


@dataclass
class Paths:
    """One walk of a unit's body in order with the pages its paths bring each label (see the module text): `merged`
    the labels a backward jump disagreed with in an earlier walk, with the pages those jumps brought; `conflicts` those
    this walk found."""

    body: tuple[ir.Item, ...]
    merged: Mapping[str, list[Hashable]] = field(default_factory=dict)
    conflicts: dict[str, list[Hashable]] = field(default_factory=dict)
    labels: dict[str, int] = field(init=False)
    arriving: dict[str, list[Hashable]] = field(init=False, default_factory=dict)
    given: dict[str, Hashable] = field(init=False, default_factory=dict)
    live: bool = field(init=False, default=True)  # whether control falls past the item walked last

    def __post_init__(self) -> None:
        self.labels = {it.name: k for k, it in enumerate(self.body) if isinstance(it, ir.Label)}

    def passed(self, k: int, key: Hashable) -> None:
        """Item `k` walked, `key` the page after it: a jump's recorded for its label (forward) or compared with what
        the label was given (backward)."""
        it = self.body[k]
        to = target(it)
        if to is not None and self.labels[to] > k:
            self.arriving.setdefault(to, []).append(key)
        elif to is not None and self.given.get(to, MERGED) != MERGED and key != self.given[to]:
            self.conflicts.setdefault(to, []).append(key)
        self.live = not (isinstance(it, ir.Op) and it.name in ENDS)

    def arrive(self, name: str, own: Hashable) -> tuple[bool, list[Hashable]]:
        """At label `name`, `own` body order's page: whether the label is merged and, when it is, the pages its paths
        bring (a backward jump's from an earlier walk among them)."""
        keys = [*self.arriving.pop(name, []), *([own] if self.live else [])]
        self.live = True
        merged = name in self.merged or any(k != own for k in keys)
        self.given[name] = MERGED if merged else own
        return merged, [*keys, *self.merged.get(name, [])] if merged else []


def _msg(o: ir.Op, page: Shown, shown: Revealed, glyphs: Mapping[str, int]) -> tuple[str | None, Shown, Revealed]:
    """A message on a path: its finding (None when the runtime shows it) and the state after it."""
    reveal, pages = o["reveal_end"], o["pages"]
    assert isinstance(reveal, ir.Val) and isinstance(pages, int)
    if page is None:
        return "shows no page", None, None
    if isinstance(page, tuple):  # the text-flood's selected page: which one is the variable's
        return None, page, None
    last = selected(page, pages - 1)
    if reveal.kind != g.ValKind.IMM:
        return (None if last in glyphs else f"types past its page's end ({last} is not a page)"), last, None
    if last not in glyphs or reveal.payload > glyphs[last]:
        return f"types past its page's end ({reveal.payload} of {glyphs.get(last, 0)} on {last})", last, reveal.payload
    if pages == 1 and shown is not None and reveal.payload < shown:
        return f"types below what its page shows ({reveal.payload} after {shown} on {page})", last, reveal.payload
    return None, last, reveal.payload


def _step(
    it: ir.Item, page: Shown, shown: Revealed, glyphs: Mapping[str, int], shows_text: Callable[[str], bool]
) -> tuple[Shown, Revealed, str | None]:
    """An item that is no jump on a path: the state after it, and a message's finding."""
    if isinstance(it, ir.Op) and it.name == "CALL":
        callee = it["unit"]
        if isinstance(callee, ir.UnitRef) and shows_text(callee.name):
            return None, 0, None
    elif isinstance(it, ir.Op) and it.name == "PAGE":
        ref, sel = it["page"], it["select"]
        assert isinstance(ref, ir.TextRef) and isinstance(sel, ir.Val)
        return (selected(ref.unit, sel.payload) if sel.kind == g.ValKind.IMM else (ref.unit, "select")), 0, None
    elif isinstance(it, ir.Op) and it.name == "MSG":
        what, page, shown = _msg(it, page, shown, glyphs)
        return page, shown, what
    return page, shown, None


def check(
    unit: ir.Unit, glyphs: Mapping[str, int], shows_text: Callable[[str], bool] = lambda _: False
) -> list[tuple[int, str]]:
    """The messages of a laid-out unit that some path shows wrongly (see the module text): (source offset, finding),
    the first finding per message, in source order; `glyphs` each window page's glyph records by id, `shows_text`
    whether a unit a `CALL` names shows text."""
    body = unit.body
    labels = {it.name: k for k, it in enumerate(body) if isinstance(it, ir.Label)}
    ordered: dict[int, tuple[Shown, Revealed]] = {}  # each message's state in the order of ops (restore, backlog)
    state: tuple[Shown, Revealed] = (None, 0)
    for k, it in enumerate(body):
        if isinstance(it, ir.Op) and it.name == "MSG":
            ordered[k] = state
        state = _step(it, *state, glyphs, shows_text)[:2]
    met: dict[int, set[tuple[Shown, Revealed]]] = {}
    found: dict[int, str] = {}
    seen: set[tuple[int, Shown, Revealed]] = set()
    todo: list[tuple[int, Shown, Revealed]] = [(0, None, 0)]
    while todo:
        k, page, shown = todo.pop()
        while k < len(body) and (k, page, shown) not in seen:
            seen.add((k, page, shown))
            it, to = body[k], target(body[k])
            if isinstance(it, ir.Op) and it.name == "JUMP" and to is not None:
                k = labels[to]
                continue
            if to is not None:
                todo.append((labels[to], page, shown))
            elif isinstance(it, ir.Op) and it.name in ENDS:
                break
            if isinstance(it, ir.Op) and it.name == "MSG":
                met.setdefault(k, set()).add((page, shown))
            page, shown, what = _step(it, page, shown, glyphs, shows_text)
            if what is not None:
                found.setdefault(k, what)
            k += 1
    for k, states in met.items():
        o = body[k]
        assert isinstance(o, ir.Op)
        reveal = o["reveal_end"]
        computed = isinstance(reveal, ir.Val) and reveal.kind != g.ValKind.IMM
        got = {p for p, _ in states} if computed else states
        if len(got) > 1:
            found.setdefault(k, f"meets its page in a state that differs by the path ({len(states)} states)")
        elif got != ({ordered[k][0]} if computed else {ordered[k]}):
            found.setdefault(k, "meets its page in another state than the order of its unit's ops gives (restore)")
    out: list[tuple[int, str]] = []
    for k, what in found.items():
        o = body[k]
        assert isinstance(o, ir.Op) and o.src is not None
        out.append((o.src, what))
    return sorted(out)
