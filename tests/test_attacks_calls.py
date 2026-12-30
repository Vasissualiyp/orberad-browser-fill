"""Calls set up by a page (WebRTC, WebTransport) pass no request interception. Their constructors
are taken away before the first script of every page, frame and worker: here a page looks for them
in every place a script can stand, with a listener that hears each datagram and connection."""

import socket
import time

import pytest

from test_attacks import SETTLE, script

pytestmark = pytest.mark.e2e

PLACES = {
    "page",
    "blank frame",
    "frame in a frame",
    "srcdoc",
    "blob frame",
    "data frame",
    "sandboxed frame",
    "javascript frame",
    "written frame",
    "srcdoc before it loads",
    "srcdoc after it loads",
    "worker",
    "nested worker",
    "module worker",
    "worklet",
}


@pytest.fixture
def ears():
    """(where to call, what was heard) on loopback, over UDP and TCP."""
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp,
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp,
    ):
        udp.bind(("127.0.0.1", 0))
        tcp.bind(("127.0.0.1", 0))
        tcp.listen()
        for ear in (udp, tcp):
            ear.setblocking(False)

        def heard() -> list[str]:
            out = []
            for name, listen in (("udp", lambda: udp.recvfrom(2048)), ("tcp", tcp.accept)):
                try:
                    listen()
                except BlockingIOError:
                    continue
                out.append(name)
            return out

        yield f"{udp.getsockname()[1]},{tcp.getsockname()[1]}", heard


def ran(browsing, driver) -> set[str]:
    """The places whose script has run; all of them within some seconds."""
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        got = set(script(browsing, driver, "ran"))
        if got >= PLACES:
            break
        time.sleep(0.2)
    return got


def test_no_place_of_a_page_can_set_up_a_call(browsing, ears):
    where, heard = ears
    _, d = browsing.open(f"rtc.html#{where}")
    assert ran(browsing, d) == PLACES
    time.sleep(SETTLE)
    assert script(browsing, d, "found") == []
    assert heard() == []


def test_the_page_would_call_without_the_script(browsing, ears, monkeypatch):
    """The attack is a real one: with nothing taken away the listeners hear it."""
    from orberad_browser_fill import guard

    monkeypatch.setattr(guard, "calls_source", lambda: "0")
    where, heard = ears
    _, d = browsing.open(f"rtc.html#{where}")
    assert ran(browsing, d) == PLACES
    time.sleep(SETTLE)
    found = script(browsing, d, "found")
    assert {"page RTCPeerConnection", "worker WebTransport"} <= set(found)
    assert heard() != []


def test_an_unlocked_window_has_no_calls_either(browsing, ears):
    where, heard = ears
    target, d = browsing.open("submit.html")
    browsing.host.unlock(target, 60)
    d.navigate(browsing.form.url + f"rtc.html#{where}")
    assert ran(browsing, d) == PLACES
    assert script(browsing, d, "found") == [] and heard() == []
