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

from tests.common.purge_grants import purge_grants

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


def test_the_integrations_routes_run_as_their_own_role() -> None:
    """The integrations function hosts only the integrations image's routes, on a role of its own."""
    roles = _source("lambda_backend_roles.tf")
    hosted = _local_list(roles, "backend_integrations_functions")
    function = re.search(r"^    integrations = \{\n(.*?)^    \}", _source("lambda_backend.tf"), re.S | re.M)

    assert "integrations" not in _local_list(roles, "backend_api_domains")
    assert hosted == ["integrations", "integrations-slack-events"]
    assert not [name for name in hosted if "users" in _declared_write_tables()[name]]
    assert function, "the backend declares no integrations function"
    assert "additional_policy_arns = local.backend_role_policy_arns.integrations" in function.group(1)
    assert re.search(r"inherit_api_environment\s+= false", function.group(1))


def test_the_integrations_function_starts_from_its_own_script() -> None:
    """The function execs the script that serves Slack before the application is built."""
    function = re.search(r"^    integrations = \{\n(.*?)^    \}", _source("lambda_backend.tf"), re.S | re.M)

    assert function, "the backend declares no integrations function"
    assert re.search(r'handler\s+= "run_integrations.sh"', function.group(1))
    assert re.search(r"web_adapter\s+= true", function.group(1))


def test_the_integrations_function_does_not_take_the_image_functions_name() -> None:
    """The image function still holds `<prefix>-integrations`, so the zip function needs another name."""
    function = re.search(r"^    integrations = \{\n(.*?)^    \}", _source("lambda_backend.tf"), re.S | re.M)

    assert function, "the backend declares no integrations function"
    assert re.search(r'function_name\s+= "\$\{local\.prefix\}-integrations-http"', function.group(1))


def test_the_worker_role_leaves_out_functions_it_does_not_run() -> None:
    """Every consumer that writes an account or access table is kept off the shared worker role."""
    roles = _local_block(_source("lambda_backend_roles.tf"), "backend_role_functions")
    worker = re.search(r"^\s*worker\s*=\s*\[(.*?)\]$", roles, re.M)

    assert worker, "backend_role_functions declares no worker role"
    assert "!contains(local.backend_account_functions, name)" in worker.group(1)


def test_the_accounts_worker_runs_no_integrations_code_and_has_its_own_role() -> None:
    """The accounts worker hosts the agents consumer and every purge stage but integrations, on its own role."""
    accounts = _local_list(_source("lambda_backend_roles.tf"), "backend_account_functions")
    worker = re.search(r"^    accounts = \{\n(.*?)^    \}", _source("lambda_backend.tf"), re.S | re.M)

    assert accounts == [
        "workspaces-agents-consumer",
        "discussion-purge-consumer",
        "issues-purge-consumer",
        "planning-purge-consumer",
        "teams-purge-consumer",
        "views-purge-consumer",
        "workspaces-purge-consumer",
    ]
    assert "integrations" not in {_image(name) for name in accounts}
    assert worker, "the backend declares no accounts worker"
    assert "additional_policy_arns = local.backend_role_policy_arns.accounts" in worker.group(1)
    assert re.search(r"inherit_api_environment\s+= false", worker.group(1))


def test_integrations_may_invoke_only_the_agents_alias_of_the_accounts_worker() -> None:
    """The integrations function cannot reach the workspaces purge alias or the function's other qualifiers."""
    domains = _source("lambda_domains.tf")

    assert re.findall(r'workers\["accounts"\]\.([^\s]+)\]', domains) == ['extra_alias_arns["workspaces-agents"]']
    grants = re.findall(r"-accounts:([^\"]*)\"", _source("lambda_backend_roles.tf"))
    assert grants == ["workspaces-agents"]


def test_the_integrations_purge_writes_nothing_the_events_worker_does_not_already_write() -> None:
    """The one purge stage beside the integrations consumers adds no writable table to their role."""
    assert purge_grants()["integrations"].write <= _declared_write_tables()["integrations-events-consumer"]
    assert "integrations-purge-consumer" not in _local_list(
        _source("lambda_backend_roles.tf"), "backend_account_functions"
    )


def test_the_worker_functions_write_no_account_or_access_table() -> None:
    """No hand-written consumer on the shared worker role writes a table its integrations code must not."""
    roles = _source("lambda_backend_roles.tf")
    forbidden = set(_local_list(roles, "backend_integrations_forbidden_write_tables"))
    off_the_worker = {
        name
        for functions in ("backend_integrations_functions", "backend_account_functions", "backend_api_domains")
        for name in _local_list(roles, functions)
    }
    worker = {name: tables for name, tables in _declared_write_tables().items() if name not in off_the_worker}

    assert forbidden == {"users", "share-tokens", "memberships", "invites", "workspaces"}
    assert "integrations-dispatch-consumer" in worker
    assert {name: tables & forbidden for name, tables in worker.items() if tables & forbidden} == {}


def test_only_the_integrations_role_keeps_the_membership_writes_its_routes_make() -> None:
    """The one exception covers what the integrations routes write today, never users or share links."""
    roles = _source("lambda_backend_roles.tf")
    allowed = set(_local_list(roles, "backend_integrations_role_write_tables"))
    checked = _local_block(roles, "backend_role_forbidden_writes")

    assert allowed == {"memberships", "invites", "workspaces"}
    assert allowed <= _declared_write_tables()["integrations"]
    assert 'role == "integrations" ? local.backend_integrations_role_write_tables : []' in checked


def test_terraform_refuses_account_and_access_writes_on_a_role_running_integrations_code() -> None:
    """A precondition fails the plan if a later move regrants a users, membership or share link write."""
    source = _source("lambda_backend_roles.tf")
    runtime = re.search(r'resource "aws_iam_policy" "backend_runtime" \{(.*?)\n\}', source, re.S)

    assert runtime, "backend_runtime policy not found"
    precondition = re.search(r"precondition \{(.*?)\n    \}", runtime.group(1), re.S)
    assert precondition, "backend_runtime carries no precondition"
    assert "length(local.backend_role_forbidden_writes[each.key]) == 0" in precondition.group(1)
    checked = _local_block(source, "backend_role_forbidden_writes")
    assert "local.backend_role_write_tables[role]" in checked
    assert "local.backend_identity_write_tables[role]" in checked
    assert "local.backend_integrations_forbidden_write_tables" in checked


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
    assert "integrations-realtime-consumer" not in _local_list(roles, "backend_integrations_functions")
