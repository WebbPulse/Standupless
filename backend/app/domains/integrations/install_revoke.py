"""Handing back the token of a chat install that was refused after its code was exchanged.

The exchange leaves a live token on the provider's side, so a refused install
revokes it. Revoking is best effort: a provider that refuses or does not answer
changes nothing about the refusal, and is logged and counted instead.
"""

from __future__ import annotations

import logging
from typing import Callable, Literal

from webbpulse.metrics import emit, metrics_enabled_from_env

from app.common.core.config import settings

_log = logging.getLogger(__name__)

Provider = Literal["slack", "discord"]

METRIC_NAMESPACE = "Standupless/Integrations"

REVOKE_FAILED_METRIC = "InstallRevokeFailed"


def revoke_refused(provider: Provider, revoke: Callable[[], None]) -> None:
    """Run one provider's revocation, logging and counting a failure rather than raising it.

    Only the type of the failure is logged, never its message, so nothing an error
    was built from can carry the token into a log.

    Args:
        provider: The provider whose install was refused.
        revoke: Revokes the exchanged token, raising when it was not revoked.
    """
    try:
        revoke()
    except Exception as error:
        _log.warning(
            "The token of a refused install could not be revoked.",
            extra={
                "event": f"integrations.{provider}.refused_install_revoke_failed",
                "error_type": type(error).__name__,
            },
        )
        emit(
            namespace=METRIC_NAMESPACE,
            metrics={REVOKE_FAILED_METRIC: 1},
            dimensions={"provider": provider},
            enabled=metrics_enabled_from_env(settings.APP_ENVIRONMENT),
        )
