# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The external tool runner (utsusemi.common.run) with fake tools: accepted at the pin, refused off the
pin, refused when missing - for a Homebrew tool (its keg and its own version output) and for a tool this
repository builds (its build stamp: the pinned commit and the binary's SHA-256).

INV-CONV-2: a build refuses an external tool whose version differs from the pin (this file). Its other
half, "records every input", arrives with the build manifest (psp.manifest, wave 5)."""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

import pytest

from utsusemi import common
from utsusemi.common import runner

PINS = runner.pins()


def _script(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="ascii")
    path.chmod(0o755)
    return path


def _brew(
    root: Path,
    formula: str,
    keg: str,
    tool: str,
    prints: str,
    monkeypatch: pytest.MonkeyPatch,
    prefix: Path | None = None,
) -> Path:
    """A fake Homebrew install: the program in Cellar/<formula>/<keg>/bin, linked from bin/ on PATH; the
    Homebrew prefix is `prefix` (default: root, the install itself) - measured by a fake `brew --prefix` on
    PATH when `prefix` is given, else set directly (one program start less per test)."""
    exe = _script(root / "Cellar" / formula / keg / "bin" / tool, f'echo "{prints}"\necho "ran $*"')
    link = root / "bin" / tool
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(exe)
    if prefix is None:
        monkeypatch.setattr(runner, "brew_prefix", root.resolve)
    else:
        _script(root / "bin" / "brew", f'[ "$1" = --prefix ] && echo "{prefix}"')
    monkeypatch.setenv("PATH", str(root / "bin"))
    return link


def _built(root: Path, binary: str, commit: str, digest: str | None, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake .tools/<folder>/: bin/<binary> and the STAMP its build script would write."""
    exe = _script(root / "openbgi" / "bin" / binary, 'echo "ran $*"')
    want = hashlib.sha256(exe.read_bytes()).hexdigest() if digest is None else digest
    stamp = f"commit={commit}\nversion=fake\n" + (f"sha256.{binary}={want}\n" if want else "")
    (root / "openbgi" / "STAMP").write_text(stamp, encoding="ascii")
    monkeypatch.setattr(runner, "TOOLS_DIR", root)
    return exe


def test_brew_tool_at_its_pin_is_accepted_and_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pin = PINS["ffmpeg"]
    _brew(tmp_path, "ffmpeg", pin, "ffmpeg", f"ffmpeg version {pin.split('_')[0]} Copyright", monkeypatch)
    assert common.resolve("ffmpeg") == tmp_path / "bin" / "ffmpeg"
    r = common.run("ffmpeg", ["-i", "x"], text=True)
    assert r.returncode == 0 and "ran -i x" in r.stdout


def test_x264_build_number_is_compared_with_the_r_pin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pin = PINS["x264"]
    _brew(tmp_path, "x264", pin, "x264", f"x264 0.165.{pin.removeprefix('r')} abcdef0", monkeypatch)
    assert common.resolve("x264").name == "x264"


def test_brew_tool_in_another_keg_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pin = PINS["ffmpeg"]
    _brew(tmp_path, "ffmpeg", "0.0.1_9", "ffmpeg", f"ffmpeg version {pin.split('_')[0]}", monkeypatch)
    with pytest.raises(common.ToolVersionError, match=f"pinned ffmpeg {pin}, found ffmpeg 0.0.1_9"):
        common.resolve("ffmpeg")


def test_brew_tool_printing_another_version_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pin = PINS["lame"]
    _brew(tmp_path, "lame", pin, "lame", "LAME 64bits version 0.1 (https://example.invalid)", monkeypatch)
    with pytest.raises(common.ToolVersionError, match=f"pinned {pin} .*printing 0.1"):
        common.run("lame", ["--help"])


def test_brew_tool_outside_a_keg_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _script(tmp_path / "bin" / "ffprobe", 'echo "ffprobe version 1"')
    _script(tmp_path / "bin" / "brew", f'echo "{tmp_path}"')
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    with pytest.raises(common.ToolVersionError, match="not in a keg of the Homebrew prefix"):
        common.resolve("ffprobe")


def test_a_keg_outside_the_homebrew_prefix_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The critic's m2 of wave 1: a folder named Cellar/<formula>/<pin> anywhere is not a keg - the executable
    must lie under the prefix brew reports."""
    pin = PINS["ffmpeg"]
    prints = f"ffmpeg version {pin.split('_')[0]} Copyright"
    _brew(tmp_path / "elsewhere", "ffmpeg", pin, "ffmpeg", prints, monkeypatch, prefix=tmp_path / "homebrew")
    (tmp_path / "homebrew" / "Cellar").mkdir(parents=True)
    with pytest.raises(common.ToolVersionError, match="not in a keg of the Homebrew prefix"):
        common.resolve("ffmpeg")


def test_a_modified_x264_build_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The critic's m2 of wave 1: x264 marks a build off its release commit or with local changes by a suffix
    to the build number; such a build prints another version than the pin."""
    pin = PINS["x264"]
    for i, suffix in enumerate(("+2M", "M", "+1")):
        _brew(
            tmp_path / str(i), "x264", pin, "x264", f"x264 0.165.{pin.removeprefix('r')}{suffix} abcdef0", monkeypatch
        )
        with pytest.raises(common.ToolVersionError, match="printing unknown"):
            common.resolve("x264")


def test_missing_brew_tool_is_a_missing_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(common.ToolMissingError, match="ffmpeg: not found"):
        common.run("ffmpeg", ["-version"])
    assert issubclass(common.ToolMissingError, common.MissingInputError)  # the command line's exit 3


@pytest.mark.skipif(sys.platform == "win32", reason="the fake tools are shell scripts; the built tools are the Mac's")
def test_built_tool_with_its_stamp_is_accepted_and_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = _built(tmp_path, "openbgi", PINS["openbgi"], None, monkeypatch)
    assert common.resolve("openbgi") == exe
    r = common.run("openbgi", ["scn", "--scan"], text=True)
    assert r.returncode == 0 and r.stdout.strip() == "ran scn --scan"


def test_built_tool_of_another_commit_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _built(tmp_path, "openbgi", "0" * 40, None, monkeypatch)
    with pytest.raises(common.ToolVersionError, match=f"pinned commit {PINS['openbgi']}, found a build of 0000"):
        common.resolve("openbgi")


def test_built_tool_changed_after_its_build_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = _built(tmp_path, "openbgi", PINS["openbgi"], None, monkeypatch)
    with exe.open("a", encoding="ascii") as f:
        f.write("echo changed\n")
    with pytest.raises(common.ToolVersionError, match="is not the binary the build of"):
        common.resolve("openbgi")


def test_built_tool_without_a_recorded_digest_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _built(tmp_path, "openbgi", PINS["openbgi"], "", monkeypatch)
    with pytest.raises(common.ToolVersionError, match="records no SHA-256"):
        common.resolve("openbgi")


def test_built_tool_without_a_stamp_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _built(tmp_path, "openbgi", PINS["openbgi"], None, monkeypatch)
    (tmp_path / "openbgi" / "STAMP").unlink()
    with pytest.raises(common.ToolVersionError, match="no build stamp"):
        common.resolve("openbgi")


def test_missing_built_tool_is_a_missing_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "TOOLS_DIR", tmp_path)
    with pytest.raises(common.ToolMissingError, match=r"run tools/build-openbgi-player\.sh"):
        common.resolve("openbgi-headless")


def test_an_explicit_path_is_checked_like_the_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = _built(tmp_path, "openbgi", "f" * 40, None, monkeypatch)
    monkeypatch.setattr(runner, "TOOLS_DIR", tmp_path / "elsewhere")
    with pytest.raises(common.ToolVersionError, match="found a build of ffff"):
        common.resolve("openbgi", exe)


FIRST = f"0001-first.patch {'1' * 64}"
SECOND = f"0002-second.patch {'2' * 64}"


def _player(root: Path, monkeypatch: pytest.MonkeyPatch, stamped: list[str]) -> Path:
    """A fake reference player build: bin/openbgi-headless and the STAMP its build script would write, listing
    `stamped` (`<file> <SHA-256>` lines), beside a copy of the pins whose [openbgi_patches] pins two patches (FIRST,
    SECOND); that file."""
    pins_text = runner.VERSIONS.read_text(encoding="utf-8")
    kept = re.sub(r"(?ms)^\[openbgi_patches\]\n.*?(?=^\[|\Z)", "", pins_text)
    versions = root / "versions.toml"
    versions.write_text(
        kept + "\n[openbgi_patches]\n" + "".join(f'"{x.split()[0]}" = "{x.split()[1]}"\n' for x in (SECOND, FIRST)),
        encoding="utf-8",
    )
    exe = _script(root / "openbgi-player" / "bin" / "openbgi-headless", 'echo "ran $*"')
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    lines = [f"commit={PINS['openbgi-headless']}"] + [f"patch={x}" for x in stamped]
    lines.append(f"sha256.openbgi-headless={digest}")
    (root / "openbgi-player" / "STAMP").write_text("\n".join(lines) + "\n", encoding="ascii")
    monkeypatch.setattr(runner, "TOOLS_DIR", root)
    return versions


def test_player_built_with_every_pinned_patch_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    versions = _player(tmp_path, monkeypatch, [FIRST, SECOND])
    exe = tmp_path / "openbgi-player" / "bin" / "openbgi-headless"
    assert common.resolve("openbgi-headless", versions=versions) == exe


def test_player_built_without_a_patch_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling LR-60: a player built before a patch landed (its stamp lists fewer than the pin) is refused, naming
    the patch."""
    versions = _player(tmp_path, monkeypatch, [FIRST])
    with pytest.raises(common.ToolVersionError, match=r"built without 0002-second\.patch"):
        common.resolve("openbgi-headless", versions=versions)


def test_player_built_with_a_changed_patch_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    versions = _player(tmp_path, monkeypatch, [f"0001-first.patch {'0' * 64}", SECOND])
    with pytest.raises(common.ToolVersionError, match=r"built with another 0001-first\.patch"):
        common.resolve("openbgi-headless", versions=versions)


def test_only_common_imports_subprocess() -> None:
    """P-SUB-1 at the source: no module of the converter but common/runner.py imports subprocess (the
    lint rule checks the same over the tree; this is the converter's own view of it)."""
    src = Path(common.__file__).resolve().parents[1]
    users = sorted(
        p.relative_to(src).as_posix()
        for p in src.rglob("*.py")
        if "import subprocess" in p.read_text(encoding="utf-8") or "from subprocess" in p.read_text(encoding="utf-8")
    )
    assert users == ["common/runner.py"]


def test_a_players_homebrew_off_the_pin_is_taken_only_when_asked_and_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A player's conversion (`make-psp --any-homebrew-version`, lane PUBLISH) takes the formula's keg at another
    version and says which (`runner.taken`, which the manifest records); without the request it is refused as ever,
    and a program that prints no version of the tool's form is refused either way."""
    pin = PINS["ffmpeg"]
    _brew(tmp_path, "ffmpeg", "0.0.1_9", "ffmpeg", "ffmpeg version 0.0.1 Copyright", monkeypatch)
    with pytest.raises(common.ToolVersionError, match=re.escape("found ffmpeg 0.0.1_9")):
        common.resolve("ffmpeg")
    monkeypatch.setenv(runner.TOOLS_ENV, runner.ANY_HOMEBREW)
    assert common.resolve("ffmpeg") == tmp_path / "bin" / "ffmpeg"
    assert runner.taken("ffmpeg") == f"0.0.1_9 (pinned {pin})"
    other = tmp_path / "other"
    _brew(other, "lame", "0.1_1", "lame", "not a version line", monkeypatch)
    with pytest.raises(common.ToolVersionError, match="prints no lame version"):
        common.resolve("lame")


def test_a_players_fetched_encoder_is_its_publishers_pinned_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With $UTSUSEMI_TOOLS=fetched (make-psp --fetch-encoders, Windows) a Homebrew tool resolves to the fetched build
    (common.fetch, which keeps it only at its SHA-256) and `taken` names that build for the manifest; a built tool and
    an explicit executable are unchanged."""
    from utsusemi.common import fetch

    exe = _script(tmp_path / "cache" / "x264", 'echo "x264 0.165.3222 b35605a"')
    asked: list[tuple[str, str]] = []

    def fetched(formula: str, binary: str, versions: Path) -> Path:
        asked.append((formula, binary))
        return exe

    monkeypatch.setattr(fetch, "executable", fetched)
    monkeypatch.setattr(fetch, "platform_key", lambda: "windows-x64")
    monkeypatch.setenv(runner.TOOLS_ENV, runner.FETCHED)
    assert common.resolve("x264") == exe and asked == [("x264", "x264.exe" if sys.platform == "win32" else "x264")]
    assert runner.taken("x264").startswith("r3222 (fetched https://artifacts.videolan.org/")


@pytest.mark.skipif(sys.platform == "win32", reason="Homebrew is the Mac's")
def test_the_encoders_homebrew_lacks_are_named_by_formula(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What the patcher says before a run: an encoder is there when its program on PATH lies in its formula's keg
    (ffprobe is ffmpeg's); one of another keg or of no keg is not Homebrew's formula."""
    for formula, tool in (("ffmpeg", "ffmpeg"), ("ffmpeg", "ffprobe"), ("lame", "lame")):
        _brew(tmp_path, formula, "9.9", tool, "x", monkeypatch)
    _brew(tmp_path, "x264-fork", "9.9", "x264", "x", monkeypatch)
    assert runner.homebrew_missing() == ["x264"]
    (tmp_path / "bin" / "x264").unlink()
    (tmp_path / "bin" / "ffprobe").unlink()
    assert runner.homebrew_missing() == ["ffmpeg", "x264"]


@pytest.mark.skipif(sys.platform == "win32", reason="Homebrew is the Mac's")
def test_homebrews_programs_are_found_by_an_app_the_finder_starts(tmp_path: Path) -> None:
    """The Finder gives an application the system's folders only: the first Homebrew there is goes before them."""
    system = "/usr/bin:/bin"
    assert runner.homebrew_path(system, (tmp_path / "a" / "bin",)) == system
    for where in ("a", "b"):
        _script(tmp_path / where / "bin" / "brew", "true")
    bins = (tmp_path / "a" / "bin", tmp_path / "b" / "bin")
    assert runner.homebrew_path(system, bins) == f"{bins[0]}:{system}"
    assert runner.homebrew_path(f"/usr/bin:{bins[0]}", bins) == f"{bins[0]}:/usr/bin"
