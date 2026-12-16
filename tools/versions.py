# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Reader of tools/versions.toml, the pinned versions of the tools uv does not lock.

    versions.py get <section>.<key>   print one value; exit 2 when the key does not exist
    versions.py --json                print the whole file as one JSON document

Shell scripts take their pins from here instead of writing a version themselves, so the TOML
file stays the only place a pin is written (docs/design/style.md section 1).
"""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

VERSIONS = Path(__file__).resolve().parent / "versions.toml"


def load(path: Path = VERSIONS) -> dict[str, object]:
    with path.open("rb") as f:
        return tomllib.load(f)


def lookup(doc: dict[str, object], dotted: str) -> str:
    """The value at `section.key`, as text; KeyError when any part is missing or not a value."""
    node: object = doc
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(dotted)
        node = node[part]
    if isinstance(node, dict | list):
        raise KeyError(dotted)
    return str(node)


def main(argv: list[str]) -> int:
    doc = load()
    if argv == ["--json"]:
        print(json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True))
        return 0
    if len(argv) == 2 and argv[0] == "get":
        try:
            print(lookup(doc, argv[1]))
        except KeyError:
            print(f"versions: no value {argv[1]!r} in {VERSIONS}", file=sys.stderr)
            return 2
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
