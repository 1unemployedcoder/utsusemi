# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/bands.py (rulings LR-200, LR-201): the model's error bands per class from the runs' measured site times
(full runs and session windows alike) against a conversion's site prices; a site a run drew otherwise than the model
prices it (a class-C pair in class X, a factored blur) left out (the seed), a site of few GE-longer frames left out,
a class short of residuals taking the pooled band; inputs missing or of another format refused."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bands


def site(h: str, src: int, ge: float, frames: int = 30) -> dict:  # type: ignore[type-arg]
    return {"file_hash": h, "src": src, "p99_ms": ge, "frames": frames, "ge_p99_ms": ge, "ge_frames": frames}


def price(h: str, src: int, cls: str, ms: float, pairs: list | None = None) -> dict:  # type: ignore[type-arg]
    return {"file_hash": h, "src": f"{src:#x}", "class": cls, "model_ms": ms, "pairs": pairs or [], "blur": None}


def files(tmp_path: Path, moved: list) -> tuple[Path, Path]:  # type: ignore[type-arg]
    # a full run (40 plain sites the model prices 10 % over) and a session window (the same sites again, one more)
    # the run drew the pair of cc in class X: its 300 % must not enter the fit
    full_sites = [site("aa", k, 10.0) for k in range(40)] + [site("cc", 2, 10.0)]
    full = {"run": "full", "sites": full_sites, "moved": moved, "factors": []}
    window = {"run": "window", "sites": [site("aa", k, 10.0) for k in range(40)] + [site("bb", 1, 10.0, frames=3)],
              "moved": [], "factors": []}  # fmt: skip
    prices = [price("aa", k, "plain", 11.0) for k in range(40)] + [price("bb", 1, "xfade", 30.0)]
    prices.append(price("cc", 2, "xfade", 40.0, [["u", "o", "n"]]))
    m, p = tmp_path / "measured.json", tmp_path / "site_prices.json"
    m.write_text(json.dumps({"format": bands.MEASURED_FORMAT, "runs": [full, window]}))
    p.write_text(json.dumps({"format": bands.PRICES_FORMAT, "sites": prices}))
    return m, p


def test_each_class_takes_the_quantiles_of_its_residuals_over_every_run(tmp_path: Path) -> None:
    m, p = files(tmp_path, moved=[["u", "o", "n"]])
    assert bands.main([str(m), str(p)]) == 0
    doc = json.loads(m.read_text())
    assert doc["bands"]["plain"] == [0.1, 0.1] and doc["calibration"]["residuals"]["plain"] == 80, "both runs pooled"
    assert doc["bands"]["xfade"] == [0.1, 0.1] and doc["calibration"]["residuals"]["xfade"] == 0, "the pooled band"


def test_a_site_the_run_drew_otherwise_is_left_out(tmp_path: Path) -> None:
    """The seed: without the pair in the run's class-X list the site's residual enters and widens the band."""
    m, p = files(tmp_path, moved=[])
    res = bands.residuals(json.loads(m.read_text()), json.loads(p.read_text()))
    assert 3.0 in res["xfade"], "seeded: a site the run drew in class X is fitted when not listed as moved"
    res = bands.residuals(*[json.loads(x.read_text()) for x in files(tmp_path, moved=[["u", "o", "n"]])])
    assert 3.0 not in res["xfade"] and len(res["plain"]) == 80, "listed: left out; a site of 3 frames left out"


def test_missing_or_foreign_inputs_are_refused(tmp_path: Path) -> None:
    m, p = files(tmp_path, moved=[])
    assert bands.main([str(tmp_path / "none.json"), str(p)]) == 3
    p.write_text(json.dumps({"format": "other"}))
    assert bands.main([str(m), str(p)]) == 3
    assert bands.main(["--bogus"]) == 2
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"format": bands.MEASURED_FORMAT, "runs": []}))
    p.write_text(json.dumps({"format": bands.PRICES_FORMAT, "sites": []}))
    assert bands.main([str(empty), str(p)]) == 1, "nothing to fit"
