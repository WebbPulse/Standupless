"""How an importer dates an issue, where the source's word and Standupless's history meet.

The importers' own tests cover the source's dates arriving and being corrected.
These cover the cases no importer's fixture reaches on its own: a source clock
ahead of ours, and an archive the sweep made rather than a person.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Literal

import pytest

from app.common.db.dynamo.activity import build_activity
from app.common.db.dynamo.base import utc_now
from app.common.import_dates import SourceDates, stamp_new_issue, stamp_reimport
from tests.domains.helpers import OWNER
from tests.domains.integrations.conftest import TEAM, WORKSPACE, seed_issue

ISSUE_ID = "01JB0000000000000000000IS1"


def test_a_source_date_in_the_future_is_stamped_as_now(repositories: Any, workspace: str) -> None:
    """A source whose clock runs ahead never leaves an issue started tomorrow."""
    issue = seed_issue(repositories, WORKSPACE, TEAM, ISSUE_ID, "ABC")

    stamp_new_issue(repositories, issue, SourceDates(started_at=utc_now() + timedelta(days=1)))

    assert issue.started_at is not None
    assert issue.started_at <= utc_now()


@pytest.mark.parametrize(("actor_kind", "takes_source"), [("system", True), ("user", False)])
def test_the_sweeps_archive_date_yields_to_the_sources(
    repositories: Any, workspace: str, actor_kind: Literal["system", "user"], takes_source: bool
) -> None:
    """An issue the sweep archived takes the source's earlier date, and one a person archived keeps theirs."""
    issue = seed_issue(repositories, WORKSPACE, TEAM, ISSUE_ID, "ABC")
    archived_here = utc_now()
    existing = issue.model_copy(update={"archived_at": archived_here})
    row = build_activity(WORKSPACE, TEAM, ISSUE_ID, OWNER, "archived", actor_kind=actor_kind)
    repositories.activity.record(row)
    updated = existing.model_copy()
    archived_there = archived_here - timedelta(days=30)

    stamp_reimport(repositories, existing, updated, SourceDates(archived_at=archived_there))

    assert updated.archived_at == (archived_there if takes_source else archived_here)
