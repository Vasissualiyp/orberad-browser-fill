"""Once every few seconds: what became of each live fill. One rule a fill, the first that fits."""

from __future__ import annotations

from typing import Any

from orberad.model.types import Actor

from orberad_browser_fill import rules
from orberad_browser_fill.flow import APPLIED, Flow
from orberad_browser_fill.record import FillError

IDLE_S = 120
GONE_S = 60
NUDGE_S = 20
TIMEOUT_S = 45 * 60
EXPIRE_S = 7 * 86400
QUIET = ("done", "idle")
STOPPED = ("done", "idle", "error", "limited")
ACTOR = Actor("plugin:browser-fill", human=False)


def _applied(flow: Flow, fill: dict) -> bool:
    try:
        row = flow.deps.client().get(fill["app_id"])
    except Exception:
        return False
    return row.get("status") in APPLIED or bool(row.get("applied_at"))


def _since(flow: Flow, fid: str, word: str) -> float:
    """For how long the agent has been seen like this."""
    now = flow.deps.clock.now()
    seen = flow.watch.get(fid)
    if seen is None or seen[0] != word:
        flow.watch[fid] = seen = (word, now)
    return now - seen[1]


def _stuck(flow: Flow, fid: str, detail: str = "") -> None:
    flow.store.transition(fid, "needs_you", reason="stopped_without_report", detail=detail)


def _filling(flow: Flow, fill: dict) -> None:
    fid = fill["id"]
    if flow.deps.clock.now() - fill["since"] >= TIMEOUT_S:
        flow.store.transition(fid, "needs_you", reason="timeout")
        return
    record = flow.record(fill.get("agent"))
    word = "dead" if record is None else record.state
    seen = _since(flow, fid, word)
    if word == "dead":
        if seen >= GONE_S:
            _stuck(flow, fid, "the agent is gone")
        return
    quiet = word in QUIET and seen >= NUDGE_S
    if quiet and fid not in flow.called and not fill.get("nudges"):
        flow.store.patch(fid, nudges=1)
        flow.deps.send(fill["agent"], rules.NUDGE, actor=ACTOR)
        flow.watch.pop(fid, None)
        return
    if word in STOPPED and seen >= IDLE_S:
        _stuck(flow, fid)


def one(flow: Flow, fill: dict) -> None:
    fid, state = fill["id"], fill["state"]
    now = flow.deps.clock.now()
    if state == "filling" and not fill.get("tab"):
        return  # it is being started
    if not flow.host.running():
        flow.store.transition(fid, "failed", reason="browser_stopped")
    elif not flow.host.has_tab(fill.get("tab") or ""):
        flow.store.transition(fid, "failed", reason="tab_closed")
    elif _applied(flow, fill):
        flow._close(fid)
        flow.store.transition(
            fid,
            "submitted",
            applied=True,
            event=("submitted", "The application says it is applied"),
        )
    elif state != "filling" and now - fill["updated"] >= EXPIRE_S:
        flow._close(fid)
        flow.store.transition(fid, "failed", reason="expired")
    elif state == "filling":
        _filling(flow, fill)


def pass_(flow: Flow) -> None:
    for fill in flow.live():
        try:
            one(flow, fill)
        except FillError:
            continue  # it changed meanwhile
        except Exception as error:
            flow.log.warning(
                "browser-fill: fill %s could not be checked: %s", fill["id"], type(error).__name__
            )


def after_start(flow: Flow) -> None:
    """Fills of an earlier server have no browser any more."""
    for fill in flow.live():
        try:
            flow.store.transition(fill["id"], "failed", reason="browser_stopped")
        except FillError:
            continue


def gc(flow: Flow) -> Any:
    return flow.store.gc()
