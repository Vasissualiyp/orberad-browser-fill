"""Every test, and this process from the moment it starts, lives in a temporary home and has no
display of the desktop.

`homeguard` comes first: it leaves the real home at import and refuses every child process that
has no temporary one. Another plugin that the tests need is the directory beside this clone or the
one an environment variable names.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import homeguard  # noqa: F401 - before anything of the plugin: from here on no home is the real one

DISPLAYS = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY")
for _name in DISPLAYS:  # no test, and nothing a test starts, can open a window on a desktop
    os.environ.pop(_name, None)

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def checkout(variable: str, name: str) -> Path | None:
    """The tree `variable` names, else the directory `name` beside this clone."""
    path = Path(os.environ.get(variable) or ROOT.parent / name).resolve()
    return path if (path / "src").is_dir() else None


JOBS = checkout("ORBERAD_JOB_APPLICATIONS", "orberad-job-applications")
NO_JOBS = "clone orberad-job-applications beside this clone, or set ORBERAD_JOB_APPLICATIONS"
STAND_INS = ROOT / "tests" / "plugins"
sys.path[:0] = [str(tree / "src") for tree in (ROOT, JOBS, STAND_INS / "readfake") if tree]

pytest_plugins = ["orberad.testing.isolation", "browsing", "filling", "serving"]


@pytest.fixture(autouse=True)
def no_display(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in DISPLAYS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def own_records(monkeypatch: pytest.MonkeyPatch) -> None:
    """Core keeps the records context of the first ORBERAD_HOME it saw; each test has its own."""
    from orberad.agents import records

    monkeypatch.setattr(records, "_current", None)


@pytest.fixture
def jobs_tree() -> Path:
    if JOBS is None:
        pytest.skip(NO_JOBS)
    return JOBS


@pytest.fixture(scope="session", autouse=True)
def loopback_browsers():
    """Every browser Playwright starts for a test resolves no name but loopback's."""
    try:
        from playwright.sync_api import BrowserType
    except ImportError:
        yield
        return
    from browsing import RESOLVER

    real = BrowserType.launch

    def launch(self, *args, **kwargs):
        kwargs["args"] = [*(kwargs.get("args") or []), RESOLVER]
        return real(self, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(BrowserType, "launch", launch)
        yield
