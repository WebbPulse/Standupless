"""The signed `state` that carries a workspace through the GitHub install redirect.

The same shape as the M3 upload ticket and for the same reason: the callback is
reached with no session, by a browser GitHub redirected, so something in the request
has to name the workspace and be unforgeable. A signed token does that, and its
`nonce` is claimed in `idempotency` only when the callback redeems it, so an install
that is started and abandoned leaves no row while a redeemed state cannot be
redeemed twice.

The audience is pinned to this one use, so an upload ticket cannot be replayed as an
install state even though both are signed with the same application secret.

A signed state alone proves only that some admin started a flow, not that the browser
coming back is theirs: a provider URL forwarded to an admin elsewhere would bind that
person's install to the sender's workspace. So a flow started from the web app also
sets a short lived cookie on the API origin holding a random binder, the state carries
the binder's hash, and the callback refuses a state whose browser cannot show the binder.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Protocol
from urllib.parse import urlsplit

import jwt
from fastapi import Request, Response
from webbpulse.security import DEFAULT_ALGORITHM, ExpiredToken, InvalidToken, create_token, decode_token

from app.common.core.config import settings

STATE_AUDIENCE = "standupless.github-install"

NONCE_SCOPE = "github-install-state"

PLATFORM_SCOPE = "_platform"

STATE_TTL_SECONDS = 600
"""Ten minutes, which is an install flow rather than a session.

Short because the token authenticates the callback outright: the window in which a
leaked state could be redeemed by someone else is exactly this.
"""


BINDER_CLAIM = "bh"


@dataclass(frozen=True)
class Binding:
    """The cookie that ties one flow's state to the browser that started it.

    Attributes:
        cookie: The cookie's name, distinct per flow so two flows started side by
            side do not overwrite each other's binder.
        callback_path: The callback path under the API origin, which is the only
            path the browser sends the cookie to.
    """

    cookie: str
    callback_path: str

    def path(self) -> str:
        """The cookie's `Path`, the callback path under whatever path the API origin carries.

        Returns:
            The absolute path the cookie is scoped to.
        """
        return urlsplit(settings.api_base_url).path.rstrip("/") + self.callback_path


GITHUB_BINDING = Binding("standupless_github_install", "/api/github/callback")

SLACK_BINDING = Binding("standupless_slack_install", "/api/slack/oauth/callback")

DISCORD_INSTALL_BINDING = Binding("standupless_discord_install", "/api/discord/oauth/callback")

DISCORD_LINK_BINDING = Binding("standupless_discord_link", "/api/discord/oauth/callback")


class StateError(Exception):
    """A state was absent, malformed, expired, already redeemed or signed for another purpose."""


class _Claims(Protocol):
    """The slice of the idempotency repository a redemption needs."""

    def claim(self, workspace_id: str, scope: str, key: str, *, ttl_seconds: float = ...) -> bool:
        """Claim one key, answering whether this caller won it."""
        ...


def new_binder() -> str:
    """A fresh random binder for one browser's flow.

    Returns:
        An unguessable URL safe string.
    """
    return secrets.token_urlsafe(32)


def _binder_hash(binder: str) -> str:
    """The hash of a binder that a state carries in place of the binder itself.

    Args:
        binder: The binder the browser holds.

    Returns:
        The binder's SHA-256 as hex.
    """
    return hashlib.sha256(binder.encode("utf-8")).hexdigest()


def bind_browser(response: Response, binding: Binding, binder: str) -> None:
    """Set the cookie that lets only this browser redeem the state minted with `binder`.

    HttpOnly so page script cannot read it, Secure, and SameSite=Lax so the
    provider's top level redirect back to the callback still carries it.

    Args:
        response: The response that hands the browser its install or link URL.
        binding: The flow the cookie belongs to.
        binder: The binder the state was minted with.
    """
    response.set_cookie(
        binding.cookie,
        binder,
        max_age=STATE_TTL_SECONDS,
        path=binding.path(),
        secure=True,
        httponly=True,
        samesite="lax",
    )


def browser_binder(request: Request, binding: Binding) -> str:
    """The binder the browser presented for one flow, or `""`.

    Args:
        request: The callback request.
        binding: The flow whose cookie to read.

    Returns:
        The cookie's value, empty when the browser sent none.
    """
    return request.cookies.get(binding.cookie, "")


def release_browser(response: Response, binding: Binding) -> None:
    """Clear a flow's binder cookie once its callback has answered.

    Args:
        response: The callback's response.
        binding: The flow whose cookie to clear.
    """
    response.delete_cookie(binding.cookie, path=binding.path(), secure=True, httponly=True, samesite="lax")


def mint_state(
    workspace_id: str,
    user_id: str,
    *,
    audience: str = STATE_AUDIENCE,
    extra: Mapping[str, str] | None = None,
    binder: str = "",
) -> tuple[str, datetime]:
    """A signed state binding this install to one workspace, and when it expires.

    `audience` names the install flow, so a state minted for one App is refused by
    another's callback, and `extra` carries the few plain claims a callback needs
    to send the browser back where it started.

    Args:
        workspace_id: The workspace the flow binds to.
        user_id: Who started the flow.
        audience: The flow the state is for.
        extra: Plain claims the callback reads back.
        binder: The browser binder from `new_binder`, whose hash the state carries;
            empty only for a flow that never passes through the web app.

    Returns:
        The signed state and when it expires.
    """
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=STATE_TTL_SECONDS)
    bound = {BINDER_CLAIM: _binder_hash(binder)} if binder else {}
    token = create_token(
        {
            **(extra or {}),
            **bound,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "nonce": secrets.token_urlsafe(16),
        },
        settings.SECRET_KEY,
        expires_in=timedelta(seconds=STATE_TTL_SECONDS),
        audience=audience,
    )
    return token, expires_at


def read_state(state: str, *, audience: str = STATE_AUDIENCE) -> Mapping[str, Any]:
    """The claims of a valid state, or `StateError`.

    Every failure is the same exception with no detail, because the caller is
    unauthenticated and the difference between "expired" and "forged" is not
    something an unauthenticated caller is owed.
    """
    if not state:
        raise StateError("missing state")
    try:
        claims = decode_token(
            state,
            settings.SECRET_KEY,
            audience=audience,
            require=["exp", "iat", "workspace_id", "user_id", "nonce"],
        )
    except (ExpiredToken, InvalidToken) as error:
        raise StateError("invalid state") from error
    workspace_id = str(claims.get("workspace_id", ""))
    if not workspace_id:
        raise StateError("invalid state")
    return claims


def _binder_matches(claims: Mapping[str, Any], binder: str) -> bool:
    """Whether the browser's binder is the one the state was minted with.

    Args:
        claims: The state's verified claims.
        binder: The binder the browser presented.

    Returns:
        True only when the state carries a binder hash and the binder hashes to it.
    """
    expected = str(claims.get(BINDER_CLAIM, ""))
    if not expected or not binder:
        return False
    return hmac.compare_digest(expected, _binder_hash(binder))


def redeem_state(
    state: str,
    idempotency: _Claims,
    *,
    binder: str,
    audience: str = STATE_AUDIENCE,
    nonce_scope: str = NONCE_SCOPE,
    bound: bool = True,
) -> Mapping[str, Any]:
    """The claims of a valid state that has not been redeemed before, or `StateError`.

    The nonce claim outlives the token, so a state replayed from a browser history
    inside its ten minutes finds the claim already taken. The binder is checked
    before the nonce is claimed, so a state forwarded to another browser is refused
    without spending it.

    Args:
        state: The state the callback carried.
        idempotency: Where the nonce is claimed.
        binder: The binder the browser presented, `""` when it sent none.
        audience: The flow the state must be for.
        nonce_scope: The idempotency scope the flow's nonces are claimed in.
        bound: False only for a flow that never passes through the web app and
            proves its person another way.

    Returns:
        The state's claims.

    Raises:
        StateError: The state is unusable, belongs to another browser, or was redeemed.
    """
    claims = read_state(state, audience=audience)
    if bound and not _binder_matches(claims, binder):
        raise StateError("state started in another browser")
    nonce = str(claims.get("nonce", ""))
    if not nonce or not idempotency.claim(PLATFORM_SCOPE, nonce_scope, nonce, ttl_seconds=STATE_TTL_SECONDS * 2):
        raise StateError("state already redeemed")
    return claims


def state_hint(state: str, *, audience: str = STATE_AUDIENCE) -> Mapping[str, Any]:
    """The claims a state was minted with, even when it has expired or been redeemed.

    Only ever used to choose which settings page a refused callback lands on, so an
    admin whose state went stale is sent back to their own workspace rather than to
    the workspace list. The signature is still checked, so a forged state names
    nothing.
    """
    try:
        claims = jwt.decode(
            state,
            settings.SECRET_KEY,
            algorithms=[DEFAULT_ALGORITHM],
            audience=audience,
            options={"verify_exp": False},
        )
    except jwt.PyJWTError:
        return {}
    return claims


def workspace_hint(state: str, *, audience: str = STATE_AUDIENCE) -> str:
    """The workspace id `state_hint` reads, or `""`."""
    return str(state_hint(state, audience=audience).get("workspace_id", ""))
