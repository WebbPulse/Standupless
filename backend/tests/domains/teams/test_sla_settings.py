"""The team SLA settings routes, against real tables in moto.

These pin who may read and change a team's SLA rules, that each priority's
hours are bounded and may be cleared on their own, that the paused statuses
are open statuses of the team and retime the issues already in them, that
switching between calendar time and business days moves open timers onto the
new clock keeping their start, that changing a rule's hours or turning SLAs
off fits the open timers already running while finished issues keep theirs,
that the resize script catches up timers earlier saves left stale, and that deleting the team removes the row with
the rest of its config.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.team_config import (
    MAX_SLA_HOURS,
    MAX_SLA_PAUSED_STATUSES,
    default_sla_settings,
    sla_settings_key,
)
from app.common.sla import sla_status
from scripts.resize_sla_timers import run
from tests.domains.helpers import ADMIN, GUEST, MEMBER, OWNER, add_member, make_team, make_workspace, sign_in

WORKSPACE = "01JB00000000000000000000WS"

TEAM = "01JB000000000000000000PRJ1"

URL = f"/api/workspaces/{WORKSPACE}/teams/{TEAM}/sla-settings"


@pytest.fixture
def client(repositories: Any) -> Iterator[TestClient]:
    """A client for the teams application, bound to the mocked tables."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["teams"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def team(repositories: Any) -> str:
    """A Business workspace with every role, holding one team."""
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    repositories.workspaces.set_billing(WORKSPACE, plan="business")
    add_member(repositories, WORKSPACE, ADMIN, "admin")
    add_member(repositories, WORKSPACE, MEMBER, "member")
    add_member(repositories, WORKSPACE, GUEST, "guest")
    make_team(repositories, WORKSPACE, TEAM, "APO")
    return TEAM


def test_unsaved_settings_read_as_off_with_the_defaults(client: TestClient, team: str) -> None:
    """SLAs are off until a team turns them on, ready with urgent in a day and high in three."""
    sign_in(client, MEMBER)
    response = client.get(URL)

    assert response.status_code == 200
    assert response.json() == {
        "team_id": team,
        "enabled": False,
        "urgent_hours": 24,
        "high_hours": 72,
        "medium_hours": None,
        "low_hours": None,
        "paused_status_ids": [],
        "start_mode": "on_triage_exit",
        "calendar": "calendar",
        "updated_at": None,
    }


def test_a_guest_outside_the_team_cannot_read_them(client: TestClient, team: str) -> None:
    """The rules are as hidden as the team itself."""
    sign_in(client, GUEST)
    assert client.get(URL).status_code == 404


def test_a_plain_member_cannot_change_them(client: TestClient, team: str) -> None:
    """Changing the rules is a team admin decision."""
    sign_in(client, MEMBER)
    assert client.patch(URL, json={"enabled": True}).status_code == 403


@pytest.mark.parametrize("hours", [0, -1, MAX_SLA_HOURS + 1, "a day"])
def test_hours_outside_the_bounds_are_refused(client: TestClient, team: str, hours: Any) -> None:
    """An SLA runs from one hour to ninety days."""
    sign_in(client, ADMIN)
    assert client.patch(URL, json={"medium_hours": hours}).status_code == 422


def test_enabled_must_be_a_boolean(client: TestClient, team: str) -> None:
    """A string is not read as a switch."""
    sign_in(client, ADMIN)
    assert client.patch(URL, json={"enabled": "yes"}).status_code == 422


def test_the_start_mode_saves_on_its_own(client: TestClient, team: str) -> None:
    """A team may count from creation, an unknown mode is refused, and a patch without it keeps it."""
    sign_in(client, ADMIN)
    saved = client.patch(URL, json={"start_mode": "on_creation"})
    refused = client.patch(URL, json={"start_mode": "on_accept"})
    kept = client.patch(URL, json={"urgent_hours": 4})

    assert saved.status_code == 200 and saved.json()["start_mode"] == "on_creation"
    assert refused.status_code == 422
    assert kept.json()["start_mode"] == "on_creation"
    assert client.patch(URL, json={"start_mode": "on_triage_exit"}).json()["start_mode"] == "on_triage_exit"


def test_an_admin_turns_them_on_and_sets_each_priority(client: TestClient, team: str) -> None:
    """Each field saves on its own and reads back, the others kept."""
    sign_in(client, ADMIN)
    assert client.patch(URL, json={"enabled": True}).status_code == 200
    assert client.patch(URL, json={"medium_hours": 168}).status_code == 200
    response = client.patch(URL, json={"urgent_hours": 4})

    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is True
    assert (body["urgent_hours"], body["high_hours"], body["medium_hours"], body["low_hours"]) == (4, 72, 168, None)
    assert body["updated_at"] is not None
    assert client.get(URL).json() == body


def test_null_removes_one_priority_rule(client: TestClient, team: str) -> None:
    """Sending null clears that priority's hours and leaves the rest alone."""
    sign_in(client, ADMIN)
    response = client.patch(URL, json={"high_hours": None})

    assert response.status_code == 200
    assert response.json()["high_hours"] is None
    assert response.json()["urgent_hours"] == 24


def test_an_empty_patch_keeps_the_rules(client: TestClient, team: str) -> None:
    """A patch naming nothing leaves the saved rules alone."""
    sign_in(client, ADMIN)
    client.patch(URL, json={"enabled": True, "low_hours": 720})

    body = client.patch(URL, json={}).json()
    assert body["enabled"] is True
    assert body["low_hours"] == 720


def test_deleting_the_team_removes_the_settings(client: TestClient, team: str, repositories: Any) -> None:
    """The team purge takes the settings row with the rest of the team's config."""
    sign_in(client, OWNER)
    client.patch(URL, json={"enabled": True})
    assert repositories.team_config.get_sla_settings(WORKSPACE, team) is not None

    assert client.delete(f"/api/workspaces/{WORKSPACE}/teams/{team}").status_code == 204

    assert repositories.team_config.get_sla_settings(WORKSPACE, team) is None
    assert sla_settings_key(team) == f"team#{team}#sla"


@pytest.mark.parametrize("patch", [{"enabled": True}, {"medium_hours": 48}])
def test_turning_them_on_or_setting_a_rule_needs_business(
    client: TestClient, team: str, repositories: Any, patch: dict[str, Any]
) -> None:
    """Below Business the patch is refused with the plan error and nothing is saved."""
    repositories.workspaces.set_billing(WORKSPACE, plan="standard")
    sign_in(client, ADMIN)

    response = client.patch(URL, json=patch)

    assert response.status_code == 403
    detail = response.json()
    assert detail["error_code"] == "PLAN_FEATURE_UNAVAILABLE"
    assert detail["details"] == {"feature": "issue_slas", "plan": "standard", "required_plan": "business"}
    assert repositories.team_config.get_sla_settings(WORKSPACE, team) is None


def test_turning_them_off_or_clearing_a_rule_after_a_downgrade_is_allowed(
    client: TestClient, team: str, repositories: Any
) -> None:
    """A team that lost the plan can still switch SLAs off and remove rules."""
    sign_in(client, ADMIN)
    assert client.patch(URL, json={"enabled": True}).status_code == 200
    repositories.workspaces.set_billing(WORKSPACE, plan="free")

    response = client.patch(URL, json={"enabled": False, "urgent_hours": None})

    assert response.status_code == 200, response.text
    assert (response.json()["enabled"], response.json()["urgent_hours"]) == (False, None)


def _status(repositories: Any, category: str) -> str:
    """The id of `TEAM`'s seeded status of one category."""
    rows = repositories.team_config.list_statuses(WORKSPACE, TEAM)
    return next(row.status_id for row in rows if row.category == category)


def test_an_admin_picks_the_paused_statuses(client: TestClient, team: str, repositories: Any) -> None:
    """The set saves whole, repeats collapse, and null or an empty list pauses in none."""
    started, backlog = _status(repositories, "started"), _status(repositories, "backlog")
    sign_in(client, ADMIN)

    saved = client.patch(URL, json={"paused_status_ids": [started, backlog, started]})
    kept = client.patch(URL, json={"enabled": True})
    cleared = client.patch(URL, json={"paused_status_ids": None})

    assert saved.status_code == 200, saved.text
    assert saved.json()["paused_status_ids"] == [started, backlog]
    assert kept.json()["paused_status_ids"] == [started, backlog]
    assert cleared.json()["paused_status_ids"] == []


def test_a_paused_status_must_be_an_open_status_of_the_team(client: TestClient, team: str, repositories: Any) -> None:
    """An unknown id or a finished status is refused, and so is a set past the cap."""
    sign_in(client, ADMIN)

    unknown = client.patch(URL, json={"paused_status_ids": ["nope"]})
    finished = client.patch(URL, json={"paused_status_ids": [_status(repositories, "completed")]})
    crowd = [f"s{index}" for index in range(MAX_SLA_PAUSED_STATUSES + 1)]
    too_many = client.patch(URL, json={"paused_status_ids": crowd})

    assert (unknown.status_code, finished.status_code, too_many.status_code) == (422, 422, 422)
    assert repositories.team_config.get_sla_settings(WORKSPACE, team) is None


def test_saving_the_set_pauses_and_resumes_issues_already_there(
    client: TestClient, team: str, repositories: Any
) -> None:
    """An issue sitting in a newly paused status stops, and resumes with its time left when the status is removed."""
    started = _status(repositories, "started")
    began = datetime.now(timezone.utc) - timedelta(hours=2)
    created = repositories.issues.create(
        Issue(
            workspace_id=WORKSPACE,
            team_id=team,
            key="APO-1",
            number=1,
            title="Waiting on promotion",
            status_id=started,
            priority="urgent",
            created_by=OWNER,
            sla_started_at=began,
            sla_breaches_at=began + timedelta(hours=24),
        )
    )
    sign_in(client, ADMIN)

    assert client.patch(URL, json={"enabled": True, "paused_status_ids": [started]}).status_code == 200
    paused = repositories.issues.get(WORKSPACE, created.issue_id)
    assert client.patch(URL, json={"paused_status_ids": []}).status_code == 200
    resumed = repositories.issues.get(WORKSPACE, created.issue_id)

    assert paused is not None and resumed is not None
    assert resumed.sla_breaches_at is not None and resumed.sla_started_at is not None
    assert paused.sla_paused_at is not None
    assert paused.sla_breaches_at == began + timedelta(hours=24)
    assert resumed.sla_paused_at is None
    assert resumed.sla_breaches_at >= began + timedelta(hours=24)
    assert resumed.sla_breaches_at - resumed.sla_started_at == timedelta(hours=24)


FRIDAY = datetime(2026, 10, 23, 12, 0, tzinfo=timezone.utc)
"""Noon UTC on a Friday, so a day long timer crosses the weekend."""


def _timer(repositories: Any, team: str, status_id: str, started: datetime, hours: int, number: int = 1) -> Issue:
    """An open urgent issue of `team` carrying a calendar timer of `hours` from `started`."""
    return repositories.issues.create(
        Issue(
            workspace_id=WORKSPACE,
            team_id=team,
            key=f"APO-{number}",
            number=number,
            title="Timed",
            status_id=status_id,
            priority="urgent",
            created_by=OWNER,
            sla_started_at=started,
            sla_breaches_at=started + timedelta(hours=hours),
        )
    )


def test_the_calendar_saves_on_its_own(client: TestClient, team: str) -> None:
    """A team may count business days, an unknown calendar is refused, and a patch without it keeps it."""
    sign_in(client, ADMIN)
    saved = client.patch(URL, json={"calendar": "business_days"})
    refused = client.patch(URL, json={"calendar": "weekdays"})
    kept = client.patch(URL, json={"urgent_hours": 4})

    assert saved.status_code == 200 and saved.json()["calendar"] == "business_days"
    assert refused.status_code == 422
    assert kept.json()["calendar"] == "business_days"
    assert client.get(URL).json()["calendar"] == "business_days"


def test_switching_the_calendar_moves_open_timers_and_keeps_their_start(
    client: TestClient, team: str, repositories: Any
) -> None:
    """A day long timer from Friday noon breaches Monday noon on business days, and Saturday noon again after."""
    open_issue = _timer(repositories, team, _status(repositories, "started"), FRIDAY, 24)
    done = _timer(repositories, team, _status(repositories, "completed"), FRIDAY, 24, number=2)
    sign_in(client, ADMIN)

    assert client.patch(URL, json={"calendar": "business_days"}).status_code == 200
    business = repositories.issues.get(WORKSPACE, open_issue.issue_id)
    untouched = repositories.issues.get(WORKSPACE, done.issue_id)
    assert client.patch(URL, json={"calendar": "calendar"}).status_code == 200
    calendar = repositories.issues.get(WORKSPACE, open_issue.issue_id)

    assert business is not None and untouched is not None and calendar is not None
    assert business.sla_started_at == FRIDAY
    assert business.sla_breaches_at == datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    assert business.sla_timezone == "UTC"
    assert untouched.sla_timezone is None
    assert calendar.sla_started_at == FRIDAY
    assert calendar.sla_breaches_at == FRIDAY + timedelta(hours=24)
    assert calendar.sla_timezone is None


def test_a_timezone_change_moves_business_day_timers_onto_the_new_weekend(
    client: TestClient, team: str, repositories: Any
) -> None:
    """Friday 02:00 UTC is still Thursday in New York, so a day of business time ends on Friday evening there."""
    started = datetime(2026, 10, 23, 2, 0, tzinfo=timezone.utc)
    issue = _timer(repositories, team, _status(repositories, "started"), started, 24)
    sign_in(client, ADMIN)

    assert client.patch(URL, json={"calendar": "business_days"}).status_code == 200
    in_utc = repositories.issues.get(WORKSPACE, issue.issue_id)
    moved = client.patch(f"/api/workspaces/{WORKSPACE}/teams/{team}", json={"timezone": "America/New_York"})
    in_new_york = repositories.issues.get(WORKSPACE, issue.issue_id)

    assert moved.status_code == 200, moved.text
    assert in_utc is not None and in_new_york is not None
    assert in_utc.sla_breaches_at == datetime(2026, 10, 26, 2, 0, tzinfo=timezone.utc)
    assert in_new_york.sla_started_at == started
    assert in_new_york.sla_breaches_at == datetime(2026, 10, 24, 2, 0, tzinfo=timezone.utc)
    assert in_new_york.sla_timezone == "America/New_York"


def _running(
    repositories: Any, team: str, status_id: str, priority: str, started: datetime, hours: int, number: int
) -> Issue:
    """An issue of `team` and `priority` carrying a calendar timer of `hours` from `started`."""
    return repositories.issues.create(
        Issue(
            workspace_id=WORKSPACE,
            team_id=team,
            key=f"APO-{number}",
            number=number,
            title="Timed",
            status_id=status_id,
            priority=priority,
            created_by=OWNER,
            sla_started_at=started,
            sla_breaches_at=started + timedelta(hours=hours),
        )
    )


def _issue(repositories: Any, issue: Issue) -> Issue:
    """The stored row of `issue`, read fresh."""
    stored = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert stored is not None
    return stored


def test_shortening_a_window_moves_open_deadlines_and_can_breach_them(
    client: TestClient, team: str, repositories: Any
) -> None:
    """An urgent timer ten hours into a day long window breaches at once when urgent drops to four hours."""
    began = datetime.now(timezone.utc) - timedelta(hours=10)
    issue = _running(repositories, team, _status(repositories, "started"), "urgent", began, 24, 1)
    sign_in(client, ADMIN)

    assert client.patch(URL, json={"enabled": True}).status_code == 200
    kept = _issue(repositories, issue)
    assert client.patch(URL, json={"urgent_hours": 4}).status_code == 200
    moved = _issue(repositories, issue)

    assert kept.sla_breaches_at == began + timedelta(hours=24)
    assert moved.sla_started_at == began
    assert moved.sla_breaches_at == began + timedelta(hours=4)
    assert sla_status(moved) == "breached"


def test_removing_a_rule_clears_that_priority_and_leaves_the_others(
    client: TestClient, team: str, repositories: Any
) -> None:
    """High loses its rule, so open high timers drop while urgent and medium timers stay as they were."""
    began = datetime.now(timezone.utc) - timedelta(hours=1)
    started = _status(repositories, "started")
    high = _running(repositories, team, started, "high", began, 72, 1)
    urgent = _running(repositories, team, started, "urgent", began, 24, 2)
    medium = _running(repositories, team, started, "medium", began, 5, 3)
    sign_in(client, ADMIN)

    assert client.patch(URL, json={"enabled": True}).status_code == 200
    assert client.patch(URL, json={"high_hours": None}).status_code == 200
    cleared, kept, other = _issue(repositories, high), _issue(repositories, urgent), _issue(repositories, medium)

    assert (cleared.sla_started_at, cleared.sla_breaches_at, sla_status(cleared)) == (None, None, "none")
    assert kept.sla_breaches_at == began + timedelta(hours=24)
    assert other.sla_breaches_at == began + timedelta(hours=5)


def test_turning_slas_off_clears_every_open_timer_and_leaves_closed_issues(
    client: TestClient, team: str, repositories: Any
) -> None:
    """Every open timer drops when the team turns SLAs off, and a completed issue keeps what it stored."""
    began = datetime.now(timezone.utc) - timedelta(hours=1)
    urgent = _running(repositories, team, _status(repositories, "started"), "urgent", began, 24, 1)
    high = _running(repositories, team, _status(repositories, "backlog"), "high", began, 72, 2)
    done = _running(repositories, team, _status(repositories, "completed"), "urgent", began, 24, 3)
    sign_in(client, ADMIN)

    assert client.patch(URL, json={"enabled": True}).status_code == 200
    assert client.patch(URL, json={"enabled": False}).status_code == 200

    assert _issue(repositories, urgent).sla_breaches_at is None
    assert _issue(repositories, high).sla_breaches_at is None
    closed = _issue(repositories, done)
    assert (closed.sla_started_at, closed.sla_breaches_at) == (began, began + timedelta(hours=24))


def test_the_resize_script_fits_timers_left_stale_by_earlier_saves(team: str, repositories: Any) -> None:
    """Rules stored without the fit leave stale timers; a dry run counts them, a run fits them, a rerun writes none."""
    began = datetime.now(timezone.utc) - timedelta(hours=1)
    started = _status(repositories, "started")
    high = _running(repositories, team, started, "high", began, 72, 1)
    urgent = _running(repositories, team, started, "urgent", began, 24, 2)
    done = _running(repositories, team, _status(repositories, "completed"), "high", began, 72, 3)
    rules = default_sla_settings(WORKSPACE, team).model_copy(
        update={"enabled": True, "urgent_hours": 8, "high_hours": None}
    )
    repositories.team_config.put_sla_settings(rules)

    counted = run(repositories, [WORKSPACE], dry_run=True)
    untouched = _issue(repositories, high)
    fitted = run(repositories, [WORKSPACE], dry_run=False)
    again = run(repositories, [WORKSPACE], dry_run=False)

    assert counted == (1, 1, 2)
    assert untouched.sla_breaches_at == began + timedelta(hours=72)
    assert fitted == (1, 1, 2)
    assert again == (1, 1, 0)
    assert _issue(repositories, high).sla_breaches_at is None
    assert _issue(repositories, urgent).sla_breaches_at == began + timedelta(hours=8)
    assert _issue(repositories, done).sla_breaches_at == began + timedelta(hours=72)
