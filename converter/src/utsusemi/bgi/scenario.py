# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Format facts: OpenBGI format documentation; operand counts and token names, provenance.md PF-6.
"""Compiled scenario files (`BurikoCompiledScriptVer1.00`).

Container (docs/dev/formats/scenario.md in OpenBGI): the 28-byte magic, a
u32 header size counted from 0x1C, the import names, the exports (name,
dword offset), zero padding to a multiple of 16, then the token stream
(32-bit words) and the string table. String operands are byte offsets from
the start of the token stream; the stream ends where the lowest referenced
string begins. Tokens below 0x100 are the base machine, tokens from 0x100
are the game's own commands (handlers in its system programs, `._bp`).
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass

from ..common import ConverterError

SCN_MAGIC = b"BurikoCompiledScriptVer1.00\0"

PUSH, ADDR, LOCAL, STR = 0x00, 0x01, 0x02, 0x03
LOAD, STORE, STORE2 = 0x08, 0x09, 0x0A
JCC = 0x19
CALLFN = 0x1C
ARGS = 0x3F
SRCINFO = 0x7B
LINE = 0x7F
LINEINFO = 0xFE

# inline operand counts: format facts, verified by the census's two independent argument counts (the stack
# simulation of the token stream and the decompiled text agree on every command; provenance.md PF-6, R-22)
_OPERANDS = {PUSH: 1, ADDR: 1, LOCAL: 1, STR: 1, LOAD: 1, STORE: 1, STORE2: 1, JCC: 1, ARGS: 1, LINE: 2, SRCINFO: 3}

# base-token mnemonics (provenance.md PF-6); the rest of 0x00-0xFF is named
# by the game's dispatch table when one is given
BASE_NAMES = {
    0x00: "push",
    0x01: "addr",
    0x02: "local",
    0x03: "str",
    0x08: "load",
    0x09: "store",
    0x0A: "store2",
    0x10: "push_fp",
    0x11: "set_fp",
    0x18: "jmp",
    0x19: "jcc",
    0x1A: "call",
    0x1B: "ret",
    0x1C: "callfn",
    0x1D: "setret",
    0x1E: "try",
    0x1F: "endtry",
    0x20: "add",
    0x21: "sub",
    0x22: "mul",
    0x23: "div",
    0x24: "mod",
    0x25: "and",
    0x26: "or",
    0x27: "xor",
    0x28: "not",
    0x29: "shl",
    0x2A: "shr",
    0x2B: "sar",
    0x30: "eq",
    0x31: "ne",
    0x32: "le",
    0x33: "ge",
    0x34: "lt",
    0x35: "gt",
    0x38: "land",
    0x39: "lor",
    0x3A: "lnot",
    0x3F: "args",
    0x7B: "srcinfo",
    0x7F: "line",
    0xF2: "rawcall",
    0xFE: "lineinfo",
}


class ScenarioError(ConverterError):
    pass


def operand_count(token: int) -> int:
    return _OPERANDS.get(token, 0)


@dataclass(frozen=True)
class Token:
    offset: int  # byte offset in the token stream
    token: int
    operands: tuple[int, ...]


@dataclass(frozen=True)
class ScnFile:
    imports: tuple[str, ...]
    exports: tuple[tuple[str, int], ...]
    base: int  # file offset of the token stream
    code: bytes
    strings: bytes
    headerless: bool = False
    tokens: tuple[Token, ...] = ()

    def string_at(self, off: int) -> str | None:
        """The string a `str`/`line` operand points to (None when outside the table)."""
        s = off - len(self.code)
        if s < 0 or s >= len(self.strings):
            return None
        end = self.strings.find(b"\0", s)
        raw = self.strings[s : end if end >= 0 else len(self.strings)]
        return raw.decode("cp932", "replace")


def is_scenario(data: bytes) -> bool:
    return data.startswith(SCN_MAGIC)


def _cstr(data: bytes, pos: int, limit: int) -> tuple[str, int]:
    end = data.find(b"\0", pos, limit)
    if end < 0:
        raise ScenarioError("unterminated name in the header")
    try:
        return data[pos:end].decode("cp932"), end + 1
    except UnicodeDecodeError as exc:  # X-FUZZ-1 found it: a malformed name is the decoder's own error
        raise ScenarioError(f"a name in the header at {pos:#x} is not CP932: {exc.reason}") from exc


def _parse_header(data: bytes) -> tuple[list[str], list[tuple[str, int]], int]:
    """(imports, exports, base): the header up to the token stream, padding checked."""
    if not is_scenario(data):
        raise ScenarioError("not a BurikoCompiledScriptVer1.00 file")
    if len(data) < 0x24:
        raise ScenarioError("header truncated")
    (hdr,) = struct.unpack_from("<I", data, 0x1C)
    base = 0x1C + hdr
    if hdr < 8 or base > len(data) or base & 3:
        raise ScenarioError(f"bad header size {hdr:#x}")
    pos = 0x20
    (n_imp,) = struct.unpack_from("<I", data, pos)
    pos += 4
    if n_imp > 256:
        raise ScenarioError(f"{n_imp} imports")
    imports = []
    for _ in range(n_imp):
        name, pos = _cstr(data, pos, base)
        imports.append(name)
    if pos + 4 > base:
        raise ScenarioError("export count missing")
    (n_exp,) = struct.unpack_from("<I", data, pos)
    pos += 4
    exports = []
    for _ in range(n_exp):
        name, pos = _cstr(data, pos, base)
        if pos + 4 > base:
            raise ScenarioError("export list truncated")
        (off,) = struct.unpack_from("<I", data, pos)
        pos += 4
        exports.append((name, off))
    if any(data[pos:base]):
        raise ScenarioError("non-zero header padding")
    return imports, exports, base


def _walk_tokens(data: bytes, base: int) -> tuple[list[Token], int]:
    """(tokens, string table start): the stream walked until it meets the lowest referenced string."""
    size = len(data)
    str_start = size - base
    q = base
    tokens: list[Token] = []
    while q + 4 <= size and q - base < str_start:
        (t,) = struct.unpack_from("<I", data, q)
        k = operand_count(t)
        if q + 4 + 4 * k > size:
            raise ScenarioError(f"token {t:#x} at {q - base:#x} runs past the end")
        ops = struct.unpack_from(f"<{k}I", data, q + 4) if k else ()
        ref = None
        if t in (STR, LINE):
            ref = ops[0]
        elif t == SRCINFO:
            ref = ops[2]
        if ref is not None and ref < str_start:
            str_start = ref
        tokens.append(Token(q - base, t, ops))
        q += 4 + 4 * k
    if q - base != str_start:
        raise ScenarioError(f"token stream ends at {q - base:#x}, strings begin at {str_start:#x}")
    return tokens, str_start


def parse(data: bytes) -> ScnFile:
    imports, exports, base = _parse_header(data)
    tokens, str_start = _walk_tokens(data, base)
    code = data[base : base + str_start]
    strings = data[base + str_start :]
    if strings and strings[-1] != 0:
        raise ScenarioError("string table does not end with a NUL")
    for name, off in exports:
        if off >= len(code) or off & 3:
            raise ScenarioError(f"export {name!r} at {off:#x} outside the code")
    return ScnFile(tuple(imports), tuple(exports), base, code, strings, False, tuple(tokens))


def iter_tokens(f: ScnFile) -> Iterator[Token]:
    return iter(f.tokens)


def build(imports: list[str], exports: list[tuple[str, int]], words: list[int], strings: bytes) -> bytes:
    """A scenario file image (tests): the token words are written as given."""
    head = bytearray()
    head += struct.pack("<I", len(imports))
    for n in imports:
        head += n.encode("cp932") + b"\0"
    head += struct.pack("<I", len(exports))
    for n, off in exports:
        head += n.encode("cp932") + b"\0" + struct.pack("<I", off)
    hdr_len = 0x1C + 4 + len(head)  # bytes up to the end of the export list
    base = hdr_len + (16 - hdr_len % 16)
    out = bytearray(SCN_MAGIC)
    out += struct.pack("<I", base - 0x1C)
    out += head
    out += bytes(base - len(out))
    for w in words:
        out += struct.pack("<I", w & 0xFFFFFFFF)
    out += strings
    return bytes(out)


# ---- system programs (`._bp`) ---------------------------------------------------------------


def parse_program(data: bytes) -> dict[str, int]:
    """The `._bp` file header: u32 code offset (0x10), u32 code size, 8 zero bytes."""
    if len(data) < 0x10:
        raise ScenarioError("program shorter than its header")
    code_off, code_size, z0, z1 = struct.unpack_from("<IIII", data)
    if code_off != 0x10:
        raise ScenarioError(f"program code offset {code_off:#x}, expected 0x10")
    if z0 or z1:
        raise ScenarioError("program header padding is not zero")
    if code_off + code_size > len(data):
        raise ScenarioError(f"program code area {code_size} runs past the file ({len(data)})")
    return {"code_size": code_size, "trailing_bytes": len(data) - code_off - code_size}
