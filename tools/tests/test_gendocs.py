# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""T-DOCS and T-TRACE-INV (docs/design/testing.md): tools/gendocs.py finds nothing stale in the
repository; a stale block is named; a stale `[s:]` citation is rewritten with the number it stands
behind; T-TRACE-INV fails on an invariant whose owner exists and no test names (fixture
bad_untested), and on a test naming an invariant that does not exist (bad_unknown), and passes the
good fixture, where the `play` invariant's owner is not built."""

from __future__ import annotations

from pathlib import Path

import pytest

import gendocs
from gendocskit import blocks, trace

FIX = Path(__file__).resolve().parent / "trace_fixtures"


def test_the_repository_documentation_is_current() -> None:
    assert gendocs.run(check=True) == []


def _trace(name: str) -> tuple[list[trace.Row], set[str]]:
    tree = FIX / f"{name}.tree"
    tests = {
        str(p.relative_to(tree)): p.read_text(encoding="utf-8") for p in sorted((tree / "engine" / "tests").glob("*.c"))
    }
    inv = (tree / "invariants.md").read_text(encoding="utf-8")
    rows, bad = trace.trace(inv, tests, lambda p: (tree / p).exists(), {"vm", "play"}, set())
    return rows, {v.message for v in bad}


def test_trace_good() -> None:
    rows, bad = _trace("good")
    assert bad == set()
    assert [(r.inv, r.status) for r in rows] == [("INV-TIME-" + "4", "tested"), ("INV-SCR-" + "2", "owner not built")]


def test_trace_an_extension_module_owner_is_built_by_its_c_file() -> None:
    # `x.y` names the C extension module built from converter/src/utsusemi/x/y.c (wave-1 ruling A-2)
    inv = "| INV-CONV-" + "9 | it holds | `bgi._native` | gate | n/a | T-X |\n"
    files = {"converter/src/utsusemi/bgi/_native.c"}
    rows, bad = trace.trace(inv, {}, files.__contains__, set(), {"bgi"})
    assert [(r.path, r.status) for r in rows] == [("converter/src/utsusemi/bgi/_native", "UNTESTED")]
    assert len(bad) == 1
    rows, bad = trace.trace(inv, {}, set().__contains__, set(), {"bgi"})
    assert [r.status for r in rows] == ["owner not built"] and bad == []


@pytest.mark.parametrize(
    ("name", "expect"),
    [("bad_untested", "INV-TIME-" + "4: its owner vm exists"), ("bad_unknown", "INV-TIME-" + "99 is no invariant")],
)
def test_trace_bad(name: str, expect: str) -> None:
    _, bad = _trace(name)
    assert len(bad) == 1 and next(iter(bad)).startswith(expect), bad


def test_a_stale_block_is_named() -> None:
    text = "intro\n<!-- gen:layers -->\n| old |\n<!-- /gen:layers -->\nend\n"
    new, stale, unknown = blocks.fill_blocks(text, lambda name: "| new |" if name == "layers" else None)
    assert stale == ["layers"] and unknown == [] and "| new |" in new
    _, stale, unknown = blocks.fill_blocks("<!-- gen:nothing -->\nx\n<!-- /gen:nothing -->\n", lambda _: None)
    assert stale == [] and unknown == ["nothing"]


def test_a_stale_citation_is_rewritten_with_its_number() -> None:
    text = (
        "every 500 ms [s:modules:runtime.diag.params.watchdog_period_ms=500] "
        "and 2 097 152 B [s:vram:meta.total_bytes=2097152]"
    )
    values = {("modules", "runtime.diag.params.watchdog_period_ms"): 250, ("vram", "meta.total_bytes"): 4194304}
    new, stale = blocks.rewrite_cites(text, lambda s, p: values[(s, p)])
    assert stale == ["modules:runtime.diag.params.watchdog_period_ms", "vram:meta.total_bytes"]
    assert new == (
        "every 250 ms [s:modules:runtime.diag.params.watchdog_period_ms=250] "
        "and 4 194 304 B [s:vram:meta.total_bytes=4194304]"
    )


def test_a_stale_citation_rewrites_its_number_in_its_unit() -> None:
    """K4 (critic M3): a number written in another unit than its citation's key follows the new value
    in that unit and precision (lintkit/units.py), and a number that did not show the old value stays."""
    text = (
        "chunks of 64 KiB [s:modules:runtime.loader.params.chunk_bytes=65536], "
        "a grain of 23.2 ms [s:modules:runtime.audio.params.grain_ms=23.2], "
        "and 7 frames [s:modules:x.y=8]"
    )
    values = {
        ("modules", "runtime.loader.params.chunk_bytes"): 131072,
        ("modules", "runtime.audio.params.grain_ms"): 11.6,
        ("modules", "x.y"): 9,
    }
    new, stale = blocks.rewrite_cites(text, lambda s, p: values[(s, p)])
    assert len(stale) == 3
    assert new == (
        "chunks of 128 KiB [s:modules:runtime.loader.params.chunk_bytes=131072], "
        "a grain of 11.6 ms [s:modules:runtime.audio.params.grain_ms=11.6], "
        "and 7 frames [s:modules:x.y=9]"
    )


def test_a_marker_that_is_no_block_is_named() -> None:
    """K5: an unclosed block or a misspelt closing marker fails; markers in code spans describe the syntax."""
    text = "a\n<!-- gen:layers -->\nx\n<!-- /gen:layer -->\n`<!-- gen:count:<name> -->` is the syntax\n"
    assert [line for line, _ in blocks.stray_markers(text)] == [2, 4]
    assert blocks.stray_markers("<!-- gen:layers -->\nx\n<!-- /gen:layers -->\n") == []
