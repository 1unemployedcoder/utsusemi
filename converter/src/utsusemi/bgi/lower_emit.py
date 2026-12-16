# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bgi-coverage.toml (the lowering map), the game profile's judgements, observed, no code.
"""Pass 1's shared parts (see `lower`): the coverage map as the lowering reads it, the side tables a unit carries
for the later passes (texts, folded commands, operands pending a note, sites the timeline confirms), and the
emitter that holds one unit's ops while its commands are lowered."""

from __future__ import annotations

import tomllib
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from ..common import REPO_ROOT, ConverterError
from ..gen import ops as g
from ..gen import params
from ..ir import model as ir
from . import motion, slots
from .profiles.subahibi import judgements, procedures
from .resolve import Resolver
from .specialize import Arg, SCall

COVERAGE = REPO_ROOT / "spec" / "bgi-coverage.toml"
FULL = 256  # the top of the bytecode's `level` range
BAND_SCENE = 0  # the sort-key band of the scene's objects (render.md section 2: band << sort_band_shift | priority)


class LowerError(ConverterError):
    """A command the lowering cannot express, with its unit and site."""


@dataclass(frozen=True)
class Entry:
    """One coverage entry: decision, ops, `blocks` (None, "always" or the 1-based argument), the fade it names."""

    token: int
    decision: str
    ops: tuple[str, ...]
    blocks: str | int | None
    fade_ms: int | None


def load_coverage(path: Path = COVERAGE) -> Mapping[int, Entry]:
    doc = tomllib.loads(path.read_text(encoding="utf-8"))
    out: dict[int, Entry] = {}
    for c in doc["command"]:
        b = c.get("blocks")
        blocks: str | int | None = int(b[4:]) if isinstance(b, str) and b.startswith("arg:") else b
        out[int(c["token"], 16)] = Entry(
            int(c["token"], 16), c["decision"], tuple(c.get("ops", ())), blocks, c.get("fade_ms")
        )
    return out


# ---- the unit's side tables ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TextUnit:
    """A text the text pass attaches: its id, the site, its kind, the original (JP) text and speaker (game data:
    written only outside the repository)."""

    id: str
    src: int
    kind: str  # msg, backlog, scene_name, comment, option
    text: str
    speaker: str


@dataclass(frozen=True)
class Folded:
    """A folded or data command for a later pass (layout inputs, package data): site, token, arguments, and the
    index of the body item it precedes (where it acts in the unit's order: loops may repeat a site)."""

    src: int
    token: int
    args: tuple[int | str | None, ...]
    at: int = 0


@dataclass(frozen=True)
class Pending:
    """An operand whose fact the lowering has not got yet: the site, the op and what is missing (an id of
    `PENDING`, which says what it waits for)."""

    src: int
    op: str
    what: str


# the facts the lowering needs and has not got, each with what it waits for (a note of notes session N2, brief 36,
# or a main-loop ruling); the main loop routes each
PENDING: dict[str, tuple[str, str]] = {}
# every pending id of wave 3 has been resolved: the shakes, sways and quakes (A-9, ruling W3-R11), the layer
# geometry (A-10), the keyframe arrays (A-11), draw style 7 (A-13), particles and rain (A-14)

# the reasons a site's lowering waits for the timeline's whole-game replay (part C, authoritative, W3-R2): the
# static replay met a state on some path that the chosen lowering does not serve; any left after the replay fails
# the conversion
AWAITING = {
    "both-forms": "a 0x2c0 / 0x2c4 site meets the same placement on one path and a new one on another "
    "(W3-R1 d); provisional: the new-placement form",
    "sprite-move-on-empty": "a sprite move meets the sprite not shown on some path, where BGI's procedure does "
    "nothing (76c05c2cc51479f7:438) and the op would only set an invisible object; provisional: the move",
    "level-differs": "a staged bust-shot change whose target level (0x2f8's value, else the slot's level) differs "
    "between paths (W3-R6); provisional: the lowest",
    "layer-start": "a zoom (0x24c) whose starting layer the unit's straight code does not set (a background set up in "
    "another file or on another path); provisional: the XFORM, unchecked (D3 (c))",
    "style-change-by-path": "a window style (0x158) whose previous style the unit's straight code does not know: a "
    "change stops the window's shake (W3-R11 Q-S); provisional: SHAKE_STOP(window, 0)",
    "setup-applied-both": "a set-up (0x2c0) whose staged change a full-screen transition creates on one path and an "
    "ordinary commit applies on another (W3-R20); provisional: the commit's form",
    "set-dropped-by-transition": "a reposition (0x2c4) lowered to OBJ_SET whose staged change a full-screen transition "
    "drops on some path, where the op would survive the clear (W3-R20); provisional: the OBJ_SET",
    "replaced-by-path": "a staged bust-shot change that a later change of its slot replaces before any commit on "
    "some paths and that applies on others (W3-R20); provisional: the change",
    "setup-at-black": "a full-screen transition without a new background meets a staged set-up, which the original "
    "keeps staged past the clear (W3-R20); provisional: the batch applies it",
}

# folded commands that are inputs of the text and layout passes (spec/bgi-coverage.toml reasons)
LAYOUT = (0x141, 0x142, 0x146, 0x147, 0x14B, 0x14C)
DEBUG_FILES = tuple(judgements.DEBUG_FILES)


# The object ops a game procedure that stops its slot's motion first lowers to (W3-R26 E): their `stop` operand.
STOPPING = frozenset({"OBJ_SET", "OBJ_TWEEN", "OBJ_REMOVE", "OBJ_TRACK", "OBJ_SCROLL"})


class Emit:
    """The ops of one unit as they are emitted, with the folding state of the straight code (an accumulator, not
    a record)."""

    def __init__(
        self,
        unit: str,
        file_hash: int,
        resolver: Resolver,
        met: Mapping[tuple[str, int], frozenset[slots.Met]],
        revision: str = "0" * 16,
        style_before: Mapping[int, frozenset[tuple[int, bool]]] | None = None,
    ) -> None:
        self.unit = unit
        self.file_hash = file_hash
        self.revision = revision
        self.resolver = resolver
        self.met = met
        # the (window style, window shake may run) pairs the timeline's replay met before each 0x158 of the unit and
        # at each message (no shake there) (None: not replayed yet)
        self.style_before = style_before
        self.items: list[ir.Item] = []
        self.texts: list[TextUnit] = []
        self.folded: list[Folded] = []
        # the original commands and command-less statements in the order they run (site, the index of the body item
        # they run before): the seen state reads their flags (ruling W3-R31)
        self.seen: list[tuple[int, int]] = []
        self.pending: list[Pending] = []
        self.tracks: dict[str, motion.Track] = {}
        # each baked masked sprite's derived asset -> its picture and mask (`ir.masks` composes a moving one instead)
        self.bakes: dict[str, tuple[ir.AssetRef, ir.AssetRef]] = {}
        self.awaiting: list[Pending] = []  # sites the timeline confirms (an id of AWAITING)
        self.tweens: Counter[str] = Counter()
        self.voice: ir.AssetRef | None = None
        self.slot_level: dict[int, int] = {}  # 0x2f8's one-shot value per slot, until a staged change reads it
        self.level = 0  # the target level of the bust-shot command being lowered (judgement 0x2f8)
        self.rain: dict[int, tuple[int, ...]] = {}
        self.particles: tuple[int, int] | None = None  # 0x3c7's (speed, amount), read by the next 0x3c0
        self.window_style: int | None = None  # the style the straight code last set (None: by path)
        self.window_shown: bool | None = None  # whether the window shows in the straight code (None: by path)
        self.layer: motion.Layer | None = None  # the background layer the straight code last set (None: by path)
        self.effect: str | None = None  # magnify or diffusion: whichever of 0x350 / 0x351 ran last in op order
        self.diffuse_steps: list[int] = []  # the unit's distinct diffusion strengths, sorted (ruling W4-R14)
        self.index = 0
        self.call: SCall | None = None

    # ---- arguments -------------------------------------------------------------------------------------------

    @property
    def c(self) -> SCall:
        assert self.call is not None
        return self.call

    def where(self) -> str:
        return f"unit {self.file_hash:016x} site {self.c.offset:#x} (command {self.c.token:#x})"

    def fail(self, msg: str) -> LowerError:
        return LowerError(f"{self.where()}: {msg}")

    def i(self, n: int) -> int:
        v = self.c.args[n - 1] if n <= len(self.c.args) else None
        if not isinstance(v, int):
            raise self.fail(f"argument {n} is not a constant ({type(v).__name__})")
        return v

    def s(self, n: int) -> str:
        v = self.c.args[n - 1]
        if not isinstance(v, str):
            raise self.fail(f"argument {n} is not a string")
        return v

    def name(self, n: int) -> str | None:
        v = self.c.args[n - 1]
        if v == 0:
            return None
        if not isinstance(v, str):
            raise self.fail(f"argument {n} is neither a name nor 0")
        return v

    def v(self, n: int) -> ir.Val:
        a = self.c.args[n - 1]
        if isinstance(a, ir.Val):
            return a
        if isinstance(a, int) and 0 <= a < 1 << ir.VAL_PAYLOAD_BITS:
            return ir.imm(a)
        raise self.fail(f"argument {n} is not a value the bytecode holds (ruling N3)")

    def asset(self, group: str, n: int) -> ir.AssetRef:
        return self.resolver.asset(group, self.s(n), self.where())

    def ms(self, n: int) -> int:
        t = self.i(n)
        if t < 0:
            raise self.fail(f"a negative duration ({t} ms) in argument {n}")
        return t

    # ---- output ---------------------------------------------------------------------------------------------

    def op(self, name: str, **operands: ir.Value) -> ir.Op:
        """Emit an op at the current command's offset; an int given for a `val` operand is its immediate."""
        try:
            spec = ir.spec_of(name)
        except ir.IrError as exc:
            raise self.fail(str(exc)) from exc
        if name in STOPPING:  # a procedure that stops its slot's motion first says so (`lower._handoffs`)
            operands.setdefault("stop", 0)
            operands.setdefault("stop_new", 0)
        if name in ("OBJ_SET", "OBJ_REMOVE"):  # the animation queue's posts (`lower._handoffs`, ruling W3-R34)
            operands.setdefault("free", 0)
        if name == "OBJ_SET":
            operands.setdefault("start", 0)
        for spec_o in spec.fixed:
            v = operands.get(spec_o.name)
            if spec_o.kind == "val" and isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                operands[spec_o.name] = ir.imm(v)
        try:
            o = ir.op(name, self.c.offset, **operands)
        except ir.IrError as exc:
            raise self.fail(str(exc)) from exc
        self.items.append(o)
        return o

    def pend(self, op: str, what: str) -> None:
        assert what in PENDING, what
        self.pending.append(Pending(self.c.offset, op, what))

    def wait_for(self, op: str, what: str) -> None:
        assert what in AWAITING
        self.awaiting.append(Pending(self.c.offset, op, what))

    def fold(self) -> None:
        self.folded.append(Folded(self.c.offset, self.c.token, tuple(_plain(a) for a in self.c.args), len(self.items)))

    def text(self, kind: str, text: str, speaker: str = "", k: int | None = None) -> ir.TextRef:
        tid = f"{self.file_hash:016x}:{self.c.offset:x}" + (f"#{k}" if k is not None else "")
        if not any(t.id == tid for t in self.texts[-8:]):
            self.texts.append(TextUnit(tid, self.c.offset, kind, text, speaker))
        return ir.TextRef(tid)

    def states(self) -> frozenset[slots.Met]:
        """The slot or sprite states the command's site met on the replay's paths (no `slots.Applied` mark)."""
        return frozenset(m for m in self.met.get((self.unit, self.index), ()) if not isinstance(m, slots.Applied))

    def applied(self) -> frozenset[str]:
        """The site's `slots.Applied` marks: how its staged change met its end on the replay's paths (W3-R20)."""
        return frozenset(m.how for m in self.met.get((self.unit, self.index), ()) if isinstance(m, slots.Applied))


def _plain(a: Arg) -> int | str | None:
    return a if isinstance(a, int | str) else None


def bust_obj(slot: int) -> int:
    """A bust-shot slot's object: BGI's own numbering (0x30e: sprites 0..31, then the slots)."""
    return g.LIMITS["sprites"] + slot


def sort_key(priority: int) -> int:
    """The sort key of an engine priority (render.md section 2: band << sort_band_shift | priority; analysis note
    A-13 section 3.1: the priority as the game passes it to the engine; every priority the game uses is below the
    snapshot priority, the scene band)."""
    if not 0 <= priority < params.CONVERTER_BGI_PARAMS_SNAPSHOT_PRIORITY:
        raise LowerError(f"engine priority {priority} outside the scene band")
    return BAND_SCENE << 8 | priority


def bust_key(e: Emit, prio: int) -> int:
    """A bust-shot's sort key: 16 + its priority (procedures.OBJECT_PRIORITY_BASE)."""
    if not 0 <= prio < 32:
        raise e.fail(f"bust-shot priority {prio} (the game remaps only sprite priorities)")
    return sort_key(procedures.OBJECT_PRIORITY_BASE + prio)


def sprite_key(e: Emit, prio: int) -> int:
    """A sprite's sort key: its priority remapped as the game does (procedures.sprite_priority)."""
    if prio < 0:
        raise e.fail(f"sprite priority {prio}")
    return sort_key(procedures.sprite_priority(prio))


def blend(e: Emit, style: int) -> int:
    """A draw style as the object's blend (the engine's draw mode 32 + style, analysis note A-13 section 3.5):
    style 0 alpha, style 7 hard light; any other style a conversion error (no site)."""
    if style == 0:
        return int(g.Blend.ALPHA)
    if style == 7:
        return int(g.Blend.HARD_LIGHT)
    raise e.fail(f"draw style {style} has no mapping (spec/bgi-coverage.toml 0x2c0: styles 0 and 7 occur)")


COV: Mapping[int, Entry] = load_coverage()
Lower = Callable[[Emit], object]  # returns the WAIT_FX target (an object or target operand) of a blocking command
