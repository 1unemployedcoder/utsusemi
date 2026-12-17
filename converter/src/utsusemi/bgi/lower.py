# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bgi-coverage.toml (the lowering map), the game profile's judgements (operand
# meanings, from the game's own procedures), analysis notes A-1 and A-8 (projection, curves, the procedures'
# own curves), observed, no code.
"""Pass 1 of the converter (`docs/design/subsystems/converter.md` sections 2 and 3): the game's scenario files
lowered into IR units by `spec/bgi-coverage.toml`.

1. `program` evaluates each file's stack machine into statements; `specialize` compiles the base machine away
   (locals, constants, loops with constant bounds, branches the run decides).
2. `slots` replays the objects over the whole game: the committed state each bust-shot command meets, the
   state each sprite command starts from.
3. Each command call becomes its ops here, by its coverage entry: `op` commands through the table below,
   `folded` commands into the next op they modify or into the side table the text and layout passes read,
   `data` commands into the side table of the package data, `refused` commands into nothing (debug files are
   not lowered at all). `WAIT_FX` follows every command that blocks (the entry's `blocks`, ADR-0086,
   INV-SCR-11); a full-screen transition is a `Batch` (ADR-0044). Every op keeps its command's offset, so the
   site key of ADR-0017 exists for every op (INV-SCR-5 is checked by the unit).
4. Object motion follows decision D3 (`motion`): a plain `OBJ_TWEEN` where the runtime's lerp reproduces the
   reference at every vblank, else a sampled track (`OBJ_TRACK`, a derived asset), the angle beside it.

What a later pass fills is left for it, never guessed: the pages of the text (`ir.layout` inserts `PAGE` and
fills `MSG.reveal_end`), the text itself and `MSG.auto_bytes` (`ir.text`),
`CAMERA` (framing) and the particle and rain removal of a batch (the timeline). Operands whose BGI facts no
note establishes yet are listed per site in the unit's `pending` (their IR value is zero) and counted by the
data check, so nothing is presented as known that is not.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace

from ..common import fnv1a64, name_hash
from ..gen import ops as g
from ..ir import calls, replay
from ..ir import model as ir
from ..ir.timeline import TRANSITIONS
from . import gallery as gallery_lists
from . import lower_commands as cmd
from . import lower_effects as fx
from . import lower_objects as obj
from . import motion, program, scenario, seen, slots, specialize
from .lower_emit import (
    AWAITING,
    COV,
    DEBUG_FILES,
    PENDING,
    STOPPING,
    Emit,
    Entry,
    Folded,
    Lower,
    LowerError,
    Pending,
    TextUnit,
    load_coverage,
)
from .profiles.subahibi import judgements, procedures
from .resolve import Resolver
from .specialize import Mark, SCall

__all__ = ["AWAITING", "PENDING", "Entry", "Folded", "LowerError", "Pending", "TextUnit", "load_coverage"]

_LOWER: dict[int, Lower] = {
    0x140: cmd._msg,
    0x143: cmd._backlog,
    0x151: cmd._window,
    0x152: cmd._window,
    0x153: cmd._window,
    0x15E: cmd._window_bar,
    0x158: fx.window_style,
    0x1A5: cmd._voice,
    0x1A4: cmd._voice,
    0x1A6: lambda e: e.op("VOICE_STOP", ch=e.i(1)) and None,
    0x1A7: lambda e: e.op("VOICE_WAIT", ch=e.i(1), flags=int(g.WaitFlags.CLICKABLE)) and None,
    0x1A0: cmd._se,
    0x1A1: cmd._se,
    0x1A2: lambda e: e.op("SE_STOP", ch=e.i(1), fade=COV[0x1A2].fade_ms or 0) and None,
    0x1A3: lambda e: e.op("SE_WAIT", ch=e.i(1), fade=COV[0x1A3].fade_ms or 0) and None,
    0x180: cmd._mus_play,
    0x190: cmd._mus_play,
    0x198: cmd._mus_play,
    0x184: cmd._mus_stop,
    0x185: cmd._mus_stop,
    0x194: cmd._mus_stop,
    0x195: cmd._mus_stop,
    0x19C: cmd._mus_stop,
    0x19D: cmd._mus_stop,
    0x186: cmd._mus_volume,
    0x196: cmd._mus_volume,
    0x19E: cmd._mus_volume,
    0x1BF: cmd._movie,
    0x280: cmd._t280,
    0x281: cmd._t281,
    0x284: cmd._t284,
    0x288: cmd._t288,
    0x289: cmd._t289,
    0x240: cmd._bg_fade,
    0x241: cmd._bg_rule,
    0x242: cmd._bg_seq,
    0x2C0: obj._bust(obj._bust_setup),
    0x2C2: obj._bust(obj._bust_move),
    0x2C4: obj._bust(obj._bust_reposition),
    0x2C6: obj._bust(obj._bust_picture),
    0x2C8: obj._bust(obj._bust_off),
    0x2CA: obj._bust(obj._bust_zoom),
    0x2DC: lambda e: obj.commit_now(e, bool(e.i(1))),
    0x2DF: obj._wait_obj(False),
    0x31F: obj._wait_obj(True),
    0x300: obj._sprite,
    0x302: obj._flipbook,
    0x306: obj._sprite_remove,
    0x308: obj._sprite_move,
    0x30C: obj._scroll,
    0x30E: obj._keyframes,
    0x380: cmd._filter,
    0x390: cmd._filter,
    0x391: cmd._filter,
    0x392: cmd._filter,
    0x393: cmd._filter,
    0x394: cmd._filter,
    0x388: cmd._filter_off,
    0x340: cmd._blur,
    0x348: cmd._blur_off,
    0x350: cmd._magnify,
    0x351: cmd._diffuse,
    0x358: cmd._effect_off,
    0x0F0: cmd._call,
    0x0F4: lambda e: e.op("END") and None,
    0x0E0: cmd._set,
    0x0E2: cmd._set,
    0x0E4: cmd._set,
    0x0E6: cmd._set,
    0x0A0: cmd._rand,
    0x101: cmd._clock,
    0x110: cmd._wait,
    0x111: lambda e: e.op("WAIT_CLICK") and None,
    0x112: lambda e: e.op("TIMER_BASE", advance=e.ms(1)) and None,
    0x113: cmd._wait_until,
    0x114: cmd._mode,
    0x120: cmd._mode,
    0x121: cmd._mode,
    0x122: cmd._mode,
    0x123: cmd._mode,
    0x124: cmd._mode,
    0x144: cmd._mode,
    0x16C: cmd._mode,
    0x119: lambda e: e.op("MODE", mode=int(g.Mode.STOP_SKIP), value=1, hold=0) and None,
    0x118: cmd._save_info,
    0x11B: cmd._save_info,
    0x11C: cmd._save_info,
    0x145: cmd._text_speed,
    0x125: cmd._text_speed,
    0x168: cmd._choice,
    0x169: cmd._menu,
    **fx.LOWER,
}


def _fold(e: Emit) -> None:
    """A folded command: into the state of the next op it modifies, or into the side table."""
    t = e.c.token
    if t == 0x2F8:
        e.slot_level[e.i(1)] = e.i(2)
    elif t in (0x3D2, 0x3D4, 0x3D6, 0x3D8):
        e.rain[t] = tuple(x for x in e.c.args if isinstance(x, int))
        e.fold()
    elif t == 0x164:
        pass  # every CHOICE starts with all options enabled
    else:
        e.fold()  # layout inputs (0x141, 0x142, 0x146, 0x147, 0x14b, 0x14c) for the text and layout passes


# ---- a unit -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Lowered:
    """One lowered file: the IR unit and its side tables (texts, folded commands, derived tracks, pending
    operands, the sites whose form waits for the timeline's replay), the D3 counts, the marks the object
    world follows on the replay's paths (`slots.Observer`: per body index, the object commands after it), the
    original's commands and command-less statements in the order they run, each with the index of the body item it
    runs before (`seen`: the seen state reads their flags there, ruling W3-R31), and each baked masked sprite's
    derived asset with its picture and mask (`bakes`: `ir.masks` composes the sprite instead where it moves under its
    mask, ruling W4-R10), and the unit's distinct diffusion strengths in step order (`diffusions`: a `DIFFUSE` step is
    its strength's rank among them, ruling W4-R14; `ir.prerender` renders each step's variants at its strength)."""

    unit: ir.Unit
    texts: tuple[TextUnit, ...]
    folded: tuple[Folded, ...]
    tracks: Mapping[str, motion.Track]
    pending: tuple[Pending, ...]
    awaiting: tuple[Pending, ...]
    tweens: Mapping[str, int]
    marks: Mapping[int, tuple[int, ...]]
    seen: tuple[tuple[int, int], ...] = ()
    bakes: Mapping[str, tuple[ir.AssetRef, ir.AssetRef]] = field(default_factory=dict)
    diffusions: tuple[int, ...] = ()


def lower_unit(
    name: str,
    revision: str,
    items: list[specialize.Item],
    resolver: Resolver,
    met: Mapping[tuple[str, int], frozenset[slots.Met]],
    style_before: Mapping[int, frozenset[tuple[int, bool]]] | None = None,
) -> Lowered:
    """The IR unit of one file's specialised code (see the module text); `met` the object states each command
    meets, `style_before` the window styles before each 0x158 (both from the timeline's replay once it ran)."""
    fh = fnv1a64(name.lower().encode("ascii"))
    e = Emit(name.lower(), fh, resolver, met, revision, style_before)
    marks: dict[int, list[int]] = {}
    e.diffuse_steps = sorted(
        {it.args[0] for it in items if isinstance(it, SCall) and it.token == 0x351 and isinstance(it.args[0], int)}
    )
    for k, it in enumerate(items):
        if isinstance(it, Mark):
            e.seen.append((it.offset, len(e.items)))
            continue
        if not isinstance(it, SCall):
            _control(e, it)
            continue
        e.index, e.call = k, it
        if it.token in slots.MARKED:
            marks.setdefault(len(e.items) - 1, []).append(k)
        cov = COV.get(it.token)
        if cov is None:
            raise e.fail("a command the coverage map does not list (INV-DATA-6)")
        if cov.decision == "op":
            _lower_op(e, cov)
        elif cov.decision == "folded":
            _fold(e)
        elif cov.decision == "data":
            e.fold()
        elif cov.decision == "refused":
            if it.token in _REFUSED_DEBUG:
                raise e.fail("a debug command outside the developer's files")
        else:
            raise e.fail(f"coverage decision {cov.decision!r}")
    _no_oneshot_across(e, "the unit's end")
    unit = ir.Unit(name.lower(), revision, tuple(e.items))
    check_blocking(unit, e, items)
    check_registers(unit)
    return Lowered(
        unit,
        tuple(e.texts),
        tuple(e.folded),
        dict(e.tracks),
        tuple(e.pending),
        tuple(e.awaiting),
        dict(e.tweens),
        {k: tuple(v) for k, v in marks.items()},
        tuple(e.seen),
        dict(e.bakes),
        tuple(e.diffuse_steps),
    )


def _lower_op(e: Emit, cov: Entry) -> None:
    """A command lowered to ops: the window its procedure shows or hides first (W3-R16), its rule, the WAIT_FX of a
    blocking command, the procedure's fixed waits and hand-offs; an op outside its coverage entry's `ops` fails the
    conversion (the map lists every op a command lowers to, ruling W3-R43 m7)."""
    fn = _LOWER.get(e.c.token)
    if fn is None:
        raise e.fail("a mapped command the lowering has no rule for")
    before = len(e.items)
    if e.c.token in procedures.WINDOW_SHOWERS:
        cmd.window_show(e)
    elif e.c.token in procedures.WINDOW_HIDERS:
        cmd.window_hide(e)
    target = fn(e)
    _blocks(e, cov, target, before)
    _brackets(e, before)
    _handoffs(e, before)
    emitted = {
        o.name
        for it in e.items[before:]
        for o in (it.ops() if isinstance(it, ir.Batch) else [it])
        if isinstance(o, ir.Op)
    }
    if not emitted <= set(cov.ops):
        raise e.fail(f"ops outside the coverage entry's ops: {', '.join(sorted(emitted - set(cov.ops)))}")


def _control(e: Emit, it: ir.Op | ir.Label) -> None:
    """A label or control op of the specialised code, kept; a label forgets what the straight code knew (another
    path may reach it: the timeline's replay decides by path)."""
    if isinstance(it, ir.Label):
        e.voice = None
        e.window_style = None
        e.window_shown = None
        e.layer = None
        _no_oneshot_across(e, "a label")
    e.items.append(it)


def _no_oneshot_across(e: Emit, where: str) -> None:
    """A 0x2f8 value is consumed by the slot's next staged change in the same straight code: the lowering reads it
    there, so one left at a label (another path reaches the change) or at the unit's end fails the conversion."""
    if e.slot_level:
        raise LowerError(f"unit {e.file_hash:016x}: a 0x2f8 value not consumed before {where}")


_REFUSED_DEBUG = frozenset(int(t, 16) for t in judgements.UNOBSERVED if "debug" in judgements.UNOBSERVED[t])


def _blocks(e: Emit, cov: Entry, target: object, before: int) -> None:
    """D5: WAIT_FX on the command's target after every command that blocks (`blocks` of its coverage entry)."""
    if cov.blocks is None:
        return
    if cov.blocks != "always":
        assert isinstance(cov.blocks, int)
        if not e.i(cov.blocks):
            return
    flags = 0
    if e.c.token in fx.SHAKES:  # W3-R11: an endless shake never waits; a shake's wait is clickable, the shake runs on
        if not fx.shake_waits(e):
            return
        flags = int(g.WaitFlags.CLICKABLE)
    if not isinstance(target, int) or isinstance(target, bool):
        raise e.fail("a blocking command without a target for its WAIT_FX")
    e.op("WAIT_FX", target=target, flags=flags)
    del before


def _brackets(e: Emit, before: int) -> None:
    """W3-R15 (1): the fixed waits a command's procedure puts before its effect and after it
    (`procedures.EFFECT_BRACKETS`), as gated PAUSE of their ms, where the effect's time is positive; after the
    window's hide the procedure puts first (W3-R16). A full-screen transition's first is its commit's `lead`, held
    after its frees' hand-off yields (`procedures.TRANSITION_LEADS`)."""
    if e.c.token not in procedures.EFFECT_BRACKETS:
        return
    first = e.items[before] if before < len(e.items) else None
    if isinstance(first, ir.Op) and first.name == "WINDOW_HIDE":
        before += 1
    times = []
    for it in e.items[before:]:
        for o in it.ops() if isinstance(it, ir.Batch) else [it] if isinstance(it, ir.Op) else []:
            names = [x.name for x in o.spec.fixed]
            if "time" in names and o.name != "WAIT_FX":
                t = o["time"]
                if isinstance(t, ir.Val) and t.kind != g.ValKind.IMM:
                    raise e.fail("a bracketed effect whose time the lowering cannot know")
                times.append(t.payload if isinstance(t, ir.Val) else t)
    if not any(isinstance(t, int) and t > 0 for t in times):
        return
    ms, gated = procedures.BRACKET_WAIT_MS, int(g.PauseFlags.GATED)
    if e.c.token in procedures.TRANSITION_LEADS:
        _lead(e, before, ms)
    else:
        e.items.insert(before, ir.op("PAUSE", e.c.offset, yields=0, time=ms, flags=gated))
    e.op("PAUSE", yields=0, time=ms, flags=gated)


def _lead(e: Emit, before: int, ms: int) -> None:
    """A full-screen transition's first fixed wait (`procedures.TRANSITION_LEADS`): its commit's `lead`, `ms`."""
    for k in range(before, len(e.items)):
        it = e.items[k]
        if isinstance(it, ir.Batch) and it.commit.name in TRANSITIONS:
            c = it.commit
            given = dict(zip([x.name for x in c.spec.fixed], c.args, strict=True))
            e.items[k] = replace(it, commit=ir.op(c.name, c.src, **{**given, "lead": ms}))
            return
    raise e.fail("a full-screen transition's fixed wait without its commit")


def _handoffs(e: Emit, before: int) -> None:
    """W3-R16: the hand-offs to another thread a command's procedure waits for after its change, as PAUSE: a waiting
    sprite command's wait on its motion record (`_record_wait`, W3-R37; a waiting removal waits for its record through
    its WAIT_FX alone, W3-R36), the driver's hand-off of the modes that always hand over (`procedures`); what it hands
    the animation manager (`_animation`)."""
    t = e.c.token
    ops = [
        o for it in e.items[before:] for o in (it.ops() if isinstance(it, ir.Batch) else [it]) if isinstance(o, ir.Op)
    ]
    timed = any(map(_timed, ops))
    # a path move's record exists whatever its time (sub_357c); a set-up's only with a positive time (sub_0114)
    moved = t in procedures.SPRITE_MOVE_WAITS and any(o.name in ("OBJ_TWEEN", "OBJ_TRACK") for o in ops)
    if any(o.name == "WAIT_FX" for o in ops) and t in procedures.SPRITE_WAITS and (timed or moved):
        _record_wait(e, before, timed)
    elif t in procedures.MODE_HANDOFF_ALWAYS:
        e.op("PAUSE", yields=procedures.MODE_HANDOFF, time=0, flags=0)
    if t in procedures.MOTION_STOPS:  # its procedure first stops its slot's running motion (W3-R26 E)
        _stop_first(e, before)
    _animation(e, before)


def _record_wait(e: Emit, before: int, timed: bool) -> None:
    """W3-R37: a waiting sprite command's wait on its motion record (`procedures` SPRITE_WAIT_CLEAR): its WAIT_FX polled
    (a path move's with `record`: its record exists in skip mode and without time too, where its thread presents its
    end state), then, for a change with a positive time (`timed`), the manager's clear as a gated hand-off yield (in
    skip mode the path move's clear passes in its present's frame, a set-up has no record; a path move without time
    is cleared in its present's frame in normal play too)."""
    move = e.c.token in procedures.SPRITE_MOVE_WAITS
    flags = int(g.WaitFlags.POLLED) | (int(g.WaitFlags.RECORD) if move else 0)
    for k in range(before, len(e.items)):
        it = e.items[k]
        if isinstance(it, ir.Op) and it.name == "WAIT_FX":
            e.items[k] = ir.op("WAIT_FX", it.src, target=it["target"], flags=_int_flags(it) | flags)
    if timed:
        handoff = int(g.PauseFlags.HANDOFF) | int(g.PauseFlags.GATED)
        e.op("PAUSE", yields=procedures.SPRITE_WAIT_CLEAR, time=0, flags=handoff)


def _animation(e: Emit, before: int) -> None:
    """W3-R34: what a sprite command's procedure hands the game's animation manager (`procedures`): a set-up frees
    its slot's animation before it sets the sprite (`ANIMATION_SETUP_FREE`), an animated sprite then starts its
    animation (`ANIMATION_START`), a removal frees it through its removal record (`ANIMATION_REMOVAL_FREE`)."""
    adds = {
        procedures.SETUP: ("OBJ_SET", {"free": procedures.ANIMATION_SETUP_FREE}),
        procedures.ANIMATED: (
            "OBJ_SET",
            {"free": procedures.ANIMATION_SETUP_FREE, "start": procedures.ANIMATION_START},
        ),
        procedures.REMOVAL: ("OBJ_REMOVE", {"free": procedures.ANIMATION_REMOVAL_FREE}),
    }.get(e.c.token)
    if adds is None:
        return
    for k in range(before, len(e.items)):
        it = e.items[k]
        if isinstance(it, ir.Op) and it.name == adds[0] and not _int_flags(it) & g.ObjFlags.STAGED:
            names = [s.name for s in it.spec.fixed]
            e.items[k] = ir.op(it.name, it.src, **(dict(zip(names, it.args, strict=True)) | adds[1]))
            return


def _stop_first(e: Emit, before: int) -> None:
    """The command's first immediate object op holds the procedure's stop of its slot's motion (`stop`: the
    hand-off yields, held only when a motion runs; `stop_new`: those held when that motion started in the same step;
    `procedures` MOTION_STOP_HANDOFF, `motion_stop_new`)."""
    stops = {"stop": procedures.MOTION_STOP_HANDOFF, "stop_new": procedures.motion_stop_new(e.c.token)}
    for k in range(before, len(e.items)):
        it = e.items[k]
        if not isinstance(it, ir.Op) or it.name not in STOPPING:
            continue
        names = [s.name for s in it.spec.fixed]
        if "flags" in names and _int_flags(it) & g.ObjFlags.STAGED:
            continue
        e.items[k] = ir.op(it.name, it.src, **(dict(zip(names, it.args, strict=True)) | stops))
        return


def _int_flags(o: ir.Op) -> int:
    v = o["flags"]
    return v if isinstance(v, int) else 0


def _timed(o: ir.Op) -> bool:
    """An op that starts a change with a positive time (a track always runs)."""
    if o.name == "OBJ_TRACK":
        return True
    names = [x.name for x in o.spec.fixed]
    for n in ("time", "fade"):
        v = o[n] if n in names else None
        if isinstance(v, ir.Val):
            v = v.payload if v.kind == g.ValKind.IMM else 1
        if isinstance(v, int) and v > 0:
            return True
    return False


def check_blocking(unit: ir.Unit, e: Emit, items: list[specialize.Item]) -> None:
    """INV-SCR-11: every command that blocks (its coverage `blocks`, with its wait argument set) is followed by
    a `WAIT_FX` on the same site (a PAUSE of the procedure's fixed wait after it aside, W3-R15 (1))."""
    ops = list(unit.ops())
    last: dict[int, str] = {}
    for o in ops:
        if o.src is not None and o.name != "PAUSE":
            last[o.src] = o.name
    for it in items:
        if not isinstance(it, SCall):
            continue
        cov = COV[it.token]
        if cov.blocks is None:
            continue
        if cov.blocks != "always":
            assert isinstance(cov.blocks, int)
            if it.args[cov.blocks - 1] != 1:
                continue
        if it.token in fx.SHAKES and _endless(it):
            continue  # the procedure returns without waiting (sub_0526, 84ee5e219b1e0fa0:102-115; W3-R11 Q-B)
        if last.get(it.offset) != "WAIT_FX":
            raise LowerError(
                f"unit {e.file_hash:016x} site {it.offset:#x}: a blocking command without its WAIT_FX (INV-SCR-11)"
            )


def _endless(it: SCall) -> bool:
    """A shake with no count and no damping (both not positive): the game's procedure never waits for it."""
    k = 2 if it.token in (0x236, 0x238) else 1
    count, damping = it.args[k + 3], it.args[k + 1]
    return isinstance(count, int) and isinstance(damping, int) and count <= 0 and damping <= 0


def _reg_uses(o: ir.Op) -> tuple[set[int], set[int]]:
    """(registers read, registers written) by an op."""
    uses: set[int] = set()
    defs: set[int] = set()
    for spec_o, v in zip(o.spec.fixed, o.args, strict=False):
        if isinstance(v, ir.Val) and v.kind == g.ValKind.REG:
            (defs if spec_o.kind == "var" else uses).add(v.payload)
    return uses, defs


def _flat(unit: ir.Unit) -> list[ir.Op | ir.Label]:
    flat: list[ir.Op | ir.Label] = []
    for it in unit.body:
        flat.extend(it.ops() if isinstance(it, ir.Batch) else (it,))
    return flat


def _successors(flat: list[ir.Op | ir.Label]) -> list[list[int]]:
    labels = {it.name: k for k, it in enumerate(flat) if isinstance(it, ir.Label)}
    n = len(flat)
    out: list[list[int]] = []
    for k, it in enumerate(flat):
        nxt = [k + 1] if k + 1 < n else []
        if isinstance(it, ir.Op) and it.name in ("JUMP", "JUMP_IF"):
            target = it["target"]
            assert isinstance(target, ir.LabelRef)
            nxt = [labels[target.name]] + (nxt if it.name == "JUMP_IF" else [])
        elif isinstance(it, ir.Op) and it.name in ("RET", "END"):
            nxt = []
        out.append(nxt)
    return out


def _waits(o: ir.Op) -> bool:
    """Whether the op can wait: its spec's wait kind, but a `MUS_STOP` without its wait flag and with no hold yields
    takes no time at all (its doc), so the step runs on through it."""
    if o.name == "MUS_STOP":
        flags, hold = o["flags"], o["hold"]
        if isinstance(flags, int) and not flags & g.StopFlags.WAIT and hold == 0:
            return False
    return o.spec.waits != "none"


def check_registers(unit: ir.Unit) -> None:
    """INV-SCR-6: no register is live across a waiting op (backward liveness over the unit's control flow; a
    waiting op's own destination is written when it returns, so it is not live across it; `_waits`)."""
    flat = _flat(unit)
    succ = _successors(flat)
    rw = [_reg_uses(it) if isinstance(it, ir.Op) else (set(), set()) for it in flat]
    live_in: list[set[int]] = [set() for _ in flat]
    changed = True
    while changed:
        changed = False
        for k in range(len(flat) - 1, -1, -1):
            out = set().union(*(live_in[j] for j in succ[k]))
            new = rw[k][0] | (out - rw[k][1])
            if new != live_in[k]:
                live_in[k] = new
                changed = True
    for k, it in enumerate(flat):
        if isinstance(it, ir.Op) and _waits(it):
            across = set().union(*(live_in[j] for j in succ[k])) - rw[k][1]
            if across:
                raise LowerError(
                    f"unit {unit.file_hash:016x}: register {sorted(across)} live across {it.name} at {it.src:#x} "
                    "(INV-SCR-6)"
                )


# ---- the game ----------------------------------------------------------------------------------------------------


# The unit a new game's session starts at: the engine's own first script, which the original runs at its start (the
# package's [script.header] entry names its unit, ruling LR-134).
ENTRY = "main"


@dataclass(frozen=True)
class Game:
    """The whole lowered game: every unit by name, the files not lowered (the developer's), the census anomalies
    with the profile's explanation, the roots (the units a session starts at), the menus' definitions and what the
    timeline's whole-game replay reached (pass 4's first part, authoritative for the sites that waited for it), and the
    root a new game starts at (`entry`, one of the roots)."""

    units: Mapping[str, Lowered]
    skipped: tuple[str, ...]
    anomalies: tuple[tuple[str, int, str], ...]
    roots: tuple[str, ...] = ()
    menus: Mapping[str, replay.Menu] = field(default_factory=dict)
    reach: replay.Reach | None = None
    # per (unit, source offset) of an object command, whether the slot or sprite it addresses showed a picture in
    # each state it met on the replay's paths (T-TRACE's stub-entry states, ruling W3-R17 (4))
    met_shown: Mapping[tuple[str, int], frozenset[bool]] = field(default_factory=dict)
    # per unit, its file's statements as the original's seen flags see them (T-TRACE follows a trace's seen-flag
    # hand-offs through them, `seen.Reads`; ruling W3-R31)
    flows: Mapping[str, seen.Flow] = field(default_factory=dict)
    entry: str = ""  # the new-game root ("": none named)
    extra: str = ""  # the title's extra chapter's root (procedures.TITLE_EXTRA_FILE's unit; "": the copy holds none)
    gallery: gallery_lists.Lists = field(default_factory=gallery_lists.Lists)  # the gallery's lists (ADR-0076)
    copy: str = "jp"  # the copy lowered (`bgi.copyset`): "jp" in the HD mode, "en" in the Steam mode

    def unsettled(self) -> list[tuple[str, Pending]]:
        """The sites still waiting after the replay (each fails the conversion; empty before it ran)."""
        if self.reach is None:
            return []
        return [(n, p) for n, lw in sorted(self.units.items()) for p in lw.awaiting]


def signatures(dispatch: Mapping[int, tuple[int, int]]) -> Mapping[int, program.Signature]:
    return {t: program.Signature(a, r) for t, (a, r) in dispatch.items()}


def menus() -> dict[str, replay.Menu]:
    """The menu definitions the lowering names (`lower_commands._menu`): the chapter menu's buttons, each enabled by
    its global flag (judgement 0x169, `procedures.CHAPTER_MENU_FLAGS`), and the back button."""
    flags = tuple(ir.Val(g.ValKind.GFLAG, f) for f in procedures.CHAPTER_MENU_FLAGS)
    return {cmd.CHAPTER_MENU.identity: replay.Menu(flags)}


def extra_root(units: Iterable[str]) -> str:
    """The title's extra chapter's root (ruling LR-210): the unit of the scenario file the profile names
    (`procedures.TITLE_EXTRA_FILE`, by its name's hash), "" when the copy holds none."""
    return next((n for n in sorted(units) if name_hash(n) == procedures.TITLE_EXTRA_FILE), "")


def lower_game(
    files: list[tuple[str, bytes]],
    table: Mapping[int, program.Signature],
    resolver: Resolver,
    revisions: Mapping[str, str],
    settle: bool = True,
) -> Game:
    """Every scenario file of a copy (name, decoded payload) lowered; `revisions` the first 16 hex digits of the
    SHA-256 of each decoded file. With `settle` the timeline's whole-game replay (`utsusemi.ir.replay`) then
    walks the lowered units with the object world (`slots.Observer`), and every unit is lowered again with the
    states and window styles its sites meet on the replay's paths (ruling W3-R2: the replay decides; the static
    replay's states stay only for sites the replay does not reach, which the timeline then reports)."""
    progs: dict[str, program.Program] = {}
    anomalies: list[tuple[str, int, str]] = []
    skipped = []
    sizes: dict[str, int] = {}
    for name, data in files:
        f = scenario.parse(data)
        p = program.build(f, table)
        sizes[name.lower()] = len(f.code) + len(f.strings)
        for kind, off in p.anomalies:
            why = judgements.ANOMALIES.get(name_hash(name), {}).get(off)
            if why is None:
                raise LowerError(
                    f"file {name_hash(name)}: census anomaly {kind} at {off:#x} has no explanation in the game profile"
                )
            anomalies.append((name.lower(), off, why))
        if name_hash(name) in DEBUG_FILES:
            skipped.append(name.lower())
            continue
        progs[name.lower()] = p
    used = {0} | {int(v) for p in progs.values() for v in _lwork_indices(p)}
    spare = tuple(i for i in range(g.LIMITS["lwork"]) if i not in used)
    spec = {n: specialize.specialize(p, spare) for n, p in sorted(progs.items())}
    for n, items in spec.items():
        for target in slots.calls(items):
            if target not in spec:
                raise LowerError(f"unit {fnv1a64(n.encode()):016x} calls a unit that is not a lowered scenario file")
    called = {t for items in spec.values() for t in slots.calls(items)}
    roots = tuple(sorted({ENTRY} | {n for n in spec if n not in called}))
    met = slots.replay(spec, list(roots))
    units = {n: lower_unit(n, revisions[n], items, resolver, met) for n, items in spec.items()}
    found = gallery_lists.lists(progs)
    game = Game(
        units,
        tuple(sorted(skipped)),
        tuple(sorted(anomalies)),
        roots,
        menus(),
        entry=ENTRY,
        extra=extra_root(units),
        gallery=found,
    )
    if not settle:
        return game
    obs = slots.Observer(spec, {n: lw.marks for n, lw in units.items()})
    reach = replay.explore({n: lw.unit for n, lw in units.items()}, roots, game.menus, obs)
    met2 = {**met, **{k: frozenset(v) for k, v in obs.met.items()}}
    before: dict[str, dict[int, frozenset[tuple[int, bool]]]] = {}
    for (u, src), styles in reach.style_before.items():
        before.setdefault(u, {})[src] = styles
    units = {n: lower_unit(n, revisions[n], items, resolver, met2, before.get(n, {})) for n, items in spec.items()}
    # the facts of the units as lowered now (the second lowering changes object ops and operand values only, so the
    # paths are the same; the body indices are not): what is reached, the window styles; then the converter-made ops
    # no path reaches are not emitted (ruling W3-R13), the reach and the marks moved with the body
    final = replay.explore({n: lw.unit for n, lw in units.items()}, roots, game.menus)
    pruned, final, moved = replay.prune({n: lw.unit for n, lw in units.items()}, final)
    units = {
        n: replace(
            lw,
            unit=calls.mark(pruned[n]),  # each CALL's mode from its continuation (ADR-0018)
            marks={moved[n][k] if k >= 0 else k: v for k, v in lw.marks.items() if k < 0 or moved[n][k] >= 0},
            folded=tuple(replace(f, at=_moved_at(moved[n], f.at, len(pruned[n].body))) for f in lw.folded),
            seen=tuple((src, _moved_at(moved[n], at, len(pruned[n].body))) for src, at in lw.seen),
        )
        for n, lw in units.items()
    }
    shown: dict[tuple[str, int], set[bool]] = {}
    for (u, k), states in met2.items():
        c = spec[u][k]
        assert isinstance(c, specialize.SCall)
        objs = [m for m in states if not isinstance(m, slots.Applied)]
        if objs:
            shown.setdefault((u, c.offset), set()).update(isinstance(m, slots.Bust | slots.Sprite) for m in objs)
    met_shown = {k: frozenset(v) for k, v in shown.items()}
    flows = {n: seen.flow(p, sizes[n]) for n, p in progs.items()}
    return Game(
        units, game.skipped, game.anomalies, roots, game.menus, final, met_shown, flows, ENTRY, game.extra, found
    )


def _moved_at(index: list[int], at: int, size: int) -> int:
    """Where a position before old body item `at` lands after the pruning (`index`: each old item's new index, -1
    removed; `size`: the new body's length): before the first item kept at or after it."""
    return next((index[k] for k in range(at, len(index)) if index[k] >= 0), size)


def _lwork_indices(p: program.Program) -> Iterator[int]:
    def walk(x: program.Expr) -> Iterator[int]:
        if isinstance(x, program.Read) and x.token == 0x0E1:
            yield x.index
        elif isinstance(x, program.Binary):
            yield from walk(x.a)
            yield from walk(x.b)

    for s in p.statements:
        if isinstance(s, program.Call):
            if s.token == 0x0E0 and s.args and isinstance(s.args[0], program.Const):
                yield s.args[0].value
            for a in s.args:
                yield from walk(a)
        elif isinstance(s, program.Store):
            yield from walk(s.value)
        elif isinstance(s, program.Branch):
            yield from walk(s.cond)
