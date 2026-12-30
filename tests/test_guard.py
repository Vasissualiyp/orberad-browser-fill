"""The guard over a fake connection: which targets are followed, closed or left paused, the order
of the calls on a paused page, what a request gets, the lock, and failing closed."""

import pytest

from fakebrowser import FakeConn
from orberad_browser_fill import cdp
from orberad_browser_fill import guard as g
from sample import FORM, office

T0 = 1_900_000_000.0


class Made:
    def __init__(self, handler=None) -> None:
        self.clock = [T0]
        self.notes: list = []
        self.conn = FakeConn(handler)
        self.guard = g.Guard(
            self.conn, now=lambda: self.clock[0], note=lambda *n: self.notes.append(n)
        )

    def attach(self, sid, target, kind="page", parent=None, **info):
        params = {"sessionId": sid, "targetInfo": {"targetId": target, "type": kind, **info}}
        self.guard.on_event("Target.attachedToTarget", params, parent)

    def fill_tab(self, sid="S1", target="T1"):
        self.attach(sid, target)
        tab = self.guard.tabs[target]
        tab.site, tab.start_url = office(), FORM
        return tab

    def pause(self, url, method="GET", session="S1", resource="XHR", frame="T1", headers=None):
        self.conn.calls.clear()
        params = {
            "requestId": "R1",
            "frameId": frame,
            "resourceType": resource,
            "request": {"method": method, "url": url, "headers": headers or {}},
        }
        self.guard.on_event("Fetch.requestPaused", params, session)
        [(method, params, used)] = self.conn.calls
        assert used == session
        return method.removeprefix("Fetch.").removesuffix("Request")


def test_setup_attaches_paused_and_denies_downloads():
    made = Made()
    made.guard.setup()
    assert made.conn.calls == [
        ("Target.setDiscoverTargets", {"discover": True}, None),
        (
            "Target.setAutoAttach",
            {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True},
            None,
        ),
        ("Browser.setDownloadBehavior", {"behavior": "deny"}, None),
    ]


def test_a_page_is_intercepted_and_locked_before_it_runs():
    made = Made()
    made.attach("S1", "T1")
    assert [c[0] for c in made.conn.calls] == [
        "Fetch.enable",
        "Target.setAutoAttach",
        "Page.enable",
        "Runtime.enable",
        "Runtime.addBinding",
        "Page.addScriptToEvaluateOnNewDocument",
        "Page.addScriptToEvaluateOnNewDocument",
        "Runtime.runIfWaitingForDebugger",
    ]
    assert made.conn.of("Fetch.enable")[0][1] == {"patterns": [{"urlPattern": "*"}]}
    calls, lock = [c[1] for c in made.conn.of("Page.addScriptToEvaluateOnNewDocument")]
    assert "worldName" not in calls and "RTCPeerConnection" in calls["source"]
    assert lock["worldName"] == "orberad-fill"
    assert made.guard.tabs["T1"].ready
    made.conn.calls.clear()
    made.attach("S1b", "T1")
    assert made.conn.calls == []  # attached twice: set up once


@pytest.mark.parametrize(
    "step", ["Fetch.enable", "Page.enable", "Page.addScriptToEvaluateOnNewDocument"]
)
def test_a_page_that_cannot_be_guarded_is_closed_and_never_resumed(step):
    def broken(method, params, session):
        if method == step:
            raise cdp.CdpError("no")
        return None

    made = Made(broken)
    made.attach("S1", "T1")
    assert made.conn.of("Target.closeTarget")[0][1] == {"targetId": "T1"}
    assert made.conn.of("Runtime.runIfWaitingForDebugger") == []
    assert made.guard.tabs == {} and made.guard.sessions == {}


@pytest.mark.parametrize(
    "kind,resumed,closed",
    [
        ("shared_worker", False, True),
        ("service_worker", False, True),
        ("worker", True, False),
        ("other", True, False),
    ],
)
def test_other_targets(kind, resumed, closed):
    made = Made()
    made.attach("S9", "W1", kind)
    assert bool(made.conn.of("Runtime.runIfWaitingForDebugger")) is resumed
    assert bool(made.conn.of("Target.closeTarget")) is closed
    assert made.conn.of("Fetch.enable") == [] and made.guard.tabs == {}


@pytest.mark.parametrize("step", ["Target.setAutoAttach", "Runtime.evaluate", "throws"])
def test_a_worker_that_keeps_its_calls_never_runs(step):
    def broken(method, params, session):
        if method == step:
            raise cdp.CdpError("no")
        if method == "Runtime.evaluate" and step == "throws":
            return {"exceptionDetails": {"text": "no"}}
        return None

    made = Made(broken)
    made.attach("S9", "W1", "worker")
    assert made.conn.of("Runtime.runIfWaitingForDebugger") == []


def test_a_question_of_the_page_is_answered_only_while_it_is_locked():
    made = Made()
    made.fill_tab()
    for kind, accept in (("alert", False), ("confirm", False), ("beforeunload", True)):
        made.guard.on_event("Page.javascriptDialogOpening", {"type": kind}, "S1")
        assert made.conn.calls[-1] == ("Page.handleJavaScriptDialog", {"accept": accept}, "S1")
    made.guard.unlock("T1", T0 + 60)
    made.conn.calls.clear()
    made.guard.on_event("Page.javascriptDialogOpening", {"type": "confirm"}, "S1")
    assert made.conn.calls == []  # the person's to answer


def test_a_new_window_of_a_locked_tab_is_closed_and_of_an_unlocked_one_follows_it():
    made = Made()
    made.fill_tab()
    made.attach("S2", "T2", openerId="T1")
    assert made.conn.of("Target.closeTarget")[-1][1] == {"targetId": "T2"}
    assert "T2" not in made.guard.tabs
    made.guard.unlock("T1", T0 + 60)
    made.conn.calls.clear()
    made.attach("S3", "T3", openerId="T1")
    child = made.guard.tabs["T3"]
    assert (child.parent, child.unlocked_until, child.site.name) == ("T1", T0 + 60, "office")
    [calls] = made.conn.of("Page.addScriptToEvaluateOnNewDocument")
    assert "worldName" not in calls[1]  # no lock, and no calls either


def test_a_window_of_an_unknown_opener_is_closed():
    made = Made()
    made.attach("S2", "T2", openerId="gone")
    assert made.conn.of("Target.closeTarget") and made.guard.tabs == {}


def test_a_frame_belongs_to_the_tab_of_its_parent_session():
    made = Made()
    made.fill_tab()
    made.attach("F1", "frame-1", "iframe", parent="S1")
    assert made.guard.sessions["F1"].tab == "T1"
    assert made.pause(FORM + "send", "POST", session="F1", frame="frame-1") == "fail"
    made.conn.calls.clear()
    made.attach("F2", "frame-2", "iframe", parent="nobody")
    assert made.conn.of("Runtime.runIfWaitingForDebugger") == []


def test_a_frame_that_already_runs_ends_the_browser_of_a_locked_tab():
    made = Made()
    made.fill_tab()
    params = {
        "sessionId": "F1",
        "targetInfo": {"targetId": "frame-1", "type": "iframe"},
        "waitingForDebugger": False,
    }
    with pytest.raises(cdp.CdpError, match="before it was guarded"):
        made.guard.on_event("Target.attachedToTarget", params, "S1")
    made.guard.unlock("T1", T0 + 60)
    made.guard.on_event("Target.attachedToTarget", params, "S1")
    assert made.guard.sessions["F1"].tab == "T1"


def test_requests_of_a_locked_tab():
    made = Made()
    made.fill_tab()
    assert made.pause(FORM, resource="Document") == "continue"
    assert made.pause(FORM + "file", "POST") == "continue"
    assert made.pause("https://elsewhere.example.com/count", "POST") == "fail"
    assert made.conn.calls[0][1]["errorReason"] == "BlockedByClient"
    assert made.notes == []
    assert made.pause(FORM + "send?k=secret", "POST") == "fail"
    assert made.notes == [("T1", "submit", "forms.example.org/desks/7/send")]
    assert made.pause(FORM + "worker.js", headers={"Service-Worker": "script"}) == "fail"


def test_a_page_nobody_opened_for_a_fill_gets_nothing():
    made = Made()
    assert made.pause(FORM, resource="Document", session=None, frame="nobody") == "fail"
    made.attach("S1", "T1")
    assert made.pause(FORM, resource="Document") == "fail"
    assert made.notes == []


def test_a_refused_window_is_let_run_with_every_request_held_and_then_closed():
    made = Made()
    made.fill_tab()
    made.conn.calls.clear()
    made.attach("S2", "T2", openerId="T1")
    assert [(c[0], c[2]) for c in made.conn.calls] == [
        ("Fetch.enable", "S2"),
        ("Runtime.runIfWaitingForDebugger", "S2"),
        ("Target.closeTarget", None),
    ]
    assert made.pause(FORM, session="S2", resource="Document", frame="T2") == "fail"


def test_a_refused_window_that_cannot_be_intercepted_is_never_let_run():
    def broken(method, params, session):
        if method == "Fetch.enable" and session == "S2":
            raise cdp.CdpError("no")
        return None

    made = Made(broken)
    made.fill_tab()
    made.attach("S2", "T2", openerId="T1")
    assert not any(
        c[0] == "Runtime.runIfWaitingForDebugger" and c[2] == "S2" for c in made.conn.calls
    )
    assert made.conn.of("Target.closeTarget")


def test_unlock_takes_the_lock_off_and_lock_puts_it_back():
    made = Made()
    made.fill_tab()
    made.guard.on_event(
        "Runtime.executionContextCreated", {"context": {"id": 5, "name": "orberad-fill"}}, "S1"
    )
    made.conn.calls.clear()
    made.guard.unlock("T1", T0 + 60)
    assert made.conn.of("Page.removeScriptToEvaluateOnNewDocument")
    assert "on = false" in made.conn.of("Runtime.evaluate")[0][1]["expression"]
    assert made.conn.of("Runtime.evaluate")[0][1]["contextId"] == 5
    assert made.pause(FORM + "send", "POST", resource="Document") == "continue"
    assert made.notes == [("T1", "sent", "forms.example.org/desks/7/send")]
    made.clock[0] = T0 + 61
    assert made.pause(FORM + "send", "POST") == "fail"  # run out, even before the lock is set
    made.conn.calls.clear()
    made.guard.lock("T1")
    assert made.conn.of("Page.addScriptToEvaluateOnNewDocument")
    assert "on = true" in made.conn.of("Runtime.evaluate")[0][1]["expression"]
    assert made.guard.tabs["T1"].unlocked_until == 0.0


def test_the_lock_script_reports_and_contexts_come_and_go():
    made = Made()
    made.fill_tab()
    made.guard.on_event("Runtime.bindingCalled", {"name": "__orberadBlocked"}, "S1")
    made.guard.on_event("Runtime.bindingCalled", {"name": "other"}, "S1")
    assert made.notes == [("T1", "blocked", "submit")]
    for context, name in ((1, "orberad-fill"), (2, ""), (3, "orberad-fill")):
        made.guard.on_event(
            "Runtime.executionContextCreated", {"context": {"id": context, "name": name}}, "S1"
        )
    made.guard.on_event("Runtime.executionContextDestroyed", {"executionContextId": 1}, "S1")
    assert made.guard.sessions["S1"].worlds == {3}
    made.guard.on_event("Runtime.executionContextsCleared", {}, "S1")
    assert made.guard.sessions["S1"].worlds == set()


def test_a_tab_that_goes_away_is_forgotten():
    made = Made()
    made.fill_tab()
    made.guard.on_event("Target.detachedFromTarget", {"sessionId": "S1"}, None)
    assert made.guard.tabs == {}
    made.fill_tab("S2", "T2")
    made.guard.on_event("Target.targetDestroyed", {"targetId": "T2"}, None)
    assert made.guard.tabs == {}


def test_ready_needs_a_set_up_tab_and_a_fresh_heartbeat(monkeypatch):
    ticks = [100.0]
    monkeypatch.setattr(g.time, "monotonic", lambda: ticks[0])
    made = Made()
    made.guard.setup()
    assert not made.guard.ready("T1")
    made.fill_tab()
    assert made.guard.ready("T1")
    ticks[0] += g.GUARD_FRESH
    assert not made.guard.ready("T1")
    made.guard.tick()
    assert made.guard.ready("T1") and made.conn.calls[-1][0] == "Browser.getVersion"


def test_an_error_while_deciding_fails_the_request_and_raises(monkeypatch):
    made = Made()
    made.fill_tab()

    def broken(*args, **kwargs):
        raise RuntimeError("classifier")

    monkeypatch.setattr(g.policy, "decide", broken)
    made.conn.calls.clear()
    with pytest.raises(RuntimeError):
        made.pause(FORM)
    assert [c[0] for c in made.conn.calls] == ["Fetch.failRequest"]
