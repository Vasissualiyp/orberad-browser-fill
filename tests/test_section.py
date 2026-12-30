"""The page itself over a real server and browser: every state of a fill at 1280 and 390 pixels,
light and dark. Pictures are written only when ORBERAD_SHOTS names a folder."""

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from orberad.testing import browser

from filling import refs
from serving import serve

pytestmark = pytest.mark.e2e
expect = pytest.importorskip("playwright.sync_api").expect

SIZES = {"wide": {"viewport": {"width": 1280, "height": 860}}, "phone": browser.PHONE}
# read before the tests' environment is cleared
SHOTS = os.environ.get("ORBERAD_SHOTS")
VIEW = {"url": "http://127.0.0.1:6080/vnc.html", "password": "tulip-12"}


class Look:
    def __init__(self, page, served, name) -> None:
        self.page, self.served, self.name = page, served, name
        self.folder = SHOTS

    def open(self, app_id="desk-7"):
        self.page.goto(f"{self.served.server.url}app/x/job-applications?id={app_id}")
        detail = self.page.get_by_test_id("ja-detail")
        expect(detail).to_be_visible()
        return detail

    def id(self, test_id):
        return self.page.get_by_test_id(test_id)

    def shot(self, state, at=None, tall=False) -> None:
        """What the person sees with `at` scrolled to the top; `tall` also the whole sheet."""
        if at is not None:
            at.evaluate("el => el.scrollIntoView({block: 'start'})")
        self.sound()
        if not self.folder:
            return
        Path(self.folder).mkdir(parents=True, exist_ok=True)
        path = Path(self.folder) / f"{state}-{self.name}.png"
        self.page.mouse.move(0, 0)
        self.page.screenshot(path=path, animations="disabled")
        if tall:
            size = self.page.viewport_size
            self.page.set_viewport_size({"width": size["width"], "height": 2400})
            self.page.screenshot(path=path.with_stem(path.stem + "-tall"), animations="disabled")
            self.page.set_viewport_size(size)

    def sound(self) -> None:
        """No sideways scroll, and every button of ours is large enough and whole."""
        # polled from here: the page's policy allows no script made from text
        loaded = (
            "[...document.querySelectorAll('.bf-section img, .bf-viewer img')]"
            ".every((img) => img.complete && img.naturalWidth > 0)"
        )
        for _ in range(100):
            if self.page.evaluate(loaded):
                break
            self.page.wait_for_timeout(100)
        assert self.page.evaluate(loaded)
        assert self.page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        found = self.page.evaluate(
            """() => [...document.querySelectorAll(
                 '.bf-section .btn, .bf-sheet .btn, .bf-viewer .btn, .bf-newest, .bf-thumb')]
               .filter((el) => el.offsetParent)
               .map((el) => [el.textContent || el.className, el.getBoundingClientRect().height,
                             el.scrollWidth - el.clientWidth])"""
        )
        least = 44 if self.name.startswith("phone") else 32
        small = [f for f in found if f[1] < least - 0.5]
        cut = [f for f in found if f[2] > 1 and "bf-" not in f[0]]
        assert not small and not cut, (small, cut)
        wide = self.page.evaluate(
            """() => [...document.querySelectorAll('.sheet-body, .bf-section, .bf-section *')]
               .filter((el) => el.clientWidth > 1 && el.scrollWidth > el.clientWidth + 1
                 && !el.matches('input, textarea, .bf-newest, .bf-thumb'))
               .map((el) => el.className)"""
        )
        assert wide == []


@pytest.fixture
def shown(jobs_tree, tmp_path, chromium_path):
    found, close = serve(tmp_path, chromium_path, pages=True)
    yield found
    close()


@pytest.fixture(params=[(s, t) for s in SIZES for t in ("light", "dark")], ids="-".join)
def look(request, shown):
    served = shown
    size, theme = request.param
    with browser.browser_page(viewport=SIZES[size], color_scheme=theme, timezone_id="UTC") as page:
        watch = browser.watch_console(page)
        browser.paired_page(served.server, page, served.server.pair_link())
        served.flow.host.view = lambda: VIEW
        yield Look(page, served, f"{size}-{theme}")
        browser.assert_clean(watch)


def fill_some(tools):
    found = refs(tools.snapshot())
    tools.fill_field(found["first"], use="applicant:name.first")
    tools.fill_field(found["email"], use="applicant:email")
    tools.fill_field(found["first_task"], use="answer:1")
    tools.choose(found["size"], "Half day")


def test_from_the_start_to_the_persons_submit(look):
    page, served = look.page, look.served
    look.open()
    look.id("ja-ext-browser-fill.start").click()
    sheet = look.id("bf-sheet")
    expect(sheet.get_by_test_id("bf-page")).to_contain_text("127.0.0.1/desks/7/office.html")
    expect(sheet).to_contain_text("The agent fills it in. You submit it.")
    expect(look.id("bf-start")).to_be_enabled()
    expect(look.id("bf-warning")).to_contain_text("nobody can submit in it")
    look.shot("01-start-sheet")

    look.id("bf-start").click()
    section = look.id("bf-section")
    expect(look.id("bf-state")).to_have_text("filling")
    expect(look.id("bf-act-stop")).to_be_visible()
    expect(look.id("ja-ext-browser-fill.start")).to_have_count(0)
    expect(look.id("bf-window")).to_contain_text("You have nothing to do yet")
    look.shot("02-filling", look.id("bf-window"))
    [fid] = [f["id"] for f in served.get("fills").json()["fills"]]
    served.agents[served.stored(fid)["agent"]] = "working"

    tools = served.flow.controller(fid)
    fill_some(tools)
    tools.needs_you("captcha", "A picture puzzle stands above the button.")
    expect(look.id("bf-state")).to_have_text("needs you", timeout=12_000)
    expect(look.id("bf-window")).to_contain_text("The window is locked")
    expect(look.id("bf-top-unlock")).to_have_count(0)  # the one below is near enough
    expect(section.locator(".bf-newest img")).to_be_visible()
    look.shot("03-needs-you", section, tall=True)

    look.id("bf-act-continue").click()
    look.id("bf-note").fill("my code is 493817")
    look.id("bf-note-send").click()
    expect(look.id("bf-note-error")).to_contain_text("Never write a password or a code")
    expect(section).to_contain_text("your viewer devices can read")
    look.shot("04-continue", look.id("bf-note"))
    look.id("bf-note").fill("The puzzle is gone, go on.")
    look.id("bf-note-send").click()
    expect(look.id("bf-state")).to_have_text("filling")
    assert served.sent and "go on" in served.sent[-1][1]

    served.flow.controller(fid).ready_for_review("All done.", ["Do you need a locker key?"])
    expect(look.id("bf-state")).to_have_text("ready for you", timeout=12_000)
    expect(look.id("bf-field").first).to_be_visible()
    expect(look.id("bf-unanswered")).to_contain_text("locker key")
    rows = look.id("bf-field").all_inner_texts()
    rows = [" | ".join(row.split("\n")) for row in rows]
    assert "Which booking length? | Half day | the agent’s words" in rows
    assert "Do you need a locker key? | not answered" in rows
    expect(look.id("bf-missing")).to_have_text("1 required field is empty: Family name")
    expect(section.locator(".bf-missing")).to_have_count(1)
    expect(look.id("bf-top-unlock")).to_be_visible()
    expect(look.id("bf-window")).to_contain_text("does nothing until you unlock it")
    look.shot("05-review-locked", section, tall=True)
    look.shot("06-review-buttons", look.id("bf-act-unlock"))

    section.locator(".bf-newest").click()
    expect(look.id("bf-viewer")).to_be_visible()
    expect(look.id("bf-full")).to_be_visible()
    look.shot("07-viewer")
    page.keyboard.press("ArrowLeft")
    expect(look.id("bf-caption")).not_to_be_empty()
    page.keyboard.press("Escape")
    expect(look.id("bf-viewer")).to_have_count(0)
    expect(section).to_be_visible()  # the sheet under it stayed

    look.id("bf-top-unlock").click()
    expect(look.id("bf-window")).to_contain_text("The window is open for you until ")
    expect(look.id("bf-top-lock")).to_be_visible()
    ends = datetime.fromtimestamp(served.stored(fid)["unlocked_until"], UTC)
    expect(look.id("bf-window")).to_contain_text(f"until {ends:%H:%M}.")
    expect(look.id("bf-act-lock")).to_contain_text("min left")
    look.shot("08-unlocked", look.id("bf-window"))
    look.id("bf-view").click()
    expect(look.id("bf-password")).to_have_text("••••••••")
    look.shot("09-remote-view", look.id("bf-password"))
    look.id("bf-act-lock").click()
    expect(look.id("bf-window")).to_contain_text("locked")

    look.id("bf-act-submitted").click()
    expect(page.get_by_role("button", name="Yes, I submitted it")).to_be_visible()
    look.shot("10-ask-submitted")
    page.get_by_role("button", name="Yes, I submitted it").click()
    expect(look.id("bf-state")).to_have_text("submitted")
    expect(look.id("bf-step")).to_contain_text("marked as applied")
    expect(look.id("bf-act-start")).to_be_visible()
    expect(look.id("bf-remote")).to_have_count(0)  # its window is gone
    look.shot("11-submitted", section, tall=True)
    assert served.source.steps == ["desk-7"]


def test_stopped_and_the_chip_of_the_row(look):
    page, served = look.page, look.served
    fill = served.start()
    served.flow.controller(fill["id"]).needs_you("login", "It asks to sign in.")
    page.goto(f"{served.server.url}app/x/job-applications")
    chip = page.get_by_text("form: needs you").first
    expect(chip).to_be_visible()
    look.shot("12-row-chip")

    look.open()
    look.id("bf-act-stop").click()
    page.get_by_role("button", name="Stop", exact=True).last.click()
    expect(look.id("bf-state")).to_have_text("failed")
    expect(look.id("bf-act-start")).to_be_visible()
    look.shot("13-failed", look.id("bf-section"))


def test_what_stands_in_the_way_is_said(look):
    look.open("desk-8")
    expect(look.id("ja-ext-browser-fill.start")).to_have_count(0)  # no site for its address
    look.open("desk-7")
    look.id("ja-ext-browser-fill.start").click()
    look.id("bf-url").fill("https://elsewhere.example.com/form")
    look.id("bf-url").press("Tab")
    expect(look.id("bf-problems")).to_be_visible()
    expect(look.id("bf-start")).to_be_disabled()
    look.shot("14-problem", look.id("bf-url"))


def test_the_password_the_full_size_and_a_change_made_elsewhere(shown):
    """One size is enough: what these do does not depend on it."""
    fill = shown.start()
    fid = fill["id"]
    shown.flow.controller(fid).needs_you("captcha", "A picture puzzle.")
    with browser.browser_page(viewport=SIZES["wide"]) as page:
        watch = browser.watch_console(page)
        watch.allow("409")
        browser.paired_page(shown.server, page, shown.server.pair_link())
        shown.flow.host.view = lambda: VIEW
        look = Look(page, shown, "wide-light")
        look.open()
        look.id("bf-view").click()
        page.get_by_role("button", name="Show", exact=True).click()
        expect(look.id("bf-password")).to_have_text("tulip-12")
        page.get_by_role("button", name="Hide").click()
        expect(look.id("bf-password")).to_have_text("••••••••")

        look.id("bf-section").locator(".bf-newest").click()
        width = "el => el.getBoundingClientRect().width / el.naturalWidth"
        page.get_by_role("button", name="100%").click()
        assert abs(look.id("bf-full").evaluate(width) - 1) < 0.01
        page.get_by_role("button", name="Fit width").click()
        assert abs(look.id("bf-full").evaluate(width) - 1) > 0.01
        page.get_by_role("button", name="Close the picture").click()
        expect(look.id("bf-viewer")).to_have_count(0)

        # the fill moves on before the person's click arrives
        shown.flow.store.transition(fid, "failed", reason="stopped", event=("failed", "gone"))
        look.id("bf-act-unlock").click()
        expect(page.locator(".toast").filter(has_text="Not done")).to_be_visible()
        expect(look.id("bf-state")).to_have_text("failed")
        expect(look.id("bf-act-unlock")).to_have_count(0)
        browser.assert_clean(watch)
