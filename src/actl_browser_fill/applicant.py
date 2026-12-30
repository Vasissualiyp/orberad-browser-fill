"""The applicant file: the person's contact details, links, work authorisation, EEO preference and
standard answers, named by `applicant_file` in config.toml. The file must be the person's own and
closed to everybody else. Unknown top-level keys are dropped, secret-looking keys (`pass`, `token`,
`secret`, `code`, `otp`, `ssn`, `sin`) are dropped at any depth, strings are capped (300; standard
`match` 80, `answer` 1000) and `standard` holds at most 40 entries. Nothing of it is logged or
copied."""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path
from typing import Any

STRING_MAX = 300
MATCH_MAX, ANSWER_MAX = 80, 1000
STANDARD_MAX = 40
FILE_MAX = 64 * 1024
# Whole-word key parts only: Singapore/country_code/work_authorization stay;
# password/passcode/pass/token/secret/otp/ssn/sin/code are dropped.
SECRET_KEY = re.compile(
    r"(?<![A-Za-z])(?<!country_)(?<!country)"
    r"(?i:password|passcode|passwd|pass|token|secret|otp|ssn|sin|code)(?![a-z])"
    r"|(?<=[a-z])(?<!country)(?:Password|Passcode|Passwd|Token|Secret|Otp|Ssn|Sin|Code)(?![a-z])"
)
SUBKEYS = {
    "name": ("first", "last", "preferred"),
    "location": ("city", "region", "country"),
    "links": ("linkedin", "github", "website", "scholar"),
}
SCALARS = ("email", "phone", "eeo")


class ApplicantError(Exception):
    """The file cannot be used; the message says what to do."""


def _secret_key(key: object) -> bool:
    if not isinstance(key, str):
        return True
    if key.strip().lower().replace("-", "_") in {"country_code", "countrycode"}:
        return False
    return bool(SECRET_KEY.search(key))


def _text(value: object, limit: int = STRING_MAX) -> str | None:
    """A string within the cap, else None (an over-long or wrong-typed value is dropped, never
    cut)."""
    return value if isinstance(value, str) and len(value) <= limit else None


def _strings(raw: dict, keys: tuple[str, ...]) -> dict[str, str]:
    out = {}
    for key in keys:
        if _secret_key(key) or key not in raw:
            continue
        text = _text(raw[key])
        if text is not None:
            out[key] = text
    return out


def _standard(value: object) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    for entry in value if isinstance(value, list) else []:
        if len(cleaned) >= STANDARD_MAX:
            break
        if not isinstance(entry, dict):
            continue
        match, answer = (
            _text(entry.get("match"), MATCH_MAX),
            _text(entry.get("answer"), ANSWER_MAX),
        )
        if match and answer:
            cleaned.append({"match": match, "answer": answer})
    return cleaned


def _clean(raw: dict) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for section, keys in SUBKEYS.items():
        value = raw.get(section)
        if isinstance(value, dict) and (cleaned := _strings(value, keys)):
            out[section] = cleaned
    out.update(_strings(raw, SCALARS))
    work = raw.get("work_authorization")
    if isinstance(work, dict):
        keys = tuple(k for k in work if isinstance(k, str))
        if cleaned := _strings(work, keys):
            out["work_authorization"] = cleaned
    if standard := _standard(raw.get("standard")):
        out["standard"] = standard
    return out


def load(path: str | Path) -> dict[str, Any]:
    """The validated profile. ApplicantError when the file is missing, not private or not a JSON
    object. A link is refused; the checks are made on the open file."""
    name = str(path)
    if not name or not os.path.isabs(name):
        raise ApplicantError("Set applicant_file to the absolute path of your applicant file.")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(name, flags)
    except OSError:
        raise ApplicantError(f"The applicant file cannot be read: {name}") from None
    try:
        found = os.fstat(fd)
        if not stat.S_ISREG(found.st_mode):
            raise ApplicantError(f"The applicant file is not a plain file: {name}")
        if found.st_uid != os.getuid() or found.st_mode & 0o077:
            raise ApplicantError(f"The applicant file must be yours and private: chmod 600 {name}")
        data = os.read(fd, FILE_MAX + 1)
    finally:
        os.close(fd)
    if len(data) > FILE_MAX:
        raise ApplicantError(f"The applicant file is larger than 64 KB: {name}")
    try:
        raw = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ApplicantError(f"The applicant file is not valid JSON: {name}") from None
    if not isinstance(raw, dict):
        raise ApplicantError(f"The applicant file is not a JSON object: {name}")
    return _clean(raw)
