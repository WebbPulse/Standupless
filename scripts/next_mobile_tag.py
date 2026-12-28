"""Decide the `mobile-v*` tag a release to main gets, so every release cuts a TestFlight build.

Run from the repository root with the full history and tags fetched:

    python3 -I scripts/next_mobile_tag.py --sha <commit> --require-release-merge

It prints `tag=<tag>` and `reason=<text>` lines for `$GITHUB_OUTPUT`. `tag` is empty when the
commit must not be tagged: it is not a release merge, or it already carries a `mobile-v*` tag.

`plan_client_tags.py` applies the same decision to the desktop app by passing its tag prefix.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

TAG_PREFIX = "mobile-v"
VERSION_PATTERN = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")

Version = tuple[int, int, int]
MERGE_PARENTS = 2


@dataclass(frozen=True)
class Decision:
    """The outcome for one commit.

    Attributes:
        tag: The tag to create, or None when the commit gets no tag.
        reason: Why, for the run log.
    """

    tag: str | None
    reason: str


def parse_version(text: str) -> Version | None:
    """Parse a plain `X.Y.Z` version.

    Args:
        text: The version text, without any tag prefix.

    Returns:
        The version as a tuple, or None when the text is not exactly `X.Y.Z`.
    """
    match = VERSION_PATTERN.match(text)
    if match is None:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def tag_version(tag: str, prefix: str = TAG_PREFIX) -> Version | None:
    """Read the version out of a client tag such as `mobile-vX.Y.Z`.

    Args:
        tag: A tag name.
        prefix: The client's tag prefix, such as `mobile-v`.

    Returns:
        The version, or None when the tag is not a well formed tag of that client.
    """
    if not tag.startswith(prefix):
        return None
    return parse_version(tag[len(prefix) :])


def format_tag(version: Version, prefix: str = TAG_PREFIX) -> str:
    """Render a version as a client's tag.

    Args:
        version: The version to render.
        prefix: The client's tag prefix, such as `mobile-v`.

    Returns:
        The tag name, such as `mobile-v0.1.2`.
    """
    return f"{prefix}{version[0]}.{version[1]}.{version[2]}"


def next_version(tags: Iterable[str], floor: Version, prefix: str = TAG_PREFIX) -> Version:
    """Compute the version a client's next tag carries.

    It is a patch bump of the client's newest well formed tag. When its `package.json` was bumped
    past every tag, that version wins, so a hand bump of the minor or major version is honoured.

    Args:
        tags: Every existing tag name; ones that are not the client's are ignored.
        floor: The version in the client's `package.json`.
        prefix: The client's tag prefix, such as `mobile-v`.

    Returns:
        The next version, always newer than every existing tag of the client.
    """
    versions = [version for tag in tags if (version := tag_version(tag, prefix)) is not None]
    if not versions:
        return floor
    latest = max(versions)
    if floor > latest:
        return floor
    return (latest[0], latest[1], latest[2] + 1)


def decide(
    *,
    parents: Sequence[str],
    on_staging: Callable[[str], bool],
    tags_at_commit: Iterable[str],
    all_tags: Iterable[str],
    floor: Version,
    require_release_merge: bool,
    prefix: str = TAG_PREFIX,
) -> Decision:
    """Decide whether a commit gets a client's tag, and which.

    A release merge is a merge commit whose second parent is on staging: the staging to main
    release pull request, merged as a merge commit by a person or by the nightly auto-release.
    Squash merged hotfixes have one parent, and a merged hotfix branch is not on staging.

    Args:
        parents: The commit's parent SHAs, first parent first.
        on_staging: Reports whether a commit is reachable from staging.
        tags_at_commit: Tags that already point at the commit.
        all_tags: Every tag in the repository.
        floor: The version in the client's `package.json`.
        require_release_merge: Tag only a release merge, as on a push to main.
        prefix: The client's tag prefix, such as `mobile-v`.

    Returns:
        The decision.
    """
    existing = sorted(tag for tag in tags_at_commit if tag_version(tag, prefix) is not None)
    if existing:
        return Decision(None, f"already tagged {', '.join(existing)}")
    if require_release_merge:
        if len(parents) != MERGE_PARENTS:
            return Decision(None, f"not a merge commit ({len(parents)} parents)")
        if not on_staging(parents[1]):
            return Decision(None, f"second parent {parents[1]} is not on staging")
    return Decision(format_tag(next_version(all_tags, floor, prefix), prefix), "release to main")


def git(*args: str) -> str:
    """Run git and return its standard output.

    Args:
        *args: Arguments after `git`.

    Returns:
        The output, stripped.

    Raises:
        subprocess.CalledProcessError: When git fails.
    """
    result = subprocess.run(["git", *args], check=True, capture_output=True, text=True)
    return result.stdout.strip()


def is_ancestor(commit: str, ref: str) -> bool:
    """Report whether a commit is reachable from a ref.

    Args:
        commit: The commit SHA.
        ref: The ref to search from, such as `origin/staging`.

    Returns:
        True when the commit is an ancestor of, or equal to, the ref.

    Raises:
        subprocess.CalledProcessError: When git fails for a reason other than "not an ancestor".
    """
    result = subprocess.run(["git", "merge-base", "--is-ancestor", commit, ref], check=False)
    if result.returncode in {0, 1}:
        return result.returncode == 0
    raise subprocess.CalledProcessError(result.returncode, result.args)


def read_floor(package_json: Path) -> Version:
    """Read the app version from a client's `package.json`.

    Args:
        package_json: The path to the manifest.

    Returns:
        Its version.

    Raises:
        ValueError: When the version is not `X.Y.Z`.
    """
    raw = json.loads(package_json.read_text(encoding="utf-8")).get("version", "")
    version = parse_version(raw) if isinstance(raw, str) else None
    if version is None:
        msg = f"{package_json} version {raw!r} is not X.Y.Z"
        raise ValueError(msg)
    return version


def main(argv: Sequence[str] | None = None) -> int:
    """Print the decision for one commit as `$GITHUB_OUTPUT` lines.

    Args:
        argv: Command line arguments; None reads `sys.argv`.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", required=True, help="The commit to decide for.")
    parser.add_argument("--staging-ref", default="origin/staging", help="The staging ref.")
    parser.add_argument("--package-json", type=Path, default=Path("mobile/package.json"))
    parser.add_argument(
        "--require-release-merge",
        action="store_true",
        help="Tag only a merge commit whose second parent is on staging.",
    )
    args = parser.parse_args(argv)
    sha: str = args.sha
    staging_ref: str = args.staging_ref
    parents = git("rev-list", "--parents", "-n", "1", sha).split()[1:]
    decision = decide(
        parents=parents,
        on_staging=lambda commit: is_ancestor(commit, staging_ref),
        tags_at_commit=git("tag", "--points-at", sha, "--list", f"{TAG_PREFIX}*").split(),
        all_tags=git("tag", "--list", f"{TAG_PREFIX}*").split(),
        floor=read_floor(args.package_json),
        require_release_merge=bool(args.require_release_merge),
    )
    sys.stdout.write(f"tag={decision.tag or ''}\nreason={decision.reason}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
