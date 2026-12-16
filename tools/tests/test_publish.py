# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/publish.py (the public release) on a synthetic repository: the export holds the tracked tree minus the
release's exclusions, as one commit under the given identity, made only after a clean audit; each class of the audit
fails on its seeded error (a secret, the names key, a file without a licence, a GPL file outside the patches folder,
the owner's personal data by class, an excluded file present, a placeholder or personal identity, a skipped keyed
search) and prints its file, line and class, never the value; the export refuses a folder it did not make."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import publish as pub
from lintkit import names as gate

KEY = bytes(range(32))  # a synthetic names key
TAG = "SPDX-" + "License-Identifier:"  # split, so that REUSE does not read the synthetic files' headers as ours
MIT = f"# {TAG} MIT\n# Copyright (c) 2026 The Utsusemi Authors\n"
IDENT = "zqnick <1+zqnick@users.noreply.github.com>"
SEED_ENV = "ZQ_LINT_SEED"
# a stand-in for the export's tools/lint.py: the JSON document the audit reads, seeded through SEED_ENV
LINT_STUB = (
    MIT
    + "import json, os, sys\n"
    + f"seed = os.environ.get('{SEED_ENV}')\n"
    + "doc = json.loads(seed) if seed else {'ok': True, 'violations': [], 'notes': []}\n"
    + "print(json.dumps(doc))\n"
    + "sys.exit(0 if doc['ok'] else 1)\n"
)


REUSE_ENV = "ZQ_REUSE_SEED"
REUSE_STUB = MIT + f"import os, sys\nsys.exit(int(os.environ.get('{REUSE_ENV}', '0')))\n"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def _repo(root: Path, extra: dict[str, str] | None = None) -> Path:
    """A synthetic repository with the release's own files, a licensed file, a tracked plan and a release list."""
    repo = root / "repo"
    files = {
        "LICENSE": "MIT License\n",
        "NOTICE": MIT + "notices\n",
        "README.md": f"<!-- {TAG} MIT -->\n# zq\n",
        "AUTHORS": MIT + IDENT + "\n",
        "LICENSES/MIT.txt": "MIT\n",
        "src/a.py": MIT + "x = 1\n",
        "PLAN.md": f"<!-- {TAG} MIT -->\nthe owner's plan\n",
        "tools/lint.py": LINT_STUB,
        "tools/reuse_lint.py": REUSE_STUB,
        "tools/release.toml": MIT + '[[exclude]]\npath = "PLAN.md"\nreason = "the owner\'s plan"\n',
        **(extra or {}),
    }
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    _git(repo.parent, "init", "-q", "-b", "main", str(repo))
    _git(repo, "add", "-A")
    env = ["-c", "user.name=Zqa Qowner", "-c", "user.email=zqa.qowner@zq-example.org"]
    _git(repo, *env, "commit", "-q", "-m", "synthetic")
    return repo


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    key = tmp_path / "private" / "names.key"
    key.parent.mkdir()
    key.write_text(KEY.hex() + "\n", encoding="ascii")
    key.chmod(0o600)
    monkeypatch.setenv(gate.KEY_ENV, str(key))
    terms = tmp_path / "private" / "terms.txt"
    terms.write_text("handle\tzqnick\ncopy folder\tzq_copy_hd\nmachine name\tZqMachine\n", encoding="utf-8")
    return terms


def _export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, terms: Path, extra: dict[str, str] | None = None, *args: str
) -> tuple[int, dict[str, object]]:
    repo = _repo(tmp_path, extra)
    monkeypatch.setattr(pub, "ROOT", repo)
    out = tmp_path / "export"
    code = pub.main(["export", "--out", str(out), "--terms", str(terms), "--json", *args])
    return code, {}


def _run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    terms: Path,
    extra: dict[str, str] | None = None,
    *args: str,
) -> tuple[int, dict[str, object]]:
    code, _ = _export(tmp_path, monkeypatch, terms, extra, *args)
    return code, json.loads(capsys.readouterr().out)


def test_a_clean_tree_is_one_commit_without_the_excluded_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], setup: Path
) -> None:
    code, doc = _run(tmp_path, monkeypatch, capsys, setup, None, "--author", IDENT)
    assert code == 0 and doc["ok"] and doc["commit"], doc
    out = tmp_path / "export"
    assert _git(out, "rev-list", "--count", "HEAD").strip() == "1"
    assert _git(out, "log", "-1", "--format=%an <%ae>|%cn <%ce>").strip() == f"{IDENT}|{IDENT}"
    assert "PLAN.md" not in _git(out, "ls-files") and (out / "src" / "a.py").is_file()
    assert doc["excluded"] == {"PLAN.md": "the owner's plan"}
    audit = doc["audit"]
    assert isinstance(audit, dict) and audit["licences"] == {"MIT": 8, "licence text": 1}
    # a second export replaces the first (its marker); a folder no export made is refused
    assert pub.main(["export", "--out", str(out), "--terms", str(setup), "--author", IDENT]) == 0
    other = tmp_path / "mine"
    other.mkdir()
    (other / "keep.txt").write_text("x", encoding="utf-8")
    assert pub.main(["export", "--out", str(other), "--terms", str(setup), "--dry-run"]) == 2
    assert pub.main(["export", "--out", str(pub.ROOT / "inside"), "--terms", str(setup), "--dry-run"]) == 2


def test_the_placeholder_identity_commits_only_in_a_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], setup: Path
) -> None:
    code, doc = _run(tmp_path, monkeypatch, capsys, setup)
    assert code == 1 and doc["commit"] is None
    assert "<commit>: USAGE the author is the placeholder: give --author (or --dry-run)" in str(doc["audit"])
    code, doc = _run(tmp_path / "b", monkeypatch, capsys, setup, None, "--dry-run")
    assert code == 0 and doc["commit"] and doc["dry_run"]


@pytest.mark.parametrize(
    ("extra", "finding"),
    [
        ({"src/k.py": MIT + "a = '-----BEGIN RSA " + "PRIVATE KEY-----'\n"}, "src/k.py:3: SECRET a private key block"),
        ({"src/k.py": MIT + "API_TOKEN" + " = 'Zq0aZq1bZq2cZq3dZq4e'\n"}, "src/k.py:3: SECRET a password or token"),
        ({"src/k.py": MIT + f"k = '{KEY.hex()}'\n"}, "src/k.py:3: SECRET the names key"),
        ({"deploy/id_ed25519": "x\n"}, "deploy/id_ed25519: SECRET a file a secret lives in"),
        ({"docs/n.md": "no header\n"}, "docs/n.md: LICENCE no licence"),
        ({"src/g.py": f"# {TAG} GPL-2.0-only\n"}, "src/g.py: LICENCE GPL-2.0-only has no licence"),
        ({"src/k.py": MIT + "# by Zqa Qowner\n"}, "src/k.py:3: PRIVACY name"),
        ({"src/k.py": MIT + "# zqa.qowner@zq-example.org\n"}, "src/k.py:3: PRIVACY e-mail"),
        ({"src/k.py": MIT + "p = '/Us" + "ers/zqowner/x'\n"}, "src/k.py:3: PRIVACY home path"),
        ({"src/k.py": MIT + "p = r'C:\\Us" + "ers\\zqowner\\x'\n"}, "src/k.py:3: PRIVACY home path"),
        ({"src/k.py": MIT + "# see zqnick's fork\n"}, "src/k.py:3: PRIVACY handle"),
        ({"src/k.py": MIT + "# built on zqmachine\n"}, "src/k.py:3: PRIVACY machine name"),
        ({"src/k.py": MIT + "g = '~/zq_copy_hd'\n"}, "src/k.py:3: PRIVACY copy folder"),
        ({"src/k.py": MIT + "# order" + " no. ZQ123456\n"}, "src/k.py:3: PRIVACY a purchase detail"),
        ({"src/k.py": MIT + "# claude.ai/code/" + "session_x\n"}, "src/k.py:3: PRIVACY agent session link"),
        (
            {"src/k.py": MIT + "# psp3000" + "-data/out/" + "stage2/1-a.md\n"},
            "src/k.py:3: PRIVACY a path into the owner's",
        ),
        ({"zq_copy_hd/a.py": MIT}, "zq_copy_hd/a.py: PRIVACY copy folder"),
        (
            {
                SEED_ENV: '{"ok": false, "violations": [{"rule": "G-DATA-2", "path": "a.md", "line": 2, '
                '"message": "game name 0123456789abcdef"}], "notes": []}'
            },
            "a.md:2: G-DATA-2 game name",
        ),
        ({SEED_ENV: '{"ok": true, "violations": [], "notes": ["G-DATA-2: the keyed name search skipped"]}'}, ""),
        ({REUSE_ENV: "1"}, "<tree>: G-SPDX-1 reuse lint"),
    ],
)
def test_every_audit_class_fails_on_its_seed_and_prints_no_value(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    setup: Path,
    extra: dict[str, str],
    finding: str,
) -> None:
    for env in (SEED_ENV, REUSE_ENV):
        if env in extra:
            monkeypatch.setenv(env, extra.pop(env))
    code, doc = _run(tmp_path, monkeypatch, capsys, setup, extra, "--dry-run")
    assert code == 1 and doc["commit"] is None, doc
    audit = doc["audit"]
    assert isinstance(audit, dict)
    found = [str(f) for f in audit["findings"]]
    if finding:
        assert any(f.startswith(finding) for f in found), found
    else:
        assert audit["notes"] and found == [], audit  # a skipped keyed search alone is no clean audit
    shown = json.dumps(doc)
    for value in ("Zqa Qowner", "zqa.qowner@", "zqowner", "ZQ123456", KEY.hex(), "Zq0aZq1b", "zq_copy_hd/a"):
        assert value not in shown.replace("zq_copy_hd/a.py", ""), value


def test_the_handle_is_the_owners_choice_in_authors_and_a_personal_identity_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], setup: Path
) -> None:
    code, doc = _run(tmp_path, monkeypatch, capsys, setup, None, "--author", "Zqa Qowner <zqa.qowner@zq-example.org>")
    assert code == 1 and "the author holds the owner's name" in json.dumps(doc)


def test_without_the_names_key_there_is_no_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], setup: Path
) -> None:
    monkeypatch.setenv(gate.KEY_ENV, str(tmp_path / "none"))
    code, _ = _export(tmp_path, monkeypatch, setup, None, "--dry-run")
    assert code == 3 and not (tmp_path / "export").exists()  # nothing written


def test_a_glob_of_the_release_list() -> None:
    assert pub.glob_rx("**/names.key").match("a/b/names.key") and pub.glob_rx("**/names.key").match("names.key")
    keep = pub.Exclude("**/names.key", "r", ("tools/lint_fixtures/**",))
    assert keep.matches("x/names.key") and not keep.matches("tools/lint_fixtures/G/bad.tree/names.key")
    assert not pub.glob_rx("*.md").match("docs/a.md")


def test_an_update_is_one_audited_commit_on_top_of_the_published_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], setup: Path
) -> None:
    code, doc = _run(tmp_path, monkeypatch, capsys, setup, None, "--author", IDENT)
    assert code == 0
    out, first = tmp_path / "export", str(doc["commit"])
    (pub.ROOT / "src" / "a.py").write_text(MIT + "x = 2\n", encoding="utf-8")
    (pub.ROOT / "src" / "gone.py").write_text(MIT, encoding="utf-8")
    args = ["export", "--out", str(out), "--terms", str(setup), "--author", IDENT, "--json", "--update"]
    assert pub.main(args) == 2  # an update says what it changes
    capsys.readouterr()
    assert pub.main([*args, "--message", "x is 2"]) == 0
    second = json.loads(capsys.readouterr().out)["commit"]
    assert _git(out, "rev-list", "--parents", "-n", "1", "HEAD").split() == [second, first]
    assert "src/gone.py" in _git(out, "ls-files") and _git(out, "log", "-1", "--format=%s").strip() == "x is 2"
    (pub.ROOT / "src" / "gone.py").unlink()
    (pub.ROOT / "src" / "k.py").write_text(MIT + "# by Zqa Qowner\n", encoding="utf-8")  # a finding: no commit
    assert pub.main([*args, "--message", "seed"]) == 1
    assert _git(out, "rev-parse", "HEAD").strip() == second
    fresh = tmp_path / "fresh"
    assert pub.main(["export", "--out", str(fresh), "--update", "--message", "m", "--terms", str(setup)]) == 2
