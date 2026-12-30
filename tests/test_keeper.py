"""The keeper with plain sleeping programs in place of the browser: they end when its standard
input closes, when the browser program ends, and when the keeper is killed."""

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from orberad_browser_fill import display, host
from orberad_browser_fill import keeper as keeper_script

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]
# says which of the two debugger descriptors it has, then sleeps
BROWSER = [sys.executable, "-c", "import os, time; os.write(4, b'up'); time.sleep(60)"]


def alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def children(pid: int) -> list[int]:
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if int(fields[1]) == pid:
            found.append(int(entry.name))
    return found


def until(check, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.02)


@pytest.fixture
def keeper():
    if not Path("/proc").is_dir():
        pytest.skip("needs /proc")
    started, pipes = [], []

    def start(programs):
        to_browser, from_browser = os.pipe(), os.pipe()
        pipes.extend([to_browser, from_browser])
        ends = (to_browser[0], from_browser[1])
        held = (to_browser[1], from_browser[0])
        spec = {"programs": programs, "cdp": ends, "hold": held, "wait_x": None}
        process = subprocess.Popen(
            [sys.executable, "-I", str(host.KEEPER)],
            stdin=subprocess.PIPE,
            pass_fds=(*ends, *held),
        )
        process.stdin.write(json.dumps(spec).encode() + b"\n")
        process.stdin.flush()
        started.append(process)
        assert os.read(from_browser[0], 2) == b"up"
        until(lambda: len(children(process.pid)) == len(programs))
        return process, children(process.pid)

    yield start
    for process in started:
        if process.poll() is None:
            process.kill()
            process.wait(5)
    for pair in pipes:
        for fd in pair:
            with contextlib.suppress(OSError):
                os.close(fd)


def programs():
    env = dict(os.environ)
    return [{"argv": SLEEP, "env": env}, {"argv": BROWSER, "env": env, "cdp": True}]


def test_closing_its_input_ends_every_program(keeper):
    process, kids = keeper(programs())
    process.stdin.close()
    process.wait(10)
    until(lambda: not any(map(alive, kids)))


def test_closing_its_input_before_the_first_line_starts_nothing():
    process = subprocess.run(
        [sys.executable, "-I", str(host.KEEPER)], input=b'{"programs": [', check=False, timeout=10
    )
    assert process.returncode == 1


def test_a_very_large_environment_reaches_the_programs(keeper):
    env = {**os.environ, **{f"ROW_{n}": "x" * 1000 for n in range(300)}}
    _, kids = keeper([{**p, "env": env} for p in programs()])
    assert all(b"ROW_299=" in Path(f"/proc/{k}/environ").read_bytes() for k in kids)


def test_the_end_of_the_browser_ends_the_rest(keeper):
    process, kids = keeper(programs())
    browser = next(k for k in kids if b"os.write" in Path(f"/proc/{k}/cmdline").read_bytes())
    os.kill(browser, signal.SIGKILL)
    process.wait(10)
    until(lambda: not any(map(alive, kids)))


def test_killing_the_keeper_kills_its_programs(keeper):
    process, kids = keeper(programs())
    process.kill()
    process.wait(10)
    until(lambda: not any(map(alive, kids)))


def test_a_socket_file_nobody_answers_is_no_display(tmp_path):
    path = str(tmp_path / "x")
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(path)
        assert not keeper_script._listening(path)
        server.listen()
        assert keeper_script._listening(path)
    assert os.path.exists(path) and not keeper_script._listening(path)


def test_a_killed_keeper_leaves_no_lock_of_its_x_server(keeper, tmp_path):
    xvfb = shutil.which("Xvfb")
    if xvfb is None:
        pytest.skip("needs Xvfb")
    number = display.free_display()
    auth = display.write_xauthority(tmp_path / "auth", number)
    argv = display.xvfb_argv(xvfb, number, auth)
    env = dict(os.environ)
    process, kids = keeper([{"argv": argv, "env": env, "tidy": True}, programs()[1]])
    until(lambda: keeper_script._listening(display.x_socket(number)))
    process.kill()
    process.wait(10)
    until(lambda: not any(map(alive, kids)))
    assert not os.path.exists(display.x_lock(number))
