# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Check 3 item 3's frames file (engine/hwtest/README.md, "Item 3's frames file"): the stacks of the five most
expensive frames of `ir/cost.json` (the converter's pass 10, `utsusemi-cost/1`: hashes and numbers) as the lines the
PSP reads, written onto the card beside the program, never into the repository. The program resolves each key hash to
the package's asset through the units' key tables and draws the frame by its numbers.

    stage_frames.py <converter out>/ir/cost.json <card>/PSP/GAME/utsusemi_check3/c3frames.txt
    stage_frames.py --synthetic <file>     a frame of the synthetic package's pictures (the smoke)

The file, one record per line, fields separated by one space, numbers in decimal unless named hex:
    utsusemi-c3frames/1
    frame <GE us as priced> <unit file hash, 16 hex> <source offset, hex>
    L <b|o|f: background, object, fading> <asset key, 16 hex> <px as priced> <px bound> <draws>
    F <old key> <new key> <G|C|X> <px as priced> <px bound> <box px>
    M <asset key> <px as priced>
    P <pass name, spaces as _> <us as priced>
    E <live lights> <live streaks>
    end
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

FORMAT = "utsusemi-c3frames/1"
COST_FORMAT = "utsusemi-cost/1"
FRAMES = 5  # converter.ir.params.cost_check3_frames: the frames cost.json lists first
KINDS = {"background": "b", "object": "o", "fading": "f"}


def _us(ms: float) -> int:
    return round(ms * 1000)


def _frame(r: dict[str, Any]) -> list[str]:
    out = [f"frame {_us(r['ge_ms'])} {r['file_hash']} {int(r['src'], 16):x}"]
    for x in r["layers"]:
        out.append(f"L {KINDS[x['kind']]} {x['asset']} {x['px']} {x.get('px_bound', x['px'])} {x['draws']}")
    for f in r["cross_fades"]:
        box = f.get("box_px", f.get("box_texels", 0))
        out.append(f"F {f['old']} {f['new']} {f['class']} {f['px']} {f.get('px_bound', f['px'])} {box}")
    for m in r.get("masked", []):
        out.append(f"M {m['asset']} {m['px']}")
    for p in r["passes"]:
        out.append(f"P {p['pass'].replace(' ', '_')} {_us(p['ms'])}")
    out += [f"E {r['lights']} {r['streaks']}", "end"]
    return out


def from_cost(path: Path) -> list[str]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("format") != COST_FORMAT:
        raise SystemExit(f"{path}: not {COST_FORMAT}")
    lines = [FORMAT]
    for r in doc["frames"][:FRAMES]:
        lines += _frame(r)
    return lines


def synthetic() -> list[str]:
    """One frame of the synthetic package (`utsusemi convert --synthetic`): its background, the set-up's picture and
    its cross-fade's (identical alpha: class G) as objects, that fade, the set-up's picture under a mask, a filter,
    the window and the wide blur, priced at round numbers (the smoke checks the replay, not the price)."""
    from utsusemi.cli import synthpkg
    from utsusemi.common import fnv1a64

    def key(op: str, operand: str = "asset") -> str:
        name = f"src:picture/{op.lower()}.{operand}:{synthpkg.REVISION}"
        return f"{fnv1a64(name.encode('ascii')):016x}"

    obj, new = key("OBJ_SET"), key("OBJ_XFADE")
    r = {
        "ge_ms": 9.5,
        "file_hash": f"{fnv1a64(b'synthetic'):016x}",
        "src": "0x10",
        "layers": [
            {"kind": "background", "asset": key("BG_SET"), "px": 130560, "draws": 1},
            {"kind": "object", "asset": obj, "px": 2000, "draws": 1},
            {"kind": "fading", "asset": new, "px": 2000, "draws": 1},
        ],
        "cross_fades": [{"old": obj, "new": new, "class": "G", "px": 2000, "box_px": 0}],
        "masked": [{"asset": obj, "px": 2000}],
        "passes": [
            {"pass": "filter", "ms": 1.9},
            {"pass": "window", "ms": 0.5},
            {"pass": "blur wide", "ms": 3.7},
        ],
        "lights": 0,
        "streaks": 0,
    }
    return [FORMAT, *_frame(r)]


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "--synthetic":
        lines, out = synthetic(), Path(argv[2])
    elif len(argv) == 3:
        lines, out = from_cost(Path(argv[1])), Path(argv[2])
    else:
        print(__doc__)
        return 2
    out.write_text("\n".join(lines) + "\n", encoding="ascii")
    print(f"stage_frames: {sum(x.startswith('frame ') for x in lines)} frames into {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
