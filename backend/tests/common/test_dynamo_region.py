"""The region DynamoDB clients sign for, so backend scripts reach the region the shell names."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import boto3
import pytest

from app.common.core.config import Settings, settings
from app.common.db.dynamo.base import build_repository
from app.common.db.dynamo.client import DEFAULT_REGION, region_name, reset_clients, resource_kwargs
from app.common.db.dynamo.tables import WORKSPACES


@pytest.fixture
def no_ambient_region(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear every region source boto3 would read, including the active profile.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION", "AWS_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", "/nonexistent/aws-config")


def test_aws_region_names_the_region(monkeypatch: pytest.MonkeyPatch, no_ambient_region: None) -> None:
    """`AWS_REGION` alone is enough, which boto3's own chain does not honour.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
        no_ambient_region: Clears the ambient region.
    """
    monkeypatch.setattr(settings, "AWS_REGION", "eu-central-1")

    assert region_name() == "eu-central-1"
    assert resource_kwargs()["region_name"] == "eu-central-1"


def test_aws_default_region_is_accepted(monkeypatch: pytest.MonkeyPatch, no_ambient_region: None) -> None:
    """`AWS_DEFAULT_REGION` reaches the clients through the settings alias.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
        no_ambient_region: Clears the ambient region.
    """
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-southeast-2")
    monkeypatch.setattr(settings, "AWS_REGION", Settings().AWS_REGION)

    assert region_name() == "ap-southeast-2"


def test_profile_region_is_used_when_settings_say_auto(
    monkeypatch: pytest.MonkeyPatch, no_ambient_region: None, tmp_path: Any
) -> None:
    """With neither variable set, the active profile's region still applies.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
        no_ambient_region: Clears the ambient region.
        tmp_path: A scratch directory for the AWS config file.
    """
    config = tmp_path / "config"
    config.write_text("[profile scripted]\nregion = ca-central-1\n")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(config))
    monkeypatch.setenv("AWS_PROFILE", "scripted")
    monkeypatch.setattr(settings, "AWS_REGION", "auto")

    assert region_name() == "ca-central-1"


def test_default_region_when_nothing_names_one(monkeypatch: pytest.MonkeyPatch, no_ambient_region: None) -> None:
    """With no variable and no profile region, clients sign for the estate's region.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
        no_ambient_region: Clears the ambient region.
    """
    monkeypatch.setattr(settings, "AWS_REGION", "auto")

    assert region_name() == DEFAULT_REGION == "us-west-2"


@pytest.fixture
def table_in_other_region(dynamodb_resource: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """The workspaces table created only in eu-west-1, with the settings naming that region.

    Args:
        dynamodb_resource: The moto-mocked DynamoDB resource.
        monkeypatch: Pytest's monkeypatch fixture.

    Yields:
        The region the table lives in.
    """
    from app.common.db.dynamo.client import table_name

    region = "eu-west-1"
    monkeypatch.setattr(settings, "AWS_REGION", region)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    reset_clients()
    client = boto3.client("dynamodb", region_name=region)
    client.create_table(**WORKSPACES.create_table_request(table_name(WORKSPACES)))
    yield region
    reset_clients()


def test_repository_reads_the_configured_region(table_in_other_region: str) -> None:
    """A repository a backfill script builds reaches the table in the region the settings name.

    Args:
        table_in_other_region: The region holding the only copy of the table.
    """
    repository = build_repository(WORKSPACES)
    repository.put({"id": "w1", "name": "Acme"})

    assert repository.get({"id": "w1"}) == {"id": "w1", "name": "Acme"}
