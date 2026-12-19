# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The player's bundle: a folder a player unpacks and starts the patcher from, without git, a compiler or any
developer's tool, for macOS (Apple silicon) and Windows (x64).

    bundle.py build  --out DIR [--json]
    bundle.py check  --bundle DIR [--json]
    bundle.py finish --bundle DIR|ZIP --eboot FILE --out DIR [--terms FILE] [--json]

build: the bundle of the platform it runs on (bundlekit.assemble: the pinned standalone CPython with Tk, the locked
packages, the converter with its two C extensions built here, the pinned fonts, every licence text, the player's guide,
the launcher) as DIR/<name>/ and DIR/<name>.unfinished.zip, without the EBOOT: PSPDEV, which builds that, is on the
owner's Mac only. Downloads are kept, each at its pinned SHA-256, in the ignored .tools/player/.

check: an unpacked bundle, finished or not (or the DIR build wrote one into), tried on its own platform in a clean
environment (bundlekit.check).

finish, on the owner's Mac, for either platform: the bundle is assembled again here from the pins and this repository,
and what `build` made must equal it file for file but for the two extensions, which only their platform can build: so
nothing else of a build machine's enters a release. Then the EBOOT (the runtime's product build, told by its title), the
bytecode (compiled here by the pinned CPython, under relative names, checked by no file time), on the macOS app an ad
hoc signature (it seals the app; the bundle is neither notarised nor signed by a developer Apple knows), and the search
of every file (bundlekit.scan): any finding and there is no zip. Last DIR/<name>/, DIR/<name>.zip and its .sha256.

Exit 0 done; 1 the bundle is not what it must be (a difference, a finding, a failed check); 2 usage; 3 a missing
input (the names key, the EBOOT, a bundle)."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import publish
from bundlekit import assemble as asm
from bundlekit import check as chk
from bundlekit import scan
from bundlekit.assemble import ROOT, TARGETS, BundleError, Fetcher, Item, Target
from lintkit.names import KeyFileError

PLAYER = ROOT / ".tools" / "player"
EXECUTABLE, PLAIN = 0o100755, 0o100644


def here() -> Target:
    """The target of this machine."""
    system = {"darwin": "macos", "win32": "windows"}.get(sys.platform, sys.platform)
    arch = {"arm64": "arm64", "amd64": "x64", "x86_64": "x64"}.get(platform.machine().lower(), platform.machine())
    target = TARGETS.get(f"{system}-{arch}")
    if target is None:
        raise publish.UsageError(f"no bundle for {system}-{arch} ({', '.join(TARGETS)})")
    return target


def target_of(bundle: str) -> Target:
    """A bundle's target by its name (the folder's or the zip's)."""
    found = [t for t in TARGETS.values() if t.key in bundle]
    if len(found) != 1:
        raise publish.UsageError(f"{bundle}: names no bundle's platform ({', '.join(TARGETS)})")
    return found[0]


def outside(path: str) -> Path:
    out = Path(path).expanduser().resolve()
    if out == ROOT or ROOT in out.parents:
        raise publish.UsageError(f"{out}: inside this repository; a bundle goes outside it")
    return out


# ---- a bundle on disk -------------------------------------------------------------------------------------------


def write_tree(folder: Path, files: Mapping[str, Item]) -> None:
    if folder.exists():
        raise publish.UsageError(f"{folder} is there already: give another --out, or remove it")
    for path, item in files.items():
        f = folder / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(item.data)
        f.chmod(0o755 if item.executable else 0o644)


def write_zip(path: Path, top: str, files: Mapping[str, Item], date: tuple[int, int, int, int, int, int]) -> str:
    """The files under the folder `top`, sorted, all of one date, with their modes; the zip's SHA-256."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p, item in sorted(files.items()):
            info = zipfile.ZipInfo(f"{top}/{p}", date)
            info.create_system = 3  # the modes below are Unix's, whatever system writes the zip
            info.external_attr = (EXECUTABLE if item.executable else PLAIN) << 16
            z.writestr(info, item.data, zipfile.ZIP_DEFLATED, 9)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_bundle(path: Path) -> tuple[str, dict[str, bytes]]:
    """A bundle's name and its files, from its folder or its zip (whose one top folder is the name)."""
    if path.is_dir():
        files = {p.relative_to(path).as_posix(): p.read_bytes() for p in sorted(path.rglob("*")) if p.is_file()}
        return path.name, files
    if not path.is_file():
        raise publish.MissingInputError(f"{path}: no bundle")
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        tops = {n.split("/", 1)[0] for n in names}
        if len(tops) != 1 or any(".." in n.split("/") or "/" not in n for n in names):
            raise BundleError(f"{path}: not one folder with a bundle's files")
        return tops.pop(), {n.split("/", 1)[1]: z.read(n) for n in names}


def commit_date() -> tuple[int, int, int, int, int, int]:
    """This repository's last commit's date (UTC): every file of a zip has it, so the zip is the same each time."""
    cmd = ["git", "log", "-1", "--format=%cd", "--date=format-local:%Y %m %d %H %M %S"]
    out = subprocess.run(cmd, cwd=ROOT, env={"TZ": "UTC", "PATH": "/usr/bin:/bin"}, capture_output=True, check=True)
    y, mo, d, h, mi, s = (int(x) for x in out.stdout.split())
    return y, mo, d, h, mi, s


# ---- finishing --------------------------------------------------------------------------------------------------


def differences(built: Mapping[str, bytes], want: Mapping[str, Item]) -> list[str]:
    """Where what `build` made is not what this repository and the pins give."""
    out = [f"{p}: not in the bundle that was built" for p in sorted(set(want) - set(built))]
    out += [f"{p}: not a file of this repository or of a pinned archive" for p in sorted(set(built) - set(want))]
    return out + [f"{p}: other bytes than here" for p in sorted(set(want) & set(built)) if want[p].data != built[p]]


def bytecode(files: Mapping[str, Item], fetch: Fetcher, work: Path) -> dict[str, Item]:
    """The bytecode of every module of the bundle, compiled by the pinned CPython of this Mac (bytecode is the same on
    every platform of one version), its code under the module's path in the bundle, never checked against a file's
    time (a zip keeps none exactly)."""
    mac = TARGETS["macos-arm64"]
    pin = tomllib.loads((ROOT / "tools" / "versions.toml").read_text(encoding="utf-8"))["player_python"][mac.key]
    write_tree(work / "cpython", asm.python_files(mac, fetch.get(pin["url"], pin["sha256"]), "CPython"))
    tree = work / "tree"
    write_tree(tree, {p: i for p, i in files.items() if p.endswith(".py")})
    cmd = [str(work / "cpython" / mac.prefix / mac.python), "-I", "-B", "-m", "compileall", "-q", "-j", "0"]
    cmd += ["--invalidation-mode", "unchecked-hash", "-s", str(tree), str(tree)]
    run = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if run.returncode != 0:
        raise BundleError(f"the bytecode did not compile: {(run.stdout + run.stderr).strip()[-2000:]}")
    out = {}
    for f in sorted(tree.rglob("*.pyc")):
        rel = f.relative_to(tree).as_posix()
        source = rel.replace("__pycache__/", "").rsplit(".", 2)[0] + ".py"
        out[rel] = Item(f.read_bytes(), files[source].origin)
    return out


def sign(folder: Path) -> None:
    """The app's ad hoc signature, verified."""
    app = str(folder / asm.APP.split("/")[0])
    for cmd in (["--force", "--sign", "-", "--timestamp=none", app], ["--verify", "--strict", "--deep", app]):
        run = subprocess.run(["/usr/bin/codesign", *cmd], capture_output=True, text=True, check=False)
        if run.returncode != 0:
            raise BundleError(f"codesign {cmd[0]}: {run.stderr.strip()}")


def finish(bundle: Path, eboot: Path, out: Path, terms: Path | None) -> tuple[dict[str, object], list[str]]:
    from utsusemi.psp import pbp

    if not eboot.is_file():
        raise publish.MissingInputError(f"{eboot}: no EBOOT (make -C engine)")
    if why := pbp.check_product(eboot):
        raise BundleError(why)
    scanner = scan.Scanner(scan.denylist(ROOT), publish.owner_terms(ROOT, terms))
    name, built = read_bundle(bundle)
    target = target_of(name)
    if name != asm.name(target):
        raise BundleError(f"{name}: this repository makes {asm.name(target)}")
    natives = {p.removeprefix(target.site): d for p, d in built.items() if p.endswith(f"/_native{target.native}")}
    fetch = Fetcher(PLAYER)
    files = asm.assemble(target, natives, fetch)
    if bad := differences(built, files):
        return {"bundle": name}, bad
    files[f"{target.share}EBOOT.PBP"] = Item(eboot.read_bytes(), "eboot")
    with tempfile.TemporaryDirectory(prefix="utsusemi-bundle-") as tmp:
        files |= bytecode(files, fetch, Path(tmp))
    out.mkdir(parents=True, exist_ok=True)
    folder = out / name
    write_tree(folder, files)
    if target.key.startswith("macos"):
        sign(folder)
        for p, data in read_bundle(folder)[1].items():
            if files.get(p, Item(b"", "")).data != data:
                files[p] = Item(data, "made")  # the signature's own files
    rep = scanner.scan(files)
    doc: dict[str, object] = {
        "bundle": name,
        "files": rep.files,
        "findings": len(rep.findings),
        "upstream_coincidences": dict(sorted(rep.upstream.items())),
    }
    if rep.findings:
        return doc, rep.findings
    path = out / f"{name}.zip"
    sha = write_zip(path, name, files, commit_date())
    (out / f"{name}.zip.sha256").write_text(f"{sha}  {name}.zip\n", encoding="ascii")
    return doc | {"zip": str(path), "bytes": path.stat().st_size, "sha256": sha}, []


def build(out: Path) -> dict[str, object]:
    target, fetch = here(), Fetcher(PLAYER)
    with tempfile.TemporaryDirectory(prefix="utsusemi-bundle-") as tmp:
        natives = asm.build_natives(target, fetch, Path(tmp))
    files = asm.assemble(target, natives, fetch)
    out.mkdir(parents=True, exist_ok=True)
    name = asm.name(target)
    write_tree(out / name, files)
    path = out / f"{name}.unfinished.zip"
    sha = write_zip(path, name, files, (1980, 1, 1, 0, 0, 0))
    size = sum(len(i.data) for i in files.values())
    return {
        "bundle": name,
        "folder": str(out / name),
        "files": len(files),
        "bytes": size,
        "zip": str(path),
        "sha256": sha,
    }


def parse(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="bundle.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="command", required=True)
    b, c, f = (sub.add_parser(x) for x in ("build", "check", "finish"))
    b.add_argument("--out", required=True)
    c.add_argument("--bundle", required=True)
    f.add_argument("--bundle", required=True)
    f.add_argument("--eboot", required=True)
    f.add_argument("--out", required=True)
    f.add_argument("--terms", default=str(publish.TERMS))
    for q in (b, c, f):
        q.add_argument("--json", action="store_true")
    return p.parse_args(argv)


def run(a: argparse.Namespace) -> tuple[dict[str, object], list[str]]:
    if a.command == "build":
        return build(outside(a.out)), []
    bundle = Path(a.bundle).expanduser().resolve()
    if a.command == "finish":
        return finish(bundle, Path(a.eboot).expanduser().resolve(), outside(a.out), Path(a.terms).expanduser())
    if (bundle / asm.name(here())).is_dir():  # the folder `build` was given
        bundle /= asm.name(here())
    if not bundle.is_dir():
        raise publish.MissingInputError(f"{bundle}: no unpacked bundle")
    target = target_of(bundle.name)
    if target != here():
        raise publish.UsageError(f"{bundle.name}: a bundle is tried on its own platform, this is {here().key}")
    with tempfile.TemporaryDirectory(prefix="utsusemi-bundle-") as tmp:
        return chk.check(bundle, target, Path(tmp).resolve())


def main(argv: list[str]) -> int:
    try:
        a = parse(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    try:
        doc, problems = run(a)
    except publish.UsageError as exc:
        print(f"bundle: {exc}", file=sys.stderr)
        return 2
    except (publish.MissingInputError, KeyFileError) as exc:
        print(f"bundle: {exc}", file=sys.stderr)
        return 3
    except BundleError as exc:
        doc, problems = {}, [str(exc)]
    if a.json:
        print(json.dumps({"ok": not problems, "command": a.command, "problems": problems, **doc}, sort_keys=True))
    else:
        for line in problems:
            print(line)
        for k, v in doc.items():
            print(f"bundle: {k}: {v}", file=sys.stderr)
        print(f"bundle: {a.command}: {'FAILED' if problems else 'ok'}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
