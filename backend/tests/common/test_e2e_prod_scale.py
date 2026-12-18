"""Unit tests for the production-scale seed's shape and its idempotent seeding."""

from __future__ import annotations

import csv
import importlib.util
import io
import sys
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

import pytest


def _load_prod_scale() -> ModuleType:
    """Load `e2e/prod_scale.py` by path, since `e2e/` is not a package on the test path.

    Returns:
        The loaded module.
    """
    path = Path(__file__).resolve().parents[2] / "e2e" / "prod_scale.py"
    spec = importlib.util.spec_from_file_location("prod_scale_under_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ps = _load_prod_scale()


def test_status_mix_matches_the_weights_over_every_hundred_rows() -> None:
    """Each hundred consecutive rows carry exactly the production status mix."""
    counts = Counter(ps.status_for(index) for index in range(100))
    assert dict(counts) == dict(ps.STATUS_MIX)


def test_issue_csv_assigns_only_started_issues() -> None:
    """Started rows go to the seeding user and every other row is unassigned."""
    rows = list(csv.DictReader(io.StringIO(ps.issue_csv("SA", 200, "user@example.test"))))
    assert len(rows) == 200
    assert rows[0]["Title"] == ps.issue_title("SA", 0)
    for row in rows:
        expected = "user@example.test" if row["Status"] == ps.STARTED_STATUS else ""
        assert row["Assignee Email"] == expected
    assert sum(row["Status"] == ps.STARTED_STATUS for row in rows) == 40


def test_shape_totals_match_the_production_counts() -> None:
    """Fifteen teams, 1,980 imported issues, and project and triage issues on top."""
    assert len(ps.TEAM_SIZES) == 15
    assert sum(ps.TEAM_SIZES) == 1980
    assert ps.total_issue_count(triage_enabled=False) == 1980 + 240
    assert ps.total_issue_count(triage_enabled=True) == 1980 + 240 + 12


@dataclass
class _Response:
    """A canned response."""

    status_code: int
    body: object = None

    @property
    def text(self) -> str:
        """The body as text."""
        return str(self.body)

    def json(self) -> object:
        """The body."""
        return self.body


@dataclass
class _FakeApi:
    """An in-memory stand-in for the API that records every write."""

    triage_status: int = 403
    workspaces: list[dict[str, object]] = field(default_factory=list)
    teams: list[dict[str, object]] = field(default_factory=list)
    projects: list[dict[str, object]] = field(default_factory=list)
    teams_with_issues: set[str] = field(default_factory=set)
    writes: list[str] = field(default_factory=list)

    def get(self, url: str, *, params: Mapping[str, str | int] | None = None) -> _Response:
        """Answer a read from the in-memory state."""
        query = dict(params or {})
        if url == "/api/workspaces":
            return _Response(200, {"workspaces": self.workspaces})
        if url.endswith("/teams"):
            return _Response(200, {"teams": self.teams})
        if url.endswith("/projects"):
            return _Response(200, {"projects": self.projects, "next_cursor": None})
        if url.endswith("/issues"):
            has = query.get("team_id") in self.teams_with_issues
            return _Response(200, {"issues": [{"key": "X-1"}] if has else []})
        if "/imports/" in url:
            return _Response(200, {"status": "completed"})
        if url.endswith("/issues/triage"):
            return _Response(200, {"issues": []})
        if url.endswith("/triage-settings"):
            if self.triage_status == 403:
                return _Response(403, {})
            return _Response(200, {"enabled": True})
        return _Response(404, {})

    def post(self, url: str, *, json: object = None) -> _Response:
        """Record a create and answer it."""
        self.writes.append(f"POST {url}")
        assert isinstance(json, dict)
        if url == "/api/workspaces":
            row: dict[str, object] = {"id": "ws1", "slug": json["slug"]}
            self.workspaces.append(row)
            return _Response(201, row)
        if url.endswith("/teams"):
            row = {"id": f"t-{json['key_prefix']}", "key_prefix": json["key_prefix"]}
            self.teams.append(row)
            return _Response(201, row)
        if url.endswith("/imports"):
            self.teams_with_issues.add(str(json["team_id"]))
            return _Response(202, {"import_id": "imp"})
        if url.endswith("/projects"):
            row = {"id": f"p{len(self.projects)}", "name": json["name"]}
            self.projects.append(row)
            return _Response(201, row)
        return _Response(201, {"id": "issue"})

    def patch(self, url: str, *, json: object = None) -> _Response:
        """Record a settings change and answer it."""
        self.writes.append(f"PATCH {url}")
        if url.endswith("/triage-settings"):
            return _Response(self.triage_status, {})
        return _Response(200, {})


def test_ensure_workspace_creates_the_full_shape_without_triage_when_unpaid() -> None:
    """A first run creates every team, import and project, and leaves triage off on a 403."""
    api = _FakeApi()
    seeded = ps.ensure_workspace(api, "user@example.test")
    assert seeded.slug == ps.WORKSPACE_SLUG
    assert seeded.triage_enabled is False
    assert len(api.teams) == 15
    assert sum(write.endswith("/imports") for write in api.writes) == 15
    assert len(api.projects) == ps.PROJECT_COUNT
    assert seeded.project_name == ps.project_name(0)


def test_ensure_workspace_is_a_no_op_create_on_a_second_run() -> None:
    """A second run finds everything and creates nothing."""
    api = _FakeApi()
    ps.ensure_workspace(api, "user@example.test")
    api.writes.clear()
    ps.ensure_workspace(api, "user@example.test")
    assert [write for write in api.writes if write.startswith("POST")] == []


def test_find_workspace_reads_a_seeded_workspace_without_writing() -> None:
    """A read-only run finds the full shape, including triage, and sends no write."""
    api = _FakeApi(triage_status=200)
    seeded = ps.ensure_workspace(api, "owner@example.test")
    api.writes.clear()
    found = ps.find_workspace(api)
    assert api.writes == []
    assert found == seeded
    assert found.triage_enabled is True


def test_find_workspace_reads_triage_off_when_the_plan_refuses_it() -> None:
    """A 403 on the triage settings read means triage is off, as the seed records it."""
    api = _FakeApi()
    ps.ensure_workspace(api, "owner@example.test")
    api.writes.clear()
    found = ps.find_workspace(api)
    assert api.writes == []
    assert found.triage_enabled is False
    assert found.issue_count == ps.total_issue_count(triage_enabled=False)


def test_find_workspace_refuses_a_missing_workspace_instead_of_creating_it() -> None:
    """With no workspace under the slug, the read raises and creates nothing."""
    api = _FakeApi()
    with pytest.raises(ps.SeedError, match=ps.WORKSPACE_SLUG):
        ps.find_workspace(api)
    assert api.writes == []


def test_find_workspace_refuses_a_partial_shape() -> None:
    """A workspace missing a team is reported by key and left untouched."""
    api = _FakeApi()
    ps.ensure_workspace(api, "owner@example.test")
    api.teams = [team for team in api.teams if team["key_prefix"] != ps.team_key(3)]
    api.writes.clear()
    with pytest.raises(ps.SeedError, match=f"missing teams {ps.team_key(3)}"):
        ps.find_workspace(api)
    assert api.writes == []
