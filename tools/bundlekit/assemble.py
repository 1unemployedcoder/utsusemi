# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. `packaging` (converter/uv.lock's dev group) orders the wheels' platform tags; the rest is stdlib.
"""What the player's bundle holds, file by file, made from pinned archives and this repository only:

- the interpreter: the pinned standalone CPython with Tk (tools/versions.toml `[player_python.<platform>]`), less what a
  player's conversion never runs (`Target.drop`);
- the locked packages the converter imports (converter/uv.lock: its dependencies and theirs, each the wheel of the
  platform, at its SHA-256), less their own tests;
- the converter's package, with the two C extensions built for that interpreter (`natives`): the one part a platform
  has to build itself; everything else is the same wherever the bundle is put together;
- in `<prefix>/share/utsusemi/` the repository's files the converter reads while it runs, under their repository paths
  (utsusemi.common.repo), the pinned fonts and, once finished, the EBOOT;
- the player's guide, LICENSE, NOTICE, `licenses/` with the text of every component, and the launcher.

Each file keeps where it came from (`Item.origin`): `upstream:<component>` for a member of a pinned archive,
`repo:<path>`, `native` (an extension), `made` (written here: the launcher, the app's Info.plist, the licences'
index)."""

from __future__ import annotations

import hashlib
import io
import plistlib
import shutil
import subprocess
import tarfile
import tomllib
import urllib.request
import zipfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, Any

from packaging import tags, utils

from publish import glob_rx

ROOT = Path(__file__).resolve().parents[2]
CONVERTER = "utsusemi-converter"  # its name in the lock
PACKAGE = "converter/src/utsusemi"
PACKAGE_FILES = (".py", ".pyi", ".c", ".h", ".json", ".toml")
SHARED = ("tools/versions.toml", "converter/uv.lock", "converter/setup.py")  # beside spec/'s .toml and .json
FONT_PINS = ("font_latin", "font_cjk", "font_latin_bold", "font_cjk_bold")
APP = "Utsusemi Patcher.app/Contents/"
GUIDE = "tools/bundlekit/PLAYER-GUIDE.txt"
FREETYPE = (
    "2.13.2"  # inside freetype-py's wheel, with HarfBuzz 8.3.0 (its setup-build-freetype.py): their texts are ours
)
Opener = Callable[[str], IO[bytes]]


class BundleError(Exception):
    """A bundle that cannot be made as it must be (exit 1)."""


@dataclass(frozen=True)
class Item:
    data: bytes
    origin: str
    executable: bool = False


@dataclass(frozen=True)
class Target:
    """A platform's bundle: where its parts lie in it and what it leaves out of CPython's archive."""

    key: str  # as tools/versions.toml and utsusemi.common.fetch name it
    prefix: str  # the interpreter's folder
    python: str  # the interpreter, below the prefix
    stdlib: str  # the standard library, below the prefix
    native: str  # an extension module's ending
    launcher: str
    platforms: tuple[str, ...]  # the wheels' platform tags, the best first
    drop: tuple[str, ...]  # globs of the archive's paths below python/

    @property
    def site(self) -> str:
        return f"{self.prefix}{self.stdlib}site-packages/"

    @property
    def share(self) -> str:
        return f"{self.prefix}share/utsusemi/"


# development tools (pip, IDLE, headers, import libraries), CPython's own test modules, Tk's demonstrations, and the
# bytecode an archive ships by its files' times (a zip keeps none exactly: bundle.py compiles it anew)
_DROP_LIB = ("ensurepip/**", "idlelib/**", "turtledemo/**", "test/**", "site-packages/**", "**/__pycache__/**")
MACOS_MIN = (14, 0)  # numpy's wheel for macOS 14 and later (it uses the system's Accelerate), the one the gate runs
TARGETS = {
    "macos-arm64": Target(
        key="macos-arm64",
        prefix=f"{APP}Resources/python/",
        python="bin/python3.14",
        stdlib="lib/python3.14/",
        native=".cpython-314-darwin.so",
        launcher=f"{APP}MacOS/utsusemi-patcher",
        platforms=tuple(tags.mac_platforms(MACOS_MIN, "arm64")),
        drop=(
            *("bin/idle*", "bin/pip*", "bin/pydoc*", "bin/python", "bin/python3", "bin/*-config", "include/**"),
            *("lib/pkgconfig/**", "lib/libpython*", "lib/itcl*/**", "lib/tk*/demos/**", "share/**"),
            *(f"lib/python3.14/{x}" for x in (*_DROP_LIB, "config-3.14-darwin/**")),
        ),
    ),
    "windows-x64": Target(
        key="windows-x64",
        prefix="python/",
        python="python.exe",
        stdlib="Lib/",
        native=".cp314-win_amd64.pyd",
        launcher="Utsusemi Patcher.cmd",
        platforms=("win_amd64",),
        drop=(
            *("include/**", "libs/**", "Scripts/**", "tcl/tk*/demos/**", "DLLs/_test*.pyd", "DLLs/_ctypes_test.pyd"),
            *(f"Lib/{x}" for x in _DROP_LIB),
        ),
    ),
}
# the locked packages' own tests, and what an installer would put beside the interpreter (fonttools: a manual page)
PACKAGE_DROP = ("**/tests/**", "*.data/data/**")


def version(root: Path = ROOT) -> str:
    doc = tomllib.loads((root / "converter" / "pyproject.toml").read_text(encoding="utf-8"))
    return str(doc["project"]["version"])


def name(target: Target, root: Path = ROOT) -> str:
    """The bundle's folder and zip."""
    return f"utsusemi-patcher-{version(root)}-{target.key}"


# ---- the pinned archives ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Fetcher:
    """The pinned downloads, kept under their SHA-256 in `folder` (the repository's ignored .tools/player)."""

    folder: Path
    opener: Opener = urllib.request.urlopen

    def get(self, url: str, sha256: str) -> bytes:
        kept = self.folder / sha256
        if kept.is_file() and hashlib.sha256(data := kept.read_bytes()).hexdigest() == sha256:
            return data
        with self.opener(url) as r:
            data = r.read()
        if (got := hashlib.sha256(data).hexdigest()) != sha256:
            raise BundleError(f"{url}: SHA-256 {got}, not the pinned {sha256}")
        self.folder.mkdir(parents=True, exist_ok=True)
        part = kept.with_suffix(".part")
        part.write_bytes(data)
        part.replace(kept)
        return data


def _dropped(path: str, globs: Iterable[str]) -> bool:
    return any(glob_rx(g).match(path) for g in globs)


def python_files(target: Target, archive: bytes, component: str) -> dict[str, Item]:
    """The interpreter's files from its archive (every member below python/), less what the target drops."""
    out: dict[str, Item] = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as tar:
        for m in tar:
            path = PurePosixPath(m.name)
            if m.isdir() or path.parts[0] != "python" or ".." in path.parts:
                continue
            rel = path.relative_to("python").as_posix()
            if _dropped(rel, target.drop):
                continue
            f = tar.extractfile(m) if m.isfile() else None
            if f is None:
                raise BundleError(f"{component}: {rel} is not a plain file (a zip for every system holds files only)")
            out[target.prefix + rel] = Item(f.read(), f"upstream:{component}", bool(m.mode & 0o111))
    if target.prefix + target.python not in out:
        raise BundleError(f"{component}: no {target.python} in the archive")
    return out


def python_licences(archive: bytes, component: str) -> dict[str, Item]:
    """The licence texts of CPython and of everything its build links, from the release's full archive."""
    out: dict[str, Item] = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as tar:
        for m in tar:
            path = PurePosixPath(m.name)
            if m.isfile() and path.parts[:2] == ("python", "licenses") and (f := tar.extractfile(m)) is not None:
                out[f"licenses/cpython/{path.name}"] = Item(f.read(), f"upstream:{component}")
    if not out:
        raise BundleError(f"{component}: the full archive holds no licence text")
    return out


@dataclass(frozen=True)
class Wheel:
    package: str
    version: str
    url: str
    sha256: str


def locked_wheels(lock: Mapping[str, Any], target: Target) -> list[Wheel]:
    """The wheel of each package the converter imports (the lock's dependencies of it, and theirs), the best for the
    target's platforms on the bundle's CPython."""
    packages = {str(p["name"]): p for p in lock["package"]}
    order = [
        *tags.cpython_tags((3, 14), ["cp314"], target.platforms),
        *tags.compatible_tags((3, 14), "cp314", target.platforms),
    ]
    rank = {t: i for i, t in reversed(list(enumerate(order)))}
    todo, seen, out = [str(d["name"]) for d in packages[CONVERTER]["dependencies"]], set[str](), []
    while todo:
        package = todo.pop(0)
        if package in seen:
            continue
        seen.add(package)
        p = packages[package]
        todo += [str(d["name"]) for d in p.get("dependencies", [])]
        best: tuple[int, Any] | None = None
        for w in p.get("wheels", []):
            found = utils.parse_wheel_filename(str(w["url"]).rsplit("/", 1)[-1])[3]
            at = min((rank[t] for t in found if t in rank), default=None)
            if at is not None and (best is None or at < best[0]):
                best = (at, w)
        if best is None:
            raise BundleError(f"{package}: the lock has no wheel for {target.key}")
        sha = str(best[1]["hash"]).removeprefix("sha256:")
        out.append(Wheel(package, str(p["version"]), str(best[1]["url"]), sha))
    return sorted(out, key=lambda w: w.package)


def wheel_files(target: Target, wheel: Wheel, data: bytes) -> tuple[dict[str, Item], dict[str, Item]]:
    """A wheel's files in site-packages, and its licence texts for licenses/<package>/."""
    files: dict[str, Item] = {}
    texts: dict[str, Item] = {}
    origin = f"upstream:{wheel.package} {wheel.version}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            path = PurePosixPath(info.filename)
            if info.is_dir() or _dropped(info.filename, PACKAGE_DROP):
                continue
            if ".." in path.parts or path.parts[0].endswith(".data"):
                raise BundleError(f"{wheel.package}: {path.parts[0]} needs an installer (the bundle unpacks a wheel)")
            item = Item(z.read(info), origin)
            files[target.site + info.filename] = item
            if path.parts[0].endswith(".dist-info") and path.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                texts[f"licenses/{wheel.package}/{'-'.join(path.parts[1:]).removeprefix('licenses-')}"] = item
    if not texts:
        raise BundleError(f"{wheel.package}: its wheel holds no licence text")
    return files, texts


# ---- this repository's part -------------------------------------------------------------------------------------


def repo_paths(root: Path, *folders: str) -> list[str]:
    """The repository's files below `folders`: tracked, or untracked and not ignored (the gate's view)."""
    cmd = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", *folders]
    out = subprocess.run(cmd, cwd=root, capture_output=True, check=True).stdout.decode("utf-8").split("\0")
    return sorted({p for p in out if p and (root / p).is_file()})


def converter_files(target: Target, root: Path, natives: Mapping[str, bytes]) -> dict[str, Item]:
    """The converter's package with the extensions, and what it reads beside it (utsusemi.common.repo)."""
    out: dict[str, Item] = {}
    for p in repo_paths(root, PACKAGE):
        if p.endswith(PACKAGE_FILES):
            rel = p.removeprefix("converter/src/")
            out[target.site + rel] = Item((root / p).read_bytes(), f"repo:{p}")
    want = {f"utsusemi/{part}/_native{target.native}" for part in ("bgi", "psp")}
    if set(natives) != want:
        raise BundleError(f"the extensions are {sorted(natives)}, not {sorted(want)}")
    out |= {target.site + p: Item(data, "native") for p, data in natives.items()}
    for p in (*SHARED, *(s for s in repo_paths(root, "spec") if s.endswith((".toml", ".json")))):
        out[target.share + p] = Item((root / p).read_bytes(), f"repo:{p}")
    return out


def fonts(target: Target, pins: Mapping[str, Any], fetch: Fetcher) -> dict[str, Item]:
    out = {}
    for section in FONT_PINS:
        pin = pins[section]
        data = fetch.get(str(pin["url"]), str(pin["sha256"]))
        out[f"{target.share}fonts/{pin['file']}"] = Item(data, f"upstream:{pin['release']}")
    return out


def launcher(target: Target) -> Item:
    """What the player opens: the window on the bundle's own interpreter, isolated, writing no bytecode."""
    run = "-I -B -X utf8 -m utsusemi.cli.patcher"
    if target.key.startswith("windows"):
        text = (
            "@echo off\n"
            'if not exist "%~dp0python\\pythonw.exe" (\n'
            "  echo Unpack the whole zip first, then start this file from the unpacked folder.\n"
            "  pause\n"
            "  exit /b 1\n"
            ")\n"
            f'start "" "%~dp0python\\pythonw.exe" {run} %*\n'
        )
        return Item(text.replace("\n", "\r\n").encode("ascii"), "made")
    text = (
        "#!/bin/sh\n"
        'here=$(cd "$(dirname "$0")/.." && pwd -P) || exit 1\n'
        f'exec "$here/Resources/python/{target.python}" {run} "$@"\n'
    )
    return Item(text.encode("ascii"), "made", True)


def info_plist(root: Path) -> Item:
    doc = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleExecutable": "utsusemi-patcher",
        "CFBundleIdentifier": "io.github.utsusemi.patcher",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "Utsusemi Patcher",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version(root),
        "CFBundleVersion": version(root),
        "LSArchitecturePriority": ["arm64"],  # the launcher is a script: no Rosetta is asked for it
        "LSMinimumSystemVersion": ".".join(str(n) for n in MACOS_MIN),
        "LSRequiresNativeExecution": True,
        "NSHighResolutionCapable": True,
    }
    return Item(plistlib.dumps(doc), "made")


def licence_index(python: str, wheels: Iterable[Wheel]) -> Item:
    """licenses/README.txt: each component the bundle carries, and where its text is."""
    rows = [
        ("Utsusemi (the patcher, the converter, the PSP program)", "MIT", "../LICENSE, ../NOTICE"),
        (f"CPython {python} (python-build-standalone), with the libraries it links", "PSF-2.0 and others", "cpython/"),
        *((f"{w.package} {w.version}", "see its text", f"{w.package}/") for w in wheels),
        (f"FreeType {FREETYPE} (inside freetype-py)", "FTL", "freetype/"),
        ("HarfBuzz 8.3.0 (inside freetype-py)", "MIT (old style)", "harfbuzz/"),
        ("Noto Sans, Noto Sans JP", "OFL-1.1", "noto-sans/, noto-sans-jp/"),
        ("PSPSDK, newlib (inside the PSP program)", "BSD style", "pspsdk/, newlib/"),
    ]
    lines = ["The licences of everything in this folder", "", *(f"- {a}: {b}; text in {c}" for a, b, c in rows), ""]
    lines += [
        "FreeType: portions of this software are copyright (c) 2023 The FreeType Project (www.freetype.org). All",
        "rights reserved.",
        "Windows: python/LICENSE.txt also has the terms of the Microsoft runtime files CPython is shipped with.",
        "Not in this folder: ffmpeg, LAME and x264, which the patcher runs as separate programs (Homebrew's on macOS,",
        "their publishers' builds, downloaded on the first run, on Windows), each under its own licence.",
        "",
    ]
    return Item("\n".join(lines).encode("ascii"), "made")


def assemble(
    target: Target, natives: Mapping[str, bytes], fetch: Fetcher, root: Path = ROOT
) -> dict[str, Item]:  # fmt: skip
    """The bundle's files by path, without the EBOOT, the bytecode and a signature (bundle.py finish adds them)."""
    pins = tomllib.loads((root / "tools" / "versions.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((root / "converter" / "uv.lock").read_text(encoding="utf-8"))
    pin = pins["player_python"][target.key]
    python = f"CPython {pin['version']}"
    out = python_files(target, fetch.get(pin["url"], pin["sha256"]), python)
    out |= python_licences(fetch.get(pin["licences_url"], pin["licences_sha256"]), python)
    wheels = locked_wheels(lock, target)
    for w in wheels:
        files, texts = wheel_files(target, w, fetch.get(w.url, w.sha256))
        if clash := sorted(set(files) & set(out)):
            raise BundleError(f"{w.package}: {clash[0]} is there already")
        out |= files | texts
    out |= converter_files(target, root, natives)
    out |= fonts(target, pins, fetch)
    for p in repo_paths(root, "third-party-licenses"):
        if not p.endswith("README.md"):
            out["licenses/" + p.removeprefix("third-party-licenses/")] = Item((root / p).read_bytes(), f"repo:{p}")
    out["licenses/README.txt"] = licence_index(str(pin["version"]).split("+")[0], wheels)
    for p in ("LICENSE", "NOTICE", GUIDE):
        out[p.rsplit("/", 1)[-1]] = Item((root / p).read_bytes(), f"repo:{p}")
    out[target.launcher] = launcher(target)
    if target.key.startswith("macos"):
        out[f"{APP}Info.plist"] = info_plist(root)
    return out


# ---- the extensions, on their own platform ----------------------------------------------------------------------


def build_natives(target: Target, fetch: Fetcher, work: Path, root: Path = ROOT) -> dict[str, bytes]:
    """The two C extensions built by the bundle's own CPython from a copy of the converter's build inputs (setuptools
    at its pin of converter/pyproject.toml), by their paths in site-packages."""
    pin = tomllib.loads((root / "tools" / "versions.toml").read_text(encoding="utf-8"))["player_python"][target.key]
    project = work / "project"
    for p in ("converter/setup.py", "converter/pyproject.toml", "converter/README.md", *repo_paths(root, PACKAGE)):
        dst = project / p.removeprefix("converter/")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / p, dst)
    with tarfile.open(fileobj=io.BytesIO(fetch.get(pin["url"], pin["sha256"])), mode="r:*") as tar:
        tar.extractall(work / "cpython", filter="data")
    python = work / "cpython" / "python" / target.python
    cmd = ["uv", "build", "--quiet", "--wheel", "--python", str(python), "--out-dir", str(work / "dist"), str(project)]
    run = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if run.returncode != 0:
        raise BundleError(f"the extensions did not build:\n{run.stderr[-4000:]}")
    (wheel,) = sorted((work / "dist").glob("*.whl"))
    with zipfile.ZipFile(wheel) as z:
        return {n: z.read(n) for n in z.namelist() if n.endswith(target.native)}
