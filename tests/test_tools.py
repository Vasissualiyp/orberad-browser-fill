"""The thirteen tools as core sees them: names, strict schemas, and nothing done in the tool
process."""

from types import SimpleNamespace

import pytest
from agentctl_core.kernel.errors import Refused

from actl_browser_fill import node, tools

EXPECTED = [
    "snapshot",
    "navigate",
    "fill",
    "choose",
    "check",
    "click",
    "upload",
    "press",
    "screenshot",
    "needs_you",
    "ready_for_review",
    "applicant",
    "materials",
]


def test_the_names_and_strict_schemas(tmp_path):
    found = tools.tools(tmp_path)
    assert [t.name for t in found] == [f"browser-fill_{n}" for n in EXPECTED]
    assert all(t.schema["additionalProperties"] is False and t.rails == "read" for t in found)
    assert not any(k in t.schema["properties"] for t in found for k in ("fill", "id", "app_id"))


def test_the_node_entry_adds_the_tools_and_nothing_else(tmp_path):
    added: list = []
    api = SimpleNamespace(
        paths=SimpleNamespace(plugin_state_dir=tmp_path),
        points=SimpleNamespace(contribute=lambda point, item: added.append((point, item.name))),
    )
    node.contributor().register(api)
    assert [p for p, _ in added] == ["core.mcp_tools"] * 13


def test_a_caller_nobody_knows_is_refused(tmp_path):
    with pytest.raises(Refused, match=tools.NO_FORM):
        tools.tools(tmp_path)[0].handler({}, SimpleNamespace(ref=None))


def test_without_a_server_a_tool_says_so(tmp_path):
    with pytest.raises(Refused, match="web server does not run"):
        tools.tools(tmp_path)[0].handler({}, SimpleNamespace(ref="box1/fill1"))


@pytest.mark.parametrize(
    "tool,args",
    [
        ("snapshot", {}),
        ("fill", {"ref": "e1", "use": "applicant:email"}),
        ("check", {"ref": "e1", "on": False}),
        ("ready_for_review", {"summary": "done", "unanswered": ["one"]}),
        ("needs_you", {"reason": "captcha", "detail": ""}),
    ],
)
def test_good_arguments(tool, args):
    assert tools.check_args(tool, args) is None


@pytest.mark.parametrize(
    "tool,args",
    [
        ("evaluate", {}),
        ("snapshot", {"fill": "bf-0000000000"}),
        ("snapshot", []),
        ("fill", {}),
        ("fill", {"ref": 1}),
        ("fill", {"ref": "e1", "text": None}),
        ("check", {"ref": "e1", "on": "yes"}),
        ("press", {"key": "Enter"}),
        ("needs_you", {"reason": "stopped", "detail": ""}),
        ("navigate", {"url": "x" * 501}),
        ("ready_for_review", {"unanswered": ["x"] * 31}),
        ("ready_for_review", {"unanswered": [1]}),
        ("ready_for_review", {"unanswered": "one"}),
    ],
)
def test_bad_arguments(tool, args):
    assert tools.check_args(tool, args)
