"""The record of one fill: its states, what may be stored in it and in which shape, how its files
are written and locked, and what the routes show of it (`summary`, `detail`)."""

from __future__ import annotations

import copy
import fcntl
import os
import secrets
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from agentctl_core.kernel import redact

from actl_browser_fill.policy import FILL_ID_RE, REASON_TEXT, REASONS

STATES = ("filling", "needs_you", "needs_review", "submitted", "failed")
TERMINAL = ("submitted", "failed")
LIVE = ("filling", "needs_you", "needs_review")
TRANSITIONS = {
    None: ("filling", "failed"),
    "filling": ("needs_you", "needs_review", "failed"),
    "needs_you": ("filling", "submitted", "failed"),
    "needs_review": ("filling", "submitted", "failed"),
    "submitted": (),
    "failed": (),
}
MAX_EVENTS, EVENT_TEXT_MAX, DETAIL_MAX = 200, 300, 600
MAX_FIELDS, MAX_VALUE = 200, 6000


class FillError(Exception):
    """An answer the web layer maps to a status: 400 bad input, 404 not found, 409 wrong state or
    changed, 502 browser."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code = status, code


def _str(value: object, limit: int) -> str:
    return "" if value is None else redact.text(str(value))[:limit]


def new_id() -> str:
    return "bf-" + secrets.token_hex(5)


def _require_id(fid: object) -> str:
    if not isinstance(fid, str) or not FILL_ID_RE.match(fid):
        raise FillError(404, "not_found", "There is no such fill.")
    return fid


def _mkdir(path: Path) -> None:
    missing, cur = [], path
    while not cur.exists() and cur != cur.parent:
        missing.append(cur)
        cur = cur.parent
    path.mkdir(parents=True, exist_ok=True)
    for item in [*missing, path]:
        item.chmod(0o700)


@contextmanager
def flock(path: Path) -> Iterator[None]:
    _mkdir(path.parent)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, "r+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def atomic_bytes(path: Path, data: bytes) -> None:
    """0600, never partly written."""
    _mkdir(path.parent)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _clean_fields(fields: object) -> list[dict[str, Any]]:
    found = fields if isinstance(fields, list) else []
    return [
        {
            "label": _str(f.get("label"), 200),
            "kind": _str(f.get("kind"), 40),
            "value": "" if f.get("sensitive") else str(f.get("value") or "")[:MAX_VALUE],
            "from": _str(f.get("from"), 120),
            "required": bool(f.get("required")),
            "filled": bool(f.get("filled")),
        }
        for f in found[:MAX_FIELDS]
        if isinstance(f, dict)
    ]


def _clean_unanswered(items: object) -> list[str]:
    found = items if isinstance(items, list) else []
    return [_str(i.strip(), 200) for i in found[:30] if isinstance(i, str) and i.strip()]


def _event(kind: object, text: object, at: float) -> dict[str, Any]:
    return {"at": at, "kind": _str(kind, 40) or "event", "text": _str(text, EVENT_TEXT_MAX)}


def _append_event(fill: dict, kind: str, text: str, now: float) -> None:
    fill["events"] = [*(fill.get("events") or []), _event(kind, text, now)][-MAX_EVENTS:]


def _apply_extra(fill: dict, extra: dict[str, Any]) -> None:
    for key, value in extra.items():
        if key == "detail":
            fill["detail"] = _str(value, DETAIL_MAX)
        elif key == "reason":
            fill["reason"] = value if value in REASONS else None
        elif key == "fields":
            fill["fields"] = _clean_fields(value)
        elif key == "unanswered":
            fill["unanswered"] = _clean_unanswered(value)
        elif key == "unlocked_until":
            fill[key] = float(value) if value else None
        elif key in ("looks_sent",):
            fill[key] = bool(value)
        elif key in ("agent", "tab", "page", "step", "model", "kind"):
            fill[key] = None if value is None else _str(value, 300)
        elif key == "nudges":
            fill[key] = int(value)


def _check_rev(fill: dict, expect_rev: object) -> None:
    if expect_rev is None:
        return
    if isinstance(expect_rev, bool) or fill.get("rev") != expect_rev:
        raise FillError(409, "changed", "This fill has changed. Look again.")


def _event_for(to: str, old: str | None, fill: dict) -> tuple[str, str]:
    reason = fill.get("reason")
    if to == "filling":
        return ("continue", "continue") if old else ("start", "filling started")
    if to == "needs_you":
        return "needs_you", f"needs you: {REASON_TEXT.get(reason, 'other')}"
    if to == "needs_review":
        return "needs_review", "ready for review"
    if to == "submitted":
        return "submitted", "submitted"
    return "failed", f"failed: {REASON_TEXT.get(reason, 'stopped')}"


def _forget_values(fill: dict, folder: Path) -> None:
    """At the end of a fill: the values of the fields and the copies of the files go at once."""
    for f in fill.get("fields") or []:
        f["value"] = ""
    shutil.rmtree(folder / "uploads", ignore_errors=True)


# -- shapes of the routes ---------------------------------------------------------------------


def iso(ts: float | None) -> str | None:
    if not ts:
        return None
    from agentctl_core.kernel.clock import iso as core_iso

    return core_iso(ts)


def summary(fill: dict) -> dict[str, Any]:
    reason = fill.get("reason")
    return {
        "id": fill["id"],
        "app_id": fill.get("app_id"),
        "state": fill["state"],
        "reason": reason,
        "reason_text": REASON_TEXT.get(reason) if reason else None,
        "since": iso(fill.get("since")),
        "updated": iso(fill.get("updated")),
        "rev": fill.get("rev"),
        "shots": len(fill.get("shots") or []),
    }


def detail(fill: dict, *, agent_state: str | None = None) -> dict[str, Any]:
    out = summary(fill)
    out.update(
        detail=fill.get("detail") or "",
        page=fill.get("page") or "",
        site=fill.get("site") or "",
        agent=fill.get("agent"),
        agent_state=agent_state,
        kind=fill.get("kind") or "",
        model=fill.get("model") or "",
        shots=[
            {"n": s["n"], "at": iso(s.get("at")), "kind": s["kind"]}
            for s in fill.get("shots") or []
        ],
        fields=copy.deepcopy(fill.get("fields") or []),
        unanswered=list(fill.get("unanswered") or []),
        unlocked_until=iso(fill.get("unlocked_until")),
        looks_sent=bool(fill.get("looks_sent")),
        step=fill.get("step") or "",
        events=[
            {"at": iso(e.get("at")), "kind": e.get("kind"), "text": e.get("text")}
            for e in reversed(fill.get("events") or [])
        ],
    )
    return out
