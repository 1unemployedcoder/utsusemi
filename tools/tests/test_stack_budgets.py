# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/stack_budgets.py's list of what a build calls outside its own sources (`externals`): psp-gcc's call graph
(`-fcallgraph-info=su`) names a function of another source of the same build as an ellipse too, so a build's own
functions are told apart by the box node of the `.ci` that defines them, build by build. The `.ci` files here are
written in psp-gcc's format with invented names."""

from __future__ import annotations

from pathlib import Path

from stack_budgets import externals


def _ci(path: Path, defines: dict[str, list[str]]) -> None:
    """A `.ci` file whose functions (box nodes with a frame) call the listed names (ellipse nodes when not its own)."""
    src = f"/src/{path.stem}.c"
    lines = [f'graph: {{ title: "{src}"']
    called = {c for calls in defines.values() for c in calls} - defines.keys()
    lines += [f'node: {{ title: "{f}" label: "{f}\\n{src}:1:6\\n16 bytes (static)" }}' for f in defines]
    lines += [f'node: {{ title: "{c}" label: "{c}\\n/inc/x.h:2:6" shape : ellipse }}' for c in sorted(called)]
    lines += [
        f'edge: {{ sourcename: "{f}" targetname: "{c}" label: "{src}:3:5" }}' for f, cs in defines.items() for c in cs
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n}\n", encoding="utf-8")


def test_a_function_another_source_of_the_build_defines_is_not_external(tmp_path: Path) -> None:
    probe, runtime = tmp_path / "probe", tmp_path / "runtime"
    _ci(runtime / "a.ci", {"main": ["mod_step", "memset", "__indirect_call"]})
    _ci(runtime / "b.ci", {"mod_step": ["__udivdi3", "sceGuStart"]})
    _ci(probe / "p.ci", {"main": ["strlen", "mod_step"]})  # the probe defines no mod_step: external to it
    assert externals([runtime]) == ["__udivdi3", "memset", "sceGuStart"]
    assert externals([probe, runtime]) == ["__udivdi3", "memset", "mod_step", "sceGuStart", "strlen"]
