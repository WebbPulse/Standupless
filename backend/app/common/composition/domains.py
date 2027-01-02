"""The domain registry: every deployable domain, as a descriptor carrying its routers.

Adding a domain is a new package under `app/domains/` plus one entry in `DOMAINS`.
Nothing else in the backend enumerates domains: the Dockerfile, both composition
roots and the Terraform function map all read this registry's names.

Importing this module imports no endpoint module: each loader does its own imports
in its body, which is what keeps one domain's image free of the rest.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Sequence, Tuple

from webbpulse.composition import DomainRegistry

from app.common.composition.wiring import Domain

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import APIRouter

RouterSpec = Tuple["APIRouter", str, Tuple[str, ...]]


def _identity_routers() -> "Sequence[RouterSpec]":
    """The current-user routes, agent profiles and connected apps. Everything under `/api/auth` is the package's.

    The workspace half of connected apps mounts under `/workspaces` because an admin
    reaches it from a workspace, but it is served here, beside the consent tables.
    """
    from app.domains.identity.endpoints import agent_profiles, connected_apps, users

    return [
        (users.router, "/users", ("identity",)),
        (agent_profiles.router, "/users", ("identity",)),
        (connected_apps.account_router, "/users", ("identity",)),
        (connected_apps.workspace_router, "/workspaces", ("identity",)),
    ]


def _identity_unprefixed_routers(settings: "Any") -> "Sequence[APIRouter]":
    """The shared package's identity router and the email unsubscribe route, which carry their own paths.

    It mounts with no prefix; a prefix would double every path to
    `/api/auth/api/auth/...`. Empty when `IDENTITY_ISSUER` is unset, so a
    deployment without an issuer builds none of the glue's AWS clients.
    """
    from app.domains.identity.endpoints import email_unsubscribe

    if not settings.IDENTITY_ISSUER:
        return [email_unsubscribe.router]

    from app.domains.identity.package_glue import build_router as build_identity_router

    return [build_identity_router(settings), email_unsubscribe.router]


def _workspaces_routers() -> "Sequence[RouterSpec]":
    """The workspaces router, plus the invite acceptance route beside it.

    Accepting an invite cannot sit under `/workspaces/{workspace_id}`: the caller
    is not yet a member of anything, and the token is what names the workspace.
    The public icon route sits here too, serving workspace, team and person icons,
    and so does the Stripe webhook, which names no workspace in its path. So does
    the SCIM 2.0 router, which a directory reaches with a bearer token that names
    the workspace, and which the gateway leaves to that token rather than a session.
    """
    from app.domains.workspaces.endpoints import (
        agents,
        api_keys,
        approved_domains,
        audit,
        billing,
        custom_emoji,
        exports,
        icons,
        invite_links,
        member_status,
        scim,
        security,
        sso,
        workspaces,
    )
    from app.domains.workspaces.scim_hooks import build_router as build_scim_router

    return [
        (build_scim_router(), "", ("scim",)),
        (sso.router, "/workspaces", ("workspaces",)),
        (scim.router, "/workspaces", ("workspaces",)),
        (approved_domains.router, "/workspaces", ("workspaces",)),
        (invite_links.router, "/workspaces", ("workspaces",)),
        (member_status.router, "/workspaces", ("workspaces",)),
        (workspaces.router, "/workspaces", ("workspaces",)),
        (icons.router, "/workspaces", ("workspaces",)),
        (custom_emoji.router, "/workspaces", ("workspaces",)),
        (icons.public_router, "/icons", ("icons",)),
        (workspaces.invites_router, "/invites", ("workspaces",)),
        (invite_links.link_router, "/invites", ("workspaces",)),
        (api_keys.router, "/workspaces", ("workspaces",)),
        (agents.router, "/workspaces", ("workspaces",)),
        (exports.router, "/workspaces", ("workspaces",)),
        (security.router, "/workspaces", ("workspaces",)),
        (audit.router, "/workspaces", ("workspaces",)),
        (billing.router, "/workspaces", ("billing",)),
        (billing.webhook_router, "/billing", ("billing",)),
    ]


def _teams_routers() -> "Sequence[RouterSpec]":
    """The teams domain: teams, members, statuses, labels, templates, recurring issues, on-call and alerting.

    Every path is nested under a workspace, so the tenant is in the path of each
    one and the authorization dependency reads it from there.
    """
    from app.domains.teams.endpoints import (
        alert_integrations,
        escalation_policies,
        labels,
        members,
        oncall_schedules,
        recurring,
        releases,
        statuses,
        team_config,
        teams,
        templates,
        triage_settings,
        workspace_workflow,
    )

    return [
        (team_config.router, "/workspaces", ("teams",)),
        (teams.router, "/workspaces", ("teams",)),
        (releases.router, "/workspaces", ("teams",)),
        (triage_settings.router, "/workspaces", ("teams",)),
        (members.router, "/workspaces", ("teams",)),
        (statuses.router, "/workspaces", ("teams",)),
        (labels.router, "/workspaces", ("teams",)),
        (workspace_workflow.router, "/workspaces", ("teams",)),
        (templates.router, "/workspaces", ("teams",)),
        (recurring.router, "/workspaces", ("teams",)),
        (oncall_schedules.router, "/workspaces", ("teams",)),
        (escalation_policies.router, "/workspaces", ("teams",)),
        (alert_integrations.router, "/workspaces", ("teams",)),
    ]


def _issues_routers() -> "Sequence[RouterSpec]":
    """The issues domain: issues, their links, their activity and their subscribers.

    Every path is nested under a workspace rather than a team, because an issue
    is workspace scoped and a link may cross teams; the routes decide visibility
    against each issue's own team.
    """
    from app.domains.issues.endpoints import activity, export, issues, links, releases, subscribers, sync, triage

    return [
        (export.router, "/workspaces", ("issues",)),
        (triage.router, "/workspaces", ("issues",)),
        (releases.router, "/workspaces", ("issues",)),
        (issues.router, "/workspaces", ("issues",)),
        (links.router, "/workspaces", ("issues",)),
        (activity.router, "/workspaces", ("issues",)),
        (subscribers.router, "/workspaces", ("issues",)),
        (sync.router, "/workspaces", ("issues",)),
    ]


def _teams_unprefixed_routers(settings: "Any") -> "Sequence[APIRouter]":
    """The public alert intake, `POST /v1/alerts`, a stable external path outside `/api`."""
    from app.domains.teams.endpoints import alert_intake

    return [alert_intake.router]


def _issues_unprefixed_routers(settings: "Any") -> "Sequence[APIRouter]":
    """The rollup consumer's route, at the adapter's pass-through path.

    Unprefixed because the Lambda Web Adapter posts a stream invocation outside
    `/api`, and a prefix would leave the event source mapping posting to a path the
    application does not serve.
    """
    from app.domains.issues.consumers.rollup import build_router

    return [build_router()]


def _views_routers() -> "Sequence[RouterSpec]":
    """The views domain: the board, saved views, search and the inbox.

    Every path is nested under a workspace, and the team comes from a query
    parameter or off the row rather than from the path, so each route decides
    visibility against the team the data actually belongs to.
    """
    from app.domains.views.endpoints import (
        board,
        dashboards,
        drafts,
        favorites,
        home,
        inbox,
        insights,
        list_folds,
        members,
        search,
        share_links,
        team_subscriptions,
        views,
    )

    return [
        (favorites.router, "/workspaces", ("views",)),
        (drafts.router, "/workspaces", ("views",)),
        (board.router, "/workspaces", ("views",)),
        (insights.router, "/workspaces", ("views",)),
        (dashboards.router, "/workspaces", ("views",)),
        (home.router, "/workspaces", ("views",)),
        (members.router, "/workspaces", ("views",)),
        (team_subscriptions.router, "/workspaces", ("views",)),
        (list_folds.router, "/workspaces", ("views",)),
        (views.router, "/workspaces", ("views",)),
        (search.router, "/workspaces", ("views",)),
        (inbox.router, "/workspaces", ("views",)),
        (share_links.router, "/workspaces", ("views",)),
    ]


def _views_unprefixed_routers(settings: "Any") -> "Sequence[APIRouter]":
    """Both stream consumers' routes, at the adapter's pass-through path.

    Included here so the merged document and the local stack serve the same surface
    the two deployed consumer functions do. Each consumer also has an entrypoint of
    its own, which is what the deployed function runs; this is the composition root
    that holds the two in step.
    """
    from app.domains.views.consumers.notify import build_router as build_notify_router
    from app.domains.views.consumers.search import build_router as build_search_router
    from app.domains.views.endpoints import shared

    return [build_notify_router(), build_search_router(), shared.router]


_IDENTITY_REPOSITORIES: Tuple[str, ...] = (
    "users",
    "api_keys",
    "audit",
    "agent_profiles",
    "idempotency",
    "subscriptions",
    "planning",
)
"""The users row, and `api_keys`, which deleting an account empties of the person's keys at once.

`idempotency` holds the SAML assertion ids single sign-on has accepted, each until
its TTL, so a replayed response is refused by every execution environment.

`audit` records connected app grants and revocations in each workspace's log, and
the person's own agent profile trail. `agent_profiles` serves the account settings
page and the CLI restore, and deleting an account empties it.

`api_keys` is also read so the current user route can verify a personal key and
answer the key's person.

`subscriptions` and `planning` are for the email unsubscribe links: one stops
following an issue, the other records an explicit project unfollow, each put back
by the link's Undo.
"""

_IDENTITY_READ_REPOSITORIES: Tuple[str, ...] = ("memberships", "workspaces")
"""What the OAuth consent screen and the account deletion plan read.

Consent has to name which workspace a token will be bound to, so it lists the
caller's memberships and reads each workspace for a display name. Both are reads:
authorization never writes a membership, and a token can only ever be issued for a
workspace the consenting user already belongs to.
"""

_WORKSPACES_REPOSITORIES = (
    "workspaces",
    "memberships",
    "invites",
    "api_keys",
    "counters",
    "idempotency",
    "audit",
    "custom_emoji",
    "users",
)
"""What the workspaces image writes.

`users` is written only by the agents routes, which create an agent's account row
alongside its membership and keep its name, description and avatar.
"""

_WORKSPACES_READ_REPOSITORIES = ("teams",)

_TEAMS_REPOSITORIES = (
    "teams",
    "team_config",
    "alerts",
    "api_keys",
    "counters",
    "memberships",
    "planning",
    "releases",
    "issues",
    "activity",
    "audit",
    "views",
)

_TEAMS_READ_REPOSITORIES = ("workspaces", "users")

_ISSUES_REPOSITORIES = (
    "issues",
    "relations",
    "activity",
    "counters",
    "subscriptions",
    "planning",
    "team_config",
    "comments",
    "agent_sessions",
    "idempotency",
    "inbox",
)
"""What the issues image writes.

`comments` is for a triage accept posting the note it carries.

`planning` is for a move adding the target team to the issue's project, and
`team_config` for the recurring issue sweep moving each schedule to its next run.

`agent_sessions` is for delegating an issue to an agent, or mentioning one in its
description, opening that agent's session.

`idempotency` is for the rollup consumer claiming each stream record once as it
moves the maintained issue counts.

`inbox` is for the recurring issue sweep telling a schedule's creator that a run was
skipped at the workspace's issue limit.
"""

_ISSUES_READ_REPOSITORIES = (
    "memberships",
    "workspaces",
    "users",
    "teams",
    "releases",
    "api_keys",
    "customers",
)

_VIEWS_REPOSITORIES = ("views", "inbox", "search_index", "share_links", "audit")
"""What the views image writes. `audit` records share links being created and revoked."""

_VIEWS_READ_REPOSITORIES = (
    "memberships",
    "workspaces",
    "users",
    "teams",
    "team_config",
    "issues",
    "comments",
    "subscriptions",
    "planning",
    "documents",
    "customers",
    "counters",
    "api_keys",
    "activity",
    "relations",
    "releases",
)
"""What the views image reads. `counters` resolves a moved issue's old key in search, `relations` the link filters,
`releases` the home's recent releases, which live in the `planning` table already read."""


def _discussion_routers() -> "Sequence[RouterSpec]":
    """The discussion domain: comments, reactions, attachments, agent sessions and content reports.

    Nested under a workspace rather than an issue for the two id-addressed groups,
    because a comment and an attachment are reached by their own id while the issue
    that partitions them rides along as a query parameter. Every route still starts
    from an issue, so visibility is decided against one team.
    """
    from app.domains.discussion.endpoints import (
        agent_sessions,
        attachments,
        comments,
        document_comments,
        reactions,
        reports,
    )

    return [
        (comments.router, "/workspaces", ("discussion",)),
        (document_comments.router, "/workspaces", ("discussion",)),
        (reactions.router, "/workspaces", ("discussion",)),
        (attachments.router, "/workspaces", ("discussion",)),
        (agent_sessions.router, "/workspaces", ("discussion",)),
        (reports.router, "/workspaces", ("discussion",)),
    ]


def _admin_routers() -> "Sequence[RouterSpec]":
    """The admin domain: platform administration, reachable by platform admins only."""
    from app.domains.admin.endpoints import github_app

    return [(github_app.router, "/admin", ("admin",))]


def _integrations_routers() -> "Sequence[RouterSpec]":
    """The integrations domain: the GitHub install, links, transitions, issue sync, webhooks, standups, CSV imports
    and third-party app approvals.

    The transition rules sit under a team and the issue links under an issue,
    because each is read where it is shown rather than from a settings page that
    would have to know every team.
    """
    from app.domains.integrations.endpoints import (
        agent_webhooks,
        app_approvals,
        asana_imports,
        channels,
        discord,
        email_intake,
        gitlab,
        imports,
        install,
        jira_imports,
        links,
        pull_requests,
        release_backfill,
        reviews,
        slack,
        slack_intake,
        slack_status_posts,
        standup,
        sync,
        threads,
        transitions,
        webhooks,
    )

    return [
        (install.router, "/workspaces", ("integrations",)),
        (slack.router, "/workspaces", ("integrations",)),
        (discord.router, "/workspaces", ("integrations",)),
        (gitlab.router, "/workspaces", ("integrations",)),
        (channels.router, "/workspaces", ("integrations",)),
        (slack_intake.router, "/workspaces", ("integrations",)),
        (slack_status_posts.router, "/workspaces", ("integrations",)),
        (webhooks.router, "/workspaces", ("integrations",)),
        (agent_webhooks.router, "/workspaces", ("integrations",)),
        (transitions.router, "/workspaces", ("integrations",)),
        (links.router, "/workspaces", ("integrations",)),
        (reviews.router, "/workspaces", ("integrations",)),
        (pull_requests.router, "/workspaces", ("integrations",)),
        (sync.router, "/workspaces", ("integrations",)),
        (threads.router, "/workspaces", ("integrations",)),
        (standup.router, "/workspaces", ("integrations",)),
        (release_backfill.router, "/workspaces", ("integrations",)),
        (email_intake.router, "/workspaces", ("integrations",)),
        (imports.router, "/workspaces", ("integrations",)),
        (asana_imports.router, "/workspaces", ("integrations",)),
        (jira_imports.router, "/workspaces", ("integrations",)),
        (app_approvals.router, "/workspaces", ("integrations",)),
    ]


def _integrations_unprefixed_routers(settings: "Any") -> "Sequence[APIRouter]":
    """The routes GitHub, GitLab, Slack and Discord themselves call, plus the three consumers.

    The callback and the webhook receiver are unprefixed here because they sit
    outside the workspace prefix: neither names a workspace, one being pre-install
    and the other resolving the tenant from the installation id instead. They carry
    their own `/api` inside the router, so the gateway sees `/api/github/...`.
    """
    from app.domains.integrations.consumers.dispatch import build_router as build_dispatch_router
    from app.domains.integrations.consumers.events import build_router as build_events_router
    from app.domains.integrations.consumers.stream import build_router as build_stream_router
    from app.domains.integrations.endpoints import discord, github, gitlab, slack
    from app.domains.integrations.mcp import endpoint as mcp

    return [
        github.router,
        gitlab.public_router,
        slack.public_router,
        discord.public_router,
        mcp.router,
        build_events_router(),
        build_dispatch_router(),
        build_stream_router(),
    ]


_DISCUSSION_REPOSITORIES = ("comments", "reactions", "attachments", "agent_sessions", "subscriptions", "activity")

_DISCUSSION_READ_REPOSITORIES = (
    "memberships",
    "workspaces",
    "users",
    "teams",
    "issues",
    "api_keys",
    "planning",
    "documents",
    "custom_emoji",
)
"""What the discussion image reads.

`planning` and `documents` are for comments on a document, whose visibility is
decided against the project, initiative or team the document sits under.
"""

_INTEGRATIONS_REPOSITORIES = (
    "github",
    "idempotency",
    "team_config",
    "issues",
    "comments",
    "reactions",
    "attachments",
    "agent_sessions",
    "counters",
    "activity",
    "planning",
    "releases",
    "documents",
    "customers",
    "relations",
    "subscriptions",
    "teams",
    "memberships",
    "workspaces",
    "invites",
    "views",
    "inbox",
    "audit",
    "agent_profiles",
    "agent_sessions",
)
"""What the integrations image writes.

Everything past `github` is for the MCP tools, which create and edit issues,
projects, cycles, teams, members, invites, saved views and the caller's inbox
through the same shared write paths the product routes use. They edit, delete and
react to comments and manage an issue's URL links as the discussion routes do,
record and read the workspace audit log as those paths do, and keep the caller's
own agent profiles with the trail each save, restore and delete leaves.
"""

_INTEGRATIONS_READ_REPOSITORIES = (
    "users",
    "custom_emoji",
    "api_keys",
    "oauth_links",
    "search_index",
    "realtime_connections",
    "realtime_presence",
)
"""What the integrations image reads and never writes.

`realtime_connections` and `realtime_presence` are here so the image carries the
repositories its WebSocket and stream consumers write under their own grants. No
route of the domain's own function reaches them.
"""


def _planning_routers() -> "Sequence[RouterSpec]":
    """The planning domain: cycles, projects, initiatives and the workspace roadmap.

    Every path is nested under a workspace rather than a team, because the
    roadmap spans teams and a cycle is reached by its own id with the team
    riding along as a query parameter, so each route decides visibility against the
    team the row actually belongs to.
    """
    from app.domains.planning.endpoints import (
        customers,
        cycle_calendar,
        cycles,
        documents,
        initiatives,
        milestones,
        project_labels,
        project_links,
        project_statuses,
        project_updates,
        projects,
        pulse,
        roadmap,
    )

    return [
        (cycle_calendar.router, "/workspaces", ("planning",)),
        (cycles.router, "/workspaces", ("planning",)),
        (projects.router, "/workspaces", ("planning",)),
        (project_labels.router, "/workspaces", ("planning",)),
        (project_statuses.router, "/workspaces", ("planning",)),
        (milestones.router, "/workspaces", ("planning",)),
        (project_links.router, "/workspaces", ("planning",)),
        (project_updates.router, "/workspaces", ("planning",)),
        (documents.router, "/workspaces", ("planning",)),
        (customers.router, "/workspaces", ("planning",)),
        (initiatives.router, "/workspaces", ("planning",)),
        (roadmap.router, "/workspaces", ("planning",)),
        (pulse.router, "/workspaces", ("planning",)),
    ]


def _planning_unprefixed_routers(settings: "Any") -> "Sequence[APIRouter]":
    """The rollup consumer's route, at the adapter's pass-through path.

    Included here so the merged document and the local stack serve the same surface
    the deployed consumer function does. The consumer also has an entrypoint of its
    own, which is what that function runs; this is the composition root that holds
    the two in step.
    """
    from app.domains.planning.consumers.rollup import build_router

    return [build_router()]


_PLANNING_REPOSITORIES = (
    "planning",
    "releases",
    "documents",
    "customers",
    "idempotency",
    "issues",
    "activity",
    "subscriptions",
    "counters",
    "audit",
)
"""What the planning image writes.

`issues`, `activity` and `subscriptions` are for completing or canceling a
project, which can move or cancel its open issues through the issue patch path,
for converting a milestone into a project, which moves its issues the same way,
and for a project made from a template, whose issues go through the issue create
path, which allocates their keys from `counters`. `audit` records an
initiative's lead team changing.
"""

_PLANNING_READ_REPOSITORIES = (
    "memberships",
    "custom_emoji",
    "workspaces",
    "users",
    "teams",
    "team_config",
    "api_keys",
)

_ADMIN_REPOSITORIES = ("idempotency",)

_ADMIN_READ_REPOSITORIES = ("users",)


DOMAINS = DomainRegistry(
    [
        Domain(
            name="identity",
            title="Standupless identity",
            load_routers=_identity_routers,
            load_unprefixed_routers=_identity_unprefixed_routers,
            requires_secrets=("SECRET_KEY",),
            repositories=_IDENTITY_REPOSITORIES,
            read_repositories=_IDENTITY_READ_REPOSITORIES,
        ),
        Domain(
            name="workspaces",
            title="Standupless workspaces",
            load_routers=_workspaces_routers,
            repositories=_WORKSPACES_REPOSITORIES,
            read_repositories=_WORKSPACES_READ_REPOSITORIES,
        ),
        Domain(
            name="teams",
            title="Standupless teams",
            load_routers=_teams_routers,
            load_unprefixed_routers=_teams_unprefixed_routers,
            repositories=_TEAMS_REPOSITORIES,
            read_repositories=_TEAMS_READ_REPOSITORIES,
        ),
        Domain(
            name="issues",
            title="Standupless issues",
            load_routers=_issues_routers,
            load_unprefixed_routers=_issues_unprefixed_routers,
            repositories=_ISSUES_REPOSITORIES,
            read_repositories=_ISSUES_READ_REPOSITORIES,
        ),
        Domain(
            name="views",
            title="Standupless views",
            load_routers=_views_routers,
            load_unprefixed_routers=_views_unprefixed_routers,
            repositories=_VIEWS_REPOSITORIES,
            read_repositories=_VIEWS_READ_REPOSITORIES,
        ),
        Domain(
            name="discussion",
            title="Standupless discussion",
            load_routers=_discussion_routers,
            requires_secrets=("SECRET_KEY",),
            repositories=_DISCUSSION_REPOSITORIES,
            read_repositories=_DISCUSSION_READ_REPOSITORIES,
        ),
        Domain(
            name="planning",
            title="Standupless planning",
            load_routers=_planning_routers,
            load_unprefixed_routers=_planning_unprefixed_routers,
            repositories=_PLANNING_REPOSITORIES,
            read_repositories=_PLANNING_READ_REPOSITORIES,
        ),
        Domain(
            name="integrations",
            title="Standupless integrations",
            load_routers=_integrations_routers,
            load_unprefixed_routers=_integrations_unprefixed_routers,
            requires_secrets=("SECRET_KEY",),
            repositories=_INTEGRATIONS_REPOSITORIES,
            read_repositories=_INTEGRATIONS_READ_REPOSITORIES,
        ),
        Domain(
            name="admin",
            title="Standupless admin",
            load_routers=_admin_routers,
            requires_secrets=("SECRET_KEY",),
            repositories=_ADMIN_REPOSITORIES,
            read_repositories=_ADMIN_READ_REPOSITORIES,
        ),
    ]
)
"""Every deployable domain, in registration order, as the package's immutable registry."""

DOMAIN_NAMES: Tuple[str, ...] = DOMAINS.names

ENTRYPOINT_MODULES: Dict[str, str] = DOMAINS.entrypoint_modules
