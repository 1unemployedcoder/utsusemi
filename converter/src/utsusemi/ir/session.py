# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (variables, the window, sounds), render.md sections 2-3 (what is shown).
"""Pass 4's session state (`timeline`): one session being run on the virtual clock (the call stack, the variables,
the effects and staged changes, the sounds, the window, the text page, the seen state and the committed scene the
replay's states are compared with) and what is shown: the pictures each target shows, the ones still drawn while
they fade out, and the assets in use after an op (`Assets`, per class) for wave 5's working set."""

from __future__ import annotations

from collections.abc import Hashable, Iterable
from typing import TYPE_CHECKING

from ..gen import ops as g
from . import model as ir
from . import replay
from .clock import Assets, Ticks, us
from .placement import ObjectPlaces

if TYPE_CHECKING:
    from .presents import Request
    from .threads import Removal

ENDLESS = -1  # an effect that runs until an op ends it
TIMER = "timer"  # `Session.began`'s key of the timer base's clock time
PICTURE = 0x20  # the picture property of an object (beside tween_props)
SHAKE = 0x40  # the shake or sway of a target (beside the properties it offsets)
ALL_PROPS = int(g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | g.TweenProps.ANGLE | g.TweenProps.OPACITY)
MUSIC_GROUP = 4  # music channels per group: BGM, ambience, the third group (bytecode limits.music_channels)
OBJECT_OPS = frozenset({"OBJ_SET", "OBJ_XFADE", "OBJ_REMOVE", "OBJ_TWEEN", "OBJ_TRACK"})


class Frame:
    """A call frame (an accumulator): its unit, its next body item, whether the script reaches that item by falling
    through (not by a jump onto it) and the mode of the `CALL` it made last (ADR-0018: after a tail or a terminal one
    the runtime holds no frame of it, and its continuation's JUMPs and RET or END run as nothing there)."""

    __slots__ = ("fell", "mode", "pc", "unit")

    def __init__(self, unit: str, pc: int) -> None:
        self.unit = unit
        self.pc = pc
        self.fell = True
        self.mode = int(g.CallMode.PUSH)


class Session:
    """One session being run (an accumulator, not a record): the call stack, the variables, the virtual clock (us),
    the effects (target, property) -> end (us), the staged effects, the voice and the sounds playing with their
    ends, the music per channel, what is shown (target -> picture) and the pictures still drawn while they fade
    (picture -> end), the page and its revealed glyphs, the timer base, the window (shown, style), whether it runs
    in skip mode, the assets in use, the objects' placements (`placement`)."""

    # the reference's redraws (ms of its engine clock) anchored last and not yet checked against this session's rain
    # (`threads.Threads.rain_fit`, ruling W3-R55 M1)
    rain_pending: tuple[int, ...] = ()
    # a choice's: the frame its options went up for the player's input in and the frame the input came in, for its
    # step (`clock.Step.ready`, `clock.Step.chosen`)
    ready: int | None = None
    chosen: int | None = None
    # a screen quake's span (start, end; us) that holds every present and whether a request is held meanwhile
    quake: tuple[int, int] | None = None
    held = False
    # the oracle's reference sequence the current command starts, which the session checks against its own rate, or
    # None (`clock.Pacing.seq_anchors`, ruling W3-R59); the oracle's ticks of the shake the current command starts (us)
    seq_given: tuple[int, tuple[int, ...], tuple[int, ...]] | None = None
    given: tuple[int, ...] | None = None
    # the op running's wait on changes an earlier op may have started, for its step (`hold`, `clock.Step.held`)
    waited: tuple[int, tuple[tuple[int, int], ...]] | None = None
    # the reading unit (ruling LR-94): the time its turns' shares put it behind so far, to come out of its auto wait
    # (not the time the pages' own holds added, ruling LR-98), and the typing nodes it typed since its last turn on the
    # page shown (`unit_end` clears both)
    unit_hold: int = 0
    unit_typed: int = 0
    # the unit's hold when the voice the next text takes, and the voice carried, were played (ruling LR-94)
    voice_next_hold: int = 0
    carried_hold: int = 0

    def __init__(self, stack: list[Frame], vars_: dict[replay.Var, int], origin: int = 0) -> None:
        self.stack = stack
        self.vars = vars_
        # the state the session was entered with that it read: each variable it read before storing it, with the value
        # read, in the order read (T-TRACE checks it against the states the whole-game replay enters the unit with,
        # ruling W3-R62 M1), and the variables stored
        self.entry: dict[replay.Var, int] = {}
        self.stored: set[replay.Var] = set()
        # the virtual clock (us) and where it starts (the oracle's: where the reference's engine clock stood there)
        self.t = self.origin = origin
        self.effects: dict[tuple[int, int], int] = {}
        # per (target, property): the change's own end (us; an effect's end without the hand-off tail a commit adds)
        self.ends: dict[tuple[int, int], int] = {}
        self.drawn = -1  # the virtual time (us) of the last op that changed what is shown (the original presents it)
        # per (target, property): the running effect's requester (`presents`, analysis note A-16), the current opacity
        # or strength per target (the start of its next level change), the threads' last pass at which the requesters
        # stepped (us)
        self.requests: dict[tuple[int, int], Request] = {}
        self.fresh: list[
            tuple[int, Request]
        ] = []  # the changes started since the last step: target, it (`Step.levels`)
        self.taken: dict[tuple[int, int], int] = {}  # per level change: the time a wait took its steps up to (us)
        self.levels: dict[tuple[int, int], int] = {}  # per (target, property): its value (`presents.track`)
        self.stepped = -1
        # (target, property, duration in us, op name, its requester: `presents.request`)
        self.staged: list[tuple[int, int, int, str, Request | None]] = []
        # the objects whose staged change draws nothing (they show nothing): the commit still waits for their records
        self.idle: set[int] = set()
        self.voices: dict[int, tuple[str, int]] = {}  # per channel: (asset, end) until a stop or wait clears it
        self.voice_next: tuple[int, int] | None = None  # (channel, end) of the voice no text has taken yet
        self.carried: int | None = None  # the voice end a message without wait carries to the next waiting one
        self.shakes: dict[int, Ticks] = {}  # per target: its running shake's ticks (the motion manager's grid)
        # the oracle's frame the current command's player's wait ends at (W3-R53) and how far into it (us, a choice's
        # input, W3-R57)
        self.resume: tuple[int, int] | None = None
        self.scrolls: set[int] = set()  # the objects an OBJ_SCROLL keeps scrolling (a motion of the original's manager)
        self.layers: set[int] = set()  # the layers shown (a filter, the blur, magnify, diffusion, particles, rain)
        # per layer target: the vblank (us) that presents the end state of the layer fade or filter last started on it
        self.presented: dict[int, int] = {}
        self.moved: dict[
            int, int
        ] = {}  # per object: the virtual start (us) of its latest motion (a timed change, a scroll)
        self.se: dict[int, tuple[str, int]] = {}
        self.music: dict[int, str] = {}
        self.shown: dict[int, str] = {}
        self.transient: dict[str, int] = {}
        self.page: str | None = None
        self.revealed = 0
        self.timer = origin
        self.window = False
        self.style = int(g.Window.ADV)
        self.bar = 1  # the window's button bar bit (WINDOW_BAR): on when a session starts
        self.faded = False  # a CHOICE faded the window (transparent while shown) until a WINDOW_SHOW brings it back
        self.joined = False  # a message joined the runtime's backlog line since its last entry (the plate's bits)
        self.committed: set[int] = set()  # the objects that show a picture in the committed scene
        self.keys: dict[int, int] = {}  # each object's sort key in the committed scene (never set: the lowest)
        # the staged changes of those: (object, shows a picture after, op name, OBJ_SET's sort key and picture)
        self.pending: list[tuple[int, bool, str, int, str | None]] = []
        self.modes = {int(g.Mode.PLAYER_CONTROL): 1}  # the player can act when a session starts
        self.speed: int | None = None  # a scene's typing speed override without an auto-wait setting
        self.scene: tuple[int, int] | None = None  # one with its own (speed, auto-wait setting): it takes precedence
        self.fed = False  # the page is cleared (a form feed, a page break or an ADV hide) and nothing typed since
        self.skip = False  # the session runs in skip mode (script.md section 7)
        # the seen state (ruling W3-R31): the original commands and command-less statements seen (unit, site), the
        # flag read before the unit now running and that unit (marked when the next one starts)
        self.seen: set[tuple[str, int]] = set()
        self.seen_last = False
        self.seen_now: tuple[str, int] | None = None
        self.reads: list[tuple[str, int]] = []  # the seen flags read since the last step (`Step.reads`)
        # the original's own threads (`threads`, ruling W3-R34): the animation queue's messages (kind, object, a start's
        # interval in us), whether its head, a running animation's free, has had its first pass, the running
        # animations (object -> the pass that started them, interval), the starts taken, the removals' records, the
        # time of the threads' next pass
        self.queue: list[tuple[int, int, int]] = []
        self.freeing = False
        self.anims: dict[int, tuple[int, int]] = {}
        self.started: set[int] = set()
        self.removals: dict[int, Removal] = {}
        self.threads_at = origin
        # the rain layer's redraws (RAIN's `redraw`, ruling W3-R40): from when it exists, its interval and until when
        # (us; ENDLESS while it runs), its redraws falling at the multiples of the interval; the oracle's: the
        # reference's redraws placed on this session's clock (`clock.Pacing.rain_dues`), sorted
        self.rain: tuple[int, int, int] | None = None
        self.rain_dues: list[int] = []
        # the background's frame sequences (BG_SEQ, ruling W3-R59; the one a background change replaces runs on through
        # its fade): each one's anchor (us), its rate (frames per second) and until when it runs (us; ENDLESS while it
        # runs), its frames falling due at the anchor plus floor(k x 1000 / fps) ms (the oracle's session too, ruling
        # W3-R62)
        self.seqs: list[tuple[int, int, int]] = []
        self.assets = Assets()
        self.places = ObjectPlaces()  # the objects' placements and pictures for the placement check
        # when each change a wait can run on started (us; `hold`): an effect's (target, property), ("se", channel),
        # ("voice", channel), ("removal", object), and TIMER the clock time the timer base was last set from (an
        # advance moves the base, not this; the session's origin until a TIMER_BASE sets it)
        self.began: dict[Hashable, int] = {TIMER: origin}

    def hold(self, until: int, deps: Iterable[tuple[int, int]]) -> None:
        """A wait of the op running that ended at `until`, past the op's start, on the changes `deps` ((start, end) us)
        an earlier op may have started (`WAIT_FX` and a removal's held fade, a stop held by a removal's record,
        `COMMIT_NOW` after the running changes, the sound waits, `WAIT_UNTIL`): what the preload plan's bound needs to
        tell the op's own time from time an earlier change holds it (`clock.Step.held`, `preload.Bounds`)."""
        if until > self.t:
            self.waited = (until, tuple(sorted({d for d in deps if d[1] > self.t})))

    # ---- variables ---------------------------------------------------------------------------------------------

    def depth(self) -> int:
        """The return points the runtime's call stack holds (ADR-0018): the frames above the last that made a terminal
        call, but those that made a tail one, less the running one (-1 while that terminal caller's continuation runs,
        when the runtime holds no frame)."""
        live = 0
        for f in reversed(self.stack):
            if f.mode == g.CallMode.TERMINAL:
                break
            live += f.mode != g.CallMode.TAIL
        return live - 1

    def value(self, v: ir.Value) -> int:
        if isinstance(v, int):
            return v
        assert isinstance(v, ir.Val), v
        if v.kind == g.ValKind.IMM:
            return v.payload
        if v.kind == g.ValKind.SYS:  # auto mode on and not skipping, or skipping
            return int(v.payload == (g.SysVal.SKIPPING if self.skip else g.SysVal.AUTO))
        x = (int(v.kind), v.payload)
        out = self.vars.get(x, 0)
        if x not in self.stored and x not in self.entry:
            self.entry[x] = out
        return out

    def store(self, dst: ir.Value, value: int) -> None:
        assert isinstance(dst, ir.Val)
        if dst.kind in replay.FLAGS:
            value = int(value != 0)
        x = (int(dst.kind), dst.payload)
        self.vars[x] = value
        self.stored.add(x)

    # ---- what is shown -------------------------------------------------------------------------------------------

    def show(self, o: ir.Op, now: int) -> None:
        """An object's new picture; the one it replaces is drawn until its fade ends."""
        obj, asset = as_int(o["obj"]), o["asset"]
        old = self.shown.get(obj)
        if old is not None and not self.skip:  # skip mode: no fade (the effect gate)
            fade = o["fade"] if o.name == "OBJ_SET" else o["time"]
            self.transient[old] = max(self.transient.get(old, 0), now + us(self.value(fade)))
        if isinstance(asset, ir.AssetRef):
            self.shown[obj] = asset.identity

    def hide(self, obj: int, until: int) -> None:
        old = self.shown.pop(obj, None)
        if old is not None:
            self.transient[old] = max(self.transient.get(old, 0), until)

    def background(self, o: ir.Op, now: int) -> None:
        names = [x.name for x in o.spec.fixed]
        pics = [a.identity for a in o.symbols() if isinstance(a, ir.AssetRef)]
        dur = us(self.value(o["time"])) if "time" in names else 0
        old = self.shown.get(int(g.Target.BACKGROUND))
        if old is not None and dur:
            self.transient[old] = max(self.transient.get(old, 0), now + dur)
        for extra in pics[1:]:
            self.transient[extra] = max(self.transient.get(extra, 0), now + dur)
        if pics:
            self.shown[int(g.Target.BACKGROUND)] = pics[0]

    def unit_end(self) -> None:
        """The reading unit ends (its auto wait, skip mode, the player's wait): nothing held, nothing typed."""
        self.unit_hold = self.unit_typed = 0

    def refresh(self) -> None:
        """The assets in use at the virtual time."""
        now = self.t
        self.transient = {a: e for a, e in self.transient.items() if e > now}
        voice = frozenset(a for a, e in self.voices.values() if e > now)
        se = frozenset(a for a, e in self.se.values() if e > now)
        groups = [frozenset(a for c, a in self.music.items() if c // MUSIC_GROUP == k) for k in range(3)]
        new = Assets(
            frozenset(self.shown.values()) | frozenset(self.transient),
            groups[0],
            groups[1],
            groups[2],
            se,
            voice,
            frozenset({self.page}) if self.page else frozenset(),
        )
        if new != self.assets:
            self.assets = new


def as_int(v: ir.Value) -> int:
    assert isinstance(v, int), v
    return v


def flag_of(o: ir.Op) -> int:
    v = o["flags"] if "flags" in [x.name for x in o.spec.fixed] else 0
    return v if isinstance(v, int) else 0


def props_of(mask: int) -> tuple[int, ...]:
    return tuple(1 << b for b in range(5) if mask & 1 << b)
