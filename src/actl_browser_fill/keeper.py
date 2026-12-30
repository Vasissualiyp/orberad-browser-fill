"""Starts the programs of one browser and ends them with the server. Run as a script, standard
library only. The first line of its standard input is {"programs": [{"argv", "env", "cdp"}],
"cdp": [read, write], "hold": [fd, ...], "wait_x": path}: never an argument, because every user of
this computer can read the arguments of a process, and the environment may hold keys.

It ends every program when its standard input closes (the server stopped or died) or the browser
ends. It holds the server's ends of the two pipes, so that the browser never sees its debugger go
away: it is killed first, and no paused request is let go."""

from __future__ import annotations

import contextlib
import ctypes
import fcntl
import json
import os
import select
import signal
import socket
import subprocess
import sys
import time

PR_SET_PDEATHSIG = 1
GRACE_S = 3.0
HIGH_FD = 100
X_WAIT_S = 10.0


def _die_with_parent(number: int) -> None:
    if sys.platform == "linux":
        ctypes.CDLL(None).prctl(PR_SET_PDEATHSIG, number)


def _listening(path: str) -> bool:
    """Something answers there. The file alone proves nothing: a killed X server leaves it."""
    with socket.socket(socket.AF_UNIX) as probe:
        try:
            probe.connect(path)
        except OSError:
            return False
    return True


def _start(program: dict, pipes: tuple[int, int] | None) -> subprocess.Popen:
    def prepare() -> None:
        # an X server is asked to end, so that it removes its lock; everything else is killed
        _die_with_parent(signal.SIGTERM if program.get("tidy") else signal.SIGKILL)
        if pipes:
            os.dup2(pipes[0], 3)
            os.dup2(pipes[1], 4)

    return subprocess.Popen(  # noqa: S603 - programs the host names
        program["argv"],
        env=program["env"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        process_group=0,
        preexec_fn=prepare,  # noqa: PLW1509 - this process has one thread
        pass_fds=(3, 4) if pipes else (),
    )


def _signal(process: subprocess.Popen, number: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, number)


def _end(started: list[tuple[subprocess.Popen, bool]]) -> None:
    for process, browser in started:
        # the browser at once: its profile is thrown away, and it must send nothing more
        _signal(process, signal.SIGKILL if browser else signal.SIGTERM)
    deadline = time.monotonic() + GRACE_S
    for process, _ in started:
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(max(0.0, deadline - time.monotonic()))
    for process, _ in started:
        _signal(process, signal.SIGKILL)  # the group: what the program left behind
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(GRACE_S)


def _stdin_closed(timeout: float) -> bool:
    ready, _, _ = select.select([0], [], [], timeout)
    return bool(ready) and not os.read(0, 4096)


def _spec() -> dict | None:
    """The first line of standard input; None when it closed before that."""
    data = bytearray()
    while not data.endswith(b"\n"):
        chunk = os.read(0, 1 << 16)  # nothing follows the line, so nothing is read too far
        if not chunk:
            return None
        data += chunk
    return json.loads(data)


def _run(spec: dict, started: list[tuple[subprocess.Popen, bool]]) -> None:
    pipes = tuple(fcntl.fcntl(fd, fcntl.F_DUPFD, HIGH_FD) for fd in spec["cdp"])
    for fd in spec["cdp"]:
        os.close(fd)
    for index, program in enumerate(spec["programs"]):
        cdp = bool(program.get("cdp"))
        started.append((_start(program, pipes if cdp else None), cdp))
        if index == 0 and spec.get("wait_x"):
            deadline = time.monotonic() + X_WAIT_S
            while not _listening(spec["wait_x"]):
                if started[0][0].poll() is not None or time.monotonic() > deadline:
                    return
                if _stdin_closed(0.05):
                    return
    for fd in pipes:
        os.close(fd)  # the browser's ends: only the browser has them now
    while not _stdin_closed(0.2):
        if any(process.poll() is not None for process, _ in started):
            return


def main() -> int:
    started: list[tuple[subprocess.Popen, bool]] = []
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    spec = _spec()
    if spec is None:
        return 1
    try:
        _run(spec, started)
    finally:
        _end(started)
    return 0


if __name__ == "__main__":
    sys.exit(main())
