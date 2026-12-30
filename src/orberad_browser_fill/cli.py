"""`orberad browser-fill status | fills | show ID | check`. Reads the store and the config only;
core refuses all of it inside an agent."""

from __future__ import annotations

import argparse
import json
import re
from typing import Any, TextIO

from orberad_browser_fill import settings
from orberad_browser_fill.record import LIVE, FillError, detail, summary

RUNTIME: Any = None  # set by `register`
_UNPRINTABLE = re.compile(r"[\x00-\x1f\x7f-\x9f]")  # text of a page may not drive the terminal


def _clean(value: object) -> str:
    return _UNPRINTABLE.sub(" ", str(value or ""))


def _line(found: dict) -> str:
    return (
        f"{found['id']} {found['state']:<12} {_clean(found.get('app_id')):<24} "
        f"{found.get('since') or '-'}"
    )


def _show(found: dict) -> str:
    out = [_line(found)]
    if found.get("reason_text"):
        out.append(f"why: {found['reason_text']}")
    for key in ("detail", "page", "agent", "step"):
        if found.get(key):
            out.append(f"{key}: {_clean(found[key])}")
    out += [f"{e['at']} {e['kind']}: {_clean(e['text'])}" for e in found["events"]]
    out += [f"picture {s['n']} {s['kind']}" for s in found["shots"]]
    out += [
        f"field {_clean(f['label'])}: {_clean(f['value'])} [{_clean(f['from']) or 'empty'}]"
        for f in found["fields"]
    ]
    if found["unanswered"]:
        out.append("unanswered: " + _clean("; ".join(found["unanswered"])))
    return "\n".join(out)


def _status() -> tuple[Any, str, int]:
    store = RUNTIME.store()
    live = [summary(f) for f in store.list_fills(live_only=True)]
    found = settings.problems(RUNTIME.settings())
    data = {"ready": not settings.blocking(found), "problems": found, "live": live}
    text = [f"ready: {'yes' if data['ready'] else 'no'}", *(f"problem: {p}" for p in found)]
    text += [_line(f) for f in live] or ["no fill"]
    return data, "\n".join(text), 0


def _fills() -> tuple[Any, str, int]:
    found = [summary(f) for f in RUNTIME.store().list_fills()[:50]]
    return found, "\n".join(_line(f) for f in found) or "no fill", 0


def _check() -> tuple[Any, str, int]:
    found = settings.problems(RUNTIME.settings())
    text = "\n".join(found) or "ok"
    return {"problems": found}, text, 1 if found else 0


def _one(fid: str) -> tuple[Any, str, int]:
    try:
        found = detail(RUNTIME.store().load(fid))
    except FillError as error:
        return {"error": str(error)}, str(error), 4 if error.status == 404 else 1
    if found["state"] not in LIVE:
        found["unlocked_until"] = None
    return found, _show(found), 0


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="action", required=True, metavar="ACTION")
        for name, text in (
            ("status", "whether a fill can start, and the live ones"),
            ("fills", "the fills, newest first"),
            ("check", "what is missing in the setup"),
        ):
            sub.add_parser(name, help=text).add_argument("--json", action="store_true")
        show = sub.add_parser("show", help="one fill")
        show.add_argument("id")
        show.add_argument("--json", action="store_true")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        if args.action == "show":
            data, text, code = _one(args.id)
        else:
            data, text, code = {"status": _status, "fills": _fills, "check": _check}[args.action]()
        print(json.dumps(data, ensure_ascii=False) if args.json else text, file=out)
        return code


COMMAND = Command
