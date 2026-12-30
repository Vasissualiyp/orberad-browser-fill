"""The connection over two pipes: ids, replies matched to their call, events handed on in order,
error replies, time limits, and every way the pipe can fail, reported once."""

import contextlib
import json
import os
import threading
import time

import pytest

from orberad_browser_fill import cdp


class Peer:
    """The browser's ends of the pipes."""

    def __init__(self) -> None:
        to_browser, from_browser = os.pipe(), os.pipe()
        self.inbox, write = to_browser
        read, self.outbox = from_browser
        self.conn = cdp.Conn(read, write, timeout=5)
        self.events: list = []
        self.lost: list[str] = []
        self.buffer = b""

    def start(self, on_event=None):
        self.conn.start(on_event or (lambda *e: self.events.append(e)), self.lost.append)
        return self

    def sent(self) -> dict:
        while b"\0" not in self.buffer:
            self.buffer += os.read(self.inbox, 65536)
        raw, self.buffer = self.buffer.split(b"\0", 1)
        return json.loads(raw)

    def say(self, *messages) -> None:
        for m in messages:
            raw = m if isinstance(m, bytes) else json.dumps(m).encode()
            os.write(self.outbox, raw + b"\0")

    def close(self) -> None:
        self.conn.close()
        for fd in (self.inbox, self.outbox):
            with contextlib.suppress(OSError):
                os.close(fd)


@pytest.fixture
def peer():
    found = Peer()
    yield found
    found.close()


def until(check, seconds=5):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def answering(peer, *replies):
    """Read one command per reply, in a thread, and answer it."""

    def run():
        for reply in replies:
            got = peer.sent()
            peer.say(*reply(got))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def test_calls_are_numbered_and_events_between_replies_are_handed_on(peer):
    peer.start()
    seen = []

    def first(got):
        seen.append(got)
        return [
            {"method": "Page.loaded", "params": {"n": 1}, "sessionId": "S1"},
            {"id": got["id"], "result": {"a": 1}},
        ]

    def second(got):
        seen.append(got)
        return [{"method": "Target.gone"}, {"id": got["id"], "result": {}}]

    thread = answering(peer, first, second)
    assert peer.conn.call("Page.enable") == {"a": 1}
    assert peer.conn.call("Runtime.evaluate", {"expression": "1"}, session="S1") == {}
    thread.join(5)
    assert seen == [
        {"id": 1, "method": "Page.enable", "params": {}},
        {"id": 2, "method": "Runtime.evaluate", "params": {"expression": "1"}, "sessionId": "S1"},
    ]
    until(lambda: len(peer.events) == 2)
    assert peer.events == [("Page.loaded", {"n": 1}, "S1"), ("Target.gone", {}, None)]


def test_an_event_handler_may_call_the_browser(peer):
    got = []

    def on_event(method, params, session):
        got.append(peer.conn.call("B"))

    peer.start(on_event)
    thread = answering(peer, lambda m: [{"id": m["id"], "result": {"b": 2}}])
    peer.say({"method": "E", "params": {}})
    thread.join(5)
    until(lambda: got == [{"b": 2}])


def test_an_error_reply_and_a_time_limit(peer):
    peer.start()
    thread = answering(peer, lambda m: [{"id": m["id"], "error": {"message": "Method not found"}}])
    with pytest.raises(cdp.CdpError, match="Method not found"):
        peer.conn.call("Nope")
    thread.join(5)
    with pytest.raises(cdp.CdpError, match=r"timeout: Page\.enable"):
        peer.conn.call("Page.enable", timeout=0.05)
    assert peer.lost == []


def test_close_refuses_calls_and_is_no_loss(peer):
    peer.start()
    peer.conn.close()
    peer.conn.close()
    with pytest.raises(cdp.CdpError, match="closed"):
        peer.conn.call("Page.enable")
    peer.conn.post("Page.enable")
    assert peer.lost == []


@pytest.mark.parametrize("junk", [b"{not json", b"[1]", b"[" * 100000])
def test_something_unreadable_is_a_loss(peer, junk):
    peer.start()
    peer.say(junk)
    until(lambda: peer.lost)
    assert peer.lost == ["the browser sent something unreadable"]
    with pytest.raises(cdp.CdpError):
        peer.conn.call("Page.enable")


def test_a_message_that_is_too_large_is_a_loss(peer, monkeypatch):
    monkeypatch.setattr(cdp, "MAX_SIZE", 100)
    peer.start()
    os.write(peer.outbox, b"x" * 200)
    until(lambda: peer.lost)
    assert "too large" in peer.lost[0]


def test_the_end_of_the_pipe_is_a_loss_and_fails_what_waits(peer):
    peer.start()
    failed = []

    def call():
        try:
            peer.conn.call("Page.enable")
        except cdp.CdpError as error:
            failed.append(str(error))

    thread = threading.Thread(target=call)
    thread.start()
    peer.sent()
    os.close(peer.outbox)
    thread.join(5)
    until(lambda: peer.lost)
    assert failed == ["cdp connection is closed"] and len(peer.lost) == 1


def test_a_failing_event_handler_is_a_loss(peer):
    def broken(method, params, session):
        raise RuntimeError("boom")

    peer.start(broken)
    peer.say({"method": "E"}, {"method": "E"})
    until(lambda: peer.lost)
    time.sleep(0.05)
    assert peer.lost == ["the guard failed: RuntimeError"]


def test_a_call_from_the_reading_thread_is_refused(peer):
    peer.start()
    with pytest.raises(cdp.CdpError, match="reading thread"):
        real = threading.current_thread
        try:
            threading.current_thread = lambda: peer.conn._reader
            peer.conn.call("Page.enable")
        finally:
            threading.current_thread = real


def test_an_end_on_purpose_is_no_loss(peer):
    peer.start()
    peer.conn.expect_end()
    os.close(peer.outbox)
    time.sleep(0.1)
    assert peer.lost == []


def test_a_browser_that_does_not_read_is_a_loss_and_blocks_nobody(peer, monkeypatch):
    monkeypatch.setattr(cdp, "WRITE_S", 0.3)
    peer.start()
    began = time.monotonic()
    with pytest.raises(cdp.CdpError, match="does not read"):
        peer.conn.call("Page.enable", {"text": "x" * 1_000_000})
    assert time.monotonic() - began < 4 and peer.lost == ["cannot write to the browser"]
