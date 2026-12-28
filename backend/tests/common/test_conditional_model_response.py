"""The conditional answer for a large model body: the same document and tag semantics, encoded once."""

from __future__ import annotations

import json

from fastapi import FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from app.common.api.conditional import body_etag, conditional_model_response


class _Item(BaseModel):
    """A nested row with an aliased field, as response models carry them."""

    item_id: str = Field(alias="id")
    note: str | None = None


class _Body(BaseModel):
    """A body of nested rows."""

    items: list[_Item]


BODY = _Body(items=[_Item(id="a", note="x"), _Item(id="b")])


def _client() -> TestClient:
    """A client for an app with one GET and one POST answering `BODY` conditionally."""
    app = FastAPI()

    @app.get("/body")
    def read(request: Request) -> Response:
        """Answer the body conditionally."""
        return conditional_model_response(request, BODY)

    @app.post("/body")
    def write(request: Request) -> Response:
        """Answer the body conditionally to a write."""
        return conditional_model_response(request, BODY)

    return TestClient(app)


def test_the_body_is_the_document_fastapis_encoder_gives() -> None:
    """Aliases and nulls come out as a route's `jsonable_encoder` answer would carry them."""
    response = _client().get("/body")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == jsonable_encoder(BODY)
    assert json.loads(response.content)["items"][0] == {"id": "a", "note": "x"}


def test_the_tag_hashes_the_bytes_sent_and_is_no_cache() -> None:
    """The weak tag is the hash of exactly the body sent, and the answer must be revalidated."""
    response = _client().get("/body")
    assert response.headers["etag"] == body_etag(response.content)
    assert response.headers["etag"].startswith('W/"')
    assert response.headers["cache-control"] == "private, no-cache"


def test_a_poll_holding_the_tag_gets_a_304_with_no_body() -> None:
    """Sending the tag back, weak or bare, answers 304 and nothing else."""
    client = _client()
    tag = client.get("/body").headers["etag"]
    for held in (tag, tag.removeprefix("W/"), f'"other", {tag}'):
        again = client.get("/body", headers={"If-None-Match": held})
        assert again.status_code == 304
        assert again.content == b""
        assert again.headers["etag"] == tag


def test_a_stale_tag_or_a_write_gets_the_full_body() -> None:
    """A tag that no longer matches, or any method but GET and HEAD, answers 200."""
    client = _client()
    tag = client.get("/body").headers["etag"]
    assert client.get("/body", headers={"If-None-Match": 'W/"stale"'}).status_code == 200
    assert client.post("/body", headers={"If-None-Match": tag}).status_code == 200
