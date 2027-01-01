"""The Slack App: install, the signed receivers, unfurls, the command, the form and bot delivery.

No request reaches Slack. `api.call`, `api.exchange_code` and `commands.respond` are
patched at the boundary, so every Web API call the code makes is recorded and
answered from a script, and every request Slack would send is built here and signed
with the test signing secret exactly as Slack signs it.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Iterator, Mapping
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.channels import ChannelDestination, channel_key, new_channel_id
from app.common.db.dynamo.slack import SlackInstallation, SlackStore
from app.domains.integrations import install_revoke
from app.domains.integrations.install_state import SLACK_BINDING, mint_state
from app.domains.integrations.outbound.payloads import Links
from app.domains.integrations.slack import api, commands, install, people, signature, transport
from app.domains.integrations.slack.api import SlackError
from tests.domains.helpers import ADMIN, GUEST, MEMBER, OWNER, make_workspace, sign_in
from tests.domains.integrations.conftest import OTHER_TEAM, OTHER_WORKSPACE, TEAM, WORKSPACE, lose_admin

SIGNING_SECRET = "a-test-slack-signing-secret"

SLACK_TEAM = "T0SLACK01"

BOT_TOKEN = "xoxb-test-bot-token-not-real"

CHANNELS_PATH = f"/api/workspaces/{WORKSPACE}/teams/{TEAM}/webhooks/channels"

SLACK_USERS = {
    "UOWNER": {"email": "owner@example.com"},
    "UGUEST": {"email": "guest@example.com"},
    "USTRANGER": {"email": "stranger@example.com"},
    "UUNCONFIRMED": {"email": "member@example.com", "is_email_confirmed": False},
}


class FakeSlack:
    """Answers Web API calls from a script and records each one."""

    def __init__(self) -> None:
        """Start with no calls and the default answers."""
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.errors: dict[str, str] = {}
        self.responded: list[tuple[str, dict[str, Any]]] = []
        self.revokes = True

    def call(self, method: str, token: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Record one call, then answer it or raise the error scripted for its method."""
        body = dict(payload or {})
        self.calls.append((method, token, body))
        if method in self.errors:
            raise SlackError(self.errors[method])
        if method == "users.info":
            user = SLACK_USERS.get(str(body.get("user", "")))
            if user is None:
                raise SlackError("user_not_found")
            confirmed = user.get("is_email_confirmed", True)
            return {"ok": True, "user": {"is_email_confirmed": confirmed, "profile": {"email": user["email"]}}}
        if method == "conversations.list":
            return {
                "ok": True,
                "channels": [
                    {"id": "C0ENG", "name": "eng", "is_private": False},
                    {"id": "C0SECRET", "name": "secret", "is_private": True, "is_member": False},
                    {"id": "C0OPS", "name": "ops", "is_private": True, "is_member": True},
                ],
            }
        if method == "chat.getPermalink":
            return {"ok": True, "permalink": "https://acme.slack.com/archives/C0ENG/p1"}
        if method == "auth.revoke":
            return {"ok": True, "revoked": self.revokes}
        return {"ok": True}

    def methods(self) -> list[str]:
        """The methods called, in order."""
        return [method for method, _, _ in self.calls]

    def revoked(self) -> list[str]:
        """The tokens `auth.revoke` was called with, in order."""
        return [token for method, token, _ in self.calls if method == "auth.revoke"]

    def last(self, method: str) -> dict[str, Any]:
        """The payload of the latest call of one method."""
        return [body for name, _, body in self.calls if name == method][-1]


@pytest.fixture
def slack_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A configured Slack App for one test."""
    monkeypatch.setenv("SLACK_CLIENT_ID", "1111.2222")
    monkeypatch.setenv("SLACK_CLIENT_SECRET", "a-test-slack-client-secret")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", SIGNING_SECRET)


@pytest.fixture
def slack(monkeypatch: pytest.MonkeyPatch, slack_env: None) -> FakeSlack:
    """Stand in for every call to Slack."""
    fake = FakeSlack()
    monkeypatch.setattr(api, "call", fake.call)

    def record_response(url: str, payload: Mapping[str, Any]) -> bool:
        """Keep what would have been posted to a response url."""
        fake.responded.append((url, dict(payload)))
        return True

    monkeypatch.setattr(commands, "respond", record_response)
    return fake


@pytest.fixture
def slack_client(client: TestClient, slack: FakeSlack) -> Iterator[TestClient]:
    """The integrations client with the Slack App configured and Slack faked."""
    yield client


def _answer(team: str = SLACK_TEAM) -> dict[str, Any]:
    """An `oauth.v2.access` answer for one Slack team."""
    return {
        "ok": True,
        "access_token": BOT_TOKEN,
        "token_type": "bot",
        "scope": ",".join(api.BOT_SCOPES),
        "bot_user_id": "UBOT",
        "app_id": "A0APP",
        "team": {"id": team, "name": "Acme Slack"},
    }


@pytest.fixture
def installed(repositories: Any, workspace: str, github_env: None, slack: FakeSlack) -> SlackInstallation:
    """The Slack App installed in the test workspace."""
    return install.bind(repositories, WORKSPACE, OWNER, _answer())


def _signed(body: bytes, *, timestamp: int | None = None, secret: str = SIGNING_SECRET) -> dict[str, str]:
    """The headers Slack sends with one body."""
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    return {"x-slack-request-timestamp": stamp, "x-slack-signature": signature.sign(secret, stamp, body)}


def _event(client: TestClient, envelope: Mapping[str, Any], **kwargs: Any) -> Any:
    """Post one signed Events API request."""
    body = json.dumps(envelope).encode()
    headers = {"content-type": "application/json", **_signed(body, **kwargs)}
    return client.post("/api/slack/events", content=body, headers=headers)


def _form(client: TestClient, path: str, fields: Mapping[str, str]) -> Any:
    """Post one signed form encoded request."""
    body = urlencode(fields).encode()
    headers = {"content-type": "application/x-www-form-urlencoded", **_signed(body)}
    return client.post(path, content=body, headers=headers)


def _command(client: TestClient, text: str, user: str = "UOWNER", channel: str = "C0ENG") -> Any:
    """Send `/standupless <text>` as one Slack user in one channel."""
    fields = {
        "command": "/standupless",
        "text": text,
        "team_id": SLACK_TEAM,
        "channel_id": channel,
        "user_id": user,
        "trigger_id": "trigger-1",
        "response_url": "https://hooks.slack.com/commands/T0/1/x",
    }
    return _form(client, "/api/slack/commands", fields)


def _interaction(client: TestClient, payload: Mapping[str, Any]) -> Any:
    """Send one interactivity payload."""
    return _form(client, "/api/slack/interactions", {"payload": json.dumps(payload)})


def _slack_destination(
    repositories: Any, *, team_id: str = TEAM, slack_team_id: str = SLACK_TEAM
) -> ChannelDestination:
    """Store one enabled destination that posts through the bot."""
    channel_id = new_channel_id()
    now = utc_now()
    destination = ChannelDestination(
        workspace_id=WORKSPACE,
        github_key=channel_key(channel_id),
        channel_id=channel_id,
        team_id=team_id,
        provider="slack",
        label="eng",
        events=["issue_created"],
        enabled=True,
        created_by=OWNER,
        created_at=now,
        updated_at=now,
        transport="slack_app",
        slack_channel_id="C0ENG",
        slack_team_id=slack_team_id,
        url_hint="#eng",
    )
    repositories.github.channels.create(destination)
    return destination


def test_a_signature_verifies_only_for_the_secret_and_inside_five_minutes() -> None:
    """The v0 scheme: the right secret and a fresh timestamp pass, anything else is refused."""
    now = 1_700_000_000
    body = b"token=x&text=help"
    good = signature.sign(SIGNING_SECRET, str(now), body)
    signature.verify(SIGNING_SECRET, str(now), good, body, now=now + 299)
    for secret, stamp, sent, at in (
        ("another-secret", str(now), good, now),
        (SIGNING_SECRET, str(now), good, now + 301),
        (SIGNING_SECRET, str(now), good.replace("v0=", "v1="), now),
        (SIGNING_SECRET, None, good, now),
        (SIGNING_SECRET, "soon", good, now),
        ("", str(now), good, now),
    ):
        with pytest.raises(signature.SignatureRejected):
            signature.verify(secret, stamp, sent, body, now=at)


def test_every_public_route_is_off_without_credentials(client: TestClient, workspace: str) -> None:
    """With no Slack App in the environment the receivers answer 404 and the install link 409."""
    for method, path in (
        ("GET", "/api/slack/oauth/callback"),
        ("POST", "/api/slack/events"),
        ("POST", "/api/slack/commands"),
        ("POST", "/api/slack/interactions"),
    ):
        assert client.request(method, path, follow_redirects=False).status_code == 404, path
    sign_in(client, OWNER)
    connection = client.get(f"/api/workspaces/{WORKSPACE}/slack")
    assert connection.status_code == 200
    assert connection.json()["configured"] is False
    refused = client.get(f"/api/workspaces/{WORKSPACE}/slack/install-url")
    assert refused.status_code == 409
    assert "NOT_CONFIGURED" in refused.text


def test_an_admin_gets_an_install_link_and_a_member_does_not(slack_client: TestClient, workspace: str) -> None:
    """The link carries the client id, the bot scopes, the redirect and a signed state."""
    sign_in(slack_client, ADMIN)
    response = slack_client.get(f"/api/workspaces/{WORKSPACE}/slack/install-url", params={"team_id": TEAM})
    assert response.status_code == 200
    url = urlparse(response.json()["url"])
    query = parse_qs(url.query)
    assert url.netloc == "slack.com"
    assert query["client_id"] == ["1111.2222"]
    assert query["scope"] == [",".join(api.BOT_SCOPES)]
    assert query["redirect_uri"][0].endswith("/api/slack/oauth/callback")
    assert query["state"][0]

    sign_in(slack_client, MEMBER)
    assert slack_client.get(f"/api/workspaces/{WORKSPACE}/slack/install-url").status_code == 403


BINDER = "the-starting-browser"


def _callback(client: TestClient, *, browser: str = BINDER, **params: str) -> tuple[str, dict[str, list[str]]]:
    """Follow Slack's redirect into the callback from a browser holding `browser` as its binder cookie.

    Args:
        client: The test client.
        browser: The binder cookie the browser presents, `""` for none.
        **params: The query Slack sends.

    Returns:
        The path and query the callback redirects to.
    """
    headers = {"cookie": f"{SLACK_BINDING.cookie}={browser}"} if browser else {}
    response = client.get("/api/slack/oauth/callback", params=params, headers=headers, follow_redirects=False)
    assert response.status_code == 302
    location = urlparse(response.headers["location"])
    return location.path, parse_qs(location.query)


def test_an_install_binds_the_slack_team_and_seals_the_token(
    slack_client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The happy path ends on the team's settings page with the token stored only sealed."""
    monkeypatch.setattr(api, "exchange_code", lambda code: _answer())
    state, _ = mint_state(WORKSPACE, ADMIN, audience=install.STATE_AUDIENCE, extra={"team_id": TEAM}, binder=BINDER)

    path, query = _callback(slack_client, code="a-code", state=state)

    assert path == "/w/acme/team/ABC/settings"
    assert query["slack"] == ["installed"]
    installation = repositories.github.slack.get(WORKSPACE)
    assert installation is not None
    assert installation.slack_team_id == SLACK_TEAM
    assert installation.installed_by == ADMIN
    assert BOT_TOKEN not in installation.model_dump_json()
    assert install.token_for(installation) == BOT_TOKEN
    assert repositories.github.slack.installation_for_team(SLACK_TEAM) is not None

    replay_path, replay = _callback(slack_client, code="a-code", state=state)
    assert replay["slack"] == ["invalid_state"]
    assert replay_path == "/w/acme/team/ABC/settings"

    sign_in(slack_client, MEMBER)
    connection = slack_client.get(f"/api/workspaces/{WORKSPACE}/slack").json()
    assert connection["installed"] is True
    assert connection["slack_team_name"] == "Acme Slack"
    assert "token" not in json.dumps(connection)


def test_the_install_url_binds_its_state_to_the_browser_that_asked(
    slack_client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The install url sets a binder cookie scoped to the callback, and that browser completes the install."""
    monkeypatch.setattr(api, "exchange_code", lambda code: _answer())
    sign_in(slack_client, ADMIN)
    started = slack_client.get(f"/api/workspaces/{WORKSPACE}/slack/install-url")
    assert started.status_code == 200
    state = parse_qs(urlparse(started.json()["url"]).query)["state"][0]
    cookie = started.headers["set-cookie"]
    for attribute in ("HttpOnly", "Secure", "SameSite=lax", "Path=/api/slack/oauth/callback"):
        assert attribute in cookie
    binder = cookie.split(";", 1)[0].removeprefix(f"{SLACK_BINDING.cookie}=")

    _, query = _callback(slack_client, browser=binder, code="a-code", state=state)

    assert query["slack"] == ["installed"]
    assert repositories.github.slack.get(WORKSPACE) is not None


@pytest.mark.parametrize("change", ["member", "demoted", "suspended", "removed"])
def test_a_state_whose_person_is_not_a_current_admin_binds_nothing(
    slack_client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """A valid state for a member, or for an admin demoted, suspended or removed since, is refused."""
    monkeypatch.setattr(api, "exchange_code", lambda code: _answer())
    user_id = MEMBER if change == "member" else ADMIN
    state, _ = mint_state(WORKSPACE, user_id, audience=install.STATE_AUDIENCE, binder=BINDER)
    lose_admin(repositories, change)

    _, query = _callback(slack_client, code="a-code", state=state)

    assert query["slack"] == ["not_admin"]
    assert repositories.github.slack.get(WORKSPACE) is None
    assert repositories.github.slack.bound_workspace(SLACK_TEAM) == ""


@pytest.mark.parametrize("browser", ["", "another-browser"])
def test_a_state_forwarded_to_another_browser_binds_nothing(
    slack_client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch, browser: str
) -> None:
    """A valid state from a browser without its binder is refused and stays unspent for its own browser."""
    monkeypatch.setattr(api, "exchange_code", lambda code: _answer())
    state, _ = mint_state(WORKSPACE, ADMIN, audience=install.STATE_AUDIENCE, binder=BINDER)

    path, query = _callback(slack_client, browser=browser, code="a-code", state=state)

    assert (path, query["slack"]) == ("/w/acme/settings/integrations", ["invalid_state"])
    assert repositories.github.slack.get(WORKSPACE) is None
    _, query = _callback(slack_client, code="a-code", state=state)
    assert query["slack"] == ["installed"]


def test_a_denied_or_forged_install_binds_nothing(
    slack_client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal on Slack's consent screen or a state this product never signed changes nothing."""
    monkeypatch.setattr(api, "exchange_code", lambda code: _answer())
    state, _ = mint_state(WORKSPACE, ADMIN, audience=install.STATE_AUDIENCE, binder=BINDER)
    path, query = _callback(slack_client, error="access_denied", state=state)
    assert (path, query["slack"]) == ("/w/acme/settings/integrations", ["denied"])

    github_state, _ = mint_state(WORKSPACE, ADMIN)
    _, forged = _callback(slack_client, code="a-code", state=github_state)
    assert forged["slack"] == ["invalid_state"]
    assert repositories.github.slack.get(WORKSPACE) is None


def test_a_slack_team_bound_elsewhere_is_refused(
    slack_client: TestClient, installed: SlackInstallation, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One Slack team serves one workspace, so a second workspace cannot take it over."""
    make_workspace(repositories, OTHER_WORKSPACE, "other", OWNER)
    monkeypatch.setattr(api, "exchange_code", lambda code: _answer())
    state, _ = mint_state(OTHER_WORKSPACE, OWNER, audience=install.STATE_AUDIENCE, binder=BINDER)
    _, query = _callback(slack_client, code="a-code", state=state)
    assert query["slack"] == ["slack_team_taken"]
    assert repositories.github.slack.get(OTHER_WORKSPACE) is None
    assert repositories.github.slack.bound_workspace(SLACK_TEAM) == WORKSPACE


@pytest.mark.parametrize(
    ("user_id", "changes", "reason"),
    [
        (MEMBER, {}, "not_admin"),
        (ADMIN, {"is_enterprise_install": True, "team": None}, "enterprise_unsupported"),
        (ADMIN, {"team": None}, "error"),
        (ADMIN, {"token_type": "user"}, "error"),
    ],
)
def test_a_refused_install_revokes_its_token_once(
    workspace: str, repositories: Any, slack: FakeSlack, user_id: str, changes: dict[str, Any], reason: str
) -> None:
    """Each refusal for a Slack team nobody has connected revokes the exchanged token."""
    with pytest.raises(install.InstallRejected) as refusal:
        install.bind(repositories, WORKSPACE, user_id, {**_answer(), **changes})

    assert refusal.value.reason == reason
    assert slack.revoked() == [BOT_TOKEN]


def test_an_install_that_cannot_be_sealed_revokes_its_token(
    workspace: str, repositories: Any, slack: FakeSlack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing master key refuses the install and revokes the exchanged token."""
    monkeypatch.setenv("WEBHOOK_SIGNING_KEY", "")

    with pytest.raises(install.InstallRejected) as refusal:
        install.bind(repositories, WORKSPACE, ADMIN, _answer())

    assert refusal.value.reason == "not_configured"
    assert slack.revoked() == [BOT_TOKEN]


def test_an_unexpected_bind_failure_revokes_the_token_and_still_raises(
    workspace: str, repositories: Any, github_env: None, slack: FakeSlack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store that fails before writing leaves no live token behind and is not swallowed."""

    def fail(self: SlackStore, installation: SlackInstallation) -> SlackInstallation:
        """Fail the write."""
        raise RuntimeError("the table did not answer")

    monkeypatch.setattr(SlackStore, "put", fail)

    with pytest.raises(RuntimeError, match="the table did not answer"):
        install.bind(repositories, WORKSPACE, ADMIN, _answer())

    assert slack.revoked() == [BOT_TOKEN]


def test_a_bind_failure_after_the_install_is_stored_keeps_the_token(
    workspace: str, repositories: Any, github_env: None, slack: FakeSlack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that lands but fails to answer leaves an installation whose token still works."""
    write = SlackStore.put

    def fail_late(self: SlackStore, installation: SlackInstallation) -> SlackInstallation:
        """Write the rows, then fail."""
        write(self, installation)
        raise RuntimeError("the answer was lost")

    monkeypatch.setattr(SlackStore, "put", fail_late)

    with pytest.raises(RuntimeError):
        install.bind(repositories, WORKSPACE, ADMIN, _answer())

    assert repositories.github.slack.get(WORKSPACE) is not None
    assert slack.revoked() == []


@pytest.mark.parametrize(
    ("workspace_id", "user_id", "reason"),
    [(WORKSPACE, MEMBER, "not_admin"), (OTHER_WORKSPACE, OWNER, "slack_team_taken")],
)
def test_a_refusal_for_a_connected_slack_team_keeps_its_bot(
    installed: SlackInstallation,
    repositories: Any,
    slack: FakeSlack,
    workspace_id: str,
    user_id: str,
    reason: str,
) -> None:
    """Revoking would deactivate the bot the live connection uses, so a refusal leaves it alone."""
    make_workspace(repositories, OTHER_WORKSPACE, "other", OWNER)

    with pytest.raises(install.InstallRejected) as refusal:
        install.bind(repositories, workspace_id, user_id, _answer())

    assert refusal.value.reason == reason
    assert slack.revoked() == []
    assert repositories.github.slack.bound_workspace(SLACK_TEAM) == WORKSPACE


def test_an_accepted_install_and_reinstall_never_revoke(
    installed: SlackInstallation, repositories: Any, slack: FakeSlack
) -> None:
    """The happy path keeps its token."""
    install.bind(repositories, WORKSPACE, ADMIN, _answer())
    assert slack.revoked() == []


@pytest.mark.parametrize("failure", ["refused", "not_revoked", "crashed"])
def test_a_failed_revocation_keeps_the_refusal_and_is_logged_and_counted_without_the_token(
    slack_client: TestClient,
    workspace: str,
    slack: FakeSlack,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    failure: str,
) -> None:
    """The browser still sees the refusal, and the failure leaves one warning and one count."""
    monkeypatch.setattr(install_revoke, "metrics_enabled_from_env", lambda environment: True)
    monkeypatch.setattr(api, "exchange_code", lambda code: _answer())
    if failure == "refused":
        slack.errors["auth.revoke"] = "invalid_auth"
    elif failure == "not_revoked":
        slack.revokes = False
    else:

        def crash(method: str, token: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
            """Fail with a message carrying the token."""
            raise ValueError(f"bad header {token}")

        monkeypatch.setattr(api, "call", crash)
    state, _ = mint_state(WORKSPACE, MEMBER, audience=install.STATE_AUDIENCE, binder=BINDER)

    with caplog.at_level(logging.INFO):
        _, query = _callback(slack_client, code="a-code", state=state)

    assert query["slack"] == ["not_admin"]
    events = [getattr(record, "event", "") for record in caplog.records]
    assert events.count("integrations.slack.refused_install_revoke_failed") == 1
    output = capsys.readouterr().out
    assert output.count('"InstallRevokeFailed":1') == 1
    assert BOT_TOKEN not in output
    assert all(BOT_TOKEN not in str(record.__dict__) for record in caplog.records)


def test_a_request_slack_did_not_sign_is_refused(slack_client: TestClient, installed: SlackInstallation) -> None:
    """An unsigned, mis-signed or stale request is a 401 and its body is never acted on."""
    challenge = {"type": "url_verification", "challenge": "abc"}
    assert slack_client.post("/api/slack/events", json=challenge).status_code == 401
    assert _event(slack_client, challenge, secret="another-secret").status_code == 401
    assert _event(slack_client, challenge, timestamp=int(time.time()) - 600).status_code == 401
    unsigned = slack_client.post("/api/slack/commands", data={"text": "help", "team_id": SLACK_TEAM})
    assert unsigned.status_code == 401


def test_the_url_verification_challenge_is_echoed(slack_client: TestClient) -> None:
    """Slack's check of the request URL gets its challenge back."""
    response = _event(slack_client, {"type": "url_verification", "challenge": "abc123"})
    assert response.status_code == 200
    assert response.json() == {"challenge": "abc123"}


def test_an_uninstall_forgets_the_team_and_turns_off_its_channels(
    slack_client: TestClient, installed: SlackInstallation, repositories: Any
) -> None:
    """`app_uninstalled` removes the installation and disables every bot destination, once."""
    destination = _slack_destination(repositories)
    envelope = {
        "type": "event_callback",
        "team_id": SLACK_TEAM,
        "event_id": "Ev01",
        "event": {"type": "app_uninstalled"},
    }
    assert _event(slack_client, envelope).json() == {"ok": True}
    assert repositories.github.slack.get(WORKSPACE) is None
    stored = repositories.github.channels.get(WORKSPACE, destination.channel_id)
    assert stored is not None and stored.enabled is False
    assert _event(slack_client, envelope).json()["duplicate"] is True


def test_a_revoked_user_token_keeps_the_install(
    slack_client: TestClient, installed: SlackInstallation, repositories: Any
) -> None:
    """`tokens_revoked` only forgets the install when the bot token is among them."""
    user_only = {
        "type": "event_callback",
        "team_id": SLACK_TEAM,
        "event_id": "Ev02",
        "event": {"type": "tokens_revoked", "tokens": {"oauth": ["U1"]}},
    }
    _event(slack_client, user_only)
    assert repositories.github.slack.get(WORKSPACE) is not None
    bot = {**user_only, "event_id": "Ev03", "event": {"type": "tokens_revoked", "tokens": {"bot": ["UBOT"]}}}
    _event(slack_client, bot)
    assert repositories.github.slack.get(WORKSPACE) is None


def test_a_pasted_issue_link_is_unfurled_unless_its_team_is_private(
    slack_client: TestClient,
    installed: SlackInstallation,
    repositories: Any,
    issue: Any,
    hidden_issue: Any,
    slack: FakeSlack,
) -> None:
    """A link to a visible issue gets a card, while a private team's issue and a foreign link do not."""
    repositories.memberships.set_team_private(WORKSPACE, OTHER_TEAM, True)
    links = Links(repositories, WORKSPACE)
    visible = links.issue("ABC-1")
    private = links.issue("XYZ-1")
    envelope = {
        "type": "event_callback",
        "team_id": SLACK_TEAM,
        "event_id": "Ev04",
        "event": {
            "type": "link_shared",
            "channel": "C0ENG",
            "message_ts": "1.2",
            "unfurl_id": "U-1",
            "source": "conversations_history",
            "links": [{"url": visible}, {"url": private}, {"url": "https://example.com/w/acme/issues/ABC-1"}],
        },
    }
    assert _event(slack_client, envelope).status_code == 200
    payload = slack.last("chat.unfurl")
    assert list(payload["unfurls"]) == [visible]
    assert payload["unfurl_id"] == "U-1"
    card = json.dumps(payload["unfurls"][visible])
    assert "ABC-1" in card and "An issue" in card


def test_a_link_with_a_retired_workspace_slug_still_unfurls(
    slack_client: TestClient,
    installed: SlackInstallation,
    repositories: Any,
    issue: Any,
    slack: FakeSlack,
) -> None:
    """A link shared before the workspace changed its slug keeps unfurling, and so does one with the new slug."""
    before = Links(repositories, WORKSPACE).issue("ABC-1")
    repositories.workspaces.change_slug(WORKSPACE, "acme-renamed")
    after = Links(repositories, WORKSPACE).issue("ABC-1")
    assert before != after
    envelope = {
        "type": "event_callback",
        "team_id": SLACK_TEAM,
        "event_id": "Ev05",
        "event": {
            "type": "link_shared",
            "channel": "C0ENG",
            "message_ts": "1.3",
            "unfurl_id": "U-2",
            "source": "conversations_history",
            "links": [{"url": before}, {"url": after}],
        },
    }
    assert _event(slack_client, envelope).status_code == 200
    assert sorted(slack.last("chat.unfurl")["unfurls"]) == sorted([before, after])


def test_the_command_shows_help_and_an_issue_the_person_can_see(
    slack_client: TestClient, installed: SlackInstallation, issue: Any, hidden_issue: Any
) -> None:
    """Help needs no account; a key shows the card only to a member who can see that team."""
    helped = _command(slack_client, "help").json()
    assert helped["response_type"] == "ephemeral"
    assert "create" in helped["text"]

    shown = _command(slack_client, "abc-1").json()
    assert shown["text"].startswith("ABC-1")
    assert "An issue" in json.dumps(shown["blocks"])
    assert shown["unfurl_links"] is False and shown["unfurl_media"] is False

    hidden = _command(slack_client, "XYZ-1", user="UGUEST").json()
    assert "No issue" in hidden["text"]
    assert "blocks" not in hidden


def test_show_and_a_bare_key_both_show_and_unknown_input_says_what_it_did_not_recognise(
    slack_client: TestClient, installed: SlackInstallation, issue: Any
) -> None:
    """`show KEY` matches the Discord verb, and an unknown verb or key is named before the help."""
    for text in ("show ABC-1", "abc-1", "SHOW abc-1"):
        reply = _command(slack_client, text).json()
        assert reply["text"].startswith("ABC-1"), text
        card = json.dumps(reply["blocks"])
        assert "ABC-1" in card and "An issue" in card, text

    unknown = _command(slack_client, "frobnicate the thing", user="USTRANGER").json()
    assert unknown["text"].startswith("Didn't recognise `frobnicate the thing`.")
    assert "show ABC-12" in unknown["text"]
    assert "blocks" not in unknown

    bad_key = _command(slack_client, "show nonsense").json()
    assert bad_key["text"].startswith("Didn't recognise `nonsense` as an issue key.")

    bare_show = _command(slack_client, "show").json()
    assert bare_show["text"].startswith("Name the issue to show")

    assert "show ABC-12" in _command(slack_client, "help").json()["text"]


def test_the_issue_card_names_status_priority_assignee_and_team(
    slack_client: TestClient, installed: SlackInstallation, issue: Any, repositories: Any
) -> None:
    """The card links the key and title and lists the facts beneath them."""
    shown = _command(slack_client, "ABC-1").json()
    heading, facts = shown["blocks"]
    assert heading["type"] == "section"
    assert "/issues/ABC-1|ABC-1 An issue>" in heading["text"]["text"]
    assert facts["type"] == "context"
    line = facts["elements"][0]["text"]
    team = repositories.teams.get(WORKSPACE, TEAM)
    assert team.name in line and "Unassigned" in line


def test_a_slack_person_without_a_confirmed_matching_account_is_not_linked(
    slack_client: TestClient, installed: SlackInstallation, issue: Any
) -> None:
    """An unknown email and an unconfirmed one both read as not linked."""
    for user in ("USTRANGER", "UUNCONFIRMED", "UNOBODY"):
        reply = _command(slack_client, "ABC-1", user=user).json()
        assert reply["text"] == commands.NOT_LINKED, user


def test_a_command_from_a_slack_team_with_no_install_is_turned_away(slack_client: TestClient, workspace: str) -> None:
    """A signed command from a Slack team nobody bound says so instead of acting."""
    reply = _command(slack_client, "ABC-1").json()
    assert "not connected" in reply["text"]


def test_create_opens_the_form_with_the_teams_the_person_can_write(
    slack_client: TestClient, installed: SlackInstallation, slack: FakeSlack
) -> None:
    """`create <title>` opens the modal prefilled, offering only teams the person belongs to."""
    response = _command(slack_client, "create Fix the login redirect", user="UGUEST")
    assert response.status_code == 200
    view = slack.last("views.open")["view"]
    assert view["callback_id"] == commands.CREATE_CALLBACK
    title = view["blocks"][1]["element"]
    assert title["initial_value"] == "Fix the login redirect"
    options = view["blocks"][0]["element"]["options"]
    assert [option["value"] for option in options] == [TEAM]


def _initial_team(view: Mapping[str, Any]) -> str:
    """The team the form's picker starts on, or `""`."""
    return str((view["blocks"][0]["element"].get("initial_option") or {}).get("value", ""))


def test_the_form_starts_on_the_team_the_channel_posts_for(
    slack_client: TestClient, installed: SlackInstallation, repositories: Any, slack: FakeSlack
) -> None:
    """A channel connected to a team the person can write preselects it; anywhere else they pick."""
    _slack_destination(repositories, team_id=OTHER_TEAM)

    _command(slack_client, "create Mapped", channel="C0ENG")
    mapped = slack.last("views.open")["view"]
    assert len(mapped["blocks"][0]["element"]["options"]) > 1
    assert _initial_team(mapped) == OTHER_TEAM

    _command(slack_client, "create Unmapped", channel="C0ELSEWHERE")
    assert _initial_team(slack.last("views.open")["view"]) == ""

    _command(slack_client, "create Out of reach", user="UGUEST", channel="C0ENG")
    assert _initial_team(slack.last("views.open")["view"]) == TEAM


def _submission(team_id: str, title: str, *, user: str = "UOWNER", permalink: str = "") -> dict[str, Any]:
    """The `view_submission` payload of the create issue form."""
    values = {
        commands.TEAM_BLOCK: {commands.TEAM_BLOCK: {"selected_option": {"value": team_id}}},
        commands.TITLE_BLOCK: {commands.TITLE_BLOCK: {"value": title}},
        commands.DESCRIPTION_BLOCK: {commands.DESCRIPTION_BLOCK: {"value": "Steps to reproduce"}},
    }
    return {
        "type": "view_submission",
        "team": {"id": SLACK_TEAM},
        "user": {"id": user},
        "view": {
            "callback_id": commands.CREATE_CALLBACK,
            "private_metadata": json.dumps({"permalink": permalink}),
            "state": {"values": values},
        },
    }


def test_submitting_the_form_creates_the_issue_as_that_person(
    slack_client: TestClient, installed: SlackInstallation, repositories: Any
) -> None:
    """The issue lands in the picked team, written by the member, with the message link appended."""
    permalink = "https://acme.slack.com/archives/C0ENG/p1"
    response = _interaction(slack_client, _submission(TEAM, "Login loops", permalink=permalink))
    assert response.status_code == 200
    reply = response.json()
    assert reply["response_action"] == "update"
    card = json.dumps(reply["view"]["blocks"])
    assert "ABC-" in card and "Login loops" in card
    rows = repositories.issues.list_for_team(WORKSPACE, TEAM).items
    created = [row for row in rows if row.get("title") == "Login loops"]
    assert len(created) == 1
    assert created[0]["created_by"] == OWNER
    assert permalink in str(created[0].get("body") or "")


def test_the_form_refuses_a_team_the_person_cannot_write_or_an_empty_title(
    slack_client: TestClient, installed: SlackInstallation
) -> None:
    """A team outside the person's reach and a blank title keep the form open with an error."""
    outside = _interaction(slack_client, _submission(OTHER_TEAM, "Sneaky", user="UGUEST")).json()
    assert outside["response_action"] == "errors"
    assert commands.TEAM_BLOCK in outside["errors"]
    blank = _interaction(slack_client, _submission(TEAM, "   ")).json()
    assert blank["response_action"] == "errors"
    assert commands.TITLE_BLOCK in blank["errors"]


def test_the_message_shortcut_opens_the_form_from_the_message(
    slack_client: TestClient, installed: SlackInstallation, slack: FakeSlack
) -> None:
    """The first line becomes the title, the message the description, and its link rides along."""
    payload = {
        "type": "message_action",
        "callback_id": commands.SHORTCUT_CALLBACK,
        "team": {"id": SLACK_TEAM},
        "user": {"id": "UOWNER"},
        "trigger_id": "trigger-2",
        "response_url": "https://hooks.slack.com/actions/T0/1/x",
        "channel": {"id": "C0ENG"},
        "message": {"text": "\nCheckout fails on Safari\nSeen twice today", "ts": "1.2"},
    }
    assert _interaction(slack_client, payload).status_code == 200
    view = slack.last("views.open")["view"]
    assert view["blocks"][1]["element"]["initial_value"] == "Checkout fails on Safari"
    assert "Seen twice today" in view["blocks"][2]["element"]["initial_value"]
    assert json.loads(view["private_metadata"])["permalink"].startswith("https://acme.slack.com/")

    stranger = {**payload, "user": {"id": "USTRANGER"}}
    _interaction(slack_client, stranger)
    assert slack.responded[-1][1]["text"] == commands.NOT_LINKED


def test_a_channel_can_post_through_the_installed_app(
    slack_client: TestClient, installed: SlackInstallation, repositories: Any
) -> None:
    """A team admin picks a Slack channel, and the destination stores no URL at all."""
    sign_in(slack_client, ADMIN)
    listed = slack_client.get(f"/api/workspaces/{WORKSPACE}/teams/{TEAM}/webhooks/slack-channels")
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == ["C0ENG", "C0OPS"]

    created = slack_client.post(
        CHANNELS_PATH,
        json={"slack_channel_id": "C0ENG", "slack_channel_name": "eng", "events": ["issue_created"]},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["transport"] == "slack_app"
    assert body["slack_channel_id"] == "C0ENG"
    assert body["url_hint"] == "#eng"
    stored = repositories.github.channels.get(WORKSPACE, body["channel_id"])
    assert stored is not None and stored.url_ciphertext == ""

    webhook = {"url": "https://hooks.slack.com/services/T/B/x"}
    repointed = slack_client.patch(f"{CHANNELS_PATH}/{body['channel_id']}", json=webhook)
    assert repointed.status_code == 422
    assert "SLACK_APP_CHANNEL" in repointed.text


def test_a_slack_channel_needs_the_app_and_exactly_one_target(slack_client: TestClient, workspace: str) -> None:
    """Without an install the picker is a 404 and a create is refused, and a body naming both targets is invalid."""
    sign_in(slack_client, ADMIN)
    assert slack_client.get(f"/api/workspaces/{WORKSPACE}/teams/{TEAM}/webhooks/slack-channels").status_code == 404
    refused = slack_client.post(CHANNELS_PATH, json={"slack_channel_id": "C0ENG", "events": ["issue_created"]})
    assert refused.status_code == 422
    assert "SLACK_NOT_INSTALLED" in refused.text
    both = {"url": "https://hooks.slack.com/services/T/B/x", "slack_channel_id": "C0ENG", "events": ["issue_created"]}
    assert slack_client.post(CHANNELS_PATH, json=both).status_code == 422
    assert slack_client.post(CHANNELS_PATH, json={"events": ["issue_created"]}).status_code == 422


def test_the_bot_posts_to_the_destination_channel(
    installed: SlackInstallation, repositories: Any, slack: FakeSlack
) -> None:
    """A rendered message goes to `chat.postMessage` with the channel set and unfurls off."""
    destination = _slack_destination(repositories)
    response = transport.post(repositories, destination, json.dumps({"text": "hello", "blocks": []}))
    assert response.status_code == 200
    method, token, payload = slack.calls[-1]
    assert (method, token) == ("chat.postMessage", BOT_TOKEN)
    assert payload["channel"] == "C0ENG"
    assert payload["text"] == "hello"
    assert payload["unfurl_links"] is False


@pytest.mark.parametrize(
    ("error", "status"),
    [
        ("channel_not_found", 404),
        ("not_in_channel", 404),
        ("token_revoked", 410),
        ("invalid_auth", 410),
        ("ratelimited", 429),
        ("unreachable", 0),
        ("msg_too_long", 400),
    ],
)
def test_a_slack_refusal_maps_onto_webhook_semantics(
    installed: SlackInstallation, repositories: Any, slack: FakeSlack, error: str, status: int
) -> None:
    """Gone channels and revoked tokens disable, rate limits and outages retry, anything else fails once."""
    slack.errors["chat.postMessage"] = error
    destination = _slack_destination(repositories)
    response = transport.post(repositories, destination, json.dumps({"text": "hello"}))
    assert response.status_code == status
    assert BOT_TOKEN not in (response.error or "")


def test_a_destination_from_another_slack_team_is_gone(
    installed: SlackInstallation, repositories: Any, slack: FakeSlack
) -> None:
    """A destination bound to a Slack team the workspace no longer holds answers 410 without calling Slack."""
    destination = _slack_destination(repositories, slack_team_id="T0OTHER")
    assert transport.post(repositories, destination, "{}").status_code == 410
    assert "chat.postMessage" not in slack.methods()


def test_a_reinstall_over_a_live_connection_keeps_channels_and_refreshes_scopes(
    slack_client: TestClient, installed: SlackInstallation, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reconnecting the same Slack team keeps its channels and install date and stores the new scopes."""
    destination = _slack_destination(repositories)
    repositories.github.slack.put(installed.model_copy(update={"scopes": ["chat:write"]}))
    sign_in(slack_client, ADMIN)
    link = slack_client.get(f"/api/workspaces/{WORKSPACE}/slack/install-url")
    assert link.status_code == 200
    monkeypatch.setattr(api, "exchange_code", lambda code: _answer())
    state, _ = mint_state(WORKSPACE, ADMIN, audience=install.STATE_AUDIENCE, binder=BINDER)

    _, query = _callback(slack_client, code="a-code", state=state)

    assert query["slack"] == ["installed"]
    reinstalled = repositories.github.slack.get(WORKSPACE)
    assert reinstalled is not None
    assert reinstalled.installed_at == installed.installed_at
    assert reinstalled.scopes == list(api.BOT_SCOPES)
    assert repositories.github.slack.bound_workspace(SLACK_TEAM) == WORKSPACE
    stored = repositories.github.channels.get(WORKSPACE, destination.channel_id)
    assert stored is not None and stored.enabled is True


def test_disconnecting_revokes_the_token_and_turns_off_bot_channels(
    slack_client: TestClient, installed: SlackInstallation, repositories: Any, slack: FakeSlack
) -> None:
    """An admin's disconnect revokes, forgets and disables; a second one is a 404; a member cannot."""
    destination = _slack_destination(repositories)
    sign_in(slack_client, MEMBER)
    assert slack_client.delete(f"/api/workspaces/{WORKSPACE}/slack").status_code == 403
    sign_in(slack_client, ADMIN)
    assert slack_client.delete(f"/api/workspaces/{WORKSPACE}/slack").status_code == 204
    assert "auth.revoke" in slack.methods()
    assert repositories.github.slack.get(WORKSPACE) is None
    assert repositories.github.slack.bound_workspace(SLACK_TEAM) == ""
    stored = repositories.github.channels.get(WORKSPACE, destination.channel_id)
    assert stored is not None and stored.enabled is False
    assert slack_client.delete(f"/api/workspaces/{WORKSPACE}/slack").status_code == 404


def test_the_guest_role_is_kept_for_a_slack_person(installed: SlackInstallation, repositories: Any) -> None:
    """A guest acting from Slack carries the guest role and only their own teams."""
    context = people.context_for(repositories, installed, "UGUEST")
    assert context.user_id == GUEST
    assert context.role == "guest"
    assert context.team_ids == (TEAM,)


WORKSPACE_CHANNELS = f"/api/workspaces/{WORKSPACE}/webhooks/channels"


def _logged(repositories: Any, action: str) -> list[Any]:
    """The workspace's audit entries of one kind, newest first."""
    from webbpulse.audit import AuditQuery

    return repositories.audit.list_events(WORKSPACE, AuditQuery(action=action)).events


def test_an_install_from_the_integrations_page_returns_there_and_is_audited(
    slack_client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A state minted without a team lands on the integrations page, and connect and disconnect are logged."""
    monkeypatch.setattr(api, "exchange_code", lambda code: _answer())
    state, _ = mint_state(WORKSPACE, ADMIN, audience=install.STATE_AUDIENCE, binder=BINDER)

    path, query = _callback(slack_client, code="a-code", state=state)

    assert path == "/w/acme/settings/integrations"
    assert query["slack"] == ["installed"]
    [connected] = _logged(repositories, "slack.connected")
    assert connected.actor.id == ADMIN
    assert connected.target.id == SLACK_TEAM and connected.target.label == "Acme Slack"
    assert BOT_TOKEN not in json.dumps(dict(connected.after or {}))

    sign_in(slack_client, ADMIN)
    assert slack_client.delete(f"/api/workspaces/{WORKSPACE}/slack").status_code == 204
    [disconnected] = _logged(repositories, "slack.disconnected")
    assert disconnected.actor.id == ADMIN and disconnected.target.id == SLACK_TEAM


@pytest.mark.parametrize("caller", [MEMBER, GUEST])
def test_only_workspace_admins_manage_workspace_channels(
    slack_client: TestClient, installed: SlackInstallation, caller: str
) -> None:
    """Every workspace channel route and its picker refuse a member and a guest."""
    sign_in(slack_client, caller)
    assert slack_client.get(WORKSPACE_CHANNELS).status_code == 403
    assert slack_client.get(f"/api/workspaces/{WORKSPACE}/slack/channels").status_code == 403
    created = slack_client.post(WORKSPACE_CHANNELS, json={"slack_channel_id": "C0ENG", "events": ["issue_created"]})
    assert created.status_code == 403


def test_a_workspace_channel_is_added_changed_tested_and_removed(
    slack_client: TestClient, installed: SlackInstallation, repositories: Any, slack: FakeSlack
) -> None:
    """A workspace admin picks a channel and teams; team routes never see it, and each step is audited."""
    sign_in(slack_client, ADMIN)
    listed = slack_client.get(f"/api/workspaces/{WORKSPACE}/slack/channels")
    assert [row["id"] for row in listed.json()] == ["C0ENG", "C0OPS"]

    created = slack_client.post(
        WORKSPACE_CHANNELS,
        json={
            "slack_channel_id": "C0ENG",
            "slack_channel_name": "eng",
            "events": ["issue_created"],
            "team_ids": [TEAM, TEAM],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["scope"] == "workspace" and body["team_id"] == "" and body["team_ids"] == [TEAM]
    assert body["transport"] == "slack_app"
    channel_id = body["channel_id"]

    assert [row["channel_id"] for row in slack_client.get(WORKSPACE_CHANNELS).json()] == [channel_id]
    assert slack_client.get(CHANNELS_PATH).json() == []
    assert slack_client.delete(f"{CHANNELS_PATH}/{channel_id}").status_code == 404

    every = slack_client.patch(f"{WORKSPACE_CHANNELS}/{channel_id}", json={"team_ids": []})
    assert every.status_code == 200 and every.json()["team_ids"] == []

    tested = slack_client.post(f"{WORKSPACE_CHANNELS}/{channel_id}/test")
    assert tested.status_code == 200 and tested.json()["delivered"] is True
    posted = slack.last("chat.postMessage")
    assert posted["channel"] == "C0ENG"
    assert "every open team" in json.dumps(posted)

    assert slack_client.delete(f"{WORKSPACE_CHANNELS}/{channel_id}").status_code == 204
    assert slack_client.delete(f"{WORKSPACE_CHANNELS}/{channel_id}").status_code == 404

    [added] = _logged(repositories, "channel.created")
    [changed] = _logged(repositories, "channel.updated")
    [removed] = _logged(repositories, "channel.deleted")
    assert added.after is not None and added.after["scope"] == "workspace" and added.after["team_ids"] == [TEAM]
    assert changed.before == {"scope": "workspace", "team_ids": [TEAM]}
    assert changed.after == {"scope": "workspace", "team_ids": []}
    assert removed.actor.id == ADMIN


def test_a_team_channel_is_not_reachable_from_the_workspace_routes(
    slack_client: TestClient, installed: SlackInstallation, repositories: Any
) -> None:
    """A team's channel is a 404 on every workspace route."""
    destination = _slack_destination(repositories)
    sign_in(slack_client, ADMIN)
    assert slack_client.get(WORKSPACE_CHANNELS).json() == []
    path = f"{WORKSPACE_CHANNELS}/{destination.channel_id}"
    assert slack_client.patch(path, json={"label": "x"}).status_code == 404
    assert slack_client.post(f"{path}/test").status_code == 404
    assert slack_client.delete(path).status_code == 404


def test_a_workspace_channel_needs_an_app_and_teams_the_admin_can_read(
    slack_client: TestClient, workspace: str, repositories: Any, github_env: None
) -> None:
    """No install, a pasted webhook, an unknown team or a private team the admin is outside are each refused."""
    sign_in(slack_client, ADMIN)
    assert slack_client.get(f"/api/workspaces/{WORKSPACE}/slack/channels").status_code == 404
    refused = slack_client.post(WORKSPACE_CHANNELS, json={"slack_channel_id": "C0ENG", "events": ["issue_created"]})
    assert refused.status_code == 422 and "SLACK_NOT_INSTALLED" in refused.text
    webhook = {"url": "https://hooks.slack.com/services/T/B/x", "events": ["issue_created"]}
    assert slack_client.post(WORKSPACE_CHANNELS, json=webhook).status_code == 422

    install.bind(repositories, WORKSPACE, OWNER, _answer())
    unknown = {"slack_channel_id": "C0ENG", "events": ["issue_created"], "team_ids": ["01JB000000000000000000NOPE"]}
    missing = slack_client.post(WORKSPACE_CHANNELS, json=unknown)
    assert missing.status_code == 422 and "TEAM_NOT_FOUND" in missing.text

    repositories.memberships.set_team_private(WORKSPACE, OTHER_TEAM, True)
    hidden = {"slack_channel_id": "C0ENG", "events": ["issue_created"], "team_ids": [OTHER_TEAM]}
    private = slack_client.post(WORKSPACE_CHANNELS, json=hidden)
    assert private.status_code == 403 and "PRIVATE_TEAM" in private.text
    assert slack_client.get(WORKSPACE_CHANNELS).json() == []


def test_the_channel_tools_manage_workspace_channels_without_a_team(
    slack_client: TestClient, installed: SlackInstallation, repositories: Any
) -> None:
    """Leaving `team_id` out acts on the workspace's channels, held to workspace admin."""
    from tests.domains.integrations.test_mcp import tool
    from tests.domains.integrations.test_mcp_tools import answer, mint_for, refusal

    admin = mint_for(repositories, ADMIN, ("teams:read", "teams:write", "admin"))
    member = mint_for(repositories, MEMBER, ("teams:read", "teams:write"))
    arguments = {"slack_channel_id": "C0ENG", "slack_channel_name": "eng", "events": ["issue_created"]}

    created = answer(tool(slack_client, admin, "create_channel", {**arguments, "team_ids": ["ABC"]}))
    assert created["scope"] == "workspace" and created["team_ids"] == [TEAM]
    listed = answer(tool(slack_client, admin, "list_channels", {}))
    assert listed["scope"] == "workspace"
    assert [row["channel_id"] for row in listed["channels"]] == [created["channel_id"]]
    changed = answer(tool(slack_client, admin, "update_channel", {"channel_id": created["channel_id"], "team_ids": []}))
    assert changed["team_ids"] == []
    assert answer(tool(slack_client, admin, "list_channels", {"team_id": "ABC"}))["channels"] == []

    assert tool(slack_client, member, "list_channels", {}).json()["result"]["isError"] is True
    team_ids_on_team = {"team_id": "ABC", **arguments, "team_ids": ["ABC"]}
    assert "team_ids only applies" in refusal(tool(slack_client, admin, "create_channel", team_ids_on_team))
    deleted = answer(tool(slack_client, admin, "delete_channel", {"channel_id": created["channel_id"]}))
    assert deleted == {"deleted": created["channel_id"]}
