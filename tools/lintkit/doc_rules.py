# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Checks of the documentation: citations and uncited numbers (D-FACT-1), decision records (G-WHY-1,
A-ADR-1, D-ADR-1) and intra-repository links (D-LINK-1) (docs/design/style.md section 7)."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path, PurePosixPath
from typing import Any

import results

from . import units
from .core import LintError, View, Violation, digit_name, line_of, load_toml, manifest

# ---- markdown text with what the checks must not read blanked -------------------------------------------


def _blank(m: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", m.group(0))


FENCE = re.compile(r"^```.*?^```", re.S | re.M)
SPAN = re.compile(r"`[^`\n]*(?:\n[^`\n]+)*?`")  # an inline code span may wrap within its paragraph
COMMENT = re.compile(r"<!--.*?-->", re.S)
GENBLOCK = re.compile(r"<!-- gen:([\w.:-]+) -->.*?<!-- /gen:\1 -->", re.S)


def without_code(text: str) -> str:
    for rx in (FENCE, GENBLOCK, COMMENT, SPAN):
        text = rx.sub(_blank, text)
    return text


# ---- cite: D-FACT-1 ---------------------------------------------------------------------------------------

R_CITE = re.compile(r"(?<![\w.:-])r:([a-z0-9]+(?:_\d{8}_\d{6})?):([A-Za-z0-9_.\-]+)=([^\]\s,;)]+)")
S1_CITE = re.compile(r"\[s1:((?:[^\[\]]|\[\d+\])*)\]")  # a field may index a list: [n]
S1_FIELD = r"#[A-Za-z0-9_./+:\-\[\]]+(?:=[^,\]]+)?"
S1_SYNTAX = re.compile(
    r"^(?P<path>[A-Za-z0-9_./\-]+\.(?:json|jsonl|csv|md|txt|log))(?P<rest>(?:"
    + S1_FIELD
    + r")(?:,"
    + S1_FIELD
    + r")*| «[^»]+»)?$"
)
BRACKET = re.compile(r"\[(?:r|s1|s|d):(?:[^\[\]]|\[[^\[\]]*\])*\]")
# [s:<spec stem>:<dotted.path>=<value>]: a value of spec/<stem>.toml (a path part may index a list: name[2])
S_CITE = re.compile(r"(?<![\w.:-])s:([a-z0-9-]+):([A-Za-z0-9_.\-\[\]]+)=([^\]\s,;)]+)")
QUOTE = re.compile(r"«[^»]*»")
LINK_TARGET = re.compile(r"\]\([^)]*\)")
UNIT = (
    "(?:ms|\u00b5s|us|ns|s|Hz|kHz|MHz|KiB|MiB|GiB|KB|MB|GB|B|px|fps|x|\u00d7|%|bits?|bytes?|kbit/s|Mbit/s|MiB/s|KiB/s)"
)
# D-FACT-1's structure numbers: a stage, step, item, check, option, question, section... number. A
# singular word takes one number (`pass 8`, `Stage 0`); a plural one only an enumeration of them
# (`stages 0\u20134`, `layers 0, 2\u20134`, `items 3 and 4`): "passes 1024 samples" is a quantity. A
# structure number has at most two digits (a section may add `.n`).
_STRUCT_WORDS = (
    "stage|step|item|check|option|question|branch|wave|part|layer|section|phase|pass|protocol|finding|"
    "version|table|row|risk|exit status|exit code|exit|"
    "\u044d\u0442\u0430\u043f[\u0430-\u044f]*|\u043f\u0443\u043d\u043a\u0442[\u0430-\u044f]*"  # Russian: stage, item
    "|\u0432\u043e\u043b\u043d[\u0430-\u044f]*"  # wave
)
STRUCTURE = re.compile(
    r"(?:(§)|\b(" + _STRUCT_WORDS + r")(e?s)?)\s*((?:\d{1,2}(?:\.\d+)*[A-Za-z]?\s*(?:[\u2013,/-]|and|or)\s*)*)$", re.I
)
_ENUM_NEXT = re.compile(r"^[A-Za-z]?\s*(?:[\u2013,/-]|and\b|or\b)\s*\d")
PIXEL_FORMATS = {"8888", "5650", "5551", "4444"}  # GE pixel format names (identifiers)
# a decimal after a capitalised word is a version only for these real versions (D-FACT-1 identifiers)
VERSIONS = re.compile(r"\b(?:OFL|Exception|Python|Make|GNU Make|MPEG|H|ADR|MP3|Layer|C|PSPSDK|GPL|LGPL)[- ]?$")
NUMBER = re.compile(r"(?<![\w])(?<![\w]\.)\d+(?:[.,]\d+)*")  # not the digits after a decimal point; after `..` yes
WORDCHARS = "_-.:/\u00d7+%"


def doc_scope(path: str, man: dict[str, Any]) -> bool:
    """Prose the uncited-number detector reads: the design (the owner's overview included: its numbers
    are generated or cited like any other, audit 34 #5), AGENTS.md, and every module README."""
    if path.startswith("docs/design/analysis/"):
        return False  # the primary fact notes of the analysis step (L-CR-1), a record like the result files
    if path.startswith("docs/design/") and path.endswith(".md"):
        return True
    if path.startswith("bench/") and path != "bench/README.md":
        return False  # the frozen Stage 0 record (docs/design/style.md, status); its README is a module README
    if path == "AGENTS.md":
        return True
    from .repo_rules import module_dirs

    return any(path == d + "README.md" for d in module_dirs(man))


def _prose_lines(text: str) -> list[str]:
    t = without_code(text)
    for rx in (BRACKET, QUOTE, LINK_TARGET):
        t = rx.sub(_blank, t)
    return t.split("\n")


def _word(line: str, s: int, e: int) -> tuple[str, str, str]:
    ws, we = s, e
    while ws > 0 and (line[ws - 1].isalnum() or line[ws - 1] in WORDCHARS):
        ws -= 1
    while we < len(line) and (line[we].isalnum() or line[we] in WORDCHARS):
        we += 1
    return line[ws:s], line[e:we].rstrip(".:,;"), line[:ws]


# numbers joined into one group (a formula): 1280\u00d7960, 333/333/166, 2.0\u20135.9, 4 \u00d7 3, 2 097 152
_GROUP_GAP = re.compile(r"^(?:[\s\u00d7x*/\u2013\u2212\-+\u00b7\u2026~]|\.\.|\b(?:or|to|and|of)\b)*$")


def _pair(here: str, first: int, s: int, e: int) -> bool:
    """A bracketed tuple `(280, 300)` or set `{3, 5, 7}` is one group: commas join its numbers."""
    between = here[first:s]
    return here[first - 1 : first] in ("(", "{") and "," in between and not re.search(r"[)}\[]", between)


def _covered(here: str, nums: list[tuple[int, int]]) -> set[int]:
    """Start offsets of the numbers a citation covers: each run of citation brackets covers only the
    group of numbers immediately before it (numbers joined by \u00d7 / \u2013 \u2212 + are one group, a formula)."""
    return {s for _, starts in _covering(here, nums) for s in starts}


def _covering(here: str, nums: list[tuple[int, int]]) -> list[tuple[list[str], set[int]]]:
    """Each run of citation brackets with the start offsets of the numbers it covers."""
    groups: list[list[tuple[int, int]]] = []
    for s, e in nums:
        if groups and (_GROUP_GAP.match(here[groups[-1][-1][1] : s]) or _pair(here, groups[-1][0][0], s, e)):
            groups[-1].append((s, e))
        else:
            groups.append([(s, e)])
    out: list[tuple[list[str], set[int]]] = []
    last_run_end = -1
    for m in BRACKET.finditer(here):
        if last_run_end >= 0 and not here[last_run_end : m.start()].strip(" ,;"):
            last_run_end = m.end()
            out[-1][0].append(m.group(0))
            continue  # the same run of brackets
        # a citation covers nothing across a table cell, nor a group an earlier run stands after
        bound = max(here.rfind("|", 0, m.start()), last_run_end)
        before = [g for g in groups if g[-1][1] <= m.start() and g[0][0] > bound]
        out.append(([m.group(0)], {s for s, _ in before[-1]} if before else set()))
        last_run_end = m.end()
    return out


# a formula's own constants (0, 1, 2) beside an operator whose other side is a variable: 1 \u2212 t, z < 0, 2L+1
_OP = "[-+=<>/*\u2212\u00d7\u00b7\u2264\u2265]"
_VAR = "(?:[A-Za-z\u0391-\u03c9](?![A-Za-z])|[)\\]])"
_FORMULA_LEFT = re.compile(_VAR + r"\s*" + _OP + r"\s*$")
_FORMULA_RIGHT = re.compile(r"^\s*" + _OP + r"\s*(?<![A-Za-z])[A-Za-z\u0391-\u03c9(](?![A-Za-z]{2})")


_COEFFICIENT = re.compile(r"^[A-Za-z\u0391-\u03c9](?![A-Za-z])")  # 2L, 2W: a constant times a variable
_CALL_RIGHT = re.compile(r"^\s*" + _OP + r"\s*[a-z]+\(")  # 2\u00b7round(...)


def _formula_constant(line: str, m: re.Match[str]) -> bool:
    if m.group(0) not in ("0", "1", "2"):
        return False
    after = line[m.end() :]
    if re.match(r"-[A-Za-z]", after):
        return False  # a hyphenated word (1-px), not a minus
    return bool(
        _FORMULA_LEFT.search(line[: m.start()])
        or _FORMULA_RIGHT.match(after)
        or _COEFFICIENT.match(after)
        or _CALL_RIGHT.match(after)
    )


def _is_name(line: str, m: re.Match[str], pre: str, post: str) -> bool:
    """Part of a name or an identifier, not a quantity."""
    s, e, num = m.start(), m.end(), m.group(0)
    return bool(
        re.search(r"[A-Za-z]", pre)  # R1, MP3, H.264, x264, PSP-3000, ADR-0030
        or num in PIXEL_FORMATS  # a pixel format name
        or _list_marker(line, s, e)  # an item's own marker: (1), (2)
        or (post in ("A", "B") and line[e : e + 1] in ("A", "B"))  # a branch name: 6A, 6B (Check 3 item 6)
        or re.search(r"\bFNV-1a $", line[:s])  # the name of the hash: FNV-1a 64
        or re.match(r"(?:4:3|16:9)(?!\d)", line[s:])
        or re.search(r"(?<!\d)(?:4|16):$", line[:s])  # an aspect's name: 4:3, 16:9
        or re.match(r"1:1\b", line[s:])
        or re.search(r"(?<!\d)1:$", line[:s])  # the 1:1 class of a mapping (beside n:m)
        or (re.fullmatch(r"0\d{3}", num) and not post)  # an ADR number
        or re.fullmatch(r"\d{4}-\d{2}-\d{2}", pre + num + post)  # a date
        # a name that starts with digits: hexadecimal (0x351), an ordinal (3rd, 99th), a real name (3D) or a hash
        or bool(post and ((re.match(r"x[0-9A-Fa-f]", post) and num == "0") or digit_name(num + post)))
        or bool(re.match(r"(?:st|nd|rd|th)(?![A-Za-z])", post))
        or bool(re.search(r"\bO\($", line[:s]) and line[e : e + 1] == ")")  # a complexity class: O(1)
    )


def _list_marker(line: str, s: int, e: int) -> bool:
    """`(n)` that starts an item: at the line's start, after a list bullet, or after `:`, `;` or `,`."""
    if not (line[s - 1 : s] == "(" and line[e : e + 1] == ")" and e - s <= 2):
        return False
    return bool(re.search(r"(?:^|[:;,]|^\s*[-*])\s*$", line[: s - 1]) and re.match(r"\s+\S", line[e + 1 :]))


def _structure(before: str, line: str, m: re.Match[str]) -> bool:
    st = STRUCTURE.search(before)
    if not st or len(m.group(0).split(".")[0]) > 2:
        return False
    if st.group(1) or not st.group(3):  # \u00a7 or a singular word: one number
        return True
    # a plural word: the number is part of an enumeration (one before it, or one after it)
    return bool(st.group(4).strip()) or bool(_ENUM_NEXT.match(line[m.end() :]))


def _skippable(line: str, m: re.Match[str], prev: str = "") -> bool:
    """A number that is not a fact: a name or an identifier, a line reference, a version, a structure
    number, a formula's constant. `prev` is the previous prose line: a structure word may end it."""
    pre, post, before = _word(line, m.start(), m.end())
    if not re.search(r"[A-Za-z\u00a7]", before):
        before = prev.rstrip() + " " + before
    return bool(
        _is_name(line, m, pre, post)
        # a line reference: file.c:182, around :182, lines 709-763
        or pre.endswith(":")
        or re.search(r"\blines?\s*(?:\d+\s*[\u2013-]\s*)?$", before)
        # a version of a real name: OFL 1.1, Exception 3.1, Python >= 3.12
        or ("." in m.group(0) and VERSIONS.search(re.sub(r"\s*(?:>=|\u2265)?\s*$", "", before + pre)))
        or _structure(before + pre, line, m)
        or _formula_constant(line, m)
    )


def uncited(text: str) -> list[tuple[int, str]]:
    """(line, number) of every number in prose that is neither cited, generated, in code, an
    identifier, a date, nor a structure number (stage, item, section, list and table numbering)."""
    out = []
    for n, line, here, width, nums in _scan(text):
        cited = _covered(here, nums)
        out += [(n, line[s:e]) for s, e in nums if s < width and s not in cited]
    return out


def valueless_s1(text: str) -> list[tuple[int, str]]:
    """(line, citation) of every [s1:] that covers a number but states no value for a field (K6: a
    Stage 1 citation of a number is always checked against the outputs; a quote checks its text)."""
    out = []
    for n, _, here, width, nums in _scan(text):
        for brackets, starts in _covering(here, nums):
            if not any(s < width for s in starts):
                continue
            for b in brackets:
                if b.startswith("[s1:") and "\u00ab" not in b and re.search(r"#[^=,\]]+(?:,|\]$)", b):
                    out.append((n, b))
    return out


def _scan(text: str) -> list[tuple[int, str, str, int, list[tuple[int, int]]]]:
    """Per prose line: its number, the line, the line with its continuation, the line's width, and the
    (start, end) of every number on it that is not skippable."""
    out = []
    code_free = without_code(text).split("\n")
    prose = _prose_lines(text)
    for n, raw in enumerate(prose, 1):
        line = re.sub(r"^(\s*#+\s+)\d+(?:\.\d+)*\.?", lambda m: " " * len(m.group(0)), raw)  # heading numbers
        line = re.sub(r"^(\s*)\d+\.(?=\s)", lambda m: " " * len(m.group(0)), line)  # list numbers
        line = re.sub(r"^(\s*\|\s*)\d+(?=\s*\|)", lambda m: " " * len(m.group(0)), line)  # a row's own number
        table = line.lstrip().startswith("|")
        prev = prose[n - 2] if n > 1 and not table else ""
        # a sentence may continue on the next line of the paragraph, with its citation
        nxt = code_free[n] if n < len(code_free) and not table and code_free[n].strip() else ""
        here = code_free[n - 1] + (" " + nxt if nxt and not nxt.lstrip().startswith(("|", "#", "- ")) else "")
        width = len(code_free[n - 1])
        nums = [(m.start(), m.end()) for m in NUMBER.finditer(line) if not _skippable(line, m, prev)]
        if len(here) > width:  # the continuation's numbers block a citation from reaching back
            tail = here[width:]
            nums += [
                (width + m.start(), width + m.end()) for m in NUMBER.finditer(tail) if not _skippable(tail, m, line)
            ]
        out.append((n, line, here, width, nums))
    return out


# ---- a prose number equals its citation (D-FACT-1, the unit table of lintkit/units.py) ----------------------

# a prose number: thousands in groups of three after a space (2 097 152), a decimal, a hex literal
PROSE_NUMBER = re.compile(r"(?<![\w])(?<![\w]\.)(?:0x[0-9A-Fa-f]+|\d{1,3}(?:[ \u202f]\d{3})+(?![\d.])|\d+(?:\.\d+)?)")
S1_VALUES = re.compile(r"#([^=,\]]+)=([^,\]]+)")


def bracket_values(bracket: str) -> list[tuple[str, str]]:
    """(key, value) of every value a citation states: `[s:spec:path=a|b]`, `[r:file:key=v]`,
    `[s1:path#f=v,#g=w]`; none for `[d:...]` or a field without a value."""
    inner = bracket[1:-1]
    if inner.startswith("s1:"):
        return [(f, v) for f, v in S1_VALUES.findall(inner)]
    m = S_CITE.match(inner) or R_CITE.match(inner)
    if not m:
        return []
    return [(m.group(2), v) for v in m.group(3).split("|")]


def misquoted(text: str) -> list[tuple[int, str]]:
    """(line, reason) for every number group a citation run covers (the group the uncited-number
    detector counts as cited) whose values the run does not state, after the unit table:
    `60 of 72 [..=64]`, `140\u00d780 [..=144]`, `64 KiB [..chunk_bytes=131072]`."""
    out = []
    for n, _, here, width, nums in _scan(text):
        for brackets, starts in _covering(here, nums):
            values = [kv for b in brackets for kv in bracket_values(b)]
            if not values or not any(s < width for s in starts):
                continue
            toks = [m for m in PROSE_NUMBER.finditer(here) if m.start() in starts]
            group = [_shown_number(here, m) for m in toks]
            # a range or a list shares its last unit: 5.6\u20136.1 ms, 14.6 / 16.3 ms
            for i in range(len(group) - 2, -1, -1):
                if group[i][1] is None and _SHARED_UNIT.match(here[toks[i].end() : toks[i + 1].start()]):
                    group[i] = (group[i][0], group[i + 1][1], group[i][2])
            out += [(n, why) for why in _unshown(group, values)]
    return out


_SHARED_UNIT = re.compile(r"^\s*(?:[\u2013/-]|\.\.|to|or|and|,)\s*$")


def _shown_number(here: str, m: re.Match[str]) -> tuple[str, str | None, bool]:
    """A covered prose number: its text (signed), the unit after it, and whether it is approximate."""
    num = m.group(0)
    if re.search(r"(?:^|[\s(])[\u2212-]$", here[: m.start()]):
        num = "-" + num  # a negative value: \u221260 dB
    return num, units.prose_unit(here[m.end() :]), bool(re.search(r"[\u2248~]\s*$", here[: m.start()]))


def _unshown(group: list[tuple[str, str | None, bool]], values: list[tuple[str, str]]) -> list[str]:
    """Each cited value must be shown by its own number of the group, in any order (a formula's other
    numbers stand beside them: `512\u00d7272\u00d74 [..=512] [..=272]`, `8/3 of [..num=3] [..den=8]`); a value
    stated twice may be shown once (`44.1 kHz [..min=44100,..max=44100]`)."""
    if not group:
        return []
    used: set[int] = set()
    shown_values: dict[str, int] = {}
    for key, value in values:
        if value in shown_values:
            continue
        hit = next(
            (i for i, g in enumerate(group) if i not in used and units.shows(g[0], g[1], value, key, g[2])), None
        )
        if hit is None:
            shown = " ".join(f"{g[0]} {g[1]}" if g[1] else g[0] for g in group)
            return [f"the text says {shown}, its citation says {key}={value}"]
        used.add(hit)
        shown_values[value] = hit
    return []


def _s1_resolve(data_out: Path, path: str) -> Path:
    if path.startswith("../converter/"):  # the game profile: a Stage 1 output kept in the repository
        return results.ROOT / path[3:]
    return data_out / path


def _json_field(doc: Any, field: str) -> Any:
    node = doc
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", field):
        if part.startswith("["):
            node = node[int(part[1:-1])]
        elif isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, dict) and isinstance(node.get("commands"), list):
            node = next(r for r in node["commands"] if r.get("token") == part)
        elif isinstance(node, list):
            node = next(
                r for r in node if isinstance(r, dict) and part in (r.get("token"), r.get("name"), r.get("file"))
            )
        else:
            raise KeyError(part)
    return node


def _same(found: Any, value: str) -> bool:
    if isinstance(found, bool) or not isinstance(found, int | float):
        return str(found) == value
    try:
        return abs(float(value) - float(found)) <= 1e-9 * max(1.0, abs(float(found)))
    except ValueError:
        return False


CSV_AGGREGATES = ("min", "max", "sum", "count")
CSV_FIELD = re.compile(r"^([\w-]+)\.(\w+)\.(" + "|".join(CSV_AGGREGATES) + r")$")


def _csv_aggregate(text: str, field: str) -> float | None:
    """`category.column.aggregate` of a CSV output (entries.csv): over the rows of that category with
    a value in that column; None when the column or the category does not exist."""
    m = CSV_FIELD.match(field)
    if not m:
        return None
    cat, col, agg = m.groups()
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows or col not in rows[0]:
        return None
    vals = [float(r[col]) for r in rows if r.get("category") == cat and r.get(col) not in (None, "")]
    if not vals:
        return None
    return {"min": min(vals), "max": max(vals), "sum": sum(vals), "count": float(len(vals))}[agg]


def _same_at(found: float, value: str) -> bool:
    """A computed aggregate against a cited value, at the cited value's precision."""
    try:
        v = float(value)
    except ValueError:
        return False
    places = len(value.split(".", 1)[1]) if "." in value else 0
    return round(found, places) == v


def _s1_check(data_out: Path, content: str) -> str | None:
    """None when the citation holds against DATA_OUT, else the reason (never a game text)."""
    m = S1_SYNTAX.match(content)
    assert m is not None
    file = _s1_resolve(data_out, m.group("path"))
    if not file.is_file():
        return f"{m.group('path')} does not exist"
    rest = m.group("rest") or ""
    text = file.read_text(encoding="utf-8", errors="replace")
    if rest.startswith(" «"):
        # the quote is the text as it reads: markdown code marks in the file do not count
        return None if rest[2:-1].replace("`", "") in text.replace("`", "") else "the quoted text is not in the file"
    for fm in re.finditer(r"#([^=,]+)(?:=([^,]+))?", rest):
        field, value = fm.group(1), fm.group(2)
        try:
            if file.suffix == ".csv":
                found = _csv_aggregate(text, field)
                if found is None:
                    return f"no column for {field} (category.column.aggregate)"
                if value is None or not _same_at(found, value):
                    return f"{field} is {found:g}, the citation says {value}"
                continue
            found = _json_field(json.loads(text), field)
        except (KeyError, IndexError, StopIteration, ValueError, TypeError):
            return f"no field {field}"
        if value is not None and not _same(found, value):
            shown = found if isinstance(found, int | float) else "another value"
            return f"{field} is {shown}, the citation says {value}"
    return None


def _s1_problems(content: str, data_out: Path | None) -> list[str]:
    """What is wrong with one `[s1:]` citation: its syntax (a CSV field names its aggregate and value),
    and with the Stage 1 outputs whether it holds."""
    if not S1_SYNTAX.match(content):
        return [f"[s1:{content[:40]}] is not [s1:<path>#<field>[=<value>]]"]
    out = []
    if content.split("#", 1)[0].endswith(".csv"):
        aggs = "|".join(CSV_AGGREGATES)
        for fm in re.finditer(r"#([^=,]+)(=[^,]+)?", content):
            if not CSV_FIELD.match(fm.group(1)) or not fm.group(2):
                out.append(f"[s1:] of a CSV names category.column.<{aggs}>=<value>: {fm.group(1)}")
    if data_out is not None and (why := _s1_check(data_out, content)):
        out.append(f"[s1:] citation does not hold: {why}")
    return out


def _cite_files(view: View, man: dict[str, Any]) -> list[str]:
    return [f for f in view.files() if f.endswith((".md", ".toml")) and not f.startswith("tools/patches/")]


def spec_value(view: View, stem: str, dotted: str) -> Any:
    """The value at a dotted path of spec/<stem>.toml (KeyError, IndexError or LintError when absent)."""
    node: Any = load_toml(view, f"spec/{stem}.toml")
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", dotted):
        node = node[int(part[1:-1])] if part.startswith("[") else node[part]
    return node


def _spec_same(found: Any, value: str) -> bool:
    if isinstance(found, bool):
        return value == str(found).lower()
    if isinstance(found, int):
        try:
            return int(value, 0) == found
        except ValueError:
            return False
    if isinstance(found, float):
        try:
            return float(value) == found
        except ValueError:
            return False
    return isinstance(found, str) and found == value


def spec_check(view: View, stem: str, dotted: str, value: str) -> str | None:
    """None when [s:stem:path=value] holds, else the reason."""
    try:
        found = spec_value(view, stem, dotted)
    except LintError:
        return f"no spec file spec/{stem}.toml"
    except (KeyError, IndexError, TypeError):
        return f"spec/{stem}.toml has no {dotted}"
    if isinstance(found, list) and found and not isinstance(found[0], dict | list):
        # a list is cited as its elements joined by `|`: [s:tests:check3.item10.decoders_tried=5|6]
        parts = value.split("|")
        if len(parts) != len(found) or not all(_spec_same(f, v) for f, v in zip(found, parts, strict=True)):
            return f"spec/{stem}.toml {dotted} is {'|'.join(str(x) for x in found)}, the citation says {value}"
        return None
    if isinstance(found, dict | list):
        return f"spec/{stem}.toml {dotted} is a table, not a value"
    if not _spec_same(found, value):
        return f"spec/{stem}.toml {dotted} is {found}, the citation says {value}"
    return None


def _section(text: str, heading: str) -> str:
    start = text.find(heading)
    if start < 0:
        return ""
    end = text.find("\n## ", start + len(heading))
    return text[start : end if end >= 0 else len(text)]


def counts(view: View) -> dict[str, int]:
    """The counts an inline generated fragment `<!-- gen:count:<name> -->N<!-- /gen:count:<name> -->`
    may state (gendocs writes them in part C; the gate checks them now)."""
    cov = load_toml(view, "spec/bgi-coverage.toml").get("command", [])
    inv = view.ctx_text("docs/design/invariants.md") or ""
    rec = view.ctx_text("docs/design/reconciliation.md") or ""
    out = {
        "ops": len(load_toml(view, "spec/bytecode.toml").get("op", [])),
        "coverage.commands": len(cov),
        "adrs": len(_adr_files(view)),
        "invariants": len(re.findall(r"^\| INV-", inv, re.M)),
        "invariant-gaps": len(re.findall(r"^\d+\. ", _section(inv, "## Findings against this design"), re.M)),
        "reconciliation": len(re.findall(r"^\| R-\d+ ", rec, re.M)),
        **_module_counts(view),
    }
    for c in cov:
        key = f"coverage.{c.get('decision')}"
        out[key] = out.get(key, 0) + 1
    return out


def _module_counts(view: View) -> dict[str, int]:
    """Runtime modules, their layers, threads and the picture pool's blocks (speckit's RAM budget)."""
    from speckit import validate  # here, not at the top: speckit imports lintkit
    from speckit.model import Specs

    mods = load_toml(view, "spec/modules.toml")
    rt, threads = mods.get("runtime", {}), mods.get("meta", {}).get("threads", {})
    pool = validate.budget(Specs(view.root))[0].pool_blocks
    return {"modules": len(rt), "layers": len({m.get("layer") for m in rt.values()}), "threads": len(threads)} | {
        "pool_blocks": pool
    }


COUNT_FRAGMENT = re.compile(r"<!-- gen:(count:[\w.-]+) -->(.*?)<!-- /gen:\1 -->", re.S)


def _check_counts(view: View, path: str, text: str) -> list[Violation]:
    out = []
    have: dict[str, int] | None = None
    for m in COUNT_FRAGMENT.finditer(text):
        have = have if have is not None else counts(view)
        name, shown = m.group(1)[len("count:") :], m.group(2).strip().replace(" ", "")
        n = line_of(text, m.start())
        if name not in have:
            out.append(Violation(path, n, "D-FACT-1", f"no count named {name!r} (lintkit/doc_rules.py counts)"))
        elif shown != str(have[name]):
            out.append(Violation(path, n, "D-FACT-1", f"the count {name} is {have[name]}, the text says {shown}"))
    return out


def _r_check(res: dict[str, results.ResultFile], stem: str, key: str, value: str) -> str | None:
    """None when [r:stem:key=value] holds against the result files, else the reason (`stem`: a result
    file's stem where one file has it, else its full name)."""
    if stem not in res:
        if any(k.startswith(f"{stem}_") for k in res):
            return f"the stem {stem!r} names several result files: cite one by its full name ({stem}_<date>_<time>)"
        return f"no result file {stem!r} in bench/results"
    try:
        got = res[stem].get(key)
    except results.ResultsError as exc:
        return str(exc).split(": ", 1)[-1]
    return None if got == value else f"{stem}:{key} is {got}, the citation says {value}"


def check_cite(view: View, data_out: Path | None = None) -> list[Violation]:
    man = manifest(view)
    res = results.load_all(view.root / "bench" / "results")
    out: list[Violation] = []
    for path in _cite_files(view, man):
        text = view.text(path)
        if text is None:
            continue
        lines = (without_code(text) if path.endswith(".md") else text).split("\n")
        for n, line in enumerate(lines, 1):
            out += [
                Violation(path, n, "D-FACT-1", why)
                for m in R_CITE.finditer(line)
                if (why := _r_check(res, *m.groups()))
            ]
            for m in S_CITE.finditer(line):
                if why := spec_check(view, *m.groups()):
                    out.append(Violation(path, n, "D-FACT-1", why))
            for m in S1_CITE.finditer(line):
                out += [Violation(path, n, "D-FACT-1", why) for why in _s1_problems(m.group(1), data_out)]
        if path.endswith(".md"):
            out += _check_counts(view, path, text)
        if path.startswith("spec/") and path.endswith(".toml"):
            from .spec_strings import uncited_strings

            out += uncited_strings(path, text)
        if path.endswith(".md"):
            out += [Violation(path, n, "D-FACT-1", why) for n, why in misquoted(text)]
            out += [
                Violation(path, n, "D-FACT-1", f"{b[:60]} covers a number but states no value (#field=value)")
                for n, b in valueless_s1(text)
            ]
        if path.endswith(".md") and doc_scope(path, man):
            for n, num in uncited(text):
                out.append(Violation(path, n, "D-FACT-1", f"uncited number {num}: cite it, generate it or reword"))
    return out


# ---- adr: G-WHY-1, A-ADR-1, D-ADR-1 -----------------------------------------------------------------------

ADR_DIR = "docs/design/adr/"
ADR_REF = re.compile(r"\bADR-(\d{4})\b")
ADR_IDS = re.compile(
    r"\b(?:ADR-\d{4}|INV-[A-Z]+-\d+|T-[A-Z0-9]+(?:-[A-Z0-9]+)*|[A-Z]-[A-Z]+-\d+|[A-Z]{1,2}-\d+[a-z]?|Q\d+|H\d+[a-z]?|SB-\d+)\b"
)
ADR_NAMES = re.compile(r"\b(?:MP3|H\.264|MPEG-1|FAT32|x264|ARK-4|PSP-3000|v2)\b")
ADR_STRUCT = re.compile(  # section, stage (and Check), branch, item, option and step numbers
    r"(?:§\s*\d+(?:\.\d+)*|\b(?:[Ss]tage|[Cc]heck|[Bb]ranch|[Ii]tem|[Ss]ection|[Oo]ption|[Ss]tep)\s+\d+[A-Za-z]?)"
)


def _adr_files(view: View) -> dict[str, str]:
    out = {}
    for f in view.ctx_files():
        if f.startswith(ADR_DIR) and re.match(r"\d{4}-", PurePosixPath(f).name):
            out[f[len(ADR_DIR) : len(ADR_DIR) + 4]] = f
    return out


def _governs(text: str) -> str:
    m = re.search(r"Governs:[ \t]*([^·\n]*)", text)
    return m.group(1).strip() if m else ""


def check_adr(view: View) -> list[Violation]:
    adrs = _adr_files(view)
    man = manifest(view)
    out: list[Violation] = []
    for path in view.files():
        text = view.text(path)
        if text is None or path.startswith("tools/patches/"):
            continue
        for n, line in enumerate(text.split("\n"), 1):
            for m in ADR_REF.finditer(line):
                if m.group(1) not in adrs:
                    out.append(Violation(path, n, "G-WHY-1", f"ADR-{m.group(1)} does not exist"))
        if path.startswith(ADR_DIR) and re.match(r"\d{4}-", PurePosixPath(path).name):
            if not _governs(text):
                out.append(Violation(path, 1, "A-ADR-1", "the decision record names no module or mechanism it governs"))
            out += _adr_digits(path, text)
    governed = " ".join(_governs(view.ctx_text(f) or "") for f in adrs.values())
    for section in ("runtime", "converter", "tools"):
        for name, spec in man.get(section, {}).items():
            refs = spec.get("adr", [])
            if not refs:
                out.append(Violation("spec/modules.toml", 0, "A-ADR-1", f"{section}.{name} names no ADR"))
            for r in refs:
                if r[4:] not in adrs:
                    out.append(
                        Violation(
                            "spec/modules.toml", 0, "A-ADR-1", f"{section}.{name} names {r}, which does not exist"
                        )
                    )
            if section != "tools" and not re.search(rf"`{re.escape(name)}(?:\.[\w.]+)?`|every module", governed):
                out.append(Violation("spec/modules.toml", 0, "A-ADR-1", f"no ADR governs {section}.{name}"))
    return out


def _adr_digits(path: str, text: str) -> list[Violation]:
    out = []
    for n, line in enumerate(without_code(text).split("\n"), 1):
        t = QUOTE.sub(" ", line)
        t = re.sub(r"Date:\s*\d{4}-\d{2}-\d{2}", " ", t)
        t = ADR_IDS.sub(" ", t)
        t = ADR_NAMES.sub(" ", t)
        t = ADR_STRUCT.sub(" ", t)
        if re.search(r"\d", t):
            out.append(
                Violation(
                    path, n, "D-ADR-1", "a number in a decision record (it belongs in the design document it cites)"
                )
            )
    return out


# ---- links: D-LINK-1 ----------------------------------------------------------------------------------------

LINK = re.compile(r"!?\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def anchors(text: str) -> set[str]:
    """GitHub's heading anchors of a markdown text, and explicit <a id/name> anchors."""
    out: set[str] = set()
    seen: dict[str, int] = {}
    for line in FENCE.sub(_blank, text).split("\n"):
        m = re.match(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$", line)
        if m:
            slug = re.sub(r"[^\w\- ]", "", m.group(1).lower().replace("`", "")).replace(" ", "-")
            k = seen.get(slug, 0)
            seen[slug] = k + 1
            out.add(slug if k == 0 else f"{slug}-{k}")
        out.update(re.findall(r"<a\s+(?:id|name)=\"([^\"]+)\"", line))
    return out


def check_links(view: View) -> list[Violation]:
    out: list[Violation] = []
    cache: dict[str, set[str]] = {}
    for path in view.files():
        if not path.endswith(".md"):
            continue
        text = view.text(path)
        if text is None:
            continue
        body = SPAN.sub(_blank, COMMENT.sub(_blank, FENCE.sub(_blank, text)))
        for n, line in enumerate(body.split("\n"), 1):
            for m in LINK.finditer(line):
                target = m.group(1)
                if re.match(r"^[a-z]+:", target) or target.startswith("<"):
                    continue
                file, _, anchor = target.partition("#")
                dest = str(PurePosixPath(path).parent / file) if file else path
                dest = _normalise(dest)
                if file and not view.ctx_exists(dest) and not any(f.startswith(dest + "/") for f in view.ctx_files()):
                    out.append(Violation(path, n, "D-LINK-1", f"link to a missing {file}"))
                    continue
                if anchor and dest.endswith(".md"):
                    if dest not in cache:
                        cache[dest] = anchors(view.ctx_text(dest) or "")
                    if anchor not in cache[dest]:
                        out.append(Violation(path, n, "D-LINK-1", f"no anchor #{anchor} in {dest}"))
        out += check_line_refs(view, path, text)
    return out


# a `file:line` or `file:first-last` reference to a file of this repository (D-LINK-1)
FILE_LINE = re.compile(
    r"(?<![\w./-])((?:[\w.-]+/)*[\w.-]+\.(?:c|h|py|pyi|sh|md|toml|mk|txt|json|S)):(\d+)(?:-(\d+))?(?![\w/-])"
    r"(?!:\s*[A-Z]-[A-Z]+-\d)"  # not a lint message shown as an example (`path:line: RULE-ID ...`)
)
LINE_REFS_ELSEWHERE = ("docs/design/analysis/",)  # its references point into the GPL trees it analyses


def _line_target(view: View, doc: str, ref: str) -> tuple[str | None, str]:
    """The repository file a reference names: as a path from the root, from the document's folder, or
    the one file with that tail; (None, why) when there is none or more than one."""
    for cand in (ref, _normalise(str(PurePosixPath(doc).parent / ref))):
        if view.ctx_exists(cand) and not any(f.startswith(cand + "/") for f in view.ctx_files()):
            return cand, ""
    tails = [f for f in view.ctx_files() if f.endswith("/" + ref) and "_fixtures/" not in f]
    if len(tails) == 1:
        return tails[0], ""
    return None, ("names no file of the repository" if not tails else f"is ambiguous ({len(tails)} files)")


def check_line_refs(view: View, path: str, text: str) -> list[Violation]:
    if path.startswith(LINE_REFS_ELSEWHERE):
        return []
    out: list[Violation] = []
    body = COMMENT.sub(_blank, FENCE.sub(_blank, text))
    for n, line in enumerate(body.split("\n"), 1):
        for m in FILE_LINE.finditer(line):
            ref, first, last = m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))
            target, why = _line_target(view, path, ref)
            if target is None:
                out.append(Violation(path, n, "D-LINK-1", f"{ref}:{m.group(2)} {why}"))
                continue
            lines = (view.ctx_text(target) or "").count("\n") + 1
            if not 1 <= first <= last <= lines:
                out.append(Violation(path, n, "D-LINK-1", f"{m.group(0)}: {target} has {lines} lines"))
    return out


def _normalise(p: str) -> str:
    parts: list[str] = []
    for part in p.split("/"):
        if part == "..":
            if parts:
                parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    return "/".join(parts)
