"""The monthly allowance of attachment bytes a workspace may download.

Attachments are read straight from S3, so the API sees a download only when it hands
out the URL. That moment takes the file's whole size from the workspace's month, from
the web, a share link and MCP alike. Exports, icons and emoji are never counted.

A download is allowed while anything is left, so the last one may pass the limit by one
file. A URL already handed out keeps working until it expires, so one reader can fetch
the same file again inside that window on a single charge.

Plans without a cap cost no read and no write here, and so does everything while Pro is
not on sale. When DynamoDB cannot be reached the download goes ahead uncounted, because
a reader losing an image is worse than a few uncounted bytes.
"""

from __future__ import annotations

import functools
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, status
from webbpulse.allowance import AllowanceDecision, MonthlyAllowance, month_resets_at

from app.common.core.config import settings
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.inbox import Notification, inbox_partition, instant, notification_id
from app.common.db.dynamo.workspaces import Workspace
from app.common.plan_limits import (
    DOWNLOADS_RESOURCE,
    byte_size,
    monthly_download_bytes_of,
    plan_limit_reached,
    plan_of,
)

WARNING_PERCENT: Final = 80
"""The share of the month's downloads at which a workspace's admins are told."""

WARNING_KIND: Final = "download_limit_near"
"""The inbox kind that tells an admin the month's downloads are running out."""

ADMIN_ROLES: Final = frozenset({"owner", "admin"})
"""The workspace roles told when downloads are running out."""

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DownloadUsage:
    """A capped workspace's downloads this month.

    Attributes:
        used_bytes: The bytes downloaded so far this month.
        limit_bytes: The bytes the plan allows each month.
        resets_at: When the next month starts, in UTC.
    """

    used_bytes: int
    limit_bytes: int
    resets_at: datetime

    @property
    def blocked(self) -> bool:
        """Whether the next download would be refused."""
        return self.used_bytes >= self.limit_bytes


@functools.lru_cache(maxsize=4)
def _allowance(prefix: str, endpoint_url: str | None) -> MonthlyAllowance:
    """The download counter over one environment's `rate-limits` table.

    Args:
        prefix: The environment's table prefix.
        endpoint_url: The DynamoDB endpoint, or None for the region's own.

    Returns:
        The counter, kept for the life of the process.
    """
    return MonthlyAllowance("downloads", on_error="open", prefix=prefix, endpoint_url=endpoint_url)


def download_allowance() -> MonthlyAllowance:
    """The download counter for this process's environment."""
    return _allowance(settings.dynamodb_table_prefix, settings.DYNAMODB_ENDPOINT_URL or None)


def reset_download_allowance() -> None:
    """Forget the counter, so a test that swaps the DynamoDB client starts clean."""
    _allowance.cache_clear()


def charge_download(repositories: Any, workspace_id: str, size_bytes: int | None) -> None:
    """Take one file's size from the workspace's month, or refuse the download.

    Args:
        repositories: The request's repositories, which read the workspace and write the
            admins' warning.
        workspace_id: The workspace that owns the file.
        size_bytes: The file's stored size. An unknown size counts as one byte, so an old
            row without one still stops at the limit.

    Raises:
        HTTPException: The 403 `plan_limit_reached` when the month's downloads are used up,
            with `resets_at` in its details.
    """
    if not settings.pro_on_sale:
        return
    workspace = repositories.workspaces.get(workspace_id)
    limit = monthly_download_bytes_of(workspace)
    if workspace is None or limit is None:
        return
    decision = download_allowance().take(workspace_id, max(1, size_bytes or 0), limit=limit, overshoot=True)
    if not decision.allowed:
        raise _refusal(workspace, decision)
    if decision.crossed(WARNING_PERCENT):
        _warn_admins(repositories, workspace, decision)


def download_usage(workspace: Workspace | None) -> DownloadUsage | None:
    """A workspace's downloads this month.

    Args:
        workspace: The workspace to read.

    Returns:
        The usage, or None when its plan has no download cap or the count cannot be read.
    """
    limit = monthly_download_bytes_of(workspace)
    if workspace is None or limit is None:
        return None
    try:
        used = download_allowance().used(workspace.id)
    except (BotoCoreError, ClientError):
        _log.exception(
            "The month's downloads could not be read.",
            extra={"event": "downloads.usage.failed", "workspace_id": workspace.id},
        )
        return None
    return DownloadUsage(used_bytes=used, limit_bytes=limit, resets_at=month_resets_at(utc_now()))


def downloads_blocked_until(repositories: Any, workspace_id: str) -> datetime | None:
    """When a workspace that used up its downloads gets them back.

    Args:
        repositories: The request's repositories.
        workspace_id: The workspace to read.

    Returns:
        The start of the next month, or None while downloads still work.
    """
    if not settings.pro_on_sale:
        return None
    usage = download_usage(repositories.workspaces.get(workspace_id))
    return usage.resets_at if usage is not None and usage.blocked else None


def _refusal(workspace: Workspace, decision: AllowanceDecision) -> HTTPException:
    """The 403 for a download past the limit, saying when downloads come back."""
    refusal = plan_limit_reached(
        plan_of(workspace),
        DOWNLOADS_RESOURCE,
        decision.limit,
        f"This workspace has used its {byte_size(decision.limit)} of attachment downloads for the month. "
        f"Downloads work again on {decision.resets_at:%B} {decision.resets_at.day}. "
        "Issues and comments are not affected.",
    )
    detail: Any = refusal.detail
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={**detail, "details": {**detail["details"], "resets_at": decision.resets_at.isoformat()}},
        headers={"Cache-Control": "no-store"},
    )


def _warn_admins(repositories: Any, workspace: Workspace, decision: AllowanceDecision) -> None:
    """Tell every owner and admin once that the month's downloads are running out.

    Only the download that passes the mark gets here, so it is told once. A failure is
    logged and never costs the reader the download that triggered it.
    """
    now = utc_now()
    try:
        for member in repositories.memberships.list_members(workspace.id, limit=5000):
            if member.role not in ADMIN_ROLES or member.is_suspended:
                continue
            repositories.inbox.create(
                Notification(
                    ws_user=inbox_partition(workspace.id, member.user_id),
                    notification_id=notification_id(
                        now, WARNING_KIND, member.user_id, f"{workspace.id}#{instant(decision.resets_at)}"
                    ),
                    workspace_id=workspace.id,
                    kind=WARNING_KIND,
                    issue_key="",
                    issue_title=(
                        f"{workspace.name} has used {WARNING_PERCENT}% of its "
                        f"{byte_size(decision.limit)} of attachment downloads this month"
                    ),
                    team_id="",
                    actor_id="",
                    actor_name="",
                    recipient_id=member.user_id,
                    created_at=now,
                    unread_at=instant(now),
                )
            )
    except Exception:
        _log.exception(
            "The download limit warning could not be stored.",
            extra={"event": "downloads.warning.failed", "workspace_id": workspace.id},
        )
