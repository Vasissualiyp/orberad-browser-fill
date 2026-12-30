"""Rules read off the sources: no HTML from strings, nothing that submits, and the line budgets."""

import json
import re
from pathlib import Path

from conftest import ROOT
from orberad_browser_fill import applicant, settings

SRC = ROOT / "src" / "orberad_browser_fill"


def sources(*kinds: str) -> dict[str, str]:
    found = {
        str(path.relative_to(ROOT)): path.read_text(encoding="utf-8")
        for path in SRC.rglob("*")
        if path.suffix in kinds
    }
    assert found
    return found


def test_text_never_becomes_html():
    for name, text in sources(".js").items():
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", text), name


def test_nothing_can_submit():
    for name, text in sources(".py", ".js").items():
        for banned in (".submit(", "requestSubmit", '"Enter"', "'Enter'", "dispatchMouseEvent"):
            assert banned not in text, (name, banned)


def test_the_page_clicks_only_what_the_guard_of_the_click_let_through():
    text = sources(".js")["src/orberad_browser_fill/inject/act.js"]
    lines = text.splitlines()
    clicks = [i for i, line in enumerate(lines) if re.search(r"\.click\(\)", line)]
    assert clicks
    for i in clicks:
        assert any("guardClick(" in line for line in lines[i - 5 : i]), lines[i - 5 : i + 1]
    for name, other in sources(".js").items():
        if "/inject/" in name and not name.endswith("act.js"):
            assert ".click()" not in other, name


def test_line_budgets():
    for name, text in sources(".py", ".js", ".css").items():
        assert len(text.splitlines()) <= 600, name


def test_no_link_in_the_tree():
    assert not [p for p in Path(SRC).rglob("*") if p.is_symlink()]


def test_the_example_applicant_file_loads_as_it_stands(tmp_path):
    example = (ROOT / "docs" / "applicant.example.json").read_text(encoding="utf-8")
    path = tmp_path / "applicant.json"
    path.write_text(example, encoding="utf-8")
    path.chmod(0o600)
    loaded = applicant.load(str(path))
    assert loaded == json.loads(example)


def test_the_readme_names_every_setting():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name in settings.Settings.__dataclass_fields__:
        assert name == "errors" or f"`{name}" in readme or f".{name}" in readme, name
