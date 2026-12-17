# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The game profile is content-free (PLAN.md, the open-source rule): every file of
converter/src/utsusemi/bgi/profiles/subahibi/ is ASCII only and every table passes its schema (no field a text
could sit in), proven here on the repository's own files without game data. The text hashes are keyed
(docs/design/profile.md section 3, R-13): the three tests of that section run here on a synthetic game -
the regenerated profile passes the checks of section 2 (the tests on the repository's files, after
`utsusemi align`), the unkeyed hash of a short line is in no table, and the key test (the key, every HMAC
intermediate and the SHA-256 of the key's input are in no file of the repository or of the written
profile; the key is derived from scenario bytes only and never written). With the key unknown here, the
search of the profile's sources for a hashed game text runs on a synthetic profile; `utsusemi align
--check` (make data-check) runs it on the real one, and searches the game's texts for every string.

Invariants (docs/design/invariants.md): INV-DATA-4 (the publishable profile holds only identifiers,
keyed hashes, offsets, coordinates and our words, and nothing in the repository lets anyone derive the
hash key) and INV-DATA-1 (no game text in the repository: the profile's part)."""

import ast
import base64
import copy as copying
import hashlib
import hmac
import json
import math
import pickle
import struct
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import synthetic
from utsusemi import cli
from utsusemi.bgi import align, profile, profile_schema, scenario
from utsusemi.bgi.arc import build_archive
from utsusemi.bgi.profiles.subahibi import judgements
from utsusemi.common import REPO_ROOT, as_json_object, name_hash
from utsusemi.common.jsonout import NotJsonError


def _tables() -> Iterator[tuple[str, Any]]:
    for p in profile.files():
        if p.suffix == ".json":
            yield profile.rel(p), json.loads(p.read_text(encoding="ascii"))


def test_every_profile_file_is_ascii() -> None:
    bad = []
    for p in profile.files():
        data = p.read_bytes()
        if any(b > 0x7F for b in data):
            bad.append(profile.rel(p))
    assert bad == []


def test_every_profile_table_is_valid_and_canonical() -> None:
    seen = 0
    for rel, doc in _tables():
        assert profile_schema.validate(rel, doc) == [], rel
        assert (profile.PROFILE_DIR / rel).read_text(encoding="ascii") == profile.dumps(doc), rel
        seen += 1
    assert seen >= 1


def test_every_profile_table_has_one_declared_writer_that_writes_exactly_its_own() -> None:
    """Ruling LR-366: every file of the profile has a declared writer (profile_schema.TABLES), and each writer writes
    exactly the tables declared its own - align (the alignment tables by their pattern, the others by name), the
    frame-review and menu-review pages here, steamprofile, gamenames and shipmeasured in tools/tests - so each table is
    compared by one check; a wrong writer, an undeclared table and a declared one the writer does not write are
    named."""
    from utsusemi.bgi import decisions, dispatch
    from utsusemi.cli import data, menuart
    from utsusemi.ir import menupos

    rels = [profile.rel(p) for p in profile.files() if p.suffix == ".json"]
    assert [rel for rel in rels if profile_schema.writer(rel) is None] == [] and len(rels) >= 1
    assert {t.writer for t in profile_schema.TABLES.values()} == set(profile_schema.WRITERS)
    align_tables = (
        "alignment/summary.json",
        "ui.json",
        "pictures.json",
        data.DECODE_TABLE,
        data.HINTS_TABLE,
        dispatch.FILE,
    )
    assert profile_schema.owned(profile_schema.ALIGN, align_tables) == []
    assert profile_schema.writer("alignment/kohd/0123456789abcdef.json") == profile_schema.ALIGN
    assert profile_schema.owned(profile_schema.FRAME_REVIEW, (decisions.TABLE,)) == []
    assert profile_schema.owned(profile_schema.MENU_REVIEW, (menupos.TABLE,)) == []
    menuart.own()
    assert profile_schema.owned(profile_schema.ALIGN, ("ui.json", "framing-steam.json", "stray.json")) == [
        "framing-steam.json: its declared writer is steamprofile, not align",
        "stray.json: its declared writer is none, not align",
        "alignment/summary.json: declared align's, but align does not write it",
        "decode.json: declared align's, but align does not write it",
        "dispatch.json: declared align's, but align does not write it",
        "hints.json: declared align's, but align does not write it",
        "pictures.json: declared align's, but align does not write it",
    ]


def test_a_windows_path_of_a_profile_table_finds_its_writer() -> None:
    """Ruling LR-373: on Windows a path's own string has backslashes, so a table's name is taken with `profile.rel`
    (forward slashes on every system) before the schemas and the writers are asked; a Windows path of every kind of
    table, the alignment tables' pattern included, finds its writer."""
    from pathlib import PureWindowsPath

    root = PureWindowsPath("C:\\zq\\profile")
    for name, writer in (
        ("alignment\\en\\0123456789abcdef.json", profile_schema.ALIGN),
        ("alignment\\summary.json", profile_schema.ALIGN),
        ("menu_offsets.json", profile_schema.MENU_REVIEW),
    ):
        got = profile.rel(root / name, root)
        assert "\\" not in got and profile_schema.writer(got) == writer, (got, writer)


def test_judgement_strings_are_not_hashed_texts(tmp_path: Path) -> None:
    """INV-DATA-4, profile.md section 2: a string of the profile's sources whose keyed hash a table holds is a
    quotation. The judgements are ASCII; the search itself is proven on a synthetic profile (the real one
    runs in `align --check`, which has the key)."""
    strings = [
        n.value
        for path in sorted((profile.PROFILE_DIR / "judgements").glob("*.py"))
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]
    assert strings and all(s.isascii() for s in strings)
    key = synthetic.key()
    table = {"rows": [["msg", [16], [], None, "jp_only", 1.0, "none", None, [key.text_hash("a quoted line")], []]]}
    (tmp_path / "judgements").mkdir()
    (tmp_path / "judgements" / "words.py").write_text('MEANING = "our own words"\nNOTE = "a quoted line"\n')
    assert profile.hashed_quotations(key, [table], tmp_path) == ["judgements/words.py:2"]


def test_judgements_render() -> None:
    j = judgements.judgements()
    assert j["commands"] and all(t.startswith("0x") for t in j["commands"])
    json.dumps(j)
    assert set(judgements.DEBUG_FILES) <= set(j["files"])


# ---- the validators themselves (red on content) ---------------------------------------------------------


def _table(**over: Any) -> dict[str, Any]:
    t: dict[str, Any] = {
        "format": "utsusemi-alignment/3",
        "file": name_hash("sc_test"),  # names by their hashes (ruling LR-77)
        "jp_sha256": "a" * 64,
        "en_sha256": "b" * 64,
        "columns": list(profile_schema.COLUMNS),
        "rows": [
            [
                "msg",
                [16],
                [20],
                None,
                "1:1",
                1.0,
                "voice",
                name_hash("vq_000002"),
                ["0" * 16],
                ["1" * 16],
                [[1, 24, None]],
            ],
            ["choice", [40], [], 1, "jp_only", 0.9, "structure", None, ["2" * 16], [], None],
        ],
    }
    t.update(over)
    return t


def test_validator_accepts_a_table_and_rejects_text() -> None:
    assert profile_schema.validate_alignment(_table()) == []
    assert profile_schema.validate_alignment(_table(text="a line of the game"))  # a field for text
    row = ["msg", [16], [20], None, "1:1", 1.0, "voice", "\u3042\u3044", ["0" * 16], ["1" * 16], None]  # CJK name
    assert profile_schema.validate_alignment(_table(rows=[row]))
    row = ["msg", [16], [20], None, "1:1", 1.0, "voice", "vq_000002", ["0" * 16], ["1" * 16], None]  # a voice ID
    assert profile_schema.validate_alignment(_table(rows=[row]))  # (not its hash)
    assert profile_schema.validate_alignment(_table(file="sc_test"))  # a file's name, not its hash
    row = ["msg", [16], [20], None, "1:1", 1.0, "voice", None, ["not a hash at all"], ["1" * 16], None]
    assert profile_schema.validate_alignment(_table(rows=[row]))
    row = ["msg", [16], [20], None, "1:1", 1.0, "a basis that is prose", None, ["0" * 16], ["1" * 16], None]
    assert profile_schema.validate_alignment(_table(rows=[row]))
    bad: list[Any] = [[["a placement as prose"]], [[2, 0, 0]], [[0, 1 << 20, 0]], [None, None]]
    for cur in bad:  # coordinates only, one per translated unit
        crow: list[Any] = ["msg", [16], [20], None, "1:1", 1.0, "voice", None, ["0" * 16], ["1" * 16], cur]
        assert profile_schema.validate_alignment(_table(rows=[crow])), cur


def test_summary_and_ui_schemas_are_enumerated(tmp_path: Path) -> None:
    """INV-DATA-4 (critic M1 of wave 1): alignment/summary.json and ui.json have enumerated, typed schemas - no
    field a text or a piece of the key could occupy (enum values, identifiers of their pattern, keyed hashes
    of exactly the published width, asset keys of their grammar, bounded counts, short decimals) - and a path
    no schema covers is refused."""
    prof = _align(_game(tmp_path), tmp_path)
    summary = json.loads((prof / "alignment" / "summary.json").read_text())
    ui_doc = json.loads((prof / "ui.json").read_text())
    assert (
        profile_schema.validate("alignment/summary.json", summary) == []
        and profile_schema.validate("ui.json", ui_doc) == []
    )
    choice = ui_doc["choices"][0]
    bad_summaries = [
        summary | {"note": "our words"},  # a field the schema does not name
        summary | {"jp_only_files": ["two words"]},  # prose where a file name's hash belongs
        summary | {"jp_only_files": ["sc_b"]},  # a file name, not its hash
        summary | {"jp_only_files": ["\u732b"]},  # CJK
        summary | {"profile_key_check": "0" * (2 * profile_schema.HASH_BYTES + 2)},  # a hash wider than published
        summary | {"jp_scenario_files": 1 << 200},  # a count wide enough to carry the key
        summary | {"files_aligned": 2.5},
        summary | {"model": summary["model"] | {"variance": 1 / 3}},  # a long decimal
        summary | {"dispatch_tables_differ_at": ["0x12z"]},
    ]
    for doc in bad_summaries:
        assert profile_schema.validate("alignment/summary.json", doc), [k for k in doc if doc[k] != summary.get(k)]
    bad_ui = [
        ui_doc | {"choices": [choice | {"jp_label": "two words"}]},
        ui_doc | {"choices": [choice | {"jp_key": "src:data02000.arc/pic:" + "0" * 16}]},  # a key, not its hash
        ui_doc | {"choices": [choice | {"needs": "something else"}]},
        ui_doc | {"pictures_by_category": {"a category": {"identical": 1}}},
        ui_doc | {"ui_pictures_by_prefix": {"two words": {"identical": 1}}},
        ui_doc | {"extra_field": 1},
    ]
    for doc in bad_ui:
        assert profile_schema.validate("ui.json", doc)
    assert profile_schema.validate("notes.json", {"format": "x"})
    assert profile_schema.validate("alignment/en/X Y.json", {})
    assert profile_schema.validate("alignment/en/sc_test.json", _table())  # a table under a name, not a hash


def test_decode_schema_is_enumerated() -> None:
    """INV-DATA-4 and INV-CONV-5: decode.json holds, per copy, the count of the decode digest's items of each
    kind and the digest (one SHA-256), nothing a text, a name or a per-entry hash could occupy."""
    copy = {"counts": {"cbg2": 2, "cbg1": 1, "bf_movie_frames": 3}, "sha256": "ab" * 32}
    good = {"format": "utsusemi-decode/1", "copies": {"jp": copy, "en": copy}}
    assert profile_schema.validate("decode.json", good) == []
    counts = copy["counts"]
    assert isinstance(counts, dict)
    bad = [
        good | {"note": "our words"},  # a field the schema does not name
        good | {"format": "utsusemi-decode/2"},
        good | {"copies": {"jp": copy}},  # a copy missing
        good | {"copies": {"jp": copy, "en": copy, "kohd": copy}},  # a copy the schema does not name
        good | {"copies": {"jp": copy | {"sha256": "ab" * 33}, "en": copy}},  # wider than a SHA-256
        good | {"copies": {"jp": copy | {"sha256": "a line of the game"}, "en": copy}},
        good | {"copies": {"jp": copy | {"entries": ["ab" * 32]}, "en": copy}},  # per-entry hashes
        good | {"copies": {"jp": copy | {"counts": counts | {"cbg2": 1 << 200}}, "en": copy}},  # a count that wide
        good | {"copies": {"jp": copy | {"counts": {"cbg2": 2, "cbg1": 1}}, "en": copy}},  # a kind missing
        good | {"copies": {"jp": copy | {"counts": counts | {"bf_movie": 1}}, "en": copy}},  # a kind not named
    ]
    for doc in bad:
        assert profile_schema.validate("decode.json", doc), doc


def test_write_refuses_content(tmp_path: Path) -> None:
    rel = f"alignment/en/{name_hash('sc_test')}.json"
    profile.write(rel, _table(), tmp_path)
    assert json.loads((tmp_path / rel).read_text()) == _table()
    with pytest.raises(profile.ProfileError):
        profile.write(f"alignment/en/{name_hash('x')}.json", _table(), tmp_path)  # under another file's hash
    try:
        profile.write(f"alignment/en/{name_hash('y')}.json", _table(text="x"), tmp_path)
    except ValueError:
        pass
    else:
        raise AssertionError("a table with a text field was written")
    with pytest.raises(profile.ProfileError):
        profile.write("notes.json", {"format": "x"}, tmp_path)  # a path no schema covers


def test_find_text_finds_a_game_line_inside_a_string() -> None:
    # invented lines (the tests carry no game text)
    cat = "\u732b\u306f\u7a93\u8fba\u3067\u3088\u304f\u5bdd\u3066\u3044\u308b\u3002"
    texts = ["The lighthouse keeper counted twelve ships.", "Hi.", cat]
    assert profile.find_text(["meaning: The lighthouse keeper counted twelve ships. (quoted)"], texts)
    assert profile.find_text([f"prefix {cat} suffix"], texts)
    assert profile.find_text(["keeper counted twelve ships"], texts)  # a long string inside a game text
    assert profile.find_text(["Hi.", "0123456789abcdef", "twelve"], texts) == []  # short strings are words


# ---- the keyed hashes (profile.md section 3, R-13) ---------------------------------------------------------

SHORT = "Oh."  # an invented short line: its unkeyed hash is a guess away


def _game(root: Path) -> dict[str, Path]:
    """Synthetic JP and EN copies (the JP one with a short line and a picture of a non-ASCII name that differs
    between the copies) and the fake OpenBGI."""
    jp = synthetic.write_copy(root / "jp", "jp")
    en = synthetic.write_copy(root / "en", "en")
    files = [
        (
            "sc_a",
            synthetic.scenario_file(
                [(SHORT, "Speaker"), ("second line a", 0)], ["label one", "label two"], "vq_000001"
            ),
        ),
        ("sc_b", synthetic.scenario_file([("only line b", 0)], [], None)),
    ]
    (jp / "data01001.arc").write_bytes(build_archive(files))
    name = "\u7d75"  # one CJK character: an entry name the profile may hold only as a keyed hash
    (jp / "data02001.arc").write_bytes(build_archive([(name, synthetic.picture(5))]))
    (en / "data02001.arc").write_bytes(build_archive([(name, synthetic.picture(6))]))
    return {"jp": jp, "en": en, "openbgi": synthetic.fake_openbgi(root / "tools")}


def _align(game: dict[str, Path], root: Path) -> Path:
    prof = root / "profile"
    argv = ["align", "--jp", str(game["jp"]), "--en", str(game["en"]), "--out", str(root / "out")]
    argv += [*synthetic.inventories(game["jp"], game["en"], root / "inventories"), "--profile", str(prof)]
    assert cli.run([*argv, "--openbgi", str(game["openbgi"])]) == 0
    return prof


def _texts(game: dict[str, Path]) -> list[str]:
    """Every string of the synthetic copies' scenario units and every entry name: what the profile may hash."""
    out = []
    for copy in ("jp", "en"):
        for _, sc in align.load_copy(game[copy], game["openbgi"]).scripts.values():
            for u in sc.units:
                out += [x for x in (u.text, u.speaker) if x]
        out += [e.name for e in synthetic.entries(game[copy])]
    return sorted(set(out))


def test_the_unkeyed_hash_of_a_short_line_is_in_no_table(tmp_path: Path) -> None:
    """INV-DATA-4 (profile.md section 3, test 2): the profile built with the key holds the keyed hash of a
    short line, never its unkeyed one; a non-ASCII entry name is labelled by its keyed hash, which the tables hold
    only hashed again, as every name (ruling LR-77)."""
    game = _game(tmp_path)
    prof = _align(game, tmp_path)
    key = align.copy_key(game["jp"])
    text = "\n".join(p.read_text(encoding="ascii") for p in profile.files(prof))
    assert key.text_hash(SHORT) in text and hashlib.sha256(SHORT.encode()).hexdigest()[:16] not in text
    name = "\u7d75"
    assert name_hash(f"x-{key.text_hash(name)}") in text and f"x-{key.text_hash(name)}" not in text
    assert hashlib.sha256(name.encode()).hexdigest()[:16] not in text
    for rel, doc in ((profile.rel(p, prof), json.loads(p.read_text())) for p in profile.files(prof)):
        assert profile_schema.validate(rel, doc) == [], rel  # section 2 on the regenerated profile


def _primes(n: int) -> list[int]:
    out: list[int] = []
    k = 2
    while len(out) < n:
        if all(k % p for p in out):
            out.append(k)
        k += 1
    return out


def _icbrt(n: int) -> int:
    x = 1 << ((n.bit_length() + 2) // 3)
    while True:
        y = (2 * x + n // (x * x)) // 3
        if y >= x:
            break
        x = y
    while x**3 > n:
        x -= 1
    while (x + 1) ** 3 <= n:
        x += 1
    return x


# SHA-256 (FIPS 180-4), written here to compute the HMAC midstates hashlib does not expose
_K = [_icbrt(p << 96) & 0xFFFFFFFF for p in _primes(64)]
_H0 = [math.isqrt(p << 64) & 0xFFFFFFFF for p in _primes(8)]


def _rotr(x: int, n: int) -> int:
    return ((x >> n) | (x << (32 - n))) & 0xFFFFFFFF


def _compress(state: list[int], block: bytes) -> list[int]:
    w = list(struct.unpack(">16I", block))
    for t in range(16, 64):
        s0 = _rotr(w[t - 15], 7) ^ _rotr(w[t - 15], 18) ^ (w[t - 15] >> 3)
        s1 = _rotr(w[t - 2], 17) ^ _rotr(w[t - 2], 19) ^ (w[t - 2] >> 10)
        w.append((w[t - 16] + s0 + w[t - 7] + s1) & 0xFFFFFFFF)
    a, b, c, d, e, f, g, h = state
    for t in range(64):
        t1 = h + (_rotr(e, 6) ^ _rotr(e, 11) ^ _rotr(e, 25)) + ((e & f) ^ (~e & g)) + _K[t] + w[t]
        t2 = (_rotr(a, 2) ^ _rotr(a, 13) ^ _rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))
        a, b, c, d, e, f, g, h = (t1 + t2) & 0xFFFFFFFF, a, b, c, (d + t1) & 0xFFFFFFFF, e, f, g
    return [(x + y) & 0xFFFFFFFF for x, y in zip(state, [a, b, c, d, e, f, g, h], strict=True)]


def _midstate(block: bytes) -> bytes:
    return struct.pack(">8I", *_compress(_H0, block))


def _repository_files(root: Path = REPO_ROOT) -> list[Path]:
    """Every file git would publish: tracked, and untracked but not ignored."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        check=True,
    ).stdout
    return [p for p in (root / n.decode() for n in out.split(b"\0") if n) if p.is_file()]


def test_a_tool_cache_is_no_published_file_and_a_tracked_secret_is_still_found(tmp_path: Path) -> None:
    """The secrets scan reads every file git would publish. A tool's cache (mypy, ruff, pytest) is ignored by the
    repository's .gitignore, not only by the .gitignore the tool writes into the cache once its folder exists, so a
    cache file the tool makes and removes while the scan runs is never listed (a gate's converter run failed reading
    one that had vanished; the seed: without those lines it is listed and its read fails); a tracked file holding a
    secret is still found."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".gitignore").write_bytes((REPO_ROOT / ".gitignore").read_bytes())
    secret = hashlib.sha256(b"utsusemi-test-secret").digest()
    (repo / "notes.txt").write_text(secret.hex(), encoding="ascii")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", ".gitignore", "notes.txt"], cwd=repo, check=True)
    made = []
    for cache in (".mypy_cache", ".ruff_cache", ".pytest_cache"):
        (repo / "converter" / cache / "3.14").mkdir(parents=True)  # its own .gitignore not written yet
        made.append(repo / "converter" / cache / "3.14" / "cache.json")
        made[-1].write_bytes(b"{}")
    paths = _repository_files(repo)
    for f in made:
        f.unlink()  # the tool removes them while the scan runs
    assert profile.find_secrets({"planted": (secret, True)}, paths) == [f"{repo / 'notes.txt'}: planted"]


def test_the_key_and_its_intermediates_are_in_no_published_file(tmp_path: Path) -> None:
    """INV-DATA-4, the key test of profile.md section 3: on a synthetic game, derive the key, write the profile,
    then search every file of the repository and of the written profile for the key, every HMAC intermediate
    (the padded key xor ipad and opad, their SHA-256 midstates, every hashed text's inner hash and whole tag
    past the published prefix, the check value's whole tag) and the SHA-256 of the concatenated input: none
    may appear, in raw, hex or base64 form."""
    pad = b"abc" + b"\x80" + bytes(52) + struct.pack(">Q", 24)
    assert struct.pack(">8I", *_compress(_H0, pad)) == hashlib.sha256(b"abc").digest()  # the SHA-256 above is right
    game = _game(tmp_path)
    prof = _align(game, tmp_path)
    files = align.load_copy(game["jp"], game["openbgi"]).files
    key = profile.derive_key(files)
    assert key.check_value() == json.loads((prof / "alignment" / "summary.json").read_text())["profile_key_check"]
    forms = dict(profile.secret_forms(files))
    secret = forms["key"][0]
    k = secret.ljust(64, b"\0")
    ipad, opad = bytes(b ^ 0x36 for b in k), bytes(b ^ 0x5C for b in k)
    forms["inner midstate"] = (_midstate(ipad), True)
    forms["outer midstate"] = (_midstate(opad), True)
    forms["sha256 of the input"] = (
        hashlib.sha256(b"".join(f.payload for f in sorted(files, key=lambda f: f.name.lower()))).digest(),
        True,
    )
    for i, text in enumerate([*_texts(game), "utsusemi-profile-check"]):
        m = text.encode()
        forms[f"inner hash {i}"] = (hashlib.sha256(ipad + m).digest(), True)
        tag = hmac.new(secret, m, hashlib.sha256).digest()
        assert tag == hashlib.sha256(opad + hashlib.sha256(ipad + m).digest()).digest()
        forms[f"tag {i}"] = (tag, False)  # its first bytes are the published hash
    paths = [*_repository_files(), *profile.files(prof)]
    assert len(paths) > 100 and profile.find_secrets(forms, paths) == []
    leak = tmp_path / "leak.txt"  # the search itself: a planted secret is found
    leak.write_text(base64.b64encode(_midstate(ipad)).decode())
    assert profile.find_secrets(forms, [leak]) == [f"{leak}: inner midstate"]


def test_the_key_takes_only_scenario_bytes_and_is_never_written(tmp_path: Path) -> None:
    """INV-DATA-4 (profile.md section 3): the derivation accepts only the decoded bytes of scenario files (its
    input type), and neither that type nor the key is a JSON value, so the profile writer refuses both."""
    sc = synthetic.scenario_file([("a line", 0)], [], None)
    f = profile.ScenarioFile("sc", sc)
    key = profile.derive_key([f])
    assert (
        key.text_hash("x")
        == hmac.new(hashlib.sha256(b"utsusemi-profile-key-v1" + sc).digest(), b"x", hashlib.sha256).hexdigest()[:16]
    )
    for bad in ([sc], ["a text"], [hashlib.sha256(sc).hexdigest()], []):
        with pytest.raises(profile.ProfileError):
            profile.derive_key(bad)  # type: ignore[arg-type]
    with pytest.raises(profile.ProfileError):
        profile.ScenarioFile("archive", build_archive([("sc", sc)]))  # not a scenario file's bytes
    with pytest.raises(profile.ProfileError):
        profile.derive_key([f, profile.ScenarioFile("SC", sc)])  # one name twice: no order
    secret = profile.secret_forms([f])["key"][0]
    for value in (key, f, secret):
        with pytest.raises((profile.ProfileError, NotJsonError)):
            profile.write("ui.json", as_json_object({"value": value}), tmp_path)
        with pytest.raises(profile.ProfileError):
            profile.write("ui.json", {"value": value}, tmp_path)  # type: ignore[dict-item]
    assert secret.hex() not in repr(key) and repr(f) == f"ScenarioFile('sc', {len(sc)} bytes)"
    assert scenario.is_scenario(sc) and sorted(tmp_path.iterdir()) == []


def _reachable(obj: object, depth: int = 3) -> list[object]:
    """Every value reachable from `obj` through its attributes (slots and instance dicts), to `depth`."""
    out = [obj]
    if depth:
        names = {n for c in type(obj).__mro__ for n in getattr(c, "__slots__", ())} | set(getattr(obj, "__dict__", {}))
        for n in sorted(names):
            v = getattr(obj, n, None)
            if not callable(v):
                out += _reachable(v, depth - 1)
    return out


def test_the_key_is_not_extractable() -> None:
    """INV-DATA-4 (critic M1 of wave 1): the key lives only inside an HMAC object that every hash copies -
    no attribute or method of ProfileKey yields its bytes, and it cannot be pickled or copied deep."""
    f = profile.ScenarioFile("sc", synthetic.scenario_file([("a line", 0)], [], None))
    key = profile.derive_key([f])
    secret = profile.secret_forms([f])["key"][0]
    assert not hasattr(key, "secret") and not hasattr(key, "__dict__")
    for v in _reachable(key):
        assert not (isinstance(v, (bytes, bytearray)) and secret in bytes(v)), type(v)
    for name in dir(key):
        v = getattr(key, name)
        if callable(v) and not name.startswith("__"):
            assert name in ("text_hash", "check_value"), name
    with pytest.raises((TypeError, profile.ProfileError)):
        pickle.dumps(key)
    with pytest.raises((TypeError, profile.ProfileError)):
        copying.deepcopy(key)
    assert key.text_hash("x") == hmac.new(secret, b"x", hashlib.sha256).hexdigest()[: 2 * profile_schema.HASH_BYTES]


def test_a_split_key_is_refused_by_the_writer_and_found_by_the_search(tmp_path: Path) -> None:
    """INV-DATA-4, the critic's seed of wave 1 (M1): the key's two halves in urlsafe base64 in
    alignment/summary.json - the writer refuses the table (no field for them), and the search finds them in
    any file, as it finds any piece of FRAGMENT bytes of a secret in hex at any offset."""
    game = _game(tmp_path)
    prof = _align(game, tmp_path)
    files = align.load_copy(game["jp"], game["openbgi"]).files
    forms = profile.secret_forms(files)
    secret = forms["key"][0]
    halves = [base64.urlsafe_b64encode(secret[:16]).decode(), base64.urlsafe_b64encode(secret[16:]).decode()]
    summary = json.loads((prof / "alignment" / "summary.json").read_text())
    leaked = summary | {"k1": halves[0], "k2": halves[1]}
    with pytest.raises(profile.ProfileError):
        profile.write("alignment/summary.json", leaked, tmp_path / "leak")
    planted = tmp_path / "summary.json"
    planted.write_text(json.dumps(leaked), encoding="ascii")
    assert profile.find_secrets(forms, [planted]) == [f"{planted}: key"]
    comment = tmp_path / "note.py"
    comment.write_text(f"# {secret[11 : 11 + profile.FRAGMENT].hex()}\n", encoding="ascii")  # a piece at an odd offset
    assert profile.find_secrets(forms, [comment]) == [f"{comment}: key"]
    published = tmp_path / "check.txt"  # the check value itself is published: not a finding
    published.write_text(profile.derive_key(files).check_value(), encoding="ascii")
    assert profile.find_secrets(forms, [published]) == []


def test_the_framing_tables_carry_a_key_piece_past_their_schemas_and_the_search_finds_it(tmp_path: Path) -> None:
    """INV-DATA-4, the key test extended to the framing tables of wave 4: hints.json's key column and framing.json's
    shot names hold 16 hex digits, so 8 bytes of the key fit there past their schemas; the search align runs on every
    table before it writes (and the gate on every file) finds them."""
    from utsusemi.bgi import decisions, hints
    from utsusemi.ir.framing import Camera

    game = _game(tmp_path)
    files = align.load_copy(game["jp"], game["openbgi"]).files
    forms = profile.secret_forms(files)
    piece = forms["key"][0][3:11].hex()
    table = hints.document([hints.Row(piece, "jp", 8, 8, ((0, 0, 4, 4),), ())])
    assert profile_schema.validate("hints.json", table) == []
    framing = decisions.document({f"{piece}-1a": Camera("fixed", 0)})
    assert profile_schema.validate("framing.json", framing) == []
    blobs = [("hints.json", profile.dumps(table).encode()), ("framing.json", profile.dumps(framing).encode())]
    assert profile.find_secrets_in(forms, blobs) == ["hints.json: key", "framing.json: key"]


def test_align_searches_before_it_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """INV-DATA-4 (critic m4 of wave 1): `utsusemi align` searches the tables as they would be written for the
    key's secrets before writing anything - a table that passes its schema but carries a piece of the key (a
    label that is the key's first bytes) fails the run, and no table is written."""
    from utsusemi.bgi import ui

    game = _game(tmp_path)
    secret = profile.secret_forms(align.load_copy(game["jp"], game["openbgi"]).files)["key"][0]
    build = ui.build

    def leaking(*args: Any) -> Any:
        doc: Any = build(*args)
        doc["choices"][0]["jp_label"] = secret[: profile_schema.HASH_BYTES].hex()  # a hash of the published width
        return doc

    monkeypatch.setattr(ui, "build", leaking)
    prof = tmp_path / "profile"
    argv = ["align", "--jp", str(game["jp"]), "--en", str(game["en"]), "--out", str(tmp_path / "out")]
    argv += synthetic.inventories(game["jp"], game["en"], tmp_path / "inventories")
    assert cli.run([*argv, "--profile", str(prof), "--openbgi", str(game["openbgi"])]) == 1
    assert not prof.exists() or profile.files(prof) == []


def test_align_refuses_a_decode_digest_that_carries_the_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """INV-DATA-4 and INV-CONV-5: a decode digest is 64 hex digits, as wide as the key in hex, so its schema
    cannot tell them apart; the search for the key's secrets does - align refuses a decode.json that carries
    the key, and writes nothing."""
    from utsusemi.bgi import decode_digest

    game = _game(tmp_path)
    secret = profile.secret_forms(align.load_copy(game["jp"], game["openbgi"]).files)["key"][0]
    document = decode_digest.document

    def leaking(copies: Any) -> Any:
        doc: Any = document(copies)
        doc["copies"]["en"]["sha256"] = secret.hex()
        return doc

    monkeypatch.setattr(decode_digest, "document", leaking)
    prof = tmp_path / "profile"
    argv = ["align", "--jp", str(game["jp"]), "--en", str(game["en"]), "--out", str(tmp_path / "out")]
    argv += synthetic.inventories(game["jp"], game["en"], tmp_path / "inventories")
    assert cli.run([*argv, "--profile", str(prof), "--openbgi", str(game["openbgi"]), "--json"]) == 1
    problems = json.loads(capsys.readouterr().out)["result"]["problems"]
    assert "decode.json (as written): key (a secret of the profile key in a published file)" in problems
    assert not prof.exists() or profile.files(prof) == []
