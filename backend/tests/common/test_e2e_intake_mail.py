"""Unit tests for the real-mail staging flow, driven against a stand-in stage."""

from __future__ import annotations

import base64
import importlib
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from webbpulse.e2e.client import E2EClient

ADDRESS = "intake-secret-address@intake.example.test"
LINK_TOKEN = "link-secret-token"
INVITE_TOKEN = "invite-secret-token"
SESSION = ".".join(base64.urlsafe_b64encode(part).decode().rstrip("=") for part in (b"{}", b"{}", b"x"))
PRIVATE = (ADDRESS, LINK_TOKEN, INVITE_TOKEN, "admin-secret-token", ".invalid")


@pytest.fixture
def mail(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The flow module, imported the way the staging suite imports it.

    Args:
        monkeypatch: Restores the import path afterwards.

    Returns:
        The module.
    """
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "e2e"))
    for name in ("intake_mail", "report_only"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    return importlib.import_module("intake_mail")


@dataclass
class _Stage:
    """A stand-in stage that answers the flow's routes and can refuse any one of them."""

    refuse: dict[tuple[str, str], int] = field(default_factory=dict)
    files_issue: bool = True
    source: str = "email"
    body: str = f"Open https://example.test/verify-email-change?token={LINK_TOKEN}"
    members: list[str] = field(default_factory=list)
    users: int = 0
    calls: list[tuple[str, str]] = field(default_factory=list)

    def answer(self, request: httpx.Request) -> httpx.Response:
        """Answer one request.

        Args:
            request: The request the flow sent.

        Returns:
            The refusal set for the route, or its normal answer.
        """
        method, path = request.method, request.url.path
        self.calls.append((method, path))
        for (refused, suffix), status in self.refuse.items():
            if method == refused and path.endswith(suffix):
                return httpx.Response(status, json={"detail": f"no {ADDRESS}", "error_code": "REFUSED_HERE"})
        if method == "DELETE":
            return httpx.Response(200 if "/e2e/users" in path else 204, json={})
        status, body = self._normal(path, json.loads(request.content or b"{}"))
        return httpx.Response(status, json=body)

    def _normal(self, path: str, sent: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The normal answer to a request that is not a deletion.

        Args:
            path: The request's path.
            sent: The request's body.

        Returns:
            The status and the JSON body.
        """
        status: int = 200
        body: dict[str, Any] = {}
        if "/e2e/users" in path:
            self.users += 1
            status, body = 201, {"user_id": f"user-{self.users}", "email": sent["email"]}
        elif path.endswith("/login"):
            body = {"access_token": SESSION, "expires_in": 900}
        elif path == "/api/workspaces":
            status, body = 201, {"id": "ws"}
        elif path.endswith("/teams"):
            status, body = 201, {"id": "team"}
        elif path.endswith("/email-intake"):
            body = {"address": ADDRESS}
        elif path.endswith("/issues"):
            body = {"issues": [{"id": "issue"}] if self.files_issue else []}
        elif path.endswith("/issues/issue"):
            body = {
                "title": "Confirm your new email address for Standupless",
                "body": self.body,
                "requester": {"source": self.source},
            }
        elif path.endswith("/invites"):
            status, body = 201, {"id": "invite", "token": INVITE_TOKEN}
        elif path.endswith("/invites/accept"):
            self.members.append("user-2")
            status, body = 201, {"user_id": "user-2", "role": "member"}
        elif path.endswith("/members"):
            body = {"members": [{"user_id": user, "role": "member"} for user in self.members]}
        elif path.endswith("/me/deletion"):
            status = 204
        return status, body


@dataclass
class _Outcome:
    """What a flow reported."""

    message: str
    recorded: list[tuple[str, object]]


def _drive(mail: ModuleType, stage: _Stage) -> _Outcome:
    """Run the whole invite flow against the stand-in stage.

    Args:
        mail: The flow module.
        stage: The stage to run against.

    Returns:
        The failure message, empty on a pass, and the recorded properties.
    """
    now = [0.0]

    def wait(seconds: float) -> None:
        """Move the clock on instead of waiting."""
        now[0] += seconds

    flow = mail.IntakeFlow(
        anon=E2EClient(base_url="https://stage.test", transport=httpx.MockTransport(stage.answer)),
        admin_token="admin-secret-token",
        run_id="run",
        tag="tag",
        sleep=wait,
        clock=lambda: now[0],
    )

    def steps() -> None:
        """The steps of the invite test."""
        owner = flow.sign_in_temporary_user("owner")
        invited = flow.sign_in_temporary_user("invited")
        address = flow.open_intake(owner)
        flow.ask_to_change_email(invited, address)
        token = flow.link_token(flow.wait_for_filed_issue(owner))
        flow.confirm_change(invited, token, address)
        flow.accept(invited, flow.invite(owner, address))
        flow.require_membership(owner, invited)

    recorded: list[tuple[str, object]] = []
    return _Outcome(_failure(lambda: mail.run_flow(flow, steps, lambda *pair: recorded.append(pair))), recorded)


def _failure(run: Callable[[], None]) -> str:
    """Run something and return its failure text, with everything chained to it.

    Args:
        run: What to run.

    Returns:
        The text, empty when nothing failed.
    """
    try:
        run()
    except pytest.fail.Exception as failure:
        assert failure.__context__ is None
        assert failure.__cause__ is None
        return str(failure)
    return ""


CLEANED = [
    ("DELETE", "/api/workspaces/ws/teams/team/email-intake"),
    ("DELETE", "/api/workspaces/ws/issues/issue"),
    ("POST", "/api/workspaces/ws/deletion"),
]


def test_the_flow_passes_and_removes_everything(mail: ModuleType) -> None:
    """A working stage passes, and intake, the issue, both users and the workspace go."""
    stage = _Stage()

    assert _drive(mail, stage).message == ""
    assert all(call in stage.calls for call in CLEANED)
    assert ("POST", "/api/users/me/deletion") in stage.calls
    assert any(method == "DELETE" and path.endswith("user-1") for method, path in stage.calls)


@pytest.mark.parametrize(
    ("stage", "expected"),
    [
        (_Stage(refuse={("POST", "/email/change"): 400}), "change request refused: answered 400 REFUSED_HERE"),
        (_Stage(files_issue=False), "no issue filed in time: nothing arrived within 180 seconds"),
        (_Stage(source="slack"), "no issue filed in time: nothing arrived within 180 seconds"),
        (_Stage(body="no link"), "issue filed without a usable link: the filed issue holds no confirmation link"),
        (_Stage(refuse={("POST", "/change/confirm"): 400}), "confirmation refused: answered 400 REFUSED_HERE"),
        (_Stage(refuse={("POST", "/ws/invites"): 403}), "invite refused: answered 403 REFUSED_HERE"),
        (_Stage(refuse={("POST", "/invites/accept"): 500}), "accept refused: answered 500 REFUSED_HERE"),
        (_Stage(refuse={("POST", "/login"): 401}), "temporary owner could not sign in: LoginFailed"),
    ],
    ids=["change", "no-issue", "not-email", "no-link", "confirm", "invite", "accept", "login"],
)
def test_a_failure_names_its_stage_and_nothing_private(mail: ModuleType, stage: _Stage, expected: str) -> None:
    """Each failure gives its stage, records the same text, leaks nothing and still cleans up."""
    outcome = _drive(mail, stage)

    assert outcome.message == expected
    assert outcome.recorded == [("broken_step", expected)]
    assert not any(secret in outcome.message for secret in PRIVATE)
    assert any(method == "DELETE" and path.endswith("user-1") for method, path in stage.calls)


def test_a_failed_cleanup_fails_the_test_and_the_rest_still_runs(mail: ModuleType) -> None:
    """One refused cleanup step is reported and does not stop the later ones."""
    stage = _Stage(refuse={("DELETE", "/email-intake"): 500})
    outcome = _drive(mail, stage)

    assert outcome.message == "cleanup failed, intake left on: answered 500 REFUSED_HERE"
    assert all(call in stage.calls for call in CLEANED)


def test_a_stuck_step_is_cut_off(mail: ModuleType) -> None:
    """A block that outlasts its limit is interrupted, past any handler for ordinary errors."""
    with pytest.raises(mail.OutOfTime), mail.time_limit(0.05):
        while True:
            try:
                mail.time.sleep(1)
            except Exception:
                continue
