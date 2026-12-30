"""The sites whose forms can be filled: the two built in, as data, and those the person names in
config.toml.

A site says which hosts it is, which controls and paths send the form (never), which paths may take
a file or a draft, and which query keys a page address may have. A host is a name reached by https,
or a literal loopback address with its port reached by http."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import SplitResult, urlsplit

# The built-in addresses are best knowledge and are not verified against the live sites: see the
# README under "Not verified".
SITES = {
    "greenhouse": {
        "hosts": (
            "boards.greenhouse.io",
            "job-boards.greenhouse.io",
            "job-boards.eu.greenhouse.io",
            "boards.eu.greenhouse.io",
            "my.greenhouse.io",
        ),
        "submit_selectors": (
            "#submit_app",
            "button#submit_app",
            "form#application-form button[type=submit]",
            "form#application_form input[type=submit]",
        ),
        "submit_paths": (
            r"^/[^/]+/jobs/\d+/?$",
            r"^/embed/job_app/?$",
            r"^/[^/]+/jobs/\d+/applications?/?$",
            r"^/v1/boards/[^/]+/jobs/\d+/?$",
        ),
        "allow_post": (
            r"^/[^/]+/jobs/\d+/resume/?$",
            r"^/[^/]+/jobs/\d+/attachments?/?$",
            r"^/[^/]+/jobs/\d+/autosave/?$",
            r"^/[^/]+/jobs/\d+/applications?/(?:resume|upload|autosave)/?$",
            r"^/[^/]+/jobs/\d+/apply/(?:resume|upload|autosave)/?$",
            r"^/embed/job_app/(?:resume|upload|autosave)/?$",
            r"^/v1/boards/[^/]+/jobs/\d+/(?:resume|autosave)/?$",
        ),
        "query": ("for", "token", "gh_jid", "gh_src"),
    },
    "lever": {
        "hosts": ("jobs.lever.co", "jobs.eu.lever.co"),
        "submit_selectors": (
            "#btn-submit",
            "button[data-qa=btn-submit]",
            "form#application-form button[type=submit]",
        ),
        "submit_paths": (
            r"^/[^/]+/[0-9a-f-]{36}/apply/?$",
            r"^/v0/postings/[^/]+/[^/]+(?:/apply)?/?$",
        ),
        "allow_post": (
            r"^/[^/]+/[0-9a-f-]{36}/(?:resume|upload|autosave)/?$",
            r"^/[^/]+/[0-9a-f-]{36}/apply/(?:resume|upload|autosave)/?$",
            r"^/v0/postings/[^/]+/[^/]+/(?:resume|upload|autosave)/?$",
            r"^/v0/postings/[^/]+/[^/]+/apply/(?:resume|upload|autosave)/?$",
            r"^/parseResume/?$",
        ),
        "query": ("lever-source", "lever-origin"),
    },
}
CAPTCHA_HOSTS = (
    "www.google.com/recaptcha",
    "www.recaptcha.net",
    "hcaptcha.com",
    "challenges.cloudflare.com",
)
# One of the two sites sends a chosen file straight to a storage bucket with a presigned multipart
# POST; the application itself is a POST to the site, which stays refused.
UPLOAD_HOSTS = (r"^grnhse-[a-z0-9-]+\.s3[a-z0-9.-]*\.amazonaws\.com$",)
# The built-in sites' own hosts and their subdomains take the drafts.
_GUARD_SUFFIXES = (("greenhouse.io", "greenhouse"), ("lever.co", "lever"))

LOOPBACK = ("127.0.0.1", "::1")
NAME_RE = re.compile(r"[a-z][a-z0-9-]{0,19}")
_HOST = re.compile(r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")
_LOOPBACK_HOST = re.compile(r"(127\.0\.0\.1|\[::1\]):([1-9]\d{0,4})")
MAX_SITES, MAX_ENTRIES, MAX_LENGTH = 10, 20, 200
FIELDS = (
    "hosts",
    "submit_selectors",
    "submit_paths",
    "allow_post",
    "upload_hosts",
    "query",
)


@dataclass(frozen=True)
class Site:
    name: str
    hosts: tuple[str, ...]
    submit_selectors: tuple[str, ...] = ()
    submit_paths: tuple[str, ...] = ()
    allow_post: tuple[str, ...] = ()
    upload_hosts: tuple[str, ...] = ()
    query: tuple[str, ...] = ()
    suffixes: tuple[str, ...] = field(default=(), compare=False)  # built-in sites only

    def has(self, parts: SplitResult) -> bool:
        """Is this address (split) on one of the site's hosts."""
        if parts.scheme == "http":
            return parts.netloc.lower() in self.hosts
        return (parts.hostname or "") in self.hosts

    def owns(self, parts: SplitResult) -> bool:
        """`has`, or a subdomain of a built-in site: where its drafts and files go."""
        host = (parts.hostname or "").rstrip(".")
        under = any(host == s or host.endswith("." + s) for s in self.suffixes)
        return self.has(parts) or under


def _builtin() -> dict[str, Site]:
    out = {}
    for name, spec in SITES.items():
        out[name] = Site(
            name,
            upload_hosts=UPLOAD_HOSTS if name == "greenhouse" else (),
            suffixes=tuple(s for s, site in _GUARD_SUFFIXES if site == name),
            **spec,
        )
    return out


BUILTIN = _builtin()


def valid_host(host: str) -> bool:
    if _LOOPBACK_HOST.fullmatch(host):
        return int(host.rsplit(":", 1)[1]) <= 65535
    return bool(_HOST.fullmatch(host)) and not host.replace(".", "").isdigit()


def _strings(value: Any) -> tuple[str, ...] | None:
    if not isinstance(value, list) or len(value) > MAX_ENTRIES:
        return None
    if not all(isinstance(v, str) and 0 < len(v) <= MAX_LENGTH for v in value):
        return None
    return tuple(value)


def _pattern(text: str) -> bool:
    if not (text.startswith("^") and text.endswith("$")):
        return False
    try:
        re.compile(text)
    except re.error:
        return False
    return True


def _site(name: str, raw: Any, taken: set[str]) -> Site | str:
    """The site, or the key that is wrong."""
    if not NAME_RE.fullmatch(name) or name in BUILTIN:
        return "name"
    if not isinstance(raw, Mapping) or set(raw) - set(FIELDS):
        return "keys"
    values = {key: _strings(raw.get(key, [])) for key in FIELDS}
    for key, found in values.items():
        if found is None:
            return key
    if not values["hosts"] or not all(valid_host(h) and h not in taken for h in values["hosts"]):
        return "hosts"
    for key in ("submit_paths", "allow_post", "upload_hosts"):
        if not all(_pattern(p) for p in values[key]):
            return key
    return Site(name, **values)


def from_config(raw: Any) -> tuple[dict[str, Site], list[str]]:
    """(every site, the problems). A site with a wrong key is left out whole."""
    found, problems = dict(BUILTIN), []
    if raw is None:
        return found, problems
    if not isinstance(raw, Mapping):
        return found, ["sites must be a table"]
    taken = {h for s in BUILTIN.values() for h in s.hosts}
    for index, (name, spec) in enumerate(raw.items()):
        if index >= MAX_SITES:
            problems.append(f"sites: at most {MAX_SITES} sites")
            break
        site = _site(str(name), spec, taken)
        if isinstance(site, str):
            problems.append(f"sites.{name}: the {site} is not valid, the site is left out")
            continue
        taken.update(site.hosts)
        found[site.name] = site
    return found, problems


def split(url: object) -> SplitResult | None:
    """The parts of an address, or None."""
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        return None
    return parts


def find(sites: Mapping[str, Site], url: object) -> Site | None:
    """The site of a page address, or None (also for a company's own address of a site)."""
    parts = split(url)
    if parts is None or not parts.hostname:
        return None
    if parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOOPBACK):
        return next((s for s in sites.values() if s.has(parts)), None)
    return None
