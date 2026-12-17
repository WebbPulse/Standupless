"""`TeamCategories.preload`: many teams' status categories from one workspace read, shared by later lookups."""

from __future__ import annotations

from typing import Any

from webbpulse.testing import count_dynamodb_reads

from app.common.issue_rules import TeamCategories, status_categories
from tests.domains.helpers import make_team

WORKSPACE = "01JB00000000000000000000WS"
"""The workspace every team of these tests sits in."""

TEAMS = [f"01JB0000000000000000TCAT{index:02d}" for index in range(6)]
"""Six teams, enough that one read per team would show."""


def seed(repositories: Any) -> None:
    """Create the `TEAMS`, each with its default statuses."""
    for index, team in enumerate(TEAMS):
        make_team(repositories, WORKSPACE, team, f"TC{index}")


def test_preload_reads_every_team_at_once_and_lookups_then_read_nothing(repositories: Any) -> None:
    """Six teams cost the same few queries one would, and each lookup after answers what a lookup on first use would."""
    seed(repositories)
    lookup = TeamCategories(repositories, WORKSPACE)

    with count_dynamodb_reads() as preloading:
        lookup.preload(TEAMS)
    with count_dynamodb_reads() as looking_up:
        loaded = {team: lookup(team) for team in TEAMS}

    assert 0 < preloading.total <= 3, preloading.describe()
    assert looking_up.total == 0, looking_up.describe()
    for team in TEAMS:
        assert loaded[team] == status_categories(repositories, WORKSPACE, team)
        assert "completed" in loaded[team].values()


def test_preload_skips_loaded_teams_and_lookups_outside_it_still_read(repositories: Any) -> None:
    """A second preload of the same teams reads nothing, and a team left out is read on first use."""
    seed(repositories)
    lookup = TeamCategories(repositories, WORKSPACE)
    lookup.preload(TEAMS[:3])

    with count_dynamodb_reads() as again:
        lookup.preload(TEAMS[:3])
    with count_dynamodb_reads() as outside:
        found = lookup(TEAMS[4])

    assert again.total == 0, again.describe()
    assert outside.total > 0
    assert found == status_categories(repositories, WORKSPACE, TEAMS[4])
