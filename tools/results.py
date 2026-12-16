# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Reader of the `key=value` result files the PSP programs write (bench/results/<date>/*.txt): Stage 0's
(bench/results/2026-11-28/) and Check 3's (`engine/hwtest`, docs/design/check3.md: `check3_*.txt`).

    results.py get <file> <key>     print the value of a key in the result file named <file>
                                    (its stem without the timestamp where one file has it: bench, audio,
                                    check2, ...; else its full name: check3_20261207_212453)
    results.py --json <path>        print one result file as a JSON document

A result file's first line names its format, `format=subahibi-bench/1` (Stage 0's programs) or
`c3.format=utsusemi-check3/1` (the Check 3 program); every other line is `key=value`. A key may repeat
(breadcrumbs such as `stage`); a value is the key's only when every occurrence agrees.
Shared by tools/lint.py (citations) and tools/gendocs.py (the measurements table).
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

FORMAT = "subahibi-bench/1"
FORMAT_LINES = (f"format={FORMAT}", "c3.format=utsusemi-check3/1")  # Stage 0's programs, the Check 3 program
ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "bench" / "results"
_STEM = re.compile(r"^(?P<stem>[a-z0-9]+)_\d{8}_\d{6}$")
_LINE = re.compile(r"^(?P<key>[A-Za-z0-9_.\-]+)=(?P<value>.*)$")


class ResultsError(ValueError):
    """A result file that is not in the format, or a key that cannot be read from it."""


@dataclass(frozen=True)
class Entry:
    line: int
    key: str
    value: str


@dataclass(frozen=True)
class ResultFile:
    path: Path
    stem: str
    entries: tuple[Entry, ...]

    def values(self, key: str) -> list[str]:
        return [e.value for e in self.entries if e.key == key]

    def keys(self) -> list[str]:
        return sorted({e.key for e in self.entries})

    def get(self, key: str) -> str:
        """The key's value; ResultsError when the key is absent or its occurrences disagree."""
        vals = self.values(key)
        if not vals:
            raise ResultsError(f"{self.path}: no key {key!r}")
        if len(set(vals)) > 1:
            raise ResultsError(f"{self.path}: key {key!r} has {len(set(vals))} different values")
        return vals[0]

    def line_of(self, key: str) -> int:
        return next(e.line for e in self.entries if e.key == key)


def stem_of(path: Path) -> str:
    """`bench_20261128_022825.txt` -> `bench`."""
    m = _STEM.match(path.stem)
    if not m:
        raise ResultsError(f"{path}: not a result file name (<name>_<YYYYMMDD>_<HHMMSS>.txt)")
    return m.group("stem")


def parse(text: str, path: Path) -> ResultFile:
    lines = text.split("\n")
    if not lines or lines[0] not in FORMAT_LINES:
        raise ResultsError(f"{path}:1: the first line is not one of {', '.join(FORMAT_LINES)}")
    entries = []
    for n, line in enumerate(lines[1:], 2):
        if not line:
            continue
        m = _LINE.match(line)
        if not m:
            raise ResultsError(f"{path}:{n}: not a key=value line")
        entries.append(Entry(n, m.group("key"), m.group("value")))
    return ResultFile(path, stem_of(path), tuple(entries))


def load(path: Path) -> ResultFile:
    return parse(path.read_text(encoding="utf-8"), path)


def load_all(root: Path = RESULTS) -> dict[str, ResultFile]:
    """Every result file under root/<date>/, by its full name (`check3_20261207_212453`) and, where no
    other file has its stem, by the stem (`check3`): a citation names it either way; a stem two files
    share (a program's re-run) names neither, so a citation by it cannot pick the wrong run."""
    files = [load(path) for path in sorted(root.glob("*/*.txt"))]
    out = {rf.path.stem: rf for rf in files}
    stems = Counter(rf.stem for rf in files)
    out |= {rf.stem: rf for rf in files if stems[rf.stem] == 1}
    return out


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 3 and argv[0] == "get":
            print(load_all()[argv[1]].get(argv[2]))
            return 0
        if len(argv) == 2 and argv[0] == "--json":
            rf = load(Path(argv[1]))
            doc = {"path": str(rf.path), "stem": rf.stem, "entries": [[e.line, e.key, e.value] for e in rf.entries]}
            print(json.dumps(doc, ensure_ascii=True, separators=(",", ":")))
            return 0
    except (ResultsError, KeyError, OSError) as exc:
        print(f"results: {exc}", file=sys.stderr)
        return 2
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
