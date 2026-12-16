# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The generated blocks of the design documents (architecture.md, subsystems/*.md, check3.md): each a
table rendered from its spec. A spec string is shown as written, with its `[s:]` citations dropped
(speckit.model.render): the block is generated from the spec it would cite."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from speckit import derive, layout, validate
from speckit.emit_md import table
from speckit.model import Specs, render

from .blocks import shown


def _kib(n: int) -> str:
    return f"{n // 1024} KiB" if n % 1024 == 0 else shown(n)


def _mods(names: list[str]) -> str:
    return ", ".join(f"`{n}`" for n in names)


def layers(specs: Specs) -> str:
    doc = specs["modules"].doc
    rows = []
    for layer in doc["meta"]["layer"]:
        mods = [n for n, m in doc["runtime"].items() if m["layer"] == layer["layer"]]
        rows.append([layer["layer"], layer["name"], _mods(mods), layer["pspsdk"]])
    return "\n".join(table(["Layer", "Name", "Modules", "May include PSPSDK headers"], rows))


def modules(specs: Specs) -> str:
    rows = []
    for name, m in specs["modules"].doc["runtime"].items():
        why = ", ".join(m["adr"])
        rows.append([f"`{name}`", m["layer"], render(m["doc"]), f"{m['why']}; {why}" if m.get("why") else why])
    return "\n".join(table(["Module", "Layer", "Single responsibility", "Why it exists (ADR)"], rows))


def threads(specs: Specs) -> str:
    rows = []
    for name, t in specs["modules"].doc["meta"]["threads"].items():
        prio = f"**{t['priority']:#04x}**" if t.get("proven") else f"{t['priority']:#04x}"
        body = t.get("body", f"`{t['module']}`")
        rows.append([f"`{name}`", prio, _kib(t["stack_bytes"]), body, render(t["wakes"]), t["blocks_on"], t["never"]])
    head = ["Thread", "Priority", "Stack", "Module (body)", "Wakes", "May block on", "Never"]
    return "\n".join(table(head, rows))


def frame_phases(specs: Specs) -> str:
    meta = specs["modules"].doc["meta"]
    rows: list[list[Any]] = []
    total = 0.0
    for i, ph in enumerate(meta["frame_phase"], 1):
        cpu = ph.get("cpu_ms")
        if cpu is None:
            budget = "—"
        else:
            total += cpu + ph.get("culling_ms", 0.0)
            budget = f"{cpu} ms"
            if "cpu_ms_skip_mode" in ph:
                budget += f" (skip mode: {ph['cpu_ms_skip_mode']} ms)"
            if "culling_ms" in ph:
                budget += f" (+ {ph['culling_ms']} ms opaque-cell culling)"
        rows.append([i, ph["phase"], _mods(ph["modules"]), budget, render(ph.get("notes", ""))])
    rows.append(
        ["", "**total CPU**", "", f"**{round(total, 1)} ms** (+ audio thread {meta['audio_thread']['load']})", ""]
    )
    return "\n".join(table(["#", "Phase (main thread)", "Module", "CPU budget at 333 MHz", "Notes"], rows))


def vram(specs: Specs) -> str:
    regions, allocs, _ = layout.vram(specs)
    raw = specs["vram"].doc["region"]
    rows = []
    for r in regions:
        own = [a for a in allocs if a.region == r.name]
        if own:
            holds = " + ".join(f"{_label(specs, a.name)} ({shown(a.bytes)})" for a in own)
            lives = own[0].lives
        else:
            holds, lives = raw[r.name].get("holds", ""), raw[r.name].get("lives", "")
        rows.append([r.name, f"{r.offset:#08x}".replace("0X", "0x"), shown(r.bytes), holds, lives])
    return "\n".join(table(["Region", "Offset", "Bytes", "Holds", "Lives"], rows))


def _label(specs: Specs, name: str) -> str:
    return next(str(a.get("label", name)) for a in specs["vram"].doc["alloc"] if a["name"] == name)


def _rows(items: list[dict[str, Any]], keys: list[str]) -> list[list[Any]]:
    return [[render(str(it.get(k, ""))) for k in keys] for it in items]


def coordinate_spaces(specs: Specs) -> str:
    keys = ["space", "size", "unit_in_the_bytecode", "notes"]
    return "\n".join(
        table(["Space", "Size", "Unit in the bytecode", "Notes"], _rows(specs["bytecode"].doc["canvas"]["space"], keys))
    )


def scene_elements(specs: Specs) -> str:
    items = specs["modules"].doc["runtime"]["scene"]["params"]["element"]
    return "\n".join(table(["Element", "Count", "State"], _rows(items, ["element", "count", "state"])))


def commit_frames(specs: Specs) -> str:
    items = specs["modules"].doc["runtime"]["scene"]["params"]["commit_frame"]
    return "\n".join(table(["Frame", "What happens"], _rows(items, ["frame", "what_happens"])))


def frame_estimates(specs: Specs) -> str:
    doc = specs["cost-model"].doc
    budget = doc["budget"]["ge_frame_p99_ms"]
    ds = {d.path: d for d in derive.derived(specs)[0] if d.stem == "cost-model"}
    rows = []
    for i, fe in enumerate(doc["frame_estimate"]):
        est, meas = fe.get("estimate_ms"), fe.get("measured_ms")
        cell = "—"
        if est is not None:
            cell = f"**{est} ms**" if est > budget else f"{est} ms"
            d = ds.get(f"frame_estimate[{i}].estimate_ms")
            cell += f" (`{d.expr}`)" if d else " (an estimate without a checked derivation, `spec/cost-model.toml`)"
        anchor = fe.get("anchor", "—")
        if meas is not None:
            d = ds[f"frame_estimate[{i}].measured_ms"]
            src = d.inputs[0].ref
            raw = round(meas * 1000)
            anchor = f"**{meas} ms** [{src}={raw}]"
        rows.append([render(fe["frame"]), ", ".join(str(p) for p in fe["passes"]), cell, anchor])
    return "\n".join(table(["Frame", "Passes", "Estimate", "Measured anchor"], rows))


def blur_paths(specs: Specs) -> str:
    keys = ["w", "f", "path", "error", "cost_estimate"]
    rows = _rows(specs["cost-model"].doc["blur_path"], keys)
    return "\n".join(table(["W", "f", "Path", "Error", "Cost estimate"], rows))


def effects(specs: Specs) -> str:
    rows = _rows(specs["cost-model"].doc["effect"], ["effect_bgi", "technique", "cost", "adr"])
    return "\n".join(table(["Effect (BGI)", "Technique", "Cost", "ADR"], rows))


def ram_budget(specs: Specs) -> str:
    b, _ = validate.budget(specs)
    meta = specs["modules"].doc["meta"]
    rt = specs["modules"].doc["runtime"]
    rows: list[list[Any]] = [
        ["application RAM (MEMSIZE=1)", shown(b.app_ram), _source(specs, "meta.app_ram_bytes")],
        ["code image (max)", shown(b.code_image), "`meta.code_image_max_bytes`"],
        ["libc heap (newlib internals only)", shown(b.libc_heap), "`meta.libc_heap_bytes`, ADR-0039"],
    ]
    for a in b.arenas:
        if a.kind == "shared":
            users = meta["shared"][a.module[7:]]["users"]
            what = f"`{a.module}` arena of {_mods(users)}: {a.note}"
        elif a.kind == "estimate":
            what = f"`{a.module}`: {render(rt[a.module]['doc'])} (estimate; the {a.note} rules per game)"
        else:
            what = f"`{a.module}`: {render(rt[a.module]['doc'])}"
        rows.append(
            [what, shown(a.bytes), f"`runtime.{a.module}.ram_bytes`" if a.kind != "shared" else "`meta.shared`"]
        )
    rows.append(["**sum before the pool**", f"**{shown(b.before_pool)}**", "the rows above"])
    pool = f"**{shown(b.pool)} → {b.pool_blocks} blocks** (the pool the boot takes: ruling LR-301)"
    rows.append(["**picture pool**", pool, "application RAM \u2212 the sum, in blocks of `formats` `meta.block`"])
    return "\n".join(table(["Item", "Bytes", "Source"], rows))


def _source(specs: Specs, path: str) -> str:
    """The measurement a derived value of modules.toml comes from, as its `[r:]` citation."""
    d = next(d for d in derive.derived(specs)[0] if d.stem == "modules" and d.path == path)
    return " ".join(f"[{i.ref}={i.value}]" for i in d.inputs)


def text_windows(specs: Specs) -> str:
    p = specs["modules"].doc["runtime"]["text"]["params"]
    w = p["window"]
    limits = specs["bytecode"].doc["limits"]
    rows = []
    for name, label in (("adv", "ADV"), ("nvl", "NVL")):
        x = w[name]
        area = f"{x['panel_w']} \u00d7 {x['panel_h']} px panel, text area {x['text_w']} \u00d7 {x['text_h']} px"
        rows.append([f"{label} ({x['area']})", area, f"{x['lines']} \u00d7 ~{x['chars_estimate']}", render(x["notes"])])
    c = w["choice"]
    area = f"{c['area']}, an option {c['text_w']} \u00d7 {c['text_h']} px (provisional)"
    rows.append(["Choice", area, f"up to {limits['choice_options']} options", render(c["notes"])])
    for name, label in (("backlog", "Backlog"), ("nameplate", "Name plate")):
        x = w[name]
        area = f"{x['area']}: text area {x['text_w']} \u00d7 {x['text_h']} px (provisional)"
        rows.append(
            [label, area, f"{x['lines']} \u00d7 ~{x['text_w'] // p['estimate_mean_advance_px']}", render(x["notes"])]
        )
    head = (
        f"Lines \u00d7 chars (estimate at {p['estimate_font_px']} px, {p['estimate_mean_advance_px']} px mean advance)"
    )
    return "\n".join(table(["Style", "Area", head, "Notes"], rows))


def check3_items(specs: Specs) -> str:
    c3 = specs["tests"].doc["check3"]
    keys = ["measures", "method", "pass", "pass_selects", "fail_selects"]
    rows = []
    for name in sorted((k for k in c3 if k.startswith("item")), key=lambda k: int(k[4:])):
        rows.append([name[4:], *[render(str(c3[name].get(k, ""))) for k in keys]])
    head = ["#", "Measures", "Method", "Pass threshold", "Pass selects", "Fail selects"]
    return "\n".join(table(head, rows))


RENDERERS: dict[str, Callable[[Specs], str]] = {
    "layers": layers,
    "modules": modules,
    "threads": threads,
    "frame-phases": frame_phases,
    "vram": vram,
    "coordinate-spaces": coordinate_spaces,
    "scene-elements": scene_elements,
    "commit-frames": commit_frames,
    "frame-estimates": frame_estimates,
    "blur-paths": blur_paths,
    "effects": effects,
    "ram-budget": ram_budget,
    "text-windows": text_windows,
    "check3-items": check3_items,
}
