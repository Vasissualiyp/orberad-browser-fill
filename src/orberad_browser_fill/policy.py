"""Pure rules: the submit classifier and the sensitive-field rule (mirrored by `inject/helper.js`,
both tested on `tests/submit_cases.json`), the navigation allowlist, the guard's decision, the note
rule and the words for why a fill stopped. No input or output, no state, no configuration."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from urllib.parse import SplitResult, parse_qsl, unquote_plus, urlunsplit

from orberad_browser_fill.sites import CAPTCHA_HOSTS, LOOPBACK, Site, split

# What the agent may name, and what only the server sets. The words are shown as they are.
AGENT_REASONS = (
    "captcha",
    "login",
    "two_factor",
    "email_code",
    "unknown_question",
    "upload_problem",
    "cover_letter",
    "site_error",
    "unsupported",
    "other",
)
SERVER_REASONS = (
    "guard_blocked",
    "stopped_without_report",
    "timeout",
    "stopped",
    "start_failed",
    "tab_closed",
    "browser_stopped",
    "expired",
)
REASONS = AGENT_REASONS + SERVER_REASONS
REASON_TEXT = {
    "captcha": "The form shows a captcha. Unlock the window and solve it.",
    "login": "The site asks for a login or an account.",
    "two_factor": "The site asks for a second factor.",
    "email_code": "The site sent a code by e-mail.",
    "unknown_question": "A question that your answers do not cover.",
    "upload_problem": "The page did not take a file.",
    "cover_letter": "The form requires a cover letter and there is none.",
    "site_error": "The site showed an error.",
    "unsupported": "This form cannot be filled by the agent. Fill it by hand.",
    "other": "Something else, see the detail.",
    "guard_blocked": "The page tried to send the form while it was locked. Nothing was sent.",
    "stopped_without_report": "The agent stopped without a report.",
    "timeout": "Filling took longer than 45 minutes.",
    "stopped": "You stopped it.",
    "start_failed": "The agent or the page did not start.",
    "tab_closed": "The tab was closed.",
    "browser_stopped": "The browser ended, and the form with it. Start the fill again.",
    "expired": "Nobody looked at it for 7 days.",
}
FILL_ID_RE = re.compile(r"^bf-[0-9a-f]{10}$")

# The whole trimmed text (or aria-label), lowercased; `Apply for this job` and `Submit changes`
# deliberately miss.
SUBMIT_TEXT = re.compile(
    r"^(submit|apply|send|finish|complete|confirm)( (my|your|the))?( application| now)?[.!]?$"
)
BUTTON_TAGS = ("button", "a")
# A password or code field. The words are matched anywhere in name/id/label on purpose
# (`Passcode`, `security_answer`).
SENSITIVE_KEY = re.compile(
    r"(pass(word|code)?|otp|one.?time|verification|confirm(?:ation)? code|security (?:code|answer)"
    r"|access code|\bpin\b|enter (?:the )?code|\bssn\b|\bsin\b|social insurance|social security"
    r"|credit card|cvv|routing|iban)",
    re.I,
)
SENSITIVE_AUTOCOMPLETE = re.compile(r"^(one-time-code|current-password|new-password|cc-.+)$", re.I)
QUIET, SUBMIT = "quiet", "submit"
TYPED_MIN = 3


def _http(url: object, site: Site | None = None) -> SplitResult | None:
    """The split parts of an https URL, else None: the single gate for every rule here (http,
    relative and foreign schemes fail). Plain http passes only for a literal loopback address that
    is a host of the site itself."""
    p = split(url)
    if p is None or not p.hostname:
        return None
    if p.scheme == "https":
        return p
    if p.scheme == "http" and p.hostname in LOOPBACK and site is not None and site.has(p):
        return p
    return None


def _captcha(p: SplitResult) -> bool:
    """CAPTCHA_HOSTS holds `host` and `host/path`: an entry with a path allows that path and below
    it only."""
    for entry in CAPTCHA_HOSTS:
        host, _, path = entry.partition("/")
        if p.scheme != "https" or p.hostname != host:
            continue
        if not path or p.path == "/" + path or p.path.startswith("/" + path + "/"):
            return True
    return False


LEVER_POSTING = re.compile(r"^/[^/]+/[0-9a-fA-F-]{36}/?$")


def start_url(url: str, site: Site) -> str:
    """The URL to open a fill at: Lever's posting page gets `/apply` (query and fragment kept),
    every other stays."""
    if site.name != "lever":
        return url
    p = split(url)
    if p is None or not LEVER_POSTING.match(p.path):
        return url
    return urlunsplit((p.scheme, p.netloc, p.path.rstrip("/") + "/apply", p.query, p.fragment))


def _first_segment(path: str) -> str | None:
    parts = [x for x in str(path or "").split("/") if x]
    return parts[0] if parts else None


def nav_allowed(url: object, start: str, site: Site | None) -> bool:
    """https, and the host is a host of this site, the host the fill started on, or a captcha
    host. On the site's own hosts only the start host and the same first path segment as the start
    address are reachable. javascript:, data:, file:, chrome: never are."""
    p = _http(url, site)
    if p is None:
        return False
    if _captcha(p):
        return True
    first = _http(start, site) if start else None
    if first is None:
        return False
    same = p.netloc == first.netloc if p.scheme == "http" else p.hostname == first.hostname
    if p.scheme != first.scheme:
        return False
    if site is not None and site.has(p):
        seg = _first_segment(first.path)
        return same and bool(seg and _first_segment(p.path) == seg)
    return same


def page_label(url: object) -> str | None:
    """Host and path of a page URL (never query, fragment or credentials), or None."""
    p = split(url)
    if p is None or p.scheme not in ("http", "https") or not p.hostname:
        return None
    return p.hostname.lower() + (p.path or "/")


def _fill_allowed(method: str, url: str, site: Site | None) -> bool:
    """What a locked tab may send with a body: nothing, but a captcha's and the site's own file
    upload and autosave addresses."""
    p = _http(url, site)
    if p is None:
        return False
    if _captcha(p):
        return True
    if method != "POST" or site is None:
        return False
    if p.path in ("", "/") and any(re.match(x, p.hostname or "") for x in site.upload_hosts):
        return True
    return site.owns(p) and any(re.match(x, p.path) for x in site.allow_post)


def guard_blocks(method: str, url: str, site: Site | None) -> bool:
    """Is this a request that sends the form: a POST, PUT or PATCH to a submit path."""
    if (method or "").upper() not in ("POST", "PUT", "PATCH"):
        return False
    p = _http(url, site)
    if p is None or site is None:
        return False
    return site.owns(p) and any(re.match(x, p.path) for x in site.submit_paths)


@dataclass(frozen=True)
class Verdict:
    allow: bool
    kind: str = ""  # "" | "quiet" | "submit"


ALLOW = Verdict(True)


def _query_ok(p: SplitResult, start: str, site: Site | None) -> bool:
    first = split(start)
    known = set(site.query if site else ())
    known |= {k for k, _ in parse_qsl(first.query if first else "", keep_blank_values=True)}
    keys = (k for k, _ in parse_qsl(p.query, keep_blank_values=True))
    return all(k in known or k.startswith("utm_") for k in keys)


def _holds_typed(url: str, typed: Collection[str]) -> bool:
    """Two or more different strings the tools typed stand in the address."""
    text = _flat(unquote_plus(url))
    found = {_flat(t) for t in typed if len(t) >= TYPED_MIN and _flat(t) in text}
    return len(found) >= 2


def _flat(text: str) -> str:
    """One case, and one blank for every run of blanks: a form writes a line break as two signs."""
    return " ".join(text.casefold().split())


def _start_host(p: SplitResult, start: str, site: Site | None) -> bool:
    first = split(start)
    on_start = first is not None and p.netloc == first.netloc
    return on_start or (site is not None and site.has(p))


def _decide_get(
    url: str,
    p: SplitResult,
    *,
    document: bool,
    main_frame: bool,
    site: Site | None,
    start: str,
    typed: Collection[str],
) -> Verdict:
    if document and main_frame:
        if not (nav_allowed(url, start, site) and _query_ok(p, start, site)):
            return Verdict(False, SUBMIT)
    elif document and _start_host(p, start, site) and not _query_ok(p, start, site):
        return Verdict(False, SUBMIT)
    if _holds_typed(url, typed):
        return Verdict(False, SUBMIT)
    return ALLOW


def decide(
    method: str,
    url: str,
    *,
    resource: str,
    main_frame: bool,
    headers: Mapping[str, str],
    site: Site | None,
    start_url: str,
    typed: Collection[str],
    unlocked: bool,
    body: bool = False,
) -> Verdict:
    """Whether one request of the browser goes out. In this order, first match wins."""
    method = (method or "GET").upper()
    document = resource == "Document"
    if any(
        k.lower() == "service-worker" and str(v).lower() == "script" for k, v in headers.items()
    ):
        return Verdict(False, QUIET)
    if unlocked:
        return ALLOW
    scheme = url.split(":", 1)[0].lower()
    if scheme in ("data", "blob") and not document:
        return ALLOW
    p = _http(url, site)
    if p is None:
        return Verdict(False, QUIET)
    if _captcha(p) and not (document and main_frame):
        return ALLOW
    if method == "OPTIONS" and not body:  # a page's own OPTIONS may carry one, a preflight never
        return Verdict(False, SUBMIT) if _holds_typed(url, typed) else ALLOW
    if method in ("GET", "HEAD"):
        return _decide_get(
            url,
            p,
            document=document,
            main_frame=main_frame,
            site=site,
            start=start_url,
            typed=typed,
        )
    if _fill_allowed(method, url, site):
        return ALLOW
    loud = document or guard_blocks(method, url, site)
    return Verdict(False, SUBMIT if loud else QUIET)


def looks_sent(method: str, url: str, resource: str, site: Site | None) -> bool:
    """While the person has the window: did a request go out that looks like the form."""
    method = (method or "GET").upper()
    if method in ("GET", "HEAD", "OPTIONS"):
        return False
    return resource == "Document" or guard_blocks(method, url, site)


_DIGITS_RUN = re.compile(r"\d{6,}")
_NOTE_TOKEN = re.compile(r"[A-Za-z0-9+/=_-]+")
_HEX_TOKEN = re.compile(r"^[0-9A-Fa-f]+$")
_B64_TOKEN = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")
NOTE_MAX = 2000


def note_ok(note: object) -> bool:
    """A Continue note: at most 2000 chars, no 6+ digit run, no 6-12 char letter+digit token, no
    long hex or base64-like token."""
    if note is None:
        return True
    if not isinstance(note, str) or len(note) > NOTE_MAX:
        return False
    if re.match(r"^\s*\d{4,8}\s*$", note):
        return False
    if _DIGITS_RUN.search(note):
        return False
    return not any(_code_like(tok) for tok in _NOTE_TOKEN.findall(note))


def _code_like(tok: str) -> bool:
    letters, digits = bool(re.search(r"[A-Za-z]", tok)), bool(re.search(r"\d", tok))
    if 6 <= len(tok) <= 12 and letters and digits:
        return True
    if len(tok) >= 12 and _HEX_TOKEN.match(tok):
        return True
    if len(tok) >= 16 and _B64_TOKEN.match(tok) and letters and digits:
        return True
    mixed = any(c.isupper() for c in tok) and any(c.islower() for c in tok)
    return len(tok) >= 20 and bool(_B64_TOKEN.match(tok)) and mixed


def _button_like(el: Mapping) -> bool:
    tag, typ = (el.get("tag") or "").lower(), (el.get("type") or "").lower()
    role = (el.get("role") or "").lower()
    return tag in BUTTON_TAGS or (tag == "input" and typ == "button") or role == "button"


def is_submit(el: Mapping | None) -> bool:
    """On a button or field dict (`tag`, `type`, `text`, `aria_label`, `in_form`, `selector_hit`,
    `role`), the same rule as `isSubmit` in the page helper: an explicit submit control, one of the
    site's submit selectors, or a button-like element whose whole text or aria-label is
    Submit/Apply/Send/Finish/Complete/Confirm."""
    if not el:
        return False
    tag, typ = (el.get("tag") or "").lower(), (el.get("type") or "").lower()
    if tag == "input" and typ in ("submit", "image"):
        return True
    in_form = el.get("in_form") or el.get("form_attr")
    if tag == "button" and (typ == "submit" or (typ not in ("button", "reset") and in_form)):
        return True
    if el.get("selector_hit"):
        return True
    if not _button_like(el):
        return False
    return any(
        SUBMIT_TEXT.match((el.get(key) or "").strip().lower()) for key in ("text", "aria_label")
    )


def sensitive(field: Mapping | None) -> bool:
    """A password input, a password, one-time-code or credit-card autocomplete token, or a name,
    id or label that names one. The page helper returns such a field's value empty and masks its
    box."""
    if not field:
        return False
    if (field.get("type") or "").lower() == "password":
        return True
    if SENSITIVE_AUTOCOMPLETE.match((field.get("autocomplete") or "").strip()):
        return True
    return any(SENSITIVE_KEY.search(str(field.get(key) or "")) for key in ("name", "id", "label"))
