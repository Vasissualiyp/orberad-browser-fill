"""The routes over a server in this process: who may act, the whole life of a fill, and what the
person's submit does."""

import json

import pytest
from agentctl_core.testing.web import HttpSession, InProcessServer

from sample import APPLICANT

pytestmark = pytest.mark.e2e


def test_status_preview_and_start(served):
    status = served.get("status").json()
    assert status["ready"] is True and status["live"] == 0
    assert status["problems"] == ["The browser is hidden: nobody can submit in it."]
    plan = served.http.post("/api/x/browser-fill/apps/desk-7/start/preview", {}).json()
    assert (plan["site"], plan["kind"], plan["files"]) == ("office", "claude", ["plan.pdf"])
    assert plan["page"] == "127.0.0.1/desks/7/office.html"
    assert not served.flow.host.running()  # a preview changes nothing

    fill = served.start()
    assert (fill["state"], fill["app_id"]) == ("filling", "desk-7")
    assert served.get(f"fills/{fill['id']}").json()["agent_state"] == "working"
    assert [s["id"] for s in served.get("fills?app=desk-7").json()["fills"]] == [fill["id"]]
    assert served.get("status").json()["live"] == 1
    again = served.act("apps/desk-7/start")
    assert (again.status, again.json()["code"]) == (409, "busy")
    settings = json.loads((served.runtime.api.paths.plugin_state_dir
                           / "browser-fill/agent/.claude/settings.json").read_text())  # fmt: skip
    assert settings["permissions"]["defaultMode"] == "dontAsk"
    assert "mcp__actl__fleet_send" in settings["permissions"]["deny"]


@pytest.mark.parametrize(
    "app_id,status,code",
    [("desk-8", 409, "unknown_site"), ("desk-9", 409, "state"), ("desk-0", 404, "not_found")],
)
def test_what_cannot_be_started(served, app_id, status, code):
    found = served.act(f"apps/{app_id}/start")
    assert (found.status, found.json()["code"]) == (status, code)
    assert not served.flow.host.running()


def test_the_person_unlocks_submits_and_the_application_is_marked(served):
    fill = served.start()
    fid, agent = fill["id"], fill["agent"]
    early = served.act(f"fills/{fid}/unlock", expect_rev=fill["rev"])
    assert (early.status, early.json()["code"]) == (409, "state")

    tools = served.flow.controller(fid)
    tools.needs_you("captcha", "A picture puzzle.")
    fill = served.get(f"fills/{fid}").json()
    assert fill["reason"] == "captcha" and fill["shots"]
    shot = served.get(f"fills/{fid}/shots/{fill['shots'][0]['n']}")
    assert shot.status == 200 and shot.body.startswith(b"\x89PNG")
    assert shot.headers["cache-control"] == "no-store"

    stale = served.act(f"fills/{fid}/unlock", expect_rev=fill["rev"] - 1)
    assert (stale.status, stale.json()["code"]) == (409, "changed")
    open_ = served.act(f"fills/{fid}/unlock", expect_rev=fill["rev"]).json()
    assert open_["unlocked_until"]
    shut = served.act(f"fills/{fid}/lock").json()
    assert shut["unlocked_until"] is None

    done = served.act(f"fills/{fid}/submitted", expect_rev=shut["rev"]).json()
    assert done["state"] == "submitted" and done["step"] == "The application is marked as applied."
    assert served.source.steps == ["desk-7"]
    assert agent and served.get("status").json()["live"] == 0


def test_a_step_that_fails_is_left_to_the_person(served):
    fill = served.start()
    served.flow.controller(fill["id"]).needs_you("other", "")
    served.source.fail_step = True
    rev = served.stored(fill["id"])["rev"]
    done = served.act(f"fills/{fill['id']}/submitted", expect_rev=rev).json()
    assert done["state"] == "submitted"
    assert done["step"].startswith("Mark the application yourself: ")


def test_continue_sends_the_note_and_refuses_a_code(served):
    fill = served.start()
    fid = fill["id"]
    served.flow.controller(fid).needs_you("unknown_question", "Which door?")
    rev = served.stored(fid)["rev"]
    refused = served.act(f"fills/{fid}/continue", note="the code is 493817", expect_rev=rev)
    assert (refused.status, refused.json()["code"]) == (400, "bad_request")
    assert served.sent == []
    served.act(f"fills/{fid}/unlock", expect_rev=rev)
    rev = served.stored(fid)["rev"]
    on = served.act(f"fills/{fid}/continue", note="The north door.", expect_rev=rev).json()
    assert on["state"] == "filling" and on["unlocked_until"] is None
    assert not served.flow.host.unlocked(served.stored(fid)["tab"])
    [(ref, text)] = served.sent
    assert ref == fill["agent"] and text.endswith('"The north door."')
    assert served.stored(fid)["events"][-1]["kind"] == "continue"
    assert "north door" not in json.dumps(served.stored(fid))


def test_continue_with_an_agent_that_has_ended(served):
    fill = served.start()
    served.flow.controller(fill["id"]).needs_you("other", "")
    served.agents[fill["agent"]] = "dead"
    found = served.act(f"fills/{fill['id']}/continue", expect_rev=served.stored(fill["id"])["rev"])
    assert found.status == 409 and "Stop this fill" in found.json()["error"]


def test_stop_ends_the_tab_and_the_fill(served):
    fill = served.start()
    tab = served.stored(fill["id"])["tab"]
    done = served.act(f"fills/{fill['id']}/stop", expect_rev=fill["rev"]).json()
    assert (done["state"], done["reason"]) == ("failed", "stopped")
    assert not served.flow.host.has_tab(tab)


def test_a_viewer_device_a_request_without_a_click_and_an_agent_get_nothing(served):
    fill = served.start()
    fid = fill["id"]
    served.flow.controller(fid).needs_you("other", "")
    rev = served.stored(fid)["rev"]
    path = f"/api/x/browser-fill/fills/{fid}/unlock"
    body = {"confirm": True, "via": "click", "expect_rev": rev}
    viewer = served.server.session(role="viewer")
    assert viewer.post(path, body).status == 403
    for read in ("status", "fills", f"fills/{fid}", "view"):
        assert viewer.get("/api/x/browser-fill/" + read).status == 403
    no_click = served.http.post(path, {"confirm": True, "expect_rev": rev})
    assert no_click.status in (400, 403)
    unconfirmed = served.http.post(path, {"via": "click", "expect_rev": rev})
    assert unconfirmed.json()["code"] == "confirm_required"
    nobody = HttpSession(served.server.url)  # an agent has no paired device
    assert nobody.post(path, body).status in (401, 403)
    assert served.stored(fid)["unlocked_until"] is None
    assert not served.flow.host.unlocked(served.stored(fid)["tab"])


def test_the_view_is_off_and_bad_ids_are_not_found(served):
    off = served.get("view")
    assert (off.status, off.json()["code"]) == (409, "off")
    for path in ("fills/bf-0000000000", "fills/..%2F..", "fills/bf-0000000000/shots/1"):
        assert served.get(path).status == 404
    found = served.act("apps/desk-7/start", kind="claude")
    assert found.status == 400 and not served.flow.host.running()


def test_no_value_of_the_person_is_in_an_answer_before_the_review(served):
    fill = served.start()
    text = json.dumps([served.get("status").json(), served.get(f"fills/{fill['id']}").json()])
    assert APPLICANT["email"] not in text
    assert isinstance(served.server, InProcessServer)


def test_unknown_fields_a_missing_confirm_and_what_the_audit_keeps(served):
    fill = served.start()
    fid = fill["id"]
    served.flow.controller(fid).needs_you("captcha", "A picture puzzle.")
    rev = served.stored(fid)["rev"]
    for name in ("continue", "unlock", "stop"):  # ten acts a minute are allowed
        path = f"/api/x/browser-fill/fills/{fid}/{name}"
        found = served.http.post(path, {"confirm": True, "via": "click", "all": True})
        assert (found.status, found.json()["code"]) == (400, "bad_request"), name
        found = served.http.post(path, {"via": "click", "expect_rev": rev})
        assert found.status == 400, name
    served.act(f"fills/{fid}/continue", note="The puzzle is gone by now.", expect_rev=rev)
    audit = served.server.booted.paths.state_dir
    kept = "".join(p.read_text() for p in audit.rglob("*audit*") if p.is_file())
    assert "browser-fill.continue" in kept and "puzzle is gone" not in kept


def test_a_note_that_cannot_be_delivered_and_a_window_that_is_gone(served, monkeypatch):
    fill = served.start()
    fid = fill["id"]
    served.flow.controller(fid).needs_you("captcha", "A picture puzzle.")

    def away(ref, text, actor):
        raise RuntimeError("the pane is away")

    monkeypatch.setattr(served.flow.deps, "send", away)
    found = served.act(f"fills/{fid}/continue", expect_rev=served.stored(fid)["rev"])
    assert found.status == 409 and "not told" in found.json()["error"]
    assert served.stored(fid)["state"] == "needs_you"

    served.flow.host.close_tab(served.stored(fid)["tab"])
    found = served.act(f"fills/{fid}/unlock", expect_rev=served.stored(fid)["rev"])
    assert (found.status, found.json()["code"]) == (409, "state")
    served.agents.clear()
    found = served.act(f"fills/{fid}/stop", expect_rev=served.stored(fid)["rev"])
    assert found.status == 200 and found.json()["state"] == "failed"
