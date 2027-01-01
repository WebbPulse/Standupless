"""The cycle, digest and realtime triggers invoke the events worker through its aliases.

The cycle close, cycle schedule and notify digest schedules, and the realtime WebSocket
integration with its invoke grant, once targeted their domain image functions. They now
target `standupless-<env>-events:<alias>`, the alias the worker dispatcher routes to the
same consumer (STUP-1200). The Terraform files are parsed as text, the way
`test_image_gate.py` reads them, so nothing here needs the terraform binary or a plan.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.lambda_worker import WORKER_ROUTES

TERRAFORM = Path(__file__).resolve().parents[2].parent / "terraform"

SCHEDULES: "list[tuple[str, str, str, str]]" = [
    ("cycle_close.tf", "cycle_close", "issues-rollup", "app.domains.issues.entrypoint"),
    (
        "cycle_schedule.tf",
        "cycle_schedule",
        "planning-rollup",
        "app.domains.planning.consumers.rollup_entrypoint",
    ),
    (
        "notify_digest.tf",
        "notify_digest",
        "views-notify",
        "app.domains.views.consumers.notify_entrypoint",
    ),
]

WORKER_ALIAS_ARN = 'module.backend[0].workers.events.extra_alias_arns["{alias}"]'


def _source(name: str) -> str:
    """The text of one file under `terraform/`, skipping when it is not checked out.

    Args:
        name: The file name, such as `realtime.tf`.

    Returns:
        The file's text.
    """
    path = TERRAFORM / name
    if not path.exists():
        pytest.skip(f"terraform/{name} is not present")
    return path.read_text()


def _block(source: str, kind: str, label: str) -> str:
    """The body of one top-level block, up to its closing brace at column zero.

    Args:
        source: The Terraform file's text.
        kind: The block keyword, such as `resource`.
        label: The block's labels as written, such as `"aws_lambda_permission" "realtime"`.

    Returns:
        The block's body.
    """
    match = re.search(rf"^{kind} {re.escape(label)} \{{\n(.*?)^\}}", source, re.M | re.S)
    assert match, f"terraform declares no {kind} {label}"
    return match.group(1)


def _attribute(body: str, name: str) -> str:
    """The expression assigned to the first attribute of that name in a block body.

    Args:
        body: A block's body.
        name: The attribute's name.

    Returns:
        The expression on the right of the assignment.
    """
    match = re.search(rf"^\s+{re.escape(name)}\s*=\s*(.+)$", body, re.M)
    assert match, f"the block sets no {name}"
    return match.group(1).strip()


@pytest.mark.parametrize(("file", "prefix", "alias", "module"), SCHEDULES)
def test_each_schedule_targets_its_worker_alias(file: str, prefix: str, alias: str, module: str) -> None:
    """The schedule, and the scheduler role's only grant, name the alias's qualified ARN."""
    source = _source(file)
    target = f"local.{prefix}_target_arn"

    assert WORKER_ROUTES[alias] == module
    assert _attribute(source, f"{prefix}_target_arn").endswith(f"{WORKER_ALIAS_ARN.format(alias=alias)} : null")
    assert _attribute(_block(source, "resource", f'"aws_scheduler_schedule" "{prefix}"'), "arn") == target
    assert _attribute(_block(source, "resource", f'"aws_iam_role_policy" "{prefix}_scheduler"'), "Resource") == target


@pytest.mark.parametrize(("file", "prefix", "alias", "module"), SCHEDULES)
def test_no_schedule_reads_an_image_function(file: str, prefix: str, alias: str, module: str) -> None:
    """Nothing in a schedule's file names a domain image function or waits on the image switch."""
    source = _source(file)

    assert "module.lambda_domain" not in source
    assert "image_functions_enabled" not in source
    assert "local.views_notify_stream_enabled" not in source


def test_the_realtime_integration_invokes_the_worker_alias() -> None:
    """The WebSocket integration's URI is the invoke ARN of the realtime alias."""
    source = _source("realtime.tf")
    integration = _block(source, "resource", '"aws_apigatewayv2_integration" "realtime"')

    assert WORKER_ROUTES["integrations-realtime"] == "app.domains.integrations.consumers.realtime_entrypoint"
    assert _attribute(source, "realtime_worker_alias") == '"integrations-realtime"'
    assert _attribute(source, "realtime_target_arn").endswith(
        "module.backend[0].workers.events.extra_alias_arns[local.realtime_worker_alias] : null"
    )
    assert "lambda:path/2015-03-31/functions/${local.realtime_target_arn}/invocations" in _attribute(
        source, "realtime_target_invoke_arn"
    )
    assert _attribute(integration, "integration_uri") == "local.realtime_target_invoke_arn"
    assert _attribute(integration, "depends_on") == "[aws_lambda_permission.realtime]"


def test_the_realtime_grant_is_on_the_worker_alias_and_replaced_before_it_is_destroyed() -> None:
    """API Gateway may invoke only the realtime alias, and the new grant lands before the old one goes."""
    permission = _block(_source("realtime.tf"), "resource", '"aws_lambda_permission" "realtime"')

    assert _attribute(permission, "function_name") == "module.backend[0].workers.events.function_name"
    assert _attribute(permission, "qualifier") == "local.realtime_worker_alias"
    assert _attribute(permission, "principal") == '"apigateway.amazonaws.com"'
    assert _attribute(permission, "create_before_destroy") == "true"


def test_realtime_reads_no_image_function() -> None:
    """The realtime file neither names a domain image function nor waits on the image switch."""
    source = _source("realtime.tf")

    assert "module.lambda_domain" not in source
    assert "image_functions_enabled" not in source
