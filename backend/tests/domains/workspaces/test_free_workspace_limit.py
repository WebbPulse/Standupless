"""One Free workspace per person, judged only when a workspace is created, against real tables in moto."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.core.config import settings
from app.common.db.dynamo.workspaces import Workspace
from app.domains.workspaces import workspace_creation
from tests.domains.helpers import MEMBER, OWNER, add_member, make_user, make_workspace, sign_in

FIRST = "01JB00000000000000000000WS"
SECOND = "01JB0000000000000000000WS2"


@pytest.fixture
def client(repositories: Any) -> Iterator[TestClient]:
    """A client for the workspaces application, signed in as a verified person with no workspace."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["workspaces"])
    bind_repositories(app, repositories)
    make_user(repositories, OWNER, "owner@example.com")
    repositories.users.update(OWNER, email_verified=True)
    with TestClient(app) as test_client:
        sign_in(test_client, OWNER)
        yield test_client


@pytest.fixture
def pro_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Billing on with Pro as the plan on sale."""
    monkeypatch.setattr(settings, "BILLING_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", True)


def create(client: TestClient, slug: str) -> Any:
    """Ask for a new workspace."""
    return client.post("/api/workspaces", json={"name": slug.title(), "slug": slug})


def owned_ids(repositories: Any, user_id: str = OWNER) -> set[str]:
    """Every workspace this person owns."""
    rows = repositories.memberships.list_workspaces_for_user(user_id)
    return {row.workspace_id for row in rows if row.role == "owner"}


def test_a_second_free_workspace_is_refused_with_what_to_do(
    client: TestClient, repositories: Any, pro_on: None
) -> None:
    """The first lands with its owner, and the second names the one held and the way out."""
    first = create(client, "acme")
    second = create(client, "beta")

    assert first.status_code == 201
    assert second.status_code == 403
    body = second.json()
    assert body["error_code"] == "PLAN_LIMIT_REACHED"
    assert body["details"] == {"resource": "free_workspaces", "limit": 1, "plan": "free"}
    assert "Acme" in body["message"]
    assert "Upgrade it to Pro" in body["message"]
    assert "once the deletion is complete" in body["message"]
    assert owned_ids(repositories) == {first.json()["id"]}
    assert repositories.workspaces.get_by_slug("beta") is None


def test_a_free_workspace_from_before_the_limit_counts(client: TestClient, repositories: Any, pro_on: None) -> None:
    """An owner with no claim on their row is still found through their memberships."""
    make_workspace(repositories, FIRST, "older", OWNER)

    assert create(client, "acme").status_code == 403


def test_nothing_changes_while_pro_is_off_sale(client: TestClient, repositories: Any) -> None:
    """With the switch off a person creates as many as before and no claim is written."""
    assert create(client, "acme").status_code == 201
    assert create(client, "beta").status_code == 201
    assert len(owned_ids(repositories)) == 2
    assert repositories.users.claimed_free_workspace(OWNER) is None


@pytest.mark.parametrize(
    "fields",
    [
        {"plan": "pro"},
        {"comp_plan": "business"},
        {"purging_at": datetime(2027, 1, 1, tzinfo=timezone.utc)},
    ],
    ids=["paid", "comped", "being purged"],
)
def test_a_paid_comped_or_purging_workspace_leaves_the_free_one_open(
    client: TestClient, repositories: Any, pro_on: None, fields: dict[str, Any]
) -> None:
    """Only a Free workspace that can still be used or brought back uses up the allowance."""
    repositories.workspaces.create(Workspace(id=FIRST, name="Older", slug="older", **fields))
    add_member(repositories, FIRST, OWNER, "owner")

    assert create(client, "acme").status_code == 201
    assert create(client, "beta").status_code == 403


def schedule_deletion(client: TestClient, workspace_id: str, name: str) -> Any:
    """Schedule a workspace for deletion, as its owner."""
    return client.post(f"/api/workspaces/{workspace_id}/deletion", json={"confirm_name": name})


def test_a_workspace_scheduled_for_deletion_still_counts_and_can_come_back(
    client: TestClient, repositories: Any, pro_on: None
) -> None:
    """Scheduling a deletion opens no second Free workspace, and cancelling it always works."""
    first = create(client, "acme").json()["id"]
    assert schedule_deletion(client, first, "Acme").status_code < 300
    purge_after = repositories.workspaces.get(first).purge_after

    refused = create(client, "beta")

    assert refused.status_code == 403
    assert refused.json()["details"] == {"resource": "free_workspaces", "limit": 1, "plan": "free"}
    assert "Acme" in refused.json()["message"]
    assert f"{purge_after:%d %B %Y}" in refused.json()["message"]
    assert client.delete(f"/api/workspaces/{first}/deletion").status_code == 200
    assert owned_ids(repositories) == {first}


def test_every_scheduled_deletion_can_be_cancelled_past_the_limit(
    client: TestClient, repositories: Any, pro_on: None
) -> None:
    """Someone who owned several Free workspaces before the limit gets each of them back."""
    for workspace_id, slug in ((FIRST, "older"), (SECOND, "second")):
        make_workspace(repositories, workspace_id, slug, OWNER)
        repositories.workspaces.schedule_deletion(workspace_id, OWNER)

    for workspace_id in (FIRST, SECOND):
        assert client.delete(f"/api/workspaces/{workspace_id}/deletion").status_code == 200
        assert repositories.workspaces.get(workspace_id).purge_after is None


def test_the_refusal_names_a_live_workspace_before_one_being_deleted(
    client: TestClient, repositories: Any, pro_on: None
) -> None:
    """Waiting for a purge would not help someone who also owns a live Free workspace."""
    claimed = create(client, "acme").json()["id"]
    repositories.workspaces.schedule_deletion(claimed, OWNER)
    make_workspace(repositories, FIRST, "older", OWNER)

    message = create(client, "beta").json()["message"]

    assert repositories.workspaces.get(FIRST).name in message
    assert "scheduled for deletion" not in message


def test_a_claim_on_a_workspace_that_is_gone_or_handed_over_is_replaced(
    client: TestClient, repositories: Any, pro_on: None
) -> None:
    """A claim left by a workspace the person no longer owns does not hold them back."""
    first = create(client, "acme").json()["id"]
    add_member(repositories, first, OWNER, "member")
    add_member(repositories, first, MEMBER, "owner")

    second = create(client, "beta")

    assert second.status_code == 201
    assert repositories.users.claimed_free_workspace(OWNER) == second.json()["id"]


def test_belonging_to_other_peoples_free_workspaces_does_not_count(
    client: TestClient, repositories: Any, pro_on: None
) -> None:
    """An admin of someone else's Free workspace still gets their own."""
    make_workspace(repositories, FIRST, "theirs", MEMBER)
    add_member(repositories, FIRST, OWNER, "admin")

    assert create(client, "acme").status_code == 201


def test_two_creations_racing_for_one_person_land_one_workspace(
    client: TestClient, repositories: Any, pro_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second creation landing between the check and the write makes the first one lose and be refused."""
    held = workspace_creation.held_free_workspace
    raced: list[int] = []

    def check_then_lose(*args: Any) -> Workspace | None:
        """Judge the limit, then let a rival creation finish before the caller writes."""
        answer = held(*args)
        if not raced:
            raced.append(1)
            raced.append(create(client, "rival").status_code)
        return answer

    monkeypatch.setattr(workspace_creation, "held_free_workspace", check_then_lose)

    response = create(client, "acme")

    assert raced == [1, 201]
    assert response.status_code == 403
    assert response.json()["details"]["resource"] == "free_workspaces"
    assert len(owned_ids(repositories)) == 1
    assert repositories.workspaces.get_by_slug("acme") is None


def test_a_race_is_caught_while_the_memberships_index_lags(
    client: TestClient, repositories: Any, pro_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The claim alone refuses a second creation when the index does not list the first yet."""
    assert create(client, "acme").status_code == 201
    monkeypatch.setattr(type(repositories.memberships), "list_workspaces_for_user", lambda *_args, **_kwargs: [])

    assert create(client, "beta").status_code == 403


def test_a_taken_slug_still_answers_a_conflict(client: TestClient, repositories: Any, pro_on: None) -> None:
    """The limit does not hide the slug conflict, and a conflict writes no claim."""
    make_workspace(repositories, FIRST, "acme", MEMBER)

    assert create(client, "acme").status_code == 409
    assert repositories.users.claimed_free_workspace(OWNER) is None


def test_an_e2e_person_is_exempt(
    client: TestClient, repositories: Any, pro_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The staging suite creates many workspaces for one person, and nobody is exempt where the exemption is off."""
    monkeypatch.setattr(settings, "PLAN_LIMIT_E2E_EXEMPTION", True)
    repositories.users.update(OWNER, e2e_user=True)
    assert create(client, "acme").status_code == 201
    assert create(client, "beta").status_code == 201

    monkeypatch.setattr(settings, "PLAN_LIMIT_E2E_EXEMPTION", False)

    assert create(client, "gamma").status_code == 403


def test_existing_free_workspaces_stay_usable_past_the_limit(
    client: TestClient, repositories: Any, pro_on: None
) -> None:
    """Someone who already owns two Free workspaces and belongs to a third reads and changes all of them."""
    make_workspace(repositories, FIRST, "recipes", OWNER)
    make_workspace(repositories, SECOND, "second", OWNER)
    theirs = "01JB0000000000000000000WS3"
    make_workspace(repositories, theirs, "theirs", MEMBER)
    add_member(repositories, theirs, OWNER, "admin")

    for workspace_id in (FIRST, SECOND, theirs):
        assert client.get(f"/api/workspaces/{workspace_id}").status_code == 200
        renamed = client.patch(f"/api/workspaces/{workspace_id}", json={"name": "Renamed"})
        assert renamed.status_code == 200
        assert renamed.json()["plan"] == "free"
    assert len(client.get("/api/workspaces").json()["workspaces"]) == 3
