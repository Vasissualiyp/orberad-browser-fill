"""The settings of the config section and the sites a person names there: a wrong value never
allows more."""

import pytest

from orberad_browser_fill import settings, sites
from sample import OFFICE, applicant_file


def which(name: str) -> str | None:
    return f"/stand-in/{name}" if name in ("chromium", "x11vnc", "websockify") else None


def test_defaults():
    s = settings.read(None)
    assert (s.browser, s.display, s.view, s.view_listen, s.view_port) == (
        "",
        "",
        False,
        "127.0.0.1",
        6080,
    )
    assert set(s.sites) == {"greenhouse", "lever"} and s.errors == () and not s.headless
    assert settings.browser_program(s, which) == "/stand-in/chromium"


def test_every_listed_setting_is_for_config_toml_only():
    properties = settings.SCHEMA["properties"]
    assert set(properties) == {"browser", "display", "kind", "model", "view"}
    assert all(p["x-file-only"] is True for p in properties.values())


@pytest.mark.parametrize(
    "argument",
    [
        "--remote-debugging-port=9222",
        "--remote-debugging-pipe",
        "--user-data-dir=/x",
        "--proxy-server=direct://",
        "--proxy-bypass-list=*",
        "--no-proxy-server",
        "--load-extension=/x",
        "--disable-features=X",
        "--enable-features=IsolateSandboxedIframes",
        "--disable-web-security",
        "--profile-directory=Default",
        "-single-dash",
        "https://example.com/",
    ],
)
def test_an_argument_that_opens_a_way_in_is_refused_with_the_whole_list(argument):
    s = settings.read({"browser_args": ["--lang=en", argument]})
    assert s.browser_args == () and s.errors


def test_browser_args_limit_and_headless():
    assert settings.read({"browser_args": ["--a"] * 11}).errors
    s = settings.read({"browser_args": ["--headless=new"]})
    assert s.headless and settings.HIDDEN in settings.problems(s, which)


@pytest.mark.parametrize("address", ["127.0.0.1", "::1", "172.20.0.1", "fd00::2"])
def test_private_listen_addresses(address):
    assert settings.check_listen(address) == address


@pytest.mark.parametrize(
    "address",
    [
        *("0.0.0.0", "::", "", "localhost", "box1", "8.8.8.8", "192.0.3.1", "172.32.0.1"),
        *("fe80::1", "fe80::1%eth0", "::1%lo", "224.0.0.1", "ff02::1", "255.255.255.255"),
        *("::ffff:8.8.8.8", "::ffff:0.0.0.0", "::ffff:127.0.0.1", "127.1", "0", "0x7f000001"),
        *("127.0.0.1:80", "[::1]", "127.0.0.1/8", "169.254.1.1", "2001:4860:4860::8888"),
    ],
)
def test_public_names_and_wildcards_are_refused(address):
    with pytest.raises(settings.HostError):
        settings.check_listen(address)
    s = settings.read({"view": True, "view_listen": address})
    assert s.view is False and s.errors


def test_blanks_around_the_address_do_not_reach_the_link():
    s = settings.read({"view": True, "view_listen": " ::1 ", "novnc_dir": "/srv/novnc"})
    assert s.view and s.view_listen == "::1"


@pytest.mark.parametrize(
    "section",
    [{"view": "yes"}, {"view": True, "view_port": 80}, {"view": True, "view_port": "6080"}],
)
def test_a_wrong_view_value_turns_the_view_off(section):
    assert settings.read(section).view is False


def test_a_wrong_display_means_an_own_one():
    s = settings.read({"display": ":0"})
    assert s.display == "own" and s.errors


def test_a_site_of_the_person():
    s = settings.read({"sites": {"office": OFFICE}})
    assert s.errors == () and sites.find(s.sites, "https://forms.example.org/desks/7/")


@pytest.mark.parametrize(
    "name,change",
    [
        ("greenhouse", {}),
        ("Office", {}),
        ("g" * 21, {}),
        ("office", {"hosts": []}),
        ("office", {"hosts": ["boards.greenhouse.io"]}),
        ("office", {"hosts": ["*.example.org"]}),
        ("office", {"hosts": ["forms.example.org:8443"]}),
        ("office", {"hosts": ["192.0.2.7"]}),
        ("office", {"hosts": ["192.0.2.7:80"]}),
        ("office", {"hosts": ["localhost:8000"]}),
        ("office", {"hosts": ["127.0.0.1"]}),
        ("office", {"submit_paths": ["/send"]}),
        ("office", {"allow_post": ["^/send"]}),
        ("office", {"allow_post": ["^($"]}),
        ("office", {"upload_hosts": ["files.example.org"]}),
        ("office", {"query": ["x" * 201]}),
        ("office", {"submit_selectors": ["a"] * 21}),
        ("office", {"unknown": []}),
    ],
)
def test_a_wrong_site_is_left_out_whole_and_named(name, change):
    s = settings.read({"sites": {name: {**OFFICE, **change}}})
    assert set(s.sites) == {"greenhouse", "lever"} and len(s.errors) == 1
    assert s.errors[0].startswith(f"sites.{name}:")
    assert s.sites["greenhouse"] is sites.BUILTIN["greenhouse"]


def test_at_most_ten_sites():
    many = {f"s{i}": {"hosts": [f"s{i}.example.org"]} for i in range(12)}
    s = settings.read({"sites": many})
    assert len(s.sites) == 12 and s.errors == ("sites: at most 10 sites",)


def test_a_window_nobody_can_reach_is_named(tmp_path):
    (tmp_path / "vnc.html").touch()
    view = settings.read({"view": True, "novnc_dir": str(tmp_path)})
    off = settings.read({})
    assert settings.out_of_reach(off, True, lambda n: n) == [settings.NO_WINDOW]
    assert settings.out_of_reach(view, True, lambda n: None) == [settings.NO_WINDOW]
    assert settings.out_of_reach(view, True, lambda n: n) == []
    assert settings.out_of_reach(off, False, lambda n: n) == []
    hidden = settings.read({"browser_args": ["--headless=new"]})
    assert settings.out_of_reach(hidden, True, lambda n: n) == [settings.HIDDEN]


def test_problems_name_what_is_missing(tmp_path):
    nothing = settings.problems(settings.read({}), lambda name: None)
    assert any("browser program" in p for p in nothing)
    assert any("applicant_file" in p for p in nothing)
    good = str(applicant_file(tmp_path))
    assert settings.problems(settings.read({"applicant_file": good}), which) == []
    viewing = settings.read({"applicant_file": good, "view": True})
    found = settings.problems(viewing, lambda n: "/c" if n == "chromium" else None)
    assert [p.split(":")[0] for p in found] == ["Remote view"] * 3
    assert settings.blocking(found) == []
