# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (each op's wait and duration operands), script.md sections 5-6 (the VM
# clock, waits, auto mode), render.md sections 2-3 (the time rule, the commit protocol, effect lifetimes).
"""Pass 4, part two: the timeline (`docs/design/subsystems/converter.md` section 3): a session's ops on the virtual
clock in auto mode, with the active effects per target in op order (`effects`) and the assets in use after every op
(`session`); with an observer (`placement.Placements`), every placement of the pictures it watches (pass 4's
placement check: an object op as it applies, a staged one when its batch applies).

The clock is the runtime's virtual clock (script.md section 5, "The VM clock"; `clock`): every op has a virtual
start (us); a waiting op's wait ends at a virtual end, the next op's virtual start; an op runs in the VM step of the
vblank its virtual start falls in, and its effects count from its virtual start. The grid is the PSP's vblank for
the planning run and the runtime, the reference's frame for the oracle (a host switch, ruling W3-R22; the two runs
must execute the same ops: `display_rate`). Waits (script.md section 5, the op's `waits` in the bytecode spec), in
auto mode with screen effects on:

- `WAIT`: its time; `PAUSE`: its yields (each to the next vblank; with `handoff` each a hand-off yield, `effects`),
  then its time.
- `WINDOW_SHOW` / `WINDOW_HIDE`: when they change the window's state (the session starts with the window hidden)
  their lead yields, the fade (the procedure's loop polled by frame yields: until the first vblank at or after the
  fade's start plus its time, at least one yield) and their tail yields, else nothing; a `WINDOW_SHOW` of a shown
  window a `CHOICE` faded: its fade back's lead, time and tail (timed waits); `WINDOW_STYLE`: when the style changes
  (the session starts in ADV), a shown window's hide as `WINDOW_HIDE`'s and the hold yields, else nothing;
  `WINDOW_BAR`: when it changes the bar bit (the session starts with it on), its lead, its fade while the window is
  shown and its tail (timed waits), else nothing. `MODE`: its hold yields when it changes the bit.
- The commits and `WAIT_FX`: `effects`; so are the layers' removals that hold their original procedure's fixed
  waits around their fade, on a shown layer only (`effects.HELD`, ruling W3-R61).
- `MSG`: the typing primitive (`textpoll`, ruling W3-R46): in ADV a message with its `plate` bit, or with
  `plate_open` when it opens the runtime's backlog line, first presents its name plate's frame (ruling W3-R59); the
  first poll waits for the next vblank
  when the step presents, else comes at once, and the typing ends at the poll after the one that shows the last
  glyph node (the speed's glyph interval and fade, `TEXT_SPEED`: a scene's override, the one with its own auto-wait
  setting first, else the player's speed; the glyphs it reveals, or the oracle's text with its ruby readings,
  `Pacing.msg_glyphs`); without its wait flag the script runs on there; with it, auto mode waits for the first poll
  at or after the message's voice's end (the voice a message without wait carried to it, else the one played since
  the last text took one: a `VOICE_PLAY` is taken by the next `MSG` or `BACKLOG_ADD` while the backlog records;
  script.md section 6), which draws the cursor, then for `delay = auto_bytes x the delay per byte` (the scene
  override's auto-wait setting's, if it has one) and returns at the poll after the one that finds it run out, each
  poll at the next vblank after a pass that presents (the cursor's pictures, the session's presents rule) and at
  once after one that does not; in ADV a line end then clears the page with a form feed. A `PAGE` over a shown page
  not cleared since it was typed (the oracle: a message the original's page break precedes) is held by a form feed
  first, and the page is cleared. A form feed (the original's text primitive fading the page over the speed's form feed
  time, a draw at every poll) is a yield loop to the first vblank at or after its start plus that time, at least one;
  without that time one yield (a page break's by the presents rule; ruling W3-R59).
- `MUS_STOP` without wait on a playing channel: its hold's hand-off yields (`effects`).
- `VOICE_WAIT`: its channel's voice end (the channel's record, until a stop or wait clears it, or in skip mode a
  `VOICE_PLAY`, which plays none: ruling LR-45; clearing the voice not yet taken when it is that channel's);
  `SE_WAIT`, `MUS_STOP` with its fade, `MOVIE`: the sound's or movie's end (their lengths come with the pacing; a
  movie's lead and tail around it); `WAIT_UNTIL`: the timer base plus its time.
- `CHOICE`, `MENU`, `WAIT_CLICK`: the player's; the session's chooser decides and the script resumes at the next
  vblank (the earliest input; the oracle's session at the reference's resume frame, `Pacing.resumes`, as after a
  waiting MSG the reference ran with its auto advance off, ruling W3-R53); a `CHOICE` first fades the window out
  while the mode `choice_fades_window` is on (timed: its lead, its fade when the window is shown, its tail; the
  window is faded then), shows a hidden window as `WINDOW_SHOW` does (still faded) and fades its options window in
  (its lead, fade and tail), and after the input holds its hold, fades the options window out (lead, fade, tail),
  deletes it and holds its close yields (ruling W3-R57).
- The seen state (ruling W3-R31, script.md section 5): every original command and command-less statement has a seen
  flag (by unit and site; `seen`: per unit the sites in the order they run, by the body item each runs before, where
  the script reaches that item by falling through); the session reads each one's flag there, and when it differs
  from the flag read before the previous one the original's scenario loop hands off to its icon panel's thread: a
  frame yield. The one before is marked seen then (the original marks a command after it runs). A session starts
  with none read and with the system save's seen flags (`run`'s `seen`).

Skip mode (`skip`: the frames a page shows, the script header's `skip_frames_per_page`; script.md sections 5 and 7,
every line skipped as the reference's forced skip does): a skipped wait ends at once and the clock does not move
(WAIT, a gated `PAUSE`, the transitions' lead, time and hold — a transition still holds its end state's present,
`effects` —, `WAIT_FX`, the sound waits, `WAIT_UNTIL`, the window ops' fades, the timed brackets of `WINDOW_BAR` and a
fade back); frame yields and hand-off yields pass by their
rules (an ungated `PAUSE`, the window ops' and `MODE`'s frames, a commit's tail); the effect gate gives visual ops no
time; `WINDOW_BAR`'s and a fade back's fades are held (the effect switch alone filters them), and a `CHOICE` holds
its timed waits, fades and yields (a choice stops skip; its show of a hidden window as `WINDOW_SHOW`'s, ruling
W3-R57); voices and
the sound effects silent in skip mode are not played and a music fade completes at once; a movie its skip rule lets
skip mode skip holds nothing; a message, waiting or not, shows its page at once for `skip` frame yields, and a page
break or an ADV page's clear (a line end's) costs no yield. The oracle's input may name sites whose given
occurrences run in normal play (`Pacing.normal_play`: a skip trace's commands started while its input held the skip
key up, which the original's procedures read, ruling W3-R38): their ops run as outside skip mode, and what they start
runs on."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from itertools import islice

from ..common import ConverterError
from ..gen import ops as g
from . import model as ir
from . import presents, replay
from .clock import (
    PSP,
    VBLANK_MS,
    VBLANK_US,
    Assets,
    Chooser,
    Covering,
    Grid,
    Pacing,
    Step,
    callees_first,
    cycling,
    first_offered,
    us,
)
from .crop import KIND as CROP
from .effects import PRESENTS
from .messages import KEEP, Messages
from .placement import OPS as PLACEMENT_OPS
from .placement import Placements
from .session import OBJECT_OPS, TIMER, Frame, Session, as_int, flag_of

TRANSITIONS = frozenset({"COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE"})
BACKGROUND_CHANGES = frozenset({"BG_FADE", "BG_RULE", "BG_SEQ"})  # the immediate ones (BG_SET: a transition's batch)
STEPS_MAX = 4_000_000  # ops one session runs before the timeline gives up (a loop no variable ends)
# The ops whose draw (spec/bytecode.toml `draws`: when an op counts as drawn for the presents rule, script.md section
# 5) `Timeline.media` books by the attribute alone; the others book their own where their handler applies the change:
# a MSG at the poll it returns at (`msg`, `skip_msg`), CHOICE and MENU when the script resumes, the window ops at their
# fade's end state, PAGE at its page break's clear (`feed`), COMMIT_NOW when its batch applies (`effects`)
SELF_DRAWN = frozenset(
    {"MSG", "CHOICE", "MENU", "WINDOW_STYLE", "WINDOW_SHOW", "WINDOW_HIDE", "WINDOW_BAR", "PAGE", "COMMIT_NOW"}
)
DRAWS = frozenset(c.SPEC.name for c in g.OPS.values() if c.SPEC.draws != "never") - SELF_DRAWN
# a tail or terminal call's continuation (ADR-0018): its seen reads and releases run at the level's return as the
# caller's would, its flow (these ops) runs as nothing in the runtime, which holds no frame of the caller
DEFERRED_FLOW = frozenset({"JUMP", "RET", "END"})

__all__ = [
    "KEEP",
    "PSP",
    "VBLANK_MS",
    "VBLANK_US",
    "Assets",
    "Chooser",
    "Covering",
    "Grid",
    "Pacing",
    "Step",
    "Timeline",
    "TimelineError",
    "callees_first",
    "cycling",
    "display_rate",
    "first_offered",
]


def cropped_of(identity: str) -> str:
    """The key a crop chain's level key crops (`crop:<region>,<halvings>:<key>`: the ops name a chain's level 0 by it,
    ruling LR-27), else the key itself: the pacing's tables (a flipbook's interval, a sequence's rate) know the picture
    by its own key, whatever level of it the ops name."""
    kind, _, rest = identity.partition(":")
    return rest.partition(":")[2] if kind == CROP else identity


class TimelineError(ConverterError):
    """A session the timeline cannot run: an unknown callee or label, a value an op needs that it cannot know, a
    session that does not end; two runs of one session on two grids that execute different ops."""


def display_rate(a: Sequence[Step], b: Sequence[Step], at: Sequence[tuple[int, int]]) -> Counter[int]:
    """The display-rate adaptation's accounting (ruling W3-R22): two runs of one session on two grids (`a`, the
    oracle's; `b`, the PSP's) must execute the identical op sequence (else `TimelineError`); per interval between the
    steps at the index pairs `at` (the intervals T-TRACE compares: none the player's time opens, ruling W3-R55 m4),
    the frames of `b` less those of `a`, counted."""
    if len(a) != len(b) or any((x.unit, x.index, x.op) != (y.unit, y.index, y.op) for x, y in zip(a, b, strict=True)):
        raise TimelineError("the session executes other ops on the PSP's vblank than on the oracle's grid")
    out: Counter[int] = Counter()
    for i, j in at:
        out[(b[j].frame - b[i].frame) - (a[j].frame - a[i].frame)] += 1
    return out


class Timeline(Messages):
    """Runs sessions (see the module text): `units` by name (after layout: pages and auto bytes filled), on `grid`
    (the PSP's vblank unless the oracle switches it)."""

    def __init__(
        self,
        units: Mapping[str, ir.Unit],
        pacing: Pacing,
        menus: Mapping[str, replay.Menu],
        met_shown: Mapping[tuple[str, int], frozenset[bool]] | None = None,
        grid: Grid = PSP,
        skip: int = 0,
        placements: Placements | None = None,
        seen: Mapping[str, Mapping[int, tuple[int, ...]]] | None = None,
    ) -> None:
        self.units = units
        self.seen = seen or {}  # per unit and body index: the sites whose seen flags are read before that item
        self.pacing = pacing
        self.menus = menus
        self.grid = grid
        self.skip = skip  # skip mode with this many frames per page (`skip_frames_per_page`); 0: auto mode
        self.placements = placements  # the placement check's observer of every session it runs
        self.met_shown = met_shown or {}  # per object site: shown or not in the states the whole-game replay met
        self.labels = {
            n: {it.name: k for k, it in enumerate(u.body) if isinstance(it, ir.Label)} for n, u in units.items()
        }
        self.endless_waits: list[tuple[str, int]] = []  # WAIT_FX that only a click or skip would end
        self.seen_handoffs = 0  # the hand-offs the seen state held (a count for the facts)
        self.unknown_lengths: set[str] = set()  # sounds and movies the pacing has no length for
        self.turns: list[tuple[str, int]] = []  # each later page a message over several pages showed: id, time (us)
        # each turn a page's own text held past its borrowed share (ruling LR-98): unit, MSG site, the added us
        self.added: list[tuple[str, int, int]] = []
        self.resumable: Counter[str] = Counter()  # the threads' states resumable ops start with (`Threads.saved`)

    def run(
        self,
        root: str,
        chooser: Chooser = first_offered,
        saved: Mapping[replay.Var, int] | None = None,
        seen: frozenset[tuple[str, int]] = frozenset(),
        origin: int = 0,
    ) -> Iterator[Step]:
        """The steps of one session from `root` (a unit entered from the title) with the system save `saved` and its
        seen flags `seen` (unit, site), its virtual clock starting at `origin` (us, a vblank of the grid: the oracle's
        session starts where the reference's engine clock stood, ruling W3-R52)."""
        if root not in self.units:
            raise TimelineError("a session root that is not a unit")
        s = Session([Frame(root, 0)], dict(saved or {}), origin)
        s.skip = bool(self.skip)
        s.seen = set(seen)
        count = 0
        frame, breaks = self.grid.frame, self.pacing.page_breaks
        runs: Counter[tuple[str, int]] = (
            Counter()
        )  # per site: the times the session reached it (`normal_play`, `rain_dues`, `shake_ticks`)
        site: tuple[str, int] | None = None
        while s.stack:
            f = s.stack[-1]
            body = self.units[f.unit].body
            if f.fell:  # the seen flags read here (by falling through), the original's page break with its own
                for src in self.seen.get(f.unit, {}).get(f.pc, ()):
                    self.seen_read(s, f.unit, src)
                    if breaks is not None and (f.unit, src) in breaks:
                        self.feed(s, self.page_break(s))
                f.fell = False
            if f.pc >= len(body):
                s.stack.pop()
                continue
            it = body[f.pc]
            count += 1
            if count > STEPS_MAX:
                raise TimelineError(f"a session runs more than {STEPS_MAX} ops")
            if isinstance(it, ir.Label):
                f.pc, f.fell = f.pc + 1, True
                continue
            ops = list(it.ops()) if isinstance(it, ir.Batch) else [it]
            if breaks is None:
                self.feed(s, self.page_clear(s, ops))
            index, unit = f.pc, f.unit
            f.pc, f.fell = f.pc + 1, True
            for o in ops:
                start, read = s.t, len(s.entry)
                self.catch_up(s, start)  # the original's threads' passes while the script waited (`threads`)
                stub = self.stub(s, f.unit, o)
                if o.spec.resumable:  # what a save taken in its wait must carry (formats.toml save, W3-R47)
                    self.resumable.update(self.saved(s, start))
                if o.src is not None and site != (f.unit, o.src):
                    site = (f.unit, o.src)
                    runs[site] += 1
                    self.dues_anchor(s, site, runs[site], start)  # the oracle's rain redraws (`threads`)
                    self.seq_anchor(s, site, runs[site])  # the oracle's reference frame sequence (`threads`)
                    self.shake_anchor(s, site, runs[site], start)  # the oracle's shake ticks (`effects`)
                    s.resume = (self.pacing.resumes or {}).get(site, {}).get(runs[site])  # its player's wait's end
                normal = o.src is not None and runs[(f.unit, o.src)] in self.pacing.normal_play.get((f.unit, o.src), ())
                end = self.played(s, f, o, chooser) if normal else self.op(s, f, o, chooser)
                if f.mode != g.CallMode.PUSH and o.name in DEFERRED_FLOW:
                    s.t = end  # a tail or terminal caller's flow at its level's return: the runtime runs none of it;
                    continue  # what was read before it goes with the next step
                reads, s.reads, fresh, s.fresh = tuple(s.reads), [], tuple(r for _, r in s.fresh), []
                ready, s.ready = s.ready, None
                chosen, s.chosen = s.chosen, None
                entry = tuple(islice(s.entry.items(), read, None)) if len(s.entry) > read else ()
                held, s.waited = s.waited, None
                yield Step(
                    unit,
                    index,
                    o.src,
                    o.name,
                    frame(start),
                    frame(end),
                    s.assets,
                    stub,
                    start,
                    end,
                    reads,
                    fresh,
                    ready,
                    chosen,
                    entry,
                    held,
                )
                s.t = end

    def played(self, s: Session, f: Frame, o: ir.Op, chooser: Chooser) -> int:
        """The op `o` run in normal play within a skip-mode session (`Pacing.normal_play`): its waits and the effect
        gate as outside skip mode."""
        frames = self.skip
        self.skip, s.skip = 0, False
        try:
            return self.op(s, f, o, chooser)
        finally:
            self.skip, s.skip = frames, bool(frames)

    def seen_read(self, s: Session, unit: str, src: int) -> None:
        """The seen flag of the original command or command-less statement (`unit`, `src`) read before it runs (once:
        a second read of the one running is none): the one before is marked seen, and a flag that differs from the
        one read before it holds the hand-off to the original's icon panel's thread, a frame yield (census
        33435ef1e4354c2b:11-19, :43-45; ruling W3-R31)."""
        key = (unit, src)
        if key == s.seen_now:
            return
        s.reads.append(key)
        if s.seen_now is not None:
            s.seen.add(s.seen_now)
        flag = key in s.seen
        if flag != s.seen_last:
            s.t = self.grid.yields(s.t)
            self.seen_handoffs += 1
        s.seen_last, s.seen_now = flag, key

    def stub(self, s: Session, unit: str, o: ir.Op) -> bool:
        """Whether an object op meets its object in a state (showing a picture or not, in the committed scene) the
        whole-game replay never meets at its site (a session entered at a scene, as the reference's stub-entered
        traces are), and keeps the committed state."""
        if o.name not in OBJECT_OPS:
            return False
        obj = as_int(o["obj"])
        met = self.met_shown.get((unit, o.src or -1))
        out = met is not None and (obj in s.committed) not in met
        after = o.name != "OBJ_REMOVE" if o.name in ("OBJ_SET", "OBJ_XFADE", "OBJ_REMOVE") else None
        if o.name == "OBJ_XFADE" and flag_of(o) & g.ObjFlags.ONLY_SHOWN and obj not in s.committed:
            after = None  # nothing on an object that shows nothing
        key = as_int(o["key"]) if o.name == "OBJ_SET" else 0
        asset = o["asset"].identity if o.name == "OBJ_SET" and isinstance(o["asset"], ir.AssetRef) else None
        if after is not None and flag_of(o) & g.ObjFlags.STAGED:
            s.pending.append((obj, after, o.name, key, asset))
        elif after is not None:
            (s.committed.add if after else s.committed.discard)(obj)
            if o.name == "OBJ_SET":
                s.keys[obj] = key
        return out

    # ---- one op -----------------------------------------------------------------------------------------------

    def op(self, s: Session, f: Frame, o: ir.Op, chooser: Chooser) -> int:
        """Run one op at the session's virtual time; the virtual time its wait ends."""
        h = _CONTROL.get(o.name)
        if h is not None:
            return h(self, s, f, o, chooser)
        return self.media(s, o)

    def _jump(self, s: Session, f: Frame, o: ir.Op, chooser: Chooser) -> int:
        f.pc, f.fell = self.target(f.unit, o), False
        return s.t

    def _jump_if(self, s: Session, f: Frame, o: ir.Op, chooser: Chooser) -> int:
        cmp = o["cmp"]
        assert isinstance(cmp, int)
        if replay._cmp(s.value(o["a"]), cmp, s.value(o["b"])):
            f.pc, f.fell = self.target(f.unit, o), False
        return s.t

    def _set(self, s: Session, f: Frame, o: ir.Op, chooser: Chooser) -> int:
        if o.name == "SET":
            s.store(o["dst"], s.value(o["src"]))
        elif o.name == "CALC":
            op = o["op"]
            assert isinstance(op, int)
            s.store(o["dst"], replay._calc(op, s.value(o["a"]), s.value(o["b"])))
        elif o.name == "RAND":
            s.store(o["dst"], 0)  # the planning draw (the runtime's seeded draw differs per session)
        elif o.name == "CLOCK":
            s.store(o["dst"], s.t // 1000)  # the virtual time
        else:  # the player's wait: it resumes at a vblank (the input's; the earliest, the next after its start)
            s.unit_end()  # it ends the reading unit (ruling LR-94)
            choice = o.name == "CHOICE"
            t = self.choice_open(s, o) if choice else s.t
            s.ready = self.grid.frame(t) if choice else None  # its options panel starts there
            s.store(o["dst"], chooser(f.unit, o, self.offered(s, o)))
            got = self.resumed(s, self.grid.yields(t))  # the options drawn, then taken down at the input
            s.drawn = max(s.drawn, got)
            if not choice:
                self.logged(s)  # its log in the backlog
                return got
            s.chosen = self.grid.frame(got)
            return self.choice_close(s, o, got)
        return s.t

    def _flow(self, s: Session, f: Frame, o: ir.Op, chooser: Chooser) -> int:
        if o.name == "CALL":
            callee = o["unit"]
            assert isinstance(callee, ir.UnitRef)
            if callee.name not in self.units:
                raise TimelineError("a CALL of a unit that does not exist")
            f.mode = as_int(o["mode"])  # tail, terminal: the caller's frame is the runtime's no more (ADR-0018)
            s.stack.append(Frame(callee.name, 0))
        elif o.name == "RET":
            s.stack.pop()
        else:
            s.stack.clear()
        return s.t

    def _timer(self, s: Session, f: Frame, o: ir.Op, chooser: Chooser) -> int:
        now = s.t
        if o.name.startswith("WINDOW_"):
            return self.window_op(s, o)
        if o.name == "TIMER_BASE":
            adv = s.value(o["advance"])
            s.timer = s.timer + us(adv) if adv else now
            s.began[TIMER] = s.began[TIMER] if adv else now
            return now
        if o.name == "WAIT_UNTIL":
            s.store(o["dst"], 1)
            if self.skip:
                return now
            due = s.timer + us(s.value(o["time"]))
            s.hold(due, [(s.began[TIMER], due)])
            return max(now, due)
        if o.name == "WAIT":  # skip mode: a clickable one (the original's key-watching wait) yields once first
            if self.skip:
                return self.handoff(s, now, 1) if flag_of(o) & g.WaitFlags.CLICKABLE else now
            return now + us(s.value(o["time"]))
        if o.name == "PAUSE":
            if self.skip and flag_of(o) & g.PauseFlags.GATED:  # a fixed wait of an effect: none in skip mode
                return now
            n = as_int(o["yields"])
            t = self.handoff(s, now, n) if flag_of(o) & g.PauseFlags.HANDOFF else self.grid.yields(now, n)
            return t + us(s.value(o["time"]))
        raise TimelineError(f"{o.name} is not a timer op")

    def timed(self, s: Session, v: ir.Value) -> int:
        """A timed wait's duration (us): none in skip mode, which ends a skipped wait at once (script.md section 5)."""
        return 0 if self.skip else us(s.value(v))

    def window_op(self, s: Session, o: ir.Op) -> int:
        """When a window op's wait ends (W3-R16): its lead, fade and tail when it changes the window's state, a style
        change's hold besides; its own virtual start else."""
        now, grid = s.t, self.grid
        if o.name == "WINDOW_BAR":
            on = int(as_int(o["on"]) != 0)
            if on == s.bar:
                return now
            s.bar = on
            fade = us(s.value(o["fade"])) if s.window else 0  # skip mode does not shorten it (the op's doc)
            t = self.layer_fade(s, now + self.timed(s, o["lead"]), fade)
            return t + self.timed(s, o["tail"])
        if o.name == "WINDOW_STYLE":
            style = as_int(o["style"])
            if style == s.style:
                return now
            t = self.window_fade(s, o, now, clears=s.style == g.Window.ADV) if s.window else now
            s.fed = s.fed or (s.window and s.style == g.Window.ADV)  # the hide clears an ADV page
            s.window, s.style = False, style
            return grid.yields(t, as_int(o["hold"]))
        show = o.name == "WINDOW_SHOW"
        if show and s.window and s.faded:  # the fade back of a window a CHOICE faded (a99abe5292620a89:603-608)
            s.faded = False  # skip mode ends the two waits at once, not the fade (the op's doc)
            t = self.layer_fade(s, now + self.timed(s, o["unfade_lead"]), us(s.value(o["unfade"])))
            return t + self.timed(s, o["unfade_tail"])
        if s.window == show:
            return now
        s.window = show
        s.faded = s.faded and not show  # a hidden window's show makes it opaque at once (:589-591)
        s.fed = s.fed or (
            not show and s.style == g.Window.ADV
        )  # an ADV hide clears the page (a99abe5292620a89:626-636)
        return self.window_fade(s, o, now, clears=not show and s.style == g.Window.ADV)

    def layer_fade(self, s: Session, t: int, fade: int) -> int:
        """The end of a fade the original runs with the engine's layer fade from `t` for `fade` us (the window bar's,
        a choice's, a fade back's): its time, and no sooner than the first vblank after its start, where it presents
        its end state, also without time (ruling W3-R34); drawn there."""
        t = max(t + fade, self.grid.yields(t))
        s.drawn = max(s.drawn, t)
        return t

    def window_fade(self, s: Session, o: ir.Op, now: int, prefix: str = "", clears: bool = False) -> int:
        """A window show's or hide's end: its lead yields, the fade polled by frame yields (the first vblank at or
        after the fade's start plus its time, at least one yield; the lowering gives it the original loop's whole
        ticks), its tail yields (`prefix`: the operands' prefix, CHOICE's `show_`). With no time for the fade (skip
        mode) the original's loop still runs one 4 ms tick, a pass of its threads that presents only when the step
        does (the presents rule): a hide of a shown ADV window (`clears`) presents its cleared page before the loop,
        so its tick crosses a vblank; a show presents nothing first, so its tick crosses one only when something else
        was drawn in the step or a running effect requests a present (rulings W3-R28 S1, W3-R34, W3-R49)."""
        grid = self.grid
        t = grid.yields(now, as_int(o[prefix + "lead"]))
        if not self.skip:  # skip mode: the fade at once, the frames held (script.md section 5)
            t = grid.polled(t, t + us(s.value(o[prefix + "fade"])))
        else:
            s.drawn = max(s.drawn, t) if clears else s.drawn
            t = self.handoff(s, t, 1)
        s.drawn = max(s.drawn, t)  # the fade's last step drawn (W3-R24's presents), then the tail
        return grid.yields(t, as_int(o[prefix + "tail"]))

    def choice_open(self, s: Session, o: ir.Op) -> int:
        """A CHOICE before the player's input (its doc): while `choice_fades_window` is on, its lead, the message
        window's fade out when the window is shown, its tail, and the window is faded; then a hidden window's show as
        `WINDOW_SHOW`'s, still faded; then the options window's lead, fade in and tail. Its timed waits and fades hold
        in skip mode too (a choice stops skip; the original's procedure gives its waits their times as they are). First
        its open yields, hand-off yields (the original's passes before its save's snapshot and for its encode)."""
        t = self.handoff(s, s.t, as_int(o["open_yields"]))
        if s.modes.get(int(g.Mode.CHOICE_FADES_WINDOW), 0):
            fade = us(s.value(o["fade"])) if s.window else 0
            t = self.layer_fade(s, t + us(s.value(o["lead"])), fade) + us(s.value(o["tail"]))
            s.faded = True
        if not s.window:
            s.window = True
            t = self.window_fade(s, o, t, "show_")
        t = self.layer_fade(s, t + us(s.value(o["options_lead"])), us(s.value(o["options_fade"])))
        return t + us(s.value(o["options_tail"]))

    def choice_close(self, s: Session, o: ir.Op, t: int) -> int:
        """A CHOICE after the player's input at `t` (its doc), in skip mode too: its hold, the options window's lead,
        fade out and tail, the window deleted; the message window's page and name plate cleared, the plate's clear
        presented in ADV (a frame yield: the first pass of the original's hand-off presents it); then its close yields
        (the hand-off's pass in which the original's icon panel's thread presents its panel anew)."""
        t += us(s.value(o["close_hold"])) + us(s.value(o["options_lead"]))
        t = self.layer_fade(s, t, us(s.value(o["options_fade"]))) + us(s.value(o["options_tail"]))
        s.fed = True
        self.logged(s)  # its log in the backlog
        if s.style == g.Window.ADV:
            s.drawn = max(s.drawn, t)
            t = self.grid.yields(t)
        return self.grid.yields(t, as_int(o["close_tail"]))

    def wait_click(self, s: Session, o: ir.Op, staged: bool) -> int:
        """WAIT_CLICK: the player's, at a vblank; it ends the reading unit (ruling LR-94)."""
        s.unit_end()
        return self.resumed(s, self.grid.yields(s.t))

    def offered(self, s: Session, o: ir.Op) -> list[int]:
        if o.name == "CHOICE":
            count = o["count"]
            assert isinstance(count, int)
            return list(range(count)) or [0]
        menu = o["menu"]
        m = self.menus.get(menu.identity) if isinstance(menu, ir.AssetRef) else None
        if m is None:
            raise TimelineError("a MENU whose definition the front end did not give")
        out = [i for i, b in enumerate(m.buttons) if s.value(b)]
        return [*out, -1] if m.back or not out else out

    def target(self, unit: str, o: ir.Op) -> int:
        t = o["target"]
        assert isinstance(t, ir.LabelRef)
        k = self.labels[unit].get(t.name)
        if k is None:
            raise TimelineError(f"unit {self.units[unit].file_hash:016x}: label {t.name} is not in the body")
        return k

    # ---- sound, text --------------------------------------------------------------------------------------------

    def media(self, s: Session, o: ir.Op) -> int:
        """Effects, sounds, text and the waits on them."""
        staged = o.spec.staged == "always" or (bool(o.spec.staged) and bool(flag_of(o) & g.ObjFlags.STAGED))
        now = s.t = s.t if staged else self.stop_motion(s, o)  # W3-R26 E: a stop of its object's motion first
        if o.name == "OBJ_SET" and as_int(o["free"]) and not staged:  # then its animation's frees (W3-R34)
            now = s.t = self.free_animations(s, [as_int(o["obj"])] * as_int(o["free"]), now)
        elif o.name in TRANSITIONS:  # a transition's stops and frees before its clear and its own effect (W3-R34)
            self.seq_end(s, now)  # its snapshot frees the background's frame sequence first (`frames`)
            # then its fixed wait before its tween, after the frees' hand-off yields (census
            # 20248512667d12f9:226-252, :335); skip mode and the effect gate end it at once
            now = s.t = self.sweep(s, o) + self.gate(us(s.value(o["lead"])))
        elif o.name in BACKGROUND_CHANGES:
            self.frames(s, o, now)
        acted = o.name not in PRESENTS  # a layer op that changes nothing draws nothing
        held = self.held_lead(s, o)  # a removal's fade after its lead, on a shown layer only (ruling W3-R61)
        now = now if held is None else held
        changes = [(target, prop, self.gate(raw)) for target, prop, raw in self.effects(s, o)]  # the gate: skip mode
        if staged and self.idle_change(s, o, changes):  # its commit waits for its record only (ruling W3-R44)
            s.idle.add(as_int(o["obj"]))
            changes = []
        for target, prop, dur in changes:
            acted = True
            rq = presents.request(o, prop, s.levels, target)  # its present requests (analysis note A-16)
            if staged:
                s.staged.append((target, prop, dur, o.name, rq))
                continue
            self.start(s, target, prop, now, dur, rq=rq)
            if o.name in PRESENTS:  # its end state presented at the next vblank, whatever its time (W3-R34)
                s.presented[target] = self.grid.yields(now)
            if o.name == "QUAKE" and dur:  # it holds every present until it ends (A-16 section 2.5)
                s.quake, s.held = (now, now + dur), False
        for target in {c[0] for c in changes}:
            presents.track(o, s.levels, target)
        if self.placements is not None and o.name in PLACEMENT_OPS:  # a staged one when its batch applies
            if staged:
                s.places.staged.append((as_int(o["obj"]), s.stack[-1].unit, o))
            else:
                self.placements.op(s.places, s.stack[-1].unit, o)
        # a removal of an object that shows nothing draws nothing (OBJ_REMOVE's doc, ruling W3-R50)
        empty = o.name == "OBJ_REMOVE" and as_int(o["obj"]) not in s.shown
        h = _MEDIA.get(o.name)
        # a held removal is its own wait: its fade, then its tail
        end = h(self, s, o, staged) if h is not None else now if held is None else self.held_end(s, o, held)
        draws = o.spec.draws  # `deferred`: with `free`, drawn when its record frees it (`threads`)
        deferred = draws == "deferred" and (bool(as_int(o["free"])) or empty)
        if (
            not staged and o.name in DRAWS and acted and not deferred
        ):  # what is shown changes (the original presents it)
            s.drawn = max(s.drawn, end if draws == "end" else now)
        if o.name == "OBJ_SET" and as_int(o["start"]) and not staged:  # its flipbook's start (W3-R34)
            end = s.t = self.start_animation(s, as_int(o["obj"]), self.flipbook(o), end)
        s.refresh()
        return end

    def frames(self, s: Session, o: ir.Op, now: int) -> None:
        """The background's frame sequences at a background change (ruling W3-R59): the running ones run on through
        its fade and end then (the original moves the layer's sequence aside and frees it after the fade, census
        e015f21ba7b8b23e:50-54, :93, :160-172; a transition frees it at its snapshot, before its tween,
        20248512667d12f9:218-224: at its op's virtual start, before its frees and its lead, `media`); a
        BG_SEQ then starts its own from its virtual start less its `lead`, at its rate (`Pacing.sequences`)."""
        self.seq_end(s, now + self.gate(us(s.value(o["time"]))))
        if o.name != "BG_SEQ":
            return
        asset = o["asset"]
        fps = self.pacing.sequences.get(cropped_of(asset.identity)) if isinstance(asset, ir.AssetRef) else None
        if fps is None:
            raise TimelineError("a frame sequence whose rate the pacing does not know")
        self.seq_start(s, fps, now - self.gate(us(as_int(o["lead"]))))  # it starts before its fixed wait (W3-R60)

    @staticmethod
    def idle_change(s: Session, o: ir.Op, changes: Sequence[tuple[int, int, int]]) -> bool:
        """Whether a staged object op draws nothing when its batch applies: its object shows nothing, it gives it no
        picture and it starts no timed effect (a cross-fade with `only_shown`, a removal, a tween; the original's
        bust-shot procedure stages the slot's record whatever it shows and the controller returns at once on an empty
        slot, census 986a81d9438ab4d2:162-165, :257-258, :305-306; ruling W3-R44)."""
        if o.name not in OBJECT_OPS or o.name == "OBJ_SET" or as_int(o["obj"]) in s.shown:
            return False
        if o.name == "OBJ_XFADE" and not flag_of(o) & g.ObjFlags.ONLY_SHOWN:
            return False
        return not any(dur for _, _, dur in changes)

    def flipbook(self, s_o: ir.Op) -> int:
        """A flipbook's interval between its patterns (us), from the pacing (`Pacing.flipbooks`), a cropped level's
        from the flipbook it crops (`cropped_of`)."""
        asset = s_o["asset"]
        got = self.pacing.flipbooks.get(cropped_of(asset.identity)) if isinstance(asset, ir.AssetRef) else None
        if got is None:
            raise TimelineError("an animation's start whose flipbook the pacing does not know")
        return us(got)

    def _se(self, s: Session, o: ir.Op, staged: bool) -> int:
        now, ch = s.t, as_int(o["ch"])
        if o.name == "SE_PLAY":
            asset = o["asset"]
            silent = self.skip and flag_of(o) & g.SeFlags.SILENT_IN_SKIP  # skip mode: not played
            if isinstance(asset, ir.AssetRef) and not silent:
                s.se[ch] = (asset.identity, now + us(self.length(asset)))
                s.began[("se", ch)] = now
        elif o.name == "SE_STOP":
            s.se.pop(ch, None)
        elif ch in s.se and not self.skip:  # SE_WAIT (skip mode ends it at once)
            s.hold(s.se[ch][1], [(s.began[("se", ch)], s.se[ch][1])])
            return max(now, s.se[ch][1])
        return now

    def _music(self, s: Session, o: ir.Op, staged: bool) -> int:
        now, ch = s.t, as_int(o["ch"])
        if o.name == "MUS_PLAY":
            asset = o["asset"]
            if isinstance(asset, ir.AssetRef):
                s.music[ch] = asset.identity
        elif o.name == "MUS_STOP":
            playing = s.music.pop(ch, None) is not None
            if flag_of(o) & g.StopFlags.WAIT:  # skip mode completes the fade at once (script.md section 7)
                return now + self.timed(s, o["fade"])
            if playing:  # the hand-off to the music monitor (W3-R24); a silent channel: nothing
                return self.handoff(s, now, as_int(o["hold"]))
        return now

    def _mode(self, s: Session, o: ir.Op, staged: bool) -> int:
        """A mode bit: its hold when the op changes the bit's value."""
        mode, value = as_int(o["mode"]), as_int(o["value"])
        changed = s.modes.get(mode, 0) != value
        s.modes[mode] = value
        return self.grid.yields(s.t, as_int(o["hold"]) if changed else 0)

    def _movie(self, s: Session, o: ir.Op, staged: bool) -> int:
        """Its lead, the movie's length and its tail (auto mode plays every movie; skip mode skips one its skip rule
        lets it skip, a movie seen before counting as unseen in a session from the title)."""
        if self.skip and as_int(o["skip"]) == g.MovieSkip.ALWAYS:
            return s.t
        return s.t + us(s.value(o["lead"])) + us(self.length(o["asset"])) + us(s.value(o["tail"]))


_Control = Callable[[Timeline, Session, Frame, ir.Op, Chooser], int]
_CONTROL: dict[str, _Control] = {
    "JUMP": Timeline._jump,
    "JUMP_IF": Timeline._jump_if,
    **dict.fromkeys(("SET", "CALC", "RAND", "CLOCK", "CHOICE", "MENU"), Timeline._set),
    **dict.fromkeys(("CALL", "RET", "END"), Timeline._flow),
    **dict.fromkeys(
        ("TIMER_BASE", "WAIT_UNTIL", "WAIT", "PAUSE", "WINDOW_STYLE", "WINDOW_SHOW", "WINDOW_HIDE", "WINDOW_BAR"),
        Timeline._timer,
    ),
}
_Media = Callable[[Timeline, Session, ir.Op, bool], int]
_MEDIA: dict[str, _Media] = {
    **dict.fromkeys(
        ("OBJ_SET", "OBJ_XFADE", "OBJ_REMOVE", "BG_SET", "BG_FADE", "BG_RULE", "BG_SEQ"), Timeline.shown_op
    ),
    **dict.fromkeys(("COMMIT_NOW", "COMMIT_FADE", "COMMIT_RULE", "COMMIT_MOVE"), Timeline.commit),
    **dict.fromkeys(("VOICE_PLAY", "VOICE_STOP", "VOICE_WAIT"), Timeline._voice),
    "BACKLOG_ADD": Timeline._backlog,
    **dict.fromkeys(("SE_PLAY", "SE_STOP", "SE_WAIT"), Timeline._se),
    **dict.fromkeys(("MUS_PLAY", "MUS_STOP"), Timeline._music),
    "MOVIE": Timeline._movie,
    "MODE": Timeline._mode,
    "PAGE": Timeline._page,
    "TEXT_SPEED": Timeline._text_speed,
    "MSG": Timeline.msg,
    "WAIT_CLICK": Timeline.wait_click,
    "WAIT_FX": Timeline.wait_fx,
}
