# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The converter README's command tables (block `cli`), rendered from the command line parser
(reconciliation.md R-19: the former docs.py of the converter's Stage 1 package) and the JSON schemas of
spec/schemas/cli/ (R-18): each command with its one-line help, its synopsis, a table of its arguments and
options, and the fields of the `result` its --json document carries. A default inside the repository
prints relative to its root and one under the home directory as `~/...`: no generated file holds an
absolute path of the machine that ran the generator (the gate passes in any checkout)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

WIDTH = 104
ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / "spec" / "schemas" / "cli"


def _shown_default(d: object) -> object:
    if isinstance(d, Path):
        d = str(d)
    if not isinstance(d, str) or not d.startswith("/"):
        return d
    p = Path(d)
    if p == ROOT or ROOT in p.parents:
        return p.relative_to(ROOT).as_posix() or "."
    home = Path.home()
    if home in p.parents:
        return "~/" + p.relative_to(home).as_posix()
    return d


def _metavar(a: argparse.Action) -> str:
    if a.metavar is not None:
        return " ".join(a.metavar) if isinstance(a.metavar, tuple) else a.metavar
    return a.dest.upper()


def _form(a: argparse.Action) -> str:
    """How an argument is written: `--opt VALUE`, `--flag`, `<name>`."""
    if not a.option_strings:
        return f"<{_metavar(a) if a.metavar else a.dest}>" + ("..." if a.nargs in ("*", "+") else "")
    opt = max(a.option_strings, key=len)
    return opt if a.nargs == 0 else f"{opt} {_metavar(a)}"


def _synopsis(prog: str, name: str, sp: argparse.ArgumentParser) -> list[str]:
    parts = []
    groups = {id(a): g for g in sp._mutually_exclusive_groups for a in g._group_actions}
    seen: set[int] = set()
    for a in sp._actions:
        if isinstance(a, argparse._HelpAction):
            continue
        g = groups.get(id(a))
        if g is not None:
            if id(g) not in seen:
                seen.add(id(g))
                inner = " | ".join(_form(x) for x in g._group_actions)
                parts.append(f"({inner})" if g.required else f"[{inner}]")
            continue
        f = _form(a) + ("..." if a.option_strings and isinstance(a, argparse._AppendAction) else "")
        parts.append(f if (a.required or not a.option_strings) and a.nargs != "*" else f"[{f}]")
    lines, cur = [], f"uv run {prog} {name}"
    indent = " " * len(f"uv run {prog} {name} ")
    for part in parts:
        if len(cur) + 1 + len(part) > WIDTH - 4:
            lines.append(cur)
            cur = indent + part
        else:
            cur += " " + part
    return [*lines, cur]


def _type(node: dict[str, Any], defs: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """(the type as the table shows it, the node with a common.json reference resolved)."""
    ref = node.get("$ref", "")
    if ref.startswith("common.json#/$defs/"):
        node = {**defs[ref.rsplit("/", 1)[1]], **{k: v for k, v in node.items() if k != "$ref"}}
    if "enum" in node:
        return " / ".join("null" if v is None else f"`{v}`" for v in node["enum"]), node
    t = node.get("type", "any")
    shown = " or ".join(t) if isinstance(t, list) else t
    if node.get("minimum") == 0 and shown == "integer":
        shown = "count"
    return shown, node


def _fields(node: dict[str, Any], defs: dict[str, Any], prefix: str = "") -> list[tuple[str, str, str]]:
    """(dotted field, type, meaning) of every field under an object schema, depth first."""
    out = []
    for name, raw in node.get("properties", {}).items():
        shown, sub = _type(raw, defs)
        key = f"{prefix}{name}"
        if shown == "array" and isinstance(sub.get("items"), dict) and sub["items"].get("properties"):
            out.append((key + "[]", "array of objects", sub.get("description", "")))
            out += _fields(sub["items"], defs, key + "[].")
        elif sub.get("properties") or (shown.startswith("object") and sub.get("properties") is not None):
            out.append((key, shown, sub.get("description", "")))
            out += _fields(sub, defs, key + ".")
        else:
            if shown == "array" and isinstance(sub.get("items"), dict):
                shown = f"array of {_type(sub['items'], defs)[0]}"
            if shown == "object" and isinstance(sub.get("additionalProperties"), dict):
                shown = f"object of {_type(sub['additionalProperties'], defs)[0]}"
            out.append((key, shown, sub.get("description", "")))
    return out


def json_block(name: str) -> list[str]:
    """The `result` fields of a command's --json document, from spec/schemas/cli/<name>.json."""
    schema = json.loads((SCHEMAS / f"{name}.json").read_text(encoding="utf-8"))
    defs = json.loads((SCHEMAS / "common.json").read_text(encoding="utf-8"))["$defs"]
    result = schema["properties"]["result"]
    md = ["", f"`--json`: {schema['description']} The `result` (`spec/schemas/cli/{name}.json`):", ""]
    md += ["| field | type | meaning |", "|---|---|---|"]
    md += [f"| `{k}` | {t} | {d.replace('|', '/')} |" for k, t, d in _fields(result, defs)]
    return md


def render(parser: argparse.ArgumentParser, prog: str) -> str:
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    helps = {c.dest: c.help for c in sub._choices_actions}
    md = [""]
    for name, sp in sub.choices.items():
        md += [f"### `{prog} {name}`", "", (helps.get(name) or "").rstrip(".") + ".", ""]
        md += ["    " + line for line in _synopsis(prog, name, sp)]
        rows = [a for a in sp._actions if not isinstance(a, argparse._HelpAction)]
        if rows:
            md += ["", "| argument | meaning | default |", "|---|---|---|"]
            for a in rows:
                d = _shown_default(a.default)
                show = "" if d in (None, False, argparse.SUPPRESS) or a.required else f"`{d}`"
                md.append(f"| `{_form(a)}` | {(a.help or '').replace('|', '/')} | {show} |")
        if (SCHEMAS / f"{name}.json").is_file():
            md += json_block(name)
        md.append("")
    return "\n".join(md)


def converter_cli() -> str:
    """The block of converter/README.md."""
    from utsusemi.cli import build_parser

    return render(build_parser(), "utsusemi")
