"""Names that follow from `RESOURCE_PREFIX`: what a deployed function derives, and what overrides it."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.common.core.config import BUCKET_SUFFIXES, QUEUE_SUFFIXES, TEAM_PURGE_STAGES, Settings, derived_resource_names

STAGING_ACCOUNT = "111111111111"
PRODUCTION_ACCOUNT = "222222222222"
REGION = "us-west-2"
TERRAFORM = Path(__file__).resolve().parents[3] / "terraform"

DERIVED_SETTINGS = (
    *QUEUE_SUFFIXES,
    "ATTACHMENTS_BUCKET",
    "EMAIL_INTAKE_BUCKET",
    "RATE_LIMITS_TABLE",
    "ALLOWED_ORIGINS",
)


def deployed(monkeypatch: pytest.MonkeyPatch, environment: str, account: str, **overrides: str) -> Settings:
    """Settings as a deployed function of `environment` reads them, with `overrides` set as variables."""
    for name in (*DERIVED_SETTINGS, "DYNAMODB_TABLE_PREFIX", "FRONTEND_URL", "API_URL", "AWS_DEFAULT_REGION", "DEBUG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENVIRONMENT", environment)
    monkeypatch.setenv("RESOURCE_PREFIX", f"standupless-{environment}")
    monkeypatch.setenv("AWS_ACCOUNT_ID", account)
    monkeypatch.setenv("AWS_REGION", REGION)
    for name, value in overrides.items():
        monkeypatch.setenv(name, value)
    return Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


def terraform_source(name: str) -> str:
    """The text of one Terraform file, skipping when the tree is not present."""
    path = TERRAFORM / name
    if not path.exists():
        pytest.skip(f"terraform/{name} is not present")
    return path.read_text()


def test_staging_derives_every_name_from_its_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    """A staging function addresses its queues, buckets and rate limit table by the names Terraform gives them."""
    built = deployed(monkeypatch, "staging", STAGING_ACCOUNT)

    queue_base = f"https://sqs.{REGION}.amazonaws.com/{STAGING_ACCOUNT}/standupless-staging"
    assert built.WEBHOOK_DISPATCH_QUEUE_URL == f"{queue_base}-webhook-dispatch"
    assert built.GITHUB_EVENTS_QUEUE_URL == f"{queue_base}-github-events"
    assert built.WORKSPACE_EXPORT_QUEUE_URL == f"{queue_base}-workspace-export"
    assert built.ISSUE_IMPORT_QUEUE_URL == f"{queue_base}-issue-import"
    assert built.TEAM_PURGE_DISCUSSION_QUEUE_URL == f"{queue_base}-team-purge-discussion"
    assert built.TEAM_PURGE_WORKSPACES_QUEUE_URL == f"{queue_base}-team-purge-workspaces"
    assert built.ATTACHMENTS_BUCKET == f"standupless-staging-attachments-{STAGING_ACCOUNT}"
    assert built.EMAIL_INTAKE_BUCKET == f"standupless-staging-email-intake-{STAGING_ACCOUNT}"
    assert built.RATE_LIMITS_TABLE == "standupless-staging-rate-limits"
    assert built.dynamodb_table_prefix == "standupless-staging"


def test_staging_derives_its_site_and_the_local_origins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Staging admits the local dev origins beside its own site and its www alias."""
    built = deployed(monkeypatch, "staging", STAGING_ACCOUNT)

    assert built.allowed_origins_list == [
        "http://localhost",
        "http://localhost:3000",
        "http://localhost:4000",
        "https://staging.standupless.dev",
        "https://www.staging.standupless.dev",
    ]
    assert built.cors_allow_origins == built.allowed_origins_list


def test_production_derives_every_name_from_its_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    """A production function derives the production names in the production account, and no local origin."""
    built = deployed(monkeypatch, "production", PRODUCTION_ACCOUNT)

    queue_base = f"https://sqs.{REGION}.amazonaws.com/{PRODUCTION_ACCOUNT}/standupless-production"
    assert built.TEAM_PURGE_TEAMS_QUEUE_URL == f"{queue_base}-team-purge-teams"
    assert built.WEBHOOK_DISPATCH_QUEUE_URL == f"{queue_base}-webhook-dispatch"
    assert built.ATTACHMENTS_BUCKET == f"standupless-production-attachments-{PRODUCTION_ACCOUNT}"
    assert built.RATE_LIMITS_TABLE == "standupless-production-rate-limits"
    assert built.allowed_origins_list == ["https://standupless.dev", "https://www.standupless.dev"]


def test_a_named_variable_wins_over_its_derived_value(monkeypatch: pytest.MonkeyPatch) -> None:
    """A variable the environment sets keeps its value, so a name that breaks the pattern still works."""
    built = deployed(
        monkeypatch,
        "staging",
        STAGING_ACCOUNT,
        ATTACHMENTS_BUCKET="elsewhere",
        WEBHOOK_DISPATCH_QUEUE_URL="https://sqs.test/dispatch",
        ALLOWED_ORIGINS="https://one.test",
    )

    assert built.ATTACHMENTS_BUCKET == "elsewhere"
    assert built.WEBHOOK_DISPATCH_QUEUE_URL == "https://sqs.test/dispatch"
    assert built.allowed_origins_list == ["https://one.test"]
    assert built.EMAIL_INTAKE_BUCKET == f"standupless-staging-email-intake-{STAGING_ACCOUNT}"


def test_an_empty_variable_turns_its_resource_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Terraform names a disabled resource empty, and the empty value wins over the derived one."""
    built = deployed(monkeypatch, "staging", STAGING_ACCOUNT, WORKSPACE_EXPORT_QUEUE_URL="", EMAIL_INTAKE_BUCKET="")

    assert built.WORKSPACE_EXPORT_QUEUE_URL == ""
    assert built.EMAIL_INTAKE_BUCKET == ""
    assert built.ISSUE_IMPORT_QUEUE_URL.endswith("/standupless-staging-issue-import")


def test_the_table_prefix_override_wins_over_the_resource_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    """`DYNAMODB_TABLE_PREFIX` still names the tables, the rate limit table among them."""
    built = deployed(monkeypatch, "staging", STAGING_ACCOUNT, DYNAMODB_TABLE_PREFIX="standupless-e2e")

    assert built.dynamodb_table_prefix == "standupless-e2e"
    assert built.RATE_LIMITS_TABLE == "standupless-e2e-rate-limits"
    assert built.ATTACHMENTS_BUCKET == f"standupless-staging-attachments-{STAGING_ACCOUNT}"


def test_without_an_account_no_queue_or_bucket_is_derived(monkeypatch: pytest.MonkeyPatch) -> None:
    """A queue URL or bucket name needs the account, so none is guessed without it."""
    built = deployed(monkeypatch, "staging", "")

    assert built.WEBHOOK_DISPATCH_QUEUE_URL == ""
    assert built.ATTACHMENTS_BUCKET == ""
    assert built.dynamodb_table_prefix == "standupless-staging"


def test_without_a_prefix_nothing_is_derived(monkeypatch: pytest.MonkeyPatch) -> None:
    """A local run and the test suite set no prefix, so every name keeps its default."""
    for name in (*DERIVED_SETTINGS, "RESOURCE_PREFIX", "DYNAMODB_TABLE_PREFIX", "DEBUG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENVIRONMENT", "development")
    monkeypatch.setenv("AWS_ACCOUNT_ID", STAGING_ACCOUNT)
    monkeypatch.setenv("AWS_REGION", REGION)

    built = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]

    assert built.WEBHOOK_DISPATCH_QUEUE_URL == ""
    assert built.ATTACHMENTS_BUCKET == ""
    assert built.RATE_LIMITS_TABLE == ""
    assert built.ALLOWED_ORIGINS == Settings.model_fields["ALLOWED_ORIGINS"].default
    assert built.dynamodb_table_prefix == "standupless-development"


def test_derived_names_cover_every_team_purge_stage() -> None:
    """Every team purge stage has a queue URL setting the derivation fills."""
    names = derived_resource_names("p", "1", "r", table_prefix="p")

    stages = ("DISCUSSION", "INTEGRATIONS", "VIEWS", "PLANNING", "ISSUES", "TEAMS", "WORKSPACES")
    for stage in stages:
        assert names[f"TEAM_PURGE_{stage}_QUEUE_URL"] == f"https://sqs.r.amazonaws.com/1/p-team-purge-{stage.lower()}"
    assert set(names) <= set(Settings.model_fields)


@pytest.mark.parametrize("name", DERIVED_SETTINGS)
def test_every_derived_setting_yields_to_its_variable(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Each setting Terraform still passes keeps the passed value beside the prefix."""
    built = deployed(monkeypatch, "staging", STAGING_ACCOUNT, **{name: "https://explicit.test"})

    assert getattr(built, name) == "https://explicit.test"


def test_queue_names_match_terraform() -> None:
    """Every derived queue is one terraform/sqs.tf names, and no team purge stage is missing."""
    source = terraform_source("sqs.tf")
    declared = set(re.findall(r'^  name = "\$\{local\.prefix\}-([a-z-]+)"$', source, re.MULTILINE))
    stages = re.search(r"team_purge_stages = \[([^\]]*)\]", source)

    assert stages is not None
    assert tuple(re.findall(r'"([a-z]+)"', stages.group(1))) == TEAM_PURGE_STAGES
    assert '"${local.prefix}-team-purge-${each.key}"' in source
    purge = {f"team-purge-{stage}" for stage in TEAM_PURGE_STAGES}
    assert set(QUEUE_SUFFIXES.values()) - purge <= declared


@pytest.mark.parametrize(
    ("setting", "file"),
    [("ATTACHMENTS_BUCKET", "s3_attachments.tf"), ("EMAIL_INTAKE_BUCKET", "s3_email_intake.tf")],
)
def test_bucket_names_match_terraform(setting: str, file: str) -> None:
    """Every derived bucket carries the name its Terraform file gives it."""
    name = f'"${{local.prefix}}-{BUCKET_SUFFIXES[setting]}-${{data.aws_caller_identity.current.account_id}}"'

    assert f"bucket = {name}" in terraform_source(file)


def test_terraform_passes_the_prefix_the_names_are_built_from() -> None:
    """The functions receive the same `local.prefix` Terraform names the resources with."""
    assert re.search(r"RESOURCE_PREFIX\s+= local\.prefix\n", terraform_source("lambda_domains.tf"))
    assert 'project = "standupless"' in terraform_source("locals.tf")
    assert 'prefix = "${local.project}-${var.environment}"' in terraform_source("locals.tf")


def test_the_events_worker_derives_the_purge_queues_it_is_not_passed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every queue URL Terraform drops from the events worker follows from the account id it passes instead."""
    source = terraform_source("lambda_backend.tf")
    dropped = re.search(r"backend_events_derived_settings = \[\s*for stage in \[([^\]]*)\]", source)

    assert dropped is not None
    stages = re.findall(r'"([a-z]+)"', dropped.group(1))
    assert set(stages) == set(TEAM_PURGE_STAGES) - {"discussion", "workspaces"}
    assert "{ AWS_ACCOUNT_ID = data.aws_caller_identity.current.account_id }," in source

    built = deployed(monkeypatch, "staging", STAGING_ACCOUNT)
    queue_base = f"https://sqs.{REGION}.amazonaws.com/{STAGING_ACCOUNT}/standupless-staging"
    assert {stage: getattr(built, f"TEAM_PURGE_{stage.upper()}_QUEUE_URL") for stage in stages} == {
        stage: f"{queue_base}-team-purge-{stage}" for stage in stages
    }
