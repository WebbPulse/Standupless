"""The Linear importer's customer requests, driven end to end against the fake Linear GraphQL server.

Each Linear request on an imported issue becomes one Standupless request, every
other one lands in the tally that says why it was left out, and running the
import again updates what the first run wrote. No real Linear workspace or key
is involved.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.api.schemas.customers import QUOTE_MAX
from app.common.db.dynamo.customers import CustomerRequest
from app.common.linear_api import CUSTOMER_NEEDS_QUERY, LinearAuthFailed, LinearError, LinearRateLimited
from app.common.linear_customer_requests import request_body
from app.common.linear_import import skippable
from tests.domains.helpers import MEMBER
from tests.domains.integrations.conftest import TEAM, WORKSPACE
from tests.domains.integrations.linear_fake import FakeLinear, ref
from tests.domains.integrations.test_linear_import import (
    add_customers,
    bucket,
    imported_issue,
    linear,
    row_id,
    sample_issue,
    sleeps,
    start,
)

__all__ = ["bucket", "linear", "sleeps"]

ACME = {"id": "customer-1", "createdAt": "2026-08-01T09:00:00.000Z"}

GLOBEX = {"id": "customer-2", "createdAt": "2026-08-02T09:00:00.000Z"}

CREATED = "2026-08-10T09:00:00.000Z"


def need(fake: FakeLinear, number: int, **fields: Any) -> dict[str, Any]:
    """A Linear request from Acme on the first sample issue, with any field replaced."""
    return {
        "id": f"need-{number}",
        "body": None,
        "content": f"Please fix thing {number}",
        "url": None,
        "priority": 0,
        "createdAt": CREATED,
        "creator": None,
        "customer": ACME,
        "issue": ref(sample_issue(fake, 1)),
        "project": None,
        **fields,
    }


def stored(repositories: Any) -> dict[str, CustomerRequest]:
    """Every request in the workspace by its id."""
    return {request.request_id: request for request in repositories.customers.list_requests(WORKSPACE)}


def request_id(number: int) -> str:
    """The id one of this module's Linear requests becomes."""
    return row_id("customer_request", f"need-{number}", CREATED)


def customer_id(customer: dict[str, str]) -> str:
    """The id one sample Linear customer becomes."""
    return row_id("customer", customer["id"], customer["createdAt"])


def test_a_linear_request_keeps_its_customer_text_importance_and_source(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """Each field lands on the request, which reads back from its issue as well as its customer."""
    add_customers(linear)
    linear.customer_needs = [
        need(
            linear,
            1,
            priority=1,
            url="https://support.example/tickets/7",
            creator={"name": "Member", "email": "Member@example.com"},
            project={"id": "project-of-the-issue"},
        ),
        need(linear, 2, customer=GLOBEX, creator={"name": "Gone Person", "email": "gone@example.com"}),
    ]

    job = start(client).json()

    assert job["status"] == "completed", job
    assert job["counts"]["customer_requests"] == 2
    issue = imported_issue(repositories, linear, 1)
    first, second = (stored(repositories)[request_id(number)] for number in (1, 2))
    assert (first.customer_id, first.target_kind, first.target_id, first.team_ids) == (
        customer_id(ACME),
        "issue",
        issue.issue_id,
        [TEAM],
    )
    assert first.body == "Please fix thing 1\n\nSource: https://support.example/tickets/7"
    assert (first.important, first.author_id) == (True, MEMBER)
    assert first.created_at == datetime(2026, 8, 10, 9, tzinfo=UTC)
    assert first.updated_at is None
    assert (second.customer_id, second.important, second.author_id) == (
        customer_id(GLOBEX),
        False,
        "linear:Gone Person",
    )
    under_issue = repositories.customers.list_for_target(WORKSPACE, "issue", issue.issue_id)
    assert {request.request_id for request in under_issue} == {request_id(1), request_id(2)}


def test_every_request_left_out_is_counted_by_its_reason(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """A project's request and ones whose issue or customer was not imported each land in one tally."""
    add_customers(linear)
    unknown = {"id": "elsewhere", "createdAt": CREATED}
    linear.customer_needs = [
        need(linear, 1),
        need(linear, 2, issue=None, project={"id": "project-1"}),
        need(linear, 3, issue=unknown),
        need(linear, 4, issue=None),
        need(linear, 5, customer=unknown),
        need(linear, 6, customer=None),
        need(linear, 7, issue=unknown, customer=None),
    ]

    counts = start(client).json()["counts"]

    assert {name: amount for name, amount in counts.items() if name.startswith("customer_requests")} == {
        "customer_requests": 1,
        "customer_requests_on_projects": 1,
        "customer_requests_without_issue": 3,
        "customer_requests_without_customer": 2,
    }
    assert set(stored(repositories)) == {request_id(1)}


def test_every_page_of_requests_is_read(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """More requests than one page holds are followed to the last page."""
    add_customers(linear)
    linear.customer_needs = [need(linear, number) for number in range(1, 121)]

    job = start(client).json()

    assert job["counts"]["customer_requests"] == 120
    assert len(stored(repositories)) == 120
    assert linear.operations().count("CustomerNeeds") == 3


def test_a_second_import_updates_the_same_requests(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """A changed request is updated in place and an unchanged one keeps reading as never edited."""
    add_customers(linear)
    linear.customer_needs = [need(linear, 1), need(linear, 2)]
    start(client)
    linear.customer_needs[0].update(content="Now urgent", priority=1, customer=GLOBEX)

    again = start(client).json()

    assert again["counts"]["customer_requests"] == 2
    requests = stored(repositories)
    assert set(requests) == {request_id(1), request_id(2)}
    changed = requests[request_id(1)]
    assert (changed.body, changed.important, changed.customer_id) == ("Now urgent", True, customer_id(GLOBEX))
    assert changed.updated_at is not None
    assert requests[request_id(2)].updated_at is None
    assert len(repositories.customers.list_requests(WORKSPACE)) == 2


def test_a_request_moved_here_is_found_again_instead_of_duplicated(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """A request someone moved to another customer and issue is written back, leaving no second copy."""
    add_customers(linear)
    linear.customer_needs = [need(linear, 1)]
    start(client)
    other = imported_issue(repositories, linear, 2)
    [request] = repositories.customers.list_requests(WORKSPACE)
    repositories.customers.replace_request(
        request, request.model_copy(update={"customer_id": customer_id(GLOBEX), "target_id": other.issue_id})
    )

    start(client)

    [found] = repositories.customers.list_requests(WORKSPACE)
    assert found.customer_id == customer_id(ACME)
    assert found.target_id == imported_issue(repositories, linear, 1).issue_id
    assert repositories.customers.list_for_target(WORKSPACE, "issue", other.issue_id) == []


def test_a_second_import_restores_a_missing_copy_under_the_issue(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """A step that stopped between its two writes is repaired by the next run."""
    add_customers(linear)
    linear.customer_needs = [need(linear, 1)]
    start(client)
    [request] = repositories.customers.list_requests(WORKSPACE)
    repositories.customers.delete_request(request)
    repositories.customers._repository.put(request.model_dump(mode="json"))
    assert repositories.customers.list_for_target(WORKSPACE, "issue", request.target_id) == []

    start(client)

    assert len(repositories.customers.list_for_target(WORKSPACE, "issue", request.target_id)) == 1


def test_an_imported_request_is_marked_quiet_until_a_person_changes_it(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """Both copies carry the import marker, a re-run keeps it, and an edit or a customer merge clears it."""
    add_customers(linear)
    linear.customer_needs = [need(linear, 1)]
    start(client)
    job = start(client).json()

    [request] = repositories.customers.list_requests(WORKSPACE)
    [copy] = repositories.customers.list_for_target(WORKSPACE, "issue", request.target_id)
    assert request.import_batch_id == copy.import_batch_id == job["import_id"]

    edited = repositories.customers.replace_request(request, request.model_copy(update={"body": "Edited"}))
    assert edited.import_batch_id is None

    start(client)
    repositories.customers.move_requests(WORKSPACE, customer_id(ACME), customer_id(GLOBEX))
    [moved] = repositories.customers.list_for_target(WORKSPACE, "issue", request.target_id)
    assert (moved.customer_id, moved.import_batch_id) == (customer_id(GLOBEX), None)


@pytest.mark.parametrize(
    ("attribute", "code"),
    [("rejected_operations", "graphql_validation_failed"), ("forbidden_operations", "forbidden")],
)
def test_requests_linear_will_not_list_do_not_fail_the_import(
    client: TestClient,
    repositories: Any,
    workspace: str,
    bucket: str,
    linear: FakeLinear,
    caplog: pytest.LogCaptureFixture,
    attribute: str,
    code: str,
) -> None:
    """A rejected query, and a key that may not read requests, are each a warning on a completed import."""
    add_customers(linear)
    linear.customer_needs = [need(linear, 1)]
    setattr(linear, attribute, {"CustomerNeeds"})
    caplog.set_level(logging.WARNING)

    job = start(client).json()

    assert job["status"] == "completed", job
    assert job["counts"]["customers"] == 2
    assert "customer_requests" not in job["counts"]
    problems = {(problem["field"], problem["message"]) for problem in job["problems"]}
    assert ("customer_requests", f"Linear would not list customer requests ({code}), left out") in problems
    assert any(
        getattr(record, "event", "") == "issue.import.linear_customer_requests_skipped" for record in caplog.records
    )


def test_a_key_that_may_not_read_customers_still_completes_the_import(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """Without customers every request is counted as missing one rather than failing the job."""
    add_customers(linear)
    linear.customer_needs = [need(linear, 1)]
    linear.forbidden_operations = {"Customers"}

    job = start(client).json()

    assert job["status"] == "completed", job
    assert job["counts"]["customer_requests_without_customer"] == 1
    assert any(problem["field"] == "customers" for problem in job["problems"])


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (LinearError("graphql_validation_failed"), True),
        (LinearAuthFailed("forbidden"), True),
        (LinearAuthFailed("authentication_failed"), False),
        (LinearRateLimited("rate_limited"), False),
        (LinearError("unavailable"), False),
        (LinearError("unreachable"), False),
    ],
)
def test_only_a_refusal_about_the_query_is_skippable(error: LinearError, expected: bool) -> None:
    """A dead key stops the import and a passing failure is retried, so neither loses requests quietly."""
    assert skippable(error) is expected


def test_the_body_is_cut_before_its_source_link() -> None:
    """A text over the limit keeps its whole link and stays within the limit."""
    url = "https://support.example/tickets/7"

    body, cut = request_body({"content": "x" * (QUOTE_MAX + 10), "url": url})

    assert cut
    assert len(body) == QUOTE_MAX
    assert body.endswith(f"x\n\nSource: {url}")


@pytest.mark.parametrize(
    ("node", "expected"),
    [
        ({"content": None, "body": "Typed"}, "Typed"),
        ({"content": None, "url": "https://a.example"}, "Source: https://a.example"),
        ({"content": "See https://a.example", "url": "https://a.example"}, "See https://a.example"),
        ({"content": "Text", "url": "javascript:alert(1)"}, "Text"),
        ({}, ""),
    ],
)
def test_the_body_covers_every_null_linear_allows(node: dict[str, Any], expected: str) -> None:
    """Text and link are each optional, a repeated link is not added, and only a web link is kept."""
    assert request_body(node) == (expected, False)


def test_the_query_asks_for_every_field_the_step_reads() -> None:
    """The fake answers whole nodes, so the query is checked for the fields itself."""
    for name in ("body", "content", "url", "priority", "createdAt", "creator { name email }", "customer {", "issue {"):
        assert name in CUSTOMER_NEEDS_QUERY
