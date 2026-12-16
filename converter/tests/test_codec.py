# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""T-CODEC (docs/design/testing.md): the converter's generated Python and the runtime's generated C
agree byte for byte. INV-DATA-5: every instruction decodes — known opcode, exact operand count, enums
in range, labels inside the unit, variable indices inside [limits] — or is refused with the runtime's
error, by the C decoder and the Python decoder alike.

- random valid ops (seeded) -> the Python encoder -> the C decoder (engine/tests/test_gen.c, built by
  tools/engine-check.mk with Apple clang, the host flags and sanitizers) -> the same operands;
- every struct of spec/formats.toml packed in Python with random fields -> read by the C readers -> the
  same fields;
- invalid headers and operands -> US_E_VM_BAD_HEADER / US_E_VM_BAD_OP, the same in C and in Python.
"""

from __future__ import annotations

import os
import random
import re
import struct
import subprocess
from collections.abc import Callable
from dataclasses import MISSING, fields
from pathlib import Path
from typing import Any

import pytest

from utsusemi.common import runner
from utsusemi.gen import formats, ops

ROOT = Path(__file__).resolve().parents[2]
SEED = 20261129
UNITS = 40


@pytest.fixture(scope="module")
def test_gen(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("engine-check")
    cmd = [
        str(runner.resolve("gmake")),
        "-s",
        f"-j{os.cpu_count() or 1}",  # the engine's sources side by side
        "-f",
        str(ROOT / "tools" / "engine-check.mk"),
        f"OUT={out}",
        f"{out}/host/test_gen",
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return out / "host" / "test_gen"


def _c(binary: Path, mode: str, data: bytes, tmp: Path) -> list[str]:
    f = tmp / f"{mode}.bin"
    f.write_bytes(data)
    run = subprocess.run([str(binary), mode, str(f)], check=True, capture_output=True, text=True)
    return run.stdout.splitlines()


# ---- random valid ops -------------------------------------------------------------------------------------


def _value(o: ops.Operand, rng: random.Random) -> int:
    def var(writable: bool) -> int:
        kinds = [*ops.VAL_LIMITS] if writable else [*ops.VAL_LIMITS, ops.ValKind.IMM, ops.ValKind.SYS]
        kind = rng.choice(sorted(kinds))
        if kind in ops.VAL_LIMITS:
            idx = rng.randrange(ops.VAL_LIMITS[kind])
        elif kind == ops.ValKind.SYS:
            idx = rng.choice(sorted(ops.SYS_VALUES))
        else:
            idx = rng.randrange(1 << 28)
        return int(kind) << 28 | idx

    gen: dict[str, Callable[[], int]] = {
        "range": lambda: rng.randint(o.lo, o.hi),
        "enum": lambda: rng.choice(sorted(ops.ENUMS[o.ref])),
        "flags": lambda: rng.randrange(1 << 32) & ops.FLAG_MASKS[o.ref],
        "val": lambda: var(False),
        "var": lambda: var(True),
        "target": lambda: rng.choice([rng.randrange(ops.LIMITS["objects"]), *sorted(ops.TARGETS)]),
        "asset": lambda: rng.choice(
            [0, rng.choice(sorted(ops.ASSET_GROUPS[o.ref])) << ops.ASSET_INDEX_BITS | rng.randrange(1 << 20)]
        ),
        "label": lambda: 0,  # fixed once the unit's layout is known
    }
    if o.kind in gen:
        return gen[o.kind]()
    return rng.randint(-(1 << 31), (1 << 31) - 1) if o.signed else rng.randrange(1 << 32)


def _random_op(cls: type[ops.Op], rng: random.Random) -> ops.Op:
    spec = cls.SPEC
    values: dict[str, Any] = {o.name: _value(o, rng) for o in spec.fixed}
    if spec.list_name:
        n = rng.randrange(ops.LIMITS["choice_options"] + 1)
        values[spec.count_name] = n
        values[spec.list_name] = tuple(rng.randrange(1 << 32) for _ in range(n))
    return cls(**values)


def _with_labels(unit: list[ops.Op], rng: random.Random) -> list[ops.Op]:
    """Each label pointed at a random instruction of the unit (relative to the next instruction)."""
    starts, at = [], 0
    for op in unit:
        starts.append(at)
        at += len(ops.encode(op))
    out = []
    for op, start in zip(unit, starts, strict=True):
        size = len(ops.encode(op))
        labels = {o.name: rng.choice(starts) - (start + size) for o in op.SPEC.fixed if o.kind == "label"}
        out.append(type(op)(**{**{f.name: getattr(op, f.name) for f in fields(op)}, **labels}))
    return out


def _expect(words: list[int]) -> list[str]:
    lines, pc = ["unit"], 0
    while pc < len(words):
        op, nxt = ops.decode(words, pc)
        spec = op.SPEC
        vals = [getattr(op, o.name) & 0xFFFFFFFF for o in spec.fixed]
        vals += list(getattr(op, spec.list_name)) if spec.list_name else []
        lines.append(" ".join(["op", str(pc), spec.name, str(nxt - pc - 1), *map(str, vals)]))
        pc = nxt
    return lines


def _units(words_per_unit: list[list[int]]) -> bytes:
    out = b""
    for words in words_per_unit:
        out += struct.pack(f"<I{len(words)}I", len(words), *words)
    return out


def test_random_ops_round_trip(test_gen: Path, tmp_path: Path) -> None:
    rng = random.Random(SEED)
    classes = sorted(ops.OPS.values(), key=lambda c: c.SPEC.code)
    units, want = [], []
    for _ in range(UNITS):
        picked = [*classes, *rng.choices(classes, k=len(classes))]  # every op at least once per unit
        rng.shuffle(picked)
        unit = _with_labels([_random_op(c, rng) for c in picked], rng)
        words = ops.encode_unit(unit)
        decoded, pc = [], 0
        while pc < len(words):
            op, pc = ops.decode(words, pc)
            decoded.append(op)
        assert decoded == unit, "the Python decoder does not invert the Python encoder"
        units.append(words)
        want += _expect(words)
    assert _c(test_gen, "ops", _units(units), tmp_path) == want


# ---- invalid instructions ----------------------------------------------------------------------------------


def _hdr(code: int, n: int) -> int:
    return code | n << 8


J, C = ops.JumpOp.SPEC.code, ops.ChoiceOp.SPEC.code
LEVEL_OP = ops.ObjSetOp  # an op with a level, an enum, flags, a target and an asset
BAD: list[tuple[str, list[int], str]] = [
    ("reserved header bits", [_hdr(J, 1) | 1 << 16, 0], "US_E_VM_BAD_HEADER"),
    ("unknown opcode", [0x00], "US_E_VM_BAD_OP"),
    ("unknown opcode 0xFF", [0xFF], "US_E_VM_BAD_OP"),
    ("operand count of a fixed op", [_hdr(J, 2), 0, 0], "US_E_VM_BAD_HEADER"),
    ("past the unit's end", [_hdr(J, 1)], "US_E_VM_BAD_HEADER"),
    ("list count disagrees", [_hdr(C, 5), 1 << 28 | 0, 0, 3, 7, 8], "US_E_VM_BAD_HEADER"),
    ("label before the unit", [_hdr(J, 1), (-3) & 0xFFFFFFFF], "US_E_VM_BAD_OP"),
    ("label past the unit", [_hdr(J, 1), 1], "US_E_VM_BAD_OP"),
]


def _bad_operand(cls: type[ops.Op], name: str, word: int) -> list[int]:
    """A valid instance of cls with one operand word replaced."""
    rng = random.Random(SEED)
    op = _random_op(cls, rng)
    words = ops.encode(op)
    i = [o.name for o in cls.SPEC.fixed].index(name)
    if any(o.kind == "label" for o in cls.SPEC.fixed):
        raise AssertionError("pick an op without labels")
    words[1 + i] = word
    return words


def _operand_cases() -> list[tuple[str, list[int], str]]:
    bc = ops
    return [
        ("level above its range", _bad_operand(LEVEL_OP, "opacity", 257), "US_E_VM_BAD_OP"),
        ("enum out of range", _bad_operand(LEVEL_OP, "blend", max(bc.ENUMS["blend"]) + 1), "US_E_VM_BAD_OP"),
        ("unknown flag bit", _bad_operand(LEVEL_OP, "flags", 1 << 31), "US_E_VM_BAD_OP"),
        ("object index beyond limits.objects", _bad_operand(LEVEL_OP, "obj", bc.LIMITS["objects"]), "US_E_VM_BAD_OP"),
        (
            "asset class outside the classes",
            _bad_operand(LEVEL_OP, "asset", 31 << bc.ASSET_INDEX_BITS | 1),
            "US_E_VM_BAD_OP",
        ),
        (  # INV-DATA-2: a picture operand naming a sound (ruling LR-4's operand classes)
            "asset class outside the operand's group",
            _bad_operand(LEVEL_OP, "asset", formats.CLASSES["voice"] << bc.ASSET_INDEX_BITS | 1),
            "US_E_VM_BAD_OP",
        ),
        ("curve beyond limits.curves", _bad_operand(ops.BgFadeOp, "curve", bc.LIMITS["curves"]), "US_E_VM_BAD_OP"),
        # ruling LR-19 item 1: the softness is analysis note A-17 section 5.3's 0 .. 15, which fx draws (no more)
        ("softness above its range", _bad_operand(ops.BgRuleOp, "soft", 16), "US_E_VM_BAD_OP"),
        ("softness far above its range", _bad_operand(ops.CommitRuleOp, "soft", 255), "US_E_VM_BAD_OP"),
        ("val kind unknown", _bad_operand(ops.SetOp, "src", 0xF << 28), "US_E_VM_BAD_OP"),
        ("var of an immediate", _bad_operand(ops.SetOp, "dst", int(ops.ValKind.IMM) << 28), "US_E_VM_BAD_OP"),
        (
            "var index beyond its limit",
            _bad_operand(ops.SetOp, "dst", int(ops.ValKind.REG) << 28 | bc.LIMITS["regs"]),
            "US_E_VM_BAD_OP",
        ),
    ]


def test_invalid_instructions_are_refused_alike(test_gen: Path, tmp_path: Path) -> None:
    cases = BAD + _operand_cases()
    got = _c(test_gen, "ops", _units([w for _, w, _ in cases]), tmp_path)
    errors = [line for line in got if line.startswith("err ")]
    assert len(errors) == len(cases), got
    for (what, words, code), line in zip(cases, errors, strict=True):
        assert line == f"err 0 {code}", f"{what}: C says {line!r}"
        with pytest.raises(ops.OpsError) as exc:
            ops.decode(words, 0)
        assert exc.value.code == code, f"{what}: Python says {exc.value.code}"


def test_the_encoder_refuses_what_the_decoder_refuses() -> None:
    rng = random.Random(SEED)
    good = _random_op(LEVEL_OP, rng)
    for name, value in (("opacity", 257), ("obj", ops.LIMITS["objects"]), ("blend", 99)):
        bad = LEVEL_OP(**{**{f.name: getattr(good, f.name) for f in fields(good)}, name: value})
        with pytest.raises(ops.OpsError):
            ops.encode(bad)
    with pytest.raises(ops.OpsError):  # a label that lands inside an instruction
        ops.encode_unit([ops.JumpOp(target=1), ops.EndOp()])


def test_the_softness_is_a17s_range() -> None:
    """Ruling LR-19 item 1: a rule's softness is A-17 section 5.3's ramp parameter, 0 (the game's ramp) .. 15 (the
    most banded); the encoder refuses a softness above it, as both decoders do."""
    rng = random.Random(SEED)
    for cls in (ops.BgRuleOp, ops.CommitRuleOp):
        good = _random_op(cls, rng)
        values = {f.name: getattr(good, f.name) for f in fields(good)}
        top = cls(**{**values, "soft": 15})
        assert ops.decode(ops.encode(top), 0)[0] == top
        for soft in (16, 255):
            with pytest.raises(ops.OpsError) as exc:
                ops.encode(cls(**{**values, "soft": soft}))
            assert exc.value.code == "US_E_VM_BAD_OP", f"{cls.SPEC.name} soft {soft}"


# ---- formats ------------------------------------------------------------------------------------------------


def _field_value(code: str, rng: random.Random) -> Any:
    if code.endswith("s"):
        return bytes(rng.randrange(256) for _ in range(int(code[:-1])))
    bits = struct.calcsize(code) * 8
    return rng.randint(-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if code.islower() else rng.randrange(1 << bits)


def _formats(cls: Any, rng: random.Random) -> Any:
    """An instance with random fields; pads and fixed values (magic, version) keep their defaults."""
    codes = re.findall(r"\d+s|[BHIQbhiq]", cls.FORMAT.format[1:])
    values = {
        f.name: _field_value(code, rng) for f, code in zip(fields(cls), codes, strict=True) if f.default is MISSING
    }
    return cls(**values)


def _shown(v: int | bytes) -> str:
    """A field as test_gen prints it: integers in decimal, byte arrays in hex."""
    return v.hex() if isinstance(v, bytes) else str(v)


def test_formats_packed_in_python_read_in_c(test_gen: Path, tmp_path: Path) -> None:
    rng = random.Random(SEED)
    data, want = b"", []
    for name, cls in formats.STRUCTS.items():
        for _ in range(4):
            obj = _formats(cls, rng)
            raw = obj.pack()
            assert cls.unpack(raw) == obj
            cname = name.replace(".", "_")
            data += struct.pack("<I", len(cname)) + cname.encode() + struct.pack("<I", len(raw)) + raw
            shown = [f"{f.name.rstrip('_')}={_shown(getattr(obj, f.name))}" for f in fields(obj)]
            want.append(" ".join([cname, *shown]))
    assert _c(test_gen, "formats", data, tmp_path) == want
