"""`orberad browser-fill`: reads the store and the config, and drives no terminal with page text."""

import argparse
import io
import json
from types import SimpleNamespace

import pytest

from orberad_browser_fill import cli, settings
from orberad_browser_fill.store import Store


@pytest.fixture
def store(tmp_path, monkeypatch):
    found = Store(tmp_path, lambda: 1_900_000_000.0)
    runtime = SimpleNamespace(store=lambda: found, settings=lambda: settings.read({}))
    monkeypatch.setattr(cli, "RUNTIME", runtime)
    return found


def run(*argv):
    parser = argparse.ArgumentParser()
    cli.COMMAND.configure(parser)
    out = io.StringIO()
    code = cli.COMMAND.run(parser.parse_args(argv), out)
    return code, out.getvalue()


def test_check_names_what_is_missing(store):
    code, text = run("check")
    assert code == 1 and "applicant file" in text.lower()


def test_status_and_fills(store):
    assert run("fills") == (0, "no fill\n")
    fid = store.create({"app_id": "desk-7", "site": "office"})["id"]
    code, text = run("status", "--json")
    data = json.loads(text)
    assert code == 0 and data["ready"] is False and [f["id"] for f in data["live"]] == [fid]
    assert fid in run("fills")[1]


def test_show_and_a_hostile_detail(store):
    fid = store.create({"app_id": "desk-7", "site": "office"})["id"]
    store.transition(fid, "needs_you", reason="other", detail="a\x1b[2Jb\rc")
    code, text = run("show", fid)
    assert code == 0 and "\x1b" not in text and "\r" not in text and "needs_you" in text
    assert run("show", "bf-0000000000")[0] == 4
    assert run("show", "../x")[0] == 4
