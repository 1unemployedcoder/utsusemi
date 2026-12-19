# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""`utsusemi` command line: list, extract, inventory, census, play, trace, playthrough, evidence,
coverage, commands, align, budget, lower, convert, frame-review, menu-review, picture-review.

Every command takes --json and then prints exactly one JSON document (common.json_dump; schema
spec/schemas/cli/<command>.json) instead of prose - for a usage error, a missing or unreadable input
and a crash too. Exit codes: 0 ok, 1 a check failed (or the run failed with the converter's own error,
or crashed: error kind `crash`, the traceback on stderr), 2 usage (`--help` with `--json` among them:
the help is prose), 3 missing input: a file, folder or tool that is absent or cannot be read
(docs/design/subsystems/converter.md section 7). Every command that writes refuses an output directory
inside the repository: game data and anything derived from it never enter it. The one exception is the game profile
(utsusemi/bgi/profiles/subahibi/): `align` writes its content-free tables there, each validated first
against a schema without any field a text could sit in (bgi.profile_schema.validate), and the review pages the
owner's decisions into the tables declared theirs.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import sys
import traceback
from collections.abc import Sequence
from typing import NoReturn

from .. import common
from . import convert, data, front, ir, makepsp, menureview, oracle, picreview, review
from .report import Parser, Report, UsageError

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_MISSING = 0, 1, 2, 3
ADDERS = (
    front.add_list,
    front.add_extract,
    front.add_inventory,
    front.add_census,
    oracle.add_play,
    oracle.add_trace,
    oracle.add_playthrough,
    oracle.add_retrace,
    oracle.add_evidence,
    oracle.add_coverage,
    oracle.add_commands,
    data.add_align,
    data.add_channels,
    ir.add_lower,
    convert.add_convert,
    makepsp.add_make_psp,
    review.add_frame_review,
    menureview.add_menu_review,
    picreview.add_picture_review,
)


def build_parser() -> argparse.ArgumentParser:
    """The command line (also rendered into converter/README.md by tools/gendocs.py)."""
    p = Parser(prog="utsusemi", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True, parser_class=Parser)
    for add in ADDERS:
        add(sub)
    return p


def commands() -> list[str]:
    """The command names, in the parser's order."""
    sub = next(a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction))
    return list(sub.choices)


def wants_json(argv: Sequence[str]) -> bool:
    """--json among the converter's own arguments (not among the engine options `play` passes on)."""
    own = argv[: list(argv).index("--")] if "--" in argv else argv
    return "--json" in own


def _document(
    command: str | None, code: int, result: common.JsonObject | None, error: tuple[str, str] | None
) -> common.JsonObject:
    doc: common.JsonObject = {"command": command, "ok": code == EXIT_OK, "exit": code}
    if result is not None:
        doc["result"] = result
    if error is not None:
        doc["error"] = {"kind": error[0], "message": error[1]}
    return doc


def _parse(argv: list[str], as_json: bool) -> argparse.Namespace:
    """The parsed command line; with --json, a request for the help (which argparse prints as prose and
    exits) is a usage error instead."""
    if not as_json:
        return build_parser().parse_args(argv)
    prose = io.StringIO()
    try:
        with contextlib.redirect_stdout(prose):
            return build_parser().parse_args(argv)
    except SystemExit as e:
        raise UsageError("--help prints prose: it is not combined with --json") from e


def _outcome(argv: list[str], as_json: bool) -> tuple[str | None, int, Report | None, tuple[str, str] | None]:
    """(command, exit code, report, error) of one command line; every failure becomes an error with its kind."""
    command = next((x for x in argv if x in commands()), None)
    try:
        a = _parse(argv, as_json)
        command = a.cmd
        rep: Report = a.fn(a)
    except (UsageError, common.DataRuleError) as e:
        return command, EXIT_USAGE, None, ("usage", str(e))
    except common.MissingInputError as e:
        return command, EXIT_MISSING, None, ("missing_input", str(e))
    except common.ConverterError as e:  # the decoders' and the runner's own errors, with what and where
        return command, EXIT_FAILED, None, ("failed", str(e))
    except (FileNotFoundError, PermissionError, IsADirectoryError, NotADirectoryError) as e:
        return (
            command,
            EXIT_MISSING,
            None,
            ("missing_input", f"{e.filename or 'an input'}: {e.strerror} (an input that cannot be read)"),
        )
    except OSError as e:
        return command, EXIT_FAILED, None, ("failed", f"{e.filename or ''}: {e}")
    except Exception as e:  # noqa: BLE001 - the last resort: a crash is still one document, its trace on stderr
        traceback.print_exc(file=sys.stderr)
        return command, EXIT_FAILED, None, ("crash", f"{type(e).__name__}: {e}")
    return command, EXIT_OK if rep.ok else EXIT_FAILED, rep, None


def run(argv: Sequence[str]) -> int:
    """Run one command line; returns its exit code (main exits with it)."""
    argv = list(argv)
    as_json = wants_json(argv)
    command, code, rep, err = _outcome(argv, as_json)
    if as_json:
        try:
            text = common.json_dumps(_document(command, code, rep.result if rep else None, err))
        except Exception as e:  # noqa: BLE001 - a result that is no JSON value: a crash of the command
            traceback.print_exc(file=sys.stderr)
            code, err = EXIT_FAILED, ("crash", f"{type(e).__name__}: {e}")
            text = common.json_dumps(_document(command, code, None, err))
        print(text, flush=True)
    elif rep is not None:
        print("\n".join(rep.lines))
    elif err is not None:
        print(f"utsusemi: {err[1]}", file=sys.stderr)
    return code


def main(argv: Sequence[str] | None = None) -> NoReturn:
    sys.exit(run(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    main()
