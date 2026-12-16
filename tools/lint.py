# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The project's rules that no off-the-shelf tool checks (docs/design/style.md; testing.md T-LINT).

    lint.py [CHECK ...] [--json] [--data DIR] [--build DIR] [--map FILE ...] [--fixture PATH]

CHECK is any of the subcommands below; none runs them all. One line per violation,
`path:line: RULE-ID message (docs/design/<doc>.md#<anchor>)`; with --json one document
{"ok": bool, "violations": [{"rule", "path", "line", "message", "doc"}], "notes": [str]}. A part of a
check that could not run says so in one line on stderr, `lint: <note>` (G-DATA-2's keyed search without
the names key: the public mode). Exit 0 clean, 1 violations, 2 usage or internal error.

    --data DIR     the Stage 1 outputs (psp3000-data/out): cite checks [s1:] citations against
                   them, coverage checks the census of commands.json (make data-check)
    --build DIR    the `.ci` call graphs of a psp-gcc build without inlining (thr, stack; the gate's
                   analyze step); thr or stack named without it is a usage error, and a run of
                   every check without it leaves them to that step
    --map FILE     a link map to check (link); repeatable
    --fixture P    check a fixture instead of the repository (tools/lint_fixtures)
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lintkit import c_rules, coverage, doc_rules, graph_rules, py_rules, repo_rules
from lintkit.core import NOTES, LintError, View, Violation, fixture_view, repo_view


class Options(argparse.Namespace):
    checks: list[str]
    json: bool
    data: str | None
    build: str | None
    map: list[str]
    fixture: str | None


Check = Callable[[View, Options], list[Violation]]


def _data(o: Options) -> Path | None:
    return Path(o.data).expanduser() if o.data else None


def _build(o: Options) -> Path | None:
    return Path(o.build).expanduser() if o.build else None


CHECKS: dict[str, Check] = {
    "names": lambda v, o: c_rules.check_names(v),
    "deps": lambda v, o: c_rules.check_deps_c(v) + py_rules.check_deps_py(v),
    "api": lambda v, o: c_rules.check_api_c(v) + py_rules.check_api_py(v),
    "ban": lambda v, o: c_rules.check_ban(v),
    "det": lambda v, o: py_rules.check_det(v),
    "data": lambda v, o: repo_rules.check_data(v),
    "prov": lambda v, o: repo_rules.check_prov(v),
    "lang": lambda v, o: py_rules.check_lang(v),
    "cite": lambda v, o: doc_rules.check_cite(v, _data(o)),
    "adr": lambda v, o: doc_rules.check_adr(v),
    "links": lambda v, o: doc_rules.check_links(v),
    "bgi": lambda v, o: py_rules.check_bgi(v),
    "size": lambda v, o: repo_rules.check_size(v),
    "doc": lambda v, o: c_rules.check_doc(v),
    "tests": lambda v, o: c_rules.check_tests_c(v) + repo_rules.check_readmes(v),
    "thr": lambda v, o: graph_rules.check_thr(v, _build(o)),
    "stack": lambda v, o: graph_rules.check_stack(v, _build(o)),
    "coverage": lambda v, o: coverage.check_coverage(v, _data(o)),
    "link": lambda v, o: graph_rules.check_link(v, graph_rules.map_inputs(o.map)),
}


GRAPH_CHECKS = ("thr", "stack")


def run(view: View, opts: Options) -> list[Violation]:
    NOTES.clear()  # this run's
    found: set[Violation] = set()
    for name in opts.checks or list(CHECKS):
        found.update(CHECKS[name](view, opts))
    return sorted(found)


def parse(argv: list[str]) -> Options:
    p = argparse.ArgumentParser(
        prog="lint.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("checks", nargs="*", metavar="CHECK")
    p.add_argument("--json", action="store_true")
    p.add_argument("--data")
    p.add_argument("--build")
    p.add_argument("--map", action="append", default=[])
    p.add_argument("--fixture")
    opts = p.parse_args(argv, namespace=Options())
    unknown = [c for c in opts.checks if c not in CHECKS]
    if unknown:
        p.error(f"unknown check {unknown[0]!r} (one of {', '.join(CHECKS)})")
    graph = [c for c in opts.checks if c in GRAPH_CHECKS]
    if graph and not opts.build and not opts.fixture:
        p.error(f"{graph[0]} reads a psp-gcc build: give --build DIR (tools/engine-check.mk graph)")
    return opts


def main(argv: list[str]) -> int:
    try:
        opts = parse(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    try:
        view = fixture_view(Path(opts.fixture)) if opts.fixture else repo_view()
        found = run(view, opts)
    except LintError as exc:
        print(f"lint: {exc}", file=sys.stderr)
        return 2
    for line in NOTES:
        print(f"lint: {line}", file=sys.stderr)
    if opts.json:
        doc = {"ok": not found, "violations": [v.as_json() for v in found], "notes": list(NOTES)}
        print(json.dumps(doc, sort_keys=True))
    else:
        for v in found:
            print(v.text())
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
