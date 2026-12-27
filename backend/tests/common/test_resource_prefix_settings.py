"""Names that follow from `RESOURCE_PREFIX`: what a deployed function derives, and what overrides it."""

from __future__ import annotations

import pytest

from app.common.core.config import QUEUE_SUFFIXES, Settings, derived_resource_names

STAGING_ACCOUNT = "111111111111"
PRODUCTION_ACCOUNT = "222222222222"
REGION = "us-west-2"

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
