# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The machine against the pins (docs/design/agents.md section 6; brief D5), the logic behind
tools/setup.sh: every component with the version found and the pin it must equal.

    setup.py [--install] [--json]

Check mode (the default) installs nothing; --install fetches what is missing: the PSPDEV release tarball (verified
against its SHA-256 in tools/versions.toml) into ~/pspdev, the converter's uv environment (`uv sync --locked`),
PSPLink's PSP side (tools/build-psplink.sh at `[psplinkusb]`'s commit, the one the PSPDEV release's host tools come
from, which check mode compares with the release's build.txt), PPSSPPHeadless and the OpenBGI tools and player (their
build scripts, at the pinned tag and commit), the Homebrew encoders, and the fonts (`[font_latin]`, `[font_cjk]` and
their bold weights `[font_latin_bold]`, `[font_cjk_bold]`: each file from its pinned URL into .tools/fonts/, kept only
when its SHA-256 equals the pin; the provisional faces of decision D2, replaced at the Stage 3 slice) and the face
cascade (`[face_cascade]`, the same way into .tools/faces/; decision D2 of wave 4). A version that differs from its pin
is an error with the command that fixes it. Exit 0 when every component is present at its pin, 1 otherwise, 2 usage.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSIONS = ROOT / "tools" / "versions.toml"
TOOLS = ROOT / ".tools"
FONTS = TOOLS / "fonts"
FONT_PINS = ("font_latin", "font_cjk", "font_latin_bold", "font_cjk_bold")
FILE_PINS = {**dict.fromkeys(FONT_PINS, FONTS), "face_cascade": TOOLS / "faces"}  # pinned data files: their folder


@dataclass(frozen=True)
class Component:
    name: str
    status: str  # ok | missing | mismatch
    have: str
    want: str
    pinned_in: str
    fix: str


def _out(cmd: list[str]) -> str:
    try:
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (run.stdout + run.stderr).strip() if run.returncode == 0 else ""


def _stamp(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.is_file() else []


def _cmp(name: str, have: str, want: str, pinned_in: str, fix: str) -> Component:
    status = "missing" if not have else ("ok" if have == want else "mismatch")
    return Component(name, status, have, want, pinned_in, "" if status == "ok" else fix)


def check(pins: dict[str, dict[str, str]]) -> list[Component]:
    v = "tools/versions.toml"
    out = [
        _cmp("macOS", platform.system(), "Darwin", "(the host)", "the tooling runs on macOS"),
        _cmp(
            "Xcode command line tools",
            "present" if _out(["xcode-select", "-p"]) else "",
            "present",
            "(the host)",
            "xcode-select --install",
        ),
    ]
    clang = re.search(r"Apple clang version (\S+)", _out(["clang", "--version"]))
    out.append(
        _cmp(
            "Apple clang",
            clang.group(1) if clang else "",
            pins["host"]["apple_clang"],
            f"{v} [host] (recorded)",
            "update the Command Line Tools",
        )
    )
    uv = re.search(r"uv (\S+)", _out(["uv", "--version"]))
    out.append(_cmp("uv", uv.group(1) if uv else "", pins["host"]["uv"], f"{v} [host] (recorded)", "brew install uv"))
    prefix = Path(pins["pspdev"]["prefix"]).expanduser()
    marker = prefix / "build.txt"
    out.append(
        _cmp(
            f"PSPDEV {pins['pspdev']['release']} (release marker build.txt)",
            hashlib.sha256(marker.read_bytes()).hexdigest() if marker.is_file() else "",
            pins["pspdev"]["marker_sha256"],
            f"{v} [pspdev]",
            "tools/setup.sh --install",
        )
    )
    gcc = _out([str(prefix / "bin" / "psp-gcc"), "-dumpversion"])
    out.append(
        _cmp(
            f"PSPDEV {pins['pspdev']['release']} (psp-gcc)",
            gcc,
            pins["pspdev"]["gcc"],
            f"{v} [pspdev]",
            "tools/setup.sh --install",
        )
    )
    out.append(_python())
    out += _locked()
    link = pins["psplinkusb"]["commit"]
    built = next((x.split()[1] for x in _lines(marker) if x.startswith("psplinkusb ") and len(x.split()) > 1), "")
    out.append(
        _cmp(
            "PSPLink host tools (pspsh, usbhostfs_pc: the PSPDEV release's build.txt)",
            built,
            link,
            f"{v} [psplinkusb]",
            "the PSPDEV release built them from another commit: pin [psplinkusb] to its build.txt line",
        )
    )
    have_link = _stamp(TOOLS / "psplinkusb" / "STAMP").get("commit", "")
    out.append(_cmp("PSPLink PSP side", have_link, link, f"{v} [psplinkusb]", "tools/build-psplink.sh"))
    tag = _stamp(TOOLS / "ppsspp" / "STAMP").get("tag", "")
    out.append(_cmp("PPSSPPHeadless", tag, pins["ppsspp"]["tag"], f"{v} [ppsspp]", "tools/build-ppsspp-headless.sh"))
    for label, folder, script in (
        ("OpenBGI tools", "openbgi", "build-openbgi.sh"),
        ("OpenBGI player", "openbgi-player", "build-openbgi-player.sh"),
    ):
        commit = _stamp(TOOLS / folder / "STAMP").get("commit", "")
        out.append(_cmp(label, commit, pins["openbgi"]["commit"], f"{v} [openbgi]", f"tools/{script}"))
    ft = sorted(TOOLS.glob("openbgi/freetype-*.tar.xz"))
    have_ft = ft[-1].name[len("freetype-") : -len(".tar.xz")] if ft else ""
    out.append(
        _cmp(
            "FreeType (OpenBGI build)",
            have_ft,
            pins["freetype"]["version"],
            f"{v} [freetype]",
            "tools/build-openbgi.sh",
        )
    )
    for name, want in pins["brew"].items():
        found = _out(["brew", "list", "--versions", name]).split()
        out.append(
            _cmp(
                f"Homebrew {name}",
                found[-1] if found else "",
                want,
                f"{v} [brew]",
                f"brew install {name} (or brew upgrade {name}) to {want}",
            )
        )
    out += _runner()
    out += [_pinned_file(sec, pins[sec]) for sec in FILE_PINS]
    return out


def _pinned_file(section: str, pin: dict[str, str]) -> Component:
    """A pinned data file (a font, the face cascade) in its .tools/ folder: present and verified when its SHA-256
    equals the pin."""
    folder = FILE_PINS[section]
    path = folder / pin["file"]
    have = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
    return _cmp(
        f"{'font' if section in FONT_PINS else 'data file'} {pin['file']} ({pin['release']})",
        have,
        pin["sha256"],
        f"tools/versions.toml [{section}]",
        f"tools/setup.sh --install (fetches the pinned URL into .tools/{folder.name}/)",
    )


def _runner() -> list[Component]:
    """Every external tool the converter runs, as the converter's own runner checks it
    (utsusemi.common.resolve, INV-CONV-2): what a conversion on this machine would accept or refuse."""
    try:
        from utsusemi import common
        from utsusemi.common import runner
    except ImportError as exc:
        return [Component("converter runner", "missing", "", "converter/uv.lock", "converter/uv.lock", str(exc))]
    pins = runner.pins()
    out = []
    for name in runner.TOOLS:
        try:
            common.resolve(name)
            status, fix = "ok", ""
        except common.ToolMissingError as exc:
            status, fix = "missing", str(exc)
        except common.ToolVersionError as exc:
            status, fix = "mismatch", str(exc)
        have = pins[name] if status == "ok" else ""
        out.append(Component(f"converter runner: {name}", status, have, pins[name], "tools/versions.toml", fix))
    return out


def _python() -> Component:
    want = (ROOT / "converter" / ".python-version").read_text(encoding="utf-8").strip()
    have = ".".join(platform.python_version_tuple()[:2])
    return _cmp(
        "Python (converter environment)", have, want, "converter/.python-version", "uv sync --locked (in converter/)"
    )


def _locked() -> list[Component]:
    """Every direct dependency of the converter at its locked version, in the environment this runs in."""
    lock = tomllib.loads((ROOT / "converter" / "uv.lock").read_text(encoding="utf-8"))
    py = tomllib.loads((ROOT / "converter" / "pyproject.toml").read_text(encoding="utf-8"))
    names = [re.split(r"[=<>\[ ]", d)[0] for d in py["project"]["dependencies"] + py["dependency-groups"]["dev"]]
    locked = {p["name"]: p["version"] for p in lock.get("package", [])}
    out = []
    for n in sorted(names):
        try:
            have = importlib.metadata.version(n)
        except importlib.metadata.PackageNotFoundError:
            have = ""
        out.append(_cmp(n, have, locked.get(n, "?"), "converter/uv.lock", "uv sync --locked (in converter/)"))
    return out


def _run(cmd: list[str], cwd: Path = ROOT) -> None:
    print(f"setup: {' '.join(cmd)}", file=sys.stderr)
    subprocess.run(cmd, cwd=cwd, check=True)


def _pspdev(pins: dict[str, str]) -> None:
    """The release tarball into build/, its SHA-256 against the pin, unpacked into the prefix's parent."""
    tarball = ROOT / "build" / Path(pins["url"]).name
    tarball.parent.mkdir(parents=True, exist_ok=True)
    _run(["curl", "-fL", "-o", str(tarball), pins["url"]])
    digest = hashlib.sha256(tarball.read_bytes()).hexdigest()
    if digest != pins["sha256"]:
        raise RuntimeError(f"{tarball.name}: SHA-256 {digest}, the pin says {pins['sha256']}")
    _run(["tar", "-xzf", str(tarball), "-C", str(Path(pins["prefix"]).expanduser().parent)])


def _fetch(pin: dict[str, str], folder: Path) -> None:
    """A pinned data file into its .tools/ folder: downloaded beside it, kept only when its SHA-256 equals the pin."""
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f"{pin['file']}.part"
    _run(["curl", "-fL", "-o", str(part), pin["url"]])
    digest = hashlib.sha256(part.read_bytes()).hexdigest()
    if digest != pin["sha256"]:
        part.unlink()
        raise RuntimeError(f"{pin['file']}: SHA-256 {digest}, the pin says {pin['sha256']}")
    part.replace(folder / pin["file"])


def install(found: list[Component], pins: dict[str, dict[str, str]]) -> None:
    todo = {c.name for c in found if c.status in ("missing", "mismatch")}
    if any(n.startswith("PSPDEV") for n in todo):
        _pspdev(pins["pspdev"])
    if todo & {"Python (converter environment)"} or any(
        c.pinned_in == "converter/uv.lock" for c in found if c.name in todo
    ):
        _run(["uv", "sync", "--locked"], ROOT / "converter")
    for name, script in (
        ("PSPLink PSP side", "build-psplink.sh"),
        ("PPSSPPHeadless", "build-ppsspp-headless.sh"),
        ("OpenBGI tools", "build-openbgi.sh"),
        ("OpenBGI player", "build-openbgi-player.sh"),
    ):
        if name in todo:
            _run([str(ROOT / "tools" / script)])
    for name in pins["brew"]:
        if f"Homebrew {name}" in todo and shutil.which("brew"):
            _run(["brew", "install", name])
    for sec, folder in FILE_PINS.items():
        if _pinned_file(sec, pins[sec]).name in todo:
            _fetch(pins[sec], folder)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="setup.sh", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--install", action="store_true")
    p.add_argument("--json", action="store_true")
    try:
        o = p.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    pins = tomllib.loads(VERSIONS.read_text(encoding="utf-8"))
    found = check(pins)
    if o.install:
        install(found, pins)
        found = check(pins)
    ok = all(c.status == "ok" for c in found)
    if o.json:
        print(json.dumps({"ok": ok, "components": [asdict(c) for c in found]}, sort_keys=True))
    else:
        for c in found:
            fix = f"  -> {c.fix}" if c.fix else ""
            print(f"{c.status:10} {c.name}: {c.have or '-'} (pin {c.want or '-'}, {c.pinned_in}){fix}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
