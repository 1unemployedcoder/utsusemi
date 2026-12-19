# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""External programs, each only at its pinned version (docs/design/style.md P-SUB-1, INV-CONV-2,
ADR-0059): the one place of the converter that imports `subprocess`.

A tool is resolved to one executable, which is checked before it runs and is then the file that runs:
- Homebrew tools (`tools/versions.toml` `[brew]`): the executable must lie in the keg of the pinned
  formula version under this Mac's Homebrew prefix, measured (`<brew --prefix>/Cellar/<formula>/<pin>/`,
  not any folder that happens to be named Cellar), and its own `--version` must print the pin's upstream
  version exactly (the pin without Homebrew's `_<revision>` suffix; a modified or locally patched build,
  which x264 marks with a suffix to its build number, is refused);
- tools this repository builds (`[openbgi] commit`: the OpenBGI tools and the reference player): the
  build stamp the build script writes beside the binary (`<dest>/STAMP` for `<dest>/bin/<binary>`)
  must name the pinned commit and record the binary's SHA-256, and the binary must have that digest -
  so what runs is the file the pinned build wrote; for the reference player the stamp's patch list
  (`patch=<file> <SHA-256>` lines) must also be the pinned one, `[openbgi_patches]`, in file-name order,
  as the build script applies them (ruling LR-60: a player built before a patch landed is refused).
A tool that is missing raises ToolMissingError (exit 3), one off its pin ToolVersionError naming the
tool, the pinned and the found version (exit 1). One exception, a player's conversion only (`utsusemi
make-psp --any-homebrew-version`, lane PUBLISH: a player's Homebrew has moved past the pins): with
$UTSUSEMI_TOOLS set to `homebrew-any`, a Homebrew tool is taken from the formula's keg whatever its
version, once it prints a version of the tool's form, and the package's manifest records what was taken
(`taken`); the gate and data-check never set it. Fixed arguments and thread counts are the caller's
(subsystems/converter.md section 5). Recording every input in the build manifest is the other half of
INV-CONV-2; it arrives with the manifest (`psp.manifest`)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import IO, Literal, overload

from .errors import ConverterError, MissingInputError
from .hashing import sha256_file
from .repo import REPO_ROOT

VERSIONS = REPO_ROOT / "tools" / "versions.toml"
TOOLS_ENV = "UTSUSEMI_TOOLS"
ANY_HOMEBREW = "homebrew-any"  # a player's conversion: Homebrew's version of a tool when its pin's keg is absent
FETCHED = "fetched"  # a player's conversion: the encoders fetched from their publishers (common.fetch; Windows)
TOOLS_DIR = REPO_ROOT / ".tools"
HOMEBREW_BIN = (Path("/opt/homebrew/bin"), Path("/usr/local/bin"))  # Apple silicon's, an Intel Mac's
# Windows: a console program started by one without a console (the patcher's window) opens no console of its own
NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# what run() returns, for callers' annotations (only this module imports subprocess)
CompletedText = subprocess.CompletedProcess[str]
CompletedBytes = subprocess.CompletedProcess[bytes]


class ToolMissingError(MissingInputError):
    """The tool is not installed or not built (exit 3)."""


class ToolVersionError(ConverterError):
    """The tool found is not the pinned one (exit 1)."""


@dataclass(frozen=True)
class BrewTool:
    """A Homebrew-installed program: `formula` names its `[brew]` pin."""

    formula: str
    version_args: tuple[str, ...]
    pattern: str  # one group: the upstream version in the program's own version output
    prefix: str = ""  # put before the group to compare with the pin (x264's build number: "r3222")


@dataclass(frozen=True)
class BuiltTool:
    """A program this repository builds into .tools/<folder>/bin/<binary> from the `[openbgi]` commit."""

    folder: str
    binary: str
    build: str  # the script that builds it
    patched: bool = False  # built with the pinned patches ([openbgi_patches]) applied: its stamp lists them


TOOLS: dict[str, BrewTool | BuiltTool] = {
    "ffmpeg": BrewTool("ffmpeg", ("-version",), r"^ffmpeg version (\S+)"),
    "ffprobe": BrewTool("ffmpeg", ("-version",), r"^ffprobe version (\S+)"),
    "lame": BrewTool("lame", ("--version",), r"^LAME .*\bversion (\S+)"),
    # x264's version: 0.<api>.<build> <commit>; a build off a release commit or with local changes carries
    # a suffix to the build number (`+<n>`, `M`): only the bare number followed by the commit is accepted
    "x264": BrewTool("x264", ("--version",), r"^x264 \d+\.\d+\.(\d+) [0-9a-f]{7,}$", prefix="r"),
    # GNU make, Homebrew's `gmake`: the engine's host builds the tests and tools run (ruling LR-79: Apple's make 3.81
    # keeps whole-second mtimes; tools/flags.mk refuses it)
    "gmake": BrewTool("make", ("--version",), r"^GNU Make (\S+)$"),
    "openbgi": BuiltTool("openbgi", "openbgi", "tools/build-openbgi.sh"),
    "openbgi-player": BuiltTool("openbgi-player", "openbgi", "tools/build-openbgi-player.sh", patched=True),
    "openbgi-headless": BuiltTool("openbgi-player", "openbgi-headless", "tools/build-openbgi-player.sh", patched=True),
}


def pins(versions: Path = VERSIONS) -> dict[str, str]:
    """The pin of every tool of TOOLS, from tools/versions.toml (the only place a version is written)."""
    with versions.open("rb") as f:
        doc = tomllib.load(f)
    out = {}
    for name, tool in TOOLS.items():
        out[name] = str(doc["brew"][tool.formula] if isinstance(tool, BrewTool) else doc["openbgi"]["commit"])
    return out


def default_path(name: str) -> Path | None:
    """Where the tool is looked for: PATH for Homebrew tools, .tools/ for the built ones."""
    tool = TOOLS[name]
    if isinstance(tool, BuiltTool):
        return TOOLS_DIR / tool.folder / "bin" / tool.binary
    found = shutil.which(name)
    return Path(found) if found else None


@cache
def _brew_prefix(brew: str) -> Path:
    """The Homebrew prefix `brew` reports (`brew --prefix`), once per brew executable."""
    p = subprocess.run([brew, "--prefix"], capture_output=True, text=True, timeout=60, check=False)
    out = p.stdout.strip()
    if p.returncode != 0 or not out:
        raise ToolVersionError(f"brew: `{brew} --prefix` printed no prefix (exit {p.returncode})")
    return Path(out).resolve()


def brew_prefix() -> Path:
    """This Mac's Homebrew prefix, measured: the brew on PATH asked for it (cached per brew executable)."""
    brew = shutil.which("brew")
    if brew is None:
        raise ToolMissingError("brew: not found on PATH; the Homebrew tools are pinned to kegs of its prefix")
    return _brew_prefix(str(Path(brew).absolute()))


def homebrew_path(path: str, bins: Sequence[Path] = HOMEBREW_BIN) -> str:
    """The search path `path` with the first Homebrew of `bins` before the rest: an application the Finder starts gets
    the system's folders only, and Homebrew's programs lie outside them."""
    brew = next((str(b) for b in bins if (b / "brew").is_file()), None)
    return path if brew is None else os.pathsep.join([brew, *(x for x in path.split(os.pathsep) if x != brew)])


def homebrew_missing() -> list[str]:
    """The formulas of a player's encoders (ffmpeg with ffprobe, lame, x264) whose programs Homebrew does not hold: on
    PATH there is none, or one that lies outside the formula's keg. ToolMissingError without Homebrew."""
    cellar = brew_prefix() / "Cellar"
    out: dict[str, None] = {}
    for name in ("ffmpeg", "ffprobe", "lame", "x264"):
        tool, exe = TOOLS[name], default_path(name)
        assert isinstance(tool, BrewTool)
        if exe is None or not exe.resolve().is_relative_to(cellar / tool.formula):
            out[tool.formula] = None
    return list(out)


def _brew_version(name: str, tool: BrewTool, exe: Path, pin: str) -> str:
    real = exe.resolve()
    cellar = brew_prefix() / "Cellar"
    if not real.is_relative_to(cellar) or len(real.relative_to(cellar).parts) < 3:
        raise ToolVersionError(
            f"{name}: {real} is not in a keg of the Homebrew prefix ({cellar}); pinned {tool.formula} {pin} "
            f"(brew install {tool.formula})"
        )
    formula, keg = real.relative_to(cellar).parts[:2]
    if formula == tool.formula and keg != pin and os.environ.get(TOOLS_ENV) == ANY_HOMEBREW:
        return _any_version(name, tool, exe, keg)
    if formula != tool.formula or keg != pin:
        raise ToolVersionError(
            f"{name}: pinned {tool.formula} {pin}, found {formula} {keg} ({real}); "
            f"brew install {tool.formula} (or brew upgrade {tool.formula}) to {pin}"
        )
    p = subprocess.run([str(exe), *tool.version_args], capture_output=True, text=True, timeout=60, check=False)
    m = re.search(tool.pattern, p.stdout + p.stderr, re.M)
    found = tool.prefix + m.group(1) if m else "unknown"
    upstream = pin.split("_")[0]  # Homebrew's revision suffix is not part of the program's version
    if found != upstream:
        raise ToolVersionError(f"{name}: pinned {pin} (prints {upstream}), found a program printing {found} ({real})")
    return pin


def _any_version(name: str, tool: BrewTool, exe: Path, keg: str) -> str:
    """A player's Homebrew keg off the pin (see the module text): taken when the program prints a version of the
    tool's form; its keg is what `taken` reports."""
    p = subprocess.run([str(exe), *tool.version_args], capture_output=True, text=True, timeout=60, check=False)
    if not re.search(tool.pattern, p.stdout + p.stderr, re.M):
        raise ToolVersionError(f"{name}: {exe} prints no {tool.formula} version; brew reinstall {tool.formula}")
    return keg


def taken(name: str) -> str:
    """The version of tool `name` a conversion takes now: its pin, or with $UTSUSEMI_TOOLS=homebrew-any the keg
    found off the pin, `<keg> (pinned <pin>)` (the manifest records it)."""
    pin = pins(VERSIONS)[name]
    tool = TOOLS[name]
    if isinstance(tool, BrewTool) and os.environ.get(TOOLS_ENV) == FETCHED:
        from . import fetch

        p = fetch.pins(VERSIONS, fetch.platform_key()).get(tool.formula)
        return f"{p.version} (fetched {p.url}, pinned {pin})" if p else f"none fetched (pinned {pin})"
    exe = resolve(name)
    st = exe.stat()
    got = _checked(name, str(exe), st.st_mtime_ns, st.st_size, str(VERSIONS))
    return pin if got == pin else f"{got} (pinned {pin})"


def start_converter(argv: Sequence[str]) -> subprocess.Popen[str]:
    """The converter's own interpreter in a child process with `argv` (argv[0] must be it: no external program,
    which only `run` starts, each at its pin), its stdout and stderr piped as text: the patcher's run of make-psp,
    whose progress it reads line by line (cli.patcher)."""
    import sys

    if not argv or argv[0] != sys.executable:
        raise ConverterError(f"start_converter: {argv[:1]} is not this interpreter ({sys.executable})")
    return subprocess.Popen(
        list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
        creationflags=NO_WINDOW,
    )  # fmt: skip


def _stamp(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and key not in out:
            out[key] = value
    return out


def _patch_list(stamp_path: Path) -> list[str]:
    """A stamp's patch lines, `<file> <SHA-256>`, in the order the build applied them."""
    lines = stamp_path.read_text(encoding="utf-8").splitlines()
    return [x.removeprefix("patch=") for x in lines if x.startswith("patch=")]


def pinned_patches(versions: Path = VERSIONS) -> list[str]:
    """The reference player's pinned patches (`[openbgi_patches]`, file name = SHA-256) as its build stamp lists them:
    `<file> <SHA-256>`, in file-name order."""
    with versions.open("rb") as f:
        doc = tomllib.load(f)
    return [f"{k} {v}" for k, v in sorted(doc.get("openbgi_patches", {}).items())]


def _check_patches(name: str, tool: BuiltTool, stamp_path: Path, versions: Path) -> None:
    have, want = _patch_list(stamp_path), pinned_patches(versions)
    if have == want:
        return
    built = {x.split(" ")[0]: x for x in have}
    missing = [x.split(" ")[0] for x in want if x.split(" ")[0] not in built]
    changed = [x.split(" ")[0] for x in want if x.split(" ")[0] in built and built[x.split(" ")[0]] != x]
    extra = sorted(set(built) - {x.split(" ")[0] for x in want})
    why = (
        "; ".join(
            part
            for part in (
                f"built without {', '.join(missing)}" if missing else "",
                f"built with another {', '.join(changed)}" if changed else "",
                f"built with {', '.join(extra)}, which the pin no longer lists" if extra else "",
            )
            if part
        )
        or "its patches applied in another order"
    )
    raise ToolVersionError(f"{name}: {stamp_path} against [openbgi_patches]: {why}; run {tool.build}")


def _built_version(name: str, tool: BuiltTool, exe: Path, pin: str, versions: Path) -> str:
    stamp_path = exe.resolve().parent.parent / "STAMP"
    if not stamp_path.is_file():
        raise ToolVersionError(f"{name}: no build stamp {stamp_path}; pinned commit {pin}: run {tool.build}")
    stamp = _stamp(stamp_path)
    commit = stamp.get("commit", "unknown")
    if commit != pin:
        raise ToolVersionError(
            f"{name}: pinned commit {pin}, found a build of {commit} ({stamp_path}); run {tool.build}"
        )
    want = stamp.get(f"sha256.{tool.binary}")
    if want is None:
        raise ToolVersionError(f"{name}: the stamp {stamp_path} records no SHA-256 of {tool.binary}; run {tool.build}")
    have = sha256_file(exe)
    if have != want:
        raise ToolVersionError(
            f"{name}: {exe} is not the binary the build of {pin} wrote (SHA-256 {have}, stamp {want}); run {tool.build}"
        )
    if tool.patched:
        _check_patches(name, tool, stamp_path, versions)
    return pin


@cache
def _checked(name: str, exe: str, mtime_ns: int, size: int, versions: str) -> str:
    """The pinned version, once the executable passed its check (cached per file state and pin file)."""
    tool = TOOLS[name]
    pin = pins(Path(versions))[name]
    if isinstance(tool, BrewTool):
        return _brew_version(name, tool, Path(exe), pin)
    return _built_version(name, tool, Path(exe), pin, Path(versions))


def _fetched(name: str, tool: BrewTool, versions: Path) -> Path:
    """A player's encoder from its publisher's pinned build (common.fetch: kept only at its SHA-256, each file checked
    against its record at every use)."""
    import sys

    from . import fetch

    binary = f"{name}.exe" if sys.platform == "win32" else name
    return fetch.executable(tool.formula, binary, versions)


def resolve(name: str, executable: Path | None = None, versions: Path = VERSIONS) -> Path:
    """The executable of tool `name` (or `executable`, an explicit path to the same tool), checked
    against its pin: ToolMissingError when absent, ToolVersionError when off the pin. With $UTSUSEMI_TOOLS=fetched
    a Homebrew tool is its publisher's pinned build instead (`_fetched`)."""
    if name not in TOOLS:
        raise ToolMissingError(f"{name}: not a tool the converter knows (common.runner.TOOLS)")
    tool = TOOLS[name]
    if executable is None and isinstance(tool, BrewTool) and os.environ.get(TOOLS_ENV) == FETCHED:
        return _fetched(name, tool, versions)
    exe = executable if executable is not None else default_path(name)
    tool = TOOLS[name]
    hint = f"run {tool.build}" if isinstance(tool, BuiltTool) else f"brew install {tool.formula}"
    if exe is None or not exe.is_file() or not os.access(exe, os.X_OK):
        raise ToolMissingError(f"{name}: not found ({exe if exe is not None else 'not on PATH'}); {hint}")
    exe = exe.absolute()
    st = exe.stat()
    _checked(name, str(exe), st.st_mtime_ns, st.st_size, str(versions))
    return exe


@overload
def run(
    name: str,
    args: Sequence[str],
    *,
    text: Literal[True],
    executable: Path | None = ...,
    input: str | None = ...,
    timeout: float | None = ...,
    env: Mapping[str, str] | None = ...,
    output: IO[str] | Literal["capture", "inherit"] = ...,
) -> CompletedText: ...


@overload
def run(
    name: str,
    args: Sequence[str],
    *,
    text: Literal[False] = ...,
    executable: Path | None = ...,
    input: bytes | None = ...,
    timeout: float | None = ...,
    env: Mapping[str, str] | None = ...,
    output: IO[str] | Literal["capture", "inherit"] = ...,
) -> CompletedBytes: ...


def run(
    name: str,
    args: Sequence[str],
    *,
    text: bool = False,
    executable: Path | None = None,
    input: str | bytes | None = None,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
    output: IO[str] | Literal["capture", "inherit"] = "capture",
) -> CompletedText | CompletedBytes:
    """Run tool `name` (resolve() checks it first) with `args`; never raises on a non-zero exit (the
    caller reads `returncode`). `output`: "capture" (stdout and stderr captured), "inherit" (the
    terminal's: the interactive player) or an open file that takes both."""
    exe = resolve(name, executable)
    out: int | IO[str] | None
    err: int | None
    if output == "capture":
        out, err = subprocess.PIPE, subprocess.PIPE
    elif output == "inherit":
        out, err = None, None
    else:
        out, err = output, subprocess.STDOUT
    return subprocess.run(
        [str(exe), *args],
        input=input,
        stdout=out,
        stderr=err,
        text=text,
        timeout=timeout,
        env=dict(env) if env is not None else None,
        creationflags=0 if output == "inherit" else NO_WINDOW,
        check=False,
    )
