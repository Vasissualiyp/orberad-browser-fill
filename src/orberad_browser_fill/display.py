"""Where the browser is shown: the person's own desktop, or an Xvfb of this server with an optional
remote view over x11vnc and websockify. The remote view binds a private address only and gets a new
password at each start."""

from __future__ import annotations

import os
import secrets
import socket
import string
import struct
from collections.abc import Callable, Mapping
from pathlib import Path

from orberad_browser_fill.settings import HostError, Settings, check_listen

DISPLAYS = range(90, 121)
SCREEN = "1440x1000x24"
NO_DISPLAY = "There is no display. Install Xvfb, or run the server in your desktop session."


def own_display(settings: Settings, env: Mapping[str, str]) -> bool:
    """False: a window on the desktop the server runs in."""
    on_desktop = bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))
    return settings.display == "own" or not on_desktop


def x_socket(number: int) -> str:
    return f"/tmp/.X11-unix/X{number}"  # noqa: S108 - where X servers listen


def x_lock(number: int) -> str:
    return f"/tmp/.X{number}-lock"  # noqa: S108 - where X servers leave their process id


def left_over(lock: str) -> bool:
    """A lock of this user whose server is gone: one that was killed could not remove it. A new
    Xvfb takes such a number over and removes the lock and the socket itself."""
    try:
        if os.lstat(lock).st_uid != os.getuid():
            return False
        with open(lock, "rb") as handle:
            os.kill(int(handle.read(32)), 0)
    except ProcessLookupError:
        return True
    except (OSError, ValueError, OverflowError):
        return False
    return False


def free_display(exists: Callable[[str], bool] = os.path.exists) -> int:
    for number in DISPLAYS:
        lock = x_lock(number)
        if left_over(lock) if exists(lock) else not exists(x_socket(number)):
            return number
    raise HostError("No free display number between :90 and :120.")


def _field(data: bytes) -> bytes:
    return struct.pack(">H", len(data)) + data


def xauth_entry(display: int, cookie: bytes, hostname: str) -> bytes:
    """One FamilyLocal entry of an Xauthority file."""
    address = hostname.encode("utf-8", "replace")[:255]
    return (
        struct.pack(">H", 256)
        + _field(address)
        + _field(str(int(display)).encode("ascii"))
        + _field(b"MIT-MAGIC-COOKIE-1")
        + _field(cookie)
    )


def write_private(path: Path, data: bytes) -> Path:
    """A new file only the user reads; an old one or a link in its place is replaced."""
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    return path


def write_xauthority(path: Path, display: int) -> Path:
    entry = xauth_entry(display, secrets.token_bytes(16), socket.gethostname())
    return write_private(path, entry)


def xvfb_argv(program: str, display: int, auth: Path) -> list[str]:
    return [
        program,
        f":{display}",
        "-screen",
        "0",
        SCREEN,
        "-nolisten",
        "tcp",
        "-auth",
        str(auth),
    ]


def new_password() -> str:
    """8 characters: what the VNC protocol looks at."""
    letters = string.ascii_letters + string.digits
    return "".join(secrets.choice(letters) for _ in range(8))


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def view_argvs(
    settings: Settings, which: Callable[[str], str | None], display: int, auth: Path, passwd: Path
) -> list[list[str]]:
    listen = check_listen(settings.view_listen)
    host = f"[{listen}]" if ":" in listen else listen
    port = _free_port()
    vnc = [which("x11vnc") or "x11vnc", "-display", f":{display}", "-auth", str(auth)]
    vnc += ["-localhost", "-rfbport", str(port), "-passwdfile", str(passwd)]
    vnc += ["-forever", "-shared", "-noxdamage"]
    web = [
        which("websockify") or "websockify",
        f"--web={settings.novnc_dir}",
        f"{host}:{settings.view_port}",
        f"127.0.0.1:{port}",
    ]
    return [vnc, web]


def view_url(settings: Settings) -> str:
    listen = settings.view_listen
    host = f"[{listen}]" if ":" in listen else listen
    return f"http://{host}:{settings.view_port}/vnc.html"
