# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""A player's encoders, fetched from upstream on first use (lane PUBLISH, ruling LR-348): where no Homebrew pin can be
met (Windows; macOS keeps the Homebrew fallback, common.runner), `utsusemi make-psp --fetch-encoders` takes ffmpeg,
ffprobe, lame and x264 from the upstream builds tools/versions.toml pins per platform (`[player_encoders.<platform>.
<formula>]`: the build's URL and SHA-256, its version, the files taken from it, its licence and where its source is).
The project redistributes none of them: each is downloaded from its own publisher onto the player's machine.

A download is kept only when its SHA-256 is the pin's; its files go to the user's data folder (`cache_root`:
`<data>/utsusemi/encoders/<platform>/<formula>-<version>/`) with record.json (each file's SHA-256, checked again on
every later use, so a file changed after the fetch is fetched anew) and NOTICE.txt (the tool, its licence, its
upstream and its source), which the fetch also prints once. Tests use file:// URLs and synthetic archives; no test
reaches the network."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import tomllib
import urllib.request
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from .errors import ConverterError, MissingInputError

Opener = Callable[[str], IO[bytes]]


class FetchError(ConverterError):
    """A download that is not the pinned build, or an archive without a pinned file."""


@dataclass(frozen=True)
class Pin:
    formula: str
    url: str
    sha256: str
    version: str
    licence: str
    source: str
    files: Mapping[str, str]  # the archive's member (or the download itself, "") -> the file name it is kept as

    def folder(self, root: Path, platform: str) -> Path:
        return root / platform / f"{self.formula}-{self.version}"


def platform_key() -> str:
    """This machine's platform as the pins name it."""
    os_name = {"win32": "windows", "darwin": "macos"}.get(sys.platform, sys.platform)
    machine = os.environ.get("PROCESSOR_ARCHITECTURE", "") if sys.platform == "win32" else os.uname().machine
    arch = "arm64" if machine.lower() in ("arm64", "aarch64") else "x64"
    return f"{os_name}-{arch}"


def cache_root() -> Path:
    """The user's data folder for the encoders (`$UTSUSEMI_ENCODERS` when given)."""
    given = os.environ.get("UTSUSEMI_ENCODERS")
    if given:
        return Path(given)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "utsusemi" / "encoders"


def pins(versions: Path, platform: str) -> dict[str, Pin]:
    """The pinned upstream builds of `platform`, by Homebrew formula (ffmpeg's build gives ffprobe too)."""
    doc = tomllib.loads(versions.read_text(encoding="utf-8"))
    out = {}
    for formula, p in doc.get("player_encoders", {}).get(platform, {}).items():
        files = {str(k): str(v) for k, v in p["files"].items()}
        out[formula] = Pin(formula, p["url"], p["sha256"], p["version"], p["licence"], p["source"], files)
    return out


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def notice(pin: Pin) -> str:
    return (
        f"{pin.formula} {pin.version}: {pin.licence}, downloaded from {pin.url} (its publisher's build; "
        f"Utsusemi does not redistribute it). Its source: {pin.source}.\n"
    )


def fetch(pin: Pin, root: Path, platform: str, opener: Opener = urllib.request.urlopen) -> Path:
    """The pinned build into its folder (see the module text); its folder."""
    with opener(pin.url) as r:
        data = r.read()
    got = _sha256(data)
    if got != pin.sha256:
        raise FetchError(f"{pin.formula}: {pin.url} is not the pinned build (SHA-256 {got}, pinned {pin.sha256})")
    kept: dict[str, bytes] = {}
    if set(pin.files) == {""}:
        kept[pin.files[""]] = data
    else:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist())
            for member, as_name in pin.files.items():
                if member not in names:
                    raise FetchError(f"{pin.formula}: the pinned build has no {member}")
                kept[as_name] = z.read(member)
    folder = pin.folder(root, platform)
    folder.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{pin.formula}-", dir=folder.parent))
    for name, blob in kept.items():
        (tmp / name).write_bytes(blob)
        (tmp / name).chmod(0o755)
    record = {"url": pin.url, "sha256": pin.sha256, "files": {n: _sha256(b) for n, b in sorted(kept.items())}}
    (tmp / "record.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    (tmp / "NOTICE.txt").write_text(notice(pin), encoding="utf-8")
    if folder.exists():
        shutil.rmtree(folder)
    tmp.rename(folder)
    print(f"fetched {notice(pin)}", end="", file=sys.stderr)
    return folder


def current(pin: Pin, root: Path, platform: str) -> bool:
    """Whether the pin's folder holds its files as fetched (record.json's SHA-256 of each)."""
    folder = pin.folder(root, platform)
    rec = folder / "record.json"
    if not rec.is_file():
        return False
    doc = json.loads(rec.read_text(encoding="utf-8"))
    if doc.get("sha256") != pin.sha256 or set(doc.get("files", {})) != set(pin.files.values()):
        return False
    return all((folder / n).is_file() and _sha256((folder / n).read_bytes()) == h for n, h in doc["files"].items())


def executable(
    formula: str, binary: str, versions: Path, root: Path | None = None, platform: str | None = None,
    opener: Opener = urllib.request.urlopen,
) -> Path:  # fmt: skip
    """The file `binary` of the pinned build of `formula` for this platform, fetched first when its folder is not
    current."""
    platform = platform or platform_key()
    root = root or cache_root()
    pin = pins(versions, platform).get(formula)
    if pin is None:
        raise MissingInputError(f"{formula}: no pinned upstream build for {platform} (tools/versions.toml)")
    if binary not in pin.files.values():
        raise MissingInputError(f"{formula}: the pinned build for {platform} keeps no {binary}")
    if not current(pin, root, platform):
        fetch(pin, root, platform, opener)
    return pin.folder(root, platform) / binary
