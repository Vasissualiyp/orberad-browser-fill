"""Names instead of values. The agent's conversation is read on viewer devices and by other agents
and goes to the model's provider, so a value of the person's file or an answer of an application is
never in a tool result: the agent names it (`applicant:email`, `answer:3`), and what the page holds
is shown back as the agent's own text, the name it used, or `[filled]`."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

HIDE_MIN = 4
FILLED = "[filled]"
NO_VALUE = "There is no such value."
ABOUT = {
    "name.first": "First name",
    "name.last": "Family name",
    "name.full": "First name and family name",
    "name.preferred": "Preferred name",
    "email": "E-mail address",
    "phone": "Telephone number",
    "location.city": "Town",
    "location.region": "Region",
    "location.country": "Country",
    "links.linkedin": "Profile on a career site",
    "links.github": "Code profile",
    "links.website": "Own web site",
    "links.scholar": "Publications page",
    "eeo": "Answer for voluntary self-identification",
}


class NoValue(Exception):
    def __init__(self) -> None:
        super().__init__(NO_VALUE)


def profile(applicant: Mapping[str, Any]) -> dict[str, str]:
    """name -> value, of the person's file. The standard answers are `standard:N`."""
    out: dict[str, str] = {}
    for key in ("name", "location", "links"):
        for sub, value in (applicant.get(key) or {}).items():
            out[f"applicant:{key}.{sub}"] = value
    first, last = out.get("applicant:name.first"), out.get("applicant:name.last")
    if first and last:
        out["applicant:name.full"] = f"{first} {last}"
    for key in ("email", "phone", "eeo"):
        if applicant.get(key):
            out[f"applicant:{key}"] = applicant[key]
    for country, value in (applicant.get("work_authorization") or {}).items():
        out[f"applicant:work_authorization.{country}"] = value
    for number, entry in enumerate(applicant.get("standard") or [], 1):
        out[f"standard:{number}"] = entry["answer"]
    return out


def answers(found: Sequence[Mapping[str, str]]) -> dict[str, str]:
    """name -> answer, of the application's answers."""
    return {f"answer:{n}": str(a.get("a") or "") for n, a in enumerate(found, 1)}


def names(applicant: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What the `applicant` tool lists: the names, never the values."""
    out = []
    for name, value in profile(applicant).items():
        if name.startswith("standard:"):
            continue
        key = name.removeprefix("applicant:")
        about = ABOUT.get(key)
        if about is None and key.startswith("work_authorization."):
            about = f"Right to work in {key.split('.', 1)[1]}"
        out.append({"name": name, "about": about or key, "length": len(value)})
    return out


def standard(applicant: Mapping[str, Any]) -> list[dict[str, str]]:
    return [
        {"name": f"standard:{n}", "match": e["match"]}
        for n, e in enumerate(applicant.get("standard") or [], 1)
    ]


def resolve(name: str, applicant: Mapping[str, Any], found: Sequence[Mapping[str, str]]) -> str:
    value = {**profile(applicant), **answers(found)}.get(name)
    if not value:
        raise NoValue()
    return value


@dataclass
class Hidden:
    """The values that may stand in no result: replaced by their names, longest first."""

    pairs: list[tuple[str, str]] = field(default_factory=list)  # (value, name)

    @classmethod
    def of(cls, applicant: Mapping[str, Any], found: Sequence[Mapping[str, str]] = ()) -> Hidden:
        every = {**profile(applicant), **answers(found)}
        pairs = [(v, n) for n, v in every.items() if len(v) >= HIDE_MIN]
        return cls(sorted(pairs, key=lambda p: (-len(p[0]), p[1])))

    def text(self, value: str) -> str:
        if not value or not self.pairs:
            return value
        found = {v.casefold(): n for v, n in reversed(self.pairs)}
        pattern = "|".join(re.escape(v) for v, _ in self.pairs)
        return re.sub(
            pattern, lambda m: f"[{found.get(m[0].casefold(), 'hidden')}]", value, flags=re.I
        )

    def __call__(self, obj: Any) -> Any:
        """Every string of a result, keys left as they are."""
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, Mapping):
            return {k: self(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self(v) for v in obj]
        return obj


@dataclass
class Shown:
    """Per fill, in memory: what the agent may see of each field it wrote."""

    refs: dict[str, tuple[str, str]] = field(default_factory=dict)  # ref -> (held, seen)
    named: set[str] = field(default_factory=set)  # radio groups chosen by a name
    typed: set[str] = field(default_factory=set)  # refs written by a name, for the record

    def wrote(self, ref: str, held: str, seen: str, *, name: str = "", group: str = "") -> None:
        self.refs[ref] = (held, seen)
        if name:
            self.typed.add(ref)
        else:
            self.typed.discard(ref)
        if group:
            if name:
                self.named.add(group)
            else:
                self.named.discard(group)

    def source(self, ref: str, value: str) -> str:
        """Where a field's value came from: a name, "agent", "page" or ""."""
        held, seen = self.refs.get(ref, (None, None))
        if held == value and held is not None:
            return seen if ref in self.typed else "agent"
        return "page" if value else ""

    def field(self, data: Mapping[str, Any]) -> dict[str, Any]:
        """A field of the page as the agent gets it."""
        out = dict(data)
        ref, value = str(out.get("ref") or ""), str(out.get("value") or "")
        radio = out.get("type") in ("radio", "checkbox")
        by_name = radio and out.get("name") in self.named
        if by_name:
            out.pop("checked", None)
        held, seen = self.refs.get(ref, (None, None))
        if held is not None and held == value and not by_name:
            out["value"] = seen
        elif by_name:
            out["value"] = seen or ""
        elif out.get("sensitive"):
            out["value"] = FILLED if out.get("filled") else ""
        elif radio:
            out["value"] = ""
        elif value:
            out["value"] = FILLED
        else:
            out["value"] = ""
        return out
