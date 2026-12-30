"""The fill agent's own directory: its instructions and its Claude settings. One for all fills, so
that the harness asks its question about the folder once."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from pathlib import Path

from agentctl_core.kernel.store import ensure_dir

from actl_browser_fill import rules, tools

ALLOWED = tuple(f"mcp__{tools.SERVER}__{name}" for name in tools.NAMES)
NO_FILES = ("Read", "Grep", "Glob")  # what tools "read" leaves; the fill agent needs none of it


def claude_settings(fleet_tools: Iterable[str]) -> dict:
    """Only the thirteen tools, without a question; every file tool and every other tool of
    core's server denied, which wins over the person's own allow rules."""
    others = sorted(set(fleet_tools) - set(tools.NAMES))
    deny = [*NO_FILES, *(f"mcp__{tools.SERVER}__{name}" for name in others)]
    return {"permissions": {"defaultMode": "dontAsk", "allow": list(ALLOWED), "deny": deny}}


def _write(path: Path, text: str) -> None:
    """Replace the file, never writing through a link that is there."""
    part = path.with_name(f".{path.name}.part")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
    fd = os.open(part, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(part, path)


def prepare(folder: Path, fleet_tools: Iterable[str]) -> None:
    """Written at every start."""
    ensure_dir(folder)
    ensure_dir(folder / ".claude")
    for name in ("CLAUDE.md", "AGENTS.md"):
        _write(folder / name, rules.RULES)
    text = json.dumps(claude_settings(fleet_tools), indent=2) + "\n"
    _write(folder / ".claude" / "settings.json", text)
