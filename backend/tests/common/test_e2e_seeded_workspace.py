"""Unit tests for the seeded-workspace finder the page-budget cases read before each page."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

import pytest

import scripts.seed_prod_scale_fixture as fixture


def _load_seeded_workspace() -> ModuleType:
    """Load `e2e/seeded_workspace.py` by path, since `e2e/` is not a package on the test path.

    Returns:
        The loaded module.
    """
    path = Path(__file__).resolve().parents[2] / "e2e" / "seeded_workspace.py"
    spec = importlib.util.spec_from_file_location("seeded_workspace_finder_under_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sw = _load_seeded_workspace()


@dataclass(frozen=True)
class _Response:
    """A canned JSON response."""

    body: object
    status_code: int = 200

    @property
    def text(self) -> str:
        """The body as text.

        Returns:
            The body's repr.
        """
        return repr(self.body)

    def json(self) -> object:
        """The body.

        Returns:
            The canned body.
        """
        return self.body


@dataclass
class _Client:
    """A read-only client that answers from canned routes and records every path it was sent."""

    routes: Mapping[str, object]
    sent: list[str] = field(default_factory=list)

    def get(self, path: str, /, *, params: Mapping[str, str | int] | None = None) -> _Response:
        """Answer one GET from the canned routes.

        Args:
            path: The request path.
            params: The query parameters, ignored.

        Returns:
            The canned response, or a 404 for an unknown path.
        """
        del params
        self.sent.append(path)
        if path not in self.routes:
            return _Response({"detail": "not found"}, 404)
        return _Response(self.routes[path])


def _routes(slug: str, anchor: str, project: str) -> dict[str, object]:
    """The canned API answers for a workspace holding one anchor team, one other team and one project.

    Args:
        slug: The workspace's slug.
        anchor: The anchor team's key prefix.
        project: The project's name.

    Returns:
        Responses keyed by path.
    """
    base = "/api/workspaces/ws-1"
    return {
        "/api/workspaces": {"workspaces": [{"id": "ws-other", "slug": "other"}, {"id": "ws-1", "slug": slug}]},
        f"{base}/teams": {"teams": [{"id": "t-z", "key_prefix": "ZZ"}, {"id": "t-a", "key_prefix": anchor}]},
        f"{base}/issues": {"issues": [{"key": f"{anchor}-1", "title": "First issue"}]},
        f"{base}/projects": {"projects": [{"id": "p-1", "name": project}], "next_cursor": None},
    }


def test_production_fixture_shape_matches_the_seed_script() -> None:
    """The read-only production shape names what `seed_prod_scale_fixture.py` writes."""
    shape = sw.PRODUCTION_FIXTURE_SHAPE
    assert shape.slug == fixture.WORKSPACE_SLUG
    assert shape.anchor_team_key == fixture.team_key(0)
    assert shape.project_name == fixture.project_name(0)
    assert shape.issue_count == sum(fixture.TEAM_SIZES) + fixture.PROJECT_COUNT * fixture.ISSUES_PER_PROJECT


def test_default_shape_is_the_power_user_workspace() -> None:
    """With no shape the finder reads the staging power-user workspace."""
    shape = sw.POWER_USER_SHAPE
    client = _Client(_routes(shape.slug, shape.anchor_team_key, shape.project_name))
    found = sw.find_seeded_workspace(client)
    assert found.slug == sw.WORKSPACE_SLUG
    assert found.team_keys == [sw.HUGE_TEAM_KEY, "ZZ"]
    assert found.issue_count == sw.ISSUE_COUNT


def test_production_fixture_is_read_by_its_own_shape() -> None:
    """The production shape finds the fixture's slug, anchor team and project, and sends only GETs."""
    shape = sw.PRODUCTION_FIXTURE_SHAPE
    client = _Client(_routes(shape.slug, shape.anchor_team_key, shape.project_name))
    found = sw.find_seeded_workspace(client, shape=shape)
    assert found.workspace_id == "ws-1"
    assert found.slug == "e2e-prod-scale"
    assert found.team_keys == ["SA", "ZZ"]
    assert found.first_titles == {"SA": "First issue"}
    assert found.detail_key == "SA-1"
    assert found.project_id == "p-1"
    assert found.project_name == "Scale project 00"
    assert found.issue_count == shape.issue_count
    assert client.sent == [
        "/api/workspaces",
        "/api/workspaces/ws-1/teams",
        "/api/workspaces/ws-1/issues",
        "/api/workspaces/ws-1/projects",
    ]


def test_a_missing_anchor_team_is_refused() -> None:
    """A workspace without the shape's anchor team raises rather than reading the wrong team."""
    shape = sw.PRODUCTION_FIXTURE_SHAPE
    client = _Client(_routes(shape.slug, "QQ", shape.project_name))
    with pytest.raises(sw.SeededWorkspaceMissing, match="no team SA"):
        sw.find_seeded_workspace(client, shape=shape)
