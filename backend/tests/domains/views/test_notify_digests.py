"""Notification email digests and the per event recipient cap.

The inbox row is written at once and the email is held, so these tests drive the
consumer and then the flush with a clock past the window, which is what the
minute schedule does in a deployed stack.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient
from webbpulse.identity.email import RecordingEmailSender

from app.common.core.config import settings
from app.common.db.dynamo.leased_markers import CLAIM_LEASE, MAX_ATTEMPTS, RETRY_DELAYS
from app.common.db.dynamo.notify_digests import DIGEST_WINDOW, DigestEntry, window_start
from app.common.email import reset_email_sender
from app.common.stream_deadline import Deadline
from app.domains.views.consumers import digest as digest_module
from app.domains.views.consumers import notify as notify_module
from app.domains.views.consumers.digest import FLUSH_GRACE, NOTIFY_DIGEST_SOURCE, flush_due, flush_window
from app.domains.views.consumers.notify import MAX_RECIPIENTS_PER_EVENT, cap_recipients, handle_record
from app.domains.views.email import DIGEST_LINE_LIMIT, render_digest
from tests.domains.helpers import ADMIN, MEMBER, OWNER, sign_in
from tests.domains.views.conftest import TEAM, seed_issue
from tests.domains.views.test_notify_consumer import COMMENTS_ARN, _image, _record, flush_digests, inbox_of
from tests.domains.views.test_notify_email import assignment
from tests.domains.views.test_notify_subscribers import comment_record, status_record


@pytest.fixture
def recorder() -> Iterator[RecordingEmailSender]:
    """A recording sender installed as the process-wide one for one test."""
    sender = RecordingEmailSender()
    reset_email_sender(sender)
    yield sender
    reset_email_sender(None)


def _entry(number: int, **fields: Any) -> DigestEntry:
    """One held notification about issue `ENG-<number>`, stamped a second apart."""
    values: dict[str, Any] = {
        "workspace_id": "W1",
        "recipient_id": MEMBER,
        "notification_id": f"N{number:04d}",
        "kind": "commented",
        "team_id": TEAM,
        "actor_name": "Ada",
        "issue_id": f"I{number}",
        "issue_key": f"ENG-{number}",
        "issue_title": f"Issue {number}",
        "created_at": datetime(2026, 9, 28, 12, 0, tzinfo=timezone.utc) + timedelta(seconds=number),
    }
    values.update(fields)
    return DigestEntry(**values)


def _hold_at_window_start(repositories: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin every digest add to the opening second of the current window, so a burst never straddles two."""
    store = repositories.inbox.digests
    add = store.add
    moment = datetime.fromtimestamp(window_start(datetime.now(timezone.utc)), timezone.utc)
    monkeypatch.setattr(store, "add", lambda entry, now=None, **options: add(entry, now=moment, **options))


def test_a_burst_on_one_issue_becomes_one_email(
    issues_client: TestClient,
    workspace: str,
    repositories: Any,
    statuses: Any,
    recorder: RecordingEmailSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An assignment, a comment and a status change in one window mail the assignee once."""
    _hold_at_window_start(repositories, monkeypatch)
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Busy", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))
    handle_record(repositories, comment_record(repositories, workspace, issue["id"], OWNER, "01C000000000000000000009"))
    handle_record(repositories, status_record(workspace, issue["id"], OWNER, assignee=MEMBER))

    assert len(inbox_of(repositories, workspace, MEMBER)) == 3
    assert recorder.sent == []

    summary = flush_digests(repositories)

    assert (summary.windows, summary.sent) == (1, 1)
    [message] = recorder.sent
    assert message.to == "member@example.com"
    assert message.subject == f"[{issue['key']}] Busy"
    assert "You have 3 new notifications." in message.text
    assert "commented" in message.text
    assert message.tags == {"purpose": "notification", "kind": "digest"}


def test_a_digest_is_drawn_in_the_workspace_accent(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """A workspace accent replaces the brand orange, lightened for the dark card as the app derives it."""
    from app.common.email.brand import BRAND_ACCENT, BRAND_ACCENT_DARK, email_brand

    repositories.workspaces.set_accent_color(workspace, "#1d4ed8")
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Blue", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))
    flush_digests(repositories)

    [message] = recorder.sent
    assert f'bgcolor="{email_brand("#1d4ed8").dark_accent}"' in message.html
    assert BRAND_ACCENT not in message.html
    assert BRAND_ACCENT_DARK not in message.html


def test_a_digest_without_an_accent_keeps_the_brand_orange(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """No accent on the workspace means the default Standupless orange, in its dark-theme shade."""
    from app.common.email.brand import BRAND_ACCENT_DARK

    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Orange", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))
    flush_digests(repositories)

    [message] = recorder.sent
    assert f'bgcolor="{BRAND_ACCENT_DARK}"' in message.html


def test_activity_on_two_issues_is_listed_under_each(
    issues_client: TestClient,
    workspace: str,
    repositories: Any,
    statuses: Any,
    recorder: RecordingEmailSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A window across issues gets a summary subject and a section per issue."""
    _hold_at_window_start(repositories, monkeypatch)
    sign_in(issues_client, OWNER)
    first = seed_issue(issues_client, workspace, title="First", assignee_id=MEMBER)
    second = seed_issue(issues_client, workspace, title="Second", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, first["id"]))
    handle_record(repositories, assignment(workspace, second["id"]))
    flush_digests(repositories)

    [message] = recorder.sent
    assert message.subject == f"2 new notifications in {settings.PROJECT_NAME}"
    assert f"{first['key']} First" in message.text
    assert f"{second['key']} Second" in message.text


def test_an_open_window_is_not_flushed(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """Nothing goes out until the window has closed and the grace has passed."""
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Waiting", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))
    summary = flush_due(repositories, now=datetime.now(timezone.utc))

    assert summary.windows == 0
    assert recorder.sent == []


def test_email_turned_off_during_the_window_is_honoured(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """The preference is read again at flush time, and the held entries are dropped."""
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Muted later", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))
    repositories.users.update(MEMBER, email_notifications=False)
    summary = flush_digests(repositories)

    assert (summary.windows, summary.sent, summary.skipped) == (1, 0, 1)
    assert recorder.sent == []
    assert flush_digests(repositories).windows == 0


def test_losing_the_team_during_the_window_drops_its_lines(
    issues_client: TestClient,
    workspace: str,
    repositories: Any,
    statuses: Any,
    recorder: RecordingEmailSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Visibility is checked again at flush time, so a removed member hears nothing more."""
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Private now", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))
    monkeypatch.setattr(notify_module, "can_receive", lambda *args, **kwargs: False)
    flush_digests(repositories)

    assert recorder.sent == []


def test_a_claimed_window_is_mailed_once(repositories: Any, workspace: str, recorder: RecordingEmailSender) -> None:
    """Two overlapping flushes race on the claim, and only one sends."""
    store = repositories.inbox.digests
    store.add(_entry(1, workspace_id=workspace), now=datetime.now(timezone.utc) - timedelta(hours=1))
    [due] = store.due(datetime.now(timezone.utc), limit=10)

    assert store.claim(due) is True
    assert store.claim(due) is False
    assert flush_window(repositories, due) is False
    assert recorder.sent == []


def test_a_late_entry_in_a_flushed_window_is_mailed_alone(
    repositories: Any, workspace: str, recorder: RecordingEmailSender
) -> None:
    """Clearing after the send means a straggler re-opens the window with only itself."""
    store = repositories.inbox.digests
    moment = datetime.now(timezone.utc) - timedelta(hours=1)
    store.add(_entry(1, workspace_id=workspace), now=moment)
    store.add(_entry(2, workspace_id=workspace), now=moment)
    flush_digests(repositories)
    store.add(_entry(3, workspace_id=workspace), now=moment)
    flush_digests(repositories)

    assert [message.subject for message in recorder.sent] == [
        f"2 new notifications in {settings.PROJECT_NAME}",
        "[ENG-3] Issue 3",
    ]


def _break(*args: Any, **kwargs: Any) -> Any:
    """Stand in for a step that fails."""
    raise RuntimeError("step failed")


def _retry_times(now: datetime) -> list[datetime]:
    """The moment of every try a window failing from `now` on gets, each just after the last lease ends."""
    moments = [now]
    for wait in (CLAIM_LEASE, *RETRY_DELAYS, CLAIM_LEASE):
        moments.append(moments[-1] + wait + timedelta(seconds=1))
    return moments


def test_a_failed_compose_is_retried_after_a_growing_wait(
    repositories: Any, workspace: str, recorder: RecordingEmailSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure before the send keeps the entries, and each retry waits longer than the last."""
    now = datetime.now(timezone.utc)
    repositories.inbox.digests.add(_entry(1, workspace_id=workspace), now=now - timedelta(hours=1))
    second = now + CLAIM_LEASE + timedelta(seconds=1)
    with monkeypatch.context() as patch:
        patch.setattr(digest_module, "render_digest", _break)
        assert flush_due(repositories, now).failed == 1
        assert flush_due(repositories, now + timedelta(minutes=1)).windows == 0
        assert flush_due(repositories, second).failed == 1

    assert flush_due(repositories, second + CLAIM_LEASE).windows == 0
    assert flush_due(repositories, second + RETRY_DELAYS[0] + timedelta(seconds=1)).sent == 1
    assert [message.subject for message in recorder.sent] == ["[ENG-1] Issue 1"]


def test_a_slow_flush_keeps_its_window_until_lambda_would_kill_it(
    repositories: Any, workspace: str, recorder: RecordingEmailSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tick that starts as a slow flush nears the worker's 150 second timeout mails nothing itself."""
    now = datetime.now(timezone.utc)
    repositories.inbox.digests.add(_entry(1, workspace_id=workspace), now=now - timedelta(hours=1))
    render = digest_module.render_digest
    overlapping: list[int] = []

    def slow(*args: Any, **kwargs: Any) -> Any:
        """Run another tick 150 seconds into the flush before rendering."""
        if not overlapping:
            overlapping.append(-1)
            overlapping[0] = flush_due(repositories, now + timedelta(seconds=150)).windows
        return render(*args, **kwargs)

    monkeypatch.setattr(digest_module, "render_digest", slow)

    assert flush_due(repositories, now).sent == 1
    assert overlapping == [0]
    assert len(recorder.sent) == 1


@pytest.mark.parametrize("step", ["clear", "finish"])
@pytest.mark.parametrize("held", [False, True])
def test_a_cleanup_that_keeps_failing_never_mails_twice(
    repositories: Any,
    workspace: str,
    recorder: RecordingEmailSender,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
    held: bool,
) -> None:
    """Once sent, a window is only cleaned up by its retries, while an entry that joins late still goes."""
    store = repositories.inbox.digests
    now = datetime.now(timezone.utc)
    opened = now if held else now - timedelta(hours=1)
    add = store.hold if held else store.add
    add(_entry(1, workspace_id=workspace), now=opened)
    times = _retry_times(now)
    with monkeypatch.context() as patch:
        patch.setattr(store, step, _break)
        for moment in times[:3]:
            flush_due(repositories, moment)
    assert [message.subject for message in recorder.sent] == ["[ENG-1] Issue 1"]

    add(_entry(2, workspace_id=workspace), now=opened)
    flush_due(repositories, times[3])
    flush_due(repositories, times[4])

    assert [message.subject for message in recorder.sent] == ["[ENG-1] Issue 1", "[ENG-2] Issue 2"]
    assert flush_due(repositories, times[5]).windows == 0


def test_a_receipt_that_cannot_be_written_still_lets_the_window_be_cleared(
    repositories: Any, workspace: str, recorder: RecordingEmailSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cleanup alone is enough to keep a sent window from going again."""
    now = datetime.now(timezone.utc)
    store = repositories.inbox.digests
    store.add(_entry(1, workspace_id=workspace), now=now - timedelta(hours=1))
    monkeypatch.setattr(store, "_write_receipt", _break)

    assert flush_due(repositories, now).sent == 1
    assert flush_due(repositories, _retry_times(now)[1]).windows == 0
    assert len(recorder.sent) == 1


def test_a_full_batch_of_failing_windows_does_not_hold_up_a_healthy_one(
    repositories: Any, workspace: str, recorder: RecordingEmailSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows waiting to be retried are passed over, so the next flush reaches the one behind them."""
    now = datetime.now(timezone.utc)
    store = repositories.inbox.digests
    monkeypatch.setattr(digest_module, "FLUSH_BATCH", 3)
    for number in range(3):
        store.add(_entry(number, workspace_id=f"broken-{number}"), now=now - timedelta(hours=2))
    store.add(_entry(9, workspace_id=workspace), now=now - timedelta(hours=1))
    compose = digest_module._compose

    def compose_unless_broken(repos: Any, workspace_id: str, *args: Any) -> Any:
        """Fail for every workspace but the healthy one."""
        return compose(repos, workspace_id, *args) if workspace_id == workspace else _break()

    monkeypatch.setattr(digest_module, "_compose", compose_unless_broken)

    assert flush_due(repositories, now).failed == 3
    assert flush_due(repositories, now + timedelta(minutes=1)).sent == 1
    assert [message.subject for message in recorder.sent] == ["[ENG-9] Issue 9"]


@pytest.mark.parametrize("held", [False, True])
@pytest.mark.parametrize("killed", [False, True])
def test_a_window_out_of_attempts_is_set_aside(
    repositories: Any,
    workspace: str,
    recorder: RecordingEmailSender,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    killed: bool,
    held: bool,
) -> None:
    """Failed and killed tries both count, the last logs an error without the recipient, and nothing more runs."""
    now = datetime.now(timezone.utc)
    store = repositories.inbox.digests
    opened = now if held else now - timedelta(hours=1)
    add = store.hold if held else store.add
    add(_entry(1, workspace_id=workspace), now=opened)
    times = _retry_times(now)
    tries: list[datetime] = []
    with monkeypatch.context() as patch:
        for moment in times[:MAX_ATTEMPTS]:

            def fail(*args: Any, at: datetime = moment, **kwargs: Any) -> Any:
                """Record the try, then fail or be killed."""
                tries.append(at)
                raise Killed if killed else RuntimeError("compose failed")

            patch.setattr(digest_module, "_compose", fail)
            if killed:
                with pytest.raises(Killed):
                    flush_due(repositories, moment)
            else:
                flush_due(repositories, moment)
    assert tries == times[:MAX_ATTEMPTS]

    with caplog.at_level(logging.ERROR):
        flush_due(repositories, times[MAX_ATTEMPTS])
    [record] = [item for item in caplog.records if getattr(item, "event", "") == "views.notify.digest_set_aside"]
    assert getattr(record, "workspace_id") == workspace
    assert "@" not in caplog.text
    assert MEMBER not in str(record.__dict__)
    assert recorder.sent == []
    assert flush_due(repositories, times[MAX_ATTEMPTS] + timedelta(hours=3)).windows == 0
    assert store.held(times[MAX_ATTEMPTS] + timedelta(hours=3)) == []

    add(_entry(2, workspace_id=workspace), now=opened)
    assert flush_due(repositories, times[MAX_ATTEMPTS]).sent == 1
    assert [message.subject for message in recorder.sent] == [f"2 new notifications in {settings.PROJECT_NAME}"]


def test_a_marker_written_before_claims_were_counted_is_mailed(
    repositories: Any, workspace: str, recorder: RecordingEmailSender
) -> None:
    """A marker with none of the claim attributes, as the last release wrote them, flushes as usual."""
    now = datetime.now(timezone.utc)
    store = repositories.inbox.digests
    store.add(_entry(1, workspace_id=workspace), now=now - timedelta(hours=1))
    [due] = store.due(now, limit=10)
    key = {"ws_user": store._due_partition, "notification_id": due.marker}
    marker = store._repository.get(key, consistent=True)
    added = {"attempts", "claimed_until", "claim_token", "reopened"}
    store._repository.put({name: value for name, value in marker.items() if name not in added})

    assert flush_due(repositories, now).sent == 1
    assert flush_due(repositories, now).windows == 0
    assert len(recorder.sent) == 1


class Killed(BaseException):
    """Stands in for Lambda ending the process, which no `except Exception` cleanup sees."""


def _kill(*args: Any, **kwargs: Any) -> Any:
    """Stand in for a step the function timeout interrupts."""
    raise Killed


def test_a_window_whose_flush_was_killed_is_mailed_once_the_claim_runs_out(
    repositories: Any, workspace: str, recorder: RecordingEmailSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kill between the claim and the send leaves the window, held only until the lease ends."""
    now = datetime.now(timezone.utc)
    repositories.inbox.digests.add(_entry(1, workspace_id=workspace), now=now - timedelta(hours=1))
    with monkeypatch.context() as patch:
        patch.setattr(digest_module, "_send", _kill)
        with pytest.raises(Killed):
            flush_due(repositories, now)

    assert flush_due(repositories, now + timedelta(minutes=1)).windows == 0
    assert recorder.sent == []

    late = now + CLAIM_LEASE + timedelta(seconds=5)
    assert flush_due(repositories, late).sent == 1
    assert flush_due(repositories, late).windows == 0
    assert [message.subject for message in recorder.sent] == ["[ENG-1] Issue 1"]


def test_a_killed_flush_of_held_emails_keeps_them(
    repositories: Any, workspace: str, recorder: RecordingEmailSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The held window of a person who resumed survives a killed flush the same way."""
    store = repositories.inbox.digests
    now = datetime.now(timezone.utc)
    store.hold(_entry(1, workspace_id=workspace), now=now)
    with monkeypatch.context() as patch:
        patch.setattr(digest_module, "_send", _kill)
        with pytest.raises(Killed):
            flush_due(repositories, now)

    late = now + CLAIM_LEASE + timedelta(seconds=5)
    assert flush_due(repositories, late).sent == 1
    assert store.held(late) == []


def test_an_entry_arriving_during_a_flush_is_mailed_by_the_next(
    repositories: Any, workspace: str, recorder: RecordingEmailSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry written after the flush read the window keeps the marker, and goes out alone."""
    store = repositories.inbox.digests
    now = datetime.now(timezone.utc)
    opened = now - timedelta(hours=1)
    store.add(_entry(1, workspace_id=workspace), now=opened)
    send = digest_module._send

    def send_while_another_arrives(message: Any) -> bool:
        """Write a second entry into the window just before its email goes."""
        store.add(_entry(2, workspace_id=workspace), now=opened)
        return send(message)

    with monkeypatch.context() as patch:
        patch.setattr(digest_module, "_send", send_while_another_arrives)
        flush_due(repositories, now)
    flush_due(repositories, now)

    assert [message.subject for message in recorder.sent] == ["[ENG-1] Issue 1", "[ENG-2] Issue 2"]
    assert flush_due(repositories, now).windows == 0


def test_a_flush_out_of_time_leaves_the_windows_for_the_next(
    repositories: Any, workspace: str, recorder: RecordingEmailSender
) -> None:
    """A window is never started once the deadline has passed, and stays unclaimed."""
    now = datetime.now(timezone.utc)
    repositories.inbox.digests.add(_entry(1, workspace_id=workspace), now=now - timedelta(hours=1))

    assert flush_due(repositories, now, deadline=Deadline(0)).deferred == 1
    assert recorder.sent == []
    assert flush_due(repositories, now).sent == 1


def test_immediate_email_sends_each_notification_at_once(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """A person on immediate email gets one email per notification, and nothing is left for the flush."""
    repositories.users.update(MEMBER, email_format="immediate")
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Right now", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))
    handle_record(repositories, comment_record(repositories, workspace, issue["id"], OWNER, "01C000000000000000000009"))

    assert len(recorder.sent) == 2
    assert all(message.to == "member@example.com" for message in recorder.sent)
    assert all(message.subject == f"[{issue['key']}] Right now" for message in recorder.sent)
    assert flush_digests(repositories).windows == 0
    assert len(recorder.sent) == 2


def test_immediate_email_still_honours_the_kind_switch(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """Immediate changes when an email goes, never whether a kind switched off is mailed."""
    repositories.users.update(MEMBER, email_format="immediate", notification_preferences={"assigned": {"email": False}})
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Quiet", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))

    assert len(inbox_of(repositories, workspace, MEMBER)) == 1
    assert recorder.sent == []


def test_a_digest_holds_the_email_by_default(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """The default format sends nothing until the window is flushed."""
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Later", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))
    assert recorder.sent == []

    assert flush_digests(repositories).sent == 1
    assert len(recorder.sent) == 1


def test_a_notification_read_before_the_flush_is_not_mailed(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """Reading the only notification in the inbox leaves the window with nothing to send."""
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Seen", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))
    [row] = inbox_of(repositories, workspace, MEMBER)
    repositories.inbox.mark_read(workspace, MEMBER, [row["notification_id"]])
    summary = flush_digests(repositories)

    assert (summary.windows, summary.sent, summary.skipped) == (1, 0, 1)
    assert recorder.sent == []


def test_only_the_unread_part_of_a_window_is_mailed(
    issues_client: TestClient,
    workspace: str,
    repositories: Any,
    statuses: Any,
    recorder: RecordingEmailSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A read notification and a deleted one drop out, and the one left goes as its own email."""
    _hold_at_window_start(repositories, monkeypatch)
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Partly seen", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))
    handle_record(repositories, comment_record(repositories, workspace, issue["id"], OWNER, "01C000000000000000000009"))
    handle_record(repositories, status_record(workspace, issue["id"], OWNER, assignee=MEMBER))
    rows = {row["kind"]: row["notification_id"] for row in inbox_of(repositories, workspace, MEMBER)}
    repositories.inbox.mark_read(workspace, MEMBER, [rows["assigned"]])
    repositories.inbox.delete(workspace, MEMBER, rows["commented"])

    assert flush_digests(repositories).sent == 1
    [message] = recorder.sent
    assert "You have" not in message.text
    assert "commented" not in message.text


def test_a_notification_stored_read_is_still_mailed(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """With the inbox off the row is written read, which is not the person having read it."""
    repositories.users.update(MEMBER, notification_preferences={"assigned": {"in_app": False}})
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Email only", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))

    assert flush_digests(repositories).sent == 1


def test_an_urgent_issue_is_mailed_on_the_next_flush(
    issues_client: TestClient,
    workspace: str,
    repositories: Any,
    statuses: Any,
    recorder: RecordingEmailSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An urgent issue makes the open window due at once, and the window's own close sends nothing more."""
    _hold_at_window_start(repositories, monkeypatch)
    opened = datetime.fromtimestamp(window_start(datetime.now(timezone.utc)), timezone.utc)
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="On fire", assignee_id=MEMBER, priority="urgent")

    handle_record(repositories, assignment(workspace, issue["id"]))
    summary = flush_due(repositories, now=opened + FLUSH_GRACE + timedelta(seconds=1))

    assert (summary.windows, summary.sent) == (1, 1)
    assert [message.subject for message in recorder.sent] == [f"[{issue['key']}] On fire"]

    later = flush_due(repositories, now=opened + DIGEST_WINDOW + FLUSH_GRACE + timedelta(seconds=1))
    assert (later.windows, later.sent) == (1, 0)
    assert len(recorder.sent) == 1


def test_an_ordinary_issue_waits_for_the_window(
    issues_client: TestClient,
    workspace: str,
    repositories: Any,
    statuses: Any,
    recorder: RecordingEmailSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without urgency the same early flush finds nothing due."""
    _hold_at_window_start(repositories, monkeypatch)
    opened = datetime.fromtimestamp(window_start(datetime.now(timezone.utc)), timezone.utc)
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Calm", assignee_id=MEMBER, priority="high")

    handle_record(repositories, assignment(workspace, issue["id"]))

    assert flush_due(repositories, now=opened + FLUSH_GRACE + timedelta(seconds=1)).windows == 0
    assert recorder.sent == []


def test_windows_are_fixed_five_minute_buckets() -> None:
    """Two moments in one bucket share a window and the next bucket starts a new one."""
    start = datetime(2026, 9, 28, 12, 0, tzinfo=timezone.utc)

    assert window_start(start) == window_start(start + timedelta(minutes=4, seconds=59))
    assert window_start(start + DIGEST_WINDOW) == window_start(start) + int(DIGEST_WINDOW.total_seconds())


def test_the_schedule_record_runs_the_flush(repositories: Any, workspace: str, recorder: RecordingEmailSender) -> None:
    """The synthetic record carries no stream ARN and is routed to the flush first."""
    repositories.inbox.digests.add(
        _entry(1, workspace_id=workspace), now=datetime.now(timezone.utc) - timedelta(hours=1)
    )

    handle_record(repositories, {"eventSource": NOTIFY_DIGEST_SOURCE, "eventName": "FLUSH", "eventID": "x"})

    assert [message.subject for message in recorder.sent] == ["[ENG-1] Issue 1"]


def test_the_cap_keeps_the_first_recipients_and_logs_the_rest(caplog: pytest.LogCaptureFixture) -> None:
    """An audience past the cap is cut in order and the overflow is counted in the log."""
    audience = [f"U{number:03d}" for number in range(MAX_RECIPIENTS_PER_EVENT + 5)]

    with caplog.at_level(logging.WARNING):
        kept = cap_recipients(audience, workspace_id="W1", source="issue#I1")

    assert kept == audience[:MAX_RECIPIENTS_PER_EVENT]
    [entry] = [record for record in caplog.records if getattr(record, "event", "") == "views.notify.recipients_capped"]
    assert getattr(entry, "dropped") == 5
    assert cap_recipients(audience[:3], workspace_id="W1", source="issue#I1") == audience[:3]


def test_direct_recipients_come_before_the_cap(
    issues_client: TestClient,
    workspace: str,
    repositories: Any,
    statuses: Any,
    recorder: RecordingEmailSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With room for one, the mentioned member is kept over the assignee and gets both channels."""
    monkeypatch.setattr(notify_module, "MAX_RECIPIENTS_PER_EVENT", 1)
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Crowded", assignee_id=MEMBER)

    handle_record(
        repositories,
        _record(
            COMMENTS_ARN,
            "INSERT",
            new=_image(
                workspace_id=workspace,
                issue_id=issue["id"],
                comment_id="01C000000000000000000007",
                author_id=OWNER,
                mentions=[ADMIN],
            ),
        ),
    )
    flush_digests(repositories)

    assert [row["kind"] for row in inbox_of(repositories, workspace, ADMIN)] == ["mentioned"]
    assert inbox_of(repositories, workspace, MEMBER) == []
    assert [message.to for message in recorder.sent] == ["admin@example.com"]


def test_a_digest_escapes_what_members_wrote() -> None:
    """Titles and excerpts are member input, so the HTML part escapes them."""
    entries = [
        _entry(1, issue_title="<script>x</script>", excerpt="a <b>bold</b> claim"),
        _entry(2, issue_title="<script>x</script>", issue_id="I1", issue_key="ENG-1"),
    ]

    message = render_digest(entries, to="member@example.com", workspace_slug="acme")

    assert "<script>" not in (message.html or "")
    assert "&lt;script&gt;" in (message.html or "")
    assert "&lt;b&gt;bold&lt;/b&gt;" in (message.html or "")


def test_a_long_digest_points_at_the_inbox() -> None:
    """Past the line limit the email stops listing and counts the rest."""
    entries = [_entry(number) for number in range(DIGEST_LINE_LIMIT + 7)]

    message = render_digest(entries, to="member@example.com", workspace_slug="acme")

    assert f"You have {DIGEST_LINE_LIMIT + 7} new notifications." in message.text
    assert "And 7 more in your inbox." in message.text
    assert f"ENG-{DIGEST_LINE_LIMIT + 6} " not in message.text


def test_a_project_update_line_names_the_health() -> None:
    """A project update in a mixed window says who posted and how the project stands."""
    entries = [
        _entry(1),
        _entry(2, kind="project_update", project_id="P1", project_name="Launch", health="at_risk", issue_id=""),
    ]

    message = render_digest(entries, to="member@example.com", workspace_slug="acme")

    assert "Project: Launch" in message.text
    assert "Ada posted a project update." in message.text


def _pause(repositories: Any, user_id: str, until: datetime | None) -> None:
    """Store a pause on one person the way the preferences route does."""
    repositories.users.update(user_id, notifications_paused_until=until.isoformat() if until else None)


def test_a_paused_person_still_gets_the_inbox_row_but_no_email(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """While paused the inbox fills and every flush leaves the email held."""
    _pause(repositories, MEMBER, datetime.now(timezone.utc) + timedelta(days=1))
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Quiet please", assignee_id=MEMBER)

    handle_record(repositories, assignment(workspace, issue["id"]))
    handle_record(repositories, comment_record(repositories, workspace, issue["id"], OWNER, "01C000000000000000000009"))

    assert len(inbox_of(repositories, workspace, MEMBER)) == 2
    assert flush_digests(repositories).windows == 0
    assert recorder.sent == []


def test_resuming_sends_the_held_emails_as_one_digest(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """Clearing the pause early releases everything held in one message, and only once."""
    _pause(repositories, MEMBER, datetime.now(timezone.utc) + timedelta(days=1))
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Back now", assignee_id=MEMBER)
    handle_record(repositories, assignment(workspace, issue["id"]))
    handle_record(repositories, comment_record(repositories, workspace, issue["id"], OWNER, "01C000000000000000000009"))
    flush_digests(repositories)

    _pause(repositories, MEMBER, None)
    summary = flush_digests(repositories)

    assert (summary.windows, summary.sent) == (1, 1)
    [message] = recorder.sent
    assert "You have 2 new notifications." in message.text
    assert flush_digests(repositories).windows == 0


def test_a_pause_that_runs_out_releases_on_the_next_flush(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """Nobody has to resume by hand: the flush after the pause's end sends the digest."""
    until = datetime.now(timezone.utc) + timedelta(hours=3)
    _pause(repositories, MEMBER, until)
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Later on", assignee_id=MEMBER)
    handle_record(repositories, assignment(workspace, issue["id"]))

    assert flush_due(repositories, now=until - timedelta(minutes=1)).sent == 0
    assert flush_due(repositories, now=until + timedelta(minutes=1)).sent == 1
    assert len(recorder.sent) == 1


def test_outside_working_hours_the_email_waits_for_them_to_begin(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """A day off holds the email, and the next working morning releases it."""
    from app.common.notification_pause import WEEKDAYS

    now = datetime.now(timezone.utc)
    days = [day for day in WEEKDAYS if day != WEEKDAYS[now.weekday()]]
    repositories.users.update(MEMBER, timezone="UTC", working_hours={"days": days, "start": "09:00", "end": "17:00"})
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Day off", assignee_id=MEMBER)
    handle_record(repositories, assignment(workspace, issue["id"]))

    assert len(inbox_of(repositories, workspace, MEMBER)) == 1
    assert flush_digests(repositories).sent == 0

    tomorrow = (now + timedelta(days=1)).replace(hour=9, minute=30, second=0, microsecond=0)
    assert flush_due(repositories, now=tomorrow).sent == 1
    assert len(recorder.sent) == 1


def test_an_urgent_assignment_may_bypass_a_pause(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """With the bypass on an urgent assignment is mailed as usual while a plain comment stays held."""
    _pause(repositories, MEMBER, datetime.now(timezone.utc) + timedelta(days=1))
    repositories.users.update(MEMBER, urgent_bypasses_pause=True)
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Pager", assignee_id=MEMBER, priority="urgent")

    handle_record(repositories, assignment(workspace, issue["id"]))
    handle_record(repositories, comment_record(repositories, workspace, issue["id"], OWNER, "01C000000000000000000009"))

    assert flush_digests(repositories).sent == 1
    [message] = recorder.sent
    assert "You have" not in message.text
    assert "commented" not in message.text


def test_a_direct_mention_may_bypass_a_pause(
    issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, recorder: RecordingEmailSender
) -> None:
    """A mention reaches a paused person who let urgent notifications through, and not one who did not."""
    _pause(repositories, MEMBER, datetime.now(timezone.utc) + timedelta(days=1))
    sign_in(issues_client, OWNER)
    issue = seed_issue(issues_client, workspace, title="Ping")

    def mention(comment_id: str) -> "dict[str, Any]":
        """One comment insert that mentions the member."""
        return _record(
            COMMENTS_ARN,
            "INSERT",
            new=_image(
                workspace_id=workspace,
                issue_id=issue["id"],
                comment_id=comment_id,
                author_id=OWNER,
                mentions=[MEMBER],
            ),
        )

    handle_record(repositories, mention("01C000000000000000000001"))
    assert flush_digests(repositories).sent == 0

    repositories.users.update(MEMBER, urgent_bypasses_pause=True)
    handle_record(repositories, mention("01C000000000000000000002"))
    assert flush_digests(repositories).sent == 1
