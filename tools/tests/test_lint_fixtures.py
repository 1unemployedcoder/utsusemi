# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""T-LINT-FIX (docs/design/testing.md; style.md G-FIX-1): every rule tools/lint.py checks has
seeded-violation fixtures in tools/lint_fixtures/<RULE-ID>/, and its checkers fire exactly that
rule on each `bad*` fixture and nothing on each `good*` one.

The fixtures prove these invariants (docs/design/invariants.md): INV-ARCH-1 (A-BGI-1, A-DEP-2),
INV-ARCH-2 (A-DEP-1), INV-ARCH-3 (C-MOD-2), INV-ARCH-4 (A-ADR-1), INV-DATA-1 (G-DATA-1),
INV-PROV-1 (the pointer part: L-CR-5; the provenance line: L-CR-2), INV-PROV-2 (C-THR-4 on the
link map of the probe linked with psp-gcc's default library spec), INV-DATA-6 (the gate part: T-SPEC,
every op name of the coverage map exists and every op is produced or justified, every census token of
the profile's judgements present once), INV-MEM-5 (the build-time half: C-VLA-1, every thread's worst
stack within its manifest size, a firmware import stub at 0 bytes without a budget, any other unmeasured
call a violation; the run-time half is engine/tests/test_sys.c).

C fixtures of thr and stack are compiled by psp-gcc here (no inlining, `-fcallgraph-info=su`),
and the link fixtures build tools/linkprobe with or without tools/psp.mk's pthread-free link."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from utsusemi.common import runner

import lint
from lintkit.core import FIXTURES, ROOT, RULES, View, doc_of, fixture_view
from lintkit.doc_rules import anchors

FIX = ROOT / FIXTURES
PSPDEV = Path(os.environ.get("PSPDEV", str(Path("~/pspdev").expanduser())))
GRAPH_CHECKS = {"thr", "stack"}


def fixtures() -> list[tuple[str, Path]]:
    out = []
    for rule in sorted(RULES):
        out += [(rule, p) for p in sorted((FIX / rule).glob("*")) if p.name.startswith(("bad", "good"))]
    return out


def _compile(tree: Path, out: Path) -> Path:
    """psp-gcc over every engine C file of a fixture tree: the call graphs thr and stack read."""
    gcc = PSPDEV / "bin" / "psp-gcc"
    for src in sorted((tree / "engine").rglob("*.c")):
        obj = out / (src.relative_to(tree).as_posix().replace("/", "_") + ".o")
        cmd = [str(gcc), "-std=c11", "-O2", "-G0", "-fno-inline", "-fcallgraph-info=su", "-fstack-usage"]
        cmd += ["-I", str(tree / "engine" / "src"), "-c", str(src), "-o", str(obj)]
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    return out


def _link_map(fixture: Path, out: Path) -> Path:
    """The link probe built as the .link fixture says (its make variables after the lint-what line)."""
    words = [ln.strip() for ln in fixture.read_text(encoding="utf-8").splitlines()[1:] if ln.strip()]
    cmd = [str(runner.resolve("gmake")), "-s", "-C", str(ROOT / "tools" / "linkprobe"), f"OUT={out}", *words]
    subprocess.run(cmd, check=True, capture_output=True, text=True, env={**os.environ, "PSPDEV": str(PSPDEV)})
    return out / "linkprobe.map"


def fired(rule: str, fixture: Path, tmp: Path) -> set[str]:
    opts = lint.Options(checks=list(RULES[rule]), json=False, data=None, build=None, map=[], fixture=None)
    if fixture.suffix == ".link":
        view = View({})
        opts.map = [str(_link_map(fixture, tmp / "probe"))]
    else:
        view = fixture_view(fixture)
        if fixture.is_dir() and GRAPH_CHECKS & set(RULES[rule]):
            opts.build = str(_compile(fixture, tmp))
        if (fixture / "lint-data").is_dir():
            opts.data = str(fixture / "lint-data")
    return {v.rule for v in lint.run(view, opts)}


def test_every_rule_has_fixtures() -> None:
    have = {p.name for p in FIX.iterdir() if p.is_dir()}
    assert have == set(RULES), f"folders without a rule: {have - set(RULES)}; rules without one: {set(RULES) - have}"
    for rule in RULES:
        names = sorted(p.name for p in (FIX / rule).iterdir())
        assert any(n.startswith("bad") for n in names), f"{rule} has no bad fixture"
        assert any(n.startswith("good") for n in names), f"{rule} has no good fixture"


def test_every_rule_message_points_at_its_definition() -> None:
    for rule in RULES:
        doc, _, anchor = doc_of(rule).partition("#")
        assert anchor in anchors((ROOT / doc).read_text(encoding="utf-8")), f"{rule}: no anchor #{anchor} in {doc}"


@pytest.mark.parametrize(("rule", "fixture"), fixtures(), ids=lambda x: x.name if isinstance(x, Path) else x)
def test_fixture(rule: str, fixture: Path, tmp_path: Path) -> None:
    got = fired(rule, fixture, tmp_path)
    want = {rule} if fixture.name.startswith("bad") else set()
    assert got == want, f"{fixture.relative_to(ROOT)}: fired {sorted(got)}, expected {sorted(want)}"


def test_a_graph_violation_is_reported_at_its_own_file_when_another_shares_its_name(tmp_path: Path) -> None:
    """A compiler location names the file by its path: C-THR-2's call in engine/src/audio/tick.c is reported there,
    not at engine/src/app/tick.c, the file of the same base name that sorts first."""
    fixture = FIX / "C-THR-2" / "bad_samename.tree"
    opts = lint.Options(checks=list(RULES["C-THR-2"]), json=False, data=None, build=None, map=[], fixture=None)
    opts.build = str(_compile(fixture, tmp_path))
    got = {(v.path, v.line) for v in lint.run(fixture_view(fixture), opts) if v.rule == "C-THR-2"}
    assert got == {("engine/src/audio/tick.c", 11)}, got


class _Tree(View):
    """A repository view over given files (the lint fixtures among them), for the scan-scope tests."""

    def __init__(self, files: dict[str, bytes]) -> None:
        super().__init__(None)
        self._tree = files

    def repo_files(self) -> list[str]:
        return sorted(self._tree)

    def data(self, path: str) -> bytes:
        return self._tree[path]


def test_the_data_rules_scan_the_fixtures_too() -> None:
    """K8 (critic M7): G-DATA-1 and L-CR-3 cover tools/lint_fixtures/; a `bad*` fixture is exempt from
    its own rule only."""
    big = b"a" * ((1 << 20) + 1)
    tree = _Tree(
        {
            FIXTURES + "G-DATA-1/blob.txt": big,
            FIXTURES + "G-DATA-1/bad_big.txt": big,
            FIXTURES + "L-CR-3/bad.expected": b"x\n",
            FIXTURES + "C-MEM-1/bad.expected": b"x\n",
        }
    )
    got = {(v.path.removeprefix(FIXTURES), v.rule) for v in lint.run(tree, _opts("data"))}
    assert got == {("G-DATA-1/blob.txt", "G-DATA-1"), ("C-MEM-1/bad.expected", "L-CR-3")}


def _opts(*checks: str) -> lint.Options:
    return lint.Options(checks=list(checks), json=False, data=None, build=None, map=[], fixture=None)


def test_the_pinned_sdk_header_list_is_the_installed_release_s() -> None:
    """L-CR-5 reads PSPSDK's header names from tools/versions.toml, not from the machine: the list must be the pinned
    release's own (psp/sdk/include/*.h of the PSPDEV the gate builds with)."""
    import tomllib

    pinned = tomllib.loads((ROOT / "tools" / "versions.toml").read_text(encoding="utf-8"))["pspdev"]["sdk_headers"]
    installed = sorted(p.name for p in (PSPDEV / "psp" / "sdk" / "include").glob("*.h"))
    assert installed, f"no PSPDEV headers under {PSPDEV}"
    assert pinned == installed
