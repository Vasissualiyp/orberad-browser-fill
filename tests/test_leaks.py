"""After a whole fill no value of the applicant file is in a tool result, a log, the journal, the
audit, a notification or any file the server keeps."""

import logging
import time
from types import SimpleNamespace

import pytest

from filling import refs
from serving import serve

pytestmark = pytest.mark.e2e

VALUES = ("alice@example.com", "Sampleton", "555 0143", "Alice")


@pytest.fixture
def whole(jobs_tree, tmp_path, chromium_path):
    found, close = serve(tmp_path, chromium_path, pages=True)
    yield found, close
    close()


def test_no_value_stays_anywhere(whole, caplog, isolated, monkeypatch):
    served, close = whole
    caplog.set_level(logging.DEBUG)
    told = []
    services = served.server.booted.services
    heard = SimpleNamespace(note=lambda *a, **k: told.append((a, k)))
    real = services.get
    monkeypatch.setattr(
        services, "get", lambda name, *a: heard if name == "core.notify" else real(name, *a)
    )
    fill = served.start()
    fid = fill["id"]
    tools = served.flow.controller(fid)
    results = [tools.applicant(), tools.materials(), tools.snapshot()]
    found = refs(results[-1])
    for name, use in (
        ("first", "applicant:name.first"),
        ("family", "applicant:name.last"),
        ("email", "applicant:email"),
        ("telephone", "applicant:phone"),
        ("town", "applicant:location.city"),
    ):
        results.append(tools.fill_field(found[name], use=use))
    results += [tools.screenshot(), tools.snapshot(), tools.ready_for_review("All filled.")]
    for value in VALUES:
        assert value not in str(results), value

    # the person reads the values on the review table: that is what it is for
    detail = served.get(f"fills/{fid}").json()
    assert "alice@example.com" in str(detail)
    submitted = served.act(f"fills/{fid}/submitted", expect_rev=detail["rev"])
    assert submitted.status == 200
    time.sleep(1.5)  # the worker's pass
    after = [served.get(f"fills/{fid}").json(), served.get("fills").json()]
    close()
    kept = {
        str(path): path.read_bytes()
        for path in isolated.rglob("*")
        if path.is_file() and path.suffix != ".png"
    }
    assert any(name.endswith("fill.json") for name in kept)
    for value in VALUES:
        assert value not in str(after) and value not in caplog.text, value
        assert told and value not in str(told), value
        assert not [n for n, data in kept.items() if value.encode() in data], value
