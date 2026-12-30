"""The socket between a tool process and the server: who may, over a real socket."""

import json
import os
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from orberad.kernel.errors import Refused

from orberad_browser_fill import bridge
from orberad_browser_fill.store import Store

REF = "box1/fill1"
NOW = 1_900_000_000.0


def made(tmp_path, agent=REF, state="filling"):
    store = Store(tmp_path / "store", lambda: NOW)
    fid = store.create({"app_id": "desk-7", "site": "office"})["id"]
    if agent:
        store.patch(fid, agent=agent)
    if state != "filling":
        store.transition(fid, state, reason="other")
    return store, fid


def admit(store, ref=REF, *, uid=None, above=REF, proc="/proc"):
    uid = os.getuid() if uid is None else uid
    return bridge.admit(
        store, ref, 4321, uid, now=lambda: NOW, above=lambda pid: above, proc=Path(proc)
    )


def test_the_fills_own_agent_is_admitted(tmp_path):
    store, fid = made(tmp_path)
    assert admit(store) == fid


@pytest.mark.parametrize(
    "ref,extra",
    [
        ("box1/other", {"above": "box1/other"}),  # another agent, under its own pane
        (REF, {"above": "box1/other"}),  # it says it is the fill's agent
        (REF, {"above": None}),  # a process under no agent's pane
        ("", {"above": ""}),
        (REF, {"uid": 12345}),
    ],
)
def test_anyone_else_gets_one_answer(tmp_path, ref, extra):
    store, _ = made(tmp_path)
    with pytest.raises(Refused, match=bridge.NO_FORM):
        admit(store, ref, **extra)


def test_without_proc_the_pane_is_not_asked(tmp_path):
    store, fid = made(tmp_path)
    assert admit(store, above=None, proc="/nonexistent") == fid


def test_a_duplicate_of_the_agent_gets_nothing(tmp_path):
    store, _ = made(tmp_path)
    with pytest.raises(Refused, match=bridge.NO_FORM):
        admit(store, "box1/fill1-copy", above="box1/fill1-copy")


def test_outside_filling_the_agent_is_told_to_stop(tmp_path):
    store, _ = made(tmp_path, state="needs_you")
    with pytest.raises(Refused, match=r"needs_you\. End your turn"):
        admit(store)


def test_an_agent_quicker_than_the_server_waits_for_its_ref(tmp_path, monkeypatch):
    store, fid = made(tmp_path, agent=None)
    monkeypatch.setattr(bridge.time, "sleep", lambda s: store.patch(fid, agent=REF))
    assert admit(store) == fid


def test_a_new_fill_without_a_ref_admits_nobody_in_the_end(tmp_path, monkeypatch):
    store, _ = made(tmp_path, agent=None)
    monkeypatch.setattr(bridge, "WAIT_S", 0.05)
    with pytest.raises(Refused, match=bridge.NO_FORM):
        admit(store)


@pytest.fixture
def served(tmp_path):
    seen: list = []

    def handle(ref, pid, uid, tool, args):
        seen.append((ref, pid, uid, tool, args))
        if tool == "needs_you":
            raise Refused("bad_request", "This fill is failed. End your turn.")
        if tool == "press":
            raise KeyError("alice@example.com")
        return {"ok": True}

    server = bridge.Bridge(tmp_path / "state", handle)
    server.start()
    yield server, tmp_path / "state", seen
    server.stop()


def test_a_request_reaches_the_server_with_the_peers_process(served):
    server, state, seen = served
    assert bridge.call(state, REF, "snapshot", {}) == {"ok": True}
    assert seen == [(REF, os.getpid(), os.getuid(), "snapshot", {})]
    assert stat.S_IMODE(os.stat(server.path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(server.folder).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(state / bridge.RUN_FILE).st_mode) == 0o600


def test_the_process_that_connects_is_the_one_that_is_checked(served):
    _, state, seen = served
    code = (
        "import sys, pathlib; from orberad_browser_fill import bridge; "
        "bridge.call(pathlib.Path(sys.argv[1]), 'box1/fill1', 'snapshot', {})"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    child = subprocess.Popen([sys.executable, "-c", code, str(state)], env=env)
    assert child.wait(30) == 0
    assert seen[-1][1] == child.pid


def test_refusals_and_failures_come_back_without_their_cause(served):
    _, state, _ = served
    with pytest.raises(Refused, match="End your turn"):
        bridge.call(state, REF, "needs_you", {})
    with pytest.raises(Refused) as failed:
        bridge.call(state, REF, "press", {})
    assert str(failed.value) == "The tool failed."


def test_no_server(served, tmp_path):
    server, state, _ = served
    folder = server.folder
    server.stop()
    assert not folder.exists() and not (state / bridge.RUN_FILE).exists()
    with pytest.raises(Refused, match="web server does not run"):
        bridge.call(state, REF, "snapshot", {})


@pytest.mark.parametrize("junk", [b"{", b"[]", b'{"v":2}', b'{"v":1,"ref":"a"}', b"[" * 90000])
def test_junk_is_a_bad_request(served, junk):
    server, _, seen = served
    with socket.socket(socket.AF_UNIX) as conn:
        conn.connect(str(server.path))
        conn.sendall(junk + b"\n")
        assert json.loads(conn.makefile().readline()) == {"error": "Bad request."}
    assert seen == []


def test_a_request_of_more_than_a_megabyte_is_not_sent(served):
    _, state, seen = served
    with pytest.raises(Refused, match="too long"):
        bridge.call(state, REF, "fill", {"text": "x" * bridge.MAX_REQUEST})
    assert seen == []
