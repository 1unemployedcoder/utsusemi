# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The player's patcher: one window over `utsusemi make-psp` (lane PUBLISH; the owner's decision of 2026-12-17: a
window with a choice and a box - the version, Steam or HD + Steam, the game folders, a box for the KoHD patch enabled
only with the HD copy, a Make button, a progress bar, the refusals in clear words), the same on macOS and Windows (Tk,
which CPython carries).

The window is a thin view over `Patcher`, which holds the choices, says what is missing before a run (`problems`),
builds the command line (`command`), and reads make-psp's --progress lines and its --json document (`progress`,
`outcome`); `Patcher` needs no display, so the gate tests it headless. The run is make-psp in a child process (the
converter's own interpreter), its stderr read line by line on a thread and handed to the window's loop.

    utsusemi-patcher [--eboot FILE] [--smoke FILE]

The EBOOT is the runtime's product build the player's bundle carries (default: `<prefix>/share/utsusemi/EBOOT.PBP`
beside the interpreter, or $UTSUSEMI_EBOOT), and so are the pinned fonts (`<prefix>/share/utsusemi/fonts`, or
$UTSUSEMI_FONTS; without them make-psp's default, a checkout's .tools/fonts). The encoders: on macOS the player's
Homebrew, its folder put before the search path (the Finder gives an application the system's folders only) and what it
lacks said before a run; on Windows make-psp fetches them. --smoke builds the window, shows it once, writes what it
found as JSON into FILE and ends (tools/bundle.py check starts a bundle's launcher so)."""

from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..common import ConverterError, ToolMissingError, runner
from .makepsp import HD_STEPS, STEAM_STEPS

VERSIONS = {"steam": "Steam", "hd+steam": "HD + Steam"}


def _folder(path: str) -> bool:
    """A folder the player chose (an empty choice is none, not the current folder)."""
    return bool(path) and Path(path).is_dir()


def bundled(name: str, env: str) -> Path:
    """A file of the player's bundle: $`env`, else `<prefix>/share/utsusemi/<name>` beside the interpreter."""
    given = os.environ.get(env)
    return Path(given) if given else Path(sys.prefix) / "share" / "utsusemi" / name


def default_eboot() -> Path:
    return bundled("EBOOT.PBP", "UTSUSEMI_EBOOT")


@dataclass
class Patcher:
    """The window's state and what it does with it (see the module text)."""

    eboot: Path
    version: str = "hd+steam"
    jp: str = ""
    en: str = ""
    kohd: str = ""
    use_kohd: bool = False
    out: str = ""
    lines: list[str] = field(default_factory=list)

    def kohd_allowed(self) -> bool:
        """The KoHD box is enabled only with the HD copy (the owner's decision of 2026-12-17)."""
        return self.version == "hd+steam"

    def problems(self) -> list[str]:
        """What stops a run before it starts, in the player's words (empty: Make may run)."""
        out: list[str] = []
        if self.version not in VERSIONS:
            out.append("Choose a version: Steam, or HD + Steam.")
        if self.version == "hd+steam" and not _folder(self.jp):
            out.append("Choose the folder of the Japanese HD copy.")
        if not _folder(self.en):
            out.append("Choose the folder of the English Steam copy.")
        if self.use_kohd and not self.kohd_allowed():
            out.append("The KoHD patch goes only with the HD version.")
        if self.use_kohd and self.kohd_allowed() and not _folder(self.kohd):
            out.append("Choose the KoHD patch folder, or untick KoHD.")
        if not self.out:
            out.append("Choose a new, empty folder for the result.")
        elif Path(self.out).exists() and any(Path(self.out).iterdir()):
            out.append("The result folder is not empty: choose a new one.")
        if not self.eboot.is_file():
            out.append(f"The PSP program (EBOOT.PBP) is missing from this patcher: {self.eboot}")
        return out + self.encoder_problems()

    @staticmethod
    def encoder_problems() -> list[str]:
        """What the player's Mac lacks of the encoders (Windows: nothing, make-psp fetches them)."""
        if sys.platform != "darwin":
            return []
        try:
            missing = runner.homebrew_missing()
        except ToolMissingError:
            return [
                "Homebrew is missing, and the patcher uses its ffmpeg, LAME and x264: install it from https://brew.sh, "
                "open Terminal, run `brew install ffmpeg lame x264`, then press Make again."
            ]
        except ConverterError as exc:  # a Homebrew that does not answer
            return [str(exc)]
        if not missing:
            return []
        return [
            f"Homebrew has no {', '.join(missing)}: open Terminal, run `brew install {' '.join(missing)}`, then "
            "press Make again."
        ]

    def command(self) -> list[str]:
        """make-psp's command line for these choices, on the converter's own interpreter: isolated (-I: nothing of the
        folder it is started from or of the environment), writing no bytecode into the bundle (-B), in UTF-8."""
        argv = [sys.executable, "-I", "-B", "-X", "utf8", "-m", "utsusemi.cli", "make-psp", "--version", self.version]
        if self.version == "hd+steam":
            argv += ["--jp", self.jp]
        argv += ["--en", self.en]
        if self.use_kohd and self.kohd_allowed():
            argv += ["--kohd", self.kohd]
        argv += ["--out", self.out, "--eboot", str(self.eboot)]
        fonts = bundled("fonts", "UTSUSEMI_FONTS")
        if fonts.is_dir():  # the bundle's pinned faces (a checkout's are make-psp's default, .tools/fonts)
            argv += ["--fonts", str(fonts)]
        if sys.platform == "darwin":  # a player's Homebrew is past the pins (common.runner); the manifest says which
            argv.append("--any-homebrew-version")
        elif sys.platform == "win32":  # the encoders from their publishers' pinned builds (common.fetch)
            argv.append("--fetch-encoders")
        return [*argv, "--progress", "--json"]

    @staticmethod
    def progress(line: str) -> tuple[float, str] | None:
        """A --progress line as (the share done, what runs now); None for any other line."""
        try:
            doc = json.loads(line)
        except ValueError:
            return None
        if not (isinstance(doc, dict) and {"step", "of", "name", "state"} <= set(doc)):
            return None
        done = doc["step"] - (0 if doc["state"] == "done" else 1)
        return done / doc["of"], f"{doc['name']}: {doc['state']}"

    @staticmethod
    def outcome(stdout: str, code: int) -> tuple[bool, str]:
        """make-psp's --json document as (made, the words the window shows)."""
        try:
            doc = json.loads(stdout)
        except ValueError:
            return False, f"The conversion stopped (exit {code}) without its report."
        if doc.get("ok"):
            card = doc.get("result", {}).get("card")
            return True, f"Done. Copy the folder PSP from {Path(str(card)).parents[2]} to the memory card's root."
        err = doc.get("error") or {}
        result = doc.get("result") if isinstance(doc.get("result"), dict) else {}
        failed = result.get("failed_step")
        problems = [str(x) for x in result.get("problems", [])]
        why = (
            err.get("message")
            or "; ".join(x for x in problems if "FAIL" in x or "not the copy" in x)
            or "; ".join(problems[-2:])
        )
        where = f" at the step {failed}" if failed else ""
        return False, f"Refused{where}: {why or 'see the report'}"


def run_in_child(p: Patcher, on_line: object, on_end: object) -> threading.Thread:
    """make-psp in a child process; each stderr line to `on_line(line)`, then `on_end(stdout, code)` (both called on
    the thread: the window hands them to its loop). Its stdout is read beside its stderr: a report longer than a pipe
    holds would stop the child, which writes it before its stderr ends."""

    def work() -> None:
        proc = runner.start_converter(p.command())
        assert proc.stderr is not None and proc.stdout is not None
        out: list[str] = []
        reader = threading.Thread(target=lambda f: out.append(f.read()), args=(proc.stdout,), daemon=True)
        reader.start()
        for line in proc.stderr:
            on_line(line.rstrip("\n"))  # type: ignore[operator]
        reader.join()
        on_end("".join(out), proc.wait())  # type: ignore[operator]

    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t


def _chooser(var: Any, ask: Any) -> Any:  # pragma: no cover - the view
    """A Browse button's action: the folder the player picks into `var` (kept when he cancels)."""

    def choose() -> None:
        var.set(ask() or var.get())

    return choose


def window(p: Patcher) -> None:  # pragma: no cover - opens the window
    build(p)[0].mainloop()


def smoke(p: Patcher, report: Path) -> None:  # pragma: no cover - opens the window
    """The window shown once and closed; what a bundle's check reads of it into `report`."""
    root, _ = build(p)
    root.update()
    doc = {
        "window": root.title(),
        "tk": root.tk.call("info", "patchlevel"),
        "python": sys.executable,
        "eboot": p.eboot.is_file(),
        "fonts": bundled("fonts", "UTSUSEMI_FONTS").is_dir(),
        "encoders": p.encoder_problems(),
    }
    root.destroy()
    report.write_text(json.dumps(doc), encoding="utf-8")


def build(p: Patcher) -> tuple[Any, Any]:
    """The window over `p` and its KoHD box, not yet shown (`window` runs it; CI builds it once, UTSUSEMI_TK_SMOKE)."""
    import tkinter as tk
    from tkinter import filedialog, ttk

    root = tk.Tk()
    root.title("Utsusemi patcher")
    frm = ttk.Frame(root, padding=12)
    frm.grid()
    version = tk.StringVar(value=p.version)
    use_kohd = tk.BooleanVar(value=p.use_kohd)
    paths = {k: tk.StringVar(value=getattr(p, k)) for k in ("jp", "en", "kohd", "out")}
    hello = ["Choose the version and the folders, then Make.", *p.encoder_problems()]
    status = tk.StringVar(value="\n".join(hello))
    bar = ttk.Progressbar(frm, length=420, maximum=1.0)
    kohd_box = ttk.Checkbutton(frm, text="Add the KoHD patch", variable=use_kohd)

    def sync(*_: object) -> None:
        p.version, p.use_kohd = version.get(), use_kohd.get()
        for k, v in paths.items():
            setattr(p, k, v.get())
        kohd_box.state(["!disabled"] if p.kohd_allowed() else ["disabled"])
        if not p.kohd_allowed():
            use_kohd.set(False)

    ttk.Label(frm, text="Version").grid(row=0, column=0, sticky="w")
    for i, (key, label) in enumerate(VERSIONS.items()):
        ttk.Radiobutton(frm, text=label, value=key, variable=version, command=sync).grid(
            row=0, column=1 + i, sticky="w"
        )
    labels = {"jp": "Japanese HD copy", "en": "English Steam copy", "kohd": "KoHD patch", "out": "Result folder"}
    for r, (k, label) in enumerate(labels.items(), start=1):
        ttk.Label(frm, text=label).grid(row=r, column=0, sticky="w")
        ttk.Entry(frm, textvariable=paths[k], width=48).grid(row=r, column=1, columnspan=2)
        ttk.Button(frm, text="Browse", command=_chooser(paths[k], filedialog.askdirectory)).grid(row=r, column=3)
    kohd_box.grid(row=5, column=1, sticky="w")
    use_kohd.trace_add("write", sync)
    make = ttk.Button(frm, text="Make")
    make.grid(row=6, column=1, sticky="w")
    bar.grid(row=7, column=0, columnspan=4, pady=6)
    ttk.Label(frm, textvariable=status, wraplength=480).grid(row=8, column=0, columnspan=4, sticky="w")

    def show(share: float, words: str, done: bool = False) -> None:
        bar.configure(value=share)
        status.set(words)
        if done:
            make.state(["!disabled"])

    def on_line(line: str) -> None:
        if (got := Patcher.progress(line)) is not None:
            root.after(0, show, got[0], got[1])

    def on_end(out: str, code: int) -> None:
        ok, words = Patcher.outcome(out, code)
        root.after(0, show, 1.0 if ok else 0.0, words, True)

    def start() -> None:
        sync()
        if bad := p.problems():
            status.set("\n".join(bad))
            return
        make.state(["disabled"])
        n = len(HD_STEPS if p.version == "hd+steam" else STEAM_STEPS)
        status.set(f"Making the PSP version ({n} steps)...")
        run_in_child(p, on_line, on_end)

    make.configure(command=start)
    sync()
    return root, kohd_box


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - opens the window
    import argparse

    ap = argparse.ArgumentParser(prog="utsusemi-patcher", description=__doc__)
    ap.add_argument("--eboot", default=None)
    ap.add_argument("--smoke", default=None, help="show the window once, write what it found into this file, end")
    a = ap.parse_args(argv)
    if sys.platform == "darwin":
        os.environ["PATH"] = runner.homebrew_path(os.environ.get("PATH", os.defpath))
    p = Patcher(Path(a.eboot) if a.eboot else default_eboot())
    if a.smoke:
        smoke(p, Path(a.smoke))
    else:
        window(p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
