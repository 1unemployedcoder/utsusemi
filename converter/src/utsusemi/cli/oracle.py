# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Commands around the reference player and the command table: `play`, `trace`, `playthrough`, `retrace`,
`evidence`, `coverage`, `commands`. Outputs go outside the repository (common.outside_repo)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject, JsonValue, jsonout
from .report import Report, add_json, path_text, traces

if TYPE_CHECKING:
    from .report import Sub

DATA_JP = Path.home() / "Projects/life/psp3000-data/out/jp"
# the census folder's tables the command table is built from, in build_commands' order
TABLES = ("census.json", "coverage.json", "evidence.json", "judgements.json")


def cmd_play(a: argparse.Namespace) -> Report:
    from ..bgi.player import play

    game = common.existing(a.game, "game copy", folder=True)
    # with --json the player's own output goes to stderr: stdout carries only the exit document
    code = play(game, common.outside_repo(a.data), a.extra or [], output=sys.stderr if a.json else "inherit")
    return Report(code == 0, {"player_exit": code}, (f"play: the player exited with {code}",))


def _count(v: JsonValue) -> int:
    """The length of a JSON array of a summary."""
    return len(jsonout.items(v))


def _stop(s: JsonObject) -> JsonValue:
    """Why a run stopped (its stop event's reason), or None."""
    return jsonout.obj(s["stop"])["reason"] if s["stop"] else None


def _trace_lines(s: JsonObject, out: Path, scene: str) -> list[str]:
    c = jsonout.obj(s["coverage"])
    lines = [
        f"trace: {s['scene']} ({s['entry']}, {s['pace']}): {c['commands_executed']} commands, "
        f"{c['distinct_offsets']} offsets, "
        f"{c['sites_executed']}/{c['static_command_sites']} static sites executed, "
        f"{_count(c['offsets_with_another_token'])} token mismatches, {_count(c['argc_unlike_simulation'])} argc "
        f"mismatches, {_count(s['choices'])} choices; stop {_stop(s) or 'none'} -> {out / scene}"
    ]
    for i, r in enumerate(jsonout.objs(s["repeats"]), 2):
        lines.append(
            f"trace: run {i} {'equals' if r['equal'] else 'DIFFERS from'} run 1 but for the clock"
            + ("" if r["equal"] else f" (first at line {r['first_difference_line']})")
        )
    fc = s.get("fold_check")
    if fc:
        f = jsonout.obj(fc)
        other = jsonout.obj(f["other_thread_lines"])
        lines.append(
            f"trace: folding {'equals' if f['equal'] else 'DIFFERS from'} utsusemi.bgi.fold's "
            f"on {f['commands']} commands, other threads' lines {other['unfolded']} -> {other['folded']}"
            + ("" if f["equal"] else f": {f['differences']}")
        )
    return lines


def cmd_trace(a: argparse.Namespace) -> Report:
    from ..bgi.player import TraceOptions, trace_scene

    game = common.existing(a.game, "game copy", folder=True)
    out = common.outside_repo(a.out)
    opts = TraceOptions(
        frames=a.frames,
        from_start=a.from_start,
        max_ms=a.max_ms,
        repeat=a.repeat,
        background=a.bg,
        skip=a.skip,
        choose=None if a.no_choose else a.choose,
        state_from=common.existing(a.state_from, "--state-from folder", folder=True) if a.state_from else None,
        fold_check=a.fold_check,
        title_button=a.title_button,
        state_in=common.existing(a.state_in, "--state-in file") if a.state_in else None,
        state_at=a.state_at,
        inventory=common.existing(a.inventory, "the copy's inventory (entries.csv)") if a.max_ms is None else None,
        text_speed=a.text_speed,
    )
    s = trace_scene(game, a.scene, out, opts)
    c = jsonout.obj(s["coverage"])
    fc = jsonout.obj(s["fold_check"]) if s.get("fold_check") is not None else None
    repeats = jsonout.objs(s["repeats"])
    bad = (
        not s["finished"]
        or c["offsets_with_another_token"]
        or c["argc_unlike_simulation"]
        or any(not r["equal"] for r in repeats)
        or (fc is not None and not fc["equal"])
    )
    result = {
        "scene": s["scene"],
        "finished": s["finished"],
        "stop": _stop(s),
        "commands_executed": c["commands_executed"],
        "sites_executed": c["sites_executed"],
        "static_command_sites": c["static_command_sites"],
        "token_mismatches": _count(c["offsets_with_another_token"]),
        "argc_mismatches": _count(c["argc_unlike_simulation"]),
        "choices": _count(s["choices"]),
        "repeats_equal": all(r["equal"] for r in repeats),
        "fold_equal": None if fc is None else fc["equal"],
        "out": path_text(out / a.scene),
    }
    return Report(not bad, result, tuple(_trace_lines(s, out, a.scene)))


def cmd_playthrough(a: argparse.Namespace) -> Report:
    from ..bgi.player import playthrough

    game = common.existing(a.game, "game copy", folder=True)
    out = common.outside_repo(a.out)
    rs = playthrough(
        game,
        out,
        [(n, p) for n, p in a.run],
        state_in=common.existing(a.state_in, "--state-in file") if a.state_in else None,
        max_ms=a.max_ms,
        background=a.bg,
    )
    bad = False
    lines, runs = [], []
    for r in rs:
        cov = [jsonout.obj(c) for c in jsonout.obj(r["coverage"]).values()]
        sites = sum(jsonout.integer(c["sites_executed"]) for c in cov)
        total = sum(jsonout.integer(c["static_command_sites"]) for c in cov)
        problems = sum(jsonout.integer(c["problems"]) for c in cov)
        lines.append(
            f"playthrough: {r['run']}: {r['commands_total']} commands, {_count(r['entered'])} scenario files entered, "
            f"{sites}/{total} of their sites executed, {problems} token/argc mismatches, {_count(r['choices'])} "
            f"choices; stop {_stop(r) or 'none'}; global flags {_count(r['global_flags_in'])} -> "
            f"{_count(r['global_flags_out'])} -> {out / jsonout.text(r['run'])}"
        )
        runs.append(
            {
                "run": r["run"],
                "finished": r["finished"],
                "commands": r["commands_total"],
                "files_entered": _count(r["entered"]),
                "sites_executed": sites,
                "static_command_sites": total,
                "problems": problems,
                "choices": _count(r["choices"]),
                "stop": _stop(r),
            }
        )
        bad |= not r["finished"] or problems > 0
    return Report(not bad, {"runs": runs, "out": path_text(out)}, tuple(lines))


def cmd_retrace(a: argparse.Namespace) -> Report:
    from ..bgi import sides

    game = common.existing(a.game, "game copy", folder=True)
    trace = common.outside_repo(common.existing(a.trace, "the trace's folder", folder=True))
    for name in ("trace.jsonl", "summary.json", "input.txt"):
        common.existing(trace / name, f"the trace's {name}")
    work = common.outside_repo(Path(a.work) if a.work else DATA_JP / "retrace" / trace.name)
    facts = sides.retrace(game, trace, work)
    ret = facts["returns"]
    line = f"retrace: {facts['commands']} commands as the trace's; {facts['background_lines']} background lines"
    line += f", {jsonout.obj(ret)['returns']} returns" if ret is not None else ", no sprite command took time"
    # a trace folder is named after its scene: printed by its kind and hash (ruling W3-R43 m3)
    where = sides.label(trace)
    return Report(True, {**facts, "trace": where, "work": sides.label(work)}, (f"{line} -> {where}",))


def cmd_evidence(a: argparse.Namespace) -> Report:
    from ..bgi.evidence import run_evidence

    census = common.existing(a.census, "census.json")
    out = common.outside_repo(a.out)
    ts = traces(a.trace, a.traces)
    rows = run_evidence(ts, census, out, top=a.top, root=Path(a.root).expanduser().resolve())
    seen = sum(1 for r in rows if r["executions"])
    result = {"commands": len(rows), "executed": seen, "traces": len(ts), "out": path_text(out)}
    lines = (f"evidence: {seen} of {len(rows)} commands executed in {len(ts)} traces -> {out / 'evidence.md'}",)
    return Report(True, result, lines)


def cmd_coverage(a: argparse.Namespace) -> Report:
    from ..bgi import commands

    game = common.existing(a.game, "game copy", folder=True)
    census_path = common.existing(a.census, "census.json")
    notes_path = common.existing(a.notes, "--notes file") if a.notes else None
    out = common.outside_repo(a.out)
    out.mkdir(parents=True, exist_ok=True)
    census = json.loads(census_path.read_text(encoding="utf-8"))
    notes = json.loads(notes_path.read_text(encoding="utf-8")) if notes_path else None
    ts = traces(a.trace, a.traces)
    cov = commands.build_coverage(census, game, ts, notes, root=Path(a.root).expanduser().resolve())
    (out / "coverage.json").write_text(json.dumps(cov, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "coverage.md").write_text(commands.render_coverage(cov), encoding="utf-8")
    t = jsonout.obj(cov["totals"])
    lines = [
        f"coverage: {t['game_commands_observed']}/{t['game_commands']} game commands and "
        f"{t['library_commands_observed']}/{t['library_commands']} library entries observed, "
        f"{t['sites_executed']}/{t['sites']} sites, {t['scenario_files_entered']}/{t['scenario_files']} scenario files "
        f"entered, in {len(ts)} traces -> {out / 'coverage.md'}"
    ]
    errors = [r for r in jsonout.objs(cov["commands"]) if r.get("error")]
    lines += [f"  ERROR {r['token']} {r['name']}: {r['error']}" for r in errors]
    keys = ("game_commands", "game_commands_observed", "sites", "sites_executed", "scenario_files")
    result = {
        "totals": {k: t[k] for k in keys} | {"scenario_files_entered": t["scenario_files_entered"]},
        "traces": len(ts),
        "errors": [{"token": r["token"], "name": r["name"], "error": r["error"]} for r in errors],
        "out": path_text(out),
    }
    return Report(not errors, result, tuple(lines))


def cmd_commands(a: argparse.Namespace) -> Report:
    from ..bgi import commands

    d = common.existing(a.census_dir, "census folder", folder=True)
    if a.check:
        bad = commands.check(d)
        lines = [f"commands: FAIL {b}" for b in bad]
        lines.append(f"commands: {'current' if not bad else f'{len(bad)} problems'} ({d})")
        return Report(not bad, {"check": True, "problems": bad, "census_dir": path_text(d)}, tuple(lines))
    common.outside_repo(d)
    if not a.render_only:
        commands.write_judgements(d)  # the profile's judgements, rendered beside the tables they feed
        for n in TABLES:
            common.existing(d / n, n)
        cmds = commands.build_commands(*(json.loads((d / n).read_text(encoding="utf-8")) for n in TABLES))
        (d / "commands.json").write_text(json.dumps(cmds, ensure_ascii=False, indent=1), encoding="utf-8")
    for js, md, render in (
        ("coverage.json", "coverage.md", commands.render_coverage),
        ("commands.json", "commands.md", commands.render_commands),
    ):
        src = common.existing(d / js, js)
        (d / md).write_text(render(json.loads(src.read_text(encoding="utf-8"))), encoding="utf-8")
    t = json.loads((d / "commands.json").read_text(encoding="utf-8"))["totals"]
    result = {"check": False, "commands": t["commands"], "judged": t["judged"], "observed": t["observed"]}
    result["census_dir"] = path_text(d)
    line = f"commands: {t['commands']} commands, {t['judged']} judged, {t['observed']} observed -> {d / 'commands.md'}"
    return Report(t["judged"] == t["commands"], result, (line,))


def add_play(sub: Sub) -> None:
    s = sub.add_parser("play", help="the reference player in a window (--overlay: nothing written into the copy)")
    s.add_argument("--game", required=True, help="the copy's folder")
    s.add_argument(
        "--data",
        default=str(DATA_JP / "player"),
        help="the engine's data folder (saves, settings); outside the repository",
    )
    add_json(s)
    s.add_argument("extra", nargs="*", help="more engine options (after --)")
    s.set_defaults(fn=cmd_play)


def add_trace(sub: Sub) -> None:
    from ..bgi.profiles.subahibi.judgements import LOGO_FILE

    s = sub.add_parser("trace", help="drive the headless reference player through a scene and write its command trace")
    s.add_argument("--game", required=True, help="the copy's folder")
    s.add_argument("--scene", required=True, help="the scenario file, e.g. as the census names it")
    s.add_argument("--out", default=str(DATA_JP / "trace"), help="output folder; the scene's run goes to <out>/<scene>")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--until-end", action="store_true", help="stop when the scene is left (the default)")
    g.add_argument("--frames", type=int, help="stop N presented frames after the scene's first command")
    s.add_argument("--from-start", action="store_true", help="enter through the game's own Main instead of a stub")
    s.add_argument(
        "--max-ms",
        type=int,
        help="the run's budget on the host's clock (default: until the scene ends, within a bound derived from the "
        "scene's strings and the voice lengths of --inventory)",
    )
    s.add_argument(
        "--inventory",
        default=str(DATA_JP / "inventory" / "entries.csv"),
        help="the copy's entries.csv (utsusemi inventory): the voice lengths of the default budget",
    )
    s.add_argument(
        "--repeat", type=int, default=1, help="make the run N times; the traces must agree but for the clock"
    )
    s.add_argument("--bg", action="store_true", help="also write the other threads' primitives as lines (larger trace)")
    s.add_argument(
        "--skip", action="store_true", help="hold the skip key from START instead of auto mode (fast; waits skipped)"
    )
    g = s.add_mutually_exclusive_group()
    g.add_argument(
        "--choose",
        default="new",
        metavar="POLICY",
        help="answer choices: first|last|new|rnew|N; list:V,...; FILE@0xOFF=V,... (rules split by ';'; default new)",
    )
    g.add_argument("--no-choose", action="store_true", help="leave choices unanswered (the run stalls at one)")
    g = s.add_mutually_exclusive_group()
    g.add_argument(
        "--state-from", metavar="DIR", help="enter the scene with the state it had in a playthrough (its states/)"
    )
    g.add_argument(
        "--state-in",
        metavar="FILE",
        help="start with the lasting state of a playthrough run (its state.txt), written when --state-at starts",
    )
    s.add_argument(
        "--state-at",
        default=LOGO_FILE,
        metavar="SCENE",
        help="the scenario file at whose start --state-in is written, by its name or the hash of its name "
        "(default: the maker logo's file, before the title menu)",
    )
    s.add_argument(
        "--title-button",
        type=int,
        default=0,
        metavar="N",
        help="click title button N instead of START (5 gallery, 6 replay, 10 extra in this copy's title)",
    )
    s.add_argument(
        "--fold-check",
        action="store_true",
        help="also trace unfolded and compare the engine's folding with utsusemi.bgi.fold's",
    )
    s.add_argument(
        "--text-speed",
        type=int,
        choices=range(56),
        metavar="N",
        help="the player's text speed config word (0-55), written with the scene's state in auto mode; the game "
        "applies it at its next speed command that ends an override",
    )
    add_json(s)
    s.set_defaults(fn=cmd_trace)


def add_playthrough(sub: Sub) -> None:
    s = sub.add_parser(
        "playthrough", help="play through the real Main in runs (skip mode, choices by policy, state carried)"
    )
    s.add_argument("--game", required=True, help="the copy's folder")
    s.add_argument("--out", default=str(DATA_JP / "playthrough"), help="output folder; each run goes to <out>/<NAME>")
    s.add_argument(
        "--run",
        nargs=2,
        action="append",
        required=True,
        metavar=("NAME", "POLICY"),
        help="a run: its folder name and choice policy (repeatable; in order)",
    )
    s.add_argument("--state-in", metavar="FILE", help="the first run's lasting state: an earlier run's state.txt")
    s.add_argument("--max-ms", type=int, default=4 * 3600000, help="each run's budget on the host's clock")
    s.add_argument("--bg", action="store_true", help="also write the other threads' primitives as lines")
    add_json(s)
    s.set_defaults(fn=cmd_playthrough)


def add_retrace(sub: Sub) -> None:
    s = sub.add_parser(
        "retrace",
        help="re-run a standard trace with its inputs and write the side files T-TRACE reads beside it "
        "(background.jsonl, returns.jsonl)",
    )
    s.add_argument("--game", required=True, help="the copy's folder (the JP copy the trace ran)")
    s.add_argument("--trace", required=True, help="the standard trace's folder (trace.jsonl, summary.json, input.txt)")
    s.add_argument("--work", help="the re-run's folder, made afresh (default: <out/jp>/retrace/<the trace's folder>)")
    add_json(s)
    s.set_defaults(fn=cmd_retrace)


def add_evidence(sub: Sub) -> None:
    s = sub.add_parser(
        "evidence", help="what the traced commands made the engine do, and their handlers (for meanings)"
    )
    s.add_argument("--trace", action="append", help="a trace.jsonl (repeatable)")
    s.add_argument("--traces", action="append", metavar="DIR", help="every trace.jsonl under DIR (repeatable)")
    s.add_argument("--census", required=True, help="census.json of the same copy (its programs/ beside it)")
    s.add_argument("--out", required=True, help="output folder (outside the repository)")
    s.add_argument("--root", default=str(DATA_JP), help="traces are cited relative to this folder")
    s.add_argument("--top", type=int, default=None, help="only the N most called commands (default: all)")
    add_json(s)
    s.set_defaults(fn=cmd_evidence)


def add_coverage(sub: Sub) -> None:
    s = sub.add_parser("coverage", help="the traces' executions against every command site of the game")
    s.add_argument("--game", required=True, help="the copy's folder")
    s.add_argument("--census", required=True, help="census.json of the same copy")
    s.add_argument("--trace", action="append", help="a trace.jsonl (repeatable)")
    s.add_argument("--traces", action="append", metavar="DIR", help="every trace.jsonl under DIR (repeatable)")
    s.add_argument(
        "--notes",
        help='a JSON with notes: why files are not entered ({"files": {name: why}}) and why '
        'commands are not observed ({"unobserved": {token: why}}); judgements.json has both',
    )
    s.add_argument("--root", default=str(DATA_JP), help="traces are cited relative to this folder")
    s.add_argument("--out", required=True, help="output folder: coverage.json, coverage.md")
    add_json(s)
    s.set_defaults(fn=cmd_coverage)


def add_commands(sub: Sub) -> None:
    s = sub.add_parser(
        "commands",
        help="the command table: census + coverage + evidence + the profile's judgements -> JSON and Markdown",
    )
    s.add_argument(
        "--census-dir",
        required=True,
        help="the census folder: census.json, coverage.json, evidence.json; judgements.json is written there "
        "from utsusemi/bgi/profiles/subahibi/judgements/",
    )
    g = s.add_mutually_exclusive_group()
    g.add_argument("--render-only", action="store_true", help="only render the Markdown files from their JSON")
    g.add_argument(
        "--check",
        action="store_true",
        help="check judgements.json and the Markdown files are current and every command judged",
    )
    add_json(s)
    s.set_defaults(fn=cmd_commands)
