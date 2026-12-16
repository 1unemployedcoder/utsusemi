# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Worker processes that end with the process that started them (docs/design/subsystems/converter.md section 3): the
one way the converter and the repository's tools start a process pool.

A pool's workers wait on a call queue whose pipe ends they hold themselves, so a parent that dies without shutting the
pool down (a SIGKILL, a SIGTERM with Python's default handler, a crash in C) leaves them waiting forever under launchd.
Two halves close that:

- `worker` is every pool's initializer (around the pool's own, `init`). In the worker a SIGTERM (a pool's terminate)
  raises SystemExit, so the job's own `with` blocks run (a child process it started is killed: `subprocess.run`, the
  tools' bounded runs); and a daemon thread sends the worker that SIGTERM once its parent is gone (its parent process
  id changes, looked at every `WATCH_S`), whatever the parent's end, then ends it (`os._exit`) should its main thread
  not reach Python again within `GRACE_S`.
- `pool` is the converter's ProcessPoolExecutor with `worker` as its initializer; a SIGTERM while it runs raises
  SystemExit in the main thread (`TERMINATED`), and any exception out of its block stops the workers
  (`terminate_workers`) instead of waiting for the queued jobs, so a stopped command ends at once and leaves nothing
  running. multiprocessing.Pool's own `with` already terminates its workers; the tools give it `worker` and run under
  `sigterm_exits`."""

from __future__ import annotations

import contextlib
import os
import signal
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from types import FrameType

WATCH_S = 0.5  # how often a worker looks for its parent
GRACE_S = 2.0  # how long an orphaned worker's main thread has to end on its SIGTERM
ORPHANED = 70  # a worker's exit status once its parent is gone (EX_SOFTWARE)
TERMINATED = 128 + signal.SIGTERM  # the exit status of a command a SIGTERM stopped (the shell's convention)


def _exit(signum: int, frame: FrameType | None) -> None:
    raise SystemExit(TERMINATED)


def _watch(parent: int) -> None:
    while os.getppid() == parent:
        time.sleep(WATCH_S)
    os.kill(os.getpid(), signal.SIGTERM)  # the parent is gone: the job's `with` blocks stop what it started
    time.sleep(GRACE_S)
    os._exit(ORPHANED)  # its main thread is in a call that does not return to Python: nothing may outlive the parent


def worker(init: Callable[..., object] | None = None, args: tuple[object, ...] = ()) -> None:
    """A pool worker's initializer (see the module text): SIGTERM raises SystemExit, the parent watch, then the pool's
    own `init(*args)`. A pool gives it `initargs=(init, args)`."""
    signal.signal(signal.SIGTERM, _exit)
    threading.Thread(target=_watch, args=(os.getppid(),), name="parent-watch", daemon=True).start()
    if init is not None:
        init(*args)


@contextlib.contextmanager
def sigterm_exits() -> Iterator[None]:
    """Within the block a SIGTERM raises SystemExit in the main thread, so the `with` blocks it is in (a pool's
    shutdown, a child process's kill) run; the handler before it is restored after. Outside the main thread (where
    Python takes no signal handler) the block runs as it is."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    before = signal.signal(signal.SIGTERM, _exit)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_DFL if before is None else before)


@contextlib.contextmanager
def pool(
    workers: int, init: Callable[..., object] | None = None, args: tuple[object, ...] = ()
) -> Iterator[ProcessPoolExecutor]:
    """A ProcessPoolExecutor of `workers` processes, each started by `worker` (the parent watch, then `init(*args)`),
    under `sigterm_exits`; an exception out of the block, SystemExit and KeyboardInterrupt included, terminates the
    workers rather than letting them run the queued jobs."""
    with sigterm_exits(), ProcessPoolExecutor(workers, initializer=worker, initargs=(init, args)) as ex:
        try:
            yield ex
        except BaseException:
            ex.terminate_workers()  # type: ignore[attr-defined]  # Python 3.14's (mypy checks as 3.12)
            raise
