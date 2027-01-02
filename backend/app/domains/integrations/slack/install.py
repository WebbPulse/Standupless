"""Binding a Slack install to a workspace, calling Slack as its bot, and forgetting it.

One workspace holds at most one Slack team, and one Slack team serves at most one
workspace, because every request Slack sends names only the Slack team and has to
resolve to exactly one tenant. A second workspace trying to install into a Slack
team another workspace holds is refused rather than silently moving it.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from webbpulse.identity.crypto import EnvelopeDecryptionFailed

from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.slack import SlackInstallation, slack_install_key
from app.domains.integrations.chat.destinations import turn_off
from app.domains.integrations.install_admin import NOT_ADMIN, is_current_admin
from app.domains.integrations.install_revoke import revoke_refused
from app.domains.integrations.slack import api
from app.domains.integrations.slack.tokens import TokenKeyMissing, open_token, sealed_fields

_log = logging.getLogger(__name__)

STATE_AUDIENCE = "standupless.slack-install"

NONCE_SCOPE = "slack-install-state"

MAX_CHANNEL_PAGES = 10

UNINSTALLED_REASON = "The Slack App was removed from the Slack workspace."

DISCONNECTED_REASON = "Slack was disconnected from this workspace."


class InstallRejected(Exception):
    """An OAuth answer that cannot be bound, with the outcome code the settings page shows."""

    def __init__(self, reason: str) -> None:
        """Carry the outcome code."""
        super().__init__(reason)
        self.reason = reason


class BotUnavailable(Exception):
    """The workspace has no installation, or its token will not open."""


def _slack_team_id(answer: Mapping[str, Any]) -> str:
    """The Slack team an `oauth.v2.access` answer names, or `""`."""
    team = answer.get("team") or {}
    return str(team.get("id", "") if isinstance(team, Mapping) else "")


def _serves_install(repositories: Repositories, workspace_id: str, slack_team_id: str) -> bool:
    """Whether a stored installation, this workspace's or another's, already uses the Slack team's bot."""
    if not slack_team_id:
        return False
    store = repositories.github.slack
    current = store.get(workspace_id)
    if current is not None and current.slack_team_id == slack_team_id:
        return True
    return bool(store.bound_workspace(slack_team_id))


def _revoke_exchanged(repositories: Repositories, workspace_id: str, answer: Mapping[str, Any]) -> None:
    """Revoke the token of a refused install, unless a stored installation depends on the same bot.

    A Slack team has one bot for the App, and `auth.revoke` deactivates it and takes
    it out of its channels, so revoking for a team that is already connected would
    break that connection.
    """
    token = str(answer.get("access_token", "") or "")
    if not token:
        return
    if _serves_install(repositories, workspace_id, _slack_team_id(answer)):
        _log.info(
            "Kept the token of a refused install, because the Slack team is already connected.",
            extra={"event": "integrations.slack.refused_install_revoke_skipped"},
        )
        return
    if not api.call("auth.revoke", token).get("revoked"):
        raise api.SlackError("not_revoked")


def bind(repositories: Repositories, workspace_id: str, user_id: str, answer: Mapping[str, Any]) -> SlackInstallation:
    """Record the `oauth.v2.access` answer as this workspace's installation, or `InstallRejected`.

    The person must be an admin of the workspace now, not only when the install started.
    Any failure revokes the exchanged token before it is raised, unless the Slack team
    is already connected.
    """
    try:
        return _bind(repositories, workspace_id, user_id, answer)
    except Exception:
        revoke_refused("slack", lambda: _revoke_exchanged(repositories, workspace_id, answer))
        raise


def _bind(repositories: Repositories, workspace_id: str, user_id: str, answer: Mapping[str, Any]) -> SlackInstallation:
    """Check and store one exchanged answer, or `InstallRejected`."""
    if not is_current_admin(repositories, workspace_id, user_id):
        raise InstallRejected(NOT_ADMIN)
    if answer.get("is_enterprise_install"):
        raise InstallRejected("enterprise_unsupported")
    team = answer.get("team") or {}
    slack_team_id = _slack_team_id(answer)
    token = str(answer.get("access_token", ""))
    if not slack_team_id or not token or answer.get("token_type", "bot") != "bot":
        raise InstallRejected("error")
    store = repositories.github.slack
    holder = store.bound_workspace(slack_team_id)
    if holder and holder != workspace_id:
        raise InstallRejected("slack_team_taken")
    try:
        sealed = sealed_fields(workspace_id, slack_team_id, token)
    except TokenKeyMissing as error:
        raise InstallRejected("not_configured") from error
    now = utc_now()
    previous = store.get(workspace_id)
    installation = SlackInstallation(
        workspace_id=workspace_id,
        github_key=slack_install_key(slack_team_id),
        slack_team_id=slack_team_id,
        slack_team_name=str(team.get("name", "")),
        bot_user_id=str(answer.get("bot_user_id", "")),
        app_id=str(answer.get("app_id", "")),
        scopes=[scope for scope in str(answer.get("scope", "")).split(",") if scope],
        installed_by=user_id,
        installed_at=previous.installed_at if previous and previous.slack_team_id == slack_team_id else now,
        updated_at=now,
        **sealed,
    )
    return store.put(installation)


def token_for(installation: SlackInstallation) -> str:
    """The bot token of an installation, or `BotUnavailable` when it will not open."""
    try:
        return open_token(installation)
    except (EnvelopeDecryptionFailed, TokenKeyMissing, UnicodeDecodeError) as error:
        raise BotUnavailable("the bot token could not be read") from error


def call(installation: SlackInstallation, method: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Call one Web API method as this installation's bot."""
    return api.call(method, token_for(installation), payload)


def list_channels(installation: SlackInstallation) -> list[dict[str, Any]]:
    """The channels the bot can post in: every public one, and the private ones it was invited to."""
    found: list[dict[str, Any]] = []
    cursor = ""
    for _ in range(MAX_CHANNEL_PAGES):
        payload: dict[str, Any] = {
            "types": "public_channel,private_channel",
            "exclude_archived": "true",
            "limit": 200,
        }
        if cursor:
            payload["cursor"] = cursor
        answer = call(installation, "conversations.list", payload)
        for channel in answer.get("channels") or []:
            if isinstance(channel, Mapping) and channel.get("id"):
                private = bool(channel.get("is_private"))
                if private and not channel.get("is_member"):
                    continue
                found.append({"id": str(channel["id"]), "name": str(channel.get("name", "")), "is_private": private})
        cursor = str((answer.get("response_metadata") or {}).get("next_cursor", "") or "")
        if not cursor:
            break
    return sorted(found, key=lambda channel: channel["name"])


def _turn_off_destinations(repositories: Repositories, workspace_id: str, reason: str, *, notify: bool) -> int:
    """Disable every destination that posts through the bot, which can no longer post."""
    return turn_off(repositories, workspace_id, "slack_app", reason, notify=notify)


def _forget_threads(repositories: Repositories, workspace_id: str) -> int:
    """Stop syncing the workspace's Slack threads, now that the bot can no longer post to them."""
    from app.domains.integrations.slack import threads

    return threads.forget_workspace(repositories, workspace_id)


def disconnect(repositories: Repositories, workspace_id: str) -> bool:
    """Revoke the bot token and forget the installation, at an admin's request."""
    installation = repositories.github.slack.get(workspace_id)
    if installation is None:
        return False
    try:
        call(installation, "auth.revoke")
    except (api.SlackError, BotUnavailable) as error:
        _log.info(
            "Revoking the Slack bot token did not succeed; forgetting it anyway.",
            extra={"event": "integrations.slack.revoke_failed", "reason": getattr(error, "code", "unreadable")},
        )
    repositories.github.slack.delete(workspace_id)
    _turn_off_destinations(repositories, workspace_id, DISCONNECTED_REASON, notify=False)
    _forget_threads(repositories, workspace_id)
    return True


def forget_team(repositories: Repositories, slack_team_id: str) -> bool:
    """Forget the installation of a Slack team that removed the App or revoked its token."""
    workspace_id = repositories.github.slack.bound_workspace(slack_team_id)
    if not workspace_id:
        return False
    repositories.github.slack.delete(workspace_id)
    _turn_off_destinations(repositories, workspace_id, UNINSTALLED_REASON, notify=True)
    _forget_threads(repositories, workspace_id)
    _log.info("Forgot a Slack installation Slack removed.", extra={"event": "integrations.slack.uninstalled"})
    return True
