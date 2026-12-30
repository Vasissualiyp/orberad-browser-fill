"""The way from a tool process to the web server: a socket of the server, in a private directory.
One request a connection, one line each way. `admit` says who may: this user, from a process
under the pane of the fill's own agent, while the fill is filling. Nothing here lists, starts,
unlocks, continues or stops a fill, or takes a fill's id."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import socket
import struct
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from orberad.kernel.errors import Refused

from orberad_browser_fill import callers
from orberad_browser_fill.store import Store

MAX_REQUEST = 1 << 20
TIMEOUT_S = 90
PARALLEL = 4
YOUNG_S = 60  # how long a new fill may be without its agent's ref
WAIT_S = 10.0
NO_SERVER = "The web server does not run."
NO_FORM = "No form was given to this agent."
RUN_FILE = "run.json"


def admit(
    store: Store,
    ref: str,
    pid: int,
    uid: int,
    *,
    now: Callable[[], float],
    above: Callable[..., str | None] = callers.agent_above,
    proc: Path = Path("/proc"),
) -> str:
    """The id of the fill this caller may work on; `Refused` otherwise."""
    if uid != os.getuid() or not ref:
        raise Refused("not_yours", NO_FORM)
    if proc.is_dir() and above(pid=pid) != ref:
        raise Refused("not_yours", NO_FORM)
    fill = _fill_of(store, ref, now)
    if fill is None:
        raise Refused("not_yours", NO_FORM)
    if fill["state"] != "filling":
        raise Refused("bad_request", f"This fill is {fill['state']}. End your turn.")
    return fill["id"]


def _fill_of(store: Store, ref: str, now: Callable[[], float]) -> dict | None:
    deadline = time.monotonic() + WAIT_S
    while True:
        found = store.list_fills()
        mine = next((f for f in found if f.get("agent") == ref), None)
        if mine is not None:
            return mine
        # the agent may be quicker than the server, which learns its ref from the start
        starting = any(
            f["state"] == "filling" and not f.get("agent") and now() - f["created"] < YOUNG_S
            for f in found
        )
        if not starting or time.monotonic() > deadline:
            return None
        time.sleep(0.2)


def _peer(conn: socket.socket) -> tuple[int, int]:
    if not hasattr(socket, "SO_PEERCRED"):  # no /proc either: the directory is this user's alone
        return 0, os.getuid()
    raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    pid, uid, _gid = struct.unpack("3i", raw)
    return pid, uid


def _read_line(conn: socket.socket) -> bytes:
    data = bytearray()
    while b"\n" not in data:
        chunk = conn.recv(65536)
        if not chunk:
            break
        data += chunk
        if len(data) > MAX_REQUEST:
            raise ValueError("too long")
    return bytes(data.split(b"\n", 1)[0])


class Bridge:
    """The server's end. `handle(ref, pid, uid, tool, args)` answers a request."""

    def __init__(self, state: Path, handle: Callable[..., dict], log: Any = None) -> None:
        self.state, self.handle, self.log = state, handle, log
        self.folder: Path | None = None
        self.path: Path | None = None
        self._socket: socket.socket | None = None
        self._slots = threading.BoundedSemaphore(PARALLEL)

    def start(self) -> None:
        folder = Path(tempfile.mkdtemp(prefix="orberad-bf-"))
        if len(str(folder / "tools.sock")) > 100:
            folder.rmdir()
            folder = Path(tempfile.mkdtemp(prefix="orberad-bf-", dir="/tmp"))
        self.folder, self.path = folder, folder / "tools.sock"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(self.path))
        os.chmod(self.path, 0o600)
        server.listen(16)
        self._socket = server
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        run = self.state / RUN_FILE
        run.unlink(missing_ok=True)
        fd = os.open(run, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump({"socket": str(self.path)}, out)
        threading.Thread(target=self._accept, args=(server,), daemon=True).start()

    def stop(self) -> None:
        server, self._socket = self._socket, None
        if server is None:
            return
        with contextlib.suppress(OSError):
            server.shutdown(socket.SHUT_RDWR)
        server.close()
        (self.state / RUN_FILE).unlink(missing_ok=True)
        shutil.rmtree(self.folder, ignore_errors=True)

    def _accept(self, server: socket.socket) -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            if not self._slots.acquire(blocking=False):
                self._answer(conn, {"error": "Too many calls at once. Try again."})
                conn.close()
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(TIMEOUT_S)
            self._answer(conn, self._reply(conn))
        except OSError:
            pass
        finally:
            conn.close()
            self._slots.release()

    def _reply(self, conn: socket.socket) -> dict:
        try:
            request = json.loads(_read_line(conn))
            if request["v"] != 1:
                return {"error": "Bad request."}
            ref, tool, args = str(request["ref"]), str(request["tool"]), request["args"]
        except (ValueError, KeyError, TypeError, RecursionError):
            return {"error": "Bad request."}
        try:
            pid, uid = _peer(conn)
            return {"result": self.handle(ref, pid, uid, tool, args)}
        except Refused as refused:
            return {"error": str(refused), "code": refused.code}
        except Exception as error:  # never the message: it may hold a value or a path
            if self.log is not None:
                self.log.warning("the tool %s failed: %s", tool[:40], type(error).__name__)
            return {"error": "The tool failed."}

    def _answer(self, conn: socket.socket, answer: Mapping) -> None:
        with contextlib.suppress(OSError):
            conn.sendall(json.dumps(answer, ensure_ascii=False).encode() + b"\n")


def call(state: Path, ref: str, tool: str, args: Mapping) -> dict:
    """The tool process's end."""
    request = json.dumps({"v": 1, "ref": ref, "tool": tool, "args": dict(args)}).encode()
    if len(request) >= MAX_REQUEST:
        raise Refused("bad_request", "The request is too long.")
    try:
        run = json.loads((state / RUN_FILE).read_text(encoding="utf-8"))
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(TIMEOUT_S)
            conn.connect(str(run["socket"]))
            conn.sendall(request + b"\n")
            data = bytearray()
            while b"\n" not in data:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
        answer = json.loads(bytes(data))
    except (OSError, ValueError, KeyError, TypeError):
        raise Refused("unsupported", NO_SERVER) from None
    if "result" in answer:
        return answer["result"]
    raise Refused(str(answer.get("code") or "bad_request"), str(answer.get("error") or NO_SERVER))
