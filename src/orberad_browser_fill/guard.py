"""The submit guard: inside the server, the only client of the browser. Every page and frame is
paused before its first script, gets request interception and the lock script, and only then runs.
`policy.decide` decides each request. A new window of a locked tab is closed before it runs. Any
failure here ends the browser (`cdp.Conn` reports it as a loss)."""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from orberad_browser_fill import cdp, policy
from orberad_browser_fill.driver import WORLD, calls_source, lock_source
from orberad_browser_fill.sites import Site, split

HEARTBEAT_S = 1.0
GUARD_FRESH = 3.0
READY_S = 10.0
NEVER_RESUMED = ("shared_worker", "service_worker")
BINDING = "__orberadBlocked"
log = logging.getLogger("orberad.browser-fill")


@dataclass
class Tab:
    target: str
    session: str
    site: Site | None = None
    start_url: str = ""
    unlocked_until: float = 0.0
    parent: str = ""
    ready: bool = False
    typed: set = field(default_factory=set)


@dataclass
class Session:
    tab: str  # target id of the tab it belongs to
    script: str = ""  # id of the lock script, "" while unlocked
    doomed: bool = False  # a window being closed: nothing it asks for leaves
    worlds: set = field(default_factory=set)  # execution contexts of the helper's world


AUTO_ATTACH = {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True}


def label(url: str) -> str:
    """Host and path, never a query, capped."""
    parts = split(url)
    if parts is None:
        return ""
    return ((parts.hostname or "") + (parts.path or ""))[:120]


class Guard:
    def __init__(
        self,
        conn: cdp.Conn,
        *,
        now: Callable[[], float],
        note: Callable[[str, str, str], None],
    ) -> None:
        self.conn, self._now, self._note = conn, now, note
        self.tabs: dict[str, Tab] = {}
        self.sessions: dict[str, Session] = {}
        self.beat = 0.0  # monotonic

    # -- the state of the browser -----------------------------------------------------------
    def setup(self) -> None:
        self.conn.call("Target.setDiscoverTargets", {"discover": True})
        self.conn.call("Target.setAutoAttach", AUTO_ATTACH)
        self.conn.call("Browser.setDownloadBehavior", {"behavior": "deny"})
        self.beat = time.monotonic()

    def tick(self) -> None:
        self.conn.call("Browser.getVersion", timeout=GUARD_FRESH)
        self.beat = time.monotonic()

    def ready(self, target: str) -> bool:
        tab = self.tabs.get(target)
        return bool(tab and tab.ready) and time.monotonic() - self.beat < GUARD_FRESH

    def unlocked(self, tab: Tab | None) -> bool:
        return tab is not None and tab.unlocked_until > self._now()

    def _sessions_of(self, target: str) -> list[tuple[str, Session]]:
        return [(sid, s) for sid, s in list(self.sessions.items()) if s.tab == target]

    # -- the lock ---------------------------------------------------------------------------
    def _add_script(self, sid: str, session: Session) -> None:
        params = {"source": lock_source(), "worldName": WORLD, "runImmediately": True}
        made = self.conn.call("Page.addScriptToEvaluateOnNewDocument", params, session=sid)
        session.script = str(made.get("identifier") or "")

    def _set_lock(self, sid: str, session: Session, on: bool) -> None:
        expression = (
            f"window.__orberadLock && (window.__orberadLock.on = {'true' if on else 'false'})"
        )
        for context in list(session.worlds):
            # a context of a document that is gone answers with an error: nothing to lock there
            self.conn.post(
                "Runtime.evaluate", {"expression": expression, "contextId": context}, session=sid
            )

    def unlock(self, target: str, until: float) -> None:
        tab = self.tabs[target]
        tab.unlocked_until = until
        for sid, session in self._sessions_of(target):
            if session.script:
                params = {"identifier": session.script}
                self.conn.call("Page.removeScriptToEvaluateOnNewDocument", params, session=sid)
                session.script = ""
            self._set_lock(sid, session, False)

    def lock(self, target: str) -> None:
        tab = self.tabs.get(target)
        if tab is None:
            return
        tab.unlocked_until = 0.0  # first: from here on the requests are refused again
        for sid, session in self._sessions_of(target):
            if not session.script:
                self._add_script(sid, session)
            self._set_lock(sid, session, True)

    # -- events -----------------------------------------------------------------------------
    def on_event(self, method: str, params: dict, session: str | None) -> None:
        if method == "Fetch.requestPaused":
            self._paused(params, session)
        elif method == "Target.attachedToTarget":
            self._attached(params, session)
        elif method == "Target.detachedFromTarget":
            self._detached(str(params.get("sessionId") or ""))
        elif method == "Page.javascriptDialogOpening":
            self._dialog(params, session)
        elif method == "Target.targetDestroyed":
            self.tabs.pop(str(params.get("targetId") or ""), None)
        elif method.startswith("Runtime."):
            self._runtime(method, params, session)

    def _runtime(self, method: str, params: dict, session: str | None) -> None:
        known = self.sessions.get(session or "")
        if known is None:
            return
        if method == "Runtime.executionContextCreated":
            context = params.get("context") or {}
            if context.get("name") == WORLD:
                known.worlds.add(context.get("id"))
                if not self.unlocked(self.tabs.get(known.tab)):
                    self._set_lock(session, known, True)
        elif method == "Runtime.executionContextDestroyed":
            known.worlds.discard(params.get("executionContextId"))
        elif method == "Runtime.executionContextsCleared":
            known.worlds.clear()
        elif method == "Runtime.bindingCalled" and params.get("name") == BINDING:
            self._note(known.tab, "blocked", "submit")

    def _dialog(self, params: dict, session: str | None) -> None:
        """A page that asks something stands still, and every tool with it. While it is locked a
        notice is closed, a question is answered with no, and leaving the page is allowed. In an
        unlocked window the person answers."""
        known = self.sessions.get(session or "")
        if known is None or self.unlocked(self.tabs.get(known.tab)):
            return
        answer = {"accept": params.get("type") == "beforeunload"}
        self.conn.post("Page.handleJavaScriptDialog", answer, session=session)

    def _detached(self, sid: str) -> None:
        gone = self.sessions.pop(sid, None)
        if gone and (tab := self.tabs.get(gone.tab)) and tab.session == sid:
            self.tabs.pop(gone.tab, None)

    def _close(self, target: str) -> None:
        self.conn.post("Target.closeTarget", {"targetId": target})

    def _refuse(self, sid: str, target: str) -> None:
        """Close a new window of a locked tab. The page that opened it waits until the window has
        run, so it is let run, with every request of it held and failed."""
        self.sessions[sid] = Session("", doomed=True)
        try:
            self.conn.call("Fetch.enable", {"patterns": [{"urlPattern": "*"}]}, session=sid)
        except cdp.CdpError:
            return self._close(target)  # never resumed without interception
        self._resume(sid)
        return self._close(target)

    def _resume(self, sid: str) -> None:
        self.conn.post("Runtime.runIfWaitingForDebugger", {}, session=sid)

    def _attached(self, params: dict, parent_session: str | None) -> None:
        sid = str(params.get("sessionId") or "")
        info = params.get("targetInfo") or {}
        kind, target = info.get("type"), str(info.get("targetId") or "")
        if not sid or not target:
            return
        if kind in NEVER_RESUMED:
            return self._close(target)
        if kind == "worker":
            return self._worker(sid)
        if kind not in ("page", "iframe"):
            return self._resume(sid)
        owner = self.sessions.get(parent_session or "")
        if kind == "iframe":
            if owner is None:
                return self._close(target)  # a frame of nobody stays paused
            if params.get("waitingForDebugger") is False and not self.unlocked(
                self.tabs.get(owner.tab)
            ):
                # it ran unguarded: better no browser than one that lets this pass
                raise cdp.CdpError("a frame ran before it was guarded")
            return self._follow(sid, Session(owner.tab), target)
        if target in self.tabs:
            return None  # attached twice: set up once
        tab = Tab(target, sid)
        opener = self.tabs.get(str(info.get("openerId") or ""))
        if info.get("openerId"):
            if not self.unlocked(opener):
                return self._refuse(sid, target)
            tab.parent, tab.site, tab.start_url = opener.target, opener.site, opener.start_url
            tab.unlocked_until = opener.unlocked_until
        self.tabs[target] = tab
        return self._follow(sid, Session(target), target)

    def _worker(self, sid: str) -> None:
        """A dedicated worker: its requests pass through the page's session, but calls do not, so
        they are taken away first, from the workers it starts too. Where that fails it never
        runs."""
        try:
            self.conn.call("Target.setAutoAttach", AUTO_ATTACH, session=sid, timeout=GUARD_FRESH)
            answer = self.conn.call(
                "Runtime.evaluate",
                {"expression": calls_source()},
                session=sid,
                timeout=GUARD_FRESH,
            )
        except cdp.CdpError as error:
            log.info("browser-fill: a worker stays asleep: %s", error)
            return
        if not answer.get("exceptionDetails"):
            self._resume(sid)

    def _follow(self, sid: str, session: Session, target: str) -> None:
        """Set the lock and the interception on a paused page or frame, then let it run."""
        self.sessions[sid] = session
        tab = self.tabs.get(session.tab)
        try:
            self.conn.call("Fetch.enable", {"patterns": [{"urlPattern": "*"}]}, session=sid)
            self.conn.call("Target.setAutoAttach", AUTO_ATTACH, session=sid)
            self.conn.call("Page.enable", session=sid)
            self.conn.call("Runtime.enable", session=sid)
            self.conn.call(
                "Runtime.addBinding",
                {"name": BINDING, "executionContextName": WORLD},
                session=sid,
            )
            self.conn.call(  # in the page's own world, and there for good
                "Page.addScriptToEvaluateOnNewDocument",
                {"source": calls_source(), "runImmediately": True},
                session=sid,
            )
            if not self.unlocked(tab):
                self._add_script(sid, session)
        except cdp.CdpError as error:
            log.warning("browser-fill: a page could not be guarded and is closed: %s", error)
            self.sessions.pop(sid, None)
            if tab and tab.session == sid:
                self.tabs.pop(tab.target, None)
            return self._close(target)
        self._resume(sid)
        if tab and tab.session == sid:
            tab.ready = True
        return None

    def _paused(self, params: dict, session: str | None) -> None:
        request_id = params.get("requestId")
        try:
            allow = self._decide(params, session)
            answer = {"requestId": request_id}
            if allow:
                self.conn.post("Fetch.continueRequest", answer, session=session)
            else:
                # an aborted page load leaves the page and what is filled in where it is
                page = params.get("resourceType") == "Document"
                answer["errorReason"] = "Aborted" if page else "BlockedByClient"
                self.conn.post("Fetch.failRequest", answer, session=session)
        except Exception:
            answer = {"requestId": request_id, "errorReason": "BlockedByClient"}
            with contextlib.suppress(Exception):
                self.conn.post("Fetch.failRequest", answer, session=session)
            raise

    def _decide(self, params: dict, session: str | None) -> bool:
        request = params.get("request") or {}
        frame = str(params.get("frameId") or "")
        known = self.sessions.get(session or "")
        if known and known.doomed:
            return False
        tab = self.tabs.get(known.tab if known else frame)
        method, url = str(request.get("method") or "GET"), str(request.get("url") or "")
        resource = str(params.get("resourceType") or "")
        headers: dict[str, Any] = request.get("headers") or {}
        if tab is None or tab.site is None:
            return False  # a page nobody opened for a fill asks for nothing
        unlocked = self.unlocked(tab)
        verdict = policy.decide(
            method,
            url,
            resource=resource,
            main_frame=frame == tab.target,
            headers=headers,
            site=tab.site,
            start_url=tab.start_url,
            typed=tab.typed,
            unlocked=unlocked,
            body=bool(request.get("hasPostData")),
        )
        if verdict.allow and unlocked and policy.looks_sent(method, url, resource, tab.site):
            self._note(tab.parent or tab.target, "sent", label(url))
        elif verdict.kind == policy.SUBMIT:
            self._note(tab.parent or tab.target, "submit", label(url))
        return verdict.allow
