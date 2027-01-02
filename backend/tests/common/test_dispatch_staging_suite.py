"""The staging suite dispatcher: which commit it verifies once a deploy settles, and when it holds off."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import TypedDict

import pytest

WORKFLOWS = Path(__file__).resolve().parents[3] / ".github" / "workflows"
BASH = shutil.which("bash") or "/bin/bash"

HEAD, NEWER, LIVE, OLDER, OLDEST = (letter * 40 for letter in "abcde")
COMMITS = [HEAD, NEWER, LIVE, OLDER, OLDEST]
BACKEND = "deploy-backend.yml"
FRONTEND = "deploy-frontend.yml"
NAMES = {BACKEND: "Deploy Backend", FRONTEND: "Frontend Deploy"}

FAKE_GH = f"""#!{sys.executable}
import json, os, subprocess, sys
args = sys.argv[1:]
if args[:2] == ["workflow", "run"]:
    with open(os.environ["FAKE_DISPATCHED"], "a") as out:
        out.write(json.dumps(args) + "\\n")
    sys.exit(0)
answers = json.load(open(os.environ["FAKE_ANSWERS"]))
found = [answer for part, answer in answers.items() if part in args[1]]
if len(found) != 1:
    sys.exit(f"unexpected read: {{args[1]}}")
sys.exit(subprocess.run(["jq", "-rc", args[args.index("--jq") + 1]], input=json.dumps(found[0]), text=True).returncode)
"""


class Run(TypedDict):
    """One workflow run, as the GitHub API lists it."""

    id: int
    name: str
    head_sha: str
    status: str
    conclusion: str | None


def run(run_id: int, workflow: str, sha: str, conclusion: str | None = "success", status: str = "completed") -> Run:
    """Build one deploy run of a workflow on a commit."""
    return {"id": run_id, "name": NAMES[workflow], "head_sha": sha, "status": status, "conclusion": conclusion}


def dispatcher_script() -> str:
    """Return the shell script of the job that dispatches the staging suite."""
    text = (WORKFLOWS / "e2e.yml").read_text(encoding="utf-8")
    job = text[text.index("  dispatch-staging:\n") : text.index("  staging:\n")]
    return textwrap.dedent(job.split("        run: |\n", 1)[1])


def dispatched(
    tmp_path: Path,
    backend: list[Run],
    frontend: list[Run],
    *,
    commits: list[str] | None = None,
    push_run: str | None = None,
    checks: int = 0,
) -> list[str]:
    """Run the dispatcher against fake GitHub answers and list the commits it dispatched the suite for."""
    answers = tmp_path / "answers.json"
    calls = tmp_path / "dispatched"
    calls.touch()
    answers.write_text(
        json.dumps(
            {
                f"workflows/{BACKEND}/runs": {"workflow_runs": backend},
                f"workflows/{FRONTEND}/runs": {"workflow_runs": frontend},
                "workflows/e2e.yml/runs": {"workflow_runs": [{"status": push_run}] if push_run else []},
                "commits?sha=staging": [{"sha": sha} for sha in (COMMITS if commits is None else commits)],
                "check-runs": {"total_count": checks},
            }
        ),
        encoding="utf-8",
    )
    fake = tmp_path / "gh"
    fake.write_text(FAKE_GH, encoding="utf-8")
    fake.chmod(0o755)
    subprocess.run(
        [BASH, "-c", dispatcher_script()],
        check=True,
        env={
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "GH_REPO": "example/product",
            "HEAD_SHA": LIVE,
            "DEPLOY_WORKFLOWS": f"{BACKEND} {FRONTEND}",
            "FAKE_ANSWERS": str(answers),
            "FAKE_DISPATCHED": str(calls),
        },
    )
    sent = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
    for args in sent:
        assert args[:5] == ["workflow", "run", "e2e.yml", "--ref", "staging"]
    return [args[-1].removeprefix("sha=") for args in sent]


@pytest.mark.parametrize("status", ["queued", "pending", "waiting", "in_progress"])
def test_a_newer_deploy_still_going_does_not_hold_the_deployed_commit_back(tmp_path: Path, status: str) -> None:
    backend = [run(9, BACKEND, NEWER, None, status), run(5, BACKEND, LIVE)]
    assert dispatched(tmp_path, backend, [run(6, FRONTEND, LIVE)]) == [LIVE]


@pytest.mark.parametrize("conclusion", ["failure", "cancelled"])
def test_a_newer_deploy_that_did_not_succeed_leaves_the_target_alone(tmp_path: Path, conclusion: str) -> None:
    backend = [run(9, BACKEND, NEWER, conclusion), run(5, BACKEND, LIVE)]
    assert dispatched(tmp_path, backend, [run(6, FRONTEND, LIVE)]) == [LIVE]


@pytest.mark.parametrize("sha", [LIVE, OLDER])
def test_an_unfinished_deploy_up_to_the_deployed_commit_holds_the_suite(tmp_path: Path, sha: str) -> None:
    frontend = [run(6, FRONTEND, sha, None, "in_progress"), run(2, FRONTEND, OLDEST)]
    assert dispatched(tmp_path, [run(5, BACKEND, LIVE)], frontend) == []


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped"])
def test_a_deploy_that_never_went_live_holds_the_suite(tmp_path: Path, conclusion: str) -> None:
    frontend = [run(6, FRONTEND, OLDER, conclusion), run(2, FRONTEND, OLDEST)]
    assert dispatched(tmp_path, [run(5, BACKEND, LIVE)], frontend) == []


def test_an_older_failure_that_a_later_deploy_replaced_is_ignored(tmp_path: Path) -> None:
    backend = [run(5, BACKEND, LIVE), run(3, BACKEND, OLDER, "failure")]
    assert dispatched(tmp_path, backend, [run(2, FRONTEND, OLDEST)], commits=COMMITS[2:]) == [LIVE]


def test_a_repeated_deploy_of_one_commit_is_judged_by_its_newest_run(tmp_path: Path) -> None:
    backend = [run(8, BACKEND, LIVE), run(5, BACKEND, LIVE, "failure")]
    assert dispatched(tmp_path, backend, [run(6, FRONTEND, LIVE)], commits=COMMITS[2:]) == [LIVE]


def test_a_deploy_older_than_the_listed_commits_still_counts(tmp_path: Path) -> None:
    unlisted = "f" * 40
    backend = [run(5, BACKEND, LIVE)]
    assert dispatched(tmp_path, backend, [run(1, FRONTEND, unlisted)], commits=COMMITS[2:]) == [LIVE]
    (tmp_path / "failed").mkdir()
    assert dispatched(tmp_path / "failed", backend, [run(1, FRONTEND, unlisted, "failure")], commits=COMMITS[2:]) == []


def test_nothing_is_dispatched_without_a_successful_deploy(tmp_path: Path) -> None:
    assert dispatched(tmp_path, [run(5, BACKEND, LIVE, "failure")], []) == []


def test_a_head_that_deploys_nothing_is_verified_once_its_push_run_yielded(tmp_path: Path) -> None:
    assert dispatched(tmp_path, [run(5, BACKEND, LIVE)], [run(6, FRONTEND, LIVE)], push_run="completed") == [HEAD]


@pytest.mark.parametrize(("push_run", "checks"), [(None, 0), ("in_progress", 0), ("completed", 1)])
def test_a_head_that_deploys_nothing_is_left_to_its_own_push_run(
    tmp_path: Path, push_run: str | None, checks: int
) -> None:
    sent = dispatched(tmp_path, [run(5, BACKEND, LIVE)], [run(6, FRONTEND, LIVE)], push_run=push_run, checks=checks)
    assert sent == []


def test_the_branch_head_is_verified_when_it_is_the_deployed_commit(tmp_path: Path) -> None:
    assert dispatched(tmp_path, [run(5, BACKEND, HEAD)], [run(6, FRONTEND, LIVE)]) == [HEAD]


@pytest.mark.parametrize("workflow", [BACKEND, FRONTEND])
def test_every_deploy_job_waits_for_its_turn(workflow: str) -> None:
    jobs = (WORKFLOWS / workflow).read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    blocks = dict(re.findall(r"^  ([\w-]+):\n((?:(?:    .*)?\n)+)", jobs, re.MULTILINE))
    assert "staging-turn.yml@" in blocks["turn"]
    assert "\n    if:" not in blocks["turn"]
    without = [
        name for name, block in blocks.items() if name != "turn" and not re.search(r"^    needs:", block, re.MULTILINE)
    ]
    assert without == []


def test_only_the_staging_suite_expects_deploys_to_take_turns() -> None:
    staging, production = (WORKFLOWS / "e2e.yml").read_text(encoding="utf-8").split("\n  production:\n", 1)
    assert "\n      staging-turns: true\n" in staging
    assert "staging-turns" not in production
