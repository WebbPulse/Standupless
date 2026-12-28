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

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts" / "plan_client_tags.py"
WORKFLOW = ROOT / ".github" / "workflows" / "tag-client-release.yml"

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
    cli: tuple[str, str | None] = ("0.3.0", "0.3.0"),
    desktop: tuple[int, int, int] = (0, 1, 7),
    all_tags: list[str] | None = None,
    tags_at_commit: list[str] | None = None,
) -> dict[str, tuple[str | None, str]]:
    """Run the plan with defaults that describe today's repository, keyed by client."""
    floors = {"desktop": desktop, "mobile": (0, 1, 1)}
    planned = script.plan(
        mode=mode,
        parents=RELEASE_PARENTS if parents is None else parents,
        on_staging=lambda commit: commit == STAGING_TIP,
        cli_state=lambda: script.VersionedState(*cli),
        tags_at_commit=tags_at_commit or [],
        all_tags=TODAY_TAGS if all_tags is None else all_tags,
        floor=lambda client: floors[client],
    )
    return {entry.client: (entry.tag, entry.reason) for entry in planned}


def tags_of(result: dict[str, tuple[str | None, str]]) -> list[str]:
    """List the tags a plan creates."""
    return [tag for tag, _ in result.values() if tag]


def test_a_release_without_version_bumps_tags_desktop_and_mobile() -> None:
    result = plan()
    assert tags_of(result) == ["desktop-v0.1.7", "mobile-v0.1.4"]
    assert "not bumped" in result["cli"][1]


def test_an_untagged_cli_version_that_this_release_did_not_bump_is_left_alone() -> None:
    assert plan(all_tags=[])["cli"][0] is None


def test_a_release_that_bumps_the_cli_tags_all_three() -> None:
    assert tags_of(plan(cli=("0.4.0", "0.3.0"))) == ["cli-v0.4.0", "desktop-v0.1.7", "mobile-v0.1.4"]


def test_a_cli_added_in_this_release_is_tagged() -> None:
    assert plan(cli=("0.1.0", None))["cli"][0] == "cli-v0.1.0"


def test_a_bumped_cli_version_that_is_already_tagged_is_not_tagged_again() -> None:
    result = plan(cli=("0.4.0", "0.3.0"), all_tags=[*TODAY_TAGS, "cli-v0.4.0"])
    assert result["cli"] == (None, "cli-v0.4.0 already exists")


def test_two_releases_without_a_manifest_change_tag_increasing_desktop_versions() -> None:
    first = plan()["desktop"][0]
    second = plan(all_tags=[*TODAY_TAGS, str(first)])["desktop"][0]
    assert (first, second) == ("desktop-v0.1.7", "desktop-v0.1.8")


@pytest.mark.parametrize(
    ("manifest", "expected"),
    [((0, 2, 0), "desktop-v0.2.0"), ((1, 0, 0), "desktop-v1.0.0")],
)
def test_a_desktop_minor_or_major_bump_wins(manifest: tuple[int, int, int], expected: str) -> None:
    assert plan(desktop=manifest)["desktop"][0] == expected


def test_a_desktop_manifest_behind_the_tags_never_reuses_a_tag() -> None:
    tags = ["desktop-v0.1.7", "desktop-v0.1.9", "desktop-v0.1.10", "mobile-v3.0.0"]
    assert plan(desktop=(0, 1, 7), all_tags=tags)["desktop"][0] == "desktop-v0.1.11"


def test_a_squash_merged_hotfix_tags_nothing() -> None:
    result = plan(parents=[MAIN_TIP], cli=("0.4.0", "0.3.0"), desktop=(0, 2, 0))
    assert tags_of(result) == []
    assert all("not a merge commit" in reason for _, reason in result.values())


def test_a_merged_branch_that_is_not_on_staging_tags_nothing() -> None:
    result = plan(parents=[MAIN_TIP, HOTFIX_TIP])
    assert tags_of(result) == []
    assert all("not on staging" in reason for _, reason in result.values())


def test_a_release_merge_that_already_has_a_mobile_tag_skips_only_mobile() -> None:
    result = plan(cli=("0.4.0", "0.3.0"), tags_at_commit=["mobile-v0.1.4"])
    assert tags_of(result) == ["cli-v0.4.0", "desktop-v0.1.7"]


def test_a_release_merge_that_already_has_a_desktop_tag_skips_only_desktop() -> None:
    result = plan(tags_at_commit=["desktop-v0.1.6"])
    assert tags_of(result) == ["mobile-v0.1.4"]
    assert result["desktop"][1] == "already tagged desktop-v0.1.6"


def test_a_dispatch_for_the_cli_tags_its_manifest_version_without_a_bump() -> None:
    result = plan(mode="cli", parents=[MAIN_TIP])
    assert result == {"cli": ("cli-v0.3.0", "requested by dispatch")}


@pytest.mark.parametrize(("client", "tag"), [("desktop", "desktop-v0.1.7"), ("mobile", "mobile-v0.1.4")])
def test_a_dispatch_for_desktop_or_mobile_tags_without_a_release_merge(client: str, tag: str) -> None:
    assert plan(mode=client, parents=[MAIN_TIP]) == {client: (tag, "release to main")}


def test_a_cli_version_that_is_not_plain_semver_is_refused() -> None:
    with pytest.raises(ValueError, match="is not X.Y.Z"):
        plan(cli=("0.4.0-rc1", "0.3.0"))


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
    merge = release(repo, cli="0.3.0", desktop="0.2.0")
    tags, reasons = run_main(merge)
    assert tags == ["desktop-v0.2.0", "mobile-v0.1.2"]
    assert any(line.startswith("cli: ") and "not bumped" in line for line in reasons)


def test_main_tags_the_next_desktop_patch_on_each_release_and_moves_no_tag(repo: Path) -> None:
    planned: list[list[str]] = []
    targets: dict[str, str] = {}
    for _ in range(2):
        merge = release(repo, cli="0.3.0", desktop="0.1.7")
        tags, _reasons = run_main(merge)
        planned.append(tags)
        for tag in tags:
            run_git(repo, "tag", "-a", tag, "-m", tag)
            targets[tag] = merge
        assert run_main(merge)[0] == []
    assert planned == [["desktop-v0.1.7", "mobile-v0.1.2"], ["desktop-v0.1.8", "mobile-v0.1.3"]]
    assert {tag: run_git(repo, "rev-parse", f"{tag}^{{commit}}") for tag in targets} == targets


def tag_commit(repo: Path, sha: str, tags: list[str]) -> None:
    """Create annotated tags at a commit, failing when one already exists, as the tag job does."""
    for tag in tags:
        run_git(repo, "tag", "-a", tag, sha, "-m", tag)


def test_two_releases_merged_before_either_is_tagged_both_get_increasing_tags(repo: Path) -> None:
    first = release(repo, cli="0.3.0", desktop="0.1.7")
    second = release(repo, cli="0.3.0", desktop="0.1.7")
    first_tags, _ = run_main(first)
    tag_commit(repo, first, first_tags)
    second_tags, _ = run_main(second)
    tag_commit(repo, second, second_tags)
    assert first_tags == ["desktop-v0.1.7", "mobile-v0.1.2"]
    assert second_tags == ["desktop-v0.1.8", "mobile-v0.1.3"]
    assert run_git(repo, "tag", "--points-at", first).split() == first_tags
    assert run_git(repo, "tag", "--points-at", second).split() == second_tags


def test_a_version_already_tagged_elsewhere_is_skipped_and_its_tag_stays_put(repo: Path) -> None:
    base = run_git(repo, "rev-parse", "HEAD")
    taken = ["desktop-v0.1.7", "mobile-v0.1.2"]
    tag_commit(repo, base, taken)
    merge = release(repo, cli="0.3.0", desktop="0.1.7")
    tags, _ = run_main(merge)
    tag_commit(repo, merge, tags)
    assert tags == ["desktop-v0.1.8", "mobile-v0.1.3"]
    assert {run_git(repo, "rev-parse", f"{tag}^{{commit}}") for tag in taken} == {base}


def test_the_tag_workflow_queues_every_run_in_one_group() -> None:
    expected = "\nconcurrency:\n  group: tag-client-release\n  cancel-in-progress: false\n  queue: max\n"
    assert expected in WORKFLOW.read_text(encoding="utf-8")


def test_main_tags_nothing_on_a_squashed_commit(repo: Path) -> None:
    write_manifests(repo, cli="0.4.0", desktop="0.1.8", mobile="0.1.1")
    run_git(repo, "commit", "-q", "-am", "squashed hotfix")
    assert run_main(run_git(repo, "rev-parse", "HEAD"))[0] == []


def test_main_plans_one_client_for_a_dispatch(repo: Path) -> None:
    sha = run_git(repo, "rev-parse", "HEAD")
    assert run_main(sha, "--client", "cli")[0] == ["cli-v0.3.0"]
