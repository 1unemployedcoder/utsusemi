# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""utsusemi.common.fetch (lane PUBLISH, ruling LR-348) on synthetic downloads, no network: a pinned build is kept only
at its SHA-256, its files with their record and licence notice in the user's data folder, reused while every file is
as fetched and fetched anew once one changed; a download of another SHA-256 or without a pinned member is refused and
nothing is kept; the pins come from the versions file per platform."""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from typing import IO

import pytest

from utsusemi.common import MissingInputError, fetch


def _zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


def _versions(path: Path, url: str, sha: str, files: dict[str, str], formula: str = "zqenc") -> Path:
    lines = [f"[player_encoders.zq-x64.{formula}]", f'url = "{url}"', f'sha256 = "{sha}"', 'version = "1.2"']
    lines += ['licence = "LGPL-2.1-or-later"', 'source = "https://example.invalid/zqenc"']
    lines.append("files = { " + ", ".join(f'"{k}" = "{v}"' for k, v in files.items()) + " }")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class Downloads:
    """A stand-in for the network: URL -> bytes, counting the downloads."""

    def __init__(self, blobs: dict[str, bytes]) -> None:
        self.blobs = blobs
        self.count = 0

    def __call__(self, url: str) -> IO[bytes]:
        self.count += 1
        return io.BytesIO(self.blobs[url])


def test_a_pinned_build_is_kept_with_its_record_and_notice_and_reused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    blob = _zip({"pkg/bin/zqenc.exe": b"MZ zq", "pkg/LICENSE.txt": b"licence text", "pkg/other": b"x"})
    url = "https://example.invalid/zqenc.zip"
    v = _versions(
        tmp_path / "v.toml",
        url,
        hashlib.sha256(blob).hexdigest(),
        {"pkg/bin/zqenc.exe": "zqenc.exe", "pkg/LICENSE.txt": "LICENSE.txt"},
    )
    net = Downloads({url: blob})
    exe = fetch.executable("zqenc", "zqenc.exe", v, tmp_path / "cache", "zq-x64", net)
    assert exe.read_bytes() == b"MZ zq" and net.count == 1
    folder = exe.parent
    assert sorted(p.name for p in folder.iterdir()) == ["LICENSE.txt", "NOTICE.txt", "record.json", "zqenc.exe"]
    assert "LGPL-2.1-or-later" in (folder / "NOTICE.txt").read_text(encoding="utf-8")
    assert "fetched zqenc 1.2: LGPL-2.1-or-later" in capsys.readouterr().err
    record = json.loads((folder / "record.json").read_text(encoding="utf-8"))
    assert record["files"]["zqenc.exe"] == hashlib.sha256(b"MZ zq").hexdigest()
    assert fetch.executable("zqenc", "zqenc.exe", v, tmp_path / "cache", "zq-x64", net) == exe and net.count == 1
    exe.write_bytes(b"MZ changed")  # a file changed after the fetch: fetched anew
    assert fetch.executable("zqenc", "zqenc.exe", v, tmp_path / "cache", "zq-x64", net).read_bytes() == b"MZ zq"
    assert net.count == 2


def test_another_download_or_a_missing_member_is_refused_and_nothing_kept(tmp_path: Path) -> None:
    blob = _zip({"pkg/zqenc.exe": b"MZ"})
    url = "https://example.invalid/zqenc.zip"
    v = _versions(tmp_path / "v.toml", url, "0" * 64, {"pkg/zqenc.exe": "zqenc.exe"})
    with pytest.raises(fetch.FetchError, match="not the pinned build"):
        fetch.executable("zqenc", "zqenc.exe", v, tmp_path / "cache", "zq-x64", Downloads({url: blob}))
    assert not (tmp_path / "cache" / "zq-x64" / "zqenc-1.2").exists()
    v = _versions(tmp_path / "v.toml", url, hashlib.sha256(blob).hexdigest(), {"pkg/none.exe": "zqenc.exe"})
    with pytest.raises(fetch.FetchError, match=re.escape("has no pkg/none.exe")):
        fetch.executable("zqenc", "zqenc.exe", v, tmp_path / "cache", "zq-x64", Downloads({url: blob}))
    assert not (tmp_path / "cache" / "zq-x64" / "zqenc-1.2").exists()


def test_a_single_file_download_and_the_pins_per_platform(tmp_path: Path) -> None:
    url = "https://example.invalid/zqenc-r1.exe"
    v = _versions(tmp_path / "v.toml", url, hashlib.sha256(b"MZ one").hexdigest(), {"": "zqenc.exe"})
    exe = fetch.executable("zqenc", "zqenc.exe", v, tmp_path / "cache", "zq-x64", Downloads({url: b"MZ one"}))
    assert exe.read_bytes() == b"MZ one"
    with pytest.raises(MissingInputError, match="no pinned upstream build for zq-arm64"):
        fetch.executable("zqenc", "zqenc.exe", v, tmp_path / "cache", "zq-arm64", Downloads({}))
    with pytest.raises(MissingInputError, match=re.escape("keeps no other.exe")):
        fetch.executable("zqenc", "other.exe", v, tmp_path / "cache", "zq-x64", Downloads({}))


def test_the_repositorys_windows_pins_name_every_encoder_the_converter_runs() -> None:
    """The real pins (tools/versions.toml): ffmpeg's build gives ffmpeg and ffprobe, and lame and x264 theirs."""
    from utsusemi.common.runner import VERSIONS

    got = fetch.pins(VERSIONS, "windows-x64")
    assert sorted(got) == ["ffmpeg", "lame", "x264"]
    kept = {n for p in got.values() for n in p.files.values()}
    assert {"ffmpeg.exe", "ffprobe.exe", "lame.exe", "x264.exe"} <= kept
    assert all(len(p.sha256) == 64 and p.url.startswith("https://") for p in got.values())
