"""The browser is driven through a pipe: none of its processes listens on a TCP port."""

from pathlib import Path

import pytest

from test_lost import processes

pytestmark = pytest.mark.e2e

LISTEN = "0A"


def listening() -> set[str]:
    """The inodes of every listening TCP socket."""
    found = set()
    for name in ("tcp", "tcp6"):
        path = Path("/proc/net") / name
        if path.is_file():
            rows = [line.split() for line in path.read_text().splitlines()[1:]]
            found |= {row[9] for row in rows if row[3] == LISTEN}
    return found


def sockets(pid: int) -> set[str]:
    found = set()
    for fd in Path(f"/proc/{pid}/fd").glob("*"):
        try:
            target = str(fd.readlink())
        except OSError:
            continue
        if target.startswith("socket:["):
            found.add(target[8:-1])
    return found


def test_no_process_of_the_browser_listens(browsing):
    if not Path("/proc").is_dir():
        pytest.skip("needs /proc")
    browsing.open("submit.html")
    pids = processes(browsing.host._keeper.pid)
    assert len(pids) > 2
    held = set().union(*(sockets(pid) for pid in pids))
    assert held & listening() == set()


def test_no_argument_of_its_processes_holds_the_servers_environment(browsing, monkeypatch):
    """Every user of the machine can read the arguments of every process."""
    if not Path("/proc").is_dir():
        pytest.skip("needs /proc")
    monkeypatch.setenv("LOCKER_WORD", "cable-reel-in-the-locker")
    browsing.open("submit.html")
    pids = processes(browsing.host._keeper.pid)
    lines = [Path(f"/proc/{pid}/cmdline").read_bytes() for pid in pids]
    assert len(lines) > 2 and not [line for line in lines if b"cable-reel" in line]
