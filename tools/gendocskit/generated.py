# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The documents of docs/generated/ and the ADR index (docs/design/generated-docs.md section 1), each
rendered from its source: the specs, the Stage 0 result files, the pins, style.md's rule tables, the
invariants and their tests, the decision records' first lines."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import results
from lintkit.doc_rules import R_CITE
from speckit import layout, validate
from speckit.emit_md import banner, table
from speckit.model import Specs, render
from speckit.ops import bytecode as load_bytecode

from . import design
from .blocks import shown
from .trace import Row

TextOf = Callable[[str], str | None]
DERIVE_INPUT = re.compile(r'"r:([a-z0-9]+(?:_\d{8}_\d{6})?):([A-Za-z0-9_.\-]+)"')


def _doc(title: str, source: str, intro: list[str], body: list[str]) -> str:
    return "\n".join([*banner(title, source, "gendocs"), *intro, "", *body]) + "\n"


def modules_md(specs: Specs) -> str:
    doc = specs["modules"].doc
    rt = doc["runtime"]
    rows = [
        [
            f"`{n}`",
            m["layer"],
            ", ".join(m["deps"]) or "—",
            ", ".join(m["threads"]),
            m.get("ram_bytes"),
            ", ".join(m["adr"]),
        ]
        for n, m in rt.items()
    ]
    graph = ["```mermaid", "graph TD"] + [f"  {n} --> {d}" for n, m in rt.items() for d in m["deps"]] + ["```"]
    conv = [
        [f"`{n}`", render(c["doc"]), ", ".join(c.get("deps", [])) or "—", ", ".join(c["adr"])]
        for n, c in doc["converter"].items()
    ]
    tools = [[f"`{t['path']}`", render(t["doc"]), t["licence"], ", ".join(t["adr"])] for t in doc["tools"].values()]
    body = ["## Runtime modules", "", *table(["Module", "Layer", "Deps", "Threads", "RAM bytes", "ADR"], rows)]
    body += ["", "## Include graph", "", *graph, "", "## Layers", "", design.layers(specs), "", "## Threads", ""]
    body += [design.threads(specs), "", "## RAM budget", "", design.ram_budget(specs), "", "## Converter packages", ""]
    body += [*table(["Package", "Responsibility", "Deps", "ADR"], conv), "", "## Repository tools", ""]
    body += table(["Path", "What", "Licence", "ADR"], tools)
    return _doc("Modules", "spec/modules.toml", ["The module manifest as tables (architecture.md explains it)."], body)


def _operands(op: Any) -> str:
    def one(o: Any) -> str:
        return f"{o.name}: {o.type}" + (
            f"[{o.count}]" if o.kind == "list" else f" ({o.ref})" if o.kind == "asset" else ""
        )

    return ", ".join(one(o) for o in op.operands) or "—"


def bytecode_md(specs: Specs) -> str:
    bc, _ = load_bytecode(specs)
    doc = specs["bytecode"].doc
    ops = [
        [
            f"`{o.code:#04x}`",
            f"`{o.name}`",
            o.waits,
            "yes" if o.resumable else "",
            o.staged,
            o.draws,
            _operands(o),
            o.adr,
            render(o.doc),
        ]
        for o in bc.ops
    ]
    body = [
        "## Ops",
        "",
        *table(["Code", "Op", "Waits", "Resumable", "Staged", "Draws", "Operands", "ADR", "Meaning"], ops),
    ]
    types = [[f"`{n}`", t["word"], t.get("range", ""), render(t.get("doc", ""))] for n, t in doc["types"].items()]
    body += ["", "## Operand types", "", *table(["Type", "Word", "Range", "Meaning"], types)]
    groups = [[f"`{n}`", ", ".join(f"`{c}`" for c in v)] for n, v in bc.groups.items()]
    body += ["", "## Asset operand classes", "", *table(["Group (`class`)", "Pack classes"], groups)]
    sets = [[f"`{n}`", "enum", ", ".join(f"{k} = {v:#x}" for k, v in m.items())] for n, m in bc.enums.items()]
    sets += [[f"`{n}`", "flags", ", ".join(f"{k} = {v:#x}" for k, v in m.items())] for n, m in bc.flags.items()]
    body += ["", "## Enums and flags", "", *table(["Name", "Kind", "Values"], sets)]
    body += ["", "## Limits", "", *table(["Limit", "Value"], [[f"`{k}`", v] for k, v in bc.limits.items()])]
    return _doc(
        "Bytecode", "spec/bytecode.toml", ["The ops of the meaning-level script language (ADR-0002, ADR-0045)."], body
    )


def _coverage_rows(specs: Specs) -> list[tuple[str, list[Any]]]:
    rows = []
    for c in specs["bgi-coverage"].doc.get("command", []):
        what = (
            ", ".join(f"`{o}`" for o in c.get("ops", [])) if c.get("decision") == "op" else render(c.get("reason", ""))
        )
        rows.append(
            (c["token"], [f"`{c['token']}`", c.get("name", ""), c.get("decision", ""), what, c.get("blocks", "")])
        )
    return rows


def coverage_md(specs: Specs) -> str:
    body = table(["Token", "Name", "Decision", "Ops or reason", "Blocks"], [r for _, r in _coverage_rows(specs)])
    intro = [
        "Every census command and what it becomes (call counts are game-derived: data-check writes them",
        "outside the repository).",
    ]
    return _doc("BGI coverage", "spec/bgi-coverage.toml", intro, body)


def coverage_counts_md(specs: Specs, commands: dict[str, dict[str, Any]]) -> str:
    """The coverage map with the census's call counts (commands.json of the JP copy, game-derived:
    written by data-check outside the repository, docs/design/generated-docs.md section 1)."""
    rows = []
    for token, row in _coverage_rows(specs):
        c = commands.get(token, {})
        rows.append([*row, c.get("calls_in_game", "?"), c.get("files_in_game", "?")])
    body = table(["Token", "Name", "Decision", "Ops or reason", "Blocks", "Calls", "Files"], rows)
    intro = ["Every census command, what it becomes and how often the JP copy calls it (commands.json)."]
    return _doc("BGI coverage with call counts", "spec/bgi-coverage.toml + commands.json", intro, body)


def formats_md(specs: Specs) -> str:
    structs, _ = layout.structs(specs)
    body: list[str] = []
    for s in structs:
        rows = [
            [f"`{f.name}`", f"{f.scalar}[{f.count}]" if f.is_array else f.scalar, f.offset, f.size, render(f.doc)]
            for f in s.fields
        ]
        body += [
            f"## `{s.name}` ({s.size} bytes)",
            "",
            *table(["Field", "Type", "Offset", "Bytes", "Meaning"], rows),
            "",
        ]
    return _doc("Binary formats", "spec/formats.toml", ["Little-endian, naturally aligned; pads are zero."], body)


def vram_md(specs: Specs) -> str:
    _, allocs, _ = layout.vram(specs)
    rows = [[a.name, a.region, a.at, shown(a.bytes), a.lives] for a in allocs]
    body = ["## Regions", "", design.vram(specs), "", "## Allocations", ""]
    body += table(["Allocation", "Region", "At", "Bytes", "Lives"], rows)
    return _doc(
        "VRAM map", "spec/vram.toml", ["One static allocation (ADR-0042); INV-MEM-2 is checked by T-SPEC."], body
    )


def errors_md(specs: Specs) -> str:
    errs, _, _ = validate.errors(specs)
    rows = [
        [f"`{e.name}`", f"{e.code} (`-{-e.code:#06x}`)", e.family, e.severity, render(e.message) or "—", render(e.hint)]
        for e in errs
    ]
    body = table(["Error", "Code", "Family", "Severity", "Message", "Hint"], rows)
    return _doc("Error codes", "spec/errors.toml", ["us_err_t values (ADR-0053)."], body)


def tools_md(root: Path) -> str:
    lock = tomllib.loads((root / "converter" / "uv.lock").read_text(encoding="utf-8"))
    py = tomllib.loads((root / "converter" / "pyproject.toml").read_text(encoding="utf-8"))
    wanted = [re.split(r"[=<>\[ ]", d)[0] for d in py["project"]["dependencies"] + py["dependency-groups"]["dev"]]
    locked = {p["name"]: p["version"] for p in lock.get("package", [])}
    rows = [[f"`{n}`", locked.get(n, "?"), "`converter/uv.lock`"] for n in sorted(wanted)]
    ver = tomllib.loads((root / "tools" / "versions.toml").read_text(encoding="utf-8"))
    for sec, keys in ver.items():
        if sec == "meta":
            continue
        for k, v in keys.items():
            if k not in ("url", "repo", "sha256", "prefix"):
                rows.append([f"`{sec}.{k}`", v, "`tools/versions.toml`"])
    rows.append(
        [
            "Python",
            (root / "converter" / ".python-version").read_text(encoding="utf-8").strip(),
            "`converter/.python-version`",
        ]
    )
    body = table(["Tool", "Version", "Pinned in"], rows)
    return _doc(
        "Tool versions",
        "converter/uv.lock, tools/versions.toml",
        ["Every pin of the repository (style.md section 1)."],
        body,
    )


def measurements_md(root: Path, files: list[str], text_of: TextOf) -> str:
    res = results.load_all(root / "bench" / "results")
    cited: dict[tuple[str, str], set[str]] = {}
    for f in files:
        if not f.endswith((".md", ".toml")) or f.startswith("docs/generated/"):
            continue
        for m in R_CITE.finditer(text_of(f) or ""):
            cited.setdefault((m.group(1), m.group(2)), set()).add(f)
        if f.startswith("spec/"):  # the inputs of derived values: `"r:<file>:<key>"`
            for m in DERIVE_INPUT.finditer(text_of(f) or ""):
                cited.setdefault((m.group(1), m.group(2)), set()).add(f)
    rows = []
    for (stem, key), where in sorted(cited.items()):
        rf = res.get(stem)
        if rf is None or not rf.values(key):
            continue
        rows.append(
            [f"`{key}`", rf.get(key), f"`{rf.path.relative_to(root)}:{rf.line_of(key)}`", ", ".join(sorted(where))]
        )
    body = table(["Key", "Value", "Result file", "Cited in"], rows)
    intro = ["Every hardware result key the repository cites: Stage 0's and Check 3's result files."]
    return _doc("Measurements", "bench/results/*/*.txt", intro, body)


def rules_md(style: str) -> str:
    rows = []
    section = ""
    for line in style.split("\n"):
        if line.startswith("## "):
            section = line[3:]
        m = re.match(r"^\| (?:<a id=\"[^\"]+\"></a>)?([A-Z]-[A-Z0-9]+-?\d*|S-\d+) \| (.*) \|$", line)
        if m:
            cols = [c.strip() for c in m.group(2).split(" | ")]
            rows.append([m.group(1), section, cols[-1] if cols else ""])
    body = table(["Rule", "Section", "Check"], rows)
    return _doc("Rules", "docs/design/style.md", ["Every style rule and the check that enforces it."], body)


def invariants_md(rows: list[Row]) -> str:
    out = [
        [r.inv, f"`{r.owner}`", f"`{r.path}`" if r.path else "—", ", ".join(f"`{t}`" for t in r.tests) or "—", r.status]
        for r in rows
    ]
    body = table(["Invariant", "Owner", "Owner path", "Tests naming it", "Status"], out)
    intro = ["T-TRACE-INV: an invariant whose owner exists must be named by a test; a test may name only existing IDs."]
    return _doc("Invariant traceability", "docs/design/invariants.md and the tests", intro, body)


ADR_INTRO = [
    "One file per decision: context, options, decision, reason, and what would make us revisit it.",
    "Decision records carry no measured numbers (PLAN.md «журнал решений, без цифр»; rule D-ADR-1): the",
    "figures live, cited, in the design documents they point to. This index is generated by",
    '`tools/gendocs.py` from each file\'s first lines (`generated-docs.md`). "Pending Check 3 item N" means',
    "the mechanism is fixed and the measurement selects the branch named in the design (`../check3.md`).",
]


def adr_index(adrs: dict[str, str]) -> str:
    rows = []
    for path, text in sorted(adrs.items()):
        name = path.rsplit("/", 1)[-1]
        title = re.search(r"^# ADR-\d{4}: (.*)$", text, re.M)
        front = re.search(r"^Status: (.*?) · Date: [\d-]+ · Governs: (.*?)(?: · Invariants: .*)?$", text, re.M)
        rows.append(
            [
                f"[{name[:4]}]({name})",
                title.group(1) if title else "?",
                front.group(1) if front else "?",
                front.group(2) if front else "?",
            ]
        )
    body = "\n".join(table(["ADR", "Decision", "Status", "Governs"], rows))
    spdx = "SPDX-" + "License-Identifier"
    head = [f"<!-- {spdx}: MIT -->", "<!-- Copyright (c) 2026 The Utsusemi Authors -->"]
    head.append("<!-- GENERATED by tools/gendocs.py from docs/design/adr/*.md - do not edit (G-GEN-1) -->")
    return "\n".join([*head, "", "# Decision records (ADR)", "", *ADR_INTRO, "", body]) + "\n"
