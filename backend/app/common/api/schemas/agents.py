"""Request and response schemas for the agents routes.

An agent is an account a workspace admin creates for software that acts in the
workspace. Its `name` is its handle, the word an `@mention` names it by, so it
takes the handle's shape and is checked for clashes with the workspace's people.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.common.db.dynamo.memberships import Membership
from app.common.db.dynamo.users import User
from app.common.handles import HANDLE_PATTERN
from app.common.icons import icon_url

AgentStatusField = Literal["active", "suspended"]

MAX_FULL_NAME = 80

MAX_DESCRIPTION = 500


def _checked_handle(value: str) -> str:
    """The handle trimmed, refused unless it takes the shape a mention can name.

    Raises:
        ValueError: When the trimmed value is not a handle.
    """
    candidate = value.strip()
    if not HANDLE_PATTERN.match(candidate):
        raise ValueError("name must be letters, digits, '-' or '_', start with a letter or digit, and be 1-39 long")
    return candidate


class AgentCreate(BaseModel):
    """The body `POST /api/workspaces/{workspace_id}/agents` takes."""

    name: str = Field(min_length=1, max_length=39, description="The agent's handle, the word a mention names it by.")
    full_name: str = Field(default="", max_length=MAX_FULL_NAME)
    description: str = Field(default="", max_length=MAX_DESCRIPTION)

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        """Hold the name to the handle's shape.

        Args:
            value: The name as sent.

        Returns:
            The trimmed handle.
        """
        return _checked_handle(value)

    @field_validator("full_name", "description")
    @classmethod
    def check_text(cls, value: str) -> str:
        """Trim the free text fields.

        Args:
            value: The text as sent.

        Returns:
            The text without surrounding whitespace.
        """
        return value.strip()


class AgentUpdate(BaseModel):
    """The body `PATCH /api/workspaces/{workspace_id}/agents/{agent_id}` takes; absent fields are kept."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=39)
    full_name: Optional[str] = Field(default=None, max_length=MAX_FULL_NAME)
    description: Optional[str] = Field(default=None, max_length=MAX_DESCRIPTION)

    @field_validator("name")
    @classmethod
    def check_name(cls, value: Optional[str]) -> Optional[str]:
        """Hold a new name to the handle's shape.

        Args:
            value: The name as sent, or `None` to keep it.

        Returns:
            The trimmed handle, or `None`.
        """
        return _checked_handle(value) if value is not None else None

    @field_validator("full_name", "description")
    @classmethod
    def check_text(cls, value: Optional[str]) -> Optional[str]:
        """Trim the free text fields.

        Args:
            value: The text as sent, or `None` to keep it.

        Returns:
            The trimmed text, or `None`.
        """
        return value.strip() if value is not None else None


class AgentRead(BaseModel):
    """One agent of the workspace.

    `id` is the agent's user id, the subject its credentials act as and the id its
    work is attributed to. `status` is `suspended` while a workspace admin has
    paused it through the members routes.
    """

    id: str
    name: str
    full_name: str = ""
    description: str = ""
    avatar_url: Optional[str] = None
    status: AgentStatusField = "active"
    joined_at: datetime
    created_at: datetime

    @classmethod
    def from_rows(cls, membership: Membership, user: User) -> "AgentRead":
        """Build the response from the agent's membership and its account row.

        Args:
            membership: The agent's workspace membership.
            user: The agent's account row.

        Returns:
            The agent as the routes answer it.
        """
        return cls(
            id=user.id,
            name=user.display_name,
            full_name=user.full_name,
            description=user.description,
            avatar_url=icon_url(user.icon_key),
            status="suspended" if membership.is_suspended else "active",
            joined_at=membership.joined_at,
            created_at=user.created_at,
        )


class AgentListRead(BaseModel):
    """The body the agents list answers with."""

    agents: list[AgentRead]
