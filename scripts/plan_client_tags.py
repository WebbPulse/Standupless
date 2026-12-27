"""Plan the client release tags a commit on main gets: `cli-v*`, `desktop-v*` and `mobile-v*`.

Run from the repository root with the full history and tags fetched:

    python3 -I scripts/plan_client_tags.py --sha <commit> --client auto

`--client auto` is what a push to main and a dispatch without inputs run, so a release merged
by the nightly auto-release and one merged by the promote workflow tag the same clients. It tags
only a release merge: a merge commit whose second parent is on staging. Mobile follows
`next_mobile_tag.py`, so every release cuts a TestFlight build. The CLI and desktop are tagged
when the release bumped their manifest version and that version has no tag yet, so a release
that changes neither version publishes neither client.

`--client cli`, `desktop` or `mobile` plans that one client as a hand dispatch does: the CLI and
desktop get the tag of their manifest version, and mobile is tagged without a release merge.

It prints a `tags=<JSON list>` line for `$GITHUB_OUTPUT`, then one `<client>: <reason>` line per
client for the run log.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, get_args

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from types import ModuleType

Client = Literal["cli", "desktop", "mobile"]
VersionedClient = Literal["cli", "desktop"]
Mode = Literal["auto", "cli", "desktop", "mobile"]

CLIENTS: tuple[Client, ...] = get_args(Client)
MODES: tuple[Mode, ...] = get_args(Mode)
MANIFESTS: Mapping[VersionedClient, str] = {
    "cli": "cli/pyproject.toml",
    "desktop": "desktop/package.json",
}
MOBILE_MANIFEST = "mobile/package.json"
MERGE_PARENTS = 2


def load_mobile_planner() -> ModuleType:
    """Import `next_mobile_tag.py` from beside this script.

    The scripts run with `python3 -I`, which keeps the script's directory off `sys.path`, so the
    sibling is loaded by path.

    Returns:
        The `next_mobile_tag` module.

    Raises:
        ImportError: When the sibling script cannot be loaded.
    """
    path = Path(__file__).resolve().parent / "next_mobile_tag.py"
    spec = importlib.util.spec_from_file_location("next_mobile_tag", path)
    if spec is None or spec.loader is None:
        msg = f"cannot load {path}"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mobile_planner = load_mobile_planner()


@dataclass(frozen=True)
class Planned:
    """The outcome for one client.

    Attributes:
        client: The client planned.
        tag: The tag to create, or None when the client gets no tag.
        reason: Why, for the run log.
    """

    client: Client
    tag: str | None
    reason: str


@dataclass(frozen=True)
class VersionedState:
    """What the planner knows about the CLI or desktop at the commit.

    Attributes:
        version: The manifest version at the commit.
        previous: The manifest version at the commit's first parent, or None when it had none.
    """

    version: str
    previous: str | None


def check_version(client: VersionedClient, version: str) -> None:
    """Refuse a manifest version that is not plain `X.Y.Z`.

    Args:
        client: The client the version belongs to.
        version: The version text.

    Raises:
        ValueError: When the version is not `X.Y.Z`.
    """
    if mobile_planner.parse_version(version) is None:
        msg = f"{client} version {version!r} is not X.Y.Z"
        raise ValueError(msg)


def plan_versioned(
    client: VersionedClient,
    state: VersionedState,
    existing_tags: Iterable[str],
    *,
    auto: bool,
) -> Planned:
    """Plan the CLI or desktop tag.

    Args:
        client: The client.
        state: Its manifest version at the commit and at the first parent.
        existing_tags: Every tag in the repository.
        auto: Tag only a version this commit bumped and nobody tagged yet, as on a release.

    Returns:
        The plan for the client.

    Raises:
        ValueError: When the manifest version is not `X.Y.Z`.
    """
    check_version(client, state.version)
    tag = f"{client}-v{state.version}"
    if not auto:
        return Planned(client, tag, "requested by dispatch")
    if state.previous == state.version:
        return Planned(client, None, f"version {state.version} was not bumped in this release")
    if tag in set(existing_tags):
        return Planned(client, None, f"{tag} already exists")
    return Planned(client, tag, f"release bumped the version to {state.version}")


def is_release_merge(parents: Sequence[str], on_staging: Callable[[str], bool]) -> str | None:
    """Explain why a commit is not a release merge.

    Args:
        parents: The commit's parent SHAs, first parent first.
        on_staging: Reports whether a commit is reachable from staging.

    Returns:
        None for a release merge, otherwise the reason it is not one.
    """
    if len(parents) != MERGE_PARENTS:
        return f"not a merge commit ({len(parents)} parents)"
    if not on_staging(parents[1]):
        return f"second parent {parents[1]} is not on staging"
    return None


def plan(  # noqa: PLR0913
    *,
    mode: Mode,
    parents: Sequence[str],
    on_staging: Callable[[str], bool],
    versioned: Callable[[VersionedClient], VersionedState],
    tags_at_commit: Iterable[str],
    all_tags: Iterable[str],
    mobile_floor: Callable[[], tuple[int, int, int]],
) -> list[Planned]:
    """Plan the tags for one commit.

    Args:
        mode: `auto` for a release, or the one client a dispatch asked for.
        parents: The commit's parent SHAs, first parent first.
        on_staging: Reports whether a commit is reachable from staging.
        versioned: Reads the CLI or desktop manifest version at the commit and its first parent.
        tags_at_commit: Tags that already point at the commit.
        all_tags: Every tag in the repository.
        mobile_floor: Reads the version in `mobile/package.json`.

    Returns:
        One plan per client considered, in `CLIENTS` order.

    Raises:
        ValueError: When a manifest version read is not `X.Y.Z`.
    """
    tags = list(all_tags)
    at_commit = list(tags_at_commit)
    auto = mode == "auto"
    clients = CLIENTS if auto else (mode,)
    if auto and (refusal := is_release_merge(parents, on_staging)) is not None:
        return [Planned(client, None, refusal) for client in clients]
    planned: list[Planned] = []
    for client in clients:
        if client == "mobile":
            decision = mobile_planner.decide(
                parents=parents,
                on_staging=on_staging,
                tags_at_commit=at_commit,
                all_tags=tags,
                floor=mobile_floor(),
                require_release_merge=auto,
            )
            planned.append(Planned(client, decision.tag, decision.reason))
        else:
            planned.append(plan_versioned(client, versioned(client), tags, auto=auto))
    return planned


def git(*args: str) -> str:
    """Run git and return its standard output.

    Args:
        *args: Arguments after `git`.

    Returns:
        The output, stripped.

    Raises:
        subprocess.CalledProcessError: When git fails.
    """
    result = subprocess.run(["git", *args], check=True, capture_output=True, text=True)  # noqa: S603, S607
    return result.stdout.strip()


def show(revision: str, path: str) -> str | None:
    """Read a file at a revision.

    Args:
        revision: The commit to read at.
        path: The repository-relative path.

    Returns:
        The file's text, or None when the file does not exist at that revision.
    """
    result = subprocess.run(  # noqa: S603
        ["git", "show", f"{revision}:{path}"],  # noqa: S607
        check=False,
        capture_output=True,
        text=True,
    )
    return result.stdout if result.returncode == 0 else None


def manifest_version(client: VersionedClient, text: str) -> str:
    """Read the version out of a CLI or desktop manifest.

    Args:
        client: Which manifest this is.
        text: The manifest's contents.

    Returns:
        The version text, empty when the manifest has none.
    """
    if client == "cli":
        project = tomllib.loads(text).get("project", {})
        version = project.get("version", "") if isinstance(project, dict) else ""
    else:
        loaded = json.loads(text)
        version = loaded.get("version", "") if isinstance(loaded, dict) else ""
    return version if isinstance(version, str) else ""


def read_versioned(client: VersionedClient, sha: str, parents: Sequence[str]) -> VersionedState:
    """Read a CLI or desktop manifest version at a commit and at its first parent.

    Args:
        client: The client.
        sha: The commit.
        parents: The commit's parent SHAs, first parent first.

    Returns:
        The versions.

    Raises:
        ValueError: When the manifest is missing at the commit.
    """
    path = MANIFESTS[client]
    current = show(sha, path)
    if current is None:
        msg = f"{path} does not exist at {sha}"
        raise ValueError(msg)
    previous = show(parents[0], path) if parents else None
    return VersionedState(
        version=manifest_version(client, current),
        previous=manifest_version(client, previous) if previous is not None else None,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Print the plan for one commit.

    Args:
        argv: Command line arguments; None reads `sys.argv`.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", required=True, help="The commit to plan for.")
    parser.add_argument("--client", choices=MODES, default="auto", help="auto, or one client.")
    parser.add_argument("--staging-ref", default="origin/staging", help="The staging ref.")
    args = parser.parse_args(argv)
    sha: str = args.sha
    staging_ref: str = args.staging_ref
    mode: Mode = next(m for m in MODES if m == args.client)
    parents = git("rev-list", "--parents", "-n", "1", sha).split()[1:]
    planned = plan(
        mode=mode,
        parents=parents,
        on_staging=lambda commit: mobile_planner.is_ancestor(commit, staging_ref),
        versioned=lambda client: read_versioned(client, sha, parents),
        tags_at_commit=git("tag", "--points-at", sha).split(),
        all_tags=git("tag", "--list").split(),
        mobile_floor=lambda: mobile_planner.read_floor(Path(MOBILE_MANIFEST)),
    )
    tags = [entry.tag for entry in planned if entry.tag]
    lines = [f"tags={json.dumps(tags)}", *(f"{entry.client}: {entry.reason}" for entry in planned)]
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
