# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the reference player's traces (`utsusemi trace`), read as outputs.
"""Whether T-TRACE's oracle session stays on the reference's path (`docs/design/testing.md` T-TRACE, ruling W3-R62):
the trace's commands its session leaves unmatched (`departed`, B1) and the state its scene was entered with against
the states the whole-game replay enters the scene with (`unreached`, M1).

- **The path.** A trace's command at a site its laid-out units hold an op for that matches none of the session's steps
  is a command the session did not run where the reference did: a branch taken otherwise. The commands before the
  trace's first command of its scene are its opening run, which the session, starting at the scene, never runs: the
  game's start-up scenario the engine runs before its Main (the stub Main of a scene entered directly calls the scene
  then), and a trace entered from the title its Main up to its call of the scene; they are counted by unit. Every other
  unmatched command at such a site fails, and so does an unmatched tail (the commands after the last matched one) that
  holds one, each naming the first; a trace that matched no command fails. The commands at sites the lowering keeps no
  op for (folded, refused) are counted only.
- **The state.** The session reads some of the variables its scene was entered with before it stores them (its
  `Step.entry`): those, as far as its last matched command, steer the path the comparison sees. Some state the
  whole-game replay enters the scene with (`replay.Reach.entries`: the variables the unit and its callees read; None, a
  value the replay does not know, matches any) must give each of them the value the session read, else the trace's
  state input is one no player's game enters the scene with there, and the trace fails, naming the variables. A
  variable the session stores before it reads it steers nothing (the lowering's registers and the local words it
  holds its computed locals in, which a unit zeroes at its start; a local word the original left a result in that the
  scene overwrites first)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence, Set

from ..gen import ops as g
from ..ir.clock import Step
from ..ir.replay import Frozen, Var
from .tracecheck import Event
from .traceclock import Match


def matched(evs: Sequence[Event], ms: Sequence[Match]) -> list[bool]:
    """Per command of `evs`, whether it matched (`ms`, matched in order from `evs`)."""
    out: list[bool] = []
    k = 0
    for e in evs:
        hit = k < len(ms) and (ms[k].file, ms[k].off, ms[k].ref_ms) == (e.file, e.off, e.t0)
        out.append(hit)
        k += hit
    return out


def departed(
    name: str,
    scene: str,
    evs: Sequence[Event],
    ms: Sequence[Match],
    kept: Set[tuple[str, int]],
    counts: Counter[str],
    h: Callable[[str], str],
) -> tuple[list[str], Counter[str]]:
    """The failures of a trace (`scene`'s commands `evs`, matched `ms`) whose session left the reference's path (the
    module text; `kept`: the sites (unit, source offset) its laid-out units hold an op for; `name`: the check's; `h`:
    a unit's hash) and its opening run's commands at such sites by unit hash; `counts` gets the unmatched commands by
    kind."""
    hit = matched(evs, ms)
    first = next((k for k, e in enumerate(evs) if e.file == scene), len(evs))
    last = max((k for k, x in enumerate(hit) if x), default=-1)
    lost = [k for k, e in enumerate(evs) if not hit[k] and (e.file, e.off) in kept]
    opening = Counter(h(evs[k].file) for k in lost if k < first)
    past = [evs[k] for k in lost if k >= first]
    tail = [evs[k] for k in lost if k > last]
    counts.update(
        unmatched_opening_kept=sum(opening.values()),
        unmatched_kept_past_opening=len(past),
        unmatched_tail=len(evs) - last - 1,
        unmatched_tail_kept=len(tail),
    )
    if not ms:
        return [f"{name}: trace {h(scene)} matched none of its {len(evs)} commands"], opening
    bad = []
    if past:
        bad.append(
            f"{name}: trace {h(scene)} leaves the reference's path: {len(past)} of its commands at sites its units "
            f"hold match no step of its session past its opening run, the first at ({h(past[0].file)}, "
            f"{past[0].off:#x})"
        )
    if tail:
        bad.append(
            f"{name}: trace {h(scene)} ends off the reference's path: its unmatched tail of {len(evs) - last - 1} "
            f"commands holds {len(tail)} at sites its units hold, the first at ({h(tail[0].file)}, {tail[0].off:#x})"
        )
    return bad, opening


def read(steps: Sequence[Step], ms: Sequence[Match]) -> dict[Var, int]:
    """The variables of the state its scene was entered with that the session read before storing them (`Step.entry`),
    as far as its last matched command's steps (`ms`), with the values read."""
    upto = ms[-1].step + len(ms[-1].ops) if ms else 0
    return {x: v for st in steps[:upto] for x, v in st.entry}


def unreached(read_: Mapping[Var, int], entries: Set[Frozen]) -> dict[Var, tuple[int, int]] | None:
    """None when some state the whole-game replay enters the unit with (`entries`) gives every variable the session
    read (`read_`) the value it read (an entry's None matches any); else the variables of the closest entry that
    differ, each with the value read and the entry's (empty: the replay never enters the unit; `replay.Reach.entries`,
    ruling W3-R62 M1)."""

    def differ(entry: Frozen) -> dict[Var, tuple[int, int]]:
        got = dict(entry)
        return {x: (v, e) for x, v in read_.items() if (e := got.get(x, 0)) is not None and e != v}

    misses = [differ(e) for e in sorted(entries, key=repr)]
    if any(not m for m in misses):
        return None
    return min(misses, key=lambda m: (len(m), sorted(m.items())), default={})


def state_failures(
    name: str,
    scene: str,
    steps: Sequence[Step],
    ms: Sequence[Match],
    entries: Set[Frozen],
    counts: Counter[str],
    h: Callable[[str], str],
) -> list[str]:
    """The failure of a trace whose session read a state its scene is never entered with (`unreached`; `entries`: the
    replay's for its scene; `h`: a unit's hash); `counts` gets the variables read."""
    got = read(steps, ms)
    counts.update(state_variables_read=len(got), state_traces=1)
    miss = unreached(got, entries)
    if miss is None:
        return []
    counts["state_unreached"] += 1
    shown = ", ".join(f"{g.ValKind(k).name}{i}={v} (replay {e})" for (k, i), (v, e) in sorted(miss.items()))
    return [
        f"{name}: trace {h(scene)} was entered with a state the whole-game replay never enters its scene with, "
        f"where its session read it: {shown or 'the replay never enters its scene'}"
    ]
