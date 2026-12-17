"""Keep the production-scale staging workspace seeded, and record how its home view reads.

The staging suite runs this on every deploy. Signed in as the durable e2e user, it finds or
finishes the workspace `prod_scale` describes, so the first run after a reset seeds it and
every later run is a few reads. It then times the workspace's `views/home` read, the call
that dominates the home page at production scale, and writes the timings as trend output.
Nothing here gates on time; the page-load budgets gate on request count and depth.
"""

from __future__ import annotations

import os
import statistics
import time
from typing import Final

import pytest
from prod_scale import WORKSPACE_SLUG, ensure_workspace
from webbpulse.e2e import E2EEnvironment
from webbpulse.e2e.client import E2EClient
from webbpulse.e2e.identity import login

pytestmark = [pytest.mark.e2e_writes]

HOME_SAMPLES: Final = 3


def _write_summary(line: str) -> None:
    """Append one line to the job summary when the run has one.

    Args:
        line: The Markdown line.
    """
    path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if path:
        with open(path, "a", encoding="utf-8") as summary:
            summary.write(f"{line}\n")


@pytest.mark.xdist_group("prod-scale")
def test_prod_scale_workspace_is_seeded(anon: E2EClient, e2e_env: E2EEnvironment) -> None:
    """The production-scale workspace exists in full, and its home view answers.

    Args:
        anon: The anonymous client, which the login signs in.
        e2e_env: The run's environment, for the durable user's credentials.
    """
    if e2e_env.is_local or not e2e_env.user_password:
        pytest.skip("the production-scale workspace belongs to the deployed staging durable e2e user")
    client = login(anon, e2e_env.user_email, e2e_env.user_password).client
    seeded = ensure_workspace(client, e2e_env.user_email)
    assert seeded.slug == WORKSPACE_SLUG
    timings: list[float] = []
    for _ in range(HOME_SAMPLES):
        started = time.perf_counter()
        response = client.get(f"/api/workspaces/{seeded.workspace_id}/views/home")
        timings.append((time.perf_counter() - started) * 1000)
        assert response.status_code == 200, response.text[:300]
    line = (
        f"prod-scale views/home: {len(seeded.team_keys)} teams, {seeded.issue_count} issues, "
        f"median {statistics.median(timings):.0f} ms, max {max(timings):.0f} ms over {HOME_SAMPLES} reads"
    )
    print(line)
    _write_summary(line)
