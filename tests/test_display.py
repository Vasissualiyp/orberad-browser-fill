"""Where the browser is shown, the display's cookie file, the password and the remote view."""

import os
import stat
import struct
import subprocess
import sys

import pytest

from orberad_browser_fill import display, settings
from orberad_browser_fill.settings import HostError


def test_own_display_without_a_desktop_or_on_request():
    plain = settings.read({})
    assert display.own_display(plain, {}) is True
    assert display.own_display(plain, {"DISPLAY": ":0"}) is False
    assert display.own_display(plain, {"WAYLAND_DISPLAY": "wayland-1"}) is False
    assert display.own_display(settings.read({"display": "own"}), {"DISPLAY": ":0"}) is True


def test_the_first_free_display_number(monkeypatch):
    monkeypatch.setattr(display, "left_over", lambda lock: False)
    assert display.free_display(lambda path: False) == 90
    taken = {display.x_socket(90), "/tmp/.X91-lock"}
    assert display.free_display(taken.__contains__) == 92
    with pytest.raises(HostError, match="No free display"):
        display.free_display(lambda path: True)


def test_the_lock_of_a_server_that_is_gone_is_free_again(tmp_path, monkeypatch):
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait(10)
    for number, content in ((90, f"{ended.pid:>10}\n"), (91, f"{os.getpid():>10}\n"), (92, "?")):
        (tmp_path / f"{number}-lock").write_text(content)
    monkeypatch.setattr(display, "x_lock", lambda number: str(tmp_path / f"{number}-lock"))
    assert [display.left_over(display.x_lock(n)) for n in (90, 91, 92, 93)] == [1, 0, 0, 0]
    # the socket it left does not count; a running server's lock and a strange one do
    there = {display.x_lock(n) for n in (90, 91, 92)} | {display.x_socket(90)}
    assert display.free_display(there.__contains__) == 90
    assert display.free_display((there - {display.x_lock(90)}).__contains__) == 93
    monkeypatch.setattr(os, "getuid", lambda: -1)
    assert display.left_over(display.x_lock(90)) is False


def test_the_cookie_file_is_new_private_and_never_written_through_a_link(tmp_path):
    target = tmp_path / "elsewhere"
    target.write_text("keep")
    path = tmp_path / "xauthority"
    path.symlink_to(target)
    display.write_xauthority(path, 93)
    first = path.read_bytes()
    assert not path.is_symlink() and target.read_text() == "keep"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert struct.unpack(">H", first[:2]) == (256,) and b"MIT-MAGIC-COOKIE-1" in first
    assert b"\x00\x0293" in first
    assert display.write_xauthority(path, 93).read_bytes() != first


def test_an_x_server_without_a_network_port(tmp_path):
    argv = display.xvfb_argv("Xvfb", 94, tmp_path / "auth")
    assert argv[:2] == ["Xvfb", ":94"] and argv[argv.index("-nolisten") + 1] == "tcp"
    assert argv[argv.index("-auth") + 1] == str(tmp_path / "auth")


def test_passwords_are_new_each_time():
    found = {display.new_password() for _ in range(50)}
    assert len(found) == 50 and all(len(p) == 8 and p.isalnum() and p.isascii() for p in found)


def test_the_remote_view_listens_on_the_private_address_only(tmp_path):
    s = settings.read({"view": True, "view_listen": "fd00::2", "novnc_dir": "/srv/novnc"})
    vnc, web = display.view_argvs(
        s, lambda name: f"/stand-in/{name}", 95, tmp_path / "auth", tmp_path / "pass"
    )
    assert vnc[0] == "/stand-in/x11vnc" and "-localhost" in vnc
    assert vnc[vnc.index("-passwdfile") + 1] == str(tmp_path / "pass")
    port = vnc[vnc.index("-rfbport") + 1]
    assert web == [
        "/stand-in/websockify",
        "--web=/srv/novnc",
        "[fd00::2]:6080",
        f"127.0.0.1:{port}",
    ]
    assert display.view_url(s) == "http://[fd00::2]:6080/vnc.html"
    with pytest.raises(HostError):
        display.view_argvs(
            settings.Settings(view=True, view_listen="0.0.0.0"),
            str,
            95,
            tmp_path / "auth",
            tmp_path / "pass",
        )
