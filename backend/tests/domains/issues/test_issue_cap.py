"""The free plan's issue cap while Pro is on sale: who is refused, who is not, and what the count costs.

The cap is lowered to three so a test can fill it. These hold that no manual path
adds an issue past it, that racing creates at the last slot land exactly one, that a
workspace already over it keeps working on what it has, and that nothing at all is
counted while the switch is off or the plan has no cap.
"""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any, Iterator

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from webbpulse.dynamodb import ConditionFailed

from app.common import issue_usage, plan_limits, plan_usage
from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.core.config import settings
from app.common.db.dynamo import counters
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.counters import CounterRepository, PlanUsage
from app.common.db.dynamo.issues import Issue, IssueRepository, new_issue_id
from app.common.plan_limits import IssueResource
from scripts import grant_comp_plan
from tests.domains.helpers import OWNER, sign_in
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue

LIMIT = 3

FULL = f"This workspace has reached its limit of {LIMIT} issues. Archive or delete issues to make room."


@pytest.fixture
def capped(monkeypatch: pytest.MonkeyPatch, workspace: str) -> str:
    """A free workspace while Pro is on sale, holding three issues at most."""
    monkeypatch.setattr(settings, "BILLING_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", True)
    monkeypatch.setattr(plan_limits, "PRO_ERA_FREE_ISSUES", LIMIT)
    return workspace


@pytest.fixture
def signed_in(client: TestClient) -> TestClient:
    """The issues client signed in as the workspace's owner."""
    sign_in(client, OWNER)
    return client


@pytest.fixture
def discussion(repositories: Any) -> Iterator[TestClient]:
    """A client for the discussion application, signed in as the owner."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["discussion"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        sign_in(test_client, OWNER)
        yield test_client


def stored(repositories: Any, workspace: str, number: int, **fields: Any) -> Issue:
    """Put one issue row straight in the table, as every issue from before the cap was."""
    issue = Issue(
        workspace_id=workspace,
        issue_id=new_issue_id(),
        team_id=TEAM,
        key=f"ABC-{number}",
        number=number,
        title=f"Issue {number}",
        status_id=repositories.team_config.list_statuses(workspace, TEAM)[0].status_id,
        created_by=OWNER,
        **fields,
    )
    return repositories.issues.create(issue)


def fill(repositories: Any, workspace: str, count: int) -> list[Issue]:
    """Issues written before anything counted them, numbered past any a route allocates."""
    return [stored(repositories, workspace, 900 + number) for number in range(count)]


def row(repositories: Any, workspace: str) -> PlanUsage | None:
    """The workspace's stored issue count, or `None` when nothing has counted it."""
    return repositories.counters.plan_usage(workspace, IssueResource.ISSUES.value)


def used(repositories: Any, workspace: str) -> int:
    """The stored issue count, failing when there is none."""
    current = row(repositories, workspace)
    assert current is not None
    return current.used


def old_row(
    repositories: Any,
    workspace: str,
    monkeypatch: pytest.MonkeyPatch,
    count: int,
    age: int = 2 * plan_usage.RECOUNT_SECONDS,
) -> None:
    """Leave a count behind from `age` seconds ago, two days unless told, as an earlier capped spell would."""
    with monkeypatch.context() as patched:
        patched.setattr(counters.time, "time", lambda: time.time_ns() / 1e9 - age)
        assert repositories.counters.seed_plan_usage(workspace, IssueResource.ISSUES.value, count, 0)


def post(client: TestClient, workspace: str, path: str = "", **payload: Any) -> Any:
    """Post to the workspace's issues, or to one issue's action."""
    body = payload if path else {"team_id": TEAM, "title": "One more", **payload}
    return client.post(f"/api/workspaces/{workspace}/issues{path}", json=body)


def assert_refused(response: Any, message: str = FULL) -> None:
    """The response is the plan's refusal for issues, in the shape every client reads."""
    assert response.status_code == 403, response.text
    detail = response.json()
    detail = detail.get("detail", detail)
    assert detail["error_code"] == "PLAN_LIMIT_REACHED"
    assert detail["message"] == message
    assert detail["details"] == {"resource": "issues", "limit": LIMIT, "plan": "free"}


def test_the_issue_past_the_limit_is_refused(signed_in: TestClient, repositories: Any, capped: str) -> None:
    """Creates land up to the limit and the next answers the plan refusal without writing anything."""
    for _ in range(LIMIT):
        create_issue(signed_in, capped)

    assert_refused(post(signed_in, capped))

    assert repositories.issues.count_live(capped) == LIMIT
    assert used(repositories, capped) == LIMIT


def test_the_launch_limit_is_five_hundred(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real number, which the other tests lower."""
    monkeypatch.setattr(settings, "BILLING_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", True)
    assert plan_limits.issue_limit_of("free") == 500


def test_a_small_workspace_never_counted_creates_from_its_first_request(
    signed_in: TestClient, repositories: Any, capped: str
) -> None:
    """A workspace from before the switch has no count, and its first create seeds a true one."""
    fill(repositories, capped, 1)
    assert row(repositories, capped) is None

    create_issue(signed_in, capped)

    assert used(repositories, capped) == 2


def test_an_empty_workspace_creates_its_first_issue(signed_in: TestClient, repositories: Any, capped: str) -> None:
    """Zero issues seeds zero, not a refusal."""
    create_issue(signed_in, capped)
    assert used(repositories, capped) == 1


def test_a_count_that_drifted_high_heals_instead_of_refusing(
    signed_in: TestClient, repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recount before a refusal finds the room a wrong row hid."""
    old_row(repositories, capped, monkeypatch, LIMIT + 5, age=60)

    create_issue(signed_in, capped)

    assert used(repositories, capped) == 1


def test_a_count_left_idle_is_recounted_before_it_lets_one_in(
    signed_in: TestClient, repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A low row from an earlier capped spell cannot let the workspace past its limit."""
    fill(repositories, capped, LIMIT)
    old_row(repositories, capped, monkeypatch, 0)

    assert_refused(post(signed_in, capped))


@pytest.mark.parametrize("give_up", ["archive", "delete"])
def test_giving_up_an_issue_does_not_make_an_old_low_count_look_fresh(
    signed_in: TestClient, repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch, give_up: str
) -> None:
    """Freeing a slot moves an old row without recounting it, so the next create still recounts first."""
    issues = fill(repositories, capped, LIMIT + 2)
    old_row(repositories, capped, monkeypatch, 1)

    if give_up == "archive":
        assert post(signed_in, capped, f"/{issues[0].issue_id}/archive").status_code == 200
    else:
        issue_usage.soft_delete(repositories, issues[0], OWNER, utc_now())
    moved = row(repositories, capped)
    assert moved is not None and moved.used == 0

    assert_refused(post(signed_in, capped))
    assert used(repositories, capped) == LIMIT + 1


def test_refusals_in_a_row_count_the_issues_once(
    signed_in: TestClient, repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full workspace that keeps being asked reads its issues once, not once per refusal."""
    fill(repositories, capped, LIMIT)
    counted: list[str] = []
    original = IssueRepository.count_live

    def counting(self: IssueRepository, workspace_id: str) -> int:
        """Count as before, noting each time."""
        counted.append(workspace_id)
        return original(self, workspace_id)

    monkeypatch.setattr(IssueRepository, "count_live", counting)
    for _ in range(3):
        assert_refused(post(signed_in, capped))

    assert counted == [capped]


def test_a_recount_overtaken_every_time_lets_nothing_in(
    repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An old row that other writes keep moving answers a retryable conflict, never a create on its word."""
    fill(repositories, capped, LIMIT)
    old_row(repositories, capped, monkeypatch, 0)
    monkeypatch.setattr(CounterRepository, "reconcile_plan_usage", lambda *args, **kwargs: False)

    with pytest.raises(HTTPException) as caught:
        issue_usage.require_room(repositories, capped)

    assert plan_usage.is_busy(caught.value)


def test_two_creates_racing_for_the_last_slot_land_exactly_one(
    signed_in: TestClient, repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A create that read the count before a rival took the last slot is refused, not let through."""
    for _ in range(LIMIT - 1):
        create_issue(signed_in, capped)
    rival = stored(repositories, capped, 990)
    repositories.issues.delete(capped, rival.issue_id)
    mine = rival.model_copy(update={"issue_id": new_issue_id(), "number": 991, "key": "ABC-991"})
    original = CounterRepository.plan_usage
    raced: list[bool] = []

    def stale_then_race(self: CounterRepository, workspace_id: str, resource: str) -> PlanUsage | None:
        """Read the row, let a rival create land, then answer the stale read."""
        snapshot = original(self, workspace_id, resource)
        if not raced:
            raced.append(True)
            issue_usage.create(repositories, rival)
        return snapshot

    monkeypatch.setattr(CounterRepository, "plan_usage", stale_then_race)

    with pytest.raises(HTTPException) as caught:
        issue_usage.create(repositories, mine)

    assert raced == [True]
    assert caught.value.status_code == 403
    assert repositories.issues.get(capped, rival.issue_id) is not None
    assert repositories.issues.get(capped, mine.issue_id) is None
    assert repositories.issues.count_live(capped) == used(repositories, capped) == LIMIT


def test_an_id_already_stored_is_a_conflict_even_at_the_limit(repositories: Any, capped: str) -> None:
    """A retried write finds its own issue rather than a refusal, and the count does not move."""
    issue = stored(repositories, capped, 900)
    with pytest.raises(ConditionFailed):
        issue_usage.create(repositories, issue)
    assert used(repositories, capped) == 1

    fill(repositories, capped, LIMIT)
    with pytest.raises(ConditionFailed):
        issue_usage.create(repositories, issue)


@pytest.mark.parametrize("action", ["archive", "delete"])
def test_giving_up_an_issue_makes_room_for_one(
    signed_in: TestClient, repositories: Any, capped: str, action: str
) -> None:
    """An archived or trashed issue frees its slot at once, and bringing it back needs one."""
    rows = [create_issue(signed_in, capped) for _ in range(LIMIT)]
    target = f"/{rows[0]['id']}"
    if action == "archive":
        assert post(signed_in, capped, f"{target}/archive").status_code == 200
    else:
        assert signed_in.delete(f"/api/workspaces/{capped}/issues{target}").status_code == 204
    assert used(repositories, capped) == LIMIT - 1

    create_issue(signed_in, capped)

    back = "unarchive" if action == "archive" else "restore"
    assert_refused(post(signed_in, capped, f"{target}/{back}"))
    assert repositories.issues.count_live(capped) == used(repositories, capped) == LIMIT

    assert post(signed_in, capped, f"/{rows[1]['id']}/archive").status_code == 200
    assert post(signed_in, capped, f"{target}/{back}").status_code == 200
    assert repositories.issues.count_live(capped) == used(repositories, capped) == LIMIT


def test_an_issue_archived_then_trashed_frees_one_slot_only(
    signed_in: TestClient, repositories: Any, capped: str
) -> None:
    """Each slot is freed once however the issue leaves, and coming back archived takes none."""
    rows = [create_issue(signed_in, capped) for _ in range(LIMIT)]
    target = f"/{rows[0]['id']}"
    assert post(signed_in, capped, f"{target}/archive").status_code == 200
    assert post(signed_in, capped, f"{target}/archive").status_code == 200
    assert signed_in.delete(f"/api/workspaces/{capped}/issues{target}").status_code == 204
    assert used(repositories, capped) == LIMIT - 1

    create_issue(signed_in, capped)

    assert post(signed_in, capped, f"{target}/restore").status_code == 200
    assert used(repositories, capped) == LIMIT


def test_removing_a_row_for_good_frees_its_slot_once(repositories: Any, capped: str) -> None:
    """A purge of a live row frees it, a second purge and a purge from the trash free nothing."""
    first, second = fill(repositories, capped, 2)
    plan_usage.usage(repositories, capped, IssueResource.ISSUES)

    assert issue_usage.delete(repositories, capped, first.issue_id) is True
    assert issue_usage.delete(repositories, capped, first.issue_id) is False
    assert used(repositories, capped) == 1

    issue_usage.soft_delete(repositories, second, OWNER, utc_now())
    assert issue_usage.delete(repositories, capped, second.issue_id) is True
    assert used(repositories, capped) == 0


def test_a_contended_count_never_blocks_an_archive(
    repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the count cannot be moved the issue is still archived, and the next create counts again."""
    issue = fill(repositories, capped, LIMIT)[0]
    plan_usage.usage(repositories, capped, IssueResource.ISSUES)

    def always_busy(*args: Any, **kwargs: Any) -> None:
        """Lose every retry."""
        raise plan_usage.busy()

    with monkeypatch.context() as patched:
        patched.setattr(issue_usage, "commit", always_busy)
        archived = issue_usage.archive(repositories, issue, utc_now(), actor_id=OWNER)
    assert archived is not None and archived.archived_at is not None
    assert row(repositories, capped) is None

    issue_usage.create(repositories, issue.model_copy(update={"issue_id": new_issue_id(), "key": "ABC-77"}))
    assert used(repositories, capped) == LIMIT


def test_a_workspace_over_the_limit_keeps_working_on_what_it_has(
    signed_in: TestClient, discussion: TestClient, repositories: Any, capped: str
) -> None:
    """Reading, editing, commenting, moving, archiving and deleting all work, and only adding is refused."""
    rows = fill(repositories, capped, LIMIT + 3)
    base = f"/api/workspaces/{capped}/issues"
    first, second, third, fourth, *_ = [row.issue_id for row in rows]

    assert_refused(post(signed_in, capped))
    assert signed_in.get(f"{base}/{first}").status_code == 200
    assert len(signed_in.get(base, params={"team_id": TEAM}).json()["issues"]) == LIMIT + 3
    assert signed_in.patch(f"{base}/{first}", json={"title": "Renamed"}).status_code == 200
    assert discussion.post(f"{base}/{first}/comments", json={"body": "Still here"}).status_code == 201
    assert post(signed_in, capped, f"/{second}/move", team_id=OTHER_TEAM).status_code == 200
    assert post(signed_in, capped, f"/{third}/archive").status_code == 200
    assert signed_in.delete(f"{base}/{fourth}").status_code == 204

    assert_refused(post(signed_in, capped))
    assert_refused(post(signed_in, capped, f"/{third}/unarchive"))
    assert_refused(post(signed_in, capped, f"/{fourth}/restore"))
    assert_refused(post(signed_in, capped, f"/{first}/duplicate"))
    assert repositories.issues.count_live(capped) == used(repositories, capped) == LIMIT + 1


def test_a_copy_with_sub_issues_is_all_or_nothing(signed_in: TestClient, repositories: Any, capped: str) -> None:
    """Two slots are not enough for a parent and its two sub-issues, so none of the copy is written."""
    parent = create_issue(signed_in, capped)
    create_issue(signed_in, capped, parent_id=parent["id"])

    response = post(signed_in, capped, f"/{parent['id']}/duplicate", include_sub_issues=True)

    assert_refused(
        response,
        "This needs room for 2 issues and this workspace has room for 1. "
        f"Its limit is {LIMIT} issues. Archive or delete issues to make room.",
    )
    assert repositories.issues.count_live(capped) == 2


def test_a_re_import_of_a_stale_issue_changes_neither_it_nor_the_count(repositories: Any, capped: str) -> None:
    """An issue edited after the import read it keeps the edit, whichever way the import would move its slot."""
    live, other = fill(repositories, capped, 2)
    plan_usage.usage(repositories, capped, IssueResource.ISSUES)
    shelved = issue_usage.archive(repositories, other, utc_now(), actor_id=OWNER)
    assert shelved is not None
    for issue, archived_at in ((live, utc_now()), (shelved, None)):
        read = repositories.issues.get(capped, issue.issue_id)
        repositories.issues.replace(read.model_copy(update={"title": "Edited"}))
        with pytest.raises(ConditionFailed):
            issue_usage.reimport(repositories, read, read.model_copy(update={"archived_at": archived_at}))
        kept = repositories.issues.get(capped, issue.issue_id)
        assert (kept.title, kept.archived_at) == ("Edited", read.archived_at)

    assert used(repositories, capped) == repositories.issues.count_live(capped) == 1


def test_a_re_import_archives_even_while_the_count_is_contended(
    repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the count cannot be moved the import still archives the issue, and the count is taken afresh."""
    issue = fill(repositories, capped, LIMIT)[0]
    plan_usage.usage(repositories, capped, IssueResource.ISSUES)

    def always_busy(*args: Any, **kwargs: Any) -> None:
        """Lose every retry."""
        raise plan_usage.busy()

    monkeypatch.setattr(issue_usage, "commit", always_busy)
    archived = issue_usage.reimport(repositories, issue, issue.model_copy(update={"archived_at": utc_now()}))

    assert archived.archived_at is not None
    assert row(repositories, capped) is None


def test_a_re_import_counts_nothing_while_the_switch_is_off(
    repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With Pro off sale an import archives and brings back an issue without touching a count."""
    monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", False)
    _forbid_counting(monkeypatch)
    issue = fill(repositories, capped, LIMIT + 1)[0]

    archived = issue_usage.reimport(repositories, issue, issue.model_copy(update={"archived_at": utc_now()}))
    back = issue_usage.reimport(repositories, archived, archived.model_copy(update={"archived_at": None}))

    assert archived.archived_at is not None
    assert back.archived_at is None


def _never(*args: Any, **kwargs: Any) -> Any:
    """Fail the test when something touches the count."""
    raise AssertionError("an uncapped workspace must not touch the issue count")


def _forbid_counting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every read and write of a usage row, and every recount, fail the test."""
    for name in ("plan_usage", "seed_plan_usage", "reconcile_plan_usage", "plan_usage_action"):
        monkeypatch.setattr(CounterRepository, name, _never)
    monkeypatch.setattr(IssueRepository, "count_live", _never)


def _full_lifecycle(client: TestClient, workspace: str) -> None:
    """Create past the limit, then archive, unarchive, trash and restore one."""
    rows = [create_issue(client, workspace) for _ in range(LIMIT + 1)]
    target = f"/{rows[0]['id']}"
    assert post(client, workspace, f"{target}/archive").status_code == 200
    assert post(client, workspace, f"{target}/unarchive").status_code == 200
    assert client.delete(f"/api/workspaces/{workspace}/issues{target}").status_code == 204
    assert post(client, workspace, f"{target}/restore").status_code == 200


def test_nothing_is_counted_or_read_while_the_switch_is_off(
    signed_in: TestClient, repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With Pro off sale a free workspace has no cap, no count, and not one extra workspace read."""
    monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", False)
    _forbid_counting(monkeypatch)
    monkeypatch.setattr(issue_usage, "issue_limit_of", _never)

    _full_lifecycle(signed_in, capped)

    assert repositories.issues.get(capped, new_issue_id()) is None


@pytest.mark.parametrize("plan", ["pro", "standard", "business"])
def test_a_paid_plan_has_no_cap_and_keeps_no_count(
    signed_in: TestClient, repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch, plan: str
) -> None:
    """Nobody paying is refused or counted."""
    repositories.workspaces.set_billing(capped, plan=plan)
    _forbid_counting(monkeypatch)
    _full_lifecycle(signed_in, capped)


def test_a_business_comp_has_no_cap_until_it_ends(
    signed_in: TestClient, repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A granted Business plan is uncapped like a bought one, and the cap returns with a true count after it."""
    outcome = grant_comp_plan.grant(repositories, "acme", plan="business", reason="Design partner", dry_run=False)
    assert outcome == grant_comp_plan.GRANTED
    with monkeypatch.context() as patched:
        _forbid_counting(patched)
        _full_lifecycle(signed_in, capped)

    repositories.workspaces.set_comp_grant(
        capped, plan="business", reason="Design partner", expires_at=utc_now() - timedelta(days=1)
    )

    assert_refused(post(signed_in, capped))
    assert used(repositories, capped) == LIMIT + 1


def test_moving_to_an_uncapped_plan_forgets_the_count(signed_in: TestClient, repositories: Any, capped: str) -> None:
    """The count is dropped on the way up, so issues added meanwhile are counted after a downgrade."""
    create_issue(signed_in, capped)
    assert used(repositories, capped) == 1

    grant_comp_plan.grant(repositories, "acme", plan="business", reason="Design partner", dry_run=False)
    assert row(repositories, capped) is None
    fill(repositories, capped, LIMIT - 1)

    grant_comp_plan.revoke(repositories, "acme", dry_run=False)
    assert_refused(post(signed_in, capped))


def test_a_change_that_leaves_the_cap_in_place_keeps_the_count(repositories: Any, capped: str) -> None:
    """A billing event on a workspace still on the free plan does not throw its count away."""
    plan_usage.usage(repositories, capped, IssueResource.ISSUES)
    workspace = repositories.workspaces.get(capped)
    issue_usage.clear_on_plan_change(repositories, workspace, workspace)
    issue_usage.clear_on_plan_change(repositories, workspace, None)
    assert used(repositories, capped) == 0


def test_coming_back_to_the_cap_forgets_a_count_that_outlived_the_first_clear(
    signed_in: TestClient, repositories: Any, capped: str
) -> None:
    """A row a create under way wrote just after the upgrade is dropped on the way back down."""
    grant_comp_plan.grant(repositories, "acme", plan="business", reason="Design partner", dry_run=False)
    repositories.counters.seed_plan_usage(capped, IssueResource.ISSUES.value, 0, 0)
    fill(repositories, capped, LIMIT)

    grant_comp_plan.revoke(repositories, "acme", dry_run=False)

    assert row(repositories, capped) is None
    assert_refused(post(signed_in, capped))


def test_a_comp_granted_where_the_switch_is_off_still_forgets_the_count(
    signed_in: TestClient, repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The comp script may run without the switch the app has, and must not leave a low count behind."""
    create_issue(signed_in, capped)
    with monkeypatch.context() as patched:
        patched.setattr(settings, "BILLING_PRO_ENABLED", False)
        grant_comp_plan.grant(repositories, "acme", plan="business", reason="Design partner", dry_run=False)
    assert row(repositories, capped) is None


def test_a_count_from_before_a_comp_ran_out_is_recounted(
    signed_in: TestClient, repositories: Any, capped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A grant that ends by its date writes nothing, so a count taken during it is not trusted after it."""
    fill(repositories, capped, LIMIT)
    old_row(repositories, capped, monkeypatch, 0, age=3600)
    repositories.workspaces.set_comp_grant(
        capped, plan="business", reason="Trial", expires_at=utc_now() - timedelta(minutes=5)
    )

    assert_refused(post(signed_in, capped))
