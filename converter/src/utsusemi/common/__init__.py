# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""What every part of the converter shares (docs/design/architecture.md section 4): the external tool
runner with its pinned-version check (`run`, P-SUB-1, INV-CONV-2), deterministic JSON (`json_dump`,
P-OUT-1), content hashes, the repository-output guard of the data rule (P-REPO-1) and the shared error
base (P-ERR-1). It imports nothing of the converter's other packages."""

from __future__ import annotations

from . import jsonout
from .errors import ConverterError, MissingInputError
from .hashing import fnv1a64, key_hash, name_hash, sha256_file, sha256_hex
from .jsonout import JsonObject, JsonValue, as_json, as_json_object, json_dump, json_dumps
from .repo import FONTS_DIR, PACKAGE_DIR, REPO_ROOT, DataRuleError, existing, outside_repo, repo_file
from .runner import CompletedBytes, CompletedText, ToolMissingError, ToolVersionError, resolve, run

__all__ = [
    "FONTS_DIR",
    "PACKAGE_DIR",
    "REPO_ROOT",
    "CompletedBytes",
    "CompletedText",
    "ConverterError",
    "DataRuleError",
    "JsonObject",
    "JsonValue",
    "MissingInputError",
    "ToolMissingError",
    "ToolVersionError",
    "as_json",
    "as_json_object",
    "existing",
    "fnv1a64",
    "json_dump",
    "json_dumps",
    "jsonout",
    "key_hash",
    "name_hash",
    "outside_repo",
    "repo_file",
    "resolve",
    "run",
    "sha256_file",
    "sha256_hex",
]
