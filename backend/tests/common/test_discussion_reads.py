"""Author resolution for comment threads and activity rows, by the kind of principal that wrote them."""

from __future__ import annotations

from typing import Any

from app.common.account_deletion import DELETED_USER_NAME
from app.common.api.schemas.issues import ActivityRead
from app.common.db.dynamo.activity import build_activity
from app.common.db.dynamo.api_keys import service_subject
from app.common.discussion_reads import authors_for
from tests.domains.helpers import make_user, make_workspace

WORKSPACE = "ws-authors"
OWNER = "user-owner"


def test_a_workspace_key_author_renders_as_the_workspace(repositories: Any) -> None:
    """A comment written with a workspace API key names the workspace as an app, not a deleted user."""
    workspace = make_workspace(repositories, WORKSPACE, "acme", OWNER)
    subject = service_subject(WORKSPACE)

    author = authors_for(repositories, [subject])[subject]

    assert author.user_id == subject
    assert author.display_name == workspace.name
    assert author.display_name != DELETED_USER_NAME
    assert author.kind == "app"
    assert author.email == ""


def test_a_workspace_key_author_whose_workspace_is_gone_still_renders_as_an_app(repositories: Any) -> None:
    """A key principal whose workspace cannot be read falls back to a generic workspace name."""
    subject = service_subject("ws-missing")

    author = authors_for(repositories, [subject])[subject]

    assert author.display_name == "Workspace"
    assert author.kind == "app"


def test_a_member_and_a_deleted_user_render_as_before(repositories: Any) -> None:
    """A person renders under their own name and a missing person as the deleted user, both as users."""
    make_user(repositories, "user-ada", "ada@example.com", "Ada")

    authors = authors_for(repositories, ["user-ada", "user-gone"])

    assert authors["user-ada"].display_name == "Ada"
    assert authors["user-ada"].email == "ada@example.com"
    assert authors["user-ada"].kind == "user"
    assert authors["user-gone"].display_name == DELETED_USER_NAME
    assert authors["user-gone"].kind == "user"


def test_a_placeholder_author_is_still_a_user(repositories: Any) -> None:
    """An unlinked GitHub commenter keeps rendering under their login."""
    author = authors_for(repositories, ["github:octocat"])["github:octocat"]

    assert author.display_name == "octocat (GitHub)"
    assert author.kind == "user"


def test_an_activity_row_from_a_workspace_key_reads_as_an_app() -> None:
    """A change made with a workspace API key reports an `app` actor, so it is not mistaken for a person."""
    row = build_activity(WORKSPACE, "team-1", "issue-1", service_subject(WORKSPACE), "created")

    assert ActivityRead.from_row(row).actor_kind == "app"


def test_an_activity_row_keeps_its_stored_actor_kind() -> None:
    """A person's or an integration's change reads back with the kind it was stored under."""
    by_person = build_activity(WORKSPACE, "team-1", "issue-1", "user-ada", "created")
    by_github = build_activity(WORKSPACE, "team-1", "issue-1", "github:octocat", "created", actor_kind="github")

    assert ActivityRead.from_row(by_person).actor_kind == "user"
    assert ActivityRead.from_row(by_github).actor_kind == "github"
