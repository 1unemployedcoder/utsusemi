# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The reading of a copy's inventory (summary.md, written by utsusemi.bgi.inventory): the totals, the
categories, the picture sizes, voices, BGM, movies, frame sequences, failures and files of inventory.json,
as Markdown tables. A module of its own because the inventory and its reading together pass G-SIZE-1's
800 lines."""

from __future__ import annotations

from ..common import ConverterError, JsonObject, JsonValue


class InventoryReportError(ConverterError):
    """An inventory document without the shape the reading expects."""


def _obj(v: JsonValue) -> JsonObject:
    if not isinstance(v, dict):
        raise InventoryReportError(f"inventory value is not an object: {v!r:.40}")
    return v


def _objs(v: JsonValue) -> list[JsonObject]:
    return [_obj(x) for x in v] if isinstance(v, list) else []


def _mb(n: JsonValue) -> str:
    return f"{float(n) / 1048576:.1f}" if isinstance(n, int | float) else ""


def _hms(s: JsonValue) -> str:
    n = round(float(s)) if isinstance(s, int | float) else 0
    return f"{n // 3600}:{n % 3600 // 60:02d}:{n % 60:02d}"


def _md_header(r: JsonObject) -> list[str]:
    t = _obj(r["totals"])
    return [
        "# Asset inventory",
        "",
        f"- Game: `{r['game']}`",
        f"- Archives: {t['archives']}; entries: {t['entries']}; decoded: {t['decoded']}; failures: {t['failures']}; "
        f"not consumed (not decoded): {t['not_consumed']}",
        f"- Stored bytes: {_mb(t['stored_bytes'])} MiB; "
        f"shadowed entries (no load reaches them first): {t['shadowed_entries']} "
        f"({t['shadowed_same_content']} with the content of the copy loaded instead); source keys {t['keys']} "
        f"(profile key check {t['profile_key_check']})",
        f"- Options: {r['options']}",
        "",
        "## Categories",
        "",
        "| category | entries | stored MiB | decoded pixel MiB | megapixels | duration | Ogg MiB |",
        "|---|---|---|---|---|---|---|",
    ]


def _md_pictures_and_voices(s: JsonObject) -> list[str]:
    md = []
    for name, cv in _obj(s["categories"]).items():
        c = _obj(cv)
        pixels = c["pixels"]
        md.append(
            f"| {name} | {c['entries']} | {_mb(c['stored_bytes'])} | "
            f"{_mb(c['pixel_bytes']) if c['pixel_bytes'] else ''} | "
            f"{round(float(pixels) / 1e6, 1) if isinstance(pixels, int) and pixels else ''} | "
            f"{_hms(c['duration_s']) if c['duration_s'] else ''} | "
            f"{_mb(c['ogg_bytes']) if c['ogg_bytes'] else ''} |"
        )
    v, ev, sp = _obj(s["voices"]), _obj(s["event_cg"]), _obj(s["sprites"])
    md += [
        "",
        f"Event CGs: {ev['pictures']} pictures over {ev['bases']} base numbers "
        f"({ev['large']} large `_l` versions). Sprites: {sp['pictures']} "
        f"({sp['large']} large `_l`), characters {sp['characters']}.",
        f"Pictures with non-zero extra header words: {s['pictures_with_nonzero_extra_words']}.",
        "",
        "## Picture sizes (most common per category: w x h x bpp: count)",
        "",
    ]
    for cat, dl in _obj(s["picture_dims"]).items():
        md.append(
            f"- {cat}: " + ", ".join(f"{d[0]}x{d[1]}x{d[2]}: {d[3]}" for d in dl if isinstance(d, list))
            if isinstance(dl, list)
            else f"- {cat}"
        )
    largest = (
        [x for x in s["largest_pictures"] if isinstance(x, list)] if isinstance(s["largest_pictures"], list) else []
    )
    md += ["", "Largest: " + ", ".join(f"{x[1]} {x[2]}x{x[3]}x{x[4]}" for x in largest), ""]
    md += [
        "## Voices",
        "",
        f"{v['files']} files, {_hms(v['duration_s'])} in total.",
        "",
        "| character | files | duration |",
        "|---|---|---|",
    ]
    for k, cv in _obj(v["by_character"]).items():
        c = _obj(cv)
        md.append(f"| {k} | {c['files']} | {_hms(c['duration_s'])} |")
    return md


def _md_audio_and_movies(s: JsonObject) -> list[str]:
    formats = [x for x in s["audio_formats"] if isinstance(x, list)] if isinstance(s["audio_formats"], list) else []
    md = [
        "",
        "Audio formats (rate, channels: files): " + ", ".join(f"{x[0]} Hz {x[1]} ch: {x[2]}" for x in formats),
        f"Looping SE: {s['se_looping']}.",
        "",
        "## BGM",
        "",
        "| name | duration | loop | loop start (s) |",
        "|---|---|---|---|",
    ]
    for b in _objs(s["bgm"]):
        md.append(f"| {b['name']} | {_hms(b['duration_s'])} | {b['loop']} | {b['loop_start_s'] if b['loop'] else ''} |")
    md += [
        "",
        "## Movies",
        "",
        "| name | container | video | audio | duration | full decode |",
        "|---|---|---|---|---|---|",
    ]
    for m in _objs(s["movies"]):
        streams = _objs(m.get("streams"))
        vid = next((x for x in streams if x.get("type") == "video"), {})
        aud = next((x for x in streams if x.get("type") == "audio"), {})
        md.append(
            f"| {m['name']} | {m.get('container')} | {vid.get('codec')} {vid.get('width')}x{vid.get('height')} "
            f"{vid.get('fps')} fps, {vid.get('packets')} packets | {aud.get('codec')} {aud.get('sample_rate')} Hz "
            f"{aud.get('channels')} ch | {m.get('duration_s')} s | {m.get('full_decode', 'not run')} |"
        )
    md += ["", "## Frame sequences (BF_Movie)", ""]
    for q in _objs(s["frame_sequences"]):
        md.append(
            f"- {q['archive']}/{q['name']}: {q['width']}x{q['height']}x{q['bpp']}, type {q['type']}, "
            f"{q['frames']} frames at {q['fps']} fps"
        )
    return md


def _md_files(r: JsonObject) -> list[str]:
    md = ["", "## Not decoded", ""]
    failures = _objs(r["failures"])
    md += [f"- {f['archive']}/{f['name']}: {f['error']}" for f in failures] or ["None."]
    md += ["", "## Not consumed (identified, not decoded)", ""]
    nc = r.get("not_consumed")
    if isinstance(nc, dict):
        by = _obj(nc["by_category"])
        md.append(f"Every BW sound: {nc['reason']}. By category: " + ", ".join(f"{k} {v}" for k, v in by.items()) + ".")
    else:
        md.append("None: everything is decoded.")
    md += ["", "## Files that are not archives, and skipped files", ""]
    md += [f"- {o['name']}: {o['kind']}" for o in _objs(r["other_files"])]
    md += [f"- {k['name']}: skipped, {k['reason']}" for k in _objs(r["skipped_files"])]
    md += ["", "## Archives", "", "| archive | kind | entries | MiB | SHA-256 |", "|---|---|---|---|---|"]
    for a in _objs(r["archives"]):
        md.append(
            f"| {a['name']} | {a['kind']} | {a.get('entries', '')} | {_mb(a['size'])} "
            f"| {str(a.get('sha256', ''))[:16]} |"
        )
    return md


def render_markdown(r: JsonObject) -> str:
    s = _obj(r["summary"])
    md = _md_header(r) + _md_pictures_and_voices(s) + _md_audio_and_movies(s) + _md_files(r)
    md.append("")
    return "\n".join(md)
