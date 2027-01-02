"""A walked issue list reads outlines, and answers exactly what reading whole issues would.

An attribute an outline leaves out reads as its default, so a condition or sort
that looked at one unannounced would quietly answer wrongly. These hold the table
of what each reads to what the code does read, compare every list with the one a
whole read gives, and hold that the page's own issues are weighed again in full.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import fields
from datetime import UTC, datetime
from typing import Any, Optional

import pytest
from botocore.client import BaseClient
from fastapi.testclient import TestClient

from app.common import issue_writes
from app.common.db.dynamo.issues import Issue, IssueRepository
from app.common.issue_filters import IssueFilter
from app.common.issue_outlines import (
    CONDITION_ATTRIBUTES,
    OUTLINE_ATTRIBUTES,
    OUTLINE_PAGE_LIMIT,
    SORT_ATTRIBUTES,
    SPARE_ATTRIBUTES,
    outline_attributes,
    search_attributes,
)
from app.common.issue_privacy import private_ask_people
from app.common.issue_writes import closed_at, sort_key, unset_value
from tests.domains.helpers import GUEST, MEMBER, OWNER, sign_in
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue

MOMENT = datetime(2026, 10, 1, tzinfo=UTC)

STARTS: Mapping[str, datetime] = {"cycle": MOMENT}

OUTLINED_FIELDS = sorted(CONDITION_ATTRIBUTES.keys() - {"groups", "match", "viewer_id"})


class WatchedIssue(Issue):
    """An issue that notes which of its stored fields are read."""

    def __getattribute__(self, name: str) -> Any:
        """Read an attribute, noting it when it is a stored field and a watch is on."""
        if name in Issue.model_fields and WATCHED is not None:
            WATCHED.add(name)
        return super().__getattribute__(name)


WATCHED: Optional[set[str]] = None


@pytest.fixture
def watched() -> Iterator[set[str]]:
    """The names of the stored fields any `WatchedIssue` is asked for during the test."""
    global WATCHED
    WATCHED = set()
    yield WATCHED
    WATCHED = None


def _issue() -> Issue:
    """An issue with every field a condition looks at set, so no condition stops short of one."""
    return WatchedIssue.model_validate(
        {
            "workspace_id": "ws",
            "team_id": "team",
            "key": "ABC-1",
            "number": 1,
            "title": "Title",
            "body": "Body",
            "status_id": "status",
            "priority": "high",
            "assignee_id": "person",
            "delegate_id": "person",
            "label_ids": ["label"],
            "estimate": "3",
            "start_date": "2026-10-01",
            "due_date": "2026-10-01",
            "parent_id": "parent",
            "cycle_id": "cycle",
            "cycle_added_at": MOMENT,
            "project_id": "project",
            "project_milestone_id": "milestone",
            "sort_order": "a0",
            "created_by": "person",
            "created_at": MOMENT,
            "updated_at": MOMENT,
            "sla_started_at": MOMENT,
            "sla_breaches_at": MOMENT,
            "sla_paused_at": MOMENT,
            "sla_timezone": "UTC",
            "completed_at": MOMENT,
            "private": True,
        }
    )


NULLABLE_FIELDS = sorted(name for name, field in Issue.model_fields.items() if field.default is None)


def _issues() -> list[Issue]:
    """The full issue, and one copy for each optional field left empty, so a fallback to another field is read too."""
    full = _issue()
    return [full, *(full.model_copy(update={name: None}) for name in NULLABLE_FIELDS)]


def _value(name: str) -> Any:
    """A value that sets one filter field, by the type of its default."""
    if name in {"relation_ids", "subscribed_issue_ids"}:
        return {"person": frozenset({"issue"})}
    if name == "cycle_starts":
        return STARTS
    default = getattr(IssueFilter(), name)
    if isinstance(default, frozenset):
        return frozenset({"value"})
    if name in {"is_blocked", "is_blocking", "has_sub_issues", "release_held"} or default is False:
        return True
    return "2026-09-01"


@pytest.mark.parametrize("name", OUTLINED_FIELDS)
def test_a_condition_reads_only_what_its_outline_carries(name: str, watched: set[str]) -> None:
    """Every outlined condition looks at no attribute the table does not name for it."""
    values: dict[str, Any] = {"cycle_starts": STARTS, name: _value(name)}
    wanted = IssueFilter(**values)
    issues = _issues()
    watched.clear()

    for issue in issues:
        wanted.matches(issue, {"status": "completed"})
        wanted.conditions_hold(issue, {"status": "completed"})

    allowed = outline_attributes(wanted, "key_asc", 1)
    assert allowed is not None
    assert watched <= allowed
    searched = search_attributes(wanted, "key_asc", 1)
    assert searched is not None
    assert watched <= searched


@pytest.mark.parametrize("sort", sorted(SORT_ATTRIBUTES))
def test_a_sort_reads_only_what_its_outline_carries(sort: str, watched: set[str]) -> None:
    """Every outlined sort, its unset test and the completed by recency order look at nothing else."""
    issues = _issues()
    watched.clear()

    missing = unset_value(sort)
    for issue in issues:
        sort_key(sort, {})(issue)
        if missing is not None:
            missing(issue)
        private_ask_people(issue)
    searched = search_attributes(IssueFilter(), sort, 1)
    assert searched is not None
    assert watched <= searched
    for issue in issues:
        closed_at(issue)

    allowed = outline_attributes(IssueFilter(), sort, 1)
    assert allowed is not None
    assert watched <= allowed


def test_a_condition_the_table_does_not_name_reads_whole_issues() -> None:
    """A description search, in a group too, a customer sort and a large page are not outlined."""
    text = IssueFilter(content="needle")

    assert outline_attributes(text, "key_asc", 1) is None
    assert outline_attributes(IssueFilter(groups=(text,)), "key_asc", 1) is None
    assert outline_attributes(IssueFilter(), "customer_requests_desc", 1) is None
    assert outline_attributes(IssueFilter(), "key_asc", OUTLINE_PAGE_LIMIT + 1) is None
    assert outline_attributes(IssueFilter(), "key_asc", OUTLINE_PAGE_LIMIT) == OUTLINE_ATTRIBUTES


def test_a_search_reads_a_spare_attribute_only_where_it_is_used() -> None:
    """A plain search leaves every spare attribute out, and one named in a group comes back."""
    plain = search_attributes(IssueFilter(), "key_asc", 1)
    grouped = search_attributes(IssueFilter(groups=(IssueFilter(priorities=frozenset({"high"})),)), "completed_desc", 1)

    assert plain == (OUTLINE_ATTRIBUTES - SPARE_ATTRIBUTES) | {"body"}
    assert grouped == plain | {"priority", "completed_at"}
    assert search_attributes(IssueFilter(content="needle"), "key_asc", 1) is None
    assert search_attributes(IssueFilter(), "customer_requests_desc", 1) is None
    assert search_attributes(IssueFilter(), "key_asc", OUTLINE_PAGE_LIMIT + 1) is None


def test_a_group_s_conditions_are_outlined_with_it() -> None:
    """What a nested group reads is carried as well."""
    wanted = IssueFilter(groups=(IssueFilter(label_ids=frozenset({"label"})),))

    assert outline_attributes(wanted, "due_asc", 1) == OUTLINE_ATTRIBUTES | {"label_ids", "due_date"}


def test_the_table_names_only_real_fields() -> None:
    """Every name in the tables is a field of the filter or of an issue, so a rename cannot leave one behind."""
    assert CONDITION_ATTRIBUTES.keys() <= {field.name for field in fields(IssueFilter)}
    carried = OUTLINE_ATTRIBUTES.union(*CONDITION_ATTRIBUTES.values(), *SORT_ATTRIBUTES.values())
    assert carried <= Issue.model_fields.keys()


def _seed(client: TestClient, workspace: str) -> None:
    """Seven issues over two teams that differ in every attribute the lists below sort or filter by."""
    parent = create_issue(client, workspace, title="Parent", body="Long text", priority="urgent")
    for index, priority in enumerate(("low", "high", "none", "medium")):
        create_issue(
            client,
            workspace,
            title=f"Child {index}",
            body=f"Text {index}",
            priority=priority,
            parent_id=parent["id"],
            assignee_id=OWNER if index % 2 else MEMBER,
            **({"due_date": f"2026-11-0{9 - index}", "start_date": f"2026-10-0{index + 1}"} if index else {}),
        )
    create_issue(client, workspace, team_id=OTHER_TEAM, title="Elsewhere", assignee_id=OWNER)
    create_issue(client, workspace, team_id=OTHER_TEAM, title="Elsewhere too", body="More")


def _pages(client: TestClient, workspace: str, params: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every issue of a list as the route answers it, two to a page."""
    rows: list[dict[str, Any]] = []
    cursor: Optional[str] = None
    while True:
        query = {**params, "limit": 2, **({"cursor": cursor} if cursor else {})}
        response = client.get(f"/api/workspaces/{workspace}/issues", params=query)
        assert response.status_code == 200, response.text
        rows += response.json()["issues"]
        cursor = response.json()["next_cursor"]
        if cursor is None:
            return rows


@pytest.mark.parametrize("budget", [2000, 3])
def test_outlines_answer_what_whole_issues_do(
    client: TestClient, workspace: str, monkeypatch: pytest.MonkeyPatch, budget: int
) -> None:
    """Every sort and a spread of filters answer the same issues, whole and in the same order, either way."""
    sign_in(client, OWNER)
    _seed(client, workspace)
    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", budget)
    lists: list[dict[str, Any]] = [{"sort": sort} for sort in sorted(SORT_ATTRIBUTES)]
    lists += [
        {"sort": "key_asc", "team_id": TEAM},
        {"sort": "priority_desc", "assignee_id": "me"},
        {"sort": "priority_desc", "status_category_not": "completed"},
        {"sort": "created_desc", "q": "child"},
        {"sort": "due_asc", "priority": ["high", "low"], "team_id": TEAM},
    ]

    outlined = [_pages(client, workspace, params) for params in lists]
    monkeypatch.setattr(issue_writes, "outline_attributes", lambda *_: None)
    whole = [_pages(client, workspace, params) for params in lists]

    assert outlined == whole
    assert all(whole)


def test_a_walk_does_not_read_descriptions(client: TestClient, workspace: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The walk asks for the outline alone, and the page still carries its descriptions' owners in full."""
    sign_in(client, OWNER)
    _seed(client, workspace)
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]
    asked: list[set[str]] = []

    def noted(self: BaseClient, operation_name: str, api_params: dict[str, Any]) -> Any:
        """Make the call, noting the attributes an issue walk names."""
        if operation_name == "Query" and api_params.get("IndexName") == "ws_team-key_number-index":
            asked.append(set(api_params.get("ExpressionAttributeNames", {}).values()))
        return original(self, operation_name, api_params)

    with monkeypatch.context() as patch:
        patch.setattr(BaseClient, "_make_api_call", noted)
        rows = _pages(client, workspace, {"sort": "key_asc", "team_id": TEAM})

    assert len(rows) == 5
    assert asked and all(names >= OUTLINE_ATTRIBUTES and "body" not in names for names in asked)


@pytest.mark.parametrize(
    ("limit", "calls"),
    [(3, ["Query whole"]), (2, ["Query whole", "Query outline", "BatchGetItem"])],
)
def test_a_person_s_issues_are_outlined_only_past_one_page(
    client: TestClient, workspace: str, monkeypatch: pytest.MonkeyPatch, limit: int, calls: list[str]
) -> None:
    """Three assigned issues that fit the page are read once, and only a longer list is read as outlines."""
    sign_in(client, OWNER)
    for index in range(3):
        create_issue(client, workspace, title=f"Mine {index}", assignee_id=OWNER)
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]
    made: list[str] = []

    def noted(self: BaseClient, operation_name: str, api_params: dict[str, Any]) -> Any:
        """Make the call, noting the reads of the person's issues and of a page in full."""
        if operation_name == "BatchGetItem" and any(name.endswith("-issues") for name in api_params["RequestItems"]):
            made.append(operation_name)
        if api_params.get("IndexName") == "ws_assignee-updated_at-index":
            made.append(f"{operation_name} {'outline' if 'ProjectionExpression' in api_params else 'whole'}")
        return original(self, operation_name, api_params)

    with monkeypatch.context() as patch:
        patch.setattr(BaseClient, "_make_api_call", noted)
        response = client.get(
            f"/api/workspaces/{workspace}/issues",
            params={"sort": "priority_desc", "assignee_id": "me", "limit": limit},
        )

    assert response.status_code == 200, response.text
    assert len(response.json()["issues"]) == limit
    assert made == calls


def test_an_issue_closed_to_the_caller_after_the_walk_is_left_out(
    client: TestClient, workspace: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole issue is weighed again, so one made private, moved or deleted since its outline is not answered."""
    sign_in(client, OWNER)
    made = [create_issue(client, workspace, title=f"Issue {index}")["id"] for index in range(4)]
    original = IssueRepository.get_many

    def changed(
        self: IssueRepository, workspace_id: str, issue_ids: list[str], *, consistent: bool = False
    ) -> dict[str, Issue]:
        """Answer the issues as another person left them between the two reads."""
        found = original(self, workspace_id, issue_ids, consistent=consistent)
        found[made[0]] = found[made[0]].model_copy(update={"private": True})
        found[made[1]] = found[made[1]].model_copy(update={"team_id": OTHER_TEAM})
        del found[made[2]]
        return found

    sign_in(client, MEMBER)
    monkeypatch.setattr(IssueRepository, "get_many", changed)
    response = client.get(f"/api/workspaces/{workspace}/issues", params={"sort": "key_asc", "team_id": TEAM})

    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["issues"]] == [made[3]]


def test_a_guest_s_walk_holds_only_their_team(client: TestClient, workspace: str) -> None:
    """A guest's outlined list leaves out the team they are outside of."""
    sign_in(client, OWNER)
    _seed(client, workspace)

    sign_in(client, GUEST)
    rows = _pages(client, workspace, {"sort": "key_asc"})

    assert {row["team_id"] for row in rows} == {TEAM}
