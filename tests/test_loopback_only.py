"""No browser of these tests can reach anything but this machine's loopback."""

import pytest

from browsing import ARGS, RESOLVER
from formserver import FormServer
from orberad_browser_fill import host

pytestmark = pytest.mark.e2e
sync = pytest.importorskip("playwright.sync_api")

OUTSIDE = ("http://192.0.2.7/", "https://form.example.com/")
PAGE = "".join(
    f'<img src="{u}a.png"><script src="{u}a.js"></script><iframe src="{u}"></iframe>'
    f'<a href="{u}">away</a>'
    for u in OUTSIDE
)


def test_every_address_but_loopback_fails_to_resolve():
    server = FormServer()
    server.pages["out.html"] = PAGE
    failed: list[tuple[str, str]] = []
    try:
        with sync.sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.on("requestfailed", lambda r: failed.append((r.url, r.failure)))
            page.goto(server.url + "out.html")
            page.wait_for_load_state("networkidle")
            with pytest.raises(sync.Error, match="ERR_NAME_NOT_RESOLVED"):
                page.goto(OUTSIDE[1])
            browser.close()
    finally:
        server.close()
    wanted = {u + tail for u in OUTSIDE for tail in ("a.png", "a.js", "")}
    assert wanted <= {url for url, _ in failed}, failed
    assert all("ERR_NAME_NOT_RESOLVED" in why for url, why in failed if url in wanted), failed


def test_the_guarded_browser_is_started_with_the_rule(tmp_path):
    """Every test browser of the plugin takes `ARGS`; the ones Playwright starts get the rule in
    conftest, which the test above shows: an address of no machine fails by name, not by time."""
    assert RESOLVER in host.chrome_argv("chromium", tmp_path, ARGS)
