# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The converter installed outside a checkout, as the player's bundle carries it (common.repo, tools/bundle.py): the
package in an interpreter's site-packages, the repository's files it reads in `<prefix>/share/utsusemi/` under their
repository paths, the fonts beside them. An interpreter told that prefix finds every pin, spec and source there, opens
no file of this checkout, takes the same digests as the checkout (the manifest's converter, a cache key's code),
refuses an output inside the prefix and no other, and `make-psp` refuses a folder that is no copy of the game."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from test_makepsp import eboot
from utsusemi.common import PACKAGE_DIR, REPO_ROOT, codedigest, repo
from utsusemi.psp import manifest, pbp

SHIPPED = ("spec", "tools/versions.toml", "converter/uv.lock", "converter/setup.py")
# the child's first lines: the prefix as a bundle's interpreter has it, and every file of the checkout it opens noted
# (but the environment's other packages: a bundle has its own)
PRELUDE = """
import json, sys
prefix, site, checkout = sys.argv[1:4]
sys.prefix = sys.exec_prefix = prefix
sys.path.insert(0, site)
opened = set()
def note(event, args):
    if event == "open" and str(args[0]).startswith(checkout) and "/.venv/" not in str(args[0]).replace(chr(92), "/"):
        opened.add(str(args[0]))
sys.addaudithook(note)
"""


def test_the_note_leaves_out_the_environments_packages_on_either_system() -> None:
    """The prelude's note of what a child opens (run here on paths, opening nothing): a file of the checkout counts, one
    of its environment's packages does not, with Windows' separators as with POSIX's."""
    code = PRELUDE.split("sys.addaudithook", 1)[0]
    for checkout, sep in (("/work/zq", "/"), ("D:\\a\\zq", "\\")):
        here: dict[str, Any] = {}
        saved, path = (sys.argv, sys.prefix, sys.exec_prefix), list(sys.path)
        try:
            sys.argv = ["child", "prefix", "site", checkout]
            exec(code, here)
        finally:
            (sys.argv, sys.prefix, sys.exec_prefix), sys.path[:] = saved, path
        ours = sep.join([checkout, "spec", "formats.toml"])
        for f in (ours, sep.join([checkout, "converter", ".venv", "Lib", "zq.py"]), sep.join(["other", "zq.py"])):
            here["note"]("open", (f, "r", 0))
        assert here["opened"] == {ours}, checkout


@pytest.fixture(scope="module")
def prefix(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An installed layout: the package (its built extensions beside their sources) and the files beside it."""
    root = tmp_path_factory.mktemp("installed") / "python"
    shutil.copytree(PACKAGE_DIR, root / "site" / "utsusemi", ignore=shutil.ignore_patterns("__pycache__"))
    for rel in SHIPPED:
        src, dst = REPO_ROOT / rel, root / "share" / "utsusemi" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copyfile(src, dst)
    return root


def child(prefix: Path, code: str, *args: str) -> subprocess.CompletedProcess[str]:
    argv = [sys.executable, "-I", "-B", "-c", PRELUDE + code, str(prefix), str(prefix / "site"), str(REPO_ROOT), *args]
    return subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False, cwd=prefix)


def test_the_two_layouts_are_told_by_where_the_package_lies(prefix: Path, tmp_path: Path) -> None:
    here = repo.layout(PACKAGE_DIR, tmp_path)
    assert (here.root, here.guarded, here.fonts) == (REPO_ROOT, REPO_ROOT, REPO_ROOT / ".tools" / "fonts")
    share = prefix / "share" / "utsusemi"
    there = repo.layout(prefix / "site" / "utsusemi", prefix)
    assert (there.root, there.guarded, there.fonts) == (share, prefix, share / "fonts")


def test_an_installed_converter_finds_its_files_and_takes_the_checkouts_digests(prefix: Path) -> None:
    run = child(
        prefix,
        """
from utsusemi import common
from utsusemi.bgi import lower_emit
from utsusemi.cli import convert, ir, masks, preload
from utsusemi.common import codedigest, runner
from utsusemi.psp import manifest, package, target
files = [lower_emit.COVERAGE, ir.BYTECODE, masks.BYTECODE, preload.BYTECODE, preload.MODULES, runner.VERSIONS]
digest = codedigest.digest([("utsusemi.psp.vag", "encode")])
print(json.dumps({
    "package": common.__file__, "root": str(common.REPO_ROOT), "files": [str(f) for f in files if f.is_file()],
    "fonts": [convert.FONTS == f for f in (ir.FONTS, target.FONTS_DIR, common.FONTS_DIR)],
    "pins": [sorted(runner.pins()), len(target.font_pins())], "keys": package.keys([], None),
    "converter": manifest.converter_digest(), "code": digest, "opened": sorted(opened)}))
""",
    )
    assert run.returncode == 0, run.stderr
    doc = json.loads(run.stdout)
    share = str(prefix / "share" / "utsusemi")
    assert doc["package"].startswith(str(prefix)) and doc["root"] == share
    assert len(doc["files"]) == 6 and all(f.startswith(share) for f in doc["files"])
    assert doc["fonts"] == [True] * 3 and "x264" in doc["pins"][0] and doc["pins"][1] == 4
    assert doc["converter"] == manifest.converter_digest()
    assert doc["code"] == codedigest.digest([("utsusemi.psp.vag", "encode")])
    assert doc["opened"] == []


def test_an_installed_converter_keeps_outputs_out_of_its_own_folder_only(prefix: Path, tmp_path: Path) -> None:
    code = """
from utsusemi import common
print(common.outside_repo(sys.argv[4]))
try:
    common.outside_repo(prefix + "/out")
except common.DataRuleError as exc:
    print(exc)
"""
    run = child(prefix, code, str(tmp_path / "out"))
    assert run.returncode == 0, run.stderr
    kept, refused = run.stdout.splitlines()
    assert kept == str((tmp_path / "out").resolve()) and "the converter's own folder" in refused


def test_make_psp_of_an_installed_converter_refuses_a_folder_that_is_no_copy(prefix: Path, tmp_path: Path) -> None:
    (tmp_path / "en").mkdir()
    program = eboot(tmp_path / "EBOOT.PBP", pbp.PRODUCT_TITLE)
    code = "from utsusemi.cli import main\nraise SystemExit(main(sys.argv[4:]))\n"
    argv = ["make-psp", "--version", "steam", "--en", str(tmp_path / "en"), "--eboot", str(program)]
    run = child(prefix, code, *argv, "--out", str(tmp_path / "out"), "--json")
    doc = json.loads(run.stdout)
    assert run.returncode == 1 and not doc["ok"], run.stderr
    assert doc["result"]["failed_step"] == "identify" and "refused:" in " ".join(doc["result"]["problems"])
