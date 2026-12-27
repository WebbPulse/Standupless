"""The search consumer: keeps the term projection matching the issues table.

The property worth holding is that it writes a difference rather than a rewrite, so
editing one word of a long body costs two rows, and that replaying a record
converges on the same postings, because a term is a row whose whole content is its
key and a delete tolerates absence.
"""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from boto3.dynamodb.conditions import Key
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webbpulse.http import LAMBDA_CONTEXT_HEADER, REQUEST_CONTEXT_HEADER

from app.common.db.dynamo.comments import build_comment
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.search_index import (
    DOCUMENT_COMMENTS,
    MIN_TERM_LENGTH,
    MOVES,
    PLANNING,
    PREFIX_CAP,
    PREFIX_MARK,
    STOPWORDS,
    TERM_CAP,
    comment_doc,
    comment_term,
    comment_terms,
    issue_terms,
    legacy_terms,
    ranked_terms,
    tokenize,
)
from app.common.stream_deadline import RESERVE_SECONDS
from app.domains.views.consumers.search import build_router, handle_batch, handle_record
from tests.domains.helpers import OWNER, sign_in
from tests.domains.views.conftest import OTHER_TEAM, TEAM, WORKSPACE, seed_issue

ISSUE = "01JB0000000000000000ISSUE1"
THIRD_TEAM = "01JB000000000000000000PRJ3"


def _image(**attributes: str) -> "dict[str, Any]":
    """One stream image in DynamoDB's wire encoding, strings throughout."""
    return {name: {"S": value} for name, value in attributes.items()}


def _record(
    event_name: str,
    new: "dict[str, Any] | None" = None,
    old: "dict[str, Any] | None" = None,
    event_id: str = "1",
    sequence_number: str = "100",
) -> "dict[str, Any]":
    """One stream record shaped the way Lambda delivers it."""
    dynamodb: "dict[str, Any]" = {"SequenceNumber": sequence_number}
    if new is not None:
        dynamodb["NewImage"] = new
    if old is not None:
        dynamodb["OldImage"] = old
    return {"eventName": event_name, "eventID": event_id, "dynamodb": dynamodb}


def postings(repositories: Any, term: str) -> list[str]:
    """Which issues one term currently points at."""
    return repositories.search_index.postings(WORKSPACE, TEAM, term)


def held_terms(repositories: Any) -> list[str]:
    """Every term the team's partition holds, prefix terms included."""
    held = repositories.search_index._repository.query(Key("ws_team").eq(f"{WORKSPACE}#{TEAM}"), limit=1000)
    return [str(item["term_doc"]).split("#", 1)[0] for item in held.items]


def word_terms(terms: Any) -> list[str]:
    """The whole-word terms among some terms, prefix terms left out."""
    return [term for term in terms if not term.startswith(PREFIX_MARK)]


def test_tokenizing_drops_terms_below_the_minimum() -> None:
    """Single characters are not indexed, so they cannot be searched for."""
    terms = tokenize("the widget is a pipeline")

    assert "widget" in terms
    assert "pipeline" in terms
    assert all(len(term) >= MIN_TERM_LENGTH for term in terms)


def test_two_and_three_letter_words_are_indexed() -> None:
    """Words such as UI, CSV and MCP are what people search for, so they are terms."""
    assert tokenize("UI export to CSV over MCP") == {"ui", "export", "csv", "over", "mcp"}


def test_tokenizing_folds_case_and_punctuation() -> None:
    """One spelling per term, so a query does not have to match the typing."""
    assert tokenize("Widget-Pipeline!") == tokenize("widget pipeline")


def test_an_insert_indexes_every_term(dynamo_tables: None, repositories: Any) -> None:
    """A new issue becomes one posting per term it carries."""
    handle_record(
        repositories,
        _record(
            "INSERT",
            new=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget"),
        ),
    )

    assert postings(repositories, "repair") == [ISSUE]
    assert postings(repositories, "widget") == [ISSUE]
    assert postings(repositories, "p:repai") == [ISSUE]
    assert postings(repositories, "p:wid") == [ISSUE]


def test_prefixes_run_from_three_characters_to_the_cap_and_stop_short_of_the_word() -> None:
    """A word posts its leading three to six characters, never itself again and never past six."""
    terms = issue_terms({"title": "Notifications for CSV"})

    assert {"notifications", "csv"} <= terms
    assert {"p:not", "p:noti", "p:notif", "p:notifi"} <= terms
    assert "p:notific" not in terms
    assert "p:csv" not in terms
    assert not any(term.startswith("p:fo") for term in terms)


def test_an_edit_writes_only_the_difference(dynamo_tables: None, repositories: Any) -> None:
    """A term that survives an edit is not rewritten, and a departed one goes."""
    handle_record(
        repositories,
        _record(
            "INSERT",
            new=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget"),
        ),
    )

    handle_record(
        repositories,
        _record(
            "MODIFY",
            new=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Replace the widget"),
            old=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget"),
        ),
    )

    assert postings(repositories, "repair") == []
    assert postings(repositories, "replace") == [ISSUE]
    assert postings(repositories, "widget") == [ISSUE]
    assert postings(repositories, "p:repai") == []
    assert postings(repositories, "p:repla") == [ISSUE]
    assert postings(repositories, "p:rep") == [ISSUE]


def test_a_remove_clears_every_term(dynamo_tables: None, repositories: Any) -> None:
    """A deleted issue that stayed findable would be worse than an unindexed one."""
    image = _image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget")
    handle_record(repositories, _record("INSERT", new=image))

    handle_record(repositories, _record("REMOVE", old=image))

    assert postings(repositories, "repair") == []
    assert postings(repositories, "widget") == []
    assert held_terms(repositories) == []


def test_replaying_a_record_converges(dynamo_tables: None, repositories: Any) -> None:
    """The idempotence the partial batch retry rests on."""
    record = _record(
        "INSERT",
        new=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget"),
    )

    handle_record(repositories, record)
    handle_record(repositories, record)

    assert postings(repositories, "widget") == [ISSUE]


def test_an_edit_that_changes_no_term_writes_nothing(dynamo_tables: None, repositories: Any) -> None:
    """Changing a field the index does not carry costs no write."""
    handle_record(
        repositories,
        _record(
            "INSERT",
            new=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget"),
        ),
    )

    handle_record(
        repositories,
        _record(
            "MODIFY",
            new=_image(
                workspace_id=WORKSPACE,
                team_id=TEAM,
                issue_id=ISSUE,
                title="Repair the widget",
                priority="high",
            ),
            old=_image(
                workspace_id=WORKSPACE,
                team_id=TEAM,
                issue_id=ISSUE,
                title="Repair the widget",
                priority="low",
            ),
        ),
    )

    assert postings(repositories, "widget") == [ISSUE]


def test_the_body_is_indexed_too(dynamo_tables: None, repositories: Any) -> None:
    """Searching only titles would miss most of what an issue says."""
    handle_record(
        repositories,
        _record(
            "INSERT",
            new=_image(
                workspace_id=WORKSPACE,
                team_id=TEAM,
                issue_id=ISSUE,
                title="Short",
                body="The pipeline needs replacing entirely",
            ),
        ),
    )

    assert postings(repositories, "pipeline") == [ISSUE]


def test_a_record_missing_its_identity_is_skipped(dynamo_tables: None, repositories: Any) -> None:
    """A record with no team cannot be filed, so it is dropped rather than raising."""
    handle_record(repositories, _record("INSERT", new=_image(workspace_id=WORKSPACE, title="Orphan widget")))

    assert postings(repositories, "widget") == []


def test_two_issues_share_a_term(dynamo_tables: None, repositories: Any) -> None:
    """A posting list is a list, which is what makes an intersection meaningful."""
    other = "01JB0000000000000000ISSUE2"
    handle_record(
        repositories,
        _record("INSERT", new=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="A widget")),
    )
    handle_record(
        repositories,
        _record(
            "INSERT",
            new=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=other, title="Another widget"),
        ),
    )

    assert sorted(postings(repositories, "widget")) == sorted([ISSUE, other])


def test_the_events_route_answers_a_stream_batch(dynamo_tables: None, repositories: Any) -> None:
    """The mounted route takes a batch and answers the failures envelope."""
    app = FastAPI()
    app.include_router(build_router(repositories))
    with TestClient(app) as consumer:
        response = consumer.post(
            "/events",
            json={
                "Records": [
                    _record(
                        "INSERT",
                        new=_image(
                            workspace_id=WORKSPACE,
                            team_id=TEAM,
                            issue_id=ISSUE,
                            title="Repair the widget",
                        ),
                    )
                ]
            },
        )

    assert response.status_code == 200
    assert response.json() == {"batchItemFailures": []}
    assert postings(repositories, "widget") == [ISSUE]


def test_the_events_route_refuses_a_gateway_request(dynamo_tables: None, repositories: Any) -> None:
    """A stream route reached through the API is a 404, not an invocation."""
    app = FastAPI()
    app.include_router(build_router(repositories))
    with TestClient(app) as consumer:
        response = consumer.post(
            "/events",
            json={"Records": []},
            headers={REQUEST_CONTEXT_HEADER: '{"http": {"method": "POST", "path": "/events"}}'},
        )

    assert response.status_code == 404


def test_a_failing_record_comes_back_as_a_batch_item_failure(
    dynamo_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One bad record is reported alone, so the rest of the batch is not replayed."""
    import app.domains.views.consumers.search as search

    def explode(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("dynamo is unhappy")

    monkeypatch.setattr(search, "issue_terms", explode)

    app = FastAPI()
    app.include_router(search.build_router(repositories))
    with TestClient(app, raise_server_exceptions=False) as consumer:
        response = consumer.post(
            "/events",
            json={
                "Records": [
                    _record(
                        "INSERT",
                        new=_image(
                            workspace_id=WORKSPACE,
                            team_id=TEAM,
                            issue_id=ISSUE,
                            title="Repair the widget",
                        ),
                        event_id="bad-1",
                        sequence_number="4100000000000000000001",
                    )
                ]
            },
        )

    assert response.status_code == 200
    assert response.json() == {"batchItemFailures": [{"itemIdentifier": "4100000000000000000001"}]}


def test_tokenizing_drops_stopwords() -> None:
    """Common words would post against most issues, so they are never terms."""
    terms = tokenize("this widget should work with that pipeline")

    assert terms == {"widget", "work", "pipeline"}
    assert not terms & STOPWORDS


def test_ranked_terms_keep_the_first_distinct_terms_in_order() -> None:
    """The cap keeps what appears first, so an earlier part wins over a later one."""
    assert ranked_terms("alpha bravo alpha", "charlie delta", cap=3) == {"alpha", "bravo", "charlie"}


def test_issue_terms_cap_the_term_set_and_keep_title_terms() -> None:
    """A long body cannot push the title out of the index."""
    body = " ".join(f"word{index:04d}" for index in range(TERM_CAP * 2))
    terms = issue_terms({"title": "Replace widget", "key": "ABCD-12", "body": body})

    assert len(word_terms(terms)) == TERM_CAP
    assert len(terms) - TERM_CAP <= PREFIX_CAP
    assert {"replace", "widget", "abcd", "p:repl", "p:wid"} <= terms


def test_legacy_terms_are_the_uncapped_superset() -> None:
    """The cleanup set covers everything an older indexer might have written."""
    image = {"title": "That widget", "body": " ".join(f"word{index:04d}" for index in range(TERM_CAP + 5))}

    assert set(word_terms(issue_terms(image))) < legacy_terms(image)
    assert "that" in legacy_terms(image)


def test_indexing_never_reads_the_index(
    dynamo_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Posting a term is a single put, with no count query before it."""

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the consumer queried the index")

    monkeypatch.setattr(repositories.search_index._repository, "query", refuse)
    monkeypatch.setattr(repositories.search_index._repository, "iter_query", refuse)

    handle_record(
        repositories,
        _record(
            "INSERT",
            new=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget"),
        ),
    )
    monkeypatch.undo()

    assert postings(repositories, "widget") == [ISSUE]


def test_a_long_issue_posts_at_most_the_cap(dynamo_tables: None, repositories: Any) -> None:
    """Two hundred distinct terms, title first, however long the body runs."""
    body = " ".join(f"word{index:04d}" for index in range(TERM_CAP * 2))
    handle_record(
        repositories,
        _record(
            "INSERT",
            new=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Replace widget", body=body),
        ),
    )

    held = held_terms(repositories)
    assert len(word_terms(held)) == TERM_CAP
    assert len(held) <= TERM_CAP + PREFIX_CAP
    assert postings(repositories, "widget") == [ISSUE]
    assert postings(repositories, f"word{TERM_CAP * 2 - 1:04d}") == []


def test_a_title_edit_that_pushes_a_body_term_past_the_cap_unposts_it(dynamo_tables: None, repositories: Any) -> None:
    """A term that falls out of the capped set is deleted, so the diff stays exact."""
    body = " ".join(f"word{index:04d}" for index in range(TERM_CAP))
    last = f"word{TERM_CAP - 1:04d}"
    before = _image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Widget", body=body)
    after = _image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Widget pipeline", body=body)
    handle_record(repositories, _record("INSERT", new=before))
    assert postings(repositories, last) == []
    assert postings(repositories, f"word{TERM_CAP - 2:04d}") == [ISSUE]

    handle_record(repositories, _record("MODIFY", new=after, old=before))

    assert postings(repositories, "pipeline") == [ISSUE]
    assert postings(repositories, f"word{TERM_CAP - 2:04d}") == []
    assert len(word_terms(held_terms(repositories))) == TERM_CAP


def test_an_edit_cleans_up_a_legacy_stopword_posting(dynamo_tables: None, repositories: Any) -> None:
    """A row written before stopwords existed goes once its word leaves the text."""
    old = _image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="That widget")
    new = _image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="The widget")
    repositories.search_index.add(WORKSPACE, TEAM, "that", ISSUE)
    repositories.search_index.add(WORKSPACE, TEAM, "widget", ISSUE)

    handle_record(repositories, _record("MODIFY", new=new, old=old))

    assert postings(repositories, "that") == []
    assert postings(repositories, "widget") == [ISSUE]


def test_a_remove_clears_legacy_postings_past_the_cap(dynamo_tables: None, repositories: Any) -> None:
    """A deleted issue leaves nothing behind, even rows the cap no longer writes."""
    body = " ".join(f"word{index:04d}" for index in range(TERM_CAP + 10))
    image = _image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="With widget", body=body)
    for term in tokenize("with widget", body) | {"with"}:
        repositories.search_index.add(WORKSPACE, TEAM, term, ISSUE)

    handle_record(repositories, _record("REMOVE", old=image))

    held = repositories.search_index._repository.query(Key("ws_team").eq(f"{WORKSPACE}#{TEAM}"), limit=1000)
    assert held.items == []


def test_a_team_change_moves_every_posting_to_the_new_team(dynamo_tables: None, repositories: Any) -> None:
    """Postings are partitioned by team, so a moved issue is found in its new team and not its old one."""
    other_team = "01JB000000000000000000PRJ9"
    before = _image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget")
    after = _image(workspace_id=WORKSPACE, team_id=other_team, issue_id=ISSUE, title="Repair the widget")
    handle_record(repositories, _record("INSERT", new=before))

    handle_record(repositories, _record("MODIFY", new=after, old=before))

    assert postings(repositories, "widget") == []
    assert repositories.search_index.postings(WORKSPACE, other_team, "widget") == [ISSUE]
    assert repositories.search_index.postings(WORKSPACE, other_team, "repair") == [ISSUE]


COMMENT = "01JB000000000000000000COMM1"


def _comment_image(body: str, team_id: str = TEAM) -> "dict[str, Any]":
    """One comment row as its stream image carries it."""
    return _image(workspace_id=WORKSPACE, team_id=team_id, issue_id=ISSUE, comment_id=COMMENT, body=body)


def test_a_new_comment_posts_its_terms_under_the_comment_prefix(dynamo_tables: None, repositories: Any) -> None:
    """Comment terms are kept apart from issue terms, so an issue search never answers a comment."""
    handle_record(repositories, _record("INSERT", new=_comment_image("Traced the widget fault")))

    assert postings(repositories, comment_term("widget")) == [comment_doc(COMMENT, ISSUE)]
    assert postings(repositories, "widget") == []


def test_a_comment_edit_writes_only_the_difference(dynamo_tables: None, repositories: Any) -> None:
    """An edited comment drops the words it lost and gains the ones it took."""
    handle_record(repositories, _record("INSERT", new=_comment_image("Traced the widget fault")))

    handle_record(
        repositories,
        _record("MODIFY", new=_comment_image("Traced the gadget fault"), old=_comment_image("Traced the widget fault")),
    )

    assert postings(repositories, comment_term("widget")) == []
    assert postings(repositories, comment_term("gadget")) == [comment_doc(COMMENT, ISSUE)]
    assert postings(repositories, comment_term("traced")) == [comment_doc(COMMENT, ISSUE)]


def test_a_removed_comment_clears_its_postings(dynamo_tables: None, repositories: Any) -> None:
    """A deleted comment can no longer be found."""
    image = _comment_image("Traced the widget fault")
    handle_record(repositories, _record("INSERT", new=image))

    handle_record(repositories, _record("REMOVE", old=image))

    assert postings(repositories, comment_term("widget")) == []
    assert postings(repositories, comment_term("traced")) == []


def _issue_row(repositories: Any, team_id: str) -> None:
    """Put the issue the comments hang off in the table, in one team."""
    repositories.issues.create(
        Issue(
            workspace_id=WORKSPACE,
            issue_id=ISSUE,
            team_id=team_id,
            key="ABC-1",
            number=1,
            title="Repair the widget",
            status_id="01JB00000000000000000STAT1",
            created_by=OWNER,
        )
    )


def test_a_comment_posts_under_its_issues_current_team(dynamo_tables: None, repositories: Any) -> None:
    """A comment row keeps the team it was written in, so the issue says where it lives now."""
    other_team = "01JB000000000000000000PRJ9"
    _issue_row(repositories, other_team)

    handle_record(repositories, _record("INSERT", new=_comment_image("Traced the gadget fault")))

    assert postings(repositories, comment_term("gadget")) == []
    assert repositories.search_index.postings(WORKSPACE, other_team, comment_term("gadget")) == [
        comment_doc(COMMENT, ISSUE)
    ]


def test_an_issue_move_refiles_its_comment_postings(dynamo_tables: None, repositories: Any) -> None:
    """A moved issue's comments are found in its new team and not its old one."""
    other_team = "01JB000000000000000000PRJ9"
    comment = repositories.comments.create(build_comment(WORKSPACE, ISSUE, TEAM, OWNER, "Traced the gadget fault"))
    repositories.search_index.apply(
        WORKSPACE,
        TEAM,
        comment_doc(comment.comment_id, ISSUE),
        appeared=comment_terms({"body": comment.body}),
        departed=set(),
    )
    before = _image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget")
    after = _image(workspace_id=WORKSPACE, team_id=other_team, issue_id=ISSUE, title="Repair the widget")

    handle_record(repositories, _record("MODIFY", new=after, old=before))

    assert postings(repositories, comment_term("gadget")) == []
    assert repositories.search_index.postings(WORKSPACE, other_team, comment_term("gadget")) == [
        comment_doc(comment.comment_id, ISSUE)
    ]


def test_a_move_into_the_trash_clears_every_term(dynamo_tables: None, repositories: Any) -> None:
    """A deleted issue leaves search at once, although its row stays for a restore."""
    image = _image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget")
    trashed = _image(
        workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget", deleted_at="2026-10-25"
    )
    handle_record(repositories, _record("INSERT", new=image))

    handle_record(repositories, _record("MODIFY", new=trashed, old=image))

    assert postings(repositories, "widget") == []
    assert held_terms(repositories) == []


def test_a_restore_indexes_the_issue_again(dynamo_tables: None, repositories: Any) -> None:
    """Out of the trash, the issue is findable as it was."""
    image = _image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget")
    trashed = _image(
        workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget", deleted_at="2026-10-25"
    )

    handle_record(repositories, _record("MODIFY", new=image, old=trashed))

    assert postings(repositories, "widget") == [ISSUE]


def test_purging_a_trashed_issue_writes_nothing(dynamo_tables: None, repositories: Any) -> None:
    """Its postings left with the delete, so the purge has nothing to remove or add."""
    trashed = _image(
        workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget", deleted_at="2026-10-25"
    )

    handle_record(repositories, _record("REMOVE", old=trashed))

    assert held_terms(repositories) == []


class _Countdown:
    """A deadline that expires on its `allowed + 1`th check."""

    def __init__(self, allowed: int) -> None:
        """Allow `allowed` checks to pass before every later one reports expired."""
        self._left = allowed

    def expired(self) -> bool:
        """Whether this check is past the allowance."""
        self._left -= 1
        return self._left < 0


def _issue_record(issue_id: str, title: str, sequence_number: str) -> "dict[str, Any]":
    """One INSERT record for an issue in the test team."""
    return _record(
        "INSERT",
        new=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=issue_id, title=title),
        event_id=f"event-{sequence_number}",
        sequence_number=sequence_number,
    )


def test_a_deadline_mid_batch_returns_only_the_unfinished_records(dynamo_tables: None, repositories: Any) -> None:
    """Records not started before the deadline come back for retry; finished ones are not redone."""
    records = [
        _issue_record("01ISSUEFIRST", "Repair the widget", "101"),
        _issue_record("01ISSUESECOND", "Polish the gadget", "102"),
        _issue_record("01ISSUETHIRD", "Sand the gizmo", "103"),
    ]

    envelope = handle_batch(repositories, {"Records": records}, _Countdown(1))

    assert envelope == {"batchItemFailures": [{"itemIdentifier": "102"}, {"itemIdentifier": "103"}]}
    assert postings(repositories, "widget") == ["01ISSUEFIRST"]
    assert postings(repositories, "gadget") == []
    assert postings(repositories, "gizmo") == []


def test_a_batch_inside_its_deadline_reports_nothing(dynamo_tables: None, repositories: Any) -> None:
    """With time to spare every record is handled and none is returned."""
    records = [
        _issue_record("01ISSUEFIRST", "Repair the widget", "101"),
        _issue_record("01ISSUESECOND", "Polish the gadget", "102"),
    ]

    envelope = handle_batch(repositories, {"Records": records}, _Countdown(10))

    assert envelope == {"batchItemFailures": []}
    assert postings(repositories, "gadget") == ["01ISSUESECOND"]


def _seed_moving_comments(repositories: Any, *words: str, issue_id: str = ISSUE) -> list[str]:
    """Post one comment per word on an issue under the old team, returning their posting ids in order."""
    docs: list[str] = []
    for index, word in enumerate(words):
        built = build_comment(WORKSPACE, issue_id, TEAM, OWNER, f"Traced the {word} fault")
        comment = repositories.comments.create(built.model_copy(update={"comment_id": f"01COMMENT{index}"}))
        doc = comment_doc(comment.comment_id, issue_id)
        repositories.search_index.apply(
            WORKSPACE, TEAM, doc, appeared=comment_terms({"body": comment.body}), departed=set()
        )
        docs.append(doc)
    return docs


def _move_event(
    old_team: str = TEAM, new_team: str = OTHER_TEAM, sequence_number: str = "101", issue_id: str = ISSUE
) -> "dict[str, Any]":
    """A batch whose one record moves an issue between two teams."""
    before = _image(workspace_id=WORKSPACE, team_id=old_team, issue_id=issue_id, title="Repair the widget")
    after = _image(workspace_id=WORKSPACE, team_id=new_team, issue_id=issue_id, title="Repair the widget")
    return {"Records": [_record("MODIFY", new=after, old=before, sequence_number=sequence_number)]}


def _table_rows(repositories: Any) -> list[tuple[str, str]]:
    """Every row of the search table as its partition and sort key."""
    return [
        (str(item["ws_team"]), str(item["term_doc"]))
        for item in repositories.search_index._repository.table.scan()["Items"]
    ]


def test_a_team_move_cut_off_by_the_deadline_is_finished_by_its_retry(dynamo_tables: None, repositories: Any) -> None:
    """A move whose deadline runs out after the first comment comes back, and its retry moves the rest."""
    docs = _seed_moving_comments(repositories, "gadget", "gizmo", "sprocket")
    event = _move_event()

    cut_off = handle_batch(repositories, event, _Countdown(2))

    assert cut_off == {"batchItemFailures": [{"itemIdentifier": "101"}]}
    assert repositories.search_index.postings(WORKSPACE, OTHER_TEAM, comment_term("gadget")) == [docs[0]]
    assert postings(repositories, comment_term("gizmo")) == [docs[1]]
    assert postings(repositories, comment_term("sprocket")) == [docs[2]]

    retried = handle_batch(repositories, event, _Countdown(10))

    assert retried == {"batchItemFailures": []}
    wanted = {(f"{WORKSPACE}#{OTHER_TEAM}", f"{term}#{ISSUE}") for term in issue_terms({"title": "Repair the widget"})}
    for doc, word in zip(docs, ("gadget", "gizmo", "sprocket"), strict=True):
        terms = comment_terms({"body": f"Traced the {word} fault"})
        wanted |= {(f"{WORKSPACE}#{OTHER_TEAM}", f"{term}#{doc}") for term in terms}
    assert sorted(_table_rows(repositories)) == sorted(wanted)


def test_a_team_move_longer_than_one_deadline_advances_on_every_retry(dynamo_tables: None, repositories: Any) -> None:
    """Each retry resumes after the last comment moved, so a move needing several invocations still ends."""
    _seed_moving_comments(repositories, "gadget", "gizmo", "sprocket")
    event = _move_event()

    envelopes = [handle_batch(repositories, event, _Countdown(2)) for _ in range(3)]

    returned = {"batchItemFailures": [{"itemIdentifier": "101"}]}
    assert envelopes == [returned, returned, {"batchItemFailures": []}]
    assert {partition for partition, _ in _table_rows(repositories)} == {f"{WORKSPACE}#{OTHER_TEAM}"}


@pytest.mark.parametrize("next_team", [THIRD_TEAM, TEAM], ids=["on-to-a-third-team", "back-to-the-first-team"])
@pytest.mark.parametrize("first_move_retried", [True, False], ids=["first-retried", "first-dropped"])
def test_a_later_move_never_resumes_from_an_earlier_moves_progress(
    dynamo_tables: None, repositories: Any, next_team: str, first_move_retried: bool
) -> None:
    """The next move refiles every comment, whether or not the cut-off one was ever finished."""
    words = ("gadget", "gizmo", "sprocket")
    docs = _seed_moving_comments(repositories, *words)
    first = _move_event()
    assert handle_batch(repositories, first, _Countdown(2)) == {"batchItemFailures": [{"itemIdentifier": "101"}]}
    second = _move_event(OTHER_TEAM, next_team, "102")
    records = [*first["Records"], *second["Records"]] if first_move_retried else second["Records"]

    assert handle_batch(repositories, {"Records": records}, _Countdown(20)) == {"batchItemFailures": []}

    rows = set(_table_rows(repositories))
    for doc, word in zip(docs, words, strict=True):
        for term in comment_terms({"body": f"Traced the {word} fault"}):
            assert (f"{WORKSPACE}#{next_team}", f"{term}#{doc}") in rows
    assert f"{WORKSPACE}#{OTHER_TEAM}" not in {partition for partition, _ in rows}
    if first_move_retried:
        assert {partition for partition, _ in rows} == {f"{WORKSPACE}#{next_team}"}


def test_moves_sharing_a_record_id_keep_separate_progress(dynamo_tables: None, repositories: Any) -> None:
    """The teams are part of the progress key, so it does not rest on the record id alone."""
    docs = _seed_moving_comments(repositories, "gadget", "gizmo")
    handle_batch(repositories, _move_event(), _Countdown(2))

    handle_batch(repositories, _move_event(OTHER_TEAM, THIRD_TEAM), _Countdown(20))

    assert repositories.search_index.postings(WORKSPACE, THIRD_TEAM, comment_term("gadget")) == [docs[0]]
    assert repositories.search_index.postings(WORKSPACE, THIRD_TEAM, comment_term("gizmo")) == [docs[1]]


def test_search_never_returns_a_moves_progress(
    client: TestClient, issues_client: TestClient, workspace: str, statuses: Any, repositories: Any
) -> None:
    """A saved progress row sits in its own workspace's slot, which neither search nor its posting read reaches."""
    sign_in(issues_client, OWNER)
    issue_id = seed_issue(issues_client, workspace, title="Repair the widget")["id"]
    _seed_moving_comments(repositories, "gadget", "gizmo", issue_id=issue_id)
    handle_batch(repositories, _move_event(issue_id=issue_id), _Countdown(2))
    index = repositories.search_index
    saved = [row for row in _table_rows(repositories) if row[0].endswith(f"#{MOVES}")]
    assert saved == [(f"{workspace}#{MOVES}", f"{issue_id}#{TEAM}#{OTHER_TEAM}#101")]
    assert len(list(index.iter_postings(workspace, MOVES, issue_id))) == 1

    for team_id in (TEAM, OTHER_TEAM, PLANNING, DOCUMENT_COMMENTS):
        assert list(index.iter_postings(workspace, team_id, issue_id)) == []
    assert list(index.iter_postings("01JB0000000000000000OTHERW", MOVES, issue_id)) == []

    sign_in(client, OWNER)
    url = f"/api/workspaces/{workspace}/search"
    found = client.get(url, params={"q": "widget", "type": "issues"})
    assert [hit["issue_id"] for hit in found.json()["results"]] == [issue_id]
    for query in (issue_id, MOVES, "01COMMENT0"):
        response = client.get(url, params={"q": query})
        assert response.status_code == 200
        assert response.json()["results"] == []
    assert client.get(url, params={"q": issue_id, "team_id": MOVES}).status_code == 404


def test_the_events_route_honours_the_lambda_deadline_header(dynamo_tables: None, repositories: Any) -> None:
    """A deadline inside the reserve, as the adapter forwards it, starts no record."""
    app = FastAPI()
    app.include_router(build_router(repositories))
    deadline_ms = int((time.time() + RESERVE_SECONDS / 2) * 1000)
    with TestClient(app) as consumer:
        response = consumer.post(
            "/events",
            json={"Records": [_issue_record(ISSUE, "Repair the widget", "101")]},
            headers={LAMBDA_CONTEXT_HEADER: json.dumps({"request_id": "r", "deadline": deadline_ms})},
        )

    assert response.status_code == 200
    assert response.json() == {"batchItemFailures": [{"itemIdentifier": "101"}]}
    assert postings(repositories, "widget") == []


def test_a_new_issue_posts_in_batches_rather_than_a_put_per_term(
    dynamo_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Indexing an issue never falls back to one PutItem per term."""

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the consumer wrote a single posting")

    monkeypatch.setattr(repositories.search_index._repository, "put", refuse)
    monkeypatch.setattr(repositories.search_index._repository, "delete", refuse)

    handle_record(
        repositories,
        _record(
            "INSERT",
            new=_image(workspace_id=WORKSPACE, team_id=TEAM, issue_id=ISSUE, title="Repair the widget"),
        ),
    )
    monkeypatch.undo()

    assert postings(repositories, "widget") == [ISSUE]
