"""The person's own click. A trusted click is made here over the browser's pipe, standing in for
the hand in the window: nothing while it is locked, exactly one POST after Unlock."""

import time

import pytest

from filling import refs
from orberad_browser_fill import flow as flow_module
from orberad_browser_fill.handoff import ToolRefused
from serving import BASE, serve

pytestmark = pytest.mark.e2e


@pytest.fixture
def person(jobs_tree, tmp_path, chromium_path):
    found, close = serve(tmp_path, chromium_path, page="submit.html", pages=True)
    yield found
    close()


def click(served, target: str) -> None:
    """A real press of the mouse on the page's Send button."""
    driver = served.flow.host.driver(target)
    conn = served.flow.host.conn
    where = conn.call(
        "Runtime.evaluate",
        {
            "expression": "(() => { const r = document.getElementById('send')"
            ".getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()",
            "returnByValue": True,
        },
        session=driver.session,
    )["result"]["value"]
    for kind in ("mousePressed", "mouseReleased"):
        event = {"type": kind, "x": where[0], "y": where[1], "button": "left", "clickCount": 1}
        conn.call("Input.dispatchMouseEvent", event, session=driver.session)


def sent(served, seconds: float = 1.5) -> list[str]:
    time.sleep(seconds)
    return served.requests()


def back(served, target: str) -> None:
    served.flow.host.driver(target).navigate(served.form.url + "submit.html")


def test_only_the_persons_click_after_unlock_sends(person):
    fill = person.start()
    fid = fill["id"]
    target = person.stored(fid)["tab"]
    tools = person.flow.controller(fid)
    send = refs(tools.snapshot())["Send"]
    click(person, target)
    assert sent(person) == []  # while the agent fills: and the person is told
    fill = person.get(f"fills/{fid}").json()
    assert (fill["state"], fill["reason"]) == ("needs_you", "guard_blocked")
    back(person, target)
    click(person, target)
    assert sent(person) == []  # locked, and waiting for the person

    body = {"confirm": True, "via": "click", "expect_rev": person.stored(fid)["rev"]}
    viewer = person.server.session(role="viewer")
    assert viewer.post(f"{BASE}fills/{fid}/unlock", body).status == 403
    plain = {k: v for k, v in body.items() if k != "via"}
    assert person.http.post(f"{BASE}fills/{fid}/unlock", plain).status == 403
    agent = person.server.session()
    agent.cookie = ""  # an agent has no device of the web
    assert agent.post(f"{BASE}fills/{fid}/unlock", body).status in (401, 403)
    click(person, target)
    assert sent(person) == []

    other = person.flow.host.open_tab(person.form.url + "submit.html", person_site(person))
    assert person.act(f"fills/{fid}/unlock", expect_rev=person.stored(fid)["rev"]).status == 200
    for call, args in every_tool(tools, send):
        with pytest.raises(ToolRefused):
            call(*args)
    click(person, other)
    assert sent(person) == []  # the unlock is for one window
    click(person, target)
    assert sent(person) == ["POST /desks/7/send"]


def person_site(served):
    return served.flow.deps.settings().sites["office"]


def every_tool(tools, send):
    return [
        (tools.snapshot, ()),
        (tools.navigate, ("https://forms.example.org/",)),
        (tools.fill_field, (send, "x")),
        (tools.choose, (send, "x")),
        (tools.check, (send, True)),
        (tools.click, (send,)),
        (tools.upload, (send, "k-plan")),
        (tools.press, ("Tab",)),
        (tools.screenshot, ()),
        (tools.needs_you, ("captcha",)),
        (tools.ready_for_review, ()),
        (tools.applicant, ()),
        (tools.materials, ()),
    ]


def test_the_lock_comes_back_by_time_by_continue_and_by_lock_again(person, monkeypatch):
    fill = person.start()
    fid = fill["id"]
    target = person.stored(fid)["tab"]
    person.flow.controller(fid).needs_you("captcha", "A picture puzzle.")

    def rev() -> int:
        return person.stored(fid)["rev"]

    def locked_again() -> None:
        back(person, target)
        click(person, target)
        assert sent(person) == []

    monkeypatch.setattr(flow_module, "UNLOCK_S", 2)
    assert person.act(f"fills/{fid}/unlock", expect_rev=rev()).status == 200
    time.sleep(4)  # the worker's tick locks it
    locked_again()

    monkeypatch.setattr(flow_module, "UNLOCK_S", 900)
    assert person.act(f"fills/{fid}/unlock", expect_rev=rev()).status == 200
    assert person.act(f"fills/{fid}/lock").status == 200
    locked_again()

    assert person.act(f"fills/{fid}/unlock", expect_rev=rev()).status == 200
    assert person.act(f"fills/{fid}/continue", expect_rev=rev()).status == 200
    assert person.stored(fid)["state"] == "filling"
    locked_again()
