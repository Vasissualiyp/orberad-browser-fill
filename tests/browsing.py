"""A real headless Chromium started by the plugin's own `Host`, on loopback only, with a profile
in a temporary directory and its own Xvfb."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from formserver import FormServer
from orberad_browser_fill import settings, sites
from orberad_browser_fill.host import Host

# no name resolves to anything but loopback: no test browser can reach the network
RESOLVER = "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"
ARGS = ("--headless=new", "--no-sandbox", RESOLVER)


@pytest.fixture(scope="session")
def chromium_path() -> str:
    sync = pytest.importorskip("playwright.sync_api")
    with sync.sync_playwright() as p:
        path = p.chromium.executable_path
    if not Path(path).is_file():
        pytest.skip("Playwright's Chromium is not installed (playwright install chromium)")
    return path


class Browsing:
    """The host, its notes, a tick thread and the form server."""

    def __init__(self, root: Path, chromium: str, args: tuple[str, ...] = ARGS) -> None:
        self.form = FormServer()
        self.notes: list[tuple[str, str, str]] = []
        self.gone: list[str] = []
        self.offset = 0.0
        found, problems = sites.from_config({"office": self.form.site()})
        assert problems == []
        self.site = found["office"]
        self.settings = settings.Settings(browser=chromium, browser_args=args, sites=found)
        api = SimpleNamespace(
            paths=SimpleNamespace(plugin_state_dir=root),
            log=logging.getLogger("test.browser-fill"),
            clock=SimpleNamespace(now=lambda: time.time() + self.offset),
        )
        self.host = Host(
            api,
            settings=lambda: self.settings,
            on_note=lambda *note: self.notes.append(note),
            on_gone=self.gone.append,
        )
        self.ticking = True
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._tick, daemon=True)
        self._thread.start()

    def _tick(self) -> None:
        while not self._done.wait(0.5):
            if self.ticking:
                self.host.tick()

    def open(self, page: str = "", url: str = "") -> tuple[str, object]:
        self.host.ensure()
        target = self.host.open_tab(url or self.form.url + page, self.site)
        return target, self.host.driver(target)

    def ref(self, driver, text: str = "", name: str = "") -> str:
        """The ref of the button reading `text`, or of the field called `name`."""
        snap = driver.page("snapshot", 200, list(self.site.submit_selectors))
        if name:
            return next(f["ref"] for f in snap["fields"] if f["name"] == name)
        return next(b["ref"] for b in snap["buttons"] if b["text"] == text)

    def close(self) -> None:
        self._done.set()
        self._thread.join(5)
        try:
            self.host.stop("server")
        finally:
            self.form.close()


@pytest.fixture
def browsing(tmp_path, chromium_path):
    found = Browsing(tmp_path / "plugins", chromium_path)
    yield found
    found.close()
