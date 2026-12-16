# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/conformance.py (docs/design/reconciliation.md R-31, ruling Bi-9) on synthetic modules: one per
counted kind (a dict record in a parameter, a return or through an alias; a mutable dataclass; a builtin
error raised), a clean one (JSON values, frozen dataclasses, the module's own error, an assert), and the
command line's exit codes and JSON document on a synthetic package."""

import json
from pathlib import Path

import pytest

import conformance

CLEAN = """
from dataclasses import dataclass
from typing import Any

from ..common import ConverterError, JsonObject


class ThingError(ConverterError):
    pass


@dataclass(frozen=True)
class Thing:
    name: str


def build(doc: JsonObject, extra: list[Any]) -> Thing:
    assert doc, "an internal invariant is not a reported failure"
    if "name" not in doc:
        raise ThingError("no name")
    return Thing(str(doc["name"]))
"""

DICT_PARAM = """
from typing import Any
def f(rec: dict[str, Any]) -> None: ...
"""
DICT_RETURN = """
from collections.abc import Mapping
from typing import Any
def f() -> "Mapping[str, Any]": ...
"""
DICT_ALIAS = """
from typing import Any
Json = dict[str, Any]
def f(*records: Json, **more: list[Json]) -> None: ...
"""
MUTABLE = """
import dataclasses
from dataclasses import dataclass
@dataclass
class A:
    x: int
@dataclasses.dataclass(eq=False)
class B:
    y: int
"""
BUILTIN = """
def f(x: int) -> int:
    if x < 0:
        raise ValueError("negative")
    if x > 9:
        raise RuntimeError
    return x
"""


def _kinds(source: str) -> list[str]:
    return [f.kind for f in conformance.measure_source("m.py", source)]


def test_a_clean_module_has_no_finding() -> None:
    assert _kinds(CLEAN) == []


@pytest.mark.parametrize(
    ("source", "kinds"),
    [
        (DICT_PARAM, ["dict_records"]),
        (DICT_RETURN, ["dict_records"]),
        (DICT_ALIAS, ["dict_records", "dict_records"]),  # a variadic parameter of the alias, and one inside a list
        (MUTABLE, ["mutable_dataclasses", "mutable_dataclasses"]),
        (BUILTIN, ["builtin_errors", "builtin_errors"]),
    ],
)
def test_each_counted_kind_is_found(source: str, kinds: list[str]) -> None:
    assert _kinds(source) == kinds


def test_a_finding_names_its_line_rule_and_anchor() -> None:
    (f,) = conformance.measure_source("pkg/m.py", DICT_PARAM)
    assert f.text() == ("pkg/m.py:3: P-DATA-1 f(rec) takes a dict as a record (docs/design/style.md#p-data-1)")
    (g, _) = conformance.measure_source("pkg/m.py", BUILTIN)
    assert g.rule == "P-ERR-1" and g.line == 4 and g.text().endswith("(docs/design/style.md#p-err-1)")


def _package(root: Path) -> Path:
    pkg = root / "utsusemi"
    for rel, source in {
        "__init__.py": "",
        "bgi/__init__.py": "",
        "bgi/clean.py": CLEAN,
        "bgi/legacy.py": DICT_PARAM + BUILTIN,
        "gen/ops.py": DICT_PARAM,  # generated: never measured
        "bgi/profiles/game/__init__.py": DICT_PARAM,  # the game's data: never measured
    }.items():
        (pkg / rel).parent.mkdir(parents=True, exist_ok=True)
        (pkg / rel).write_text(source, encoding="utf-8")
    return pkg


def test_the_command_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    pkg = _package(tmp_path)
    monkeypatch.setattr(conformance, "PACKAGE", pkg)
    monkeypatch.setattr(conformance, "ROOT", tmp_path)
    assert sorted(conformance.modules(pkg)) == ["bgi", "bgi.clean", "bgi.legacy"]
    assert conformance.main(["bgi.clean"]) == 0
    assert "dict_records 0, mutable_dataclasses 0, builtin_errors 0 over 1 modules" in capsys.readouterr().out
    assert conformance.main(["bgi.legacy", "--json"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is False
    assert doc["modules"] == {"bgi.legacy": {"builtin_errors": 2, "dict_records": 1, "mutable_dataclasses": 0}}
    assert [v["rule"] for v in doc["violations"]] == ["P-DATA-1", "P-ERR-1", "P-ERR-1"]
    assert doc["violations"][0]["path"] == "utsusemi/bgi/legacy.py"
    assert conformance.main([]) == 1  # every module: the legacy one fails
    capsys.readouterr()
    assert conformance.main(["gen.ops"]) == 2 and "no such module" in capsys.readouterr().err
