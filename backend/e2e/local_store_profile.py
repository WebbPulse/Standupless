"""The `local-store` seed profile: large teams for the local store's list cases on the local stack.

Staging holds the power-user workspace, but the local stack has nothing of that size, and
creating thousands of issues through the API would take longer than the cases themselves.
This seeds a smaller workspace with the same writers, straight into DynamoDB Local:

    ENVIRONMENT=local PYTHONPATH=.:e2e python -m webbpulse.seed --profile local_store_profile:JOB

Unlike `seed.job` it does not resolve the AWS account, which the local stack does not have.
It refuses any table endpoint that is not on this machine instead.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Final
from urllib.parse import urlsplit

from webbpulse.seed import SeedJob, SeedRefused

from app.common.core.config import settings
from seed.job import build_job, owner_from_environment
from seed.profile import Profile, TeamShape, scaled_profile

LARGE_TEAM_KEY: Final = "LSBIG"
"""The team whose list the render cases regroup and resort."""

ORDERED_TEAM_KEY: Final = "LSORD"
"""The team whose whole list is compared, small enough for the server to sort in one scan."""

LOCAL_HOSTS: Final = frozenset({"localhost", "127.0.0.1"})
"""The only hosts the profile is written to."""


def local_store_profile() -> Profile:
    """The profile: a team of 3,000 issues and one of 600, with short descriptions.

    Returns:
        The profile.
    """
    source = scaled_profile(1, name="local-store")
    return replace(
        source,
        teams=(
            TeamShape(key_prefix=LARGE_TEAM_KEY, name="Large list", issues=3_000, labels=20, projects=12),
            TeamShape(key_prefix=ORDERED_TEAM_KEY, name="Ordered list", issues=600, labels=10, projects=6),
        ),
        median_body_chars=200,
        pathologies=replace(
            source.pathologies, deep_thread_comments=2, long_comment_chars=500, long_body_chars=2_000, capped_bodies=0
        ),
    )


def local_job(endpoint_url: str, prefix: str) -> SeedJob:
    """Bind the profile to the local stack's tables.

    Args:
        endpoint_url: The DynamoDB Local endpoint.
        prefix: The table prefix.

    Returns:
        The job.

    Raises:
        SeedRefused: When the endpoint is not on this machine.
    """
    if urlsplit(endpoint_url).hostname not in LOCAL_HOSTS:
        msg = "the local store profile is written only to a DynamoDB endpoint on this machine"
        raise SeedRefused(msg)
    job = build_job(
        local_store_profile(), prefix=prefix, owner=owner_from_environment(prefix), endpoint_url=endpoint_url
    )
    return replace(job, production_account_ids=frozenset())


def __getattr__(name: str) -> SeedJob:
    """Build `JOB` when the seed command reads it, so importing the constants binds nothing.

    Args:
        name: The attribute read.

    Returns:
        The job against this environment's endpoint.

    Raises:
        AttributeError: For any other name.
    """
    if name == "JOB":
        return local_job(settings.DYNAMODB_ENDPOINT_URL, settings.dynamodb_table_prefix)
    raise AttributeError(name)
