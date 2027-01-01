"""Clearing `bootstrap_image_tag` may only take the domain image functions away.

The tag once gated the backend, every queue, realtime, the schedules and the app
secret's generated keys along with the image functions, so retiring the images
through it would have destroyed in-flight messages and regenerated the MFA and
webhook keys (STUP-1197). The Terraform files are parsed as text, the way
`test_backend_role_grants.py` reads them, so nothing here needs the terraform binary
or a plan.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

TERRAFORM = Path(__file__).resolve().parents[2].parent / "terraform"

ALWAYS_ON_LOCALS: "dict[str, str]" = {
    "github_queues_enabled": "sqs.tf",
    "team_purge_enabled": "sqs.tf",
    "workspace_export_enabled": "sqs.tf",
    "issue_import_enabled": "sqs.tf",
    "email_intake_enabled": "sqs.tf",
    "realtime_enabled": "realtime.tf",
    "cycle_close_enabled": "cycle_close.tf",
    "cycle_schedule_enabled": "cycle_schedule.tf",
    "escalation_schedule_enabled": "escalation_schedule.tf",
    "json_generate_carry_enabled": "secretsmanager.tf",
    "identity_jwt_gate_enforced": "locals.tf",
    "identity_jwt_native_enforced": "locals.tf",
}

STATEFUL_RESOURCES: "list[tuple[str, str, str]]" = [
    ("sqs.tf", "module", "github_events_queue"),
    ("sqs.tf", "module", "webhook_dispatch_queue"),
    ("sqs.tf", "module", "team_purge_queue"),
    ("sqs.tf", "module", "workspace_export_queue"),
    ("sqs.tf", "module", "issue_import_queue"),
    ("sqs.tf", "module", "upload_sweep_queue"),
    ("sqs.tf", "module", "email_intake_queue"),
    ("realtime.tf", "resource", "aws_apigatewayv2_api"),
    ("realtime.tf", "resource", "aws_apigatewayv2_stage"),
    ("escalation_schedule.tf", "resource", "aws_scheduler_schedule_group"),
    ("lambda_backend.tf", "module", "backend"),
]


def _source(name: str) -> str:
    """The text of one file under `terraform/`, skipping when it is not checked out.

    Args:
        name: The file name, such as `sqs.tf`.

    Returns:
        The file's text.
    """
    path = TERRAFORM / name
    if not path.exists():
        pytest.skip(f"terraform/{name} is not present")
    return path.read_text()


def _all_sources() -> "dict[str, str]":
    """Every top-level Terraform file's text, keyed by file name.

    Returns:
        The text of each `*.tf` file directly under `terraform/`.
    """
    if not TERRAFORM.exists():
        pytest.skip("terraform/ is not present")
    return {path.name: path.read_text() for path in sorted(TERRAFORM.glob("*.tf"))}


def _local_value(source: str, local: str) -> str:
    """The one-line expression assigned to a top-level local.

    Args:
        source: The Terraform file's text.
        local: The local's name.

    Returns:
        The expression on the right of the assignment.
    """
    match = re.search(rf"^\s+{re.escape(local)}\s*=\s*(.+)$", source, re.M)
    assert match, f"terraform declares no {local}"
    return match.group(1)


def _block_header(source: str, kind: str, label: str) -> str:
    """The first line inside one top-level block, where its count or for_each sits.

    Args:
        source: The Terraform file's text.
        kind: `resource` or `module`.
        label: The resource type, or the module's name.

    Returns:
        The first line of the block's body.
    """
    match = re.search(rf'^{kind} "{re.escape(label)}"[^\n]*\{{\n([^\n]*)', source, re.M)
    assert match, f"terraform declares no {kind} {label}"
    return match.group(1)


def test_the_image_tag_feeds_only_the_image_switch() -> None:
    """`bootstrap_image_tag` is read in exactly one expression, the image function switch."""
    reads = [
        (name, line.strip())
        for name, source in _all_sources().items()
        for line in source.splitlines()
        if "var.bootstrap_image_tag" in line and "condition" not in line
    ]

    assert reads == [("lambda_domains.tf", 'image_functions_enabled = var.bootstrap_image_tag != ""')]


def test_the_backend_is_always_on() -> None:
    """The zip backend does not depend on the image switch."""
    assert _local_value(_source("lambda_backend.tf"), "backend_enabled") == "true"


@pytest.mark.parametrize(("local", "file"), sorted(ALWAYS_ON_LOCALS.items()))
def test_the_stateful_switches_ignore_the_image_switch(local: str, file: str) -> None:
    """Queues, realtime, schedules, the app secret and the JWT gates hang off the backend flag."""
    value = _local_value(_source(file), local)

    assert "image_functions_enabled" not in value
    assert "local.backend_enabled" in value


@pytest.mark.parametrize(("file", "kind", "label"), STATEFUL_RESOURCES)
def test_the_stateful_resources_ignore_the_image_switch(file: str, kind: str, label: str) -> None:
    """No queue, realtime API, schedule group or backend counts on the image switch directly."""
    assert "image_functions_enabled" not in _block_header(_source(file), kind, label)


def test_the_backend_reads_the_ungated_catalog() -> None:
    """Backend roles, environment and routes come from the catalog, not the gated image map."""
    domains = _source("lambda_domains.tf")
    roles = _source("lambda_backend_roles.tf")
    gateway = _source("apigateway.tf")

    gated = r"^  lambda_domains = local\.image_functions_enabled \? local\.lambda_domain_catalog : \{\}$"

    assert re.search(gated, domains, re.M)
    assert "for name, domain in local.lambda_domain_catalog : name => merge(" in domains
    assert "local.lambda_domains" not in roles
    assert "contains(keys(local.lambda_domain_catalog), name)" in gateway
