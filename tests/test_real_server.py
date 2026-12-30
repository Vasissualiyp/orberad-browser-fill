"""A real server process with the plugin in `[plugins] paths`: a fill from the person's click, a
server that is killed in the middle of one, and settings the web cannot change."""

import json
import os
import signal
import time
from pathlib import Path

import pytest
from orberad.kernel.paths import Paths
from orberad.testing import plugins, web

from browsing import ARGS
from conftest import JOBS, NO_JOBS, ROOT
from formserver import FormServer
from sample import APPLICANT, applicant_file
from test_lost import alive, processes

pytestmark = pytest.mark.e2e

BASE = "/api/x/browser-fill/"
HERE = Path(__file__).parent


@pytest.fixture
def home(tmp_path, isolated, chromium_path):
    """(the home, the form server). The form sends by itself a moment after it has loaded."""
    if JOBS is None:
        pytest.skip(NO_JOBS)
    form = FormServer()
    plugins.home_with([JOBS, ROOT], isolated)
    config = isolated / "config" / "config.toml"
    args = json.dumps(list(ARGS))
    config.write_text(
        '[plugins.job-applications]\nsource = "office"\n'
        + "\n[plugins.browser-fill]\n"
        + f"applicant_file = {json.dumps(str(applicant_file(tmp_path, APPLICANT)))}\n"
        + f'browser = {json.dumps(chromium_path)}\nbrowser_args = {args}\nkind = "claude"\n'
        + "\n[plugins.browser-fill.sites.office]\n"
        + "".join(f"{k} = {json.dumps(v)}\n" for k, v in form.site().items())
    )
    yield isolated, form
    form.close()


def serve(
    home: Path, form: FormServer, page: str = "office.html", fixture: bool = True, before=None
):
    """(the server, the paired session). `before` is a session of an earlier server of this home:
    a real server gives no new pairing link, and the device is still the person's."""
    env = {
        "ORBERAD_HOME": str(home),
        "ORBERAD_CONTRIB": "realsource:OFFICE",
        "ORBERAD_TEST_FORM": form.url + page,
        "PYTHONPATH": str(HERE),
    }
    # a fixture fleet where an agent is started; the real one has only the blocked stubs here
    args = ("--fixture", "--seed", "0") if fixture else ()
    server = web.ServerProcess(*args, env=env, port=before and before.port)
    return server, before or web.pair(server.url, server.pair_link)


def start(server, session) -> dict:
    found = session.post(BASE + "apps/desk-7/start", {"confirm": True, "via": "click"})
    assert found.status == 200, (found.body, server.stderr)
    return found.json()


def posts(form: FormServer) -> list[str]:
    return [f"{r.method} {r.path}" for r in form.requests if r.method != "GET"]


def test_a_fill_starts_and_the_page_is_served(home):
    directory, form = home
    server, session = serve(directory, form)
    with server:
        fill = start(server, session)
        assert (fill["state"], fill["site"]) == ("filling", "office"), server.stderr
        assert [r.path for r in form.requests][:1] == ["/desks/7/office.html"]
        run = directory / "state" / "plugins" / "browser-fill" / "run.json"
        assert run.stat().st_mode & 0o777 == 0o600
        page = session.get("/app/agents")
        assert b"@plugin/browser-fill" in page.body
        stopped = session.post(
            BASE + f"fills/{fill['id']}/stop",
            {"confirm": True, "via": "click", "expect_rev": fill["rev"]},
        )
        assert stopped.status == 200, stopped.body
    assert posts(form) == []


def test_a_server_killed_in_the_middle_of_a_fill_takes_the_browser_with_it(home):
    directory, form = home
    server, session = serve(directory, form, "script.html#fetch,timer")
    try:
        start(server, session)
        below = processes(server.process.pid) - {server.process.pid}
        names = {Path(f"/proc/{pid}/comm").read_text().strip() for pid in below}
        assert any("Xvfb" in n for n in names) and len(below) > 3, names
        os.kill(server.process.pid, signal.SIGKILL)
        server.process.wait(10)
        deadline = time.monotonic() + 5
        while left := alive(below):
            assert time.monotonic() < deadline, left
            time.sleep(0.05)
    finally:
        server.stop(signal.SIGKILL)
    time.sleep(1)
    assert posts(form) == []


# Listed read-only on the settings page; the others are in no schema at all.
SHOWN = {"browser", "display", "kind", "model", "view"}
FILE_ONLY = {
    "applicant_file": "/nowhere/applicant.json",
    "browser": "/bin/false",
    "browser_args": ["--headless=new"],
    "display": "own",
    "kind": "codex",
    "model": "made-up",
    "view": True,
    "view_listen": "0.0.0.0",
    "view_port": 6999,
    "novnc_dir": "/nowhere",
    "sites": {"other": {"hosts": ["forms.example.org"]}},
}


def unchanged(session) -> None:
    status = session.get(BASE + "status").json()
    assert status["ready"] is True and status["view"] is False, status
    found = session.post(BASE + "apps/desk-7/start/preview", {}).json()
    assert (found["site"], found["kind"], found["model"], found["problems"]) == (
        "office",
        "claude",
        "",
        [],
    )


def test_the_web_writes_none_of_the_settings(home):
    directory, form = home
    server, session = serve(directory, form, fixture=False)
    with server:
        rev = session.get("/api/settings").json()["rev"]
        for name, value in FILE_ONLY.items():
            body = {"owner": "browser-fill", "values": {name: value}, "expect_rev": rev}
            refused = session.post("/api/settings", body)
            assert (refused.status, refused.json()["code"]) == (400, "bad_request"), name
            said = "can only be changed in the config file"
            assert (said in refused.json()["error"]) == (name in SHOWN), name
        found = session.get("/api/settings/schema").json()
        schemas = found["schemas"] if isinstance(found, dict) else found
        [own] = [s["schema"] for s in schemas if s.get("owner") == "browser-fill"]
        assert set(own["properties"]) == SHOWN
        assert all(rule["x-file-only"] for rule in own["properties"].values())
        # viewers read these values: the applicant file is not among them
        values = session.get("/api/settings").json()
        assert "applicant.json" not in json.dumps(values)
        unchanged(session)
    # a hand-written settings.json counts for nothing either
    path = Paths.from_env({"ORBERAD_HOME": str(directory)}).state_dir / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"rev": 1, "items": {"browser-fill": FILE_ONLY}}))
    server, session = serve(directory, form, fixture=False, before=session)
    with server:
        unchanged(session)
