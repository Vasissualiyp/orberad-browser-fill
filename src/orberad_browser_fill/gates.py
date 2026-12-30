"""What stands before every operation on the page: the rate, the state of the fill, its tab, the
guard and the lock, the check of the control itself, and the small helpers around the calls. The
base of `controller.Controller`."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from orberad_browser_fill import applicant, policy, values
from orberad_browser_fill.driver import DriverError
from orberad_browser_fill.handoff import ToolRefused
from orberad_browser_fill.sites import Site
from orberad_browser_fill.store import Store

CALLS_PER_MIN = 120
SHOTS_PER_MIN = 20
READY_WAIT_S = 3.0
TAB_CLOSED = "The tab was closed. Call browser-fill_needs_you with reason site_error."
OUT_OF_SITE = "The page left this application's site. This fill is unsupported. End your turn."
UNLOCK_REFUSED = "The person has the window now. End your turn."
GUARD_REFUSED = "The submit guard is not ready. Call browser-fill_needs_you with reason site_error."
SUBMIT_REFUSED = "That is the submit button: never press it. Call browser-fill_ready_for_review."
SENSITIVE_REFUSED = "That is a password, code or captcha field. Call browser-fill_needs_you."
LOGIN_FORM = "That form has a password field. Call browser-fill_needs_you with reason login."
STALE = "The page may have changed. Call browser-fill_snapshot and use only the refs it returns."


@dataclass
class Memory:
    """What the server remembers about one fill between tool calls; never written anywhere."""

    shown: values.Shown = field(default_factory=values.Shown)
    seen: dict = field(default_factory=dict)  # ref -> (tag, type, text) of the last snapshot
    stale: bool = False
    calls: list = field(default_factory=list)
    shots: list = field(default_factory=list)


class Gates:
    def __init__(
        self,
        fid: str,
        *,
        store: Store,
        host: Any,
        client: Any,
        settings: Callable[[], Any],
        memory: Memory,
        clock: Any,
    ) -> None:
        self.fid, self.store, self.host, self.client = fid, store, host, client
        self.settings, self.memory, self.clock = settings, memory, clock
        self.fill: dict = {}
        self.site: Site | None = None
        self.target = ""

    # -- gates ------------------------------------------------------------------------------
    def _rate(self, shot: bool) -> None:
        now = self.clock.monotonic()
        for row in (self.memory.calls, self.memory.shots):
            row[:] = [t for t in row if now - t < 60]
        if len(self.memory.calls) >= CALLS_PER_MIN or (
            shot and len(self.memory.shots) >= SHOTS_PER_MIN
        ):
            raise ToolRefused("Slow down: too many calls in one minute.")
        self.memory.calls.append(now)
        if shot:
            self.memory.shots.append(now)

    def _check(self) -> None:
        """The state now: filling, the tab there and guarded, locked, on the application's site."""
        self.fill = self.store.load(self.fid)
        if self.fill["state"] != "filling":
            raise ToolRefused(f"This fill is {self.fill['state']}. End your turn.")
        self.target = str(self.fill.get("tab") or "")
        self.site = self.settings().sites.get(self.fill.get("site"))
        if self.site is None or not self.host.has_tab(self.target):
            raise ToolRefused(TAB_CLOSED)
        deadline = time.monotonic() + READY_WAIT_S
        while not self.host.guard_ready(self.target):
            if time.monotonic() > deadline:
                raise ToolRefused(GUARD_REFUSED)
            time.sleep(0.1)
        if self.host.unlocked(self.target):
            raise ToolRefused(UNLOCK_REFUSED)
        self._check_page(self._call(self._driver().url))

    def _check_page(self, url: str) -> None:
        start = self.fill.get("start_url") or ""
        if not policy.nav_allowed(url, start, self.site):
            self.store.transition(
                self.fid, "needs_you", reason="unsupported", detail="the tab left the site"
            )
            raise ToolRefused(OUT_OF_SITE)
        page = policy.page_label(url)
        if page:
            self.store.patch(self.fid, page=self._hidden().text(page))

    def _begin(self, shot: bool = False) -> None:
        self._rate(shot)
        self._check()

    @contextmanager
    def _acting(self) -> Iterator[None]:
        """The page call: under the fill's lock, so that an unlock or a stop cannot come between
        the checks and the call."""
        with self.store.locked(self.fid):
            self._check()
            yield

    # -- helpers ----------------------------------------------------------------------------
    def _driver(self) -> Any:
        try:
            return self.host.driver(self.target)
        except DriverError:
            raise ToolRefused(TAB_CLOSED) from None

    def _call(self, fn: Callable, *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except DriverError as error:
            if "tab closed" in str(error):
                raise ToolRefused(TAB_CLOSED) from None
            raise ToolRefused(f"Browser error: {self._hidden().text(str(error))}"[:300]) from None

    def _page(self, fn: str, *args: Any) -> Any:
        return self._call(self._driver().page, fn, *args)

    def _applicant(self) -> dict:
        try:
            return applicant.load(self.settings().applicant_file)
        except applicant.ApplicantError as error:
            raise ToolRefused(str(error)) from None

    def _answers(self) -> list:
        try:
            return list(self.client.get(self.fill.get("app_id")).get("answers") or [])
        except Exception:
            raise ToolRefused("The application cannot be read now.") from None

    def _hidden(self) -> values.Hidden:
        return values.Hidden.of(self._applicant(), self._answers())

    def _selectors(self) -> list[str]:
        return list(self.site.submit_selectors)

    def _describe(self, ref: str) -> dict:
        data = self._page("describe", ref, self._selectors())
        if not isinstance(data, dict) or data.get("error"):
            raise ToolRefused(STALE)
        return data

    def _control(self, ref: str) -> dict:
        """A control a tool may act on: no submit control, no secret, no login form."""
        found = self._describe(ref)
        if found.get("submit") or policy.is_submit(found) or self._is_submit(ref):
            raise ToolRefused(SUBMIT_REFUSED)
        if found.get("secret") or found.get("sensitive") or policy.sensitive(found):
            raise ToolRefused(SENSITIVE_REFUSED)
        if found.get("in_password_form"):
            raise ToolRefused(LOGIN_FORM)
        return found

    def _is_submit(self, ref: str) -> bool:
        """The page's list of submit controls as well as the flag; any doubt counts as one."""
        found = self._page("findSubmit", self._selectors())
        if not isinstance(found, list):
            return True
        return any(b.get("ref") == ref for b in found if isinstance(b, dict))

    def _fresh(self) -> None:
        if self.memory.stale:
            raise ToolRefused(STALE)

    def _field(self, data: Mapping) -> dict:
        out = self.memory.shown.field(data)
        for key in ("secret", "in_password_form"):
            out.pop(key, None)
        return out

    def _value(self, text: Any, use: Any) -> str:
        """The text to write: the agent's own, or the value it names."""
        if (text is None) == (use is None):
            raise ToolRefused("Give one of text (your own words) or use (a name).")
        if use is not None:
            try:
                return values.resolve(str(use), self._applicant(), self._answers())
            except values.NoValue as error:
                raise ToolRefused(str(error)) from None
        if not isinstance(text, str):
            raise ToolRefused("The text must be a string.")
        return text

    def _wrote(self, ref: str, data: Mapping, text: str, use: str | None, group: str = "") -> None:
        held = str(data.get("value") or "")
        seen = f"[{use}]" if use else held if held == text[:500] else text[:500]
        self.memory.shown.wrote(ref, held, seen, name=use or "", group=group)

    def _typed(self, text: str) -> None:
        """Before the text reaches the page: the guard refuses addresses that hold two of them."""
        self.host.typed(self.target, text)
