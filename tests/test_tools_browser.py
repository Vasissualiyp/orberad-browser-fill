"""More of the tools on the real browser: lists and boxes, links, what is refused when the page or
the guard cannot be asked, the pictures of the review and the limits of what is kept."""

import pytest

from filling import DATA, refs
from orberad_browser_fill import controller, driver, gates, handoff
from orberad_browser_fill.handoff import ToolRefused
from sample import APPLICANT

pytestmark = pytest.mark.e2e


def test_a_list_that_opens_and_a_radio_group_and_a_box(filling, monkeypatch):
    monkeypatch.setattr(controller, "OPTION_WAIT_S", 0.5)
    tools = filling.start()
    found = refs(tools.snapshot())
    heard = next(
        f["ref"] for f in tools.snapshot()["data"]["fields"] if f["label"].startswith("How did")
    )
    assert tools.choose(heard, "The notice board")["value"] == "The notice board"
    tools.fill_field(heard, text="")
    missed = tools.choose(heard, "A passing cat")
    assert missed["error"] and "The team meeting" in missed["options"]
    assert filling.page.page("describe", heard, [])["ref"] == heard
    assert tools.choose(found["key:Yes"], "No")["checked"] is True
    for on in (True, False):
        assert tools.check(found["tool:Headset"], on)["checked"] is on
    with pytest.raises(ToolRefused, match="checkbox or radio"):
        tools.check(found["town"], True)
    with pytest.raises(ToolRefused, match="select, radio group or combobox"):
        tools.choose(found["town"], "x")


def test_a_link_inside_the_form_is_followed_and_a_file_input_is_not_clicked(filling):
    filling.browsing.form.pages["more.html"] = (
        '<a href="office.html">Back to the form</a><input type="file" name="extra">'
    )
    tools = filling.start("more.html")
    data = tools.snapshot()["data"]
    with pytest.raises(ToolRefused, match="browser-fill_upload"):
        tools.click(data["fields"][0]["ref"])
    done = tools.click(data["buttons"][0]["ref"])
    assert done["page"].endswith("/desks/7/office.html")


def test_what_the_page_shows_of_a_puzzle_or_a_password_comes_with_a_hint(filling):
    tools = filling.start("password.html")
    seen = tools.snapshot()
    assert "browser-fill_needs_you" in seen["hint"]


def test_nothing_is_done_when_the_answer_about_a_control_is_missing(filling, monkeypatch):
    tools = filling.start("submit.html")
    more = refs(tools.snapshot())["More about lockers"]
    real = driver.CdpDriver.page

    def page(self, fn, *args):
        return {"error": "broken"} if fn == "findSubmit" else real(self, fn, *args)

    monkeypatch.setattr(driver.CdpDriver, "page", page)
    with pytest.raises(ToolRefused, match="submit"):
        tools.click(more)


def test_a_silent_guard_stops_every_tool(filling, monkeypatch):
    tools = filling.start()
    monkeypatch.setattr(gates, "READY_WAIT_S", 0.2)
    monkeypatch.setattr(filling.browsing.host, "guard_ready", lambda target: False)
    for call in (tools.snapshot, tools.screenshot, tools.materials):
        with pytest.raises(ToolRefused, match="guard is not ready"):
            call()


def test_a_tab_that_left_the_site_ends_the_filling(filling):
    tools = filling.start()
    filling.page._eval("history.pushState(null, '', '/elsewhere')")
    with pytest.raises(ToolRefused, match="unsupported"):
        tools.snapshot()
    assert (filling.state()["state"], filling.state()["reason"]) == ("needs_you", "unsupported")


TALL = "<style>p{height:900px}</style>" + "<p>One row.</p>" * 12 + '<input name="first">'


def test_the_review_takes_at_most_six_pictures_and_scrolls_back(filling):
    filling.browsing.form.pages["tall.html"] = TALL
    tools = filling.start("tall.html")
    tools.ready_for_review("done")
    assert [s["kind"] for s in filling.state()["shots"]] == ["review"] * handoff.REVIEW_PICTURES
    assert filling.page.page("scrollBy", 0)["y"] == 0


def test_the_paint_is_taken_off_when_a_picture_fails(filling, monkeypatch):
    tools = filling.start("password.html")

    def broken(self, full=False):
        raise driver.DriverError("screenshot failed")

    monkeypatch.setattr(driver.CdpDriver, "screenshot", broken)
    with pytest.raises(ToolRefused):
        tools.screenshot()
    assert filling.page._eval("document.querySelectorAll('[data-orberad-mask]').length") == 0


def test_the_text_kept_for_the_review_is_capped_in_total(filling, monkeypatch):
    monkeypatch.setattr(handoff, "FULL_TEXT_TOTAL", 30)
    tools = filling.start()
    found = refs(tools.snapshot())
    tools.fill_field(found["first"], text="x" * 25)
    tools.fill_field(found["town"], text="y" * 25)
    tools.ready_for_review()
    values = [f["value"] for f in filling.state()["fields"] if f["value"]]
    assert values == ["x" * 25]


@pytest.mark.parametrize("content", [b"%PDF-1.4 x", b"a\x00b", b"\xff\xfe", b"x" * 300_000])
def test_a_posting_that_is_no_short_text_is_not_read(filling, monkeypatch, content):
    monkeypatch.setitem(DATA, "k-post", content)
    tools = filling.start()
    with pytest.raises(ToolRefused, match=r"not a text|too large"):
        tools.materials("k-post")
    assert APPLICANT["email"] not in str(tools.materials())
