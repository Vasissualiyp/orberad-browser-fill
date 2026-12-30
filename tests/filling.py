"""One fill in state `filling` on a real browser: the store, a stand-in for the job applications
client and the controller behind the tools."""

from __future__ import annotations

import io

import pytest

from orberad_browser_fill import controller, gates
from orberad_browser_fill.store import Store
from sample import APPLICANT, applicant_file

AGENT = "box1/fill1"
PLAN = b"%PDF-1.4 labels along the top"
POSTING = "One desk by the window is free from April 2030."
ANSWERS = [
    {"q": "What will you work on first?", "a": "Clear labels and two kinds of export."},
    {"q": "Which days are you in?", "a": "Tuesdays and Saturdays."},
]
FILES = [
    {"key": "k-plan", "name": "plan.pdf", "role": "resume"},
    {"key": "k-post", "name": "notice.txt", "role": "posting"},
]
DATA = {"k-plan": PLAN, "k-post": POSTING.encode()}


class Client:
    def get(self, app_id):
        return {"id": app_id, "answers": ANSWERS, "files": FILES}

    def files(self, app_id, *, roles=()):
        return [f for f in FILES if not roles or f["role"] in roles]

    def open_file(self, app_id, key):
        name = next(f["name"] for f in FILES if f["key"] == key)
        return io.BytesIO(DATA[key]), len(DATA[key]), name


class Filling:
    def __init__(self, browsing, folder) -> None:
        self.browsing = browsing
        browsing.settings = browsing.settings.__class__(
            browser=browsing.settings.browser,
            browser_args=browsing.settings.browser_args,
            sites=browsing.settings.sites,
            applicant_file=str(applicant_file(folder, APPLICANT)),
        )
        self.store = Store(folder / "state", browsing.host.api.clock.now)
        self.memory = gates.Memory()
        self.fid = self.target = ""

    def start(self, page: str = "office.html") -> controller.Controller:
        self.fid = self.store.create({"app_id": "desk-7", "site": "office"})["id"]
        self.target, self.page = self.browsing.open(page)
        self.store.patch(self.fid, tab=self.target, agent=AGENT)
        fill = self.store.load(self.fid)
        fill["start_url"] = self.browsing.form.url + page
        self.store._write(fill)
        return self.tools()

    def tools(self) -> controller.Controller:
        return controller.Controller(
            self.fid,
            store=self.store,
            host=self.browsing.host,
            client=Client(),
            settings=lambda: self.browsing.settings,
            memory=self.memory,
            clock=self.clock,
        )

    @property
    def clock(self):
        import time
        from types import SimpleNamespace

        return SimpleNamespace(monotonic=time.monotonic, now=self.browsing.host.api.clock.now)

    def state(self) -> dict:
        return self.store.load(self.fid)


def refs(snapshot: dict) -> dict[str, str]:
    """name, or the text of a button -> ref."""
    data = snapshot["data"]
    out = {b["text"]: b["ref"] for b in data["buttons"]}
    for field in data["fields"]:
        key = field["name"] or field["label"]
        if field["type"] in ("radio", "checkbox"):
            key = f"{key}:{field['label']}"
        out[key] = field["ref"]
    return out


@pytest.fixture
def filling(browsing, tmp_path, monkeypatch):
    monkeypatch.setattr(controller, "SETTLE_S", 0.3)
    return Filling(browsing, tmp_path)
