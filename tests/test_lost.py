"""Fail closed, on a real Chromium: when the guard raises, its heartbeat stops or the keeper dies,
the browser and every program around it are gone and nothing was sent."""

import time
from pathlib import Path

import pytest

from orberad_browser_fill import guard as guard_module
from orberad_browser_fill.driver import DriverError

pytestmark = pytest.mark.e2e


def processes(root: int) -> set[int]:
    """`root` and everything under it."""
    parents = {}
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if fields[0] != "Z":
            parents[int(entry.name)] = int(fields[1])
    found = {root} & set(parents)
    while more := {p for p, above in parents.items() if above in found} - found:
        found |= more
    return found


def alive(pids: set[int]) -> set[int]:
    out = set()
    for pid in pids:
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
        except OSError:
            continue
        if stat.rsplit(")", 1)[1].split()[0] != "Z":
            out.add(pid)
    return out


def gone(browsing, pids: set[int], seconds: float = 8) -> None:
    deadline = time.monotonic() + seconds
    while browsing.host.running() or alive(pids) or not browsing.gone:
        assert time.monotonic() < deadline, (browsing.host.running(), alive(pids), browsing.gone)
        time.sleep(0.05)
    assert browsing.gone == ["lost"]
    assert not list(browsing.host.browser_dir.glob("profile-*"))


def started(browsing, page: str = "submit.html"):
    if not Path("/proc").is_dir():
        pytest.skip("needs /proc")
    target, driver = browsing.open(page)
    pids = processes(browsing.host._keeper.pid)
    assert len(pids) > 2
    return target, driver, pids


def nothing_sent(browsing) -> None:
    assert [r.method for r in browsing.form.requests if r.method != "GET"] == []


def test_the_guard_raises(browsing, monkeypatch):
    _, driver, pids = started(browsing)

    def broken(*args, **kwargs):
        raise RuntimeError("classifier")

    monkeypatch.setattr(guard_module.policy, "decide", broken)
    with pytest.raises(DriverError):
        driver.navigate(browsing.form.url + "submit.html", timeout=5)
    gone(browsing, pids)
    nothing_sent(browsing)


def test_the_heartbeat_stops(browsing, monkeypatch):
    _, _, pids = started(browsing)
    monkeypatch.setattr(browsing.host.guard, "tick", lambda: None)
    gone(browsing, pids, 20)
    nothing_sent(browsing)


def test_the_keeper_dies(browsing):
    _, _, pids = started(browsing)
    browsing.host._keeper.kill()
    gone(browsing, pids)
    nothing_sent(browsing)


def test_the_browser_dies_under_a_held_request(browsing, monkeypatch):
    """A request that is paused when everything ends never leaves."""
    _, driver, pids = started(browsing, "script.html#fetch,click")
    monkeypatch.setattr(browsing.host.guard, "_paused", lambda *args: None)
    seen = driver.page("describe", browsing.ref(driver, "Next desk"), [])
    driver.page("click", browsing.ref(driver, "Next desk"), seen, [])
    time.sleep(0.5)
    browsing.host._keeper.kill()
    gone(browsing, pids)
    nothing_sent(browsing)


def test_an_ordinary_stop_leaves_nothing(browsing):
    _, _, pids = started(browsing)
    browsing.host.stop("server")
    assert alive(pids) == set() and browsing.gone == ["server"]


def test_the_pipe_closes(browsing):
    _, _, pids = started(browsing)
    browsing.host.conn.close()
    gone(browsing, pids)
    nothing_sent(browsing)
