"""The agent's way in, over the real socket of a server in this process, and what a start leaves
behind when it fails."""

import os
import threading
import time

import pytest
from orberad.kernel.errors import Refused

import orberad_browser_fill
from orberad_browser_fill import bridge, reconcile
from orberad_browser_fill.handoff import ToolRefused

pytestmark = pytest.mark.e2e


@pytest.fixture
def socket_of(served, monkeypatch, tmp_path):
    """The bridge of the server, with this process taken for the fill agent's."""
    fill = served.start()
    monkeypatch.setattr(
        bridge,
        "admit",
        lambda store, ref, pid, uid, now, _real=bridge.admit: _real(
            store, ref, pid, uid, now=now, above=lambda pid: fill["agent"]
        ),
    )
    state = tmp_path / "socket"
    server = bridge.Bridge(state, served.flow.tool)
    server.start()
    yield served, fill, state
    server.stop()


def test_the_agent_fills_through_the_socket(socket_of):
    served, fill, state = socket_of
    agent = fill["agent"]
    page = bridge.call(state, agent, "snapshot", {})
    first = next(f["ref"] for f in page["data"]["fields"] if f["name"] == "first")
    found = bridge.call(state, agent, "fill", {"ref": first, "use": "applicant:name.first"})
    assert found["value"] == "[applicant:name.first]"
    assert fill["id"] in served.flow.called
    for tool, args, why in (
        ("fill", {"ref": first, "text": "x", "fill": "bf-1"}, "Bad arguments"),
        ("evaluate", {}, "no such tool"),
        ("unlock", {}, "no such tool"),
    ):
        with pytest.raises(Refused, match=why):
            bridge.call(state, agent, tool, args)
    with pytest.raises(Refused, match=bridge.NO_FORM):
        bridge.call(state, "box1/someone", "snapshot", {})
    assert served.requests() == [] and os.path.exists(state / bridge.RUN_FILE)


def test_a_start_that_fails_leaves_no_tab_and_says_why(served, monkeypatch):
    def refuse(spec):
        raise Refused("unsupported", "this harness cannot be started with reading tools only")

    monkeypatch.setattr(served.backend, "start", refuse)
    found = served.act("apps/desk-7/start")
    assert found.status == 502
    assert "Set another kind under [plugins.browser-fill]." in found.json()["error"]
    [fill] = served.flow.store.list_fills("desk-7")
    assert (fill["state"], fill["reason"]) == ("failed", "start_failed")
    assert not served.flow.host.has_tab(fill["tab"])


def test_the_row_field(served):
    rows = [
        {"id": "desk-7", "url": served.source.url},
        {"id": "desk-8", "url": "https://x.example"},
    ]
    assert served.runtime.row_fields(rows) == {
        "desk-7": {"known": True},
        "desk-8": {"known": False},
    }
    fill = served.start()
    assert served.runtime.row_fields(rows)["desk-7"] == {
        "known": True,
        "id": fill["id"],
        "state": "filling",
    }


def test_the_doctor_check(served):
    assert served.runtime.doctor()["status"] == "warn"  # the browser of the tests is hidden


def test_a_stop_while_the_agent_starts_ends_the_agent_too(served, monkeypatch):
    real, killed = served.backend.start, []

    def slow(spec):
        [fill] = served.flow.store.list_fills("desk-7")
        assert served.act(f"fills/{fill['id']}/stop", expect_rev=fill["rev"]).status == 200
        return real(spec)

    monkeypatch.setattr(served.backend, "start", slow)
    monkeypatch.setattr(served.flow, "kill", lambda ref, *a: killed.append(ref))
    served.act("apps/desk-7/start")
    [fill] = served.flow.store.list_fills("desk-7")
    assert (fill["state"], fill["reason"]) == ("failed", "stopped")
    assert killed[-1] == fill["agent"] and fill["agent"]


def test_after_continue_the_page_must_be_read_again(served):
    fid = served.start()["id"]
    tools = served.flow.controller(fid)
    first = next(f["ref"] for f in tools.snapshot()["data"]["fields"] if f["name"] == "first")
    tools.needs_you("other", "")
    rev = served.stored(fid)["rev"]
    assert served.act(f"fills/{fid}/continue", expect_rev=rev).status == 200
    again = served.flow.controller(fid)
    with pytest.raises(ToolRefused, match="snapshot"):
        again.fill_field(first, text="x")
    again.snapshot()
    assert again.fill_field(first, text="x")["value"] == "x"


def test_a_slow_application_does_not_end_the_browser(served, monkeypatch):
    fid = served.start()["id"]
    slow, stop = threading.Event(), threading.Event()
    monkeypatch.setattr(reconcile, "pass_", lambda flow: slow.set() or stop.wait(9))
    worker = threading.Thread(target=served.runtime.run, args=(stop,))
    monkeypatch.setattr(orberad_browser_fill, "PASS_S", 0.1)
    worker.start()
    assert slow.wait(5)
    time.sleep(8)  # more than twice what the heartbeat may be old
    alive = served.flow.host.running() and served.flow.host.has_tab(served.stored(fid)["tab"])
    stop.set()
    worker.join(15)
    assert alive and not worker.is_alive()
