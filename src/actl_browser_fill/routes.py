"""The routes of the page, under /api/x/browser-fill/. Owner only; every act needs a person and a
confirmation."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from agentctl_core.web.http import HttpError, Request, Response

from actl_browser_fill.record import FillError, summary

FLOW = "browser-fill.flow"
MAX_LIST = 50


def _flow(req: Request) -> Any:
    return req.app.services.require(FLOW, ">=1,<2").flow


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except FillError as error:
        raise HttpError(error.status, error.code, str(error)) from None


def _body(req: Request, *allowed: str, confirm: bool = True) -> dict:
    """The JSON object of a POST with known keys only; `via` is core's mark of a person's act."""
    found = req.json if req.json is not None else {}
    keys = {*allowed, "via", *(["confirm"] if confirm else [])}
    if not isinstance(found, dict) or set(found) - keys:
        raise HttpError(400, "bad_request", "Unknown field in the request")
    if confirm and found.get("confirm") is not True:
        raise HttpError(400, "confirm_required", "Confirm this first")
    return found


def _text(body: dict, key: str, limit: int) -> str:
    value = body.get(key)
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise HttpError(400, "bad_request", f"Bad {key}")
    return value


def _rev(body: dict) -> int:
    value = body.get("expect_rev")
    if not isinstance(value, int) or isinstance(value, bool):
        raise HttpError(400, "bad_request", "expect_rev is missing")
    return value


def get_status(req: Request) -> dict:
    return _flow(req).status()


def get_fills(req: Request) -> dict:
    app_id = (req.query.get("app") or (None,))[0]
    with _errors():
        found = _flow(req).store.list_fills(app_id)
    return {"fills": [summary(f) for f in found[:MAX_LIST]]}


def get_fill(req: Request) -> dict:
    flow = _flow(req)
    with _errors():
        return flow.detail(flow.store.load(req.params["id"]))


def get_shot(req: Request) -> Response:
    with _errors():
        path = _flow(req).store.shot_path(req.params["id"], req.params["n"])
        data = path.read_bytes()
    return Response(
        body=data, content_type="image/png", headers={"cache-control": "no-store"}, inline=True
    )


def get_view(req: Request) -> dict:
    with _errors():
        return _flow(req).view()


def post_start_preview(req: Request) -> dict:
    found = _body(req, "url", confirm=False)
    with _errors():
        url = _text(found, "url", 500) or None
        return _flow(req).preview(req.params["id"], url, req.app.backend)


def post_start(req: Request) -> dict:
    found = _body(req, "url")
    flow = _flow(req)
    with _errors():
        url = _text(found, "url", 500) or None
        return flow.detail(flow.start(req.params["id"], url, req.actor, req.app.backend))


def post_continue(req: Request) -> dict:
    found = _body(req, "note", "expect_rev")
    flow = _flow(req)
    with _errors():
        note = _text(found, "note", 2000)
        return flow.detail(flow.cont(req.params["id"], note, _rev(found), req.actor))


def post_unlock(req: Request) -> dict:
    found = _body(req, "expect_rev")
    flow = _flow(req)
    with _errors():
        return flow.detail(flow.unlock(req.params["id"], _rev(found)))


def post_lock(req: Request) -> dict:
    _body(req)
    flow = _flow(req)
    with _errors():
        return flow.detail(flow.lock(req.params["id"]))


def post_submitted(req: Request) -> dict:
    found = _body(req, "expect_rev")
    flow = _flow(req)
    with _errors():
        return flow.detail(flow.submitted(req.params["id"], _rev(found)))


def post_stop(req: Request) -> dict:
    found = _body(req, "expect_rev")
    flow = _flow(req)
    with _errors():
        fill = flow.stop(req.params["id"], _rev(found), req.actor, req.app.backend)
        return flow.detail(fill)
