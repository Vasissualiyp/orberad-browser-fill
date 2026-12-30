"""The two notifications. Core sends notes to viewer devices too, so they never hold a company, a
title, a detail or an agent's word."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from orberad_browser_fill.policy import REASON_TEXT

ATTENTION, FAILED = "browser-fill.attention", "browser-fill.failed"
NEEDS_YOU = "An application form needs you"
FAILED_TITLE = "An application form failed"
REVIEW = "An application form is filled in. Check it and submit it."
PAGE = "/app/x/job-applications?id="


def note_for(fill: dict, old: str | None, new: str) -> tuple[str, str, str] | None:
    """(kind, title, text) for a change of state that the person should hear of."""
    if new == old:
        return None
    reason = fill.get("reason")
    if new == "needs_you":
        return ATTENTION, NEEDS_YOU, REASON_TEXT.get(reason, "")
    if new == "needs_review":
        return ATTENTION, REVIEW, ""
    if new == "failed" and reason != "stopped":
        return FAILED, FAILED_TITLE, REASON_TEXT.get(reason, "")
    return None


def hook(service: Callable[[], Any], log: Any) -> Callable[[dict, str | None, str], None]:
    def raise_note(fill: dict, old: str | None, new: str) -> None:
        found = note_for(fill, old, new)
        notes = service()
        if found is None or notes is None:
            return
        kind, title, text = found
        try:
            notes.note(kind, title, text, url=PAGE + quote(str(fill.get("app_id")), safe=""))
        except Exception:
            log.warning("browser-fill: a notification of fill %s failed", fill["id"])

    return raise_note
