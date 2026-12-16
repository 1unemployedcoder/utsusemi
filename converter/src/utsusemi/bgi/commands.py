# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work (OpenBGI runs as an external program only).
"""The scenario commands: coverage by the reference-player traces, and the command table.

`coverage` (utsusemi coverage): every command site of every scenario file (the census's stack
simulation) against the traces' executions - per command: executed or not, how many of its sites,
in which scenario files; for one never executed, each of its sites with the reason it was not
reached: its file never entered by any traced run (and why, when the notes say: a debug entry,
the gallery, ...), or entered but the site not executed (a branch the runs did not take).
Writes coverage.json and coverage.md (rendered from the JSON).

`commands` (utsusemi commands): one record per command of the census - the census's facts, the
coverage, the evidence (utsusemi evidence: executions by pace, argument ranges, results,
durations, primitive sequences with the trace lines they were seen at, the handler's program and
line) and the judgements made from them (written by hand in the game profile,
bgi/profiles/subahibi/judgements/: meaning, parameters, staging, interactions, category and
difficulty for the PSP, citations; nothing in it that the evidence states as a number; rendered
into the census folder as judgements.json). Writes judgements.json, commands.json and commands.md
(rendered from the JSON).

`check` (part of `make data-check`): judgements.json is the rendering of the profile's judgements,
every Markdown file is the rendering of its JSON, and every command of the census has a record and
a judgement.

Everything here reads and writes outside the repository (the copies' derived data).
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..common import JsonObject, JsonValue, as_json, jsonout, name_hash
from . import assets, openbgi, scenario
from . import census as census_mod
from .evidence import DRIVER

Json = JsonObject  # the census, the evidence, the tables: JSON documents at an input/output boundary

CATEGORIES = [
    "text",
    "voice/audio",
    "background",
    "sprite/bust-shot",
    "transition",
    "camera/screen effect",
    "filter",
    "movie",
    "system/flow/flags",
    "UI/menu-only",
    "debug",
]
DIFFICULTY = ["trivial", "easy", "moderate", "hard", "no known technique", "not ported"]
STAGING = ["immediate", "staged", "commit", "waits", "n/a"]


# ---- coverage -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class TraceScan:
    """What the traces executed: per (file, offset) the executions, per file the commands run there, the traces."""

    executed: Mapping[tuple[str, int], int]
    entered: Mapping[str, int]
    traces: tuple[str, ...]


def scan_traces(trace_paths: list[Path], root: Path | None = None) -> TraceScan:
    """What the traces executed: per (file, offset) the executions; per file whether entered."""
    executed: Counter[tuple[str, int]] = Counter()
    entered: Counter[str] = Counter()
    names = []
    for tp in trace_paths:
        path = Path(tp)
        names.append(path.relative_to(root).as_posix() if root and path.is_relative_to(root) else str(path))
        with path.open(encoding="utf-8", errors="replace") as f:  # (a run still writing may end mid-character)
            for line in f:
                if not line.startswith('{"ev":"cmd"') or not line.endswith("\n"):
                    continue  # (a line without its newline: a run still writing, or cut off)
                e = json.loads(line)
                if e.get("file") and name_hash(str(e.get("from", ""))) == DRIVER:
                    executed[(e["file"].lower(), int(e["off"], 16))] += 1
                    entered[e["file"].lower()] += 1
    return TraceScan(executed, entered, tuple(names))


def game_sites(game: Path) -> dict[int, list[tuple[str, str, int]]]:
    """token -> its command sites in the copy's scenario files: (archive/entry label, file, offset)."""
    tools = openbgi.find_binary(None)
    _, table = openbgi.scan(tools, assets.system_programs(Path(game)))
    sites: dict[int, list[tuple[str, str, int]]] = defaultdict(list)
    for arc, name, payload in census_mod.scenario_entries(Path(game)):
        f = scenario.parse(payload)
        for s in census_mod.simulate(f, table, name).sites:
            sites[s.token].append((f"{arc.name}/{name}", name.lower(), s.offset))
    return sites


def build_coverage(
    census: Json, game: Path, trace_paths: list[Path], notes: Json | None = None, root: Path | None = None
) -> Json:
    return coverage_from(census, game_sites(game), scan_traces(trace_paths, root), notes)


def coverage_from(
    census: Json, sites: dict[int, list[tuple[str, str, int]]], tr: TraceScan, notes: Json | None = None
) -> Json:
    """The coverage table from the sites (game_sites) and what the traces executed (scan_traces)."""
    ex, ent = tr.executed, tr.entered
    files_notes = jsonout.obj((notes or {}).get("files", {}))
    rows: list[Json] = []
    for c in jsonout.objs(census["commands"]):
        tok = int(jsonout.text(c["token"]), 16)
        ss = sites.get(tok, [])
        done = [s for s in ss if ex.get((s[1], s[2]), 0)]
        row: Json = {
            "token": c["token"],
            "name": c["name"],
            "module": c["module"],
            "calls_in_game": c["count"],
            "sites": len(ss),
            "sites_executed": len(done),
            "executions": sum(ex.get((s[1], s[2]), 0) for s in ss),
            "observed": bool(done),
            "files": list[JsonValue](sorted({s[1] for s in ss})),
            "files_executed": list[JsonValue](sorted({s[1] for s in done})),
        }
        if len(ss) != c["count"]:
            row["error"] = f"{len(ss)} sites simulated against {c['count']} in the census"
        if not done:
            reasons: list[JsonValue] = []
            for label, file, off in ss:
                if ent.get(file, 0):
                    why = "conditional: its file was entered but this site was not executed (a branch not taken)"
                else:
                    why = "not reached: its file was never entered by a traced run"
                    if file in files_notes:
                        why += f" - {files_notes[file]}"
                reasons.append({"site": f"{label}:0x{off:x}", "reason": why})
            row["unobserved_sites"] = reasons
            note = jsonout.obj((notes or {}).get("unobserved", {})).get(jsonout.text(c["token"]))
            if note:
                row["note"] = note
        rows.append(row)
    observed = [r for r in rows if r["observed"]]
    game_cmds = [r for r in rows if int(jsonout.text(r["token"]), 16) >= 0x100]
    game_observed = sum(1 for r in game_cmds if r["observed"])
    all_files = {s[1] for ss in sites.values() for s in ss}
    totals: Json = {
        "commands": len(rows),
        "observed": len(observed),
        "game_commands": len(game_cmds),
        "game_commands_observed": game_observed,
        "library_commands": len(rows) - len(game_cmds),
        "library_commands_observed": len(observed) - game_observed,
        "sites": sum(jsonout.integer(r["sites"]) for r in rows),
        "sites_executed": sum(jsonout.integer(r["sites_executed"]) for r in rows),
        "scenario_files": len(all_files),
        "scenario_files_entered": sum(1 for f in all_files if ent.get(f, 0)),
        "files_not_entered": list[JsonValue](sorted(f for f in all_files if not ent.get(f, 0))),
    }
    return {"traces": list[JsonValue](tr.traces), "totals": totals, "commands": list[JsonValue](rows)}


def render_coverage(cov: Json) -> str:
    t = jsonout.obj(cov["totals"])
    md = [
        "# Scenario commands: coverage by the reference-player traces",
        "",
        "Generated by `utsusemi coverage` from coverage.json (do not edit).",
        "",
        f"- Traces: {len(jsonout.items(cov['traces']))}",
        f"- Commands observed: {t['observed']} of {t['commands']} "
        f"(game commands >= 0x100: {t['game_commands_observed']} of {t['game_commands']}; "
        f"library entries: {t['library_commands_observed']} of {t['library_commands']})",
        f"- Command sites executed: {t['sites_executed']} of {t['sites']}",
        f"- Scenario files entered: {t['scenario_files_entered']} of {t['scenario_files']}; not entered: "
        + (", ".join(f"`{f}`" for f in jsonout.items(t["files_not_entered"])) or "none"),
        "",
        "| token | name | calls | sites executed | executions | observed | files executed / with sites |",
        "|---|---|---|---|---|---|---|",
    ]
    rows = jsonout.objs(cov["commands"])
    for r in rows:
        md.append(
            f"| {r['token']} | {r['name']} | {r['calls_in_game']} | {r['sites_executed']}/{r['sites']} | "
            f"{r['executions']} | {'yes' if r['observed'] else '**no**'} | "
            f"{len(jsonout.items(r['files_executed']))}/{len(jsonout.items(r['files']))} |"
        )
    un = [r for r in rows if not r["observed"]]
    md += ["", f"## Not observed ({len(un)})", ""]
    for r in un:
        md.append(f"### {r['token']} {r['name']} ({r['module']}) - {r['calls_in_game']} calls")
        md.append("")
        if r.get("note"):
            md.append(f"{r['note']}")
            md.append("")
        for s in jsonout.objs(r["unobserved_sites"]):
            md.append(f"- `{s['site']}`: {s['reason']}")
        md.append("")
    return "\n".join(md)


# ---- the command table ------------------------------------------------------------------------


def _citations(ev: Json) -> list[str]:
    out = []
    if ev.get("handler"):
        h = jsonout.obj(ev["handler"])
        out.append(f"{h['program']}:{h['line']} ({h['function']})")
    for s in jsonout.objs(ev.get("sequences", [])):
        ex = jsonout.obj(s["example"])
        out.append(f"{ex['trace']}:{ex['line']} ({s['pace']}, {ex['file']}:{ex['off']})")
    return out


def build_commands(census: Json, coverage: Json, evidence: Json, judgements: Json) -> Json:
    cov = {jsonout.text(r["token"]): r for r in jsonout.objs(coverage["commands"])}
    evi = {jsonout.text(r["token"]): r for r in jsonout.objs(evidence["commands"])}
    jud = jsonout.obj(judgements.get("commands", {}))
    records: list[Json] = []
    for c in jsonout.objs(census["commands"]):
        tok = jsonout.text(c["token"])
        e, v, j = evi.get(tok, {}), cov.get(tok, {}), jsonout.obj(jud.get(tok, {}))
        first = jsonout.objs(e.get("sequences") or [{}])[0]
        rec: Json = {
            "token": tok,
            "name": c["name"],
            "module": c["module"],
            "library": int(tok, 16) < 0x100,
            "calls_in_game": c["count"],
            "files_in_game": c["files"],
            "table_args": c["table_args"],
            "result": bool(c["result"]),
            "handler_parameter_names": c["params"],
            "handler": e.get("handler"),
            "observed": v.get("observed", False),
            "sites_executed": v.get("sites_executed", 0),
            "sites": v.get("sites", 0),
            "executions": e.get("executions", 0),
            "executions_by_pace": e.get("executions_by_pace", {}),
            "duration_ms_auto": e.get("duration_ms_auto"),
            "args_observed": list[JsonValue](
                {
                    k: a[k]
                    for k in (
                        "index",
                        "strings",
                        "distinct_strings",
                        "string_samples",
                        "numbers",
                        "distinct_numbers",
                        "min",
                        "max",
                    )
                }
                for a in jsonout.objs(e.get("args", []))
            ),
            "results_observed": e.get("results"),
            "primitives_example": jsonout.items(jsonout.obj(first.get("example", {})).get("primitives", []))[:30],
            "evidence_generated": list[JsonValue](_citations(e)),
            "unobserved_sites": v.get("unobserved_sites", []),
        }
        for k in (
            "meaning",
            "parameters",
            "staging",
            "primitives",
            "timing",
            "interactions",
            "category",
            "psp",
            "status",
            "evidence",
            "notes",
        ):
            if k in j:
                rec[k] = j[k]
        rec["judged"] = bool(j.get("meaning"))
        records.append(rec)
    cats = Counter(jsonout.text(r.get("category", "?")) for r in records)
    diffs = Counter(jsonout.text(jsonout.obj(r.get("psp") or {}).get("difficulty", "?")) for r in records)
    status = Counter(jsonout.text(r.get("status", "?")) for r in records)
    return {
        "sources": {
            "census": census.get("sysprg_sha256"),
            "traces": coverage.get("traces", []),
            "evidence_traces": evidence.get("traces", []),
        },
        "totals": {
            "commands": len(records),
            "judged": sum(1 for r in records if r["judged"]),
            "observed": sum(1 for r in records if r["observed"]),
            "by_category": as_json(dict(sorted(cats.items()))),
            "by_psp_difficulty": as_json(dict(sorted(diffs.items()))),
            "status": as_json(dict(status)),
        },
        "commands": list[JsonValue](records),
    }


def _md(s: object) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def _command_section(r: Json) -> list[str]:
    md = ["", f"## {r['token']} {r['name']} ({r['module']})", ""]
    md.append(f"- {r.get('meaning', '**not judged**')}")
    md.append(
        f"- calls {r['calls_in_game']} in {r['files_in_game']} files; arguments {r['table_args']}"
        + ("; returns a value" if r["result"] else "")
        + f"; executed {r['executions']} times {r['executions_by_pace']} "
        + f"at {r['sites_executed']} of {r['sites']} sites"
        + (f"; duration ms (auto) {r['duration_ms_auto']}" if r.get("duration_ms_auto") else "")
    )
    if r.get("status"):
        md.append(f"- status: {r['status']}")
    if r["handler_parameter_names"]:
        names = " | ".join(jsonout.text(x) for x in jsonout.items(r["handler_parameter_names"]))
        md.append(f"- the handler's names of its parameters: {names}")
    md += _parameter_lines(r)
    for k, label in (
        ("staging", "staging"),
        ("primitives", "primitives"),
        ("timing", "timing"),
        ("interactions", "interactions"),
        ("category", "category"),
    ):
        if r.get(k):
            md.append(f"- {label}: {r[k]}")
    psp = jsonout.obj(r.get("psp") or {})
    if psp:
        md.append(
            f"- PSP: {psp.get('difficulty', '?')}"
            + (f" - {psp['technique']}" if psp.get("technique") else "")
            + (f" ({psp['note']})" if psp.get("note") else "")
        )
    if r.get("notes"):
        md.append(f"- notes: {r['notes']}")
    ev = jsonout.items(r.get("evidence") or []) + jsonout.items(r["evidence_generated"])
    if ev:
        md.append("- evidence: " + "; ".join(f"`{x}`" for x in ev))
    if r["primitives_example"]:
        md.append("- primitives of a first execution (polling out):")
        md += [f"    - `{x}`" for x in jsonout.items(r["primitives_example"])[:20]]
    unseen = jsonout.objs(r["unobserved_sites"])
    if unseen:
        md.append(
            "- not executed; sites: "
            + "; ".join(f"`{s['site']}` {jsonout.text(s['reason']).split(':')[0]}" for s in unseen[:8])
            + (f" (+{len(unseen) - 8})" if len(unseen) > 8 else "")
        )
    return md


def _parameter_lines(r: Json) -> list[str]:
    """The judged parameters and the argument shapes the traces showed."""
    md = []
    p = r.get("parameters")
    if isinstance(p, list):
        for a in jsonout.objs(p):
            md.append(
                f"- arg {a.get('arg', '?')}: {a.get('is', '')}"
                + (f" ({a['units']})" if a.get("units") else "")
                + (f" - {a['notes']}" if a.get("notes") else "")
            )
    elif p:
        md.append(f"- parameters: {p}")
    for a in jsonout.objs(r["args_observed"]):
        seen = []
        if a["strings"]:
            seen.append(f"{a['strings']} strings ({a['distinct_strings']} distinct)")
        if a["distinct_numbers"]:
            seen.append(f"numbers {a['min']}..{a['max']} ({a['distinct_numbers']} distinct)")
        md.append(f"  - observed arg {a['index']}: " + "; ".join(seen))
    if r.get("results_observed"):
        md.append(f"  - results observed: {r['results_observed']}")
    return md


def render_commands(cmds: Json) -> str:
    t = jsonout.obj(cmds["totals"])
    md = [
        "# Scenario commands: meanings and a first PSP classification",
        "",
        "Generated by `utsusemi commands` from commands.json (do not edit). Facts (counts, ranges, durations, "
        "citations of trace lines and handlers) come from the census, the traces and the decompiled handlers; "
        "meanings, staging, categories and PSP notes are judgements made from them (judgements.json), each with "
        "its evidence.",
        "",
        f"- Commands: {t['commands']}; judged: {t['judged']}; observed in traces: {t['observed']}",
        f"- By category: {t['by_category']}",
        f"- By PSP difficulty: {t['by_psp_difficulty']}",
        f"- Status of the meanings: {t['status']}",
        "",
        "| token | name | calls | category | meaning | staged | PSP | observed |",
        "|---|---|---|---|---|---|---|---|",
    ]
    records = jsonout.objs(cmds["commands"])
    for r in records:
        md.append(
            f"| {r['token']} | {r['name']} | {r['calls_in_game']} | {_md(r.get('category', '?'))} | "
            f"{_md(r.get('meaning', '**not judged**'))} | {_md(r.get('staging', '?'))} | "
            f"{_md(jsonout.obj(r.get('psp') or {}).get('difficulty', '?'))} | "
            f"{'yes' if r['observed'] else 'no'} ({r['sites_executed']}/{r['sites']}) |"
        )
    for r in records:
        md += _command_section(r)
    return "\n".join(md) + "\n"


# ---- the judgements (the game profile) ----------------------------------------------------------


def judgements_text() -> str:
    """judgements.json as written into the census folder: the profile's judgements, rendered."""
    from .profiles.subahibi.judgements import judgements

    return json.dumps(judgements(), ensure_ascii=False, indent=1)


def write_judgements(census_dir: Path) -> None:
    (Path(census_dir) / "judgements.json").write_text(judgements_text(), encoding="utf-8")


# ---- the data gate ------------------------------------------------------------------------------


def check(census_dir: Path) -> list[str]:
    """The generated tables of a census folder are current: judgements.json is the rendering of the
    profile's judgements; each Markdown file is the rendering of its JSON; the command table has a
    judged record for every command of the census."""
    d = Path(census_dir)
    bad = []
    jp = d / "judgements.json"
    if not jp.is_file() or jp.read_text(encoding="utf-8") != judgements_text():
        bad.append(
            "judgements.json is not the rendering of bgi/profiles/subahibi/judgements/ (run `utsusemi commands`)"
        )
    for js, md, render in (
        ("coverage.json", "coverage.md", render_coverage),
        ("commands.json", "commands.md", render_commands),
    ):
        if not (d / js).is_file():
            bad.append(f"{js} missing")
            continue
        data = json.loads((d / js).read_text(encoding="utf-8"))
        if not (d / md).is_file() or (d / md).read_text(encoding="utf-8") != render(data):
            bad.append(f"{md} is not the rendering of {js} (run `utsusemi commands --render-only`)")
    if (d / "commands.json").is_file() and (d / "census.json").is_file():
        cens = json.loads((d / "census.json").read_text(encoding="utf-8"))
        cmds = json.loads((d / "commands.json").read_text(encoding="utf-8"))
        have = {r["token"]: r for r in cmds["commands"]}
        for c in cens["commands"]:
            r = have.get(c["token"])
            if not r:
                bad.append(f"{c['token']} {c['name']}: no record in commands.json")
            elif not r.get("judged"):
                bad.append(f"{c['token']} {c['name']}: not judged")
            elif r["calls_in_game"] != c["count"]:
                bad.append(
                    f"{c['token']} {c['name']}: {r['calls_in_game']} calls in commands.json, {c['count']} in the census"
                )
        extra = set(have) - {c["token"] for c in cens["commands"]}
        bad += [f"{t}: in commands.json, not in the census" for t in sorted(extra)]
    return bad
