"""An application source for the tests: three rows of the sample office."""

from __future__ import annotations

from typing import Any

from orberad_job_applications.sources import SOURCES_POINT, Source, SourceError

PLAN = b"%PDF-1.4 labels along the top"
ANSWERS = [
    {"q": "What will you work on first?", "a": "Clear labels and two kinds of export."},
    {"q": "Which days are you in?", "a": "Tuesdays and Saturdays."},
]
ACTIONS = [{"id": "submitted", "label": "Mark as applied"}]


class Office:
    """Rows can be changed by a test; `steps` records what was written."""

    def __init__(self) -> None:
        self.url = ""  # the form's address, set when its server runs
        self.steps: list[str] = []
        self.status = {"desk-7": "ready", "desk-8": "ready", "desk-9": "applied"}
        self.fail_step = False

    def row(self, app_id: str) -> dict[str, Any]:
        if app_id not in self.status:
            raise SourceError("not_found", "No such application")
        urls = {
            "desk-7": self.url,
            "desk-8": "https://unknown.example.com/desks/8",
            "desk-9": self.url,
        }
        return {
            "id": app_id,
            "company": "Sample Company",
            "title": "Team member",
            "status": self.status[app_id],
            "url": urls[app_id],
            "files": [{"key": "k-plan", "name": "plan.pdf", "role": "resume", "size": len(PLAN)}],
            "allowed": ["submitted"] if self.status[app_id] == "ready" else [],
        }

    def envelope(self, **more: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "as_of": "2030-03-15 09:00",
            "today": "2030-03-15",
            "scores": [],
            "actions": ACTIONS,
            "batches": [],
            **more,
        }

    def list(self, queue: int, fresh: bool) -> dict[str, Any]:
        return self.envelope(apps=[self.row(a) for a in self.status], queue=[])

    def show(self, app_id: str) -> dict[str, Any]:
        app = {**self.row(app_id), "answers": ANSWERS, "events": [], "workdir": None}
        return self.envelope(app=app)

    def fetch(self, app_id, key, out, max_bytes) -> dict[str, Any]:
        out.write(PLAN)
        return {"name": "plan.pdf", "mime": "application/pdf", "bytes": len(PLAN)}

    def step(self, params: dict, dry_run: bool, if_rev: str | None) -> dict[str, Any]:
        if self.fail_step:
            raise SourceError("upstream", "the tracker is away")
        if not dry_run:
            self.steps.append(params["id"])
            self.status[params["id"]] = "applied"
        return {"ok": True, "warnings": []}

    # the contributor
    id = owner = "office-source"
    requires = ("job-applications",)
    optional = ()

    def register(self, api: Any) -> None:
        api.points.contribute(
            SOURCES_POINT,
            Source(
                id="office",
                label="Office",
                list=self.list,
                show=self.show,
                available=lambda: True,
                features=lambda: frozenset({"files", "steps"}),
                fetch=self.fetch,
                step=self.step,
            ),
        )
