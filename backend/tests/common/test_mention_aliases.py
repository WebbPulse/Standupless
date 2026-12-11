"""Agent mention aliases: how `resolve_mentions` and the handle rules read an agent's extra handles."""

from __future__ import annotations

from typing import Any

import pytest

from app.common.db.dynamo.users import APP_KIND, User
from app.common.handles import current_handles, handle_conflicts
from app.common.mentions import mentioned_user_ids, resolve_mentions
from tests.domains.helpers import MEMBER, OWNER, add_member, make_user, make_workspace

WORKSPACE = "01JB00000000000000000ALIAS"

AGENT = "01JB0000000000000000AGENT1"


@pytest.fixture
def workspace(repositories: Any) -> str:
    """A workspace with a person and an agent `omnissiah` answering to the alias `omni`.

    Args:
        repositories: The mocked bundle.

    Returns:
        The workspace id.
    """
    make_user(repositories, OWNER, "owner@example.com", display_name="olive")
    make_user(repositories, MEMBER, "member@example.com", display_name="sam")
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    add_member(repositories, WORKSPACE, MEMBER, "member")
    repositories.users.create(
        User(
            id=AGENT,
            email="agent-1@agents.standupless.invalid",
            kind=APP_KIND,
            display_name="omnissiah",
            aliases=["omni", "om"],
        )
    )
    add_member(repositories, WORKSPACE, AGENT, "app")
    return WORKSPACE


def test_an_alias_resolves_to_the_agent(repositories: Any, workspace: str) -> None:
    """Every alias, in any case, names the agent, as its main handle does."""
    assert resolve_mentions(repositories, workspace, ["omni"]) == [AGENT]
    assert resolve_mentions(repositories, workspace, ["OM"]) == [AGENT]
    assert resolve_mentions(repositories, workspace, ["omnissiah", "omni"]) == [AGENT]


def test_an_alias_in_a_body_is_a_mention(repositories: Any, workspace: str) -> None:
    """A body mentioning the alias yields the agent's id beside the people it names."""
    assert mentioned_user_ids(repositories, workspace, "@sam and @omni, have a look") == [MEMBER, AGENT]


def test_an_alias_inside_an_email_address_is_not_a_mention(repositories: Any, workspace: str) -> None:
    """An alias written as an email's domain or local part names nobody."""
    assert mentioned_user_ids(repositories, workspace, "write to support@omni.example or omni@example.com") == []


def test_a_persons_primary_handle_beats_an_alias(repositories: Any, workspace: str) -> None:
    """When someone's display name or email holds the alias, the mention names them, not the agent."""
    make_user(repositories, "01JB00000000000000000OMNIP", "omni@example.com", display_name="Omar")
    add_member(repositories, workspace, "01JB00000000000000000OMNIP", "member")

    assert resolve_mentions(repositories, workspace, ["omni"]) == ["01JB00000000000000000OMNIP"]
    assert resolve_mentions(repositories, workspace, ["om"]) == [AGENT]


def test_an_alias_beats_someone_elses_former_handle(repositories: Any, workspace: str) -> None:
    """A handle someone gave up gives way to an agent answering to it now."""
    repositories.users.update(MEMBER, previous_handles=["omni"])

    assert resolve_mentions(repositories, workspace, ["omni"]) == [AGENT]


def test_aliases_count_as_current_handles(repositories: Any, workspace: str) -> None:
    """The agent's aliases follow its display and email handles."""
    agent = repositories.users.get(AGENT)

    assert current_handles(agent) == ["omnissiah", "agent-1", "omni", "om"]


def test_a_person_cannot_rename_to_an_agents_alias(repositories: Any, workspace: str) -> None:
    """The rename check counts an agent's alias as taken, so a mention keeps naming one account."""
    conflicts = handle_conflicts(repositories, MEMBER, "Omni")

    assert [conflict.workspace_id for conflict in conflicts] == [workspace]
