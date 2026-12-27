"""The release-to-main mobile tag decision: which commits get a `mobile-v*` tag, and which tag."""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
from collections.abc import Callable
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "next_mobile_tag.py"

STAGING_TIP = "s" * 40
MAIN_TIP = "m" * 40
HOTFIX_TIP = "h" * 40


def load_script() -> ModuleType:
    """Import the repository-root script by path, since it lives outside the backend package."""
    spec = importlib.util.spec_from_file_location("next_mobile_tag", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = load_script()


def only_staging(commit: str) -> bool:
    """Report the fake staging tip as the only commit on staging."""
    return commit == STAGING_TIP


def decide(
    *,
    parents: list[str],
    tags_at_commit: list[str] | None = None,
    all_tags: list[str] | None = None,
    floor: tuple[int, int, int] = (0, 1, 1),
    require_release_merge: bool = True,
    on_staging: Callable[[str], bool] = only_staging,
) -> tuple[str | None, str]:
    """Run the decision with defaults that describe today's repository."""
    decision = script.decide(
        parents=parents,
        on_staging=on_staging,
        tags_at_commit=tags_at_commit or [],
        all_tags=["mobile-v0.1.0", "mobile-v0.1.1", "desktop-v0.1.6"] if all_tags is None else all_tags,
        floor=floor,
        require_release_merge=require_release_merge,
    )
    return decision.tag, decision.reason


def test_a_release_merge_gets_a_patch_bump_of_the_newest_tag() -> None:
    tag, _ = decide(parents=[MAIN_TIP, STAGING_TIP])
    assert tag == "mobile-v0.1.2"


def test_the_newest_tag_is_compared_as_a_version_not_as_text() -> None:
    tag, _ = decide(parents=[MAIN_TIP, STAGING_TIP], all_tags=["mobile-v0.1.9", "mobile-v0.1.10"])
    assert tag == "mobile-v0.1.11"


def test_malformed_mobile_tags_are_ignored() -> None:
    tag, _ = decide(parents=[MAIN_TIP, STAGING_TIP], all_tags=["mobile-v0.1.1", "mobile-v9.9", "mobile-vx"])
    assert tag == "mobile-v0.1.2"


def test_a_hand_bumped_package_version_wins_over_the_patch_bump() -> None:
    tag, _ = decide(parents=[MAIN_TIP, STAGING_TIP], floor=(0, 2, 0))
    assert tag == "mobile-v0.2.0"


def test_a_package_version_behind_the_tags_does_not_hold_the_tag_back() -> None:
    tag, _ = decide(parents=[MAIN_TIP, STAGING_TIP], all_tags=["mobile-v0.3.4"], floor=(0, 1, 1))
    assert tag == "mobile-v0.3.5"


def test_the_first_tag_is_the_package_version() -> None:
    tag, _ = decide(parents=[MAIN_TIP, STAGING_TIP], all_tags=[], floor=(0, 1, 1))
    assert tag == "mobile-v0.1.1"


def test_a_commit_that_already_has_a_mobile_tag_gets_none() -> None:
    tag, reason = decide(parents=[MAIN_TIP, STAGING_TIP], tags_at_commit=["mobile-v0.1.2"])
    assert tag is None
    assert "mobile-v0.1.2" in reason


def test_other_client_tags_on_the_commit_do_not_block_the_mobile_tag() -> None:
    tag, _ = decide(parents=[MAIN_TIP, STAGING_TIP], tags_at_commit=["desktop-v0.1.7"])
    assert tag == "mobile-v0.1.2"


def test_a_squash_merged_hotfix_gets_none() -> None:
    tag, reason = decide(parents=[MAIN_TIP])
    assert tag is None
    assert "1 parents" in reason


def test_a_merged_branch_that_is_not_on_staging_gets_none() -> None:
    tag, reason = decide(parents=[MAIN_TIP, HOTFIX_TIP])
    assert tag is None
    assert "not on staging" in reason


def test_a_manual_dispatch_tags_without_a_release_merge() -> None:
    tag, _ = decide(parents=[MAIN_TIP], require_release_merge=False)
    assert tag == "mobile-v0.1.2"


def test_a_manual_dispatch_still_refuses_a_commit_that_is_already_tagged() -> None:
    tag, _ = decide(parents=[MAIN_TIP], tags_at_commit=["mobile-v0.1.1"], require_release_merge=False)
    assert tag is None


def test_read_floor_refuses_a_version_that_is_not_plain_semver(tmp_path: Path) -> None:
    manifest = tmp_path / "package.json"
    manifest.write_text(json.dumps({"version": "0.1.1-beta"}), encoding="utf-8")
    with pytest.raises(ValueError, match="is not X.Y.Z"):
        script.read_floor(manifest)


def run_git(repo: Path, *args: str) -> str:
    """Run git in the scratch repository and return its output."""
    result = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)
    return result.stdout.strip()


def commit(repo: Path, message: str) -> str:
    """Make an empty commit and return its SHA."""
    run_git(repo, "commit", "--allow-empty", "-q", "-m", message)
    return run_git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Build a repository with main, staging and a mobile tag, and run from inside it."""
    root = tmp_path / "repo"
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main")
    run_git(root, "config", "user.email", "ci@example.com")
    run_git(root, "config", "user.name", "CI")
    run_git(root, "config", "commit.gpgsign", "false")
    run_git(root, "config", "tag.gpgsign", "false")
    (root / "mobile").mkdir()
    (root / "mobile" / "package.json").write_text(json.dumps({"version": "0.1.1"}), encoding="utf-8")
    run_git(root, "add", ".")
    commit(root, "base")
    run_git(root, "tag", "-a", "mobile-v0.1.1", "-m", "mobile-v0.1.1")
    run_git(root, "branch", "staging")
    monkeypatch.chdir(root)
    return root


def run_main(sha: str, *extra: str) -> dict[str, str]:
    """Run the script's entry point and parse its output lines."""
    out = io.StringIO()
    with redirect_stdout(out):
        assert script.main(["--sha", sha, "--staging-ref", "staging", *extra]) == 0
    return dict(line.split("=", 1) for line in out.getvalue().splitlines())


def test_main_tags_a_release_merge_from_staging(repo: Path) -> None:
    run_git(repo, "checkout", "-q", "staging")
    commit(repo, "feature on staging")
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "merge", "-q", "--no-ff", "staging", "-m", "Merge pull request #1 from WebbPulse/staging")
    merge = run_git(repo, "rev-parse", "HEAD")
    assert run_main(merge, "--require-release-merge")["tag"] == "mobile-v0.1.2"


def test_main_skips_a_release_merge_that_is_already_tagged(repo: Path) -> None:
    run_git(repo, "checkout", "-q", "staging")
    commit(repo, "feature on staging")
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "merge", "-q", "--no-ff", "staging", "-m", "release")
    run_git(repo, "tag", "-a", "mobile-v0.1.2", "-m", "mobile-v0.1.2")
    merge = run_git(repo, "rev-parse", "HEAD")
    assert run_main(merge, "--require-release-merge")["tag"] == ""


def test_main_skips_a_hotfix_branch_merged_into_main(repo: Path) -> None:
    run_git(repo, "checkout", "-q", "-b", "hotfix", "main")
    commit(repo, "hotfix")
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "merge", "-q", "--no-ff", "hotfix", "-m", "hotfix")
    merge = run_git(repo, "rev-parse", "HEAD")
    output = run_main(merge, "--require-release-merge")
    assert output["tag"] == ""
    assert "not on staging" in output["reason"]


def test_main_skips_a_squashed_commit_on_main(repo: Path) -> None:
    sha = commit(repo, "squashed hotfix")
    assert run_main(sha, "--require-release-merge")["tag"] == ""
