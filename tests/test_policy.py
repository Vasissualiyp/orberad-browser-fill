"""The pure rules: the submit classifier and the sensitive-field rule (both on `submit_cases.json`,
which the page tests render into a real page), the sites, the first address, the navigation
allowlist, the submit paths, the guard's decision, the note rule and the words for a stop."""

import ast
import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from orberad_browser_fill import policy, sites
from sample import FORM, OFFICE_HOST, office

CASES = json.loads((Path(__file__).parent / "submit_cases.json").read_text())
GREENHOUSE = "https://boards.greenhouse.io/demo-project/jobs/4242"
POSTING = "https://jobs.lever.co/demo-project/3f2a9b10-77aa-4c1e-9d44-0a1b2c3d4e5f"
BUILT = sites.BUILTIN


@pytest.mark.parametrize("name,host", [(n, h) for n, s in sites.BUILTIN.items() for h in s.hosts])
def test_find_each_built_in_host(name, host):
    assert sites.find(BUILT, f"https://{host}/demo-project/jobs/4242").name == name
    assert sites.find(BUILT, f"https://{host.upper()}/x").name == name


def test_find_other_hosts_http_and_garbage():
    for url in (
        "http://boards.greenhouse.io/demo-project/jobs/4242",
        "https://example.com/demo-project/jobs/4242",
        "https://greenhouse.io/demo-project/jobs/4242",
        "boards.greenhouse.io/demo-project/jobs/4242",
        "https://careers.example.com/openings/1?gh_jid=4242",
        "https://boards.greenhouse.io:x/demo",
        "",
        None,
    ):
        assert sites.find(BUILT, url) is None, url


def test_start_url_adds_apply_to_a_posting_only():
    lever = BUILT["lever"]
    assert policy.start_url(POSTING, lever) == POSTING + "/apply"
    assert policy.start_url(POSTING + "/", lever) == POSTING + "/apply"
    assert policy.start_url(POSTING + "/apply", lever) == POSTING + "/apply"
    assert policy.start_url(POSTING + "?lever-source=leaflet", lever) == (
        POSTING + "/apply?lever-source=leaflet"
    )
    for url in ("https://jobs.lever.co/demo-project", "https://jobs.lever.co/demo-project/apply"):
        assert policy.start_url(url, lever) == url
    assert policy.start_url(GREENHOUSE, BUILT["greenhouse"]) == GREENHOUSE


@pytest.mark.parametrize("name,start", [("greenhouse", GREENHOUSE), ("lever", POSTING)])
def test_nav_allowed_only_the_start_host_and_the_same_first_segment(name, start):
    site, host = BUILT[name], urlsplit(start).hostname
    assert policy.nav_allowed(f"https://{host}/demo-project/jobs/9/more", start, site)
    for other in site.hosts:
        if other != host:
            url = f"https://{other}/demo-project/jobs/9/more"
            assert not policy.nav_allowed(url, start, site)
    assert not policy.nav_allowed(f"https://{host}/other-project/jobs/9", start, site)
    assert not policy.nav_allowed(f"https://{host}/other-project", start, site)


def test_nav_allowed_start_host_of_no_site():
    start = "https://careers.example.com/desks/7/"
    assert policy.nav_allowed("https://careers.example.com/desks/7/two", start, office())


@pytest.mark.parametrize("host", sites.CAPTCHA_HOSTS)
def test_nav_allowed_captcha_hosts(host):
    assert policy.nav_allowed(f"https://{host}/x/y", POSTING, BUILT["lever"])


def test_nav_allowed_refuses_other_schemes_hosts_and_captcha_paths():
    for url in (
        "javascript:void(0)",
        "data:text/html,<b>x</b>",
        "file:///etc/passwd",
        "chrome://settings",
        "http://boards.greenhouse.io/demo-project/jobs/1",
        "https://evil.example.com/demo-project/jobs/1",
        "https://greenhouse.io/x",
        "https://www.google.com/about",
    ):
        assert not policy.nav_allowed(url, GREENHOUSE, BUILT["greenhouse"]), url


def test_plain_http_only_for_a_listed_loopback_host_with_its_port():
    found, problems = sites.from_config(
        {"annex": {"hosts": ["127.0.0.1:8137"], "submit_paths": ["^/desks/7/send$"]}}
    )
    annex, start = found["annex"], "http://127.0.0.1:8137/desks/7/"
    assert problems == [] and sites.find(found, start) is annex
    assert sites.find(found, "http://127.0.0.1:8138/desks/7/") is None
    assert policy.nav_allowed("http://127.0.0.1:8137/desks/7/two", start, annex)
    assert not policy.nav_allowed("http://127.0.0.1:8138/desks/7/", start, annex)
    assert not policy.nav_allowed("https://127.0.0.1:8137/desks/7/", start, annex)
    assert policy.guard_blocks("POST", "http://127.0.0.1:8137/desks/7/send", annex)
    assert not policy.guard_blocks("POST", "http://127.0.0.1:8137/desks/7/send", office())


@pytest.mark.parametrize("case", CASES["submit"], ids=[c["name"] for c in CASES["submit"]])
def test_is_submit_cases(case):
    assert policy.is_submit(case["el"]) is case["submit"]


def test_is_submit_cases_cover_the_rule_shapes():
    tags = {(c["el"].get("tag"), c["el"].get("type")) for c in CASES["submit"]}
    assert ("a", "") in tags and ("input", "image") in tags and ("div", "") in tags
    assert any(c["el"].get("selector_hit") for c in CASES["submit"])
    assert any(
        c["el"]["in_form"] and not c["el"].get("type")
        for c in CASES["submit"]
        if c["el"]["tag"] == "button"
    )


@pytest.mark.parametrize("case", CASES["sensitive"], ids=[c["name"] for c in CASES["sensitive"]])
def test_sensitive_cases(case):
    assert policy.sensitive(case["el"]) is case["sensitive"]


SUBMIT_URLS = {
    "greenhouse": (
        GREENHOUSE,
        "https://boards.greenhouse.io/embed/job_app",
        "https://job-boards.greenhouse.io/demo-project/jobs/4242/application",
        "https://boards-api.greenhouse.io/v1/boards/demo-project/jobs/4242",
    ),
    "lever": (
        POSTING + "/apply",
        "https://jobs.eu.lever.co/demo-project/3f2a9b10-77aa-4c1e-9d44-0a1b2c3d4e5f/apply/",
        "https://api.lever.co/v0/postings/demo-project/3f2a9b10?key=abc",
        "https://api.lever.co/v0/postings/demo-project/3f2a9b10/apply?key=abc",
    ),
}


@pytest.mark.parametrize("name,url", [(n, u) for n, urls in SUBMIT_URLS.items() for u in urls])
def test_guard_blocks_each_submit_path(name, url):
    assert policy.guard_blocks("POST", url, BUILT[name])


def test_guard_blocks_subdomains_of_a_built_in_site_and_no_lookalike():
    green = BUILT["greenhouse"]
    for url in (
        "https://greenhouse.io/v1/boards/demo-project/jobs/4242",
        "https://other.greenhouse.io/demo-project/jobs/4242/application",
    ):
        assert policy.guard_blocks("POST", url, green), url
    for url in (
        "https://evilgreenhouse.io/v1/boards/demo-project/jobs/4242",
        "https://greenhouse.io.evil.example/v1/boards/demo-project/jobs/4242",
        "http://boards-api.greenhouse.io/v1/boards/demo-project/jobs/4242",
    ):
        assert not policy.guard_blocks("POST", url, green), url
    assert not policy.nav_allowed(
        "https://boards-api.greenhouse.io/v1/boards/demo-project/jobs/4242", GREENHOUSE, green
    )
    assert sites.find(BUILT, "https://api.lever.co/v0/postings/demo-project/x") is None


def test_guard_blocks_other_methods_and_paths():
    green = BUILT["greenhouse"]
    assert not policy.guard_blocks("GET", GREENHOUSE, green)
    for method in ("post", "PUT", "PATCH"):
        assert policy.guard_blocks(method, GREENHOUSE, green)
    assert not policy.guard_blocks("POST", GREENHOUSE + "/resume", green)  # an upload
    assert not policy.guard_blocks("POST", "https://example.com/demo/jobs/4242", green)
    assert not policy.guard_blocks("POST", GREENHOUSE.replace("https", "http"), green)
    assert not policy.guard_blocks("POST", "", green)
    assert not policy.guard_blocks("POST", GREENHOUSE, None)


def ask(method, url, *, resource="XHR", main_frame=False, site=None, start=FORM, **kw):
    return policy.decide(
        method,
        url,
        resource=resource,
        main_frame=main_frame,
        headers=kw.get("headers", {}),
        site=site or office(),
        start_url=start,
        typed=kw.get("typed", ()),
        unlocked=kw.get("unlocked", False),
        body=kw.get("body", False),
    )


def page(url, **kw):
    return ask("GET", url, resource="Document", main_frame=True, **kw)


OK, QUIET, LOUD = policy.ALLOW, policy.Verdict(False, "quiet"), policy.Verdict(False, "submit")


def test_decide_a_service_worker_script_never_passes():
    headers = {"Service-Worker": "script"}
    assert ask("GET", FORM + "worker.js", headers=headers) == QUIET
    assert ask("GET", FORM + "worker.js", headers=headers, unlocked=True) == QUIET


def test_decide_unlocked_lets_everything_else_go():
    assert ask("POST", FORM + "send", resource="Document", unlocked=True) == OK
    assert page("https://elsewhere.example.com/", unlocked=True) == OK


def test_decide_data_and_blob_and_other_addresses():
    assert ask("GET", "data:image/png;base64,AA==", resource="Image") == OK
    assert ask("GET", "blob:https://forms.example.org/1", resource="Fetch") == OK
    for url in ("data:text/html,x", "file:///etc/passwd", "http://forms.example.org/desks/7/"):
        assert page(url) == QUIET, url


def test_decide_captcha_addresses_pass_but_not_as_the_main_page():
    url = "https://www.google.com/recaptcha/api/siteverify"
    assert ask("POST", url) == OK and ask("GET", url, resource="Document") == OK
    assert page(url) == OK  # the allowlist lets a captcha page be reached by a plain GET
    assert ask("POST", url, resource="Document", main_frame=True) == OK


def test_decide_a_preflight_passes():
    assert ask("OPTIONS", FORM + "send") == OK
    assert ask("OPTIONS", FORM + "send", body=True) == QUIET  # no preflight has a body
    assert ask("OPTIONS", FORM + "count", body=True) == QUIET
    typed = ("Alice", "Example Hollow")
    assert ask("OPTIONS", FORM + "?x=alice&y=example+hollow", typed=typed) == LOUD


def test_decide_the_main_page_needs_the_allowlist_and_known_query_keys():
    assert page(FORM) == OK
    assert page(FORM + "?lang=en&utm_medium=poster") == OK
    assert page(FORM + "?first=Alice") == LOUD
    assert page(FORM + "?ref=1", start=FORM + "?ref=9") == OK
    assert page("https://elsewhere.example.com/desks/7/") == LOUD
    assert ask("HEAD", FORM + "?first=Alice", resource="Document", main_frame=True) == LOUD


def test_decide_frames_of_the_form_keep_the_query_rule_and_others_do_not():
    assert ask("GET", FORM + "map?first=Alice", resource="Document") == LOUD
    assert ask("GET", FORM + "map?lang=en", resource="Document") == OK
    assert ask("GET", "https://maps.example.com/?q=desk", resource="Document") == OK


def test_decide_an_address_holding_two_typed_strings_is_refused():
    typed = ("Alice", "Example Hollow")
    url = "https://images.example.com/a.png?x=alice&y=example+hollow"
    assert ask("GET", url, resource="Image", typed=typed) == LOUD
    lines = ("Alice", "Labels\nand two kinds of export")
    broken = "https://images.example.com/a.png?x=alice&y=labels%0D%0Aand+two+kinds+of+export"
    assert ask("GET", broken, resource="Image", typed=lines) == LOUD
    assert ask("GET", "https://images.example.com/a.png?x=alice", typed=typed) == OK
    assert ask("GET", "https://images.example.com/a?x=ALICE%20alice", typed=typed) == OK


def test_decide_other_methods_only_the_listed_upload_paths():
    assert ask("POST", FORM + "file") == OK
    assert ask("PUT", FORM + "file") == QUIET
    assert ask("POST", FORM + "count") == QUIET
    assert ask("POST", "https://elsewhere.example.com/desks/7/file") == QUIET
    assert ask("POST", FORM + "send") == LOUD  # a submit path, however it is sent
    assert ask("POST", FORM + "count", resource="Document") == LOUD
    assert ask("DELETE", FORM + "file") == QUIET


def test_decide_the_storage_bucket_takes_a_file_at_its_root_only():
    green = BUILT["greenhouse"]
    bucket = "https://grnhse-files-eu-1.s3.amazonaws.com/"
    kw = {"site": green, "start": GREENHOUSE}
    assert ask("POST", bucket, **kw) == OK
    for method, url in (
        ("PUT", bucket),
        ("POST", bucket + "other/key"),
        ("POST", "https://evil.s3.amazonaws.com/"),
        ("POST", "https://grnhse-x.s3.amazonaws.com.evil.example/"),
        ("POST", bucket.replace("https", "http")),
    ):
        assert not ask(method, url, **kw).allow, url
    assert ask("POST", "https://jobs.lever.co/parseResume", site=BUILT["lever"]) == OK


def test_looks_sent():
    site = office()
    assert policy.looks_sent("POST", FORM + "send", "XHR", site)
    assert policy.looks_sent("POST", "https://elsewhere.example.com/x", "Document", site)
    assert not policy.looks_sent("POST", FORM + "file", "XHR", site)
    assert not policy.looks_sent("GET", FORM, "Document", site)


def test_page_label_has_no_query_fragment_or_credentials():
    assert policy.page_label(f"https://u:p@{OFFICE_HOST}/desks/7/?a=1#b") == (
        "forms.example.org/desks/7/"
    )
    assert policy.page_label("data:text/plain,x") is None and policy.page_label(None) is None


def test_note_rule():
    for note in (None, "Choose the half day, please.", "Call on Friday at 9."):
        assert policy.note_ok(note), note
    for note in ("482913", "the code is 90210471", "  5531 ", "x1y2z3w", "deadbeefdeadbeef", 7):
        assert not policy.note_ok(note), note
    assert not policy.note_ok("a" * 2001)


def test_fill_ids():
    assert policy.FILL_ID_RE.fullmatch("bf-00aa11bb22")
    for bad in ("bf-00AA11BB22", "bf-00aa11bb2", "bf-00aa11bb223", "00aa11bb22", "bf_00aa11bb22"):
        assert policy.FILL_ID_RE.fullmatch(bad) is None, bad


def test_reasons():
    assert policy.REASONS == policy.AGENT_REASONS + policy.SERVER_REASONS
    assert len(set(policy.REASONS)) == len(policy.REASONS) == len(policy.REASON_TEXT)
    assert all(policy.REASON_TEXT[r].strip() for r in policy.REASONS)
    assert policy.REASON_TEXT["guard_blocked"].endswith("Nothing was sent.")


def test_the_rules_import_nothing_that_reads_or_writes():
    tree = ast.parse(Path(policy.__file__).read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module)
    assert names <= {
        "__future__",
        "re",
        "urllib.parse",
        "collections.abc",
        "dataclasses",
        "orberad_browser_fill.sites",
    }
