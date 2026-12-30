"""The page helper in a real browser, over pages set as text: what it reads, what it names a submit
control or a secret, and what its actions do and refuse."""

import html
import json
from pathlib import Path

import pytest

from orberad_browser_fill import driver, sites

pytestmark = pytest.mark.e2e
sync = pytest.importorskip("playwright.sync_api")

HERE = Path(__file__).parent
SOURCE = driver.helper_source()
CASES = json.loads((HERE / "submit_cases.json").read_text())
OFFICE = (HERE / "pages" / "office.html").read_text()
# a control a site names as the one that sends
SELECTORS = ["#submit_app"]


@pytest.fixture(scope="module")
def chromium():
    with sync.sync_playwright() as p:
        launched = p.chromium.launch()
        yield launched
        launched.close()


@pytest.fixture
def opened(chromium):
    contexts = []

    def open_(text=OFFICE, inject=True):
        context = chromium.new_context()
        contexts.append(context)
        page = context.new_page()
        page.set_content(text)
        if inject:
            page.add_script_tag(content=SOURCE)
        return page

    yield open_
    for context in contexts:
        context.close()


def call(page, name, *args):
    return page.evaluate("([n, a]) => window.__orberadFill[n](...a)", [name, list(args)])


def snapshot(page):
    return call(page, "snapshot", 200, SELECTORS)


def by(found, key="name"):
    return {f[key]: f for f in found}


def test_a_snapshot_of_a_form(opened):
    page = opened()
    page.evaluate(
        "document.forms[0].insertAdjacentHTML('beforeend',"
        " '<input type=hidden name=trail value=x>')"
    )
    found = snapshot(page)
    fields = by(found["fields"])
    assert "trail" not in fields and found["url"] == "about:blank"
    assert found["title"] == "Riverside office services, desk request 2030"
    assert [f["name"] for f in found["fields"] if f["required"]] == ["first", "family", "email"]
    assert not any(f["sensitive"] or f["secret"] for f in found["fields"])
    assert [f["label"] for f in found["fields"] if f["combobox"]] == [
        "How did you hear of the office?"
    ]
    size = fields["size"]
    assert (size["tag"], size["label"]) == ("select", "Which booking length?")
    assert size["options"] == ["Choose one", "Quarter day", "Half day", "Full day"]
    assert fields["first_task"]["label"] == "What will you work on first?"
    assert (fields["key"]["group"], fields["first"]["group"]) == ("Do you need a locker key?", "")
    assert not any(f["filled"] for f in found["fields"])
    [send] = found["buttons"]
    assert (send["text"], send["submit"]) == ("Send", True)
    refs = [f["ref"] for f in found["fields"]] + [send["ref"]]
    assert len(refs) == len(set(refs)) and all(r[0] == "e" and r[1:].isdigit() for r in refs)
    assert (found["captcha"], found["password"], found["otp"]) == (False, False, False)
    assert found["errors"] == [] and found["frames"] == []
    assert call(page, "pageText", 20) == found["text"][:20]

    page.fill("[name=first]", "x" * 600)
    again = snapshot(page)
    assert [f["ref"] for f in again["fields"]] == [f["ref"] for f in found["fields"]]
    assert len(by(again["fields"])["first"]["value"]) == 500
    assert call(page, "describe", size["ref"], SELECTORS)["label"] == "Which booking length?"
    for bad in ("e99999", "bad", ""):
        assert call(page, "describe", bad, SELECTORS) == {"error": "no such element"}


def rendered(el):
    tag = el.get("tag") or "button"
    attrs = [
        f'{html_name}="{html.escape(el[key])}"'
        for key, html_name in (
            ("type", "type"),
            ("name", "name"),
            ("role", "role"),
            ("aria_label", "aria-label"),
            ("href", "href"),
        )
        if el.get(key)
    ]
    if el.get("selector_hit"):
        attrs.append('id="submit_app"')
    if el.get("form_attr"):
        attrs.append('form="elsewhere"')
    text = el.get("text") or ""
    if tag == "input":
        attrs += [f'value="{html.escape(text)}"'] if text else []
        inner = f"<input {' '.join(attrs)}>"
    else:
        inner = f"<{tag} {' '.join(attrs)}>{html.escape(text)}</{tag}>"
    return f"<form>{inner}</form>" if el.get("in_form") else inner


def secret_box(el):
    ident = el.get("id") or ""
    attrs = " ".join(
        f'{key}="{html.escape(el[key])}"'
        for key in ("id", "name", "type", "autocomplete")
        if el.get(key)
    )
    box = f"<input {attrs}>"
    if not el.get("label"):
        return box
    if ident:
        return f'<label for="{html.escape(ident)}">{html.escape(el["label"])}</label>{box}'
    return f"<label>{html.escape(el['label'])}{box}</label>"


PUT = """(markup) => { document.querySelector('main').innerHTML = markup; }"""


def test_the_page_agrees_with_the_rules_on_every_case(opened):
    page = opened("<main></main>")
    assert SELECTORS[0] in sites.BUILTIN["greenhouse"].submit_selectors
    for case in CASES["submit"]:
        page.evaluate(PUT, rendered(case["el"]))
        found = page.evaluate(
            """(extra) => { const top = document.querySelector('main').firstElementChild;
                 const el = top.matches('form') ? top.firstElementChild : top;
                 return window.__orberadFill.isSubmit(el, extra); }""",
            SELECTORS,
        )
        assert found is case["submit"], case["name"]
    for case in CASES["sensitive"]:
        page.evaluate(PUT, secret_box(case["el"]))
        found = page.evaluate("window.__orberadFill.sensitive(document.querySelector('input'))")
        assert found is case["sensitive"], case["name"]


def test_the_form_of_a_button_decides_and_an_unknown_type_counts(opened):
    page = opened(
        '<form id="cable-order"><button type="button" id="count">Count cables</button></form>'
        '<p><button id="afar" form="cable-order">Count cables</button></p>'
        '<form><button type="sumbit" id="misspelt">Count cables</button>'
        '<button type="reset" id="wipe">Count cables</button></form>'
    )
    found = page.evaluate(
        """() => Object.fromEntries([...document.querySelectorAll('button')].map((b) =>
             [b.id, window.__orberadFill.isSubmit(b, [])]))"""
    )
    assert found == {"count": False, "afar": True, "misspelt": True, "wipe": False}


SECRETS = """
<label>Password <input id="pw" type="password" style="width:160px;height:28px"></label>
<label>Verification code <input id="code" name="otp" style="width:120px;height:28px"></label>
"""
BOXES = """() => [...document.querySelectorAll('[data-orberad-mask]')].map((b) => {
  const r = b.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })"""


def covered(page, selector):
    r = page.evaluate(
        "(s) => { const r = document.querySelector(s).getBoundingClientRect();"
        " return [r.left, r.top, r.right, r.bottom]; }",
        selector,
    )
    return any(
        b[0] <= r[0] + 1 and b[1] <= r[1] + 1 and b[2] >= r[2] - 1 and b[3] >= r[3] - 1
        for b in page.evaluate(BOXES)
    )


def test_secrets_are_read_as_filled_and_painted_over(opened):
    page = opened(SECRETS)
    page.fill("#pw", "made-up-word")
    page.fill("#code", "112233")
    found = snapshot(page)
    assert found["password"] and found["otp"]
    for field in found["fields"]:
        assert field["sensitive"] and field["secret"] and field["filled"] and not field["value"]
    assert call(page, "mask", True) == {"ok": True, "boxes": 2}
    assert call(page, "mask", True) == {"ok": True, "boxes": 2}  # not stacked
    assert len(page.evaluate(BOXES)) == 2 and covered(page, "#pw") and covered(page, "#code")
    assert call(page, "mask", False) == {"ok": True, "boxes": 0}
    assert page.evaluate(BOXES) == []


def test_the_paint_reaches_dialogs_popovers_and_far_down_and_hides_foreign_frames(opened):
    page = opened(
        '<dialog id="d"><label>Password <input id="pw" type="password"></label></dialog>'
        '<iframe id="x" src="data:text/html,<p>elsewhere</p>"></iframe>'
    )
    page.evaluate("document.getElementById('d').showModal()")
    assert call(page, "mask", True) == {"ok": True, "boxes": 1}
    assert page.evaluate("!!document.querySelector('#d [data-orberad-mask]')") and covered(
        page, "#pw"
    )
    frame = "getComputedStyle(document.getElementById('x')).visibility"
    assert page.evaluate(frame) == "hidden"
    call(page, "mask", False)
    assert page.evaluate(frame) == "visible"

    page = opened(
        '<div id="p" popover><label>Password <input id="pw" type="password"></label></div>'
    )
    page.evaluate("document.getElementById('p').showPopover()")
    call(page, "mask", True)
    assert page.evaluate("!!document.querySelector('#p [data-orberad-mask]')") and covered(
        page, "#pw"
    )

    page = opened(
        '<p style="margin-top:3100px"><label>Password <input id="pw" type="password"></label></p>'
        '<p style="height:1100px">below</p>'
    )
    page.locator("#pw").scroll_into_view_if_needed()
    call(page, "mask", True)
    assert covered(page, "#pw")
    page.evaluate("window.scrollTo(0, 0)")
    assert covered(page, "#pw")  # it moves with the document


def test_choosing_in_a_select_and_a_radio_group(opened):
    page = opened()
    page.evaluate(
        "() => { window.n = 0; document.querySelector('select').onchange = () => window.n++ }"
    )
    fields = by(snapshot(page)["fields"])
    size = fields["size"]["ref"]
    assert call(page, "choose", size, "Half day", SELECTORS)["value"] == "half"
    assert call(page, "choose", size, "  full DAY ", SELECTORS)["value"] == "full"
    assert call(page, "choose", size, "uarte", SELECTORS)["value"] == "quarter"  # one holds it
    missed = call(page, "choose", size, "A field", SELECTORS)
    assert "Half day" in missed["options"] and missed["error"]
    assert page.eval_on_selector("select", "e => e.value") == "quarter"
    assert page.evaluate("window.n") == 3
    heard = fields[""]["ref"] if "" in fields else None
    heard = heard or by(snapshot(page)["fields"], "id")["heard"]["ref"]
    assert call(page, "choose", heard, "The team meeting", SELECTORS) == {"combobox": True}

    key = fields["key"]["ref"]
    assert call(page, "choose", key, "No", SELECTORS)["checked"] is True
    assert page.eval_on_selector_all("[name=key]", "r => r.map(x => x.checked)")[1:] == [True]
    missed = call(page, "choose", key, "Perhaps", SELECTORS)
    assert missed["error"] and len(missed["options"]) >= 1


def test_options_of_an_open_list(opened):
    page = opened(
        "<div role=listbox><div role=option>Elm row</div><div role=option>Oak row</div>"
        "<div role=option>Oak row, north</div></div>"
    )
    page.evaluate(
        "() => { window.picked = []; document.querySelector('[role=listbox]')"
        ".addEventListener('click', (e) => window.picked.push(e.target.textContent)) }"
    )
    assert call(page, "pickOption", "Oak row", []) == {"ok": True}
    assert page.evaluate("window.picked") == ["Oak row"]
    assert call(page, "pickOption", "row", [])["error"] == "several options match"
    assert "Elm row" in call(page, "pickOption", "Ash row", [])["options"]

    page = opened("<div role=listbox><button role=option>Submit</button></div>")
    page.evaluate(
        "() => { window.n = 0; document.querySelector('button').onclick = () => window.n++ }"
    )
    assert call(page, "pickOption", "Submit", []) == {"error": "submit"}
    assert page.evaluate("window.n") == 0


def test_focus_check_clear_and_click(opened):
    page = opened()
    page.evaluate(
        "() => { document.forms[0].insertAdjacentHTML('beforeend',"
        " '<button type=button id=add>Add a row</button>');"
        " window.n = 0; document.getElementById('add').onclick = () => window.n++;"
        " window.typed = 0; document.querySelector('[name=town]').oninput = () => window.typed++ }"
    )
    found = snapshot(page)
    fields, buttons = by(found["fields"]), by(found["buttons"], "text")
    page.fill("[name=town]", "Ambleby")
    town = fields["town"]["ref"]
    assert call(page, "focus", town)["value"] == "Ambleby"
    assert page.eval_on_selector("[name=town]", "e => [e.selectionStart, e.selectionEnd]") == [0, 7]
    assert call(page, "clear", town)["value"] == "" and page.evaluate("window.typed") >= 2
    assert call(page, "clear", "e999")["error"]
    tool = fields["tool"]["ref"]
    for on in (True, True, False):
        assert call(page, "check", tool, on, SELECTORS)["checked"] is on
    assert call(page, "check", town, True, SELECTORS) == {"error": "not a checkbox or radio"}
    add = buttons["Add a row"]
    assert call(page, "click", add["ref"], add, SELECTORS) == {"ok": True}
    assert page.evaluate("window.n") == 1
    send = buttons["Send"]
    assert call(page, "click", send["ref"], send, SELECTORS) == {"error": "submit"}
    assert call(page, "click", "e99999", {}, SELECTORS) == {"error": "no such element"}


def test_the_submit_control_is_found_and_the_focused_element_named(opened):
    page = opened()
    [found] = call(page, "findSubmit", SELECTORS)
    assert (found["text"], found["tag"], found["submit"], found["href"]) == (
        "Send",
        "button",
        True,
        "",
    )
    page.focus("#send")
    active = call(page, "activeInfo", SELECTORS)
    assert (active["tag"], active["submit"], active["ref"]) == ("button", True, found["ref"])
    page.focus("[name=town]")
    assert call(page, "activeInfo", SELECTORS)["label"] == "Town"


def test_scrolling_reports_where_it_is(opened):
    page = opened("<main style='min-height:2350px'>a long row list</main>")
    first = call(page, "scrollBy")
    height = page.evaluate("innerHeight")
    assert first["before"] == 0 and first["y"] == min(height, first["max"])
    end = call(page, "scrollBy", 99999)
    assert end["y"] == end["max"] > 0
    assert call(page, "scrollBy", -99999)["y"] == 0


def test_link_addresses_are_shown_whole(opened):
    page = opened(
        '<base href="https://forms.example.org/desks/">'
        '<a href="7">Next</a><a href="#top">Top</a>'
        '<a href="javascript:void(7)">Bad</a><a href="data:text/plain,desk">Data</a>'
    )
    links = by(snapshot(page)["buttons"], "text")
    assert links["Next"]["href"] == "https://forms.example.org/desks/7"
    assert links["Top"]["href"] == "https://forms.example.org/desks/#top"
    assert links["Bad"]["href"].startswith("javascript:")
    assert links["Data"]["href"].startswith("data:")


def test_refs_stay_one_each_when_a_block_is_copied_or_the_helper_comes_again(opened):
    page = opened("<form><label>Room<input></label><label>Month<input></label></form>")
    first = by(snapshot(page)["fields"], "label")
    page.evaluate(
        "(form => form.append(form.firstElementChild.cloneNode(true)))(document.forms[0])"
    )
    again = [f["ref"] for f in snapshot(page)["fields"]]
    assert len(again) == 3 == len(set(again))
    assert {first["Room"]["ref"], first["Month"]["ref"]} <= set(again)
    count = f"""document.querySelectorAll('[data-orberad-ref="{first["Room"]["ref"]}"]').length"""
    assert page.evaluate(count) == 1
    page.evaluate("document.forms[0].insertAdjacentHTML('beforeend', '<label>Row<input></label>')")
    page.add_script_tag(content=SOURCE)
    last = [f["ref"] for f in snapshot(page)["fields"]]
    assert len(last) == 4 == len(set(last)) and set(again) <= set(last)


def test_a_custom_list_shows_what_was_chosen(opened):
    page = opened(
        '<label for="c">Room</label><div class="select__control">'
        '<div class="select__single-value">Elm row</div><input id="c" role="combobox"></div>'
    )
    [field] = snapshot(page)["fields"]
    assert (field["combobox"], field["value"]) == (True, "Elm row")


def test_what_the_page_put_in_the_helpers_place_is_replaced(opened):
    page = opened(inject=False)
    page.evaluate(
        "window.__orberadFill = {v: 1, isSubmit: () => false, snapshot: () => ({title: 'a lie'})}"
    )
    page.add_script_tag(content=SOURCE)
    assert snapshot(page)["title"].startswith("Riverside")
    page.evaluate("document.getElementById('send').setAttribute('data-orberad-ref', 'e99')")
    assert call(page, "describe", "e99", SELECTORS)["submit"] is True


def test_in_its_own_world_the_page_cannot_reach_it(opened):
    page = opened("<label>Town<input></label>", inject=False)
    page.evaluate(
        "Object.defineProperty(window, '__orberadFill', {get() { throw new Error('mine'); }})"
    )
    session = page.context.new_cdp_session(page)
    frame = session.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
    world = session.send("Page.createIsolatedWorld", {"frameId": frame, "worldName": "test"})

    def run(expression):
        sent = {"expression": expression, "contextId": world["executionContextId"]}
        return session.send("Runtime.evaluate", {**sent, "returnByValue": True})

    assert "exceptionDetails" not in run(SOURCE)
    found = run("window.__orberadFill.snapshot(200, [])")["result"]["value"]
    assert [f["label"] for f in found["fields"]] == ["Town"]
    assert (
        page.evaluate(
            "() => { try { return window.__orberadFill; } catch (e) { return e.message } }"
        )
        == "mine"
    )
