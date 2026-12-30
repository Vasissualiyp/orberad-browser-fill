"""What the person can do with a fill (start, continue, unlock, lock, say it is submitted, stop),
what the browser reports, and the agent's tool calls. Every act of the person arrives through a
route that core has authenticated; nothing here is reachable by the agent but `tool`."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from orberad.kernel import redact
from orberad.kernel.errors import Refused
from orberad.model.actions import StartSpec

from orberad_browser_fill import agentdir, applicant, bridge, policy, rules, settings, sites, tools
from orberad_browser_fill.controller import Controller
from orberad_browser_fill.gates import Memory
from orberad_browser_fill.handoff import ToolRefused
from orberad_browser_fill.record import LIVE, FillError, detail
from orberad_browser_fill.settings import HostError, Settings
from orberad_browser_fill.store import Store

UNLOCK_S = 900
CLIENT_SERVICE = "job-applications.client"
UNKNOWN_SITE = "This plugin does not know this form. Fill it in by hand."
READ_ONLY_HINT = " Set another kind under [plugins.browser-fill]."
AGENT_GONE = "The agent has ended. Stop this fill and start again."
NOTE_REFUSED = "Never write a password or a code in the note."
APPLIED = ("applied", "interview", "offer")
MARKED = "The application is marked as applied."
MARK_YOURSELF = "Mark the application yourself: "


@dataclass
class Deps:
    """What the flow is built from; `__init__` fills it from the booted server."""

    store: Store
    host: Any
    settings: Callable[[], Settings]
    client: Callable[[], Any]
    records: Callable[[str], Any]  # ref -> record, raising when there is none
    send: Callable[..., Any]  # send(ref, text, actor=)
    fleet_tools: Callable[[], set[str]]
    agent_dir: Any
    clock: Any
    log: Any


class Flow:
    def __init__(self, deps: Deps) -> None:
        self.deps = deps
        self.store, self.host, self.log = deps.store, deps.host, deps.log
        self.memory: dict[str, Memory] = {}
        self.called: set[str] = set()  # fills whose agent has called a tool
        self.watch: dict[str, tuple[str, float]] = {}  # what reconcile saw of an agent, and when
        self._busy: dict[str, threading.Lock] = {}
        self._starting = threading.Lock()

    # -- reading ----------------------------------------------------------------------------
    def live(self) -> list[dict]:
        return self.store.list_fills(live_only=True)

    def record(self, ref: str | None) -> Any:
        if not ref:
            return None
        try:
            return self.deps.records(ref)
        except Exception:
            return None

    def detail(self, fill: dict) -> dict:
        record = self.record(fill.get("agent"))
        out = detail(fill, agent_state=record.state if record else None)
        if (fill.get("unlocked_until") or 0) <= self.deps.clock.now():
            out["unlocked_until"] = None
        return out

    def app(self, app_id: str) -> dict:
        try:
            return self.deps.client().get(app_id)
        except Exception as error:
            if getattr(error, "status", 502) == 404:
                raise FillError(404, "not_found", "There is no such application.") from None
            raise FillError(502, "browser", "The application cannot be read now.") from None

    def status(self) -> dict:
        s = self.deps.settings()
        found = settings.problems(s, self.host.which)
        return {
            "ready": not settings.blocking(found),
            "problems": found + [p for p in self._out_of_reach(s) if p not in found],
            "running": self.host.running(),
            "display": self.host.mode(),
            "view": self.host.view() is not None,
            "live": len(self.live()),
        }

    def view(self) -> dict:
        found = self.host.view()
        if found is None:
            raise FillError(409, "off", "The remote view is off.")
        return found

    # -- starting ---------------------------------------------------------------------------
    def _target(self, app_id: str, url: str | None) -> tuple[dict, str, Any]:
        row = self.app(app_id)
        client = self.deps.client()
        if not client.is_live(row):
            raise FillError(409, "state", "This application is closed or already sent.")
        address = url or row.get("url") or ""
        site = sites.find(self.deps.settings().sites, address)
        if site is None:
            raise FillError(409, "unknown_site", UNKNOWN_SITE)
        return row, address, site

    def _free(self, app_id: str) -> None:
        for fill in self.live():
            if fill["state"] == "filling" or fill["app_id"] == app_id:
                raise FillError(409, "busy", "A fill is already running. Wait or stop it.")

    def _kind(self, backend: Any) -> str:
        """The configured kind, else core's default."""
        return self.deps.settings().kind or str(
            backend.start_options().defaults.get("kind") or "claude"
        )

    def preview(self, app_id: str, url: str | None, backend: Any) -> dict:
        s = self.deps.settings()
        problems = settings.blocking(settings.problems(s, self.host.which))
        out = {"site": "", "page": "", "kind": self._kind(backend), "model": s.model, "files": []}
        try:
            _, address, site = self._target(app_id, url)
            out["site"], out["page"] = site.name, policy.page_label(address) or ""
            found = self.deps.client().files(app_id, roles=("resume", "letter", "other"))
            out["files"] = [str(f.get("name") or "")[:120] for f in found[:30]]
            self._free(app_id)
        except FillError as error:
            problems.append(str(error))
        out["problems"], out["warnings"] = problems, self._out_of_reach(s)
        return out

    def _out_of_reach(self, s: Any) -> list[str]:
        return settings.out_of_reach(s, self.host.mode() == "own", self.host.which)

    def start(self, app_id: str, url: str | None, actor: Any, backend: Any) -> dict:
        with self._starting:
            _, address, site = self._target(app_id, url)
            self._free(app_id)
            s = self.deps.settings()
            try:
                applicant.load(s.applicant_file)
                self.host.ensure()
            except (applicant.ApplicantError, HostError) as error:
                raise FillError(409, "not_ready", str(error)) from None
            first = policy.start_url(address, site)
            fill = self.store.create(
                {
                    "app_id": app_id,
                    "site": site.name,
                    "start_url": first,
                    "kind": self._kind(backend),
                    "model": s.model,
                }
            )
            return self._open(fill, site, actor, backend)

    def _open(self, fill: dict, site: Any, actor: Any, backend: Any) -> dict:
        fid, app_id = fill["id"], fill["app_id"]
        try:
            target = self.host.open_tab(fill["start_url"], site)
            self.store.patch(fid, tab=target)
            if self.store.load(fid)["state"] != "filling":
                raise FillError(409, "state", "it was stopped")
            agentdir.prepare(self.deps.agent_dir, self.deps.fleet_tools())
            card = backend.start(
                StartSpec(
                    kind=fill["kind"],
                    cwd=str(self.deps.agent_dir),
                    actor=actor,
                    prompt=rules.prompt(app_id),
                    model=fill["model"] or None,
                    origin="browser-fill",
                    refs={"job-applications": app_id},
                    tools="read",
                )
            )
        except Exception as error:
            text = redact.text(str(error))[:200]
            if "reading tools only" in text:
                text += "." + READ_ONLY_HINT
            self._close(fid)
            with contextlib.suppress(FillError):  # stopped meanwhile: that is its reason
                self.store.transition(fid, "failed", reason="start_failed", detail=text)
            raise FillError(502, "browser", f"The fill did not start: {text}") from None
        self.store.patch(fid, agent=card.ref)
        fill = self.store.load(fid)
        if fill["state"] not in LIVE:  # it ended while the agent was starting
            self.kill(card.ref, actor, backend)
        return fill

    # -- the person -------------------------------------------------------------------------
    def _expect(self, fid: str, expect_rev: object, states: tuple[str, ...]) -> dict:
        fill = self.store.load(fid)
        if expect_rev is not None and (isinstance(expect_rev, bool) or fill["rev"] != expect_rev):
            raise FillError(409, "changed", "This fill has changed. Look again.")
        if fill["state"] not in states:
            raise FillError(409, "state", f"This fill is {fill['state']}.")
        return fill

    def _close(self, fid: str) -> None:
        """Lock and close the fill's tab, and forget what was shown of it."""
        tab = self.store.load(fid).get("tab")
        if tab:
            self.host.lock(tab)
            self.host.close_tab(tab)
        self.memory.pop(fid, None)

    def cont(self, fid: str, note: str, expect_rev: object, actor: Any) -> dict:
        if not policy.note_ok(note):
            raise FillError(400, "bad_request", NOTE_REFUSED)
        with self.store.locked(fid):
            fill = self._expect(fid, expect_rev, ("needs_you", "needs_review"))
            record = self.record(fill.get("agent"))
            if record is None or record.state == "dead":
                raise FillError(409, "state", AGENT_GONE)
            tab = fill.get("tab") or ""
            if not self.host.has_tab(tab):
                raise FillError(409, "state", "The tab is gone. Stop this fill and start again.")
            self.host.lock(tab)  # before the state changes: the agent never has an open window
            self.watch.pop(fid, None)
            memory = self.memory.setdefault(fid, Memory())
            memory.stale, memory.seen = True, {}  # the person may have changed the page
            self.store.transition(fid, "filling", unlocked_until=None, nudges=1)
        try:
            self.deps.send(fill["agent"], rules.resume(note), actor=actor)
        except Exception as error:
            text = redact.text(str(error))[:200]
            self.store.transition(fid, "needs_you", reason="other", detail=text)
            raise FillError(409, "state", f"The agent was not told: {text}") from None
        return self.store.load(fid)

    def unlock(self, fid: str, expect_rev: object) -> dict:
        with self.store.locked(fid):
            fill = self._expect(fid, expect_rev, ("needs_you", "needs_review"))
            try:
                until = self.host.unlock(fill.get("tab") or "", UNLOCK_S)
            except HostError as error:
                raise FillError(502, "browser", str(error)) from None
            except Exception:
                raise FillError(409, "state", "The tab is gone.") from None
            return self.store.add_event(
                fid, "unlocked", "the window was opened for you", unlocked_until=until
            )

    def lock(self, fid: str) -> dict:
        with self.store.locked(fid):
            fill = self.store.load(fid)
            if fill["state"] not in LIVE:
                return fill
            self.host.lock(fill.get("tab") or "")
            return self.store.add_event(fid, "locked", "the window is locked", unlocked_until=None)

    def submitted(self, fid: str, expect_rev: object) -> dict:
        with self.store.locked(fid):
            fill = self._expect(fid, expect_rev, ("needs_you", "needs_review"))
            self._close(fid)
            self.store.transition(fid, "submitted")
        step = self._mark(fill["app_id"])
        return self.store.add_event(fid, "step", step, step=step)

    def _mark(self, app_id: str) -> str:
        """The one thing the plugin writes to the application, after the person's own word."""
        try:
            client = self.deps.client()
            if "submitted" not in (client.get(app_id).get("allowed") or []):
                return MARK_YOURSELF + "its source does not offer that step."
            client.step(app_id, "submitted")
        except Exception as error:
            return MARK_YOURSELF + redact.text(str(error))[:200]
        return MARKED

    def stop(self, fid: str, expect_rev: object, actor: Any, backend: Any) -> dict:
        with self.store.locked(fid):
            self._expect(fid, expect_rev, LIVE)
            fill = self.store.transition(fid, "failed", reason="stopped")
            self._close(fid)
        self.kill(fill.get("agent"), actor, backend)
        return self.store.load(fid)

    def kill(self, ref: str | None, actor: Any, backend: Any) -> None:
        if not ref:
            return
        try:
            backend.act(ref, "kill", {}, actor)
        except Exception:
            self.log.info("browser-fill: the agent %s was already gone", ref)

    # -- the browser ------------------------------------------------------------------------
    def note(self, target: str, kind: str, text: str) -> None:
        """The guard's report on a tab: something was sent, or tried to be."""
        fill = next((f for f in self.live() if f.get("tab") == target), None)
        if fill is None:
            return
        fid = fill["id"]
        try:
            if kind == "sent":
                self.store.add_event(
                    fid,
                    "sent",
                    f"The page sent a request that looks like the form: {text}",
                    looks_sent=True,
                )
            elif fill["state"] == "filling":
                self.store.transition(
                    fid, "needs_you", reason="guard_blocked", detail=f"Blocked: {text}"
                )
            else:
                self.store.add_event(
                    fid,
                    "blocked",
                    "Locked: nothing was sent. Press Unlock the window first.",
                )
        except FillError:
            self.log.info("browser-fill: a note on fill %s came too late", fid)

    def gone(self, why: str) -> None:
        """The browser ended, and every form with it."""
        for fill in self.live():
            try:
                self.store.transition(fill["id"], "failed", reason="browser_stopped")
            except FillError:
                continue
            self.memory.pop(fill["id"], None)

    # -- the agent --------------------------------------------------------------------------
    def controller(self, fid: str) -> Controller:
        return Controller(
            fid,
            store=self.store,
            host=self.host,
            client=self.deps.client(),
            settings=self.deps.settings,
            memory=self.memory.setdefault(fid, Memory()),
            clock=self.deps.clock,
        )

    def tool(self, ref: str, pid: int, uid: int, tool: str, args: Mapping) -> dict:
        fid = bridge.admit(self.store, ref, pid, uid, now=self.deps.clock.now)
        problem = tools.check_args(tool, args)
        if problem:
            raise Refused("bad_request", problem)
        self.called.add(fid)
        with self._busy.setdefault(fid, threading.Lock()):  # one call at a time per fill
            try:
                return self.controller(fid).dispatch(tool, args)
            except ToolRefused as error:
                raise Refused("bad_request", str(error)) from None
