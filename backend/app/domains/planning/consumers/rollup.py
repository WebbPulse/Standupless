"""The planning rollup consumer: keeps each cycle's, project's and milestone's counts current.

The `issues` table streams `NEW_AND_OLD_IMAGES` into this route. A record matters
only when it moved an issue between cycles or projects, or moved it between
status categories while attached to one, so most records are read and dropped.

A cycle's counts move through an atomic `ADD` rather than a recount, because there
is no index from a cycle back to every team's issues and its history snapshots
read the move itself. `ADD` is not idempotent, so each such record claims its own
`eventID` and the row it moves in the `idempotency` table first: a record redelivered
after a partial batch failure finds the claim of every row it already moved taken and
moves only the rest, which is what keeps a retry from double counting.

A project's counts, and its milestones', are recounted instead. A project spans
teams and an issue can change team, status, project, milestone or archived state
from any writer, so an incremental count drifts the first time one move is missed.
The sparse project index is eventually consistent, and a bulk move writes many
issues at once, so the index can lag a whole batch of records behind (STUP-1027).
Each project a batch touched is therefore recounted once, after the batch, from
every issue the index names re-read strongly from the table, overlaid with the
batch's own latest image of each issue it carries. A row the index still lists
under a project it has left drops out on the strong read, and an issue the batch
moved in counts from its image before the index holds it. Every non-archived issue
whose `project_id` is the project counts, whatever team holds it. Writing the same
numbers twice is harmless, so this path needs no claim, and any drift heals on the
next record.

A project recount that moves the project's buckets also writes the day's project
snapshot, which is the project's progress history.

A cycle's counters also carry estimate points and unestimated issue counts beside
the issue counts, and the carry-over a cycle close recorded. After every move of a cycle's counters the
consumer writes the day's snapshot of them, which is the cycle's scope history:
the burn-up chart reads the last snapshot of each day rather than a scheduled job
sampling every cycle at midnight.

Nothing here writes to the `issues` table. The counters live on the planning row
and the issue's own attributes are the consumer's input, never its output, which is
what keeps this off the second write path the design forbids.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from fastapi import APIRouter, Depends
from webbpulse.events import (
    batch_item_failures,
    deserialize_image,
    event_records,
    record_id,
    register_stream_consumer,
)

from app.common import pulse
from app.common.api.dependencies.repositories import Repositories
from app.common.composition.consumers import CONSUMERS
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.planning import (
    CATEGORY_BUCKETS,
    COUNT_BUCKETS,
    CYCLE_RECOUNT_KEYS,
    ESTIMATING_TEAMS,
    POINT_PREFIX,
    UNESTIMATED_PREFIX,
    Cycle,
    Project,
    ProjectMilestone,
    cycle_key,
    milestone_key,
    parse_cycle_key,
    project_key,
)
from app.common.estimates import estimate_points, is_unestimated, issue_weight
from app.common.stream_deadline import (
    FALLBACK_BUDGET_SECONDS,
    Deadline,
    Expiring,
    capture_deadline,
    current_deadline,
)
from app.common.trash_stream import live_view
from app.domains.planning.cycle_schedule import is_cycle_schedule, sweep

_log = logging.getLogger(__name__)

_GRANT = CONSUMERS["planning-rollup-consumer"]
"""The tables this consumer's function is granted, which every record is handled within."""

IDEMPOTENCY_SCOPE = "planning-rollup"
"""What a claim in the shared `idempotency` table is namespaced under."""

CLAIM_TTL_SECONDS = 24 * 60 * 60
"""How long a consumed record's claim is remembered.

Comfortably longer than a stream's own 24 hour retention would let a record be
redelivered for, so a claim never expires while the record it guards can still
arrive again.
"""


CARRY_MARKER = "cycle_carried_from"
"""The issue attribute a cycle close stamps with the cycle it carried the issue out of."""


def _text(image: Mapping[str, Any], name: str) -> str:
    """One attribute of a stream image as a string, empty when it is absent or null."""
    value = image.get(name)
    return str(value).strip() if value is not None else ""


def _bucket(repositories: Repositories, workspace_id: str, team_id: str, status_id: str) -> str | None:
    """Which count bucket one status of one team folds into, or `None`.

    Read through the team's own statuses because a category is a team setting
    rather than something the issue row carries, and an unknown status counts into
    nothing rather than into a default bucket that would then be wrong.
    """
    if not status_id:
        return None
    row = repositories.team_config.get_status(workspace_id, team_id, status_id)
    if row is None:
        return None
    return CATEGORY_BUCKETS.get(row.category)


PROJECT_FIELDS: tuple[str, ...] = (
    "team_id",
    "status_id",
    "project_id",
    "project_milestone_id",
    "archived_at",
    "estimate",
)
"""The issue attributes a project's or milestone's counts depend on."""


def _removed(record: Mapping[str, Any]) -> bool:
    """Whether one stream record deleted its issue."""
    return str(record.get("eventName", "")).upper() == "REMOVE"


def projects_to_recount(record: Mapping[str, Any]) -> set[str]:
    """Which projects one record made stale, empty when it changed nothing they count.

    A create or delete touches the project its issue sits in. A modify touches the
    project on either side when any attribute the counts read moved, so a move
    between projects recounts both and a team move that kept the project recounts it.
    """
    new_image = {} if _removed(record) else deserialize_image(record, "NewImage")
    old_image = deserialize_image(record, "OldImage")
    projects = {_text(image, "project_id") for image in (new_image, old_image)} - {""}
    if not projects:
        return set()
    if new_image and old_image and all(_text(new_image, name) == _text(old_image, name) for name in PROJECT_FIELDS):
        return set()
    return projects


def _counted_issue(image: Mapping[str, Any]) -> dict[str, str]:
    """The attributes a project recount reads off one issue, as strings."""
    return {name: _text(image, name) for name in PROJECT_FIELDS}


def _stored_issue(issue: Issue) -> dict[str, str]:
    """The attributes a project recount reads off one stored issue, as strings."""
    return {
        "team_id": issue.team_id,
        "status_id": issue.status_id,
        "project_id": issue.project_id or "",
        "project_milestone_id": issue.project_milestone_id or "",
        "archived_at": issue.archived_at.isoformat() if issue.archived_at is not None else "",
        "estimate": (issue.estimate or "").strip(),
    }


def latest_images(records: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """Each issue's last new image across records in stream order, empty for one removed.

    Args:
        records: Live stream records of one workspace, oldest first.

    Returns:
        The latest image per issue id; an empty mapping marks an issue the batch removed.
    """
    images: dict[str, Mapping[str, Any]] = {}
    for record in records:
        new_image = {} if _removed(record) else deserialize_image(record, "NewImage")
        old_image = deserialize_image(record, "OldImage")
        issue_id = _text(new_image, "issue_id") or _text(old_image, "issue_id")
        if issue_id:
            images[issue_id] = new_image
    return images


def project_issues(
    repositories: Repositories,
    workspace_id: str,
    project_id: str,
    images: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, str]]:
    """Every non-archived issue of one project across the workspace's teams, by issue id.

    Every live team is read rather than only the project's own, because an issue
    keeps its project when its team leaves the project and still counts there.
    The index only nominates candidates: each one is re-read strongly from the
    table, so a row the index has not yet moved out of the project is dropped.
    An issue in `images` is taken from its image instead, so a batch's own moves
    count before the index catches up with them.

    Args:
        repositories: The consumer's repository bundle.
        workspace_id: The workspace the project belongs to.
        project_id: The project to collect.
        images: The latest image of each issue the triggering records carry, by
            issue id; an empty image means the issue is gone.

    Returns:
        The counted attributes of each of the project's non-archived issues, by id.
    """
    indexed: list[str] = []
    for team in repositories.teams.list_for_workspace(workspace_id):
        for issue in repositories.issues.iter_for_project(workspace_id, team.team_id, project_id):
            if issue.issue_id not in images:
                indexed.append(issue.issue_id)

    found = {
        issue_id: _stored_issue(issue)
        for issue_id, issue in repositories.issues.get_many(workspace_id, indexed, consistent=True).items()
        if issue.project_id == project_id
    }
    for issue_id, image in images.items():
        if image and _text(image, "project_id") == project_id:
            found[issue_id] = _counted_issue(image)

    return {key: issue for key, issue in found.items() if not issue["archived_at"]}


def recount_project(
    repositories: Repositories,
    workspace_id: str,
    project_id: str,
    images: Mapping[str, Mapping[str, Any]],
    *,
    write: bool = True,
    day: str | None = None,
) -> int:
    """Write one project's and each of its milestones' counts from its issues, returning rows written.

    Nothing is written when the project is gone, and a row whose stored counts
    already match is left alone. A milestone that no issue names any more is
    written back to zero, so a move out of its last issue leaves it right. Beside
    the category buckets each row keeps a count per status id, so a progress bar
    can split In Review from In Progress.

    Points weigh each issue on its own team's scale through `issue_weight`, so a
    project spanning teams sums each team's sizes, and every row records how many
    of the project's teams estimate, which is what makes its progress read in
    points rather than issues.

    When the project's own buckets moved, the day's snapshot is written too, so
    the progress graph has a history without a scheduled job. `day` is the
    day the change happened on, today when the caller names none.

    With `write` off nothing is written or posted, and the answer is how many
    rows would have been. `images` is the latest image of each issue the
    triggering records carry, as `latest_images` builds it; a repair passes an
    empty mapping and counts from the table alone.
    """
    project = repositories.planning.get_project(workspace_id, project_id)
    if project is None:
        return 0
    issues = project_issues(repositories, workspace_id, project_id, images)
    scales = _TeamScales(repositories, workspace_id)

    milestones = repositories.planning.list_milestones(workspace_id, project_id)
    stored: dict[str, dict[str, int]] = {project_key(project_id): _stored_counts(project)}
    stored_statuses: dict[str, dict[str, int]] = {project_key(project_id): dict(project.status_counts)}
    project_counts = _zeroed_counts()
    project_statuses: dict[str, int] = {}
    milestone_counts: dict[str, dict[str, int]] = {}
    milestone_statuses: dict[str, dict[str, int]] = {}
    for milestone in milestones:
        milestone_counts[milestone.milestone_id] = _zeroed_counts()
        milestone_statuses[milestone.milestone_id] = {}
        stored[milestone_key(project_id, milestone.milestone_id)] = _stored_counts(milestone)
        stored_statuses[milestone_key(project_id, milestone.milestone_id)] = dict(milestone.status_counts)
    for issue in issues.values():
        team_id = issue["team_id"]
        bucket = CATEGORY_BUCKETS.get(scales.category(team_id, issue["status_id"]))
        if bucket is None:
            continue
        points = scales.weight(team_id, issue.get("estimate", ""))
        point_bucket = f"{POINT_PREFIX}{bucket}"
        targets = [(project_counts, project_statuses)]
        milestone = milestone_counts.get(issue["project_milestone_id"])
        if milestone is not None:
            targets.append((milestone, milestone_statuses[issue["project_milestone_id"]]))
        for counts, statuses in targets:
            counts[bucket] += 1
            counts[point_bucket] += points
            statuses[issue["status_id"]] = statuses.get(issue["status_id"], 0) + 1

    estimating = scales.estimating_teams({*project.team_ids, *(issue["team_id"] for issue in issues.values())})
    project_counts[ESTIMATING_TEAMS] = estimating
    for counts in milestone_counts.values():
        counts[ESTIMATING_TEAMS] = estimating

    wanted = {project_key(project_id): (project_counts, project_statuses)}
    for milestone_id, counts in milestone_counts.items():
        wanted[milestone_key(project_id, milestone_id)] = (counts, milestone_statuses[milestone_id])
    written = 0
    landed: set[str] = set()
    for planning_key, (counts, statuses) in wanted.items():
        if stored.get(planning_key) == counts and stored_statuses.get(planning_key) == statuses:
            continue
        if not write or repositories.planning.set_counts(workspace_id, planning_key, counts, statuses):
            written += 1
            landed.add(planning_key)
    if not write:
        return written
    if project_key(project_id) in landed and stored[project_key(project_id)] != project_counts:
        snapshot_project(
            repositories,
            workspace_id,
            project_id,
            project_counts,
            stored[project_key(project_id)],
            day if day is not None else datetime.now(timezone.utc).date().isoformat(),
        )
    for milestone in milestones:
        before = stored[milestone_key(project_id, milestone.milestone_id)]
        post_milestone_completion(repositories, milestone, before, milestone_counts[milestone.milestone_id])
    return written


def snapshot_project(
    repositories: Repositories,
    workspace_id: str,
    project_id: str,
    counts: Mapping[str, int],
    opening: Mapping[str, int],
    day: str,
) -> bool:
    """Record one project's recounted buckets as its snapshot for the day.

    Never raises: the counts have already been written, and the next recount of
    the day writes the snapshot again, so a failure is logged and dropped.
    """
    try:
        return repositories.planning.write_project_snapshot(
            workspace_id, project_id, day, counts=dict(counts), opening=dict(opening)
        )
    except Exception:
        _log.exception(
            "Writing a project snapshot failed; the day keeps its earlier value.",
            extra={"event": "planning.rollup.project_snapshot_failed", "workspace_id": workspace_id},
        )
        return False


def cycle_counts(repositories: Repositories, workspace_id: str, cycle: Cycle) -> dict[str, int]:
    """The issue, point and unestimated buckets of one cycle, counted from the issues it holds now.

    Weighed exactly as `deltas_for` moves them, so a recount lands on the numbers
    the consumer would have reached had it seen every record.
    """
    scales = _TeamScales(repositories, workspace_id)
    counts = {key: 0 for key in CYCLE_RECOUNT_KEYS}
    for issue in repositories.issues.iter_for_cycle(workspace_id, cycle.team_id, cycle.cycle_id):
        bucket = CATEGORY_BUCKETS.get(scales.category(issue.team_id, issue.status_id))
        if bucket is None:
            continue
        counts[bucket] += 1
        counts[f"{POINT_PREFIX}{bucket}"] += estimate_points(issue.estimate)
        if is_unestimated(issue.estimate):
            counts[f"{UNESTIMATED_PREFIX}{bucket}"] += 1
    return counts


def recount_cycle(
    repositories: Repositories, workspace_id: str, cycle: Cycle, *, write: bool = True, today: str | None = None
) -> bool:
    """Rebuild one cycle's counters from its issues when they drifted, answering whether they had.

    For healing counters that missed a move. The row is read before the issues and
    written only while its rollup revision is unchanged, so a move the consumer
    made in between wins and the next run picks the cycle up again. A cycle still
    running or upcoming also gets the day's snapshot, so its burn-up reads the
    healed scope; a finished cycle's history is left as it was. The carry
    counters record past closes and are never rebuilt.
    """
    planning_key = cycle_key(cycle.team_id, cycle.cycle_id)
    stored = repositories.planning.read_cycle_counters(workspace_id, planning_key)
    if stored is None:
        return False
    held, rev = stored
    counts = cycle_counts(repositories, workspace_id, cycle)
    if all(held.get(key, 0) == value for key, value in counts.items()):
        return False
    if not write:
        return True
    after = repositories.planning.set_cycle_counts(workspace_id, planning_key, counts, rev=rev)
    if after is None:
        return False
    day = today if today is not None else datetime.now(timezone.utc).date().isoformat()
    if cycle.status(day) in ("active", "upcoming"):
        snapshot_cycle(repositories, workspace_id, planning_key, {}, after, day)
    return True


def is_complete(counts: Mapping[str, int]) -> bool:
    """Whether a milestone is complete: something in it is done and nothing is left to do."""
    return counts.get("done", 0) > 0 and counts.get("todo", 0) == 0 and counts.get("in_progress", 0) == 0


def post_milestone_completion(
    repositories: Repositories, milestone: ProjectMilestone, before: Mapping[str, int], after: Mapping[str, int]
) -> None:
    """Post a milestone to Pulse when its last open issue closed, and forget that when it reopens.

    The completion is claimed on the milestone row before it is posted, so a
    redelivered record posts it once.
    """
    was, now = is_complete(before), is_complete(after)
    if now and not was:
        if repositories.planning.claim_milestone_completion(
            milestone.workspace_id, milestone.project_id, milestone.milestone_id
        ):
            pulse.record_milestone_completed(repositories, milestone)
    elif was and not now:
        repositories.planning.clear_milestone_completion(
            milestone.workspace_id, milestone.project_id, milestone.milestone_id
        )


class _TeamScales:
    """Each team's status categories and estimate settings, read once per recount."""

    def __init__(self, repositories: Repositories, workspace_id: str) -> None:
        """Start an empty cache over one workspace's teams."""
        self._repositories = repositories
        self._workspace_id = workspace_id
        self._categories: dict[str, dict[str, str]] = {}
        self._teams: dict[str, tuple[str, bool]] = {}

    def _settings(self, team_id: str) -> tuple[str, bool]:
        """A team's estimate scale and whether it counts unestimated issues, off for a team that is gone."""
        if team_id not in self._teams:
            team = self._repositories.teams.get(self._workspace_id, team_id)
            self._teams[team_id] = (
                ("off", False) if team is None else (team.estimate_scale, bool(team.estimate_count_unestimated))
            )
        return self._teams[team_id]

    def category(self, team_id: str, status_id: str) -> str:
        """The category of one of a team's statuses, empty when the team has no such status."""
        if team_id not in self._categories:
            self._categories[team_id] = {
                row.status_id: row.category
                for row in self._repositories.team_config.list_statuses(self._workspace_id, team_id)
            }
        return self._categories[team_id].get(status_id, "")

    def weight(self, team_id: str, estimate: str) -> int:
        """What one issue of a team adds to the point buckets."""
        scale, count_unestimated = self._settings(team_id)
        return issue_weight(estimate, scale, count_unestimated=count_unestimated)

    def estimating_teams(self, team_ids: set[str]) -> int:
        """How many of these teams have an estimate scale turned on."""
        return sum(1 for team_id in team_ids if team_id and self._settings(team_id)[0] != "off")


def _stored_counts(row: Project | ProjectMilestone) -> dict[str, int]:
    """A project's or milestone's stored buckets in the shape a recount produces, to compare against."""
    return {
        **row.counts.as_map(),
        **row.points.as_map(POINT_PREFIX),
        ESTIMATING_TEAMS: row.estimating_teams,
    }


def _zeroed_counts() -> dict[str, int]:
    """Every issue and point bucket of a project or milestone, each at zero."""
    return {name: 0 for bucket in COUNT_BUCKETS for name in (bucket, f"{POINT_PREFIX}{bucket}")}


def deltas_for(
    repositories: Repositories,
    workspace_id: str,
    record: Mapping[str, Any],
) -> dict[str, dict[str, int]]:
    """Every cycle counter move one record implies, keyed by planning sort key.

    Projects and milestones are recounted by `recount_project` instead. Built by
    subtracting the old image's contribution from the new one's, so an issue that
    changed neither attachment nor category produces an empty result and one that
    moved between cycles decrements the cycle it left in the same pass that
    increments the one it joined.
    """
    new_image = {} if _removed(record) else deserialize_image(record, "NewImage")
    old_image = deserialize_image(record, "OldImage")

    moves: dict[str, dict[str, int]] = {}

    for image, sign in ((old_image, -1), (new_image, 1)):
        team_id = _text(image, "team_id")
        if not team_id:
            continue
        bucket = _bucket(repositories, workspace_id, team_id, _text(image, "status_id"))
        if bucket is None:
            continue
        cycle_id = _text(image, "cycle_id")
        if not cycle_id:
            continue
        points = estimate_points(image.get("estimate"))
        counts = moves.setdefault(cycle_key(team_id, cycle_id), {})
        counts[bucket] = counts.get(bucket, 0) + sign
        if points:
            point_bucket = f"{POINT_PREFIX}{bucket}"
            counts[point_bucket] = counts.get(point_bucket, 0) + sign * points
        if is_unestimated(image.get("estimate")):
            unestimated_bucket = f"{UNESTIMATED_PREFIX}{bucket}"
            counts[unestimated_bucket] = counts.get(unestimated_bucket, 0) + sign

    for key, delta in carry_deltas(old_image, new_image).items():
        counts = moves.setdefault(key, {})
        for name, value in delta.items():
            counts[name] = counts.get(name, 0) + value

    return {key: {bucket: delta for bucket, delta in counts.items() if delta} for key, counts in moves.items()}


def carry_deltas(old_image: Mapping[str, Any], new_image: Mapping[str, Any]) -> dict[str, dict[str, int]]:
    """The carry-over counters one move implies, empty unless a cycle close made it.

    A close moves an issue from the cycle that ended into the next one and stamps
    the issue with the cycle it left, so a move whose marker names the cycle in the
    old image is a carry-over and any other move is a planner's own.
    """
    old_cycle = _text(old_image, "cycle_id")
    new_cycle = _text(new_image, "cycle_id")
    team_id = _text(new_image, "team_id")
    if not old_cycle or not new_cycle or old_cycle == new_cycle or not team_id:
        return {}
    if _text(old_image, "team_id") != team_id or _text(new_image, CARRY_MARKER) != old_cycle:
        return {}
    points = estimate_points(new_image.get("estimate"))
    left: dict[str, int] = {"carried_out": 1, "carried_out_points": points}
    joined: dict[str, int] = {"carried_in": 1, "carried_in_points": points}
    if is_unestimated(new_image.get("estimate")):
        left["carried_out_unestimated"] = 1
        joined["carried_in_unestimated"] = 1
    return {cycle_key(team_id, old_cycle): left, cycle_key(team_id, new_cycle): joined}


def carried_issue_ids(old_image: Mapping[str, Any], new_image: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """The cycle id sets one carry-over adds the issue to, as `(planning_key, attribute, issue_id)`.

    Empty unless the move is a carry-over by the same rule `carry_deltas` applies,
    so the stored ids and the counters always describe the same moves.
    """
    issue_id = _text(new_image, "issue_id")
    if not issue_id:
        return []
    moved = carry_deltas(old_image, new_image)
    if not moved:
        return []
    team_id = _text(new_image, "team_id")
    return [
        (cycle_key(team_id, _text(old_image, "cycle_id")), "carried_out_issue_ids", issue_id),
        (cycle_key(team_id, _text(new_image, "cycle_id")), "carried_in_issue_ids", issue_id),
    ]


def record_day(record: Mapping[str, Any]) -> str:
    """The UTC day one stream record's change happened on, today when it carries none."""
    section = record.get("dynamodb")
    raw = section.get("ApproximateCreationDateTime") if isinstance(section, Mapping) else None
    try:
        moment = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        moment = None
    if moment is None or moment <= 0:
        return datetime.now(timezone.utc).date().isoformat()
    return datetime.fromtimestamp(moment, tz=timezone.utc).date().isoformat()


def opening_counts(after: Mapping[str, Any], deltas: Mapping[str, int]) -> dict[str, int]:
    """The count, point and unestimated buckets a cycle held before one move, from the row after it."""
    prefixes = ("", POINT_PREFIX, UNESTIMATED_PREFIX)
    keys = [f"{prefix}{bucket}" for prefix in prefixes for bucket in COUNT_BUCKETS]
    return {key: int(after.get(key, 0) or 0) - int(deltas.get(key, 0)) for key in keys}


def snapshot_cycle(
    repositories: Repositories,
    workspace_id: str,
    planning_key: str,
    deltas: Mapping[str, int],
    after: Mapping[str, Any],
    day: str,
) -> bool:
    """Record one cycle's counters after a move as its snapshot for the day.

    Never raises: the counters have already moved, so a failed snapshot is logged
    and dropped rather than retried, since a retry would find the claim released
    and move the counters a second time.
    """
    parsed = parse_cycle_key(planning_key)
    if parsed is None:
        return False
    team_id, cycle_id = parsed
    counters = after.get("counts")
    if not isinstance(counters, Mapping):
        return False
    try:
        return repositories.planning.write_cycle_snapshot(
            workspace_id,
            team_id,
            cycle_id,
            day,
            rev=int(after.get("rollup_rev", 0) or 0),
            counts={key: int(value or 0) for key, value in counters.items()},
            opening=opening_counts(counters, deltas),
        )
    except Exception:
        _log.exception(
            "Writing a cycle snapshot failed; the day keeps its earlier value.",
            extra={"event": "planning.rollup.snapshot_failed", "workspace_id": workspace_id},
        )
        return False


def workspace_of(record: Mapping[str, Any]) -> str:
    """The workspace a record belongs to, from whichever image carries it.

    A REMOVE record has no `NewImage`, so the old one is read as the fallback rather
    than the record being skipped: a deleted issue still has to leave its cycle's
    counts.
    """
    for image in ("NewImage", "OldImage"):
        workspace_id = _text(deserialize_image(record, image), "workspace_id")
        if workspace_id:
            return workspace_id
    return ""


def _move_once(
    repositories: Repositories,
    workspace_id: str,
    event_id: str,
    planning_key: str,
    delta: Mapping[str, int],
    day: str,
) -> bool:
    """Move one planning row's counters for one stream record, at most once.

    The claim is keyed on the record's `eventID` and the row together, so a record
    that touches two rows and fails on the second keeps the first row's claim: its
    redelivery moves only the row that did not move, never the first one twice. A
    failed write releases its own row's claim and re-raises, so the redelivery
    retries exactly that row.

    Args:
        repositories: The consumer's repository bundle.
        workspace_id: The workspace the record belongs to.
        event_id: The stream record's `eventID`, stable across redeliveries.
        planning_key: The cycle or project row the delta applies to.
        delta: The signed counter changes to `ADD` to the row.
        day: The day the record happened on, for the cycle's snapshot.

    Returns:
        Whether the row existed and its counters moved.

    Raises:
        Exception: Whatever the counter write raised, after the claim is released.
    """
    claim_key = f"{event_id}#{planning_key}"
    if not repositories.idempotency.claim(
        workspace_id,
        IDEMPOTENCY_SCOPE,
        claim_key,
        ttl_seconds=CLAIM_TTL_SECONDS,
    ):
        return False
    try:
        if parse_cycle_key(planning_key) is None:
            return repositories.planning.move_counts(workspace_id, planning_key, delta)
        after = repositories.planning.move_cycle_counts(workspace_id, planning_key, delta)
    except Exception:
        repositories.idempotency.release(workspace_id, IDEMPOTENCY_SCOPE, claim_key)
        raise
    if after is None:
        return False
    snapshot_cycle(repositories, workspace_id, planning_key, delta, after, day)
    return True


def _project_days(records: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Each project the records made stale, with the day of the last record that touched it."""
    days: dict[str, str] = {}
    for record in records:
        for project_id in projects_to_recount(record):
            days[project_id] = record_day(record)
    return days


def _log_recounted(workspace_id: str, recounted: int) -> None:
    """Log how many project and milestone rows a recount wrote, when it wrote any."""
    if recounted:
        _log.info(
            "Recounted project counts.",
            extra={"event": "planning.rollup.projects", "workspace_id": workspace_id, "rows": recounted},
        )


def move_cycles(repositories: Repositories, workspace_id: str, record: Mapping[str, Any]) -> None:
    """Move every cycle counter one live stream record made stale, once per row.

    Each row's move is claimed on the record's `eventID` and that row, and a failed
    write releases only its own claim, so a redelivery moves the rows that did not
    move and skips the ones that did. The issue ids of a carry-over are added before
    the claim, since a string set `ADD` is safe to repeat.

    Args:
        repositories: The consumer's narrowed repository bundle.
        workspace_id: The workspace the record belongs to.
        record: One record as the live issue set saw it.

    Raises:
        Exception: Whatever a counter write raised, after its claim is released.
    """
    moves = deltas_for(repositories, workspace_id, record)
    if not moves:
        return

    removed = str(record.get("eventName", "")).upper() == "REMOVE"
    if not removed:
        for planning_key, attribute, issue_id in carried_issue_ids(
            deserialize_image(record, "OldImage"), deserialize_image(record, "NewImage")
        ):
            repositories.planning.record_carried_issue(workspace_id, planning_key, attribute, issue_id)

    event_id = record.get("eventID")
    if not isinstance(event_id, str) or not event_id:
        return

    day = record_day(record)
    moved = 0
    for planning_key in sorted(moves):
        if _move_once(repositories, workspace_id, event_id, planning_key, moves[planning_key], day):
            moved += 1

    _log.info(
        "Moved planning rollup counts.",
        extra={"event": "planning.rollup", "workspace_id": workspace_id, "rows": moved},
    )


def handle_record(repositories: Repositories, record: Mapping[str, Any]) -> None:
    """Move every counter one stream record made stale, once.

    The single-record form of `handle_batch`, for callers holding one record. The
    automatic cycles trigger runs the sweep and nothing else. Projects are
    recounted before the cycle moves, and need no claim because a recount is
    idempotent. An issue moving into the trash counts as its removal and a
    restore as its creation.

    Args:
        repositories: The consumer's repository bundle, narrowed to its grant here.
        record: One stream record, or the cycle schedule's synthetic record.

    Raises:
        Exception: Whatever a recount or a counter write raised.
    """
    repositories = _GRANT.narrow(repositories)
    if is_cycle_schedule(record):
        sweep(repositories)
        return

    seen = live_view(record)
    if seen is None:
        return
    workspace_id = workspace_of(seen)
    if not workspace_id:
        return

    images = latest_images([seen])
    recounted = 0
    for project_id, day in sorted(_project_days([seen]).items()):
        recounted += recount_project(repositories, workspace_id, project_id, images, day=day)
    _log_recounted(workspace_id, recounted)
    move_cycles(repositories, workspace_id, seen)


def handle_batch(
    repositories: Repositories, event: Mapping[str, Any], deadline: Expiring | None = None
) -> dict[str, list[dict[str, str]]]:
    """Handle one stream batch: recount each touched project once, then move each record's cycles.

    A bulk move lands many records in one batch, and recounting per record raced
    the project index for every sibling the batch moved (STUP-1027). Recounting
    after the whole batch, with every issue's latest image overlaid, counts each
    project as the batch left it. A failed project recount fails every record that
    touched that project, and a failed cycle move fails its own record, so the
    event source mapping retries only those; both paths are safe to repeat.

    The deadline is checked before each workspace's recounts and before each cycle
    move. Once it has expired nothing new is started, and every record not yet
    finished is returned for retry, so the batch answers before the function
    timeout instead of being killed and redone whole.

    Args:
        repositories: The consumer's repository bundle, narrowed to its grant here.
        event: The Lambda event carrying the batch's `Records`.
        deadline: When the batch stops starting work; a fresh fallback budget when None.

    Returns:
        The `ReportBatchItemFailures` envelope naming the records to retry.
    """
    repositories = _GRANT.narrow(repositories)
    budget = deadline if deadline is not None else Deadline(FALLBACK_BUDGET_SECONDS)
    records = event_records(event)
    failed: list[str] = []
    deferred: list[str] = []
    grouped: dict[str, list[tuple[Mapping[str, Any], Mapping[str, Any]]]] = {}
    for record in records:
        if is_cycle_schedule(record):
            try:
                sweep(repositories)
            except Exception:
                _log.exception(
                    "The cycle sweep failed; the event source mapping will retry it.",
                    extra={"event": "planning.rollup.batch.record_failed", "record_id": record_id(record)},
                )
                failed.append(record_id(record))
            continue
        seen = live_view(record)
        if seen is None:
            continue
        workspace_id = workspace_of(seen)
        if workspace_id:
            grouped.setdefault(workspace_id, []).append((record, seen))

    for workspace_id, pairs in grouped.items():
        if budget.expired():
            deferred.extend(record_id(record) for record, _ in pairs)
            continue
        live = [seen for _, seen in pairs]
        images = latest_images(live)
        recounted = 0
        for project_id, day in sorted(_project_days(live).items()):
            try:
                recounted += recount_project(repositories, workspace_id, project_id, images, day=day)
            except Exception:
                _log.exception(
                    "Recounting a project failed; the event source mapping will retry its records.",
                    extra={"event": "planning.rollup.projects_failed", "workspace_id": workspace_id},
                )
                failed.extend(record_id(record) for record, seen in pairs if project_id in projects_to_recount(seen))
        _log_recounted(workspace_id, recounted)
        for record, seen in pairs:
            if budget.expired():
                deferred.append(record_id(record))
                continue
            try:
                move_cycles(repositories, workspace_id, seen)
            except Exception:
                _log.exception(
                    "Moving cycle counts failed; the event source mapping will retry the record.",
                    extra={"event": "planning.rollup.batch.record_failed", "record_id": record_id(record)},
                )
                failed.append(record_id(record))

    unique = list(dict.fromkeys([*failed, *deferred]))
    _log.info(
        "Handled a stream batch.",
        extra={
            "event": "planning.rollup.batch",
            "records": len(records),
            "failed": len(set(failed)),
            "deferred": len(set(deferred) - set(failed)),
        },
    )
    return batch_item_failures(unique)


def build_router(repositories: Repositories | None = None) -> APIRouter:
    """The consumer's router, mounted at the root with no API prefix.

    Unprefixed because the Lambda Web Adapter posts the invocation to its own
    pass-through path, which is not under `/api`. The bundle is closed over rather
    than taken as a FastAPI dependency, because the route is registered by the
    shared package and its signature is not this domain's to extend; passing one in
    is what lets a test drive the consumer against moto's tables. The router's
    dependency captures the invocation's deadline for the same reason.
    """
    bundle = repositories if repositories is not None else _GRANT.bundle()
    router = APIRouter(dependencies=[Depends(capture_deadline)])

    def consume(event: Mapping[str, Any]) -> Mapping[str, list[dict[str, str]]]:
        """Handle one batch against this domain's bundle, until the deadline."""
        return handle_batch(bundle, event, current_deadline())

    register_stream_consumer(router, consume, per_record=False, log_event="planning.rollup.batch")
    return router
