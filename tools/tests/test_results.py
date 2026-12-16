# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/results.py on synthetic result files, and on the repository's own Stage 0 and Check 3 results."""

from pathlib import Path

import pytest

import results


def _write(tmp: Path, name: str, body: str) -> Path:
    d = tmp / "2026-01-01"
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(body, encoding="utf-8")
    return p


def test_parse_and_get(tmp_path: Path) -> None:
    p = _write(tmp_path, "demo_20260101_120000.txt", "format=subahibi-bench/1\na.b=1\nstage=1:x\nstage=2:y\nc=7\nc=7\n")
    rf = results.load(p)
    assert rf.stem == "demo" and rf.get("a.b") == "1" and rf.get("c") == "7" and rf.line_of("c") == 5
    assert rf.values("stage") == ["1:x", "2:y"]
    with pytest.raises(results.ResultsError, match="different values"):
        rf.get("stage")
    with pytest.raises(results.ResultsError, match="no key"):
        rf.get("missing")


def test_parse_a_check3_file(tmp_path: Path) -> None:
    """The Check 3 program's files (engine/hwtest: `c3.format=utsusemi-check3/1` first) read as Stage 0's do."""
    p = _write(
        tmp_path, "check3_20260101_120000.txt", "c3.format=utsusemi-check3/1\nc3.item8.random.milli_mib_s=9677\n"
    )
    rf = results.load(p)
    assert (
        rf.stem == "check3"
        and rf.get("c3.item8.random.milli_mib_s") == "9677"
        and rf.line_of("c3.item8.random.milli_mib_s") == 2
    )
    with pytest.raises(results.ResultsError, match="first line"):  # another program's format line is no format
        results.load(_write(tmp_path, "check3_20260101_120001.txt", "c3.format=utsusemi-check4/1\na=1\n"))


def test_rejects_wrong_format_and_names(tmp_path: Path) -> None:
    with pytest.raises(results.ResultsError, match="first line"):
        results.load(_write(tmp_path, "demo_20260101_120000.txt", "a=1\n"))
    with pytest.raises(results.ResultsError, match="key=value"):
        results.load(_write(tmp_path, "demo_20260101_120001.txt", "format=subahibi-bench/1\nno equals sign\n"))
    with pytest.raises(results.ResultsError, match="result file name"):
        results.stem_of(Path("demo.txt"))


def test_a_citation_names_a_file_by_its_stem_where_one_has_it_else_by_its_full_name(tmp_path: Path) -> None:
    """A citation names its result file by the stem alone where only one file has it, and always by its full name
    (`check3_20261207_212453`: a re-run of a program writes a second file of its stem, ruling LR-154); a stem two
    files share names neither, and a citation by it says so."""
    from lintkit.doc_rules import R_CITE, _r_check

    _write(tmp_path, "demo_20260101_120000.txt", "format=subahibi-bench/1\na=1\n")
    assert set(results.load_all(tmp_path)) == {"demo", "demo_20260101_120000"}
    _write(tmp_path, "demo_20260102_120000.txt", "format=subahibi-bench/1\na=2\n")
    every = results.load_all(tmp_path)
    assert set(every) == {"demo_20260101_120000", "demo_20260102_120000"}
    assert _r_check(every, "demo_20260102_120000", "a", "2") is None
    assert "full name" in (_r_check(every, "demo", "a", "2") or ""), "a shared stem names no file"
    m = R_CITE.search("12 [r:check3_20261207_212453:c3.item8.random.milli_mib_s=9677]")
    assert m is not None and m.groups() == ("check3_20261207_212453", "c3.item8.random.milli_mib_s", "9677")


def test_the_repository_results_parse() -> None:
    every = results.load_all()
    assert {"bench", "audio", "check2", "mem1", "sys", "vpsmf", "vnal"} <= set(every)
    # Check 3's fourth and fifth runs share their stem: each is cited by its full name, the stem by neither
    assert {"check3_20261207_212453", "check3_20261209_222153"} <= set(every) and "check3" not in every
    assert all(rf.entries for rf in every.values())
