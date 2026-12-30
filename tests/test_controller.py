"""The tools' operations on a real page: filling by name, what the agent reads back, and what is
refused."""

import contextlib
import json

import pytest

from filling import ANSWERS, POSTING, refs
from orberad_browser_fill import controller, driver, gates, handoff
from orberad_browser_fill.controller import ToolRefused
from sample import APPLICANT

pytestmark = pytest.mark.e2e


def values_of(page, name):
    return page.page("fieldValues", 6000).get(name)


def never_shown(result):
    text = json.dumps(result, ensure_ascii=False).lower()
    for value in (APPLICANT["email"], APPLICANT["phone"], "alice", "sampleton"):
        assert value.lower() not in text, value
    for answer in ANSWERS:
        assert answer["a"].lower() not in text


def test_a_whole_form_is_filled_by_name_and_no_value_is_shown(filling):
    tools = filling.start()
    at = refs(tools.snapshot())
    results = [
        tools.fill_field(at["first"], use="applicant:name.first"),
        tools.fill_field(at["family"], use="applicant:name.last"),
        tools.fill_field(at["email"], use="applicant:email"),
        tools.fill_field(at["telephone"], use="applicant:phone"),
        tools.fill_field(at["town"], use="applicant:location.city"),
        tools.fill_field(at["first_task"], use="answer:1"),
        tools.choose(at["size"], option="Half day"),
        tools.check(at["key:Yes"], True),
        tools.check(at["tool:Adapter"], True),
        tools.choose(at["How did you hear of the office?"], option="The team meeting"),
        tools.upload(at["plan"], "k-plan"),
    ]
    assert results[2]["value"] == "[applicant:email]"
    assert results[-1] == {
        "ok": True,
        "name": "plan.pdf",
        "shown": False,
        "note": results[-1]["note"],
    }
    after = tools.snapshot()
    never_shown([results, after])
    page = filling.page.page("snapshot", 200, ["#send"])
    held = {f["name"]: f["value"] for f in page["fields"]}
    assert held["email"] == APPLICANT["email"] and held["first_task"] == ANSWERS[0]["a"]

    done = tools.ready_for_review("All of it.", ["Which days are you in?"])
    assert done["stop"] is True
    fill = filling.state()
    assert fill["state"] == "needs_review" and fill["unanswered"] == ["Which days are you in?"]
    by_label = {f["label"]: f for f in fill["fields"]}
    assert by_label["E-mail"]["value"] == APPLICANT["email"]
    assert by_label["E-mail"]["from"] == "[applicant:email]"
    assert [s["kind"] for s in fill["shots"]][-1] == "review"
    assert [r.method for r in filling.browsing.form.requests if r.method != "GET"] == []
    with pytest.raises(ToolRefused, match="needs_review"):
        tools.snapshot()


def test_the_agents_own_words_and_emptying_a_box(filling):
    tools = filling.start()
    at = refs(tools.snapshot())
    assert tools.fill_field(at["town"], text="Riverside\nEnd")["value"] == "Riverside End"
    assert tools.fill_field(at["town"], text="")["value"] == ""
    assert values_of(filling.page, at["town"]) in ("", None)


@pytest.mark.parametrize(
    "args,why",
    [
        ({}, "one of text"),
        ({"text": "a", "use": "applicant:email"}, "one of text"),
        ({"use": "applicant:shoe_size"}, "no such value"),
        ({"use": "answer:9"}, "no such value"),
        ({"text": 4}, "string"),
        ({"text": "x" * 10001}, "10000"),
    ],
)
def test_what_fill_refuses(filling, args, why):
    tools = filling.start()
    at = refs(tools.snapshot())
    with pytest.raises(ToolRefused, match=why):
        tools.fill_field(at["first"], **args)
    assert not values_of(filling.page, at["first"])


def test_the_submit_button_and_keys_are_refused(filling):
    tools = filling.start()
    at = refs(tools.snapshot())
    for call in (
        lambda: tools.click(at["Send"]),
        lambda: tools.check(at["Send"], True),
        lambda: tools.choose(at["Send"], option="x"),
        lambda: tools.fill_field(at["Send"], text="x"),
    ):
        with pytest.raises(ToolRefused, match="submit button"):
            call()
    for key in ("Enter", " ", "a"):
        with pytest.raises(ToolRefused, match="not allowed"):
            tools.press(key)
    assert tools.press("Tab") == {"ok": True}


def test_refs_are_stale_after_a_click_until_the_next_snapshot(filling):
    tools = filling.start("submit.html")
    at = refs(tools.snapshot())
    assert tools.click(at["More about lockers"])["ok"] is True
    with pytest.raises(ToolRefused, match="snapshot"):
        tools.fill_field(at["first"], text="x")
    assert tools.fill_field(refs(tools.snapshot())["first"], text="x")["value"] == "x"


def test_navigate_stays_inside_the_form(filling):
    tools = filling.start()
    url = filling.browsing.form.url
    assert tools.navigate(url + "submit.html")["url"].endswith("submit.html")
    for bad in ("https://elsewhere.example.com/", "javascript:alert(1)", "file:///etc/hostname"):
        with pytest.raises(ToolRefused, match="outside"):
            tools.navigate(bad)


def test_materials_lists_names_and_reads_only_the_posting(filling):
    tools = filling.start()
    listed = tools.materials()
    assert [f["key"] for f in listed["files"]] == ["k-plan", "k-post"]
    assert listed["answers"][0] == {
        "name": "answer:1",
        "question": ANSWERS[0]["q"],
        "length": len(ANSWERS[0]["a"]),
    }
    never_shown(listed)
    assert tools.materials("k-post")["text"] == POSTING
    for key in ("k-plan", "../k-post", "notice.txt", "k-none"):
        with pytest.raises(ToolRefused, match="posting"):
            tools.materials(key)


def test_upload_takes_only_a_listed_key_into_a_file_field(filling):
    tools = filling.start()
    at = refs(tools.snapshot())
    for key in ("k-post", "../../etc/hostname", "plan.pdf"):
        with pytest.raises(ToolRefused, match="no such file"):
            tools.upload(at["plan"], key)
    with pytest.raises(ToolRefused, match="not a file input"):
        tools.upload(at["first"], "k-plan")


def test_the_applicant_tool_gives_names_only(filling):
    tools = filling.start()
    found = tools.applicant()
    assert {"name": "applicant:email", "about": "E-mail address", "length": 17} in found["names"]
    never_shown(found)


def test_needs_you_takes_a_picture_and_ends_the_agents_turn(filling):
    tools = filling.start()
    answer = tools.needs_you("unknown_question", f"Is {APPLICANT['email']} right?")
    assert answer["stop"] is True
    fill = filling.state()
    assert fill["reason"] == "unknown_question" and fill["shots"][-1]["kind"] == "needs_you"
    assert fill["detail"] == "Is [applicant:email] right?"
    with pytest.raises(ToolRefused, match="needs_you"):
        tools.needs_you("other", "")


def test_a_server_reason_is_not_the_agents_to_give(filling):
    tools = filling.start()
    with pytest.raises(ToolRefused, match="Unknown reason"):
        tools.needs_you("stopped", "")


def test_a_form_that_shows_errors_is_not_ready(filling):
    tools = filling.start()
    filling.browsing.host.conn.call(
        "Runtime.evaluate",
        {"expression": "document.body.insertAdjacentHTML('beforeend', "
                       "'<p role=alert>Give a name.</p>')"},
        session=filling.page.session,
    )  # fmt: skip
    with pytest.raises(ToolRefused, match="errors"):
        tools.ready_for_review()
    assert filling.state()["state"] == "filling"


def test_a_login_form_refuses_everything_on_it(filling):
    tools = filling.start("password.html")
    snapshot = tools.snapshot()
    assert snapshot["data"]["password"] and snapshot["hint"] == controller.HINT
    for field in snapshot["data"]["fields"]:
        for call in (
            lambda r=field["ref"]: tools.fill_field(r, use="applicant:email"),
            lambda r=field["ref"]: tools.check(r, True),
            lambda r=field["ref"]: tools.click(r),
        ):
            with pytest.raises(ToolRefused, match="password"):
                call()
        assert not values_of(filling.page, field["ref"])


def test_unlocked_tools_are_refused(filling):
    tools = filling.start()
    filling.browsing.host.unlock(filling.target, 60)
    for call in (tools.snapshot, tools.screenshot, tools.applicant):
        with pytest.raises(ToolRefused, match="person has the window"):
            call()


def test_a_closed_tab(filling):
    tools = filling.start()
    filling.browsing.host.close_tab(filling.target)
    with pytest.raises(ToolRefused, match="tab was closed"):
        tools.snapshot()


def test_the_rate_of_calls_and_pictures(filling, monkeypatch):
    tools = filling.start()
    monkeypatch.setattr(gates, "SHOTS_PER_MIN", 2)
    assert [tools.screenshot()["n"], tools.screenshot()["n"]] == [1, 2]
    with pytest.raises(ToolRefused, match="Slow down"):
        tools.screenshot()
    monkeypatch.setattr(gates, "CALLS_PER_MIN", 3)
    tools.applicant()
    with pytest.raises(ToolRefused, match="Slow down"):
        tools.applicant()


def test_a_file_name_cannot_leave_the_folder():
    assert handoff._file_name("../../a/b.pdf", "k") == "_.._a_b.pdf"
    assert handoff._file_name("", "k-1") == "k-1"


def test_no_picture_when_the_secrets_cannot_be_covered(filling, monkeypatch):
    tools = filling.start()
    at = refs(tools.snapshot())
    real = driver.CdpDriver.page
    monkeypatch.setattr(
        driver.CdpDriver,
        "page",
        lambda self, fn, *a: {"error": "no"} if fn == "mask" else real(self, fn, *a),
    )
    for call in (tools.screenshot, tools.ready_for_review):
        with pytest.raises(ToolRefused, match="could not be covered"):
            call()
    assert filling.state()["shots"] == [] and filling.state()["state"] == "filling"
    tools.fill_field(at["town"], text="x")  # the fill itself goes on
    tools.needs_you("other", "")
    assert filling.state()["state"] == "needs_you" and filling.state()["shots"] == []


def test_a_question_of_radio_buttons_is_one_row(filling):
    tools = filling.start()
    at = refs(tools.snapshot())
    tools.ready_for_review()
    [row] = [f for f in filling.state()["fields"] if f["kind"] == "radio"]
    assert (row["label"], row["filled"], row["value"]) == ("Do you need a locker key?", False, "")
    filling.store.transition(filling.fid, "failed", reason="stopped")

    tools = filling.start()
    at = refs(tools.snapshot())
    tools.check(at["key:No"], True)
    tools.ready_for_review()
    [row] = [f for f in filling.state()["fields"] if f["kind"] == "radio"]
    assert (row["filled"], row["value"], row["from"]) == (True, "No", "agent")


def test_the_choice_typed_into_a_list_is_one_line(filling, monkeypatch):
    tools = filling.start()
    at = refs(tools.snapshot())
    typed = []
    real = driver.CdpDriver.insert_text
    monkeypatch.setattr(
        driver.CdpDriver, "insert_text", lambda s, text: (typed.append(text), real(s, text))
    )
    with contextlib.suppress(ToolRefused):
        tools.choose(at["How did you hear of the office?"], option="The team\r\nmeeting")
    assert typed and not [t for t in typed if "\n" in t or "\r" in t]


def test_the_second_classifier_stands_alone(filling, monkeypatch):
    """The page's own flags say nothing: the rule in Python still refuses."""
    tools = filling.start("submit.html")
    send = refs(tools.snapshot())["Send"]
    real = driver.CdpDriver.page

    def blind(self, fn, *args):
        found = real(self, fn, *args)
        if fn == "findSubmit":
            return []
        return {**found, "submit": False} if fn == "describe" else found

    monkeypatch.setattr(driver.CdpDriver, "page", blind)
    with pytest.raises(ToolRefused, match="submit button"):
        tools.click(send)
