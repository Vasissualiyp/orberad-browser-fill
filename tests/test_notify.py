"""The notifications name no company, title, detail or word of an agent."""

import logging
from types import SimpleNamespace

import pytest

from orberad_browser_fill import notify


def fill(reason=None):
    return {"id": "bf-0123456789", "app_id": "desk-7", "reason": reason, "detail": "Which door?"}


@pytest.mark.parametrize(
    "old,new,reason,kind,title",
    [
        ("filling", "needs_you", "captcha", notify.ATTENTION, notify.NEEDS_YOU),
        ("filling", "needs_review", None, notify.ATTENTION, notify.REVIEW),
        ("filling", "failed", "start_failed", notify.FAILED, notify.FAILED_TITLE),
    ],
)
def test_what_is_told(old, new, reason, kind, title):
    sent: list = []
    notes = SimpleNamespace(note=lambda *a, **k: sent.append((a, k)))
    notify.hook(lambda: notes, logging.getLogger("t"))(fill(reason), old, new)
    [(args, extra)] = sent
    assert args[:2] == (kind, title) and "gate" not in str(sent)
    assert extra == {"url": "/app/x/job-applications?id=desk-7"}


@pytest.mark.parametrize(
    "old,new,reason",
    [
        (None, "filling", None),
        ("needs_you", "needs_you", "captcha"),
        ("filling", "failed", "stopped"),
        ("needs_review", "submitted", None),
    ],
)
def test_what_is_not(old, new, reason):
    assert notify.note_for(fill(reason), old, new) is None


def test_no_notify_service_and_a_failing_one_are_no_error():
    notify.hook(lambda: None, logging.getLogger("t"))(fill("captcha"), "filling", "needs_you")

    def broken(*args, **kwargs):
        raise RuntimeError("push is down")

    notes = SimpleNamespace(note=broken)
    notify.hook(lambda: notes, logging.getLogger("t"))(fill("captcha"), "filling", "needs_you")
