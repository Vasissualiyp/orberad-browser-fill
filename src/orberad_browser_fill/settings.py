"""`[plugins.browser-fill]`: config.toml only, read from the config file's own section, never from
what the web page wrote. A wrong value never allows more: the remote view is off, a site is left
out, and `check` and `status` name the key."""

from __future__ import annotations

import ipaddress
import os
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from orberad_browser_fill import applicant, sites
from orberad_browser_fill.sites import Site

BROWSER_NAMES = ("chromium", "chromium-browser", "google-chrome-stable", "google-chrome")
REFUSED_ARGS = (
    "--remote-debugging-",
    "--user-data-dir",
    "--proxy-",
    "--disable-features",  # the last one counts, and the host gives its own
    "--enable-features",
    "--no-proxy-server",
    "--load-extension",
    "--disable-web-security",
    "--profile-directory",
)
MAX_ARGS = 10
VIEW_PORT = 6080
HIDDEN = "The browser is hidden: nobody can submit in it."
NO_WINDOW = (
    "The server has no desktop and the remote view is off or not complete: you cannot reach the "
    "window to submit. Set up the remote view (README)."
)
# Only these stand in the schema; the others are refused by the web page as unknown.
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        name: {"type": kind, "default": default, "title": title, "x-file-only": True}
        for name, kind, default, title in (
            ("browser", "string", "", "Browser program"),
            ("display", "string", "", "Display (empty, or own)"),
            ("kind", "string", "", "Agent kind"),
            ("model", "string", "", "Agent model"),
            ("view", "boolean", False, "Remote view"),
        )
    },
}

UNIQUE_LOCAL = ipaddress.IPv6Network("fc00::/7")


def _private(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Loopback, or an address of a network that is not routed on the internet, as the standard
    library classifies it (private and shared ranges). Link-local and multicast ones are not."""
    if address.is_loopback:
        return True
    if isinstance(address, ipaddress.IPv6Address):
        return address in UNIQUE_LOCAL
    if address.is_link_local or address.is_multicast or address.is_reserved:
        return False
    return not address.is_global and address.packed[0] != 0


class HostError(Exception):
    """The browser cannot be used; the message says why in plain words."""


def check_listen(address: str) -> str:
    """The address the remote view may bind: loopback or a private network, never a name, a
    wildcard or a public address."""
    text = str(address or "").strip()
    refused = HostError(f"view_listen: {text or '(empty)'} is not a private address")
    try:
        found = ipaddress.ip_address(text)
    except ValueError:
        raise refused from None
    # a mapped address is an IPv4 one in other clothes, and libraries disagree on what it is
    mapped = getattr(found, "ipv4_mapped", None) is not None
    if found.is_unspecified or mapped or "%" in text or not _private(found):
        raise refused
    return text


@dataclass(frozen=True)
class Settings:
    applicant_file: str = ""
    browser: str = ""
    browser_args: tuple[str, ...] = ()
    display: str = ""
    kind: str = ""
    model: str = ""
    view: bool = False
    view_listen: str = "127.0.0.1"
    view_port: int = VIEW_PORT
    novnc_dir: str = ""
    sites: Mapping[str, Site] = field(default_factory=lambda: dict(sites.BUILTIN))
    errors: tuple[str, ...] = ()  # wrong keys

    @property
    def headless(self) -> bool:
        return any(a == "--headless" or a.startswith("--headless=") for a in self.browser_args)


def _text(raw: Mapping, key: str, errors: list[str], default: str = "") -> str:
    value = raw.get(key, default)
    if not isinstance(value, str):
        errors.append(f"{key} must be a text")
        return default
    return value


def _args(raw: Mapping, errors: list[str]) -> tuple[str, ...]:
    value = raw.get("browser_args", [])
    ok = isinstance(value, list) and len(value) <= MAX_ARGS
    ok = ok and all(
        isinstance(a, str) and a.startswith("--") and not a.startswith(REFUSED_ARGS) for a in value
    )
    if not ok:
        errors.append("browser_args: at most 10 arguments, and none that opens a way in")
        return ()
    return tuple(value)


def _view(raw: Mapping, errors: list[str]) -> tuple[bool, str, int, str]:
    view = raw.get("view", False)
    before = len(errors)
    if not isinstance(view, bool):
        errors.append("view must be true or false")
    listen = _text(raw, "view_listen", errors, "127.0.0.1")
    try:
        listen = check_listen(listen)
    except HostError as error:
        errors.append(str(error))
    port = raw.get("view_port", VIEW_PORT)
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        errors.append("view_port must be a port from 1024 to 65535")
        port = VIEW_PORT
    novnc = _text(raw, "novnc_dir", errors)
    return (view is True and len(errors) == before), listen, port, novnc


def read(section: Mapping[str, Any] | None) -> Settings:
    """The settings of the config file's section."""
    raw = dict(section or {})
    errors: list[str] = []
    found, site_errors = sites.from_config(raw.get("sites"))
    display = _text(raw, "display", errors)
    if display not in ("", "own"):
        errors.append('display must be empty or "own"')
        display = "own"
    view, listen, port, novnc = _view(raw, errors)
    return Settings(
        applicant_file=_text(raw, "applicant_file", errors),
        browser=_text(raw, "browser", errors),
        browser_args=_args(raw, errors),
        display=display,
        kind=_text(raw, "kind", errors),
        model=_text(raw, "model", errors),
        view=view,
        view_listen=listen,
        view_port=port,
        novnc_dir=novnc,
        sites=found,
        errors=(*errors, *site_errors),
    )


def browser_program(s: Settings, which: Callable[[str], str | None] = shutil.which) -> str | None:
    if s.browser:
        return which(s.browser)
    return next((found for name in BROWSER_NAMES if (found := which(name))), None)


def view_missing(s: Settings, which: Callable[[str], str | None] = shutil.which) -> list[str]:
    missing = [f"{name} is not installed" for name in ("x11vnc", "websockify") if not which(name)]
    if not s.novnc_dir or not os.path.isfile(os.path.join(s.novnc_dir, "vnc.html")):
        missing.append("novnc_dir does not name a directory with vnc.html")
    return missing


def out_of_reach(
    s: Settings, own_display: bool, which: Callable[[str], str | None] = shutil.which
) -> list[str]:
    """Why the person could not submit in the window. The agent can fill the form all the same."""
    if s.headless:
        return [HIDDEN]
    return [NO_WINDOW] if own_display and not (s.view and not view_missing(s, which)) else []


def problems(s: Settings, which: Callable[[str], str | None] = shutil.which) -> list[str]:
    """What stands in the way, in plain words; [] when nothing does."""
    out = list(s.errors)
    if browser_program(s, which) is None:
        out.append(
            f"The browser program {s.browser} is not found."
            if s.browser
            else "No browser program is installed (chromium or google-chrome)."
        )
    try:
        applicant.load(s.applicant_file)
    except applicant.ApplicantError as error:
        out.append(str(error))
    if s.headless:
        out.append(HIDDEN)
    if s.view:
        out.extend(f"Remote view: {m}." for m in view_missing(s, which))
    return out


def blocking(found: list[str]) -> list[str]:
    """The problems that keep a fill from starting (a hidden browser and a wrong view do not)."""
    return [p for p in found if p != HIDDEN and not p.startswith(("Remote view", "view", "sites"))]
