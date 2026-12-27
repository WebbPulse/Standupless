"""The search route, reading the projection the search consumer maintains.

Scope is fail-closed by construction: the partition begins with the workspace id
and the fan-out covers only the teams the caller can see, so an issue in an
invisible team is never read rather than being read and then filtered out.
"""

from __future__ import annotations

from typing import Any, Iterator

import pytest
from boto3.dynamodb.conditions import Key
from fastapi.testclient import TestClient

from app.common.db.dynamo.issues import IssueRepository
from app.common.db.dynamo.search_index import (
    PREFIX_CAP,
    PREFIX_MARK,
    TERM_CAP,
    issue_terms,
    legacy_terms,
    parse_query,
    ref_term,
)
from app.domains.views.endpoints.search import intersect_descending, source_ref_term
from app.domains.views.schemas.view import SEARCH_MAX_LIMIT
from tests.domains.helpers import GUEST, OWNER, sign_in
from tests.domains.views.conftest import OTHER_TEAM, TEAM, seed_issue


def index_issue(repositories: Any, workspace: str, team_id: str, issue: "dict[str, Any]") -> None:
    """Index one issue the way the search consumer would, without running it.

    The route tests are about reading the projection, so they seed it directly and
    leave the consumer's own diffing to the consumer tests.
    """
    terms = issue_terms(issue)
    repositories.search_index.apply(workspace, team_id, issue["id"], appeared=terms, departed=set())


def test_a_term_finds_the_issue_that_carries_it(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """The ordinary case: one word, one hit."""
    sign_in(issues_client, OWNER)
    wanted = seed_issue(issues_client, workspace, title="Repair the widget pipeline")
    other = seed_issue(issues_client, workspace, title="Unrelated matters entirely")
    index_issue(repositories, workspace, TEAM, wanted)
    index_issue(repositories, workspace, TEAM, other)

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget"})

    assert response.status_code == 200
    assert [row["issue_id"] for row in response.json()["results"]] == [wanted["id"]]


def test_one_kind_reads_past_the_first_fifty_matches(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """A kind tab grows its read at the list end, so the route answers more than fifty of one kind."""
    sign_in(issues_client, OWNER)
    for number in range(56):
        index_issue(repositories, workspace, TEAM, seed_issue(issues_client, workspace, title=f"Widget task {number}"))

    sign_in(client, OWNER)
    response = client.get(
        f"/api/workspaces/{workspace}/search", params={"q": "widget", "type": "issues", "limit": SEARCH_MAX_LIMIT}
    )

    assert response.status_code == 200
    assert len(response.json()["results"]) == 56


def test_a_limit_past_the_maximum_is_rejected(client: TestClient, workspace: str) -> None:
    """The route still bounds one read, so a limit past the maximum is a validation error."""
    sign_in(client, OWNER)

    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget", "limit": SEARCH_MAX_LIMIT + 1})

    assert response.status_code == 422


def test_two_terms_intersect(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """Ranking is an intersection, so an issue missing one term is not a hit."""
    sign_in(issues_client, OWNER)
    both = seed_issue(issues_client, workspace, title="Widget pipeline repair")
    one = seed_issue(issues_client, workspace, title="Widget polishing")
    index_issue(repositories, workspace, TEAM, both)
    index_issue(repositories, workspace, TEAM, one)

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget pipeline"})

    assert [row["issue_id"] for row in response.json()["results"]] == [both["id"]]


def test_a_short_query_matches_nothing_rather_than_everything(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """Terms below the minimum length are not indexed, so they cannot be searched."""
    sign_in(client, OWNER)

    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "the a of"})

    assert response.status_code == 422
    assert response.json()["error_code"] == "QUERY_TOO_SHORT"


def test_a_query_shorter_than_the_minimum_is_rejected_by_validation(client: TestClient, workspace: str) -> None:
    """One character is below the route's own floor, before any tokenizing."""
    sign_in(client, OWNER)

    assert client.get(f"/api/workspaces/{workspace}/search", params={"q": "a"}).status_code == 422


def test_an_issue_key_resolves_exactly(
    client: TestClient, issues_client: TestClient, workspace: str, statuses: Any
) -> None:
    """Typing a key is meant to be exact, so it never touches a posting list."""
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Anything at all")

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": issue["key"]})

    assert response.status_code == 200
    assert [row["issue_id"] for row in response.json()["results"]] == [issue["id"]]


def test_an_issue_key_resolves_however_it_was_typed(
    client: TestClient, issues_client: TestClient, workspace: str, statuses: Any
) -> None:
    """Case is not something a caller should have to get right."""
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Anything at all")

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": issue["key"].lower()})

    assert [row["issue_id"] for row in response.json()["results"]] == [issue["id"]]


def test_a_key_that_names_no_issue_is_empty(client: TestClient, workspace: str, statuses: Any) -> None:
    """A well formed key for a missing issue is no hits, not an error."""
    sign_in(client, OWNER)

    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "ABC-9999"})

    assert response.status_code == 200
    assert response.json()["results"] == []


@pytest.mark.parametrize("digits", ["1" * 10, "1" * 39])
def test_a_key_with_an_impossible_number_is_empty(
    client: TestClient, workspace: str, statuses: Any, digits: str
) -> None:
    """A number no issue could have is no hits, not an error."""
    sign_in(client, OWNER)

    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": f"ABC-{digits}"})

    assert response.status_code == 200
    assert response.json()["results"] == []


def index_source_key(repositories: Any, workspace: str, team_id: str, issue: "dict[str, Any]", ref: str) -> None:
    """Post one issue under the source key term the search consumer derives from `external_ref`."""
    term = ref_term(ref)
    assert term is not None
    repositories.search_index.apply(workspace, team_id, issue["id"], appeared={term}, departed=set())


def test_the_source_key_of_an_imported_issue_finds_it(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """The key an issue had before import still finds it, however it is typed."""
    sign_in(issues_client, OWNER)
    imported = seed_issue(issues_client, workspace, title="Fix login")
    other = seed_issue(issues_client, workspace, title="Fix logout")
    index_source_key(repositories, workspace, TEAM, imported, "PROJ-12")
    index_source_key(repositories, workspace, TEAM, other, "PROJ-120")

    sign_in(client, OWNER)
    for query in ("PROJ-12", "proj-12"):
        response = client.get(f"/api/workspaces/{workspace}/search", params={"q": query})
        assert response.status_code == 200
        assert [row["issue_id"] for row in response.json()["results"]] == [imported["id"]]


def test_a_source_key_that_is_not_shaped_like_a_key_still_finds_the_issue(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """A source reference with other punctuation is matched whole rather than refused as too short."""
    sign_in(issues_client, OWNER)
    imported = seed_issue(issues_client, workspace, title="Anything at all")
    index_source_key(repositories, workspace, TEAM, imported, "gh#42")

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "GH#42"})

    assert response.status_code == 200
    assert [row["issue_id"] for row in response.json()["results"]] == [imported["id"]]


def test_a_key_and_a_source_key_both_answer_once_each(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """When a key names one issue and is another's source key, both are hits, the exact key first."""
    sign_in(issues_client, OWNER)
    native = seed_issue(issues_client, workspace, title="Made here")
    imported = seed_issue(issues_client, workspace, title="Brought over")
    index_source_key(repositories, workspace, TEAM, imported, native["key"])

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": native["key"]})

    assert [row["issue_id"] for row in response.json()["results"]] == [native["id"], imported["id"]]


def test_a_guest_cannot_find_a_source_key_outside_their_teams(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """The source key lookup fans out over visible teams only."""
    sign_in(issues_client, OWNER)
    hidden = seed_issue(issues_client, workspace, title="Hidden import", team_id=OTHER_TEAM)
    index_source_key(repositories, workspace, OTHER_TEAM, hidden, "PROJ-7")

    sign_in(client, GUEST)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "PROJ-7"})

    assert response.status_code == 200
    assert response.json()["results"] == []


def test_the_source_key_term_is_posted_with_the_text_terms() -> None:
    """The consumer's term sets carry the source key, so it is posted and unposted with the rest."""
    image = {"key": "ABC-1", "title": "Fix login", "body": "", "external_ref": "PROJ-12"}

    assert "ref:proj-12" in issue_terms(image)
    assert "ref:proj-12" in legacy_terms(image)
    assert not any(term.startswith("ref:") for term in issue_terms({**image, "external_ref": None}))
    assert "#" not in (ref_term("gh#42") or "#")


def test_only_a_punctuated_single_token_is_looked_up_as_a_source_key() -> None:
    """Words and phrases keep to the term index."""
    assert source_ref_term("PROJ-12") == "ref:proj-12"
    assert source_ref_term("widget") is None
    assert source_ref_term("fix the login") is None
    assert source_ref_term("---") is None


def test_a_guest_does_not_see_hits_from_a_team_they_are_outside(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """The fan-out covers only visible teams, so the row is never read."""
    sign_in(issues_client, OWNER)
    hidden = seed_issue(issues_client, workspace, title="Secret widget plans", team_id=OTHER_TEAM)
    visible = seed_issue(issues_client, workspace, title="Public widget notes", team_id=TEAM)
    index_issue(repositories, workspace, OTHER_TEAM, hidden)
    index_issue(repositories, workspace, TEAM, visible)

    sign_in(client, GUEST)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget"})

    assert [row["issue_id"] for row in response.json()["results"]] == [visible["id"]]


def test_a_guest_searching_a_team_they_are_outside_is_not_found(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """Naming an invisible team is a 404, so an empty result reveals nothing."""
    sign_in(client, GUEST)

    response = client.get(
        f"/api/workspaces/{workspace}/search",
        params={"q": "widget", "team_id": OTHER_TEAM},
    )

    assert response.status_code == 404


def test_a_guest_cannot_resolve_a_key_outside_their_teams(
    client: TestClient, issues_client: TestClient, workspace: str, statuses: Any
) -> None:
    """The key lookup runs over visible teams only, like the term search."""
    sign_in(issues_client, OWNER)
    hidden = seed_issue(issues_client, workspace, title="Hidden", team_id=OTHER_TEAM)

    sign_in(client, GUEST)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": hidden["key"]})

    assert response.status_code == 200
    assert response.json()["results"] == []


def _move(issues_client: TestClient, workspace: str, issue_id: str, team_id: str) -> "dict[str, Any]":
    """Move one issue to another team through the issues route, answering it as it now stands."""
    response = issues_client.post(f"/api/workspaces/{workspace}/issues/{issue_id}/move", json={"team_id": team_id})
    assert response.status_code == 200, response.text
    return response.json()


def test_the_key_an_issue_held_before_a_move_still_finds_it(
    client: TestClient, issues_client: TestClient, workspace: str, statuses: Any
) -> None:
    """An old key typed into search answers the issue under its new key."""
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Wandering")
    moved = _move(issues_client, workspace, issue["id"], OTHER_TEAM)
    assert moved["key"] != issue["key"]

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": issue["key"]})

    assert response.status_code == 200
    [hit] = response.json()["results"]
    assert hit["issue_id"] == issue["id"]


def test_an_old_key_of_an_issue_moved_out_of_sight_finds_nothing(
    client: TestClient, issues_client: TestClient, workspace: str, statuses: Any
) -> None:
    """A guest who can see the old team but not the new one gets no hit."""
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Leaving")
    _move(issues_client, workspace, issue["id"], OTHER_TEAM)

    sign_in(client, GUEST)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": issue["key"]})

    assert response.status_code == 200
    assert response.json()["results"] == []


def test_a_non_member_cannot_search(client: TestClient, workspace: str) -> None:
    """Fail closed: no workspace membership is a 404."""
    sign_in(client, "01JB000000000000000000OUTS")

    assert client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget"}).status_code == 404


def test_the_limit_caps_the_results(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """Search is not paged, so it caps and says so rather than handing out a cursor."""
    sign_in(issues_client, OWNER)
    for index in range(4):
        issue = seed_issue(issues_client, workspace, title=f"Widget number {index}")
        index_issue(repositories, workspace, TEAM, issue)

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget", "limit": 2})

    assert len(response.json()["results"]) == 2


def test_a_hit_carries_the_fields_the_contract_fixes(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """A result renders without a second read, so it carries what a row needs."""
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Widget overhaul")
    index_issue(repositories, workspace, TEAM, issue)

    sign_in(client, OWNER)
    hit = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget"}).json()["results"][0]

    assert hit["issue_id"] == issue["id"]
    assert hit["key"] == issue["key"]
    assert hit["title"] == "Widget overhaul"
    assert hit["team_id"] == TEAM
    assert hit["score"] >= 1


def test_the_merge_join_keeps_only_ids_in_every_stream() -> None:
    """The intersection of descending streams, still descending."""
    streams = [iter(["09", "07", "05", "03", "01"]), iter(["08", "07", "04", "03"]), iter(["07", "06", "03", "02"])]

    assert list(intersect_descending(streams)) == ["07", "03"]


def test_the_merge_join_stops_reading_when_the_caller_stops() -> None:
    """Taking the first match leaves the rest of every stream unread."""
    consumed: list[str] = []

    def stream(ids: list[str]) -> Iterator[str]:
        for issue_id in ids:
            consumed.append(issue_id)
            yield issue_id

    matches = intersect_descending([stream(["05", "04", "03", "02", "01"]), stream(["05", "04", "03", "02"])])

    assert next(matches) == "05"
    assert consumed == ["05", "05"]


def test_the_merge_join_of_nothing_is_empty() -> None:
    """No terms or an exhausted stream yield no match."""
    assert list(intersect_descending([])) == []
    assert list(intersect_descending([iter(["01"]), iter([])])) == []


def test_only_the_limit_is_fetched(
    client: TestClient,
    issues_client: TestClient,
    workspace: str,
    repositories: Any,
    statuses: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Many matches cost one fetch of `limit` issues, the most recently created ones."""
    sign_in(issues_client, OWNER)
    seeded = []
    for index in range(6):
        issue = seed_issue(issues_client, workspace, title=f"Widget number {index}")
        index_issue(repositories, workspace, TEAM, issue)
        seeded.append(issue["id"])
    fetched: list[list[str]] = []
    get_many = IssueRepository.get_many

    def counting(self: IssueRepository, workspace_id: str, issue_ids: list[str]) -> Any:
        fetched.append(list(issue_ids))
        return get_many(self, workspace_id, issue_ids)

    monkeypatch.setattr(IssueRepository, "get_many", counting)

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget", "limit": 2})

    assert sorted(fetched[0]) == sorted(seeded)[-2:]
    assert sum(len(batch) for batch in fetched) == 2
    assert {row["issue_id"] for row in response.json()["results"]} == set(sorted(seeded)[-2:])


def test_results_are_ordered_by_recency_of_update(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """Within the page, the most recently updated hit comes first as before."""
    sign_in(issues_client, OWNER)
    first = seed_issue(issues_client, workspace, title="Widget first")
    second = seed_issue(issues_client, workspace, title="Widget second")
    index_issue(repositories, workspace, TEAM, first)
    index_issue(repositories, workspace, TEAM, second)
    stored = repositories.issues.get_many(workspace, [first["id"]])[first["id"]]
    repositories.issues.replace(stored.model_copy(update={"updated_at": "2999-01-01T00:00:00+00:00"}))

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget"})

    assert [row["issue_id"] for row in response.json()["results"]] == [first["id"], second["id"]]


def test_a_stale_posting_is_skipped_and_replaced(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """A posting for a gone issue does not cost the caller a result slot."""
    sign_in(issues_client, OWNER)
    older = seed_issue(issues_client, workspace, title="Widget older")
    index_issue(repositories, workspace, TEAM, older)
    repositories.search_index.add(workspace, TEAM, "widget", "7ZZZZZZZZZZZZZZZZZZZZZZZZZ")

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget", "limit": 1})

    assert [row["issue_id"] for row in response.json()["results"]] == [older["id"]]


def test_matches_merge_across_teams(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """Without a team filter, every visible team's matches are merged."""
    sign_in(issues_client, OWNER)
    here = seed_issue(issues_client, workspace, title="Widget here", team_id=TEAM)
    there = seed_issue(issues_client, workspace, title="Widget there", team_id=OTHER_TEAM)
    index_issue(repositories, workspace, TEAM, here)
    index_issue(repositories, workspace, OTHER_TEAM, there)

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget"})

    assert {row["issue_id"] for row in response.json()["results"]} == {here["id"], there["id"]}
    assert all(row["score"] == 1 for row in response.json()["results"])


def test_a_stopword_query_is_too_short(client: TestClient, workspace: str, statuses: Any) -> None:
    """A query of stopwords alone has no term to search for."""
    sign_in(client, OWNER)

    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "that the of"})

    assert response.status_code == 422
    assert response.json()["error_code"] == "QUERY_TOO_SHORT"


def _search(client: TestClient, workspace: str, q: str) -> list[str]:
    """The issue ids one query returns, newest first."""
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": q})
    assert response.status_code == 200, response.text
    return [row["issue_id"] for row in response.json()["results"]]


def test_two_and_three_letter_words_find_their_issues(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """Short words such as UI and CSV are searchable, and still match only whole words."""
    sign_in(issues_client, OWNER)
    ui = seed_issue(issues_client, workspace, title="Polish the UI of the board")
    csv = seed_issue(issues_client, workspace, title="Export issues to CSV")
    neither = seed_issue(issues_client, workspace, title="Quick build fixes")
    for issue in (ui, csv, neither):
        index_issue(repositories, workspace, TEAM, issue)

    sign_in(client, OWNER)

    assert _search(client, workspace, "UI") == [ui["id"]]
    assert _search(client, workspace, "csv") == [csv["id"]]
    assert _search(client, workspace, "export csv") == [csv["id"]]


def test_the_last_word_matches_as_a_prefix(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """Typing part of the last word finds the issues whose words it starts."""
    sign_in(issues_client, OWNER)
    notifications = seed_issue(issues_client, workspace, title="Notifications arrive twice")
    notify = seed_issue(issues_client, workspace, title="Notify the assignee on mention")
    other = seed_issue(issues_client, workspace, title="Nothing to see here")
    for issue in (notifications, notify, other):
        index_issue(repositories, workspace, TEAM, issue)

    sign_in(client, OWNER)

    assert set(_search(client, workspace, "notif")) == {notifications["id"], notify["id"]}
    assert _search(client, workspace, "notifi") == [notifications["id"]]
    assert _search(client, workspace, "assignee noti") == [notify["id"]]


def test_only_the_last_word_is_a_prefix(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """Earlier words must match whole, so a partial first word finds nothing."""
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Notifications arrive twice")
    index_issue(repositories, workspace, TEAM, issue)

    sign_in(client, OWNER)

    assert _search(client, workspace, "notif twice") == []
    assert _search(client, workspace, "notifications twi") == [issue["id"]]


def test_a_prefix_longer_than_the_posted_prefixes_is_checked_against_the_text(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """Prefixes are posted to six characters, so a longer one is confirmed on the issue itself."""
    sign_in(issues_client, OWNER)
    wanted = seed_issue(issues_client, workspace, title="Notifications arrive twice")
    sibling = seed_issue(issues_client, workspace, title="Notifier crashes on start")
    for issue in (wanted, sibling):
        index_issue(repositories, workspace, TEAM, issue)

    sign_in(client, OWNER)

    assert set(_search(client, workspace, "notifi")) == {wanted["id"], sibling["id"]}
    assert _search(client, workspace, "notifica") == [wanted["id"]]
    assert _search(client, workspace, "notifier") == [sibling["id"]]


def test_parsing_keeps_the_last_word_as_a_prefix() -> None:
    """The last word of three or more characters is the prefix, and stopwords leave the whole words."""
    query = parse_query("Export the CSV notif")

    assert query.words == frozenset({"export", "csv"})
    assert query.prefix == "notif"
    assert query.clauses() == [["csv"], ["export"], ["notif", "p:notif"]]
    assert parse_query("export ui").words == frozenset({"export", "ui"})
    assert parse_query("export ui").prefix is None
    assert parse_query("the").clauses() == [["p:the"]]
    assert not parse_query("a of")


def test_a_fixture_workspace_stays_under_the_index_caps(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """Prefixes grow the index by a bounded amount: every issue stays under its word and prefix caps.

    The recorded growth is the ratio of all postings to whole-word postings over
    a workspace of ordinary issues, which keeps an eye on write amplification.
    """
    sign_in(issues_client, OWNER)
    titles = [
        "Notifications arrive twice for the same mention",
        "Export issues to CSV from the board",
        "Polish the UI of the command palette",
        "Search short words and word prefixes",
        "Keyboard shortcuts follow the documented layout",
        "Cycle burndown chart misses weekend days",
    ]
    long_body = " ".join(f"term{index:04d}" for index in range(TERM_CAP * 2))
    word_rows = 0
    prefix_rows = 0
    for index, title in enumerate(titles):
        extra = {"body": long_body} if index == 0 else {}
        issue = seed_issue(issues_client, workspace, title=title, **extra)
        terms = issue_terms(issue)
        prefixes = {term for term in terms if term.startswith(PREFIX_MARK)}
        assert len(terms - prefixes) <= TERM_CAP + 1
        assert len(prefixes) <= PREFIX_CAP
        word_rows += len(terms - prefixes)
        prefix_rows += len(prefixes)
        index_issue(repositories, workspace, TEAM, issue)

    held = repositories.search_index._repository.query(Key("ws_team").eq(f"{workspace}#{TEAM}"), limit=5000)
    growth = (word_rows + prefix_rows) / word_rows
    print(f"search index rows: words={word_rows} prefixes={prefix_rows} growth={growth:.2f}")
    assert len(held.items) == word_rows + prefix_rows
    assert len(held.items) <= len(titles) * (TERM_CAP + PREFIX_CAP + 1)
    assert prefix_rows <= len(titles) * PREFIX_CAP
    sign_in(client, OWNER)
    assert len(_search(client, workspace, "term0007")) == 1


def test_a_deleted_issue_is_not_a_hit(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """A trashed issue drops out even before the consumer clears its postings."""
    sign_in(issues_client, OWNER)
    doomed = seed_issue(issues_client, workspace, title="Repair the widget pipeline")
    kept = seed_issue(issues_client, workspace, title="Widget polishing")
    index_issue(repositories, workspace, TEAM, doomed)
    index_issue(repositories, workspace, TEAM, kept)
    assert issues_client.delete(f"/api/workspaces/{workspace}/issues/{doomed['id']}").status_code == 204

    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget"})

    assert [row["issue_id"] for row in response.json()["results"]] == [kept["id"]]
