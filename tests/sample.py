"""Made-up data of the tests: an office that lets out desks."""

from __future__ import annotations

import json
import os
from pathlib import Path

from orberad_browser_fill import sites

OFFICE_HOST = "forms.example.org"
OFFICE = {
    "hosts": [OFFICE_HOST],
    "submit_selectors": ["#send"],
    "submit_paths": [r"^/desks/\d+/send$"],
    "allow_post": [r"^/desks/\d+/file$"],
    "query": ["lang"],
}
FORM = f"https://{OFFICE_HOST}/desks/7/"

APPLICANT = {
    "name": {"first": "Alice", "last": "Example"},
    "email": "alice@example.com",
    "phone": "+1 202 555 0143",
    "location": {"city": "Sampleton", "country": "Exampleland"},
    "standard": [{"match": "notice period", "answer": "Four weeks from any first of a month"}],
}


def office() -> sites.Site:
    found, problems = sites.from_config({"office": OFFICE})
    assert problems == []
    return found["office"]


def applicant_file(folder: Path, data: object = None, mode: int = 0o600) -> Path:
    path = folder / "applicant.json"
    path.write_text(json.dumps(APPLICANT if data is None else data))
    os.chmod(path, mode)
    return path
