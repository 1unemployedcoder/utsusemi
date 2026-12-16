# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work (OpenBGI runs as an external program only).
"""Census of the scenario commands of one game copy.

* The dispatch table (per token: module, handler name, argument count, result)
  comes from the game's own archive of system programs through `openbgi scn --scan`.
* Every scenario file is parsed here (token stream, offsets) and decompiled by
  OpenBGI (`scn -d`, verified by compiling back) into the output directory.
* Each call site's argument count is found twice, independently: by a stack
  simulation of the token stream (the table's pop counts; values left over at
  the end of a statement belong to its last command, as OpenBGI's decompiler
  assumes for handlers that pop in a subroutine), and by reading the decompiled
  source. The two must agree; disagreements are listed.

Nothing here writes inside the repository: every output goes to `out`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..common import JsonObject, JsonValue, as_json, jsonout
from . import assets, openbgi, scenario
from .arc import Archive, sniff
from .layers import unwrap
from .profiles.subahibi import archives as rule

BOUNDARY_AFTER = {0x18, 0x19, 0x1B, 0x1F}  # jmp, jcc, ret, endtry
UNKNOWN_POPS = {0x1A, 0x1C, 0xF2}  # call, callfn, rawcall: the callee's pops are not in the table
SCENARIO_CALLS = {0xF0: "call_scenario", 0xF1: "jump_alias", 0xF3: "jump_scenario"}


@dataclass(frozen=True)
class Val:
    """A value on the simulated stack: an immediate ("int", signed), a string ("str"), the address
    of a local plus a byte offset ("local": (n, k), `local n` then constant adds), a code address
    ("addr"), a command's result ("result": its token) or anything computed ("expr")."""

    kind: str
    value: Any = None  # int, str, (local, offset) or a token, by kind


@dataclass(frozen=True)
class Site:
    file: str  # "archive/entry"
    offset: int
    token: int
    argc: int  # observed (after the end-of-statement compensation)
    table_args: int
    compensated: int = 0
    explicit: bool = False  # an `args n` token gave the count
    args: tuple[Val, ...] = ()  # in call order (a command pops its first argument first)


@dataclass(frozen=True)
class FileResult:
    """One file's simulation: its command sites, the anomalies by kind (and where each was found: the kind and
    the token offset), the calls of other scenario files and of functions, imports, export count, and every
    store of a value to a local's address (offset, local address, value)."""

    tokens: int
    sites: tuple[Site, ...]
    anomalies: Mapping[str, int]
    anomaly_sites: tuple[tuple[str, int], ...]
    scenario_calls: tuple[tuple[int, str | None, int], ...]  # token, target, offset
    callfn: tuple[tuple[str | None, int], ...]
    imports: tuple[str, ...]
    exports: int
    stores: tuple[tuple[int, tuple[int, int], Val], ...]


_FOLD = {0x20: lambda a, b: a + b, 0x21: lambda a, b: a - b, 0x22: lambda a, b: a * b}  # add, sub, mul


def _s32(v: int) -> int:
    return v - (1 << 32) if v >= 1 << 31 else v


def _fold(tok: int, a: Slot, b: Slot) -> Val:
    """add/sub/mul of two stack values (a below b): constants and local addresses plus constants."""
    if isinstance(a, Val) and isinstance(b, Val):
        if a.kind == b.kind == "int":
            return Val("int", _s32(_FOLD[tok](a.value, b.value) & 0xFFFFFFFF))
        if tok == 0x20 and {a.kind, b.kind} == {"local", "int"}:
            loc, k = (a, b) if a.kind == "local" else (b, a)
            return Val("local", (loc.value[0], loc.value[1] + k.value))
        if tok == 0x21 and a.kind == "local" and b.kind == "int":
            return Val("local", (a.value[0], a.value[1] - b.value))
    return Val("expr")


def _arg(v: Slot) -> Val:
    if isinstance(v, Site):
        return Val("result", v.token)
    assert isinstance(v, Val)  # endtry's result never stays on the stack: its boundary clears it
    return v


_RESULT = "result"  # endtry's return value on the simulated stack: neither data nor a command's result
Slot = Val | Site | str  # what the simulated stack holds: data, the site whose result it is, or _RESULT


class _Sim:
    """The state of one file's stack simulation (see simulate)."""

    def __init__(self, f: scenario.ScnFile, table: dict[int, openbgi.Command], label: str) -> None:
        self.f = f
        self.table = table
        self.label = label
        self.sites: list[Site] = []
        self.anomalies: list[tuple[str, int]] = []
        self.scenario_calls: list[tuple[int, str | None, int]] = []
        self.callfn: list[tuple[str | None, int]] = []
        self.stores: list[tuple[int, tuple[int, int], Val]] = []
        self.stack: list[Slot] = []  # a Val (data), the Site whose result it is, or _RESULT
        self.last: int | None = None  # index of the statement's last command site
        self.unknown = False
        self.pending_args: int | None = None

    def boundary(self, at: int) -> None:
        extra = [v for v in self.stack if isinstance(v, Val)]
        if extra:
            if self.last is not None and not self.unknown:
                s = self.sites[self.last]  # values pushed before (deeper than) those it popped
                self.sites[self.last] = replace(
                    s,
                    argc=s.argc + len(extra),
                    compensated=s.compensated + len(extra),
                    args=s.args + tuple(reversed(extra)),
                )
            else:
                self.anomalies.append(("leftover_data_unattributed", at))
        self.stack.clear()
        self.last = None
        self.unknown = False

    def result(self) -> FileResult:
        return FileResult(
            len(self.f.tokens),
            tuple(self.sites),
            dict(Counter(kind for kind, _ in self.anomalies)),
            tuple(self.anomalies),
            tuple(self.scenario_calls),
            tuple(self.callfn),
            self.f.imports,
            len(self.f.exports),
            tuple(self.stores),
        )

    def _target(self, i: int) -> str | None:
        toks = self.f.tokens
        if i and toks[i - 1].token == scenario.STR:
            return self.f.string_at(toks[i - 1].operands[0])
        return None

    def _command(self, t: scenario.Token, cmd: openbgi.Command) -> tuple[Site, int]:
        """A command's site (the table's own handlers past the stack machine) and its pop count."""
        pops = argc = cmd.args
        explicit = False
        if self.pending_args is not None:
            argc, explicit = self.pending_args, True
            pops = self.pending_args
        if len(self.stack) < pops:
            self.anomalies.append(("underflow_at_command", t.offset))
        args = tuple(_arg(v) for v in reversed(self.stack[-pops:])) if pops else ()
        site = Site(self.label, t.offset, t.token, argc, cmd.args, 0, explicit, args)
        self.last = len(self.sites)
        self.sites.append(site)
        return site, pops

    def _datum(self, t: scenario.Token) -> Slot:
        """What a stack-machine token leaves on the stack; a store to a local's address is listed."""
        tok, stack = t.token, self.stack
        if tok == 0x1F:  # endtry: the function's return value, never an argument
            return _RESULT
        if tok == scenario.PUSH:
            return Val("int", _s32(t.operands[0]))
        if tok == scenario.STR:
            text = self.f.string_at(t.operands[0])
            return Val("str", text) if text is not None else Val("expr")
        if tok == scenario.LOCAL:
            return Val("local", (t.operands[0], 0))
        if tok == scenario.ADDR:
            return Val("addr", t.operands[0])
        if tok in _FOLD and len(stack) >= 2:
            return _fold(tok, stack[-2], stack[-1])
        if tok in (scenario.STORE, scenario.STORE2) and len(stack) >= 2:
            addr, value = (stack[-2], stack[-1]) if tok == scenario.STORE else (stack[-1], stack[-2])
            if isinstance(addr, Val) and addr.kind == "local":
                self.stores.append((t.offset, addr.value, _arg(value)))
        return Val("expr")

    def step(self, i: int, t: scenario.Token) -> None:
        tok = t.token
        if tok in (scenario.LINE, scenario.LINEINFO, scenario.SRCINFO):
            self.boundary(t.offset)
            return
        if tok == scenario.ARGS:
            n = self.pending_args = t.operands[0]
            if n:  # `args n` reverses the top n values (left-to-right pushes -> first argument on top)
                self.stack[-n:] = self.stack[-n:][::-1]
            return
        cmd = self.table.get(tok)
        if tok in SCENARIO_CALLS:
            self.scenario_calls.append((tok, self._target(i), t.offset))
        if tok == scenario.CALLFN:
            self.callfn.append((self._target(i), t.offset))
        if cmd is None:
            self.anomalies.append((f"token_not_in_table_{tok:#x}", t.offset))
            self.unknown = True
            self.pending_args = None
            return
        pops, pushes = cmd.args, cmd.result
        if tok in UNKNOWN_POPS:
            self.unknown = True
        produced: Slot
        if tok >= 0x40:
            produced, pops = self._command(t, cmd)
        else:
            produced = self._datum(t)
        self.pending_args = None
        if pops:
            del self.stack[-pops:]
        self.stack.extend([produced] * pushes)
        if tok in BOUNDARY_AFTER:
            self.boundary(t.offset)


def simulate(f: scenario.ScnFile, table: dict[int, openbgi.Command], label: str) -> FileResult:
    """Stack simulation of a library-style token stream (see module doc).

    Every value on the simulated stack remembers what produced it: data (a
    push, a string, an operator: a Val) or the result of a command. At the end
    of a statement, results left on the stack are discarded values (a command
    used as a statement); data left over are arguments the last command's
    handler did not pop itself, and are counted to that command. Each site
    keeps its argument values (constants as such, see Val), and every store of
    a value to a local's address is listed (option arrays filled before a
    command reads them)."""
    sim = _Sim(f, table, label)
    for i, t in enumerate(f.tokens):
        sim.step(i, t)
    sim.boundary(len(f.code))
    return sim.result()


# ---- the decompiled source -------------------------------------------------------------------

_TOKEN = re.compile(
    r'"(?:[^"\\]|\\.)*"'  # string
    r"|//[^\n]*"  # comment
    r"|[A-Za-z_][A-Za-z0-9_]*!?"  # identifier (name! is the direct call form)
    r"|0x[0-9A-Fa-f]+|\d+"
    r"|\S",
)


def text_calls(source: str, names: set[str]) -> tuple[Counter[str], dict[str, Counter[str]]]:
    """(calls per command name, argument-count distribution per name) from a
    decompiled source; commands inside `__asm { }` blocks count with argc 'asm'."""
    toks = [m.group(0) for m in _TOKEN.finditer(source) if not m.group(0).startswith("//")]
    counts: Counter[str] = Counter()
    dist: dict[str, Counter[str]] = defaultdict(Counter)
    i, n = 0, len(toks)
    while i < n:
        tk = toks[i]
        if tk == "__asm" and i + 1 < n and toks[i + 1] == "{":
            j = i + 2
            while j < n and toks[j] != "}":
                if toks[j] in names:
                    counts[toks[j]] += 1
                    dist[toks[j]]["asm"] += 1
                j += 1
            i = j + 1
            continue
        name = tk[:-1] if tk.endswith("!") else tk
        if name in names and i + 1 < n and toks[i + 1] == "(":
            level, args, j, empty = 0, 0, i + 1, True
            while j < n:
                c = toks[j]
                if c == "(":
                    level += 1
                elif c == ")":
                    level -= 1
                    if level == 0:
                        break
                elif c == "," and level == 1:
                    args += 1
                elif level >= 1 and j != i + 1:
                    empty = False
                j += 1
            argc = 0 if empty else args + 1
            counts[name] += 1
            dist[name][str(argc)] += 1
        i += 1
    return counts, dist


# ---- the whole game ----------------------------------------------------------------------------


def scenario_entries(game: Path) -> list[tuple[Path, str, bytes]]:
    """(archive path, entry name, payload) of every scenario file of the copy the engine loads: an entry another
    archive or entry of its lookup group shadows is left out, by the measured rule (`assets`: the first archive
    by name, the first entry of a name; ADR-0090)."""
    catalog = assets.scan(game)
    loaded = {(e.archive, e.index) for e in catalog.entries if catalog.is_loaded(e)}
    out = []
    for arc_path in sorted(p for p in game.iterdir() if p.suffix.lower() == ".arc"):
        if sniff(arc_path) not in ("ARC20", "PackFile"):
            continue
        with Archive(arc_path) as a:
            for i, e in enumerate(a.entries):
                if (arc_path.name, i) not in loaded:
                    continue  # shadowed: the engine never loads it
                head = a.head(e, 32)
                if not (head.startswith(scenario.SCN_MAGIC) or head.startswith(b"DSC FORMAT 1.00")):
                    continue
                payload, _, _ = unwrap(a.read(e))
                if scenario.is_scenario(payload):
                    out.append((arc_path, e.name, payload))
    return out


class _Totals:
    """The census of the whole copy, summed file by file (an accumulator, not a record)."""

    def __init__(self) -> None:
        self.count: Counter[int] = Counter()
        self.files: dict[int, set[str]] = defaultdict(set)
        self.sim: dict[int, Counter[str]] = defaultdict(Counter)
        self.text: dict[str, Counter[str]] = defaultdict(Counter)
        self.text_count: Counter[str] = Counter()
        self.samples: dict[int, list[str]] = defaultdict(list)
        self.compensated: Counter[int] = Counter()
        self.base_tokens: Counter[int] = Counter()
        self.scn_calls: dict[tuple[int, str | None], list[str]] = defaultdict(list)
        self.callfn: dict[str | None, list[str]] = defaultdict(list)
        self.imports: Counter[str] = Counter()
        self.anomalies: Counter[str] = Counter()
        self.decompile_fail: list[str] = []

    def add(self, f: scenario.ScnFile, r: FileResult, label: str) -> None:
        for t in f.tokens:
            if t.token < 0x40:
                self.base_tokens[t.token] += 1
        self.anomalies.update(r.anomalies)
        for s in r.sites:
            self.count[s.token] += 1
            self.files[s.token].add(label)
            self.sim[s.token][str(s.argc)] += 1
            if s.compensated:
                self.compensated[s.token] += 1
            if len(self.samples[s.token]) < 5:
                self.samples[s.token].append(f"{label}:0x{s.offset:x}")
        for tok, target, off in r.scenario_calls:
            self.scn_calls[(tok, target)].append(f"{label}:0x{off:x}")
        for target, off in r.callfn:
            self.callfn[target].append(f"{label}:0x{off:x}")
        self.imports.update(f.imports)


@dataclass(frozen=True)
class _Run:
    """What one census run reads and writes."""

    game: Path
    out: Path
    binary: Path
    table: dict[int, openbgi.Command]

    @property
    def system_programs(self) -> Path:
        return assets.system_programs(self.game)


def _file_record(run: _Run, arc_path: Path, name: str, payload: bytes, tot: _Totals, decompile: bool) -> JsonObject:
    label = f"{arc_path.name}/{name}"
    f = scenario.parse(payload)
    r = simulate(f, run.table, label)
    tot.add(f, r, label)
    rec: JsonObject = {
        "archive": arc_path.name,
        "name": name,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "tokens": len(f.tokens),
        "commands": len(r.sites),
        "msg": sum(1 for s in r.sites if run.table[s.token].name == "msg"),
        "imports": as_json(f.imports),
        "exports": len(f.exports),
        "anomalies": as_json(dict(r.anomalies)),
    }
    if decompile:
        src = run.out / "decompiled" / arc_path.stem / f"{name}.bsc"
        d = openbgi.decompile_scenario(run.binary, run.system_programs, arc_path, name, src)
        rec["decompile"] = d
        if d["exit"] != 0 or not src.is_file():
            tot.decompile_fail.append(label)
        else:
            text = src.read_text(encoding="utf-8", errors="replace")
            d["asm_blocks"] = len(re.findall(r"\b__asm\s*\{", text))
            names = {c.name for c in run.table.values() if c.token >= 0x40}
            cnt, dist = text_calls(text, names)
            tot.text_count.update(cnt)
            for k, v in dist.items():
                tot.text[k].update(v)
    return rec


def _command_rows(
    table: dict[int, openbgi.Command], tot: _Totals, decompile: bool
) -> tuple[list[JsonValue], list[JsonValue]]:
    """(one row per command used, the commands whose simulated and textual argument counts disagree)."""
    commands: list[JsonValue] = []
    mismatches: list[JsonValue] = []
    for tok in sorted(tot.count, key=lambda k: (-tot.count[k], k)):
        c = table[tok]
        argc_sim = dict(sorted(tot.sim[tok].items()))
        row: JsonObject = {
            "token": f"0x{tok:03x}",
            "module": c.module,
            "name": c.name,
            "table_args": c.args,
            "result": c.result,
            "params": as_json(c.params),
            "count": tot.count[tok],
            "files": len(tot.files[tok]),
            "argc_sim": as_json(argc_sim),
            "compensated_sites": tot.compensated[tok],
            "samples": as_json(tot.samples[tok]),
        }
        if decompile:
            argc_text = dict(sorted(tot.text.get(c.name, Counter()).items()))
            text_count = tot.text_count.get(c.name, 0)
            row["argc_text"] = as_json(argc_text)
            row["text_count"] = text_count
            text_known = {k: v for k, v in argc_text.items() if k != "asm"}
            sim_minus: Counter[str] = Counter(argc_sim)
            asm = argc_text.get("asm", 0)
            # every textual call must match a simulated one with the same count; asm sites are unchecked
            ok = text_count == tot.count[tok] and all(sim_minus.get(k, 0) >= v for k, v in text_known.items())
            row["sim_text_agree"] = ok
            if not ok:
                mismatches.append(
                    {
                        "token": row["token"],
                        "name": c.name,
                        "count": tot.count[tok],
                        "text_count": text_count,
                        "argc_sim": as_json(argc_sim),
                        "argc_text": as_json(argc_text),
                        "asm_sites": asm,
                    }
                )
        commands.append(row)
    return commands, mismatches


def _programs(run: _Run) -> JsonObject:
    """The system programs: round trips of both archives, every program decompiled."""
    prog: JsonObject = {"roundtrip": openbgi.roundtrip_programs(run.binary, run.system_programs)}
    sysarc = assets.named(run.game, rule.SYSTEM)
    prog["roundtrip_system"] = openbgi.roundtrip_programs(run.binary, sysarc) if sysarc and sysarc.is_file() else None
    decs: dict[str, JsonObject] = {}
    for arc_path in (run.system_programs, sysarc):
        if arc_path is None or not arc_path.is_file():
            continue
        with Archive(arc_path) as a:
            for e in a.entries:
                if e.name.endswith("._bp"):
                    decs[f"{arc_path.name}/{e.name}"] = openbgi.decompile_program(
                        run.binary, arc_path, e.name, run.out / "programs" / arc_path.stem / f"{e.name[:-4]}.bpsrc"
                    )
    prog["decompiled"] = sum(1 for v in decs.values() if v["exit"] == 0)
    prog["decompile_failed"] = [k for k, v in decs.items() if v["exit"] != 0]  # (list[JsonValue] by inference)
    return prog


def _scenario_call_rows(tot: _Totals, scene_names: set[str]) -> list[JsonValue]:
    scn_rows: list[JsonValue] = []
    for (tok, target), sites in sorted(tot.scn_calls.items(), key=lambda kv: (-len(kv[1]), str(kv[0][1]))):
        scn_rows.append(
            {
                "token": f"0x{tok:02x}",
                "name": SCENARIO_CALLS[tok],
                "target": target,
                "count": len(sites),
                "sites": as_json(sites[:5]),
                "target_is_scenario_file": (target or "").lower() in scene_names,
            }
        )
    return scn_rows


def _totals(table: dict[int, openbgi.Command], tot: _Totals, files: list[JsonObject], mismatches: int) -> JsonObject:
    return {
        "scenario_files": len(files),
        "tokens": sum(jsonout.integer(f["tokens"]) for f in files),
        "command_calls": sum(tot.count.values()),
        "distinct_commands": len(tot.count),
        "distinct_commands_ge_0x100": sum(1 for k in tot.count if k >= 0x100),
        "table_commands_ge_0x100": sum(1 for k in table if k >= 0x100),
        "msg_calls": sum(jsonout.integer(f["msg"]) for f in files),
        "decompile_failed": as_json(tot.decompile_fail),
        "asm_block_functions": sum(
            jsonout.integer(jsonout.obj(f.get("decompile", {})).get("asm_blocks", 0)) for f in files
        ),
        "sim_text_mismatches": mismatches,
        "anomalies": as_json(dict(tot.anomalies)),
    }


def run_census(game: Path, out: Path, binary: Path, decompile: bool = True, programs: bool = True) -> JsonObject:
    game = Path(game)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    scan_text, table = openbgi.scan(binary, assets.system_programs(game))
    (out / "dispatch_table.txt").write_text(scan_text, encoding="utf-8")
    run = _Run(game, out, binary, table)
    tot = _Totals()
    entries = scenario_entries(game)
    files = [_file_record(run, arc_path, name, payload, tot, decompile) for arc_path, name, payload in entries]
    commands, mismatches = _command_rows(table, tot, decompile)
    prog: JsonObject = _programs(run) if programs else {}
    result: JsonObject = {
        "game": str(game),
        "sysprg_sha256": hashlib.sha256(run.system_programs.read_bytes()).hexdigest(),
        "openbgi": as_json(openbgi.stamp()),
        "dispatch_table": {f"0x{k:03x}": v.as_dict() for k, v in sorted(table.items())},
        "totals": _totals(table, tot, files, len(mismatches)),
        "commands": commands,
        "unused_table_commands": [
            {"token": f"0x{k:03x}", "module": v.module, "name": v.name, "args": v.args}
            for k, v in sorted(table.items())
            if k >= 0x100 and k not in tot.count
        ],
        "base_tokens": [
            {
                "token": f"0x{k:02x}",
                "name": scenario.BASE_NAMES.get(k, table[k].name if k in table else "?"),
                "count": v,
            }
            for k, v in sorted(tot.base_tokens.items(), key=lambda kv: -kv[1])
        ],
        "scenario_calls": _scenario_call_rows(tot, {n.lower() for _, n, _ in entries}),
        "callfn": [
            {"target": k, "count": len(v), "sites": as_json(v[:5])}
            for k, v in sorted(tot.callfn.items(), key=lambda kv: -len(kv[1]))
        ],
        "imports": as_json(dict(tot.imports)),
        "mismatches": mismatches,
        "programs": prog,
        "files": as_json(files),
    }
    (out / "census.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "census.md").write_text(render_markdown(result), encoding="utf-8")
    return result


def _dist(d: JsonValue) -> str:
    return " ".join(f"{k}:{v}" for k, v in jsonout.obj(d).items())


def render_markdown(r: JsonObject) -> str:
    t = jsonout.obj(r["totals"])
    commit = jsonout.text(jsonout.obj(r["openbgi"]).get("commit", "?"))[:12]
    lines = [
        "# Scenario command census",
        "",
        f"- Game: `{r['game']}`",
        f"- the system programs' archive, SHA-256: `{r['sysprg_sha256']}`; OpenBGI {commit}",
        f"- Scenario files: {t['scenario_files']}; tokens: {t['tokens']}; command calls: {t['command_calls']}",
        f"- Distinct commands used: {t['distinct_commands']} ({t['distinct_commands_ge_0x100']} game commands >= 0x100 "
        f"of {t['table_commands_ge_0x100']} in the dispatch table)",
        f"- `msg` calls (message lines): {t['msg_calls']}",
        f"- Decompile failures: {len(jsonout.items(t['decompile_failed']))}; "
        f"functions kept as token blocks: {t['asm_block_functions']}",
        f"- Simulation vs decompiled-text argument counts: {t['sim_text_mismatches']} commands disagree",
        f"- Simulation anomalies: {t['anomalies'] or 'none'}",
        "",
        "## Commands by call count",
        "",
        "| # | token | module | name | table args | result | calls | files | argc (simulated) "
        "| argc (decompiled text) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for i, c in enumerate(jsonout.objs(r["commands"]), 1):
        lines.append(
            f"| {i} | {c['token']} | {c['module']} | {c['name']} | {c['table_args']} | {c['result']} | {c['count']} | "
            f"{c['files']} | {_dist(c['argc_sim'])} | {_dist(c.get('argc_text', {}))} |"
        )
    lines += [
        "",
        "## Calls between scenario files",
        "",
        "| token | name | target | is a scenario file | calls |",
        "|---|---|---|---|---|",
    ]
    for s in jsonout.objs(r["scenario_calls"]):
        lines.append(f"| {s['token']} | {s['name']} | {s['target']} | {s['target_is_scenario_file']} | {s['count']} |")
    lines += ["", f"Imports: {r['imports'] or 'none'}; callfn targets: {len(jsonout.items(r['callfn']))}", ""]
    if r["mismatches"]:
        lines += ["## Argument-count disagreements", ""]
        for m in jsonout.objs(r["mismatches"]):
            lines.append(
                f"- {m['token']} {m['name']}: sim {m['argc_sim']} text {m['argc_text']} "
                f"(calls {m['count']} vs {m['text_count']})"
            )
        lines.append("")
    p = jsonout.obj(r.get("programs") or {})
    if p:
        rt = jsonout.obj(p.get("roundtrip", {}))
        lines += [
            "## System programs",
            "",
            f"- the system programs' round trip: {rt.get('programs')} programs, {rt.get('failed')} failed; "
            f"decompiled: {p.get('decompiled')}; failed: {p.get('decompile_failed')}",
            "",
        ]
    lines += ["## Dispatch-table commands never called", ""]
    lines.append(", ".join(f"{u['token']} {u['name']}" for u in jsonout.objs(r["unused_table_commands"])) or "none")
    lines.append("")
    return "\n".join(lines)
