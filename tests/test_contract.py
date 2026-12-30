"""The plugin as core's own check reads it."""

from agentctl_core.testing import plugins

from conftest import ROOT


def test_it_loads_beside_job_applications(jobs_tree):
    booted = plugins.boot_with([jobs_tree, ROOT])
    assert plugins.report_of(booted, "browser-fill").status == "ok"
