"""Names instead of values: what the agent may name, what it may see, what is hidden."""

import pytest

from orberad_browser_fill import values
from sample import APPLICANT

ANSWERS = [
    {"q": "Why this office?", "a": "Because the north windows get morning light."},
    {"q": "Which day can you help?", "a": ""},
]


def test_names_carry_no_values():
    listed = values.names(APPLICANT)
    text = str(listed)
    assert {"name": "applicant:email", "about": "E-mail address", "length": 17} in listed
    assert any(n["name"] == "applicant:name.full" for n in listed)
    for value in ("Alice", "alice@example.com", "555 0143", "Sampleton", "Four weeks"):
        assert value not in text
    assert values.standard(APPLICANT) == [{"name": "standard:1", "match": "notice period"}]


def test_resolve():
    assert values.resolve("applicant:name.full", APPLICANT, ANSWERS) == "Alice Example"
    assert values.resolve("answer:1", APPLICANT, ANSWERS) == ANSWERS[0]["a"]
    assert values.resolve("standard:1", APPLICANT, ANSWERS).startswith("Four weeks")
    for name in ("answer:2", "answer:3", "applicant:password", "email", "standard:2", ""):
        with pytest.raises(values.NoValue, match="There is no such value"):
            values.resolve(name, APPLICANT, ANSWERS)


def test_hidden_replaces_longest_first_without_case():
    hide = values.Hidden.of(APPLICANT, ANSWERS)
    page = {
        "text": "Signed: ALICE EXAMPLE <alice@example.com>",
        "list": [{"v": ANSWERS[0]["a"].lower()}, 3, None],
    }
    got = hide(page)
    assert got["text"] == "Signed: [applicant:name.full] <[applicant:email]>"
    assert got["list"] == [{"v": "[answer:1]"}, 3, None]


def test_short_values_are_not_searched_for():
    hide = values.Hidden.of({"name": {"first": "Bo"}})
    assert hide("A box of bolts") == "A box of bolts"


def field(ref="e1", value="", **kw):
    return {"ref": ref, "type": "text", "value": value, "filled": bool(value), **kw}


def test_shown_gives_the_agents_text_the_name_or_filled():
    shown = values.Shown()
    shown.wrote("e1", "Alice Example", "[applicant:name.full]", name="applicant:name.full")
    shown.wrote("e2", "labels", "labels")
    assert shown.field(field("e1", "Alice Example"))["value"] == "[applicant:name.full]"
    assert shown.field(field("e2", "labels"))["value"] == "labels"
    assert shown.field(field("e2", "Alice Example"))["value"] == "[filled]"
    assert shown.field(field("e3", "was there"))["value"] == "[filled]"
    assert shown.field(field("e3", ""))["value"] == ""
    assert shown.field(field("e4", "x", sensitive=True))["value"] == "[filled]"
    assert shown.source("e1", "Alice Example") == "[applicant:name.full]"
    assert shown.source("e2", "labels") == "agent"
    assert shown.source("e3", "was there") == "page" and shown.source("e5", "") == ""


def test_a_radio_chosen_by_a_name_hides_which_one_is_on():
    shown = values.Shown()
    shown.wrote("e1", "no", "[standard:1]", name="standard:1", group="locker")
    for ref, on in (("e1", True), ("e2", False)):
        got = shown.field(
            {"ref": ref, "type": "radio", "name": "locker", "checked": on, "value": "no"}
        )
        assert "checked" not in got
    plain = shown.field({"ref": "e3", "type": "radio", "name": "size", "checked": True})
    assert plain["checked"] is True
    shown.wrote("e2", "yes", "yes", group="locker")
    again = shown.field({"ref": "e2", "type": "radio", "name": "locker", "checked": True})
    assert again["checked"] is True
