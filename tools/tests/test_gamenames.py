# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/gamenames.py (G-DATA-2, ruling LR-77) on synthetic copies: every name of the inventories and the KoHD folder,
and the forms the census and the prose give them, is found in a file of the repository as an exact token in any
case, printed only as its file's hash; an English word, a number and a VOCABULARY entry only in their longer forms; an
evidence citation past its census file's end is a finding; `cite` resolves a citation to a hash-named link to the
census file; the command line's exit codes and documents. The gate's half (tools/lintkit/names.py, `lint.py data`):
the denylist `names` writes - minimal, every name of the set found by the gate's own search, the copies' archives read
from their indexes - and that search's tokens, wide names and forms; `name` maps a hash back to its names."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import pytest
from utsusemi.bgi import arc, profile, profile_schema

import gamenames as gn
import lint
from lintkit import names as gate
from lintkit.core import Violation, fixture_view, name_hash

WORDS = frozenset({"mask", "main"})
# a synthetic names key (the owner's decision of 2026-12-13: the real one lives only on his Mac, outside the repository)
KEY = bytes(range(32))
OTHER_KEY = bytes(range(1, 33))
KEY_ENV = "UTSUSEMI_NAMES_KEY"


def keyed(name: str, key: bytes = KEY) -> str:
    """A name as the keyed list holds it, computed here on its own: HMAC-SHA-256 of its lower-case UTF-8 under the
    key, its first HASH_BYTES bytes (the width of every published hash of the profile)."""
    return hmac.new(key, name.lower().encode("utf-8"), hashlib.sha256).digest()[: profile_schema.HASH_BYTES].hex()


def _key_file(path: Path, key: bytes = KEY) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(key.hex() + "\n", encoding="ascii")
    path.chmod(0o600)
    return path


# a synthetic program; its census file is named from it, never as a literal (G-DATA-2's census form)
PROG = "zqloop"
CITE = ":3"  # a census citation's line, joined at run time (a literal citation by name is G-DATA-2's form)


def _voice(letters: str) -> str:
    """A synthetic voice ID of the game's voice-id form, built at run time (a literal one is G-DATA-2's form)."""
    return f"{letters}_{1:06d}"


def _copies(root: Path) -> tuple[Path, Path]:
    """A DATA_OUT with the two inventories and a KoHD folder (every name invented)."""
    data, kohd = root / "out", root / "kohd"
    jp = {
        "archives": [{"name": "zq01001.arc"}, {"name": "zqprogs.arc"}],
        "other_files": [{"name": "Zq.exe"}, {"name": "zqsave/"}],
        "skipped_files": [],
        "entries": [
            {"name": "ep_q07", "key": "src:zq01001.arc/ep_q07:0123456789abcdef"},
            {"name": "zqloop._bp"},
            {"name": "mask", "key": "src:zq01001.arc/mask:00000000000000aa"},  # an English word
            {"name": "4-2"},  # reads as a range of numbers
            {"name": "\u7d75\u5df1"},  # a non-ASCII name
        ],
    }
    en = {
        "archives": [{"name": "zq01001.arc"}],
        "other_files": [],
        "skipped_files": [],
        "entries": [{"name": "ep_r01"}],
    }
    for copy, doc in (("jp", jp), ("en", en)):
        (data / copy / "inventory").mkdir(parents=True)
        (data / copy / "inventory" / "inventory.json").write_text(json.dumps(doc), encoding="utf-8")
    (kohd / "zqdir").mkdir(parents=True)
    (kohd / "zqdir" / "zqpatch.txt").write_text("x", encoding="utf-8")
    return data, kohd


def _matcher(root: Path) -> gn.Matcher:
    data, kohd = _copies(root)
    return gn.Matcher.build(gn.load_names(data, kohd, WORDS))


def _scan(root: Path, files: dict[str, str], programs: dict[str, int] | None = None) -> list[Violation]:
    repo = root / "repo"
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    return gn.scan(repo, sorted(files), _matcher(root), programs or {})


def test_a_seeded_name_is_found_and_printed_as_its_hash(tmp_path: Path) -> None:
    """The red-first seed: a scenario file's name in a line of code is a finding at its path and line, named by the
    hash of the file's name; the name itself is nowhere in what is printed."""
    got = _scan(tmp_path, {"code/a.py": "x = 1\nload('EP_Q07')  # the scene\n"})
    assert [v.text() for v in got] == [
        f"code/a.py:2: G-DATA-2 game name {name_hash('ep_q07')} (a file or asset of the copies) "
        "(docs/design/style.md#g-data-2)"
    ]
    assert not any("ep_q07" in v.text().lower() for v in got)


@pytest.mark.parametrize(
    ("line", "hashed"),
    [
        ("open zq01001.arc", "zq01001.arc"),  # an archive
        ("the folder zq01001/", "zq01001.arc"),  # an archive without its extension: the archive's hash
        ("run zqloop._bp", "zqloop._bp"),  # a program
        (f"census {PROG}.bpsrc:12", "zqloop._bp"),  # a program's census file: the program's hash
        ("decompiled ep_q07.bsc", "ep_q07"),  # a scenario file's census file
        ("key src:zq01001.arc/ep_q07:0123456789abcdef", "src:zq01001.arc/ep_q07:0123456789abcdef"),  # an asset key
        (
            "key src:zq01001.arc/mask:00000000000000aa",
            "src:zq01001.arc/mask:00000000000000aa",
        ),  # the word's longer form
        ("ZQ.EXE beside it", "zq.exe"),  # any case
        ("a picture \u7d75\u5df1\u3067", "\u7d75\u5df1"),  # a non-ASCII name wherever it stands
        ("the EN copy's ep_r01", "ep_r01"),  # the EN copy's
        ("zqpatch.txt beside it", "zqpatch.txt"),  # the KoHD folder's
    ],
)
def test_every_form_of_a_name_is_found(tmp_path: Path, line: str, hashed: str) -> None:
    got = _scan(tmp_path, {"a.md": line})
    assert [v.message for v in got] == [f"game name {name_hash(hashed)} (a file or asset of the copies)"]


@pytest.mark.parametrize(
    "line",
    [
        "ep_q07x and xep_q07 and ep_q07_2",  # inside a longer token
        "a mask over the picture",  # an English word, bare
        "sections 4-2 of the design",  # a number range
        "the main loop",  # a word that is no name of these copies
    ],
)
def test_words_tokens_and_numbers_are_not_names(tmp_path: Path, line: str) -> None:
    assert _scan(tmp_path, {"a.md": line}) == []


def test_a_vocabulary_entry_is_searched_only_in_its_longer_forms(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gn, "VOCABULARY", frozenset({name_hash("zqloop")}))
    got = _scan(tmp_path, {"a.md": "a zqloop here\nzqloop._bp there\n"})
    assert [v.line for v in got] == [2]


def test_a_path_holding_a_name_is_a_finding_with_the_name_hashed(tmp_path: Path) -> None:
    got = _scan(tmp_path, {"tables/ep_q07.json": "{}"})
    shown = f"tables/{name_hash('ep_q07')}.json"
    assert [(v.path, v.line) for v in got] == [(shown, 0)]
    assert got[0].text().startswith(f"{shown}: G-DATA-2 the path holds game name {name_hash('ep_q07')}")


def test_a_citation_past_its_census_file_is_a_finding(tmp_path: Path) -> None:
    h = name_hash("zqloop._bp")
    files = {"a.py": f"# {h}:3 and {h}:2-4\n", "b.py": f"# {h}:40\n", "c.py": f"# {h}:4-41\n", "d.py": f"# {h}:0\n"}
    got = _scan(tmp_path, files, {h: 40})
    assert [(v.path, v.message) for v in got] == [
        ("c.py", f"citation {h}:4-41 lies outside its census file (40 lines)"),
        ("d.py", f"citation {h}:0 lies outside its census file (40 lines)"),
    ]


def _census(data: Path) -> None:
    """Census files of both copies: a program of the JP copy (and the EN copy's of the same name), a scenario file."""
    for copy in ("jp", "en"):
        progs = data / copy / "census" / "programs" / "zqprogs"
        progs.mkdir(parents=True)
        (progs / f"{PROG}.bpsrc").write_text(f"{copy}\n" * (10 if copy == "jp" else 3), encoding="utf-8")
    scen = data / "en" / "census" / "decompiled" / "zq01001"
    scen.mkdir(parents=True)
    (scen / "ep_r01.bsc").write_text("a\nb\n", encoding="utf-8")


def test_cite_resolves_a_citation_to_a_hash_named_link(tmp_path: Path) -> None:
    data, _ = _copies(tmp_path)
    _census(data)
    prog, scen = name_hash("zqloop._bp"), name_hash("ep_r01")
    got = gn.resolve(data, [f"{prog}:10", f"{scen}:1-2", f"{prog}:11", "0123456789abcdef:1"])
    assert [(r.within, r.lines) for r in got] == [(True, 10), (True, 2), (False, 10), (False, 0)]
    link = data / "jp" / "census" / "cite" / f"{prog}.bpsrc"  # the JP copy's file wins
    assert got[0].link == link and link.is_symlink() and link.read_text(encoding="utf-8") == "jp\n" * 10
    assert got[1].link == data / "en" / "census" / "cite" / f"{scen}.bsc" and got[3].link is None
    assert "zqloop" not in str(got[0].link) and "ep_r01" not in str(got[1].link)
    assert gn.resolve(data, [f"{prog}:1"])[0].link == link  # a second lookup keeps the link


def test_the_command_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    data, kohd = _copies(tmp_path)
    _census(data)
    words = tmp_path / "words"
    words.write_text("Mask\nmain\n", encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "a.py").write_text("ok\n", encoding="utf-8")
    (repo / "docs" / "b.md").write_text("the scene\n", encoding="utf-8")
    monkeypatch.setattr(gn, "ROOT", repo)
    monkeypatch.setattr(gn, "WORDS", words)
    monkeypatch.setattr(gn, "repo_files", lambda root: ["a.py", "docs/b.md"])
    scan = ["scan", "--data", str(data), "--kohd", str(kohd)]
    assert gn.main([*scan, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "violations": []}
    (repo / "a.py").write_text("ep_q07\n", encoding="utf-8")  # a seed
    assert gn.main(scan) == 1
    out = capsys.readouterr().out
    assert out.startswith(f"a.py:1: G-DATA-2 game name {name_hash('ep_q07')}") and "ep_q07" not in out
    assert gn.main(["scan", "--data", str(tmp_path / "none"), "--kohd", str(kohd)]) == 3
    assert gn.main(["scan", "--data", str(data), "--kohd", str(tmp_path / "none")]) == 3
    monkeypatch.setattr(gn, "WORDS", tmp_path / "none")
    assert gn.main(scan) == 3
    assert gn.main(["scan", "--data", str(data)]) == 2
    prog = name_hash("zqloop._bp")
    assert gn.main(["cite", f"{prog}:2", "--data", str(data)]) == 0
    assert capsys.readouterr().out == f"{data / 'jp' / 'census' / 'cite' / f'{prog}.bpsrc'}:2\n"
    assert gn.main(["cite", f"{prog}:99", "--data", str(data), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["citations"][0] == {
        "citation": f"{prog}:99",
        "lines": 10,
        "ok": False,
        "path": str(data / "jp" / "census" / "cite" / f"{prog}.bpsrc"),
    }
    assert gn.main(["cite", f"{PROG}.bpsrc:2", "--data", str(data)]) == 2  # a name, not a citation
    assert gn.main(["cite", f"{prog}:2", "--data", str(tmp_path / "none")]) == 3


# ---- names: the gate's denylist and its search (tools/lintkit/names.py) --------------------------------------------


def _set(root: Path) -> dict[str, str]:
    data, kohd = _copies(root)
    return gn.load_names(data, kohd, WORDS)


def test_the_list_is_minimal_and_the_gate_finds_every_name(tmp_path: Path) -> None:
    """A name holding a listed name as a token (an archive's stem in the archive's name, a program's in its census
    file, a scenario file's in its asset key) is left out, and so is an English word; the gate's search still fails on
    a line holding any name of the set, and on none of the words."""
    names = _set(tmp_path)
    listed = gn.denied(names)
    assert "zq01001" in listed and "zq01001.arc" not in listed and "zqloop" in listed and f"{PROG}.bpsrc" not in listed
    assert "ep_q07" in listed and not any(n.startswith("src:") for n in listed) and "mask" not in listed
    assert "src:zq01001.arc/mask:00000000000000aa" not in listed  # it holds the archive's name
    deny = gate.Denylist.from_docs([gn.names_doc(names, KEY)], KEY)
    assert gn.missed(names, deny) == []
    assert deny.find("a mask over the main picture") == [] and deny.find("ep_q07x xep_q07 ep_q07_2") == []
    assert [h for _, h in deny.find(f"cite {PROG.upper()}.bpsrc and ep_q07")] == [
        int(name_hash("zqloop"), 16),
        int(name_hash("ep_q07"), 16),
    ]


def test_the_list_is_keyed_names_no_name_and_bounds_the_search(tmp_path: Path) -> None:
    """The owner's decision of 2026-12-13 (a keyed hash, the key only on his Mac): every listed hash is the keyed one,
    no unkeyed hash of a name is published, and the list carries only the key's check value."""
    names = _set(tmp_path)
    doc = gn.names_doc(names, KEY)
    text = json.dumps(doc)
    assert not any(n in text for n in ("zq", "ep_q07", "ep_r01", "\\u7d75"))
    assert doc["format"] == gate.NAMES_FORMAT == profile_schema.NAMES_FORMAT
    assert doc["longest"] == len("zqpatch.txt") and doc["wide_longest"] == 2
    assert profile_schema.validate("names.json", doc) == []
    listed = doc["names"]
    assert isinstance(listed, list)
    assert sorted(str(h) for h in listed) == sorted(keyed(n) for n in gn.denied(names))
    assert not {name_hash(n) for n in names} & set(listed)  # no unkeyed hash of any name
    assert KEY.hex() not in text and doc["key_check"] != gn.names_doc(names, OTHER_KEY)["key_check"]
    assert profile_schema.validate("names.json", {**doc, "names": listed[::-1]})  # unsorted
    assert profile_schema.validate("names.json", {**doc, "names": ["zq"]})  # not a hash
    assert profile_schema.validate("names.json", {k: v for k, v in doc.items() if k != "key_check"})


def test_a_voice_form_needs_no_entry_and_a_name_the_search_cannot_find_stops_the_list() -> None:
    v = _voice("qvx")
    names = {v: v, f"{v}.bsc": v, "zqfile": "zqfile"}
    assert gn.denied(names) == ["zqfile"]
    with pytest.raises(ValueError, match="1 names the gate's search cannot find"):
        gn.denied({"zq file.txt": "zq file.txt"})
    with pytest.raises(ValueError, match="cannot find"):
        gn.denied({"ézq": "ézq"})  # non-ASCII without a CJK character


def _doc(names: list[str], key: bytes = KEY, longest: int = 9, wide: int = 2) -> dict[str, object]:
    return {
        "format": gate.NAMES_FORMAT,
        "key_check": gate.key_check(key, profile_schema.HASH_BYTES),
        "longest": longest,
        "wide_longest": wide,
        "names": sorted(keyed(n, key) for n in names),
    }


def test_the_gate_search_tokens_wide_names_and_forms() -> None:
    deny = gate.Denylist.from_docs([_doc(["zq.x-1", "\u7d75\u5df1"])], KEY)
    assert [at for at, _ in deny.find("a ZQ.X-1, b/zq.x-1.c")] == [2, 12]  # any case; inside a path
    assert deny.find("azq.x-1 zq.x-12 zq.x-1_b") == []  # a longer token
    assert [at for at, _ in deny.find("x\u7d75\u5df1\u3067")] == [1]  # wherever it stands
    found = gate.forms(
        f"see {PROG}.bpsrc{CITE}, zq.bsc{CITE} and {_voice('zqx')}_a; not <p>.bpsrc, *.bpsrc, {{p}}.bpsrc, zq.bsc"
    )
    assert [why.split(":")[0] for _, _, why in found] == [
        "a census program file named",
        "a census citation by a file's name",
        "a token of the game's voice-id form",
    ]
    assert gate.forms("vq_000001 qxyz000001x 0123456789abcdef") == []  # synthetic voices of the tests, a hash


def test_another_key_finds_nothing_and_fails_the_check_value() -> None:
    """The red-first seed of the keyed list: under another key no listed name is found, and the check value says so
    (a wrong key is a finding, never a quiet pass)."""
    doc = _doc(["zqgamefile"], longest=len("zqgamefile"))
    assert [h for _, h in gate.Denylist.from_docs([doc], KEY).find("load zqgamefile")] == [
        int(name_hash("zqgamefile"), 16)
    ]
    wrong = gate.Denylist.from_docs([doc], OTHER_KEY)
    assert wrong.find("load zqgamefile") == [] and wrong.wrong_key


def _tree(root: Path, text: str, key: bytes | None, listed_key: bytes = KEY) -> Path:
    """A fixture tree: a game profile's keyed list of one synthetic name, a document, and the tree's own key."""
    tree = root / "t.tree"
    table = tree / "converter/src/utsusemi/bgi/profiles/zq/names.json"
    table.parent.mkdir(parents=True)
    table.write_text(json.dumps(_doc(["zqgamefile"], listed_key, longest=10, wide=0)), encoding="ascii")
    (tree / "docs").mkdir()
    (tree / "docs" / "notes.md").write_text(text, encoding="utf-8")
    if key is not None:
        _key_file(tree / gate.FIXTURE_KEY, key)
    return tree


def _data(tree: Path) -> list[str]:
    return [v.text() for v in lint.run(fixture_view(tree), lint.Options(checks=["data"]))]


def test_with_the_key_a_listed_name_fails_and_the_message_names_its_hash(tmp_path: Path) -> None:
    got = _data(_tree(tmp_path, "The scene loads ZQGameFile first.\n", KEY))
    assert got == [
        f"docs/notes.md:1: G-DATA-2 game name {name_hash('zqgamefile')} (listed by a game profile: write its hash) "
        "(docs/design/style.md#g-data-2)"
    ]


def test_without_the_key_the_keyed_part_is_skipped_in_one_line_and_the_forms_still_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The public mode (the owner's decision of 2026-12-13: a public copy checks by the forms): no key, so the
    keyed search cannot run - one line says so (not a silent pass) - while the forms that need no list still fail."""
    tree = _tree(tmp_path, f"The scene loads ZQGameFile first, then {PROG}.bpsrc.\n", None)
    deny = gate.denylist(fixture_view(tree))
    assert deny.skipped is not None and "skipped" in deny.skipped and "no names key" in deny.skipped
    assert lint.main(["data", "--fixture", str(tree)]) == 1
    out, err = capsys.readouterr()
    assert [line.split(": G-DATA-2 ")[1].split(" (match")[0] for line in out.splitlines()] == [
        "a census program file named: cite <the hash of the program's file name>:<line>"
    ]
    assert len([line for line in err.splitlines() if "G-DATA-2" in line]) == 1 and "skipped" in err


def test_a_wrong_key_a_leaked_key_and_a_key_file_in_the_tree_are_findings(tmp_path: Path) -> None:
    wrong = _data(_tree(tmp_path / "a", "clean\n", OTHER_KEY))
    assert len(wrong) == 1 and "does not match the list's check value" in wrong[0]
    leaked = _data(_tree(tmp_path / "b", f"key = {KEY.hex().upper()}\n", KEY))
    assert len(leaked) == 1 and leaked[0].startswith("docs/notes.md:1: G-DATA-2 the names key")
    assert KEY.hex() not in leaked[0].lower()
    tree = _tree(tmp_path / "c", "clean\n", KEY)
    _key_file(tree / "docs" / "names.key")
    got = _data(tree)
    assert any(v.startswith("docs/names.key: G-DATA-2 a names key file") for v in got), got


def test_a_key_others_can_read_or_of_another_form_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = _key_file(tmp_path / "names.key")
    monkeypatch.setenv(KEY_ENV, str(key))
    assert gate.load_key() == KEY
    key.chmod(0o644)
    with pytest.raises(gate.KeyFileError, match="chmod 600"):
        gate.load_key()
    key.chmod(0o600)
    key.write_text("not hex\n", encoding="ascii")
    with pytest.raises(gate.KeyFileError, match="64 hex digits") as exc:
        gate.load_key()
    assert "not hex" not in str(exc.value)
    monkeypatch.setenv(KEY_ENV, str(tmp_path / "none"))
    with pytest.raises(gate.KeyFileError, match="names no file"):
        gate.load_key()


def _copy(root: Path) -> Path:
    """A copy of the game: an archive with two entries, a loose file, a download tool's hidden folder."""
    copy = root / "copy"
    (copy / ".tool").mkdir(parents=True)
    (copy / ".tool" / "zqmanifest").write_text("x", encoding="utf-8")
    (copy / "zq09001.arc").write_bytes(arc.build_archive([("zqentry", b"a"), (_voice("qzw"), b"b")]))
    (copy / "zqgame.exe").write_bytes(b"MZ")
    return copy


def test_a_copy_gives_its_files_and_its_archives_entries(tmp_path: Path) -> None:
    assert sorted(gn.copy_names(_copy(tmp_path))) == [_voice("qzw"), "zq09001.arc", "zqentry", "zqgame.exe"]
    with pytest.raises(gn.MissingInputError):
        list(gn.copy_names(tmp_path / "none"))
    (tmp_path / "copy" / "bad.arc").write_bytes(b"BURIKO ARC20" + b"\xff\xff\xff\x7f")
    with pytest.raises(gn.MissingInputError, match="index fails"):
        list(gn.copy_names(tmp_path / "copy"))


def test_names_write_check_and_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data, kohd = _copies(tmp_path)
    copy = _copy(tmp_path)
    words = tmp_path / "words"
    words.write_text("mask\nmain\n", encoding="utf-8")
    monkeypatch.setattr(gn, "WORDS", words)
    monkeypatch.setattr(profile, "PROFILE_DIR", tmp_path / "profile")
    monkeypatch.setenv(KEY_ENV, str(_key_file(tmp_path / "key" / "names.key")))
    args = ["--data", str(data), "--kohd", str(kohd), "--copy", str(copy)]
    assert gn.main(["names", "--check", *args]) == 3  # no list yet
    assert gn.main(["names", "--write", *args, "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] and doc["missed"] == [] and doc["voice"] == [2, 0] and doc["listed"] < doc["names"]
    table = tmp_path / "profile" / "names.json"
    written = json.loads(table.read_text(encoding="ascii"))
    assert keyed("zqentry") in written["names"] and keyed(_voice("qzw")) not in written["names"]
    assert name_hash("zqentry") not in written["names"]  # the unkeyed hash is not published
    assert gn.main(["names", "--check", *args]) == 0
    table.write_text(profile.dumps({**written, "names": [h for h in written["names"] if h != keyed("zqentry")]}))
    capsys.readouterr()
    assert gn.main(["names", "--check", *args]) == 1
    assert capsys.readouterr().out.startswith(f"{name_hash('zqentry')}: a name of the copies the gate does not find")
    assert gn.main(["names", *args]) == 2  # --write or --check
    assert gn.main(["name", name_hash("zqloop._bp"), f"{name_hash('zqentry')}:3", *args]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == [f"{name_hash('zqloop._bp')}: zqloop._bp", f"{name_hash('zqentry')}:3: zqentry"]
    assert gn.main(["name", "0123456789abcdef", *args]) == 1
    assert gn.main(["name", "zqentry", *args]) == 2


def test_names_writes_only_the_table_declared_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ruling LR-366: names.json is declared gamenames' (profile_schema.TABLES) and its --check is the table's one
    check; declared another writer's, `names` refuses before it reads or writes anything (exit 1)."""
    assert profile_schema.owned(profile_schema.GAMENAMES, (gn.NAMES_REL,)) == []
    data, kohd = _copies(tmp_path)
    monkeypatch.setattr(profile, "PROFILE_DIR", tmp_path / "profile")
    tables = dict(profile_schema.TABLES)
    tables[gn.NAMES_REL] = profile_schema.Table(profile_schema.validate_names, profile_schema.ALIGN)
    monkeypatch.setattr(profile_schema, "TABLES", tables)
    assert gn.main(["names", "--write", "--data", str(data), "--kohd", str(kohd)]) == 1
    assert "names.json: its declared writer is align, not gamenames" in capsys.readouterr().err
    assert not (tmp_path / "profile" / "names.json").exists()


def test_names_write_makes_the_key_once_private_and_never_prints_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No key yet: --write makes one (32 random bytes, 64 hex digits, mode 0600, never printed) and keeps it after;
    --check without a key is a missing input (data-check runs the keyed check on the owner's Mac)."""
    data, kohd = _copies(tmp_path)
    words = tmp_path / "words"
    words.write_text("mask\nmain\n", encoding="utf-8")
    monkeypatch.setattr(gn, "WORDS", words)
    monkeypatch.setattr(profile, "PROFILE_DIR", tmp_path / "profile")
    key = tmp_path / "private" / "names.key"
    monkeypatch.setenv(KEY_ENV, str(key))
    args = ["--data", str(data), "--kohd", str(kohd)]
    assert gn.main(["names", "--check", *args]) == 3  # no key, no list
    assert gn.main(["names", "--write", *args]) == 0
    assert key.is_file() and (key.stat().st_mode & 0o777) == 0o600
    first = key.read_text(encoding="ascii").strip()
    assert len(bytes.fromhex(first)) == 32
    out, err = capsys.readouterr()
    assert first not in out + err and first not in (tmp_path / "profile" / "names.json").read_text(encoding="ascii")
    assert gn.main(["names", "--write", *args]) == 0 and key.read_text(encoding="ascii").strip() == first
    key.unlink()
    assert gn.main(["names", "--check", *args]) == 3
