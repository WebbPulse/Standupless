"""Requests that claim another client address, sent through the site and straight to the API host.

Creating a share link is served by the api function and records the caller's address in the
workspace audit log. Reading that log needs a paid plan. Where the run's workspace has one,
the recorded addresses are checked here. Where it does not, as on staging today, the case
proves only that the requests are served, and the addresses are read from the stage's audit
table: one `share_link.created` event per case, in the order of `CASES`, labelled with the
issue title `forged-address`.

Runs on staging only. A failure names the cases and never prints an address.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator, Mapping
from typing import Any

import pytest
from webbpulse.e2e.client import E2EClient

CLAIMED_ADDRESS = "203.0.113.7"

VIEWER_ADDRESS: Mapping[str, str] = {"CloudFront-Viewer-Address": f"{CLAIMED_ADDRESS}:1234"}

FORWARDED_FOR: Mapping[str, str] = {"X-Forwarded-For": CLAIMED_ADDRESS}

WRONG_VERIFY: Mapping[str, str] = {"X-Standupless-Origin-Verify": "wrong-value"}

CASES: tuple[tuple[str, str, Mapping[str, str]], ...] = (
    ("API host, nothing forged", "host", {}),
    ("site, nothing forged", "site", {}),
    ("site, forged viewer address", "site", VIEWER_ADDRESS),
    ("site, forged forwarded-for", "site", FORWARDED_FOR),
    ("site, both forged", "site", {**VIEWER_ADDRESS, **FORWARDED_FOR}),
    ("API host, both forged, wrong verify value", "host", {**VIEWER_ADDRESS, **FORWARDED_FOR, **WRONG_VERIFY}),
)


@pytest.fixture
def site(api: E2EClient, e2e_env: Any) -> Iterator[E2EClient]:
    """The signed-in client, sending to the site's own `/api` path instead of the API host."""
    if e2e_env.environment != "staging" or e2e_env.read_only:
        pytest.skip("creates share links behind CloudFront, so it runs on staging only")
    client = E2EClient(
        base_url=e2e_env.web_base_url,
        gate_headers=api.gate_headers,
        token_source=api.token_source,
        token=api.token,
        per_minute=api.per_minute,
        records=api.records,
        read_only=api.read_only,
    )
    with client:
        yield client


def _wrong_cases(events: list[dict[str, Any]], hashes: list[str]) -> list[str]:
    """The names of the cases whose recorded address is missing, claimed or not the first baseline's."""
    recorded = {str(event["target_id"]): str(event["ip"] or "") for event in events}
    addresses = [recorded.get(token_hash, "") for token_hash in hashes]
    return [
        name
        for (name, _, _), address in zip(CASES, addresses, strict=True)
        if address in ("", CLAIMED_ADDRESS) or address != addresses[0]
    ]


@pytest.mark.e2e_writes
def test_a_claimed_address_is_never_recorded(
    api: E2EClient,
    site: E2EClient,
    e2e_env: Any,
    schedule_workspace_deletion: Callable[[str], None],
) -> None:
    """Every case creates its share link, and no readable audit event carries the claimed address."""
    slug = f"{e2e_env.resource_prefix}forged-{secrets.token_hex(4)}".replace("_", "-")[-40:].strip("-")
    workspace = api.post("/api/workspaces", json={"name": f"{e2e_env.resource_prefix}forged", "slug": slug})
    assert workspace.status_code in (200, 201), workspace.text[:400]
    base = f"/api/workspaces/{workspace.json()['id']}"
    try:
        team = api.post(f"{base}/teams", json={"name": "Forged address", "key_prefix": "FRG"})
        assert team.status_code in (200, 201), team.text[:400]
        body = {"team_id": team.json()["id"], "title": "forged-address"}
        issue = api.post(f"{base}/issues", json=body)
        assert issue.status_code == 201, issue.text[:400]

        clients = {"site": site, "host": api}
        hashes: list[str] = []
        for name, target, headers in CASES:
            link = clients[target].post(
                f"{base}/share-links",
                json={"target_type": "issue", "target_id": issue.json()["id"]},
                headers=headers,
            )
            assert link.status_code == 201, f"{name}: answered {link.status_code}"
            token_hash = str(link.json()["token_hash"])
            hashes.append(token_hash)
            revoked = api.delete(f"{base}/share-links/{token_hash}")
            assert revoked.status_code == 204, f"{name}: revoking answered {revoked.status_code}"

        log = api.get(f"{base}/audit-log", params={"event": "share_link.created"})
        assert log.status_code == 200, f"reading the audit log answered {log.status_code}"
        page = log.json()
        if page["available"]:
            wrong = _wrong_cases(page["events"], hashes)
            assert wrong == [], f"these cases did not record the caller's own address: {wrong}"
    finally:
        schedule_workspace_deletion(workspace.json()["id"])
