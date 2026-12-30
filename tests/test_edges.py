"""Smaller refusals and limits: what is said again over the routes in each state, what a picture
address gives out, and what the tools make of odd fields and texts."""

import os

import pytest

from filling import DATA, refs
from orberad_browser_fill import controller
from orberad_browser_fill.handoff import ToolRefused

pytestmark = pytest.mark.e2e


def waiting(served) -> tuple[str, int]:
    fid = served.start()["id"]
    served.flow.controller(fid).needs_you("captcha", "A picture puzzle.")
    return fid, served.stored(fid)["rev"]


def test_continue_is_checked_and_locks_before_the_agent_is_told(served, monkeypatch):
    fid, rev = waiting(served)
    for note, expected in (("x" * 2001, rev), (42, rev), ("Go on.", rev + 3)):
        found = served.act(f"fills/{fid}/continue", note=note, expect_rev=expected)
        assert found.status in (400, 409), (note, found.body)
    assert served.sent == []
    assert served.act(f"fills/{fid}/unlock", expect_rev=rev).status == 200
    rev = served.stored(fid)["rev"]
    seen = []
    target = served.stored(fid)["tab"]

    def send(ref, text, actor):
        seen.append((served.stored(fid)["state"], served.flow.host.unlocked(target)))

    monkeypatch.setattr(served.flow.deps, "send", send)
    found = served.act(f"fills/{fid}/continue", expect_rev=rev)
    assert found.status == 200, found.body
    assert seen == [("filling", False)] and found.json()["unlocked_until"] is None


def test_what_an_ended_fill_refuses(served):
    fid, rev = waiting(served)
    target = served.stored(fid)["tab"]
    stale = served.act(f"fills/{fid}/stop", expect_rev=rev + 1)
    assert (stale.status, stale.json()["code"]) == (409, "changed")
    assert served.act(f"fills/{fid}/submitted", expect_rev=rev).status == 200
    assert not served.flow.host.has_tab(target)
    rev = served.stored(fid)["rev"]
    for name in ("submitted", "unlock", "stop"):
        found = served.act(f"fills/{fid}/{name}", expect_rev=rev)
        assert (found.status, found.json()["code"]) == (409, "state"), name


def test_a_picture_address_gives_nothing_but_a_picture(served, tmp_path):
    fid, _ = waiting(served)
    [shot] = served.stored(fid)["shots"]
    for n in ("0", "1000", "x", "2", "..%2f..%2ffill.json"):
        assert served.get(f"fills/{fid}/shots/{n}").status == 404, n
    assert served.get(f"fills/bf-0000000000/shots/{shot['n']}").status == 404
    path = served.flow.store.shot_path(fid, shot["n"])
    other = tmp_path / "other.png"
    other.write_bytes(b"not for the page")
    os.replace(path, tmp_path / "kept.png")
    path.symlink_to(other)
    assert served.get(f"fills/{fid}/shots/{shot['n']}").status == 404


def test_an_address_of_the_person_that_is_no_web_address(served):
    for url in ("ftp://example.com/form", "javascript:alert(1)", "not an address"):
        found = served.http.post("/api/x/browser-fill/apps/desk-7/start/preview", {"url": url})
        assert found.status != 200 or found.json()["problems"], url
    assert not served.flow.host.running()


def test_what_fill_takes_and_keeps(filling):
    filling.browsing.form.pages["odd.html"] = (
        '<input name="line"><textarea name="long"></textarea>'
        '<input name="off" disabled><select name="pick"><option>a</option></select>'
    )
    tools = filling.start("odd.html")
    seen = tools.snapshot()
    assert seen["note"] == controller.NOTE
    at = refs(seen)
    tools.fill_field(at["line"], text="one\r\ntwo\nthree")
    assert filling.page._eval("document.querySelector('[name=line]').value") == "one two three"
    assert len(tools.fill_field(at["long"], text="y" * 900)["value"]) == 500
    for name, why in (("off", "disabled"), ("pick", "text input or a textarea")):
        with pytest.raises(ToolRefused, match=why):
            tools.fill_field(at[name], text="x")
    with pytest.raises(ToolRefused):
        tools.fill_field("e999", text="x")
    assert filling.state()["page"].endswith("/desks/7/odd.html")


def test_a_secret_in_the_page_text_or_the_posting_is_redacted(filling, monkeypatch):
    token = "ghp_" + "a1B2" * 9
    filling.browsing.form.pages["key.html"] = f"<p>Use {token} at the door.</p>"
    monkeypatch.setitem(DATA, "k-post", f"Door key: {token}".encode())
    tools = filling.start("key.html")
    assert token not in str(tools.snapshot())
    assert token not in str(tools.materials("k-post"))


def test_a_fill_that_is_not_filling_refuses_every_page_tool(filling):
    tools = filling.start()
    tools.needs_you("other", "")
    for call in (tools.snapshot, tools.screenshot, lambda: tools.press("Tab")):
        with pytest.raises(ToolRefused):
            call()
