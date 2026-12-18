"""The `webbpulse.seed` job for Standupless: `python -m webbpulse.seed --profile seed.job:JOB`.

The shared engine generates one `workspace`, one `team` per team shape and one `issue` per
issue, and hands each to its writer here. Writers map an entity's index onto the rows
`seed.build` derives, so the keys are the same on every run and a second run against a seeded
environment reads one manifest item and writes nothing.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Mapping
from functools import cache
from typing import Final

from webbpulse.dynamodb import Repository
from webbpulse.seed import Entity, EntitySpec, EntityWriter, SeedError, SeedItem, SeedJob, SeedRefused
from webbpulse.seed import Profile as SeedProfile

from app.common.core.config import settings
from app.common.db.dynamo.tables import COUNTERS
from app.common.db.dynamo.users import UserRepository
from seed.build import BASE_TIME, Row, issue_rows, team_rows, workspace_id, workspace_rows
from seed.profile import PROFILE, Profile

OWNER_EMAIL_VARIABLES: Final = ("SEED_OWNER_EMAIL", "E2E_USER_EMAIL")
"""Where the owner's address is read from, first match wins: the e2e user owns the workspace."""

MANIFEST_PREFIX: Final = "SEED#"
"""The manifest counter key's prefix, followed by the profile's name."""

PRODUCTION_ACCOUNT_IDS: Final = frozenset({"147741822161"})
"""The Standupless production account, which the engine's guard refuses to write to."""

PRODUCTION_TABLE_PREFIX: Final = "standupless-production"
"""The production tables' prefix, which `build_job` refuses whatever the environment says."""

type OwnerResolver = Callable[[], str]
"""Answers the user id that owns the seeded workspace."""


def table_prefix(environ: Mapping[str, str] | None = None) -> str:
    """The table prefix a run writes to.

    An explicit `DYNAMODB_TABLE_PREFIX` wins. Otherwise a staging run, which the e2e workflow
    marks only with `ENVIRONMENT=staging`, writes to `standupless-staging`, and anything else
    follows the app's own setting.

    Args:
        environ: The environment to read; `None` for `os.environ`.

    Returns:
        The prefix.
    """
    source = os.environ if environ is None else environ
    explicit = source.get("DYNAMODB_TABLE_PREFIX", "")
    if explicit:
        return explicit
    if source.get("ENVIRONMENT", "").lower() == "staging":
        return "standupless-staging"
    return settings.dynamodb_table_prefix


def owner_from_environment(prefix: str, environ: Mapping[str, str] | None = None) -> OwnerResolver:
    """A resolver that looks the owner up by address, once, on first use.

    Args:
        prefix: The table prefix holding the `users` table.
        environ: The environment to read the address from; `None` for `os.environ`.

    Returns:
        The resolver.
    """

    @cache
    def resolve() -> str:
        """The owner's user id.

        Returns:
            The id.

        Raises:
            SeedError: When no address is set or no user holds it.
        """
        source = os.environ if environ is None else environ
        email = next((source[name] for name in OWNER_EMAIL_VARIABLES if source.get(name)), "")
        if not email:
            msg = f"set one of {', '.join(OWNER_EMAIL_VARIABLES)} to the user who owns the seeded workspace"
            raise SeedError(msg)
        users = UserRepository(Repository("users", prefix=prefix, endpoint_url=settings.DYNAMODB_ENDPOINT_URL or None))
        user = users.get_by_email(email)
        if user is None:
            msg = f"no user holds the seed owner address in {prefix}-users; sign the e2e user up first"
            raise SeedError(msg)
        return user.id

    return resolve


def seed_profile(profile: Profile) -> SeedProfile:
    """The engine's profile for a Standupless profile.

    The engine hashes its own profile into the manifest. The shapes live in the Standupless
    profile, so their hash is folded into `seed`, and any change to a shape reseeds.

    Args:
        profile: The Standupless profile.

    Returns:
        The engine profile.
    """
    return SeedProfile(
        name=profile.name,
        version=profile.version,
        seed=int(profile.content_hash()[:15], 16),
        epoch=BASE_TIME,
        entities=(
            EntitySpec(type="workspace", count=1),
            EntitySpec(type="team", count=len(profile.teams)),
            EntitySpec(type="issue", count=profile.issue_count),
        ),
    )


def _items(rows: Iterable[Row]) -> list[SeedItem]:
    """The seed items for a run of rows.

    Args:
        rows: The rows.

    Returns:
        Their items.
    """
    return [row.seed_item() for row in rows]


def writers(profile: Profile, owner: OwnerResolver) -> dict[str, EntityWriter]:
    """One writer per entity type, each mapping the entity's index to its rows.

    Args:
        profile: The Standupless profile.
        owner: Answers the owner's user id.

    Returns:
        The writers, keyed by entity type.
    """

    def workspace(entity: Entity) -> list[SeedItem]:
        """The workspace's own rows.

        Args:
            entity: The workspace entity.

        Returns:
            Its items.
        """
        del entity
        return _items(workspace_rows(profile, owner()))

    def team(entity: Entity) -> list[SeedItem]:
        """One team's rows.

        Args:
            entity: The team entity.

        Returns:
            Its items.
        """
        return _items(team_rows(profile, owner(), entity.index))

    def issue(entity: Entity) -> list[SeedItem]:
        """One issue's rows.

        Args:
            entity: The issue entity.

        Returns:
            Its items.
        """
        return _items(issue_rows(profile, owner(), entity.index))

    return {"workspace": workspace, "team": team, "issue": issue}


def build_job(
    profile: Profile,
    *,
    prefix: str,
    owner: OwnerResolver,
    endpoint_url: str | None = None,
) -> SeedJob:
    """Bind a profile to its writers, tables and manifest.

    Args:
        profile: The Standupless profile.
        prefix: The table prefix to write to.
        owner: Answers the owner's user id.
        endpoint_url: An endpoint override such as DynamoDB Local, or `None`.

    Returns:
        The job, refused by the engine's guard in the production account.

    Raises:
        SeedRefused: When the prefix names the production tables.
    """
    if prefix == PRODUCTION_TABLE_PREFIX or prefix.startswith(f"{PRODUCTION_TABLE_PREFIX}-"):
        msg = f"table prefix {prefix!r} names the production tables; seeding never writes there"
        raise SeedRefused(msg)
    return SeedJob(
        profile=seed_profile(profile),
        writers=writers(profile, owner),
        manifest_table=COUNTERS.suffix,
        manifest_key={"workspace_id": workspace_id(profile), "counter_key": f"{MANIFEST_PREFIX}{profile.name}"},
        production_account_ids=PRODUCTION_ACCOUNT_IDS,
        prefix=prefix,
        endpoint_url=endpoint_url,
    )


_PREFIX: Final = table_prefix()

JOB: Final = build_job(
    PROFILE,
    prefix=_PREFIX,
    owner=owner_from_environment(_PREFIX),
    endpoint_url=settings.DYNAMODB_ENDPOINT_URL or None,
)
"""The power-user profile against this environment's tables."""
