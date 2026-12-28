"""Recording a GitHub App installation and keeping its repository rows current.

Shared by the callback, which records an install the first time, and the events
consumer, which keeps it current as repositories are added or removed and removes
it on uninstall. Both need the same write, and two spellings of it would drift.

Every path that learns a repository's visibility also enforces the rule that a
public repository never syncs two ways unless the team allowed it: a team's
private issues written back to a public repository would be published. A two way
link whose repository turns out public drops to `github_to_standupless`, and the
team's activity records why, unless the link has `allow_public_two_way` on.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from webbpulse.dynamodb import ConditionFailed

from app.common.api.dependencies.repositories import Repositories
from app.common.core.config import settings
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.github import Installation, Repository_, RepositoryReleaseSource, install_key, repo_key
from app.domains.integrations import github_api
from app.domains.integrations.install_admin import NOT_ADMIN, is_current_admin

if TYPE_CHECKING:  # pragma: no cover
    from webbpulse.integrations.github import AppInstallation, GitHubAppClient

_log = logging.getLogger(__name__)


FRESHNESS_SKEW = timedelta(minutes=2)
"""How far GitHub's clock may lag this one when comparing an install to its state."""


class BindRejected(Exception):
    """An installation that cannot be bound to the workspace that asked, with the reason.

    `reason` is the outcome the settings page is sent back with, so it is one of a
    short fixed list rather than free text.
    """

    def __init__(self, reason: str) -> None:
        """Keep the outcome code as the message and as an attribute."""
        super().__init__(reason)
        self.reason = reason


def _stamp(details: object, name: str) -> datetime | None:
    """A timestamp field of an installation, or `None` when it is absent or unreadable.

    Read by name because GitHub reports `created_at` and `updated_at` on every
    installation while the shared `AppInstallation` does not carry them yet. An
    installation without them has no freshness to prove, so the check below fails
    closed to `stale` rather than binding something it cannot date.
    """
    value = getattr(details, name, None)
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _read_installation(client: GitHubAppClient, installation_id: str) -> AppInstallation:
    """The installation as GitHub reports it to this App, or `BindRejected`.

    Read with the App JWT, so an id that belongs to another App, or to nothing, is a
    404 here. That is what turns the unauthenticated `installation_id` GitHub puts in
    the redirect into something this product can trust.
    """
    try:
        details = client.get_app_installation(installation_id)
    except github_api.GitHubNotFound as error:
        raise BindRejected("not_found") from error
    app_id = str(details.app_id or "")
    if app_id and settings.GITHUB_APP_ID and app_id != str(settings.GITHUB_APP_ID):
        raise BindRejected("not_found")
    return details


def _gone(client: GitHubAppClient, installation_id: str) -> bool:
    """Whether GitHub answers that an installation no longer exists for this App."""
    try:
        _read_installation(client, installation_id)
    except BindRejected:
        return True
    except github_api.GitHubError:
        return False
    return False


def _installation_row(
    workspace_id: str,
    installation_id: str,
    details: AppInstallation,
    *,
    installed_by: str,
    installed_at: datetime | None,
) -> Installation:
    """The stored row for one installation, built from GitHub's own record of it."""
    account_login = details.account_login
    account_type = details.account_type or "Organization"
    html_url = details.html_url or github_api.manage_url(installation_id, account_login, account_type)
    return Installation(
        workspace_id=workspace_id,
        github_key=install_key(installation_id),
        installation_id=installation_id,
        account_login=account_login,
        account_type=account_type,
        repository_selection=details.repository_selection or "selected",
        html_url=html_url,
        avatar_url=details.account_avatar_url,
        installed_by=installed_by,
        installed_at=installed_at or utc_now(),
        suspended_at=details.suspended_at,
    )


def bind_installation(
    repositories: Repositories,
    workspace_id: str,
    installation_id: str,
    *,
    installed_by: str,
    state_issued_at: datetime,
    user_verified: bool = False,
) -> str:
    """Bind a just finished install to the workspace whose signed state came back.

    Answers `installed` or `updated`, or raises `BindRejected` naming why not. The
    person who started the install must be an admin of the workspace now, not only
    when the state was minted, which is checked before GitHub is asked anything. The
    installation must be this App's, must not already belong to another workspace,
    and the workspace must not already hold a different one. An installation not yet
    bound anywhere must also have been created after the state was minted, judged
    by GitHub's `created_at` alone because `updated_at` moves on any settings save:
    the redirect's `installation_id` is attacker controlled, and without that an
    admin could name somebody else's unclaimed installation and read its
    repositories into their own workspace. `user_verified` means GitHub confirmed,
    through the user authorization that followed the install, that the person who
    came back can reach this installation, which is the stronger proof and makes the
    freshness check unnecessary.

    A workspace still holding an installation GitHub no longer knows, because the
    uninstall webhook has not landed yet, is cleared so a reinstall can bind.
    """
    if not is_current_admin(repositories, workspace_id, installed_by):
        raise BindRejected(NOT_ADMIN)
    with github_api.app_client() as client:
        return _bind(
            client,
            repositories,
            workspace_id,
            installation_id,
            installed_by=installed_by,
            state_issued_at=state_issued_at,
            user_verified=user_verified,
        )


def _bind(
    client: GitHubAppClient,
    repositories: Repositories,
    workspace_id: str,
    installation_id: str,
    *,
    installed_by: str,
    state_issued_at: datetime,
    user_verified: bool,
) -> str:
    """`bind_installation` against one open client, so every GitHub read shares its token."""
    details = _read_installation(client, installation_id)

    owner = repositories.github.installation_by_id(installation_id)
    if owner is not None and owner.workspace_id != workspace_id:
        raise BindRejected("taken")

    current = repositories.github.get_installation(workspace_id)
    if current is not None and current.installation_id != installation_id:
        if not _gone(client, current.installation_id):
            raise BindRejected("already_connected")
        remove_installation(repositories, workspace_id)

    if owner is None and not user_verified:
        floor = state_issued_at - FRESHNESS_SKEW
        created_at = _stamp(details, "created_at")
        if created_at is None or created_at < floor:
            raise BindRejected("stale")
    if owner is None:
        row = _installation_row(workspace_id, installation_id, details, installed_by=installed_by, installed_at=None)
        try:
            repositories.github.create_installation(row)
        except ConditionFailed as error:
            raise BindRejected("taken") from error
        sync_repositories(repositories, workspace_id, installation_id, client=client)
        return "installed"

    row = _installation_row(
        workspace_id,
        installation_id,
        details,
        installed_by=owner.installed_by,
        installed_at=owner.installed_at,
    )
    repositories.github.put_installation(row)
    sync_repositories(repositories, workspace_id, installation_id, client=client)
    return "updated"


def refresh_installation(repositories: Repositories, installation_id: str) -> str:
    """Re-read a bound installation from GitHub after its settings changed there.

    Answers the workspace it belongs to, or an empty string when none does. Safe to
    run without a session because everything it writes comes from GitHub's answer to
    this App, never from the caller.
    """
    owner = repositories.github.installation_by_id(installation_id)
    if owner is None:
        return ""
    try:
        with github_api.app_client() as client:
            details = _read_installation(client, installation_id)
            repositories.github.put_installation(
                _installation_row(
                    owner.workspace_id,
                    installation_id,
                    details,
                    installed_by=owner.installed_by,
                    installed_at=owner.installed_at,
                )
            )
            sync_repositories(repositories, owner.workspace_id, installation_id, client=client)
    except (BindRejected, github_api.GitHubError):
        _log.warning(
            "Could not refresh a bound installation.",
            extra={"event": "integrations.install_refresh_failed"},
        )
    return owner.workspace_id


def set_suspended(repositories: Repositories, workspace_id: str, suspended_at: datetime | None) -> None:
    """Mark the workspace's installation suspended on GitHub, or clear the mark."""
    installation = repositories.github.get_installation(workspace_id)
    if installation is None:
        return
    repositories.github.put_installation(installation.model_copy(update={"suspended_at": suspended_at}))


def set_repository_selection(repositories: Repositories, workspace_id: str, selection: str) -> None:
    """Record whether the installation covers every repository or a chosen few."""
    installation = repositories.github.get_installation(workspace_id)
    if installation is None or not selection or installation.repository_selection == selection:
        return
    repositories.github.put_installation(installation.model_copy(update={"repository_selection": selection}))


def _store_repository(
    repositories: Repositories,
    workspace_id: str,
    installation_id: str,
    entry: Mapping[str, Any],
    previous: Repository_ | None,
) -> Repository_:
    """Store one repository row from GitHub's repository object, keeping the team and release source already set.

    A public repository also drops a two way sync to one way, as every path that
    learns a repository's visibility does.
    """
    repository_id = str(entry.get("id", ""))
    stored = repositories.github.put_repository(
        Repository_(
            workspace_id=workspace_id,
            github_key=repo_key(repository_id),
            repository_id=repository_id,
            installation_id=installation_id,
            full_name=str(entry.get("full_name", "")),
            name=str(entry.get("name", "")),
            private=bool(entry.get("private", True)),
            default_branch=str(entry.get("default_branch", "main") or "main"),
            team_id=previous.team_id if previous is not None else None,
            linked_at=previous.linked_at if previous is not None else utc_now(),
            release_source=previous.release_source if previous is not None else RepositoryReleaseSource(),
        )
    )
    if not bool(entry.get("private", True)):
        demote_public_sync(repositories, workspace_id, repository_id)
    return stored


def _covers_every_repository(installation: Installation) -> bool:
    """Whether an installation covers every repository of its account and is not suspended."""
    return installation.repository_selection == "all" and installation.suspended_at is None


def adopt_delivered_repository(
    repositories: Repositories, workspace_id: str, installation_id: str, repository: Mapping[str, Any]
) -> bool:
    """Store a delivered repository the rows do not hold yet, when the installation covers every repository.

    GitHub sends no `installation_repositories` event for a repository created
    after an install that covers all of them, so the first delivery naming it,
    a `repository` created event or any later one, is how its row is learned.
    A delivery for a stored repository costs one read; a deleted repository is
    not adopted. Returns whether a row was stored.
    """
    repository_id = str(repository.get("id", "") or "")
    full_name = str(repository.get("full_name", "") or "")
    if not repository_id or not full_name or not repository_id.isdigit():
        return False
    if repositories.github.get_repository(workspace_id, repository_id) is not None:
        return False
    installation = repositories.github.get_installation(workspace_id)
    if installation is None or not _covers_every_repository(installation):
        return False
    if installation.installation_id != installation_id:
        return False
    entry = {**repository, "id": repository_id, "name": repository.get("name") or full_name.rsplit("/", 1)[-1]}
    _store_repository(repositories, workspace_id, installation_id, entry, None)
    _log.info("Stored a repository created after the install.", extra={"event": "integrations.repository_adopted"})
    return True


def find_live_repository(repositories: Repositories, workspace_id: str, reference: str) -> Repository_ | None:
    """A repository the stored rows miss but the installation can see, read from GitHub and stored.

    `reference` is a numeric id or an owner/name. Only an installation covering
    every repository of its account is asked, and the repository's owner must be
    that account: an installation token reads any public repository on GitHub,
    so without both checks a pin could reach a repository the App does not cover.
    Answers `None` when GitHub does not find it or cannot be asked.
    """
    from app.domains.integrations import github_issues

    installation = repositories.github.get_installation(workspace_id)
    if installation is None or not _covers_every_repository(installation):
        return None
    try:
        token = github_issues.installation_token(installation.installation_id)
        remote = github_issues.get_repository(token, reference)
    except (github_api.GitHubError, ValueError):
        _log.info("Could not read a repository from GitHub.", extra={"event": "integrations.repository_lookup_missed"})
        return None
    owner = remote.get("owner")
    login = str(owner.get("login", "") or "") if isinstance(owner, Mapping) else ""
    if not login or login.casefold() != installation.account_login.casefold():
        return None
    repository_id = str(remote.get("id", "") or "")
    if not repository_id.isdigit():
        return None
    previous = repositories.github.get_repository(workspace_id, repository_id)
    return _store_repository(repositories, workspace_id, installation.installation_id, remote, previous)


def sync_repositories(
    repositories: Repositories,
    workspace_id: str,
    installation_id: str,
    *,
    client: GitHubAppClient | None = None,
) -> int:
    """Make the stored repository rows match what the installation can see.

    Rows for repositories the installation lost are removed, so an issue key in a
    repository somebody revoked stops moving issues. The `team_id` a person set
    on a surviving row is preserved, because refreshing the list is not a reason to
    forget which team a repository feeds.

    `client` is the caller's open client when it has one, so a bind reads the
    installation and its repositories on one token; without one a client is built
    for this call and closed with it.
    """
    try:
        if client is not None:
            remote = client.list_installation_repositories(installation_id)
        else:
            with github_api.app_client() as own:
                remote = own.list_installation_repositories(installation_id)
    except github_api.GitHubError:
        _log.warning(
            "Could not list installation repositories.",
            extra={"event": "integrations.repository_sync_failed"},
        )
        return 0

    existing = {str(row.repository_id): row for row in repositories.github.list_repositories(workspace_id)}
    seen: set[str] = set()
    for entry in remote:
        repository_id = str(entry.get("id", ""))
        if not repository_id:
            continue
        seen.add(repository_id)
        _store_repository(repositories, workspace_id, installation_id, entry, existing.get(repository_id))

    for repository_id in set(existing) - seen:
        repositories.github.delete_repository(workspace_id, repository_id)

    return len(seen)


def apply_repository_changes(
    repositories: Repositories,
    workspace_id: str,
    installation_id: str,
    *,
    added: Iterable[Mapping[str, Any]],
    removed: Iterable[Mapping[str, Any]],
) -> None:
    """Apply an `installation_repositories` delta without a full refetch.

    The webhook carries the delta, so applying it directly keeps this off GitHub's
    API and out of its rate limit for what is a common event in a busy account.
    """
    for entry in added:
        repository_id = str(entry.get("id", ""))
        if not repository_id:
            continue
        previous = repositories.github.get_repository(workspace_id, repository_id)
        _store_repository(repositories, workspace_id, installation_id, entry, previous)

    for entry in removed:
        repository_id = str(entry.get("id", ""))
        if repository_id:
            repositories.github.delete_repository(workspace_id, repository_id)


def refresh_repository_names(repositories: Repositories, workspace_id: str, repository: Mapping[str, Any]) -> bool:
    """Carry a repository's current owner and name from a delivery onto the rows that display it.

    Every call to GitHub addresses a repository by id, so the stored names are for
    display only and a rename never breaks a call; this keeps what people see
    current. Reads first and writes only on a difference, so the common delivery
    costs two reads and repeating one changes nothing. Returns whether a row was
    updated.
    """
    repository_id = str(repository.get("id", "") or "")
    full_name = str(repository.get("full_name", "") or "")
    if not repository_id or not full_name:
        return False
    name = str(repository.get("name", "") or "") or full_name.rsplit("/", 1)[-1]
    changed = False
    stored = repositories.github.get_repository(workspace_id, repository_id)
    if stored is not None and (stored.full_name, stored.name) != (full_name, name):
        changed = repositories.github.rename_repository(workspace_id, repository_id, full_name, name) or changed
    config = repositories.github.team_sync_for_repository(workspace_id, repository_id)
    if config is not None and config.full_name != full_name:
        changed = (
            repositories.github.rename_team_sync(workspace_id, config.team_id, repository_id, full_name) or changed
        )
    if changed:
        _log.info("Refreshed a renamed repository's names.", extra={"event": "integrations.repository_renamed"})
    return changed


def visibility_private(repository: Mapping[str, Any]) -> bool | None:
    """Whether a repository payload says the repository is private, or `None` when it does not say."""
    private = repository.get("private")
    if isinstance(private, bool):
        return private
    visibility = repository.get("visibility")
    if isinstance(visibility, str) and visibility:
        return visibility != "public"
    return None


def demote_public_sync(repositories: Repositories, workspace_id: str, repository_id: str) -> bool:
    """Drop a two way team sync on a public repository to one way, recording it on the team.

    Returns whether a link was demoted. The demotion is a conditional write, so a
    repeated or racing delivery records the change once.
    """
    config = repositories.github.team_sync_for_repository(workspace_id, repository_id)
    if config is None or config.direction != "two_way" or config.allow_public_two_way:
        return False
    if not repositories.github.demote_team_sync(workspace_id, config.team_id, repository_id):
        return False
    repositories.activity.record_team_event(
        workspace_id,
        config.team_id,
        field="github_sync_direction",
        from_value="two_way",
        to_value="github_to_standupless",
        actor_id="github",
        actor_kind="github",
    )
    _log.info(
        "Dropped two way issue sync on a repository that is public.",
        extra={"event": "integrations.sync_demoted_public"},
    )
    return True


def refresh_repository_visibility(repositories: Repositories, workspace_id: str, repository: Mapping[str, Any]) -> bool:
    """Carry a repository's visibility from a delivery onto its row, and demote a two way sync when public.

    Writes only on a difference, so the common delivery costs the reads alone.
    Returns whether a team sync was demoted.
    """
    repository_id = str(repository.get("id", "") or "")
    private = visibility_private(repository)
    if not repository_id or private is None:
        return False
    stored = repositories.github.get_repository(workspace_id, repository_id)
    if stored is not None and stored.private != private:
        repositories.github.set_repository_private(workspace_id, repository_id, private)
    if private:
        return False
    return demote_public_sync(repositories, workspace_id, repository_id)


def remove_installation(repositories: Repositories, workspace_id: str) -> int:
    """Forget an installation and its repositories after an uninstall.

    Issue links are left in place: they are history of what happened, and deleting
    them would silently rewrite an issue's activity because somebody uninstalled an
    App. Webhook endpoints are left for the same reason they survive a manual
    disconnect, being the workspace's own outbound configuration.
    """
    return repositories.github.delete_installation(workspace_id)
