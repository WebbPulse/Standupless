"""The seed profile's sizing, its pathological shapes, and an idempotent run against moto."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest
from webbpulse.seed import SeedError, SeedRefused, generate, run

from app.common.api.schemas.issues import TITLE_MAX
from app.common.api.schemas.planning import ProjectRead
from app.common.core.constants import ISSUE_BODY_MAX_BYTES
from app.common.db.dynamo.client import table_name
from app.common.db.dynamo.planning import as_project
from app.common.db.dynamo.tables import COMMENTS, COUNTERS, ISSUES, PLANNING, USERS, WORKSPACES
from app.common.db.dynamo.users import EMAIL_INDEX
from seed import build
from seed.job import JOB, PRODUCTION_ACCOUNT_IDS, build_job, owner_from_environment, seed_profile, table_prefix
from seed.profile import PROFILE, SOURCE_TEAM_ISSUES, Pathologies, Profile, TeamShape, scaled_profile

TINY = Profile(
    name="tiny",
    version=1,
    scale=1,
    workspace_slug="seed-tiny",
    workspace_name="Seed tiny",
    teams=(TeamShape("XHUG", "Huge", 40, 4, 2), TeamShape("XTWO", "Two", 10, 1, 1)),
    workspace_labels=2,
    typical_parent_every=5,
    typical_children=2,
    median_body_chars=200,
    pathologies=Pathologies(
        wide_parent_children=6,
        deep_chain=3,
        deep_thread_comments=12,
        long_comment_chars=5000,
        huge_project_issues=15,
        long_body_chars=2000,
        long_body_every=7,
        capped_bodies=2,
        long_title_every=9,
    ),
)


def _all_rows(profile: Profile) -> Iterator[build.Row]:
    """Every row a profile seeds, in the engine's order.

    Args:
        profile: The profile.

    Yields:
        Each row.
    """
    yield from build.workspace_rows(profile, "owner")
    for index in range(len(profile.teams)):
        yield from build.team_rows(profile, "owner", index)
    for index in range(profile.issue_count):
        yield from build.issue_rows(profile, "owner", index)


def _issues(profile: Profile) -> list[dict[str, object]]:
    """Every issue item a profile seeds.

    Args:
        profile: The profile.

    Returns:
        The items.
    """
    return [row.item for row in _all_rows(profile) if row.table is ISSUES]


def test_power_user_profile_is_ten_times_the_source_workspace() -> None:
    """The default profile multiplies every source team by ten and adds a long tail of teams."""
    source_issues = sum(count for _, count in SOURCE_TEAM_ISSUES)
    assert PROFILE.scale == 10
    assert len(PROFILE.teams) == 150
    assert PROFILE.issue_count == 34_600
    assert PROFILE.issue_count >= source_issues * 10
    assert PROFILE.label_count == 662
    assert PROFILE.project_count == 1_140
    assert PROFILE.teams[0].issues == max(PROFILE.teams, key=lambda team: team.issues).issues == 11_070


def test_pathologies_scale_and_respect_the_app_caps() -> None:
    """The outliers grow with the profile but never past what the app accepts."""
    pathologies = PROFILE.pathologies
    assert pathologies.wide_parent_children == 240
    assert pathologies.deep_chain == 10
    assert pathologies.deep_thread_comments == 500
    assert pathologies.huge_project_issues == 1_730
    assert pathologies.long_comment_chars < ISSUE_BODY_MAX_BYTES
    assert pathologies.long_body_chars <= ISSUE_BODY_MAX_BYTES
    assert scaled_profile(1).issue_count == sum(count for _, count in SOURCE_TEAM_ISSUES)


def test_huge_team_carries_the_wide_parent_and_the_deep_chain() -> None:
    """Issue 1 has the widest fan-out and a chain as deep as the profile asks for follows it."""
    links = build.parents(TINY, TINY.teams[0], huge=True)
    children = Counter(links.values())
    assert children[1] == TINY.pathologies.wide_parent_children

    def depth(number: int) -> int:
        """How many ancestors an issue has.

        Args:
            number: The issue's number.

        Returns:
            Its depth.
        """
        return 0 if number not in links else 1 + depth(links[number])

    assert max(depth(number) for number in links) == TINY.pathologies.deep_chain


def test_titles_and_bodies_reach_the_caps() -> None:
    """Some titles sit at the title cap, some bodies at the byte cap, none past either."""
    issues = _issues(TINY)
    titles = [len(str(issue["title"])) for issue in issues]
    bodies = [len(str(issue.get("body", "")).encode()) for issue in issues]
    assert max(titles) == TITLE_MAX
    assert max(bodies) == ISSUE_BODY_MAX_BYTES
    assert sum(1 for size in bodies if size == ISSUE_BODY_MAX_BYTES) == TINY.pathologies.capped_bodies


def test_deep_thread_and_long_comment() -> None:
    """The first issue carries the deep thread, with the one long comment inside it."""
    first_issue = build.issue_id_for(TINY, TINY.teams[0], 1)
    thread = [row.item for row in _all_rows(TINY) if row.table is COMMENTS and row.item["issue_id"] == first_issue]
    assert len(thread) == TINY.pathologies.deep_thread_comments
    assert max(len(str(comment["body"])) for comment in thread) == TINY.pathologies.long_comment_chars


def test_huge_project_and_long_tail() -> None:
    """The huge team's first project holds the pathological issue count."""
    team = build.seeded_team(TINY, 0)
    in_first = [issue for issue in _issues(TINY) if issue.get("project_id") == team.project_ids[0]]
    assert len(in_first) >= TINY.pathologies.huge_project_issues


def test_every_seeded_project_validates_as_the_api_reads_it() -> None:
    """Each seeded project row builds a `ProjectRead`, so listing the seeded projects cannot fail."""
    projects = [as_project(row.item) for row in _all_rows(TINY) if row.table is PLANNING]
    assert len(projects) == sum(len(build.seeded_team(TINY, index).project_ids) for index in range(len(TINY.teams)))
    for project in projects:
        assert ProjectRead.from_row(project).status == build.PROJECT_STATUS


def test_rows_are_deterministic_and_keys_unique() -> None:
    """Two builds give identical rows, and no two rows share a table and key."""
    first = [row.seed_item() for row in _all_rows(TINY)]
    second = [row.seed_item() for row in _all_rows(TINY)]
    assert first == second
    keys = [(item.table, tuple(sorted(item.key.items()))) for item in first]
    assert len(keys) == len(set(keys))


def test_shape_change_changes_the_engine_hash() -> None:
    """Any shape change reaches the engine's manifest hash, so the next run writes the delta."""
    wider = Profile(**{**TINY.__dict__, "workspace_labels": 3})
    assert seed_profile(TINY).content_hash != seed_profile(wider).content_hash
    assert seed_profile(TINY).content_hash == seed_profile(TINY).content_hash


def test_engine_generates_one_entity_per_workspace_team_and_issue() -> None:
    """The engine's entity counts follow the profile."""
    counts = Counter(entity.type for entity in generate(seed_profile(TINY)))
    assert counts == {"workspace": 1, "team": 2, "issue": 50}


def test_staging_runs_write_to_the_staging_tables() -> None:
    """The e2e workflow marks staging only with ENVIRONMENT, and that picks the staging tables."""
    assert table_prefix({"ENVIRONMENT": "staging"}) == "standupless-staging"
    assert table_prefix({"ENVIRONMENT": "staging", "DYNAMODB_TABLE_PREFIX": "x"}) == "x"


@pytest.mark.usefixtures("dynamo_tables")
def test_second_run_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A first run writes every row, and a second reads only the manifest and writes nothing."""
    monkeypatch.setenv("ENVIRONMENT", "test")
    prefix = table_name(WORKSPACES).removesuffix(f"-{WORKSPACES.suffix}")
    job = build_job(TINY, prefix=prefix, owner=lambda: "owner-1")

    first = run(job)
    assert first.outcome == "seeded"
    assert first.written == sum(1 for _ in _all_rows(TINY))

    second = run(job)
    assert second.outcome == "up_to_date"
    assert second.written == 0
    assert second.reads == 1


@pytest.mark.usefixtures("dynamo_tables")
def test_seeded_rows_read_back_through_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's own repositories read the seeded workspace, team and issue."""
    from app.common.db.dynamo.issues import IssueRepository
    from app.common.db.dynamo.teams import TeamRepository
    from app.common.db.dynamo.workspaces import WorkspaceRepository

    monkeypatch.setenv("ENVIRONMENT", "test")
    prefix = table_name(WORKSPACES).removesuffix(f"-{WORKSPACES.suffix}")
    run(build_job(TINY, prefix=prefix, owner=lambda: "owner-1"))

    workspace = WorkspaceRepository().get_by_slug(TINY.workspace_slug)
    assert workspace is not None
    team = build.seeded_team(TINY, 0)
    assert TeamRepository().get(workspace.id, team.team_id) is not None
    issue = IssueRepository().get_by_number(workspace.id, team.team_id, 1)
    assert issue is not None
    assert issue.issue_id == build.issue_id_for(TINY, TINY.teams[0], 1)


@pytest.mark.parametrize("environ", [{}, {"ENVIRONMENT": "production"}, {"ENVIRONMENT": "Staging"}])
def test_production_environment_is_refused(environ: dict[str, str]) -> None:
    """Without exactly a seedable ENVIRONMENT the engine refuses before any read."""
    job = build_job(TINY, prefix="standupless-staging", owner=lambda: "owner-1")
    with pytest.raises(SeedRefused):
        run(job, environ=environ, account_id=lambda: "212598081999")


@pytest.mark.parametrize("prefix", ["standupless-production", "standupless-production-x"])
def test_production_tables_are_refused(prefix: str) -> None:
    """A job against the production tables is refused when it is built, even in staging."""
    with pytest.raises(SeedRefused, match="production tables"):
        build_job(TINY, prefix=prefix, owner=lambda: "owner-1")


def test_production_account_is_refused() -> None:
    """A staging-marked run whose credentials resolve to the production account is refused."""
    job = build_job(TINY, prefix="standupless-staging", owner=lambda: "owner-1")
    assert "147741822161" in job.production_account_ids
    assert PRODUCTION_ACCOUNT_IDS == frozenset({"147741822161"})
    with pytest.raises(SeedRefused, match="147741822161"):
        run(job, environ={"ENVIRONMENT": "staging"}, account_id=lambda: "147741822161")


def test_unresolvable_account_is_refused() -> None:
    """A run that cannot tell its account apart from production is refused."""
    job = build_job(TINY, prefix="standupless-staging", owner=lambda: "owner-1")
    with pytest.raises(SeedRefused):
        run(job, environ={"ENVIRONMENT": "staging"}, account_id=lambda: None)


def test_owner_must_be_named() -> None:
    """The owner lookup fails with a clear error when no address is set."""
    resolve = owner_from_environment("standupless-test", {})
    with pytest.raises(SeedError, match="SEED_OWNER_EMAIL"):
        resolve()


def test_e2e_lookup_constants_match_the_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    """The page-budget lookup names the workspace, team and project the profile seeds."""
    import importlib.util
    import sys
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "e2e" / "seeded_workspace.py"
    spec = importlib.util.spec_from_file_location("seeded_workspace_under_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    huge = build.seeded_team(PROFILE, 0)
    assert module.WORKSPACE_SLUG == PROFILE.workspace_slug
    assert module.HUGE_TEAM_KEY == huge.shape.key_prefix
    assert module.HUGE_PROJECT_NAME == f"{huge.shape.key_prefix} project 000"
    assert module.ISSUE_COUNT == PROFILE.issue_count


DEPLOY_ROLE_TERRAFORM = Path(__file__).resolve().parents[3] / "terraform" / "iam_github_actions.tf"


def _deploy_role_source() -> str:
    """The deploy role's Terraform, which the staging e2e job seeds through.

    Returns:
        The file's text.
    """
    if not DEPLOY_ROLE_TERRAFORM.exists():
        pytest.skip("terraform/iam_github_actions.tf is not present")
    return DEPLOY_ROLE_TERRAFORM.read_text()


def _statement(source: str, sid: str) -> str:
    """The text of one deploy role policy statement.

    Args:
        source: The deploy role's Terraform.
        sid: The statement's sid.

    Returns:
        The statement's body, from its sid to its closing brace.
    """
    match = re.search(rf'sid\s*=\s*"{sid}"(.*?)\n\s*\}}', source, re.DOTALL)
    assert match, f"deploy role statement {sid} not found"
    return match.group(1)


def _strings(text: str) -> list[str]:
    """Every double-quoted string in a Terraform fragment.

    Args:
        text: The fragment.

    Returns:
        The strings, in order.
    """
    return re.findall(r'"([^"]*)"', text)


def test_deploy_role_seed_grant_covers_every_table_the_seed_writes() -> None:
    """The staging e2e seed runs as the deploy role, so it may batch-read and write every seeded table."""
    source = _deploy_role_source()
    declared = re.search(r"e2e_seed_tables\s*=\s*\[(.*?)\]", source, re.DOTALL)
    assert declared, "e2e_seed_tables not declared"
    tables = set(_strings(declared.group(1)))
    assert tables == {row.table.suffix for row in _all_rows(TINY)} | {JOB.manifest_table}
    rows = _statement(source, "E2ESeedWriteRows")
    assert _strings(rows.split("resources")[0]) == ["dynamodb:BatchGetItem", "dynamodb:BatchWriteItem"]
    assert "local.e2e_seed_tables" in rows
    assert "/index/" not in rows


def test_deploy_role_seed_grant_reads_and_writes_only_the_manifest_item() -> None:
    """Single-item reads and writes are granted on the manifest's table alone."""
    manifest = _statement(_deploy_role_source(), "E2ESeedManifest")
    assert JOB.manifest_table == COUNTERS.suffix
    assert _strings(manifest) == ["dynamodb:GetItem", "dynamodb:PutItem", COUNTERS.suffix]


def test_deploy_role_seed_grant_queries_only_the_owner_email_index() -> None:
    """The owner lookup queries the users email index, and nothing else in users."""
    lookup = _statement(_deploy_role_source(), "E2ESeedOwnerLookup")
    actions, resources = lookup.split("resources")
    assert _strings(actions) == ["dynamodb:Query"]
    assert resources.strip() == f'= ["${{module.dynamodb.table_arns["{USERS.suffix}"]}}/index/{EMAIL_INDEX}"]'


def test_deploy_role_seed_grant_is_staging_only_and_attached() -> None:
    """The seed grant exists only in staging, where the seed's guard lets it run, and reaches the role."""
    source = _deploy_role_source()
    block = re.search(r"e2e_seed_policy_statements = \[(.*?)\n  \]", source, re.DOTALL)
    assert block, "e2e_seed_policy_statements not declared"
    assert block.group(1).rstrip().endswith('] : statement if var.environment == "staging"')
    role = re.search(r'module "github_actions_role" \{(.*?)\n\}', source, re.DOTALL)
    assert role, "github_actions_role module block not found"
    assert "local.e2e_seed_policy_statements," in role.group(1)
