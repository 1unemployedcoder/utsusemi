# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: docs/design/subsystems/converter.md sections 4 and 5 (the manifest, reproducible builds),
# resources.md section 2 (integrity), spec/formats.toml `[pack.header]` package_id, ADR-0059, ruling LR-4.
"""The build manifest and the package on disk (docs/design/subsystems/converter.md section 4, `manifest`).

The manifest (`manifest.json`, canonical JSON, `common.json_dumps`) records what reproduces the package: the inputs
by SHA-256 (the caller names them), the pinned external tools (`tools/versions.toml`: the Homebrew pins of lame, x264
and ffmpeg, the fonts' SHA-256), the converter (the SHA-256 over the SHA-256 of every file that decides its output:
the package's sources, the specs, `converter/uv.lock`, `tools/versions.toml`; a commit cannot name a tree with
changes, and git is not one of the pinned tools `common.run` may call), every pack's SHA-256 taken with its
`package_id` and `header_crc32` zeroed (ruling LR-4), and the package id: the first 16 bytes of the SHA-256 of the
manifest's canonical JSON without the id, which every pack's header then holds.

`write` writes the packs into the output folder one asset at a time (`pack.Package.write`, replacing the packs and the
manifest of an earlier build there), hashing them as written, then the manifest, stamps the id and the header CRC into
every pack's header in place, reads every file back to hash it against the manifest and re-reads the package mapped
in place (`reread`: INV-DATA-2, INV-MEM-6, INV-AUD-4): a package is gigabytes, so no step holds more than an asset."""

from __future__ import annotations

import hashlib
import mmap
import os
import tomllib
import traceback
from collections.abc import Iterable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import cast

from ..common import ConverterError, JsonObject, json_dumps, sha256_hex
from ..common.repo import PACKAGE, repo_file
from ..common.runner import VERSIONS, pins
from ..gen import formats as gf
from .pack import HEADER, Package, stamp
from .reread import reread

FORMAT = "utsusemi-manifest/1"
NAME = "manifest.json"
TOOLS = ("ffmpeg", "lame", "x264")  # the external programs the back end runs
SOURCES = ((PACKAGE, (".py", ".c", ".h", ".json", ".toml")), ("spec", (".toml", ".json")))
FILES = ("converter/uv.lock", "tools/versions.toml")
CHUNK = 1 << 23  # the pieces a pack is read back in


class ManifestError(ConverterError):
    """A package whose packs on disk are not the ones the manifest records."""


def converter_digest() -> str:
    """The SHA-256 of the converter's files (see the module text): over each file's repository path and SHA-256, sorted
    (the same for a checkout and for the converter installed from it: common.repo)."""
    paths = {f: repo_file(f) for f in FILES}
    for folder, suffixes in SOURCES:
        at = repo_file(folder)
        files = [p for p in sorted(at.rglob("*")) if p.suffix in suffixes and "__pycache__" not in p.parts]
        paths |= {f"{folder}/{p.relative_to(at).as_posix()}": p for p in files}
    lines = sorted(f"{name}\0{sha256_hex(p.read_bytes())}\n" for name, p in paths.items())
    return sha256_hex("".join(lines).encode("utf-8"))


def tools(versions: Path = VERSIONS) -> dict[str, str]:
    """The pins of the external tools and the fonts (tools/versions.toml); in a player's conversion that took a
    Homebrew tool off its pin (common.runner, $UTSUSEMI_TOOLS), what it took."""
    from ..common import runner

    out = {name: pin for name, pin in pins(versions).items() if name in TOOLS}
    if os.environ.get(runner.TOOLS_ENV) in (runner.ANY_HOMEBREW, runner.FETCHED):
        out |= {name: runner.taken(name) for name in out if isinstance(runner.TOOLS[name], runner.BrewTool)}
    with versions.open("rb") as f:
        doc = tomllib.load(f)
    out |= {name: str(t["sha256"]) for name, t in doc.items() if name.startswith("font_")}
    return dict(sorted(out.items()))


def zeroed(data: bytes) -> bytes:
    """A pack's bytes with `package_id` and `header_crc32` zeroed: the bytes the manifest hashes."""
    h = replace(gf.PackHeader.unpack(data), package_id=bytes(16), header_crc32=0)
    return h.pack() + data[HEADER:]


def package_id(doc: Mapping[str, object]) -> bytes:
    """The package id of a manifest: its canonical JSON without the id, hashed, truncated to the header's field."""
    body = {k: v for k, v in doc.items() if k != "package_id"}
    return hashlib.sha256(json_dumps(body).encode("ascii")).digest()[:16]


def document(packs: Mapping[str, str], inputs: Mapping[str, str], converter: str) -> JsonObject:
    """The manifest of a package whose packs hash to `packs` (by name, with the id and the header CRC zeroed; see the
    module text)."""
    doc: JsonObject = {
        "format": FORMAT,
        "inputs": dict(sorted(inputs.items())),
        "tools": dict(tools()),
        "converter": converter,
        "packs": dict(sorted(packs.items())),
    }
    doc["package_id"] = package_id(doc).hex()
    return doc


def write(
    out: Path, package: Package, inputs: Mapping[str, str], converter: str
) -> tuple[JsonObject, dict[str, list[int]]]:
    """The package in `out` (see the module text): its manifest and, per class, its asset count and bytes."""
    for old in sorted(out.glob("*.usp")):
        old.unlink()
    (out / NAME).unlink(missing_ok=True)
    doc = document(package.write(out), inputs, converter)
    pid = bytes.fromhex(str(doc["package_id"]))
    for name in sorted(package.parts):
        with (out / name).open("r+b") as f:
            head = f.read(HEADER)
            f.seek(0)
            f.write(stamp(head, pid))
    (out / NAME).write_text(json_dumps(doc) + "\n", encoding="ascii")
    if {name: _zeroed_sha256(out / name) for name in sorted(package.parts)} != doc["packs"]:
        raise ManifestError("the packs on disk are not the ones the manifest records")
    with mapped(out, package.parts) as files:  # re-read as mapped, in place
        classes = reread(files, package.identities, package.kinds, package.entry, package.extra)
    return doc, classes


@contextmanager
def mapped(out: Path, names: Iterable[str]) -> Iterator[Mapping[str, bytes]]:
    """The packs `names` as written in `out`, each mapped read-only in place (a package is gigabytes: no copy in
    memory); their readers (the re-read, the budget) only slice, unpack and hash the bytes, which a mapped file's view
    gives as they are. A reader that raises leaves its slices of the views in its frames, which the error's traceback
    keeps alive: those frames are cleared before the views close, so the reader's error is the one raised (ruling
    LR-92), not the close's `BufferError`."""
    with ExitStack() as stack:
        files: dict[str, memoryview] = {}
        for name in sorted(names):
            fh = stack.enter_context((out / name).open("rb"))
            mm = stack.enter_context(mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ))
            files[name] = stack.enter_context(memoryview(mm))
        try:
            yield cast("Mapping[str, bytes]", files)
        except BaseException as e:
            traceback.clear_frames(e.__traceback__)  # the finished readers' frames, with their slices
            raise
        finally:
            files.clear()


def _zeroed_sha256(path: Path) -> str:
    """The SHA-256 of a pack file's bytes with `package_id` and `header_crc32` zeroed (`zeroed`), read in pieces."""
    with path.open("rb") as f:
        h = hashlib.sha256(zeroed(f.read(HEADER)))
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()
