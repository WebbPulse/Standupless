"""The operator command that seeds the production-scale load fixture and adds viewers to it."""

from __future__ import annotations

from typing import Any

import pytest

import scripts.seed_prod_scale_fixture as fixture
from app.common import team_writes
from app.common.db.dynamo.client import get_client, table_name
from app.common.db.dynamo.memberships import APP_ROLE, VIEWER_ROLE
from app.common.db.dynamo.tables import TABLES
from scripts.seed_prod_scale_fixture import (
    FOREIGN_WORKSPACE,
    MEMBER_ELSEWHERE,
    PRODUCTION_SHAPE,
    STAGE_ACCOUNTS,
    UNCHANGED,
    USER_NOT_FOUND,
    WORKSPACE_NOT_FOUND,
    WORKSPACE_SLUG,
    Shape,
    add_viewer,
    issue_title,
    main,
    project_name,
    seed,
    team_key,
    team_titles,
)
from tests.domains.helpers import OWNER, add_member, make_user, make_workspace

SMALL = Shape(team_sizes=(7, 4, 2), label_count=5, project_count=4, issues_per_project=2)

STAGING = STAGE_ACCOUNTS["staging"]

PERSON = "01JB0000000000000000PERSON"

EMAIL = "viewer@example.com"

OTHER_WORKSPACE = "01JB00000000000000000000WS"


def _staging() -> str:
    """The staging account, as the credentials would report it."""
    return STAGING


def _row_counts() -> dict[str, int]:
    """How many items every product table holds."""
    client = get_client()
    return {spec.suffix: client.scan(TableName=table_name(spec), Select="COUNT")["Count"] for spec in TABLES}


def _workspace(repositories: Any) -> Any:
    """The fixture workspace row."""
    return repositories.workspaces.get_by_slug(WORKSPACE_SLUG)


@pytest.fixture(autouse=True)
def _keep_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    """Restore the table prefix `main` sets, so no other test sees the stage's."""
    from app.common.core.config import settings

    monkeypatch.setenv("DYNAMODB_TABLE_PREFIX", settings.dynamodb_table_prefix)


def _seeded(repositories: Any) -> Any:
    """The small shape, seeded once."""
    assert main(["--stage", "staging", "--seed", "--apply"], account_of=_staging, shape=SMALL) == 0
    return _workspace(repositories)


def test_the_production_shape_holds_the_measured_counts() -> None:
    """Fifteen teams summing to 1,980 issues, plus sixty projects of four issues."""
    assert len(PRODUCTION_SHAPE.team_sizes) == 15
    assert PRODUCTION_SHAPE.team_issue_count == 1980
    assert PRODUCTION_SHAPE.project_issue_count == 240
    assert PRODUCTION_SHAPE.total_issue_count == 2220
    assert PRODUCTION_SHAPE.label_count == 30


def test_production_is_refused_without_the_flag(repositories: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """Production needs `--allow-production`, and the refusal comes before any credential check."""

    def never() -> str:
        raise AssertionError("the account was read")

    assert main(["--stage", "production", "--seed", "--apply"], account_of=never) == 2
    assert "--allow-production" in capsys.readouterr().err
    assert _workspace(repositories) is None


def test_another_account_is_refused(repositories: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """Credentials outside the stage's account touch nothing, production included."""
    assert main(["--stage", "staging", "--seed", "--apply"], account_of=lambda: "000000000000", shape=SMALL) == 2
    assert "refused" in capsys.readouterr().err
    assert (
        main(["--stage", "production", "--allow-production", "--seed", "--apply"], account_of=_staging, shape=SMALL)
        == 2
    )
    assert _workspace(repositories) is None


def test_the_modes_are_exclusive() -> None:
    """Seeding and adding a viewer cannot be asked for together, and one of them is required."""
    with pytest.raises(SystemExit):
        main(["--stage", "staging", "--seed", "--add-viewer", EMAIL], account_of=_staging)
    with pytest.raises(SystemExit):
        main(["--stage", "staging"], account_of=_staging)


def test_a_dry_run_writes_nothing_and_plans_the_production_shape(
    repositories: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without `--apply` every table keeps its rows and the plan states the full counts and tables."""
    before = _row_counts()
    assert main(["--stage", "staging", "--seed"], account_of=_staging) == 0
    assert _row_counts() == before

    lines = capsys.readouterr().out.strip().splitlines()
    assert all(line.startswith("dry-run seed stage=staging ") for line in lines)
    assert "step=workspace existing=0 create=1 tables=workspaces,audit" in lines[0]
    assert any("step=teams existing=0 create=15 " in line for line in lines)
    assert any("step=labels existing=0 create=" in line for line in lines)
    assert any("step=issues team=SA existing=0 create=360 tables=issues," in line for line in lines)
    assert any("step=projects existing=0 create=60 " in line for line in lines)
    assert any("step=project_issues existing=0 create=240 " in line for line in lines)
    assert any("step=cycles existing=0 create=15 tables=team_config,planning" in line for line in lines)
    assert lines[-1] == "dry-run seed stage=staging step=total_issues existing=0 create=2220"


def test_an_apply_seeds_the_shape_under_an_agent(repositories: Any) -> None:
    """The fixture has no owner, one app agent, a business comp grant, every team, issue and project, and cycles."""
    workspace = _seeded(repositories)
    assert workspace.name == "Production-scale load fixture"
    assert workspace.comp_plan == "business"
    assert workspace.effective_plan() == "business"

    members = repositories.memberships.list_members(workspace.id)
    assert [member.role for member in members] == [APP_ROLE]
    agent = repositories.users.get(members[0].user_id)
    assert agent.is_app and agent.display_name == "prod-scale-seed" and agent.email_notifications is False

    teams = [repositories.teams.get_by_key_prefix(workspace.id, team_key(i)) for i in range(len(SMALL.team_sizes))]
    total = 0
    for index, (team, size) in enumerate(zip(teams, SMALL.team_sizes, strict=True)):
        titles = team_titles(repositories, team)
        assert {issue_title(team_key(index), row) for row in range(size)} <= titles
        total += len(titles)
        assert team_writes.cycle_settings(repositories, workspace.id, team.team_id).enabled is True
        assert len(repositories.team_config.list_labels(workspace.id, team.team_id)) > 0
    assert total == SMALL.total_issue_count

    projects = repositories.planning.list_projects(workspace.id)
    assert sorted(project.name for project in projects) == [project_name(i) for i in range(SMALL.project_count)]
    started = repositories.issues.iter_for_assignee(workspace.id, agent.id)
    assert started and all(issue.created_by == agent.id for issue in started)


def test_a_second_apply_creates_nothing(repositories: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """Re-running finds every row and writes none."""
    _seeded(repositories)
    capsys.readouterr()
    before = _row_counts()
    assert main(["--stage", "staging", "--seed", "--apply"], account_of=_staging, shape=SMALL) == 0
    assert all(" created=0 " in line or line.endswith(" created=0") for line in capsys.readouterr().out.splitlines())
    assert _row_counts() == before


def test_a_partial_seed_resumes(repositories: Any) -> None:
    """A run cut short leaves teams and projects half done, and the next creates only what is missing."""
    partial = Shape(team_sizes=(3, 1, 0), label_count=5, project_count=1, issues_per_project=1)
    seed(repositories, partial, apply=True)
    outcomes = {(o.step, o.team): o for o in seed(repositories, SMALL, apply=True)}

    assert (outcomes[("teams", "")].existing, outcomes[("teams", "")].created) == (3, 0)
    assert (outcomes[("issues", "SA")].existing, outcomes[("issues", "SA")].created) == (3, 4)
    assert (outcomes[("issues", "SC")].existing, outcomes[("issues", "SC")].created) == (0, 2)
    assert (outcomes[("projects", "")].existing, outcomes[("projects", "")].created) == (1, 3)
    assert (outcomes[("project_issues", "")].existing, outcomes[("project_issues", "")].created) == (1, 7)

    workspace = _workspace(repositories)
    assert len(repositories.memberships.list_members(workspace.id)) == 1
    teams = [repositories.teams.get_by_key_prefix(workspace.id, team_key(i)) for i in range(3)]
    assert sum(len(team_titles(repositories, team)) for team in teams) == SMALL.total_issue_count


def test_a_viewer_is_added_once(repositories: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """A dry run writes nothing, the apply adds the viewer and an audit row, and a repeat is unchanged."""
    workspace = _seeded(repositories)
    make_user(repositories, PERSON, EMAIL, "Viewer")
    capsys.readouterr()

    before = _row_counts()
    assert main(["--stage", "staging", "--add-viewer", EMAIL], account_of=_staging) == 0
    assert _row_counts() == before
    printed = capsys.readouterr().out.strip()
    assert printed == f"dry-run add-viewer stage=staging user={PERSON} role=viewer outcome=added"
    assert EMAIL not in printed

    assert main(["--stage", "staging", "--add-viewer", EMAIL, "--apply"], account_of=_staging) == 0
    assert repositories.memberships.get(workspace.id, PERSON).role == VIEWER_ROLE
    assert capsys.readouterr().out.strip() == f"add-viewer stage=staging user={PERSON} role=viewer outcome=added"
    assert add_viewer(repositories, EMAIL, apply=True) == (UNCHANGED, PERSON)


def test_a_viewer_in_another_workspace_is_refused(repositories: Any) -> None:
    """A person who belongs anywhere else is never added."""
    workspace = _seeded(repositories)
    make_user(repositories, PERSON, EMAIL)
    make_workspace(repositories, OTHER_WORKSPACE, "acme", PERSON)
    assert add_viewer(repositories, EMAIL, apply=True) == (MEMBER_ELSEWHERE, PERSON)
    assert repositories.memberships.get(workspace.id, PERSON) is None


def test_a_member_at_another_role_is_refused(repositories: Any) -> None:
    """A person in the fixture who is not a viewer is left as they are."""
    workspace = _seeded(repositories)
    make_user(repositories, PERSON, EMAIL)
    add_member(repositories, workspace.id, PERSON, "member")
    assert add_viewer(repositories, EMAIL, apply=True) == (FOREIGN_WORKSPACE, PERSON)
    assert repositories.memberships.get(workspace.id, PERSON).role == "member"


def test_a_tenant_holding_the_slug_is_never_touched(repositories: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """A real workspace on the fixture's slug refuses both modes with exit 2 and writes nothing."""
    make_user(repositories, OWNER, "owner@example.com")
    make_workspace(repositories, OTHER_WORKSPACE, WORKSPACE_SLUG, OWNER)
    make_user(repositories, PERSON, EMAIL)
    before = _row_counts()

    assert main(["--stage", "staging", "--seed", "--apply"], account_of=_staging, shape=SMALL) == 2
    assert main(["--stage", "staging", "--seed"], account_of=_staging, shape=SMALL) == 2
    assert main(["--stage", "staging", "--add-viewer", EMAIL, "--apply"], account_of=_staging) == 2
    assert _row_counts() == before
    assert "not provably the fixture" in capsys.readouterr().err
    assert add_viewer(repositories, EMAIL, apply=True) == (FOREIGN_WORKSPACE, PERSON)
    assert repositories.memberships.list_members(OTHER_WORKSPACE)[0].user_id == OWNER


def test_an_empty_workspace_the_script_created_resumes(repositories: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A run that stopped before its agent existed is still recognised by its audit row, and resumes."""

    def stop(*_args: object, **_kwargs: object) -> None:
        """Fail the way an interrupted run would, right after the workspace is written."""
        raise RuntimeError("interrupted")

    agent_step = fixture._agent_step
    monkeypatch.setattr(fixture, "_agent_step", stop)
    with pytest.raises(RuntimeError, match="interrupted"):
        main(["--stage", "staging", "--seed", "--apply"], account_of=_staging, shape=SMALL)
    monkeypatch.setattr(fixture, "_agent_step", agent_step)
    workspace = _workspace(repositories)
    assert repositories.memberships.list_members(workspace.id) == []
    assert main(["--stage", "staging", "--seed", "--apply"], account_of=_staging, shape=SMALL) == 0
    assert fixture.find_agent_id(repositories, workspace.id) is not None


def test_unknown_people_and_a_missing_fixture_are_refused(
    repositories: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown address exits non-zero without echoing it, and no fixture means nothing to join."""
    assert main(["--stage", "staging", "--add-viewer", EMAIL, "--apply"], account_of=_staging) == 1
    printed = capsys.readouterr().out.strip()
    assert printed == f"add-viewer stage=staging user=unknown role=viewer outcome={USER_NOT_FOUND}"
    assert EMAIL not in printed

    make_user(repositories, OWNER, EMAIL)
    assert add_viewer(repositories, EMAIL, apply=True) == (WORKSPACE_NOT_FOUND, OWNER)
    assert add_viewer(repositories, EMAIL, apply=False)[0] == WORKSPACE_NOT_FOUND
