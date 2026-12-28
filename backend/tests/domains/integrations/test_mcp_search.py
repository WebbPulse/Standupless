"""The `search_issues` tool's filters, which are the HTTP issue list's own.

Held through the transport so the argument shapes an agent sends, a string or a
list of strings, are what is under test.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from webbpulse.dynamodb import new_ulid

from app.common.db.dynamo.issues import Issue
from tests.domains.helpers import MEMBER, OWNER
from tests.domains.integrations.conftest import TEAM
from tests.domains.integrations.test_mcp import mint, tool


def _create(client: TestClient, secret: str, **arguments: Any) -> str:
    """Create one issue through the tool and answer its id."""
    body = tool(client, secret, "create_issue", {"team_id": TEAM, "title": "An issue", **arguments}).json()
    assert body["result"]["isError"] is False, body
    return json.loads(body["result"]["content"][0]["text"])["issue_id"]


def _search(client: TestClient, secret: str, **arguments: Any) -> Any:
    """Run the search tool and answer its parsed result."""
    body = tool(client, secret, "search_issues", arguments).json()
    return body["result"]


def test_search_takes_lists_and_the_none_sentinel(client: TestClient, workspace: str, repositories: Any) -> None:
    """A list is any-of, and `none` finds the unassigned issue."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    urgent = _create(client, secret, priority="urgent", assignee_id=MEMBER)
    high = _create(client, secret, priority="high")
    _create(client, secret, priority="low", assignee_id=MEMBER)

    by_priority = json.loads(_search(client, secret, priority=["urgent", "high"])["content"][0]["text"])
    unassigned = json.loads(_search(client, secret, assignee_id="none")["content"][0]["text"])
    mine_urgent = json.loads(_search(client, secret, assignee_id="me", priority="urgent")["content"][0]["text"])

    assert {row["issue_id"] for row in by_priority["issues"]} == {urgent, high}
    assert {row["issue_id"] for row in unassigned["issues"]} == {high}
    assert {row["issue_id"] for row in mine_urgent["issues"]} == {urgent}


def test_search_filters_by_status_category(client: TestClient, workspace: str, repositories: Any) -> None:
    """A category resolves through each team's statuses, and a bad one is a tool error."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    statuses = {row.category: row for row in repositories.team_config.list_statuses(workspace, TEAM)}
    started = _create(client, secret, status_id=statuses["started"].status_id)
    _create(client, secret)

    found = json.loads(_search(client, secret, status_category="started")["content"][0]["text"])
    refused = _search(client, secret, status_category="finished")

    assert {row["issue_id"] for row in found["issues"]} == {started}
    assert refused["isError"] is True


def test_create_issue_names_possible_duplicates(client: TestClient, workspace: str, repositories: Any) -> None:
    """An open issue sharing the new title's terms comes back, and the new issue never names itself."""
    from app.common.db.dynamo.search_index import tokenize

    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    first = _create(client, secret, title="Login redirect broken on Safari")
    repositories.search_index.apply(
        workspace, TEAM, first, appeared=tokenize("Login redirect broken on Safari"), departed=set()
    )

    body = tool(client, secret, "create_issue", {"team_id": TEAM, "title": "Login redirect fails"}).json()
    created = json.loads(body["result"]["content"][0]["text"])

    assert [row["issue_id"] for row in created["possible_duplicates"]] == [first]
    assert created["possible_duplicates"][0]["issue_key"]
    assert created["possible_duplicates"][0]["status"]


def _seed_many(repositories: Any, workspace: str, count: int, oldest_title: str) -> str:
    """Put `count` issues straight into one team, numbered upwards, and answer the oldest's id."""
    statuses = repositories.team_config.list_statuses(workspace, TEAM)
    oldest = ""
    for number in range(1, count + 1):
        issue_id = new_ulid()
        repositories.issues.create(
            Issue(
                workspace_id=workspace,
                issue_id=issue_id,
                team_id=TEAM,
                key=f"ABC-{number}",
                number=number,
                title=oldest_title if number == 1 else f"Routine chore {number}",
                status_id=statuses[0].status_id,
                created_by=OWNER,
            )
        )
        if number == 1:
            oldest = issue_id
    return oldest


def test_search_finds_an_issue_older_than_the_newest_fifty(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """The team is walked past its first page, so the first issue of a large team is found."""
    oldest = _seed_many(repositories, workspace, 60, "Quarterly zebra audit")
    secret = mint(repositories, MEMBER, ("issues:read",))

    found = json.loads(_search(client, secret, query="zebra")["content"][0]["text"])

    assert [row["issue_id"] for row in found["issues"]] == [oldest]
    assert found["next_cursor"] is None


def test_search_resumes_with_a_cursor_when_the_scan_budget_stops_it(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A spent fill bound answers a cursor, and following it reaches the oldest match."""
    from app.common import issue_writes
    from app.domains.integrations.mcp import issue_tools

    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", 4)
    monkeypatch.setattr(issue_tools, "SEARCH_FILL_BUDGET", issue_writes.FillBudget(rows=4, seconds=8.0))
    oldest = _seed_many(repositories, workspace, 10, "Quarterly zebra audit")
    secret = mint(repositories, MEMBER, ("issues:read",))

    seen: "list[str]" = []
    cursor = None
    for _ in range(10):
        arguments: "dict[str, Any]" = {"query": "zebra"}
        if cursor:
            arguments["cursor"] = cursor
        page = json.loads(_search(client, secret, **arguments)["content"][0]["text"])
        seen.extend(row["issue_id"] for row in page["issues"])
        cursor = page["next_cursor"]
        if not cursor:
            break

    assert seen == [oldest]
    assert cursor is None


def _seed_titles(repositories: Any, workspace: str, titles: "list[str]") -> "list[str]":
    """Put one issue per title straight into one team, numbered upwards from 1, and answer their ids."""
    statuses = repositories.team_config.list_statuses(workspace, TEAM)
    ids: "list[str]" = []
    for number, title in enumerate(titles, start=1):
        issue_id = new_ulid()
        repositories.issues.create(
            Issue(
                workspace_id=workspace,
                issue_id=issue_id,
                team_id=TEAM,
                key=f"ABC-{number}",
                number=number,
                title=title,
                status_id=statuses[0].status_id,
                created_by=OWNER,
            )
        )
        ids.append(issue_id)
    return ids


def test_matches_past_the_first_stretch_fill_the_first_page(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A match the first stretch of the walk does not reach still comes back on page one, with no cursor."""
    from app.common import issue_writes

    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", 4)
    oldest = _seed_many(repositories, workspace, 10, "Quarterly zebra audit")
    secret = mint(repositories, MEMBER, ("issues:read",))

    page = json.loads(_search(client, secret, query="zebra")["content"][0]["text"])

    assert [row["issue_id"] for row in page["issues"]] == [oldest]
    assert page["next_cursor"] is None
    assert page["truncated"] is False


def test_a_search_with_no_matches_answers_an_empty_page_and_no_cursor(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing matching anywhere is an empty page without a cursor, not a cursor to follow."""
    from app.common import issue_writes

    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", 4)
    _seed_many(repositories, workspace, 10, "Quarterly audit")
    secret = mint(repositories, MEMBER, ("issues:read",))

    page = json.loads(_search(client, secret, query="zebra", status_id_not="triage")["content"][0]["text"])

    assert page == {"issues": [], "next_cursor": None, "truncated": False}


def test_a_page_the_fill_bound_stops_is_flagged_truncated(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the row bound runs out before a match is found, the empty page says it is truncated."""
    from app.common import issue_writes
    from app.domains.integrations.mcp import issue_tools

    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", 4)
    monkeypatch.setattr(issue_tools, "SEARCH_FILL_BUDGET", issue_writes.FillBudget(rows=4, seconds=8.0))
    _seed_many(repositories, workspace, 10, "Quarterly zebra audit")
    secret = mint(repositories, MEMBER, ("issues:read",))

    page = json.loads(_search(client, secret, query="zebra")["content"][0]["text"])

    assert page["issues"] == []
    assert page["next_cursor"] is not None
    assert page["truncated"] is True


def test_a_spent_time_bound_also_flags_the_page_truncated(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The time bound stops the walk as the row bound does, and the page says so."""
    from app.common import issue_writes
    from app.domains.integrations.mcp import issue_tools

    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", 4)
    monkeypatch.setattr(issue_tools, "SEARCH_FILL_BUDGET", issue_writes.FillBudget(rows=10_000, seconds=0.0))
    _seed_many(repositories, workspace, 10, "Quarterly zebra audit")
    secret = mint(repositories, MEMBER, ("issues:read",))

    page = json.loads(_search(client, secret, query="zebra")["content"][0]["text"])

    assert page["issues"] == []
    assert page["truncated"] is True


def test_a_grown_stretch_pages_through_its_matches_without_repeats(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page after a grown stretch rereads that same stretch, so every match comes back exactly once."""
    from app.common import issue_writes

    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", 4)
    titles = ["Zebra audit one", "Zebra audit two", "Zebra audit three"] + [f"Routine chore {n}" for n in range(7)]
    matches = _seed_titles(repositories, workspace, titles)[:3]
    secret = mint(repositories, MEMBER, ("issues:read",))

    first = json.loads(_search(client, secret, query="zebra", limit=2)["content"][0]["text"])
    second = json.loads(
        _search(client, secret, query="zebra", limit=2, cursor=first["next_cursor"])["content"][0]["text"]
    )

    assert len(first["issues"]) == 2
    assert first["truncated"] is False
    assert sorted(row["issue_id"] for row in first["issues"] + second["issues"]) == sorted(matches)
    assert second["next_cursor"] is None


def test_search_finds_an_issue_by_its_key(client: TestClient, workspace: str, repositories: Any) -> None:
    """A query equal to a key, in any case, answers that issue, as Linear's search does."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    wanted = _create(client, secret, title="Cache the token")
    _create(client, secret, title="Something else")
    key = repositories.issues.get(workspace, wanted).key

    exact = json.loads(_search(client, secret, query=key)["content"][0]["text"])
    lowered = json.loads(_search(client, secret, query=key.lower())["content"][0]["text"])

    assert [row["issue_id"] for row in exact["issues"]] == [wanted]
    assert [row["issue_id"] for row in lowered["issues"]] == [wanted]


def _found_ids(client: TestClient, secret: str, **arguments: Any) -> "list[str]":
    """The ids of one search's issues, in the order answered."""
    return [row["issue_id"] for row in json.loads(_search(client, secret, **arguments)["content"][0]["text"])["issues"]]


REPORTED_TITLE = (
    "Warn on concurrent project and initiative updates, and refresh the report when an update's health is edited"
)


def test_a_multi_word_query_with_stop_words_finds_the_title_holding_its_terms(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """The query STUP-733 reports, not a contiguous phrase of the title, finds it and leaves out the rest."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    wanted = _create(client, secret, title=REPORTED_TITLE)
    _create(client, secret, title="Refresh the health report weekly")

    assert _found_ids(client, secret, query="refresh the report when health is edited") == [wanted]


def test_a_multi_word_query_matches_its_words_out_of_order(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Word order does not matter, in any case, and every word still has to be there."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    wanted = _create(client, secret, title="Rotate the billing webhook secret")
    _create(client, secret, title="Rotate the signing key")

    assert _found_ids(client, secret, query="SECRET webhook rotate") == [wanted]
    assert _found_ids(client, secret, query="rotate webhook passwords") == []


def test_a_multi_word_query_matches_terms_across_the_title_and_the_body(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """One term in the title and another in the body match, as the web search's postings do."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    wanted = _create(client, secret, title="Quarterly zebra audit", body="Covers the penguin enclosure.")

    assert _found_ids(client, secret, query="penguin zebra") == [wanted]


def test_a_multi_word_query_matches_its_last_word_as_a_prefix(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """The last word is read as a prefix and the others whole, as the web search reads a query."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    wanted = _create(client, secret, title="Quarterly zebra auditing")

    assert _found_ids(client, secret, query="zebra audit") == [wanted]
    assert _found_ids(client, secret, query="zeb auditing") == []


def test_a_query_of_only_stop_words_stays_a_phrase(client: TestClient, workspace: str, repositories: Any) -> None:
    """With no term left the whole text still has to appear, so the query does not answer every issue."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    wanted = _create(client, secret, title="Say what it is to be here")
    _create(client, secret, title="Nothing in common")

    assert _found_ids(client, secret, query="it is") == [wanted]


def test_the_closest_matches_come_first(client: TestClient, workspace: str, repositories: Any) -> None:
    """The phrase in a title leads, then its terms in a title, then the phrase in a body, then terms spread out.

    Created closest first, so the most recently updated issue is the least close
    one and recency alone would answer the reverse.
    """
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    phrase_in_title = _create(client, secret, title="Fix zebra audit")
    terms_in_title = _create(client, secret, title="Audit of the zebra")
    phrase_in_body = _create(client, secret, title="Another chore", body="Part of the zebra audit.")
    terms_in_body = _create(client, secret, title="Yet another chore", body="An audit, for the zebra.")

    assert _found_ids(client, secret, query="zebra audit") == [
        phrase_in_title,
        terms_in_title,
        phrase_in_body,
        terms_in_body,
    ]


def test_an_exact_key_ranks_above_text_that_mentions_it(client: TestClient, workspace: str, repositories: Any) -> None:
    """The issue a key names comes before a newer issue quoting that key."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    named = _create(client, secret, title="Cache the token")
    key = repositories.issues.get(workspace, named).key
    mentions = _create(client, secret, title=f"Follow up on {key}")

    assert _found_ids(client, secret, query=key) == [named, mentions]


def test_an_explicit_order_replaces_the_closest_first_order(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A named sort or `reverse` is honoured over closeness."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    close = _create(client, secret, title="Fix zebra audit")
    far = _create(client, secret, title="A chore", body="An audit, for the zebra.")

    assert _found_ids(client, secret, query="zebra audit", sort="updated_desc") == [far, close]
    assert _found_ids(client, secret, query="zebra audit", reverse=True) == [close, far]


def test_a_key_shaped_query_is_not_split_into_terms(client: TestClient, workspace: str, repositories: Any) -> None:
    """A single token stays a substring, so a short key does not answer every issue naming its team."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    named = _create(client, secret, title="Cache the token")
    key = repositories.issues.get(workspace, named).key
    prefix = key.split("-")[0]
    _create(client, secret, title="Something else", body=f"Mentions {prefix} and nothing more.")

    assert _found_ids(client, secret, query=key) == [named]


@pytest.mark.parametrize("query", ["SES", "ses"])
def test_a_short_word_is_not_found_inside_other_words(
    client: TestClient, workspace: str, repositories: Any, query: str
) -> None:
    """The query STUP-1268 reports leaves out words that merely contain its letters, in either case."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    in_title = _create(client, secret, title="Leave the SES sandbox")
    in_body = _create(client, secret, title="Verify recipients", body="Set `SES_REGION` first.")
    _create(client, secret, title="Releases list addresses", body="It processes them.")

    assert _found_ids(client, secret, query=query) == [in_title, in_body]


def test_a_short_word_ranks_whole_words_above_words_it_starts(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A whole word leads even from a body, and created closest first so recency alone would answer the reverse."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    whole_in_title = _create(client, secret, title="Leave the SES sandbox")
    whole_in_body = _create(client, secret, title="Verify recipients", body="Needed by SES.")
    starts_title_word = _create(client, secret, title="Session expiry")
    starts_body_word = _create(client, secret, title="Sign in", body="Ends the session.")

    assert _found_ids(client, secret, query="SES") == [
        whole_in_title,
        whole_in_body,
        starts_title_word,
        starts_body_word,
    ]


def test_a_longer_acronym_matches_from_a_word_start_only_in_capitals(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Capitals mark an acronym, while the same letters in lowercase stay a substring."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    acronym = _create(client, secret, title="Version the REST routes")
    inside = _create(client, secret, title="Track interest")

    assert _found_ids(client, secret, query="REST") == [acronym]
    assert set(_found_ids(client, secret, query="rest")) == {acronym, inside}


def test_a_short_word_is_found_after_a_camel_case_boundary(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A capital after a lowercase letter starts a word, so an acronym inside an identifier is still found."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    wanted = _create(client, secret, title="Regenerate the OpenAPI schema")
    _create(client, secret, title="Rapid prototyping")

    assert _found_ids(client, secret, query="api") == [wanted]


def test_a_short_query_in_a_script_without_spaces_stays_a_substring(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Text written without spaces has no word starts, so a short query there is found anywhere."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    wanted = _create(client, secret, title="修复登录错误")

    assert _found_ids(client, secret, query="登录") == [wanted]


def test_whole_word_matches_past_the_first_stretch_lead_the_first_page(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Words the query only starts do not fill the page before an older whole-word match is read."""
    from app.common import issue_writes

    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", 4)
    ids = _seed_titles(repositories, workspace, ["Leave the SES sandbox"] + [f"Session bug {n}" for n in range(9)])
    secret = mint(repositories, MEMBER, ("issues:read",))

    first = json.loads(_search(client, secret, query="SES", limit=2)["content"][0]["text"])
    seen = [row["issue_id"] for row in first["issues"]]
    cursor = first["next_cursor"]
    while cursor:
        page = json.loads(_search(client, secret, query="SES", limit=2, cursor=cursor)["content"][0]["text"])
        seen.extend(row["issue_id"] for row in page["issues"])
        cursor = page["next_cursor"]

    assert seen[0] == ids[0]
    assert sorted(seen) == sorted(ids)


def test_a_multi_word_query_still_passes_the_filters(client: TestClient, workspace: str, repositories: Any) -> None:
    """Matching by terms narrows the same list the filters do."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    urgent = _create(client, secret, title="Audit of the zebra", priority="urgent")
    _create(client, secret, title="Audit of the zebra", priority="low")

    assert _found_ids(client, secret, query="zebra audit", priority="urgent") == [urgent]


def test_summaries_carry_the_lifecycle_moments_and_sort_by_completion(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Both listing tools answer started_at and completed_at, and completed_desc puts the latest completion first."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    statuses = {row.category: row for row in repositories.team_config.list_statuses(workspace, TEAM)}
    open_issue = _create(client, secret, status_id=statuses["started"].status_id)
    earlier = _create(client, secret, status_id=statuses["completed"].status_id)
    later = _create(client, secret, status_id=statuses["completed"].status_id)

    searched = json.loads(_search(client, secret, sort="completed_desc")["content"][0]["text"])
    listed = json.loads(
        tool(
            client, secret, "list_issues", {"sort": "completed_desc", "status_category": ["started", "completed"]}
        ).json()["result"]["content"][0]["text"]
    )

    for found in (searched, listed):
        assert [row["issue_id"] for row in found["issues"]] == [later, earlier, open_issue]
        rows = {row["issue_id"]: row for row in found["issues"]}
        assert rows[open_issue]["started_at"] is not None
        assert rows[open_issue]["completed_at"] is None
        assert rows[later]["completed_at"] is not None
        assert rows[later]["cancelled_at"] is None


def test_search_takes_relative_date_bounds(client: TestClient, workspace: str, repositories: Any) -> None:
    """A relative bound resolves against today, and a malformed one is a tool error."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    fresh = _create(client, secret)

    recent = json.loads(_search(client, secret, created_after="-1w")["content"][0]["text"])
    future = json.loads(_search(client, secret, created_after="+1d")["content"][0]["text"])
    refused = _search(client, secret, created_after="-1week")

    assert fresh in {row["issue_id"] for row in recent["issues"]}
    assert fresh not in {row["issue_id"] for row in future["issues"]}
    assert refused["isError"] is True
