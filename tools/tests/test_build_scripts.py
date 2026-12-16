# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/git-pristine.sh, which both OpenBGI build scripts run on their checkout before they build (the
acceptor-critic's m2 of wave 1): a checkout with an unstaged change, a staged change or an untracked file
is refused, an ignored file (a build output) is not a change - so a binary whose stamp names the pinned
commit was built from that commit (and, for the reference player, the patches) only. The checkouts here
are synthetic repositories made with git's plumbing (no commit command, no hook)."""

from __future__ import annotations

import hashlib
import os
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRISTINE = ROOT / "tools" / "git-pristine.sh"
ENV = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")


def _git(repo: Path, *args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], input=stdin, capture_output=True, text=True, check=True, env=ENV
    ).stdout.strip()


def _repo(tmp: Path) -> Path:
    """A checkout at one commit: a.c and .gitignore (obj/) tracked, the index and work tree equal to it."""
    repo = tmp / "src"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.c").write_text("int a;\n", encoding="ascii")
    (repo / ".gitignore").write_text("obj/\n", encoding="ascii")
    _git(repo, "add", "a.c", ".gitignore")
    tree = _git(repo, "write-tree")
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@invalid", "GIT_COMMITTER_NAME": "t"}
    commit = subprocess.run(
        ["git", "-C", str(repo), "commit-tree", tree, "-m", "pinned"],
        capture_output=True,
        text=True,
        check=True,
        env=ENV | env | {"GIT_COMMITTER_EMAIL": "t@invalid"},
    ).stdout.strip()
    _git(repo, "update-ref", "HEAD", commit)
    return repo


def _pristine(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(PRISTINE), str(repo)], capture_output=True, text=True, check=False, env=ENV)


def test_only_a_checkout_exactly_at_its_commit_passes(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _pristine(repo).returncode == 0
    (repo / "obj").mkdir()
    (repo / "obj" / "a.o").write_bytes(b"\0")  # an ignored build output: not a change
    assert _pristine(repo).returncode == 0
    (repo / "b.c").write_text("int b;\n", encoding="ascii")  # untracked
    r = _pristine(repo)
    assert r.returncode == 1 and "1 local changes" in r.stderr
    _git(repo, "add", "b.c")  # staged
    assert _pristine(repo).returncode == 1
    _git(repo, "rm", "-q", "--cached", "b.c")
    (repo / "b.c").unlink()
    assert _pristine(repo).returncode == 0
    (repo / "a.c").write_text("int a = 1;\n", encoding="ascii")  # unstaged
    assert _pristine(repo).returncode == 1
    assert _pristine(tmp_path / "none").returncode == 2


def test_both_build_scripts_check_their_checkout() -> None:
    for script, before in (("build-openbgi.sh", "# 2. FreeType"), ("build-openbgi-player.sh", 'git -C "$SRC" apply')):
        text = (ROOT / "tools" / script).read_text(encoding="utf-8")
        call = text.index('"$ROOT/tools/git-pristine.sh" "$SRC"')
        assert call < text.index(before), script  # before the build (and before the patches)
        assert "diff --quiet" not in text, script


def test_the_player_patch_pin_is_the_patch_folder() -> None:
    """tools/versions.toml [openbgi_patches] pins the patches tools/build-openbgi-player.sh applies: every *.patch of
    tools/patches/openbgi with its SHA-256, nothing else (the converter compares a player's build stamp with the pin,
    ruling LR-60, so a patch added or changed without its pin would let a stale player pass or refuse a fresh one)."""
    with (ROOT / "tools" / "versions.toml").open("rb") as f:
        pinned = tomllib.load(f).get("openbgi_patches", {})
    folder = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((ROOT / "tools" / "patches" / "openbgi").glob("*.patch"))
    }
    assert pinned == folder, "tools/versions.toml [openbgi_patches] is not tools/patches/openbgi's patch set"
