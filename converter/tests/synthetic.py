# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""A synthetic game copy and a fake OpenBGI, for the command-line tests and the reproducibility test:
archives of scenario files with message lines, choices and a voice, CompressedBG pictures and a BW
sound, built from values chosen here (nothing comes from a game). The fake OpenBGI prints the dispatch
table of `scn --scan` and nothing else; its build stamp names the pinned commit and its own SHA-256, so
the converter's runner accepts it as it would the real build (utsusemi.common.run)."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

from encoders import cbg1_encode, sine_vorbis_ogg
from utsusemi.bgi import profile, scenario, sound
from utsusemi.bgi.arc import Archive, Entry, build_archive
from utsusemi.common import runner

PUSH, LOCAL, STR, STORE, LINE = 0x00, 0x02, 0x03, 0x09, 0x7F
# token: (module, name, args, result) - the dispatch table the fake prints (our own labels)
# the archives the game profile names by the hashes of the game's names (archives.py; ruling LR-77): the synthetic
# copies' names for them, which conftest.py (and a test's own subprocess) puts in the profile's place
ARCHIVES = {"SYSTEM_PROGRAMS": "programs.arc", "SYSTEM": "programs2.arc", "SYSTEM_PICTURES": "pictures.arc"}
# the system programs the code names by the hashes of the game's names (bgi.sides, bgi.tickgrid, bgi.evidence): the
# synthetic traces' names for them, which conftest.py puts in the profile's place
PROGRAMS = {
    "controller": "ctl._bp",
    "fade": "fadeprog._bp",
    "path": "pathprog._bp",
    "mask": "maskprog._bp",
    "movie": "movieprog._bp",
    "pass": "passer._bp",
    "motion_manager": "motionmgr._bp",
    "driver": "driver._bp",
}
# the archives' names for a subprocess: Python code that sets them
PROFILE_NAMES = f"""
from utsusemi.bgi.profiles.subahibi import archives as _archives
from utsusemi.common import name_hash as _name_hash
for _k, _v in {ARCHIVES!r}.items():
    setattr(_archives, _k, _name_hash(_v))
"""

TABLE = {
    0x00: ("coremod", "push", 0, 1),
    0x02: ("coremod", "local", 0, 1),
    0x03: ("coremod", "str", 0, 1),
    0x09: ("coremod", "store", 2, 0),
    0x1B: ("coremod", "ret", 0, 0),
    0x20: ("coremod", "add", 2, 1),
    0x22: ("coremod", "mul", 2, 1),
    0x3F: ("coremod", "args", 0, 0),
    0x140: ("msgmod", "msg", 5, 0),
    0x14B: ("msgmod", "msg_14b", 2, 0),
    0x168: ("wndmod", "slct_168", 2, 1),
    0x1A5: ("selmod", "snd_1a5", 1, 0),
    0x280: ("scnmod1", "bg_draw", 2, 0),
}

Ref = tuple[str, int]


class Script:
    """A scenario file's token stream (arguments pushed right to left) with its strings."""

    def __init__(self) -> None:
        self.words: list[int | Ref] = []
        self.strings: list[str] = []
        self.line = 10

    def _s(self, text: str) -> Ref:
        self.strings.append(text)
        return ("S", len(self.strings) - 1)

    def call(self, tok: int, *args: int | str | Ref) -> None:
        self.words += [LINE, self._s("t.bss"), self.line]
        self.line += 3
        for v in reversed(args):
            if isinstance(v, tuple):
                self.words += [LOCAL, v[1]]
            elif isinstance(v, str):
                self.words += [STR, self._s(v)]
            else:
                self.words += [PUSH, v & 0xFFFFFFFF]
        self.words.append(tok)

    def option(self, i: int, picture: str, label: str) -> None:
        for field, value in ((0, picture), (4, 160), (8, 320 + 160 * i), (12, label)):
            self.words += [LINE, self._s("t.bss"), self.line, LOCAL, 0x20, PUSH, i, PUSH, 16, 0x22, 0x20, PUSH, field]
            self.words += [0x20, *([STR, self._s(value)] if isinstance(value, str) else [PUSH, value]), STORE, 2]
            self.line += 3

    def build(self) -> bytes:
        blob = bytearray()
        offs: list[int] = []
        for t in self.strings:
            offs.append(len(blob))
            blob += t.encode("cp932") + b"\0"
        refs = [*self.words, 0x1B]
        code_len = 4 * len(refs)
        words = [code_len + offs[w[1]] if isinstance(w, tuple) else w for w in refs]
        return scenario.build([], [("main", 0)], words, bytes(blob))


def scenario_file(lines: list[tuple[str, str | int]], choices: list[str], voice: str | None) -> bytes:
    s = Script()
    if voice:
        s.call(0x1A5, voice)
    for text, speaker in lines:
        s.call(0x140, text, speaker, 0, 1, 1)
    s.call(0x280, "bg_room", 0)
    for i, label in enumerate(choices):
        s.option(i, f"pick_{i}", label)
    if choices:
        s.call(0x168, len(choices), ("L", 0x20))
    return s.build()


def key() -> profile.ProfileKey:
    """A profile key derived from one synthetic scenario file (docs/design/profile.md section 3)."""
    return profile.derive_key([profile.ScenarioFile("sc_key", scenario_file([("a key line", 0)], [], None))])


def picture(seed: int) -> bytes:
    px = bytes((seed * 31 + i * 7) & 0xFF for i in range(4 * 4 * 3))
    return cbg1_encode(px, 4, 4, 24)


def write_copy(game: Path, lang: str) -> Path:
    """A copy: programs.arc, a scenario archive (two files, one only in JP), a picture archive (one picture
    differs between the copies) and a sound archive (one BW voice)."""
    game.mkdir(parents=True, exist_ok=True)
    jp = lang == "jp"
    lines_a: list[tuple[str, str | int]] = (
        [("first line a", "Speaker"), ("second line a", 0)] if jp else [("line one a", "Speaker"), ("two a", 0)]
    )
    files = [("sc_a", scenario_file(lines_a, ["label one", "label two"], "vq_000001"))]
    if jp:
        files.append(("sc_b", scenario_file([("only line b", 0)], [], None)))
    program = struct.pack("<IIII", 0x10, 4, 0, 0) + bytes(4)  # a system program: header and empty code
    (game / "programs.arc").write_bytes(build_archive([("main._bp", program)]))
    (game / "data01001.arc").write_bytes(build_archive(files))
    (game / "data02000.arc").write_bytes(
        build_archive([("bg_room", picture(1)), ("pick_0", picture(2)), ("pick_1", picture(3 if jp else 4))])
    )
    ogg, frames = sine_vorbis_ogg()  # decodable: the channel measurement decodes every sound (its decoded length)
    voice = sound.build_bw(ogg, frames=frames, rate=44100, channels=2)
    (game / "data03000.arc").write_bytes(build_archive([("vq_000001", voice)]))
    return game


def inventories(jp: Path, en: Path, out: Path) -> list[str]:
    """The inventories of both copies made into `out`, as the options `utsusemi align` reads their decode
    digests from (`--jp-inventory`, `--en-inventory`; utsusemi.bgi.decode_digest)."""
    from utsusemi.bgi.align import copy_key
    from utsusemi.bgi.inventory import run_inventory

    key = copy_key(jp)
    argv = []
    for label, game in (("jp", jp), ("en", en)):
        run_inventory(game, out / label, key, deep_audio=False, full_movie=False, workers=2)
        argv += [f"--{label}-inventory", str(out / label / "inventory.json")]
    return argv


def entries(game: Path) -> list[Entry]:
    """Every entry of every archive of a copy."""
    out: list[Entry] = []
    for p in sorted(game.glob("*.arc")):
        with Archive(p) as a:
            out += a.entries
    return out


def scan_text() -> str:
    items = enumerate(sorted(TABLE.items()))
    rows = [f"0x{tok:03x} {m} {n} {a} {r} 0x{0x800 + i:04x}" for i, (tok, (m, n, a, r)) in items]
    return "; synthetic dispatch table\n" + "\n".join(rows) + "\n"


def fake_openbgi(root: Path) -> Path:
    """root/openbgi/bin/openbgi: prints the synthetic dispatch table for `scn --scan`, fails otherwise;
    root/openbgi/STAMP names the pinned commit and the script's SHA-256 (as tools/build-openbgi.sh does)."""
    exe = root / "openbgi" / "bin" / "openbgi"
    exe.parent.mkdir(parents=True, exist_ok=True)
    table = scan_text()
    exe.write_text(
        '#!/bin/sh\nif [ "$1" = scn ] && [ "$2" = --scan ]; then\ncat <<"EOF"\n'
        + table
        + 'EOF\nexit 0\nfi\necho "fake openbgi: only scn --scan" >&2\nexit 1\n',
        encoding="ascii",
    )
    exe.chmod(0o755)
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    pin = runner.pins()["openbgi"]
    (root / "openbgi" / "STAMP").write_text(f"commit={pin}\nsha256.openbgi={digest}\n", encoding="ascii")
    return exe
