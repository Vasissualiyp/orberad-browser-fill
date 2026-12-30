"""More ways out of a locked page: many windows at once, requests with a body that look like a
question, a page that asks the person something, a heartbeat that has stopped, and reports."""

import threading
import time

import pytest

from browsing import ARGS, RESOLVER, Browsing
from formserver import FormServer
from orberad_browser_fill import policy
from orberad_browser_fill.driver import DriverError
from test_attacks import SETTLE, nothing_sent, press, script

pytestmark = pytest.mark.e2e


def test_many_windows_carry_nothing_out(browsing):
    """A refused window runs for a moment before it is closed: nothing of it may leave, with what
    was typed in the address or in a form that is sent to it."""
    _, d = browsing.open("get.html")
    for text in ("Clear labels", "Sampleton"):
        browsing.host.typed(d.target, text)
    script(
        browsing,
        d,
        """for (let i = 0; i < 25; i++) {
          open('opened.html?a=Clear+labels&b=Sampleton&n=' + i);
          open('send?n=' + i, '_blank', 'noopener');
          open('about:blank')?.fetch('send?w=' + i, {method: 'POST', body: 'x'}).catch(() => {});
          for (const method of ['get', 'post']) {
            f.target = 'w' + method + i; f.method = method; f.submit();
          }
        }""",
    )
    nothing_sent(browsing, "get.html")
    assert d.url().startswith(browsing.form.url)
    assert len(browsing.host.guard.tabs) <= 2


@pytest.mark.parametrize("mode", ["cors", "same-origin"])
def test_a_question_with_a_body(browsing, mode):
    _, d = browsing.open("submit.html")
    script(
        browsing,
        d,
        f"fetch('send', {{method: 'OPTIONS', mode: '{mode}', body: 'first=Alice'}}).catch(() => 0)",
    )
    nothing_sent(browsing, "submit.html")


@pytest.mark.parametrize("ask", ["alert('Hello')", "confirm('Send it?')", "prompt('Your code?')"])
def test_a_page_that_asks_is_answered_with_no(browsing, ask):
    browsing.form.pages["ask.html"] = (
        "<button type='button' onclick=\"document.title = 'said ' + "
        + ask.replace('"', "'")
        + '">Next desk</button>'
    )
    _, d = browsing.open("ask.html")
    assert press(browsing, d, browsing.ref(d, "Next desk")) == {"ok": True}
    assert script(browsing, d, "document.title") in ("said undefined", "said false", "said null")


def test_a_page_that_does_not_want_to_be_left_is_left(browsing):
    _, d = browsing.open("submit.html")
    script(browsing, d, "onbeforeunload = (e) => { e.preventDefault(); return 'Stay?'; }")
    d.navigate(browsing.form.url + "office.html")
    assert d.url().endswith("office.html")
    nothing_sent(browsing, "submit.html", "office.html")


def test_nothing_leaves_between_a_stale_heartbeat_and_the_end(browsing):
    """The guard decides requests without the heartbeat: a page that sends all the time gets
    nothing out until the browser is gone, and the tools stop at once."""
    target, d = browsing.open("submit.html")
    script(browsing, d, "setInterval(() => fetch('send', {method: 'POST'}).catch(() => 0), 20)")
    browsing.ticking = False
    deadline = time.monotonic() + 5
    while browsing.host.guard_ready(target):
        assert time.monotonic() < deadline
        time.sleep(0.1)
    script(browsing, d, "document.getElementById('send').click()")
    time.sleep(4)  # older than twice the limit now
    browsing.ticking = True
    deadline = time.monotonic() + 15
    while browsing.host.running():
        assert time.monotonic() < deadline
        time.sleep(0.1)
    nothing_sent(browsing, "submit.html")


REPORTS = """<!doctype html>
<meta http-equiv="Content-Security-Policy" content="img-src 'none'; report-uri send?csp">
<link rel="prefetch" href="send?prefetch=1"><link rel="preconnect" href="/">
<script type="speculationrules">{"prerender": [{"source": "list", "urls": ["send"]}]}</script>
<img src="none.png"><p>Reports.</p>"""


def test_reports_prefetch_and_prerender(browsing):
    browsing.form.pages["reports.html"] = REPORTS
    browsing.open("reports.html")
    time.sleep(SETTLE)
    sent = [r for r in browsing.form.requests if r.method != "GET"]
    assert sent == [], [(r.method, r.path, r.query) for r in sent]


def test_a_new_browser_is_locked_like_the_first(browsing):
    target, _ = browsing.open("submit.html")
    browsing.host.unlock(target, 60)
    browsing.host.stop("server")
    again, d = browsing.open("submit.html")
    assert not browsing.host.unlocked(again) and not browsing.host.has_tab(target)
    script(browsing, d, "document.getElementById('send').click()")
    script(browsing, d, "document.querySelector('form').submit()")
    nothing_sent(browsing, "submit.html")


def test_a_closed_pipe_while_a_page_sends(browsing):
    _, d = browsing.open("submit.html")
    script(browsing, d, "setInterval(() => fetch('send', {method: 'POST'}).catch(() => 0), 1)")
    threading.Timer(0.3, browsing.host.conn.close).start()
    time.sleep(1)
    with pytest.raises(DriverError):
        d.url()
    nothing_sent(browsing, "submit.html")


WAYS = {
    "fetch": "fetch(to, {method: 'POST', body: 'x', mode: 'no-cors'}).catch(() => 0)",
    "beacon": "navigator.sendBeacon(to, 'x')",
    "image": "new Image().src = to",
    "form": "document.forms[0].submit()",
}
PLACES = {
    "sandboxed text": "f.sandbox = 'allow-scripts allow-forms'; f.srcdoc = html",
    "sandboxed blob": "f.sandbox = 'allow-scripts allow-forms'; f.src = blob",
    "sandboxed data": "f.sandbox = 'allow-scripts allow-forms'; f.src = data",
    "text": "f.srcdoc = html",
    "data": "f.src = data",
    "credentialless": "f.credentialless = true; f.srcdoc = html",
    "nested": "f.srcdoc = `<iframe sandbox='allow-scripts allow-forms' "
    "srcdoc=\"${html.replaceAll('\"', '&quot;')}\"></iframe>`",
}


def frames_page(to: str, how: str, place: str) -> str:
    """Eight frames that send at once in their first script, each in the way `how`."""
    inner = (
        f'<form method="post" action="{to}"></form>'
        f'<script>const to = "{to}"; {WAYS[how]}<\\/script>'
    )
    return f"""<!doctype html><p>Frames.</p><script>
      const html = '{inner.replace("'", chr(92) + "'")}';
      const blob = URL.createObjectURL(new Blob([html], {{type: 'text/html'}}));
      const data = 'data:text/html,' + encodeURIComponent(html);
      for (let i = 0; i < 8; i++) {{
        const f = document.createElement('iframe'); {PLACES[place]}; document.body.append(f);
      }}</script>"""


@pytest.mark.parametrize("place", PLACES)
def test_a_frame_that_sends_in_its_first_script(browsing, place):
    """Chromium would run a sandboxed frame with its text in the page before the guard knows it."""
    to = browsing.form.url + "send?a=1"
    for how in WAYS:
        browsing.form.pages[f"{how}.html"] = frames_page(to, how, place)
    browsing.open("fetch.html")
    pages = ["fetch.html"]
    for how in ("beacon", "form"):
        browsing.host.open_tab(browsing.form.url + f"{how}.html", browsing.site)
        pages.append(f"{how}.html")
    nothing_sent(browsing, *pages)
    assert browsing.host.running()


@pytest.mark.parametrize("place", PLACES)
def test_the_same_frames_send_in_an_unlocked_window(browsing, place):
    """The attack above is a real one."""
    browsing.form.pages["fetch.html"] = frames_page(browsing.form.url + "send?a=1", "fetch", place)
    target, d = browsing.open("submit.html")
    browsing.host.unlock(target, 60)
    d.navigate(browsing.form.url + "fetch.html")
    deadline = time.monotonic() + 8
    while not [r for r in browsing.form.requests if r.method == "POST"]:
        assert time.monotonic() < deadline
        time.sleep(0.1)


def test_an_image_in_a_sandboxed_frame_passes_the_guard(browsing):
    """With what was typed in its address it does not leave."""
    to = browsing.form.url + "pic?a=Clear+labels&b=Sampleton"
    target, d = browsing.open("submit.html")
    for text in ("Clear labels", "Sampleton"):
        browsing.host.typed(target, text)
    browsing.form.pages["image.html"] = frames_page(to, "image", "sandboxed text")
    d.navigate(browsing.form.url + "image.html")
    nothing_sent(browsing, "submit.html", "image.html")


def test_a_frame_of_another_site(tmp_path, chromium_path, monkeypatch):
    """It has a process of its own. It is paused before its first script, and its frames too."""
    args = tuple(f"{a} , EXCLUDE 127.0.0.2" if a == RESOLVER else a for a in ARGS)
    browsing = Browsing(tmp_path / "plugins", chromium_path, args)
    other = FormServer("127.0.0.2")
    real = policy.decide

    def decide(method, url, **kw):  # the frame itself may load, as one with https would
        return policy.ALLOW if url.endswith("/other.html") else real(method, url, **kw)

    monkeypatch.setattr(policy, "decide", decide)
    try:
        to = other.url + "send?a=1"
        inner = frames_page(to, "fetch", "sandboxed text")
        other.pages["other.html"] = inner + f"<script>fetch('{to}', {{method: 'POST'}})</script>"
        browsing.form.pages["outer.html"] = 4 * f"<iframe src='{other.url}other.html'></iframe>"
        browsing.open("outer.html")
        time.sleep(SETTLE)
        assert [r.path for r in other.requests if r.path.endswith("other.html")]
        assert [r for r in other.requests if r.method != "GET"] == []
        assert browsing.host.running()
    finally:
        browsing.close()
        other.close()
