# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""An unpacked bundle tried on the platform it is for (`bundle.py check`; .github/workflows/bundle.yml on the hosted
runners, the owner's Mac on the finished one), in a clean environment: the system's folders on PATH, nothing of Python's
or of a checkout's. Its own interpreter imports the extensions and the locked packages from the bundle only and takes
the pinned fonts; its launcher shows the window once (the patcher's --smoke); make-psp refuses a folder that is no copy
of the game. One problem a line; none: the bundle works that far. No game data is read."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

from .assemble import FREETYPE, Target

WINDOW_S = 120  # how long the launcher's window may take to report (a first start compiles and is checked)
IMPORTS = """
import json, sys, tkinter
import freetype, numpy
from fontTools import ttLib
from utsusemi.bgi import _native as bgi
from utsusemi.psp import _native as psp
from utsusemi.psp import target
from utsusemi import common
target.verified_fonts()
mods = (tkinter, freetype, numpy, ttLib, bgi, psp, common)
print(json.dumps({"python": sys.version.split()[0], "files": [m.__file__ for m in mods], "tk": tkinter.TkVersion,
                  "root": str(common.REPO_ROOT), "freetype": list(freetype.version()), "numpy": numpy.__version__}))
"""


def clean_env() -> dict[str, str]:
    """What a program started from the desktop gets, without anything of this shell."""
    if sys.platform == "win32":
        keep = ("SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "COMSPEC")
        env = {k: os.environ[k] for k in (*keep, "PROCESSOR_ARCHITECTURE", "PATHEXT") if k in os.environ}
        root = env.get("SYSTEMROOT", r"C:\Windows")
        return env | {"PATH": f"{root}\\System32;{root}"}
    return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(Path.home())}


def stand_in_eboot(path: Path) -> Path:
    """A PBP titled as the product build, holding nothing (a bundle not yet finished has no EBOOT)."""
    keys, value = b"TITLE\x00\x00\x00", b"Utsusemi\x00"
    sfo = b"\x00PSF" + struct.pack("<IIII", 0x0101, 36, 36 + len(keys), 1)
    sfo += struct.pack("<HHIII", 0, 0x0204, len(value), len(value), 0) + keys + value
    parts = [40, *[40 + len(sfo)] * 7]
    path.write_bytes(b"\x00PBP" + struct.pack("<9I", 0x10000, *parts) + sfo)
    return path


def _python(bundle: Path, target: Target, work: Path, *args: str) -> subprocess.CompletedProcess[str]:
    cmd = [str(bundle / target.prefix / target.python), "-I", "-B", "-X", "utf8", *args]
    return subprocess.run(
        cmd, capture_output=True, encoding="utf-8", env=clean_env(), cwd=work, timeout=600, check=False
    )


def imports(bundle: Path, target: Target, work: Path) -> tuple[dict[str, object], list[str]]:
    run = _python(bundle, target, work, "-c", IMPORTS)
    if run.returncode != 0:
        return {}, [f"the bundle's interpreter could not import its packages: {run.stderr.strip()[-2000:]}"]
    doc = json.loads(run.stdout)
    inside = str((bundle / target.prefix).resolve())
    files = [*doc["files"], doc["root"]]
    bad = [f"{f}: loaded from outside the bundle" for f in files if not Path(f).resolve().is_relative_to(inside)]
    if (got := ".".join(str(n) for n in doc["freetype"])) != FREETYPE:
        bad.append(f"the wheel's FreeType is {got}, the licence text shipped for it {FREETYPE}'s")
    return doc, bad


def window(bundle: Path, target: Target, work: Path) -> tuple[dict[str, object], list[str]]:
    """The launcher as a player starts it (a double click runs the same file), asked for one look at its window."""
    launcher, report = bundle / target.launcher, work / "window.json"
    if sys.platform == "win32":  # cmd strips the outer quotes: the two paths keep theirs
        cmd: str | list[str] = f'cmd /s /c ""{launcher}" --smoke "{report}""'
    else:
        cmd = [str(launcher), "--smoke", str(report)]
    run = subprocess.run(cmd, capture_output=True, text=True, env=clean_env(), cwd=work, timeout=WINDOW_S, check=False)
    end = time.monotonic() + WINDOW_S
    while time.monotonic() < end:  # Windows' launcher returns at once; the window reports when it has been shown
        try:
            doc = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            time.sleep(0.25)
            continue
        bad = [] if doc["fonts"] else ["the window does not find the bundle's fonts"]
        return doc, bad
    return {}, [f"the launcher showed no window (exit {run.returncode}): {run.stderr.strip()[-2000:]}"]


def refusal(bundle: Path, target: Target, work: Path) -> tuple[dict[str, object], list[str]]:
    """make-psp on an empty folder as the Steam copy: refused at its first step, nothing made."""
    shipped = bundle / target.share / "EBOOT.PBP"
    eboot = shipped if shipped.is_file() else stand_in_eboot(work / "EBOOT.PBP")
    (work / "no-copy").mkdir()
    args = ["--version", "steam", "--en", str(work / "no-copy"), "--eboot", str(eboot), "--out", str(work / "out")]
    run = _python(bundle, target, work, "-m", "utsusemi.cli", "make-psp", *args, "--json")
    try:
        result = json.loads(run.stdout)["result"]
    except (ValueError, KeyError):
        return {}, [f"make-psp gave no report (exit {run.returncode}): {(run.stdout + run.stderr).strip()[-2000:]}"]
    said = " ".join(result["problems"])
    bad = [] if run.returncode == 1 and result["failed_step"] == "identify" and "refused:" in said else [
        f"make-psp did not refuse an empty folder: exit {run.returncode}, step {result['failed_step']}"
    ]  # fmt: skip
    return {"exit": run.returncode, "said": said, "eboot": "the bundle's" if eboot == shipped else "a stand-in"}, bad


def check(bundle: Path, target: Target, work: Path) -> tuple[dict[str, object], list[str]]:
    """Every check of the module text: what each saw, and the problems."""
    doc: dict[str, object] = {}
    problems: list[str] = []
    for what, run in (("imports", imports), ("window", window), ("refusal", refusal)):
        doc[what], bad = run(bundle, target, work)
        problems += bad
    return doc, problems
