"""Recognising a signed GitHub delivery before the rate limiter counts it.

GitHub sends every delivery from a few shared addresses, so the per-IP allowance counted
all of them together, and each count is a DynamoDB write. `SignedDeliveryMiddleware` runs
outside the limiter, checks the signature in memory and marks the requests that pass, and
the limiter lets a marked request through uncounted.

It never refuses anything. A delivery that is unsigned, forged or too large goes on
unmarked, so it is counted per IP and then refused by `GitHubSignatureMiddleware`, which
verifies every delivery again and stays the only gate in front of the receiver.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.common.bounded_digits import ID_DIGITS, bounded_int

__all__ = ["SignedDeliveryMiddleware", "is_signed_delivery"]

_SIGNED_SCOPE_KEY: Final = "standupless.signed_github_delivery"


def is_signed_delivery(scope: Scope) -> bool:
    """Whether `SignedDeliveryMiddleware` verified this request's signature.

    The mark lives in the ASGI scope under a key no server fills from the request, so a
    caller cannot set it.

    Args:
        scope: The ASGI connection scope.

    Returns:
        True only for a delivery whose body the webhook secret signed.
    """
    return scope.get(_SIGNED_SCOPE_KEY) is True


class SignedDeliveryMiddleware:
    """Mark each POST to one path whose body the webhook secret signed.

    The body is held to `max_body_bytes` before anything is verified: a declared length
    over the cap is not read at all, and reading stops as soon as the cap is crossed.
    Whatever was read is replayed, so the application sees the request as it arrived.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        path: str,
        secret: Callable[[], str],
        max_body_bytes: int,
    ) -> None:
        """Wrap `app`, checking requests to `path`.

        Args:
            app: The application every request goes on to.
            path: The webhook route's full path.
            secret: Returns the webhook secret, or `""` while none is configured.
            max_body_bytes: The largest body read, in bytes.
        """
        self.app = app
        self.path = path
        self.secret = secret
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Mark the request when its signature verifies, then pass it on either way.

        Args:
            scope: The ASGI connection scope.
            receive: The server's receive channel.
            send: The server's send channel.
        """
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != self.path:
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        secret = self.secret()
        if not secret or _declares_over(headers, self.max_body_bytes):
            await self.app(scope, receive, send)
            return
        messages, body = await self._read(receive)
        if body is not None and _signed(body, headers, secret):
            scope[_SIGNED_SCOPE_KEY] = True
        await self.app(scope, _replay(messages, receive), send)

    async def _read(self, receive: Receive) -> tuple[list[Message], bytes | None]:
        """Read the body up to the cap.

        Args:
            receive: The server's receive channel.

        Returns:
            The messages read, and the whole body, or `None` when it crossed the cap or
            the caller disconnected.
        """
        messages: list[Message] = []
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] != "http.request":
                return messages, None
            chunk = bytes(message.get("body", b""))
            size += len(chunk)
            if size > self.max_body_bytes:
                return messages, None
            chunks.append(chunk)
            if not message.get("more_body", False):
                return messages, b"".join(chunks)


def _declares_over(headers: Headers, limit: int) -> bool:
    """Whether the `Content-Length` header declares more than `limit` bytes.

    A number too long to read counts as over. A value that is not a number declares nothing,
    so the body is read and held to the cap as it arrives.

    Args:
        headers: The request headers.
        limit: The largest body accepted, in bytes.

    Returns:
        True when the declared size is over the limit.
    """
    declared = headers.get("content-length", "").strip()
    if not declared.isdecimal():
        return False
    size = bounded_int(declared, ID_DIGITS)
    return size is None or size > limit


def _signed(body: bytes, headers: Headers, secret: str) -> bool:
    """Whether the GitHub signature header verifies for `body`.

    Args:
        body: The raw request body.
        headers: The request headers.
        secret: The webhook secret.

    Returns:
        True when the signature matches.
    """
    from webbpulse.http import SignatureMismatch, verify_hmac_signature
    from webbpulse.http.webhook_signature import GITHUB_SIGNATURE_HEADER

    try:
        verify_hmac_signature(body, headers.get(GITHUB_SIGNATURE_HEADER), secret)
    except SignatureMismatch:
        return False
    return True


def _replay(messages: list[Message], receive: Receive) -> Receive:
    """A receive channel that hands over `messages` in order, then defers to the server's.

    Args:
        messages: The messages already read.
        receive: The server's receive channel.

    Returns:
        The receive channel to give the wrapped application.
    """
    pending = iter(messages)

    async def replay() -> Message:
        """Hand over the next message already read, or wait for a new one.

        Returns:
            The next ASGI receive message.
        """
        for message in pending:
            return message
        return await receive()

    return replay
