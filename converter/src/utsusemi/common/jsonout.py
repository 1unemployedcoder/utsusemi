# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Deterministic JSON for every machine-readable output of the command line (docs/design/style.md
P-OUT-1, G-DET-1): keys sorted, fixed separators, ASCII only, so that two runs on the same inputs print
the same bytes whatever the hash seed (INV-CONV-1)."""

from __future__ import annotations

import json
import sys
from typing import IO, Any

from .errors import ConverterError

# A JSON document at an input/output boundary (a profile table, a report, a command's document): a JSON
# value, not a record - records between the converter's steps are frozen dataclasses (P-DATA-1).
type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None
type JsonObject = dict[str, JsonValue]


class NotJsonError(ConverterError):
    """A document that holds a value JSON cannot carry (a bug of the code that built it)."""


def as_json(v: object) -> JsonValue:
    """`v` as a JSON value (dicts with string keys, lists and tuples, strings, numbers, booleans, None),
    checked all the way down: the boundary where a document built from records becomes an output."""
    if v is None or isinstance(v, bool | int | float | str):
        return v
    if isinstance(v, list | tuple):
        return [as_json(x) for x in v]
    if isinstance(v, dict) and all(isinstance(k, str) for k in v):
        return {k: as_json(x) for k, x in v.items()}
    raise NotJsonError(f"not a JSON value: {type(v).__name__}")


def as_json_object(v: object) -> JsonObject:
    """`v` as a JSON object (as_json, and an object at the top)."""
    doc = as_json(v)
    if not isinstance(doc, dict):
        raise NotJsonError(f"not a JSON object: {type(v).__name__}")
    return doc


def obj(v: JsonValue) -> JsonObject:
    """A JSON value read back as an object (a document this converter wrote or parsed); anything else fails."""
    if not isinstance(v, dict):
        raise NotJsonError(f"not a JSON object: {type(v).__name__}")
    return v


def items(v: JsonValue) -> list[JsonValue]:
    """A JSON value read back as an array."""
    if not isinstance(v, list):
        raise NotJsonError(f"not a JSON array: {type(v).__name__}")
    return v


def objs(v: JsonValue) -> list[JsonObject]:
    """A JSON array of objects."""
    return [obj(x) for x in items(v)]


def text(v: JsonValue) -> str:
    """A JSON value read back as a string."""
    if not isinstance(v, str):
        raise NotJsonError(f"not a JSON string: {type(v).__name__}")
    return v


def integer(v: JsonValue) -> int:
    """A JSON value read back as an integer (a boolean is not one)."""
    if not isinstance(v, int) or isinstance(v, bool):
        raise NotJsonError(f"not a JSON integer: {type(v).__name__}")
    return v


def json_dumps(doc: Any) -> str:
    """The canonical text of `doc`: sorted keys, `,` and `:` without spaces, `\\u` escapes for any
    non-ASCII character; floats as Python's shortest round-trip form; NaN and infinities refused."""
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def json_dump(doc: Any, out: IO[str] | None = None) -> None:
    """Write `doc` as one line of canonical JSON (json_dumps) to `out` (default: standard output)."""
    stream = sys.stdout if out is None else out
    stream.write(json_dumps(doc) + "\n")
    stream.flush()
