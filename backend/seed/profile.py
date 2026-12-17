"""The `power-user` seed profile: our own webbpulse workspace, measured 2026-12-17, at ten times its size.

The measured counts live here as data so the profile can be re-derived at another scale, and
the pathological shapes sit beside them: one huge team, a deep comment thread, a wide and a
deep sub-issue tree, and titles and bodies at the app's own limits.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Final

from app.common.api.schemas.issues import TITLE_MAX
from app.common.core.constants import ISSUE_BODY_MAX_BYTES

SOURCE_TEAM_ISSUES: Final[tuple[tuple[str, int], ...]] = (
    ("STUP", 1107),
    ("PLAT", 716),
    ("OMNI", 482),
    ("TF", 351),
    ("CAR", 135),
    ("FLAG", 97),
    ("PORT", 96),
    ("UPTM", 74),
    ("OBS", 74),
    ("SEC", 59),
    ("JOB", 58),
    ("AUDIT", 43),
    ("WEB", 42),
    ("OWN", 39),
    ("REF", 6),
)
"""Each source team's key and its issue count, the key high-water mark, largest first."""

SOURCE_WORKSPACE_LABELS: Final = 16
"""Workspace labels in the source workspace."""

SOURCE_TEAM_LABELS: Final = 50
"""Team labels in the source workspace, summed over its teams."""

SOURCE_PROJECTS: Final = 114
"""Projects in the source workspace, archived ones included."""

SOURCE_MAX_PROJECT_ISSUES: Final = 173
"""Issues in the source workspace's largest project."""

SOURCE_MAX_SUB_ISSUE_WIDTH: Final = 24
"""Children under the source workspace's widest parent."""

SOURCE_MEDIAN_SUB_ISSUE_WIDTH: Final = 3
"""Children under the median parent in the source workspace."""

SOURCE_SUB_ISSUE_DEPTH: Final = 1
"""The source workspace's deepest sub-issue nesting."""

SOURCE_MAX_COMMENTS: Final = 34
"""Comments on the source workspace's busiest sampled issue."""

SOURCE_MEDIAN_BODY_CHARS: Final = 1600
"""The median sampled issue description, in characters."""

SOURCE_MAX_BODY_CHARS: Final = 3000
"""The longest sampled issue description, in characters."""

SOURCE_MAX_COMMENT_CHARS: Final = 9000
"""The longest sampled comment, in characters."""

LONG_TAIL_TEAM_ISSUES: Final = 6
"""Issues in each team added past the source's own, the source's smallest team."""

DEEP_THREAD_COMMENTS: Final = 500
"""Comments on the one pathological thread, ten times the sampled max rounded up, since a sample understates it."""

STATUS_MIX: Final[tuple[tuple[str, int], ...]] = (
    ("completed", 47),
    ("backlog", 26),
    ("started", 20),
    ("cancelled", 5),
    ("unstarted", 2),
)
"""How issues spread over status categories, in percent."""


@dataclass(frozen=True)
class TeamShape:
    """One seeded team: its key, its size and what hangs off it.

    Attributes:
        key_prefix: The team's issue key prefix.
        name: The team's display name.
        issues: How many issues the team holds.
        labels: How many team labels it carries.
        projects: How many projects it leads.
    """

    key_prefix: str
    name: str
    issues: int
    labels: int
    projects: int


@dataclass(frozen=True)
class Pathologies:
    """The shapes a power user hits and our median never does.

    Attributes:
        wide_parent_children: Children under the one widest parent, in the huge team.
        deep_chain: Levels in the one deepest sub-issue chain, in the huge team.
        deep_thread_comments: Comments on the one deepest thread.
        long_comment_chars: Characters in the one longest comment.
        huge_project_issues: Issues in the one largest project.
        long_body_chars: Characters in a long description.
        long_body_every: One issue in this many carries a long description.
        capped_bodies: Issues whose description sits at the app's byte cap.
        long_title_every: One issue in this many carries a title at the app's cap.
    """

    wide_parent_children: int
    deep_chain: int
    deep_thread_comments: int
    long_comment_chars: int
    huge_project_issues: int
    long_body_chars: int
    long_body_every: int
    capped_bodies: int
    long_title_every: int


@dataclass(frozen=True)
class Profile:
    """A seed profile: everything the seed writes follows from these values alone.

    Attributes:
        name: The profile's name, the manifest's and every derived id's namespace.
        version: Bumped when the item shapes change, so the next run writes the delta.
        scale: The multiple of the source workspace this profile is.
        workspace_slug: The seeded workspace's slug.
        workspace_name: The seeded workspace's display name.
        teams: Every team, the huge team first.
        workspace_labels: Labels on the workspace itself.
        typical_parent_every: One issue in this many is a parent of typical width.
        typical_children: Children under a parent of typical width.
        median_body_chars: The length of an ordinary description.
        pathologies: The outlier shapes.
    """

    name: str
    version: int
    scale: int
    workspace_slug: str
    workspace_name: str
    teams: tuple[TeamShape, ...]
    workspace_labels: int
    typical_parent_every: int
    typical_children: int
    median_body_chars: int
    pathologies: Pathologies

    @property
    def issue_count(self) -> int:
        """Every issue the profile seeds."""
        return sum(team.issues for team in self.teams)

    @property
    def label_count(self) -> int:
        """Every label the profile seeds, workspace and team."""
        return self.workspace_labels + sum(team.labels for team in self.teams)

    @property
    def project_count(self) -> int:
        """Every project the profile seeds."""
        return sum(team.projects for team in self.teams)

    def content_hash(self) -> str:
        """A digest of every value the seeded items follow from.

        Returns:
            The hex SHA-256 of the profile's values.
        """
        encoded = json.dumps(asdict(self), sort_keys=True).encode()
        return hashlib.sha256(encoded).hexdigest()


def _apportion(total: int, weights: list[int]) -> list[int]:
    """Split `total` over `weights` in proportion, by largest remainder, so the parts sum exactly.

    Args:
        total: The amount to split.
        weights: Each part's weight.

    Returns:
        Each part's share, in the order of `weights`.
    """
    whole = sum(weights)
    raw = [total * weight / whole for weight in weights]
    shares = [int(value) for value in raw]
    by_remainder = sorted(range(len(raw)), key=lambda index: raw[index] - shares[index], reverse=True)
    for index in by_remainder[: total - sum(shares)]:
        shares[index] += 1
    return shares


def scaled_profile(scale: int, *, name: str = "power-user", version: int = 1) -> Profile:
    """The source workspace at `scale` times its size, with the pathological shapes.

    The source teams keep their shape at `scale` times their size, and long-tail teams of
    the source's smallest size make up the team count. Projects split over the source-shaped
    teams by size, one to each long-tail team. Half the team labels sit on the huge team.

    Args:
        scale: The multiple of the source workspace.
        name: The profile's name.
        version: The profile's item-shape version.

    Returns:
        The profile.
    """
    shaped = [issues * scale for _, issues in SOURCE_TEAM_ISSUES]
    long_tail = len(SOURCE_TEAM_ISSUES) * (scale - 1)
    projects = _apportion(SOURCE_PROJECTS * scale - long_tail, shaped)
    huge_labels = SOURCE_TEAM_LABELS * scale // 2
    other_labels = -(-huge_labels // (len(SOURCE_TEAM_ISSUES) - 1))
    teams = [
        TeamShape(
            key_prefix=f"X{key}",
            name=f"{key.title()} at {scale}x",
            issues=issues,
            labels=huge_labels if index == 0 else other_labels,
            projects=projects[index],
        )
        for index, ((key, _), issues) in enumerate(zip(SOURCE_TEAM_ISSUES, shaped, strict=True))
    ]
    teams.extend(
        TeamShape(
            key_prefix=f"L{index:03d}",
            name=f"Long tail {index:03d}",
            issues=LONG_TAIL_TEAM_ISSUES,
            labels=0,
            projects=1,
        )
        for index in range(1, long_tail + 1)
    )
    return Profile(
        name=name,
        version=version,
        scale=scale,
        workspace_slug=f"seed-{name}",
        workspace_name=f"Seeded {name} workspace",
        teams=tuple(teams),
        workspace_labels=SOURCE_WORKSPACE_LABELS * scale,
        typical_parent_every=30,
        typical_children=SOURCE_MEDIAN_SUB_ISSUE_WIDTH,
        median_body_chars=SOURCE_MEDIAN_BODY_CHARS,
        pathologies=Pathologies(
            wide_parent_children=SOURCE_MAX_SUB_ISSUE_WIDTH * scale,
            deep_chain=SOURCE_SUB_ISSUE_DEPTH * scale,
            deep_thread_comments=max(DEEP_THREAD_COMMENTS, SOURCE_MAX_COMMENTS * scale),
            long_comment_chars=min(ISSUE_BODY_MAX_BYTES - 4096, SOURCE_MAX_COMMENT_CHARS * scale),
            huge_project_issues=SOURCE_MAX_PROJECT_ISSUES * scale,
            long_body_chars=min(ISSUE_BODY_MAX_BYTES, SOURCE_MAX_BODY_CHARS * scale),
            long_body_every=100,
            capped_bodies=5,
            long_title_every=50,
        ),
    )


TITLE_CAP: Final = TITLE_MAX
"""The longest title the app accepts, which a long title fills."""

BODY_CAP: Final = ISSUE_BODY_MAX_BYTES
"""The largest description the app accepts, in bytes, which a capped body fills."""

PROFILE: Final = scaled_profile(10)
"""The profile staging seeds: the source workspace at ten times its size."""
