"""A conditional answer for a large Pydantic body, encoded once by pydantic-core.

`webbpulse.http.conditional_response` runs a payload through FastAPI's
`jsonable_encoder` twice, once for its ETag and once for its body. That walk is
pure Python over every value, which is fine for a small body and costs seconds for
one carrying tens of thousands of nested models. This answers the same 200 or 304
from one `model_dump_json`, hashing the bytes it sends.
"""

from __future__ import annotations

import hashlib

from fastapi import Request, Response
from pydantic import BaseModel
from webbpulse.http import CONDITIONAL_CACHE_CONTROL, not_modified_response


def body_etag(body: bytes) -> str:
    """The weak ETag of an encoded body, `W/"<32 lowercase hex>"` as `webbpulse.http.weak_etag` shapes it.

    Args:
        body: The exact bytes the response sends.

    Returns:
        The tag.
    """
    return f'W/"{hashlib.sha256(body).hexdigest()[:32]}"'


def conditional_model_response(request: Request, payload: BaseModel) -> Response:
    """Answer a polled GET with one model's JSON and its weak ETag, or a 304 with no body.

    The body is the model dumped by alias in JSON mode, the same document
    `jsonable_encoder` would give a route, encoded once by pydantic-core. Every
    answer carries `ETag` and `Cache-Control: private, no-cache`, and only GET and
    HEAD are answered with 304, as `conditional_response` answers.

    Args:
        request: The incoming request, for its method and `If-None-Match`.
        payload: The response model.

    Returns:
        The 200 JSON response, or a 304 when the caller already holds its tag.
    """
    body = payload.model_dump_json(by_alias=True).encode()
    tag = body_etag(body)
    unchanged = not_modified_response(request, tag)
    if unchanged is not None:
        return unchanged
    return Response(
        content=body,
        media_type="application/json",
        headers={"ETag": tag, "Cache-Control": CONDITIONAL_CACHE_CONTROL},
    )
