"""The webhook receiver: signature, replay and the order the two are checked in.

These are the tests that matter most in this domain, because the route is the one
place the product accepts input from outside with no session behind it. Each one
pins a property that a refactor could quietly drop: that a forged body is never
parsed, that a replay does no work twice, and that neither check can be skipped by
leaving a header off.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.domains.integrations.conftest import (
    APP_SLUG,
    INSTALLATION_ID,
    REPOSITORY_FULL_NAME,
    REPOSITORY_ID,
    WEBHOOK_SECRET,
)

PATH = "/api/github/webhooks"


def signature(body: bytes, secret: str = WEBHOOK_SECRET) -> str:
    """The `X-Hub-Signature-256` value GitHub would send for this body."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def delivery(payload: Any) -> bytes:
    """A delivery body, serialised exactly once so the signature covers the bytes sent."""
    return json.dumps(payload).encode()


def pull_request_payload(action: str = "opened") -> dict[str, Any]:
    """A minimal `pull_request` delivery."""
    return {
        "action": action,
        "installation": {"id": int(INSTALLATION_ID)},
        "repository": {"id": int(REPOSITORY_ID), "full_name": REPOSITORY_FULL_NAME},
        "pull_request": {
            "number": 7,
            "node_id": "PR_node",
            "title": "ABC-1 a change",
            "body": "",
            "state": "open",
            "merged": False,
            "draft": False,
            "html_url": "https://github.com/WebbPulse/standupless/pull/7",
            "head": {"ref": "abc-1-a-change", "sha": "deadbeef"},
            "user": {"login": "someone"},
        },
    }


def test_a_valid_delivery_is_accepted_and_enqueued(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
) -> None:
    """A signed delivery is answered 202 and handed to the queue, not handled inline."""
    body = delivery(pull_request_payload())
    response = client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": signature(body),
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": "delivery-1",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 202
    assert response.json() == {"accepted": True}
    assert len(enqueued) == 1


def test_a_forged_signature_is_rejected(client: TestClient, enqueued: list[tuple[str, Any]]) -> None:
    """A body signed with the wrong secret is refused and never reaches the queue."""
    body = delivery(pull_request_payload())
    response = client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": signature(body, "not-the-secret"),
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": "delivery-forged",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 401
    assert response.json()["error_code"] == "GITHUB_WEBHOOK_REFUSED"
    assert enqueued == []


def test_the_signature_gate_refuses_a_bad_signature_and_passes_a_good_one(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
) -> None:
    """`GitHubSignatureMiddleware` answers a bad signature itself and lets a good one reach the receiver."""
    body = delivery(pull_request_payload())
    headers = {"X-GitHub-Event": "pull_request", "Content-Type": "application/json"}

    refused = client.post(
        PATH,
        content=body,
        headers={**headers, "X-Hub-Signature-256": signature(body + b" "), "X-GitHub-Delivery": "delivery-bad"},
    )
    accepted = client.post(
        PATH,
        content=body,
        headers={**headers, "X-Hub-Signature-256": signature(body), "X-GitHub-Delivery": "delivery-good"},
    )

    assert refused.status_code == 401
    assert refused.json()["error_code"] == "GITHUB_WEBHOOK_REFUSED"
    assert accepted.status_code == 202
    assert len(enqueued) == 1


def test_the_signature_gate_wraps_only_an_application_serving_integrations() -> None:
    """The gate is added where the receiver is served and nowhere else."""
    from webbpulse.http import GitHubSignatureMiddleware

    from app.common.composition.domains import DOMAINS
    from app.common.composition.wiring import build_domain_app

    def gated(domain: str) -> bool:
        """Whether the application built for `domain` carries the signature gate."""
        app = build_domain_app(DOMAINS[domain])
        return any(middleware.cls is GitHubSignatureMiddleware for middleware in app.user_middleware)

    assert gated("integrations")
    assert not gated("admin")


def test_a_missing_signature_header_is_rejected(client: TestClient, enqueued: list[tuple[str, Any]]) -> None:
    """A delivery with no signature at all is refused, not treated as unsigned and allowed."""
    body = delivery(pull_request_payload())
    response = client.post(
        PATH,
        content=body,
        headers={
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": "delivery-unsigned",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 401
    assert enqueued == []


def test_a_tampered_body_is_rejected(client: TestClient, enqueued: list[tuple[str, Any]]) -> None:
    """A body changed after signing no longer verifies, which is the whole point."""
    body = delivery(pull_request_payload())
    tampered = body.replace(b'"number": 7', b'"number": 8')
    response = client.post(
        PATH,
        content=tampered,
        headers={
            "X-Hub-Signature-256": signature(body),
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": "delivery-tampered",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 401
    assert enqueued == []


def test_unparseable_json_never_reaches_the_parser_unsigned(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
) -> None:
    """Malformed input is refused on the signature, before anything tries to parse it.

    The signature is checked over raw bytes, so a body that is not JSON at all is a
    401 rather than a 500 from a parser that ran on attacker controlled input.
    """
    response = client.post(
        PATH,
        content=b"{not json at all",
        headers={
            "X-Hub-Signature-256": "sha256=" + "00" * 32,
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": "delivery-garbage",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 401
    assert enqueued == []


def test_a_replayed_delivery_short_circuits(client: TestClient, enqueued: list[tuple[str, Any]]) -> None:
    """The same delivery id twice enqueues once, so a redelivery repeats no work."""
    body = delivery(pull_request_payload())
    headers = {
        "X-Hub-Signature-256": signature(body),
        "X-GitHub-Event": "pull_request",
        "X-GitHub-Delivery": "delivery-replayed",
        "Content-Type": "application/json",
    }

    first = client.post(PATH, content=body, headers=headers)
    second = client.post(PATH, content=body, headers=headers)

    assert first.status_code == 202
    assert second.status_code == 200
    assert second.json() == {"accepted": False, "reason": "duplicate"}
    assert len(enqueued) == 1


def test_an_irrelevant_event_is_acknowledged_but_not_queued(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
) -> None:
    """An event outside the allowlist is answered 200 so GitHub stops resending it."""
    body = delivery({"action": "created", "installation": {"id": int(INSTALLATION_ID)}})
    response = client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": signature(body),
            "X-GitHub-Event": "star",
            "X-GitHub-Delivery": "delivery-ignored",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 200
    assert response.json()["reason"] == "ignored"
    assert enqueued == []


def test_a_repository_event_is_queued(client: TestClient, enqueued: list[tuple[str, Any]]) -> None:
    """A `repository` delivery is accepted, so a rename refreshes the stored names if the App subscribes."""
    body = delivery(
        {
            "action": "renamed",
            "installation": {"id": int(INSTALLATION_ID)},
            "repository": {"id": 1, "full_name": "WebbPulse/renamed", "name": "renamed"},
        }
    )
    response = client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": signature(body),
            "X-GitHub-Event": "repository",
            "X-GitHub-Delivery": "delivery-renamed",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 202
    assert len(enqueued) == 1


def test_the_receiver_reports_not_configured_without_a_secret(
    repositories: Any,
    monkeypatch: Any,
) -> None:
    """An environment whose secret is unfilled refuses rather than accepting unsigned input."""
    from app.common.api.dependencies.repositories import bind_repositories
    from app.common.composition.domains import DOMAINS
    from app.common.composition.wiring import build_domain_app
    from app.common.core.config import settings

    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "")
    monkeypatch.setattr(settings, "APP_SECRETS_ARN", "", raising=False)

    app = build_domain_app(DOMAINS["integrations"])
    bind_repositories(app, repositories)
    with TestClient(app) as unconfigured:
        response = unconfigured.post(PATH, content=b"{}", headers={"Content-Type": "application/json"})

    assert response.status_code == 503


@pytest.mark.parametrize("event", ["issues", "issue_comment"])
def test_a_signed_issue_sync_event_is_queued(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
    event: str,
) -> None:
    """The two issue sync events are accepted and queued like a pull request event."""
    body = delivery({"action": "opened", "installation": {"id": int(INSTALLATION_ID)}, "issue": {"number": 1}})
    response = client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": signature(body),
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": f"delivery-{event}",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 202
    assert len(enqueued) == 1


@pytest.mark.parametrize("event", ["issues", "issue_comment"])
def test_an_unsigned_issue_sync_event_is_refused(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
    event: str,
) -> None:
    """A bad signature on an issue event is refused before anything is queued."""
    body = delivery({"action": "opened", "installation": {"id": int(INSTALLATION_ID)}})
    response = client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": "sha256=" + "00" * 32,
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": f"delivery-forged-{event}",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 401
    assert enqueued == []


def test_a_failed_enqueue_releases_the_claim_so_a_redelivery_is_queued(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A queue outage answers an error and frees the delivery id for GitHub's redelivery."""
    import app.domains.integrations.endpoints.github as github_endpoint

    recorder = github_endpoint.enqueue

    def refuse(queue_url: str, envelope: Any, **kwargs: Any) -> str:
        """Fail the way an SQS outage does."""
        raise RuntimeError("queue unavailable")

    body = delivery(pull_request_payload())
    headers = {
        "X-Hub-Signature-256": signature(body),
        "X-GitHub-Event": "pull_request",
        "X-GitHub-Delivery": "delivery-enqueue-failed",
        "Content-Type": "application/json",
    }

    monkeypatch.setattr(github_endpoint, "enqueue", refuse)
    with pytest.raises(RuntimeError):
        client.post(PATH, content=body, headers=headers)
    assert enqueued == []

    monkeypatch.setattr(github_endpoint, "enqueue", recorder)
    redelivered = client.post(PATH, content=body, headers=headers)

    assert redelivered.status_code == 202
    assert len(enqueued) == 1


def check_run_payload(
    *, pull_requests: list[dict[str, Any]], app: str = "ci", status: str = "completed"
) -> dict[str, Any]:
    """A minimal `check_run` delivery."""
    return {
        "action": "completed" if status == "completed" else "created",
        "installation": {"id": int(INSTALLATION_ID)},
        "repository": {"id": int(REPOSITORY_ID), "full_name": REPOSITORY_FULL_NAME},
        "check_run": {
            "id": 1,
            "name": "tests",
            "status": status,
            "conclusion": "success" if status == "completed" else None,
            "head_sha": "deadbeef",
            "app": {"slug": app},
            "pull_requests": pull_requests,
        },
    }


def post_check_run(client: TestClient, payload: dict[str, Any], delivery_id: str) -> Any:
    """Post one signed `check_run` delivery."""
    body = delivery(payload)
    return client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": signature(body),
            "X-GitHub-Event": "check_run",
            "X-GitHub-Delivery": delivery_id,
            "Content-Type": "application/json",
        },
    )


def test_a_check_run_on_a_pull_request_is_queued(client: TestClient, enqueued: list[tuple[str, Any]]) -> None:
    """A check run naming a pull request may move a linked pull request's checks, so it is queued."""
    response = post_check_run(client, check_run_payload(pull_requests=[{"number": 7}]), "check-1")

    assert response.status_code == 202
    assert len(enqueued) == 1


def test_a_check_run_on_no_pull_request_or_from_this_app_is_not_queued(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
) -> None:
    """A trunk commit's running checks and the App's own check are answered without touching the queue."""
    trunk = post_check_run(client, check_run_payload(pull_requests=[], status="in_progress"), "check-2")
    own = post_check_run(client, check_run_payload(pull_requests=[{"number": 7}], app=APP_SLUG), "check-3")

    assert (trunk.status_code, own.status_code) == (200, 200)
    assert trunk.json()["reason"] == own.json()["reason"] == "ignored"
    assert enqueued == []


def test_a_finished_check_run_naming_no_pull_request_is_queued(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
) -> None:
    """A check that finishes after its pull request merged names none, and is queued to find it by commit."""
    response = post_check_run(client, check_run_payload(pull_requests=[]), "check-4")

    assert response.status_code == 202
    assert len(enqueued) == 1


@pytest.mark.parametrize(
    ("event", "payload", "queued"),
    [
        ("create", {"ref": "v1.0.0", "ref_type": "tag"}, True),
        ("create", {"ref": "feature", "ref_type": "branch"}, False),
        ("release", {"action": "published", "release": {"tag_name": "v1.0.0"}}, True),
        ("release", {"action": "edited", "release": {"tag_name": "v1.0.0"}}, False),
    ],
)
def test_only_a_created_tag_or_a_published_release_is_queued(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
    event: str,
    payload: dict[str, Any],
    queued: bool,
) -> None:
    """A tag or published Release may record a release; a branch or an edited Release is answered and dropped."""
    body = delivery({**payload, "installation": {"id": int(INSTALLATION_ID)}})
    response = client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": signature(body),
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": f"delivery-{event}-{queued}-{payload.get('action', payload.get('ref'))}",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == (202 if queued else 200)
    assert len(enqueued) == (1 if queued else 0)


def test_a_replay_under_a_fresh_delivery_id_short_circuits(client: TestClient, enqueued: list[tuple[str, Any]]) -> None:
    """A captured signed body sent again under a new, unsigned delivery id enqueues once."""
    body = delivery(pull_request_payload())
    headers = {
        "X-Hub-Signature-256": signature(body),
        "X-GitHub-Event": "pull_request",
        "Content-Type": "application/json",
    }

    first = client.post(PATH, content=body, headers={**headers, "X-GitHub-Delivery": "delivery-original"})
    second = client.post(PATH, content=body, headers={**headers, "X-GitHub-Delivery": "delivery-forged-id"})
    third = client.post(PATH, content=body, headers=headers)

    assert first.status_code == 202
    assert second.status_code == 200
    assert second.json() == {"accepted": False, "reason": "duplicate"}
    assert third.status_code == 200
    assert third.json() == {"accepted": False, "reason": "duplicate"}
    assert len(enqueued) == 1


@pytest.fixture
def signature_checks(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """Record every body the signature gate computes a signature over."""
    import webbpulse.http.webhook_signature as webhook_signature

    checked: list[bytes] = []
    verify = webhook_signature.verify_hmac_signature

    def recording(body: bytes, header_value: str | None, secret: str | bytes) -> None:
        """Record the body, then verify it as the gate would."""
        checked.append(body)
        verify(body, header_value, secret)

    monkeypatch.setattr(webhook_signature, "verify_hmac_signature", recording)
    return checked


def test_an_oversized_declared_body_is_refused_before_the_signature(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
    signature_checks: list[bytes],
) -> None:
    """A Content-Length over the cap is answered 413 without the signature being computed."""
    from app.domains.integrations.webhook_intake import MAX_BODY_BYTES

    body = b"x" * (MAX_BODY_BYTES + 1)
    response = client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": signature(body),
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": "delivery-oversized",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 413
    assert response.json()["error_code"] == "GITHUB_WEBHOOK_REFUSED"
    assert signature_checks == []
    assert enqueued == []


def test_an_oversized_body_without_a_length_is_refused_while_streaming(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
    signature_checks: list[bytes],
) -> None:
    """A chunked body with no Content-Length is cut off at the cap and answered 413 unverified."""
    from app.domains.integrations.webhook_intake import MAX_BODY_BYTES

    chunk = b"x" * (1024 * 1024)
    chunks = MAX_BODY_BYTES // len(chunk) + 1
    sent: list[int] = []

    def stream() -> Iterator[bytes]:
        """Yield the oversized body one megabyte at a time, counting what was sent."""
        for _ in range(chunks):
            sent.append(len(chunk))
            yield chunk

    response = client.post(
        PATH,
        content=stream(),
        headers={
            "X-Hub-Signature-256": "sha256=" + "0" * 64,
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": "delivery-chunked",
            "Content-Type": "application/json",
        },
    )

    assert sum(sent) > MAX_BODY_BYTES
    assert response.status_code == 413
    assert signature_checks == []
    assert enqueued == []


def test_a_body_at_the_cap_is_still_verified(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
    signature_checks: list[bytes],
) -> None:
    """A body of exactly the cap is read whole and reaches the signature check."""
    from app.domains.integrations.webhook_intake import MAX_BODY_BYTES

    body = b"x" * MAX_BODY_BYTES
    response = client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": "sha256=" + "0" * 64,
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": "delivery-at-cap",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 401
    assert [len(checked) for checked in signature_checks] == [MAX_BODY_BYTES]
    assert enqueued == []


def _iso(age: timedelta) -> str:
    """An ISO 8601 time `age` before now, as GitHub writes payload times."""
    return (datetime.now(UTC) - age).strftime("%Y-%m-%dT%H:%M:%SZ")


def _post_signed(client: TestClient, event: str, payload: Any, delivery_id: str) -> Any:
    """Post one correctly signed delivery."""
    body = delivery(payload)
    return client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": signature(body),
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": delivery_id,
            "Content-Type": "application/json",
        },
    )


def test_a_signed_pull_request_older_than_the_redelivery_window_is_stale(
    client: TestClient, enqueued: list[tuple[str, Any]]
) -> None:
    """A captured body replayed after its claims expired is answered 200 stale and not queued."""
    payload = pull_request_payload()
    payload["pull_request"]["updated_at"] = _iso(timedelta(days=3, hours=1))

    response = _post_signed(client, "pull_request", payload, "delivery-stale-pr")

    assert response.status_code == 200
    assert response.json() == {"accepted": False, "reason": "stale"}
    assert enqueued == []


def test_a_signed_push_older_than_the_window_is_stale_by_its_epoch_time(
    client: TestClient, enqueued: list[tuple[str, Any]]
) -> None:
    """A push carries `repository.pushed_at` as epoch seconds, and an old one is refused."""
    pushed_at = int((datetime.now(UTC) - timedelta(days=4)).timestamp())
    payload = {
        "ref": "refs/heads/main",
        "installation": {"id": int(INSTALLATION_ID)},
        "repository": {"id": int(REPOSITORY_ID), "full_name": REPOSITORY_FULL_NAME, "pushed_at": pushed_at},
        "commits": [],
    }

    response = _post_signed(client, "push", payload, "delivery-stale-push")

    assert response.json() == {"accepted": False, "reason": "stale"}
    assert enqueued == []


def test_a_fresh_signed_pull_request_is_queued(client: TestClient, enqueued: list[tuple[str, Any]]) -> None:
    """A delivery whose event time is inside the window goes through."""
    payload = pull_request_payload()
    payload["pull_request"]["updated_at"] = _iso(timedelta(days=2, hours=23))

    response = _post_signed(client, "pull_request", payload, "delivery-fresh-pr")

    assert response.status_code == 202
    assert len(enqueued) == 1


def test_a_ping_is_still_acknowledged(client: TestClient, enqueued: list[tuple[str, Any]]) -> None:
    """A ping carries no event time and is answered as before, never as stale."""
    response = _post_signed(client, "ping", {"zen": "Keep it logically awesome.", "hook_id": 1}, "delivery-ping")

    assert response.status_code == 200
    assert response.json() == {"accepted": False, "reason": "ignored"}


def test_an_action_that_keeps_an_old_time_is_left_to_the_claims(
    client: TestClient, enqueued: list[tuple[str, Any]]
) -> None:
    """A deleted issue carries its last edit time, so it is queued rather than refused as stale."""
    payload = {
        "action": "deleted",
        "installation": {"id": int(INSTALLATION_ID)},
        "repository": {"id": int(REPOSITORY_ID), "full_name": REPOSITORY_FULL_NAME},
        "issue": {"number": 3, "updated_at": _iso(timedelta(days=30))},
    }

    response = _post_signed(client, "issues", payload, "delivery-deleted-issue")

    assert response.status_code == 202
    assert len(enqueued) == 1


@pytest.fixture
def claims(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The delivery id of every claim the receiver takes, each of which costs database writes."""
    import app.domains.integrations.endpoints.github as github_endpoint

    taken: list[str] = []
    claim = github_endpoint.claim_delivery

    def record(repositories: Any, **kwargs: Any) -> bool:
        """Note the delivery id, then claim it for real."""
        taken.append(kwargs["delivery"])
        return claim(repositories, **kwargs)

    monkeypatch.setattr(github_endpoint, "claim_delivery", record)
    return taken


@pytest.mark.parametrize(
    ("event", "payload"),
    [
        ("ping", {"zen": "Keep it logically awesome."}),
        ("check_run", check_run_payload(pull_requests=[], status="in_progress")),
        ("check_run", check_run_payload(pull_requests=[{"number": 7}], app=APP_SLUG)),
        ("check_run", {**check_run_payload(pull_requests=[{"number": 7}]), "action": "rerequested"}),
        ("check_run", {**check_run_payload(pull_requests=[{"number": 7}]), "action": "requested_action"}),
        ("deployment_status", {"action": "created", "deployment_status": {"state": "in_progress"}}),
        ("create", {"ref": "feature", "ref_type": "branch"}),
        ("release", {"action": "edited"}),
        ("label", {"action": "created"}),
        ("issues", {"action": "edited", "issue": {"updated_at": "2020-01-01T00:00:00Z"}}),
    ],
)
def test_a_delivery_that_can_change_nothing_writes_nothing(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
    claims: list[str],
    event: str,
    payload: dict[str, Any],
) -> None:
    """An idle delivery is answered before any claim is written or message queued."""
    response = _post_signed(client, event, payload, "delivery-idle")

    assert response.status_code == 200
    assert response.json()["accepted"] is False
    assert claims == []
    assert enqueued == []


@pytest.mark.parametrize(
    ("event", "payload"),
    [
        ("check_run", check_run_payload(pull_requests=[{"number": 7}], status="in_progress")),
        ("deployment_status", {"action": "created", "deployment_status": {"state": "success"}}),
        ("deployment_status", {"action": "created", "deployment_status": {"state": "failure"}}),
        ("deployment_status", {"action": "created", "deployment_status": {"state": "error"}}),
        ("label", {"action": "edited"}),
        ("pull_request_review", {"action": "dismissed"}),
    ],
)
def test_a_delivery_that_may_change_something_is_claimed_and_queued(
    client: TestClient,
    enqueued: list[tuple[str, Any]],
    claims: list[str],
    event: str,
    payload: dict[str, Any],
) -> None:
    """A check starting on a pull request, a finished deploy, a label edit and a dismissed review all go through."""
    response = _post_signed(client, event, payload, "delivery-live")

    assert response.status_code == 202
    assert claims == ["delivery-live"]
    assert len(enqueued) == 1


def test_every_delivery_is_logged_by_event_action_and_outcome(
    client: TestClient, enqueued: list[tuple[str, Any]], caplog: pytest.LogCaptureFixture
) -> None:
    """Queued, ignored and replayed deliveries are each countable, and the log carries nothing else from the body."""
    caplog.set_level("INFO", logger="app.domains.integrations.endpoints.github")
    queued = check_run_payload(pull_requests=[{"number": 7}])

    _post_signed(client, "check_run", queued, "delivery-a")
    _post_signed(client, "check_run", queued, "delivery-a")
    _post_signed(client, "workflow_job", {"action": "queued"}, "delivery-b")

    counted = [
        (vars(row)["github_event"], vars(row)["github_action"], vars(row)["outcome"])
        for row in caplog.records
        if vars(row).get("event") == "integrations.delivery_answered"
    ]
    assert counted == [
        ("check_run", "completed", "queued"),
        ("check_run", "completed", "duplicate"),
        ("workflow_job", "queued", "ignored"),
    ]
    assert REPOSITORY_FULL_NAME not in caplog.text
