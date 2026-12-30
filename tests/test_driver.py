"""The page driver over a fake connection: the calls it makes, and what it refuses to do."""

import base64
import json
from pathlib import Path

import pytest

from fakebrowser import FakeConn
from orberad_browser_fill import cdp
from orberad_browser_fill import driver as drv

PNG = b"\x89PNG\r\n\x1a\n-made-up"


def attached(handler=None):
    conn = FakeConn(handler)
    return drv.CdpDriver(conn, "T1", "S1"), conn


def expressions(conn):
    return [c[1]["expression"] for c in conn.of("Runtime.evaluate")]


def test_page_installs_the_helper_once_in_an_isolated_world():
    state = {"installed": False}

    def handler(method, params, session):
        expression = params.get("expression", "")
        if method != "Runtime.evaluate":
            return None
        if expression.startswith("!!("):
            return {"result": {"value": state["installed"]}}
        if expression.startswith("window.__orberadFill.snapshot"):
            return {"result": {"value": {"title": "Lockers"}}}
        state["installed"] = True
        return {"result": {}}

    driver, conn = attached(handler)
    assert driver.page("snapshot", 200, ["#send"]) == {"title": "Lockers"}
    assert driver.page("snapshot", 200, ["#send"]) == {"title": "Lockers"}
    assert conn.of("Page.createIsolatedWorld") == [
        ("Page.createIsolatedWorld", {"frameId": "T1", "worldName": "orberad-fill"}, "S1")
    ]
    sent = expressions(conn)
    assert sum(e.startswith(drv.helper_source()) for e in sent) == 1
    assert sent[-1] == 'window.__orberadFill.snapshot(200,["#send"])'
    assert all(c[1]["contextId"] == 1 and c[2] == "S1" for c in conn.of("Runtime.evaluate"))


def test_a_helper_of_the_page_without_the_mark_is_never_called():
    def handler(method, params, session):
        if method == "Runtime.evaluate":
            return {"result": {"value": False}}
        return None

    driver, conn = attached(handler)
    with pytest.raises(drv.DriverError, match="could not be installed"):
        driver.page("describe", "e1", [])
    assert not any("describe(" in e for e in expressions(conn) if len(e) < 200)


def test_only_listed_helpers_with_json_arguments():
    driver, conn = attached()
    for bad in ("eval", "snapshot;alert(1)", "__proto__", "constructor", "isSubmit", "element", ""):
        with pytest.raises(drv.DriverError, match="unknown page helper"):
            driver.page(bad)
    assert conn.calls == []
    text = '1"); document.body.textContent = "gone'
    driver.page("pageText", text)
    last = expressions(conn)[-1]
    assert json.loads(last.removeprefix("window.__orberadFill.pageText(")[:-1]) == text
    with pytest.raises(drv.DriverError, match="bad argument"):
        driver.page("pageText", object())


def test_no_key_outside_the_list_and_text_without_key_events():
    driver, conn = attached()
    for key in ("Enter", "Space", " ", "a", "F5", "", "Backspace", "Delete", "Return"):
        with pytest.raises(drv.DriverError, match="key not allowed"):
            driver.press(key)
    assert conn.calls == []
    for key in drv.KEYS:
        driver.press(key)
    keys = [(c[1]["type"], c[1]["key"]) for c in conn.of("Input.dispatchKeyEvent")]
    assert keys == [(kind, key) for key in drv.KEYS for kind in ("keyDown", "keyUp")]
    assert drv.KEYS == ("Tab", "Escape", "ArrowDown", "ArrowUp")
    conn.calls.clear()
    driver.insert_text("two rows")
    assert conn.calls == [("Input.insertText", {"text": "two rows"}, "S1")]
    with pytest.raises(drv.DriverError):
        driver.insert_text(3)


def test_there_is_no_way_to_run_a_script_click_by_position_or_switch_tabs():
    driver, _ = attached()
    for name in (
        "evaluate",
        "eval",
        "js",
        "execute",
        "run_js",
        "click_at",
        "mouse",
        "switch_tab",
        "activate_tab",
        "open_tab",
        "press_enter",
    ):
        assert not hasattr(driver, name), name
    assert "Input.dispatchMouseEvent" not in Path(drv.__file__).read_text()


def test_navigate_waits_for_the_document_and_takes_a_new_world():
    def handler(method, params, session):
        if "document.title" in params.get("expression", ""):
            return {"result": {"value": {"url": "https://forms.example.org/2", "title": "Two"}}}
        return None

    driver, conn = attached(handler)
    driver.page("pageText", 1)
    assert driver.navigate("https://forms.example.org/2")["title"] == "Two"
    assert len(conn.of("Page.createIsolatedWorld")) == 2


def test_navigate_fails_on_an_error_or_a_page_that_never_loads():
    driver, _ = attached(
        lambda m, p, s: (
            {"errorText": "net::ERR_BLOCKED_BY_CLIENT"} if m == "Page.navigate" else None
        )
    )
    with pytest.raises(drv.DriverError, match="BLOCKED_BY_CLIENT"):
        driver.navigate("https://forms.example.org/")

    def loading(method, params, session):
        if params.get("expression") == "document.readyState":
            return {"result": {"value": "loading"}}
        return None

    driver, _ = attached(loading)
    with pytest.raises(drv.DriverError, match="navigation timeout"):
        driver.navigate("https://forms.example.org/", timeout=0.1)


def test_a_session_that_is_gone_is_a_closed_tab():
    def gone(method, params, session):
        raise cdp.CdpError("Session with given id not found.")

    driver, _ = attached(gone)
    for call in (
        lambda: driver.page("pageText", 1),
        lambda: driver.navigate("https://forms.example.org/"),
        lambda: driver.press("Tab"),
    ):
        with pytest.raises(drv.DriverError, match="tab closed"):
            call()


def test_set_files_looks_the_element_up_and_refuses_a_bad_ref():
    def handler(method, params, session):
        if params.get("expression") == 'window.__orberadFill.element("e6")':
            return {"result": {"objectId": "obj-7"}}
        return None

    driver, conn = attached(handler)
    driver.set_files("e6", ["/tmp/plan.pdf"])
    assert conn.calls[-1] == (
        "DOM.setFileInputFiles",
        {"files": ["/tmp/plan.pdf"], "objectId": "obj-7"},
        "S1",
    )
    with pytest.raises(drv.DriverError, match="bad ref"):
        driver.set_files('e1"); alert(1); ("', ["/x"])
    with pytest.raises(drv.DriverError, match="no such element"):
        driver.set_files("e9", ["/x"])


def test_screenshot_and_the_height_limit_of_a_full_one():
    def handler(method, params, session):
        if method == "Page.getLayoutMetrics":
            return {"cssContentSize": {"width": 1440, "height": 12000}}
        if method == "Page.captureScreenshot":
            return {"data": base64.b64encode(PNG).decode()}
        return None

    driver, conn = attached(handler)
    assert driver.screenshot() == PNG
    assert conn.of("Page.captureScreenshot")[-1][1] == {"format": "png"}
    assert driver.screenshot(full=True) == PNG
    clip = conn.of("Page.captureScreenshot")[-1][1]["clip"]
    assert (clip["width"], clip["height"]) == (1440, 8000)
    empty, _ = attached()
    with pytest.raises(drv.DriverError, match="screenshot failed"):
        empty.screenshot()
