"""Request and response bodies for the integrations routes.

The secret on a webhook endpoint is the one field that behaves differently from
everything else in the product: it is returned in full exactly once, by the call
that mints it, and never again. `WebhookEndpointRead` therefore carries an optional
`secret`, left unset on every read, rather than there being a second model whose
only difference is that field and which could drift from this one.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.common.db.dynamo.comments import GithubThread
from app.common.db.dynamo.team_config import TRIGGERS

RESOURCE_TYPE = Literal[
    "issues",
    "comments",
    "projects",
    "project_updates",
    "cycles",
    "labels",
    "documents",
    "initiatives",
    "initiative_updates",
    "customers",
    "customer_requests",
]
"""The kinds of change a webhook may subscribe to, named as the settings page shows them."""


def _require_https(value: str) -> str:
    """Refuse anything but https for a delivery endpoint.

    A signed payload sent in clear text is still readable by anyone on the path, and
    the signature only proves who sent it, so plain http is refused rather than
    warned about. Where the URL points is checked separately by the SSRF guard,
    because that needs DNS and a validator should not.
    """
    if not value.strip().lower().startswith("https://"):
        raise ValueError("The endpoint url must be https.")
    return value.strip()


def _require_resource_types(value: list[RESOURCE_TYPE]) -> list[RESOURCE_TYPE]:
    """Refuse an empty subscription, which would look configured and never deliver."""
    if not value:
        raise ValueError("At least one resource type is required.")
    return sorted(set(value))


def _clean_label(value: str) -> str:
    """A label trimmed of surrounding space and required to say something."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("A label is required.")
    return cleaned


class InstallUrlRead(BaseModel):
    """Where to send a workspace admin to install the GitHub App."""

    url: str
    expires_at: datetime


ReleaseSourceKind = Literal["deployments", "tags", "github_releases"]
"""What records a pinned repository's releases: its deployments, its pushed tags or its published GitHub Releases."""

TAG_PATTERN_MAX = 100


class RepositoryReleaseSourceRead(BaseModel):
    """What records a repository's releases, and the status its tags move closed issues to."""

    kind: ReleaseSourceKind = "deployments"
    tag_pattern: str | None = None
    status_id: str | None = None
    move_issues: bool = True


class RepositoryReleaseSourceWrite(BaseModel):
    """What records a pinned repository's releases, replacing the whole setting.

    `tag_pattern` is a glob such as `v*` or `python-v*`; none records every tag.
    `status` names the team status, by id or name, that a tag or Release moves
    the issues it closes to, the team's Done when absent. `move_issues` false
    records releases without moving issues.
    """

    kind: ReleaseSourceKind = "deployments"
    tag_pattern: str | None = Field(default=None, max_length=TAG_PATTERN_MAX)
    status: str | None = Field(default=None, max_length=255)
    move_issues: bool = True

    @field_validator("tag_pattern", "status")
    @classmethod
    def blank_is_none(cls, value: str | None) -> str | None:
        """Treat a blank value as absent."""
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class RepositoryRead(BaseModel):
    """One repository the installation can see, the team it feeds and what records that team's releases."""

    repository_id: str
    full_name: str
    name: str
    private: bool
    default_branch: str
    team_id: str | None = None
    linked_at: datetime
    release_source: RepositoryReleaseSourceRead = Field(default_factory=RepositoryReleaseSourceRead)


class LabelSetRead(BaseModel):
    """Whether the workspace pushes its labels to every repository the installation can see.

    `queued` is true on a write that turned the push on and queued the first run.
    """

    enabled: bool = False
    include_public: bool = False
    queued: bool = False


class InstallationRead(BaseModel):
    """The GitHub App installation a workspace has, if any."""

    installation_id: str
    account_login: str
    account_type: str
    repository_selection: str
    html_url: str
    manage_url: str = ""
    avatar_url: str = ""
    suspended: bool = False
    installed_by: str
    installed_at: datetime
    repository_count: int
    label_set: LabelSetRead = Field(default_factory=LabelSetRead)


class LabelSetWrite(BaseModel):
    """Turn the workspace label set push on or off, and choose whether public repositories get it."""

    enabled: bool
    include_public: bool = False


class RepositoryLinkWrite(BaseModel):
    """Point one repository at one team, or clear it, and choose what records its releases.

    A body naming only `release_source` keeps the team; any other body sets the
    team, so an empty one clears it as it always has.
    """

    team_id: str | None = None
    release_source: RepositoryReleaseSourceWrite | None = None


ReviewState = Literal["none", "pending", "approved", "changes_requested"]

CiState = Literal["none", "pending", "success", "failure"]


class StackRead(BaseModel):
    """Where one pull request sits in a stack of the issue's pull requests.

    `position` counts from the bottom of the stack, the pull request based on the
    trunk, and `size` is how many of the issue's pull requests the stack holds. The
    `pr_state`, `review_state` and `ci_state` fields describe the whole stack, so a
    list that shows a stack as one row reads them from any entry. Review and checks
    count only the entries still open.
    """

    stack_id: str
    position: int
    size: int
    pr_state: Literal["open", "draft", "merged", "closed"]
    review_state: ReviewState
    ci_state: CiState


class IssueLinkRead(BaseModel):
    """One pull request linked to one issue.

    `review_state` is the review decision and `ci_state` the combined result of the
    head commit's checks, both `none` until GitHub reports one. `stack` is set when
    the pull request is stacked with another of the issue's pull requests.
    `provider` says whether it is a GitHub pull request or a GitLab merge request.
    """

    link_id: str
    issue_id: str
    issue_key: str
    repository_full_name: str
    pr_number: int
    pr_title: str
    pr_url: str
    pr_state: Literal["open", "draft", "merged", "closed"]
    author_login: str
    closes_issue: bool
    applied_status_id: str | None = None
    head_ref: str = ""
    base_ref: str = ""
    review_state: ReviewState = "none"
    ci_state: CiState = "none"
    stack: StackRead | None = None
    provider: Literal["github", "gitlab"] = "github"
    linked_at: datetime
    updated_at: datetime


class WebhookEndpointRead(BaseModel):
    """One outbound webhook.

    `secret` is populated only by the create and rotate calls. `secret_hint` is the
    last four characters, which is enough for a person to tell two webhooks apart
    without the value being recoverable from it. `team_id` is null for a webhook
    that covers every team in the workspace. `disabled_reason` is set when repeated
    failures turned the webhook off, which is the notice the settings page shows.
    """

    webhook_id: str
    url: str
    label: str
    team_id: str | None = None
    resource_types: list[str]
    enabled: bool
    secret_hint: str
    created_by: str
    created_at: datetime
    updated_at: datetime
    last_status: int | None = None
    last_delivery_at: datetime | None = None
    consecutive_failures: int = 0
    disabled_reason: str | None = None
    disabled_at: datetime | None = None
    secret: str | None = None


class AgentWebhookRead(BaseModel):
    """The webhook an agent's session events are sent to.

    `secret` is populated only when the webhook is first set up and when it is
    rotated; every other read carries just the last four characters in
    `secret_hint`. `disabled_reason` is set when repeated failures turned it off.
    """

    agent_id: str
    url: str
    enabled: bool
    secret_hint: str
    created_by: str
    created_at: datetime
    updated_at: datetime
    last_status: int | None = None
    last_delivery_at: datetime | None = None
    consecutive_failures: int = 0
    disabled_reason: str | None = None
    disabled_at: datetime | None = None
    secret: str | None = None


class AgentWebhookWrite(BaseModel):
    """Set up an agent's webhook, or change it, leaving unset fields alone.

    Setting one up needs `url`. Turning `enabled` back on also clears a failure run
    and any auto-disable notice.
    """

    model_config = ConfigDict(extra="forbid")

    url: str | None = Field(default=None, min_length=1, max_length=2048)
    enabled: bool | None = None

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        """Hold the https rule on a URL being set.

        Args:
            value: The URL, when set.

        Returns:
            The trimmed URL, or `None` when unset.
        """
        return None if value is None else _require_https(value)


class WebhookEndpointCreate(BaseModel):
    """Register a webhook to deliver to.

    `team_id` scopes it to one team; left out on the workspace route it covers every
    team, and on a team route the path decides it.
    """

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2048)
    label: str = Field(min_length=1, max_length=80)
    resource_types: list[RESOURCE_TYPE] = Field(min_length=1)
    enabled: bool = True
    team_id: str | None = None

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        """Hold the https rule on create."""
        return _require_https(value)

    @field_validator("label")
    @classmethod
    def _check_label(cls, value: str) -> str:
        """Hold the non-blank label rule on create."""
        return _clean_label(value)

    @field_validator("resource_types")
    @classmethod
    def _check_resource_types(cls, value: list[RESOURCE_TYPE]) -> list[RESOURCE_TYPE]:
        """Deduplicate and order the subscription."""
        return _require_resource_types(value)


class WebhookEndpointUpdate(BaseModel):
    """Change a webhook, leaving unset fields alone.

    Turning `enabled` back on also clears a failure run and any auto-disable notice,
    since re-enabling is the admin saying the receiver is fixed.
    """

    model_config = ConfigDict(extra="forbid")

    url: str | None = Field(default=None, min_length=1, max_length=2048)
    label: str | None = Field(default=None, min_length=1, max_length=80)
    resource_types: list[RESOURCE_TYPE] | None = Field(default=None, min_length=1)
    enabled: bool | None = None
    team_id: str | None = None

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        """Hold the https rule on the fields an update actually sets."""
        return None if value is None else _require_https(value)

    @field_validator("label")
    @classmethod
    def _check_label(cls, value: str | None) -> str | None:
        """Hold the non-blank label rule on the fields an update actually sets."""
        return None if value is None else _clean_label(value)

    @field_validator("resource_types")
    @classmethod
    def _check_resource_types(cls, value: list[RESOURCE_TYPE] | None) -> list[RESOURCE_TYPE] | None:
        """Hold the subscription rule on the fields an update actually sets."""
        return None if value is None else _require_resource_types(value)


class DeliveryAttemptRead(BaseModel):
    """One try at posting a delivery: what came back and how long it took.

    `status_code` is 0 when no HTTP response arrived, in which case `error` says why.
    """

    attempt: int
    at: datetime
    status_code: int
    latency_ms: int
    error: str | None = None
    response_body: str = ""


class WebhookDeliveryRead(BaseModel):
    """One entry in a webhook's delivery log.

    `request_body` is the JSON that was sent, cut to a preview when long, with
    `request_truncated` saying so. `next_attempt_at` is set while a retry is queued.
    """

    delivery_id: str
    webhook_id: str
    event_type: str
    action: str
    state: Literal["pending", "retrying", "delivered", "failed"]
    is_test: bool
    redelivery_of: str | None = None
    created_at: datetime
    updated_at: datetime
    next_attempt_at: datetime | None = None
    attempts: list[DeliveryAttemptRead]
    request_body: str
    request_truncated: bool


class TransitionRead(BaseModel):
    """One rule moving an issue when a pull request event happens.

    `is_default` says the rule is not stored but computed from the design defaults,
    so the frontend can show it as inherited rather than as something a person set.
    `branch_pattern` is the glob the pull request's target branch must match, or
    `None` for a rule that holds on any branch. `wait_environment` and `wait_check`
    are the GitHub environment and check a merge waits on before its issue moves,
    both `None` for a rule that moves it on the merge.
    """

    transition_id: str
    team_id: str
    trigger: str
    status_id: str | None
    branch_pattern: str | None = None
    wait_environment: str | None = None
    wait_check: str | None = None
    is_default: bool = False


def _branch_pattern(value: str | None) -> str | None:
    """A submitted branch pattern normalized, `None` meaning any branch."""
    from app.domains.integrations.linking import normalize_branch_pattern

    return normalize_branch_pattern(value) or None


def _wait_name(value: str | None) -> str | None:
    """A submitted environment or check name normalized, `None` meaning the rule waits on none."""
    from app.domains.integrations.linking import normalize_wait_name

    return normalize_wait_name(value) or None


class TransitionCreate(BaseModel):
    """Add a rule for a trigger and target branch pattern that has none.

    Only a `pr_merged` rule may wait for an environment or a check, since only a
    merge has a commit that deploys.
    """

    model_config = ConfigDict(extra="forbid")

    trigger: str
    status_id: str | None = None
    branch_pattern: str | None = None
    wait_environment: str | None = None
    wait_check: str | None = None

    @field_validator("trigger")
    @classmethod
    def _known_trigger(cls, value: str) -> str:
        """Refuse a trigger no pull request event can fire."""
        if value not in TRIGGERS:
            raise ValueError(f"Unknown trigger. Expected one of: {', '.join(TRIGGERS)}.")
        return value

    @field_validator("branch_pattern")
    @classmethod
    def _valid_pattern(cls, value: str | None) -> str | None:
        """Normalize the pattern, refusing one no git branch could match."""
        return _branch_pattern(value)

    @field_validator("wait_environment", "wait_check")
    @classmethod
    def _valid_wait(cls, value: str | None) -> str | None:
        """Normalize the name, refusing one GitHub could not have."""
        return _wait_name(value)

    @model_validator(mode="after")
    def _waits_on_merge_only(self) -> TransitionCreate:
        """Refuse a wait on a trigger that deploys nothing."""
        if self.trigger != "pr_merged" and (self.wait_environment or self.wait_check):
            raise ValueError("Only a pr_merged rule can wait for an environment or a check.")
        return self


class TransitionUpdate(BaseModel):
    """Repoint a rule at another status or none, or change the branch it holds on or what it waits for."""

    model_config = ConfigDict(extra="forbid")

    status_id: str | None = None
    branch_pattern: str | None = None
    wait_environment: str | None = None
    wait_check: str | None = None

    @field_validator("branch_pattern")
    @classmethod
    def _valid_pattern(cls, value: str | None) -> str | None:
        """Normalize the pattern, refusing one no git branch could match."""
        return _branch_pattern(value)

    @field_validator("wait_environment", "wait_check")
    @classmethod
    def _valid_wait(cls, value: str | None) -> str | None:
        """Normalize the name, refusing one GitHub could not have."""
        return _wait_name(value)


class TransitionSet(BaseModel):
    """A team's whole rule set, replacing whatever it had; empty restores the defaults."""

    model_config = ConfigDict(extra="forbid")

    rules: list[TransitionCreate] = Field(default_factory=list, max_length=50)


class TeamSyncRead(BaseModel):
    """How one team's issues sync with one GitHub repository.

    `two_way` carries changes both ways, `github_to_standupless` only imports and
    follows GitHub, and `enabled` pauses both without forgetting the link. A
    public repository syncs one way unless `allow_public_two_way` is on, which
    publishes the team's issues on GitHub; `repository_private` says which applies,
    and `public_demoted_at` is when a two way link was dropped to one way because
    its repository turned public.
    """

    team_id: str
    repository_id: str
    full_name: str
    direction: Literal["two_way", "github_to_standupless"]
    enabled: bool
    sync_labels: bool
    allow_public_two_way: bool = False
    repository_private: bool = True
    public_demoted_at: datetime | None = None
    created_by: str
    created_at: datetime
    updated_at: datetime


class TeamSyncWrite(BaseModel):
    """Link a team to one repository, or change how it syncs.

    `allow_public_two_way` lets `two_way` hold on a public repository, writing the
    team's issues to it in public, and keeps a repository that turns public from
    dropping the link to one way. It is off by default.
    """

    model_config = ConfigDict(extra="forbid")

    repository_id: str = Field(min_length=1)
    direction: Literal["two_way", "github_to_standupless"] = "two_way"
    enabled: bool = True
    sync_labels: bool = True
    allow_public_two_way: bool = False


class IssueSyncRead(BaseModel):
    """The GitHub issue one issue is synced with."""

    issue_id: str
    repository_full_name: str
    number: int
    url: str
    origin: Literal["github", "standupless"]
    synced_at: datetime


class GithubThreadTargetRead(BaseModel):
    """A pull request or GitHub issue one of an issue's comment threads may be synced to.

    `private` is what the composer warns on: a thread synced to a public
    repository is published there.
    """

    kind: Literal["pull_request", "issue"]
    repository_id: str
    full_name: str
    number: int
    title: str
    url: str
    private: bool
    ref: str


class GithubThreadWrite(BaseModel):
    """Which linked pull request or GitHub issue to sync a thread to."""

    model_config = ConfigDict(extra="forbid")

    repository_id: str = Field(min_length=1)
    number: int = Field(ge=1)


class GithubThreadRead(BaseModel):
    """One root comment's thread sync, empty once it is unsynced."""

    comment_id: str
    issue_id: str
    github_thread: GithubThread | None = None


class EmailIntakeRead(BaseModel):
    """One live create by email address, of the team itself or of one of its templates.

    Mail sent to `address` files an issue in the team, into Triage when the team
    has triage on, with the template applied when `template_id` is set.
    """

    team_id: str
    template_id: str | None = None
    address: str
    enabled_by: str
    created_at: datetime
    updated_at: datetime


class EmailIntakeList(BaseModel):
    """A team's create by email addresses.

    `available` is false when this deployment has no intake mail domain, so no
    address can be turned on.
    """

    team_id: str
    available: bool
    addresses: list[EmailIntakeRead]


class EmailIntakeWrite(BaseModel):
    """Which address to turn on or regenerate: the team's own, or one template's."""

    model_config = ConfigDict(extra="forbid")

    template_id: str | None = Field(default=None, min_length=1)
