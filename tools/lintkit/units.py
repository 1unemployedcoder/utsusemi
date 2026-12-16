# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The unit table of D-FACT-1 (docs/design/style.md): a number written before a citation must show the
cited value, in the unit the prose writes it in and at the precision it writes it with. The unit of
the cited value comes from its key's suffix (`chunk_bytes`, `grain_ms`, `mix_rate_hz`,
`load_permille`); a key without one is a plain count, compared as written. gendocs renders a changed
value back into the prose's unit with the same table (tools/gendocskit/blocks.py)."""

from __future__ import annotations

import re

# prose unit -> (dimension, factor to the dimension's base unit)
PROSE: dict[str, tuple[str, float]] = {
    "B": ("B", 1),
    "byte": ("B", 1),
    "bytes": ("B", 1),
    "KiB": ("B", 1 << 10),
    "MiB": ("B", 1 << 20),
    "GiB": ("B", 1 << 30),
    "KB": ("B", 1e3),
    "MB": ("B", 1e6),
    "GB": ("B", 1e9),
    "MiB/s": ("B/s", 1 << 20),
    "ns": ("s", 1e-9),
    "\u00b5s": ("s", 1e-6),
    "us": ("s", 1e-6),
    "ms": ("s", 1e-3),
    "s": ("s", 1),
    "min": ("s", 60),
    "minute": ("s", 60),
    "minutes": ("s", 60),
    "%": ("ratio", 1e-2),
    "Hz": ("Hz", 1),
    "kHz": ("Hz", 1e3),
    "MHz": ("Hz", 1e6),
    "px": ("px", 1),
}
# key suffix -> (dimension, factor to the dimension's base unit); the longer suffix first
KEY: tuple[tuple[str, str, float], ...] = (
    ("mib_s", "B/s", 1 << 20),
    ("mibps", "B/s", 1 << 20),
    ("permille", "ratio", 1e-3),
    ("bytes", "B", 1),
    ("kib", "B", 1 << 10),
    ("mib", "B", 1 << 20),
    ("gib", "B", 1 << 30),
    ("kb", "B", 1e3),
    ("mb", "B", 1e6),
    ("gb", "B", 1e9),
    ("pct", "ratio", 1e-2),
    ("khz", "Hz", 1e3),
    ("mhz", "Hz", 1e6),
    ("hz", "Hz", 1),
    ("ns", "s", 1e-9),
    ("us", "s", 1e-6),
    ("ms", "s", 1e-3),
    ("s", "s", 1),
    ("min", "s", 60),
    ("px", "px", 1),
)
UNIT_AFTER = re.compile(r"^\s?(" + "|".join(sorted(map(re.escape, PROSE), key=len, reverse=True)) + r")(?![\w/])")


def key_unit(key: str) -> tuple[str, float] | None:
    """The unit of a cited value by its key: the last word of the key that names one (`chunk_bytes`,
    `b4.333.composite.us.p99`, `lat_us.p50`, `cpu_ms_skip_mode`, `preload_mib_s`), None for a count; a part
    with the word `milli` holds thousandths of its unit (the Check 3 program's `ns_px_milli`, `milli_mib_s`)."""
    units = {suffix: (dim, factor) for suffix, dim, factor in KEY}
    for part in reversed([p.lower() for p in re.split(r"[.#:\[\]]", key) if p]):
        words = part.split("_")
        scale = 1e-3 if "milli" in words else 1.0
        for i, word in enumerate(words):  # the first unit word of the part: `ns_px` is ns (per pixel)
            pair = "_".join(words[i : i + 2])
            if i + 1 < len(words) and pair in units:
                return units[pair][0], units[pair][1] * scale
            if word == "min" and (i == 0 or i + 1 < len(words)):
                continue  # `min` is minutes only as the last word (`interval_min`), else a minimum
            if word in units and (word != "s" or i):  # a lone `s` part is no unit
                return units[word][0], units[word][1] * scale
    return None


def prose_unit(after: str) -> str | None:
    """The unit word right after a number (`64 KiB`, `23.2 ms`, `5 %`), None when there is none."""
    m = UNIT_AFTER.match(after)
    return m.group(1) if m else None


def to_number(text: str) -> float | None:
    """A prose number (`2 097 152`, `23.2`, `0x1000`) as a float."""
    t = text.replace(" ", "").replace("\u202f", "").replace("\u2009", "")
    try:
        return float(int(t, 16)) if t.lower().startswith("0x") else float(t)
    except ValueError:
        return None


def decimals(text: str) -> int:
    return len(text.split(".", 1)[1]) if "." in text else 0


def in_prose_unit(value: float, key: str, unit: str | None) -> float | None:
    """The cited value expressed in the prose's unit; None when the dimensions differ. A key without a
    unit holds the base unit of the prose's dimension (bytes, seconds, Hz); a percentage is as written."""
    ku = key_unit(key)
    pu = PROSE.get(unit) if unit else None
    if pu is None:
        return value
    if ku is None:
        return value if pu[0] == "ratio" else value / pu[1]
    if ku[0] != pu[0]:
        return None
    return value * ku[1] / pu[1]


def shows(number: str, unit: str | None, value: str, key: str, approx: bool = False) -> bool:
    """Whether the prose `number unit` shows the cited value of `key` at the prose's precision (an
    approximate number, after \u2248 or ~, at its significant digits: \u2248 127 000 shows 126 692)."""
    n, v = to_number(number), to_number(value)
    if n is None or v is None:
        return True  # not a numeric citation: nothing to compare
    shown = in_prose_unit(v, key, unit)
    if shown is None:
        return False
    d = decimals(number)
    if approx and d == 0 and n:
        digits = number.replace(" ", "").replace("\u202f", "")
        d = -(len(digits) - len(digits.rstrip("0")))
    if abs(shown - n) <= 1e-9 * max(1.0, abs(n)):
        return True
    return abs(round(shown, d) - n) < 0.5 * 10.0 ** (-d)


def render(value: float, key: str, unit: str | None, places: int) -> str | None:
    """The value written in the prose's unit at `places` decimals (integers of five digits and more in
    groups of three, as the documents write them); None when the dimensions differ."""
    shown = in_prose_unit(value, key, unit)
    if shown is None:
        return None
    if places == 0:
        s = str(round(shown))
        neg = s.startswith("-")
        s = s.lstrip("-")
        if len(s) >= 5:
            s = " ".join(s[max(0, i - 3) : i] for i in range(len(s), 0, -3)[::-1])
        return ("-" if neg else "") + s
    return f"{shown:.{places}f}"
