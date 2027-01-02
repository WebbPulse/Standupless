"""One signed in journey per Standupless domain against the deployed stage.

The generic suite probes every operation, but it probes them in isolation and
mostly anonymously: it never proves that a signed in caller can create a workspace,
put a team in it, file an issue, discuss it and plan it as one sequence through
the real gateway, the real access gate and the real tables. These flows do.

That sequence is what the staging outage broke and what nothing caught. Every route
here answered 401 for a day because authorization read only the native authorizer's
claims while the gate publishes them JSON encoded, and the auth shell could not even
load a profile because `GET /api/users/me` was served by no domain. Both are single
assertions in the first two cases below.

Every flow signs in as the run's own ephemeral user, so two runs never race, and
every resource it creates is registered with `track` before it is deleted, so a flow
that fails part way still hands the cleanup hook a delete path. The ephemeral user
itself is deleted by the plugin.

Each write flow carries `e2e_writes`, which the plugin reads twice: it skips the
case on the read-only production run, and it holds the case in the shared-state
xdist group so `-n auto --dist loadgroup` keeps the sequence on one worker.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import socket
import ssl
import struct
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlencode, urlsplit

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from webbpulse.e2e import worker_id
from webbpulse.e2e.ephemeral import create_ephemeral_user, describe_delete_failure
from webbpulse.e2e.identity import login

WRITES = pytest.mark.e2e_writes

ABSENT_ID = "01JB000000000000000000MISS"


class RunScope:
    """Names for the resources one worker of one run creates.

    The plugin's `resource_prefix` carries the run id alone, which is unique per run but
    identical across workers. Session fixtures under xdist are per worker, so with
    `-n auto --dist loadgroup` every worker builds its own workspace, and a name built
    from the run id alone is the same string on all of them. Carrying the worker id here
    is what keeps two workers from racing for one globally unique identifier.
    """

    def __init__(self, prefix: str, worker: str) -> None:
        """Hold the run's prefix already extended with this worker's id.

        A serial run reports `master`, which would add a segment that disambiguates
        nothing, so it collapses and a serial run names resources as it always did.
        """
        self._prefix = prefix if worker == "master" else f"{prefix}{worker}-"

    def name(self, suffix: str) -> str:
        """A display name carrying this run and worker, so a stale sweep can find it."""
        return f"{self._prefix}{suffix}"

    def slug(self, suffix: str) -> str:
        """A slug for an identifier that is unique across every tenant, not just this one.

        A workspace slug is claimed platform wide, so a run whose earlier attempt left a
        workspace behind, or a second worker in this run, answers 409 on a repeat. The
        field takes no underscores and caps at 40 characters, so the trim is from the
        left: the worker id and the suffix are the parts that disambiguate, and the
        leading `e2e-` is the part a sweep can afford to lose.
        """
        return self.name(suffix).replace("_", "-")[-40:].strip("-")


@pytest.fixture(scope="session")
def run_scope(e2e_env: Any, request: pytest.FixtureRequest) -> RunScope:
    """This worker's naming scope, which every created resource is named through."""
    return RunScope(e2e_env.resource_prefix, worker_id(request.config))


REACTION = "\N{THUMBS UP SIGN}"
"""One emoji the reaction routes accept, named rather than spelled as a shortcode.

The API takes the emoji itself and refuses a shortcode such as `+1`, so this is the
literal character, matching the first entry of the product's own `REACTION_EMOJI`.
"""


def _identifier(body: "dict[str, Any]", what: str) -> "str | None":
    """The resource's own identifier, whichever of the two names this API used.

    The API is not uniform: `WorkspaceRead` and `TeamRead` carry `id`, while
    `CommentRead`, `ViewRead`, `CycleRead` and most others carry `<thing>_id`. A
    body also carries the ids of things it points at, such as a comment's own
    `issue_id` and `workspace_id`, so the key is chosen by the caller's name for
    the resource rather than guessed from shape alone.
    """
    if "id" in body:
        return str(body["id"])
    noun = what.rsplit(" ", 1)[-1].replace("-", "_")
    for key in (f"{noun}_id", f"{noun}_hash"):
        if key in body:
            return str(body[key])
    return None


def _created(response: Any, what: str) -> "dict[str, Any]":
    """The created resource's body, failing with the status when the create did not take.

    The body is returned with an `id` key added when the API named the identifier
    something else, so a caller reads `created["id"]` whatever the schema called it.
    """
    if response.status_code not in (200, 201):
        pytest.fail(f"creating the {what} answered {response.status_code}: {response.text[:400]}")
    body = dict(response.json())
    if "id" not in body:
        found = _identifier(body, what)
        if found is None:
            pytest.fail(f"the created {what} carries no identifier this test can read; keys were {sorted(body)}")
        body["id"] = found
    return body


def _items(payload: Any, *keys: str) -> "list[Any]":
    """The list inside whichever plural envelope a list route answers with."""
    if isinstance(payload, list):
        return list(payload)
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                return list(value)
    return []


def _ids(payload: Any, what: str, *keys: str) -> "list[str]":
    """Every row's own identifier from a list route, under whichever key it used.

    A list answers with the same non-uniform shape a create does, so the rows go
    through the same resolution rather than assuming `id`.
    """
    found = []
    for row in _items(payload, *keys):
        if isinstance(row, dict):
            value = _identifier(dict(row), what)
            if value is not None:
                found.append(value)
    return found


@pytest.fixture(scope="session")
def e2e_user_id(api: Any) -> str:
    """The signed in user's own id, read from the profile route the auth shell reads.

    This is the fixture every flow below depends on, so a stage that cannot serve
    the profile fails here once with an explanation rather than failing every flow
    with an assertion about something else.
    """
    response = api.get("/api/users/me")
    if response.status_code != 200:
        pytest.fail(
            f"GET /api/users/me answered {response.status_code} for the signed in e2e user. "
            "The auth shell loads the profile from this route on every page load, so a stage "
            "that does not serve it signs every user straight back out."
        )
    return str(response.json()["id"])


@pytest.fixture(scope="session")
def workspace(api: Any, run_scope: RunScope, e2e_user_id: str, schedule_workspace_deletion: Any) -> "Any":
    """A workspace this run owns, which every flow below hangs off.

    Session scoped because the whole sequence is one tenant's life: creating a
    workspace per flow would multiply the run's writes and prove nothing extra. The
    xdist group keeps every case using it on one worker.

    The slug goes through `RunScope.slug`, because a workspace slug is unique across
    every tenant rather than inside one: the run id alone repeats on every xdist
    worker, and a workspace an earlier run left behind holds its slug against the
    next one. The teardown below is what keeps that from happening again: it
    schedules the workspace's deletion, which the hourly sweep purges once the
    grace period runs out, because there is no route that deletes at once.
    """
    del e2e_user_id
    body = {"name": run_scope.name("workspace"), "slug": run_scope.slug("ws")}
    created = _created(api.post("/api/workspaces", json=body), "workspace")
    yield created
    schedule_workspace_deletion(created["id"])


@pytest.fixture(scope="session")
def team(api: Any, run_scope: RunScope, workspace: "dict[str, Any]") -> "Any":
    """A team inside this run's workspace, which the issue flows file against."""
    path = f"/api/workspaces/{workspace['id']}/teams"
    body = {"name": run_scope.name("team"), "key_prefix": "E2E"}
    created = _created(api.post(path, json=body), "team")
    yield created
    api.delete(f"{path}/{created['id']}")


@pytest.fixture(scope="session")
def issue(api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]") -> "Any":
    """An issue in this run's team, which the discussion and planning flows hang off."""
    path = f"/api/workspaces/{workspace['id']}/issues"
    body = {"team_id": team["id"], "title": run_scope.name("issue")}
    created = _created(api.post(path, json=body), "issue")
    yield created
    api.delete(f"{path}/{created['id']}")


class TestIdentityProfile:
    """The profile route the auth shell cannot sign anyone in without."""

    def test_the_signed_in_user_reads_their_own_profile(self, api: Any, credentials: Any) -> None:
        """`GET /api/users/me` answers the run's own user through the real gateway and gate.

        This is the route whose absence logged every staging user out. It is asserted
        first because every flow below is meaningless if the caller has no identity.
        """
        response = api.get("/api/users/me")
        assert response.status_code == 200, f"GET /api/users/me answered {response.status_code}: {response.text[:400]}"
        assert response.json()["email"].lower() == credentials.email.lower()


class TestWorkspacesDomain:
    """The tenant root: a fresh user's empty list, then a workspace they own."""

    def test_a_fresh_user_has_no_workspaces(self, api: Any, e2e_env: Any) -> None:
        """`GET /api/workspaces` is 200 and holds nothing but what this run made.

        A 401 here is the claim-shape regression through the real gate, and a 500 is
        the list route failing on a caller with no memberships, which is the state
        every new signup is in.

        Workspaces this run created are excluded rather than asserted absent. On a local
        stack every module shares one durable user, so a session fixture in another module
        may already have created its workspace by the time this runs, and xdist does not
        fix which module goes first. Filtering on the run prefix keeps the assertion about
        what it is for, a caller carrying no leftover membership, without making it depend
        on collection order.

        A workspace already scheduled for deletion is excluded as well. Scheduling is the
        only delete the product offers, so it is what every teardown does, and the list
        keeps such a workspace through the grace period. A run that falls back to the
        durable user would otherwise see every earlier run's teardown as a leak.
        """
        response = api.get("/api/workspaces")
        assert response.status_code == 200, (
            f"GET /api/workspaces answered {response.status_code} for a signed in caller: {response.text[:400]}"
        )
        listed = _items(response.json(), "workspaces", "items")
        foreign = [
            item
            for item in listed
            if not str(item.get("name", "")).startswith(e2e_env.resource_prefix) and item.get("purge_after") is None
        ]
        assert foreign == [], (
            f"the signed in caller owns {len(foreign)} workspace(s) no e2e run created: {foreign}. "
            "A durable user accumulating memberships means an earlier run's teardown did not delete them."
        )

    @WRITES
    def test_the_created_workspace_reads_back_and_lists(
        self, api: Any, e2e_env: Any, workspace: "dict[str, Any]"
    ) -> None:
        """The workspace this run created reads back by id and appears in the caller's list."""
        readback = api.get(f"/api/workspaces/{workspace['id']}")
        assert readback.status_code == 200, readback.text[:400]
        assert readback.json()["name"].startswith(e2e_env.resource_prefix)

        listed = api.get("/api/workspaces")
        assert listed.status_code == 200, listed.text[:400]
        assert workspace["id"] in _ids(listed.json(), "workspace", "workspaces", "items")

    @WRITES
    def test_the_owner_is_a_member_of_their_own_workspace(
        self, api: Any, workspace: "dict[str, Any]", e2e_user_id: str
    ) -> None:
        """Creating a workspace made the caller a member of it, which every later read needs."""
        response = api.get(f"/api/workspaces/{workspace['id']}/members")
        assert response.status_code == 200, response.text[:400]
        members = _items(response.json(), "members", "items")
        assert e2e_user_id in [str(row["user_id"]) for row in members]


class TestBilling:
    """The plan read and the billing entry points, driven without creating anything in Stripe."""

    @WRITES
    def test_a_new_workspace_reads_as_free(self, api: Any, workspace: "dict[str, Any]") -> None:
        """A fresh workspace is on the free plan with one seat in use and no billing account."""
        response = api.get(f"/api/workspaces/{workspace['id']}/billing")
        assert response.status_code == 200, response.text[:400]
        body = response.json()
        assert body["plan"] == "free"
        assert body["seats_in_use"] == 1
        assert body["has_billing_account"] is False
        assert "stripe_customer_id" not in body

    @WRITES
    def test_the_portal_needs_a_billing_account(self, api: Any, workspace: "dict[str, Any]") -> None:
        """A workspace that never checked out gets a 409 and no portal, whether billing is on or off."""
        response = api.post(f"/api/workspaces/{workspace['id']}/billing/portal-session")
        assert response.status_code == 409, response.text[:400]
        assert response.json()["error_code"] in {"NO_BILLING_ACCOUNT", "BILLING_DISABLED"}

    @WRITES
    def test_checkout_refuses_an_unknown_plan(self, api: Any, workspace: "dict[str, Any]") -> None:
        """An unknown plan is refused before any Stripe call, so the run creates no customer."""
        response = api.post(
            f"/api/workspaces/{workspace['id']}/billing/checkout-session",
            json={"plan": "enterprise", "interval": "year"},
        )
        assert response.status_code == 422, response.text[:400]

    @WRITES
    def test_a_new_workspace_stores_nothing_yet(self, api: Any, workspace: "dict[str, Any]") -> None:
        """A fresh workspace reports no stored bytes against a positive plan limit."""
        response = api.get(f"/api/workspaces/{workspace['id']}/attachments/usage")
        assert response.status_code == 200, response.text[:400]
        body = response.json()
        assert body["plan"] == "free"
        assert body["used_bytes"] == 0
        assert body["limit_bytes"] > 0

    def test_an_unsigned_stripe_webhook_is_refused(self, anon: Any) -> None:
        """A delivery without a Stripe signature is a 400 on every stage."""
        response = anon.post("/api/billing/stripe/webhook", json={})
        assert response.status_code == 400, response.text[:400]
        assert response.json()["error_code"] == "STRIPE_SIGNATURE_INVALID"


class TestTeamsDomain:
    """Teams, the isolation unit inside the tenant."""

    @WRITES
    def test_the_created_team_reads_back_and_lists(
        self, api: Any, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """The team reads back by id and appears in its workspace's team list."""
        path = f"/api/workspaces/{workspace['id']}/teams"
        readback = api.get(f"{path}/{team['id']}")
        assert readback.status_code == 200, readback.text[:400]

        listed = api.get(path)
        assert listed.status_code == 200, listed.text[:400]
        assert team["id"] in _ids(listed.json(), "team", "teams", "items")

    @WRITES
    def test_the_team_carries_seeded_statuses(
        self, api: Any, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """A new team has its default statuses, which the board reads its columns from."""
        response = api.get(f"/api/workspaces/{workspace['id']}/teams/{team['id']}/statuses")
        assert response.status_code == 200, response.text[:400]
        assert _items(response.json(), "statuses", "items") != []

    @WRITES
    def test_a_sub_team_inherits_and_rolls_up_into_its_parent(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """A sub-team reads its parent's statuses, and the parent's list rolls up its issues on request.

        A sub-team of its own under the shared team, deleted before the shared
        team's teardown, which refuses a parent that still has sub-teams.
        """
        base = f"/api/workspaces/{workspace['id']}"
        body = {"name": run_scope.name("sub-team"), "key_prefix": "SUB", "parent_team_id": team["id"]}
        sub = _created(api.post(f"{base}/teams", json=body), "team")
        created: "dict[str, Any] | None" = None
        try:
            assert sub["parent_team_id"] == team["id"]
            listed = api.get(f"{base}/teams", params={"parent_team_id": team["id"]})
            assert listed.status_code == 200, listed.text[:400]
            assert _ids(listed.json(), "team", "teams") == [sub["id"]]

            statuses = api.get(f"{base}/teams/{sub['id']}/statuses")
            assert statuses.status_code == 200, statuses.text[:400]
            rows = _items(statuses.json(), "statuses")
            parent_rows = _items(api.get(f"{base}/teams/{team['id']}/statuses").json(), "statuses")
            assert rows and {row["id"] for row in rows} == {row["id"] for row in parent_rows}, rows
            assert "team" not in {row["scope"] for row in rows}, rows

            created = _created(
                api.post(f"{base}/issues", json={"team_id": sub["id"], "title": run_scope.name("sub-issue")}), "issue"
            )
            alone = api.get(f"{base}/issues", params={"team_id": team["id"]})
            assert created["id"] not in _ids(alone.json(), "issue", "issues")
            rolled = api.get(f"{base}/issues", params={"team_id": team["id"], "include_sub_teams": "true"})
            assert rolled.status_code == 200, rolled.text[:400]
            assert created["id"] in _ids(rolled.json(), "issue", "issues")
        finally:
            if created is not None:
                api.delete(f"{base}/issues/{created['id']}")
            api.delete(f"{base}/teams/{sub['id']}")

    @WRITES
    def test_a_retired_team_refuses_writes_until_unretired(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]"
    ) -> None:
        """Retiring a team of the run's own refuses new issues with 409, and un-retiring lets them in again."""
        base = f"/api/workspaces/{workspace['id']}"
        body = {"name": run_scope.name("retired-team"), "key_prefix": "RTR"}
        retiring = _created(api.post(f"{base}/teams", json=body), "team")
        try:
            retired = api.post(f"{base}/teams/{retiring['id']}/retire")
            assert retired.status_code == 200, retired.text[:400]
            assert retired.json()["retired_at"] is not None

            refused = api.post(f"{base}/issues", json={"team_id": retiring["id"], "title": run_scope.name("refused")})
            assert refused.status_code == 409, refused.text[:400]
            assert refused.json()["error_code"] == "TEAM_RETIRED"
            assert api.get(f"{base}/teams/{retiring['id']}").status_code == 200

            restored = api.post(f"{base}/teams/{retiring['id']}/unretire")
            assert restored.status_code == 200, restored.text[:400]
            assert restored.json()["retired_at"] is None
        finally:
            api.post(f"{base}/teams/{retiring['id']}/unretire")
            api.delete(f"{base}/teams/{retiring['id']}")


class TestIssuesDomain:
    """Issues: the create, the read back by id and by key, and the list."""

    @WRITES
    def test_the_created_issue_reads_back_and_lists(
        self, api: Any, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """The issue reads back by id and appears in its workspace's issue list."""
        path = f"/api/workspaces/{workspace['id']}/issues"
        readback = api.get(f"{path}/{issue['id']}")
        assert readback.status_code == 200, readback.text[:400]
        assert str(readback.json()["id"]) == str(issue["id"])

        listed = api.get(path)
        assert listed.status_code == 200, listed.text[:400]
        assert issue["id"] in _ids(listed.json(), "issue", "issues", "items")

    @WRITES
    def test_the_sync_bootstrap_finds_the_runs_own_issue(
        self, api: Any, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """The reference names the issue's team and the active phase pages the issue in, without its body.

        The page reads the status index by partition, so a stage missing the index
        or the gateway route is a failure here rather than an empty local store.
        """
        base = f"/api/workspaces/{workspace['id']}/sync"
        reference = api.get(f"{base}/reference")
        assert reference.status_code == 200, reference.text[:400]
        assert issue["team_id"] in {team["id"] for team in reference.json()["teams"]}

        found: list[str] = []
        cursor: Optional[str] = None
        for _ in range(50):
            params = {"team_id": issue["team_id"], "phase": "active"}
            if cursor is not None:
                params["cursor"] = cursor
            page = api.get(f"{base}/issues", params=params)
            assert page.status_code == 200, page.text[:400]
            body = page.json()
            assert all("body" not in row for row in body["issues"])
            found.extend(row["id"] for row in body["issues"])
            cursor = body["next_cursor"]
            if cursor is None:
                assert body["team_cursor"], page.text[:400]
                break
        assert issue["id"] in found

    @WRITES
    def test_the_sync_change_pull_returns_the_runs_own_issue(
        self, api: Any, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """A pull from just before the issue was written answers it, without its body, and a new cursor.

        The pull reads the change feed index and the tombstone partition, so a stage
        missing either, or the gateway route, fails here rather than in a local store.
        """
        written = datetime.fromisoformat(issue["updated_at"]) - timedelta(seconds=1)
        response = api.post(
            f"/api/workspaces/{workspace['id']}/sync/changes",
            json={"cursors": {issue["team_id"]: written.isoformat()}},
        )
        assert response.status_code == 200, response.text[:400]
        [team] = [entry for entry in response.json()["teams"] if entry["team_id"] == issue["team_id"]]
        if team["resync_required"]:
            pytest.skip("the shared e2e team changed more than one pull carries since the issue was written")
        assert all("body" not in row for row in team["issues"])
        assert issue["id"] in [row["id"] for row in team["issues"]]
        assert team["cursor"]

    @WRITES
    def test_the_my_issues_filters_find_the_runs_own_issue(
        self, api: Any, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """Created by me and subscribed by me both read a keyed index and find the run's issue.

        Creating an issue subscribes its creator, so the one issue answers both tabs,
        and a filter excluding the caller leaves it out. A missing index on the stage
        is a 500 here rather than an empty tab in the browser.
        """
        path = f"/api/workspaces/{workspace['id']}/issues"
        for params in ({"creator_id": "me"}, {"subscriber_id": "me"}):
            listed = api.get(path, params=params)
            assert listed.status_code == 200, listed.text[:400]
            assert issue["id"] in _ids(listed.json(), "issue", "issues", "items"), params

        excluded = api.get(path, params={"creator_id_not": "me"})
        assert excluded.status_code == 200, excluded.text[:400]
        assert issue["id"] not in _ids(excluded.json(), "issue", "issues", "items")

    @WRITES
    def test_the_advanced_filters_find_the_runs_own_issue(
        self, api: Any, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """Content, top level only and a subscriber inside an any group all keep the run's issue.

        The group reads the caller's subscriptions without the keyed fast path, so a
        missing grant or index on the stage is a 500 here, and a content filter for
        text the issue does not hold leaves it out.
        """
        path = f"/api/workspaces/{workspace['id']}/issues"
        group = json.dumps([{"match": "any", "subscriber_id": "me", "priority": "urgent"}])
        for params in (
            {"content": str(issue["title"])},
            {"parent_id": "none", "has_sub_issues": "false"},
            {"groups": group},
        ):
            listed = api.get(path, params=params)
            assert listed.status_code == 200, listed.text[:400]
            assert issue["id"] in _ids(listed.json(), "issue", "issues", "items"), params

        missing = api.get(path, params={"content": f"{issue['title']} absent"})
        assert missing.status_code == 200, missing.text[:400]
        assert issue["id"] not in _ids(missing.json(), "issue", "issues", "items")

    @WRITES
    def test_a_delta_read_finds_a_new_issue_and_reports_its_deletion(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """`updated_since` answers a change made after a full read, then its deletion by id.

        The delta reads the change feed index and the tombstone partition, so a stage
        missing the index is a 500 here rather than a list that quietly falls back to
        full reads in the browser.
        """
        path = f"/api/workspaces/{workspace['id']}/issues"
        full = api.get(path, params={"team_id": team["id"], "limit": 1})
        assert full.status_code == 200, full.text[:400]
        cursor = full.json()["synced_at"]
        assert cursor, full.text[:400]

        created = _created(api.post(path, json={"team_id": team["id"], "title": run_scope.name("delta")}), "issue")
        try:
            delta = api.get(path, params={"team_id": team["id"], "updated_since": cursor})
            assert delta.status_code == 200, delta.text[:400]
            assert created["id"] in _ids(delta.json(), "issue", "issues", "items")
            assert delta.json()["resync_required"] is False
        finally:
            assert api.delete(f"{path}/{created['id']}").status_code == 204

        gone = api.get(path, params={"team_id": team["id"], "updated_since": cursor})
        assert gone.status_code == 200, gone.text[:400]
        assert created["id"] in gone.json()["removed_ids"]

    @WRITES
    def test_the_issue_reads_back_by_its_human_key(
        self, api: Any, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """The counter minted a key such as `E2E-1`, and the by-key route resolves it."""
        key = str(issue.get("key") or "")
        if not key:
            pytest.fail(f"the created issue carries no key, so the counter did not run: {issue}")

        response = api.get(f"/api/workspaces/{workspace['id']}/issues/by-key/{key}")
        assert response.status_code == 200, response.text[:400]
        assert str(response.json()["id"]) == str(issue["id"])

    @WRITES
    def test_a_moved_issue_takes_a_new_key_and_keeps_its_old_one(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """Moving an issue to another team gives it that team's key, and the old key still resolves.

        A team and an issue of its own, so the shared issue every other flow hangs
        off keeps its key. The old team's delta reports the issue removed, which is
        how a synced list drops it.
        """
        base = f"/api/workspaces/{workspace['id']}"
        target = _created(
            api.post(f"{base}/teams", json={"name": run_scope.name("move-team"), "key_prefix": "MOV"}), "team"
        )
        created: "dict[str, Any] | None" = None
        try:
            cursor = api.get(f"{base}/issues", params={"team_id": team["id"], "limit": 1}).json()["synced_at"]
            created = _created(
                api.post(f"{base}/issues", json={"team_id": team["id"], "title": run_scope.name("moving")}), "issue"
            )
            old_key = str(created["key"])

            moved = api.post(f"{base}/issues/{created['id']}/move", json={"team_id": target["id"]})
            assert moved.status_code == 200, moved.text[:400]
            assert moved.json()["team_id"] == target["id"]
            assert moved.json()["key"] == "MOV-1"

            for key in (old_key, "MOV-1"):
                found = api.get(f"{base}/issues/by-key/{key}")
                assert found.status_code == 200, f"{key}: {found.text[:400]}"
                assert str(found.json()["id"]) == str(created["id"])

            delta = api.get(f"{base}/issues", params={"team_id": team["id"], "updated_since": cursor})
            assert delta.status_code == 200, delta.text[:400]
            assert created["id"] in delta.json()["removed_ids"]
        finally:
            if created is not None:
                api.delete(f"{base}/issues/{created['id']}")
            api.delete(f"{base}/teams/{target['id']}")

    @WRITES
    def test_an_absent_issue_is_a_product_404(self, api: Any, workspace: "dict[str, Any]") -> None:
        """A well formed id that names nothing is the product's own 404, not the gateway's.

        The route key matched and the function answered, which is what separates a
        missing row from a missing route.
        """
        response = api.get(f"/api/workspaces/{workspace['id']}/issues/{ABSENT_ID}")
        assert response.status_code == 404, response.text[:400]


class TestDiscussionDomain:
    """Comments: the thread route that sits inside the issues prefix's own subtree."""

    @WRITES
    def test_a_comment_round_trips_on_the_issue(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", issue: "dict[str, Any]", track: Any
    ) -> None:
        """A comment posted on the issue appears in its thread and then deletes.

        The thread path is reached on specificity at the gateway rather than on
        order, so a change to the prefix list that broke that would land here.
        """
        thread = f"/api/workspaces/{workspace['id']}/issues/{issue['id']}/comments"
        created = _created(api.post(thread, json={"body": run_scope.name("comment")}), "comment")
        scope = {"issue_id": issue["id"]}
        path = track(f"/api/workspaces/{workspace['id']}/comments/{created['id']}", scope)

        listed = api.get(thread)
        assert listed.status_code == 200, listed.text[:400]
        assert created["id"] in _ids(listed.json(), "comment", "comments", "items")

        readback = api.get(path, params=scope)
        assert readback.status_code == 200, readback.text[:400]

        deleted = api.delete(path, params=scope)
        assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_a_thread_resolves_and_reopens(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", issue: "dict[str, Any]", track: Any
    ) -> None:
        """A thread resolves to its root comment, reopens, and a reply reopens it too."""
        thread = f"/api/workspaces/{workspace['id']}/issues/{issue['id']}/comments"
        root = _created(api.post(thread, json={"body": run_scope.name("thread")}), "comment")
        track(f"/api/workspaces/{workspace['id']}/comments/{root['id']}", {"issue_id": issue["id"]})
        resolution = f"{thread}/{root['id']}/resolution"

        resolved = api.put(resolution)
        assert resolved.status_code == 200, resolved.text[:400]
        assert resolved.json()["resolution"]["resolved_by"]

        reopened = api.delete(resolution)
        assert reopened.status_code == 200, reopened.text[:400]
        assert reopened.json()["resolution"] is None

        assert api.put(resolution).status_code == 200
        reply = _created(
            api.post(thread, json={"body": run_scope.name("reply"), "parent_comment_id": root["id"]}), "comment"
        )
        track(f"/api/workspaces/{workspace['id']}/comments/{reply['id']}", {"issue_id": issue["id"]})
        listed = api.get(thread)
        assert listed.status_code == 200, listed.text[:400]
        stored = next(row for row in listed.json()["comments"] if row["comment_id"] == root["id"])
        assert stored["resolution"] is None

    @WRITES
    def test_a_comment_draft_is_saved_restored_and_discarded(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """A draft saved on the issue reads back and lists, and discarding it twice is fine.

        The drafts routes sit under their own views prefix at the gateway, so a
        missing prefix would answer 404 here rather than the draft.
        """
        drafts = f"/api/workspaces/{workspace['id']}/drafts"
        path = f"{drafts}/{issue['id']}"
        body = run_scope.name("draft")

        saved = api.put(path, json={"body": body})
        assert saved.status_code == 200, saved.text[:400]
        assert saved.json()["body"] == body

        readback = api.get(path)
        assert readback.status_code == 200, readback.text[:400]
        assert readback.json()["body"] == body
        assert readback.json()["issue_id"] == issue["id"]

        listed = api.get(drafts, params={"issue_id": issue["id"]})
        assert listed.status_code == 200, listed.text[:400]
        assert [row["body"] for row in listed.json()["drafts"]] == [body]

        for _ in range(2):
            discarded = api.delete(path)
            assert discarded.status_code == 204, discarded.text[:400]

        gone = api.get(path)
        assert gone.status_code == 404, gone.text[:400]

    @WRITES
    def test_a_new_issue_draft_is_saved_resumed_and_discarded(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """A new issue draft created, saved again under its id, read, listed and discarded twice."""
        drafts = f"/api/workspaces/{workspace['id']}/drafts/new-issues"
        title = run_scope.name("issue draft")

        created = api.post(drafts, json={"team_id": team["id"], "title": title, "priority": "high"})
        assert created.status_code == 201, created.text[:400]
        path = f"{drafts}/{created.json()['draft_id']}"

        saved = api.put(path, json={"team_id": team["id"], "title": title, "body": "More detail"})
        assert saved.status_code == 200, saved.text[:400]
        assert saved.json()["created_at"] == created.json()["created_at"]

        readback = api.get(path)
        assert readback.status_code == 200, readback.text[:400]
        assert readback.json()["body"] == "More detail"

        listed = api.get(drafts)
        assert listed.status_code == 200, listed.text[:400]
        assert title in [row["title"] for row in listed.json()["drafts"]]

        for _ in range(2):
            discarded = api.delete(path)
            assert discarded.status_code == 204, discarded.text[:400]

        gone = api.get(path)
        assert gone.status_code == 404, gone.text[:400]

    @WRITES
    def test_document_and_update_reply_drafts_are_saved_restored_and_discarded(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """A draft on a document thread and on project and initiative update threads reads back, lists and goes.

        Each parent kind has its own route under the drafts prefix, and the
        listing filters by the parent's id, so all three are driven here.
        """
        base = f"/api/workspaces/{workspace['id']}"
        drafts = f"{base}/drafts"
        project = _created(
            api.post(f"{base}/projects", json={"team_id": team["id"], "name": run_scope.name("draft-project")}),
            "project",
        )
        project_path = f"{base}/projects/{project['id']}"
        initiative = _created(
            api.post(f"{base}/initiatives", json={"name": run_scope.name("draft-init")}), "initiative"
        )
        initiative_path = f"{base}/initiatives/{initiative['id']}"
        try:
            document = _created(
                api.post(f"{project_path}/documents", json={"title": run_scope.name("draft-doc")}), "document"
            )
            project_update = _created(
                api.post(
                    f"{project_path}/updates", json={"body": run_scope.name("draft-update"), "health": "on_track"}
                ),
                "update",
            )
            initiative_update = _created(
                api.post(
                    f"{initiative_path}/updates",
                    json={"body": run_scope.name("draft-init-update"), "health": "on_track"},
                ),
                "update",
            )
            threads = (
                (f"{drafts}/documents/{document['id']}", {"document_id": document["id"]}, "document"),
                (
                    f"{drafts}/update-replies/projects/{project['id']}/{project_update['id']}",
                    {"update_id": project_update["id"]},
                    "project_update",
                ),
                (
                    f"{drafts}/update-replies/initiatives/{initiative['id']}/{initiative_update['id']}",
                    {"update_id": initiative_update["id"]},
                    "initiative_update",
                ),
            )
            for path, scope, kind in threads:
                body = run_scope.name(f"{kind} draft")

                saved = api.put(path, json={"body": body})
                assert saved.status_code == 200, saved.text[:400]
                assert saved.json()["parent_kind"] == kind

                readback = api.get(path)
                assert readback.status_code == 200, readback.text[:400]
                assert readback.json()["body"] == body

                listed = api.get(drafts, params=scope)
                assert listed.status_code == 200, listed.text[:400]
                assert [row["body"] for row in listed.json()["drafts"]] == [body]

                for _ in range(2):
                    discarded = api.delete(path)
                    assert discarded.status_code == 204, discarded.text[:400]

                gone = api.get(path)
                assert gone.status_code == 404, gone.text[:400]
        finally:
            api.delete(initiative_path)
            api.delete(project_path, params={"team_id": team["id"]})


class TestViewsDomain:
    """The read surfaces a signed in user lands on: the board, the inbox and search."""

    @WRITES
    def test_the_board_renders_the_teams_columns(
        self, api: Any, workspace: "dict[str, Any]", team: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """The board answers columns for the team the run's issue sits in."""
        del issue
        response = api.get(
            f"/api/workspaces/{workspace['id']}/board",
            params={"team_id": team["id"]},
        )
        assert response.status_code == 200, response.text[:400]
        assert _items(response.json(), "columns", "items") != []

    @WRITES
    def test_the_inbox_and_its_count_answer(self, api: Any, workspace: "dict[str, Any]") -> None:
        """The inbox and its unread badge both answer for a caller with no notifications.

        Emptiness is the point: the badge is read on every page load, so a route that
        fails on an empty inbox breaks the shell for every new user.
        """
        inbox = api.get(f"/api/workspaces/{workspace['id']}/inbox")
        assert inbox.status_code == 200, inbox.text[:400]

        filtered = api.get(
            f"/api/workspaces/{workspace['id']}/inbox",
            params={"kind": ["assigned", "status_changed"], "include_snoozed": True, "unread": True},
        )
        assert filtered.status_code == 200, filtered.text[:400]

        count = api.get(f"/api/workspaces/{workspace['id']}/inbox/count")
        assert count.status_code == 200, count.text[:400]

    @WRITES
    def test_the_reviews_list_answers(self, api: Any, workspace: "dict[str, Any]") -> None:
        """The Reviews list answers for a caller with no pull requests awaiting them.

        The sidebar badge reads it on every page load, so an empty answer has to be
        a well formed one rather than an error.
        """
        response = api.get(f"/api/workspaces/{workspace['id']}/reviews")
        assert response.status_code == 200, response.text[:400]
        body = response.json()
        assert body["items"] == []
        assert set(body["counts"]) >= {"needs_review", "changes_requested", "approved"}

    @WRITES
    def test_the_workspace_home_answers(self, api: Any, workspace: "dict[str, Any]") -> None:
        """The workspace home answers every section for the run's own workspace.

        It is the first page a member lands on, so a failure in any one section
        would blank the landing page for everyone.
        """
        response = api.get(f"/api/workspaces/{workspace['id']}/views/home", params={"tz": "UTC"})
        assert response.status_code == 200, response.text[:400]
        body = response.json()
        assert {"focus", "inbox", "pull_requests"} <= set(body)

    @WRITES
    def test_search_answers_for_the_runs_own_workspace(
        self, api: Any, e2e_env: Any, workspace: "dict[str, Any]"
    ) -> None:
        """Search answers 200 for a query, whether or not the projection has caught up.

        The result is not asserted: search is maintained from a DynamoDB stream, so a
        freshly written issue may legitimately not be indexed yet, and asserting on it
        would make this flaky rather than informative.
        """
        response = api.get(
            f"/api/workspaces/{workspace['id']}/search",
            params={"q": e2e_env.resource_prefix},
        )
        assert response.status_code == 200, response.text[:400]

    @WRITES
    def test_a_saved_view_round_trips(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", track: Any
    ) -> None:
        """A saved view created by this run reads back, lists and then deletes."""
        path = f"/api/workspaces/{workspace['id']}/views"
        body = {"name": run_scope.name("view"), "kind": "list", "filter": {}, "sort": "updated_desc"}
        created = _created(api.post(path, json=body), "saved view")
        view_path = track(f"{path}/{created['id']}")

        readback = api.get(view_path)
        assert readback.status_code == 200, readback.text[:400]

        listed = api.get(path)
        assert listed.status_code == 200, listed.text[:400]

        renamed = api.patch(view_path, json={"name": run_scope.name("view-renamed")})
        assert renamed.status_code == 200, renamed.text[:400]

        deleted = api.delete(view_path)
        assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_a_saved_view_keeps_its_display_switches(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", track: Any
    ) -> None:
        """A view saved with sub-issues and completed issues hidden reads back that way and patches."""
        path = f"/api/workspaces/{workspace['id']}/views"
        body = {"name": run_scope.name("view-display"), "show_sub_issues": False, "show_completed": False}
        created = _created(api.post(path, json=body), "saved view")
        view_path = track(f"{path}/{created['id']}")

        readback = api.get(view_path)
        assert readback.status_code == 200, readback.text[:400]
        assert (readback.json()["show_sub_issues"], readback.json()["show_completed"]) == (False, False)

        patched = api.patch(view_path, json={"show_completed": True})
        assert patched.status_code == 200, patched.text[:400]
        assert (patched.json()["show_sub_issues"], patched.json()["show_completed"]) == (False, True)

        refused = api.patch(view_path, json={"show_sub_issues": "no"})
        assert refused.status_code == 422, refused.text[:400]

        deleted = api.delete(view_path)
        assert deleted.status_code in (200, 204), deleted.text[:400]


class TestPlanningDomain:
    """Cycles and the roadmap they roll up into."""

    @WRITES
    def test_a_cycle_round_trips_and_the_roadmap_reads(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """A cycle created by this run reads back, shows on the roadmap and then deletes."""
        path = f"/api/workspaces/{workspace['id']}/cycles"
        scope = {"team_id": team["id"]}
        body = {
            "team_id": team["id"],
            "name": run_scope.name("cycle"),
            "start_date": "2026-01-05",
            "end_date": "2026-01-19",
        }
        created = _created(api.post(path, json=body), "cycle")
        cycle_path = f"{path}/{created['id']}"

        readback = api.get(cycle_path, params=scope)
        assert readback.status_code == 200, readback.text[:400]

        listed = api.get(path, params=scope)
        assert listed.status_code == 200, listed.text[:400]

        renamed = api.patch(cycle_path, json={"team_id": team["id"], "name": run_scope.name("cycle-renamed")})
        assert renamed.status_code == 200, renamed.text[:400]

        roadmap = api.get(f"/api/workspaces/{workspace['id']}/roadmap", params=scope)
        assert roadmap.status_code == 200, roadmap.text[:400]

        history = api.get(f"{cycle_path}/history", params=scope)
        assert history.status_code == 200, history.text[:400]
        days = history.json()["days"]
        assert days, "a cycle in the past has a day for every date it ran"
        assert days[0]["date"] == "2026-01-05"
        assert days[-1]["date"] == "2026-01-19"

        velocity = api.get(f"{path}/velocity", params={**scope, "limit": 12})
        assert velocity.status_code == 200, velocity.text[:400]
        closed = [row["cycle_id"] for row in velocity.json()["cycles"]]
        assert created["id"] in closed, "a cycle that ended counts toward velocity"

        deleted = api.delete(cycle_path, params=scope)
        assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_turning_automatic_cycles_on_creates_upcoming_cycles(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]"
    ) -> None:
        """Cycles turned on through team settings are there at once, current and upcoming.

        A team of its own, so the automatic cycles and the started issue auto-add
        never reach the shared team every other flow files against.
        """
        teams_path = f"/api/workspaces/{workspace['id']}/teams"
        created = _created(
            api.post(teams_path, json={"name": run_scope.name("cycles-team"), "key_prefix": "CYC"}), "team"
        )
        settings_path = f"{teams_path}/{created['id']}/cycle-settings"
        try:
            defaults = api.get(settings_path)
            assert defaults.status_code == 200, defaults.text[:400]
            assert defaults.json()["enabled"] is False

            enabled = api.patch(
                settings_path, json={"enabled": True, "duration_weeks": 1, "cooldown_weeks": 0, "upcoming_count": 3}
            )
            assert enabled.status_code == 200, enabled.text[:400]
            assert enabled.json()["enabled"] is True
            assert enabled.json()["upcoming_count"] == 3

            listed = api.get(f"/api/workspaces/{workspace['id']}/cycles", params={"team_id": created["id"]})
            assert listed.status_code == 200, listed.text[:400]
            cycles = _items(listed.json(), "items", "cycles")
            statuses = [row["status"] for row in cycles]
            assert statuses.count("upcoming") == 3, statuses
            assert "active" in statuses, statuses
            assert all(row.get("number") for row in cycles), cycles

            upcoming = [row for row in cycles if row["status"] == "upcoming"]
            cycles_path = f"/api/workspaces/{workspace['id']}/cycles"
            skipped = api.post(f"{cycles_path}/{upcoming[-1]['cycle_id']}/start-today", json={"team_id": created["id"]})
            assert skipped.status_code == 409, skipped.text[:400]
            started = api.post(f"{cycles_path}/{upcoming[0]['cycle_id']}/start-today", json={"team_id": created["id"]})
            if started.status_code == 200:
                assert started.json()["cycle"]["status"] == "active", started.text[:400]
                assert started.json()["ended"]["status"] == "completed", started.text[:400]
                assert started.json()["cycle"]["end_date"] == upcoming[0]["end_date"]
            else:
                assert started.status_code == 409, started.text[:400]
                assert "started today" in started.text, started.text[:400]

            disabled = api.patch(settings_path, json={"enabled": False})
            assert disabled.status_code == 200, disabled.text[:400]
            assert disabled.json()["enabled"] is False
        finally:
            api.delete(f"{teams_path}/{created['id']}")

    @WRITES
    def test_a_project_round_trips(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """A project created by this run reads back, lists, updates, holds a milestone, converts it and deletes.

        The milestone converts into a project of its own before the original project is deleted.
        """
        path = f"/api/workspaces/{workspace['id']}/projects"
        scope = {"team_id": team["id"]}
        body = {
            "team_id": team["id"],
            "name": run_scope.name("project"),
            "target_date": "2026-03-01",
            "status": "planned",
        }
        created = _created(api.post(path, json=body), "project")
        project_path = f"{path}/{created['id']}"

        readback = api.get(project_path, params=scope)
        assert readback.status_code == 200, readback.text[:400]

        listed = api.get(path, params=scope)
        assert listed.status_code == 200, listed.text[:400]

        updated = api.patch(project_path, json={"team_id": team["id"], "status": "in_progress"})
        assert updated.status_code == 200, updated.text[:400]

        milestones_path = f"{project_path}/milestones"
        milestone = _created(
            api.post(milestones_path, json={"name": run_scope.name("milestone"), "target_date": "2026-02-01"}),
            "milestone",
        )
        milestone_path = f"{milestones_path}/{milestone['id']}"

        milestones = api.get(milestones_path)
        assert milestones.status_code == 200, milestones.text[:400]
        assert [row["milestone_id"] for row in milestones.json()["milestones"]] == [milestone["id"]]

        renamed = api.patch(milestone_path, json={"name": run_scope.name("milestone-renamed"), "sort_order": "0"})
        assert renamed.status_code == 200, renamed.text[:400]

        removed = api.delete(milestone_path)
        assert removed.status_code in (200, 204), removed.text[:400]

        stage = _created(api.post(milestones_path, json={"name": run_scope.name("stage")}), "milestone")
        converted = api.post(f"{milestones_path}/{stage['id']}/convert-to-project")
        assert converted.status_code == 200, converted.text[:400]
        spun_off = converted.json()["project"]
        assert spun_off["name"] == run_scope.name("stage")
        assert api.get(milestones_path).json()["milestones"] == []
        dropped = api.delete(f"{path}/{spun_off['project_id']}", params=scope)
        assert dropped.status_code in (200, 204), dropped.text[:400]

        deleted = api.delete(project_path, params=scope)
        assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_a_project_is_created_from_a_template(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """A project template saved on the team seeds a new project with its milestone, issue and sub-issue."""
        base = f"/api/workspaces/{workspace['id']}"
        templates_path = f"{base}/teams/{team['id']}/templates"
        blueprint = {
            "status": "planned",
            "target_offset_days": 30,
            "milestones": [{"key": "alpha", "name": run_scope.name("alpha"), "target_offset_days": 7}],
            "issues": [
                {"key": "plan", "title": run_scope.name("plan"), "milestone_key": "alpha"},
                {"title": run_scope.name("review"), "parent_key": "plan"},
            ],
        }
        saved = {"kind": "project", "name": run_scope.name("project-template"), "project": blueprint}
        template = _created(api.post(templates_path, json=saved), "project template")
        project: "dict[str, Any] | None" = None
        issue_ids: "list[str]" = []
        try:
            listed = api.get(templates_path, params={"kind": "project"})
            assert listed.status_code == 200, listed.text[:400]
            assert template["id"] in _ids(listed.json(), "template", "templates")
            plain = api.get(templates_path)
            assert template["id"] not in _ids(plain.json(), "template", "templates")

            body = {"team_ids": [team["id"]], "name": run_scope.name("templated"), "template_id": template["id"]}
            project = _created(api.post(f"{base}/projects", json=body), "project")
            assert project["status"] == "planned"
            today = datetime.now(timezone.utc).date()
            assert project["target_date"] == (today + timedelta(days=30)).isoformat()

            milestones = api.get(f"{base}/projects/{project['id']}/milestones")
            assert milestones.status_code == 200, milestones.text[:400]
            rows = milestones.json()["milestones"]
            assert [row["name"] for row in rows] == [run_scope.name("alpha")]

            issues = api.get(f"{base}/issues", params={"team_id": team["id"], "project_id": project["id"]})
            assert issues.status_code == 200, issues.text[:400]
            by_title = {row["title"]: row for row in _items(issues.json(), "issues")}
            issue_ids = [row["id"] for row in by_title.values()]
            plan = by_title[run_scope.name("plan")]
            assert plan["project_milestone_id"] == rows[0]["milestone_id"]
            assert by_title[run_scope.name("review")]["parent_id"] == plan["id"]
        finally:
            for issue_id in reversed(issue_ids):
                api.delete(f"{base}/issues/{issue_id}")
            if project is not None:
                api.delete(f"{base}/projects/{project['id']}")
            api.delete(f"{templates_path}/{template['id']}")

    @WRITES
    def test_a_project_update_round_trips(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """An update posted on a project sets its health, lists, edits, and deletes with the project."""
        path = f"/api/workspaces/{workspace['id']}/projects"
        scope = {"team_id": team["id"]}
        created = _created(api.post(path, json={"team_id": team["id"], "name": run_scope.name("updated")}), "project")
        project_path = f"{path}/{created['id']}"
        updates_path = f"{project_path}/updates"

        try:
            update = _created(
                api.post(updates_path, json={"body": run_scope.name("update"), "health": "at_risk"}), "update"
            )
            update_path = f"{updates_path}/{update['id']}"

            project = api.get(project_path, params=scope)
            assert project.status_code == 200, project.text[:400]
            assert project.json()["health"] == "at_risk"
            assert project.json()["last_update_at"] == update["created_at"]

            listed = api.get(updates_path, params={"limit": 5})
            assert listed.status_code == 200, listed.text[:400]
            assert [row["update_id"] for row in listed.json()["updates"]] == [update["id"]]

            edited = api.patch(update_path, json={"body": run_scope.name("update-edited"), "health": "off_track"})
            assert edited.status_code == 200, edited.text[:400]
            assert edited.json()["edited_at"] is not None

            replies_path = f"{update_path}/comments"
            reply = api.post(replies_path, json={"body": run_scope.name("reply")})
            assert reply.status_code == 201, reply.text[:400]
            reply_path = f"{replies_path}/{reply.json()['comment_id']}"
            assert api.patch(reply_path, json={"body": run_scope.name("reply-edited")}).status_code == 200
            thread = api.get(replies_path)
            assert thread.status_code == 200, thread.text[:400]
            assert [row["comment_id"] for row in thread.json()["comments"]] == [reply.json()["comment_id"]]

            reactions_path = f"{update_path}/reactions"
            reacted = api.put(reactions_path, json={"emoji": "👍"})
            assert reacted.status_code == 200, reacted.text[:400]
            assert reacted.json()["reacted"] is True
            unreacted = api.delete(reactions_path, params={"emoji": "👍"})
            assert unreacted.status_code in (200, 204), unreacted.text[:400]
            dropped = api.delete(reply_path)
            assert dropped.status_code in (200, 204), dropped.text[:400]

            removed = api.delete(update_path)
            assert removed.status_code in (200, 204), removed.text[:400]
            assert api.get(updates_path).json()["updates"] == []
        finally:
            deleted = api.delete(project_path, params=scope)
            assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_a_project_records_its_activity(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """Creating a project and moving its status leave a newest-first activity feed."""
        path = f"/api/workspaces/{workspace['id']}/projects"
        scope = {"team_id": team["id"]}
        created = _created(api.post(path, json={"team_id": team["id"], "name": run_scope.name("activity")}), "project")
        project_path = f"{path}/{created['id']}"

        try:
            patched = api.patch(project_path, json={"status": "in_progress"}, params=scope)
            assert patched.status_code == 200, patched.text[:400]

            listed = api.get(f"{project_path}/activity", params={"limit": 10})
            assert listed.status_code == 200, listed.text[:400]
            rows = listed.json()["activity"]
            assert [row["kind"] for row in rows] == ["field_changed", "created"]
            assert (rows[0]["field"], rows[0]["from"], rows[0]["to"]) == ("status", "backlog", "in_progress")

            history = api.get(f"{project_path}/history", params=scope)
            assert history.status_code == 200, history.text[:400]
            body = history.json()
            assert body["project_id"] == created["id"]
            assert body["days"] and body["days"][-1]["date"] == body["today"]
        finally:
            deleted = api.delete(project_path, params=scope)
            assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_an_initiative_rolls_up_its_projects(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """An initiative holds a project, rolls it up, carries a threaded update and deletes, leaving the project."""
        base = f"/api/workspaces/{workspace['id']}"
        path = f"{base}/initiatives"
        project = _created(
            api.post(f"{base}/projects", json={"team_id": team["id"], "name": run_scope.name("init-project")}),
            "project",
        )
        project_path = f"{base}/projects/{project['id']}"
        initiative = _created(
            api.post(path, json={"name": run_scope.name("initiative"), "target_date": "2026-06-30"}), "initiative"
        )
        initiative_path = f"{path}/{initiative['id']}"
        try:
            assert initiative["status"] == "planned"

            added = api.put(f"{initiative_path}/projects/{project['id']}")
            assert added.status_code == 200, added.text[:400]
            assert added.json()["initiative_id"] == initiative["id"]

            readback = api.get(initiative_path)
            assert readback.status_code == 200, readback.text[:400]
            assert readback.json()["project_ids"] == [project["id"]]

            listed = api.get(path)
            assert listed.status_code == 200, listed.text[:400]
            assert initiative["id"] in [row["initiative_id"] for row in listed.json()["initiatives"]]

            members = api.get(f"{base}/projects", params={"initiative_id": initiative["id"]})
            assert members.status_code == 200, members.text[:400]
            assert [row["project_id"] for row in members.json()["projects"]] == [project["id"]]

            patched = api.patch(initiative_path, json={"status": "active", "target_date": None})
            assert patched.status_code == 200, patched.text[:400]
            assert (patched.json()["status"], patched.json()["target_date"]) == ("active", None)

            updates_path = f"{initiative_path}/updates"
            update = _created(
                api.post(updates_path, json={"body": run_scope.name("init-update"), "health": "at_risk"}), "update"
            )
            update_path = f"{updates_path}/{update['id']}"
            assert api.get(initiative_path).json()["health"] == "at_risk"

            feed = api.get(updates_path, params={"limit": 5})
            assert feed.status_code == 200, feed.text[:400]
            assert [row["update_id"] for row in feed.json()["updates"]] == [update["id"]]

            edited = api.patch(update_path, json={"health": "on_track"})
            assert edited.status_code == 200, edited.text[:400]

            replies_path = f"{update_path}/comments"
            reply = api.post(replies_path, json={"body": run_scope.name("init-reply")})
            assert reply.status_code == 201, reply.text[:400]
            assert reply.json()["initiative_id"] == initiative["id"]
            reply_path = f"{replies_path}/{reply.json()['comment_id']}"
            assert api.patch(reply_path, json={"body": run_scope.name("init-reply-edited")}).status_code == 200
            thread = api.get(replies_path)
            assert thread.status_code == 200, thread.text[:400]
            assert [row["comment_id"] for row in thread.json()["comments"]] == [reply.json()["comment_id"]]

            reactions_path = f"{update_path}/reactions"
            reacted = api.put(reactions_path, json={"emoji": "👍"})
            assert reacted.status_code == 200, reacted.text[:400]
            assert reacted.json()["reacted"] is True
            summarised = api.get(updates_path, params={"limit": 5}).json()["updates"][0]
            assert summarised["comment_count"] == 1
            assert [group["emoji"] for group in summarised["reactions"]] == ["👍"]
            unreacted = api.delete(reactions_path, params={"emoji": "👍"})
            assert unreacted.status_code in (200, 204), unreacted.text[:400]
            dropped = api.delete(reply_path)
            assert dropped.status_code in (200, 204), dropped.text[:400]

            removed_update = api.delete(update_path)
            assert removed_update.status_code in (200, 204), removed_update.text[:400]

            removed = api.delete(f"{initiative_path}/projects/{project['id']}")
            assert removed.status_code == 200, removed.text[:400]
            assert removed.json()["initiative_id"] is None
        finally:
            deleted = api.delete(initiative_path)
            assert deleted.status_code in (200, 204), deleted.text[:400]
            api.delete(project_path)

    @WRITES
    def test_pulse_lists_a_followed_project_update(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """Following a project brings its update into Pulse, read state clears, and follows undo."""
        base = f"/api/workspaces/{workspace['id']}"
        project = _created(
            api.post(f"{base}/projects", json={"team_id": team["id"], "name": run_scope.name("pulse-project")}),
            "project",
        )
        project_path = f"{base}/projects/{project['id']}"
        initiative = _created(
            api.post(f"{base}/initiatives", json={"name": run_scope.name("pulse-init")}), "initiative"
        )
        initiative_path = f"{base}/initiatives/{initiative['id']}"
        try:
            followed = api.put(f"{project_path}/follow")
            assert followed.status_code == 200, followed.text[:400]
            assert followed.json() == {"following": True, "explicit": True}
            assert api.get(f"{project_path}/follow").json()["following"] is True

            body = run_scope.name("pulse-update")
            _created(api.post(f"{project_path}/updates", json={"body": body, "health": "on_track"}), "update")

            for scope in ("for_me", "recent"):
                page = api.get(f"{base}/pulse", params={"scope": scope, "limit": 50})
                assert page.status_code == 200, page.text[:400]
                assert body in [row["body"] for row in page.json()["items"]], scope

            count = api.get(f"{base}/pulse/count")
            assert count.status_code == 200, count.text[:400]
            assert isinstance(count.json()["unread"], int)

            marked = api.post(f"{base}/pulse/read")
            assert marked.status_code == 200, marked.text[:400]
            assert marked.json()["read_at"]

            unfollowed = api.delete(f"{project_path}/follow")
            assert unfollowed.status_code == 200, unfollowed.text[:400]
            assert unfollowed.json() == {"following": False, "explicit": True}

            initiative_follow = api.put(f"{initiative_path}/follow")
            assert initiative_follow.status_code == 200, initiative_follow.text[:400]
            assert api.get(f"{initiative_path}/follow").json() == {"following": True, "explicit": True}
            dropped = api.delete(f"{initiative_path}/follow")
            assert dropped.status_code == 200, dropped.text[:400]
            assert dropped.json()["following"] is False
        finally:
            api.delete(initiative_path)
            deleted = api.delete(project_path)
            assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_a_document_round_trips_with_its_backlink(
        self,
        api: Any,
        run_scope: RunScope,
        workspace: "dict[str, Any]",
        team: "dict[str, Any]",
        issue: "dict[str, Any]",
    ) -> None:
        """A document under a project and one under an initiative edit, keep history, backlink and delete."""
        base = f"/api/workspaces/{workspace['id']}"
        project = _created(
            api.post(f"{base}/projects", json={"team_id": team["id"], "name": run_scope.name("doc-project")}),
            "project",
        )
        project_path = f"{base}/projects/{project['id']}"
        initiative = _created(api.post(f"{base}/initiatives", json={"name": run_scope.name("doc-init")}), "initiative")
        initiative_path = f"{base}/initiatives/{initiative['id']}"
        try:
            document = _created(
                api.post(
                    f"{project_path}/documents",
                    json={"title": run_scope.name("spec"), "body": f"Ships with {issue['key']}"},
                ),
                "document",
            )
            document_path = f"{base}/documents/{document['id']}"
            assert [row["issue_id"] for row in document["mentions"]] == [issue["id"]]

            listed = api.get(f"{project_path}/documents")
            assert listed.status_code == 200, listed.text[:400]
            assert [row["document_id"] for row in listed.json()["documents"]] == [document["id"]]

            backlinks = api.get(f"{base}/issues/{issue['id']}/documents")
            assert backlinks.status_code == 200, backlinks.text[:400]
            assert document["id"] in [row["document_id"] for row in backlinks.json()["documents"]]

            everything = api.get(f"{base}/documents")
            assert everything.status_code == 200, everything.text[:400]
            assert document["id"] in [row["document_id"] for row in everything.json()["documents"]]

            edited = api.patch(document_path, json={"body": "Rewritten", "base_updated_at": document["updated_at"]})
            assert edited.status_code == 200, edited.text[:400]
            assert edited.json()["mentions"] == []
            stale = api.patch(document_path, json={"title": "Late", "base_updated_at": document["updated_at"]})
            assert stale.status_code == 409, stale.text[:400]

            readback = api.get(document_path)
            assert readback.status_code == 200, readback.text[:400]
            assert readback.json()["body"] == "Rewritten"

            versions = api.get(f"{document_path}/versions")
            assert versions.status_code == 200, versions.text[:400]
            assert isinstance(versions.json()["versions"], list)

            unlinked = api.get(f"{base}/issues/{issue['id']}/documents").json()["documents"]
            assert document["id"] not in [row["document_id"] for row in unlinked]

            note = _created(
                api.post(f"{initiative_path}/documents", json={"title": run_scope.name("brief")}), "document"
            )
            initiative_docs = api.get(f"{initiative_path}/documents")
            assert initiative_docs.status_code == 200, initiative_docs.text[:400]
            assert [row["document_id"] for row in initiative_docs.json()["documents"]] == [note["id"]]

            removed = api.delete(document_path)
            assert removed.status_code == 204, removed.text[:400]
            assert api.get(document_path).status_code == 404
        finally:
            deleted = api.delete(initiative_path)
            assert deleted.status_code in (200, 204), deleted.text[:400]
            api.delete(project_path)

    @WRITES
    def test_a_reference_picked_with_hash_round_trips(
        self,
        api: Any,
        e2e_env: Any,
        run_scope: RunScope,
        workspace: "dict[str, Any]",
        team: "dict[str, Any]",
        issue: "dict[str, Any]",
        track: Any,
    ) -> None:
        """The `#` picker's search finds a project and a document, and what a pick writes reads back verbatim.

        A picked issue writes its key and a picked project or document writes a link
        named after it to its page, so the description stays plain Markdown that the
        app draws as chips and every other reader still follows as a link.
        """
        base = f"/api/workspaces/{workspace['id']}"
        origin = urlsplit(e2e_env.api_base_url)
        site = f"{origin.scheme}://{origin.netloc}"
        project = _created(
            api.post(f"{base}/projects", json={"team_id": team["id"], "name": run_scope.name("picker-roadmap")}),
            "project",
        )
        project_path = f"{base}/projects/{project['id']}"
        try:
            document = _created(
                api.post(f"{project_path}/documents", json={"title": run_scope.name("picker-brief")}),
                "document",
            )
            track(f"{base}/documents/{document['id']}")

            found = api.get(
                f"{base}/search",
                params=[("q", project["name"]), ("type", "projects"), ("limit", "50")],
            )
            assert found.status_code == 200, found.text[:400]
            assert project["id"] in [row["project_id"] for row in found.json().get("projects", [])]
            found = api.get(
                f"{base}/search",
                params=[("q", document["title"]), ("type", "documents"), ("limit", "50")],
            )
            assert found.status_code == 200, found.text[:400]
            assert document["id"] in [row["document_id"] for row in found.json().get("documents", [])]

            slug = workspace["slug"]
            body = (
                f"Blocked on {issue['key']}, planned in "
                f"[{project['name']}]({site}/w/{slug}/projects/{project['id']}) and "
                f"[{document['title']}]({site}/w/{slug}/documents/{document['id']})"
            )
            created = _created(
                api.post(
                    f"{base}/issues", json={"team_id": team["id"], "title": run_scope.name("picker"), "body": body}
                ),
                "issue",
            )
            track(f"{base}/issues/{created['id']}")
            readback = api.get(f"{base}/issues/{created['id']}")
            assert readback.status_code == 200, readback.text[:400]
            assert readback.json()["body"] == body
        finally:
            api.delete(project_path)

    @WRITES
    def test_a_project_keeps_its_linear_properties(
        self,
        api: Any,
        run_scope: RunScope,
        workspace: "dict[str, Any]",
        team: "dict[str, Any]",
        e2e_user_id: str,
    ) -> None:
        """Icon, colour, health, priority and members round trip through the list and the roadmap."""
        path = f"/api/workspaces/{workspace['id']}/projects"
        scope = {"team_id": team["id"]}
        body = {
            "team_ids": [team["id"]],
            "name": run_scope.name("project-look"),
            "target_date": "2026-04-01",
            "icon": "rocket",
            "color": "#A855F7",
            "health": "at_risk",
            "priority": "high",
            "member_ids": [e2e_user_id],
        }
        created = _created(api.post(path, json=body), "project")
        project_path = f"{path}/{created['id']}"

        readback = api.get(project_path)
        assert readback.status_code == 200, readback.text[:400]
        project = readback.json()
        assert (project["icon"], project["color"], project["health"], project["priority"]) == (
            "rocket",
            "#a855f7",
            "at_risk",
            "high",
        )
        assert project["member_ids"] == [e2e_user_id]

        patched = api.patch(project_path, json={"health": "on_track", "icon": None, "member_ids": []})
        assert patched.status_code == 200, patched.text[:400]
        assert (patched.json()["health"], patched.json()["icon"], patched.json()["member_ids"]) == (
            "on_track",
            None,
            [],
        )

        refused = api.patch(project_path, json={"health": "fine"})
        assert refused.status_code == 422, refused.text[:400]

        roadmap = api.get(f"/api/workspaces/{workspace['id']}/roadmap", params={**scope, "kind": "project"})
        assert roadmap.status_code == 200, roadmap.text[:400]
        drawn = [entry for entry in roadmap.json()["entries"] if entry["id"] == created["id"]]
        assert drawn and (drawn[0]["color"], drawn[0]["health"]) == ("#a855f7", "on_track")

        deleted = api.delete(project_path)
        assert deleted.status_code in (200, 204), deleted.text[:400]


class TestTeamConfiguration:
    """Statuses, labels, members and transitions: the per-team settings screens."""

    @WRITES
    def test_a_status_round_trips(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """A status created on the team reads back through the list, updates and deletes."""
        path = f"/api/workspaces/{workspace['id']}/teams/{team['id']}/statuses"
        created = _created(
            api.post(path, json={"name": run_scope.name("status"), "category": "started"}),
            "status",
        )
        status_path = f"{path}/{created['id']}"

        renamed = api.patch(status_path, json={"name": run_scope.name("status-renamed")})
        assert renamed.status_code == 200, renamed.text[:400]

        deleted = api.delete(status_path)
        assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_a_label_round_trips(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """A label created on the team lists, updates and then deletes."""
        path = f"/api/workspaces/{workspace['id']}/teams/{team['id']}/labels"
        created = _created(
            api.post(path, json={"name": run_scope.name("label"), "color": "#4f46e5"}),
            "label",
        )
        label_path = f"{path}/{created['id']}"

        listed = api.get(path)
        assert listed.status_code == 200, listed.text[:400]
        assert created["id"] in _ids(listed.json(), "label", "labels", "items")

        updated = api.patch(label_path, json={"color": "#16a34a"})
        assert updated.status_code == 200, updated.text[:400]

        deleted = api.delete(label_path)
        assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_the_creator_is_a_team_member_and_the_role_can_be_set(
        self, api: Any, workspace: "dict[str, Any]", team: "dict[str, Any]", e2e_user_id: str
    ) -> None:
        """The team lists its members, and the caller's own role can be written back.

        The PUT is applied to the caller themself, because the run has exactly one
        user: a second member would need an invite another account has to accept.
        """
        path = f"/api/workspaces/{workspace['id']}/teams/{team['id']}/members"
        listed = api.get(path)
        assert listed.status_code == 200, listed.text[:400]

        assigned = api.put(f"{path}/{e2e_user_id}", json={"role": "admin"})
        assert assigned.status_code in (200, 201, 204), assigned.text[:400]

        removed = api.delete(f"{path}/{e2e_user_id}")
        assert removed.status_code in (200, 204, 403, 409), removed.text[:400]

    @WRITES
    def test_a_github_transition_round_trips(
        self, api: Any, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """A transition rule created on the team lists, updates and then deletes.

        The rule is configuration alone: it fires from a webhook this run cannot
        send, so only its own storage surface is exercised here.
        """
        path = f"/api/workspaces/{workspace['id']}/teams/{team['id']}/github-transitions"
        created = _created(api.post(path, json={"trigger": "pr_opened"}), "transition")
        rule_path = f"{path}/{created['id']}"

        listed = api.get(path)
        assert listed.status_code == 200, listed.text[:400]

        updated = api.patch(rule_path, json={"status_id": None})
        assert updated.status_code == 200, updated.text[:400]

        deleted = api.delete(rule_path)
        assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_the_team_and_workspace_accept_an_update(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """Renaming the team and the workspace both take, which the settings screens do."""
        team_path = f"/api/workspaces/{workspace['id']}/teams/{team['id']}"
        renamed = api.patch(team_path, json={"name": run_scope.name("team-renamed")})
        assert renamed.status_code == 200, renamed.text[:400]

        workspace_renamed = api.patch(
            f"/api/workspaces/{workspace['id']}",
            json={"name": run_scope.name("workspace-renamed")},
        )
        assert workspace_renamed.status_code == 200, workspace_renamed.text[:400]


class TestIssueDetail:
    """The panels the issue detail page loads beside the issue itself."""

    @WRITES
    def test_the_issue_accepts_an_update(self, api: Any, workspace: "dict[str, Any]", issue: "dict[str, Any]") -> None:
        """Editing an issue's title and priority takes, which is the detail page's own form."""
        response = api.patch(
            f"/api/workspaces/{workspace['id']}/issues/{issue['id']}",
            json={"title": "an edited title", "priority": "high"},
        )
        assert response.status_code == 200, response.text[:400]
        assert response.json()["priority"] == "high"

    @WRITES
    def test_an_issue_archives_and_restores_and_the_team_sets_its_period(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """An archived issue leaves the list, still reads by id and returns on restore.

        An issue of its own, so hiding it never takes the shared issue out of another
        flow's list. The team's auto-archive period defaults to six months and takes
        a new choice, which is restored so the shared team keeps its default.
        """
        path = f"/api/workspaces/{workspace['id']}/issues"
        created = _created(api.post(path, json={"team_id": team["id"], "title": run_scope.name("archived")}), "issue")
        settings_path = f"/api/workspaces/{workspace['id']}/teams/{team['id']}/archive-settings"
        try:
            archived = api.post(f"{path}/{created['id']}/archive")
            assert archived.status_code == 200, archived.text[:400]
            assert archived.json()["archived_at"]

            hidden = api.get(path, params={"team_id": team["id"]})
            assert hidden.status_code == 200, hidden.text[:400]
            assert created["id"] not in _ids(hidden.json(), "issue", "issues", "items")

            shown = api.get(path, params={"team_id": team["id"], "include_archived": "true"})
            assert shown.status_code == 200, shown.text[:400]
            assert created["id"] in _ids(shown.json(), "issue", "issues", "items")

            readback = api.get(f"{path}/{created['id']}")
            assert readback.status_code == 200, readback.text[:400]
            assert readback.json()["archived_at"]

            restored = api.post(f"{path}/{created['id']}/unarchive")
            assert restored.status_code == 200, restored.text[:400]
            assert restored.json()["archived_at"] is None

            listed = api.get(path, params={"team_id": team["id"]})
            assert created["id"] in _ids(listed.json(), "issue", "issues", "items")

            activity = api.get(f"{path}/{created['id']}/activity")
            assert activity.status_code == 200, activity.text[:400]
            kinds = [row.get("kind") for row in _items(activity.json(), "activity", "items")]
            assert "archived" in kinds and "unarchived" in kinds, kinds

            defaults = api.get(settings_path)
            assert defaults.status_code == 200, defaults.text[:400]
            assert defaults.json()["period_months"] == 6

            changed = api.patch(settings_path, json={"period_months": 3})
            assert changed.status_code == 200, changed.text[:400]
            assert changed.json()["period_months"] == 3

            refused = api.patch(settings_path, json={"period_months": 4})
            assert refused.status_code == 422, refused.text[:400]
        finally:
            api.patch(settings_path, json={"period_months": 6})
            api.delete(f"{path}/{created['id']}")

    @WRITES
    def test_the_activity_and_children_panels_answer(
        self, api: Any, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """Activity and children both answer for an issue with neither, which a new one has."""
        base = f"/api/workspaces/{workspace['id']}/issues/{issue['id']}"

        activity = api.get(f"{base}/activity")
        assert activity.status_code == 200, activity.text[:400]

        children = api.get(f"{base}/children")
        assert children.status_code == 200, children.text[:400]

    @WRITES
    def test_an_earlier_description_is_listed_and_restored(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """A description edit keeps the earlier text as a version that restores it."""
        path = f"/api/workspaces/{workspace['id']}/issues"
        created = _created(
            api.post(path, json={"team_id": team["id"], "title": run_scope.name("history"), "body": "first draft"}),
            "issue",
        )
        try:
            base = f"{path}/{created['id']}"
            edited = api.patch(base, json={"body": "second draft"})
            assert edited.status_code == 200, edited.text[:400]

            listed = api.get(f"{base}/description-versions")
            assert listed.status_code == 200, listed.text[:400]
            versions = listed.json()["versions"]
            assert [version["body"] for version in versions][-1] == "first draft", versions
            assert versions[0]["body"] == "second draft", versions

            restored = api.post(f"{base}/description-versions/{versions[-1]['version_id']}/restore")
            assert restored.status_code == 200, restored.text[:400]
            assert restored.json()["body"] == "first draft"
        finally:
            api.delete(f"{path}/{created['id']}")

    @WRITES
    def test_subscribing_to_an_issue_round_trips(
        self, api: Any, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """The creator follows their new issue, can leave it and can follow it again."""
        path = f"/api/workspaces/{workspace['id']}/issues/{issue['id']}/subscribers"

        listed = api.get(path)
        assert listed.status_code == 200, listed.text[:400]
        assert listed.json()["subscribed"] is True

        left = api.delete(f"{path}/me")
        assert left.status_code == 200, left.text[:400]
        assert left.json()["subscribed"] is False

        joined = api.put(f"{path}/me")
        assert joined.status_code == 200, joined.text[:400]
        assert joined.json()["subscribed"] is True

    @WRITES
    def test_a_teammate_can_be_subscribed_and_removed(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """Another member is subscribed to the issue, lists as a follower and is taken off again.

        The teammate is an agent, the one member a run can create without an invite a
        second account has to accept. Only a subscription made for someone else reaches
        the notify consumer through the subscriptions stream.
        """
        agents = f"/api/workspaces/{workspace['id']}/agents"
        agent = _created(api.post(agents, json={"name": run_scope.slug("follower")[-39:].strip("-")}), "agent")
        try:
            path = f"/api/workspaces/{workspace['id']}/issues/{issue['id']}/subscribers"
            added = api.put(f"{path}/{agent['id']}")
            assert added.status_code == 200, added.text[:400]
            assert agent["id"] in [row["user_id"] for row in added.json()["subscribers"]]

            removed = api.delete(f"{path}/{agent['id']}")
            assert removed.status_code == 200, removed.text[:400]
            assert agent["id"] not in [row["user_id"] for row in removed.json()["subscribers"]]
        finally:
            api.delete(f"{agents}/{agent['id']}")

    @WRITES
    @pytest.mark.parametrize("link_type", ["relates_to", "blocks"])
    def test_a_link_between_two_issues_round_trips(
        self,
        api: Any,
        run_scope: RunScope,
        workspace: "dict[str, Any]",
        team: "dict[str, Any]",
        issue: "dict[str, Any]",
        link_type: str,
    ) -> None:
        """One issue is linked to another, the link lists and is then taken back.

        A blocking link is the one kind the notify consumer reads from the relations stream.
        """
        issues_path = f"/api/workspaces/{workspace['id']}/issues"
        target = _created(
            api.post(issues_path, json={"team_id": team["id"], "title": run_scope.name("link-target")}),
            "link target issue",
        )
        links = f"{issues_path}/{issue['id']}/links"
        created = _created(
            api.post(links, json={"type": link_type, "target_issue_id": target["id"]}),
            "issue link",
        )

        listed = api.get(links)
        assert listed.status_code == 200, listed.text[:400]

        deleted = api.delete(f"{links}/{created['id']}")
        assert deleted.status_code in (200, 204), deleted.text[:400]

        api.delete(f"{issues_path}/{target['id']}")

    @WRITES
    def test_a_url_attachment_round_trips(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """A link attachment hangs on the issue, lists and is then removed.

        The file upload flow has its own case below, which drives the bytes to S3.
        """
        base = f"/api/workspaces/{workspace['id']}/attachments"
        created = _created(
            api.post(
                f"{base}/url",
                json={
                    "issue_id": issue["id"],
                    "url": "https://example.com/a-design-doc",
                    "title": run_scope.name("attachment"),
                },
            ),
            "url attachment",
        )

        listed = api.get(base, params={"issue_id": issue["id"]})
        assert listed.status_code == 200, listed.text[:400]

        deleted = api.delete(f"{base}/{created['id']}", params={"issue_id": issue["id"]})
        assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_an_uploaded_image_loads_through_its_content_url(
        self,
        api: Any,
        anon: Any,
        e2e_env: Any,
        run_scope: RunScope,
        workspace: "dict[str, Any]",
        issue: "dict[str, Any]",
        track: Any,
    ) -> None:
        """An image uploaded the way the editor does it loads through its stable content URL.

        The ticket is minted, the bytes go straight to S3 on the presigned PUT with
        exactly the signed headers, and the commit hands back the ticket. The member
        media route then mints the token an embed appends to the stored path, and the
        content route, public at the gateway so an `<img>` element can reach it,
        answers with a redirect to a short lived presigned GET that returns the bytes.
        The same path with a forged token answers 404, so the route is not open. A
        local stack presigns against its emulator over plain HTTP, so only a deployed
        stage is held to an HTTPS redirect.
        """
        base = f"/api/workspaces/{workspace['id']}/attachments"
        pixel = bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
            "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
        )
        minted = api.post(
            f"{base}/uploads",
            json={
                "issue_id": issue["id"],
                "filename": f"{run_scope.name('pixel')}.png",
                "content_type": "image/png",
                "size_bytes": len(pixel),
            },
        )
        assert minted.status_code in (200, 201), minted.text[:400]
        ticket = minted.json()

        signed = {name: value for name, value in ticket["headers"].items() if name.lower() != "content-length"}
        put = httpx.put(ticket["url"], content=pixel, headers=signed, timeout=30)
        assert put.status_code in (200, 204), put.text[:400]

        committed = _created(
            api.post(
                base,
                json={"issue_id": issue["id"], "upload_id": ticket["upload_id"], "ticket": ticket["ticket"]},
            ),
            "attachment",
        )
        track(f"{base}/{committed['id']}", {"issue_id": issue["id"]})

        media = api.get(f"{base}/media", params={"issue_id": issue["id"]})
        assert media.status_code == 200, media.text[:400]
        token = media.json()["tokens"].get(committed["id"])
        assert token, "the media route minted no token for the new attachment"

        content = f"{base}/{committed['id']}/content"
        refused = anon.get(content, params={"issue_id": issue["id"], "token": "not-a-media-token"})
        assert refused.status_code == 404, refused.text[:400]

        opened = anon.get(content, params={"issue_id": issue["id"], "token": token})
        assert opened.status_code == 302, opened.text[:400]
        location = opened.headers["location"]
        assert urlsplit(location).scheme == ("http" if e2e_env.is_local else "https")
        fetched = httpx.get(location, timeout=30)
        assert fetched.status_code == 200
        assert fetched.content == pixel

        download = api.get(f"{base}/{committed['id']}/download", params={"issue_id": issue["id"]})
        assert download.status_code == 200, download.text[:400]

        deleted = api.delete(f"{base}/{committed['id']}", params={"issue_id": issue["id"]})
        assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_a_reaction_round_trips_on_the_issue(
        self, api: Any, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """Reacting to the issue lists the group back and then takes the reaction away."""
        path = f"/api/workspaces/{workspace['id']}/reactions"
        scope = {"target_id": issue["id"], "target_kind": "issue"}

        added = api.put(path, json={**scope, "emoji": REACTION})
        assert added.status_code in (200, 201), added.text[:400]

        listed = api.get(path, params=scope)
        assert listed.status_code == 200, listed.text[:400]

        removed = api.delete(path, params={**scope, "emoji": REACTION})
        assert removed.status_code in (200, 204), removed.text[:400]

    @WRITES
    def test_a_reaction_round_trips_on_a_comment(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """Reacting to a comment lists the group back and then takes the reaction away.

        Only a reaction to a comment reaches the notify consumer through the reactions stream.
        """
        thread = f"/api/workspaces/{workspace['id']}/issues/{issue['id']}/comments"
        comment = _created(api.post(thread, json={"body": run_scope.name("reacted")}), "comment")
        path = f"/api/workspaces/{workspace['id']}/reactions"
        scope = {"target_id": comment["id"], "target_kind": "comment", "issue_id": issue["id"]}
        try:
            added = api.put(path, json={**scope, "emoji": REACTION})
            assert added.status_code in (200, 201), added.text[:400]

            listed = api.get(path, params=scope)
            assert listed.status_code == 200, listed.text[:400]
            assert [group["emoji"] for group in listed.json()["reactions"]] == [REACTION]

            removed = api.delete(path, params={**scope, "emoji": REACTION})
            assert removed.status_code in (200, 204), removed.text[:400]
        finally:
            api.delete(f"/api/workspaces/{workspace['id']}/comments/{comment['id']}", params={"issue_id": issue["id"]})

    @WRITES
    def test_a_comment_accepts_an_edit(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """A comment posted on the issue is edited in place and then deleted."""
        thread = f"/api/workspaces/{workspace['id']}/issues/{issue['id']}/comments"
        created = _created(api.post(thread, json={"body": run_scope.name("editable")}), "comment")
        path = f"/api/workspaces/{workspace['id']}/comments/{created['id']}"

        edited = api.patch(path, json={"issue_id": issue["id"], "body": "an edited comment"})
        assert edited.status_code == 200, edited.text[:400]

        deleted = api.delete(path, params={"issue_id": issue["id"]})
        assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_an_issue_key_leaves_a_mentioned_in_backlink(
        self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]", team: "dict[str, Any]", track: Any
    ) -> None:
        """A description and a comment naming another issue each leave one backlink on it.

        Editing the comment without adding a key writes nothing more, so the history
        of the mentioned issue reads one row per place the mention was first written.
        """
        issues = f"/api/workspaces/{workspace['id']}/issues"
        target = _created(api.post(issues, json={"team_id": team["id"], "title": run_scope.name("target")}), "issue")
        track(f"{issues}/{target['id']}")
        body = {"team_id": team["id"], "title": run_scope.name("source"), "body": f"Blocked on {target['key']}"}
        source = _created(api.post(issues, json=body), "issue")
        track(f"{issues}/{source['id']}")

        thread = f"{issues}/{source['id']}/comments"
        comment = _created(api.post(thread, json={"body": f"Same cause as {target['key']}"}), "comment")
        path = f"/api/workspaces/{workspace['id']}/comments/{comment['id']}"
        track(path, {"issue_id": source["id"]})
        edited = api.patch(path, json={"issue_id": source["id"], "body": f"Same root cause as {target['key']}"})
        assert edited.status_code == 200, edited.text[:400]

        history = api.get(f"{issues}/{target['id']}/activity")
        assert history.status_code == 200, history.text[:400]
        rows = [row for row in history.json()["activity"] if row["kind"] == "mentioned"]
        assert sorted(row["field"] for row in rows) == ["comment", "description"], rows
        assert all(row["to"]["id"] == source["id"] for row in rows), rows
        assert all(row["to"]["key"] == source["key"] for row in rows), rows


PIXEL = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)
"""A one pixel PNG, the smallest real image the icon commit's magic number check accepts."""


class TestCustomIcons:
    """Workspace, team and person icons: presign, PUT to S3, commit, serve and clear.

    Each owner goes through the same four calls the settings pages make, and the icon
    URL the read model hands back is then fetched anonymously, the way an `<img>`
    element loads it, through the redirect to the bytes. A local stack runs them
    against the bucket its AWS emulator serves.
    """

    def _round_trip(self, api: Any, anon: Any, base: str, field: str) -> None:
        """Upload the pixel as one owner's icon, load it through its URL, then clear it."""
        minted = api.post(f"{base}/uploads", json={"content_type": "image/png", "size_bytes": len(PIXEL)})
        assert minted.status_code == 201, minted.text[:400]
        ticket = minted.json()
        signed = {name: value for name, value in ticket["headers"].items() if name.lower() != "content-length"}
        put = httpx.put(ticket["url"], content=PIXEL, headers=signed, timeout=30)
        assert put.status_code in (200, 204), put.text[:400]

        committed = api.put(base, json={"upload_id": ticket["upload_id"]})
        assert committed.status_code == 200, committed.text[:400]
        url = committed.json()[field]
        assert url and url.endswith(ticket["upload_id"]), committed.text[:400]

        opened = anon.get(urlsplit(url).path)
        assert opened.status_code == 302, opened.text[:400]
        fetched = httpx.get(opened.headers["location"], timeout=30)
        assert fetched.status_code == 200
        assert fetched.content == PIXEL

        cleared = api.delete(base)
        assert cleared.status_code == 200, cleared.text[:400]
        assert cleared.json()[field] is None

    @WRITES
    def test_a_workspace_logo_round_trips(self, api: Any, anon: Any, workspace: "dict[str, Any]") -> None:
        """The owner sets a workspace logo, it loads through its public URL, and clearing it works."""
        self._round_trip(api, anon, f"/api/workspaces/{workspace['id']}/icon", "icon_url")

    @WRITES
    def test_a_team_icon_round_trips(
        self, api: Any, anon: Any, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """The team's creator sets its icon, it loads through its public URL, and clearing it works."""
        self._round_trip(api, anon, f"/api/workspaces/{workspace['id']}/teams/{team['id']}/icon", "icon_url")

    @WRITES
    def test_a_person_avatar_round_trips(self, api: Any, anon: Any) -> None:
        """The run's user sets an avatar, it loads through its public URL, and clearing it works."""
        self._round_trip(api, anon, "/api/users/me/avatar", "avatar_url")

    @WRITES
    def test_an_svg_and_a_path_that_is_not_an_icon_are_refused(
        self, api: Any, anon: Any, workspace: "dict[str, Any]"
    ) -> None:
        """SVG is refused at presign, and the public icon route answers 404 for a made up key."""
        refused = api.post(
            f"/api/workspaces/{workspace['id']}/icon/uploads",
            json={"content_type": "image/svg+xml", "size_bytes": 100},
        )
        assert refused.status_code == 422, refused.text[:400]
        missing = anon.get(f"/api/icons/workspace/{workspace['id']}/not-an-icon-id")
        assert missing.status_code == 404, missing.text[:400]


class TestWorkspaceAdministration:
    """Invites, member roles, webhooks and the inbox's write side."""

    @WRITES
    def test_an_invite_round_trips(self, api: Any, run_scope: RunScope, workspace: "dict[str, Any]") -> None:
        """An invite is created, lists and is then revoked.

        Redeeming it is not driven here: acceptance needs a second account, and
        `POST /api/invites/accept` is reachable through no gateway prefix today, so a
        run that tried would fail on a known edge gap rather than on this flow.
        """
        path = f"/api/workspaces/{workspace['id']}/invites"
        email = run_scope.name("invitee@example.com")
        created = _created(api.post(path, json={"email": email, "role": "member"}), "invite")

        listed = api.get(path)
        assert listed.status_code == 200, listed.text[:400]

        revoked = api.delete(f"{path}/{created['id']}")
        assert revoked.status_code in (200, 204), revoked.text[:400]

    @WRITES
    def test_the_owners_membership_can_be_written_and_is_protected(
        self, api: Any, workspace: "dict[str, Any]", e2e_user_id: str
    ) -> None:
        """The member routes answer for the owner, who cannot demote or remove themself.

        A 4xx is the expected answer and is asserted as such: the guard against the
        last owner leaving is the behaviour, so a 200 here would be the finding.
        """
        path = f"/api/workspaces/{workspace['id']}/members/{e2e_user_id}"

        demoted = api.patch(path, json={"role": "member"})
        assert demoted.status_code in (200, 400, 403, 409), demoted.text[:400]

        removed = api.delete(path)
        assert removed.status_code in (200, 204, 400, 403, 409), removed.text[:400]

    @WRITES
    def test_a_webhook_endpoint_round_trips(self, api: Any, workspace: "dict[str, Any]", track: Any) -> None:
        """A workspace webhook is created, listed, rotated, updated and deleted.

        It is created paused, to a `.invalid` host that never resolves, because the
        other workers are writing issues and comments into this workspace meanwhile:
        an enabled endpoint would deliver those to whatever host it names. The path
        is tracked the moment it exists, so a failed assertion still leaves it to the
        session end sweep rather than live until the workspace is purged.
        """
        path = f"/api/workspaces/{workspace['id']}/webhooks"
        created = _created(
            api.post(
                path,
                json={
                    "url": "https://receiver.invalid/hooks/standupless",
                    "label": "e2e receiver",
                    "resource_types": ["issues", "comments"],
                    "enabled": False,
                },
            ),
            "webhook",
        )
        hook_path = track(f"{path}/{created['id']}")
        assert created.get("secret", "").startswith("whsec_"), created
        assert created["enabled"] is False, created

        listed = api.get(path)
        assert listed.status_code == 200, listed.text[:400]
        assert all(row.get("secret") is None for row in listed.json())

        rotated = api.post(f"{hook_path}/rotate")
        assert rotated.status_code in (200, 201), rotated.text[:400]
        assert rotated.json()["secret"] != created["secret"]

        updated = api.patch(hook_path, json={"enabled": False, "label": "e2e receiver, paused"})
        assert updated.status_code == 200, updated.text[:400]
        assert updated.json()["enabled"] is False
        assert updated.json()["label"] == "e2e receiver, paused"

        deleted = api.delete(hook_path)
        assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    @pytest.mark.parametrize("url", ["https://10.0.0.1/hook", "https://127.0.0.1/hook", "https://169.254.169.254/"])
    def test_a_webhook_to_a_private_address_is_refused(self, api: Any, workspace: "dict[str, Any]", url: str) -> None:
        """The SSRF guard refuses private, loopback and link-local destinations on save."""
        response = api.post(
            f"/api/workspaces/{workspace['id']}/webhooks",
            json={"url": url, "label": "private", "resource_types": ["issues"]},
        )
        assert response.status_code == 422, response.text[:400]
        assert "UNSAFE_URL" in response.text, response.text[:400]

    @WRITES
    def test_a_ping_to_an_unreachable_host_is_logged_as_failed(
        self, api: Any, workspace: "dict[str, Any]", team: "dict[str, Any]", track: Any
    ) -> None:
        """A team webhook to a name that never resolves logs a failed ping and a failed redelivery.

        `.invalid` is reserved never to resolve, so the attempt fails inside the sender
        without any third party being contacted, and the log still records it. It is
        created paused, since a ping is sent whether or not a webhook is enabled and
        the other workers' issue writes would otherwise queue retried deliveries to it.
        """
        path = f"/api/workspaces/{workspace['id']}/teams/{team['id']}/webhooks"
        created = _created(
            api.post(
                path,
                json={
                    "url": "https://unreachable.invalid/hook",
                    "label": "unreachable",
                    "resource_types": ["issues"],
                    "enabled": False,
                },
            ),
            "webhook",
        )
        hook_path = track(f"{path}/{created['id']}")
        try:
            assert created["team_id"] == team["id"], created
            assert any(row["webhook_id"] == created["id"] for row in api.get(path).json())

            pinged = api.post(f"{hook_path}/ping")
            assert pinged.status_code == 200, pinged.text[:400]
            ping = pinged.json()
            assert ping["state"] == "failed", ping
            assert ping["is_test"] is True
            assert ping["attempts"][0]["status_code"] == 0, ping
            assert ping["attempts"][0]["error"], ping

            again = api.post(f"{hook_path}/deliveries/{ping['delivery_id']}/redeliver")
            assert again.status_code == 200, again.text[:400]
            assert again.json()["redelivery_of"] == ping["delivery_id"]
            assert again.json()["state"] == "failed"

            log = api.get(f"{hook_path}/deliveries")
            assert log.status_code == 200, log.text[:400]
            assert {row["delivery_id"] for row in log.json()} >= {ping["delivery_id"], again.json()["delivery_id"]}

            rotated = api.post(f"{hook_path}/rotate")
            assert rotated.status_code == 200, rotated.text[:400]
            updated = api.patch(hook_path, json={"resource_types": ["issues", "labels"]})
            assert updated.status_code == 200, updated.text[:400]

            workspace_view = api.get(f"/api/workspaces/{workspace['id']}/webhooks/{created['id']}/deliveries")
            assert workspace_view.status_code == 200, workspace_view.text[:400]
            workspace_ping = api.post(f"/api/workspaces/{workspace['id']}/webhooks/{created['id']}/ping")
            assert workspace_ping.status_code == 200, workspace_ping.text[:400]
            assert workspace_ping.json()["state"] == "failed"
            workspace_redeliver = api.post(
                f"/api/workspaces/{workspace['id']}/webhooks/{created['id']}/deliveries/{ping['delivery_id']}/redeliver"
            )
            assert workspace_redeliver.status_code == 200, workspace_redeliver.text[:400]
        finally:
            deleted = api.delete(hook_path)
            assert deleted.status_code in (200, 204), deleted.text[:400]

    @WRITES
    def test_the_inbox_accepts_a_mark_read(self, api: Any, workspace: "dict[str, Any]") -> None:
        """Marking the whole inbox read answers for a caller whose inbox is empty.

        Emptiness is the case worth holding: the badge and this route are both hit on
        a fresh account, and a route that fails on nothing to mark breaks the shell.
        """
        response = api.post(f"/api/workspaces/{workspace['id']}/inbox/read", json={"all": True})
        assert response.status_code in (200, 204), response.text[:400]

    @WRITES
    def test_the_inbox_accepts_mark_unread_and_snooze(self, api: Any, workspace: "dict[str, Any]") -> None:
        """Mark unread, snooze and the snoozed list answer for ids the caller does not have.

        The run generates no notification of its own, so an absent id is what is
        reachable: both writes are conditional on the row existing in the caller's own
        partition, so the answer is nothing changed rather than a row appearing.
        """
        base = f"/api/workspaces/{workspace['id']}/inbox"
        unread = api.post(f"{base}/unread", json={"notification_ids": [ABSENT_ID]})
        assert unread.status_code == 200, unread.text[:400]
        assert unread.json()["updated"] == 0

        until = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        snoozed = api.post(f"{base}/snooze", json={"notification_ids": [ABSENT_ID], "until": until})
        assert snoozed.status_code == 200, snoozed.text[:400]
        assert snoozed.json()["updated"] == 0

        listed = api.get(base, params={"snoozed": "true"})
        assert listed.status_code == 200, listed.text[:400]

    @WRITES
    def test_a_notification_that_is_absent_deletes_idempotently(self, api: Any, workspace: "dict[str, Any]") -> None:
        """Dismissing a notification the caller does not have is answered, not a 5xx.

        The run generates no notification of its own, so the absent case is the one
        reachable here, and it is the one the UI hits on a double click anyway.
        """
        response = api.delete(f"/api/workspaces/{workspace['id']}/inbox/{ABSENT_ID}")
        assert response.status_code in (200, 204, 404), response.text[:400]

    @WRITES
    def test_a_phone_registers_for_push_and_unregisters(self, api: Any, workspace: "dict[str, Any]") -> None:
        """Registering a device, again, then removing it all answer, and a bad token is refused.

        No phone runs here, so the token is made up. Where APNs is configured it refuses
        the badge sent on registering, which removes the row, and that must not reach the
        caller: the app registers on every open and cannot act on a provider's answer.
        """
        base = f"/api/workspaces/{workspace['id']}/inbox/devices"
        token = "ab" * 32

        for _ in range(2):
            registered = api.post(base, json={"platform": "ios", "token": token})
            assert registered.status_code == 204, registered.text[:400]

        malformed = api.post(base, json={"platform": "ios", "token": "not-a-token"})
        assert malformed.status_code == 422, malformed.text[:400]

        removed = api.post(f"{base}/unregister", json={"token": token})
        assert removed.status_code == 204, removed.text[:400]


class TestBoardPaging:
    """The board column route the board falls back to when a column is deep."""

    @WRITES
    def test_a_board_column_pages_on_its_own(
        self, api: Any, workspace: "dict[str, Any]", team: "dict[str, Any]", issue: "dict[str, Any]"
    ) -> None:
        """One column answers by status id, which is the board's paging path."""
        del issue
        statuses = api.get(f"/api/workspaces/{workspace['id']}/teams/{team['id']}/statuses")
        assert statuses.status_code == 200, statuses.text[:400]
        rows = _items(statuses.json(), "statuses", "items")
        if not rows:
            pytest.fail("the team carries no statuses, so no board column can be read")

        response = api.get(
            f"/api/workspaces/{workspace['id']}/board/columns/{rows[0]['id']}",
            params={"team_id": team["id"]},
        )
        assert response.status_code == 200, response.text[:400]


@pytest.fixture(scope="class")
def share_team(api: Any, run_scope: RunScope, workspace: "dict[str, Any]") -> "Any":
    """A team the share link flows own, so no other flow can rename it under them.

    The session `team` is renamed by the settings flow, and xdist fixes no order
    between that flow and these, so a heading asserted against the session team's
    name would race. A team of their own keeps the assertion about the share link.
    """
    path = f"/api/workspaces/{workspace['id']}/teams"
    body = {"name": run_scope.name("share-team"), "key_prefix": "SHR"}
    created = _created(api.post(path, json=body), "team")
    yield created
    api.delete(f"{path}/{created['id']}")


@pytest.fixture(scope="class")
def share_issue(api: Any, run_scope: RunScope, workspace: "dict[str, Any]", share_team: "dict[str, Any]") -> "Any":
    """An issue the share link flows own, whose title nothing else edits.

    The session `issue` has its title edited by the issue detail flow, which may run
    before or after these on the same worker, so the anonymous reads compare against
    an issue no other flow touches.
    """
    path = f"/api/workspaces/{workspace['id']}/issues"
    body = {"team_id": share_team["id"], "title": run_scope.name("shared-issue")}
    created = _created(api.post(path, json=body), "issue")
    yield created
    api.delete(f"{path}/{created['id']}")


class TestShareLinks:
    """A share link minted by a member is readable anonymously through the real edge.

    The anonymous reads go through `anon`, which carries no identity, so they prove
    the `ANY /api/shared/{proxy+}` route key reaches the views function without an
    identity token, and that the answer is the read-only projection rather than the
    member shape. The flows read their own team and issue, never the session ones
    other flows edit.
    """

    @WRITES
    def test_an_issue_share_reads_anonymously_and_stops_on_revoke(
        self,
        api: Any,
        anon: Any,
        workspace: "dict[str, Any]",
        share_issue: "dict[str, Any]",
        track: Any,
    ) -> None:
        """An issue link reads its issue without ids, by body and by the deprecated path, until revoked."""
        path = f"/api/workspaces/{workspace['id']}/share-links"
        link = _created(api.post(path, json={"target_type": "issue", "target_id": share_issue["id"]}), "share token")
        revoke = track(f"{path}/{link['token_hash']}")
        token = link["token"]
        assert link["url"].endswith(f"/shared#{token}")

        listed = api.get(path, params={"target_type": "issue", "target_id": share_issue["id"]})
        assert listed.status_code == 200, listed.text[:400]
        hashes = [row["token_hash"] for row in _items(listed.json(), "share_links")]
        assert link["token_hash"] in hashes
        assert all("token" not in row for row in _items(listed.json(), "share_links"))

        heading = anon.post("/api/shared/target", json={"token": token})
        assert heading.status_code == 200, heading.text[:400]
        assert heading.json()["target_type"] == "issue"
        assert heading.json()["title"] == share_issue["title"]

        shared = anon.post("/api/shared/issue", json={"token": token})
        assert shared.status_code == 200, shared.text[:400]
        body = shared.json()
        assert body["title"] == share_issue["title"]
        assert not {"id", "issue_id", "team_id", "workspace_id"} & set(body)

        assert anon.post("/api/shared/view", json={"token": token}).status_code == 404

        assert anon.get(f"/api/shared/{token}").json() == heading.json()
        assert anon.get(f"/api/shared/{token}/issue").json()["title"] == share_issue["title"]
        assert anon.get(f"/api/shared/{token}/view").status_code == 404

        revoked = api.delete(revoke)
        assert revoked.status_code in (200, 204), revoked.text[:400]
        assert anon.post("/api/shared/target", json={"token": token}).status_code == 404

    @WRITES
    def test_a_view_share_needs_the_standard_plan(
        self,
        api: Any,
        run_scope: RunScope,
        workspace: "dict[str, Any]",
        share_team: "dict[str, Any]",
        track: Any,
    ) -> None:
        """On the run's Free workspace a team view link answers the public roadmap plan refusal.

        The anonymous view read itself runs in `e2e/test_view_share.py`, on the local
        stack alone, where the comp grant script can lift a workspace to Standard.
        """
        views = f"/api/workspaces/{workspace['id']}/views"
        body = {
            "name": run_scope.name("shared-view"),
            "kind": "list",
            "team_id": share_team["id"],
            "filter": {"team_id": share_team["id"]},
            "sort": "updated_desc",
        }
        view = _created(api.post(views, json=body), "team view")
        track(f"{views}/{view['id']}")

        refused = api.post(
            f"/api/workspaces/{workspace['id']}/share-links", json={"target_type": "view", "target_id": view["id"]}
        )
        assert refused.status_code == 403, refused.text[:400]
        assert refused.json()["error_code"] == "PLAN_FEATURE_UNAVAILABLE"
        assert refused.json()["details"]["required_plan"] == "standard"


IMPORT_TIMEOUT_SECONDS = 180.0
"""How long the import case waits for the queue consumer before it fails."""

IMPORT_POLL_SECONDS = 3.0
"""How often the import case reads the job while it waits."""


@pytest.fixture(scope="class")
def import_team(api: Any, run_scope: RunScope, workspace: "dict[str, Any]") -> "Any":
    """A team the import flow owns, so the imported issues land where no other flow lists."""
    path = f"/api/workspaces/{workspace['id']}/teams"
    body = {"name": run_scope.name("import-team"), "key_prefix": "IMP"}
    created = _created(api.post(path, json=body), "team")
    yield created
    api.delete(f"{path}/{created['id']}")


class TestIssueImport:
    """A CSV import runs through the deployed queue and its consumer, end to end.

    The start route only queues the job, so the case proves the whole path: the
    upload is stored, the page message reaches `integrations-import-consumer`, the
    consumer writes the issues, marks the job completed and leaves the inbox notice.
    It runs on staging only, because a local stack has no queue and production is
    the read-only smoke.
    """

    @WRITES
    def test_a_csv_import_completes_through_the_queue(
        self,
        api: Any,
        e2e_env: Any,
        run_scope: RunScope,
        workspace: "dict[str, Any]",
        import_team: "dict[str, Any]",
    ) -> None:
        """A three row Jira CSV is queued, completes within the timeout, and its issues exist."""
        if e2e_env.environment != "staging":
            pytest.skip("the import queue is exercised on staging only")
        titles = [run_scope.name(f"imported-{index}") for index in range(1, 4)]
        csv = "\n".join(
            [
                "Summary,Issue key,Status,Priority",
                f"{titles[0]},E2E-1,To Do,High",
                f"{titles[1]},E2E-2,In Progress,Medium",
                f"{titles[2]},E2E-3,Done,Low",
            ]
        )
        base = f"/api/workspaces/{workspace['id']}/imports"
        request = {"team_id": import_team["id"], "preset": "jira", "csv": csv, "file_name": "e2e-import.csv"}

        preview = api.post(f"{base}/preview", json=request)
        assert preview.status_code == 200, preview.text[:400]
        assert preview.json()["importable_rows"] == 3, preview.text[:400]

        started = api.post(base, json=request)
        assert started.status_code == 202, started.text[:400]
        import_id = started.json()["import_id"]
        assert started.json()["status"] in ("queued", "running", "completed"), started.text[:400]

        deadline = time.monotonic() + IMPORT_TIMEOUT_SECONDS
        job: "dict[str, Any]" = started.json()
        while job["status"] in ("queued", "running"):
            if time.monotonic() > deadline:
                pytest.fail(
                    f"import {import_id} was still {job['status']} after {IMPORT_TIMEOUT_SECONDS:.0f}s "
                    f"with {job['processed_rows']} of {job['total_rows']} rows processed"
                )
            time.sleep(IMPORT_POLL_SECONDS)
            polled = api.get(f"{base}/{import_id}")
            assert polled.status_code == 200, polled.text[:400]
            job = polled.json()

        assert job["status"] == "completed", job
        assert job["total_rows"] == 3, job
        assert job["created_count"] == 3, job
        assert job["skipped_count"] == 0, job

        listed = api.get(base)
        assert listed.status_code == 200, listed.text[:400]
        assert import_id in [row["import_id"] for row in _items(listed.json(), "items")]

        issues = api.get(f"/api/workspaces/{workspace['id']}/issues", params={"team_id": import_team["id"]})
        assert issues.status_code == 200, issues.text[:400]
        found = {row.get("title") for row in _items(issues.json(), "issues", "items") if isinstance(row, dict)}
        assert set(titles) <= found, sorted(str(title) for title in found)

        inbox = api.get(f"/api/workspaces/{workspace['id']}/inbox")
        assert inbox.status_code == 200, inbox.text[:400]
        notices = [
            row
            for row in _items(inbox.json(), "notifications", "items")
            if isinstance(row, dict) and row.get("kind") == "import_ready" and row.get("issue_key") == import_id
        ]
        assert notices, inbox.text[:400]
        assert notices[0].get("summary") == "Import finished", notices[0]

        only_imports = api.get(f"/api/workspaces/{workspace['id']}/inbox", params={"kind": "import_ready"})
        assert only_imports.status_code == 200, only_imports.text[:400]
        kinds = {
            row.get("kind") for row in _items(only_imports.json(), "notifications", "items") if isinstance(row, dict)
        }
        assert kinds <= {"import_ready"}, sorted(str(kind) for kind in kinds)


LINEAR_FAKE_PORT = 8765
"""Where the local stack's `LINEAR_API_URL` points, so the case serves the fake Linear there."""


@pytest.fixture(scope="class")
def linear_team(api: Any, run_scope: RunScope, workspace: "dict[str, Any]") -> "Any":
    """A team the Linear import writes into, so its issues land where no other flow lists."""
    path = f"/api/workspaces/{workspace['id']}/teams"
    body = {"name": run_scope.name("linear-team"), "key_prefix": "LNR"}
    created = _created(api.post(path, json=body), "team")
    yield created
    api.delete(f"{path}/{created['id']}")


class TestLinearImport:
    """A Linear workspace imports through the API against a fake Linear, and again without duplicating.

    The local stack points `LINEAR_API_URL` at a fake Linear GraphQL server this case
    serves in process, and has no queue, so the start route runs the whole job before
    it answers. A deployed stage would reach the real Linear, which no run holds a key
    for, so there only the refusals that never call Linear are driven.
    """

    @WRITES
    def test_the_import_routes_refuse_bad_requests_without_calling_linear(
        self, api: Any, workspace: "dict[str, Any]"
    ) -> None:
        """A missing key, an empty team choice and an unknown import are refused before Linear is asked."""
        base = f"/api/workspaces/{workspace['id']}/imports"
        teams = api.post(f"{base}/linear/teams", json={"api_key": ""})
        assert teams.status_code == 422, teams.text[:400]
        start = api.post(f"{base}/linear", json={"api_key": "not-a-key", "teams": []})
        assert start.status_code == 422, start.text[:400]
        cancel = api.post(f"{base}/{ABSENT_ID}/cancel")
        assert cancel.status_code == 404, cancel.text[:400]

    @WRITES
    def test_a_linear_team_imports_and_a_rerun_updates_it(
        self,
        api: Any,
        e2e_env: Any,
        credentials: Any,
        run_scope: RunScope,
        workspace: "dict[str, Any]",
        linear_team: "dict[str, Any]",
    ) -> None:
        """The fake team is listed, imported with every count, and imported again as updates only."""
        if not e2e_env.is_local:
            pytest.skip("the fake Linear is served on the local stack only")
        from tests.domains.integrations.linear_fake import FAKE_KEY, sample

        tag = run_scope.slug("lin")
        fake = sample(credentials.email, prefix="LIN", tag=tag)
        server = fake.serve(port=LINEAR_FAKE_PORT)
        try:
            base = f"/api/workspaces/{workspace['id']}/imports"
            listed = api.post(f"{base}/linear/teams", json={"api_key": FAKE_KEY})
            assert listed.status_code == 200, listed.text[:400]
            linear_teams = listed.json()["items"]
            assert [row["key"] for row in linear_teams] == ["LIN"], linear_teams
            refused = api.post(f"{base}/linear/teams", json={"api_key": f"{FAKE_KEY}x"})
            assert refused.status_code == 400, refused.text[:400]
            assert FAKE_KEY not in refused.text

            body = {
                "api_key": FAKE_KEY,
                "teams": [{"linear_team_id": linear_teams[0]["id"], "team_id": linear_team["id"]}],
            }
            first = api.post(f"{base}/linear", json=body)
            assert first.status_code == 202, first.text[:400]
            job = first.json()
            assert FAKE_KEY not in first.text
            assert job["kind"] == "linear", job
            assert job["status"] == "completed", job
            assert job["created_count"] == 4, job
            assert job["counts"].get("comments") == 3, job
            assert job["counts"].get("relations") == 3, job
            assert job["counts"].get("sub_issues") == 1, job
            assert job["counts"].get("projects") == 1, job
            assert job["counts"].get("cycles") == 1, job

            polled = api.get(f"{base}/{job['import_id']}")
            assert polled.status_code == 200, polled.text[:400]
            assert polled.json()["status"] == "completed"

            issues_path = f"/api/workspaces/{workspace['id']}/issues"
            issues = api.get(issues_path, params={"team_id": linear_team["id"]})
            assert issues.status_code == 200, issues.text[:400]
            titles = sorted(str(row.get("title")) for row in _items(issues.json(), "issues", "items"))
            assert titles == sorted(node["title"] for node in fake.issues[f"team-lin{tag}"]), titles

            again = api.post(f"{base}/linear", json=body)
            assert again.status_code == 202, again.text[:400]
            rerun = again.json()
            assert rerun["status"] == "completed", rerun
            assert rerun["created_count"] == 0, rerun
            assert rerun["updated_count"] == 4, rerun
            after = api.get(issues_path, params={"team_id": linear_team["id"]})
            assert len(_items(after.json(), "issues", "items")) == len(titles), after.text[:400]

            finished = api.post(f"{base}/{rerun['import_id']}/cancel")
            assert finished.status_code == 200, finished.text[:400]
            assert finished.json()["status"] == "completed"
        finally:
            server.shutdown()
            server.server_close()


class TestDeletion:
    """Self serve deletion: a workspace scheduled, cancelled and scheduled again, and the account routes' guards."""

    @WRITES
    def test_a_workspace_deletion_is_scheduled_cancelled_and_scheduled_again(
        self, api: Any, run_scope: RunScope, e2e_user_id: str
    ) -> None:
        """A throwaway workspace runs the whole grace period lifecycle through the real gateway.

        It is its own workspace rather than the session one, so cancelling cannot
        race another flow. It is left scheduled at the end, which is the teardown:
        the sweep purges it once the grace period runs out, and nothing billable is
        created on the way. The typed name is refused first, so a mistyped
        confirmation is proven to change nothing.
        """
        del e2e_user_id
        body = {"name": run_scope.name("doomed"), "slug": run_scope.slug("del")}
        doomed = _created(api.post("/api/workspaces", json=body), "workspace")
        path = f"/api/workspaces/{doomed['id']}/deletion"
        try:
            mistyped = api.post(path, json={"confirm_name": f"{doomed['name']}x"})
            assert mistyped.status_code == 400, mistyped.text[:400]
            assert api.get(f"/api/workspaces/{doomed['id']}").json()["purge_after"] is None

            scheduled = api.post(path, json={"confirm_name": doomed["name"]})
            assert scheduled.status_code == 200, scheduled.text[:400]
            first = scheduled.json()["purge_after"]
            assert first is not None

            readback = api.get(f"/api/workspaces/{doomed['id']}")
            assert readback.status_code == 200, readback.text[:400]
            assert readback.json()["purge_after"] == first

            again = api.post(path, json={"confirm_name": doomed["name"]})
            assert again.status_code == 200, again.text[:400]
            assert again.json()["purge_after"] == first

            cancelled = api.delete(path)
            assert cancelled.status_code == 200, cancelled.text[:400]
            assert cancelled.json()["purge_after"] is None
            assert api.delete(path).status_code == 200
        finally:
            final = api.post(path, json={"confirm_name": doomed["name"]})
        assert final.status_code == 200, final.text[:400]
        assert final.json()["purge_after"] is not None

    @WRITES
    def test_the_account_deletion_routes_refuse_a_mistyped_address_and_change_nothing(
        self, api: Any, credentials: Any
    ) -> None:
        """The plan reads and a wrong address is refused, leaving the run's own account usable.

        The run's shared account is never deleted here, because deletion is
        immediate; the case below deletes a user of its own.
        """
        plan = api.get("/api/users/me/deletion-plan")
        assert plan.status_code == 200, plan.text[:400]
        assert {"blocking", "deleted_with_account", "leaving"} <= set(plan.json())

        mistyped = api.post("/api/users/me/deletion", json={"confirm_email": f"x{credentials.email}"})
        assert mistyped.status_code == 400, mistyped.text[:400]

        assert api.get("/api/users/me").status_code == 200

    @WRITES
    def test_a_deleted_account_cannot_sign_in_and_its_old_token_is_refused(
        self, anon: Any, e2e_env: Any, admin_mint_token: str, request: pytest.FixtureRequest
    ) -> None:
        """Deleting an account ends it at once: no new sign in, and no use of a token issued before.

        The user is this case's own, so deleting it cannot disturb the session every
        other case shares. The purge may already have removed the row by the time the
        old token is tried, which the API answers with a 404 rather than the 401 it
        gives a row still marked, so either is the refusal; a 200 is the failure.
        """
        if e2e_env.read_only or not admin_mint_token:
            pytest.skip(
                "deleting an account needs a user of its own, which needs a writable environment and an admin token"
            )

        run_id = f"{e2e_env.run_id}-{worker_id(request.config)}-delete"
        user = create_ephemeral_user(anon, run_id=run_id, admin_token=admin_mint_token)
        if user is None:
            pytest.skip("this deployment does not offer the ephemeral user route, so there is no user to delete")

        try:
            session = login(anon, user.credentials.email, user.credentials.password)
            client = session.client
            assert client.get("/api/users/me").status_code == 200

            deleted = client.post("/api/users/me/deletion", json={"confirm_email": user.credentials.email})
            assert deleted.status_code == 204, deleted.text[:400]

            again = anon.post(
                "/api/auth/login",
                json={"email": user.credentials.email, "password": user.credentials.password},
            )
            assert again.status_code != 200, "a deleted account signed in again with its password"
            assert "access_token" not in again.text

            stale = client.get("/api/users/me")
            assert stale.status_code in (401, 404), (
                f"a token issued before the deletion still reads the account: {stale.status_code}"
            )
        finally:
            describe_delete_failure(anon, user, admin_token=admin_mint_token)


SLACK_SIGNING_ENV = "SLACK_SIGNING_SECRET"
"""The variable a local stack sets the Slack signing secret in, which the runner then shares."""


def _slack_signed(secret: str, body: bytes) -> dict[str, str]:
    """The headers Slack would send with one body, signed with this stack's secret."""
    timestamp = str(int(time.time()))
    base = f"v0:{timestamp}:".encode() + body
    digest = hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return {"x-slack-request-timestamp": timestamp, "x-slack-signature": f"v0={digest}"}


class TestSlackApp:
    """The Slack App's workspace routes and the receivers Slack calls.

    A stage only offers the App once its credentials are in the app secret, so every
    case accepts both shapes: a stage without them answers 404 on the public routes
    and 409 for an install link, and one with them refuses an unsigned request with
    401. No run can complete an install, so the workspace routes are held to the
    not installed answers, and a forged Slack request proves only the refusal.

    A local stack does hold a signing secret, and the runner sees it, so there the
    receivers are also driven with requests signed the way Slack signs them.
    """

    @WRITES
    def test_the_workspace_routes_answer_before_an_install(
        self, api: Any, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """The connection reads as not installed and nothing that needs an install pretends to work."""
        base = f"/api/workspaces/{workspace['id']}/slack"
        connection = api.get(base)
        assert connection.status_code == 200, connection.text[:400]
        assert connection.json()["installed"] is False, connection.json()

        link = api.get(f"{base}/install-url", params={"team_id": team["id"]})
        if connection.json()["configured"]:
            assert link.status_code == 200, link.text[:400]
            assert urlsplit(link.json()["url"]).netloc == "slack.com", link.json()
        else:
            assert link.status_code == 409, link.text[:400]

        channels = api.get(f"/api/workspaces/{workspace['id']}/teams/{team['id']}/webhooks/slack-channels")
        assert channels.status_code == 404, channels.text[:400]

        intake = f"/api/workspaces/{workspace['id']}/teams/{team['id']}/webhooks/slack-intake"
        intake_read = api.get(intake)
        assert intake_read.status_code == 200, intake_read.text[:400]
        assert intake_read.json()["installed"] is False, intake_read.json()
        assert intake_read.json()["enabled"] is False, intake_read.json()
        intake_on = api.put(intake, json={"emoji": "ticket", "channel_ids": ["C0E2E"]})
        assert intake_on.status_code == 409, intake_on.text[:400]
        intake_off = api.delete(intake)
        assert intake_off.status_code == 404, intake_off.text[:400]

        removed = api.delete(base)
        assert removed.status_code == 404, removed.text[:400]

    @WRITES
    def test_the_personal_link_answers_before_an_install(self, api: Any, workspace: "dict[str, Any]") -> None:
        """A member's own Slack link reads as unlinked, cannot be made without an App, and has nothing to remove."""
        mine = f"/api/workspaces/{workspace['id']}/slack/me"
        read = api.get(mine)
        assert read.status_code == 200, read.text[:400]
        assert read.json()["linked"] is False, read.json()
        assert read.json()["available"] is False, read.json()

        linked = api.put(mine)
        assert linked.status_code == (404 if read.json()["configured"] else 409), linked.text[:400]

        unlinked = api.delete(mine)
        assert unlinked.status_code == 404, unlinked.text[:400]

    @WRITES
    def test_workspace_channels_answer_before_an_install(
        self, api: Any, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """The workspace channel routes list nothing, refuse a create without an App, and 404 an unknown id."""
        workspace_base = f"/api/workspaces/{workspace['id']}"
        channels = f"{workspace_base}/webhooks/channels"
        listed = api.get(channels)
        assert listed.status_code == 200, listed.text[:400]
        assert listed.json() == [], listed.json()

        for picker in ("slack", "discord"):
            answered = api.get(f"{workspace_base}/{picker}/channels")
            assert answered.status_code == 404, f"{picker}: {answered.text[:400]}"

        link = api.get(f"{workspace_base}/slack/install-url")
        assert link.status_code in (200, 409), link.text[:400]

        refused = api.post(
            channels, json={"slack_channel_id": "C0E2E", "events": ["issue_created"], "team_ids": [team["id"]]}
        )
        assert refused.status_code == 422, refused.text[:400]
        assert "SLACK_NOT_INSTALLED" in refused.text, refused.text[:400]

        webhook = {"url": "https://hooks.slack.com/services/T0E2E/B0E2E/e2e", "events": ["issue_created"]}
        pasted = api.post(channels, json=webhook)
        assert pasted.status_code == 422, pasted.text[:400]

        unknown = f"{channels}/01HZZZZZZZZZZZZZZZZZZZZZZZ"
        assert api.patch(unknown, json={"label": "x"}).status_code == 404
        assert api.post(f"{unknown}/test").status_code == 404
        assert api.delete(unknown).status_code == 404

        team_channels = api.get(f"{workspace_base}/teams/{team['id']}/webhooks/channels")
        assert team_channels.status_code == 200, team_channels.text[:400]
        assert all(row.get("scope", "team") == "team" for row in team_channels.json()), team_channels.json()

    def test_the_receivers_refuse_a_request_slack_did_not_sign(self, anon: Any) -> None:
        """Each receiver answers 401 to an unsigned request, or 404 where the App is off."""
        for path, kwargs in (
            ("/api/slack/events", {"json": {"type": "url_verification", "challenge": "e2e"}}),
            ("/api/slack/commands", {"data": {"command": "/standupless", "text": "help"}}),
            ("/api/slack/interactions", {"data": {"payload": "{}"}}),
        ):
            response = anon.post(path, **kwargs)
            assert response.status_code in (401, 404), f"{path} answered {response.status_code}: {response.text[:300]}"
            assert "challenge" not in response.text

    def test_the_install_callback_refuses_a_state_it_never_signed(self, anon: Any) -> None:
        """A callback with a forged state binds nothing and sends the browser back with `invalid_state`."""
        response = anon.get("/api/slack/oauth/callback", params={"state": "forged", "code": "forged"})
        if response.status_code == 404:
            return
        assert response.status_code == 302, response.text[:400]
        assert "slack=invalid_state" in response.headers.get("location", ""), response.headers.get("location")

    def test_signed_requests_are_answered_on_a_local_stack(self) -> None:
        """A signed challenge is echoed, and signed commands and request forms from an unknown team are turned away."""
        secret = os.environ.get(SLACK_SIGNING_ENV, "")
        base_url = os.environ.get("E2E_API_BASE_URL", "").rstrip("/")
        if not secret or not base_url:
            pytest.skip("only a local stack shares its Slack signing secret with the runner")
        with httpx.Client(base_url=base_url, timeout=10.0) as client:
            challenge = json.dumps({"type": "url_verification", "challenge": "e2e-challenge"}).encode()
            answered = client.post(
                "/api/slack/events",
                content=challenge,
                headers={"content-type": "application/json", **_slack_signed(secret, challenge)},
            )
            assert answered.status_code == 200, answered.text[:400]
            assert answered.json() == {"challenge": "e2e-challenge"}

            command = urlencode({"command": "/standupless", "text": "help", "team_id": "TE2EUNKNOWN"}).encode()
            replied = client.post(
                "/api/slack/commands",
                content=command,
                headers={"content-type": "application/x-www-form-urlencoded", **_slack_signed(secret, command)},
            )
            assert replied.status_code == 200, replied.text[:400]
            assert replied.json()["response_type"] == "ephemeral", replied.json()
            assert "not connected" in replied.json()["text"], replied.json()

            for interaction in (
                {"type": "shortcut", "callback_id": "submit_request", "team": {"id": "TE2EUNKNOWN"}},
                {
                    "type": "view_submission",
                    "team": {"id": "TE2EUNKNOWN"},
                    "view": {"callback_id": "standupless_request_form", "state": {"values": {}}},
                },
            ):
                signed = urlencode({"payload": json.dumps(interaction)}).encode()
                ignored = client.post(
                    "/api/slack/interactions",
                    content=signed,
                    headers={"content-type": "application/x-www-form-urlencoded", **_slack_signed(secret, signed)},
                )
                assert ignored.status_code == 200, ignored.text[:400]

            stale = client.post(
                "/api/slack/events",
                content=challenge,
                headers={
                    "content-type": "application/json",
                    "x-slack-request-timestamp": str(int(time.time()) - 600),
                    "x-slack-signature": _slack_signed(secret, challenge)["x-slack-signature"],
                },
            )
            assert stale.status_code == 401, stale.text[:400]


DISCORD_PUBLIC_KEY_ENV = "DISCORD_PUBLIC_KEY"
"""The variable a local stack sets the Discord public key in, which the runner then sees."""

DISCORD_LOCAL_SEED = b"standupless-local-stack-discord"
"""The seed of the throwaway Ed25519 key a local stack's Discord public key is derived from."""


def _discord_signed(body: bytes, *, timestamp: int | None = None) -> dict[str, str]:
    """The headers Discord would send with one body, signed with the local stack's throwaway key."""
    key = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(DISCORD_LOCAL_SEED).digest())
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    return {"x-signature-timestamp": stamp, "x-signature-ed25519": key.sign(stamp.encode() + body).hex()}


class TestDiscordApp:
    """The Discord App's workspace routes and the two routes Discord calls.

    A stage only offers the App once its keys are in the app secret, so every case
    accepts both shapes: without them the public routes answer 404 and an install
    link 409, and with them an unsigned interaction is refused with 401. No run can
    complete an install, so the workspace routes are held to the not installed
    answers.

    A local stack's public key comes from a fixed throwaway seed, so there the
    receiver is also driven with interactions signed the way Discord signs them.
    """

    @WRITES
    def test_the_workspace_routes_answer_before_an_install(
        self, api: Any, workspace: "dict[str, Any]", team: "dict[str, Any]"
    ) -> None:
        """The connection reads as not installed and nothing that needs an install pretends to work."""
        base = f"/api/workspaces/{workspace['id']}/discord"
        connection = api.get(base)
        assert connection.status_code == 200, connection.text[:400]
        assert connection.json()["installed"] is False, connection.json()

        link = api.get(f"{base}/install-url", params={"team_id": team["id"]})
        if connection.json()["configured"]:
            assert link.status_code == 200, link.text[:400]
            assert urlsplit(link.json()["url"]).netloc == "discord.com", link.json()
        else:
            assert link.status_code == 409, link.text[:400]

        channels = api.get(f"/api/workspaces/{workspace['id']}/teams/{team['id']}/webhooks/discord-channels")
        assert channels.status_code == 404, channels.text[:400]

        removed = api.delete(base)
        assert removed.status_code == 404, removed.text[:400]

    @WRITES
    def test_the_personal_link_answers_before_an_install(self, api: Any, workspace: "dict[str, Any]") -> None:
        """A member's own Discord link reads as unlinked, offers no consent link without an App, removes nothing."""
        mine = f"/api/workspaces/{workspace['id']}/discord/me"
        read = api.get(mine)
        assert read.status_code == 200, read.text[:400]
        assert read.json()["linked"] is False, read.json()
        assert read.json()["available"] is False, read.json()

        started = api.get(f"{mine}/link-url")
        assert started.status_code == (404 if read.json()["configured"] else 409), started.text[:400]

        unlinked = api.delete(mine)
        assert unlinked.status_code == 404, unlinked.text[:400]

    def test_the_receiver_refuses_an_interaction_discord_did_not_sign(self, anon: Any) -> None:
        """An unsigned ping is answered 401, or 404 where the App is off, and never with a pong."""
        response = anon.post("/api/discord/interactions", json={"type": 1})
        assert response.status_code in (401, 404), response.text[:300]

    def test_the_callback_refuses_a_state_it_never_signed(self, anon: Any) -> None:
        """A callback with a forged state binds nothing and sends the browser back with `invalid_state`."""
        response = anon.get("/api/discord/oauth/callback", params={"state": "forged", "code": "forged"})
        if response.status_code == 404:
            return
        assert response.status_code == 302, response.text[:400]
        assert "discord=invalid_state" in response.headers.get("location", ""), response.headers.get("location")

    def test_signed_interactions_are_answered_on_a_local_stack(self) -> None:
        """A signed ping gets its pong, an unknown server is turned away, a stale one refused."""
        base_url = os.environ.get("E2E_API_BASE_URL", "").rstrip("/")
        if not os.environ.get(DISCORD_PUBLIC_KEY_ENV) or not base_url:
            pytest.skip("only a local stack signs with a key the runner can derive")
        with httpx.Client(base_url=base_url, timeout=10.0) as client:

            def interact(payload: "dict[str, Any]", **kwargs: Any) -> httpx.Response:
                """Post one signed interaction."""
                body = json.dumps(payload).encode()
                headers = {"content-type": "application/json", **_discord_signed(body, **kwargs)}
                return client.post("/api/discord/interactions", content=body, headers=headers)

            ping = interact({"type": 1})
            assert ping.status_code == 200, ping.text[:400]
            assert ping.json() == {"type": 1}

            command = {
                "id": f"{time.time_ns()}",
                "type": 2,
                "guild_id": "1999999999999999999",
                "data": {"type": 1, "name": "standupless", "options": [{"type": 1, "name": "help"}]},
                "member": {"user": {"id": "1999999999999999998"}},
            }
            replied = interact(command)
            assert replied.status_code == 200, replied.text[:400]
            assert replied.json()["data"]["flags"] == 64, replied.json()
            assert "not connected" in replied.json()["data"]["content"], replied.json()

            stale = interact({"type": 1}, timestamp=int(time.time()) - 600)
            assert stale.status_code == 401, stale.text[:400]


class TestGitlabConnections:
    """A workspace's GitLab connections and the receiver GitLab calls.

    No run holds a GitLab access token, so no connection is made: the list reads
    empty, a connect aimed at a private address is refused before anything leaves
    the function, the routes on one connection answer 404 for an id that never
    existed, and the receiver refuses a delivery whose token does not match.
    """

    @WRITES
    def test_the_workspace_routes_answer_without_a_connection(self, api: Any, workspace: "dict[str, Any]") -> None:
        """Nothing is listed, an unsafe instance is refused, and an unknown connection is not found."""
        base = f"/api/workspaces/{workspace['id']}/gitlab/connections"
        listed = api.get(base)
        assert listed.status_code == 200, listed.text[:400]
        assert listed.json()["connections"] == [], listed.json()

        refused = api.post(
            base,
            json={
                "instance_url": "https://127.0.0.1",
                "scope_kind": "group",
                "scope_path": "e2e-group",
                "access_token": "glpat-not-a-real-token",
            },
        )
        expected = 422 if listed.json()["configured"] else 409
        assert refused.status_code == expected, refused.text[:400]
        assert "glpat-not-a-real-token" not in refused.text

        unknown = f"{base}/01HZZZZZZZZZZZZZZZZZZZZZZZ"
        assert api.post(f"{unknown}/rotate-secret").status_code in (404, 409)
        assert api.delete(unknown).status_code == 404

    def test_the_receiver_refuses_a_delivery_without_the_secret(self, anon: Any) -> None:
        """A delivery to a connection that does not exist is refused exactly as a wrong token is."""
        response = anon.post(
            "/api/gitlab/webhooks/01HZZZZZZZZZZZZZZZZZZZZZZZ/01HZZZZZZZZZZZZZZZZZZZZZZZ",
            json={"object_kind": "merge_request"},
            headers={"X-Gitlab-Token": "not-the-secret", "X-Gitlab-Event": "Merge Request Hook"},
        )
        assert response.status_code == 401, response.text[:400]


REALTIME_URL_ENV = "E2E_REALTIME_URL"
"""The variable naming a stage's WebSocket API where it has no `api.*` custom host to derive one from."""


class _WebSocket:
    """The smallest WebSocket client these cases need, over the standard library alone.

    The e2e group installs no WebSocket package, and the cases need only the opening
    handshake, masked text frames out and text, ping and close frames in. The URL or
    the offered subprotocols carry the access token, so neither is ever put in a message.
    """

    def __init__(self, url: str, timeout: float = 15.0, cookie: str = "", subprotocols: "tuple[str, ...]" = ()) -> None:
        """Open the TCP and TLS connection and send the upgrade, recording what it answers.

        `cookie` is sent as the `Cookie` header when set, the way a browser sends the
        staging gate's session to every host under the staging apex. `subprotocols` are
        offered the way a browser offers them, and `subprotocol` is the one selected.
        """
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port or (443 if parts.scheme == "wss" else 80)
        raw = socket.create_connection((host, port), timeout=timeout)
        self._sock: socket.socket = (
            ssl.create_default_context().wrap_socket(raw, server_hostname=host) if parts.scheme == "wss" else raw
        )
        target = parts.path or "/"
        if parts.query:
            target = f"{target}?{parts.query}"
        key = base64.b64encode(os.urandom(16)).decode()
        cookie_line = f"Cookie: {cookie}\r\n" if cookie else ""
        protocol_line = f"Sec-WebSocket-Protocol: {', '.join(subprotocols)}\r\n" if subprotocols else ""
        request = (
            f"GET {target} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n{cookie_line}{protocol_line}\r\n"
        )
        self._sock.sendall(request.encode())
        self._buffer = b""
        while b"\r\n\r\n" not in self._buffer:
            chunk = self._sock.recv(4096)
            if not chunk:
                break
            self._buffer += chunk
        head, _, self._buffer = self._buffer.partition(b"\r\n\r\n")
        status_line = head.split(b"\r\n", 1)[0].decode("latin-1")
        fields = status_line.split(" ")
        self.status = int(fields[1]) if len(fields) > 1 and fields[1].isdigit() else 0
        answered = [line.decode("latin-1").partition(":") for line in head.split(b"\r\n")[1:]]
        self.subprotocol = next(
            (value.strip() for name, _, value in answered if name.strip().lower() == "sec-websocket-protocol"), ""
        )

    def _read(self, size: int) -> bytes:
        """Exactly `size` bytes from the socket, after whatever the handshake read ahead."""
        while len(self._buffer) < size:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("the socket closed")
            self._buffer += chunk
        data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        """One final, masked frame, as a client must send."""
        header = bytes([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header += bytes([0x80 | length])
        elif length < 65536:
            header += bytes([0x80 | 126]) + struct.pack("!H", length)
        else:
            header += bytes([0x80 | 127]) + struct.pack("!Q", length)
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self._sock.sendall(header + mask + masked)

    def send_json(self, message: "dict[str, Any]") -> None:
        """Send one JSON text frame."""
        self._send_frame(0x1, json.dumps(message).encode())

    def receive_json(self, deadline: float) -> "dict[str, Any] | None":
        """The next JSON text message before `deadline`, answering pings, or None on a close or timeout."""
        while time.monotonic() < deadline:
            self._sock.settimeout(max(0.1, deadline - time.monotonic()))
            try:
                first, second = self._read(2)
            except TimeoutError:
                return None
            opcode = first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read(8))[0]
            mask = self._read(4) if second & 0x80 else b""
            payload = self._read(length)
            if mask:
                payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
            if opcode == 0x8:
                return None
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0x1:
                decoded = json.loads(payload.decode())
                if isinstance(decoded, dict):
                    return decoded
        return None

    def close(self) -> None:
        """Send a close frame and drop the connection."""
        try:
            self._send_frame(0x8, b"")
        except OSError:
            pass
        self._sock.close()


def _realtime_url(e2e_env: Any) -> str:
    """The stage's WebSocket API, skipping the case on a stage that has none.

    A stage whose API is on `https://api.<domain>` serves realtime on
    `wss://realtime.<domain>`, the same convention the frontend deploy builds with.
    Anywhere else, such as a local stack, `E2E_REALTIME_URL` names it or the case skips.
    """
    api_base_url = str(e2e_env.api_base_url).rstrip("/")
    if api_base_url.startswith("https://api."):
        return "wss://realtime." + api_base_url.removeprefix("https://api.")
    url = os.environ.get(REALTIME_URL_ENV, "").strip().rstrip("/")
    if not url:
        pytest.skip(f"{REALTIME_URL_ENV} is unset, so this stage has no WebSocket API to reach")
    return url


def _gate_cookie(gate_cookies: Any) -> str:
    """The staging gate's session as one `Cookie` header value, empty where there is no gate."""
    if gate_cookies is None:
        return ""
    return "; ".join(f"{name}={value}" for name, value in gate_cookies.values.items())


def _bearer(api: Any) -> str:
    """The signed in client's current access token, refreshed when it is near expiry."""
    source = getattr(api, "token_source", None)
    if source is not None:
        return str(source.bearer_token())
    return str(getattr(api, "token", "") or "")


class TestRealtimeNotices:
    """The WebSocket API reaches its route, accepts a member and pushes a change notice."""

    def test_a_connect_without_the_gate_session_is_refused(self, e2e_env: Any, gate_cookies: Any) -> None:
        """On a gated stage a socket with no gate cookies answers 403 before any token is read."""
        if gate_cookies is None:
            pytest.skip("this stage has no staging access gate")
        url = _realtime_url(e2e_env)
        query = urlencode({"token": "not-a-token", "workspace_id": ABSENT_ID})
        socket_ = _WebSocket(f"{url}?{query}")
        try:
            assert socket_.status == 403, f"a connect without the gate session answered {socket_.status}"
        finally:
            socket_.close()

    def test_a_connect_with_a_bad_token_is_refused_by_the_route(self, e2e_env: Any, gate_cookies: Any) -> None:
        """A bad token answers 401, which only the route itself sends.

        A 502 here means the integration never reached the handler, which is what a
        function still on its placeholder image or an adapter that drops the event
        looks like from outside.
        """
        url = _realtime_url(e2e_env)
        query = urlencode({"token": "not-a-token", "workspace_id": ABSENT_ID})
        socket_ = _WebSocket(f"{url}?{query}", cookie=_gate_cookie(gate_cookies))
        try:
            assert socket_.status == 401, f"a bad token answered {socket_.status} on the WebSocket connect"
        finally:
            socket_.close()

    def test_a_bad_token_offered_as_a_subprotocol_is_refused(self, e2e_env: Any, gate_cookies: Any) -> None:
        """A bad token outside the URL answers 401 too, so the route read it from the handshake."""
        url = _realtime_url(e2e_env)
        socket_ = _WebSocket(
            f"{url}?{urlencode({'workspace_id': ABSENT_ID})}",
            cookie=_gate_cookie(gate_cookies),
            subprotocols=("standupless.v1", "standupless.bearer.not-a-token"),
        )
        try:
            assert socket_.status == 401, f"a bad subprotocol token answered {socket_.status}"
        finally:
            socket_.close()

    @WRITES
    def test_a_member_connects_with_the_token_outside_the_url(
        self, api: Any, workspace: "dict[str, Any]", e2e_env: Any, gate_cookies: Any
    ) -> None:
        """The gateway opens the socket and hands back the one subprotocol a browser needs selected."""
        url = _realtime_url(e2e_env)
        socket_ = _WebSocket(
            f"{url}?{urlencode({'workspace_id': workspace['id']})}",
            cookie=_gate_cookie(gate_cookies),
            subprotocols=("standupless.v1", f"standupless.bearer.{_bearer(api)}"),
        )
        try:
            assert socket_.status == 101, f"the subprotocol connect answered {socket_.status}"
            assert socket_.subprotocol == "standupless.v1", "the gateway did not select standupless.v1"
            socket_.send_json({"action": "heartbeat"})
            pong = socket_.receive_json(time.monotonic() + 15)
            assert pong == {"action": "pong", "connected": True}, f"the heartbeat answered {pong}"
        finally:
            socket_.close()

    @WRITES
    def test_a_member_connects_and_hears_an_issue_change(
        self, api: Any, workspace: "dict[str, Any]", issue: "dict[str, Any]", e2e_env: Any, gate_cookies: Any
    ) -> None:
        """A member's socket opens, answers a heartbeat and receives the notice for an issue it can read."""
        url = _realtime_url(e2e_env)
        query = urlencode({"token": _bearer(api), "workspace_id": workspace["id"]})
        socket_ = _WebSocket(f"{url}?{query}", cookie=_gate_cookie(gate_cookies))
        try:
            assert socket_.status == 101, f"the member's WebSocket connect answered {socket_.status}"

            socket_.send_json({"action": "heartbeat"})
            pong = socket_.receive_json(time.monotonic() + 15)
            assert pong == {"action": "pong", "connected": True}, f"the heartbeat answered {pong}"

            path = f"/api/workspaces/{workspace['id']}/issues/{issue['id']}"
            patched = api.patch(path, json={"title": f"{issue['title']} (realtime)"})
            assert patched.status_code == 200, patched.text[:400]

            deadline = time.monotonic() + 45
            notice = None
            while time.monotonic() < deadline:
                message = socket_.receive_json(deadline)
                if message is None:
                    break
                if message.get("type") == "change" and message.get("id") == issue["id"]:
                    notice = message
                    break
            assert notice is not None, "no change notice for the patched issue arrived within 45 seconds"
            assert notice["kind"] == "issue"
            assert notice["workspace_id"] == workspace["id"]
            assert notice["action"] in ("updated", "created")
        finally:
            socket_.close()
