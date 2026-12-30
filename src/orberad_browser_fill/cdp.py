"""The DevTools protocol over the two pipes of `--remote-debugging-pipe`: no TCP port, so nobody
else on this computer can speak to the browser. Messages are JSON ending in a zero byte. One thread
reads; another hands the events to `on_event`, which may itself call the browser. Anything wrong
with the pipe or in `on_event` is a loss, reported once."""

from __future__ import annotations

import contextlib
import json
import os
import queue
import select
import threading
import time
from collections.abc import Callable
from typing import Any

MAX_SIZE = 32 * 1024 * 1024
WRITE_S = 5.0  # a browser that takes nothing for so long is lost
Event = Callable[[str, dict, "str | None"], None]


class CdpError(Exception):
    """A CDP error reply, a timeout, or a transport failure."""


class Conn:
    def __init__(self, read_fd: int, write_fd: int, timeout: float = 10) -> None:
        self.read_fd, self.write_fd = read_fd, write_fd
        self.timeout = timeout
        os.set_blocking(write_fd, False)
        self._next = 0
        self._waiting: dict[int, queue.SimpleQueue] = {}
        self._events: queue.SimpleQueue = queue.SimpleQueue()
        self._lock = threading.Lock()  # ids and waiting
        self._write = threading.Lock()
        self._closed = False
        self._lost = False
        self._on_event: Event | None = None
        self._on_lost: Callable[[str], None] | None = None
        self._wake: tuple[int, int] | None = None
        self._reader: threading.Thread | None = None

    def start(self, on_event: Event, on_lost: Callable[[str], None]) -> None:
        self._on_event, self._on_lost = on_event, on_lost
        self._wake = os.pipe()
        self._reader = threading.Thread(target=self._read, name="orberad-fill-cdp", daemon=True)
        self._reader.start()
        threading.Thread(target=self._dispatch, name="orberad-fill-events", daemon=True).start()

    # -- sending ----------------------------------------------------------------------------
    def _send(self, method: str, params: dict | None, session: str | None, box: Any) -> int:
        with self._lock:
            if self._closed:
                raise CdpError("cdp connection is closed")
            self._next += 1
            mid = self._next
            if box is not None:
                self._waiting[mid] = box
        message: dict[str, Any] = {"id": mid, "method": method, "params": params or {}}
        if session is not None:
            message["sessionId"] = session
        data = json.dumps(message).encode("utf-8") + b"\0"
        try:
            with self._write:
                self._write_all(memoryview(data))
        except OSError as error:
            self._lose("cannot write to the browser")
            raise CdpError(f"cdp send failed: {error}") from None
        return mid

    def _write_all(self, view: memoryview) -> None:
        deadline = time.monotonic() + WRITE_S
        while view:
            if self._closed:
                raise OSError("closed")
            if time.monotonic() > deadline:
                raise TimeoutError("the browser does not read")
            if select.select([], [self.write_fd], [], 0.2)[1]:
                with contextlib.suppress(BlockingIOError):
                    view = view[os.write(self.write_fd, view) :]

    def post(self, method: str, params: dict | None = None, session: str | None = None) -> None:
        """Send without waiting for the answer."""
        with contextlib.suppress(CdpError):
            self._send(method, params, session, None)

    def call(
        self,
        method: str,
        params: dict | None = None,
        session: str | None = None,
        timeout: float | None = None,
    ) -> dict:
        if threading.current_thread() is self._reader:
            raise CdpError("a call from the reading thread would never return")
        box: queue.SimpleQueue = queue.SimpleQueue()
        mid = self._send(method, params, session, box)
        try:
            reply = box.get(timeout=self.timeout if timeout is None else timeout)
        except queue.Empty:
            raise CdpError(f"timeout: {method}") from None
        finally:
            with self._lock:
                self._waiting.pop(mid, None)
        if reply is None:
            raise CdpError("cdp connection is closed")
        error = reply.get("error")
        if error is not None:
            message = error.get("message") if isinstance(error, dict) else error
            raise CdpError(str(message or error))
        return reply.get("result") or {}

    # -- receiving --------------------------------------------------------------------------
    def _read(self) -> None:
        buffer = bytearray()
        wake = self._wake[0] if self._wake else -1
        while not self._closed:
            try:
                ready, _, _ = select.select([self.read_fd, wake], [], [])
                if wake in ready:
                    return
                chunk = os.read(self.read_fd, 1 << 16)
            except (OSError, ValueError):
                chunk = b""
            if not chunk:
                return self._lose("the browser closed the pipe")
            start = len(buffer)
            buffer += chunk
            while (end := buffer.find(b"\0", start)) >= 0:
                raw, start = bytes(buffer[:end]), 0
                del buffer[: end + 1]
                if not self._route(raw):
                    return self._lose("the browser sent something unreadable")
            if len(buffer) > MAX_SIZE:
                return self._lose("the browser sent a message that is too large")
        return None

    def _route(self, raw: bytes) -> bool:
        if len(raw) > MAX_SIZE:
            return False
        try:
            message = json.loads(raw)
        except (ValueError, RecursionError):
            return False
        if not isinstance(message, dict):
            return False
        if "id" in message:
            with self._lock:
                box = self._waiting.pop(message["id"], None)
            if box is not None:
                box.put(message)
        elif "method" in message:
            self._events.put(message)
        return True

    def _dispatch(self) -> None:
        while (message := self._events.get()) is not None:
            if self._closed or self._on_event is None:
                return
            params = message.get("params")
            try:
                self._on_event(
                    str(message["method"]),
                    params if isinstance(params, dict) else {},
                    message.get("sessionId"),
                )
            except Exception as error:
                self._lose(f"the guard failed: {type(error).__name__}")
                return

    # -- ending -----------------------------------------------------------------------------
    def _lose(self, why: str) -> None:
        with self._lock:
            if self._closed or self._lost:
                return
            self._lost = True
        callback = self._on_lost
        self.close()
        if callback:
            callback(why)

    def expect_end(self) -> None:
        """The other side is about to be ended on purpose: that is no loss."""
        with self._lock:
            self._lost = True

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            waiting, self._waiting = list(self._waiting.values()), {}
        for box in waiting:
            box.put(None)
        self._events.put(None)
        if self._wake:
            os.write(self._wake[1], b"x")
        if self._reader and self._reader is not threading.current_thread():
            self._reader.join(2)
        with self._write:  # nobody is writing to a number that may soon be another file
            for fd in (self.read_fd, self.write_fd, *(self._wake or ())):
                with contextlib.suppress(OSError):
                    os.close(fd)
