"""The search consumer's planning postings: projects, initiatives and documents under the planning slot.

A posting row's whole content is its key, so the property worth holding is that
each record leaves exactly the postings its new image calls for, and a rename
moves its documents' parent-name postings with it.
"""

from __future__ import annotations

from typing import Any

from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer

from app.common.db.dynamo.documents import Document, DocumentBody, as_document_item
from app.common.db.dynamo.planning import (
    Initiative,
    Project,
    as_initiative_item,
    as_project_item,
    initiative_key,
    project_key,
    project_update_key,
)
from app.common.db.dynamo.search_index import (
    DOCUMENT_OWN,
    DOCUMENT_PARENT,
    INITIATIVE_NAME,
    INITIATIVE_TEXT,
    PLANNING,
    PROJECT_NAME,
    PROJECT_TEXT,
    document_doc,
    planning_term,
    search_partition,
)
from app.domains.views.consumers.search import handle_record
from tests.domains.helpers import OWNER
from tests.domains.views.conftest import TEAM, WORKSPACE

PROJECT = "01JB000000000000000000PJT1"
INITIATIVE = "01JB000000000000000000INI1"
DOCUMENT = "01JB000000000000000000DOC1"
_SERIALIZER = TypeSerializer()


def _wire(item: "dict[str, Any]") -> "dict[str, Any]":
    """One stored item in DynamoDB's stream encoding."""
    return {name: _SERIALIZER.serialize(value) for name, value in item.items() if value is not None}


def _record(
    event_name: str, new: "dict[str, Any] | None" = None, old: "dict[str, Any] | None" = None
) -> "dict[str, Any]":
    """One planning stream record shaped the way Lambda delivers it."""
    dynamodb: "dict[str, Any]" = {"SequenceNumber": "100"}
    if new is not None:
        dynamodb["NewImage"] = _wire(new)
    if old is not None:
        dynamodb["OldImage"] = _wire(old)
    return {"eventName": event_name, "eventID": "1", "dynamodb": dynamodb}


def _project(name: str, description: str | None = None) -> Project:
    """One project on the test team."""
    return Project(
        workspace_id=WORKSPACE,
        planning_key=project_key(PROJECT),
        project_id=PROJECT,
        team_ids=[TEAM],
        name=name,
        description=description,
        created_by=OWNER,
    )


def _initiative(name: str, description: str | None = None) -> Initiative:
    """One workspace initiative."""
    return Initiative(
        workspace_id=WORKSPACE,
        planning_key=initiative_key(INITIATIVE),
        initiative_id=INITIATIVE,
        name=name,
        description=description,
        created_by=OWNER,
    )


def _document(title: str, terms: "list[str] | None" = None) -> Document:
    """One document under the project."""
    return Document(
        workspace_id=WORKSPACE,
        document_id=DOCUMENT,
        parent_kind="project",
        parent_id=PROJECT,
        title=title,
        terms=terms or [],
        author_id=OWNER,
        updated_by=OWNER,
    )


def posted(repositories: Any, namespace: str, term: str) -> list[str]:
    """Which planning rows one term currently points at, in one namespace."""
    return repositories.search_index.postings(WORKSPACE, PLANNING, planning_term(namespace, term))


def test_a_new_project_posts_its_name_and_its_description(repositories: Any) -> None:
    """The name goes under both the name and the text postings, the description under the text postings only."""
    project = as_project_item(_project("Zephyr rollout", "Ship the flag"))

    handle_record(repositories, _record("INSERT", new=project))

    assert posted(repositories, PROJECT_NAME, "zephyr") == [PROJECT]
    assert posted(repositories, PROJECT_TEXT, "zephyr") == [PROJECT]
    assert posted(repositories, PROJECT_TEXT, "flag") == [PROJECT]
    assert posted(repositories, PROJECT_NAME, "flag") == []
    assert posted(repositories, PROJECT_NAME, "p:zep") == [PROJECT]


def test_an_edit_moves_only_the_changed_words_and_a_delete_drops_them_all(repositories: Any) -> None:
    """A rename departs the old words and posts the new; a REMOVE leaves the project unposted."""
    old = as_project_item(_project("Zephyr rollout"))
    new = as_project_item(_project("Aurora rollout"))
    handle_record(repositories, _record("INSERT", new=old))

    handle_record(repositories, _record("MODIFY", new=new, old=old))

    assert posted(repositories, PROJECT_NAME, "zephyr") == []
    assert posted(repositories, PROJECT_NAME, "aurora") == [PROJECT]
    assert posted(repositories, PROJECT_NAME, "rollout") == [PROJECT]

    handle_record(repositories, _record("REMOVE", old=new))

    assert posted(repositories, PROJECT_NAME, "aurora") == []
    assert posted(repositories, PROJECT_TEXT, "rollout") == []


def test_an_initiative_posts_under_its_own_namespace(repositories: Any) -> None:
    """An initiative and a project sharing a word do not share a posting list."""
    handle_record(
        repositories, _record("INSERT", new=as_initiative_item(_initiative("Grow", "Open the zephyr market")))
    )

    assert posted(repositories, INITIATIVE_NAME, "grow") == [INITIATIVE]
    assert posted(repositories, INITIATIVE_TEXT, "zephyr") == [INITIATIVE]
    assert posted(repositories, PROJECT_TEXT, "zephyr") == []


def test_a_document_posts_its_own_words_and_its_parents_name(repositories: Any) -> None:
    """The title and kept body terms post under the document's own namespace and the parent's name under another."""
    repositories.planning.create_project(_project("Launch"))
    document = as_document_item(_document("Rollout plan", ["checklist"]))

    handle_record(repositories, _record("INSERT", new=document))

    doc = document_doc(DOCUMENT, "project", PROJECT)
    assert posted(repositories, DOCUMENT_OWN, "rollout") == [doc]
    assert posted(repositories, DOCUMENT_OWN, "checklist") == [doc]
    assert posted(repositories, DOCUMENT_PARENT, "launch") == [doc]
    assert posted(repositories, DOCUMENT_OWN, "launch") == []

    handle_record(repositories, _record("REMOVE", old=document))

    assert posted(repositories, DOCUMENT_OWN, "rollout") == []
    assert posted(repositories, DOCUMENT_PARENT, "launch") == []


def test_renaming_a_project_refiles_its_documents_under_the_new_name(repositories: Any) -> None:
    """STUP-537 matches a document through its parent's name, so the parent's postings follow a rename."""
    repositories.planning.create_project(_project("Launch"))
    stored = _document("Rollout plan")
    repositories.documents.create(
        stored,
        DocumentBody(workspace_id=WORKSPACE, document_id=DOCUMENT, parent_kind="project", parent_id=PROJECT),
    )
    handle_record(repositories, _record("INSERT", new=as_document_item(stored)))

    handle_record(
        repositories,
        _record("MODIFY", new=as_project_item(_project("Liftoff")), old=as_project_item(_project("Launch"))),
    )

    doc = document_doc(DOCUMENT, "project", PROJECT)
    assert posted(repositories, DOCUMENT_PARENT, "launch") == []
    assert posted(repositories, DOCUMENT_PARENT, "liftoff") == [doc]


def test_other_planning_rows_post_nothing(repositories: Any) -> None:
    """A project update shares the planning table but is not searched by name, so it posts nothing."""
    update = {
        "workspace_id": WORKSPACE,
        "planning_key": project_update_key(PROJECT, "01JB000000000000000000UPD1"),
        "kind": "project_update",
        "name": "Zephyr",
        "body": "Zephyr progress",
    }

    handle_record(repositories, _record("INSERT", new=update))

    held = repositories.search_index._repository.query(
        Key("ws_team").eq(search_partition(WORKSPACE, PLANNING)), limit=10
    )
    assert held.items == []
    assert posted(repositories, PROJECT_NAME, "zephyr") == []
