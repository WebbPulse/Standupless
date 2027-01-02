"""Drives a real email through a team's intake, as temporary users that clean up after themselves.

The mail is the identity service's own email-change confirmation, asked for by a temporary
user with the team's intake address as the new address. That sends real mail through SES and
back in through the receipt rule without touching the recipient gate.

Every step runs inside a named stage, and a failure carries only that name, a status code, an
error code and the cleanup that did not finish. Links, tokens and addresses never reach it.
Requests go through an unrecorded client, so a server error here fails this flow rather than
the run-wide access log check.
"""

from __future__ import annotations

import re
import signal
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import FrameType
from typing import Any, Final
from urllib.parse import unquote

import httpx
import pytest
from report_only import BROKEN_STEP
from webbpulse.e2e.client import E2EClient
from webbpulse.e2e.ephemeral import EphemeralUser, create_ephemeral_user, item_path
from webbpulse.e2e.identity import IdentitySession, login
from webbpulse.e2e.masking import mask_in_runner_log

MAIL_WAIT_SECONDS: Final = 180.0
"""How long one email may take to become an issue.

SES hands mail between two of its own domains in seconds, the receipt rule writes it to S3, and
the queue invokes the consumer with no batching window, so a healthy delivery takes well under a
minute. Three minutes leaves room for a slow delivery and a cold start. A consumer that fails is
retried only after the queue's 12 minute visibility timeout, which is a fault, not a slow delivery.
"""

BODY_SECONDS: Final = 240.0
CLEANUP_SECONDS: Final = 60.0
POLL_SECONDS: Final = 5.0

MAIL_SUBJECT: Final = "Confirm your new email address"

_LINK_TOKEN: Final = re.compile(r"/verify-email-change[?#]token=([^\s&<>()\[\]\"']+)")

_ERROR_CODE: Final = re.compile(r"[A-Z][A-Z0-9_]{2,60}")


class StageFailed(Exception):
    """A step answered something other than what the flow needs, described without private data."""


class OutOfTime(BaseException):
    """The time limit passed. Not an `Exception`, so no library's own handler can swallow it."""


@contextmanager
def time_limit(seconds: float) -> Iterator[None]:
    """Raise `OutOfTime` in the block once `seconds` pass, whatever it is waiting on.

    Args:
        seconds: The limit.

    Yields:
        Control to the limited block.
    """

    def _expire(signum: int, frame: FrameType | None) -> None:
        """Interrupt the block."""
        del signum, frame
        raise OutOfTime

    previous = signal.signal(signal.SIGALRM, _expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def answered(response: httpx.Response) -> str:
    """Describe a refusal by its status and error code alone.

    Args:
        response: The refusal.

    Returns:
        The status, with the error code when the body carries a well formed one.
    """
    try:
        body: object = response.json()
    except ValueError:
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    for source in (detail, body):
        code = source.get("error_code") if isinstance(source, dict) else None
        if isinstance(code, str) and _ERROR_CODE.fullmatch(code):
            return f"answered {response.status_code} {code}"
    return f"answered {response.status_code}"


def expect(response: httpx.Response, *statuses: int) -> httpx.Response:
    """Return the response when its status is expected.

    Args:
        response: The response to judge.
        statuses: The statuses that count as success.

    Returns:
        The same response.

    Raises:
        StageFailed: Any other status was answered.
    """
    if response.status_code not in statuses:
        raise StageFailed(answered(response))
    return response


@dataclass
class TemporaryUser:
    """A user of this test's own, and the address it signs in with now."""

    account: EphemeralUser
    session: IdentitySession
    moved_to: str = ""

    @property
    def client(self) -> E2EClient:
        """The user's signed in client."""
        return self.session.client


@dataclass
class IntakeFlow:
    """One test's users, workspace and team, with the steps that use them."""

    anon: E2EClient
    admin_token: str = field(repr=False)
    run_id: str
    tag: str
    stage: str = "start"
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    accounts: list[EphemeralUser] = field(default_factory=list, repr=False)
    users: list[TemporaryUser] = field(default_factory=list, repr=False)
    workspace_id: str = ""
    workspace_name: str = ""
    team_id: str = ""

    def sign_in_temporary_user(self, label: str) -> TemporaryUser:
        """Create a temporary user with a verified address and sign it in.

        Args:
            label: What the user is for, used in the stage name and its run id.

        Returns:
            The signed in user.

        Raises:
            StageFailed: The stage does not offer temporary users.
        """
        self.stage = f"temporary {label} not created"
        account = create_ephemeral_user(
            self.anon, run_id=f"{self.run_id}-{label}-{self.tag}", admin_token=self.admin_token
        )
        if account is None:
            raise StageFailed("the temporary user route is not offered")
        self.accounts.append(account)
        self.stage = f"temporary {label} could not sign in"
        session = login(self.anon, account.credentials.email, account.credentials.password, ephemeral=True)
        user = TemporaryUser(account=account, session=session)
        self.users.append(user)
        return user

    def open_intake(self, owner: TemporaryUser) -> str:
        """Create the owner's workspace and team, and turn the team's email intake on.

        Args:
            owner: The user who will own the workspace.

        Returns:
            The team's intake address.
        """
        self.stage = "workspace not created"
        name = f"e2e-intake-{self.tag}"
        created = expect(owner.client.post("/api/workspaces", json={"name": name, "slug": name}), 200, 201)
        self.workspace_id, self.workspace_name = str(created.json()["id"]), name
        self.stage = "team not created"
        teams = f"/api/workspaces/{self.workspace_id}/teams"
        team = expect(owner.client.post(teams, json={"name": f"{name}-team", "key_prefix": "INT"}), 200, 201)
        self.team_id = str(team.json()["id"])
        self.stage = "email intake not turned on"
        address = str(expect(owner.client.put(self._intake_path, json={}), 200).json()["address"])
        mask_in_runner_log(address)
        return address

    def ask_to_change_email(self, user: TemporaryUser, address: str) -> None:
        """Ask to move the user's sign-in address, which mails a confirmation link to it.

        Args:
            user: The user whose address would move.
            address: The address the link is sent to.
        """
        self.stage = "change request refused"
        response = user.client.request("POST", "/api/auth/email/change", json={"email": address}, retry_on_429=False)
        expect(response, 200)

    def wait_for_filed_issue(self, owner: TemporaryUser) -> dict[str, Any]:
        """Wait until intake files the email as an issue, and read it.

        The change request's own answer proves nothing about intake, so only an issue that
        names email as its source counts.

        Args:
            owner: The user who can read the team.

        Returns:
            The filed issue in full.

        Raises:
            StageFailed: No such issue appeared in time.
        """
        self.stage = "no issue filed in time"
        deadline = self.clock() + MAIL_WAIT_SECONDS
        while True:
            for issue_id in self._issue_ids(owner):
                issue = dict(expect(owner.client.get(f"{self._issues_path}/{issue_id}"), 200).json())
                requester = issue.get("requester")
                from_email = isinstance(requester, dict) and requester.get("source") == "email"
                if from_email and MAIL_SUBJECT in str(issue.get("title", "")):
                    return issue
            if self.clock() >= deadline:
                raise StageFailed(f"nothing arrived within {MAIL_WAIT_SECONDS:.0f} seconds")
            self.sleep(POLL_SECONDS)

    def link_token(self, issue: dict[str, Any]) -> str:
        """Read the confirmation token from the filed email.

        Args:
            issue: The filed issue.

        Returns:
            The token the link carries.

        Raises:
            StageFailed: The issue holds no confirmation link.
        """
        self.stage = "issue filed without a usable link"
        found = _LINK_TOKEN.search(str(issue.get("body") or ""))
        if found is None:
            raise StageFailed("the filed issue holds no confirmation link")
        token = unquote(found.group(1))
        mask_in_runner_log(found.group(1), token)
        return token

    def confirm_change(self, user: TemporaryUser, token: str, address: str) -> None:
        """Confirm the link, which makes the address the user's verified one.

        Args:
            user: The user whose address moves.
            token: The token from the link.
            address: The address that was confirmed.
        """
        self.stage = "confirmation refused"
        expect(self.anon.post("/api/auth/email/change/confirm", json={"token": token}), 200, 204)
        user.moved_to = address

    def invite(self, owner: TemporaryUser, address: str) -> str:
        """Invite an address to the workspace as a member.

        Args:
            owner: The inviting user.
            address: The address to invite.

        Returns:
            The invite's one-time token.
        """
        self.stage = "invite refused"
        path = f"/api/workspaces/{self.workspace_id}/invites"
        token = str(expect(owner.client.post(path, json={"email": address, "role": "member"}), 201).json()["token"])
        mask_in_runner_log(token)
        return token

    def accept(self, user: TemporaryUser, token: str) -> None:
        """Accept an invite as the invited user.

        Args:
            user: The invited user.
            token: The invite's token.
        """
        self.stage = "accept refused"
        expect(user.client.post("/api/invites/accept", json={"token": token}), 201)

    def require_membership(self, owner: TemporaryUser, user: TemporaryUser) -> None:
        """Check the owner sees the user in the member list.

        Args:
            owner: The user who reads the list.
            user: The user who must be in it.

        Raises:
            StageFailed: The user is missing or holds another role.
        """
        self.stage = "membership not listed"
        listed = expect(owner.client.get(f"/api/workspaces/{self.workspace_id}/members"), 200).json()
        roles = [row.get("role") for row in listed["members"] if row.get("user_id") == user.account.user_id]
        if roles != ["member"]:
            raise StageFailed("the accepted user is not listed as a member")

    @property
    def _intake_path(self) -> str:
        """The team's email intake route."""
        return f"/api/workspaces/{self.workspace_id}/teams/{self.team_id}/email-intake"

    @property
    def _issues_path(self) -> str:
        """The workspace's issues route."""
        return f"/api/workspaces/{self.workspace_id}/issues"

    def _issue_ids(self, owner: TemporaryUser) -> list[str]:
        """The ids of every issue in the team, those waiting in triage included.

        Args:
            owner: The user who can read the team.

        Returns:
            The issue ids.
        """
        params = {"team_id": self.team_id, "include_triage": "true"}
        page = expect(owner.client.get(self._issues_path, params=params), 200).json()
        return [str(row["id"]) for row in page["issues"]]

    def clean_up(self) -> list[str]:
        """Remove everything the flow created, going on past any step that fails.

        Intake is turned off first so no later mail can file another issue.

        Returns:
            What could not be removed, without private data. Empty when everything went.
        """
        leftovers: list[str] = []
        owner = self.users[0] if self.users else None
        steps: list[tuple[str, Callable[[], None]]] = []
        if owner is not None and self.team_id:
            steps.append(("intake left on", lambda: self._turn_intake_off(owner)))
            steps.append(("filed issue left", lambda: self._delete_issues(owner)))
        for account in reversed(self.accounts[1:]):
            steps.append(("temporary user left", lambda account=account: self._delete_user(account)))
        if owner is not None and self.workspace_id:
            steps.append(("workspace left", lambda: self._schedule_workspace_deletion(owner)))
        for account in self.accounts[:1]:
            steps.append(("temporary user left", lambda account=account: self._delete_user(account)))
        for label, step in steps:
            try:
                step()
            except OutOfTime:
                leftovers.append(f"{label}: cleanup ran out of time, later steps did not run")
                break
            except StageFailed as failure:
                leftovers.append(f"{label}: {failure}")
            except Exception as error:
                leftovers.append(f"{label}: {type(error).__name__}")
        return leftovers

    def _turn_intake_off(self, owner: TemporaryUser) -> None:
        """Turn the team's intake off."""
        expect(owner.client.delete(self._intake_path), 204, 404)

    def _delete_issues(self, owner: TemporaryUser) -> None:
        """Delete every issue in the team."""
        for issue_id in self._issue_ids(owner):
            expect(owner.client.delete(f"{self._issues_path}/{issue_id}"), 204, 404)

    def _schedule_workspace_deletion(self, owner: TemporaryUser) -> None:
        """Schedule the workspace's deletion, which is the only way to remove one."""
        path = f"/api/workspaces/{self.workspace_id}/deletion"
        expect(owner.client.post(path, json={"confirm_name": self.workspace_name}), 200, 404)

    def _delete_user(self, account: EphemeralUser) -> None:
        """Delete a temporary user.

        The temporary user route refuses an account whose address has moved, so that user
        deletes their own account instead.
        """
        user = next((user for user in self.users if user.account is account), None)
        if user is not None and user.moved_to:
            expect(user.client.post("/api/users/me/deletion", json={"confirm_email": user.moved_to}), 204)
            return
        path = item_path(account.user_id, create_path=account.create_path)
        expect(self.anon.with_token(self.admin_token).request("DELETE", path), 200)


def run_flow(flow: IntakeFlow, steps: Callable[[], None], record: Callable[[str, object], None]) -> None:
    """Run a test's steps within its time limit, clean up, and report one safe message.

    The failure is raised outside every handler, so the original exception is not chained to
    it and its text cannot reach the output.

    Args:
        flow: The flow the steps run on.
        steps: The test's steps.
        record: The test's `record_property`, which carries the message to the job summary.
    """
    problem = ""
    leftovers: list[str] = []
    try:
        with time_limit(BODY_SECONDS):
            steps()
    except OutOfTime:
        problem = f"{flow.stage}: the test reached its {BODY_SECONDS:.0f} second limit"
    except StageFailed as failure:
        problem = f"{flow.stage}: {failure}"
    except Exception as error:
        problem = f"{flow.stage}: {type(error).__name__}"
    finally:
        try:
            with time_limit(CLEANUP_SECONDS):
                leftovers = flow.clean_up()
        except OutOfTime:
            leftovers = ["cleanup ran out of time"]
    parts = [problem] if problem else []
    parts += [f"cleanup failed, {leftover}" for leftover in leftovers]
    if parts:
        message = "; ".join(parts)
        record(BROKEN_STEP, message)
        pytest.fail(message, pytrace=False)
