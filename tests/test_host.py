"""How the browser is started and what is left behind."""

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from orberad_browser_fill import host, settings
from orberad_browser_fill.settings import HostError


def made(tmp_path, **section):
    api = SimpleNamespace(
        paths=SimpleNamespace(plugin_state_dir=tmp_path),
        log=logging.getLogger("test.browser-fill"),
        clock=SimpleNamespace(now=lambda: 1_900_000_000.0),
    )
    gone: list[str] = []
    found = host.Host(
        api,
        settings=lambda: settings.read(section),
        on_note=lambda *note: None,
        on_gone=gone.append,
    )
    return found, gone


def test_the_browser_is_driven_by_a_pipe_and_has_the_proxy_rule(tmp_path):
    argv = host.chrome_argv("chromium", tmp_path / "p", ("--headless=new",))
    assert "--remote-debugging-pipe" in argv and f"--user-data-dir={tmp_path / 'p'}" in argv
    assert not any(a.startswith("--remote-debugging-port") for a in argv)
    assert set(host.NO_SOCKETS) <= set(argv)
    assert [a for a in argv if a.startswith("--disable-features")] == [host.SAME_PROCESS]
    assert argv.index("--headless=new") > argv.index(host.NO_SOCKETS[-1])


def test_the_browser_has_its_own_home(tmp_path):
    env = host.browser_env({"HOME": "/elsewhere", "PATH": "/bin"}, tmp_path)
    assert env["HOME"] == str(tmp_path / "home") and env["PATH"] == "/bin"
    assert env["XDG_CONFIG_HOME"].startswith(str(tmp_path))


def test_a_new_profile_keeps_webrtc_off_datagrams(tmp_path):
    host.new_profile(tmp_path / "p")
    prefs = json.loads((tmp_path / "p" / "Default" / "Preferences").read_text())
    assert prefs["webrtc"]["ip_handling_policy"] == "disable_non_proxied_udp"
    assert (tmp_path / "p").stat().st_mode & 0o777 == 0o700
    host.remove_profile(tmp_path / "p")
    assert not (tmp_path / "p").exists()


def test_leftover_profiles_are_swept_and_nothing_else(tmp_path):
    found, _ = made(tmp_path)
    found.browser_dir.mkdir(parents=True)
    old = found.browser_dir / "profile-0123abcd"
    other = found.browser_dir / "profile-mine"
    outside = tmp_path / "keep"
    for folder in (old, other, outside):
        folder.mkdir()
        (folder / "file").write_text("x")
    link = found.browser_dir / "profile-89ef4567"
    link.symlink_to(outside)
    found._sweep()
    assert not old.exists() and (other / "file").exists() and (outside / "file").exists()


def test_without_a_browser_program_nothing_starts(tmp_path):
    found, gone = made(tmp_path)
    found.which = lambda name: None
    with pytest.raises(HostError, match="No browser program"):
        found.ensure()
    assert not found.running() and gone == []


def test_only_one_server_runs_the_browser(tmp_path):
    first, _ = made(tmp_path)
    second, _ = made(tmp_path)
    first._hold()
    with pytest.raises(HostError, match="Another server"):
        second._hold()
    first._teardown()
    second._hold()
    second._teardown()


def test_tabs_of_a_browser_that_is_not_there(tmp_path):
    found, gone = made(tmp_path)
    assert not found.has_tab("T1") and not found.guard_ready("T1") and not found.unlocked("T1")
    found.close_tab("T1")
    found.lock("T1")
    found.tick()
    found.stop("server")
    assert gone == []
    assert Path(found.browser_dir).parent == tmp_path / "browser-fill"
