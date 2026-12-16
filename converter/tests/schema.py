# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""A validator for the subset of JSON Schema (draft 2020-12) that spec/schemas/cli/ uses: type (one or a
list), const, enum, properties, required, additionalProperties (false or a schema), items, minimum,
allOf, oneOf, not, $ref ("#/$defs/x" or "<file>#/$defs/x" beside the schema), $defs, and the annotations
$schema, $id, title, description. A schema using any other keyword is refused (`check_schema`), so no keyword can be
silently ignored."""

from __future__ import annotations

import json
from typing import Any

from utsusemi.common import REPO_ROOT

SCHEMAS = REPO_ROOT / "spec" / "schemas" / "cli"
KEYWORDS = {
    "type",
    "const",
    "enum",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "minimum",
    "allOf",
    "oneOf",
    "not",
    "$ref",
}
ANNOTATIONS = {"$schema", "$id", "title", "description", "$defs"}
TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}


def load(name: str) -> Any:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def _resolve(ref: str, here: str) -> tuple[Any, str]:
    file, _, pointer = ref.partition("#")
    file = file or here
    node = load(file)
    for part in pointer.strip("/").split("/") if pointer.strip("/") else []:
        node = node[part]
    return node, file


def check_schema(schema: Any, here: str, at: str = "$") -> list[str]:
    """Problems of a schema: an unknown keyword, an unknown type, a $ref that does not resolve."""
    if not isinstance(schema, dict):
        return [f"{at}: not an object"]
    bad = [f"{at}: keyword {k!r} is outside the supported subset" for k in schema if k not in KEYWORDS | ANNOTATIONS]
    types = schema.get("type")
    for t in types if isinstance(types, list) else [types] if types is not None else []:
        if t not in TYPES:
            bad.append(f"{at}: type {t!r}")
    if "$ref" in schema:
        try:
            _resolve(schema["$ref"], here)
        except (KeyError, OSError) as exc:
            bad.append(f"{at}: $ref {schema['$ref']} does not resolve ({exc})")
    for k, sub in schema.get("properties", {}).items():
        bad += check_schema(sub, here, f"{at}.{k}")
    for k, sub in schema.get("$defs", {}).items():
        bad += check_schema(sub, here, f"{at}.$defs.{k}")
    for k in ("items", "additionalProperties", "not"):
        if isinstance(schema.get(k), dict):
            bad += check_schema(schema[k], here, f"{at}.{k}")
    for k in ("allOf", "oneOf"):
        if k in schema and not (isinstance(schema[k], list) and schema[k]):
            bad.append(f"{at}: {k} is not a non-empty list")
        for i, sub in enumerate(schema.get(k, [])):
            bad += check_schema(sub, here, f"{at}.{k}[{i}]")
    return bad


def _type_ok(v: Any, t: str) -> bool:
    return {
        "object": isinstance(v, dict),
        "array": isinstance(v, list),
        "string": isinstance(v, str),
        "integer": isinstance(v, int) and not isinstance(v, bool),
        "number": isinstance(v, (int, float)) and not isinstance(v, bool),
        "boolean": isinstance(v, bool),
        "null": v is None,
    }[t]


def _combined(doc: Any, schema: Any, here: str, at: str) -> list[str]:
    """Where `doc` breaks the combining keywords of `schema`: allOf (every one), oneOf (exactly one), not."""
    out: list[str] = []
    for i, sub in enumerate(schema.get("allOf", [])):
        out += errors(doc, sub, here, f"{at}(allOf {i})")
    if "oneOf" in schema:
        matching = sum(1 for sub in schema["oneOf"] if not errors(doc, sub, here, at))
        if matching != 1:
            out.append(f"{at}: matches {matching} of the oneOf schemas, not exactly one")
    if "not" in schema and not errors(doc, schema["not"], here, at):
        out.append(f"{at}: matches a schema it must not")
    return out


def errors(doc: Any, schema: Any, here: str, at: str = "$") -> list[str]:
    """Where `doc` breaks `schema` (empty: valid)."""
    if "$ref" in schema:
        target, file = _resolve(schema["$ref"], here)
        return errors(doc, target, file, at)
    out = _combined(doc, schema, here, at)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(doc, t) for t in types):
            return [f"{at}: {doc!r:.60} is not {types}"]
    if "const" in schema and doc != schema["const"]:
        out.append(f"{at}: {doc!r:.60} is not {schema['const']!r}")
    if "enum" in schema and doc not in schema["enum"]:
        out.append(f"{at}: {doc!r:.60} is not one of {schema['enum']}")
    if "minimum" in schema and isinstance(doc, (int, float)) and doc < schema["minimum"]:
        out.append(f"{at}: {doc} < {schema['minimum']}")
    if isinstance(doc, dict):
        props = schema.get("properties", {})
        out += [f"{at}: missing {k!r}" for k in schema.get("required", []) if k not in doc]
        for k, v in doc.items():
            if k in props:
                out += errors(v, props[k], here, f"{at}.{k}")
            elif schema.get("additionalProperties") is False:
                out.append(f"{at}: unexpected {k!r}")
            elif isinstance(schema.get("additionalProperties"), dict):
                out += errors(v, schema["additionalProperties"], here, f"{at}.{k}")
    if isinstance(doc, list) and "items" in schema:
        for i, v in enumerate(doc):
            out += errors(v, schema["items"], here, f"{at}[{i}]")
    return out


def validate(doc: Any, command: str | None) -> list[str]:
    """`doc` against spec/schemas/cli/<command>.json (common.json when no command could be named)."""
    name = f"{command}.json" if command else "common.json"
    return errors(doc, load(name), name)
