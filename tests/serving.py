"""A server in this process with job applications, the office source, this plugin and a stand-in
harness, over core's fixture backend and a real headless Chromium."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agentctl_core.kernel.errors import NotFound
from agentctl_core.testing.web import InProcessServer
from agentctl_core.web.fixture.backend import FixtureBackend

from actl_browser_fill import contributor
from browsing import ARGS
from formserver import FormServer
from sample import APPLICANT, applicant_file

BASE = "/api/x/browser-fill/"


class Served:
    def __init__(self, server, backend, source, form) -> None:
        self.server, self.backend, self.source, self.form = server, backend, source, form
        self.http = server.session()
        self.runtime = server.booted.services.require("browser-fill.flow")
        self.flow = self.runtime.flow
        # the fixture backend keeps no records: these are the test's own
        self.agents: dict[str, str] = {}
        self.sent: list[tuple[str, str]] = []
        self.flow.deps.records = self._record
        self.flow.deps.send = lambda ref, text, actor: self.sent.append((ref, text))

    def _record(self, ref: str) -> Any:
        if self.agents.get(ref) is None:
            raise NotFound(ref)
        return SimpleNamespace(state=self.agents[ref])

    def get(self, path: str) -> Any:
        return self.http.get(BASE + path)

    def act(self, path: str, **body: Any) -> Any:
        """A person's click that was confirmed."""
        return self.http.post(BASE + path, {"confirm": True, "via": "click", **body})

    def start(self, app_id: str = "desk-7") -> dict:
        found = self.act(f"apps/{app_id}/start")
        assert found.status == 200, found.body
        fill = found.json()
        self.agents[fill["agent"]] = "working"
        return fill

    def stored(self, fid: str) -> dict:
        return self.flow.store.load(fid)

    def requests(self) -> list[str]:
        """What the form server got that was not a plain read."""
        return [f"{r.method} {r.path}" for r in self.form.requests if r.method != "GET"]


def web_parts(ours: list, settings: dict) -> dict:
    """Core's own web contributors and the files of the pages, for a server a browser can open."""
    import os

    from agentctl_core import builtin
    from agentctl_core.kernel.boot import boot
    from agentctl_core.kernel.config import Config
    from agentctl_core.kernel.paths import Paths
    from agentctl_core.web.assets import AssetIndex
    from agentctl_core.web.sse.hub import Hub

    core = builtin.contributors(
        config=Config(settings), env=os.environ, backend="fixture", plugins=False, surface="web"
    )
    core = [c for c in core if type(c).__name__ != "Fixture"]
    paths = Paths.from_env()
    paths.ensure()
    trial = boot([*core, *ours], paths=paths, config=Config(settings), surface="web")
    assets = AssetIndex.build(trial.points.items("core.assets"))
    trial.bus.close()
    return {"contributors": [*core, *ours], "assets": assets, "hub": Hub}


def serve(
    tmp_path: Path,
    chromium: str,
    page: str = "office.html",
    pages: bool = False,
    **section: Any,
):
    """(Served, close). With `pages` a browser can open the server's own page."""
    from actl_job_applications import contributor as jobs
    from actl_readfake import contributor as readfake

    from source import Office

    form = FormServer()
    source = Office()
    source.url = form.url + page
    section = {
        "applicant_file": str(applicant_file(tmp_path, APPLICANT)),
        "browser": chromium,
        "browser_args": list(ARGS),
        "kind": "claude",
        "sites": {"office": form.site()},
        **section,
    }
    backend = FixtureBackend(seed=0)
    settings = {"plugins": {"job-applications": {"source": "office"}, "browser-fill": section}}
    ours = [jobs, source, readfake, contributor()]
    parts = web_parts(ours, settings) if pages else {"contributors": ours}
    server = InProcessServer(backend=backend, settings=settings, **parts)
    found = Served(server, backend, source, form)

    # core's workers do not run in a server of this process: the browser's clock runs here
    stop = threading.Event()
    worker = threading.Thread(target=found.runtime.run, args=(stop,), daemon=True)
    if pages:
        worker.start()

    def close() -> None:
        stop.set()
        if worker.is_alive():
            worker.join(15)
        try:
            server.stop()
        finally:
            found.flow.host.stop("server")
            form.close()

    return found, close


@pytest.fixture
def served(jobs_tree, tmp_path, chromium_path):
    found, close = serve(tmp_path, chromium_path)
    yield found
    close()
