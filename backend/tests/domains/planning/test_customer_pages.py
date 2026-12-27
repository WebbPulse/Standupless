"""Paged reads of the customer list and the workspace's customer requests.

The properties worth holding are that a page answers at most `limit` rows and a
cursor that walks every row once, that a page's request counts match the full
list's, that a call without `limit` is a page too, that a search finds a
customer beyond the first page, that a page never drains the workspace's customers, requests or
projects, and that its reads stay the same as the workspace grows.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from webbpulse.dynamodb import Repository

from app.common.db.dynamo.customers import Customer, CustomerRepository, CustomerRequest
from app.common.db.dynamo.planning import PlanningRepository
from tests.domains.helpers import MEMBER, OWNER, sign_in
from tests.domains.planning.conftest import TEAM, seed_issue, seed_project

READ_METHODS: tuple[str, ...] = (
    "get",
    "get_many",
    "get_many_by_keys",
    "batch_get",
    "query",
    "iter_query",
    "query_many",
)
"""The package repository calls that read the table."""


def _base(workspace: str) -> str:
    """The workspace's API root."""
    return f"/api/workspaces/{workspace}"


def _seed(repositories: Any, workspace: str, count: int, issue_id: str, project_id: str) -> list[str]:
    """Store `count` customers, each asking for the issue and the project, answering their ids in key order."""
    ids: list[str] = []
    for index in range(count):
        customer = Customer(workspace_id=workspace, name=f"Customer {index:03d}", created_by=OWNER)
        repositories.customers.create(customer)
        for kind, target in (("issue", issue_id), ("project", project_id)):
            repositories.customers.add_request(
                CustomerRequest(
                    workspace_id=workspace,
                    customer_id=customer.customer_id,
                    target_kind=kind,
                    target_id=target,
                    team_ids=[TEAM],
                    author_id=OWNER,
                    important=kind == "issue",
                )
            )
        ids.append(customer.customer_id)
    return sorted(ids)


def _targets(client: TestClient, issues_client: TestClient, workspace: str) -> tuple[str, str]:
    """One issue and one project a member can see, answering their ids."""
    sign_in(client, MEMBER)
    sign_in(issues_client, MEMBER)
    return seed_issue(issues_client, workspace, title="Ask")["id"], seed_project(client, workspace)["project_id"]


def _walk(client: TestClient, path: str, key: str, limit: int) -> Iterator[list[dict[str, Any]]]:
    """Every page of a paged list, following its cursor to the end."""
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": limit}
        if cursor is not None:
            params["cursor"] = cursor
        response = client.get(path, params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        rows: list[dict[str, Any]] = body[key]
        assert len(rows) <= limit
        yield rows
        cursor = body["next_cursor"]
        if cursor is None:
            return


def _count_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every package repository read from now on, refusing the workspace-wide drains."""
    calls: list[str] = []
    for name in READ_METHODS:
        original = getattr(Repository, name)

        def counted(self: Repository, *args: Any, _original: Any = original, _name: str = name, **kwargs: Any) -> Any:
            """Count one read and answer it as the repository would."""
            calls.append(_name)
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(Repository, name, counted)

    def refused(self: object, *args: Any, **kwargs: Any) -> Any:
        """Fail a workspace-wide read, which a page must never make."""
        raise AssertionError("a page drained the workspace")

    monkeypatch.setattr(CustomerRepository, "list_customers", refused)
    monkeypatch.setattr(CustomerRepository, "list_requests", refused)
    monkeypatch.setattr(PlanningRepository, "list_projects", refused)
    return calls


def test_the_customer_cursor_walks_every_customer_once(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str
) -> None:
    """Pages of two cover all five customers in id order, which is the order they were added, with full counts."""
    issue_id, project_id = _targets(client, issues_client, workspace)
    ids = _seed(repositories, workspace, 5, issue_id, project_id)

    pages = list(_walk(client, f"{_base(workspace)}/customers", "customers", 2))

    walked = [row for page in pages for row in page]
    assert [row["customer_id"] for row in walked] == ids
    assert [len(page) for page in pages] == [2, 2, 1]
    assert {(row["request_count"], row["important_count"]) for row in walked} == {(2, 1)}


def test_the_request_cursor_walks_every_request_once(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str
) -> None:
    """Pages of three cover all six requests once, each named by its customer."""
    issue_id, project_id = _targets(client, issues_client, workspace)
    ids = _seed(repositories, workspace, 3, issue_id, project_id)

    pages = list(_walk(client, f"{_base(workspace)}/customers/requests", "requests", 3))

    walked = [row for page in pages for row in page]
    assert len({row["request_id"] for row in walked}) == 6
    assert [row["customer_id"] for row in walked] == [customer for customer in ids for _ in range(2)]
    assert {row["customer_name"] for row in walked} == {f"Customer {index:03d}" for index in range(3)}


def test_a_foreign_cursor_starts_from_the_first_page(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str
) -> None:
    """A request list cursor handed to the customer list is refused as a start, not followed."""
    issue_id, project_id = _targets(client, issues_client, workspace)
    ids = _seed(repositories, workspace, 2, issue_id, project_id)
    foreign = client.get(f"{_base(workspace)}/customers/requests", params={"limit": 1}).json()["next_cursor"]

    response = client.get(f"{_base(workspace)}/customers", params={"limit": 1, "cursor": foreign})

    assert [row["customer_id"] for row in response.json()["customers"]] == ids[:1]


@pytest.mark.parametrize(("path", "key"), [("customers", "customers"), ("customers/requests", "requests")])
def test_a_page_reads_the_same_however_large_the_workspace(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str, path: str, key: str
) -> None:
    """A first page of three costs the same reads at 4 customers as at 24, and never drains the workspace."""
    issue_id, project_id = _targets(client, issues_client, workspace)
    _seed(repositories, workspace, 4, issue_id, project_id)
    with pytest.MonkeyPatch.context() as patch:
        small_calls = _count_reads(patch)
        small = client.get(f"{_base(workspace)}/{path}", params={"limit": 3})
    _seed(repositories, workspace, 20, issue_id, project_id)
    with pytest.MonkeyPatch.context() as patch:
        large_calls = _count_reads(patch)
        large = client.get(f"{_base(workspace)}/{path}", params={"limit": 3})

    assert small.status_code == large.status_code == 200
    assert len(small.json()[key]) == len(large.json()[key]) == 3
    assert large.json()["next_cursor"] is not None
    assert len(large_calls) == len(small_calls)


@pytest.mark.parametrize(("path", "key"), [("customers", "customers"), ("customers/requests", "requests")])
def test_a_list_without_limit_answers_one_default_page(
    client: TestClient,
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    path: str,
    key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With neither `limit` nor `cursor`, the list answers the default page and a cursor, never the whole set."""
    issue_id, project_id = _targets(client, issues_client, workspace)
    _seed(repositories, workspace, 3, issue_id, project_id)
    monkeypatch.setattr("app.common.customers.DEFAULT_LIMIT", 2)
    with pytest.MonkeyPatch.context() as patch:
        _count_reads(patch)
        response = client.get(f"{_base(workspace)}/{path}")

    assert response.status_code == 200, response.text
    assert len(response.json()[key]) <= 2
    assert response.json()["next_cursor"] is not None


def test_a_search_finds_a_customer_beyond_the_first_page(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str
) -> None:
    """`q` matches a name or a domain, case ignored, by name, with counts and no cursor."""
    issue_id, project_id = _targets(client, issues_client, workspace)
    _seed(repositories, workspace, 4, issue_id, project_id)
    last = Customer(workspace_id=workspace, name="Zeta Labs", domains=["zeta.io"], created_by=OWNER)
    repositories.customers.create(last)
    repositories.customers.add_request(
        CustomerRequest(
            workspace_id=workspace,
            customer_id=last.customer_id,
            target_kind="issue",
            target_id=issue_id,
            team_ids=[TEAM],
            author_id=OWNER,
            important=True,
        )
    )
    url = f"{_base(workspace)}/customers"

    first = client.get(url, params={"limit": 2}).json()["customers"]
    by_name = client.get(url, params={"q": "zeta", "limit": 2}).json()
    by_domain = client.get(url, params={"q": "ZETA.IO"}).json()
    several = client.get(url, params={"q": "customer", "limit": 2}).json()["customers"]

    assert last.customer_id not in {row["customer_id"] for row in first}
    assert [row["customer_id"] for row in by_name["customers"]] == [last.customer_id]
    assert (by_name["customers"][0]["request_count"], by_name["customers"][0]["important_count"]) == (1, 1)
    assert by_name["next_cursor"] is None
    assert [row["customer_id"] for row in by_domain["customers"]] == [last.customer_id]
    assert [row["name"] for row in several] == ["Customer 000", "Customer 001"]


def test_a_search_refuses_a_cursor(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str
) -> None:
    """A search answers one bounded set, so a cursor alongside `q` is a 422."""
    issue_id, project_id = _targets(client, issues_client, workspace)
    _seed(repositories, workspace, 2, issue_id, project_id)
    url = f"{_base(workspace)}/customers"
    cursor = client.get(url, params={"limit": 1}).json()["next_cursor"]

    response = client.get(url, params={"q": "customer", "cursor": cursor})

    assert response.status_code == 422, response.text


@pytest.mark.parametrize("kind", ["issue", "project"])
def test_a_target_panel_names_its_customers_without_reading_every_customer(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str, kind: str
) -> None:
    """An issue or project panel names its requests' customers by key and costs the same reads however many exist."""
    issue_id, project_id = _targets(client, issues_client, workspace)
    target_id = issue_id if kind == "issue" else project_id
    url = f"{_base(workspace)}/{kind}s/{target_id}/customer-requests"
    _seed(repositories, workspace, 2, issue_id, project_id)
    for index in range(20):
        repositories.customers.create(Customer(workspace_id=workspace, name=f"Other {index:03d}", created_by=OWNER))
    with pytest.MonkeyPatch.context() as patch:
        small_calls = _count_reads(patch)
        small = client.get(url)
    for index in range(20, 60):
        repositories.customers.create(Customer(workspace_id=workspace, name=f"Other {index:03d}", created_by=OWNER))
    with pytest.MonkeyPatch.context() as patch:
        large_calls = _count_reads(patch)
        large = client.get(url)

    assert small.status_code == large.status_code == 200, large.text
    assert sorted(row["customer_name"] for row in large.json()["requests"]) == ["Customer 000", "Customer 001"]
    assert len(large_calls) == len(small_calls)
