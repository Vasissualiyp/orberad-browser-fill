"""A visible browser fills in application forms from your own profile. You submit."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

__version__ = "0.1.0"

BASE = "/api/x/browser-fill/"
STATE = "browser-fill"
RATES = (("browser-fill-read", 120), ("browser-fill-shot", 120), ("browser-fill-act", 10))
# method, path, handler, rate, audit name (None: no line), a person's act
ROUTES = (
    ("GET", "status", "get_status", "read", None, False),
    ("GET", "fills", "get_fills", "read", None, False),
    ("GET", "fills/{id}", "get_fill", "read", None, False),
    ("GET", "fills/{id}/shots/{n}", "get_shot", "shot", None, False),
    ("GET", "view", "get_view", "act", "view", False),
    ("POST", "apps/{id}/start/preview", "post_start_preview", "read", None, False),
    ("POST", "apps/{id}/start", "post_start", "act", "start", True),
    ("POST", "fills/{id}/continue", "post_continue", "act", "continue", True),
    ("POST", "fills/{id}/unlock", "post_unlock", "act", "unlock", True),
    ("POST", "fills/{id}/lock", "post_lock", "act", "lock", True),
    ("POST", "fills/{id}/submitted", "post_submitted", "act", "submitted", True),
    ("POST", "fills/{id}/stop", "post_stop", "act", "stop", True),
)
PASS_S = 5  # between two looks at the fills
GC_S = 3600


class Runtime:
    """The service `browser-fill.flow`: built when first asked for, after the boot."""

    def __init__(self, api: Any) -> None:
        self.api, self.booted = api, None
        self._flow: Any = None
        self._lock = threading.Lock()

    def ready(self, booted: Any) -> None:
        self.booted = booted

    def settings(self) -> Any:
        from orberad_browser_fill import settings

        # the config files only: what the web overlay holds is never read
        return settings.read(self.booted.config.section("plugins.browser-fill"))

    def store(self) -> Any:
        from orberad_browser_fill.store import Store

        return Store(self.api.paths.plugin_state_dir / STATE, self.api.clock.now)

    def _fleet_tools(self) -> set[str]:
        from orberad.mcp import tools as core_tools

        found = {tool.name for tool in core_tools.CORE}
        found.update(tool.name for tool in self.booted.points.items("core.mcp_tools"))
        return found

    @property
    def flow(self) -> Any:
        with self._lock:
            if self._flow is None:
                self._flow = self._build()
            return self._flow

    def _build(self) -> Any:
        from orberad.agents import records, send

        from orberad_browser_fill import flow, notify
        from orberad_browser_fill.host import Host

        store = self.store()
        store.hooks.append(
            notify.hook(lambda: self.booted.services.get("core.notify"), self.api.log)
        )
        host = Host(
            self.api,
            settings=self.settings,
            # the flow is made below, from this host
            on_note=lambda *note: built.note(*note),  # noqa: PLW0108
            on_gone=lambda why: built.gone(why),  # noqa: PLW0108
        )
        built = flow.Flow(
            flow.Deps(
                store=store,
                host=host,
                settings=self.settings,
                client=lambda: self.booted.services.require(flow.CLIENT_SERVICE, ">=0"),
                records=records.get,
                send=send,
                fleet_tools=self._fleet_tools,
                agent_dir=self.api.paths.plugin_state_dir / STATE / "agent",
                clock=self.api.clock,
                log=self.api.log,
            )
        )
        return built

    def run(self, stop: threading.Event) -> None:
        """The worker of the web server: the browser's clock, the fills and the tool socket."""
        from orberad_browser_fill import bridge, reconcile

        flow = self.flow
        reconcile.after_start(flow)
        server = bridge.Bridge(self.api.paths.plugin_state_dir / STATE, flow.tool, self.api.log)
        server.start()
        # on its own: a slow answer about an application must not hold the browser's heartbeat
        beat = threading.Thread(target=self._beat, args=(flow, stop), name="orberad-fill-beat")
        beat.start()
        collected = None
        try:
            while not stop.wait(PASS_S):
                try:
                    reconcile.pass_(flow)
                    now = self.api.clock.monotonic()
                    if collected is None or now - collected >= GC_S:
                        collected = now
                        reconcile.gc(flow)
                except Exception:
                    self.api.log.warning("browser-fill: a pass failed", exc_info=True)
        finally:
            server.stop()
            flow.host.stop("server")
            beat.join(5)

    def _beat(self, flow: Any, stop: threading.Event) -> None:
        while not stop.wait(1):
            try:
                flow.host.tick()
            except Exception:
                self.api.log.warning("browser-fill: a heartbeat failed", exc_info=True)

    def row_fields(self, rows: list[dict]) -> dict[str, dict]:
        from orberad_browser_fill import sites
        from orberad_browser_fill.record import TERMINAL

        known = self.settings().sites
        live: dict[str, dict] = {}
        ended: dict[str, dict] = {}
        for fill in self.store().list_fills():  # newest first
            (ended if fill["state"] in TERMINAL else live).setdefault(fill["app_id"], fill)
        out = {}
        for row in rows:
            found: dict[str, Any] = {"known": sites.find(known, row.get("url") or "") is not None}
            if fill := live.get(row["id"]):
                found.update(id=fill["id"], state=fill["state"])
            elif done := ended.get(row["id"]):
                found.update(id=done["id"])
            out[row["id"]] = found
        return out

    def doctor(self) -> dict[str, str]:
        from orberad_browser_fill import settings

        found = settings.problems(self.settings())
        return {
            "status": "warn" if found else "ok",
            "detail": " ".join(found) or "ready",
            "fix": "orberad browser-fill check" if found else "",
        }


class Plugin:
    id = owner = "browser-fill"
    requires = ("job-applications",)

    def register(self, api: Any) -> None:
        from orberad.kernel.contrib import (
            AssetBundle,
            CliCommand,
            DoctorCheck,
            NotifyKind,
            Policy,
            RateCategory,
            Route,
            SettingsSchema,
            Worker,
        )
        from orberad.kernel.lazy import lazy
        from orberad_job_applications.sources import ROW_FIELDS_POINT, RowField

        from orberad_browser_fill import cli, notify, settings, tools

        runtime = Runtime(api)
        api.on_ready(runtime.ready)
        cli.RUNTIME = runtime
        api.services.provide("browser-fill.flow", runtime, version="1.0")
        add = api.points.contribute
        for name, per_minute in RATES:
            add("core.rate_limits", RateCategory(name, per_minute))
        for method, path, target, rate, audit, act in ROUTES:
            policy = Policy(
                role="owner",
                human=act,
                rate=f"browser-fill-{rate}",
                own_rate=method == "POST" and not act,
                audit=f"browser-fill.{audit}" if audit else None,
                audit_text=False,
                max_body=16384,
            )
            handler = lazy(f"orberad_browser_fill.routes:{target}")
            add("core.routes", Route(method, BASE + path, handler, policy))
        add("core.settings", SettingsSchema("browser-fill", "server", settings.SCHEMA))
        add("core.notify_kinds", NotifyKind(notify.ATTENTION, notify.NEEDS_YOU))
        add("core.notify_kinds", NotifyKind(notify.FAILED, notify.FAILED_TITLE))
        add("core.workers", Worker("browser-fill.host", runtime.run))
        add("core.doctor_checks", DoctorCheck("browser-fill.setup", runtime.doctor))
        add(
            "core.cli",
            CliCommand(
                name="browser-fill",
                help="application forms being filled: status, list, check",
                target="orberad_browser_fill.cli:COMMAND",
                inside_agent="refuse",
            ),
        )
        static = str(Path(__file__).parent / "static")
        add("core.assets", AssetBundle("browser-fill", static, ("entry.js",), css=("fill.css",)))
        add(ROW_FIELDS_POINT, RowField("browser-fill", runtime.row_fields))
        for tool in tools.tools(api.paths.plugin_state_dir / STATE):
            add("core.mcp_tools", tool)


def contributor() -> Plugin:
    return Plugin()
