"""The DynamoDB access Terraform gives each purge stage, and a recorder of what it uses.

Tests run without IAM, so a stage that reaches a table its role has no grant on passes
them and fails only when deployed (STUP-1452). The recorder closes that gap: it notes
every DynamoDB call made while a stage handles a record.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from botocore.client import BaseClient

from app.common import team_purge
from app.common.core.config import settings

TERRAFORM = Path(__file__).resolve().parents[3] / "terraform"

IDENTITY_TABLES = frozenset({"api-keys", "share-tokens", "oauth-links"})

TRANSACTION_ACTIONS: dict[str, str] = {
    "Put": "PutItem",
    "Update": "UpdateItem",
    "Delete": "DeleteItem",
    "ConditionCheck": "ConditionCheckItem",
    "Get": "GetItem",
}

type Access = set[tuple[str, str]]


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


def _found(pattern: str, text: str, what: str) -> str:
    """The first group of a pattern that has to match.

    Args:
        pattern: The expression, matched across lines.
        text: The Terraform text.
        what: What the pattern looks for, named when it is missing.

    Returns:
        The text the first group matched.
    """
    match = re.search(pattern, text, re.S | re.M)
    assert match, f"terraform declares no {what}"
    return match.group(1)


def _actions(domains: str, expression: str) -> frozenset[str]:
    """The DynamoDB actions of a grant, given as a list or as one of the shared lists.

    Args:
        domains: The text of `lambda_domains.tf`.
        expression: The grant's `actions` value.

    Returns:
        The action names without their service prefix.
    """
    shared = re.fullmatch(r"local\.(\w+)", expression.strip())
    listed = _found(rf"^  {shared.group(1)} = \[(.*?)\]", domains, shared.group(1)) if shared else expression
    return frozenset(action.removeprefix("dynamodb:") for action in _strings(listed))


def purge_grants() -> dict[str, Access]:
    """What the role of each team purge function may do to each table.

    Returns:
        The stage names mapped to their allowed pairs of action and table.
    """
    domains, identity = _source("lambda_domains.tf"), _source("identity.tf")
    declared = _found(r"^  lambda_domains_declared = \{\n(.*?)^  \}", domains, "lambda_domains_declared")
    write = _actions(domains, "local.dynamodb_domain_write_actions")
    read = _actions(domains, "local.dynamodb_domain_read_actions")
    purges = _found(r"^  team_purge_functions = (.*?)^  \) : \{\}", domains, "team_purge_functions")
    stages = _strings(_found(r"for stage in \[(.*?)\]", purges, "team purge stages"))

    grants: dict[str, Access] = {}
    for stage in stages | {"workspaces"}:
        block = _found(rf"^    {stage} = \{{\n(.*?)^    \}}", declared, f"{stage} domain")
        written = _strings(_found(r"^      tables\s*= \[(.*?)\]", block, f"{stage} tables"))
        shared = _strings(_found(r"^      read_tables\s*= \[(.*?)\]", block, f"{stage} read_tables"))
        allowed = {(action, table) for table in written - IDENTITY_TABLES for action in write}
        if stage != "workspaces":
            allowed |= {(action, table) for table in shared - IDENTITY_TABLES for action in read}
        grants[stage] = allowed

    narrowed = _found(r"^      integrations-purge-consumer = (.*?)^      \}\)", purges, "integrations purge stage")
    grants["integrations"] = {
        (action, table)
        for key, actions in (("tables", write), ("read_tables", read))
        for table in _strings(_found(rf"^        {key}\s*= \[(.*?)\]", narrowed, f"integrations purge {key}"))
        - IDENTITY_TABLES
        for action in actions
    }

    additional = re.findall(
        r"for name in local\.(\w+) :\n.*?tables\s*= \[(.*?)\]\n\s*actions\s*= (.*?)\n\s*\}", identity, re.S
    )
    for names, tables, actions in additional:
        functions = _strings(_found(rf"^  {names}\s*= (.*?)(?:\n\n|\n\}})", identity, names))
        for stage, allowed in grants.items():
            if f"{stage}-purge-consumer" in functions:
                allowed |= {(action, table) for table in _strings(tables) for action in _actions(domains, actions)}
    return grants


def _access(operation: str, arguments: Mapping[str, Any]) -> Access:
    """The pairs of action and table one DynamoDB call needs.

    Args:
        operation: The API operation.
        arguments: The call's arguments.

    Returns:
        One pair per table, and one per item of a transaction.
    """
    if "TransactItems" in arguments:
        used = {
            (TRANSACTION_ACTIONS[kind], str(target["TableName"]))
            for item in arguments["TransactItems"]
            for kind, target in item.items()
        }
    elif "RequestItems" in arguments:
        used = {(operation, str(table)) for table in arguments["RequestItems"]}
    else:
        used = {(operation, str(arguments["TableName"]))}
    return {(action, table.removeprefix(settings.dynamodb_table_prefix).lstrip("-")) for action, table in used}


@contextmanager
def recorded_purge_access(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Access]]:
    """Record the DynamoDB access every stage uses while it handles a record.

    Args:
        monkeypatch: The test's patcher, which undoes the recording.

    Yields:
        The stage names mapped to what each used so far.
    """
    used: dict[str, Access] = {}
    running: list[str] = []
    sending: list[str] = []
    send = BaseClient._make_api_call
    handle = team_purge.handle_record

    def record_call(client: BaseClient, operation: str, arguments: dict[str, Any]) -> Any:
        """Note the call's access against the running stage, unless it is the test harness checking another call."""
        if running and not sending and client.meta.service_model.service_name == "dynamodb":
            used.setdefault(running[-1], set()).update(_access(operation, arguments))
        sending.append(operation)
        try:
            return send(client, operation, arguments)
        finally:
            sending.pop()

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


def assert_within_grants(used: Mapping[str, Access]) -> None:
    """Fail when a stage made a call its function's role does not allow.

    Args:
        used: What `recorded_purge_access` recorded.
    """
    grants = purge_grants()
    denied = {stage: sorted(access - grants[stage]) for stage, access in used.items() if access - grants[stage]}
    assert denied == {}, f"purge stages make DynamoDB calls their roles do not allow: {denied}"
