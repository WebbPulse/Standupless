"""The workspace team config route, against real tables in moto.

One request answers every team the caller finds with the statuses, labels,
members and cycles its own routes would answer, so a page over several teams
sends one request rather than four a team. Asked with `share_workspace_rows`,
the workspace statuses and labels are answered once and each team only with how
it differs from them, so the body does not grow with the teams times the
workspace's statuses or labels; asked without it, every team carries its full
lists, as older clients read them. It answers only the teams the caller
may find, and the DynamoDB calls behind it stay the same however many teams the
workspace holds.
"""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import fastapi.encoders as fastapi_encoders
import pytest
import webbpulse.http as webbpulse_http
from botocore.client import BaseClient
from fastapi.testclient import TestClient

from app.common import team_writes
from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.db.dynamo.planning import Cycle, cycle_key
from tests.domains.helpers import (
    ADMIN,
    GUEST,
    MEMBER,
    OWNER,
    add_member,
    add_team_member,
    make_team,
    make_user,
    make_workspace,
    sign_in,
)

WORKSPACE = "01JB00000000000000000000WS"

PARENT = "01JB000000000000000000PRNT"

CHILD = "01JB000000000000000000CHLD"

VAULT = "01JB000000000000000000VALT"

INSIDER = "01JB000000000000000000INSD"


@pytest.fixture
def client(repositories: Any) -> Iterator[TestClient]:
    """A client for the teams application, bound to the mocked tables."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["teams"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def planning_client(repositories: Any) -> Iterator[TestClient]:
    """A client for the planning application, whose cycles route the listing must agree with."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["planning"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


def _cycle(team_id: str, cycle_id: str, start: str, end: str) -> Cycle:
    """One cycle row of a team."""
    return Cycle(
        workspace_id=WORKSPACE,
        planning_key=cycle_key(team_id, cycle_id),
        cycle_id=cycle_id,
        team_id=team_id,
        name=f"Cycle {cycle_id}",
        start_date=start,
        end_date=end,
        created_by=OWNER,
    )


@pytest.fixture
def workspace(repositories: Any, client: TestClient) -> str:
    """A Business workspace with a parent team, a sub-team, and a private team only an insider is on.

    The workspace carries its own status and label, the parent hides the label and
    the sub-team renames the status, so every inheritance path shows in the answer.
    """
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    repositories.workspaces.set_billing(WORKSPACE, plan="business")
    for user_id, role in ((ADMIN, "admin"), (MEMBER, "member"), (GUEST, "guest"), (INSIDER, "member")):
        add_member(repositories, WORKSPACE, user_id, role)
        make_user(repositories, user_id, f"{user_id.lower()}@example.com", user_id[-4:])
    make_team(repositories, WORKSPACE, PARENT, "PAR")
    make_team(repositories, WORKSPACE, CHILD, "CHI")
    make_team(repositories, WORKSPACE, VAULT, "VLT")
    team_writes.set_parent(repositories, WORKSPACE, CHILD, PARENT)
    repositories.memberships.set_team_private(WORKSPACE, VAULT, True)
    add_team_member(repositories, WORKSPACE, PARENT, MEMBER, "admin")
    add_team_member(repositories, WORKSPACE, PARENT, GUEST, "member")
    add_team_member(repositories, WORKSPACE, CHILD, MEMBER, "member")
    add_team_member(repositories, WORKSPACE, VAULT, INSIDER, "admin")
    for team_id in (PARENT, CHILD, VAULT):
        repositories.planning.create_cycle(_cycle(team_id, f"{team_id[-4:]}2", "2026-02-02", "2026-02-15"))
        repositories.planning.create_cycle(_cycle(team_id, f"{team_id[-4:]}1", "2026-01-05", "2026-01-18"))

    sign_in(client, OWNER)
    base = f"/api/workspaces/{WORKSPACE}"
    shared_status = client.post(f"{base}/statuses", json={"name": "Review", "category": "started"}).json()
    shared_label = client.post(f"{base}/labels", json={"name": "Shared", "color": "#112233"}).json()
    client.post(f"{base}/labels", json={"name": "Also shared", "color": "#445566"})
    client.post(f"{base}/teams/{PARENT}/labels", json={"name": "Parent only", "color": "#778899"})
    client.post(f"{base}/teams/{CHILD}/labels", json={"name": "child only", "color": "#aabbcc"})
    client.patch(f"{base}/teams/{PARENT}/labels/{shared_label['id']}/override", json={"hidden": True})
    client.patch(f"{base}/teams/{CHILD}/statuses/{shared_status['id']}/override", json={"name": "Code review"})
    return WORKSPACE


SHARED = {"share_workspace_rows": "true"}
"""The query that asks for the workspace statuses and labels once."""


def _body(client: TestClient, workspace_id: str = WORKSPACE) -> dict[str, Any]:
    """The route's shared answer as it was sent."""
    response = client.get(f"/api/workspaces/{workspace_id}/teams/config", params=SHARED)
    assert response.status_code == 200, response.text
    return response.json()


def _listing(client: TestClient, workspace_id: str = WORKSPACE) -> dict[str, dict[str, Any]]:
    """The route's answer keyed by team id, each team's statuses and labels rebuilt in full from the workspace's."""
    body = _body(client, workspace_id)
    return {team["team_id"]: _expanded(team, body) for team in body["teams"]}


def _full_listing(client: TestClient, workspace_id: str = WORKSPACE) -> dict[str, Any]:
    """The route's answer to a caller that does not ask for the shared shape."""
    response = client.get(f"/api/workspaces/{workspace_id}/teams/config")
    assert response.status_code == 200, response.text
    return response.json()


def _merged(shared: list[dict[str, Any]], hidden: list[str], own: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The workspace rows without the hidden ids, with the team's rows added or put in place by id."""
    rows = {row["id"]: row for row in shared if row["id"] not in set(hidden)}
    rows.update({row["id"]: row for row in own})
    return list(rows.values())


def _expanded(team: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """One team entry with its full statuses and labels, as a client rebuilds them from the body."""
    statuses = _merged(body["workspace_statuses"], team["hidden_status_ids"], team["statuses"])
    labels = _merged(body["workspace_labels"], team["hidden_label_ids"], team["labels"])
    return {
        **team,
        "statuses": sorted(statuses, key=lambda row: (row["position"], row["name"], row["id"])),
        "labels": sorted(labels, key=lambda row: (row["name"].lower(), row["id"])),
    }


def test_each_team_matches_what_its_own_routes_answer(
    client: TestClient, planning_client: TestClient, workspace: str
) -> None:
    """Every list is exactly what the per-team route answers, inheritance, order and cycles included."""
    sign_in(client, OWNER)
    sign_in(planning_client, OWNER)
    listing = _listing(client)

    assert set(listing) == {PARENT, CHILD, VAULT}
    base = f"/api/workspaces/{workspace}"
    for team_id in (PARENT, CHILD):
        entry = listing[team_id]
        assert entry["statuses"] == client.get(f"{base}/teams/{team_id}/statuses").json()["statuses"]
        assert entry["labels"] == client.get(f"{base}/teams/{team_id}/labels").json()["labels"]
        assert entry["members"] == client.get(f"{base}/teams/{team_id}/members").json()["members"]
        assert entry["cycles"] == planning_client.get(f"{base}/cycles", params={"team_id": team_id}).json()["cycles"]

    child = listing[CHILD]
    sent = {team["team_id"]: team for team in _body(client)["teams"]}
    assert "Also shared" not in [row["name"] for row in sent[CHILD]["labels"]]
    assert [row["name"] for row in sent[CHILD]["statuses"] if row["scope"] == "workspace"] == ["Code review"]
    assert [row["name"] for row in sent[PARENT]["statuses"] if row["scope"] == "workspace"] == []
    assert len(sent[PARENT]["hidden_label_ids"]) == 1
    assert "Code review" in [row["name"] for row in child["statuses"]]
    assert {row["name"] for row in child["labels"]} >= {"Parent only", "child only", "Also shared"}
    assert "Shared" not in [row["name"] for row in child["labels"]]
    assert [row["start_date"] for row in child["cycles"]] == ["2026-01-05", "2026-02-02"]


def test_a_caller_that_does_not_ask_gets_every_team_s_full_lists(
    client: TestClient, planning_client: TestClient, workspace: str
) -> None:
    """Without `share_workspace_rows` the body keeps its old shape, each list as the team's own route answers it."""
    sign_in(client, OWNER)
    sign_in(planning_client, OWNER)
    body = _full_listing(client)

    assert set(body) == {"teams"}
    listing = {team["team_id"]: team for team in body["teams"]}
    assert set(listing) == {PARENT, CHILD, VAULT}
    base = f"/api/workspaces/{workspace}"
    for team_id in (PARENT, CHILD):
        entry = listing[team_id]
        assert set(entry) == {"team_id", "statuses", "labels", "members", "cycles"}
        assert entry["statuses"] == client.get(f"{base}/teams/{team_id}/statuses").json()["statuses"]
        assert entry["labels"] == client.get(f"{base}/teams/{team_id}/labels").json()["labels"]
        assert entry["members"] == client.get(f"{base}/teams/{team_id}/members").json()["members"]
        assert entry["cycles"] == planning_client.get(f"{base}/cycles", params={"team_id": team_id}).json()["cycles"]
    rebuilt = {
        team_id: {key: value for key, value in entry.items() if not key.startswith("hidden_")}
        for team_id, entry in _listing(client).items()
    }
    assert rebuilt == listing


def test_a_hidden_workspace_label_group_hides_its_labels_in_the_team_and_its_sub_team(
    repositories: Any, client: TestClient, workspace: str
) -> None:
    """A label no override names is still answered as hidden when an override hides the group it is in."""
    sign_in(client, OWNER)
    base = f"/api/workspaces/{workspace}"
    group = client.post(f"{base}/labels", json={"name": "Area", "color": "#112233", "is_group": True}).json()
    inside = client.post(f"{base}/labels", json={"name": "Web", "color": "#112233", "parent_id": group["id"]}).json()
    assert inside["parent_id"] == group["id"]
    hidden = client.patch(f"{base}/teams/{PARENT}/labels/{group['id']}/override", json={"hidden": True})
    assert hidden.status_code == 200, hidden.text

    sent = {team["team_id"]: team for team in _body(client)["teams"]}
    for team_id in (PARENT, CHILD):
        assert {group["id"], inside["id"]} <= set(sent[team_id]["hidden_label_ids"])
        listed = client.get(f"{base}/teams/{team_id}/labels").json()["labels"]
        assert _listing(client)[team_id]["labels"] == listed
    assert sent[VAULT]["hidden_label_ids"] == []


def test_only_the_workspace_rows_a_team_changes_are_resolved_for_it(repositories: Any, workspace: str) -> None:
    """Asked for the changes, a team's lists hold the full lists' rows minus the ones it reads as the workspace does."""
    teams = [PARENT, CHILD, VAULT]
    full = repositories.team_config.list_workspace_workflows(workspace, teams)
    changed = repositories.team_config.list_workspace_workflows(workspace, teams, changed_only=True)

    assert changed.workspace == full.workspace
    for team_id in teams:
        for kind, key in (("statuses", "status_id"), ("labels", "label_id")):
            shared = {getattr(row, key): row for row in getattr(full.workspace, kind)}
            kept = getattr(changed.teams[team_id], kind)
            kept_ids = {getattr(row, key) for row in kept}
            every = getattr(full.teams[team_id], kind)
            assert kept == [row for row in every if getattr(row, key) in kept_ids]
            for row in every:
                if getattr(row, key) not in kept_ids:
                    assert row.model_copy(update={"team_id": ""}) == shared[getattr(row, key)]
    assert [row.name for row in changed.teams[VAULT].labels if row.scope == "workspace"] == []
    assert [row.name for row in changed.teams[CHILD].statuses if row.scope == "workspace"] == ["Code review"]


def test_the_two_shapes_carry_their_own_etags(client: TestClient, workspace: str) -> None:
    """A tag held for one shape never answers a 304 for the other."""
    sign_in(client, OWNER)
    path = f"/api/workspaces/{workspace}/teams/config"
    full = client.get(path)
    shared = client.get(path, params=SHARED)
    assert full.headers["etag"] != shared.headers["etag"]
    assert client.get(path, params=SHARED, headers={"If-None-Match": full.headers["etag"]}).status_code == 200


def test_a_member_outside_a_private_team_does_not_get_it(client: TestClient, workspace: str) -> None:
    """A private team is answered only to its members, and to admins without its cycles."""
    sign_in(client, MEMBER)
    assert set(_listing(client)) == {PARENT, CHILD}

    sign_in(client, INSIDER)
    vault = _listing(client)[VAULT]
    assert len(vault["cycles"]) == 2
    assert [m["user_id"] for m in vault["members"]] == [INSIDER]

    sign_in(client, ADMIN)
    vault = _listing(client)[VAULT]
    assert vault["statuses"]
    assert vault["cycles"] == []


def test_a_guest_gets_only_the_teams_they_are_on(client: TestClient, workspace: str) -> None:
    """A guest is answered the one team they hold a membership in and nothing else."""
    sign_in(client, GUEST)
    assert set(_listing(client)) == {PARENT}


def test_an_unchanged_answer_is_a_304(client: TestClient, workspace: str) -> None:
    """The answer carries an ETag, so an unchanged poll costs no body."""
    sign_in(client, OWNER)
    first = client.get(f"/api/workspaces/{workspace}/teams/config")
    again = client.get(f"/api/workspaces/{workspace}/teams/config", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304


def test_an_outsider_is_refused(client: TestClient, workspace: str) -> None:
    """Someone with no membership in the workspace gets nothing."""
    sign_in(client, "01JB000000000000000000OUTS")
    assert client.get(f"/api/workspaces/{workspace}/teams/config").status_code in (403, 404)


@contextmanager
def _counting_dynamo_calls() -> Iterator[Counter[str]]:
    """Count every DynamoDB API call made inside the block, from any thread, by operation."""
    calls: Counter[str] = Counter()
    lock = threading.Lock()
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]

    def counting(client: BaseClient, operation_name: str, api_params: Mapping[str, Any]) -> Any:
        """Record a DynamoDB call, then make it as botocore would have."""
        if client.meta.service_model.service_name == "dynamodb":
            with lock:
                calls[operation_name] += 1
        return original(client, operation_name, api_params)

    BaseClient._make_api_call = counting  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    try:
        yield calls
    finally:
        BaseClient._make_api_call = original  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]


def _seed_teams(
    repositories: Any, client: TestClient, workspace_id: str, count: int, shared: int = 0, slug: str = ""
) -> None:
    """A workspace of `count` teams, each with its own label, two members and two cycles.

    The workspace also carries `shared` statuses and `shared` labels of its own,
    which every team inherits.
    """
    make_workspace(repositories, workspace_id, slug or f"ws{count}", OWNER)
    repositories.workspaces.set_billing(workspace_id, plan="business")
    add_member(repositories, workspace_id, MEMBER, "member")
    sign_in(client, OWNER)
    for number in range(shared):
        base = f"/api/workspaces/{workspace_id}"
        assert client.post(f"{base}/statuses", json={"name": f"S{number:03d}", "category": "started"}).is_success
        assert client.post(f"{base}/labels", json={"name": f"W{number:03d}", "color": "#654321"}).is_success
    for index in range(count):
        team_id = f"{workspace_id[:-4]}T{index:03d}"
        make_team(repositories, workspace_id, team_id, f"T{index:02d}X")
        add_team_member(repositories, workspace_id, team_id, OWNER, "admin")
        add_team_member(repositories, workspace_id, team_id, MEMBER, "member")
        client.post(f"/api/workspaces/{workspace_id}/teams/{team_id}/labels", json={"name": "L", "color": "#123456"})
        for number in range(2):
            repositories.planning.create_cycle(
                Cycle(
                    workspace_id=workspace_id,
                    planning_key=cycle_key(team_id, f"C{number}"),
                    cycle_id=f"C{number}",
                    team_id=team_id,
                    name="Cycle",
                    start_date=f"2026-0{number + 1}-01",
                    end_date=f"2026-0{number + 1}-14",
                    created_by=OWNER,
                )
            )


def test_the_reads_do_not_grow_with_the_team_count(repositories: Any, client: TestClient) -> None:
    """Three teams and nine cost the same DynamoDB calls, where per-team routes would cost several a team.

    Both are read once first, so the one-time table lookups a cold client makes stay out of the count.
    """
    small, large = "01JB0000000000000000SMALLW", "01JB0000000000000000LARGEW"
    _seed_teams(repositories, client, small, 3)
    _seed_teams(repositories, client, large, 9)
    sign_in(client, OWNER)
    _listing(client, small)
    _listing(client, large)

    with _counting_dynamo_calls() as small_calls:
        assert len(_listing(client, small)) == 3
    with _counting_dynamo_calls() as large_calls:
        assert len(_listing(client, large)) == 9

    assert dict(large_calls) == dict(small_calls), (dict(small_calls), dict(large_calls))
    assert sum(large_calls.values()) <= 16, dict(large_calls)


def test_the_body_does_not_grow_with_teams_times_workspace_statuses_and_labels(
    repositories: Any, client: TestClient
) -> None:
    """Each added team costs the same bytes whether the workspace has two statuses and labels or twelve.

    The workspace statuses and labels are sent once, so a team that overrides
    none of them adds only its own label, members and cycles. When every team
    carried its own copy, each one cost a row per workspace status and label.
    """
    sizes: dict[tuple[int, int], int] = {}
    for teams in (2, 4):
        for shared in (2, 12):
            workspace_id = f"01JB0000000000000000GRW{teams}{shared:02d}"
            _seed_teams(repositories, client, workspace_id, teams, shared, slug=f"grow{teams}x{shared}")
            sign_in(client, OWNER)
            body = client.get(f"/api/workspaces/{workspace_id}/teams/config", params=SHARED)
            assert body.status_code == 200, body.text
            assert len(body.json()["teams"]) == teams
            assert len(body.json()["workspace_labels"]) == shared
            sizes[(teams, shared)] = len(body.content)

    per_team_few = (sizes[(4, 2)] - sizes[(2, 2)]) / 2
    per_team_many = (sizes[(4, 12)] - sizes[(2, 12)]) / 2
    assert per_team_many == per_team_few, sizes
    assert sizes[(2, 12)] > sizes[(2, 2)], sizes


def test_the_body_is_encoded_without_walking_fastapis_encoder(
    repositories: Any, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The listing never runs `jsonable_encoder`, whose walk over a large workspace's labels cost seconds.

    The walk ran once for the ETag and once for the body, in Python, over every
    value; at 150 teams it held the route past four seconds after its reads were done.
    """
    workspace_id = "01JB0000000000000000ENCODW"
    _seed_teams(repositories, client, workspace_id, 3)
    sign_in(client, OWNER)
    expected = _listing(client, workspace_id)

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        """Fail the test if the encoder walk runs."""
        raise AssertionError("jsonable_encoder walked the team config body")

    monkeypatch.setattr(webbpulse_http, "jsonable_encoder", refuse)
    monkeypatch.setattr(fastapi_encoders, "jsonable_encoder", refuse)
    assert _listing(client, workspace_id) == expected
