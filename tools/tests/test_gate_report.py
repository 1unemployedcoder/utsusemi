# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The gate's JSON document (tools/gate_report.py, docs/design/agents.md section 4): every step of
tools/check.sh names its test in docs/design/testing.md, and a failed step without a checker
document reports that anchor, never an empty one."""

from __future__ import annotations

import re
from pathlib import Path

import gate_report
from lintkit.core import ROOT
from lintkit.doc_rules import anchors


def _steps() -> set[str]:
    text = (ROOT / "tools" / "check.sh").read_text(encoding="utf-8")
    body = text[text.index("do_step() {") : text.index("esac", text.index("do_step() {"))]
    return set(re.findall(r"^\s+([a-z0-9-]+)\) step_", body, re.M))


def test_every_step_names_an_existing_testing_anchor() -> None:
    assert _steps() == set(gate_report.STEP_DOC)
    have = anchors((ROOT / gate_report.TESTING).read_text(encoding="utf-8"))
    for name, anchor in gate_report.STEP_DOC.items():
        assert anchor in have, f"{name}: no #{anchor} in {gate_report.TESTING}"


def test_a_failed_step_without_a_document_reports_its_anchor(tmp_path: Path) -> None:
    log = tmp_path / "smoke.log"
    log.write_text("the emulator crashed\n", encoding="utf-8")
    tsv = tmp_path / "steps.tsv"
    tsv.write_text(f"format\t0\t1.0\t{tmp_path / 'format.log'}\nsmoke\t1\t2.5\t{log}\n", encoding="utf-8")
    doc = gate_report.report(tsv)
    assert doc["ok"] is False
    [v] = doc["steps"][1]["violations"]
    assert v["doc"] == "docs/design/testing.md#t-bench"
    assert doc["steps"][0]["violations"] == []
