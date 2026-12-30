"""One browser of this server: its throwaway profile, its keeper process, the pipe and the guard.
It starts when a fill needs it and ends when the guard, the pipe, the heartbeat or the keeper fail,
when the server stops, or after ten idle minutes."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orberad_browser_fill import cdp, display
from orberad_browser_fill import settings as config
from orberad_browser_fill.driver import CdpDriver, DriverError
from orberad_browser_fill.guard import GUARD_FRESH, READY_S, Guard, Tab
from orberad_browser_fill.settings import HostError, Settings
from orberad_browser_fill.sites import Site

IDLE_STOP_S = 600
START_S = 20.0
PROFILE = re.compile(r"profile-[0-9a-f]{8}")
KEEPER = Path(__file__).with_name("keeper.py")
NO_SOCKETS = (
    "--proxy-server=http=direct://;https=direct://;socks=127.0.0.1:1",
    "--proxy-bypass-list=<-loopback>",
)
BASE_ARGS = (
    "--no-first-run",
    "--no-default-browser-check",
    "--password-store=basic",
    "--use-mock-keychain",
    "--disable-sync",
    "--disable-extensions",
    "--disable-component-extensions-with-background-pages",
    "--disable-background-networking",
    "--disable-component-update",
)


# WebRTC passes no request interception. `inject/calls.js` takes it away from every page; this stops
# its datagrams should a page find it all the same.
PREFERENCES = {"webrtc": {"ip_handling_policy": "disable_non_proxied_udp"}}


# A sandboxed frame with its text in the page (`srcdoc`) would get a process of its own and run
# there before the guard is told of it. In the process of its page it is guarded like the page.
SAME_PROCESS = "--disable-features=IsolateSandboxedIframes"


def new_profile(profile: Path) -> None:
    """A fresh profile of this run, with a home of its own and the WebRTC rule."""
    for folder in (profile, profile / "home", profile / "Default"):
        folder.mkdir(mode=0o700)
    (profile / "Default" / "Preferences").write_text(json.dumps(PREFERENCES), encoding="utf-8")


def remove_profile(profile: Path, seconds: float = 3.0) -> None:
    """Gone with what it holds. A process of the browser that is still ending may write into it
    once more, so this looks again; what stays is swept at the next start."""
    deadline = time.monotonic() + seconds
    while profile.exists() and time.monotonic() < deadline:
        shutil.rmtree(profile, ignore_errors=True)
        time.sleep(0.05)


def chrome_argv(program: str, profile: Path, extra: tuple[str, ...]) -> list[str]:
    return [
        program,
        "--remote-debugging-pipe",
        f"--user-data-dir={profile}",
        *BASE_ARGS,
        *NO_SOCKETS,
        SAME_PROCESS,
        "--window-size=1440,1000",
        *extra,
        "about:blank",
    ]


def browser_env(env: dict[str, str], profile: Path) -> dict[str, str]:
    """HOME and every XDG directory of the browser point into its profile."""
    out = dict(env)
    xauth = env.get("XAUTHORITY") or (
        os.path.join(env["HOME"], ".Xauthority") if env.get("HOME") else ""
    )
    if xauth and os.path.isfile(xauth):
        out["XAUTHORITY"] = xauth
    out["HOME"] = str(profile / "home")
    for name in ("CONFIG", "CACHE", "DATA", "STATE"):
        out[f"XDG_{name}_HOME"] = str(profile / "home" / name.lower())
    return out


class Host:
    def __init__(
        self,
        api: Any,
        *,
        settings: Callable[[], Settings],
        on_note: Callable[[str, str, str], None],
        on_gone: Callable[[str], None],
    ) -> None:
        self.api, self.settings = api, settings
        self.on_note, self.on_gone = on_note, on_gone
        self.which = shutil.which
        self.root = Path(api.paths.plugin_state_dir) / "browser-fill"
        self.browser_dir = self.root / "browser"
        self._lock = threading.RLock()
        self.conn: cdp.Conn | None = None
        self.guard: Guard | None = None
        self._keeper: subprocess.Popen | None = None
        self._profile: Path | None = None
        self._flock: int | None = None
        self._display = "window"
        self._view: dict | None = None
        self._owned: set[str] = set()
        self._idle_since = 0.0

    # -- starting ---------------------------------------------------------------------------
    def running(self) -> bool:
        return self.guard is not None

    def mode(self) -> str:
        if self.running():
            return self._display
        return "own" if display.own_display(self.settings(), os.environ) else "window"

    def view(self) -> dict | None:
        return dict(self._view) if self._view and self.running() else None

    def ensure(self) -> None:
        with self._lock:
            if self.running():
                return
            try:
                self._start()
            except HostError:
                self._teardown()
                raise
            except Exception as error:
                self.api.log.warning("browser-fill: the browser did not start", exc_info=True)
                self._teardown()
                raise HostError(f"The browser did not start: {type(error).__name__}.") from None

    def _hold(self) -> None:
        for folder in (self.root, self.browser_dir):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder.chmod(0o700)
        fd = os.open(self.browser_dir / "host.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise HostError("Another server of yours runs the browser.") from None
        self._flock = fd

    def _sweep(self) -> None:
        """Profiles an earlier server left: that name shape only, never through a link."""
        for entry in self.browser_dir.iterdir():
            if PROFILE.fullmatch(entry.name) and entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)

    def _programs(self, s: Settings, program: str) -> tuple[list[dict], str | None]:
        own = display.own_display(s, os.environ)
        self._display = "own" if own else "window"
        env = dict(os.environ)
        programs: list[dict] = []
        wait_x = None
        if own:
            xvfb = self.which("Xvfb")
            if xvfb is None:
                raise HostError(display.NO_DISPLAY)
            number = display.free_display()
            auth = display.write_xauthority(self.browser_dir / "xauthority", number)
            env.pop("WAYLAND_DISPLAY", None)
            env.update(DISPLAY=f":{number}", XAUTHORITY=str(auth))
            argv = display.xvfb_argv(xvfb, number, auth)
            programs.append({"argv": argv, "env": dict(os.environ), "tidy": True})
            wait_x = display.x_socket(number)
        argv = chrome_argv(program, self._profile, s.browser_args)
        programs.append({"argv": argv, "env": browser_env(env, self._profile), "cdp": True})
        if own and s.view and not config.view_missing(s, self.which):
            programs += self._view_programs(s, number, auth, env)
        return programs, wait_x

    def _view_programs(self, s: Settings, number: int, auth: Path, env: dict) -> list[dict]:
        password = display.new_password()
        passwd = display.write_private(self.browser_dir / "view.pass", password.encode() + b"\n")
        argvs = display.view_argvs(s, self.which, number, auth, passwd)
        self._view = {"url": display.view_url(s), "password": password}
        return [{"argv": argv, "env": env} for argv in argvs]

    def _start(self) -> None:
        s = self.settings()
        program = config.browser_program(s, self.which)
        if program is None:
            raise HostError("No browser program is installed (chromium or google-chrome).")
        self._hold()
        self._sweep()
        self._profile = self.browser_dir / f"profile-{secrets.token_hex(4)}"
        new_profile(self._profile)
        programs, wait_x = self._programs(s, program)
        to_browser = os.pipe()  # (browser reads, server writes)
        from_browser = os.pipe()  # (server reads, browser writes)
        browser_ends = (to_browser[0], from_browser[1])
        held = (to_browser[1], from_browser[0])
        spec = {"programs": programs, "cdp": browser_ends, "hold": held, "wait_x": wait_x}
        try:
            self._keeper = subprocess.Popen(  # noqa: S603 - our keeper, fixed argv
                [sys.executable, "-I", str(KEEPER)],
                stdin=subprocess.PIPE,
                pass_fds=(*browser_ends, *held),
                env=dict(os.environ),
                cwd=self.browser_dir,
            )
        finally:
            for fd in browser_ends:
                os.close(fd)
        self.conn = cdp.Conn(from_browser[0], to_browser[1])
        # not an argument: the programs' environment may hold keys, and arguments are public
        self._keeper.stdin.write(json.dumps(spec).encode() + b"\n")
        self._keeper.stdin.flush()
        guard = Guard(self.conn, now=self.api.clock.now, note=self.on_note)
        self.conn.start(guard.on_event, self._lost)
        self.conn.call("Browser.getVersion", timeout=START_S)
        guard.setup()
        self.guard = guard
        self._idle_since = time.monotonic()

    # -- ending -----------------------------------------------------------------------------
    def _lost(self, why: str) -> None:
        self.api.log.warning("browser-fill: the browser is ended: %s", why)
        # not on the thread that reported it: `stop` joins that one
        threading.Thread(target=self.stop, args=("lost",), name="orberad-fill-stop").start()

    def stop(self, why: str) -> None:
        with self._lock:
            was = self.running()
            self._teardown()
        if was:
            self.on_gone(why)

    def _teardown(self) -> None:
        self.guard, self._view = None, None
        self._owned.clear()
        keeper, self._keeper = self._keeper, None
        if self.conn is not None:
            self.conn.expect_end()
        if keeper is not None:
            # the keeper first: the browser is dead before its pipe goes away
            with contextlib.suppress(OSError):
                keeper.stdin.close()
            try:
                keeper.wait(10)
            except subprocess.TimeoutExpired:
                keeper.kill()  # its programs die with it
                keeper.wait(5)
        if self.conn is not None:
            self.conn.close()
            self.conn = None
        if self._flock is not None:
            if self._profile is not None:
                remove_profile(self._profile)
                self._profile = None
            for name in ("view.pass", "xauthority"):
                (self.browser_dir / name).unlink(missing_ok=True)
            os.close(self._flock)
            self._flock = None

    # -- tabs -------------------------------------------------------------------------------
    def _need(self) -> Guard:
        guard = self.guard
        if guard is None:
            raise DriverError("tab closed")
        return guard

    def _tab(self, target: str) -> Tab:
        tab = self._need().tabs.get(target)
        if tab is None:
            raise DriverError("tab closed")
        return tab

    def open_tab(self, url: str, site: Site) -> str:
        guard = self._need()
        try:
            made = self.conn.call("Target.createTarget", {"url": "about:blank"})
            target = str(made.get("targetId") or "")
            deadline = time.monotonic() + READY_S
            while not (tab := guard.tabs.get(target)) or not tab.ready:
                if time.monotonic() > deadline or not self.running():
                    raise HostError("The page could not be guarded.")
                time.sleep(0.02)
            tab.site, tab.start_url = site, url
            self._owned.add(target)
            self.driver(target).navigate(url)
        except (cdp.CdpError, DriverError) as error:
            raise HostError(f"The page did not open: {error}"[:200]) from None
        return target

    def close_tab(self, target: str) -> None:
        self._owned.discard(target)
        self._idle_since = time.monotonic()
        guard = self.guard
        if guard is None:
            return
        for tab in list(guard.tabs.values()):
            if target in (tab.target, tab.parent):
                self.conn.post("Target.closeTarget", {"targetId": tab.target})
                guard.tabs.pop(tab.target, None)

    def has_tab(self, target: str) -> bool:
        return self.guard is not None and target in self.guard.tabs

    def driver(self, target: str) -> CdpDriver:
        tab = self._tab(target)
        return CdpDriver(self.conn, tab.target, tab.session)

    def guard_ready(self, target: str) -> bool:
        guard = self.guard
        return guard is not None and guard.ready(target)

    def typed(self, target: str, text: str) -> None:
        self._tab(target).typed.add(text)

    def unlock(self, target: str, seconds: float) -> float:
        with self._lock:
            self._tab(target)
            until = self.api.clock.now() + seconds
            try:
                self._need().unlock(target, until)
            except cdp.CdpError as error:
                self.lock(target)
                raise HostError(f"The window could not be unlocked: {error}"[:200]) from None
            return until

    def lock(self, target: str) -> None:
        """Also closes the tabs the unlocked page opened. A lock that cannot be set ends the
        browser."""
        with self._lock:
            guard = self.guard
            if guard is None:
                return
            for tab in list(guard.tabs.values()):
                if tab.parent == target:
                    self.conn.post("Target.closeTarget", {"targetId": tab.target})
                    guard.tabs.pop(tab.target, None)
            try:
                guard.lock(target)
            except cdp.CdpError:
                self.api.log.warning("browser-fill: a tab could not be locked", exc_info=True)
                self.stop("lost")

    def unlocked(self, target: str) -> bool:
        guard = self.guard
        return guard is not None and guard.unlocked(guard.tabs.get(target))

    # -- the clock --------------------------------------------------------------------------
    def tick(self) -> None:
        guard, keeper = self.guard, self._keeper
        if guard is None:
            return
        try:
            if keeper is None or keeper.poll() is not None:
                raise cdp.CdpError("the keeper ended")
            if time.monotonic() - guard.beat >= 2 * GUARD_FRESH:
                raise cdp.CdpError("the heartbeat stopped")
            guard.tick()
        except cdp.CdpError as error:
            self.api.log.warning("browser-fill: the browser is ended: %s", error)
            self.stop("lost")
            return
        now = self.api.clock.now()
        for tab in list(guard.tabs.values()):
            if tab.unlocked_until and tab.unlocked_until <= now and not tab.parent:
                self.lock(tab.target)
        if self._owned:
            self._idle_since = time.monotonic()
        elif time.monotonic() - self._idle_since >= IDLE_STOP_S:
            self.stop("idle")
