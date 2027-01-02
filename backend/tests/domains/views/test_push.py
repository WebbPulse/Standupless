"""Native push: registering a device, who gets an alert, and what the badge says.

No test reaches Apple. `sender_for` is replaced with a recorder, and the sender's own
request is tested on its own in `tests/common/test_push_senders.py`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from webbpulse.identity import DynamoRefreshTokenStore
from webbpulse.identity.flows import LoginRejected

from app.common import push as push_module
from app.common.core.config import settings
from app.common.db.dynamo.inbox import Notification, inbox_partition, instant
from app.common.db.dynamo.push_devices import MAX_DEVICES_PER_USER, device_id_for, device_partition
from app.common.push import SESSION_SETTLE, deliver_push, sync_push_badge, wants_push
from app.common.push_senders import PushMessage, PushOutcome
from app.common.session_audit import refresh_token_store
from app.common.sessions import SessionState, session_state
from app.domains.views.consumers.notify import handle_record
from tests.domains.helpers import MEMBER, OWNER, add_member, sign_in
from tests.domains.views.conftest import seed_issue
from tests.domains.views.push_sessions import end_session, identity_flows, start_session
from tests.domains.views.test_notify_email import assignment

TOKEN = "ab" * 32
OTHER_TOKEN = "cd" * 32


class RecordingSender:
    """Keeps each send, and answers whatever a test set."""

    def __init__(self) -> None:
        """Start empty, answering that each send worked."""
        self.sent: list[tuple[str, PushMessage]] = []
        self.outcome = PushOutcome.SENT

    def send(self, token: str, message: PushMessage) -> PushOutcome:
        """Record one message."""
        self.sent.append((token, message))
        return self.outcome


@pytest.fixture
def sender(monkeypatch: pytest.MonkeyPatch) -> RecordingSender:
    """Every message push would send, instead of sending it."""
    recording = RecordingSender()
    monkeypatch.setattr(push_module, "sender_for", lambda _platform: recording)
    return recording


@pytest.fixture(autouse=True)
def session_table(refresh_tokens: None) -> None:
    """Every test here reads sessions, so each one starts with the table they live in."""


def _register(
    repositories: Any, workspace: str, user_id: str = MEMBER, token: str = TOKEN, session_id: str | None = None
) -> str:
    """Register one device straight in, on a new session unless one is named, and answer the session."""
    session = start_session(user_id) if session_id is None else session_id
    repositories.inbox.push_devices.register(user_id, "ios", token, workspace, session)
    return session


def _devices_path(workspace: str) -> str:
    """The route a phone registers on."""
    return f"/api/workspaces/{workspace}/inbox/devices"


def _age_registration(repositories: Any, user_id: str, by: timedelta) -> None:
    """Move a person's registrations back in time."""
    store = repositories.inbox.push_devices
    for device in store.for_user(user_id):
        store._store(device.model_copy(update={"registered_at": device.registered_at - by}))


def _set_preferences(repositories: Any, user_id: str, **fields: Any) -> None:
    """Write fields onto a user's row, as the preferences route does."""
    repositories.users.update(user_id, **fields)


def _assign(issues_client: TestClient, repositories: Any, workspace: str) -> dict[str, Any]:
    """Assign an issue to the member through the notify consumer."""
    sign_in(issues_client, OWNER)
    issue: dict[str, Any] = seed_issue(issues_client, workspace, title="Ship push", assignee_id=MEMBER)
    handle_record(repositories, assignment(workspace, issue["id"]))
    return issue


def test_registering_keeps_each_workspace_on_one_device(client: TestClient, repositories: Any, workspace: str) -> None:
    """Opening the app again does not add a device, and the row names the token by hash only."""
    sign_in(client, MEMBER, sid=start_session(MEMBER))
    for _ in range(2):
        response = client.post(f"/api/workspaces/{workspace}/inbox/devices", json={"platform": "ios", "token": TOKEN})
        assert response.status_code == 204

    [device] = repositories.inbox.push_devices.for_user(MEMBER)
    assert device.device_id == device_id_for(TOKEN)
    assert TOKEN not in device.device_id
    assert device.workspace_ids == [workspace]


def test_a_token_that_is_not_one_is_refused(client: TestClient, workspace: str) -> None:
    """The route only stores what could be a provider token."""
    sign_in(client, MEMBER)
    response = client.post(f"/api/workspaces/{workspace}/inbox/devices", json={"platform": "ios", "token": "nope"})
    assert response.status_code == 422
    response = client.post(f"/api/workspaces/{workspace}/inbox/devices", json={"platform": "web", "token": TOKEN})
    assert response.status_code == 422


def test_a_phone_that_changes_hands_leaves_the_earlier_person(
    repositories: Any, workspace: str, sender: RecordingSender
) -> None:
    """A sign-out that never reached the server cannot leave one person's alerts on the next one's phone."""
    _register(repositories, workspace, MEMBER)
    _register(repositories, workspace, OWNER)

    assert repositories.inbox.push_devices.for_user(MEMBER) == []
    assert len(repositories.inbox.push_devices.for_user(OWNER)) == 1


def test_unregistering_only_touches_the_callers_devices(client: TestClient, repositories: Any, workspace: str) -> None:
    """Naming another person's token removes nothing, and naming your own removes it."""
    _register(repositories, workspace, OWNER)
    _register(repositories, workspace, MEMBER, OTHER_TOKEN)
    sign_in(client, MEMBER)

    path = f"/api/workspaces/{workspace}/inbox/devices/unregister"
    assert client.post(path, json={"token": TOKEN}).status_code == 204
    assert len(repositories.inbox.push_devices.for_user(OWNER)) == 1

    assert client.post(path, json={"token": OTHER_TOKEN}).status_code == 204
    assert repositories.inbox.push_devices.for_user(MEMBER) == []


def test_signing_out_zeroes_the_badge(
    client: TestClient, repositories: Any, workspace: str, sender: RecordingSender
) -> None:
    """The icon should not keep counting a person who has left the phone."""
    _register(repositories, workspace)
    sign_in(client, MEMBER)

    client.post(f"/api/workspaces/{workspace}/inbox/devices/unregister", json={"token": TOKEN})

    [(token, message)] = sender.sent
    assert token == TOKEN
    assert message.badge == 0


def test_the_oldest_device_gives_way_at_the_limit(repositories: Any, workspace: str) -> None:
    """A person's devices stay bounded, which also bounds what one notification sends."""
    tokens = [f"{index:064x}" for index in range(MAX_DEVICES_PER_USER + 1)]
    for token in tokens:
        _register(repositories, workspace, MEMBER, token)

    devices = repositories.inbox.push_devices.for_user(MEMBER)
    assert len(devices) == MAX_DEVICES_PER_USER
    assert device_id_for(tokens[0]) not in {device.device_id for device in devices}


def test_a_new_row_alerts_with_the_badge_and_the_issue(
    issues_client: TestClient, repositories: Any, workspace: str, statuses: Any, sender: RecordingSender
) -> None:
    """An assignment reaches the phone, counts in the badge and opens the issue when tapped."""
    _register(repositories, workspace)

    issue = _assign(issues_client, repositories, workspace)

    [(token, message)] = sender.sent
    assert token == TOKEN
    assert message.badge == 1
    assert message.alert is not None
    assert message.alert.path.endswith(f"/issues/{issue['key']}")
    assert message.alert.path.startswith("/w/")
    assert issue["key"] in message.alert.title


def test_nothing_is_sent_without_a_device(
    issues_client: TestClient, repositories: Any, workspace: str, statuses: Any, sender: RecordingSender
) -> None:
    """Someone who never installed the app costs a read and no send."""
    _assign(issues_client, repositories, workspace)
    assert sender.sent == []


def test_the_push_switch_leaves_the_badge_moving(
    issues_client: TestClient, repositories: Any, workspace: str, statuses: Any, sender: RecordingSender
) -> None:
    """Turning a kind's push off stops the alert, while the row it wrote still counts."""
    _register(repositories, workspace)
    _set_preferences(repositories, MEMBER, notification_preferences={"assigned": {"push": False}})

    _assign(issues_client, repositories, workspace)

    [(_, message)] = sender.sent
    assert message.alert is None
    assert message.badge == 1


def test_a_pause_holds_the_alert_but_not_the_badge(
    issues_client: TestClient, repositories: Any, workspace: str, statuses: Any, sender: RecordingSender
) -> None:
    """While notifications are paused nothing shows, and the icon still counts the row."""
    _register(repositories, workspace)
    until = datetime.now(timezone.utc) + timedelta(hours=2)
    _set_preferences(repositories, MEMBER, notifications_paused_until=until.isoformat())

    _assign(issues_client, repositories, workspace)

    [(_, message)] = sender.sent
    assert message.alert is None
    assert message.badge == 1


def test_a_finished_token_removes_its_device(
    issues_client: TestClient, repositories: Any, workspace: str, statuses: Any, sender: RecordingSender
) -> None:
    """When the provider says a token will never work, it does not get asked again."""
    _register(repositories, workspace)
    sender.outcome = PushOutcome.GONE

    _assign(issues_client, repositories, workspace)

    assert repositories.inbox.push_devices.for_user(MEMBER) == []


def test_a_sender_that_fails_never_fails_the_consumer(
    issues_client: TestClient, repositories: Any, workspace: str, statuses: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Push is best effort, so the inbox row survives any failure on the way out."""

    class Broken:
        """A sender that raises, which the real one should not."""

        def send(self, _token: str, _message: PushMessage) -> PushOutcome:
            """Fail."""
            raise RuntimeError("boom")

    monkeypatch.setattr(push_module, "sender_for", lambda _platform: Broken())
    _register(repositories, workspace)

    _assign(issues_client, repositories, workspace)

    assert repositories.inbox.unread_count(workspace, MEMBER) == 1


def test_no_sender_turns_push_off_cleanly(
    issues_client: TestClient, repositories: Any, workspace: str, statuses: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Credentials that are missing leave no sender, and the fan out carries on untouched."""
    monkeypatch.setattr(push_module, "sender_for", lambda _platform: None)
    _register(repositories, workspace)

    _assign(issues_client, repositories, workspace)

    assert repositories.inbox.unread_count(workspace, MEMBER) == 1
    assert len(repositories.inbox.push_devices.for_user(MEMBER)) == 1


def test_reading_the_inbox_clears_the_badge(
    client: TestClient,
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    statuses: Any,
    sender: RecordingSender,
) -> None:
    """Marking everything read sets the icon to zero on the person's phones, showing nothing."""
    _register(repositories, workspace)
    _assign(issues_client, repositories, workspace)
    sender.sent.clear()
    sign_in(client, MEMBER)

    response = client.post(f"/api/workspaces/{workspace}/inbox/read", json={"all": True})

    assert response.status_code == 200
    [(_, message)] = sender.sent
    assert message.badge == 0
    assert message.alert is None


def test_the_badge_counts_every_workspace_on_the_device(
    repositories: Any, workspace: str, sender: RecordingSender
) -> None:
    """A row from a workspace not yet opened on the phone joins the count, and stays in it."""
    _register(repositories, workspace)
    other = "01JB00000000000000000OTHER1"
    add_member(repositories, other, MEMBER, "member")
    moment = datetime.now(timezone.utc)
    row = Notification(
        ws_user=inbox_partition(other, MEMBER),
        notification_id="n1",
        workspace_id=other,
        kind="assigned",
        issue_id="i1",
        issue_key="ABC-1",
        issue_title="An issue",
        team_id="t1",
        actor_id=OWNER,
        actor_name="Olive Owner",
        recipient_id=MEMBER,
        created_at=moment,
        unread_at=instant(moment),
    )
    assert repositories.inbox.create(row)

    deliver_push(repositories, row)
    sync_push_badge(repositories, MEMBER)

    [(_, first), (_, second)] = sender.sent
    assert first.badge == 1
    assert second.badge == 1


def test_a_purge_takes_the_workspace_off_the_device(repositories: Any, workspace: str) -> None:
    """Leaving the only workspace on a phone removes the device, since nothing can reach it."""
    _register(repositories, workspace)

    repositories.inbox.delete_all(workspace, MEMBER)

    assert repositories.inbox.push_devices.for_user(MEMBER) == []


def test_a_revoked_session_hears_nothing_more(
    client: TestClient,
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    statuses: Any,
    sender: RecordingSender,
) -> None:
    """A phone signed out from elsewhere gets neither an alert nor a badge."""
    session = start_session(MEMBER)
    sign_in(client, MEMBER, sid=session)
    path = f"/api/workspaces/{workspace}/inbox/devices"
    assert client.post(path, json={"platform": "ios", "token": TOKEN}).status_code == 204
    sender.sent.clear()

    end_session(session)
    _assign(issues_client, repositories, workspace)

    assert sender.sent == []
    assert repositories.inbox.push_devices.for_user(MEMBER) == []


def test_an_expired_session_hears_nothing_more(
    issues_client: TestClient, repositories: Any, workspace: str, statuses: Any, sender: RecordingSender
) -> None:
    """A session nobody ended, but whose time ran out, stops the phone the same way."""
    _register(repositories, workspace, session_id=start_session(MEMBER, lifetime=timedelta(minutes=-1)))

    _assign(issues_client, repositories, workspace)

    assert sender.sent == []
    assert repositories.inbox.push_devices.for_user(MEMBER) == []


def test_only_the_phone_whose_session_ended_goes_quiet(
    issues_client: TestClient, repositories: Any, workspace: str, statuses: Any, sender: RecordingSender
) -> None:
    """Signing one phone out leaves the person's other phone hearing."""
    ended = _register(repositories, workspace)
    _register(repositories, workspace, token=OTHER_TOKEN)
    end_session(ended)

    _assign(issues_client, repositories, workspace)

    assert [token for token, _ in sender.sent] == [OTHER_TOKEN]


def test_a_badge_is_not_sent_to_an_ended_session(repositories: Any, workspace: str, sender: RecordingSender) -> None:
    """The count alone also stops, since it says something about the account."""
    end_session(_register(repositories, workspace))

    sync_push_badge(repositories, MEMBER)

    assert sender.sent == []


def test_a_registration_from_before_sessions_were_recorded_hears_nothing(
    repositories: Any, workspace: str, sender: RecordingSender
) -> None:
    """Nothing says whether its sign-in still stands, so it goes until the app opens again."""
    _register(repositories, workspace, session_id="")
    user = repositories.users.get(MEMBER)

    assert not wants_push(repositories, user, "assigned")
    sync_push_badge(repositories, MEMBER)

    assert sender.sent == []
    assert repositories.inbox.push_devices.for_user(MEMBER) == []


def test_a_session_that_cannot_be_read_sends_nothing_and_keeps_the_phone(
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    statuses: Any,
    sender: RecordingSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed read is not an answer, so the phone stays quiet and registered."""

    def unreadable(_user_id: str, _session_id: str) -> SessionState:
        """Fail as a denied or throttled read does."""
        raise RuntimeError("denied")

    _register(repositories, workspace)
    monkeypatch.setattr(push_module, "session_state", unreadable)

    _assign(issues_client, repositories, workspace)

    assert sender.sent == []
    assert len(repositories.inbox.push_devices.for_user(MEMBER)) == 1
    assert repositories.inbox.unread_count(workspace, MEMBER) == 1


def test_a_session_not_found_yet_is_skipped_then_removed(
    repositories: Any, workspace: str, sender: RecordingSender
) -> None:
    """A sign-in from a moment ago may not show yet, while one still missing later is over."""
    _register(repositories, workspace, session_id="not-there-yet")
    sync_push_badge(repositories, MEMBER)
    assert len(repositories.inbox.push_devices.for_user(MEMBER)) == 1

    _age_registration(repositories, MEMBER, SESSION_SETTLE * 2)
    sync_push_badge(repositories, MEMBER)

    assert repositories.inbox.push_devices.for_user(MEMBER) == []
    assert sender.sent == []


def test_another_persons_session_does_not_keep_a_phone_hearing(
    repositories: Any, workspace: str, sender: RecordingSender
) -> None:
    """A registration counts only on a session of the person it belongs to."""
    _register(repositories, workspace, session_id=start_session(OWNER))

    sync_push_badge(repositories, MEMBER)

    assert sender.sent == []


def test_a_disabled_account_hears_nothing(repositories: Any, workspace: str, sender: RecordingSender) -> None:
    """Disabling an account takes its phones off push at the next send."""
    _register(repositories, workspace)
    repositories.users.update(MEMBER, disabled=True)

    sync_push_badge(repositories, MEMBER)

    assert sender.sent == []
    assert repositories.inbox.push_devices.for_user(MEMBER) == []


def test_someone_suspended_from_a_workspace_hears_nothing_from_it(
    repositories: Any, workspace: str, sender: RecordingSender
) -> None:
    """Suspension ends at the workspace, so the phone stays registered for the others."""
    _register(repositories, workspace)
    moment = datetime.now(timezone.utc)
    row = Notification(
        ws_user=inbox_partition(workspace, MEMBER),
        notification_id="n1",
        workspace_id=workspace,
        kind="assigned",
        issue_id="i1",
        issue_key="ABC-1",
        issue_title="An issue",
        team_id="t1",
        actor_id=OWNER,
        actor_name="Olive Owner",
        recipient_id=MEMBER,
        created_at=moment,
        unread_at=instant(moment),
    )
    assert repositories.inbox.create(row)
    repositories.memberships.set_suspended(workspace, MEMBER, suspended_by=OWNER)

    deliver_push(repositories, row)
    assert sender.sent == []

    sync_push_badge(repositories, MEMBER)
    assert [message.badge for _, message in sender.sent] == [0]


@pytest.mark.parametrize("sign_out", ["one", "everywhere"])
def test_ending_a_session_removes_its_phone(repositories: Any, workspace: str, sign_out: str) -> None:
    """Sign-out, a remote revoke and a password change all end families through this store."""
    session = _register(repositories, workspace)
    _register(repositories, workspace, OWNER, OTHER_TOKEN)
    store = refresh_token_store(settings)

    if sign_out == "one":
        store.revoke_family(session)
    else:
        store.revoke_all_for_user(MEMBER)

    assert repositories.inbox.push_devices.for_user(MEMBER) == []
    assert len(repositories.inbox.push_devices.for_user(OWNER)) == 1


@pytest.mark.parametrize("ending", ["cookie", "access_token", "everywhere", "password_reset", "password_change"])
def test_every_way_a_session_ends_silences_its_phone(
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    sender: RecordingSender,
    monkeypatch: pytest.MonkeyPatch,
    ending: str,
) -> None:
    """Driven through the identity package, so a change in what it ends shows up here.

    A password change spares the session that made it, so the phone there keeps hearing.
    """
    flows = identity_flows(monkeypatch)
    phone = flows.sessions.start_family(MEMBER, device="mobile", ip="203.0.113.8")
    desktop = flows.sessions.start_family(MEMBER, device="desktop", ip="203.0.113.7")
    _register(repositories, workspace, session_id=phone.family_id)
    _register(repositories, workspace, token=OTHER_TOKEN, session_id=desktop.family_id)

    if ending == "cookie":
        flows.logout(phone.token, account=MEMBER, session_id=phone.family_id)
    elif ending == "access_token":
        flows.logout("", account=MEMBER, session_id=phone.family_id)
    elif ending == "everywhere":
        flows.logout_all(MEMBER, family_ids=[desktop.family_id], presented=desktop.token)
    elif ending == "password_reset":
        flows.sessions.sign_out_everywhere(MEMBER)
    else:
        flows.sessions.sign_out_everywhere(MEMBER, except_family_id=desktop.family_id)

    still_hearing = [] if ending in ("everywhere", "password_reset") else [OTHER_TOKEN]
    assert [device.token for device in repositories.inbox.push_devices.for_user(MEMBER)] == still_hearing
    _assign(issues_client, repositories, workspace)
    assert [token for token, _ in sender.sent] == still_hearing


def test_a_sign_out_that_could_not_finish_keeps_the_phone_until_it_does(
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    sender: RecordingSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 503 leaves the session alive, so its phone still hears, and trying again ends both."""
    flows = identity_flows(monkeypatch)
    phone = flows.sessions.start_family(MEMBER, device="mobile", ip="203.0.113.8")
    _register(repositories, workspace, session_id=phone.family_id)

    def refuse(_store: DynamoRefreshTokenStore, _items: object) -> int:
        """Fail as the table does when it cannot be written."""
        raise RuntimeError("the table cannot be written")

    with monkeypatch.context() as broken:
        broken.setattr(DynamoRefreshTokenStore, "_revoke", refuse)
        with pytest.raises(LoginRejected) as unfinished:
            flows.logout(phone.token, account=MEMBER, session_id=phone.family_id)

    assert unfinished.value.status_code == 503
    assert session_state(MEMBER, phone.family_id) is SessionState.LIVE
    _assign(issues_client, repositories, workspace)
    assert [token for token, _ in sender.sent] == [TOKEN]

    flows.logout(phone.token, account=MEMBER, session_id=phone.family_id)

    assert repositories.inbox.push_devices.for_user(MEMBER) == []


def test_ending_an_earlier_session_keeps_a_phone_signed_in_again(repositories: Any, workspace: str) -> None:
    """The phone belongs to the session that registered it last."""
    earlier = _register(repositories, workspace)
    _register(repositories, workspace)

    refresh_token_store(settings).revoke_family(earlier)

    assert len(repositories.inbox.push_devices.for_user(MEMBER)) == 1


def test_a_send_under_way_does_not_bring_a_removed_phone_back(repositories: Any, workspace: str) -> None:
    """A device read before its session ended is not written back afterwards."""
    session = _register(repositories, workspace)
    store = repositories.inbox.push_devices
    [read_earlier] = store.for_user(MEMBER)
    store.remove_for_session(MEMBER, session)

    store.add_workspace(read_earlier, "01JB00000000000000000OTHER1")

    assert store.for_user(MEMBER) == []


def test_an_ended_session_cannot_register_or_take_a_phone_back(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """An access token outlives its session by minutes, which must not undo the sign-out."""
    session = start_session(MEMBER)
    end_session(session)
    _register(repositories, workspace, OWNER)
    sign_in(client, MEMBER, sid=session)

    response = client.post(_devices_path(workspace), json={"platform": "ios", "token": TOKEN})

    assert response.status_code == 403
    assert repositories.inbox.push_devices.for_user(MEMBER) == []
    assert len(repositories.inbox.push_devices.for_user(OWNER)) == 1


@pytest.mark.parametrize("claims", [{}, {"sid": "a-session", "actor": "api_key", "scope": "admin read write"}])
def test_a_credential_that_is_not_a_sign_in_cannot_register(
    client: TestClient, repositories: Any, workspace: str, claims: dict[str, str]
) -> None:
    """A key has no session to end, so nothing could ever stop the phone it registered."""
    sign_in(client, MEMBER, **claims)

    response = client.post(_devices_path(workspace), json={"platform": "ios", "token": TOKEN})

    assert response.status_code == 403
    assert repositories.inbox.push_devices.for_user(MEMBER) == []


def test_a_phone_row_reads_back_with_a_field_this_code_does_not_know(repositories: Any, workspace: str) -> None:
    """A release can be reverted, so older code has to read the rows newer code wrote."""
    _register(repositories, workspace)
    store = repositories.inbox.push_devices
    [device] = store.for_user(MEMBER)
    key = {"ws_user": device_partition(MEMBER), "notification_id": device.device_id}
    store._repository.put({**store._repository.get(key), "written_later": "a value"})

    assert store.for_user(MEMBER) == [device]
