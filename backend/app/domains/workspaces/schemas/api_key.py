"""Request and response schemas for the API key routes.

`ApiKeyCreated` is the only shape in the product that carries a live credential,
and it is separate from `ApiKeyRead` rather than an optional field on it so no
listing can ever serialise a secret by accident: the read model has no field to
put one in.

Scope validation lives here rather than in the handler so an unknown scope is a
422 naming the offending strings, which a caller can act on, rather than a key
minted with a scope that silently grants nothing.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator
from webbpulse.identity.api_keys import ApiKeyRecord

from app.common.db.dynamo.api_keys import (
    AGENT_KEY_KIND,
    API_KEY_SCOPES,
    normalise_scopes,
    restricted_team_ids,
    unknown_scopes,
)

ApiKeyKindField = Literal["user", "workspace"]

ApiKeyReadKindField = Literal["user", "workspace", "agent"]
"""Every kind a listing names; an `agent` key is minted only from the agent's routes."""

ApiKeyScopeListField = Literal["mine", "workspace"]

MIN_EXPIRY_DAYS = 1

MAX_EXPIRY_DAYS = 365

MAX_KEY_TEAMS = 100


class ApiKeyFields(BaseModel):
    """What every new key is minted with, whichever route mints it."""

    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] = Field(min_length=1)
    expires_in_days: Optional[int] = Field(default=None, ge=MIN_EXPIRY_DAYS, le=MAX_EXPIRY_DAYS)
    team_ids: Optional[list[str]] = Field(
        default=None,
        max_length=MAX_KEY_TEAMS,
        description="The teams the key may reach. Absent or empty means every team the key's holder can see.",
    )

    @field_validator("team_ids")
    @classmethod
    def check_team_ids(cls, value: Optional[list[str]]) -> list[str]:
        """The requested teams, trimmed and deduplicated in the order sent, empty for every team."""
        return list(dict.fromkeys(team_id.strip() for team_id in value or () if team_id.strip()))

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        """Reject a name that is only whitespace.

        A key is recognised in a settings list by its name and its prefix, and a
        blank name leaves only the prefix, which is the part a person does not
        read.
        """
        candidate = value.strip()
        if not candidate:
            raise ValueError("name must not be blank")
        return candidate

    @field_validator("scopes")
    @classmethod
    def check_scopes(cls, value: list[str]) -> list[str]:
        """Hold the requested scopes to the five the contract fixes.

        An empty list is refused rather than accepted, because a key that
        authenticates and then refuses everything is harder to diagnose than one
        that was never minted.
        """
        unknown = unknown_scopes(value)
        if unknown:
            raise ValueError(f"unknown scopes: {', '.join(unknown)}; allowed: {', '.join(API_KEY_SCOPES)}")
        normalised = normalise_scopes(value)
        if not normalised:
            raise ValueError("scopes must name at least one of: " + ", ".join(API_KEY_SCOPES))
        return normalised


class ApiKeyCreate(ApiKeyFields):
    """The body `POST /api/workspaces/{workspace_id}/api-keys` takes."""

    kind: ApiKeyKindField = "user"


class AgentApiKeyCreate(ApiKeyFields):
    """The body `POST /api/workspaces/{workspace_id}/agents/{agent_id}/api-keys` takes.

    It carries no kind: a key minted here is always an `agent` key acting as the agent.
    """


class ApiKeyRead(BaseModel):
    """One stored key as a listing renders it. Carries no credential."""

    key_id: str
    name: str
    kind: ApiKeyReadKindField
    prefix: str
    scopes: list[str]
    team_ids: list[str] = Field(
        default_factory=list,
        description="The teams the key is restricted to, empty when it reaches every team.",
    )
    created_by: str
    created_at: datetime
    expires_at: Optional[datetime] = None
    last_used_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: ApiKeyRecord) -> "ApiKeyRead":
        """Team a stored record onto the response, dropping the hash.

        The hash is omitted rather than rendered because it is the stored form of
        the credential: publishing it would turn a read grant on the listing into
        an offline target.

        The package keeps its timestamps as ISO strings and its expiry as a TTL
        stamp, so the two are parsed differently on the way out rather than being
        normalised in the store, where the difference is load bearing: the expiry
        is what DynamoDB itself reads to delete the row.

        `created_by` is optional to the package but required by the listing, so a
        row minted outside this product's route falls back to the key's owner
        rather than widening the response and making every caller handle a null.
        """
        return cls(
            key_id=row.key_id,
            name=row.name,
            kind=_read_kind(row.kind),
            prefix=row.prefix,
            scopes=list(row.scopes),
            team_ids=list(restricted_team_ids(row.metadata) or ()),
            created_by=row.created_by or row.user_id,
            created_at=_from_iso(row.created_at) or datetime.now(tz=timezone.utc),
            expires_at=_as_datetime(row.expires_at),
            last_used_at=_from_iso(row.last_used_at),
            revoked_at=_from_iso(row.revoked_at),
        )


class ApiKeyCreated(ApiKeyRead):
    """The one response that carries the plaintext key.

    There is no route that shows `secret` again and no support path that can
    recover it, because the stored row holds only a SHA-256 of it. A lost key is
    revoked and reminted.
    """

    secret: str


class ApiKeyListRead(BaseModel):
    """The list envelope, one plural key, per the contract's list shape."""

    api_keys: list[ApiKeyRead]


def _from_iso(stamp: Optional[str]) -> Optional[datetime]:
    """An ISO-8601 instant from the store as a datetime, or `None`.

    The package writes these with a trailing `Z`, which `fromisoformat` did not
    accept before 3.11 and which round trips more predictably as an explicit UTC
    offset, so it is rewritten rather than parsed loosely.
    """
    if not stamp:
        return None
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def _as_datetime(stamp: int) -> Optional[datetime]:
    """A TTL stamp as an instant, or `None` for a key that does not expire.

    Zero means no expiry in the table, and the contract renders that as a null
    rather than as the epoch, which a client would otherwise read as long expired.
    """
    if not stamp:
        return None
    return datetime.fromtimestamp(stamp, tz=timezone.utc)


def _read_kind(kind: str) -> ApiKeyReadKindField:
    """The listing's name for a stored kind, `user` for any kind it does not know.

    Args:
        kind: The kind stored on the key.

    Returns:
        The kind the listing shows.
    """
    if kind == "workspace":
        return "workspace"
    if kind == AGENT_KEY_KIND:
        return "agent"
    return "user"
