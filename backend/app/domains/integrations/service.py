"""Decisions the integrations routes and consumers share.

The secret handling is the part worth reading. An endpoint's secret is shown once
and never stored: the row keeps a salted SHA-256 of it, which is only ever used to
answer "is this the value you were shown", and the signing key the dispatcher
actually uses is derived per endpoint with HKDF from one environment-wide master
key. That means a dump of the `github` table yields no value that can forge a
signature, and rotating the master key rotates every endpoint at once without a
migration.
"""

from __future__ import annotations

import hashlib
import secrets
from typing import Any, Iterable, Literal, Sequence, cast, get_args

from fastapi import HTTPException, status
from webbpulse.security import expand_key

from app.common import audit
from app.common.api.dependencies.authz import AuthzContext
from app.common.core.config import settings
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.github import IssueLink, Repository_, WebhookDelivery, WebhookEndpoint
from app.common.db.dynamo.team_config import (
    DEFAULT_TRANSITIONS,
    FINISHED_CATEGORIES,
    RELEASE_HELD_TRIGGER,
    TRIGGERS,
    Transition,
    new_config_id,
    transition_key,
)
from app.domains.integrations.pr_stacks import StackPosition, stack_positions
from app.domains.integrations.schemas.integrations import (
    CiState,
    DeliveryAttemptRead,
    IssueLinkRead,
    RepositoryRead,
    RepositoryReleaseSourceRead,
    ReviewState,
    StackRead,
    TransitionCreate,
    TransitionRead,
    WebhookDeliveryRead,
    WebhookEndpointRead,
)

NOT_FOUND = {"error_code": "NOT_FOUND", "message": "Resource not found"}

SECRET_BYTES = 32

HKDF_INFO_PREFIX = b"standupless.webhook.v1:"


def not_found() -> HTTPException:
    """The 404 an absent or invisible row gets.

    Invisible and absent look identical here for the same reason they do elsewhere
    in the product: a distinguishable 403 would confirm a workspace exists.
    """
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)


def forbidden() -> HTTPException:
    """The 403 a caller inside the workspace but outside the rule gets."""
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"error_code": "FORBIDDEN", "message": "Not allowed"},
    )


def require_team_content(context: Any, team_id: str) -> None:
    """Refuse to send a team's content out through an integration the caller cannot read.

    A workspace owner or admin outside a private team still administers its settings,
    but a webhook, channel or repository they point at it would publish issues they
    cannot see, so those writes need a membership of the team.
    """
    if not context.can_see_team(team_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "PRIVATE_TEAM",
                "message": "Join this private team before sending its content to an integration.",
            },
        )


def conflict(message: str) -> HTTPException:
    """A 409 carrying the product's error envelope."""
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"error_code": "CONFLICT", "message": message})


def unprocessable(message: str, error_code: str = "VALIDATION_ERROR") -> HTTPException:
    """A 422 carrying one of the contract's own error codes."""
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={"error_code": error_code, "message": message},
    )


def not_configured(app: str = "GitHub App") -> HTTPException:
    """The 409 every GitHub, Slack or Discord route a person reaches gives when that App's credentials are absent.

    The App is created by hand and its values land in the secret out of band, so an
    environment without them is a normal state rather than a server fault, and it has
    to be told apart from a workspace that simply has no installation.
    """
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"error_code": "NOT_CONFIGURED", "message": f"The {app} is not configured."},
    )


def unavailable(message: str) -> HTTPException:
    """The 503 a delivery receiver or a server-side key gives when its secret is absent."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={"error_code": "NOT_CONFIGURED", "message": message},
    )


def new_salt() -> str:
    """A fresh per-endpoint salt, which is what a rotate actually changes."""
    return secrets.token_hex(16)


def mint_secret(webhook_id: str, salt: str) -> str:
    """The secret shown to the caller once, whose exact text is the HMAC key deliveries use.

    Derived rather than drawn at random so the sender can reproduce it on every
    delivery without it ever being stored. The receiver verifies with the string it
    was shown, `whsec_` prefix included, so the sender signs with that same string.
    """
    return "whsec_" + signing_key(webhook_id, salt).hex()


def hash_secret(secret: str, salt: str) -> str:
    """The stored digest of an endpoint secret.

    Salted per endpoint so two endpoints given the same secret do not produce the
    same digest. This is never used to authenticate an inbound request, only to
    compare against a value the caller already holds, so a fast digest is the right
    cost here.
    """
    return hashlib.sha256(f"{salt}:{secret}".encode()).hexdigest()


def secret_hint(secret: str) -> str:
    """The last four characters of a secret, for telling two endpoints apart."""
    return secret[-4:]


def signing_key(webhook_id: str, salt: str = "") -> bytes:
    """The per-endpoint signing key, derived from the environment master key.

    HKDF with the webhook id and the endpoint's salt as `info` gives every endpoint
    an independent key from one stored secret, so leaking one endpoint's key tells
    an attacker nothing about another's and no per-endpoint key is ever at rest.

    The salt is part of the derivation because rotating an endpoint's secret rotates
    only that salt. Deriving from the id alone would make a rotate change the stored
    digest while leaving the key that actually signs deliveries untouched, so a
    secret somebody rotated because it leaked would keep on working.

    Only the expand half is used, rather than `webbpulse.security.derive_key`, because
    the master key is already a high-entropy random value rather than a password or a
    shared Diffie-Hellman output. Adding the extract step would also change every
    derived key, which would silently rotate every live endpoint's signing secret.
    """
    master = settings.WEBHOOK_SIGNING_KEY
    if not master:
        raise unavailable("Webhook signing is not configured.")
    info = HKDF_INFO_PREFIX + webhook_id.encode() + b":" + salt.encode()
    return expand_key(hashlib.sha256(master.encode()).digest(), info, 32)


def endpoint_read(endpoint: WebhookEndpoint, *, secret: str | None = None) -> WebhookEndpointRead:
    """The response body for one webhook, carrying the secret only when minted."""
    return WebhookEndpointRead(
        webhook_id=endpoint.webhook_id,
        url=endpoint.url,
        label=endpoint.label,
        team_id=endpoint.team_id,
        resource_types=list(endpoint.resource_types),
        enabled=endpoint.active,
        secret_hint=endpoint.secret_hint,
        created_by=endpoint.created_by,
        created_at=endpoint.created_at,
        updated_at=endpoint.updated_at,
        last_status=endpoint.last_status,
        last_delivery_at=endpoint.last_delivery_at,
        consecutive_failures=endpoint.consecutive_failures,
        disabled_reason=endpoint.disabled_reason,
        disabled_at=endpoint.disabled_at,
        secret=secret,
    )


REQUEST_PREVIEW_LIMIT = 4096
"""How much of a sent body the delivery log returns, which is plenty to recognise it."""


def delivery_read(delivery: WebhookDelivery) -> WebhookDeliveryRead:
    """The response body for one delivery log entry, with the request cut to a preview."""
    truncated = len(delivery.body) > REQUEST_PREVIEW_LIMIT
    return WebhookDeliveryRead(
        delivery_id=delivery.delivery_id,
        webhook_id=delivery.webhook_id,
        event_type=delivery.event_type,
        action=delivery.action,
        state=delivery.state,
        is_test=delivery.is_test,
        redelivery_of=delivery.redelivery_of,
        created_at=delivery.created_at,
        updated_at=delivery.updated_at,
        next_attempt_at=delivery.next_attempt_at,
        attempts=[DeliveryAttemptRead.model_validate(attempt.model_dump()) for attempt in delivery.attempts],
        request_body=delivery.body[:REQUEST_PREVIEW_LIMIT],
        request_truncated=truncated,
    )


def repository_read(repository: Repository_) -> RepositoryRead:
    """The response body for one linked repository."""
    return RepositoryRead(
        repository_id=repository.repository_id,
        full_name=repository.full_name,
        name=repository.name,
        private=repository.private,
        default_branch=repository.default_branch,
        team_id=repository.team_id,
        linked_at=repository.linked_at,
        release_source=RepositoryReleaseSourceRead.model_validate(repository.release_source.model_dump()),
    )


def _pr_state(value: str) -> Literal["open", "draft", "merged", "closed"]:
    """Narrow a stored state string to the four the contract names.

    The row is written by this product, so an unknown value means a row from an
    older shape; it reads as open rather than failing the whole page.
    """
    return value if value in ("open", "draft", "merged", "closed") else "open"  # type: ignore[return-value]


def _review_state(value: str) -> ReviewState:
    """Narrow a stored review decision, reading anything unknown as none."""
    return cast(ReviewState, value) if value in get_args(ReviewState) else "none"


def _ci_state(value: str) -> CiState:
    """Narrow a stored check state, reading anything unknown as none."""
    return cast(CiState, value) if value in get_args(CiState) else "none"


def link_reads(links: Sequence[IssueLink]) -> list[IssueLinkRead]:
    """The response bodies for one issue's links, with the stacks they form among themselves."""
    positions = stack_positions(links)
    return [link_read(link, positions.get(link.link_id)) for link in links]


def link_read(link: IssueLink, position: StackPosition | None = None) -> IssueLinkRead:
    """The response body for one linked pull request."""
    stack = (
        StackRead(
            stack_id=position.stack_id,
            position=position.position,
            size=position.size,
            pr_state=_pr_state(position.pr_state),
            review_state=_review_state(position.review_state),
            ci_state=_ci_state(position.ci_state),
        )
        if position is not None
        else None
    )
    return IssueLinkRead(
        link_id=link.link_id,
        issue_id=link.issue_id,
        issue_key=link.issue_key,
        repository_full_name=link.repository_full_name,
        pr_number=link.pr_number,
        pr_title=link.pr_title,
        pr_url=link.pr_url,
        pr_state=_pr_state(link.pr_state),
        author_login=link.author_login,
        closes_issue=link.magic_word is not None,
        applied_status_id=link.applied_status_id,
        head_ref=link.head_ref,
        base_ref=link.base_ref,
        review_state=_review_state(link.review_state),
        ci_state=_ci_state(link.ci_state),
        stack=stack,
        provider=link.provider,
        linked_at=link.linked_at,
        updated_at=link.updated_at,
    )


def transition_read(transition: Transition) -> TransitionRead:
    """The response body for one stored rule."""
    return TransitionRead(
        transition_id=transition.transition_id,
        team_id=transition.team_id,
        trigger=transition.trigger,
        status_id=transition.status_id or None,
        branch_pattern=transition.branch_pattern or None,
        wait_environment=transition.wait_environment or None,
        wait_check=transition.wait_check or None,
        is_default=False,
    )


def default_transitions(team_id: str, statuses: Iterable[Any]) -> list[TransitionRead]:
    """The rules a team with none configured behaves as if it had.

    Resolved against the team's own statuses rather than returned as a category
    name, because the frontend shows a status and a category is not one. A category
    with no status in this team simply produces no rule.
    """
    by_category: dict[str, list[Any]] = {}
    for status_row in statuses:
        by_category.setdefault(status_row.category, []).append(status_row)

    rules: list[TransitionRead] = []
    for trigger, category, _position in DEFAULT_TRANSITIONS:
        candidates = sorted(by_category.get(category, []), key=lambda row: (row.position, row.status_id))
        if not candidates:
            continue
        rules.append(
            TransitionRead(
                transition_id=f"default#{trigger}",
                team_id=team_id,
                trigger=trigger,
                status_id=candidates[0].status_id,
                is_default=True,
            )
        )
    return rules


def effective_transitions(
    team_id: str,
    stored: list[Transition],
    statuses: Iterable[Any],
) -> list[TransitionRead]:
    """What the team actually does, whether or not anybody configured it.

    Stored rules replace the defaults entirely rather than merging with them, so a
    team that deliberately disabled the merge transition does not get it back
    because a default exists for that trigger. A `release_held` rule is the
    exception: it is optional and has no default, so a team that stores nothing
    else keeps the defaults beside it.
    """
    ordered = [
        transition_read(row)
        for row in sorted(
            stored, key=lambda row: (TRIGGERS.index(row.trigger), bool(row.branch_pattern), row.branch_pattern)
        )
    ]
    if all(row.trigger == RELEASE_HELD_TRIGGER for row in stored):
        return [*default_transitions(team_id, statuses), *ordered]
    return ordered


def check_release_held_status(trigger: str, status_id: str | None, statuses: Iterable[Any]) -> None:
    """Refuse a `release_held` rule that would finish the issue the release left open.

    Args:
        trigger: The rule's trigger; any other trigger passes.
        status_id: The status the rule moves to, `None` for a rule that moves nothing.
        statuses: The team's statuses.

    Raises:
        HTTPException: 422 when the status is completed or cancelled.
    """
    if trigger != RELEASE_HELD_TRIGGER or not status_id:
        return
    if any(row.status_id == status_id and row.category in FINISHED_CATEGORIES for row in statuses):
        raise unprocessable("An issue a release leaves open can't move to a completed or cancelled status.")


def new_transition(workspace_id: str, team_id: str, rule: TransitionCreate) -> Transition:
    """A stored rule built from a submitted one, with a fresh id."""
    transition_id = new_config_id()
    return Transition(
        workspace_id=workspace_id,
        config_key=transition_key(team_id, transition_id),
        team_id=team_id,
        transition_id=transition_id,
        trigger=rule.trigger,
        status_id=rule.status_id or "",
        branch_pattern=rule.branch_pattern or "",
        wait_environment=rule.wait_environment or "",
        wait_check=rule.wait_check or "",
        created_at=utc_now(),
    )


def current_transitions(repositories: Any, workspace_id: str, team_id: str) -> list[TransitionRead]:
    """What the team does on each pull request event right now, stored or default."""
    stored = repositories.team_config.list_transitions(workspace_id, team_id)
    statuses = repositories.team_config.list_statuses(workspace_id, team_id)
    return effective_transitions(team_id, stored, statuses)


def _transition_lines(rules: list[TransitionRead], names: dict[str, str]) -> list[str]:
    """Each rule as one readable line: trigger, branch when it has one, the status it moves to and what it waits for."""
    lines = []
    for rule in rules:
        branch = f" into {rule.branch_pattern}" if rule.branch_pattern else ""
        target = names.get(rule.status_id or "", "a removed status") if rule.status_id else "no change"
        waits = " and ".join(name for name in (rule.wait_environment, rule.wait_check) if name)
        lines.append(f"{rule.trigger}{branch}: {target}{f' after {waits}' if waits else ''}")
    return lines


def record_transitions_change(
    repositories: Any, context: AuthzContext, team_id: str, before: list[TransitionRead]
) -> None:
    """Record a change to a team's pull request rules, before and after, when anything changed."""
    statuses = repositories.team_config.list_statuses(context.workspace_id, team_id)
    names = {row.status_id: row.name for row in statuses}
    after = current_transitions(repositories, context.workspace_id, team_id)
    old, new = _transition_lines(before, names), _transition_lines(after, names)
    if old == new:
        return
    team = repositories.teams.get(context.workspace_id, team_id)
    audit.record(
        repositories,
        context,
        "github.transitions_changed",
        target_type="team",
        target_id=team_id,
        target_label=team.name if team is not None else "",
        before={"rules": old, "using_defaults": all(rule.is_default for rule in before)},
        after={"rules": new, "using_defaults": all(rule.is_default for rule in after)},
    )


def replace_team_transitions(
    repositories: Any,
    context: AuthzContext,
    team_id: str,
    rules: list[TransitionCreate],
) -> list[TransitionRead]:
    """Swap a team's whole rule set, answering what the team now does.

    Checked whole before anything is written, so a rule naming another team's
    status or repeating a trigger and branch pattern leaves the old set in place.
    An empty set restores the defaults. The change is recorded in the audit log.
    """
    workspace_id = context.workspace_id
    statuses = repositories.team_config.list_statuses(workspace_id, team_id)
    status_ids = {row.status_id for row in statuses}
    seen: set[tuple[str, str]] = set()
    for rule in rules:
        key = (rule.trigger, rule.branch_pattern or "")
        if key in seen:
            raise unprocessable("Each trigger and branch pattern may have only one rule.")
        seen.add(key)
        if rule.status_id is not None and rule.status_id not in status_ids:
            raise unprocessable("The status does not belong to this team.")
        check_release_held_status(rule.trigger, rule.status_id, statuses)
    before = current_transitions(repositories, workspace_id, team_id)
    rows = [new_transition(workspace_id, team_id, rule) for rule in rules]
    stored = repositories.team_config.replace_transitions(workspace_id, team_id, rows)
    record_transitions_change(repositories, context, team_id, before)
    return effective_transitions(team_id, stored, statuses)
