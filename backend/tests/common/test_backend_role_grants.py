"""No lambda-api backend role that runs integrations code may write the users table.

The backend's api and worker roles are unions of the per-domain grants in
`terraform/lambda_domains.tf`, so a domain move in `terraform/lambda_backend_roles.tf`
can hand integrations code the users write that identity and workspaces hold
(STUP-993). Both files are parsed as text, the way `test_deploy_role_trust.py` reads
`iam_github_actions.tf`, so nothing here needs the terraform binary or a plan.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from webbpulse.identity import REFRESH_FAMILY_INDEX

from app.common.db.dynamo.push_devices import device_partition

TERRAFORM = Path(__file__).resolve().parents[2].parent / "terraform"


def _source(name: str) -> str:
    """The text of one file under `terraform/`, skipping when it is not checked out.

    Args:
        name: The file name, such as `lambda_domains.tf`.

    Returns:
        The file's text.
    """
    path = TERRAFORM / name
    if not path.exists():
        pytest.skip(f"terraform/{name} is not present")
    return path.read_text()


def _local_block(source: str, local: str) -> str:
    """The body of one top-level map in a `locals` block.

    Args:
        source: The Terraform file's text.
        local: The local's name.

    Returns:
        The text between the map's braces.
    """
    match = re.search(rf"^  {re.escape(local)} = \{{\n(.*?)^  \}}", source, re.S | re.M)
    assert match, f"terraform declares no {local}"
    return match.group(1)


def _local_list(source: str, local: str) -> list[str]:
    """The strings of one top-level list local.

    Args:
        source: The Terraform file's text.
        local: The local's name.

    Returns:
        The quoted strings the list holds, in order.
    """
    match = re.search(rf"^  {re.escape(local)} = \[(.*?)\]", source, re.S | re.M)
    assert match, f"terraform declares no {local}"
    return re.findall(r'"([^"]+)"', match.group(1))


def _declared_write_tables() -> dict[str, set[str]]:
    """Each hand-written function in `lambda_domains_declared` and the tables it writes.

    Returns:
        The function names mapped to their `tables` lists.
    """
    functions = _local_block(_source("lambda_domains.tf"), "lambda_domains_declared")
    blocks = re.findall(r"^    ([a-z][a-z-]*) = \{(.*?)^    \}", functions, re.S | re.M)
    tables: dict[str, set[str]] = {}
    for name, body in blocks:
        listed = re.search(r"^\s*tables\s*=\s*\[(.*?)\]", body, re.S | re.M)
        tables[name] = set(re.findall(r'"([^"]+)"', listed.group(1))) if listed else set()
    return tables


def _image(name: str) -> str:
    """The image a function runs, from `lambda_domain_images`, defaulting to its own name.

    Args:
        name: The function name.

    Returns:
        The domain image the function's code comes from.
    """
    images = _local_block(_source("lambda_domains.tf"), "lambda_domain_images")
    match = re.search(rf'^\s*{re.escape(name)}\s*=\s*"([^"]+)"', images, re.M)
    return match.group(1) if match else name


def test_the_api_role_runs_no_integrations_code_beside_a_users_write() -> None:
    """The api role's functions never mix integrations code with a users write."""
    roles = _source("lambda_backend_roles.tf")
    declared = _declared_write_tables()
    api = [name for name in _local_list(roles, "backend_api_domains") if name in declared]

    integrations = [name for name in api if _image(name) == "integrations"]
    users_writers = [name for name in api if "users" in declared[name]]

    assert not (integrations and users_writers), (
        f"the backend api role runs integrations code ({integrations}) and writes users for {users_writers}"
    )


def test_the_integrations_domain_keeps_its_own_function() -> None:
    """Integrations stays a per-domain function, on neither backend role."""
    roles = _source("lambda_backend_roles.tf")

    assert "integrations" not in _local_list(roles, "backend_api_domains")
    assert "integrations" in _local_list(roles, "backend_standalone_functions")


def test_the_worker_role_leaves_out_functions_it_does_not_run() -> None:
    """The deferred purge consumers, workspaces' users write among them, stay off the worker role."""
    roles = _local_block(_source("lambda_backend_roles.tf"), "backend_role_functions")
    worker = re.search(r"^\s*worker\s*=\s*\[(.*?)\]$", roles, re.M)

    assert worker, "backend_role_functions declares no worker role"
    assert "!contains(local.backend_deferred_functions, name)" in worker.group(1)


def test_terraform_refuses_a_users_write_on_a_role_running_integrations_code() -> None:
    """A precondition fails the plan if a later move regrants the users write."""
    source = _source("lambda_backend_roles.tf")
    runtime = re.search(r'resource "aws_iam_policy" "backend_runtime" \{(.*?)\n\}', source, re.S)

    assert runtime, "backend_runtime policy not found"
    precondition = re.search(r"precondition \{(.*?)\n    \}", runtime.group(1), re.S)
    assert precondition, "backend_runtime carries no precondition"
    assert "local.backend_role_integrations_functions[each.key]" in precondition.group(1)
    assert 'contains(local.backend_role_write_tables[each.key], "users")' in precondition.group(1)


def test_every_function_that_pushes_reads_the_sessions_it_checks() -> None:
    """Push reads a phone's session before each send, so a sender without the grant sends nothing."""
    readers = _local_list(_source("identity.tf"), "identity_session_reader_domains")

    assert set(readers) == {"views", "views-notify-consumer", "integrations-events-consumer"}
    for name in ("lambda_domains.tf", "lambda_backend_roles.tf"):
        statement = _source(name).split('"ReadSessionsBeforeAPush"')[1].split("}")[0]
        assert "local.identity_session_read_actions" in statement
        assert "local.identity_session_read_arns" in statement


def test_senders_read_one_session_at_a_time() -> None:
    """Session rows hold addresses and devices, so no sender may scan them or reach another index."""
    identity = _source("identity.tf")
    roles = _source("lambda_backend_roles.tf")
    arns = identity.split("identity_session_read_arns = [")[1].split("\n  ]")[0]

    assert _local_list(identity, "identity_session_read_actions") == ["dynamodb:GetItem", "dynamodb:Query"]
    assert re.findall(r"/index/([^\"]+)", arns) == [REFRESH_FAMILY_INDEX]
    assert "refresh-tokens-read-" not in identity
    assert (
        "refresh-tokens"
        not in roles.split("backend_identity_table_grants = {")[1].split("backend_dynamodb_chunk_size")[0]
    )


def test_every_function_that_ends_sessions_may_remove_their_phones_and_nothing_else() -> None:
    """Sign-out runs in functions with no inbox grant, so theirs reaches the device rows only."""
    assert _local_list(_source("identity.tf"), "identity_session_ender_domains") == ["identity", "workspaces"]
    statement = _source("lambda_domains.tf").split('"RemovePhonesOfEndedSessions"')[1].split("},\n      ] : []")[0]

    assert 'Action   = ["dynamodb:DeleteItem", "dynamodb:Query"]' in statement
    assert f'"dynamodb:LeadingKeys" = ["{device_partition("*")}"]' in statement
    assert re.search(r'Null\s+= \{ "dynamodb:LeadingKeys" = "false" \}', statement)


def test_the_worker_role_reads_the_staging_gate_key_its_realtime_alias_checks() -> None:
    """The role behind the realtime alias holds the gate key read, on the gated stage only.

    The WebSocket `$connect` runs on the events worker, and its gate check reads the
    signing key from CloudFront. Without the grant every staging socket answers 403
    (STUP-1366).
    """
    roles = _source("lambda_backend_roles.tf")
    grant = re.search(r'"ReadTheStagingGatePublicKey"(.*?)\] : item if ([^\n]*)\]', roles, re.S)

    assert grant, "no backend role is granted the gate key read"
    assert '["cloudfront:GetPublicKey"]' in grant.group(1)
    assert 'contains(names, "integrations-realtime-consumer")' in grant.group(2)
    assert "local.staging_gate_enabled" in grant.group(2)
    assert "integrations-realtime-consumer" not in _local_list(roles, "backend_standalone_functions")
