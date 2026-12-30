"""What becomes of a live fill: every rule, over a store on disk with a stand-in for the browser,
the agent's record and the application."""

import logging
from types import SimpleNamespace

import pytest

from orberad_browser_fill import flow, reconcile, rules, settings
from orberad_browser_fill.store import Store

T0 = 1_900_000_000.0


class World:
    def __init__(self, tmp_path) -> None:
        self.now = T0
        self.store = Store(tmp_path, lambda: self.now)
        self.running, self.tabs = True, {"T1"}
        self.locked: list[str] = []
        self.agent: str | None = "working"
        self.row = {"status": "ready"}
        self.sent: list[str] = []
        host = SimpleNamespace(
            running=lambda: self.running,
            has_tab=lambda t: t in self.tabs,
            lock=self.locked.append,
            close_tab=self.tabs.discard,
        )
        client = SimpleNamespace(get=lambda app_id: self.row)
        self.flow = flow.Flow(
            flow.Deps(
                store=self.store,
                host=host,
                settings=lambda: settings.read({}),
                client=lambda: client,
                records=self._record,
                send=lambda ref, text, actor: self.sent.append(text),
                fleet_tools=set,
                agent_dir=tmp_path / "agent",
                clock=SimpleNamespace(now=lambda: self.now, monotonic=lambda: self.now),
                log=logging.getLogger("test.browser-fill"),
            )
        )
        self.fid = self.store.create({"app_id": "desk-7", "site": "office"})["id"]
        self.store.patch(self.fid, tab="T1", agent="box1/fill1")

    def _record(self, ref):
        if self.agent is None:
            raise LookupError(ref)
        return SimpleNamespace(state=self.agent)

    def after(self, seconds: float = 0) -> dict:
        self.now += seconds
        reconcile.pass_(self.flow)
        return self.store.load(self.fid)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_a_working_agent_is_left_alone(world):
    assert world.after(600)["state"] == "filling"


@pytest.mark.parametrize(
    "change,reason",
    [({"running": False}, "browser_stopped"), ({"tabs": set()}, "tab_closed")],
)
def test_without_its_browser_or_tab_a_fill_has_failed(world, change, reason):
    for key, value in change.items():
        setattr(world, key, value)
    fill = world.after()
    assert (fill["state"], fill["reason"]) == ("failed", reason)


def test_an_application_that_says_applied_ends_the_fill(world):
    world.row = {"status": "interview"}
    fill = world.after()
    assert fill["state"] == "submitted" and world.locked == ["T1"] and world.tabs == set()
    assert fill["events"][-1]["text"] == "The application says it is applied"


def test_applied_also_ends_a_fill_the_agent_still_works_on(world):
    assert world.store.load(world.fid)["state"] == "filling"
    world.row["status"] = "applied"
    assert world.after()["state"] == "submitted"


def test_a_fill_nobody_looks_at_expires(world):
    world.store.transition(world.fid, "needs_you", reason="other")
    assert world.after(reconcile.EXPIRE_S - 1)["state"] == "needs_you"
    fill = world.after(2)
    assert (fill["state"], fill["reason"]) == ("failed", "expired") and world.tabs == set()


def test_filling_takes_at_most_45_minutes(world):
    world.after(reconcile.TIMEOUT_S - 1)
    fill = world.after(2)
    assert (fill["state"], fill["reason"]) == ("needs_you", "timeout")


@pytest.mark.parametrize("agent", [None, "dead"])
def test_an_agent_that_is_gone_for_a_minute(world, agent):
    world.agent = agent
    assert world.after()["state"] == "filling"
    assert world.after(reconcile.GONE_S - 1)["state"] == "filling"
    fill = world.after(2)
    assert (fill["state"], fill["reason"]) == ("needs_you", "stopped_without_report")


def test_a_quiet_agent_that_never_called_a_tool_is_nudged_once(world):
    world.agent = "idle"
    world.after()
    world.after(reconcile.NUDGE_S + 1)
    assert world.sent == [rules.NUDGE]
    world.after()
    world.after(reconcile.NUDGE_S + 1)
    assert world.sent == [rules.NUDGE]
    fill = world.after(reconcile.IDLE_S)
    assert (fill["state"], fill["reason"]) == ("needs_you", "stopped_without_report")


@pytest.mark.parametrize("agent", ["done", "idle", "error", "limited"])
def test_an_agent_that_stops_without_a_report(world, agent):
    world.flow.called.add(world.fid)
    world.agent = agent
    world.after()
    assert world.after(reconcile.IDLE_S - 1)["state"] == "filling"
    assert world.after(2)["state"] == "needs_you"
    assert world.sent == []


def test_the_time_of_being_quiet_starts_again_after_work(world):
    world.flow.called.add(world.fid)
    for agent in ("idle", "working", "idle"):
        world.agent = agent
        world.after()
        world.after(reconcile.IDLE_S - 1)
    assert world.store.load(world.fid)["state"] == "filling"


def test_fills_of_an_earlier_server_have_failed(world):
    reconcile.after_start(world.flow)
    fill = world.store.load(world.fid)
    assert (fill["state"], fill["reason"]) == ("failed", "browser_stopped")


@pytest.mark.parametrize(
    "state,kind,expected,reason",
    [
        ("filling", "submit", "needs_you", "guard_blocked"),
        ("filling", "blocked", "needs_you", "guard_blocked"),
        ("needs_review", "submit", "needs_review", None),
        ("needs_you", "sent", "needs_you", "captcha"),
    ],
)
def test_what_the_guard_reports(world, state, kind, expected, reason):
    if state != "filling":
        reason_given = "captcha" if state == "needs_you" else None
        world.store.transition(world.fid, state, reason=reason_given)
    world.flow.note("T1", kind, "forms.example.org/desks/7/send")
    fill = world.store.load(world.fid)
    assert fill["state"] == expected and fill["reason"] == (
        reason if state != "needs_review" else None
    )
    assert fill["looks_sent"] is (kind == "sent")
    if state == "needs_review":
        assert fill["events"][-1]["text"].startswith("Locked: nothing was sent.")


def test_a_report_on_another_tab_changes_nothing(world):
    world.flow.note("T9", "sent", "x")
    assert world.store.load(world.fid)["rev"] == 1


def test_the_end_of_the_browser_fails_every_live_fill(world):
    world.flow.gone("lost")
    fill = world.store.load(world.fid)
    assert (fill["state"], fill["reason"]) == ("failed", "browser_stopped")
