"""Drives one tab over the pipe connection. It never runs a script a caller gives it: `page` takes
the name of a helper function and JSON arguments. It presses only the keys of `KEYS` (no Enter, no
Space, no characters), has no mouse events, and typed text goes in without key events."""

from __future__ import annotations

import base64
import json
import re
import time
from pathlib import Path
from typing import Any

from orberad_browser_fill import cdp

KEYS = ("Tab", "Escape", "ArrowDown", "ArrowUp")
PAGE_FNS = (
    "snapshot",
    "describe",
    "focus",
    "click",
    "choose",
    "pickOption",
    "check",
    "clear",
    "fieldValues",
    "mask",
    "findSubmit",
    "pageText",
    "activeInfo",
    "scrollBy",
)
WORLD = "orberad-fill"
SENTINEL = "orberad-fill-helper-1"
KEY_CODES = {"Tab": 9, "Escape": 27, "ArrowDown": 40, "ArrowUp": 38}
REF_RE = re.compile(r"e\d{1,6}")
POLL = 0.05
MAX_CLIP_H = 8000
INJECT = Path(__file__).parent / "inject"
_INSTALLED = f"!!(window.__orberadFill && window.__orberadFill.sentinel === {json.dumps(SENTINEL)})"


def helper_source() -> str:
    return "\n;".join((INJECT / n).read_text(encoding="utf-8") for n in ("helper.js", "act.js"))


def lock_source() -> str:
    return (INJECT / "lock.js").read_text(encoding="utf-8")


def calls_source() -> str:
    return (INJECT / "calls.js").read_text(encoding="utf-8")


class DriverError(Exception):
    """A refused operation or a browser failure."""


class CdpDriver:
    def __init__(self, conn: cdp.Conn, target: str, session: str) -> None:
        self.conn, self.target, self.session = conn, target, session
        self._context: int | None = None

    def _rpc(self, method: str, params: dict | None = None, timeout: float | None = None) -> dict:
        try:
            return self.conn.call(method, params or {}, session=self.session, timeout=timeout)
        except cdp.CdpError as error:
            if "Session with given id not found" in str(error) or "closed" in str(error):
                raise DriverError("tab closed") from None
            raise DriverError(str(error) or "cdp error") from None

    def _world(self) -> int:
        if self._context is None:
            # the id of a page target is the id of its main frame
            made = self._rpc(
                "Page.createIsolatedWorld", {"frameId": self.target, "worldName": WORLD}
            )
            context = made.get("executionContextId")
            if not isinstance(context, int):
                raise DriverError("no isolated world")
            self._context = context
        return self._context

    def _eval(self, expression: str, *, by_value: bool = True) -> Any:
        """Fixed expressions of this file only, in the helper's world."""
        context = self._world()
        answer = self._rpc(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": by_value, "contextId": context},
        )
        details = answer.get("exceptionDetails")
        if details:
            raise DriverError(f"page script error: {details.get('text')}"[:200])
        result = answer.get("result") or {}
        return result.get("value") if by_value else result

    def _ensure(self) -> None:
        """Install the helper in the current document; a new document has a new world."""
        for attempt in range(3):
            try:
                if self._eval(_INSTALLED) is True:
                    return
                self._eval(helper_source() + "\n;0")
                if self._eval(_INSTALLED) is True:
                    return
            except DriverError as error:
                if str(error) == "tab closed":
                    raise
                time.sleep(POLL * attempt)
            self._context = None
        raise DriverError("the page helper could not be installed")

    def page(self, fn: str, *args: Any) -> Any:
        if fn not in PAGE_FNS:
            raise DriverError(f"unknown page helper: {fn}")
        try:
            arguments = ",".join(json.dumps(a, ensure_ascii=True) for a in args)
        except (TypeError, ValueError) as error:
            raise DriverError(f"bad argument: {error}") from None
        self._ensure()
        try:
            return self._eval(f"window.__orberadFill.{fn}({arguments})")
        except DriverError:
            self._context = None  # the document may be another one; nothing is tried twice
            raise

    def navigate(self, url: str, timeout: float = 20) -> dict[str, str]:
        # interception never sees data:, javascript: or file:, so they stop here
        if not str(url).lower().startswith(("http://", "https://")):
            raise DriverError("not a web address")
        answer = self._rpc("Page.navigate", {"url": url}, timeout=timeout)
        if answer.get("errorText"):
            raise DriverError(f"navigation failed: {answer['errorText']}")
        self._context = None
        deadline = time.monotonic() + timeout
        while True:
            try:
                if self._eval("document.readyState") == "complete":
                    break
            except DriverError as error:
                if str(error) == "tab closed":
                    raise
                self._context = None
            if time.monotonic() >= deadline:
                raise DriverError("navigation timeout")
            time.sleep(POLL)
        info = self._eval("({url: location.href, title: document.title})") or {}
        return {"url": str(info.get("url") or url), "title": str(info.get("title") or "")}

    def url(self) -> str:
        try:
            return str(self._eval("location.href") or "")
        except DriverError:
            self._context = None
            return str(self._eval("location.href") or "")

    def insert_text(self, text: str) -> None:
        if not isinstance(text, str):
            raise DriverError("text must be a string")
        self._rpc("Input.insertText", {"text": text})

    def press(self, key: str) -> None:
        if key not in KEYS:
            raise DriverError(f"key not allowed: {key}")
        code = KEY_CODES[key]
        for kind in ("keyDown", "keyUp"):
            event = {"type": kind, "key": key, "code": key}
            event.update(windowsVirtualKeyCode=code, nativeVirtualKeyCode=code)
            self._rpc("Input.dispatchKeyEvent", event)

    def set_files(self, ref: str, paths: list[str]) -> None:
        if not isinstance(ref, str) or not REF_RE.fullmatch(ref):
            raise DriverError("bad ref")
        self._ensure()
        # the same lookup as every other action: through shadow roots, one element or none
        found = self._eval(f'window.__orberadFill.element("{ref}")', by_value=False)
        if not found.get("objectId"):
            raise DriverError("no such element")
        self._rpc(
            "DOM.setFileInputFiles",
            {"files": [str(p) for p in paths], "objectId": found["objectId"]},
        )

    def screenshot(self, full: bool = False) -> bytes:
        params: dict[str, Any] = {"format": "png"}
        if full:
            metrics = self._rpc("Page.getLayoutMetrics")
            size = metrics.get("cssContentSize") or metrics.get("contentSize") or {}
            width = max(1, int(size.get("width") or 0))
            height = max(1, min(int(size.get("height") or 0), MAX_CLIP_H))
            params["captureBeyondViewport"] = True
            params["clip"] = {"x": 0, "y": 0, "width": width, "height": height, "scale": 1}
        data = self._rpc("Page.captureScreenshot", params, timeout=30).get("data")
        if not isinstance(data, str) or not data:
            raise DriverError("screenshot failed")
        try:
            return base64.b64decode(data, validate=True)
        except ValueError:
            raise DriverError("screenshot failed") from None
