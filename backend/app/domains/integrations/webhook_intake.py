"""What the GitHub and GitLab receivers share: a capped body read and a replay claim.

Both receivers are public routes that read attacker controlled bytes before they know
who sent them, so both hold the body to `MAX_BODY_BYTES` before verifying anything: a
declared `Content-Length` over it is refused unread, and the read itself stops at the
cap, so a missing or lying header cannot make the function buffer more.

The delivery id a provider sends is not covered by its signature or token check, so a
captured body replayed under a fresh id would pass a claim on the id alone. Each
receiver therefore claims the body's digest too, for as long as the provider itself
would redeliver.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sys

from fastapi import Request, Response, status

from app.common.api.dependencies.repositories import Repositories
from app.common.bounded_digits import ID_DIGITS, bounded_int

_log = logging.getLogger(__name__)

GITHUB_WEBHOOK_PATH = "/api/github/webhooks"
"""Where GitHub delivers webhooks, which `add_github_signature_gate` guards.

Declared here rather than beside the receiver, so the gate is installed without importing
the receiver's module and the routes it pulls in.
"""

MAX_BODY_BYTES = 10 * 1024 * 1024
"""The largest delivery read: API Gateway's own payload ceiling, and the cap WebbPulse Terraform applies."""

REPLAY_WINDOW_SECONDS = 3 * 86400.0
"""How long a delivery stays claimed: GitHub redelivers only deliveries from the past three days."""

PLATFORM_SCOPE = "_platform"
"""The sentinel workspace a delivery is claimed under.

A delivery arrives before anything has resolved which workspace it belongs to, so it
is claimed in one namespace rather than being claimed twice or claimed late.
"""


def _declared_length(request: Request) -> int | None:
    """The body size the `Content-Length` header declares.

    Args:
        request: The incoming request.

    Returns:
        The declared size, or `None` when the header is absent or not a number. A number too
        long to read answers `sys.maxsize`, which is over any cap.
    """
    raw = request.headers.get("content-length")
    if raw is None or not raw.strip().isdecimal():
        return None
    declared = bounded_int(raw.strip(), ID_DIGITS)
    return sys.maxsize if declared is None else declared


async def _read_capped(request: Request, limit: int) -> bytes | None:
    """The request body, read chunk by chunk.

    Args:
        request: The incoming request.
        limit: The most bytes to read.

    Returns:
        The body, or `None` as soon as it exceeds `limit` bytes.
    """
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def read_body(request: Request, limit: int = MAX_BODY_BYTES) -> bytes | None:
    """A delivery's body, or `None` when it is larger than `limit`.

    A declared length over the limit is refused without reading a byte, and an
    undeclared or understated one is refused as soon as the stream passes it.

    Args:
        request: The incoming request.
        limit: The most bytes to accept.

    Returns:
        The raw body, or `None` for one over `limit`.
    """
    declared = _declared_length(request)
    if declared is not None and declared > limit:
        return None
    return await _read_capped(request, limit)


def too_large(provider: str) -> Response:
    """The 413 answered for a delivery over the cap, before it is verified.

    Args:
        provider: The provider named in the log line, such as `github` or `gitlab`.

    Returns:
        A JSON 413 response.
    """
    _log.warning(
        "Refused an oversized webhook delivery.",
        extra={"event": f"integrations.{provider}.delivery_too_large"},
    )
    return Response(
        content=json.dumps({"error_code": "PAYLOAD_TOO_LARGE", "message": "The delivery is too large."}),
        media_type="application/json",
        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
    )


def body_digest(body: bytes) -> str:
    """The SHA-256 hex digest a delivery's body is claimed under.

    Args:
        body: The raw body.

    Returns:
        The lowercase hex digest.
    """
    return hashlib.sha256(body).hexdigest()


def claim_delivery(
    repositories: Repositories,
    *,
    delivery_scope: str,
    body_scope: str,
    delivery: str,
    digest: str,
    delivery_ttl_seconds: float = REPLAY_WINDOW_SECONDS,
) -> bool:
    """Claim a delivery by its id and by its body digest.

    The id is claimed first, so the provider's own redelivery loses there. A replay
    under a forged id then loses on the digest, and the id it took is released so
    the claim records nothing for a delivery that was refused. An empty id claims
    the digest alone.

    Args:
        repositories: The repositories, for `idempotency`.
        delivery_scope: The claim namespace for delivery ids.
        body_scope: The claim namespace for body digests.
        delivery: The provider's delivery id, or `""`.
        digest: The key the body is claimed under.
        delivery_ttl_seconds: How long the delivery id stays claimed.

    Returns:
        Whether both were unclaimed, so the delivery should be processed.
    """
    if delivery and not repositories.idempotency.claim(
        PLATFORM_SCOPE, delivery_scope, delivery, ttl_seconds=delivery_ttl_seconds
    ):
        return False
    if repositories.idempotency.claim(PLATFORM_SCOPE, body_scope, digest, ttl_seconds=REPLAY_WINDOW_SECONDS):
        return True
    if delivery:
        repositories.idempotency.release(PLATFORM_SCOPE, delivery_scope, delivery)
    return False


def release_delivery(
    repositories: Repositories, *, delivery_scope: str, body_scope: str, delivery: str, digest: str
) -> None:
    """Drop both claims `claim_delivery` took, so the provider's redelivery after a failure does the work.

    Args:
        repositories: The repositories, for `idempotency`.
        delivery_scope: The claim namespace for delivery ids.
        body_scope: The claim namespace for body digests.
        delivery: The provider's delivery id, or `""`.
        digest: The key the body was claimed under.
    """
    if delivery:
        repositories.idempotency.release(PLATFORM_SCOPE, delivery_scope, delivery)
    repositories.idempotency.release(PLATFORM_SCOPE, body_scope, digest)
