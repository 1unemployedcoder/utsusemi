# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Evidence for the meaning of the scenario commands: reference-player traces and the handlers.

For each command of the census, the traces' executions are summed up (streamed: a playthrough's
trace is hundreds of megabytes): how often and where it ran, at which pace (auto mode: the
original's timing; skip mode: the commands as in play, their waits skipped), the shape of its
arguments (strings, the numbers seen and their range), its results, and the engine primitives its
handler ran - the sequences, most frequent first, with the polling a waiting handler does (yield,
clock and key reads, message-queue polls) taken out and runs folded, the arguments of each
primitive in its first execution, and that execution's place (trace file and line) to cite. With
the decompiled system programs (census/programs/), each command's handler: the program and line
of the function the dispatch table names, and the engine primitives it and the functions it calls
in its program reach. The meaning itself is a judgement made from this; this only gathers what it
rests on.

Inputs and outputs are outside the repository: trace.jsonl files (`utsusemi trace`,
`utsusemi playthrough`), the census.json of the same copy and its programs/ folder.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from ..common import JsonObject, JsonValue, as_json, jsonout, name_hash
from .profiles.subahibi import archives as rule

Json = JsonObject  # a trace event, a census row or an evidence row: a JSON document at an input/output boundary

# the scenario driver: the program a scenario command's trace line comes from (`from`), by the hash of its file name
# (ruling LR-77)
DRIVER = "33435ef1e4354c2b"

# what a handler does while it waits; left out of the sequences (counted apart)
POLLING = {
    "sys.yield",
    "sys.get_ticks",
    "sys.count_keys",
    "sys.check_skip",
    "sys.msgq_get",
    "sys.thread_recv",
    "gfx0.sub_obj_pop_event",
    "sys.key_down",
    "sys.key_trigger",
    "sys.key_counter_sum",
    "sys.get_mouse_pos",
}
EXAMPLES = 3  # sequences kept per command and pace
_EV = re.compile(r'^\{"ev":\s*"(\w+)"')
BG_KEEP = 400  # other-thread primitives kept per command execution (a --bg trace)
NUMBERS = 12  # distinct numbers listed per argument


_IDENT = re.compile(r"[0-9A-Za-z_.\-]{1,64}")


def shown(text: str) -> str:
    """A string argument as the evidence shows it: an identifier (a file or picture name) as it is,
    anything else (script text, names, labels) as a placeholder - no script text is copied."""
    return text if _IDENT.fullmatch(text) else f"<text {len(text.encode('utf-8'))} bytes>"


def _arg(a: JsonValue, strings: bool) -> str:
    if isinstance(a, dict):
        text = jsonout.text(a["s"])
        return json.dumps(shown(text), ensure_ascii=False) if strings else f"<string {len(text)}>"
    return str(a)


def _op_text(o: Json, strings: bool) -> str:
    if "cyc" in o:
        return f"cycle x{o['x']} {{ " + "; ".join(_op_text(i, strings) for i in jsonout.objs(o["cyc"])) + " }"
    s = f"{o['n']}({', '.join(_arg(a, strings) for a in jsonout.items(o['a']))})"
    if "r" in o:
        s += f" -> {o['r']}"
    if jsonout.integer(o.get("x", 1)) > 1:
        s += f" x{o['x']}" + (f" step {o['da']}" if "da" in o else "")
    return s


def salient(ops: list[Json]) -> list[Json]:
    """The primitives without the polling; consecutive calls of one primitive are folded into the
    first (its arguments stay, "x" counts them all); a cycle keeps its salient body."""
    out: list[Json] = []
    for o in ops:
        if "cyc" in o:
            body = salient(jsonout.objs(o["cyc"]))
            if body:
                n = "(" + "|".join(jsonout.text(b["n"]) for b in body) + ")*"
                out.append({"cyc": list[JsonValue](body), "x": o["x"], "n": n})
            continue
        if o["n"] in POLLING:
            continue
        if out and out[-1]["n"] == o["n"] and "cyc" not in out[-1]:
            out[-1]["x"] = jsonout.integer(out[-1].get("x", 1)) + jsonout.integer(o.get("x", 1))
            out[-1].pop("da", None)
            continue
        out.append(dict(o))
    return out


def _polled(ops: list[Json], pol: Counter[str], times: int = 1) -> None:
    for o in ops:
        if "cyc" in o:
            _polled(jsonout.objs(o["cyc"]), pol, times * jsonout.integer(o["x"]))
        elif o["n"] in POLLING:
            pol[jsonout.text(o["n"])] += jsonout.integer(o.get("x", 1)) * times


# ---- the handlers ----------------------------------------------------------------------------

_REG = re.compile(r"\*\(int\*\)\(0x122fc \+ \((\d+) << 2\)\) = (sub_[0-9a-f]+);")
_SUB = re.compile(r"^(sub_[0-9a-f]+)\(")
_PRIM = re.compile(r"\b((?:gfx[0-9]|sys|snd|ext[0-9]|mov|dbg)\.\w+)\(")
_CALL = re.compile(r"\b(sub_[0-9a-f]+)\b")


def handlers(programs: Path) -> dict[int, Json]:
    """token -> the handler the dispatch table names (the module's main registers it): program,
    function, its line, length, the primitives it calls itself and those the functions of its
    program it calls (transitively) reach."""
    out: dict[int, Json] = {}
    for path in sorted(Path(programs).glob("*.bpsrc")):
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        funcs: dict[str, tuple[int, int]] = {}
        cur: tuple[str, int] | None = None
        for i, line in enumerate(lines):
            m = _SUB.match(line)
            if m or line.startswith("main("):
                if cur:
                    funcs[cur[0]] = (cur[1], i)
                cur = (m.group(1) if m else "main", i)
        if cur:
            funcs[cur[0]] = (cur[1], len(lines))
        body = {f: "\n".join(lines[a + 1 : b]) for f, (a, b) in funcs.items()}
        direct = {f: sorted(set(_PRIM.findall(t))) for f, t in body.items()}
        calls = {f: sorted(set(_CALL.findall(t)) & set(funcs) - {f}) for f, t in body.items()}
        for m in _REG.finditer(body.get("main", "")):
            tok, f = int(m.group(1)), m.group(2)
            if f not in funcs:
                continue
            seen, todo = {f}, [f]
            while todo:
                for g in calls.get(todo.pop(), []):
                    if g not in seen:
                        seen.add(g)
                        todo.append(g)
            reach = sorted({p for g in seen for p in direct.get(g, [])})
            a, b = funcs[f]
            out[tok] = {
                "program": f"{path.parent.name}/{path.name}",
                "function": f,
                "line": a + 1,
                "lines": b - a,
                "primitives": list[JsonValue](direct[f]),
                "calls": list[JsonValue](calls[f]),
                "reachable_primitives": list[JsonValue](reach),
                "reachable_functions": len(seen) - 1,
            }
    return out


# ---- the traces ------------------------------------------------------------------------------


def trace_pace(path: Path) -> str:
    """ "skip" or "auto": the run's summary.json says (a playthrough run is skip)."""
    s = Path(path).parent / "summary.json"
    if s.is_file():
        d = json.loads(s.read_text(encoding="utf-8"))
        if "run" in d or str(d.get("pace", "")).startswith("skip"):
            return "skip"
    return "auto"


class _Acc:
    """What the traces show of one command, summed up while they are read."""

    def __init__(self) -> None:
        self.n: Counter[str] = Counter()
        self.traces: Counter[str] = Counter()
        self.files: Counter[str] = Counter()
        self.argc: Counter[int] = Counter()
        self.args: list[dict[str, Counter[Any]]] = []
        self.ret: Counter[Any] = Counter()
        self.dur: list[int] = []
        self.seq: dict[str, Counter[tuple[str, ...]]] = {"auto": Counter(), "skip": Counter()}
        self.first: dict[tuple[str, tuple[str, ...]], Json] = {}
        self.bg: Counter[str] = Counter()
        self.pol: Counter[str] = Counter()


class _Trace:
    """One trace file being read: its name and pace, the other threads' primitives per command
    execution (trace --bg) and the examples waiting for them."""

    def __init__(self, name: str, pace: str, strings: bool) -> None:
        self.name = name
        self.pace = pace
        self.strings = strings
        self.during: dict[int, list[Json]] = defaultdict(list)
        self.wanted: dict[int, Json] = {}  # seq -> an example waiting for its other-thread primitives

    def command(self, e: Json, a: _Acc, lineno: int) -> None:
        """One scenario command execution added to its accumulator."""
        pace, name = self.pace, self.name
        a.n[pace] += 1
        a.traces[name] += 1
        a.files[jsonout.text(e["file"])] += 1
        a.argc[jsonout.integer(e["argc"])] += 1
        args = jsonout.items(e["args"])
        for i, v in enumerate(args):
            while len(a.args) <= i:
                a.args.append({"strings": Counter(), "numbers": Counter()})
            if isinstance(v, dict):
                a.args[i]["strings"][v["s"]] += 1
            else:
                a.args[i]["numbers"][v] += 1
        if "ret" in e:
            a.ret[e["ret"]] += 1
        duration = jsonout.integer(e["t1"]) - jsonout.integer(e["t0"])
        if pace == "auto":
            a.dur.append(duration)
            a.bg.update({k: jsonout.integer(v) for k, v in jsonout.obj(e.get("bg", {})).items()})
        ops = jsonout.objs(e["ops"])
        _polled(ops, a.pol)
        for k, v in jsonout.obj(e.get("poll", {})).items():
            a.pol[k] += jsonout.integer(v)
        sal = salient(ops)
        sig = tuple(jsonout.text(o["n"]) for o in sal)
        a.seq[pace][sig] += 1
        if (pace, sig) not in a.first:
            ex: Json = {
                "trace": name,
                "line": lineno,
                "file": e["file"],
                "off": e["off"],
                "seq": e["seq"],
                "args": list[JsonValue](_arg(x, self.strings) for x in args),
                "ret": e.get("ret"),
                "duration_ms": duration,
                "frames": jsonout.integer(e["f1"]) - jsonout.integer(e["f0"]),
                "primitives": list[JsonValue](_op_text(o, self.strings) for o in sal),
                "other_threads": [],
            }
            a.first[(pace, sig)] = ex
            self.wanted[jsonout.integer(e["seq"])] = ex

    def finish(self) -> None:
        """The examples get the other threads' primitives of their execution."""
        for seq, ex in self.wanted.items():
            ex["other_threads"] = list[JsonValue](
                f"T{o['tid']} {_op_text(o if o['ev'] == 'op' else {'cyc': o['ops'], 'x': o['x']}, self.strings)}"
                for o in self.during.get(seq, [])[:60]
            )


def _read_trace(path: Path, tr: _Trace, acc: dict[int, _Acc]) -> None:
    with path.open(encoding="utf-8", errors="replace") as f:  # (a run still writing may end mid-character)
        for lineno, line in enumerate(f, 1):
            if not line.endswith("\n"):
                continue  # (a line without its newline: a run still writing, or cut off)
            m = _EV.match(line)
            kind = m.group(1) if m else None
            if kind in ("op", "cyc"):
                if kind == "op" and any(f'"n":"{n}"' in line for n in POLLING):
                    continue  # the other threads' polling (a --bg trace is mostly that): not read
                e = json.loads(line)
                d = e.get("during")
                if d is not None and len(tr.during[d]) < BG_KEEP:
                    tr.during[d].append(e)
                continue
            if kind != "cmd":
                continue
            e = json.loads(line)
            if not e.get("file") or name_hash(str(e.get("from", ""))) != DRIVER:
                continue
            tr.command(e, acc[int(e["token"], 16)], lineno)
    tr.finish()


def _args_row(a: _Acc, strings: bool) -> list[JsonValue]:
    out: list[JsonValue] = []
    for i, s in enumerate(a.args):
        nums = s["numbers"]
        numbers: Json = {str(k): v for k, v in nums.most_common(NUMBERS)}
        out.append(
            {
                "index": i + 1,
                "strings": sum(s["strings"].values()),
                "distinct_strings": len(s["strings"]),
                "string_samples": list[JsonValue](shown(x) for x, _ in s["strings"].most_common(5)) if strings else [],
                "numbers": numbers,
                "distinct_numbers": len(nums),
                "min": min(nums) if nums else None,
                "max": max(nums) if nums else None,
            }
        )
    return out


def _executed(row: Json, a: _Acc, strings: bool) -> None:
    """The traced facts of one executed command added to its row."""
    row["traces"] = as_json(dict(a.traces.most_common()))
    row["scenes"] = as_json(dict(a.files.most_common()))
    row["argc"] = as_json({str(k): v for k, v in a.argc.items()})
    row["args"] = _args_row(a, strings)
    if a.ret:
        row["results"] = as_json({str(k): v for k, v in a.ret.most_common(NUMBERS)})
    if a.dur:
        d = sorted(a.dur)
        row["duration_ms_auto"] = {"n": len(d), "min": d[0], "median": d[len(d) // 2], "max": d[-1]}
    sequences: list[JsonValue] = []
    for pace in ("auto", "skip"):
        for sig, n in a.seq[pace].most_common(EXAMPLES):
            sequences.append(
                {
                    "pace": pace,
                    "executions": n,
                    "distinct_sequences": len(a.seq[pace]),
                    "example": a.first[(pace, sig)],
                }
            )
    row["sequences"] = sequences
    row["other_threads_auto"] = as_json({k: v for k, v in a.bg.most_common(16) if k not in POLLING})
    row["polling"] = as_json(dict(a.pol.most_common()))


def gather(
    trace_paths: list[Path],
    census: Json,
    root: Path | None = None,
    top: int | None = None,
    strings: bool = True,
    programs: Path | None = None,
) -> list[Json]:
    acc: dict[int, _Acc] = defaultdict(_Acc)
    for tp in trace_paths:
        path = Path(tp)
        name = path.relative_to(root).as_posix() if root and path.is_relative_to(root) else str(path)
        _read_trace(path, _Trace(name, trace_pace(path), strings), acc)
    hand = handlers(programs) if programs else {}
    rows: list[Json] = []
    for c in jsonout.objs(census["commands"])[:top]:
        tok = int(jsonout.text(c["token"]), 16)
        found = acc.get(tok)
        row: Json = {
            "token": c["token"],
            "name": c["name"],
            "module": c["module"],
            "calls_in_game": c["count"],
            "files_in_game": c["files"],
            "table_args": c["table_args"],
            "result": c["result"],
            "params": c["params"],
            "handler": hand.get(tok),
            "executions": sum(found.n.values()) if found else 0,
            "executions_by_pace": as_json(dict(found.n)) if found else {},
        }
        if found:
            _executed(row, found, strings)
        rows.append(row)
    return rows


def render(rows: list[Json], traces: list[str]) -> str:
    md = [
        "# Scenario commands: evidence from reference-player traces and handlers",
        "",
        f"Traces ({len(traces)}): " + ", ".join(f"`{t}`" for t in traces),
        "",
        "Per command: the executions traced (dispatched by the scenario driver) by pace, argument shapes, "
        "results, and the engine primitives of its handler (polling taken out, runs folded; arguments of the first "
        "execution, cited as trace:line); the handler the dispatch table names (program:line) and the primitives it "
        "reaches.",
        "",
    ]
    for r in rows:
        md.append(
            f"## {r['token']} {r['name']} ({r['module']}) - {r['calls_in_game']} calls in {r['files_in_game']} files; "
            f"{r['executions']} traced {r['executions_by_pace']}"
        )
        md.append("")
        if r.get("handler"):
            h = jsonout.obj(r["handler"])
            prims = ", ".join(jsonout.text(x) for x in jsonout.items(h["primitives"]))
            reach = ", ".join(jsonout.text(x) for x in jsonout.items(h["reachable_primitives"]))
            md.append(
                f"- handler: `{h['program']}:{h['line']}` {h['function']} ({h['lines']} lines; "
                f"{h['reachable_functions']} functions reached); primitives: {prims or '-'}; "
                f"reachable: {reach or '-'}"
            )
        if r["params"]:
            params = " | ".join(jsonout.text(x) for x in jsonout.items(r["params"]))
            md.append(f"- parameter names (the handler's checks): {params}")
        if not r["executions"]:
            md += ["- not executed in these traces", ""]
            continue
        md.append(
            f"- scenes: {len(jsonout.obj(r['scenes']))}; argc: {r['argc']}"
            + (f"; duration ms (auto): {r['duration_ms_auto']}" if r.get("duration_ms_auto") else "")
        )
        for s in jsonout.objs(r["args"]):
            md.append(
                f"- arg {s['index']}: {s['strings']} strings ({s['distinct_strings']} distinct) {s['string_samples']}; "
                f"numbers {s['numbers']} ({s['distinct_numbers']} distinct, {s['min']}..{s['max']})"
            )
        if r.get("results"):
            md.append(f"- results: {r['results']}")
        if r.get("other_threads_auto"):
            md.append(f"- other threads meanwhile (auto): {r['other_threads_auto']}")
        for s in jsonout.objs(r["sequences"]):
            ex = jsonout.obj(s["example"])
            primitives = jsonout.items(ex["primitives"])
            md.append(
                f"- {s['pace']} {s['executions']}x (of {s['distinct_sequences']} sequences), "
                f"e.g. `{ex['trace']}:{ex['line']}` {ex['file']}:{ex['off']} args {ex['args']}"
                + (f" -> {ex['ret']}" if ex["ret"] is not None else "")
                + f" ({ex['duration_ms']} ms, {ex['frames']} frames):"
            )
            for p in primitives[:40]:
                md.append(f"    - `{p}`")
            if len(primitives) > 40:
                md.append(f"    - ... {len(primitives) - 40} more")
            if ex["other_threads"]:
                md.append("  - other threads meanwhile (first 60):")
                for p in jsonout.items(ex["other_threads"]):
                    md.append(f"    - `{p}`")
        md.append("")
    return "\n".join(md)


def run_evidence(
    trace_paths: list[Path], census_path: Path, out: Path, top: int | None = None, root: Path | None = None
) -> list[Json]:
    census_path = Path(census_path)
    census = jsonout.obj(json.loads(census_path.read_text(encoding="utf-8")))
    # the census's folder of the system programs: the one named as their archive (the profile's SYSTEM_PROGRAMS)
    folders = sorted((census_path.parent / "programs").glob("*/"))
    programs = next((p for p in folders if name_hash(p.name + ".arc") == rule.SYSTEM_PROGRAMS), None)
    rows = gather(trace_paths, census, root=root, top=top, programs=programs)
    names = [str(Path(p).relative_to(root)) if root and Path(p).is_relative_to(root) else str(p) for p in trace_paths]
    out.mkdir(parents=True, exist_ok=True)
    (out / "evidence.json").write_text(
        json.dumps({"traces": names, "commands": rows}, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (out / "evidence.md").write_text(render(rows, names), encoding="utf-8")
    return rows
