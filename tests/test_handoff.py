"""What the agent hands over: a listed file into a file field, and nothing else."""

import stat

import pytest

from filling import PLAN, refs
from orberad_browser_fill import handoff
from orberad_browser_fill.handoff import ToolRefused

pytestmark = pytest.mark.e2e


def test_an_upload_is_a_private_copy_and_says_whether_the_page_shows_it(filling, monkeypatch):
    monkeypatch.setattr(handoff, "UPLOAD_SETTLE_S", 0.2)
    tools = filling.start("office.html")
    field = refs(tools.snapshot())["plan"]
    done = tools.upload(field, "k-plan")
    assert (done["name"], done["shown"]) == ("plan.pdf", False) and "upload_problem" in done["note"]
    copy = filling.store.upload_dir(filling.fid) / "plan.pdf"
    assert copy.read_bytes() == PLAN and stat.S_IMODE(copy.stat().st_mode) == 0o600
    held = filling.page.page("describe", field, [])
    assert held["filled"] is True

    for key in ("k-post", "k-none", "../plan.pdf"):
        with pytest.raises(ToolRefused, match="no such file"):
            tools.upload(field, key)
    monkeypatch.setattr(handoff, "UPLOAD_MAX", 4)
    with pytest.raises(ToolRefused, match="too large"):
        tools.upload(field, "k-plan")
