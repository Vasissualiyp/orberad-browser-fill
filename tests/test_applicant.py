"""The applicant file: private to the person, secret-looking keys dropped at any depth, unknown
top-level keys dropped, caps."""

import json
import os

import pytest

from orberad_browser_fill import applicant
from sample import APPLICANT, applicant_file


def load(folder, data):
    return applicant.load(applicant_file(folder, data))


def test_the_file_loads_and_drops_the_password(tmp_path):
    full = {
        **APPLICANT,
        "links": {"website": "https://example.com/alice"},
        "work_authorization": {"Exampleland": "yes"},
        "eeo": "prefer not to say",
        "password": "open-sesame",
    }
    got = load(tmp_path, full)
    assert got == {k: v for k, v in full.items() if k != "password"}
    assert "open-sesame" not in json.dumps(got)


@pytest.mark.parametrize("bad", ["{not json", "[]", '"text"', "null", "", "[" * 100000])
def test_a_broken_file_is_an_error(tmp_path, bad):
    path = applicant_file(tmp_path)
    path.write_text(bad)
    with pytest.raises(applicant.ApplicantError):
        applicant.load(path)


def test_an_empty_object_is_an_empty_profile(tmp_path):
    assert load(tmp_path, {}) == {}


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o620, 0o666])
def test_a_file_open_to_others_is_refused(tmp_path, mode):
    path = applicant_file(tmp_path, mode=mode)
    with pytest.raises(applicant.ApplicantError, match="chmod 600"):
        applicant.load(path)


def test_a_link_a_directory_a_pipe_and_a_missing_or_relative_path_are_refused(tmp_path):
    real = applicant_file(tmp_path)
    link = tmp_path / "link.json"
    link.symlink_to(real)
    pipe = tmp_path / "pipe.json"
    os.mkfifo(pipe, 0o600)
    for path in (link, tmp_path, pipe, tmp_path / "none.json", "applicant.json", ""):
        with pytest.raises(applicant.ApplicantError):
            applicant.load(path)


def test_a_file_that_is_too_large_is_refused(tmp_path):
    path = applicant_file(tmp_path, {"eeo": "x" * 70000})
    with pytest.raises(applicant.ApplicantError, match="64 KB"):
        applicant.load(path)


def test_a_file_of_another_owner_is_refused(tmp_path, monkeypatch):
    path = applicant_file(tmp_path)
    mine = os.getuid()
    monkeypatch.setattr(applicant.os, "getuid", lambda: mine + 1)
    with pytest.raises(applicant.ApplicantError, match="must be yours"):
        applicant.load(path)


def test_secret_looking_keys_are_dropped_at_any_depth(tmp_path):
    got = load(
        tmp_path,
        {
            "name": {"first": "Bob", "last": "Sample", "password": "x", "passcode": "1"},
            "email": "bob@example.com",
            "location": {"city": "Sampleton", "token": "shh"},
            "links": {"website": "https://example.com/bob", "otp": "0"},
            "work_authorization": {"Exampleland": "yes", "token": "t", "SIN": "1", "apiCode": "c"},
            "standard": [{"match": "m", "answer": "a", "secret": "s", "ssn": "2"}],
            "password": "top",
            "token": "top",
        },
    )
    assert got == {
        "name": {"first": "Bob", "last": "Sample"},
        "email": "bob@example.com",
        "location": {"city": "Sampleton"},
        "links": {"website": "https://example.com/bob"},
        "work_authorization": {"Exampleland": "yes"},
        "standard": [{"match": "m", "answer": "a"}],
    }


def test_unknown_top_level_keys_are_dropped(tmp_path):
    got = load(tmp_path, {"email": "bob@example.com", "locker": "3", "notes": "n", "address": "x"})
    assert set(got) == {"email"}


def test_caps(tmp_path):
    entries = [{"match": f"m{i}", "answer": f"a{i}"} for i in range(43)]
    bad = [
        {"match": "m" * 81, "answer": "ok"},
        {"match": "ok", "answer": "a" * 1001},
        {"match": "", "answer": "no match"},
        {"match": "no answer"},
        "not a table",
    ]
    got = load(
        tmp_path,
        {
            "name": {"first": "x" * 301, "last": "y" * 300},
            "email": "e" * 301,
            "phone": 2025550143,
            "location": {"city": "Sampleton", "region": 4},
            "work_authorization": {"Exampleland": "yes", "Otherland": "u" * 301},
            "eeo": "e" * 301,
            "standard": bad + entries,
        },
    )
    assert got["name"] == {"last": "y" * 300}
    assert "email" not in got and "phone" not in got and "eeo" not in got
    assert got["location"] == {"city": "Sampleton"}
    assert got["work_authorization"] == {"Exampleland": "yes"}
    assert got["standard"] == entries[:40]
    exact = {"email": "e" * 300, "standard": [{"match": "m" * 80, "answer": "a" * 1000}]}
    assert load(tmp_path, exact) == exact


def test_wrong_shapes_are_dropped(tmp_path):
    wrong = {
        "name": "text",
        "location": ["a"],
        "links": None,
        "work_authorization": "yes",
        "standard": {"match": "x"},
        "eeo": 5,
    }
    assert load(tmp_path, wrong) == {}


def test_the_secret_words_and_the_country_keys(tmp_path):
    secrets = ("password", "passcode", "pass_code", "apiCode", "secret_code")
    secrets += ("token", "secret", "otp", "ssn", "sin", "code")
    work = {"Sinland": "yes", "country_code": "XX", **dict.fromkeys(secrets, "x")}
    got = load(tmp_path, {"work_authorization": work})
    assert got["work_authorization"] == {"Sinland": "yes", "country_code": "XX"}
    for key in secrets:
        assert applicant.SECRET_KEY.search(key), key
    for key in ("work_authorization", "Sinland", "country_code"):
        assert applicant.SECRET_KEY.search(key) is None, key
