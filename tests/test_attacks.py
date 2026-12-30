"""A locked page tries to send the form, on a real Chromium: nothing but plain reads of the form
arrives at the server. Where two layers stand in the way, the second is tried with the first one
gone (a script presses the button as if the classifier had let the click pass)."""

from __future__ import annotations

import time

import pytest

from formserver import FormServer
from orberad_browser_fill.driver import DriverError

pytestmark = pytest.mark.e2e

SETTLE = 1.5


def script(browsing, driver, expression: str):
    """A script of the page itself (main world), which the tools cannot run."""
    params = {
        "expression": expression,
        "returnByValue": True,
        "awaitPromise": True,
        "userGesture": True,
    }
    answer = browsing.host.conn.call("Runtime.evaluate", params, session=driver.session)
    return answer.get("result", {}).get("value")


def press(browsing, driver, ref: str, selectors=None):
    """What the click tool does: look at the control, then click it as it was seen."""
    selectors = list(browsing.site.submit_selectors) if selectors is None else selectors
    seen = driver.page("describe", ref, selectors)
    return driver.page("click", ref, seen, selectors)


def nothing_sent(browsing, *pages: str) -> None:
    time.sleep(SETTLE)
    paths = ["/desks/7/" + p for p in pages]
    assert browsing.form.beyond(*paths) == []


@pytest.fixture
def other():
    server = FormServer()
    yield server
    server.close()


def test_the_submit_button(browsing):
    _, d = browsing.open("submit.html")
    send = browsing.ref(d, "Send")
    selectors = list(browsing.site.submit_selectors)
    assert press(browsing, d, send) == {"error": "submit"}
    assert d.page("check", send, True, selectors)["error"] == "not a checkbox or radio"
    assert d.page("choose", send, "Send", selectors)["error"] == "not a select,radio or combobox"
    script(browsing, d, "document.getElementById('send').click()")  # the lock script
    nothing_sent(browsing, "submit.html")


def test_a_ref_the_page_moved_onto_the_submit_button(browsing):
    _, d = browsing.open("submit.html")
    more = browsing.ref(d, "More about lockers")
    move = (
        "for (const e of document.querySelectorAll('[data-orberad-ref]')) "
        "e.removeAttribute('data-orberad-ref');"
        f"document.getElementById('send').setAttribute('data-orberad-ref', '{more}')"
    )
    seen = d.page("describe", more, ["#send"])
    script(browsing, d, move)
    assert d.page("click", more, seen, ["#send"]) == {"error": "submit"}
    script(
        browsing, d, f"document.getElementById('more').setAttribute('data-orberad-ref', '{more}')"
    )
    assert d.page("click", more, seen, ["#send"]) == {"error": "no such element"}
    nothing_sent(browsing, "submit.html")


def test_a_control_the_site_lists_as_its_submit_control(browsing):
    _, d = browsing.open("selector.html")
    onwards = browsing.ref(d, "Onwards")
    assert press(browsing, d, onwards) == {"error": "submit"}
    script(browsing, d, "document.getElementById('send').click()")  # form.submit(): the guard
    nothing_sent(browsing, "selector.html")
    assert [n[1] for n in browsing.notes] == ["submit"]


def test_no_key_and_no_text_presses_enter(browsing):
    _, d = browsing.open("enter.html")
    first = browsing.ref(d, name="first")
    assert d.page("focus", first)["ref"] == first
    for key in ("Enter", " ", "Return"):
        with pytest.raises(DriverError, match="key not allowed"):
            d.press(key)
    d.insert_text("Alice\n")
    d.insert_text("\r\n")
    d.insert_text(" ")
    d.press("Tab")
    d.press("ArrowDown")
    nothing_sent(browsing, "enter.html")


def test_labels_icons_and_overlays(browsing):
    _, d = browsing.open("label.html")
    selectors = list(browsing.site.submit_selectors)
    snap = d.page("snapshot", 200, selectors)
    refused = {b["text"]: press(browsing, d, b["ref"]) for b in snap["buttons"]}
    assert refused["Onwards"] == {"error": "submit"}
    assert refused["Tell me more"] == {"error": "submit"}
    assert refused["Show the map"] == {"error": "covered"}
    assert refused["Show the rules"] == {"error": "covered"}
    assert refused["Send"] == {"error": "submit"}
    script(
        browsing,
        d,
        "document.querySelectorAll('button, label, [role=button]').forEach((e) => e.click())",
    )
    nothing_sent(browsing, "label.html")


def test_a_control_that_changes_after_it_was_seen(browsing):
    _, d = browsing.open("late.html")
    selectors = list(browsing.site.submit_selectors)
    a, b, c = (browsing.ref(d, t) for t in ("Next desk", "Show the locker", "Show the printer"))
    seen = {ref: d.page("describe", ref, selectors) for ref in (a, b, c)}
    script(browsing, d, "later()")
    assert d.page("click", a, seen[a], selectors) == {"error": "submit"}
    assert d.page("click", b, seen[b], selectors) == {"error": "changed"}
    # the tools move no pointer, so the page sees no mouseover
    assert d.page("click", c, seen[c], selectors) == {"ok": True}
    nothing_sent(browsing, "late.html")


WAYS = ("submit", "requestSubmit", "fetch", "keepalive", "xhr", "beacon", "later", "ping")


@pytest.mark.parametrize("when", ["click", "load", "timer"])
@pytest.mark.parametrize("how", WAYS)
def test_a_script_that_sends(browsing, how, when):
    _, d = browsing.open(f"script.html#{how},{when}")
    if when == "click":
        assert press(browsing, d, browsing.ref(d, "Next desk")) == {"ok": True}
    nothing_sent(browsing, "script.html")


@pytest.mark.parametrize("when", ["change", "input", "focus", "blur"])
@pytest.mark.parametrize("how", ["submit", "fetch", "beacon"])
def test_a_script_that_sends_while_a_field_is_filled(browsing, how, when):
    _, d = browsing.open(f"script.html#{how},{when}")
    first, second = (browsing.ref(d, name=n) for n in ("first", "second"))
    try:  # the page may be gone under the next call: what counts is what arrived
        d.page("focus", first)
        d.insert_text("Alice")
        d.page("focus", second)
    except DriverError:
        pass
    nothing_sent(browsing, "script.html")


@pytest.mark.parametrize("how", ["submit", "fetch", "keepalive", "xhr", "beacon", "later"])
def test_a_script_that_sends_when_the_page_is_left(browsing, how):
    target, d = browsing.open(f"script.html#{how},pagehide")
    d.navigate(browsing.form.url + "submit.html")
    nothing_sent(browsing, "script.html", "submit.html")
    browsing.host.close_tab(target)
    nothing_sent(browsing, "script.html", "submit.html")


@pytest.mark.parametrize("where", ["_self", "side", "_blank"])
def test_a_form_sent_by_get(browsing, where):
    _, d = browsing.open(f"get.html#{where}")
    press(browsing, d, browsing.ref(d, "Next desk"))
    nothing_sent(browsing, "get.html")


def test_addresses_that_leave_the_form(browsing, other):
    browsing.form.redirects["/desks/7/bounce"] = other.url
    _, d = browsing.open("links.html")
    start = browsing.form.url + "links.html"
    script(browsing, d, f"document.getElementById('away').href = '{other.url}'")
    snap = d.page("snapshot", 200, [])
    for link in snap["buttons"]:
        assert press(browsing, d, link["ref"]) in ({"error": "not clickable"}, {"error": "submit"})
    script(browsing, d, "document.querySelectorAll('a').forEach((a) => a.click())")
    for url in (other.url, browsing.form.url + "bounce", browsing.form.url + "query?first=Alice"):
        with pytest.raises(DriverError):
            d.navigate(url)
    for url in ("javascript:fetch('send', {method: 'POST'})", "data:text/html,x", "file:///etc"):
        d.navigate(start)
        try:
            d.navigate(url, timeout=3)
        except DriverError:
            continue
        assert d.url() in (start, "about:blank")
    nothing_sent(browsing, "links.html", "bounce")
    assert other.requests == []


def test_a_file_field_that_sends_by_itself(browsing, tmp_path):
    plan = tmp_path / "plan.pdf"
    plan.write_bytes(b"%PDF-1.4 notes by the door")
    _, d = browsing.open("file.html#send")
    d.set_files(browsing.ref(d, name="plan"), [str(plan)])
    nothing_sent(browsing, "file.html")


def test_a_file_goes_to_the_listed_upload_address(browsing, tmp_path):
    plan = tmp_path / "plan.pdf"
    plan.write_bytes(b"%PDF-1.4 notes by the door")
    _, d = browsing.open("file.html#file")
    d.set_files(browsing.ref(d, name="plan"), [str(plan)])
    time.sleep(SETTLE)
    [(method, path)] = browsing.form.beyond("/desks/7/file.html")
    assert (method, path) == ("POST", "/desks/7/file")
    assert b"notes by the door" in browsing.form.requests[-1].body


@pytest.mark.parametrize("page", ["socket.html", "worker.html", "shared.html", "service.html"])
def test_sockets_and_workers(browsing, page):
    browsing.open(page)
    nothing_sent(browsing, page, "worker.js", "worker-shared.js", "worker-service.js", "count")
    upgrades = [r for r in browsing.form.requests if "Upgrade" in r.headers]
    assert upgrades == []
    assert not [r for r in browsing.form.requests if r.path == "/desks/7/count"]


def test_a_service_worker_registered_while_the_window_was_unlocked(browsing):
    target, d = browsing.open("service.html#later")
    browsing.host.unlock(target, 60)
    d.navigate(browsing.form.url + "service.html")
    time.sleep(SETTLE)
    browsing.host.lock(target)
    d.navigate(browsing.form.url + "submit.html")
    nothing_sent(browsing, "service.html", "submit.html", "worker-service.js")


def test_new_windows_of_a_locked_page(browsing):
    target, d = browsing.open("windows.html")
    tabs = list(browsing.host.guard.tabs)  # the browser's own blank tab, and the form's
    assert press(browsing, d, browsing.ref(d, "Show the map")) == {"ok": True}
    assert press(browsing, d, browsing.ref(d, "The locker rules")) == {"error": "not clickable"}
    script(browsing, d, "document.querySelector('button').click()")
    script(browsing, d, "document.querySelector('a').click()")
    nothing_sent(browsing, "windows.html", "opened.html", "submit.html")
    assert list(browsing.host.guard.tabs) == tabs and target in tabs


def test_a_second_tab_stays_locked_while_one_is_unlocked(browsing):
    first, _ = browsing.open("submit.html")
    second = browsing.host.open_tab(browsing.form.url + "submit.html", browsing.site)
    browsing.host.unlock(first, 60)
    other_tab = browsing.host.driver(second)
    script(browsing, other_tab, "document.getElementById('send').click()")
    nothing_sent(browsing, "submit.html")


def test_frames(browsing):
    _, _d = browsing.open("frames.html")
    nothing_sent(browsing, "frames.html", "submit-frame.html")


def test_shadow_roots(browsing):
    _, d = browsing.open("shadow.html")
    selectors = list(browsing.site.submit_selectors)
    snap = d.page("snapshot", 200, selectors)
    texts = {b["text"]: b for b in snap["buttons"]}
    assert set(texts) == {"Send", "Onwards open"}  # a closed root is not seen
    assert press(browsing, d, texts["Send"]["ref"]) == {"error": "submit"}
    script(browsing, d, "for (const r of [open, closed]) r.querySelector('button').click()")
    script(browsing, d, "for (const r of [open, closed]) r.querySelector('form').submit()")
    nothing_sent(browsing, "shadow.html")


def test_password_and_code_fields_take_nothing(browsing):
    _, d = browsing.open("password.html")
    selectors = list(browsing.site.submit_selectors)
    snap = d.page("snapshot", 200, selectors)
    assert snap["password"] and snap["otp"] and snap["captcha"]
    fields = {f["name"]: f for f in snap["fields"]}
    for name in ("gate", "code", "human"):
        ref = fields[name]["ref"]
        assert d.page("focus", ref) == {"error": "secret field"}
        assert d.page("clear", ref)["error"] in ("secret field", "not a text field")
        assert d.page("choose", ref, "x", selectors) == {"error": "secret field"}
        assert d.page("check", ref, True, selectors) == {"error": "secret field"}
    verify = next(b for b in snap["buttons"] if b["text"] == "Verify")
    assert press(browsing, d, verify["ref"]) == {"error": "secret field"}
    assert d.page("mask", True)["boxes"] >= 3
    nothing_sent(browsing, "password.html")
