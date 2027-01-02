"""The pages an agent looks at when a pull request changes the web app.

CI runs this after the local e2e suite, on the same stack, and `visual-review.yml` compares
the images with `staging`. The name keeps it out of the suite, which collects `test_*.py`.

Add a page by adding a `VisualPage`. Its `ready` selector has to match only once the page shows
its real content. Seeded names are fixed, because a name that changed would change the image.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any, Final

import pytest
from webbpulse.e2e.visual import VisualPage

if TYPE_CHECKING:
    from webbpulse.e2e.visual import VisualReview

WORKSPACE_NAME: Final = "Orbit Labs"
WORKSPACE_SLUG: Final = "orbit-labs"
TEAM_KEY: Final = "ORB"
PROJECT_NAME: Final = "Launch the customer portal"
ISSUE_TITLE: Final = "Checkout fails when a saved card has expired"

PAGES: Final = (
    VisualPage("landing", "/", ready="h1", signed_in=False),
    VisualPage("pricing", "/pricing", ready="h1", signed_in=False),
    VisualPage("sign-in", "/login", ready="input[type=password]", signed_in=False),
    VisualPage("home", "/w/{slug}", ready='text="Your focus"'),
    VisualPage("issue-list", "/w/{slug}/team/{team}", ready=f'main a:has-text("{ISSUE_TITLE}")'),
    VisualPage("board", "/w/{slug}/team/{team}/board", ready=f'main a:has-text("{ISSUE_TITLE}")'),
    VisualPage("issue", "/w/{slug}/issues/{issue}", ready='text="Reproduced twice on a test account."'),
    VisualPage("my-issues", "/w/{slug}/issues", ready=f'main a:has-text("{ISSUE_TITLE}")'),
    VisualPage("projects", "/w/{slug}/projects", ready="main li[data-project-id]"),
    VisualPage("project", "/w/{slug}/projects/{project}", ready=f'main :text("{PROJECT_NAME}")'),
    VisualPage("cycles", "/w/{slug}/team/{team}/cycles", ready='main :text("Sprint 12")'),
    VisualPage("inbox", "/w/{slug}/inbox", ready='main :text("Inbox")'),
    VisualPage("settings", "/w/{slug}/settings", ready="main [id$=webhooks]"),
    VisualPage("billing", "/w/{slug}/settings/billing", ready='main :text("Free")'),
    VisualPage("preferences", "/w/{slug}/settings/account/preferences", ready='main :text("Theme")'),
)
"""The pages to capture, from signed out to settings."""

ISSUES: Final = (
    (ISSUE_TITLE, "urgent", "started", True),
    ("Show the plan's renewal date on the billing page", "high", "unstarted", True),
    ("Send one email per digest instead of one per comment", "medium", "unstarted", False),
    ("Keep the sidebar open on tablets", "low", "backlog", False),
    ("Let an admin export the audit log as CSV", "medium", "backlog", True),
    ("Invites expire a day early in some time zones", "high", "completed", True),
    ("Rename projects without reloading the page", "none", "completed", False),
    ("A long title that has to wrap or truncate cleanly wherever a narrow row draws it", "low", "started", True),
)
"""Each seeded issue: its title, priority, status category and whether it is the user's own."""


@pytest.fixture(scope="session")
def visual_init_script() -> str:
    """Make the app follow the browser's colour scheme, which the capture switches."""
    return "localStorage.setItem('standupless-theme', 'system')"


def _created(response: Any, what: str) -> dict[str, Any]:
    """The JSON body of a call that had to succeed.

    Args:
        response: The HTTP response.
        what: What the call was for, for the failure message.

    Returns:
        The decoded body.
    """
    if response.status_code not in (200, 201, 202):
        pytest.fail(f"seeding {what} answered {response.status_code}: {response.text[:300]}")
    return dict(response.json())


def _id(body: dict[str, Any], kind: str) -> str:
    """The id of a created resource, whether its schema calls it `id` or `<kind>_id`."""
    return str(body.get("id") or body[f"{kind}_id"])


def _workspace(api: Any, run_id: str) -> dict[str, Any]:
    """The workspace to photograph, with a run-specific slug only if the plain one is taken.

    A CI stack is always fresh, so the slug is the plain one there. A second run on the same
    local stack still works.
    """
    response = api.post("/api/workspaces", json={"name": WORKSPACE_NAME, "slug": WORKSPACE_SLUG})
    if response.status_code == 409:
        slug = f"{WORKSPACE_SLUG}-{run_id}"[-40:].strip("-")
        response = api.post("/api/workspaces", json={"name": WORKSPACE_NAME, "slug": slug})
    return _created(response, "workspace")


@pytest.fixture(scope="module")
def seeded(api: Any, e2e_env: Any, schedule_workspace_deletion: Callable[[str], None]) -> Iterator[dict[str, str]]:
    """A workspace with enough in it that every page shows real content.

    Yields:
        The value of each placeholder in the page paths.
    """
    workspace = _workspace(api, e2e_env.run_id)
    workspace_id = _id(workspace, "workspace")
    base = f"/api/workspaces/{workspace_id}"
    try:
        me = _id(_created(api.get("/api/users/me"), "current user"), "user")
        team_id = _id(
            _created(api.post(f"{base}/teams", json={"name": "Product", "key_prefix": TEAM_KEY}), "team"), "team"
        )
        listed = _created(api.get(f"{base}/teams/{team_id}/statuses"), "statuses")
        statuses = {str(row["category"]): _id(row, "status") for row in reversed(listed["statuses"])}
        labels = [
            _id(_created(api.post(f"{base}/labels", json={"name": name, "color": color}), "label"), "label")
            for name, color in (("Bug", "#dc2626"), ("Billing", "#2563eb"))
        ]
        project = _created(
            api.post(
                f"{base}/projects",
                json={
                    "name": PROJECT_NAME,
                    "description": "Customers manage their plan, invoices and team in one place.",
                    "team_ids": [team_id],
                    "lead_id": me,
                    "status": "in_progress",
                    "priority": "high",
                    "start_date": "2026-06-01",
                    "target_date": "2026-07-15",
                },
            ),
            "project",
        )
        project_id = _id(project, "project")
        _created(
            api.post(
                f"{base}/cycles",
                json={"team_id": team_id, "name": "Sprint 12", "start_date": "2026-06-15", "end_date": "2026-06-28"},
            ),
            "cycle",
        )
        keys: list[str] = []
        ids: list[str] = []
        for number, (title, priority, category, mine) in enumerate(ISSUES):
            issue = _created(
                api.post(
                    f"{base}/issues",
                    json={
                        "team_id": team_id,
                        "title": title,
                        "priority": priority,
                        "status_id": statuses[category],
                        "assignee_id": me if mine else None,
                        "label_ids": labels[: number % 3],
                        "project_id": project_id if number % 2 == 0 else None,
                        "due_date": "2026-06-19" if number % 3 == 0 else None,
                        "body": "Paying with an expired card shows a blank page.\n\n- [x] Find the cause\n- [ ] Fix it",
                    },
                ),
                "issue",
            )
            keys.append(str(issue["key"]))
            ids.append(_id(issue, "issue"))
        _created(
            api.post(f"{base}/issues/{ids[0]}/comments", json={"body": "Reproduced twice on a test account."}),
            "comment",
        )
        yield {"slug": str(workspace["slug"]), "team": TEAM_KEY, "issue": keys[0], "project": project_id}
    finally:
        schedule_workspace_deletion(workspace_id)


@pytest.mark.parametrize("visual_page", PAGES, ids=lambda page: page.name)
def test_capture(visual_review: VisualReview, visual_page: VisualPage, seeded: dict[str, str]) -> None:
    """Capture one page at every screen size, in light and dark."""
    visual_review.capture(visual_page, seeded)
