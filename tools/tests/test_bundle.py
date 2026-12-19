# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/bundle.py (the player's bundle) on a synthetic repository, archives and key: the bundle holds the interpreter
less its development parts, the platform's locked wheels, the converter where utsusemi.common.repo looks for its files,
every licence text and the launcher; an archive off its pin, a wheel that needs an installer, a missing extension and
any file that the pins and this repository do not give are refused; the search finds each class of seeded error in text,
in a binary and in a Windows program's UTF-16, excuses a public archive's own bytes of nothing that is the owner's, and
needs the names key; the zip is the same each time and keeps the modes."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest
from utsusemi.psp import pbp

import bundle
import publish
from bundlekit import assemble as asm
from bundlekit import check, scan
from bundlekit.assemble import TARGETS, BundleError, Fetcher, Item
from lintkit import names as gate

KEY = bytes(range(32))  # a synthetic names key
MAC, WIN = TARGETS["macos-arm64"], TARGETS["windows-x64"]
URL = "https://zq.example.invalid/"


def tar(files: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for name, text in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(text), 0o755 if "/bin/" in name else 0o644
            t.addfile(info, io.BytesIO(text.encode("ascii")))
    return out.getvalue()


def wheel(files: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return out.getvalue()


CPYTHON = {
    "python/bin/python3.14": "the interpreter",
    "python/python.exe": "the interpreter",
    "python/bin/pip3": "pip",
    "python/include/python3.14/Python.h": "a header",
    "python/lib/python3.14/os.py": "a = 1\n",
    "python/lib/python3.14/ensurepip/__init__.py": "b = 1\n",
    "python/Lib/os.py": "a = 1\n",
    "python/Lib/__pycache__/os.cpython-314.pyc": "old bytecode",
}
ZQLIB = {
    "zqlib/__init__.py": "x = 1\n",
    "zqlib/tests/test_x.py": "y = 1\n",
    "zqlib-1.0.dist-info/licenses/LICENSE": "zq licence",
}


class Net:
    """The pinned archives by URL, and what was asked for."""

    def __init__(self) -> None:
        self.at: dict[str, bytes] = {}
        self.asked: list[str] = []

    def put(self, name: str, data: bytes) -> tuple[str, str]:
        self.at[URL + name] = data
        return URL + name, hashlib.sha256(data).hexdigest()

    def __call__(self, url: str) -> io.BytesIO:
        self.asked.append(url)
        return io.BytesIO(self.at[url])


def lock(wheels: list[tuple[str, str]]) -> str:
    rows = "".join(f'  {{ url = "{u}", hash = "sha256:{h}" }},\n' for u, h in wheels)
    return (
        '[[package]]\nname = "utsusemi-converter"\ndependencies = [{ name = "zqlib" }]\n'
        f'[[package]]\nname = "zqlib"\nversion = "1.0"\nwheels = [\n{rows}]\n'
        '[[package]]\nname = "zqdev"\nversion = "1.0"\n'
    )


@pytest.fixture
def made(tmp_path: Path) -> tuple[Path, Net, Fetcher]:
    """A synthetic repository with its pins, and the archives they name."""
    net = Net()
    pins = []
    for key in TARGETS:
        url, sha = net.put(f"cpython-{key}.tar.gz", tar(CPYTHON))
        lic, lic_sha = net.put(f"full-{key}.tar.gz", tar({"python/licenses/LICENSE.zq.txt": "zq text"}))
        pins.append(
            f'[player_python.{key}]\nversion = "3.14.99+zq"\nurl = "{url}"\nsha256 = "{sha}"\n'
            f'licences_url = "{lic}"\nlicences_sha256 = "{lic_sha}"\n'
        )
    for section in asm.FONT_PINS:
        url, sha = net.put(f"{section}.ttf", section.encode())
        pins.append(f'[{section}]\nrelease = "zq"\nfile = "{section}.ttf"\nurl = "{url}"\nsha256 = "{sha}"\n')
    wheels = [net.put(f"zqlib-1.0-{t}.whl", wheel({**ZQLIB, "zqlib/which": t})) for t in (
        "py3-none-any", "cp314-cp314-macosx_11_0_arm64", "cp314-cp314-macosx_14_0_arm64",
        "cp314-cp314-macosx_15_0_arm64", "cp314-cp314-win_amd64",
    )]  # fmt: skip
    root = tmp_path / "repo"
    files = {
        "LICENSE": "MIT\n",
        "NOTICE": "notices\n",
        asm.GUIDE: "the guide\n",
        "converter/pyproject.toml": '[project]\nversion = "9.8"\n',
        "converter/setup.py": "# zq\n",
        "converter/uv.lock": lock(wheels),
        "converter/src/utsusemi/__init__.py": "z = 1\n",
        "converter/src/utsusemi/bgi/_native.c": "int zq;\n",
        "converter/src/utsusemi/README.md": "not shipped\n",
        "spec/zq.toml": "a = 1\n",
        "spec/notes.md": "not shipped\n",
        "third-party-licenses/README.md": "not shipped\n",
        "third-party-licenses/zqfont/LICENSE": "OFL\n",
        "tools/versions.toml": "".join(pins),
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="ascii")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root, net, Fetcher(tmp_path / "kept", net)


def natives(target: asm.Target) -> dict[str, bytes]:
    return {f"utsusemi/{p}/_native{target.native}": p.encode() for p in ("bgi", "psp")}


def test_the_bundle_is_the_pinned_parts_where_the_converter_looks_for_them(made: tuple[Path, Net, Fetcher]) -> None:
    root, net, fetch = made
    got = asm.assemble(MAC, natives(MAC), fetch, root)
    below = {p.removeprefix(MAC.prefix): i for p, i in got.items() if p.startswith(MAC.prefix)}
    site = MAC.stdlib + "site-packages/"
    assert below["bin/python3.14"].executable and "lib/python3.14/os.py" in below
    assert not [p for p in below if "ensurepip" in p or "include" in p or "pip3" in p or "/tests/" in p]
    assert below[site + "zqlib/which"].data == b"cp314-cp314-macosx_14_0_arm64"  # the best that macOS 14 runs
    assert below[site + "utsusemi/bgi/_native" + MAC.native].origin == "native"
    assert site + "utsusemi/bgi/_native.c" in below and site + "utsusemi/README.md" not in below
    share = {p.removeprefix("share/utsusemi/") for p in below if p.startswith("share/")}
    assert share == {*asm.SHARED, "spec/zq.toml", *(f"fonts/{s}.ttf" for s in asm.FONT_PINS)}
    top = {p for p in got if not p.startswith(asm.APP)}
    texts = {"cpython/LICENSE.zq.txt", "zqlib/LICENSE", "zqfont/LICENSE", "README.txt"}
    assert top == {"LICENSE", "NOTICE", "PLAYER-GUIDE.txt", *(f"licenses/{t}" for t in texts)}
    assert got[MAC.launcher].executable and f"{asm.APP}Info.plist" in got
    assert asm.name(MAC, root) == "utsusemi-patcher-9.8-macos-arm64"
    asked = len(net.asked)
    assert asm.assemble(MAC, natives(MAC), fetch, root) == got and len(net.asked) == asked  # kept, not fetched again


def test_the_windows_bundle_has_its_own_parts_and_no_old_bytecode(made: tuple[Path, Net, Fetcher]) -> None:
    root, _, fetch = made
    got = asm.assemble(WIN, natives(WIN), fetch, root)
    assert got[WIN.site + "zqlib/which"].data == b"cp314-cp314-win_amd64"
    assert "python/Lib/os.py" in got and not [p for p in got if "__pycache__" in p or p.startswith(asm.APP)]
    said = got[WIN.launcher].data.decode("ascii")
    assert said.count("\r\n") == said.count("\n") and "pythonw.exe" in said and "Unpack the whole zip" in said


def test_what_is_not_the_pin_or_not_whole_is_refused(made: tuple[Path, Net, Fetcher]) -> None:
    root, net, fetch = made
    with pytest.raises(BundleError, match="the extensions are"):
        asm.assemble(WIN, {}, fetch, root)
    net.at[URL + "cpython-windows-x64.tar.gz"] += b"x"
    with pytest.raises(BundleError, match="not the pinned"):
        asm.assemble(WIN, natives(WIN), Fetcher(root.parent / "other", net), root)
    w = asm.Wheel("zqlib", "1.0", "", "")
    with pytest.raises(BundleError, match="needs an installer"):
        asm.wheel_files(MAC, w, wheel({**ZQLIB, "zqlib-1.0.data/scripts/zq": "x"}))
    with pytest.raises(BundleError, match="no licence text"):
        asm.wheel_files(MAC, w, wheel({"zqlib/__init__.py": ""}))
    with pytest.raises(BundleError, match="no wheel for windows-x64"):
        asm.locked_wheels(tomllib.loads(lock([(URL + "zqlib-1.0-cp314-cp314-macosx_14_0_arm64.whl", "")])), WIN)


def test_a_built_bundle_may_differ_from_this_repository_in_nothing() -> None:
    want = {"a": Item(b"1", "repo:a"), "b": Item(b"2", "repo:b")}
    assert bundle.differences({"a": b"1", "b": b"2"}, want) == []
    got = bundle.differences({"a": b"9", "c": b"3"}, want)
    assert [g.split(":")[0] for g in got] == ["b", "c", "a"] and got[2].endswith("other bytes than here")


# ---- the search -------------------------------------------------------------------------------------------------


@pytest.fixture
def scanner() -> scan.Scanner:
    doc = {
        "format": gate.NAMES_FORMAT, "names": [gate.keyed(KEY, "zqgame01", 8)], "key_check": gate.key_check(KEY, 8),
        "longest": 12, "wide_longest": 0,
    }  # fmt: skip
    terms = publish.Terms()
    terms.add("name", "Zqowner")
    return scan.Scanner(gate.Denylist.from_docs([doc], KEY), terms)


SEEDS = {
    "a name in text": (b"x = 'zqgame01'\n", "G-DATA-2"),
    "a name in a binary": (b"\xff\xfe\x00zqgame01\x00", "G-DATA-2"),
    "a name in a Windows program": (b"\xff\xff" + "zqgame01".encode("utf-16-le") + b"\x00\x00", "G-DATA-2"),
    "a builder's home folder": (b"\xff\x00/Us" + b"ers/zqbuilder/src\x00", "FORM"),
    "the owner": (b"\xff\x00by zqowner\x00", "PRIVACY"),
    "the key": (b"\xff\x00" + KEY.hex().encode(), "SECRET"),
    "a token": (b"t = 'ghp_" + b"a" * 36 + b"'", "SECRET"),
}


@pytest.mark.parametrize("seed", SEEDS)
def test_each_class_of_error_is_found_wherever_it_is(scanner: scan.Scanner, seed: str) -> None:
    data, kind = SEEDS[seed]
    clean = {"a.py": Item(b"x = 1\n", "repo:a.py")}
    assert scanner.scan(clean).findings == []
    for origin in ("repo:x", "native", "eboot", "made"):
        rep = scanner.scan({**clean, "psp/EBOOT.PBP": Item(data, origin)})
        assert len(rep.findings) == 1 and f" {kind} " in rep.findings[0] and not rep.upstream, (origin, rep)
        assert "zqgame01" not in rep.findings[0] and "zqowner" not in rep.findings[0].lower()
    rep = scanner.scan({"numpy/x.so": Item(data, "upstream:zq 1.0")})  # a public archive's own bytes
    excused = kind in ("G-DATA-2", "FORM")
    assert (len(rep.findings), sum(rep.upstream.values())) == ((0, 1) if excused else (1, 0))


def test_a_path_is_searched_too(scanner: scan.Scanner) -> None:
    rep = scanner.scan({"share/zqgame01.toml": Item(b"", "repo:x"), "share/names.key": Item(b"", "repo:y")})
    assert sorted(f.split(":0: ")[1].split(" ")[0] for f in rep.findings) == ["G-DATA-2", "SECRET"]


def test_there_is_no_search_without_the_names_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(gate.KEY_ENV, raising=False)
    monkeypatch.setattr(gate, "KEY_DEFAULT", tmp_path / "none")
    with pytest.raises(publish.MissingInputError, match="no names key"):
        scan.denylist(asm.ROOT)
    other = tmp_path / "names.key"
    other.write_text(KEY.hex() + "\n", encoding="ascii")
    other.chmod(0o600)
    monkeypatch.setenv(gate.KEY_ENV, str(other))
    with pytest.raises(publish.MissingInputError, match="not the one the lists were written with"):
        scan.denylist(asm.ROOT)


# ---- the zip, the command line ----------------------------------------------------------------------------------


def test_the_zip_is_the_same_each_time_and_keeps_the_modes(tmp_path: Path) -> None:
    files = {"b/run": Item(b"#!/bin/sh\n", "made", True), "a": Item(b"1", "made")}
    date = (2026, 12, 19, 0, 0, 0)
    shas = {bundle.write_zip(tmp_path / f"{i}.zip", "zq-macos-arm64", files, date) for i in range(2)}
    assert len(shas) == 1
    with zipfile.ZipFile(tmp_path / "0.zip") as z:
        assert [(i.filename, i.external_attr >> 16) for i in z.infolist()] == [
            ("zq-macos-arm64/a", 0o100644),
            ("zq-macos-arm64/b/run", 0o100755),
        ]
    assert bundle.read_bundle(tmp_path / "0.zip") == ("zq-macos-arm64", {p: i.data for p, i in files.items()})
    bundle.write_tree(tmp_path / "zq-macos-arm64", files)
    assert bundle.read_bundle(tmp_path / "zq-macos-arm64")[1]["a"] == b"1"
    with pytest.raises(publish.UsageError, match="there already"):
        bundle.write_tree(tmp_path / "zq-macos-arm64", files)


def test_the_stand_in_eboot_is_told_as_the_product_build(tmp_path: Path) -> None:
    assert pbp.check_product(check.stand_in_eboot(tmp_path / "EBOOT.PBP")) is None


def test_the_command_line_refuses_what_it_cannot_do(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert bundle.main(["build", "--out", str(asm.ROOT / "build" / "never")]) == 2
    assert bundle.main(["check", "--bundle", str(tmp_path / "none")]) == 3
    none = ["--bundle", str(tmp_path / "none.zip"), "--out", str(tmp_path / "out")]
    assert bundle.main(["finish", *none, "--eboot", str(tmp_path / "none.pbp")]) == 3
    perf = check.stand_in_eboot(tmp_path / "EBOOT.PBP")
    perf.write_bytes(perf.read_bytes().replace(b"Utsusemi", b"Utsuzemi"))
    capsys.readouterr()
    assert bundle.main(["finish", *none, "--eboot", str(perf), "--json"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert not doc["ok"] and "not the runtime's product build" in doc["problems"][0]


def test_the_pins_name_every_target() -> None:
    pins = tomllib.loads((asm.ROOT / "tools" / "versions.toml").read_text(encoding="utf-8"))["player_python"]
    assert set(pins) == set(TARGETS)
    for t in TARGETS.values():  # the lock has a wheel of every package for each
        found = asm.locked_wheels(tomllib.loads((asm.ROOT / "converter/uv.lock").read_text(encoding="utf-8")), t)
        assert [w.package for w in found] == ["fonttools", "freetype-py", "numpy"]
