# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The PSP runs' GE times by site into the game profile (`measured.json`, `utsusemi-measured/5`; lane PUBLISH): the
measured-times file the owner's conversions take (tools/sitetimes.py, tools/bands.py: `utsusemi-measured/4`, outside
the repository) written compact (`utsusemi.cli.cost.compact`: the same runs, sites and bands, a site a row) through the
profile's validating writer, so that a player's conversion (`utsusemi make-psp`) takes the same remedies. Hashes and
numbers only.

    uv run --locked --project converter python -I tools/shipmeasured.py MEASURED [--check]

--check writes nothing and fails when the profile's file is not MEASURED's (data-check's form): the table's one check,
declared this tool's (`profile_schema.TABLES`, ruling LR-366; align neither compares nor removes it). Exit 0 written or
current, 1 not current (--check) or the table declared another writer's, 3 MEASURED missing or not of its format."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from utsusemi.bgi import profile, profile_schema
from utsusemi.cli import cost
from utsusemi.common import ConverterError

FILE = "measured.json"


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="shipmeasured.py", description=__doc__)
    p.add_argument("measured")
    p.add_argument("--check", action="store_true")
    a = p.parse_args(argv)
    owned = profile_schema.owned(profile_schema.SHIPMEASURED, (FILE,))
    if owned:  # the profile's declared writers (ruling LR-366): this tool writes exactly the tables declared its own
        print(f"shipmeasured: the profile's declared writers: {owned}", file=sys.stderr)
        return 1
    src = Path(a.measured).expanduser()
    if not src.is_file():
        print(f"shipmeasured: {src}: no such file", file=sys.stderr)
        return 3
    try:
        doc = cost.compact(json.loads(src.read_text(encoding="utf-8")))
    except ConverterError as exc:
        print(f"shipmeasured: {exc}", file=sys.stderr)
        return 3
    target = profile.PROFILE_DIR / FILE
    if a.check:
        same = target.is_file() and target.read_text(encoding="ascii") == profile.dumps(doc)
        print(f"shipmeasured: the profile's {FILE} is {'current' if same else 'NOT current'}")
        return 0 if same else 1
    profile.write(FILE, doc, profile.PROFILE_DIR)
    print(f"shipmeasured: wrote {target} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
