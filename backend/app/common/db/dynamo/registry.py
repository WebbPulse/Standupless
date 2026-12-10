"""One name per repository, and the table each one owns.

Entries are factories, never instances, so importing this catalogue constructs
no repository and reaches no DynamoDB client. `table` is the `TableSpec.suffix`.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Tuple


@dataclass(frozen=True)
class RepositorySpec:
    """Where a repository's class lives, and which table it owns.

    `module` and `class_name` are strings so reading this catalogue costs no
    import; `build()` is the only thing that imports.
    """

    name: str
    module: str
    class_name: str
    table: str

    def build(self, *, read_only: bool = False) -> Any:
        """Import the defining module and construct the repository.

        `read_only` injects a package repository that refuses writes, which is how
        a domain's `read_repositories` behave the way its `read_tables` grant does.
        """
        module = importlib.import_module(f"app.common.db.dynamo.{self.module}")
        cls = getattr(module, self.class_name)
        if not read_only:
            return cls()
        from app.common.db.dynamo.base import read_only_repository

        return cls(repository=read_only_repository(self.table))


def _spec(name: str, module: str, class_name: str, table: str) -> Tuple[str, RepositorySpec]:
    """Build one catalogue entry keyed by its repository name."""
    return name, RepositorySpec(name=name, module=module, class_name=class_name, table=table)


REPOSITORY_SPECS: Dict[str, RepositorySpec] = dict(
    [
        _spec("users", "users", "UserRepository", "users"),
        _spec("workspaces", "workspaces", "WorkspaceRepository", "workspaces"),
        _spec("memberships", "memberships", "MembershipRepository", "memberships"),
        _spec("invites", "invites", "InviteRepository", "invites"),
        _spec("teams", "teams", "TeamRepository", "teams"),
        _spec("team_config", "team_config", "TeamConfigRepository", "team_config"),
        _spec("alerts", "alerts", "AlertRepository", "alerts"),
        _spec("counters", "counters", "CounterRepository", "counters"),
        _spec("issues", "issues", "IssueRepository", "issues"),
        _spec("relations", "relations", "RelationRepository", "relations"),
        _spec("activity", "activity", "ActivityRepository", "activity"),
        _spec("views", "views", "ViewRepository", "views"),
        _spec("inbox", "inbox", "InboxRepository", "inbox"),
        _spec("search_index", "search_index", "SearchIndexRepository", "search_index"),
        _spec("comments", "comments", "CommentRepository", "comments"),
        _spec("reactions", "reactions", "ReactionRepository", "reactions"),
        _spec("attachments", "attachments", "AttachmentRepository", "attachments"),
        _spec("agent_sessions", "agent_sessions", "AgentSessionRepository", "attachments"),
        _spec("subscriptions", "subscriptions", "SubscriptionRepository", "subscriptions"),
        _spec("planning", "planning", "PlanningRepository", "planning"),
        _spec("releases", "releases", "ReleaseRepository", "planning"),
        _spec("documents", "documents", "DocumentRepository", "planning"),
        _spec("customers", "customers", "CustomerRepository", "planning"),
        _spec("custom_emoji", "custom_emoji", "CustomEmojiRepository", "planning"),
        _spec("github", "github", "GithubRepository", "github"),
        _spec("api_keys", "identity_stores", "ApiKeyStoreRepository", "api-keys"),
        _spec("share_links", "identity_stores", "ShareTokenStoreRepository", "share-tokens"),
        _spec("oauth_links", "identity_stores", "OAuthLinkStoreRepository", "oauth-links"),
        _spec("idempotency", "idempotency", "IdempotencyRepository", "idempotency"),
        _spec("audit", "audit", "AuditRepository", "audit"),
        _spec("agent_profiles", "agent_profiles", "AgentProfileRepository", "agent_profiles"),
        _spec(
            "realtime_connections",
            "realtime_connections",
            "RealtimeConnectionRepository",
            "realtime_connections",
        ),
        _spec("realtime_presence", "realtime_presence", "RealtimePresenceRepository", "realtime_presence"),
    ]
)

ALL_REPOSITORY_NAMES: Tuple[str, ...] = tuple(REPOSITORY_SPECS)


def tables_for(repositories: Iterable[str]) -> Tuple[str, ...]:
    """The table suffixes these repositories reach, sorted and deduplicated.

    Read by the `Domain` descriptor so the domain's declared data surface and the
    Terraform IAM policy cannot disagree.
    """
    return tuple(sorted({REPOSITORY_SPECS[name].table for name in repositories}))
