"""The tables Terraform lets each team purge stage use, and a recorder of the ones it does use.

Tests run without IAM, so a stage that reaches a table its role has no grant on passes
them and fails only when deployed (STUP-1452). The recorder closes that gap: it notes
every DynamoDB call made while a stage handles a record.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from botocore.client import BaseClient

from app.common import team_purge
from app.common.core.config import settings

TERRAFORM = Path(__file__).resolve().parents[2].parent / "terraform"

READS = frozenset({"GetItem", "BatchGetItem", "Query", "Scan", "DescribeTable"})


@dataclass(frozen=True)
class TableGrant:
    """The tables one stage may write, and the ones it may read."""

    write: frozenset[str]
    read: frozenset[str]


@dataclass
class TableUse:
    """The tables one stage wrote and read while it was recorded."""

    write: set[str] = field(default_factory=set)
    read: set[str] = field(default_factory=set)


def _source(name: str) -> str:
    """The text of one file under `terraform/`, skipping when it is not checked out.

    Args:
        name: The file name.

    Returns:
        The file's text.
    """
    path = TERRAFORM / name
    if not path.exists():
        pytest.skip(f"terraform/{name} is not present")
    return path.read_text()


def _strings(text: str) -> frozenset[str]:
    """The quoted strings in a piece of Terraform.

    Args:
        text: The Terraform text.

    Returns:
        Every double quoted string in it.
    """
    return frozenset(re.findall(r'"([^"]+)"', text))


def purge_grants() -> dict[str, TableGrant]:
    """Each stage of `team_purge_stage_grants` with the identity tables its function is added to.

    Returns:
        The stage names mapped to their grants. A written table is also readable.
    """
    block = re.search(r"^  team_purge_stage_grants = \{\n(.*?)^  \}", _source("lambda_domains.tf"), re.S | re.M)
    assert block, "lambda_domains.tf declares no team_purge_stage_grants"
    stages = re.findall(r"^    (\w+)\s*= \{ tables = \[(.*?)\], read_tables = \[(.*?)\] \}$", block.group(1), re.M)
    identity = _source("identity.tf")
    writers: dict[str, frozenset[str]] = {}
    for table, name in (
        ("api-keys", "identity_api_key_writer_domains"),
        ("share-tokens", "identity_share_token_writer_domains"),
    ):
        listed = re.search(rf"^  {name}\s*= (.*)$", identity, re.M)
        assert listed, f"identity.tf declares no {name}"
        writers[table] = _strings(listed.group(1))

    grants: dict[str, TableGrant] = {}
    for stage, tables, read_tables in stages:
        write = _strings(tables) | {table for table, names in writers.items() if f"{stage}-purge-consumer" in names}
        grants[stage] = TableGrant(write=write, read=write | _strings(read_tables))
    return grants


def _tables(arguments: Mapping[str, Any]) -> set[str]:
    """The table suffixes one DynamoDB call names.

    Args:
        arguments: The call's arguments.

    Returns:
        The names without the deployment's prefix.
    """
    names = {str(arguments["TableName"])} if "TableName" in arguments else set(arguments.get("RequestItems", {}))
    for action in arguments.get("TransactItems", []):
        names |= {str(target["TableName"]) for target in action.values()}
    return {name.removeprefix(settings.dynamodb_table_prefix).lstrip("-") for name in names}


@contextmanager
def recorded_purge_tables(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, TableUse]]:
    """Record the tables every stage uses while it handles a record.

    Args:
        monkeypatch: The test's patcher, which undoes the recording.

    Yields:
        The stage names mapped to what each used so far.
    """
    used: dict[str, TableUse] = {}
    running: list[str] = []
    send = BaseClient._make_api_call
    handle = team_purge.handle_record

    def record_call(client: BaseClient, operation: str, arguments: dict[str, Any]) -> Any:
        """Note the call's tables against the running stage, then make it."""
        if running and client.meta.service_model.service_name == "dynamodb":
            use = used.setdefault(running[-1], TableUse())
            (use.read if operation in READS else use.write).update(_tables(arguments))
        return send(client, operation, arguments)

    def handle_recorded(repositories: Any, record: Mapping[str, Any], stage: str, *args: Any, **kwargs: Any) -> None:
        """Handle one record with its stage named as the running one."""
        running.append(stage)
        try:
            handle(repositories, record, stage, *args, **kwargs)
        finally:
            running.pop()

    monkeypatch.setattr(BaseClient, "_make_api_call", record_call)
    monkeypatch.setattr(team_purge, "handle_record", handle_recorded)
    yield used


def assert_within_grants(used: Mapping[str, TableUse]) -> None:
    """Fail when a stage used a table its function's role has no grant on.

    Args:
        used: What `recorded_purge_tables` recorded.
    """
    grants = purge_grants()
    for stage, use in used.items():
        if stage in grants:
            assert use.write <= grants[stage].write, f"{stage} writes tables its role may not write"
            assert use.read <= grants[stage].read, f"{stage} reads tables its role may not read"
