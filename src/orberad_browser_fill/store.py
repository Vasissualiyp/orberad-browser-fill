"""Fill store and state machine: one `fill.json` per fill under `<state>/fills/<id>/` (0600, dirs
0700, atomic replace, `flock` on the fill's `lock`; `fills/index.lock` serialises starting a
`filling` fill), the transition table with `rev`/`expect_rev`, events (redacted, <= 300 chars,
<= 200 kept), and `gc`. The record itself is in `record.py`, the pictures in `pictures.py`. The
values of the fields are removed when a fill ends; a note or a secret is never stored."""

from __future__ import annotations

import copy
import json
import logging
import shutil
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from pathlib import Path
from typing import Any

from orberad_browser_fill.pictures import Pictures
from orberad_browser_fill.policy import FILL_ID_RE
from orberad_browser_fill.record import (
    STATES,
    TERMINAL,
    TRANSITIONS,
    FillError,
    _append_event,
    _apply_extra,
    _check_rev,
    _event_for,
    _forget_values,
    _require_id,
    _str,
    atomic_bytes,
    flock,
    new_id,
)

GC_FILL_AGE, GC_SHOT_AGE = 30 * 86400, 7 * 86400
log = logging.getLogger("orberad.browser-fill")


class Store(Pictures):
    def __init__(self, root: Path, now: Callable[[], float]) -> None:
        self.root, self._now = root, now
        self.hooks: list[Callable[[dict, str | None, str], None]] = []

    # -- paths ------------------------------------------------------------------------------
    def fills_dir(self) -> Path:
        return self.root / "fills"

    def fill_dir(self, fid: str) -> Path:
        return self.fills_dir() / _require_id(fid)

    def upload_dir(self, fid: str) -> Path:
        return self.fill_dir(fid) / "uploads"

    def shot_dir(self, fid: str) -> Path:
        return self.fill_dir(fid) / "shots"

    @contextmanager
    def locked(self, fid: str) -> Iterator[None]:
        """Held by a tool call around its page work, and by whoever changes who may act. It is
        not the lock of the record, so a call may still store."""
        with self._flock(fid, "op.lock"):
            yield

    def _flock(self, fid: str, name: str = "lock") -> AbstractContextManager[None]:
        """A lock of a fill that is there: an unknown id leaves no folder behind."""
        folder = self.fill_dir(fid)
        if not folder.is_dir():
            raise FillError(404, "not_found", "There is no such fill.")
        return flock(folder / name)

    # -- reading ----------------------------------------------------------------------------
    def load(self, fid: str) -> dict[str, Any]:
        path = self.fill_dir(fid) / "fill.json"
        try:
            fill = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise FillError(404, "not_found", "There is no such fill.") from None
        except (OSError, ValueError):
            raise FillError(502, "browser", "This fill cannot be read.") from None
        if not isinstance(fill, dict) or fill.get("state") not in STATES or fill.get("id") != fid:
            raise FillError(502, "browser", "This fill cannot be read.")
        return fill

    def list_fills(self, app_id: str | None = None, live_only: bool = False) -> list[dict]:
        """Newest first; a corrupt fill.json is skipped."""
        out = []
        base = self.fills_dir()
        for entry in base.iterdir() if base.is_dir() else []:
            if not entry.is_dir() or not FILL_ID_RE.match(entry.name):
                continue
            try:
                fill = self.load(entry.name)
            except FillError:
                continue
            if app_id is not None and fill.get("app_id") != app_id:
                continue
            if not (live_only and fill.get("state") in TERMINAL):
                out.append(fill)
        out.sort(key=lambda f: (f.get("created") or 0, f.get("id") or ""), reverse=True)
        return out

    # -- writing ----------------------------------------------------------------------------
    def _write(self, fill: dict) -> None:
        data = json.dumps(fill, ensure_ascii=False, indent=1).encode("utf-8")
        atomic_bytes(self.fill_dir(fill["id"]) / "fill.json", data)

    def create(self, fields: dict[str, Any]) -> dict[str, Any]:
        """A new fill, state `filling`; refused (409) while another is filling or the application
        has a live one."""
        fid = fields.get("id") or new_id()
        _require_id(fid)
        now = self._now()
        fill = {
            "v": 1,
            "id": fid,
            "app_id": _str(fields.get("app_id"), 64),
            "site": _str(fields.get("site"), 40),
            "start_url": str(fields.get("start_url") or "")[:500],
            "state": "filling",
            "reason": None,
            "detail": "",
            "since": now,
            "created": now,
            "updated": now,
            "rev": 1,
            "agent": None,
            "kind": _str(fields.get("kind"), 40),
            "model": _str(fields.get("model"), 100),
            "tab": None,
            "page": "",
            "shots": [],
            "fields": [],
            "unanswered": [],
            "unlocked_until": None,
            "looks_sent": False,
            "step": "",
            "nudges": 0,
            "events": [],
        }
        _append_event(fill, *_event_for("filling", None, fill), now)
        with flock(self.fills_dir() / "index.lock"):
            for other in self.list_fills(live_only=True):
                if other.get("state") == "filling" or other.get("app_id") == fill["app_id"]:
                    raise FillError(409, "busy", "A fill is already running. Wait or stop it.")
            with flock(self.fill_dir(fid) / "lock"):
                self._write(fill)
        self._notify(fill, None, "filling")
        return fill

    def transition(self, fid: str, to: str, **extra: Any) -> dict[str, Any]:
        """The only state change: a TRANSITIONS edge else 409; rev+1, since/updated, an event,
        hooks outside the lock. `expect_rev`, `event=(kind, text)` and `applied` are taken from
        `extra`. Only `applied` (the application itself says so) leads from filling to submitted."""
        if to not in STATES:
            raise FillError(400, "bad_request", f"unknown state: {to}")
        expect_rev, event = extra.pop("expect_rev", None), extra.pop("event", None)
        applied = extra.pop("applied", False) is True and to == "submitted"
        index = flock(self.fills_dir() / "index.lock") if to == "filling" else nullcontext()
        with index, self._flock(fid):
            fill = self.load(fid)
            _check_rev(fill, expect_rev)
            old = fill["state"]
            if to not in TRANSITIONS[old] and not (applied and old == "filling"):
                raise FillError(409, "state", f"This fill is {old}.")
            if to == "filling" and any(
                f["state"] == "filling" for f in self.list_fills(live_only=True) if f["id"] != fid
            ):
                raise FillError(409, "busy", "Another fill is running. Wait or stop it.")
            now = self._now()
            if to in ("filling", "needs_review", "submitted", "failed"):
                fill["reason"], fill["detail"] = None, ""
            _apply_extra(fill, extra)
            if to != old:
                fill["unlocked_until"] = None
            fill.update(state=to, since=now, updated=now, rev=fill["rev"] + 1)
            _append_event(fill, *(event or _event_for(to, old, fill)), now)
            if to in TERMINAL:
                _forget_values(fill, self.fill_dir(fid))
            self._write(fill)
        self._notify(fill, old, to)
        return fill

    def add_event(self, fid: str, kind: str, text: str, **extra: Any) -> dict[str, Any]:
        """An event and optional stored fields without a state change: rev+1, updated=now."""
        expect_rev = extra.pop("expect_rev", None)
        with self._flock(fid):
            fill = self.load(fid)
            _check_rev(fill, expect_rev)
            now = self._now()
            _apply_extra(fill, extra)
            _append_event(fill, kind, text, now)
            fill.update(updated=now, rev=fill["rev"] + 1)
            self._write(fill)
        return fill

    def patch(self, fid: str, **extra: Any) -> None:
        """Bookkeeping without rev and updated, so that the clocks are not reset."""
        with self._flock(fid):
            fill = self.load(fid)
            before = copy.deepcopy(fill)
            _apply_extra(fill, extra)
            if fill != before:
                self._write(fill)

    def _notify(self, fill: dict, old: str | None, new: str) -> None:
        for hook in list(self.hooks):
            try:
                hook(fill, old, new)
            except Exception:
                log.warning("a hook of fill %s failed", fill["id"], exc_info=True)

    # -- gc ---------------------------------------------------------------------------------
    def gc(self) -> int:
        """Delete ended fills after 30 days and their pictures after 7 (the record stays).
        Returns how many records went."""
        now, removed = self._now(), 0
        for fill in self.list_fills():
            if fill["state"] not in TERMINAL:
                continue
            fid = fill["id"]
            if now - float(fill.get("since") or now) > GC_FILL_AGE:
                shutil.rmtree(self.fill_dir(fid), ignore_errors=True)
                removed += 1
                continue
            with self._flock(fid):
                stored = self.load(fid)
                keep = []
                for shot in stored.get("shots") or []:
                    if now - float(shot.get("at") or now) > GC_SHOT_AGE:
                        (self.shot_dir(fid) / f"{shot['n']:03d}.png").unlink(missing_ok=True)
                    else:
                        keep.append(shot)
                if len(keep) != len(stored.get("shots") or []):
                    stored["shots"] = keep
                    self._write(stored)
        return removed
