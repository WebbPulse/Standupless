"""The client release tag plan: which of the CLI, desktop and mobile a commit on main tags."""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "plan_client_tags.py"

MAIN_TIP = "m" * 40
STAGING_TIP = "s" * 40
HOTFIX_TIP = "h" * 40
RELEASE_PARENTS = [MAIN_TIP, STAGING_TIP]
TODAY_TAGS = ["desktop-v0.1.6", "mobile-v0.1.0", "mobile-v0.1.3"]


def load_script() -> ModuleType:
    """Import the repository-root script by path, since it lives outside the backend package."""
    spec = importlib.util.spec_from_file_location("plan_client_tags", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = load_script()


def plan(
    *,
    mode: str = "auto",
    parents: list[str] | None = None,
    versions: dict[str, tuple[str, str | None]] | None = None,
    all_tags: list[str] | None = None,
    tags_at_commit: list[str] | None = None,
) -> dict[str, tuple[str | None, str]]:
    """Run the plan with defaults that describe today's repository, keyed by client."""
    known = versions or {"cli": ("0.3.0", "0.3.0"), "desktop": ("0.1.7", "0.1.7")}
    planned = script.plan(
        mode=mode,
        parents=RELEASE_PARENTS if parents is None else parents,
        on_staging=lambda commit: commit == STAGING_TIP,
        versioned=lambda client: script.VersionedState(*known[client]),
        tags_at_commit=tags_at_commit or [],
        all_tags=TODAY_TAGS if all_tags is None else all_tags,
        mobile_floor=lambda: (0, 1, 1),
    )
    return {entry.client: (entry.tag, entry.reason) for entry in planned}


def tags_of(result: dict[str, tuple[str | None, str]]) -> list[str]:
    """List the tags a plan creates."""
    return [tag for tag, _ in result.values() if tag]


def test_a_release_without_version_bumps_tags_only_mobile() -> None:
    result = plan()
    assert tags_of(result) == ["mobile-v0.1.4"]
    assert "not bumped" in result["cli"][1]
    assert "not bumped" in result["desktop"][1]


def test_an_untagged_version_that_this_release_did_not_bump_is_left_alone() -> None:
    result = plan(versions={"cli": ("0.3.0", "0.3.0"), "desktop": ("0.1.7", "0.1.7")}, all_tags=[])
    assert result["cli"][0] is None
    assert result["desktop"][0] is None


def test_a_release_that_bumps_desktop_tags_desktop_and_mobile() -> None:
    result = plan(versions={"cli": ("0.3.0", "0.3.0"), "desktop": ("0.1.8", "0.1.7")})
    assert tags_of(result) == ["desktop-v0.1.8", "mobile-v0.1.4"]


def test_a_release_that_bumps_every_client_tags_all_three() -> None:
    result = plan(versions={"cli": ("0.4.0", "0.3.0"), "desktop": ("0.1.8", "0.1.7")})
    assert tags_of(result) == ["cli-v0.4.0", "desktop-v0.1.8", "mobile-v0.1.4"]


def test_a_client_added_in_this_release_is_tagged() -> None:
    result = plan(versions={"cli": ("0.1.0", None), "desktop": ("0.1.7", "0.1.7")})
    assert result["cli"][0] == "cli-v0.1.0"


def test_a_bumped_version_that_is_already_tagged_is_not_tagged_again() -> None:
    result = plan(
        versions={"cli": ("0.3.0", "0.3.0"), "desktop": ("0.1.6", "0.1.5")},
        all_tags=TODAY_TAGS,
    )
    assert result["desktop"] == (None, "desktop-v0.1.6 already exists")


def test_a_squash_merged_hotfix_tags_nothing() -> None:
    result = plan(parents=[MAIN_TIP], versions={"cli": ("0.4.0", "0.3.0"), "desktop": ("0.1.8", "0.1.7")})
    assert tags_of(result) == []
    assert all("not a merge commit" in reason for _, reason in result.values())


def test_a_merged_branch_that_is_not_on_staging_tags_nothing() -> None:
    result = plan(parents=[MAIN_TIP, HOTFIX_TIP])
    assert tags_of(result) == []
    assert all("not on staging" in reason for _, reason in result.values())


def test_a_release_merge_that_already_has_a_mobile_tag_skips_only_mobile() -> None:
    result = plan(
        versions={"cli": ("0.4.0", "0.3.0"), "desktop": ("0.1.7", "0.1.7")},
        tags_at_commit=["mobile-v0.1.4"],
    )
    assert tags_of(result) == ["cli-v0.4.0"]


def test_a_dispatch_for_one_client_tags_its_manifest_version_without_a_bump() -> None:
    result = plan(mode="desktop", parents=[MAIN_TIP])
    assert result == {"desktop": ("desktop-v0.1.7", "requested by dispatch")}


def test_a_dispatch_for_mobile_tags_without_a_release_merge() -> None:
    result = plan(mode="mobile", parents=[MAIN_TIP])
    assert result == {"mobile": ("mobile-v0.1.4", "release to main")}


def test_a_manifest_version_that_is_not_plain_semver_is_refused() -> None:
    with pytest.raises(ValueError, match="is not X.Y.Z"):
        plan(versions={"cli": ("0.4.0-rc1", "0.3.0"), "desktop": ("0.1.7", "0.1.7")})


def run_git(repo: Path, *args: str) -> str:
    """Run git in the scratch repository and return its output."""
    result = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)
    return result.stdout.strip()


def write_manifests(repo: Path, *, cli: str, desktop: str, mobile: str) -> None:
    """Write the three client manifests at the given versions."""
    for name in ("cli", "desktop", "mobile"):
        (repo / name).mkdir(exist_ok=True)
    (repo / "cli" / "pyproject.toml").write_text(f'[project]\nname = "cli"\nversion = "{cli}"\n', encoding="utf-8")
    (repo / "desktop" / "package.json").write_text(json.dumps({"version": desktop}), encoding="utf-8")
    (repo / "mobile" / "package.json").write_text(json.dumps({"version": mobile}), encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Build a repository with main, staging, all three manifests and a mobile tag."""
    root = tmp_path / "repo"
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main")
    run_git(root, "config", "user.email", "ci@example.com")
    run_git(root, "config", "user.name", "CI")
    run_git(root, "config", "commit.gpgsign", "false")
    run_git(root, "config", "tag.gpgsign", "false")
    write_manifests(root, cli="0.3.0", desktop="0.1.7", mobile="0.1.1")
    run_git(root, "add", ".")
    run_git(root, "commit", "-q", "-m", "base")
    run_git(root, "tag", "-a", "mobile-v0.1.1", "-m", "mobile-v0.1.1")
    run_git(root, "branch", "staging")
    monkeypatch.chdir(root)
    return root


def release(repo: Path, *, cli: str, desktop: str) -> str:
    """Commit manifest versions on staging, merge staging into main as a release and return the merge."""
    run_git(repo, "checkout", "-q", "staging")
    write_manifests(repo, cli=cli, desktop=desktop, mobile="0.1.1")
    run_git(repo, "commit", "-q", "--allow-empty", "-am", "change on staging")
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "merge", "-q", "--no-ff", "staging", "-m", "Merge pull request #1 from WebbPulse/staging")
    return run_git(repo, "rev-parse", "HEAD")


def run_main(sha: str, *extra: str) -> tuple[list[str], list[str]]:
    """Run the script's entry point and return its tags and its reason lines."""
    out = io.StringIO()
    with redirect_stdout(out):
        assert script.main(["--sha", sha, "--staging-ref", "staging", *extra]) == 0
    first, *reasons = out.getvalue().splitlines()
    assert first.startswith("tags=")
    return json.loads(first.removeprefix("tags=")), reasons


def test_main_tags_mobile_and_the_bumped_desktop_on_a_release_merge(repo: Path) -> None:
    merge = release(repo, cli="0.3.0", desktop="0.1.8")
    tags, reasons = run_main(merge)
    assert tags == ["desktop-v0.1.8", "mobile-v0.1.2"]
    assert any(line.startswith("cli: ") and "not bumped" in line for line in reasons)


def test_main_tags_only_mobile_when_no_version_was_bumped(repo: Path) -> None:
    merge = release(repo, cli="0.3.0", desktop="0.1.7")
    assert run_main(merge)[0] == ["mobile-v0.1.2"]


def test_main_tags_nothing_on_a_squashed_commit(repo: Path) -> None:
    write_manifests(repo, cli="0.4.0", desktop="0.1.8", mobile="0.1.1")
    run_git(repo, "commit", "-q", "-am", "squashed hotfix")
    assert run_main(run_git(repo, "rev-parse", "HEAD"))[0] == []


def test_main_plans_one_client_for_a_dispatch(repo: Path) -> None:
    sha = run_git(repo, "rev-parse", "HEAD")
    assert run_main(sha, "--client", "cli")[0] == ["cli-v0.3.0"]
