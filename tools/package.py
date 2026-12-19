# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The fast package (brief 425, lane LOOP; ruling LR-185), the logic behind tools/package.sh: a package for the PSP in
one conversion through the converter's incremental cache, the opening's timeline, host run and PPSSPP smoke, and the
card tree a deploy over PSPLink takes; the full data-check (T-REPRO's three conversions, the names, the citations)
stays the acceptance check of a batch.

    package.py inputs --data DIR (--check | --write [--commit SHA]) [--json]
    package.py run --inputs DIR --out OUT --game JP --en-game EN [--cache DIR] [--measured FILE] [--json]
    package.py run --inputs DIR --out OUT --game EN [--cache DIR] [--measured FILE] [--json]   (the Steam mode)
    package.py measured FILE [--json]
    package.py oracle --data DIR [--from DIR] [--preflight] [--json]

The conversion's inputs are data-check's first outputs (the copies' inventories and the JP census, the alignment, the
sounds' channels; the reference's traces are measured once and only copied): the fast package takes them from a
data-check's DATA_OUT (`--inputs`) when they are what the current tree would write. `inputs --write` (data-check runs
it once its input steps pass; `--commit` for a DATA_OUT a data-check of that commit wrote before the stamp existed)
records per input step the digest of what makes its output (INPUTS: the code its command reaches beyond the command
line, by the converter's own reach digest, `utsusemi.common.codedigest`, as the incremental cache keys an encoder, and
the command line's files; the tool pins, the lock, the OpenBGI build and patches, the game profile; the interpreter);
`inputs --check` and `run` compare the stamp with the tree and name every step whose digest moved: those inputs are
stale and the fast package refuses them (exit 3; run `tools/data-check.sh` with INPUTS_ONLY=1, which writes them and
the stamp anew).

`run` (each stage timed; OUT/package.json rewritten as each ends): the inputs checked and cloned into OUT/data
(copy-on-write: they are never written); `utsusemi convert` into OUT/pkg through the cache (`--cache`, default the
inputs' T-REPRO cache, DATA_OUT/repro/cache-a: a file there stays valid while the code its encoding reaches is
unchanged), with the PSP runs' GE times by site that data-check's conversions take (`--measured`, else data-check's
MEASURED or its default where that file exists: tools/sitetimes.py's, ruling LR-198), keeping its middle (`--middle`:
the lowered game, layouts, resolver and plan) for `slice.py expect`'s steps, which follow at once from the package and
its own middle (one middle per package, never run twice), beside the EBOOTs' builds (the slice's test EBOOT, the
frame-counter build); a package made of what the last one was
(OUT/made-of.json: the converter's files with the specs and pins, the inputs' bytes, the measured times' bytes, the
timeline's tool code) is not converted again: an iteration of the runtime alone rebuilds the EBOOTs and checks them.
Then the card tree OUT/tree (PSP/GAME/utsusemi: the frame-counter build's EBOOT, with the game's name and title
pictures as make-psp gives the product's, and the packs, links) for `tools/psp.sh
deploy --port N --build OUT/tree`, which may start now; then `slice.py hostrun` beside `slice.py smoke`, the smoke in
RUN/smoke (RUN = OUT/slice) with the timeline's steps, so it never reads a host run half written, and once both ended
the smoke's trace against the host run's op for op (`slicekit.hostrun.same_run`, INV-SCR-4: what `smoke` checks when
it finds the host run). ok when every stage is and the conversion found nothing (its findings listed: the ruled lowering
STOPs fail it as they fail data-check's conversions). Nothing printed names game
data. `measured FILE` says whether a conversion takes FILE as its measured times (data-check.sh asks it before it
starts): a file of another format than the converter reads (`utsusemi.cli.cost.MEASURED_FORMAT`; an earlier one put
its frames to sites by another attribution and carries no misses, lane COSTLOOP) is refused, naming the current one,
here and in `run`. `oracle` is data-check's command-table step (rulings LR-310, LR-326): the JP census folder's
coverage.json and evidence.json are made only from the reference traces (`utsusemi coverage`, `utsusemi evidence`),
which data-check does not run, so a fresh DATA_OUT has none. Without `--from` (data-check's ORACLE_FROM) the folder's
own tables are checked (`utsusemi commands --check`) and a folder without them is refused with the instruction to name
an earlier DATA_OUT; with it, that DATA_OUT's two tables are taken only when its census is this census (`census_digest`:
census.json but the copy's folder, which holds the SHA-256 of the system programs and of every scenario file, the
dispatch table, the OpenBGI build and every command's counts) and they carry that census's commands row for row
(`CARRIED`); they are copied (each named with its SHA-256 in the document; a DATA_OUT that already holds other tables is
refused, never overwritten), the command table rendered from them and this tree's judgements (`utsusemi commands`) and
checked. The reference traces themselves (DATA_OUT/jp/trace*, measured once by the reference player) go the same way
(`reftraces`, ruling LR-380): a DATA_OUT without trace folders takes ORACLE_FROM's, cloned, each named with its digest;
with `--traces` (the full data-check, whose timeline reads them) a run left without an auto or a skip trace is refused,
and DATA_OUT's own traces are never mixed with ORACLE_FROM's. `--preflight` (data-check asks it before any work) checks
only what needs no census of this run. Exit 0 ok, 1 a stage failed, 2 usage, 3 a missing, stale or refused input."""

from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parent))
from utsusemi.cli import xmbart
from utsusemi.common import codedigest, lifetime

from reftraces import TRACE_GLOB, TRACES, RefusedError, reference_traces
from reftraces import clone as _clone
from slicekit import hostrun as hr

ROOT = Path(__file__).resolve().parents[1]
STAMP = "inputs.json"
FORMAT = "utsusemi-inputs/1"
# per input step the converter command that writes its output: its module (under PACKAGE) and its function
INPUTS: dict[str, tuple[str, str]] = {
    "inventory": ("cli/front.py", "cmd_inventory"),
    "census": ("cli/front.py", "cmd_census"),
    "align": ("cli/data.py", "cmd_align"),
    "channels": ("cli/data.py", "cmd_channels"),
}
CLI_FILES = ("cli/__init__.py", "cli/report.py")  # the command line's frame (its parser, its documents), by its bytes
# what every input step's output also depends on: files and folders of the repository
SHARED = (
    "converter/uv.lock",
    "converter/setup.py",
    "tools/versions.toml",
    "tools/build-openbgi.sh",
    "tools/patches/openbgi",
    "converter/src/utsusemi/bgi/profiles",
)
# files under SHARED no input step's output depends on: the owner's places of the menus' buttons (ruling LR-356), which
# only `convert` reads (`ir.menupos`; its schema holds no string but its own enumerations, so align's search of the
# profile's strings finds nothing new in it); saving them on the menu-review page leaves the inputs' stamp as it was
UNSHARED = ("converter/src/utsusemi/bgi/profiles/subahibi/menu_offsets.json",)
PACKAGE = "converter/src/utsusemi"
# the inputs' folders under a DATA_OUT (the conversion's arguments; the traces copied, never stale: measured once)
FOLDERS = ("jp/census", "jp/inventory", "en/inventory", "align", "channels")
# the Steam mode's (the EN copy alone, `utsusemi.bgi.copyset`; ruling LR-336): data-check.sh with GAME_EN alone writes
# them, no alignment and no reference traces
STEAM_FOLDERS = ("en/census", "en/inventory", "channels")
TITLE = "utsusemi"  # the card folder the fast package's tree fills (the frame-counter build's)
# the PSP runs' GE times by site data-check.sh's conversions take by default (its MEASURED; outside the repository)
MEASURED = Path.home() / "Projects" / "life" / "psp3000-data" / "measured.json"


class PackageError(Exception):
    pass


class StaleError(PackageError):
    pass


def _files(root: Path, rel: str) -> list[Path]:
    p = root / rel
    if p.is_file():
        return [p]
    return sorted(f for f in p.rglob("*") if f.is_file() and "__pycache__" not in f.parts)


def _is_module(pkg: Path, module: str) -> bool:
    base = pkg.joinpath(*module.split(".")[1:])
    return (base / "__init__.py").is_file() or base.with_suffix(".py").is_file()


class _Uses:
    """What a command module's functions use of the converter beyond the command line (`roots`)."""

    def __init__(self, pkg: Path, tree: ast.Module) -> None:
        self.pkg = pkg
        self.funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
        self.modules: dict[str, str] = {}  # a local name: the module it binds
        self.out: set[codedigest.Root] = set()
        for n in tree.body:
            if isinstance(n, ast.ImportFrom):
                self.bind(n)

    def bind(self, node: ast.ImportFrom) -> None:
        if node.level != 2:  # `from .x`: the command line's own, by its bytes
            return
        base = codedigest.PACKAGE + (f".{node.module}" if node.module else "")
        for a in node.names:
            if _is_module(self.pkg, f"{base}.{a.name}"):
                self.modules[a.asname or a.name] = f"{base}.{a.name}"
            else:
                self.out.add((base, a.name))

    def module_of(self, node: ast.expr) -> str | None:
        if isinstance(node, ast.Name):
            return self.modules.get(node.id)
        if isinstance(node, ast.Attribute):
            m = self.module_of(node.value)
            return f"{m}.{node.attr}" if m is not None and _is_module(self.pkg, f"{m}.{node.attr}") else None
        return None

    def function(self, name: str) -> list[str]:
        """`name`'s imports bound and its uses added; the module's functions it calls."""
        nodes = list(ast.walk(self.funcs[name]))
        for imp in (n for n in nodes if isinstance(n, ast.ImportFrom)):
            self.bind(imp)
        calls = []
        for node in nodes:
            if isinstance(node, ast.Name) and node.id in self.funcs:
                calls.append(node.id)
            elif isinstance(node, ast.Attribute):
                m = self.module_of(node.value)
                if m is not None and not _is_module(self.pkg, f"{m}.{node.attr}"):
                    self.out.add((m, node.attr))
        return calls


def roots(pkg: Path, rel: str, func: str) -> list[codedigest.Root]:
    """The converter's definitions outside its command line that the command `func` of the module `rel` uses, from its
    body and the module-level functions of that module it calls: each name a `from ..<module> import <name>` binds and
    each `<module>.<name>` of a module so imported. The command line's own code counts by its files' bytes instead
    (`digests`): its package's start registers every command, so the reach digest from a command reaches them all."""
    uses = _Uses(pkg, ast.parse((pkg / rel).read_text(encoding="utf-8")))
    todo, seen = [func], set()
    while todo:
        f = todo.pop()
        if f not in seen:
            seen.add(f)
            todo += uses.function(f)
    return sorted(uses.out)


def _bytes(root: Path, rels: list[str], skip: tuple[str, ...] = ()) -> str:
    lines = sorted(
        f"{f.relative_to(root).as_posix()}\0{hashlib.sha256(f.read_bytes()).hexdigest()}"
        for rel in rels
        for f in _files(root, rel)
        if f.relative_to(root).as_posix() not in skip
    )
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def digests(root: Path) -> dict[str, str]:
    """Per input step the digest of what makes its output in the tree at `root` (the module text): the code its
    command reaches beyond the command line (`roots`, the converter's reach digest), the command line's files, the
    shared files and the interpreter."""
    pkg, setup = root / PACKAGE, root / "converter" / "setup.py"
    shared = f"{_bytes(root, list(SHARED), UNSHARED)}\n{sys.version}"
    out = {}
    for step, (rel, func) in INPUTS.items():
        code = codedigest.digest(roots(pkg, rel, func), root=pkg, setup=setup)
        cli = _bytes(root, [f"{PACKAGE}/{f}" for f in (rel, *CLI_FILES)])
        out[step] = hashlib.sha256(f"{code}\n{cli}\n{shared}".encode()).hexdigest()
    return out


def _at_commit(commit: str) -> dict[str, str]:
    """`digests` of the tree of `commit` (git archive into a temporary folder)."""
    with tempfile.TemporaryDirectory() as tmp:
        paths = sorted({PACKAGE, *SHARED})
        p = subprocess.run(["git", "-C", str(ROOT), "archive", commit, *paths], capture_output=True, check=False)
        if p.returncode != 0:
            raise PackageError(f"git archive {commit}: {p.stderr.decode(errors='replace').strip()}")
        with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tar:
            tar.extractall(tmp, filter="data")
        return digests(Path(tmp))


def write_stamp(data: Path, commit: str | None = None) -> dict[str, Any]:
    doc = {"format": FORMAT, "commit": commit, "steps": _at_commit(commit) if commit else digests(ROOT)}
    (data / STAMP).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return doc


def stale(data: Path) -> list[str]:
    """The input steps whose stamp in `data` is not what the current tree would write (all of them without a stamp)."""
    path = data / STAMP
    if not path.is_file():
        raise StaleError(f"{data} has no {STAMP}: its inputs' makers are unknown (`package.py inputs --write`)")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("format") != FORMAT:
        raise StaleError(f"{path}: not {FORMAT}")
    now = digests(ROOT)
    return [step for step in INPUTS if doc["steps"].get(step) != now[step]]


# ---- run ------------------------------------------------------------------------------------------------------------


@dataclass
class Stage:
    name: str
    ok: bool
    seconds: float  # its own duration (stages overlap: the document's `seconds` is the whole run's)
    log: str


class Job:
    """A command started in the background with its output in `log`; its duration ends when the command does (a
    thread waits for it), not when the run gets to wait for it. A run that stops early stops those still running
    (`stop_all`)."""

    started: ClassVar[list[subprocess.Popen[bytes]]] = []

    def __init__(self, name: str, cmd: list[str], log: Path, stdout: Path | None = None) -> None:
        self.name, self.log, self.start = name, log, time.monotonic()
        self.err = log.open("w", encoding="utf-8")
        self.out = stdout.open("w", encoding="utf-8") if stdout else self.err
        self.proc = subprocess.Popen(cmd, cwd=ROOT, stdout=self.out, stderr=self.err)
        Job.started.append(self.proc)
        self.end = 0.0
        self.reaper = threading.Thread(target=self._reap, daemon=True)
        self.reaper.start()

    def _reap(self) -> None:
        self.proc.wait()
        self.end = time.monotonic()

    @staticmethod
    def stop_all() -> None:
        """SIGTERM to every job still running (uv hands it to its command, whose pools then stop: utsusemi.common
        .lifetime)."""
        for p in Job.started:
            if p.poll() is None:
                p.terminate()

    def wait(self) -> Stage:
        self.reaper.join()
        for f in {self.err, self.out}:
            f.close()
        return Stage(self.name, self.proc.returncode == 0, round(self.end - self.start, 1), str(self.log))


def _py(*args: str) -> list[str]:
    return ["uv", "run", "--locked", "--project", str(ROOT / "converter"), "python", "-I", "-B", *args]


def _ops(path: Path) -> list[tuple[int, int, str, int, int]]:
    return hr.parse(path.read_text(encoding="utf-8").splitlines()).ops if path.is_file() else []


@dataclass(frozen=True)
class Copies:
    """The owner's copies and the fast package's folders."""

    game: Path
    en_game: Path | None  # None: the Steam mode, `game` the EN copy alone
    inputs: Path  # a data-check's DATA_OUT
    out: Path
    cache: Path | None = None
    measured: Path | None = None  # the PSP runs' GE times by site (`utsusemi convert --measured`)


def measured_file(given: str | None) -> Path | None:
    """The measured times the conversion takes: `given` (a missing input when it is no file), else data-check.sh's
    MEASURED (the environment's, else its default) where that file exists; None without one. A file of another format
    than the converter reads is refused, naming the current one (`measured_format`)."""
    if given:
        if not Path(given).is_file():
            raise StaleError(f"{given} is no file")
        return measured_format(Path(given))
    path = Path(os.environ.get("MEASURED") or MEASURED)
    return measured_format(path) if path.is_file() else None


def measured_format(path: Path) -> Path:
    """`path` when it is a measured-times file the converter reads (its format), else refused (StaleError)."""
    from utsusemi.cli import cost

    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StaleError(f"{path}: not JSON ({exc})") from exc
    got = doc.get("format") if isinstance(doc, dict) else None
    if got != cost.MEASURED_FORMAT:
        raise StaleError(cost.measured_refused(path, got))
    return path


def convert_args(c: Copies, data: Path, pkg: Path, middle: Path) -> list[str]:
    """The conversion's command line after `utsusemi convert`: the inputs of `data`, the package into `pkg`."""
    from utsusemi.bgi import tracecheck

    if c.en_game is None:  # the Steam mode: the EN copy's inputs alone
        args = ["--game", str(c.game), "--census-dir", str(data / "en" / "census")]
        args += ["--inventory", str(data / "en" / "inventory" / "entries.csv")]
    else:
        args = ["--game", str(c.game), "--en-game", str(c.en_game), "--census-dir", str(data / "jp" / "census")]
        args += ["--inventory", str(data / "jp" / "inventory" / "entries.csv"), "--align", str(data / "align")]
        args += ["--en-inventory", str(data / "en" / "inventory" / "entries.csv")]
        # the reference's skip traces check the profile's skip pacing where the inputs hold them (ruling LR-378: a
        # DATA_OUT made with ORACLE_FROM holds none, and convert refuses a --traces folder without one)
        args += ["--traces", str(data / "jp")] if tracecheck.trace_files(data / "jp", "skip") else []
    args += ["--channels", str(data / "channels" / "channels.json"), "--out", str(pkg)]
    args += ["--cache", str(c.cache or c.inputs / "repro" / "cache-a"), "--middle", str(middle), "--json"]
    return args + (["--measured", str(c.measured)] if c.measured is not None else [])


def _convert(c: Copies, data: Path, pkg: Path, logs: Path, middle: Path) -> Job:
    args = convert_args(c, data, pkg, middle)
    cmd = ["uv", "run", "--locked", "--project", str(ROOT / "converter"), "utsusemi", "convert", *args]
    return Job("convert", cmd, logs / "convert.log", logs / "convert.json")


def _steps(c: Copies, data: Path, pkg: Path, run_dir: Path) -> Stage:
    """`slice.py expect`'s steps from the package and the middle its conversion kept (RUN/middle.pkl, removed once
    read: no copy of it stays)."""
    from slicekit import expect as ex
    from slicekit import package as spk

    t0 = time.monotonic()
    cx = ex.Copies(c.game, c.en_game or c.game, data, ROOT / ".tools" / "fonts")
    ex.write_expect(run_dir, cx, spk.directory(pkg), ex.kept(run_dir / MIDDLE))
    (run_dir / MIDDLE).unlink()
    return Stage("expect-steps", True, round(time.monotonic() - t0, 1), str(run_dir / "expect.json"))


def _content(data: Path) -> str:
    """The SHA-256 of the cloned inputs' files (their paths and bytes): what the conversion reads besides the copies."""
    files = sorted(f for f in data.rglob("*") if f.is_file() and f.name != STAMP)
    h = hashlib.sha256()
    for f in files:
        h.update(f"{f.relative_to(data).as_posix()}\0".encode())
        with f.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


def made_of(data: Path, measured: Path | None = None) -> dict[str, str]:
    """What the package and the timeline's steps are a function of (T-REPRO): the converter's files (`manifest`'s
    digest, the specs and the pins with them), the inputs' bytes, the copies' archives as the inventories hash them
    (in the inputs), the measured times' bytes (none: empty) and the timeline's tool code (tools/slicekit)."""
    from utsusemi.psp import manifest

    kit = _bytes(ROOT, ["tools/slicekit", "tools/slice.py"])
    times = hashlib.sha256(measured.read_bytes()).hexdigest() if measured is not None else ""
    return {"converter": manifest.converter_digest(), "inputs": _content(data), "measured": times, "slicekit": kit}


def run(c: Copies) -> dict[str, Any]:
    """The fast package (the module text); its document, also written to OUT/package.json after every stage."""

    late = stale(c.inputs)
    if late:
        raise StaleError(f"stale inputs in {c.inputs}: {', '.join(late)} (tools/data-check.sh with INPUTS_ONLY=1)")
    out = c.out
    logs, data, pkg, run_dir, eboots = out / "logs", out / "data", out / "pkg", out / "slice", out / "eboots"
    shutil.rmtree(data, ignore_errors=True)
    shutil.rmtree(out / "tree", ignore_errors=True)
    logs.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    r = Report(out, start)
    for rel in FOLDERS if c.en_game is not None else STEAM_FOLDERS:
        _clone(c.inputs / rel, data / rel)
    for t in sorted((c.inputs / TRACES).glob(TRACE_GLOB)) if c.en_game is not None else ():
        _clone(t, data / TRACES / t.name)
    shutil.copyfile(c.inputs / STAMP, data / STAMP)
    stamp = made_of(data, c.measured)
    r.add(Stage("inputs", True, round(time.monotonic() - start, 1), f"measured: {c.measured or 'none'}"))
    builds = [
        Job(f"eboot-{m}", ["gmake", "-C", f"engine/tests/psp/{m}", f"OUT={eboots / m}"], logs / f"eboot-{m}.log")
        for m in ("slice", "perf")
    ]
    made = out / MADE
    was = json.loads(made.read_text(encoding="utf-8")) if made.is_file() else {}
    if was.get("of") == stamp and (run_dir / "steps.jsonl").is_file() and (pkg / "manifest.json").is_file():
        r.findings = list(was["findings"])  # the same conversion's: T-REPRO
        r.add(Stage("convert", True, 0.0, "reused: the package of the same converter, inputs and copies"))
    else:
        made.unlink(missing_ok=True)
        (pkg / "manifest.json").unlink(missing_ok=True)  # written last by a conversion: none left from an earlier one
        shutil.rmtree(run_dir, ignore_errors=True)
        run_dir.mkdir()
        r.add(_convert(c, data, pkg, logs, run_dir / MIDDLE).wait())
        r.findings = _findings(logs / "convert.json")
        if not (pkg / "manifest.json").is_file():  # a conversion with findings still writes and re-reads its package
            r.add(Stage("package", False, 0.0, str(pkg)), *(b.wait() for b in builds))
            return r.doc()
        r.add(_steps(c, data, pkg, run_dir))
        made.write_text(json.dumps({"of": stamp, "findings": r.findings}, indent=1, sort_keys=True), encoding="utf-8")
    r.add(*(b.wait() for b in builds))
    if not all(st.ok for st in r.stages if st.name != "convert"):  # its findings fail the package, not its checks
        return r.doc()
    tree = out / "tree" / "PSP" / "GAME" / TITLE  # the deploy may start now, beside the host run and the smoke
    tree.mkdir(parents=True)
    perf, facts = eboots / "perf" / "EBOOT.PBP", xmbart.EN if c.en_game is None else xmbart.JP
    (tree / "EBOOT.PBP").write_bytes(xmbart.program(perf, c.game, facts))  # the game's name and pictures: make-psp's
    for f in sorted(pkg.glob("*.usp")):
        (tree / f.name).symlink_to(f)
    r.add(Stage("tree", True, 0.0, str(out / "tree")))
    smoke_dir = run_dir / "smoke"
    shutil.rmtree(smoke_dir, ignore_errors=True)
    smoke_dir.mkdir()
    shutil.copyfile(run_dir / "steps.jsonl", smoke_dir / "steps.jsonl")  # no host run here: never one half written
    slice_py = str(ROOT / "tools" / "slice.py")
    host = Job("hostrun", _py(slice_py, "hostrun", "--package", str(pkg), "--out", str(run_dir)), logs / "hostrun.log")
    smoke_cmd = _py(slice_py, "smoke", "--eboot", str(eboots / "slice" / "EBOOT.PBP"), "--package", str(pkg))
    smoke = Job("smoke", [*smoke_cmd, "--out", str(smoke_dir)], logs / "smoke.log")  # bounded by the steps' frames
    r.add(host.wait())
    r.add(smoke.wait())
    trace = smoke_dir / "ppsspp" / "home" / ".ppsspp" / "PSP" / "GAME" / "utsusemi_slice" / "trace.txt"
    same = hr.same_run(_ops(trace), _ops(run_dir / "hostrun.txt"))
    (run_dir / "smoke-vs-host.json").write_text(json.dumps(same, indent=1), encoding="utf-8")
    r.add(
        Stage("smoke-vs-host", bool(same["equal"]) and same["compared"] > 0, 0.0, str(run_dir / "smoke-vs-host.json"))
    )
    return r.doc(final=True)


# ---- the oracle tables ----------------------------------------------------------------------------------------------

CENSUS_DIR = "jp/census"  # under a DATA_OUT: the JP copy's census folder, where the command table is built
# the census folder's tables only the reference traces make (`utsusemi coverage`, `utsusemi evidence`)
ORACLE = ("coverage.json", "evidence.json")
# per table, the fields of its command rows that carry the census's command row (the table's field, the census's)
_COMMAND = (("token", "token"), ("name", "name"), ("module", "module"), ("calls_in_game", "count"))
CARRIED = {
    "coverage.json": (*_COMMAND, ("sites", "count")),
    "evidence.json": (
        *_COMMAND,
        ("files_in_game", "files"),
        ("table_args", "table_args"),
        ("result", "result"),
        ("params", "params"),
    ),
}
WHERE = "game"  # census.json's field naming the copy's folder as given: where the copy lay, not what it is
NO_TABLES = (
    "{d} has no {missing}: only the reference traces make them, and data-check does not run them; name an earlier "
    "DATA_OUT of the same game copy and census with ORACLE_FROM=<DIR> (its {census} tables are checked against this "
    "census, copied, and the command table is rendered from them)"
)


def census_digest(census: dict[str, Any]) -> str:
    """A census's identity: the SHA-256 of census.json but its WHERE (the system programs' and every scenario file's
    SHA-256, the dispatch table, the OpenBGI build, every command's counts: what the oracle tables were made from)."""
    facts = {k: v for k, v in census.items() if k != WHERE}
    text = json.dumps(facts, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _doc(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StaleError(f"{path}: not JSON ({exc})") from exc
    if not isinstance(doc, dict):
        raise StaleError(f"{path}: not a JSON object")
    return doc


def uncarried(census: dict[str, Any], name: str, table: dict[str, Any]) -> list[str]:
    """Where the table `name` does not carry `census`'s commands row for row (CARRIED): token and field, no value."""
    rows, cmds = table.get("commands"), census.get("commands")
    if not isinstance(rows, list) or not isinstance(cmds, list) or len(rows) != len(cmds):
        n = len(rows) if isinstance(rows, list) else "no"
        return [f"{n} command rows against the census's {len(cmds) if isinstance(cmds, list) else 'none'}"]
    return [
        f"{c.get('token')} {theirs}"
        for r, c in zip(rows, cmds, strict=True)
        for theirs, ours in CARRIED[name]
        if not isinstance(r, dict) or not isinstance(c, dict) or r.get(theirs) != c.get(ours)
    ]


def _lender(source: Path, data: Path) -> tuple[dict[str, Any], dict[str, bytes]]:
    """ORACLE_FROM's census and its two tables, refused when it names DATA_OUT, lacks one or a table does not carry
    its census's commands."""
    if source.resolve() == data.resolve():
        raise StaleError(f"ORACLE_FROM={source} names DATA_OUT itself: name the earlier DATA_OUT the tables come from")
    s = source / CENSUS_DIR
    lacking = [n for n in ("census.json", *ORACLE) if not (s / n).is_file()]
    if lacking:
        raise StaleError(f"ORACLE_FROM={source}: {s} has no {', '.join(lacking)}")
    census = _doc(s / "census.json")
    tables = {n: (s / n).read_bytes() for n in ORACLE}
    bad = {n: uncarried(census, n, _doc(s / n)) for n in ORACLE}
    bad = {n: b for n, b in bad.items() if b}
    if bad:
        named = "; ".join(
            f"{n}: {', '.join(b[:5])}" + (f" (+{len(b) - 5})" if len(b) > 5 else "") for n, b in bad.items()
        )
        raise StaleError(f"ORACLE_FROM={source}: its tables are not of its census ({named})")
    return census, tables


def _converter(*args: str) -> int:
    """One command of the converter's command line in this process, its lines on stderr (this document's on stdout)."""
    from utsusemi import cli

    with contextlib.redirect_stdout(sys.stderr):
        return cli.run(list(args))


def _traces(data: Path, source: Path | None, preflight: bool, need: bool) -> dict[str, Any]:
    """`reftraces.reference_traces`, its refusal a refused input (exit 3)."""
    try:
        return reference_traces(data, source, preflight, need)
    except RefusedError as exc:
        raise StaleError(str(exc)) from exc


def oracle(data: Path, source: Path | None, preflight: bool = False, traces: bool = False) -> dict[str, Any]:
    """data-check's command-table step (the module text) with its reference traces (`reference_traces`; `traces`: the
    full check needs them); its document. Refusals raise StaleError, before anything is copied."""
    d = data / CENSUS_DIR
    if source is None:
        missing = [n for n in ORACLE if not (d / n).is_file()]
        if missing:
            raise StaleError(NO_TABLES.format(d=d, missing=" and ".join(missing), census=CENSUS_DIR))
        held_traces = _traces(data, None, preflight, traces)
        ok = preflight or _converter("commands", "--census-dir", str(d), "--check") == 0
        return {"ok": ok, "from": None, "traces": held_traces}
    lent, tables = _lender(source, data)
    lent_traces = _traces(data, source, True, traces)  # what the step will take, refused before any copy
    held = {n: (d / n).read_bytes() for n in ORACLE if (d / n).is_file()}
    other = [n for n, b in held.items() if b != tables[n]]
    if other:
        raise StaleError(
            f"{d} already holds a {' and '.join(other)} other than ORACLE_FROM={source}'s: remove it to take "
            "ORACLE_FROM's, or run without ORACLE_FROM to keep it"
        )
    digests = {n: hashlib.sha256(b).hexdigest() for n, b in tables.items()}
    if preflight:
        return {"ok": True, "from": str(source), "tables": digests, "traces": lent_traces}
    if not (d / "census.json").is_file():
        raise StaleError(f"{d} has no census.json (data-check's census step writes it)")
    mine = _doc(d / "census.json")
    ours, theirs = census_digest(mine), census_digest(lent)
    if ours != theirs:
        fields = sorted(k for k in set(mine) | set(lent) if k != WHERE and mine.get(k) != lent.get(k))
        raise StaleError(
            f"ORACLE_FROM={source}: its census is not this one (census digest {theirs[:16]} against {ours[:16]}; "
            f"differing: {', '.join(fields)}): its tables are of another game copy or census"
        )
    copied = [n for n in ORACLE if n not in held]
    for n in copied:
        part = d / f"{n}.part"
        part.write_bytes(tables[n])
        part.replace(d / n)
    lent_traces = _traces(data, source, False, traces)
    rendered = _converter("commands", "--census-dir", str(d)) == 0
    checked = _converter("commands", "--census-dir", str(d), "--check") == 0
    doc = {"ok": rendered and checked, "from": str(source), "census": ours, "copied": copied, "tables": digests}
    return doc | {"traces": lent_traces}


MIDDLE = "middle.pkl"  # in RUN, while the run reads it: the conversion's middle (`utsusemi convert --middle`)
MADE = "made-of.json"  # in OUT: what the package there is made of (`made_of`) and its conversion's findings


def _findings(path: Path) -> list[str]:
    """The conversion's failed checks (its report's lines: sites as hashes), from its --json document."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["the conversion wrote no document"]
    if doc.get("ok"):
        return []
    err = doc.get("error") or {}
    if err:
        return [str(err.get("message", ""))]
    lines = doc.get("result", {}).get("findings")
    if isinstance(lines, list) and lines:
        return [str(x) for x in lines]
    return [f"{doc.get('result', {}).get('middle_failures', '?')} failed checks (logs/convert.log)"]


class Report:
    """The run's document, OUT/package.json, rewritten as each stage ends (a deploy may read the tree's from it)."""

    def __init__(self, out: Path, start: float) -> None:
        self.out, self.start = out, start
        self.stages: list[Stage] = []
        self.findings: list[str] = []

    def add(self, *stages: Stage) -> None:
        self.stages += stages
        self.doc(final=False)

    def doc(self, final: bool = True) -> dict[str, Any]:
        tree = self.out / "tree"
        doc: dict[str, Any] = {
            "ok": final and all(st.ok for st in self.stages) and not self.findings,
            "running": not final,
            "out": str(self.out),
            "tree": str(tree) if tree.is_dir() else None,
            "stages": [vars(st) for st in self.stages],
            "convert_findings": self.findings,
            "seconds": round(time.monotonic() - self.start, 1),
        }
        (self.out / "package.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
        return doc


def _copies(a: argparse.Namespace) -> Copies | None:
    """`run`'s copies and folders from its arguments (None: an output folder inside the repository); the Steam mode
    (no --en-game) takes no measured times: the PSP runs measured the HD package's sites, never the EN copy's."""
    for given in (a.inputs, a.game, *([a.en_game] if a.en_game else [])):
        if not Path(given).is_dir():
            raise StaleError(f"{given} is no folder")
    out = Path(a.out).expanduser().resolve()
    if ROOT in out.parents or out == ROOT:
        return None
    en = Path(a.en_game) if a.en_game else None
    if en is None and a.measured:
        raise StaleError("--measured: the Steam mode takes no measured times (they are the HD package's sites)")
    measured = measured_file(a.measured) if en is not None else None
    return Copies(Path(a.game), en, Path(a.inputs), out, Path(a.cache) if a.cache else None, measured)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="package.sh", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("inputs", help="a DATA_OUT's inputs stamp: write it, or check it against the tree")
    i.add_argument("--data", required=True)
    mode = i.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    i.add_argument("--commit", help="--write: the commit whose data-check wrote DATA_OUT (its tree's digests)")
    m = sub.add_parser("measured", help="whether a conversion takes FILE as its measured times (its format)")
    m.add_argument("file")
    o = sub.add_parser("oracle", help="data-check's command-table step: its oracle tables, own or ORACLE_FROM's")
    o.add_argument("--data", required=True, help="the DATA_OUT whose JP census folder builds the command table")
    o.add_argument("--from", dest="source", help="an earlier DATA_OUT of the same copy and census (ORACLE_FROM)")
    o.add_argument("--preflight", action="store_true", help="only what needs no census of this run (before any work)")
    o.add_argument("--traces", action="store_true", help="the full check: the reference's traces, own or ORACLE_FROM's")
    r = sub.add_parser("run", help="the fast package")
    r.add_argument("--inputs", required=True, help="a data-check's DATA_OUT (its inputs and their stamp)")
    r.add_argument("--out", required=True)
    r.add_argument("--game", required=True, help="the JP copy's folder (the Steam mode: the EN copy's)")
    r.add_argument("--en-game", help="the EN copy's folder (none: the Steam mode, --game the EN copy alone)")
    r.add_argument("--cache", help="the converter's incremental cache (default INPUTS/repro/cache-a)")
    r.add_argument(
        "--measured", help="the PSP runs' GE times by site (default: data-check.sh's MEASURED where that file exists)"
    )
    for s in (i, r, m, o):
        s.add_argument("--json", action="store_true")
    try:
        a = p.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    try:
        if a.cmd == "measured":
            doc = {"ok": True, "measured": str(measured_file(a.file))}
        elif a.cmd == "oracle":
            doc = oracle(Path(a.data), Path(a.source) if a.source else None, a.preflight, a.traces)
        elif a.cmd == "inputs":
            data = Path(a.data)
            if not data.is_dir():
                raise StaleError(f"{data} is no folder")
            if a.write:
                doc = write_stamp(data, a.commit) | {"ok": True}
            else:
                late = stale(data)
                doc = {"ok": not late, "stale": late}
        else:
            copies = _copies(a)
            if copies is None:
                print("package.sh: --out lies inside the repository (game data never does)", file=sys.stderr)
                return 2
            with lifetime.sigterm_exits():  # a stopped run stops the commands it started
                try:
                    doc = run(copies)
                except BaseException:
                    Job.stop_all()
                    raise
    except StaleError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}) if a.json else f"package.sh: {exc}")
        return 3
    except PackageError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}) if a.json else f"package.sh: {exc}")
        return 1
    print(json.dumps(doc, indent=None if a.json else 1))
    return 0 if doc["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
