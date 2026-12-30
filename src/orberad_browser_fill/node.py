"""What `orberad mcp` loads: the tools of the fill agent, nothing else."""

from __future__ import annotations

from typing import Any


class _Node:
    id = owner = "browser-fill"

    def register(self, api: Any) -> None:
        from orberad_browser_fill import tools

        for tool in tools.tools(api.paths.plugin_state_dir / "browser-fill"):
            api.points.contribute("core.mcp_tools", tool)


def contributor() -> _Node:
    return _Node()
