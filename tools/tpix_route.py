# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work (the reference player runs as an external program only).
"""The route a reference run of T-PIX plays (tools/tpix_ref.py, docs/design/testing.md section 4) and its checks: the
cut a playthrough run names, what the run takes from that run (its START, lasting state, choice policy, files and
choices), what it writes when Main starts (AUTO's config word), the player's click at a click wait (WAIT_CLICK: auto
mode does not end it), whether a run's trace is the playthrough run's route, and a standard trace's scene against the
run. Names stay inside: what is printed names files by hash (`fnv1a64`, `hashed_policy`)."""

from __future__ import annotations

import json
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from utsusemi import common
from utsusemi.bgi import player, tracecheck

ROOT = Path(__file__).resolve().parents[1]
COVERAGE = ROOT / "spec" / "bgi-coverage.toml"
# the start-up (the maker logo's file) and the title, before chapter 1: not in the cut; by the hashes of the files'
# names (`fnv1a64`; ruling LR-77)
SKIPS_MAIN = ("fa7005f6fc495b78", "1f5962a2ce9803c8")
# the player's click at a click wait: a second after it starts (the screen is up, as AUTO_DELAY_MS for AUTO), at
# the canvas's middle (no button there while a click wait waits); a wait the operands do not give ends a point's
# site, so the click's time moves no point
CLICK_MS = 1000
CLICK_AT = (640, 480)


class UsageError(Exception):
    """A command line or input the tool cannot use (exit 2)."""


def fnv1a64(name: str) -> str:
    """A unit's file hash: FNV-1a 64 of the scenario file's lower-case name (utsusemi.common.fnv1a64)."""
    return f"{common.fnv1a64(name.lower().encode('ascii')):016x}"


def cut_files(entered: list[str]) -> list[str]:
    """The cut: the files (lower case) a playthrough run entered after the game's Main, in order."""
    names = [n.lower() for n in entered]
    hashes = [fnv1a64(n) for n in names]
    if SKIPS_MAIN[1] not in hashes:
        raise UsageError("the playthrough run never entered the game's Main")
    at = hashes.index(SKIPS_MAIN[1]) + 1
    return [n for n, h in zip(names[at:], hashes[at:], strict=True) if h not in SKIPS_MAIN]


Choice = tuple[str, str, int, int, int, tuple[int, ...]]  # file (lower case), offset, ordinal, visit, button, offered


def choice_keys(choices: Iterable[Mapping[str, Any]]) -> tuple[Choice, ...]:
    """A trace's answered choices (its "choice" lines, `utsusemi.bgi.player.choices`) as what a route is: the site,
    the how-many-th time it asked, the button taken and the buttons offered (the sequence numbers and the rule that
    chose differ between runs of one route)."""
    return tuple(
        (
            str(c["file"]).lower(),
            str(c["off"]),
            int(c["ordinal"]),
            int(c["visit"]),
            int(c.get("chosen", -1)),
            tuple(int(b) for b in c.get("buttons", ())),
        )
        for c in choices
    )


@dataclass(frozen=True)
class Route:
    """What the reference run takes from a playthrough run (its folder): the title's START click (its first input
    line), the lasting state it began with (state-in.txt, written when Main starts; None: the fresh game's), its
    choice policy, the files it entered (lower case, in order), of them the cut (`cut_files`), and the choices it
    answered. The names stay inside the tool: what it prints and writes beside the frames names files by hash."""

    start: str
    state_in: Path | None
    choose: str
    entered: tuple[str, ...]
    cut: tuple[str, ...]
    choices: tuple[Choice, ...]


def read_route(run: Path) -> Route:
    summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    first = (run / "input.txt").read_text(encoding="utf-8").splitlines()[:1]
    if not first or " click " not in first[0]:
        raise UsageError("the playthrough run's first input is not the title's START click")
    state = run / "state-in.txt"
    entered = tuple(str(e["file"]).lower() for e in summary["entered"])
    return Route(
        first[0],
        state if state.is_file() else None,
        str(summary["choose"]),
        entered,
        tuple(cut_files(list(entered))),
        choice_keys(summary["choices"]),
    )


def _first_difference(a: Sequence[Any], b: Sequence[Any]) -> int:
    return next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b)))


def _file_at(files: Sequence[str], i: int) -> str:
    return fnv1a64(files[i]) if i < len(files) else "none"


def _choice_at(choices: Sequence[Choice], i: int) -> str:
    return f"{fnv1a64(choices[i][0])}:{choices[i][1]} button {choices[i][4]}" if i < len(choices) else "none"


def route_problems(route: Route, events: Sequence[Mapping[str, Any]]) -> list[str]:
    """Why a run's trace is not the playthrough run's route (none: it is): it did not stop at the game's quit (a run
    the budget or a stall ended), it entered other files or in another order, or it answered other choices. Files by
    hash only."""
    out: list[str] = []
    stop = next((e for e in events if e.get("ev") == "stop"), None)
    if not stop or stop.get("reason") != "token":
        out.append(f"the run did not stop at the game's quit (stop: {stop.get('reason') if stop else 'none'})")
    entered = tuple(str(e["file"]).lower() for e in player.entered_files(cast(list[Any], events)))
    if entered != route.entered:
        i = _first_difference(entered, route.entered)
        out.append(
            f"the run entered {len(entered)} files, the playthrough run {len(route.entered)}; "
            f"at position {i + 1}: {_file_at(entered, i)}, there {_file_at(route.entered, i)}"
        )
    answered = choice_keys(player.choices(cast(list[Any], events)))
    if answered != route.choices:
        i = _first_difference(answered, route.choices)
        out.append(
            f"the run answered {len(answered)} choices, the playthrough run {len(route.choices)}; "
            f"at position {i + 1}: {_choice_at(answered, i)}, there {_choice_at(route.choices, i)}"
        )
    return out


def _finished(cmds: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [c for c in cmds if not c.get("unterminated") and "t1" in c and "f1" in c]


def compare_scene(standard: Sequence[Mapping[str, Any]], run: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """A standard trace's scene (its finished commands) against the run's commands of the same file, in order: how
    many have the same token and offset ("sites_equal", up to the first that does not), how many of those also the
    same start after the scene's first command and the same length in ms and in frames presented ("timing_equal"),
    the first difference, and the largest difference of start (ms) over the equal sites."""
    std, ours = _finished(standard), _finished(run)

    def rel(c: Mapping[str, Any], c0: Mapping[str, Any]) -> tuple[int, int, int]:
        return int(c["t0"]) - int(c0["t0"]), int(c["t1"]) - int(c["t0"]), int(c["f1"]) - int(c["f0"])

    sites = timing = drift = 0
    first: dict[str, Any] | None = None
    for i, (a, b) in enumerate(zip(std, ours, strict=False)):
        if (a["token"], a["off"]) != (b["token"], b["off"]):
            first = first or {"index": i, "what": "site", "standard": a["off"], "run": b["off"]}
            break
        sites += 1
        ra, rb = rel(a, std[0]), rel(b, ours[0])
        drift = max(drift, abs(ra[0] - rb[0]))
        if ra == rb:
            timing += 1
        elif first is None:
            first = {"index": i, "what": "start, ms, frames", "standard": list(ra), "run": list(rb)}
    if first is None and len(ours) < len(std):
        first = {"index": len(ours), "what": "the run has no more commands of the file"}
    return {
        "commands": len(std),
        "sites_equal": sites,
        "timing_equal": timing,
        "start_drift_ms_max": drift,
        "first_difference": first,
    }


def compare_standard(root: Path, entered: Iterable[str], events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Every standard auto trace under `root` (DATA_OUT/jp, `tracecheck.trace_files`) of a file the run entered,
    compared with the run (`compare_scene`), by "<its folder under root>/<the file's hash>"."""
    names = set(entered)
    out: dict[str, Any] = {}
    for p in tracecheck.trace_files(root, "auto"):
        summary = p.parent / "summary.json"
        if not summary.is_file():
            continue
        scene = str(json.loads(summary.read_text(encoding="utf-8"))["scene"]).lower()
        if scene in names:
            standard = player.scene_commands(player.read_trace(p), scene)
            ours = player.scene_commands(cast(list[Any], events), scene)
            out[f"{p.relative_to(root).parts[0]}/{fnv1a64(scene)}"] = compare_scene(standard, ours)
    return dict(sorted(out.items()))


def auto_state(route: Route) -> dict[int, bytes]:
    """The state the run writes when Main starts: the lasting state the playthrough run began with and AUTO's config
    word (auto mode from Main on, as `utsusemi trace` writes it with a scene's state; a click on AUTO lands on a
    window that is not up when the cut's first message does not wait)."""
    regions = player.parse_state(route.state_in.read_text(encoding="utf-8")) if route.state_in else {}
    return regions | {player.AUTO_FLAG[0]: player.AUTO_FLAG[1]}


def hashed_policy(policy: str) -> str:
    """A choice policy as it may be printed: each site rule's file by hash ("FILE@0xOFF=V,..." -> "HASH@0xOFF=...")."""
    rules = [r.split("@", 1) if "@" in r else [r] for r in policy.split(";")]
    return ";".join(f"{fnv1a64(r[0])}@{r[1]}" if len(r) == 2 else r[0] for r in rules)


def click_tokens(path: Path = COVERAGE) -> frozenset[str]:
    """The tokens of the commands that lower to WAIT_CLICK (spec/bgi-coverage.toml), as the trace writes them."""
    commands = tomllib.loads(path.read_text(encoding="utf-8"))["command"]
    return frozenset(c["token"] for c in commands if "WAIT_CLICK" in (c.get("ops") or ()))


def click_wait(events: Sequence[Mapping[str, Any]], tokens: frozenset[str]) -> int | None:
    """The start (ms) of the click wait a run stalled on (its stop "stall" at a command of `tokens`), else None."""
    stop = next((e for e in events if e.get("ev") == "stop"), None)
    if not stop or stop.get("reason") != "stall":
        return None
    cmd = next((e for e in events if e.get("ev") == "cmd" and e.get("seq") == stop.get("seq")), None)
    return int(cmd["t0"]) if cmd and cmd.get("token") in tokens else None


def click_line(t0: int) -> str:
    """The host's input line of the player's click at a click wait that started at `t0`."""
    return f"{t0 + CLICK_MS} click {CLICK_AT[0]} {CLICK_AT[1]}"
