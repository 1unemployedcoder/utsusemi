# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: render.md sections 5, 6 (the frame budget, the remedies), 7 (the blur's factor), 9 (the
# cross-fade classes) and 12; spec/cost-model.toml; rulings W4-R22, W4-R23, LR-191 and LR-193.
"""Pass 10's prices and remedies (`ir.cost`'s module text): a frame's GE work under the pairs' methods and the blur
factors given (`Pricing`), render.md section 6's remedies over every frame met and each site's costliest frame under
the final methods (`finish`); where a hardware run measured a site (`Measured`, ruling LR-193), it rules over the
model for the budget: a frame the model puts over it at a site the run drew within it, as the run drew it (no pair of
the frame in class X there, no factor on its blur), takes no remedy and fails nothing, the measured time its reason. A
run measured a site over the budget on the GE's own evidence: its GE p99 there (over the frames whose GE was the longer
side) over it, or more of its frames than the tolerance missed their vblank on the GE over it (`measured_over`: a
site's p99 runs over every frame drawn there, its few costliest among its many reading frames, and hides them; lane
COSTLOOP); within it where the bound of every frame (the GE's time, else the CPU's, which the GE took no longer than)
is within it at p99 and the GE missed none; else the run decides nothing there and the model's band stands (a bound
over the budget by the CPU's time is the engine's, not the GE's). A site measured over is over whatever the model prices
it at (ruling LR-273: the hardware is the authority, the owner's decision 2.1): its remedies target the measured
overshoot, the price of its costliest frame the runs measured over scaled by the budget over the measured time (the
model's own error at that site taken as it stands: the PSP's time comes under the budget by the share the remedies take
off the price; the same target for each frame there, as the time measured is the site's costliest frames'), moving the
pairs within the owner's error share the largest saving first, the fewest moves that reach it; where none does, it is
accepted at 30 frames a second (`MEASURED_OVER`), and every such site is listed with its outcome (`Result.over_sites`,
`unlisted`). One the lights tip over waits on the owner's open decision on them (ruling LR-297, `OWNER_PENDING`):
accepted provisionally under his decision 3.1 and listed apart (`Result.pending`), never failed nor hidden; a frame the
lights tip over that no run measured still fails. The misses that were not the GE's (its CPU's, a late hand-over) take
no GE remedy: they are listed per site and run for the engine (`Run.other`)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from .cost import At, C, Cost, Drawn, Fade, Site, Stack, X, bound
from .target import Costs

MEASURED_OVER = "measured over, no remedy within the error bound"  # the owner's acceptance of such a site (LR-273)
# a measured-over site the lights tip over: the owner's open decision on the lights (ruling LR-297), accepted
# provisionally under his decision 3.1 until he answers, listed apart
OWNER_PENDING = "owner pending: PLAN.md:254"


@dataclass(frozen=True)
class Priced:
    """A frame's price: the GE's work and the lights' and streaks' CPU work (ms), and its pixels as priced (the
    geometry it costs most at)."""

    ge: float
    effects_cpu: float
    drawn: Drawn


@dataclass
class Result:
    """What the pass found: per site its costliest frame, the pairs moved to class X (unit, old, new) by reason, the
    `BLUR` ops given a factor, the frames over the budget with no remedy left (site, what) with what tips each over
    (`Pricing.cause`), the live bounds above the runtime's caps (site, what), the distinct frames priced, the frames
    (site and stack) priced after culling, the pictures the pass could not size, every frame (site and stack) over
    the budget with no remedy left, the site of the frame that moved each pair to class X and, per `BLUR` op given a
    factor, the frame that took it (its site, its price at its own factor and with it, the blur's width there), and
    the sites whose measured time ruled a frame the model put over the budget."""

    worst: dict[Site, tuple[Priced, Stack]]
    moved: dict[str, set[tuple[str, str, str]]]
    failed: list[tuple[Site, str]]
    over_cap: list[tuple[Site, str]]
    frames: int
    unsized: int
    bounds: dict[str, dict[Site, int]] = field(default_factory=dict)
    causes: dict[Site, str] = field(default_factory=dict)
    factors: set[At] = field(default_factory=set)
    culled: int = 0
    stacks_over: frozenset[tuple[Site, Stack]] = frozenset()
    moved_at: dict[tuple[str, str, str], Site] = field(default_factory=dict)
    factor_frames: dict[At, tuple[Site, float, float, int]] = field(default_factory=dict)
    measured: dict[Site, float] = field(default_factory=dict)  # a measured site that ruled: its measured p99 (ms)
    # per site its verdict (`band`, or measured over / within), its costliest frame's class, price and true range (ms)
    bands: dict[Site, tuple[str, str, float, float, float]] = field(default_factory=dict)
    # the frames over the budget the owner accepted (ruling LR-207), per site its cause and what is over, and the pairs
    # a remedy would have moved that his threshold kept in class C; per site a run measured over the budget (ruling
    # LR-273) its outcome ("remedied", "accepted", "failed"), the measured time, its frame's price before the remedies
    # and the remedies' target (ms)
    accepted: dict[Site, tuple[str, str]] = field(default_factory=dict)
    kept: frozenset[tuple[str, str, str]] = frozenset()
    over_sites: dict[Site, tuple[str, float, float, float]] = field(default_factory=dict)
    # per site measured over that the lights tip over (ruling LR-297): its reason and what is over
    pending: dict[Site, tuple[str, str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Run:
    """A hardware run's GE times by site (ruling LR-193): per site the p99 (ms) over every frame the run drew there of
    its bound (the GE's time, else the CPU's), the pairs (unit, old, new) the run drew in class X and the `BLUR` ops it
    drew with a factor (what the run drew), and per site its frames that missed their vblank on the GE over the budget
    (none where not listed), the median of their GE times (ms), its frames there with its misses that were not the
    GE's (the engine's) and the GE's own p99; its name."""

    sites: Mapping[Site, float]
    moved: frozenset[tuple[str, str, str]]
    factors: frozenset[At]
    misses: Mapping[Site, int] = field(default_factory=dict)
    over_ms: Mapping[Site, float] = field(default_factory=dict)
    ge_p99: Mapping[Site, float] = field(default_factory=dict)  # the GE's own p99 there (its GE-longer frames; ms)
    other: Mapping[Site, tuple[int, int]] = field(default_factory=dict)
    name: str = ""


def measured_over(ge_p99_ms: float, ge_misses: int, budget_ms: float, misses_max: int) -> bool:
    """A run's verdict on a site (see the module text): over the budget where the GE's own p99 there is, or where more
    of its frames than `misses_max` missed their vblank on the GE over it."""
    return ge_p99_ms > budget_ms or ge_misses > misses_max


def over_time(seen: Seen, budget_ms: float, misses_max: int) -> float:
    """The time a run measured a site at over the budget (ms; 0: not over): the GE's p99 where that is over, its GE
    misses' median time where they are more than the tolerance, the longer of the two."""
    _, ge_p99, misses, median = seen
    t = ge_p99 if ge_p99 > budget_ms else 0.0
    return max(t, median or 0.0) if misses > misses_max else t


@dataclass(frozen=True)
class Measured:
    """The hardware runs whose times rule over the model (ruling LR-198: every run measured), and per class of frame
    (`frame_class`) the model's error against them, (model - PSP) / PSP at its 5th and 95th percentiles over both runs'
    frames (ruling LR-200: the bands a modelled price's verdict is certain within)."""

    runs: tuple[Run, ...]
    bands: Mapping[str, tuple[float, float]] = field(default_factory=dict)


CLASSES = ("transition", "blur", "xfade", "masked", "plain")  # `frame_class`, in its order
# a run at a site: its bound's p99, the GE's own p99, its GE misses over the budget and their median time (ms)
Seen = tuple[float, float, int, float | None]


def frame_class(st: Stack) -> str:
    """A frame's class for the model's error bands: a transition's frame (its composite or the commit's copy), a blur,
    a cross-fade, a moving masked sprite, else plain (the first that holds)."""
    names = [p for p, _ in st.passes]
    if any(p in ("composite", "copy") for p in names):
        return "transition"
    if any(p.startswith("blur") for p in names):
        return "blur"
    return "xfade" if st.fades else "masked" if st.masked else "plain"


def band(m: Measured | None, cls: str, ge: float, budget: float) -> tuple[str, float, float]:
    """A modelled price's verdict (ruling LR-200): `over` when even discounted by its class's 95th-percentile
    over-pricing it exceeds the budget, `within` when even raised by its 5th-percentile under-pricing it stays within,
    else `measure`; with the true time's range so bounded (no bands: the price itself, the model taken as it is)."""
    e05, e95 = m.bands.get(cls, (0.0, 0.0)) if m is not None else (0.0, 0.0)
    lo, hi = ge / (1 + e95), ge / (1 + e05)
    return ("over" if lo > budget else "within" if hi <= budget else "measure"), lo, hi


def _lights_ge(c: Costs, st: Stack) -> float:
    """The GE's work for a frame's lights and streaks: the lights and the streaks a frame draws (the share of the live
    ones, analysis note A-18) each at its rate, the glow's band passes when any light is drawn (ms)."""
    glow = c.glow_ms if st.lights else 0.0
    return (st.lights * c.lights_drawn * c.particle_ns[0] + st.streaks * c.streaks_drawn * c.streak_ns[0]) / 1e6 + glow


def _effects_cpu(c: Costs, st: Stack) -> float:
    """The CPU's work for a frame's lights and streaks: every live one updated, the drawn lights' draw built (ms)."""
    lights = st.lights * (c.particle_ns[1] + c.lights_drawn * c.particle_ns[2])
    return (lights + st.streaks * c.streak_ns[1]) / 1e6


class Pricing:
    """The prices of frames under the pairs' methods (`methods`, by (unit, old, new); those moved to class X apart) and
    the `BLUR` ops given a factor; `culled` a frame's pixels after culling (None: at their bounds)."""

    def __init__(
        self,
        costs: Costs,
        methods: Mapping[tuple[str, str, str], int],
        culled: Callable[[Stack, Site], list[Drawn]] | None = None,
        shares: Mapping[tuple[str, str, str], float] | None = None,
    ) -> None:
        self.costs = costs
        self.methods = methods
        self.culled = culled
        self.shares = shares or {}  # per pair its approximation's error area over its frame (`Costs.x_share_max`)
        self.kept: set[tuple[str, str, str]] = set()  # pairs a remedy would move that the threshold keeps in class C
        self.moved: dict[tuple[str, str, str], str] = {}
        self.moved_at: dict[tuple[str, str, str], Site] = {}
        self.factors: set[At] = set()
        self.factor_frames: dict[At, tuple[Site, float, float, int]] = {}
        self._drawn: dict[tuple[Stack, Site], list[Drawn]] = {}
        # per frame a run measured over the budget, the price its remedies must reach (`finish`; ruling LR-273)
        self.targets: dict[tuple[Site, Stack], float] = {}
        self.watched: set[tuple[Site, Stack]] = set()  # those frames: priced after culling whatever their bound

    def target(self, st: Stack, site: Site | None) -> float:
        """The price a frame must reach: the budget, or at a site a run measured over it the measured overshoot's."""
        return self.targets.get((site, st), self.costs.budget_ms) if site is not None else self.costs.budget_ms

    def method(self, f: Fade) -> int:
        k = (f.unit, f.old, f.new)
        return X if k in self.moved else self.methods.get(k, X)

    def drawn(self, st: Stack, site: Site | None = None) -> list[Drawn]:
        """The frame's pixels at a site: after culling where its bound is over the budget or a run measured the site
        over it (culling only lowers a price, and a remedy too: within the budget at its bound, it is within it
        culled; the runtime always culls, so the price a measured time scales is the culled one), else (or with no
        site) its bound."""
        got = self._drawn.get((st, site)) if site is not None else None
        if got is None:
            got = [bound(st)]
            over = self._ge(st, got[0]) > self.costs.budget_ms or (site, st) in self.watched
            if site is not None and self.culled is not None and over:
                got = self._drawn[(st, site)] = self.culled(st, site)
        return got

    def price(self, st: Stack, site: Site | None = None) -> Priced:
        ge, d = max(((self._ge(st, d), d) for d in self.drawn(st, site)), key=lambda x: (x[0], repr(x[1])))
        return Priced(ge, _effects_cpu(self.costs, st), d)

    def _ge(self, st: Stack, d: Drawn) -> float:
        """A frame's GE work at its pixels `d` (ms)."""
        c = self.costs
        px_ns, minify_ns = c.px_ns, c.minify_ns
        px = sum(n * x.draws for n, x in zip(d.layers, st.layers, strict=True))
        texels = sum(n * x.draws * x.minified for n, x in zip(d.layers, st.layers, strict=True))
        box = 0
        for i, (n, f) in enumerate(zip(d.fades, st.fades, strict=True)):
            new, old = (d.fades_new[i], d.fades_old[i]) if d.fades_new and d.fades_old else (n, n)
            if i in d.ended:  # its fade has ended on the clock: the new picture alone
                px += new
                texels += new * f.k_new
                continue
            px += new + old  # every class draws each picture once over its own pixels (module text)
            texels += new * f.k_new + old * f.k_old
            box += f.box if self.method(f) == C else 0
        ge = (px * px_ns + texels * minify_ns + box * (c.box_ns + px_ns) + sum(d.masked) * c.masked_ns) / 1e6
        factor = st.blur_at is not None and st.blur_at in self.factors
        ge += sum(st.blur_factor_ms if factor and p.startswith("blur") else ms for p, ms in st.passes)
        # the medians' frame: its fixed time, and the load's term to its p99 unless its blur's p99 carries it
        load = 0.0 if any(p.startswith("blur") for p, _ in st.passes) else c.load_ms
        return ge + _lights_ge(c, st) + c.frame_ms + load

    def blur(self, st: Stack) -> float:
        """The frame's blur as priced: its pass, or its price with its op's factor once given (ms; 0: none)."""
        own = sum(ms for p, ms in st.passes if p.startswith("blur"))
        return st.blur_factor_ms if own and st.blur_at is not None and st.blur_at in self.factors else own

    def cause(self, st: Stack, site: Site | None = None) -> str:
        """What tips a frame that fails over the budget: the moving masked sprites' coverage composites, the lights and
        the rain at their estimated rates (without either it fits), or its pictures and passes."""
        c = self.costs
        ge, target = self.price(st, site).ge, self.target(st, site)
        masked = max(sum(d.masked) for d in self.drawn(st, site)) * c.masked_ns / 1e6
        if masked and ge - masked <= target:
            return "masked composite"
        effects = _lights_ge(c, st)
        if effects and ge - effects <= target:
            return "lights and rain"
        blur = self.blur(st)
        if blur and ge - blur <= target:
            return "blur"
        return "layers"

    def _fits(self, st: Stack, site: Site | None) -> bool:
        return self.price(st, site).ge <= self.target(st, site)

    def _factor(self, st: Stack, site: Site | None) -> bool:
        """Gives the frame's `BLUR` op the factor when that brings the frame under the budget."""
        if st.blur_at is None or st.blur_at in self.factors or st.blur_factor_ms >= self.blur(st):
            return False
        before = self.price(st, site).ge
        self.factors.add(st.blur_at)
        if self._fits(st, site):
            after = self.price(st, site).ge
            self.factor_frames[st.blur_at] = (site if site is not None else ("", -1), before, after, st.blur_w)
            return True
        self.factors.discard(st.blur_at)
        return False

    def remedy(self, st: Stack, site: Site | None = None) -> str | None:
        """Render.md section 6's remedies on one frame (see the module text): None when it fits, else what is over with
        no remedy left."""
        c = self.costs
        if self._fits(st, site) or self._factor(st, site):
            return None
        moves = []
        for f in sorted((f for f in st.fades if self.method(f) == C), key=lambda f: (-f.box, f.old)):
            k = (f.unit, f.old, f.new)
            share = self.shares.get(k)  # unknown: movable only with no threshold
            if (share if share is not None else 0.0 if c.x_share_max >= 1.0 else 2.0) <= c.x_share_max:
                moves.append(f)
            else:  # the owner's threshold: this pair keeps its exact mix (ruling LR-207)
                self.kept.add(k)
        while moves and not self._fits(st, site):
            f = moves.pop(0)
            self.moved[(f.unit, f.old, f.new)] = "a frame over the GE budget"
            self.moved_at.setdefault((f.unit, f.old, f.new), site if site is not None else ("", -1))
        if self._fits(st, site) or self._factor(st, site):
            return None
        blur = self.blur(st)
        given = " with its factor" if st.blur_at is not None and st.blur_at in self.factors else ""
        of = f", its blur at width {st.blur_w}{given} {blur:.3f} ms" if blur else ""
        target = self.target(st, site)
        to = f"{c.budget_ms} ms" if target == c.budget_ms else f"{target:.3f} ms (the measured overshoot's target)"
        return f"its GE work is {self.price(st, site).ge:.3f} ms{of}, over {to} with no remedy left (INV-TIME-3)"


def finish(
    cost: Cost,
    pixels: Callable[[Stack, Site], list[Drawn]] | None = None,
    measured: Measured | None = None,
    shares: Mapping[tuple[str, str, str], float] | None = None,
) -> Result:
    """The remedies over every frame met, then each site's costliest frame under the final methods (see the module
    text); `pixels` a frame's pixels after culling (the session clock's, `ir.clocked`; None: the replay's), `measured`
    a hardware run's times by site."""
    methods = {(u, o, n): p.method for u, t in cost.pairs.items() for (o, n), p in t.items()}
    pricing = Pricing(cost.costs, methods, pixels or cost.culled, shares)
    stacks = {st for sts in cost.at.values() for st in sts}
    reprs = {st: repr(st) for st in stacks}
    frames = sorted(
        ((site, st) for site, sts in cost.at.items() for st in sts),
        key=lambda f: (-pricing.price(f[1], f[0]).ge, f[0], reprs[f[1]]),
    )
    budget, tolerance = cost.costs.budget_ms, cost.costs.misses_max
    times = {f: _times(measured, pricing, f) for f in frames}
    beyond = {f: max((over_time(x, budget, tolerance) for x in t), default=0.0) for f, t in times.items()}
    within = {f for f, t in times.items() if t and not beyond[f] and all(x[0] <= budget for x in t)}
    # a site measured over: one target for its frames, the price of its costliest frame the runs measured over scaled
    # by the budget over the measured time (ruling LR-273; see the module text)
    pricing.watched = {f for f, t in beyond.items() if t}
    before = {f: pricing.price(f[1], f[0]).ge for f in pricing.watched}
    worst_over: dict[Site, tuple[float, float]] = {}
    for f in sorted(pricing.watched, key=lambda f: (f[0], reprs[f[1]])):
        p, t = worst_over.get(f[0], (0.0, 0.0))
        worst_over[f[0]] = (max(p, before[f]), max(t, beyond[f]))
    pricing.targets = {f: worst_over[f[0]][0] * budget / worst_over[f[0]][1] for f in pricing.watched}
    verdicts = {f: band(measured, frame_class(f[1]), pricing.price(f[1], f[0]).ge, budget) for f in frames}
    priced_over = {f for f in frames if pricing.price(f[1], f[0]).ge > budget}
    # per site the most a run measured any of its ruled frames at (each frame: the runs that drew it as priced), so the
    # site's one reason is the same whatever order its set of frames comes in (INV-CONV-1, ruling LR-368)
    ruled: dict[Site, float] = {}
    for site, st in sorted(within & priced_over, key=lambda f: (f[0], reprs[f[1]])):
        ruled[site] = max(ruled.get(site, 0.0), *(x[0] for x in times[(site, st)]))
    # a remedy only where the verdict is certain: a run measured the frame over the budget, or no run decided it and the
    # model is over it whatever its class's error (ruling LR-200)
    certain = {f for f in frames if beyond[f] or (f not in within and verdicts[f][0] == "over")}
    failing = {f: why for f in frames if f in certain and (why := pricing.remedy(f[1], f[0])) is not None}
    # a pair a later frame moved, or a factor it gave, can bring an earlier failed frame under the budget
    failing = {f: why for f in failing if (why := pricing.remedy(f[1], f[0])) is not None}
    worst: dict[Site, tuple[Priced, Stack]] = {}
    failed: list[tuple[Site, str]] = []
    causes: dict[Site, str] = {}
    accepted: dict[Site, tuple[str, str]] = {}
    over_sites: dict[Site, tuple[str, float, float, float]] = {}
    pending: dict[Site, tuple[str, str]] = {}
    for site, sts in sorted(cost.at.items()):
        best = max(sts, key=lambda st: (pricing.price(st, site).ge, reprs[st]))
        worst[site] = (pricing.price(best, site), best)
        bad = [(st, why) for st in sorted(sts, key=reprs.__getitem__) if (why := failing.get((site, st))) is not None]
        if bad:
            st, why = bad[0]
            cause = pricing.cause(st, site)
            if any((f.unit, f.old, f.new) in pricing.kept and pricing.method(f) == C for f in st.fades):
                cause = "kept original"
            if beyond[(site, st)]:  # the owner's decision 2.1 (ruling LR-273); the lights' his open one (LR-297)
                why = f"{why}; at the measured time {beyond[(site, st)]:.3f} ms ({cause})"
                cause = OWNER_PENDING if cause == "lights and rain" else MEASURED_OVER
            causes[site] = cause
            if cause == OWNER_PENDING:
                pending[site] = (cause, why)
            elif cause in cost.costs.accept:  # the owner's acceptance (ruling LR-207): listed, not failed
                accepted[site] = (cause, why)
            else:
                failed.append((site, why))
        if site in worst_over:  # a site a run measured over the budget: its outcome, its times and its target
            outcome = "remedied" if not bad else "failed"
            outcome = "accepted" if site in accepted else "owner pending" if site in pending else outcome
            p, t = worst_over[site]
            over_sites[site] = (outcome, round(t, 3), round(p, 3), round(p * budget / t, 3))
    over: list[tuple[Site, str]] = []
    for site, n in sorted(cost.bounds["lights"].items()):
        if n > cost.costs.particles_max:
            over.append((site, f"{n} live lights, above the runtime's {cost.costs.particles_max}"))
    for site, n in sorted(cost.bounds["streaks"].items()):
        if n > cost.costs.streaks_max:
            over.append((site, f"{n} live rain streaks, above the runtime's {cost.costs.streaks_max}"))
    moved: dict[str, set[tuple[str, str, str]]] = {}
    for k, why in pricing.moved.items():
        moved.setdefault(why, set()).add(k)
    culled = sum(1 for st, site in pricing._drawn if (site, st) in cost.geos)
    return Result(
        worst, moved, failed, over, len(stacks), len(cost.unsized), cost.bounds, causes, pricing.factors, culled,
        frozenset(failing), pricing.moved_at,
        {at: f for at, f in pricing.factor_frames.items() if at in pricing.factors},
        ruled,
        _site_bands(worst, verdicts, beyond, within),
        accepted,
        frozenset(pricing.kept - set(pricing.moved)),
        over_sites,
        pending,
    )  # fmt: skip


def unlisted(res: Result) -> list[Site]:
    """The sites a run measured over the budget that end with no outcome (ruling LR-273: none may; the cost pass fails
    naming them)."""
    return sorted(site for site, v in res.bands.items() if v[0] == "measured over" and site not in res.over_sites)


def _site_bands(
    worst: Mapping[Site, tuple[Priced, Stack]],
    verdicts: Mapping[tuple[Site, Stack], tuple[str, float, float]],
    over: Mapping[tuple[Site, Stack], float],
    within: set[tuple[Site, Stack]],
) -> dict[Site, tuple[str, str, float, float, float]]:
    """Per site its verdict on its costliest frame (ruling LR-200): measured over or within the budget where the runs
    that drew it as priced decided it (see the module text), else the model's band; with the frame's class, price and
    the true time's bounded range (ms)."""
    out: dict[Site, tuple[str, str, float, float, float]] = {}
    for site, (priced, st) in worst.items():
        verdict, lo, hi = verdicts[(site, st)]
        if over[(site, st)] or (site, st) in within:
            verdict = "measured over" if over[(site, st)] else "measured within"
        out[site] = (verdict, frame_class(st), round(priced.ge, 4), round(lo, 4), round(hi, 4))
    return out


def _times(m: Measured | None, pricing: Pricing, frame: tuple[Site, Stack]) -> list[Seen]:
    """What the runs measured a frame's site at (`Seen`), of the runs that drew it as the model prices it (none drew one
    of its pairs in class X, class C being the model's, nor its blur with a factor; see the module text)."""
    site, st = frame
    if m is None:
        return []
    return [
        (p, r.ge_p99.get(site, 0.0), r.misses.get(site, 0), r.over_ms.get(site))
        for r in m.runs
        if (p := r.sites.get(site)) is not None and _as_drawn(r, pricing, st)
    ]


def _as_drawn(r: Run, pricing: Pricing, st: Stack) -> bool:
    """Whether a run drew a frame's stack as the model prices it unremedied (see `_measured`)."""
    if any(pricing.methods.get((f.unit, f.old, f.new)) == C and (f.unit, f.old, f.new) in r.moved for f in st.fades):
        return False
    return st.blur_at is None or st.blur_at not in r.factors
