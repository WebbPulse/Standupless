"""Real mail into a team's email intake, and the invite acceptance it makes possible.

Both tests are report-only until each has passed on staging once, see `report_only` and
STUP-1536. They skip only on the local stack, which has no mail domain.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable

import pytest
from intake_mail import IntakeFlow, run_flow
from webbpulse.e2e import E2EEnvironment
from webbpulse.e2e.client import E2EClient
from webbpulse.e2e.xdist import worker_id

WRITES = pytest.mark.e2e_writes


@pytest.fixture
def flow(anon: E2EClient, e2e_env: E2EEnvironment, admin_mint_token: str, request: pytest.FixtureRequest) -> IntakeFlow:
    """This test's own flow, which creates nothing until the test body asks it to.

    Args:
        anon: The client with no identity.
        e2e_env: The stage under test.
        admin_mint_token: The token that may create temporary users.
        request: The requesting test.

    Returns:
        The flow.
    """
    if e2e_env.is_local:
        pytest.skip("the local stack has no mail domain")
    raw = f"{e2e_env.run_id}-{worker_id(request.config)}-{request.node.name}"
    return IntakeFlow(
        anon=anon.unrecorded(None),
        admin_token=admin_mint_token,
        run_id=e2e_env.run_id,
        tag=hashlib.sha256(raw.encode()).hexdigest()[:12],
    )


@WRITES
def test_a_real_email_files_an_issue(flow: IntakeFlow, record_property: Callable[[str, object], None]) -> None:
    """Mail sent to a team's intake address becomes an issue that names email as its source."""

    def steps() -> None:
        """Send one real email to a new team's intake address and wait for its issue."""
        owner = flow.sign_in_temporary_user("owner")
        flow.ask_to_change_email(owner, flow.open_intake(owner))
        flow.wait_for_filed_issue(owner)

    run_flow(flow, steps, record_property)


@WRITES
def test_an_invited_person_joins_the_workspace(
    flow: IntakeFlow, record_property: Callable[[str, object], None]
) -> None:
    """A second person with a verified address accepts an invite and appears as a member.

    Temporary users start on an address no mail can reach, so the invited one first moves to
    the intake address, confirming it with the link that intake filed.
    """

    def steps() -> None:
        """Give the second user a verified address, then invite them and accept."""
        owner = flow.sign_in_temporary_user("owner")
        invited = flow.sign_in_temporary_user("invited")
        address = flow.open_intake(owner)
        flow.ask_to_change_email(invited, address)
        token = flow.link_token(flow.wait_for_filed_issue(owner))
        flow.confirm_change(invited, token, address)
        flow.accept(invited, flow.invite(owner, address))
        flow.require_membership(owner, invited)

    run_flow(flow, steps, record_property)
