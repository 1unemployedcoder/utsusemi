# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Game-derived numbers the design cites that no other Stage 1 output carries
(docs/design/generated-docs.md section 2): computed from the data-check outputs, written to
DATA_OUT/facts.json, and cited in the design as [s1:facts.json#<field>=<value>].

    data_facts.py DATA_OUT

Inputs: DATA_OUT/align/pairs.jsonl (the aligned units, outside the repository), DATA_OUT/ir/layout.json (the
layout pass's counts),
DATA_OUT/{jp,en}/inventory/inventory.json, DATA_OUT/jp/inventory/entries.csv,
the game profile's alignment tables and pictures.json (converter/src/utsusemi/bgi/profiles/subahibi/) and
the specs. Prints only numbers; stops when an inventory's profile key check is not the profile's.

The measures (each field's definition):
- en.*: over the EN copy's aligned MSG units (pairs.jsonl, copy "en", kind "msg"), the English
  text as displayed: `line_chars_p99` its length in characters (99th percentile, nearest rank),
  `units_over_long_unit_chars` the units longer than spec runtime.text.params.long_unit_chars,
  `bytes_per_jp_byte` its UTF-8 bytes over the Shift-JIS (cp932) bytes of the JP side of the same
  pairs; `largest_unit_glyphs` the glyph records the layout pass (`utsusemi lower --align`, ir/layout.json
  `largest_unit`) writes for the unit with the most (ruling W3-R7: the layout's own count, ruby and every page
  of every message included).
- kohd.*: the file aligned to the KoHD scene file (the profile's KOHD_FILE) across files (the profile's
  KOHD_CROSS_FILES; JP-only in the EN copy) against the scene file's KoHD table: `af_lines` its MSG rows,
  `af_hashes_in_extra` those whose JP line hash occurs among that table's JP hashes,
  `af_voiced` its rows with a voice ID, `af_voices_in_extra` those whose voice ID occurs in the scene file;
  and its cross-file alignment (alignment/kohd/<the hash of its name>.json, ADR-0037): `af_paired_by_voice` /
  `af_paired_by_hash` its MSG rows paired with a line of the scene file by voice ID / by line hash,
  `af_with_english` those that carry KoHD units (their English).
- en.aligned_one_to_one_pct: the game profile's alignment summary, EN MSG units aligned 1:1 over the JP
  units (per cent); `largest_unit_glyph_mib` the largest unit's glyph records (spec/formats.toml
  text.glyph size each), in MiB.
- jp.*: `movies_total_s` the movies' duration, `movie_count` their number, `movie_fps` the highest
  frame rate of their video streams and `movie_frame_ms` its frame period; `voice_longest_s` the
  longest voice, `voice_longest_samples` its exact sample count (entries.csv `frames`; every voice is
  at spec/formats.toml meta.pcm_rate_hz, the package rate, or the tool stops) and
  `voice_longest_adpcm_mb` its ADPCM bytes (spec/formats.toml asset.clip.adpcm_bytes_per_s) in MB;
  `widest_picture_px` the widest picture and
  `widest_picture_canvas_px` its width at canvas scale (spec/bytecode.toml canvas.scale_num /
  scale_den); `se_over_10_s` / `se_over_30_s` the sound effects longer than 10 / 30 s.
- pictures.*: the game profile's pictures.json (ADR-0088): per picture category, the pictures both copies
  hold under one name with other decoded pixels (`differing`), how many of them each class holds
  (`identical`, `text`, `mosaic`, `other`, `unclassified`), how many take the EN picture (`source_en`), and
  how many are listed for review (`review`) and for each reason (`review_<reason>`: `cg_text`,
  `mosaic_en_signal`, `en_mosaic`, `unstable`, `size_cg`, `size_disagrees`, `undecided`, `other`, `placement`,
  `placement_recheck`), and whose source somebody decided over the class (`decided_owner`, `decided_interface`);
  `total` the same over every category.
- census.*: `blur_width_min` / `blur_width_max` the box widths W = 2*round(L*3/8)+1 (the canvas
  scale of spec/bytecode.toml) of the smallest and largest 0x340 strength L observed
  (commands.json, the command's first argument)."""

from __future__ import annotations

import csv
import json
import sys
import tomllib
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
FORMAT = "utsusemi-data-facts/1"
PROFILE = ROOT / "converter" / "src" / "utsusemi" / "bgi" / "profiles" / "subahibi" / "alignment"


class FactsError(ValueError):
    """An input the facts cannot be computed from exactly."""


def _spec(name: str) -> Any:
    return tomllib.loads((ROOT / "spec" / f"{name}.toml").read_text(encoding="utf-8"))


def _p99(values: list[int]) -> int:
    s = sorted(values)
    return s[min(len(s) - 1, (99 * len(s) + 99) // 100 - 1)] if s else 0


def _largest_unit_glyphs(data_out: Path) -> int:
    path = data_out / "ir" / "layout.json"
    if not path.is_file():
        raise FactsError(f"{path}: missing (the layout pass runs before the facts)")
    return int(json.loads(path.read_text(encoding="utf-8"))["largest_unit"]["glyphs"])


def _en(data_out: Path, long_unit: int) -> dict[str, object]:
    lengths: list[int] = []
    en_bytes = jp_bytes = 0
    with (data_out / "align" / "pairs.jsonl").open(encoding="utf-8") as f:
        for line in f:
            pair = json.loads(line)
            if pair["copy"] != "en" or pair["kind"] != "msg":
                continue
            for unit in pair["en"]:
                text = unit["text"] or ""
                lengths.append(len(text))
                en_bytes += len(text.encode("utf-8"))
            for unit in pair["jp"]:
                jp_bytes += len((unit["text"] or "").encode("cp932", errors="replace"))
    largest = _largest_unit_glyphs(data_out)
    return {
        "msg_units": len(lengths),
        "line_chars_p99": _p99(lengths),
        "units_over_long_unit_chars": sum(1 for n in lengths if n > long_unit),
        "bytes_per_jp_byte": round(en_bytes / jp_bytes, 2) if jp_bytes else 0,
        "largest_unit_glyphs": largest,
        "largest_unit_glyph_mib": round(largest * int(_spec("formats")["text"]["glyph"]["size"]) / (1 << 20), 2),
        "aligned_one_to_one_pct": _aligned_pct(),
    }


def _aligned_pct() -> float:
    msg = json.loads((PROFILE / "summary.json").read_text(encoding="utf-8"))["by_kind"]["aligned/msg"]
    return round(100 * int(msg["1:1"]) / int(msg["jp_units"]), 2)


def _kohd() -> dict[str, int]:
    from utsusemi.bgi.profiles.subahibi.judgements import KOHD_CROSS_FILES, KOHD_FILE

    (other,) = KOHD_CROSS_FILES  # the tables are named by the hashes of the files' names (ruling LR-77)
    af = json.loads((PROFILE / "en" / f"{other}.json").read_text(encoding="utf-8"))
    extra = json.loads((PROFILE / "kohd" / f"{KOHD_FILE}.json").read_text(encoding="utf-8"))
    col = {c: i for i, c in enumerate(af["columns"])}
    hashes = {h for r in extra["rows"] for h in r[col["jp_hash"]]}
    voices = {r[col["voice"]] for r in extra["rows"] if r[col["voice"]]}
    msg = [r for r in af["rows"] if r[col["kind"]] == "msg"]
    voiced = [r for r in msg if r[col["voice"]]]
    cross = json.loads((PROFILE / "kohd" / f"{other}.json").read_text(encoding="utf-8"))
    paired = [r for r in cross["rows"] if r[col["kind"]] == "msg"]
    return {
        "af_lines": len(msg),
        "af_hashes_in_extra": sum(1 for r in msg if r[col["jp_hash"]] and r[col["jp_hash"]][0] in hashes),
        "af_voiced": len(voiced),
        "af_voices_in_extra": sum(1 for r in voiced if r[col["voice"]] in voices),
        "af_paired_by_voice": sum(len(r[col["jp"]]) for r in paired if r[col["basis"]] == "voice"),
        "af_paired_by_hash": sum(len(r[col["jp"]]) for r in paired if r[col["basis"]] == "hash"),
        "af_with_english": sum(len(r[col["jp"]]) for r in paired if r[col["en"]]),
    }


def _pictures() -> dict[str, dict[str, int]]:
    doc = json.loads((PROFILE.parent / "pictures.json").read_text(encoding="utf-8"))
    col = {c: i for i, c in enumerate(doc["columns"])}
    zero = {"differing": 0, "source_en": 0, "review": 0}
    zero |= dict.fromkeys(doc["classes"], 0) | {f"review_{r}": 0 for r in doc["reviews"]}
    zero |= {f"decided_{d}": 0 for d in doc["deciders"]}
    out: dict[str, dict[str, int]] = {}
    for r in doc["rows"]:
        for k in (r[col["category"]], "total"):
            d = out.setdefault(k, dict(zero))
            d["differing"] += 1
            d[r[col["class"]]] += 1
            d["source_en"] += r[col["source"]] == "en"
            if r[col["review"]] is not None:
                d["review"] += 1
                d[f"review_{r[col['review']]}"] += 1
            if r[col["decided"]] is not None:
                d[f"decided_{r[col['decided']]}"] += 1
    return dict(sorted(out.items()))


def _census(data_out: Path) -> dict[str, int]:
    doc = json.loads((data_out / "jp" / "census" / "commands.json").read_text(encoding="utf-8"))
    blur = next(c for c in doc["commands"] if c.get("token") == "0x340")["args_observed"][0]
    canvas = _spec("bytecode")["canvas"]
    num, den = int(canvas["scale_num"]), int(canvas["scale_den"])

    def width(strength: int) -> int:
        return 2 * int(Decimal(strength * num) / Decimal(den) + Decimal("0.5")) + 1  # round half up

    return {"blur_width_min": width(int(blur["min"])), "blur_width_max": width(int(blur["max"]))}


def _voice_longest_samples(rows: list[dict[str, str]]) -> int:
    """The sample count of the longest voice at the package rate (the voices are not resampled)."""
    rate = int(_spec("formats")["meta"]["pcm_rate_hz"])
    voices = [r for r in rows if r["category"] == "voice" and r["frames"]]
    off = sum(1 for r in voices if int(r["rate"]) != rate)
    if off:
        raise FactsError(
            f"{off} voices are not at meta.pcm_rate_hz {rate}: their sample count needs the resampler's rule"
        )
    return max((int(r["frames"]) for r in voices), default=0)


def _same_key(data_out: Path) -> None:
    """Both inventories labelled their entries with the profile's key (its check value equals the one in
    the profile's alignment summary, docs/design/profile.md section 3)."""
    want = json.loads((PROFILE / "summary.json").read_text(encoding="utf-8")).get("profile_key_check")
    for copy in ("jp", "en"):
        inv = json.loads((data_out / copy / "inventory" / "inventory.json").read_text(encoding="utf-8"))
        got = inv["totals"].get("profile_key_check")
        if got != want:
            raise FactsError(f"the {copy} inventory's profile key check {got} is not the profile's {want}")


def facts(data_out: Path) -> dict[str, object]:
    _same_key(data_out)
    modules = _spec("modules")
    long_unit = int(modules["runtime"]["text"]["params"]["long_unit_chars"])
    inv = json.loads((data_out / "jp" / "inventory" / "inventory.json").read_text(encoding="utf-8"))
    with (data_out / "jp" / "inventory" / "entries.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    dur = {
        cat: [float(r["duration_s"]) for r in rows if r["category"] == cat and r["duration_s"]]
        for cat in ("voice", "se")
    }
    canvas = _spec("bytecode")["canvas"]
    widest = max((int(r["width"]) for r in rows if r["width"]), default=0)
    fps = max((float(st["fps"]) for m in inv["summary"]["movies"] for st in m["streams"] if st.get("fps")), default=0.0)
    adpcm = int(_spec("formats")["asset"]["clip"]["adpcm_bytes_per_s"])
    return {
        "format": FORMAT,
        "en": _en(data_out, long_unit),
        "kohd": _kohd(),
        "jp": {
            "movies_total_s": round(sum(m["duration_s"] for m in inv["summary"]["movies"]), 1),
            "voice_longest_s": round(max(dur["voice"], default=0.0), 1),
            "voice_longest_samples": _voice_longest_samples(rows),
            "voice_longest_adpcm_mb": round(max(dur["voice"], default=0.0) * adpcm / 1e6, 2),
            "movie_count": len(inv["summary"]["movies"]),
            "movie_fps": round(fps, 3),
            "movie_frame_ms": round(1000 / fps) if fps else 0,
            "widest_picture_px": widest,
            "widest_picture_canvas_px": round(widest * int(canvas["scale_num"]) / int(canvas["scale_den"])),
            "se_over_10_s": sum(1 for d in dur["se"] if d > 10),
            "se_over_30_s": sum(1 for d in dur["se"] if d > 30),
        },
        "pictures": _pictures(),
        "census": _census(data_out),
    }


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    data_out = Path(argv[0]).expanduser()
    try:
        doc = facts(data_out)
    except FactsError as exc:
        print(f"data_facts: {exc}", file=sys.stderr)
        return 2
    (data_out / "facts.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"data_facts: {json.dumps({k: v for k, v in doc.items() if k != 'format'}, sort_keys=True)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
