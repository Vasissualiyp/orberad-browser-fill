"""The connection for unit tests: no pipe, no browser. `handler(method, params, session)` may
return a reply (None falls back to the defaults); `calls` holds (method, params, session)."""

from __future__ import annotations

import contextlib

from orberad_browser_fill import cdp


class FakeConn:
    def __init__(self, handler=None) -> None:
        self.calls: list[tuple[str, dict, str | None]] = []
        self.handler = handler
        self.closed = False
        self._context = 0

    def call(self, method, params=None, session=None, timeout=None):
        if self.closed:
            raise cdp.CdpError("cdp connection is closed")
        params = dict(params or {})
        self.calls.append((method, params, session))
        if self.handler is not None:
            found = self.handler(method, params, session)
            if found is not None:
                return found
        return self._default(method, params)

    def post(self, method, params=None, session=None) -> None:
        with contextlib.suppress(cdp.CdpError):
            self.call(method, params, session)

    def _default(self, method, params):
        if method == "Page.createIsolatedWorld":
            self._context += 1
            return {"executionContextId": self._context}
        if method == "Page.addScriptToEvaluateOnNewDocument":
            return {"identifier": "1"}
        if method == "Runtime.evaluate":
            expression = params.get("expression", "")
            if expression.startswith("!!(window.__orberadFill"):
                return {"result": {"value": True}}
            if expression == "document.readyState":
                return {"result": {"value": "complete"}}
            return {"result": {}}
        return {}

    def of(self, method):
        return [c for c in self.calls if c[0] == method]
