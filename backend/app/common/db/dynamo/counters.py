"""The `counters` table: per-team issue keys, and the plan usage of each workspace.

Allocation is a single `ADD next_number :one` through `Repository.increment`, which
is atomic and needs no transaction. A crash between allocation and the issue write
leaves a gap, which design section 3 accepts: nothing renumbers to close one.

Plan usage is one row per workspace and capped resource, `plan#<resource>`. Every
create adds to it in the same transaction as its row, conditional on the total
staying within the plan, and every path that frees a slot subtracts from it, so
two racing creates at the last slot cannot both land.

A one-off repair sweep records that it finished a team as `sweep#<team>#<name>`
with the version it ran at, so a later version runs once more and an earlier
one never again.

Issue counts are one row per team and list scope under `count#<team>#`: the team
itself, and its slice for one assignee, creator or project. Each row holds `total`
(live issues: not deleted, not archived, not awaiting triage), `triage`, one
`status#<status_id>` per status, `private` (the live private asks among `total`,
which not every reader may see), and a `version` every move steps. The team row's
existence is what says the team's counts are kept: until it is seeded a reader
falls back, and once it is an absent slice row means zero.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Literal, Mapping, Sequence

from boto3.dynamodb.conditions import Attr, Key
from webbpulse.dynamodb import ConditionFailed, Repository

from app.common.db.dynamo.base import build_repository, delete_partition
from app.common.db.dynamo.tables import COUNTERS

NEXT_NUMBER_ATTRIBUTE = "next_number"


def issue_counter_key(team_id: str) -> str:
    """The sort key of one team's issue number counter."""
    return f"team#{team_id}#issue"


MOVED_ISSUE_ATTRIBUTE = "issue_id"


def moved_prefix(team_id: str) -> str:
    """The sort key prefix every retired number of one team shares."""
    return f"moved#{team_id}#"


def moved_key(team_id: str, number: int) -> str:
    """The sort key recording which issue a number of one team now names after a move."""
    return f"{moved_prefix(team_id)}{number}"


def sweep_prefix(team_id: str) -> str:
    """The sort key prefix every repair sweep marker of one team shares."""
    return f"sweep#{team_id}#"


def sweep_key(name: str, team_id: str) -> str:
    """The sort key recording that one repair sweep finished one team."""
    return f"{sweep_prefix(team_id)}{name}"


SWEEP_VERSION_ATTRIBUTE = "sweep_version"

PLAN_USAGE_PREFIX = "plan#"

USED_ATTRIBUTE = "used"

GUESTS_ATTRIBUTE = "guests"

VERSION_ATTRIBUTE = "version"

CHANGED_AT_ATTRIBUTE = "changed_at"

COUNTED_AT_ATTRIBUTE = "counted_at"


ISSUE_COUNT_PREFIX = "count#"

COUNT_TOTAL_ATTRIBUTE = "total"

COUNT_TRIAGE_ATTRIBUTE = "triage"

COUNT_PRIVATE_ATTRIBUTE = "private"

COUNT_STATUS_PREFIX = "status#"

IssueCountScope = Literal["assignee", "creator", "project"]


def issue_count_prefix(team_id: str) -> str:
    """The sort key prefix every issue count row of one team shares."""
    return f"{ISSUE_COUNT_PREFIX}{team_id}#"


def team_count_key(team_id: str) -> str:
    """The sort key of one team's issue count row, whose existence marks the team as counted."""
    return f"{issue_count_prefix(team_id)}team"


def scope_count_key(team_id: str, scope: IssueCountScope, subject_id: str) -> str:
    """The sort key of one team's issue count slice for one assignee, creator or project."""
    return f"{issue_count_prefix(team_id)}{scope}#{subject_id}"


def status_count_attribute(status_id: str) -> str:
    """The attribute one status's live issue count is kept under."""
    return f"{COUNT_STATUS_PREFIX}{status_id}"


@dataclass(frozen=True)
class IssueCounts:
    """One issue count row as it reads now.

    `statuses` maps each status id to its live issue count, triage excluded.
    `private` is how many of `total` are private asks, which a reader outside
    the team's explicit members may see only some of. `version` grows on every
    move, so a recount can be pinned to the row it read.
    """

    total: int
    triage: int
    statuses: Mapping[str, int]
    version: int
    private: int = 0


EMPTY_ISSUE_COUNTS = IssueCounts(total=0, triage=0, statuses={}, version=0)
"""The counts an absent slice row of a counted team stands for."""


def as_issue_counts(item: Mapping[str, Any]) -> IssueCounts:
    """One stored issue count row as `IssueCounts`, never below zero."""
    statuses = {
        name.removeprefix(COUNT_STATUS_PREFIX): max(0, int(value or 0))
        for name, value in item.items()
        if name.startswith(COUNT_STATUS_PREFIX)
    }
    return IssueCounts(
        total=max(0, int(item.get(COUNT_TOTAL_ATTRIBUTE, 0) or 0)),
        triage=max(0, int(item.get(COUNT_TRIAGE_ATTRIBUTE, 0) or 0)),
        statuses=statuses,
        version=int(item.get(VERSION_ATTRIBUTE, 0) or 0),
        private=max(0, int(item.get(COUNT_PRIVATE_ATTRIBUTE, 0) or 0)),
    )


def plan_usage_key(resource: str) -> str:
    """The sort key of one capped resource's usage row."""
    return f"{PLAN_USAGE_PREFIX}{resource}"


@dataclass(frozen=True)
class PlanUsage:
    """How much of one capped resource a workspace holds, as its usage row reads now.

    `guests` is the guest share of `used`: guest members on the members row and
    guest invites on the invites row, zero elsewhere. `version` grows on every
    change, so a write can be pinned to the row it read. `changed_at` is the epoch
    second of the last change, and `counted_at` of the last time the rows themselves
    were counted, which a create or a release never moves.
    """

    used: int
    guests: int
    version: int
    changed_at: int
    counted_at: int


def _as_usage(item: Mapping[str, Any]) -> PlanUsage:
    """One stored usage row as a `PlanUsage`."""
    return PlanUsage(
        used=int(item.get(USED_ATTRIBUTE, 0) or 0),
        guests=int(item.get(GUESTS_ATTRIBUTE, 0) or 0),
        version=int(item.get(VERSION_ATTRIBUTE, 0) or 0),
        changed_at=int(item.get(CHANGED_AT_ATTRIBUTE, 0) or 0),
        counted_at=int(item.get(COUNTED_AT_ATTRIBUTE, 0) or 0),
    )


class CounterRepository:
    """Allocates and reads the per-team counters, every method workspace first."""

    def __init__(self, repository: Repository | None = None) -> None:
        """Take an injected package repository, or build this table's own."""
        self._repository = build_repository(COUNTERS, repository)

    def delete_workspace_rows(self, workspace_id: str) -> int:
        """Delete every row this table holds for one workspace, for the workspace purge."""
        return delete_partition(self._repository, COUNTERS, workspace_id)

    def allocate_issue_number(self, workspace_id: str, team_id: str) -> int:
        """The next issue number for this team, allocated to this caller alone.

        One atomic `ADD`, so two concurrent callers never receive the same number.
        The row is created by the increment itself, which is why nothing seeds it.
        """
        return self._repository.increment(
            {"workspace_id": workspace_id, "counter_key": issue_counter_key(team_id)},
            NEXT_NUMBER_ATTRIBUTE,
        )

    def peek_issue_number(self, workspace_id: str, team_id: str) -> int:
        """How many issue numbers this team has allocated, without allocating one.

        Zero when nothing has been allocated yet, which is a team with no issues.
        """
        if not workspace_id or not team_id:
            return 0
        item = self._repository.get({"workspace_id": workspace_id, "counter_key": issue_counter_key(team_id)})
        if item is None:
            return 0
        return int(item.get(NEXT_NUMBER_ATTRIBUTE, 0))

    def list_for_workspace(self, workspace_id: str, *, limit: int = 200) -> list[Mapping[str, Any]]:
        """Every counter row of this workspace, for an administrative read."""
        if not workspace_id:
            return []
        return list(self._repository.iter_query(Key("workspace_id").eq(workspace_id), max_items=limit))

    def record_moved_issue(self, workspace_id: str, team_id: str, number: int, issue_id: str) -> None:
        """Remember that a number one team allocated now belongs to an issue that moved away.

        Kept beside the counter because the number can never be handed out again,
        so the row is a permanent fact about the team's key space, and every image
        that allocates keys already holds a grant on this table.
        """
        self._repository.put(
            {
                "workspace_id": workspace_id,
                "counter_key": moved_key(team_id, number),
                MOVED_ISSUE_ATTRIBUTE: issue_id,
            }
        )

    def moved_issue_id(self, workspace_id: str, team_id: str, number: int) -> str | None:
        """The issue a retired number of one team now names, or `None` when it never moved."""
        if not workspace_id or not team_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "counter_key": moved_key(team_id, number)})
        if item is None:
            return None
        value = item.get(MOVED_ISSUE_ATTRIBUTE)
        return str(value) if value else None

    def swept(self, workspace_id: str, team_id: str, name: str, version: int) -> bool:
        """Whether the named repair sweep already finished this team at `version` or later."""
        if not workspace_id or not team_id:
            return False
        item = self._repository.get({"workspace_id": workspace_id, "counter_key": sweep_key(name, team_id)})
        return item is not None and int(item.get(SWEEP_VERSION_ATTRIBUTE, 0) or 0) >= version

    def mark_swept(self, workspace_id: str, team_id: str, name: str, version: int) -> None:
        """Record that the named repair sweep finished this team at `version`."""
        self._repository.put(
            {
                "workspace_id": workspace_id,
                "counter_key": sweep_key(name, team_id),
                SWEEP_VERSION_ATTRIBUTE: version,
            }
        )

    def delete_for_team(self, workspace_id: str, team_id: str) -> bool:
        """Remove one team's counter and its retired numbers, reporting whether a counter was there.

        Deleting it is deliberate: a team that is gone cannot have its numbers
        reused, because the team id is never reissued either. The retired numbers
        go too, since the prefix that spelled them no longer names the team, and so
        do its repair sweep markers.
        """
        retired = [
            item
            for prefix in (moved_prefix(team_id), sweep_prefix(team_id), issue_count_prefix(team_id))
            for item in self._repository.iter_query(
                Key("workspace_id").eq(workspace_id) & Key("counter_key").begins_with(prefix)
            )
        ]
        if retired:
            self._repository.delete_many(
                [{"workspace_id": workspace_id, "counter_key": item["counter_key"]} for item in retired]
            )
        key = {"workspace_id": workspace_id, "counter_key": issue_counter_key(team_id)}
        if self._repository.get(key) is None:
            return False
        self._repository.delete(key)
        return True

    def transact_write(self, actions: Sequence[Mapping[str, Any]]) -> None:
        """Apply `actions` as one all-or-nothing write, which may name other tables."""
        self._repository.transact_write(actions)

    def _usage_key(self, workspace_id: str, resource: str) -> dict[str, str]:
        """The primary key of one resource's usage row."""
        return {"workspace_id": workspace_id, "counter_key": plan_usage_key(resource)}

    def plan_usage(self, workspace_id: str, resource: str) -> PlanUsage | None:
        """One resource's usage row read strongly consistently, or `None` before it is seeded."""
        item = self._repository.get(self._usage_key(workspace_id, resource), consistent=True)
        return _as_usage(item) if item is not None else None

    def seed_plan_usage(self, workspace_id: str, resource: str, used: int, guests: int = 0) -> bool:
        """Write the first usage row from a row count, answering whether this call wrote it.

        Conditional on no row existing, so the backfill is idempotent and a racing
        seed, or one landing after creates began counting, never overwrites a count.
        """
        now = int(time.time())
        try:
            self._repository.put(
                {
                    **self._usage_key(workspace_id, resource),
                    USED_ATTRIBUTE: max(0, used),
                    GUESTS_ATTRIBUTE: max(0, guests),
                    VERSION_ATTRIBUTE: 0,
                    CHANGED_AT_ATTRIBUTE: now,
                    COUNTED_AT_ATTRIBUTE: now,
                },
                condition=Attr("counter_key").not_exists(),
            )
        except ConditionFailed:
            return False
        return True

    def clear_plan_usage(self, workspace_id: str, resource: str) -> None:
        """Forget one resource's usage row, so the next write that needs it seeds it from a fresh count."""
        self._repository.delete(self._usage_key(workspace_id, resource))

    def reconcile_plan_usage(self, workspace_id: str, resource: str, seen: PlanUsage, used: int, guests: int) -> bool:
        """Replace a usage row with a fresh row count, only if nothing changed it since `seen`.

        The version pin is what makes the recount safe: a create or a release
        between the read and this write moves the version and the recount is dropped.
        """
        now = int(time.time())
        try:
            self._repository.put(
                {
                    **self._usage_key(workspace_id, resource),
                    USED_ATTRIBUTE: max(0, used),
                    GUESTS_ATTRIBUTE: max(0, guests),
                    VERSION_ATTRIBUTE: seen.version + 1,
                    CHANGED_AT_ATTRIBUTE: now,
                    COUNTED_AT_ATTRIBUTE: now,
                },
                condition=Attr(VERSION_ATTRIBUTE).eq(seen.version),
            )
        except ConditionFailed:
            return False
        return True

    def plan_usage_action(
        self,
        workspace_id: str,
        resource: str,
        *,
        used: int,
        guests: int = 0,
        ceiling: int | None = None,
        version: int | None = None,
    ) -> dict[str, Any]:
        """A transaction Update moving one usage row by `used` and `guests`.

        Conditional on the row existing, on `used` staying at or under `ceiling`
        once added, on neither total going below zero, and on `version` when given.
        """
        names = {"#used": USED_ATTRIBUTE, "#version": VERSION_ATTRIBUTE, "#changed": CHANGED_AT_ATTRIBUTE}
        values: dict[str, Any] = {":used": used, ":one": 1, ":now": int(time.time())}
        additions = ["#used :used", "#version :one"]
        if guests:
            names["#guests"] = GUESTS_ATTRIBUTE
            values[":guests"] = guests
            additions.append("#guests :guests")
        condition = Attr(USED_ATTRIBUTE).exists()
        if ceiling is not None and used > 0:
            condition = condition & Attr(USED_ATTRIBUTE).lte(ceiling - used)
        if used < 0:
            condition = condition & Attr(USED_ATTRIBUTE).gte(-used)
        if guests < 0:
            condition = condition & Attr(GUESTS_ATTRIBUTE).gte(-guests)
        if version is not None:
            condition = condition & Attr(VERSION_ATTRIBUTE).eq(version)
        return self._repository.update_action(
            self._usage_key(workspace_id, resource),
            update_expression=f"ADD {', '.join(additions)} SET #changed = :now",
            expression_names=names,
            expression_values=values,
            condition=condition,
        )

    def plan_usage_check(self, workspace_id: str, resource: str, version: int) -> dict[str, Any]:
        """A transaction ConditionCheck pinning one usage row to the version a caller read."""
        return self._repository.condition_check(
            self._usage_key(workspace_id, resource),
            condition=Attr(VERSION_ATTRIBUTE).eq(version),
        )

    def issue_counts(self, workspace_id: str, counter_keys: Sequence[str]) -> dict[str, IssueCounts]:
        """The issue count rows named, by sort key, in one batched read; an absent row is left out."""
        if not workspace_id or not counter_keys:
            return {}
        keys = [{"workspace_id": workspace_id, "counter_key": key} for key in dict.fromkeys(counter_keys)]
        return {str(item["counter_key"]): as_issue_counts(item) for item in self._repository.batch_get(keys)}

    def scope_issue_counts(
        self, workspace_id: str, team_id: str, scope: IssueCountScope
    ) -> dict[str, IssueCounts] | None:
        """Every count slice of one team for one kind of scope, by subject id, in one key-bounded query page.

        Args:
            workspace_id: The workspace the team belongs to.
            team_id: The team whose slices are read.
            scope: Which kind of slice: assignee, creator or project.

        Returns:
            Each subject's counts, by assignee, creator or project id, a subject with no row left out; `None`
            when the slices do not fit in one query page, so the caller never walks the range.
        """
        if not workspace_id or not team_id:
            return {}
        prefix = f"{issue_count_prefix(team_id)}{scope}#"
        page = self._repository.query(
            Key("workspace_id").eq(workspace_id) & Key("counter_key").begins_with(prefix),
            limit=None,
        )
        if page.last_evaluated_key is not None:
            return None
        return {str(item["counter_key"]).removeprefix(prefix): as_issue_counts(item) for item in page.items}

    def team_issue_counts(self, workspace_id: str, team_id: str) -> dict[str, IssueCounts]:
        """Every issue count row of one team, by sort key, read strongly for a recount to pin to."""
        if not workspace_id or not team_id:
            return {}
        items = self._repository.iter_query(
            Key("workspace_id").eq(workspace_id) & Key("counter_key").begins_with(issue_count_prefix(team_id)),
            consistent=True,
        )
        return {str(item["counter_key"]): as_issue_counts(item) for item in items}

    def seed_team_issue_counts_action(self, workspace_id: str, team_id: str) -> dict[str, Any]:
        """A transaction Put starting a new team's issue counts at zero, so they are kept from its first issue."""
        return self._repository.put_action(
            {
                "workspace_id": workspace_id,
                "counter_key": team_count_key(team_id),
                COUNT_TOTAL_ATTRIBUTE: 0,
                COUNT_TRIAGE_ATTRIBUTE: 0,
                VERSION_ATTRIBUTE: 0,
                CHANGED_AT_ATTRIBUTE: int(time.time()),
            },
            condition=Attr("counter_key").not_exists(),
        )

    def replace_issue_counts(
        self,
        workspace_id: str,
        counter_key: str,
        *,
        total: int,
        triage: int,
        statuses: Mapping[str, int],
        seen_version: int | None,
        private: int = 0,
    ) -> bool:
        """Overwrite one issue count row with a recount, only if no move changed it since it was read.

        Args:
            workspace_id: The workspace the row belongs to.
            counter_key: The row's sort key.
            total: The recounted live issues.
            triage: The recounted issues awaiting triage.
            statuses: The recounted live issues per status id; zero entries are dropped.
            seen_version: The row's version when it was read, or `None` when it was absent.
            private: The recounted live private asks.

        Returns:
            Whether the write landed; `False` means a move raced the recount.
        """
        condition = (
            Attr("counter_key").not_exists() if seen_version is None else Attr(VERSION_ATTRIBUTE).eq(seen_version)
        )
        item: dict[str, Any] = {
            "workspace_id": workspace_id,
            "counter_key": counter_key,
            COUNT_TOTAL_ATTRIBUTE: max(0, total),
            COUNT_TRIAGE_ATTRIBUTE: max(0, triage),
            COUNT_PRIVATE_ATTRIBUTE: max(0, private),
            VERSION_ATTRIBUTE: (seen_version or 0) + 1,
            CHANGED_AT_ATTRIBUTE: int(time.time()),
        }
        item.update({status_count_attribute(status_id): n for status_id, n in statuses.items() if n})
        try:
            self._repository.put(item, condition=condition)
        except ConditionFailed:
            return False
        return True

    def move_issue_counts_action(
        self, workspace_id: str, counter_key: str, delta: Mapping[str, int], *, require_existing: bool
    ) -> dict[str, Any]:
        """A transaction Update adding `delta` to one issue count row's attributes and stepping its version.

        Args:
            workspace_id: The workspace the row belongs to.
            counter_key: The row's sort key.
            delta: The signed change per attribute, such as `total` or `status#<id>`.
            require_existing: Refuse the write when the row is absent, as for a team row.

        Returns:
            The Update action, for `transact_write`.
        """
        names: dict[str, str] = {"#version": VERSION_ATTRIBUTE, "#changed": CHANGED_AT_ATTRIBUTE}
        values: dict[str, Any] = {":one": 1, ":now": int(time.time())}
        additions = ["#version :one"]
        for index, (attribute, amount) in enumerate(sorted(delta.items())):
            names[f"#a{index}"] = attribute
            values[f":a{index}"] = amount
            additions.append(f"#a{index} :a{index}")
        return self._repository.update_action(
            {"workspace_id": workspace_id, "counter_key": counter_key},
            update_expression=f"ADD {', '.join(additions)} SET #changed = :now",
            expression_names=names,
            expression_values=values,
            condition=Attr("counter_key").exists() if require_existing else None,
        )

    def counted_team_check(self, workspace_id: str, team_id: str) -> dict[str, Any]:
        """A transaction ConditionCheck that one team's issue counts are still kept."""
        return self._repository.condition_check(
            {"workspace_id": workspace_id, "counter_key": team_count_key(team_id)},
            condition=Attr("counter_key").exists(),
        )
