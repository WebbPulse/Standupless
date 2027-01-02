"""The `issues` table: the content every other domain hangs off.

Issues are workspace scoped rather than team scoped so a link and a "my issues"
read can cross teams without a second write path. The team is a field, and
the index composites carry it, which is what keeps a team-filtered query one
partition read while leaving the fan-out possible.

Five composite attributes are denormalised onto every row, each one the hash key of
an index design section 3 fixes. They are recomputed on every write from the fields
they are built out of, so a row cannot end up indexed under a stale team, status
or parent. A null-valued composite is left off the item entirely, which leaves the
index sparse: an unassigned issue costs nothing in `ws_assignee-updated_at-index`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Callable, Collection, Iterable, Iterator, Literal, Mapping, TypedDict

from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel, Field, PrivateAttr, TypeAdapter
from webbpulse.dynamodb import ConditionFailed, Page, Repository, new_ulid, page_source
from webbpulse.pagination import iter_all

from app.common.db.dynamo.base import build_repository, delete_partition, utc_now
from app.common.db.dynamo.planning import MIGRATION_PARTITION
from app.common.db.dynamo.tables import ISSUES, PLANNING

STATUS_UPDATED_INDEX = "ws_team-status_updated-index"

KEY_NUMBER_INDEX = "ws_team-key_number-index"

TEAM_READ_PAGE = 500
"""The page size of a team walk: large enough that a typical team is one query."""

ASSIGNEE_UPDATED_INDEX = "ws_assignee-updated_at-index"

PARENT_CREATED_INDEX = "ws_parent-created_at-index"

CREATOR_INDEX = "created_by-workspace_id-index"

PROJECT_INDEX = "ws_team-project_id-index"
CYCLE_INDEX = "ws_team-cycle_id-index"

CHANGED_INDEX = "ws_team-changed_at-index"

TEAM_UPDATED_INDEX = "ws_team-updated_at-index"
"""Each team's issues by `updated_at`, the issue list's default order."""

TEAM_UPDATED_READY_KEY = "team_updated_index"
"""The marker the team updated index backfill writes once the index is active.

Filed in the planning table's migration partition beside the other list markers,
since a row in the issues table would reach every issues stream consumer.
"""

STATUS_CREATED_INDEX = "ws_team-status_created-index"
"""Each status group's issues newest created first, ranged on `status_created_order`."""

STATUS_PRIORITY_INDEX = "ws_team-status_priority-index"
"""Each status group's issues highest priority first, ranged on `status_priority_order`."""

STATUS_DUE_INDEX = "ws_team-status_due-index"
"""Each status group's issues soonest due first, undated last, ranged on `status_due_order`."""

STATUS_CREATED_ORDER = "status_created_order"
"""`<created_at>#<issue_id>`, fixed width, so the index order is the created sort's own and has no ties."""

STATUS_PRIORITY_ORDER = "status_priority_order"
"""`<priority rank>#<created_at>#<issue_id>`, read descending for urgent first, then newest created."""

STATUS_DUE_ORDER = "status_due_order"
"""`0#<due_date>#<issue_id>` for a dated issue and `1#<issue_id>` for an undated one, read ascending."""

SORT_ORDER_ATTRIBUTES: tuple[str, ...] = (STATUS_CREATED_ORDER, STATUS_PRIORITY_ORDER, STATUS_DUE_ORDER)
"""The status group sort keys stamped on every row, which the backfill writes onto older rows."""

STATUS_SORT_READY_KEY = "status_sort_index"
"""The marker the status sort backfill writes once every row is stamped and the indexes are active.

Filed in the planning table's migration partition beside the other list markers.
Until it exists the issue list keeps reading a status group through its team walk.
"""

CHANGED_AT = "changed_at"
"""The stamp every write moves, which the change feed index is ranged on.

Kept off the `Issue` model because it is bookkeeping for the list delta rather
than a field of the issue, and a reader never has to reason about two clocks.
"""

REVISION = "revision"
"""The counter every write to a user-owned field moves, which `replace` is conditioned on.

Kept off the `Issue` model's fields for the same reason as `changed_at`; the value
an issue was read with rides along as a private attribute instead, so a copy made
for a patch carries it into the write without any caller passing it.
"""

PULL_REQUEST_SUMMARY = "pull_request_summary"

PULL_REQUEST_SUMMARY_REVISION = "pull_request_summary_rev"
"""The counter each pull request summary write moves and is conditioned on.

Separate from `revision`, so a summary write never refuses a person's edit and an
edit never refuses a summary write; only two summary writes race each other.
"""

CONSUMER_OWNED_ATTRIBUTES: tuple[str, ...] = (
    "progress",
    "blocked_by_open_count",
    "blocking_count",
    "relation_count",
    PULL_REQUEST_SUMMARY,
)
"""Attributes only a consumer writes, which `replace` never puts back.

A patch built from a read taken before a rollup landed would otherwise restore
the stale counts.
"""

REPLACE_REMOVABLE_ATTRIBUTES: tuple[str, ...] = (
    "ws_assignee",
    "ws_parent",
    "cycle_id",
    "project_id",
    "cycle_carried_from",
    "cycle_added_at",
    "archived_at",
    "deleted_at",
    "deleted_by",
    "in_triage",
    "snoozed_until",
    "snoozed_by",
    "sla_started_at",
    "sla_breaches_at",
    "sla_paused_at",
    "sla_timezone",
    "started_at",
    "completed_at",
    "cancelled_at",
    "triage_entered_at",
    "triaged_at",
    "status_changed_at",
    "release_held_at",
    "release_held_by",
    "external_ref",
    "import_batch_id",
)
"""Attributes `as_issue_item` leaves off when empty, so `replace` removes them instead.

`import_batch_id` is never written back by `replace` at all, so the first edit of
an imported issue clears the bulk import marker and is announced like any other.
"""

REPLACE_ATTEMPTS = 3

REVISION_STEP: dict[str, int] = {":one": 1, ":zero": 0}
"""The expression values `REVISION_BUMP` reads."""

REVISION_BUMP = "#rev = if_not_exists(#rev, :zero) + :one"
"""The `SET` clause every write to a user-owned field carries, so a stale `replace` is refused."""

SYSTEM_ACTOR = "system"
"""The actor id and source a planning job's write names, so its webhook says the system made it."""

SYSTEM_STAMP = "#by = :system, #source = :system, "
"""The `SET` clauses that name the system as the last writer, for jobs that move a public field."""

SYSTEM_STAMP_NAMES: dict[str, str] = {"#by": "updated_by", "#source": "updated_source"}
"""The expression names `SYSTEM_STAMP` reads."""

SYSTEM_STAMP_VALUES: dict[str, str] = {":system": SYSTEM_ACTOR}
"""The expression values `SYSTEM_STAMP` reads."""


class IssueUpdate(TypedDict):
    """One conditional write of an issue row, shaped for both a plain update and a transaction's."""

    update_expression: str
    expression_names: dict[str, str]
    expression_values: dict[str, Any]
    condition: Any


class IssueWriteConflict(ConditionFailed):
    """The issue was written by someone else after it was read, so this write was refused.

    A subclass of `ConditionFailed` so a caller that already maps a failed
    condition keeps working, while one that wants to answer 409 or retry can
    catch this first.
    """


Priority = Literal["none", "urgent", "high", "medium", "low"]

PRIORITIES: tuple[str, ...] = ("none", "urgent", "high", "medium", "low")

_DATETIME: TypeAdapter[datetime] = TypeAdapter(datetime)

PRIORITY_ORDER: dict[str, int] = {"urgent": 0, "high": 1, "medium": 2, "low": 3, "none": 4}
"""Descending priority as the contract means it: urgent first, none last.

A sort has to be total, so `none` sorts last rather than being dropped, and the
rank is written down once here instead of at each comparison.
"""


def new_issue_id() -> str:
    """A fresh issue id, time sortable so a scan of a partition reads in creation order."""
    return new_ulid()


def ws_team(workspace_id: str, team_id: str) -> str:
    """The hash key every team-scoped index shares."""
    return f"{workspace_id}#{team_id}"


def ws_team_status(workspace_id: str, team_id: str, status_id: str) -> str:
    """The board column's hash key, one partition per status of a team.

    Composite on the status rather than the team alone, because a busy team's
    board would otherwise concentrate every read on one partition.
    """
    return f"{workspace_id}#{team_id}#{status_id}"


ARCHIVED_SUFFIX = "#archived"


def archived_ws_team_status(workspace_id: str, team_id: str, status_id: str) -> str:
    """The status composite an archived issue carries instead of its live column's.

    Moving an archived issue to its own partition keeps every board column and
    the auto-archive sweep's status reads free of archived rows, without a new
    index or a filter that would still pay for the rows it drops.
    """
    return f"{ws_team_status(workspace_id, team_id, status_id)}{ARCHIVED_SUFFIX}"


TRIAGE_SUFFIX = "triage"


def triage_ws_team_status(workspace_id: str, team_id: str) -> str:
    """The status composite every live issue awaiting triage in one team carries.

    One partition per team rather than per status, so the triage inbox is one key
    read and no board column ever sees an issue nobody has accepted yet.
    """
    return f"{ws_team(workspace_id, team_id)}#{TRIAGE_SUFFIX}"


DELETED_SUFFIX = "deleted"

TRASH_RETENTION_DAYS = 30
"""How long a deleted issue waits in its team's trash before the sweep purges it."""


def trash_ws_team(workspace_id: str, team_id: str) -> str:
    """The team composite a deleted issue carries instead of its team's.

    One partition per team, used for both `ws_team` and `ws_team_status`, so a
    deleted issue drops out of every list, board, cycle, project and change feed
    read without a filter, and the trash page is one key read of the number index.
    """
    return f"{ws_team(workspace_id, team_id)}#{DELETED_SUFFIX}"


def status_partition_key(issue: Issue, status_id: str) -> str:
    """The status composite one issue belongs under: trash, archived, triage or its live column."""
    if issue.deleted_at is not None:
        return trash_ws_team(issue.workspace_id, issue.team_id)
    if issue.archived_at is not None:
        return archived_ws_team_status(issue.workspace_id, issue.team_id, status_id)
    if issue.in_triage:
        return triage_ws_team_status(issue.workspace_id, issue.team_id)
    return ws_team_status(issue.workspace_id, issue.team_id, status_id)


def ws_assignee(workspace_id: str, assignee_id: str) -> str:
    """The "my issues" hash key, scoped to one workspace."""
    return f"{workspace_id}#{assignee_id}"


def ws_parent(workspace_id: str, parent_id: str) -> str:
    """The sub-issue listing hash key, which the rollup consumer recounts from."""
    return f"{workspace_id}#{parent_id}"


def issue_key(key_prefix: str, number: int) -> str:
    """The human key `ABC-123`, denormalised onto the issue at create time."""
    return f"{key_prefix.upper()}-{number}"


class Progress(BaseModel):
    """How many direct children an issue has, and how many are finished.

    Maintained by the rollup consumer rather than the request path, so a parent's
    counts never depend on a child write having read its parent first.
    """

    total: int = 0
    completed: int = 0


class IssueRequester(BaseModel):
    """Who asked for an issue an intake filed on their behalf, whether or not they hold a seat.

    Slack and email intake write an issue as a member, the reactor or the admin
    who turned intake on, so `created_by` alone would hide the person who asked.
    This keeps what the intake already knew about them: the source, their name,
    a Slack handle, user id and avatar, or an email address masked before it is
    stored, so no reader ever sees the full address. `user_id` names the
    workspace member behind them when one matched, and the requester is then
    shown as that member.
    """

    source: str
    name: str = ""
    handle: str | None = None
    masked_email: str | None = None
    avatar_url: str | None = None
    external_id: str | None = None
    user_id: str | None = None


class PullRequestSummaryEntry(BaseModel):
    """One linked pull request as a list row's chip shows it."""

    repository_full_name: str = ""
    number: int = 0
    title: str = ""
    url: str = ""
    state: str = "open"
    review_state: str = "none"
    ci_state: str = "none"


class PullRequestSummary(BaseModel):
    """The pull requests linked to an issue, denormalised so a list page reads no links.

    `pull_requests` is capped and ordered most advanced first, so its head is the
    one the chip draws, while `count` is every live link.
    """

    count: int = 0
    pull_requests: list[PullRequestSummaryEntry] = Field(default_factory=list)


class Issue(BaseModel):
    """One issue: the row every index composite is derived from."""

    workspace_id: str
    issue_id: str = Field(default_factory=new_issue_id)
    team_id: str
    key: str
    number: int
    title: str
    body: str | None = None
    status_id: str
    priority: str = "none"
    assignee_id: str | None = None
    delegate_id: str | None = None
    label_ids: list[str] = Field(default_factory=list)
    estimate: str | None = None
    start_date: str | None = None
    due_date: str | None = None
    parent_id: str | None = None
    cycle_id: str | None = None
    cycle_carried_from: str | None = None
    cycle_added_at: datetime | None = None
    project_id: str | None = None
    project_milestone_id: str | None = None
    sort_order: str | None = None
    progress: Progress = Field(default_factory=Progress)
    blocked_by_open_count: int = 0
    blocking_count: int = 0
    relation_count: int = 0
    pull_request_summary: PullRequestSummary | None = None
    created_by: str
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    updated_by: str | None = None
    updated_source: str | None = None
    mentioned_user_ids: list[str] = Field(default_factory=list)
    archived_at: datetime | None = None
    deleted_at: datetime | None = None
    deleted_by: str | None = None
    in_triage: bool = False
    snoozed_until: datetime | None = None
    snoozed_by: str | None = None
    sla_started_at: datetime | None = None
    sla_breaches_at: datetime | None = None
    sla_paused_at: datetime | None = None
    sla_timezone: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    cancelled_at: datetime | None = None
    triage_entered_at: datetime | None = None
    triaged_at: datetime | None = None
    status_changed_at: datetime | None = None
    release_held_at: datetime | None = None
    release_held_by: str | None = None
    external_ref: str | None = None
    import_batch_id: str | None = None
    requester: IssueRequester | None = None
    private: bool = False

    _revision: int | None = PrivateAttr(default=None)

    def entered_status_at(self) -> datetime:
        """When the issue entered its current status.

        Rows written before `status_changed_at` existed fall back to the latest
        lifecycle stamp they carry, so no backfill is needed.
        """
        if self.status_changed_at is not None:
            return self.status_changed_at
        stamps = [
            stamp
            for stamp in (
                self.started_at,
                self.completed_at,
                self.cancelled_at,
                self.triage_entered_at,
                self.triaged_at,
            )
            if stamp is not None
        ]
        return max([self.created_at, *stamps])

    def read_revision(self) -> int | None:
        """The stored revision this issue was read at, or `None` when it was built rather than read."""
        return self._revision

    def at_revision(self, revision: int | None) -> Issue:
        """Stamp the stored revision this issue stands at, answering the issue itself."""
        self._revision = revision
        return self


def index_attributes(issue: Issue, status_id: str) -> dict[str, Any]:
    """The index composites for one issue, omitting every null-valued one.

    `status_id` is passed rather than read off the issue so a caller updating the
    status computes the composite from the value it is about to write, not from the
    one still on the row.
    """
    if issue.deleted_at is not None:
        trash = trash_ws_team(issue.workspace_id, issue.team_id)
        return {"ws_team": trash, "ws_team_status": trash}
    attributes: dict[str, Any] = {
        "ws_team": ws_team(issue.workspace_id, issue.team_id),
        "ws_team_status": status_partition_key(issue, status_id),
    }
    if issue.assignee_id:
        attributes["ws_assignee"] = ws_assignee(issue.workspace_id, issue.assignee_id)
    if issue.parent_id:
        attributes["ws_parent"] = ws_parent(issue.workspace_id, issue.parent_id)
    attributes.update(sort_order_attributes(issue))
    return attributes


def created_order(issue: Issue) -> str:
    """The created sort's range value: the fixed width creation stamp, then the id as the tiebreaker.

    Args:
        issue: The issue indexed.

    Returns:
        A string whose byte order is `(created_at, issue_id)` order.
    """
    return f"{fixed_width_stamp(issue.created_at)}#{issue.issue_id}"


def priority_order(issue: Issue) -> str:
    """The priority sort's range value, which read descending lists urgent first, then newest created.

    Args:
        issue: The issue indexed.

    Returns:
        The inverted priority rank, the fixed width creation stamp and the id.
    """
    lowest = max(PRIORITY_ORDER.values())
    rank = lowest - PRIORITY_ORDER.get(issue.priority, lowest)
    return f"{rank}#{created_order(issue)}"


DUE_SET_PREFIX = "0#"
"""The `status_due_order` prefix of an issue with a due date, which sorts before every undated one."""

DUE_UNSET_PREFIX = "1#"
"""The `status_due_order` prefix of an issue with no due date."""


def due_order(issue: Issue) -> str:
    """The due sort's range value, which read ascending lists the soonest due first and undated issues last.

    Args:
        issue: The issue indexed.

    Returns:
        The dated or undated prefix, the due date when there is one, and the id.
    """
    if issue.due_date:
        return f"{DUE_SET_PREFIX}{issue.due_date}#{issue.issue_id}"
    return f"{DUE_UNSET_PREFIX}{issue.issue_id}"


def sort_order_attributes(issue: Issue) -> dict[str, str]:
    """Every status group sort key of one issue, as stored.

    Args:
        issue: The issue indexed.

    Returns:
        The range value of each status sort index, by attribute name.
    """
    return {
        STATUS_CREATED_ORDER: created_order(issue),
        STATUS_PRIORITY_ORDER: priority_order(issue),
        STATUS_DUE_ORDER: due_order(issue),
    }


INDEX_ATTRIBUTE_NAMES: tuple[str, ...] = (
    "ws_team",
    "ws_team_status",
    "ws_assignee",
    "ws_parent",
    *SORT_ORDER_ATTRIBUTES,
)
"""Every denormalised composite, so a read can strip them back off the row."""

ATTACHMENT_ATTRIBUTE_NAMES: tuple[str, ...] = ("cycle_id", "project_id")
"""The planning attachments that index an issue into `ws_team-<id>-index`.

Both indexes are sparse, so an unattached issue has to write no attribute at all
rather than a null: a row carrying `cycle_id: null` would still be indexed, and the
planning read would then have to filter out every issue in the team.
"""


SLA_FIELDS: tuple[str, ...] = ("sla_started_at", "sla_breaches_at", "sla_paused_at", "sla_timezone")
"""The SLA timer fields, left off a row without an SLA so the sweep's filter skips it."""


def serialize_datetime(value: datetime) -> str:
    """One datetime as the stored string, the same form `model_dump(mode="json")` writes.

    A key condition compares strings, so a cutoff has to be rendered exactly the
    way `updated_at` was, or the comparison would order by format rather than time.
    """
    return str(_DATETIME.dump_python(value, mode="json"))


def as_issue_item(issue: Issue) -> dict[str, Any]:
    """One issue as the stored item, carrying its index composites.

    Written through this rather than the shared `as_item` because the composites
    depend on the issue's own fields and dropping one would silently unindex a row.
    """
    item = issue.model_dump(mode="json")
    item.update(index_attributes(issue, issue.status_id))
    optional = (
        *ATTACHMENT_ATTRIBUTE_NAMES,
        "cycle_carried_from",
        "cycle_added_at",
        "archived_at",
        "deleted_at",
        "deleted_by",
        "in_triage",
        "snoozed_until",
        "snoozed_by",
        "started_at",
        "completed_at",
        "cancelled_at",
        "triage_entered_at",
        "triaged_at",
        "status_changed_at",
        "release_held_at",
        "release_held_by",
        "external_ref",
        "import_batch_id",
        "requester",
        "private",
        PULL_REQUEST_SUMMARY,
    )
    for attachment in (*optional, *SLA_FIELDS):
        if not item.get(attachment):
            item.pop(attachment, None)
    item[CHANGED_AT] = changed_stamp()
    return item


def changed_stamp() -> str:
    """The `changed_at` value a write made now carries, in the stored datetime form."""
    return serialize_datetime(utc_now())


def changed_bound(since: datetime) -> str:
    """`since` as a lower bound on `changed_at`, always with microseconds and in UTC.

    Stored stamps drop the fraction when it is zero, and `.` sorts before `Z`, so a
    bound without a fraction would sort after rows written later in the same
    second. A fixed width bound can only let such a row in twice, never drop it.
    """
    return fixed_width_stamp(since)


def fixed_width_stamp(value: datetime) -> str:
    """One moment in UTC with microseconds always written, so string order is time order.

    Args:
        value: The moment, naive ones read as UTC.

    Returns:
        The stamp as `YYYY-MM-DDTHH:MM:SS.ffffffZ`.
    """
    moment = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def as_issue(item: Mapping[str, Any]) -> Issue:
    """One stored item as an `Issue`, ignoring the index composites.

    `number` comes back as a `Decimal` from a numeric attribute, which pydantic
    coerces to `int`, so the model stays the one shape the routes see.
    """
    fields = {
        key: value
        for key, value in item.items()
        if key not in INDEX_ATTRIBUTE_NAMES and key not in (CHANGED_AT, REVISION, PULL_REQUEST_SUMMARY_REVISION)
    }
    return Issue.model_validate(fields).at_revision(int(item.get(REVISION) or 0))


def _projection(attributes: Collection[str] | None) -> dict[str, Any]:
    """The query arguments that read only the named attributes, or none of them for whole rows."""
    if attributes is None:
        return {}
    names = {f"#a{index}": name for index, name in enumerate(sorted(attributes))}
    return {"ProjectionExpression": ", ".join(names), "ExpressionAttributeNames": names}


class IssueRepository:
    """Reads and writes `issues` rows, every method workspace first."""

    def __init__(self, repository: Repository | None = None) -> None:
        """Take an injected package repository, or build this table's own."""
        self._repository = build_repository(ISSUES, repository)
        self._team_updated_ready = False
        self._status_sort_ready = False

    def team_updated_ready(self) -> bool:
        """Whether `ws_team-updated_at-index` is active, so the issue list may page off it.

        Read from the marker the backfill writes once the index serves reads. Until
        then the list keeps its team walk, so deploying before the index is built
        changes nothing. A true answer is kept for the life of this repository, since
        the marker is never removed.
        """
        if self._team_updated_ready:
            return True
        marker = build_repository(PLANNING).get(
            {"workspace_id": MIGRATION_PARTITION, "planning_key": TEAM_UPDATED_READY_KEY}
        )
        self._team_updated_ready = marker is not None
        return self._team_updated_ready

    def mark_team_updated_ready(self) -> None:
        """Record that `ws_team-updated_at-index` is active, switching the issue list onto it."""
        build_repository(PLANNING).put(
            {"workspace_id": MIGRATION_PARTITION, "planning_key": TEAM_UPDATED_READY_KEY, "kind": "migration"}
        )
        self._team_updated_ready = True

    def read_team_updated(
        self, workspace_id: str, team_id: str, *, bound: str | None, strict: bool, ascending: bool, max_items: int
    ) -> tuple[list[tuple[Issue, str]], bool]:
        """About `max_items` of one team's issues in `updated_at` order, each with its stored `updated_at`.

        The read never ends inside a run of issues sharing one `updated_at`: when
        the first page stops in one, the rest of the run is read too, so a caller
        can order the run by id and resume past it with a strict bound. The stored
        value is answered beside the issue because the index orders by that string,
        and a cursor must compare the way the index does.

        Args:
            workspace_id: The workspace the team belongs to.
            team_id: The team to read.
            bound: The `updated_at` to start from, or `None` for the start of the order.
            strict: Whether issues stamped exactly `bound` are left out.
            ascending: Oldest first rather than newest first.
            max_items: How many issues the first page reads.

        Returns:
            The issues with their stored `updated_at`, in index order, and whether the
            index may hold more past the last one.
        """
        if not workspace_id or not team_id or max_items <= 0:
            return [], False
        partition = Key("ws_team").eq(ws_team(workspace_id, team_id))
        condition = partition
        if bound is not None:
            stamp = Key("updated_at")
            if ascending:
                condition = partition & (stamp.gt(bound) if strict else stamp.gte(bound))
            else:
                condition = partition & (stamp.lt(bound) if strict else stamp.lte(bound))
        page = self._repository.query(condition, index_name=TEAM_UPDATED_INDEX, limit=max_items, ascending=ascending)
        items = list(page.items)
        resume = page.last_evaluated_key
        if resume is not None and items:
            run = Key("updated_at").eq(str(items[-1]["updated_at"]))
            while resume is not None:
                tied = self._repository.query(
                    partition & run,
                    index_name=TEAM_UPDATED_INDEX,
                    limit=TEAM_READ_PAGE,
                    start_key=resume,
                    ascending=ascending,
                )
                items.extend(tied.items)
                resume = tied.last_evaluated_key
        return [(as_issue(item), str(item["updated_at"])) for item in items], page.has_more

    def status_sort_ready(self) -> bool:
        """Whether every row carries the status sort keys and their indexes are active.

        Read from the marker the status sort backfill writes. Until then the issue
        list reads a status group through its team walk, so deploying before the
        backfill runs changes nothing. A true answer is kept for the life of this
        repository, since the marker is never removed.

        Returns:
            True once the marker exists.
        """
        if self._status_sort_ready:
            return True
        marker = build_repository(PLANNING).get(
            {"workspace_id": MIGRATION_PARTITION, "planning_key": STATUS_SORT_READY_KEY}
        )
        self._status_sort_ready = marker is not None
        return self._status_sort_ready

    def mark_status_sort_ready(self) -> None:
        """Record that the status sort indexes are complete, switching status group reads onto them."""
        build_repository(PLANNING).put(
            {"workspace_id": MIGRATION_PARTITION, "planning_key": STATUS_SORT_READY_KEY, "kind": "migration"}
        )
        self._status_sort_ready = True

    def read_status_sorted(
        self,
        workspace_id: str,
        team_id: str,
        status_id: str,
        *,
        index_name: str,
        attribute: str,
        span: tuple[str, str] | None,
        bound: str | None,
        ascending: bool,
        start_key: dict[str, Any] | None,
        max_items: int,
    ) -> Page:
        """One page of a live status group's issues in the order of one of its sort indexes.

        Args:
            workspace_id: The workspace the team belongs to.
            team_id: The team whose status group is read.
            status_id: The status whose live column is read.
            index_name: The status sort index to read.
            attribute: The index's range attribute.
            span: The inclusive range of values to read, or `None` for the whole group.
            bound: The value to resume from, inclusive, or `None` for the start of the span.
            ascending: Whether the read climbs the range rather than descending it.
            start_key: The previous page's `LastEvaluatedKey` within the same read.
            max_items: How many items the page reads.

        Returns:
            The raw page, items carrying their range values.
        """
        partition = Key("ws_team_status").eq(ws_team_status(workspace_id, team_id, status_id))
        value = Key(attribute)
        low, high = span if span is not None else (None, None)
        if bound is not None:
            if ascending:
                low = bound
            else:
                high = bound
        condition = partition
        if low is not None and high is not None:
            condition = partition & value.between(low, high)
        elif low is not None:
            condition = partition & value.gte(low)
        elif high is not None:
            condition = partition & value.lte(high)
        return self._repository.query(
            condition, index_name=index_name, limit=max_items, start_key=start_key, ascending=ascending
        )

    def stamp_sort_orders(self, item: Mapping[str, Any]) -> bool | None:
        """Write the status sort keys onto one stored row that lacks them, for the backfill.

        Conditioned on the row still standing at the revision it was read at, so a
        write landing in between is never overwritten with keys built from stale
        fields.

        Args:
            item: The stored row, as a scan read it.

        Returns:
            True when written, False when it already carried the right keys, and
            `None` when it changed or went since it was read and needs another run.
        """
        wanted = sort_order_attributes(as_issue(item))
        if all(item.get(name) == value for name, value in wanted.items()):
            return False
        revision = int(item.get(REVISION) or 0)
        guard = Attr("issue_id").exists()
        if revision:
            guard = guard & Attr(REVISION).eq(revision)
        else:
            guard = guard & Attr(REVISION).not_exists()
        names = {f"#s{index}": name for index, name in enumerate(wanted)}
        values = {f":s{index}": value for index, value in enumerate(wanted.values())}
        try:
            self._repository.update(
                {"workspace_id": item["workspace_id"], "issue_id": item["issue_id"]},
                update_expression="SET " + ", ".join(f"#s{index} = :s{index}" for index in range(len(wanted))),
                expression_names=names,
                expression_values=values,
                condition=guard,
            )
        except ConditionFailed:
            return None
        return True

    def delete_workspace_rows(self, workspace_id: str) -> int:
        """Delete every row this table holds for one workspace, for the workspace purge."""
        return delete_partition(self._repository, ISSUES, workspace_id)

    def get(
        self, workspace_id: str, issue_id: str, *, include_deleted: bool = False, consistent: bool = False
    ) -> Issue | None:
        """One issue of this workspace, or `None`; a deleted issue only with `include_deleted`.

        `consistent` reads the row strongly, so a write that just landed is seen.
        """
        if not workspace_id or not issue_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "issue_id": issue_id}, consistent=consistent)
        if item is None:
            return None
        issue = as_issue(item)
        return issue if include_deleted or issue.deleted_at is None else None

    def get_many(self, workspace_id: str, issue_ids: list[str], *, consistent: bool = False) -> dict[str, Issue]:
        """The named live issues keyed by id, skipping any that are gone or deleted.

        One `BatchGetItem` behind the links list, so rendering a pair's titles costs
        one call rather than one per link row. `consistent` reads the table strongly,
        so a write that just landed is seen, at twice the read cost.
        """
        wanted = [issue_id for issue_id in dict.fromkeys(issue_ids) if issue_id]
        if not workspace_id or not wanted:
            return {}
        items = self._repository.batch_get(
            [{"workspace_id": workspace_id, "issue_id": issue_id} for issue_id in wanted],
            consistent=consistent,
        )
        issues = (as_issue(item) for item in items)
        return {issue.issue_id: issue for issue in issues if issue.deleted_at is None}

    def create(self, issue: Issue) -> Issue:
        """Store a new issue, raising `ConditionFailed` when the id is taken.

        The key was already allocated by the counter, so a collision here is an id
        reuse rather than a lost race, and it must never overwrite the other row.
        """
        self._repository.put(as_issue_item(issue), condition=Attr("issue_id").not_exists())
        return issue

    def create_action(self, issue: Issue) -> dict[str, Any]:
        """The transaction Put `create` would make, conditional on the id being free."""
        return self._repository.put_action(as_issue_item(issue), condition=Attr("issue_id").not_exists())

    def replace(
        self,
        issue: Issue,
        *,
        condition: Any = None,
        keep_import_batch: bool = False,
        restoring: bool = False,
    ) -> Issue:
        """Write one issue over an existing row, recomputing its index composites.

        Every field and composite is rebuilt from the finished model so the
        composites stay consistent, but through an `UpdateItem` rather than a put,
        so the rollup counts in `CONSUMER_OWNED_ATTRIBUTES` are never written back
        stale. An issue that was read carries the revision it was read at, and
        the write is conditioned on the row still holding it; a write landing in
        between raises `IssueWriteConflict` rather than being silently reverted.
        `condition` is ANDed on, and a miss of it or of the existence check raises
        `ConditionFailed`. `keep_import_batch` is the importer's re-run, which
        writes the new batch id so its update stays off the announcing paths too.
        A deleted row is refused unless `restoring`, so a stale writer can never
        pull an issue back out of the trash.
        """
        read_at = issue.read_revision()
        change = self._replacement(issue, condition=condition, keep_import_batch=keep_import_batch, restoring=restoring)
        try:
            stored = self._repository.update(
                {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id}, **change, return_values="ALL_NEW"
            )
        except ConditionFailed as exc:
            if read_at is not None and self._moved_on(issue, read_at):
                raise IssueWriteConflict(exc.table, exc.condition, exc.key) from exc
            raise
        return as_issue(stored) if stored is not None else issue

    def reimport_action(self, issue: Issue) -> dict[str, Any]:
        """The transaction Update `replace` would make for an importer's re-run, under the same conditions."""
        return self._repository.update_action(
            {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id},
            **self._replacement(issue, keep_import_batch=True),
        )

    def _replacement(
        self, issue: Issue, *, condition: Any = None, keep_import_batch: bool = False, restoring: bool = False
    ) -> IssueUpdate:
        """The conditional update `replace` writes, on its own or inside a transaction."""
        item = as_issue_item(issue)
        dropped = ("workspace_id", "issue_id", *CONSUMER_OWNED_ATTRIBUTES)
        for attribute in dropped if keep_import_batch else (*dropped, "import_batch_id"):
            item.pop(attribute, None)
        read_at = issue.read_revision()
        guard = Attr("issue_id").exists()
        if not restoring:
            guard = guard & Attr("deleted_at").not_exists()
        if read_at is not None:
            if read_at:
                guard = guard & Attr(REVISION).eq(read_at)
            else:
                guard = guard & (Attr(REVISION).not_exists() | Attr(REVISION).eq(0))
        if condition is not None:
            guard = guard & condition
        names: dict[str, str] = {}
        values: dict[str, Any] = {}
        sets: list[str] = []
        for index, (attribute, value) in enumerate(item.items()):
            names[f"#a{index}"] = attribute
            values[f":a{index}"] = value
            sets.append(f"#a{index} = :a{index}")
        names["#rev"] = REVISION
        values.update(REVISION_STEP)
        sets.append(REVISION_BUMP)
        removes: list[str] = []
        for index, attribute in enumerate(name for name in REPLACE_REMOVABLE_ATTRIBUTES if name not in item):
            names[f"#r{index}"] = attribute
            removes.append(f"#r{index}")
        expression = "SET " + ", ".join(sets)
        if removes:
            expression += " REMOVE " + ", ".join(removes)
        return {
            "update_expression": expression,
            "expression_names": names,
            "expression_values": values,
            "condition": guard,
        }

    def _moved_on(self, issue: Issue, read_at: int) -> bool:
        """Whether the row still exists but no longer stands at the revision `issue` was read at."""
        current = self._repository.get({"workspace_id": issue.workspace_id, "issue_id": issue.issue_id})
        return current is not None and int(current.get(REVISION) or 0) != read_at

    def replace_with(
        self, issue: Issue, change: Callable[[Issue], Issue | None], *, attempts: int = REPLACE_ATTEMPTS
    ) -> Issue | None:
        """Apply `change` to `issue` and write it, re-reading and reapplying on a concurrent write.

        For writes the system makes on someone's behalf, where losing the race
        should mean redoing the change on the fresh row rather than failing.
        `change` answers `None` to skip the write. Answers the stored issue, or
        `None` when the issue is gone or `change` skipped it; raises
        `IssueWriteConflict` once `attempts` are spent.
        """
        current: Issue | None = issue
        for attempt in range(attempts):
            if current is None:
                return None
            planned = change(current)
            if planned is None:
                return None
            try:
                return self.replace(planned)
            except IssueWriteConflict:
                if attempt == attempts - 1:
                    raise
                current = self.get(issue.workspace_id, issue.issue_id)
            except ConditionFailed:
                return None
        return None

    def soft_delete(self, issue: Issue, actor_id: str, now: datetime, *, source: str | None = None) -> Issue:
        """Move one live issue to its team's trash, raising `ConditionFailed` when it is gone or deleted.

        Children keep their `parent_id`, so a restore brings the tree back as it was;
        the deleted parent simply drops out of every read that resolves it. The
        deleter becomes `updated_by`, so the row never names an earlier writer.
        """
        return self.replace(self._trashed(issue, actor_id, now, source))

    def soft_delete_action(
        self, issue: Issue, actor_id: str, now: datetime, *, source: str | None = None
    ) -> dict[str, Any]:
        """The transaction Update `soft_delete` would make, for an issue that is still unarchived."""
        return self._repository.update_action(
            {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id},
            **self._replacement(
                self._trashed(issue, actor_id, now, source), condition=Attr("archived_at").not_exists()
            ),
        )

    def _trashed(self, issue: Issue, actor_id: str, now: datetime, source: str | None) -> Issue:
        """The issue as it stands in the trash, still at the revision it was read at."""
        deleted = issue.model_copy(
            update={"deleted_at": now, "deleted_by": actor_id, "updated_by": actor_id, "updated_source": source}
        )
        return deleted.at_revision(issue.read_revision())

    def restore(self, issue: Issue, actor_id: str, now: datetime, *, source: str | None = None) -> Issue:
        """Take one deleted issue back out of the trash, raising `ConditionFailed` when it is not there.

        `issue` is the deleted row with any repairs already applied, such as a
        status that no longer exists. `updated_at` moves, so the restored issue
        sorts as freshly touched and no sweep acts on it within the hour.
        """
        return self.replace(
            self._untrashed(issue, actor_id, now, source), condition=Attr("deleted_at").exists(), restoring=True
        )

    def restore_action(
        self, issue: Issue, actor_id: str, now: datetime, *, source: str | None = None
    ) -> dict[str, Any]:
        """The transaction Update `restore` would make, for a deleted issue that is not archived."""
        return self._repository.update_action(
            {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id},
            **self._replacement(
                self._untrashed(issue, actor_id, now, source),
                condition=Attr("deleted_at").exists() & Attr("archived_at").not_exists(),
                restoring=True,
            ),
        )

    def _untrashed(self, issue: Issue, actor_id: str, now: datetime, source: str | None) -> Issue:
        """The issue as it stands once restored, still at the revision it was read at."""
        restored = issue.model_copy(
            update={
                "deleted_at": None,
                "deleted_by": None,
                "updated_at": now,
                "updated_by": actor_id,
                "updated_source": source,
            }
        )
        return restored.at_revision(issue.read_revision())

    def iter_trash(self, workspace_id: str, team_id: str, *, max_items: int = 2000) -> list[Issue]:
        """Every deleted issue of one team, newest number first, from the trash partition."""
        if not workspace_id or not team_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team").eq(trash_ws_team(workspace_id, team_id)),
            index_name=KEY_NUMBER_INDEX,
            ascending=False,
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def iter_trash_due(self, workspace_id: str, team_id: str, cutoff: datetime, *, max_items: int = 200) -> list[Issue]:
        """The deleted issues of one team deleted before `cutoff`, which the purge sweep removes."""
        if not workspace_id or not team_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team").eq(trash_ws_team(workspace_id, team_id)),
            index_name=KEY_NUMBER_INDEX,
            filter_expression=Attr("deleted_at").lt(serialize_datetime(cutoff)),
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def page_with_trash_after(self, workspace_id: str, team_id: str, after: int, *, limit: int = 25) -> list[Issue]:
        """Up to `limit` of a team's issues numbered above `after`, live or in its trash, lowest first.

        The team purge's cursor, like `page_after`, reading both partitions so a
        deleted issue's rows go with its team too.
        """
        live = self.page_after(workspace_id, team_id, after, limit=limit)
        if not workspace_id or not team_id:
            return live
        page = self._repository.query(
            Key("ws_team").eq(trash_ws_team(workspace_id, team_id)) & Key("number").gt(after),
            index_name=KEY_NUMBER_INDEX,
            limit=limit,
            ascending=True,
        )
        merged = sorted([*live, *(as_issue(item) for item in page.items)], key=lambda issue: issue.number)
        return merged[:limit]

    def set_progress(self, workspace_id: str, issue_id: str, total: int, completed: int) -> Issue | None:
        """Write one issue's rollup counts, or `None` when the issue is gone.

        The only write the consumer makes, and it touches nothing else on the row,
        so a rollup landing beside a concurrent patch cannot revert a field.
        `updated_at` is deliberately left alone: a rollup is not a user edit and
        must not reorder the list view.
        """
        key = {"workspace_id": workspace_id, "issue_id": issue_id}
        try:
            item = self._repository.update(
                key,
                update_expression="SET #progress = :progress, #changed = :changed",
                expression_names={"#progress": "progress", "#changed": CHANGED_AT},
                expression_values={":progress": {"total": total, "completed": completed}, ":changed": changed_stamp()},
                condition=Attr("issue_id").exists(),
                return_values="ALL_NEW",
            )
        except ConditionFailed:
            return None
        return as_issue(item) if item is not None else None

    def read_pull_request_summary(
        self, workspace_id: str, issue_id: str
    ) -> tuple[PullRequestSummary | None, int] | None:
        """One issue's stored pull request summary and its revision, or `None` when the issue is gone.

        A strongly consistent read, because the revision it answers guards the
        next summary write.
        """
        if not workspace_id or not issue_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "issue_id": issue_id}, consistent=True)
        if item is None:
            return None
        raw = item.get(PULL_REQUEST_SUMMARY)
        summary = PullRequestSummary.model_validate(raw) if isinstance(raw, Mapping) else None
        return summary, int(item.get(PULL_REQUEST_SUMMARY_REVISION) or 0)

    def set_pull_request_summary(
        self, workspace_id: str, issue_id: str, summary: PullRequestSummary | None, *, expected_revision: int
    ) -> bool:
        """Write or clear one issue's pull request summary if no other summary write landed since the read.

        Touches nothing a person edits and leaves `updated_at` alone, like the
        rollup writes, but moves `changed_at` so open lists pick the chip up.
        Answers `False` on a lost race or a deleted issue.
        """
        names = {
            "#summary": PULL_REQUEST_SUMMARY,
            "#summary_rev": PULL_REQUEST_SUMMARY_REVISION,
            "#changed": CHANGED_AT,
        }
        values: dict[str, Any] = {":next_rev": expected_revision + 1, ":changed": changed_stamp()}
        sets = ["#summary_rev = :next_rev", "#changed = :changed"]
        expression = ""
        if summary is not None and summary.count > 0:
            values[":summary"] = summary.model_dump(mode="json")
            sets.append("#summary = :summary")
            expression = "SET " + ", ".join(sets)
        else:
            expression = "SET " + ", ".join(sets) + " REMOVE #summary"
        guard = Attr("issue_id").exists()
        if expected_revision:
            guard = guard & Attr(PULL_REQUEST_SUMMARY_REVISION).eq(expected_revision)
        else:
            guard = guard & Attr(PULL_REQUEST_SUMMARY_REVISION).not_exists()
        try:
            self._repository.update(
                {"workspace_id": workspace_id, "issue_id": issue_id},
                update_expression=expression,
                expression_names=names,
                expression_values=values,
                condition=guard,
            )
        except ConditionFailed:
            return False
        return True

    def carry_to_cycle(self, workspace_id: str, issue_id: str, from_cycle: str, to_cycle: str) -> Issue | None:
        """Move one issue from a closed cycle into the next, or `None` when it already left.

        Conditional on the issue still sitting in `from_cycle`, so a planner who
        moved it meanwhile keeps their choice and a repeated close is a no-op. The
        issue is stamped with the cycle it left, which is how the planning rollup
        tells a carry-over from a planner's own move, and `cycle_added_at` is the
        close, so a carry-over reads as added after the new cycle's start unless
        it lands within that cycle's first day. `updated_at` is left alone,
        because a close is not an edit and must not reorder the list view, while
        `updated_by` names the system so the webhook does not credit the last editor.
        """
        if not workspace_id or not issue_id or not from_cycle or not to_cycle:
            return None
        try:
            item = self._repository.update(
                {"workspace_id": workspace_id, "issue_id": issue_id},
                update_expression="SET #cycle = :to, #carried = :from, #added = :changed, #changed = :changed, "
                + SYSTEM_STAMP
                + REVISION_BUMP,
                expression_names={
                    "#cycle": "cycle_id",
                    "#carried": "cycle_carried_from",
                    "#added": "cycle_added_at",
                    "#changed": CHANGED_AT,
                    "#rev": REVISION,
                    **SYSTEM_STAMP_NAMES,
                },
                expression_values={
                    ":to": to_cycle,
                    ":from": from_cycle,
                    ":changed": changed_stamp(),
                    **SYSTEM_STAMP_VALUES,
                    **REVISION_STEP,
                },
                condition=Attr("issue_id").exists() & Attr("deleted_at").not_exists() & Attr("cycle_id").eq(from_cycle),
                return_values="ALL_NEW",
            )
        except ConditionFailed:
            return None
        return as_issue(item) if item is not None else None

    def add_to_cycle(self, workspace_id: str, issue_id: str, cycle_id: str) -> Issue | None:
        """Put one issue with no cycle into `cycle_id`, or `None` when it already has one.

        Conditional on the issue carrying no cycle, so a planner's own choice made
        meanwhile always wins and a redelivered record is a no-op. It stamps
        `cycle_added_at` with the add. `updated_at` is
        left alone, because the automatic add is not an edit to the issue, while
        `updated_by` names the system so the webhook does not credit the last editor.
        """
        if not workspace_id or not issue_id or not cycle_id:
            return None
        try:
            item = self._repository.update(
                {"workspace_id": workspace_id, "issue_id": issue_id},
                update_expression="SET #cycle = :cycle, #added = :changed, #changed = :changed, "
                + SYSTEM_STAMP
                + REVISION_BUMP,
                expression_names={
                    "#cycle": "cycle_id",
                    "#added": "cycle_added_at",
                    "#changed": CHANGED_AT,
                    "#rev": REVISION,
                    **SYSTEM_STAMP_NAMES,
                },
                expression_values={
                    ":cycle": cycle_id,
                    ":changed": changed_stamp(),
                    **SYSTEM_STAMP_VALUES,
                    **REVISION_STEP,
                },
                condition=Attr("issue_id").exists() & Attr("deleted_at").not_exists() & Attr("cycle_id").not_exists(),
                return_values="ALL_NEW",
            )
        except ConditionFailed:
            return None
        return as_issue(item) if item is not None else None

    def iter_for_cycle(self, workspace_id: str, team_id: str, cycle_id: str, *, max_items: int = 2000) -> list[Issue]:
        """Every issue of one team attached to one cycle, from the sparse cycle index."""
        if not workspace_id or not team_id or not cycle_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team").eq(ws_team(workspace_id, team_id)) & Key("cycle_id").eq(cycle_id),
            index_name=CYCLE_INDEX,
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def set_blocked_by_open_count(self, workspace_id: str, issue_id: str, count: int) -> Issue | None:
        """Write how many open issues block this one, or `None` when the issue is gone.

        A single-attribute update for the same reason as `set_progress`: it is a
        derived value, so it must not revert a concurrent patch or move
        `updated_at`.
        """
        key = {"workspace_id": workspace_id, "issue_id": issue_id}
        try:
            item = self._repository.update(
                key,
                update_expression="SET #blocked = :blocked, #changed = :changed",
                expression_names={"#blocked": "blocked_by_open_count", "#changed": CHANGED_AT},
                expression_values={":blocked": count, ":changed": changed_stamp()},
                condition=Attr("issue_id").exists(),
                return_values="ALL_NEW",
            )
        except ConditionFailed:
            return None
        return as_issue(item) if item is not None else None

    def set_blocking_count(self, workspace_id: str, issue_id: str, count: int) -> Issue | None:
        """Write how many issues this open issue blocks, or `None` when the issue is gone.

        A single-attribute update like `set_blocked_by_open_count`, so it never
        reverts a concurrent patch or moves `updated_at`.
        """
        key = {"workspace_id": workspace_id, "issue_id": issue_id}
        try:
            item = self._repository.update(
                key,
                update_expression="SET #blocking = :blocking, #changed = :changed",
                expression_names={"#blocking": "blocking_count", "#changed": CHANGED_AT},
                expression_values={":blocking": count, ":changed": changed_stamp()},
                condition=Attr("issue_id").exists(),
                return_values="ALL_NEW",
            )
        except ConditionFailed:
            return None
        return as_issue(item) if item is not None else None

    def set_relation_count(self, workspace_id: str, issue_id: str, count: int) -> Issue | None:
        """Write how many links the issue holds in either direction, or `None` when the issue is gone.

        A single-attribute update like `set_blocking_count`, so it never reverts
        a concurrent patch or moves `updated_at`.
        """
        key = {"workspace_id": workspace_id, "issue_id": issue_id}
        try:
            item = self._repository.update(
                key,
                update_expression="SET #relations = :relations, #changed = :changed",
                expression_names={"#relations": "relation_count", "#changed": CHANGED_AT},
                expression_values={":relations": count, ":changed": changed_stamp()},
                condition=Attr("issue_id").exists(),
                return_values="ALL_NEW",
            )
        except ConditionFailed:
            return None
        return as_issue(item) if item is not None else None

    def link_imported_parent(self, workspace_id: str, issue_id: str, parent_id: str, import_batch_id: str) -> bool:
        """Set the parent of an issue one import wrote, answering whether this call set it.

        The import's link pass is the only caller. Unlike `replace`, it keeps
        `import_batch_id` on the row, so the stream consumers still read the write
        as part of the import and stay quiet, while the rollup counts the child. It
        only lands while the row carries that import's marker and no parent, so a
        re-run links nothing twice and an issue someone edited since is left alone.
        `updated_at` stays put, because the link completes the import rather than
        editing the issue.
        """
        if not workspace_id or not issue_id or not parent_id or not import_batch_id:
            return False
        try:
            self._repository.update(
                {"workspace_id": workspace_id, "issue_id": issue_id},
                update_expression="SET #parent = :parent, #ws_parent = :ws_parent, #changed = :changed, "
                + REVISION_BUMP,
                expression_names={
                    "#parent": "parent_id",
                    "#ws_parent": "ws_parent",
                    "#changed": CHANGED_AT,
                    "#rev": REVISION,
                },
                expression_values={
                    ":parent": parent_id,
                    ":ws_parent": ws_parent(workspace_id, parent_id),
                    ":changed": changed_stamp(),
                    **REVISION_STEP,
                },
                condition=Attr("issue_id").exists()
                & Attr("import_batch_id").eq(import_batch_id)
                & (Attr("parent_id").not_exists() | Attr("parent_id").attribute_type("NULL")),
                return_values="ALL_NEW",
            )
        except ConditionFailed:
            return False
        return True

    def clear_project_milestone(self, workspace_id: str, issue_id: str, milestone_id: str) -> Issue | None:
        """Take one milestone off one issue, or `None` when it no longer carries it.

        Conditional on the issue still pointing at that milestone, so a move made
        after the milestone was deleted is never undone. It leaves `updated_at`
        alone, because it is a consequence of a planning change rather than an
        edit to the issue, and names the system as `updated_by` for the webhook.
        """
        key = {"workspace_id": workspace_id, "issue_id": issue_id}
        try:
            item = self._repository.update(
                key,
                update_expression="REMOVE #milestone SET #changed = :changed, " + SYSTEM_STAMP + REVISION_BUMP,
                expression_names={
                    "#milestone": "project_milestone_id",
                    "#changed": CHANGED_AT,
                    "#rev": REVISION,
                    **SYSTEM_STAMP_NAMES,
                },
                expression_values={":changed": changed_stamp(), **SYSTEM_STAMP_VALUES, **REVISION_STEP},
                condition=Attr("issue_id").exists() & Attr("project_milestone_id").eq(milestone_id),
                return_values="ALL_NEW",
            )
        except ConditionFailed:
            return None
        return as_issue(item) if item is not None else None

    def archive(
        self,
        issue: Issue,
        archived_at: datetime,
        *,
        actor_id: str,
        source: str | None = None,
        expect_updated_at: datetime | None = None,
    ) -> Issue | None:
        """Archive one issue, or `None` when it is gone, already archived or changed since it was read.

        Conditional on the issue still carrying the status it was read with and on
        no archive stamp, so a repeated sweep or a double click is a no-op and a
        status change landing meanwhile is never hidden. The sweep also passes the
        `updated_at` it saw, so an edit made after its read resets the clock rather
        than being archived out from under the editor. `updated_at` itself is left
        alone: an archive is not an edit and must not reorder the list view, but
        `updated_by` and `updated_source` name the archiver for the outbound webhook.
        """
        change = self._archiving(issue, archived_at, actor_id, source, expect_updated_at)
        try:
            item = self._repository.update(
                {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id}, **change, return_values="ALL_NEW"
            )
        except ConditionFailed:
            return None
        return as_issue(item) if item is not None else None

    def archive_action(
        self,
        issue: Issue,
        archived_at: datetime,
        *,
        actor_id: str,
        source: str | None = None,
        expect_updated_at: datetime | None = None,
    ) -> dict[str, Any]:
        """The transaction Update `archive` would make, under the same conditions."""
        return self._repository.update_action(
            {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id},
            **self._archiving(issue, archived_at, actor_id, source, expect_updated_at),
        )

    def _archiving(
        self,
        issue: Issue,
        archived_at: datetime,
        actor_id: str,
        source: str | None,
        expect_updated_at: datetime | None,
    ) -> IssueUpdate:
        """The conditional update that stamps one issue archived."""
        condition = (
            Attr("issue_id").exists()
            & Attr("deleted_at").not_exists()
            & Attr("archived_at").not_exists()
            & Attr("status_id").eq(issue.status_id)
        )
        if expect_updated_at is not None:
            condition = condition & Attr("updated_at").eq(serialize_datetime(expect_updated_at))
        return {
            "update_expression": "SET #archived = :archived, #status_key = :status_key, #changed = :changed, "
            "#by = :by, #source = :source, " + REVISION_BUMP,
            "expression_names": {
                "#archived": "archived_at",
                "#status_key": "ws_team_status",
                "#changed": CHANGED_AT,
                "#by": "updated_by",
                "#source": "updated_source",
                "#rev": REVISION,
            },
            "expression_values": {
                **REVISION_STEP,
                ":by": actor_id,
                ":source": source,
                ":archived": serialize_datetime(archived_at),
                ":changed": changed_stamp(),
                ":status_key": archived_ws_team_status(issue.workspace_id, issue.team_id, issue.status_id),
            },
            "condition": condition,
        }

    def unarchive(self, issue: Issue, actor_id: str, now: datetime, *, source: str | None = None) -> Issue | None:
        """Restore one archived issue, or `None` when it is gone, not archived or moved since it was read.

        Unlike the archive this bumps `updated_at`, because the sweep measures the
        archive period from it and would otherwise re-archive the issue within the
        hour.
        """
        try:
            item = self._repository.update(
                {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id},
                **self._unarchiving(issue, actor_id, now, source),
                return_values="ALL_NEW",
            )
        except ConditionFailed:
            return None
        return as_issue(item) if item is not None else None

    def unarchive_action(
        self, issue: Issue, actor_id: str, now: datetime, *, source: str | None = None
    ) -> dict[str, Any]:
        """The transaction Update `unarchive` would make, under the same conditions."""
        return self._repository.update_action(
            {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id},
            **self._unarchiving(issue, actor_id, now, source),
        )

    def _unarchiving(self, issue: Issue, actor_id: str, now: datetime, source: str | None) -> IssueUpdate:
        """The conditional update that clears one issue's archive stamp."""
        return {
            "update_expression": "REMOVE #archived SET #status_key = :status_key, #updated = :now, #by = :by, "
            "#changed = :changed, #source = :source, " + REVISION_BUMP,
            "expression_names": {
                "#rev": REVISION,
                "#changed": CHANGED_AT,
                "#source": "updated_source",
                "#archived": "archived_at",
                "#status_key": "ws_team_status",
                "#updated": "updated_at",
                "#by": "updated_by",
            },
            "expression_values": {
                ":status_key": status_partition_key(issue.model_copy(update={"archived_at": None}), issue.status_id),
                ":now": serialize_datetime(now),
                ":by": actor_id,
                ":source": source,
                ":changed": changed_stamp(),
                **REVISION_STEP,
            },
            "condition": Attr("issue_id").exists()
            & Attr("deleted_at").not_exists()
            & Attr("archived_at").exists()
            & Attr("status_id").eq(issue.status_id),
        }

    def iter_changed_since(
        self, workspace_id: str, team_id: str, since: datetime, *, max_items: int = 500
    ) -> list[tuple[Issue, datetime]]:
        """Every issue of one team written after `since` with its `changed_at`, oldest first.

        A key condition on the change feed index, so a poll that finds nothing pays
        for an empty query rather than for the team's rows. Archived rows come back
        too, because an archive is a change a cached list has to drop. The stamp is
        returned beside the issue because the model does not carry it and the
        caller's next cursor is built from it.
        """
        if not workspace_id or not team_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team").eq(ws_team(workspace_id, team_id)) & Key(CHANGED_AT).gt(changed_bound(since)),
            index_name=CHANGED_INDEX,
            ascending=True,
            max_items=max_items,
        )
        return [(as_issue(item), _DATETIME.validate_python(item[CHANGED_AT])) for item in items]

    def iter_finished_before(
        self, workspace_id: str, team_id: str, status_id: str, cutoff: datetime, *, max_items: int = 200
    ) -> list[Issue]:
        """The live issues of one status column last updated before `cutoff`, oldest first.

        A key condition on the status index rather than a filter, so the sweep
        reads exactly the issues that are due and pays nothing for the rest of
        the column. Archived issues sit in their own partition and never appear.
        """
        if not workspace_id or not team_id or not status_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team_status").eq(ws_team_status(workspace_id, team_id, status_id))
            & Key("updated_at").lt(serialize_datetime(cutoff)),
            index_name=STATUS_UPDATED_INDEX,
            ascending=True,
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def iter_for_project(
        self, workspace_id: str, team_id: str, project_id: str, *, max_items: int = 5000
    ) -> list[Issue]:
        """Every issue of one team attached to one project, through the sparse project index."""
        if not workspace_id or not team_id or not project_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team").eq(ws_team(workspace_id, team_id)) & Key("project_id").eq(project_id),
            index_name=PROJECT_INDEX,
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def iter_with_any_project(self, workspace_id: str, team_id: str, *, max_items: int) -> list[Issue]:
        """Up to `max_items` issues of one team attached to any project.

        A key read of the team's whole partition of the sparse project index, which
        holds only attached issues, so the team's unattached issues cost nothing.
        """
        if not workspace_id or not team_id or max_items <= 0:
            return []
        items = self._repository.iter_query(
            Key("ws_team").eq(ws_team(workspace_id, team_id)),
            index_name=PROJECT_INDEX,
            max_items=max_items,
            page_size=min(max_items, TEAM_READ_PAGE),
        )
        return [as_issue(item) for item in items]

    def iter_live_for_status(self, workspace_id: str, team_id: str, status_id: str, *, max_items: int) -> list[Issue]:
        """Up to `max_items` live issues of one board column, newest first by `updated_at`.

        Only the column's own partition is read: the team's triage and archived
        issues in the same status sit in partitions of their own and cost nothing here.
        """
        if not workspace_id or not team_id or not status_id or max_items <= 0:
            return []
        items = self._repository.iter_query(
            Key("ws_team_status").eq(ws_team_status(workspace_id, team_id, status_id)),
            index_name=STATUS_UPDATED_INDEX,
            ascending=False,
            max_items=max_items,
            page_size=min(max_items, TEAM_READ_PAGE),
        )
        return [as_issue(item) for item in items]

    def delete(self, workspace_id: str, issue_id: str) -> bool:
        """Hard-delete one issue row, live or in the trash, reporting whether one was there."""
        if self.get(workspace_id, issue_id, include_deleted=True) is None:
            return False
        self._repository.delete({"workspace_id": workspace_id, "issue_id": issue_id})
        return True

    def delete_live_action(self, workspace_id: str, issue_id: str) -> dict[str, Any]:
        """A transaction Delete of one issue row, conditional on it being neither archived nor in the trash."""
        return self._repository.delete_action(
            {"workspace_id": workspace_id, "issue_id": issue_id},
            condition=Attr("issue_id").exists() & Attr("deleted_at").not_exists() & Attr("archived_at").not_exists(),
        )

    def count_live(self, workspace_id: str) -> int:
        """How many unarchived issues the workspace holds outside the trash, counted strongly consistently.

        DynamoDB counts the partition without returning a row, so it costs a
        request per megabyte of issues stored, archived ones included.
        """
        if not workspace_id:
            return 0
        return self._repository.count(
            Key("workspace_id").eq(workspace_id),
            filter_expression=Attr("archived_at").not_exists() & Attr("deleted_at").not_exists(),
            consistent=True,
        )

    def get_by_number(
        self, workspace_id: str, team_id: str, number: int, *, include_deleted: bool = False
    ) -> Issue | None:
        """The issue holding one number in one team, or `None`.

        Reads `ws_team-key_number-index` rather than scanning the workspace, which
        is what makes `GET /issues/by-key/{key}` one query. `include_deleted` also
        reads the team's trash partition, so a deleted issue's page still resolves.
        """
        if not workspace_id or not team_id:
            return None
        partitions = [ws_team(workspace_id, team_id)]
        if include_deleted:
            partitions.append(trash_ws_team(workspace_id, team_id))
        for partition in partitions:
            page = self._repository.query(
                Key("ws_team").eq(partition) & Key("number").eq(number),
                index_name=KEY_NUMBER_INDEX,
                limit=1,
            )
            if page.items:
                return as_issue(page.items[0])
        return None

    def list_for_team(
        self,
        workspace_id: str,
        team_id: str,
        *,
        limit: int = 200,
        start_key: Mapping[str, Any] | None = None,
        ascending: bool = False,
    ) -> Page:
        """One page of a team's issues by number, newest first by default.

        `ws_team-key_number-index` is the only index covering a whole team in
        one query: the status index is partitioned per status by design, so a
        team-wide read would otherwise be one query per column.
        """
        return self._repository.query(
            Key("ws_team").eq(ws_team(workspace_id, team_id)),
            index_name=KEY_NUMBER_INDEX,
            limit=limit,
            start_key=dict(start_key) if start_key else None,
            ascending=ascending,
        )

    def read_team_newest(
        self,
        workspace_id: str,
        team_id: str,
        *,
        below: int | None,
        max_items: int,
        attributes: Collection[str] | None = None,
    ) -> list[Issue]:
        """Up to `max_items` of a team's issues numbered below `below`, newest first.

        Follows `LastEvaluatedKey` across pages, so a large team is read to the
        budget rather than to the first page. `below` of `None` starts at the newest.
        A number rather than a start key is the resume point, so a walk across
        several teams fits in one cursor. The walk stops at `max_items` without
        reading another page, and a page asks for at most the budget, so a budget
        within `TEAM_READ_PAGE` is one read.

        Every caller filters the rows it reads by fields no index serves, which is
        why the walk is a `lookup-without-index` read bounded by the budget.

        Args:
            workspace_id: The workspace that owns the team.
            team_id: The team to read.
            below: Read only issues numbered below this, or `None` from the newest.
            max_items: The most issues to answer.
            attributes: Read only these attributes of each issue, or `None` for all
                of them. An issue read this way holds defaults for the rest, so it
                is for weighing and never for answering or writing.

        Returns:
            Up to `max_items` issues, newest number first.
        """
        if not workspace_id or not team_id or max_items <= 0:
            return []
        condition = Key("ws_team").eq(ws_team(workspace_id, team_id))
        if below is not None:
            condition = condition & Key("number").lt(below)
        source = page_source(
            self._repository.table.query,
            KeyConditionExpression=condition,
            IndexName=KEY_NUMBER_INDEX,
            ScanIndexForward=False,
            Limit=min(max_items, TEAM_READ_PAGE),
            **_projection(attributes),
        )
        return [as_issue(item) for item in iter_all(source, reason="lookup-without-index", max_items=max_items)]

    def page_after(self, workspace_id: str, team_id: str, after: int, *, limit: int = 25) -> list[Issue]:
        """Up to `limit` of a team's issues numbered above `after`, lowest first.

        The team purge's cursor. A number rather than a `LastEvaluatedKey`
        survives a round trip through a queue message as plain JSON, and it stays
        valid when the rows behind it are deleted.
        """
        if not workspace_id or not team_id:
            return []
        page = self._repository.query(
            Key("ws_team").eq(ws_team(workspace_id, team_id)) & Key("number").gt(after),
            index_name=KEY_NUMBER_INDEX,
            limit=limit,
            ascending=True,
        )
        return [as_issue(item) for item in page.items]

    def page_for_workspace(self, workspace_id: str, *, limit: int = 25) -> list[Issue]:
        """The first `limit` issues of the workspace partition, whatever their team.

        The workspace purge's sweep for issues its teams did not reach. It deletes what
        it reads, so it always asks for the first page again rather than a cursor.
        """
        if not workspace_id:
            return []
        page = self._repository.query(Key("workspace_id").eq(workspace_id), limit=limit, consistent=True)
        return [as_issue(item) for item in page.items]

    def list_for_status(
        self,
        workspace_id: str,
        team_id: str,
        status_id: str,
        *,
        limit: int = 200,
        start_key: Mapping[str, Any] | None = None,
        ascending: bool = False,
    ) -> Page:
        """One page of a board column, by `updated_at` and newest first by default."""
        return self._repository.query(
            Key("ws_team_status").eq(ws_team_status(workspace_id, team_id, status_id)),
            index_name=STATUS_UPDATED_INDEX,
            limit=limit,
            start_key=dict(start_key) if start_key else None,
            ascending=ascending,
        )

    def list_status_partition(
        self, partition_key: str, *, limit: int = 200, start_key: Mapping[str, Any] | None = None
    ) -> Page:
        """One page of one status index partition, oldest `updated_at` first.

        Takes the partition's hash key as built, so a caller can walk a live column
        and the team's triage partition alike; a key from `ws_team_status` or
        `triage_ws_team_status` already carries the workspace and team.

        Args:
            partition_key: The `ws_team_status` hash key to read.
            limit: The most rows the page reads.
            start_key: Where the previous page stopped, or `None` from the start.

        Returns:
            The page of raw items and the key to resume after, `None` at the end.
        """
        return self._repository.query(
            Key("ws_team_status").eq(partition_key),
            index_name=STATUS_UPDATED_INDEX,
            limit=limit,
            start_key=dict(start_key) if start_key else None,
            ascending=True,
        )

    def iter_archived_for_status(
        self, workspace_id: str, team_id: str, status_id: str, *, max_items: int = 200
    ) -> list[Issue]:
        """The archived issues of one status of a team, newest first by `updated_at`.

        Archived rows carry their own status composite, so this is a key read of
        exactly the archive and pays nothing for the live issues of the column.
        """
        if not workspace_id or not team_id or not status_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team_status").eq(archived_ws_team_status(workspace_id, team_id, status_id)),
            index_name=STATUS_UPDATED_INDEX,
            ascending=False,
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def iter_for_status(
        self, workspace_id: str, team_id: str, status_id: str, *, include_archived: bool, max_items: int = 5000
    ) -> list[Issue]:
        """Every issue of one team in one status: the live column, the team's triage issues in it, then its archive.

        What a status delete moves and a status hide counts. Every partition is a key
        read, so none pays for the rest of the team.
        """
        if not status_id:
            return []
        return self.iter_for_statuses(
            workspace_id, team_id, [status_id], include_archived=include_archived, max_items=max_items
        )

    def iter_for_statuses(
        self,
        workspace_id: str,
        team_id: str,
        status_ids: Iterable[str],
        *,
        include_archived: bool,
        max_items: int = 5000,
    ) -> list[Issue]:
        """Every issue of one team in any of several statuses, reading the team's triage partition once.

        Each status's live column is read, then the triage partition once for the
        issues in any of the statuses, then each status's archive when asked. Reading
        the statuses one `iter_for_status` call at a time would read triage once per
        status.

        Args:
            workspace_id: The workspace the team belongs to.
            team_id: The team whose issues are read.
            status_ids: The statuses wanted; repeats and empty ids are ignored.
            include_archived: Whether each status's archive is read as well.
            max_items: The most rows read from any one partition.

        Returns:
            The live issues status by status, then the triage issues in those statuses,
            then the archived ones status by status.
        """
        wanted = list(dict.fromkeys(status_id for status_id in status_ids if status_id))
        if not workspace_id or not team_id or not wanted:
            return []
        issues: list[Issue] = []
        for status_id in wanted:
            items = self._repository.iter_query(
                Key("ws_team_status").eq(ws_team_status(workspace_id, team_id, status_id)),
                index_name=STATUS_UPDATED_INDEX,
                max_items=max_items,
            )
            issues += [as_issue(item) for item in items]
        statuses = set(wanted)
        issues += [
            issue
            for issue in self.iter_triage(workspace_id, team_id, max_items=max_items)
            if issue.status_id in statuses
        ]
        if include_archived:
            for status_id in wanted:
                issues += self.iter_archived_for_status(workspace_id, team_id, status_id, max_items=max_items)
        return issues

    def iter_assigned_with_due_date(
        self, workspace_id: str, team_id: str, status_id: str, *, max_items: int = 5000
    ) -> list[Issue]:
        """Live issues of one team in one status that have both an assignee and a due date.

        What the due date reminder sweep reads. Archived and triage issues live in
        partitions of their own, so the status column alone holds exactly the live
        ones, and the filter keeps the rest of the column out of the answer.
        """
        if not workspace_id or not team_id or not status_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team_status").eq(ws_team_status(workspace_id, team_id, status_id)),
            index_name=STATUS_UPDATED_INDEX,
            filter_expression=Attr("due_date").attribute_type("S") & Attr("assignee_id").attribute_type("S"),
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def iter_assigned_with_sla(
        self, workspace_id: str, team_id: str, status_id: str, *, max_items: int = 5000
    ) -> list[Issue]:
        """Live issues of one team in one status that have both an assignee and an SLA deadline.

        What the SLA notice sweep reads, the same column scan as the due date sweep.
        """
        if not workspace_id or not team_id or not status_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team_status").eq(ws_team_status(workspace_id, team_id, status_id)),
            index_name=STATUS_UPDATED_INDEX,
            filter_expression=Attr("sla_breaches_at").attribute_type("S") & Attr("assignee_id").attribute_type("S"),
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def iter_with_sla(self, workspace_id: str, team_id: str, status_id: str, *, max_items: int = 200) -> list[Issue]:
        """Live issues of one team in one status that still carry an SLA deadline.

        What the finished timer repair reads: the status column through the same
        index, with the deadline as a filter.
        """
        if not workspace_id or not team_id or not status_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team_status").eq(ws_team_status(workspace_id, team_id, status_id)),
            index_name=STATUS_UPDATED_INDEX,
            filter_expression=Attr("sla_breaches_at").attribute_type("S"),
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def clear_sla(self, issue: Issue) -> bool:
        """Drop one issue's SLA timer if it still sits in the status it was read in, answering whether it did.

        Leaves `updated_at` alone, so the repair neither reads as an edit nor
        restarts the auto-archive clock, but stamps `changed_at` so synced clients
        pick it up.
        """
        try:
            self._repository.update(
                {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id},
                update_expression="REMOVE #started, #breaches, #paused, #zone SET #changed = :changed, "
                + REVISION_BUMP,
                expression_names={
                    "#started": "sla_started_at",
                    "#breaches": "sla_breaches_at",
                    "#paused": "sla_paused_at",
                    "#zone": "sla_timezone",
                    "#changed": CHANGED_AT,
                    "#rev": REVISION,
                },
                expression_values={":changed": changed_stamp(), **REVISION_STEP},
                condition=Attr("issue_id").exists() & Attr("status_id").eq(issue.status_id),
                return_values="NONE",
            )
        except ConditionFailed:
            return False
        return True

    def hold_release(self, issue: Issue, pull_request: str, held_at: datetime) -> bool:
        """Record that a release shipped all of one issue's linked work while `Refs` kept it open.

        Leaves `updated_at` alone, since nobody edited the issue and a redelivered
        merge is ordered against that stamp, but stamps `changed_at` so synced
        clients pick it up. Writes nothing when the same pull request is already
        recorded or the issue left the status and team it was read in.

        Args:
            issue: The issue as read, still in the status the release left it in.
            pull_request: The release, as `owner/repo#number`.
            held_at: When the release merged.

        Returns:
            Whether the row was written.
        """
        try:
            self._repository.update(
                {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id},
                update_expression="SET #at = :at, #by = :by, #changed = :changed, " + REVISION_BUMP,
                expression_names={
                    "#at": "release_held_at",
                    "#by": "release_held_by",
                    "#changed": CHANGED_AT,
                    "#rev": REVISION,
                },
                expression_values={
                    ":at": serialize_datetime(held_at),
                    ":by": pull_request,
                    ":changed": changed_stamp(),
                    **REVISION_STEP,
                },
                condition=Attr("issue_id").exists()
                & Attr("deleted_at").not_exists()
                & Attr("status_id").eq(issue.status_id)
                & Attr("team_id").eq(issue.team_id)
                & (Attr("release_held_by").not_exists() | Attr("release_held_by").ne(pull_request)),
                return_values="NONE",
            )
        except ConditionFailed:
            return False
        return True

    def clear_release_hold(self, issue: Issue) -> bool:
        """Drop one issue's release hold because unreleased work is linked again, answering whether it had one.

        Leaves `updated_at` alone and stamps `changed_at`, as `hold_release` does.
        """
        try:
            self._repository.update(
                {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id},
                update_expression="REMOVE #at, #by SET #changed = :changed, " + REVISION_BUMP,
                expression_names={
                    "#at": "release_held_at",
                    "#by": "release_held_by",
                    "#changed": CHANGED_AT,
                    "#rev": REVISION,
                },
                expression_values={":changed": changed_stamp(), **REVISION_STEP},
                condition=Attr("issue_id").exists() & Attr("release_held_at").exists(),
                return_values="NONE",
            )
        except ConditionFailed:
            return False
        return True

    def wake_snoozed(self, issue: Issue) -> bool:
        """End one waiting issue's snooze if it is still snoozed in triage, answering whether it did.

        Removes only `snoozed_until` and `snoozed_by` and leaves `updated_at`
        alone, since snoozing is arrangement, but stamps `changed_at` so synced
        clients pick it up.
        """
        try:
            self._repository.update(
                {"workspace_id": issue.workspace_id, "issue_id": issue.issue_id},
                update_expression="REMOVE #until, #by SET #changed = :changed, " + REVISION_BUMP,
                expression_names={
                    "#until": "snoozed_until",
                    "#by": "snoozed_by",
                    "#changed": CHANGED_AT,
                    "#rev": REVISION,
                },
                expression_values={":changed": changed_stamp(), **REVISION_STEP},
                condition=Attr("issue_id").exists()
                & Attr("deleted_at").not_exists()
                & Attr("in_triage").eq(True)
                & Attr("snoozed_until").exists(),
                return_values="NONE",
            )
        except ConditionFailed:
            return False
        return True

    def count_open(self, workspace_id: str, team_id: str, open_status_ids: list[str]) -> int:
        """How many live issues of one team sit in the open statuses named or await triage.

        Each status column and the triage partition is a key read projecting only the
        id, so the count never loads a row and pays nothing for finished or archived work.
        """
        if not workspace_id or not team_id:
            return 0
        partitions = [ws_team_status(workspace_id, team_id, status_id) for status_id in open_status_ids]
        partitions.append(triage_ws_team_status(workspace_id, team_id))
        return sum(
            self._repository.count(Key("ws_team_status").eq(partition), index_name=STATUS_UPDATED_INDEX)
            for partition in partitions
        )

    def count_in_statuses(
        self, workspace_id: str, team_id: str, status_ids: list[str], *, up_to: int, private_only: bool = False
    ) -> int:
        """How many live issues of one team sit in the statuses named, counted by DynamoDB up to `up_to`.

        Each status is its own partition of the status index, so this is one
        `Select=COUNT` key read per status that returns no rows and stops once
        `up_to` is reached; a status's archived and triage issues sit in other
        partitions and are never read.

        Args:
            workspace_id: The workspace the team belongs to.
            team_id: The team whose issues are counted.
            status_ids: The statuses whose live issues are counted.
            up_to: Stop once this many are counted.
            private_only: Count only the private asks among them.

        Returns:
            The count, at most `up_to`; reaching `up_to` means there may be more.
        """
        if not workspace_id or not team_id:
            return 0
        found = 0
        for status_id in dict.fromkeys(status_ids):
            if found >= up_to:
                break
            found += self._repository.count(
                Key("ws_team_status").eq(ws_team_status(workspace_id, team_id, status_id)),
                index_name=STATUS_UPDATED_INDEX,
                filter_expression=Attr("private").eq(True) if private_only else None,
                up_to=up_to - found,
            )
        return min(found, up_to)

    def count_live_in_status(self, workspace_id: str, team_id: str, status_id: str) -> int:
        """How many live issues of one team sit in one status, its triage issues in that status included.

        DynamoDB counts the status column and the triage partition without
        returning a row, so a status of any size costs a request per megabyte of
        index rather than one per hundred issues.
        """
        if not workspace_id or not team_id or not status_id:
            return 0
        column = self._repository.count(
            Key("ws_team_status").eq(ws_team_status(workspace_id, team_id, status_id)),
            index_name=STATUS_UPDATED_INDEX,
        )
        triage = self._repository.count(
            Key("ws_team_status").eq(triage_ws_team_status(workspace_id, team_id)),
            index_name=STATUS_UPDATED_INDEX,
            filter_expression=Attr("status_id").eq(status_id),
        )
        return column + triage

    def iter_triage(self, workspace_id: str, team_id: str, *, max_items: int = 1000) -> list[Issue]:
        """Every live issue of one team awaiting triage, newest first by `updated_at`."""
        if not workspace_id or not team_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team_status").eq(triage_ws_team_status(workspace_id, team_id)),
            index_name=STATUS_UPDATED_INDEX,
            ascending=False,
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def iter_triage_before(
        self, workspace_id: str, team_id: str, cutoff: datetime, *, max_items: int = 200
    ) -> list[Issue]:
        """The live issues of one team awaiting triage last updated before `cutoff`, oldest first.

        The triage partition's twin of `iter_finished_before`: a key condition on
        the same index, so the auto-close sweep reads only the issues that are due.
        """
        if not workspace_id or not team_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team_status").eq(triage_ws_team_status(workspace_id, team_id))
            & Key("updated_at").lt(serialize_datetime(cutoff)),
            index_name=STATUS_UPDATED_INDEX,
            ascending=True,
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def iter_with_label(self, workspace_id: str, team_id: str, label_id: str, *, max_items: int = 10000) -> list[Issue]:
        """Every issue of one team carrying one label, archived ones included.

        No index is keyed on a label, so this walks the team's number index with a
        filter. It runs only when a label is deleted, which is rare enough to pay it.
        """
        if not workspace_id or not team_id or not label_id:
            return []
        items = self._repository.iter_query(
            Key("ws_team").eq(ws_team(workspace_id, team_id)),
            index_name=KEY_NUMBER_INDEX,
            filter_expression=Attr("label_ids").contains(label_id),
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def count_with_label_and_any(self, workspace_id: str, team_id: str, label_id: str, others: Collection[str]) -> int:
        """How many issues of one team, archived ones included, carry `label_id` and any of `others`.

        No index is keyed on a label, so DynamoDB counts the team's number index
        through a filter without returning a row, a request per megabyte of index.
        """
        wanted = sorted(set(others) - {label_id})
        if not workspace_id or not team_id or not label_id or not wanted:
            return 0
        either = Attr("label_ids").contains(wanted[0])
        for other in wanted[1:]:
            either = either | Attr("label_ids").contains(other)
        return self._repository.count(
            Key("ws_team").eq(ws_team(workspace_id, team_id)),
            index_name=KEY_NUMBER_INDEX,
            filter_expression=Attr("label_ids").contains(label_id) & either,
        )

    def iter_with_label_lazily(self, workspace_id: str, team_id: str, label_id: str) -> Iterator[Issue]:
        """Every issue of one team carrying one label, archived ones included, read a page at a time.

        The unbounded twin of `iter_with_label` for a label merge, which must
        reach every issue of a large team and stops early on its own time budget
        rather than on a count, so no page is read before it is needed.
        """
        if not workspace_id or not team_id or not label_id:
            return
        for item in self._repository.iter_query(
            Key("ws_team").eq(ws_team(workspace_id, team_id)),
            index_name=KEY_NUMBER_INDEX,
            filter_expression=Attr("label_ids").contains(label_id),
        ):
            yield as_issue(item)

    def list_for_assignee(
        self,
        workspace_id: str,
        assignee_id: str,
        *,
        limit: int = 200,
        start_key: Mapping[str, Any] | None = None,
        ascending: bool = False,
    ) -> Page:
        """One page of "my issues" across every team of one workspace.

        Crossing teams is the point of the index, so the caller filters the page
        down to the teams they may see rather than the query doing it.
        """
        return self._repository.query(
            Key("ws_assignee").eq(ws_assignee(workspace_id, assignee_id)),
            index_name=ASSIGNEE_UPDATED_INDEX,
            limit=limit,
            start_key=dict(start_key) if start_key else None,
            ascending=ascending,
        )

    def issue_ids_created_by(self, workspace_id: str, user_id: str, *, max_items: int = 1000) -> list[str]:
        """The ids of the issues one person created in one workspace, capped.

        Reads the keys-only creator index, so the caller batch-reads the rows it
        keeps. The workspace is the index's range key and is matched by equality,
        which is what keeps one tenant's issues out of another's read.
        """
        if not workspace_id or not user_id:
            return []
        items = self._repository.iter_query(
            Key("created_by").eq(user_id) & Key("workspace_id").eq(workspace_id),
            index_name=CREATOR_INDEX,
            max_items=max_items,
        )
        return [str(item["issue_id"]) for item in items]

    def iter_for_assignee(
        self,
        workspace_id: str,
        assignee_id: str,
        *,
        max_items: int = 1000,
        attributes: Collection[str] | None = None,
    ) -> list[Issue]:
        """Every issue assigned to one person in one workspace, newest first and capped.

        Args:
            workspace_id: The workspace read.
            assignee_id: The person whose issues are read.
            max_items: The most issues to answer.
            attributes: Read only these attributes of each issue, or `None` for all
                of them. An issue read this way holds defaults for the rest, so it
                is for weighing and never for answering or writing.

        Returns:
            Up to `max_items` issues, last updated first.
        """
        if not workspace_id or not assignee_id or max_items <= 0:
            return []
        source = page_source(
            self._repository.table.query,
            KeyConditionExpression=Key("ws_assignee").eq(ws_assignee(workspace_id, assignee_id)),
            IndexName=ASSIGNEE_UPDATED_INDEX,
            ScanIndexForward=False,
            Limit=min(max_items, TEAM_READ_PAGE),
            **_projection(attributes),
        )
        return [as_issue(item) for item in iter_all(source, reason="lookup-without-index", max_items=max_items)]

    def list_children(
        self,
        workspace_id: str,
        parent_id: str,
        *,
        limit: int = 200,
        start_key: Mapping[str, Any] | None = None,
        ascending: bool = True,
    ) -> Page:
        """One page of an issue's direct children, oldest first as the contract says."""
        return self._repository.query(
            Key("ws_parent").eq(ws_parent(workspace_id, parent_id)),
            index_name=PARENT_CREATED_INDEX,
            limit=limit,
            start_key=dict(start_key) if start_key else None,
            ascending=ascending,
        )

    def iter_children(self, workspace_id: str, parent_id: str, *, max_items: int = 1000) -> list[Issue]:
        """Every direct child of one issue, which is what the rollup recounts from.

        Recounting rather than incrementing is what makes the consumer idempotent: a
        record delivered twice produces the same counts.
        """
        if not workspace_id or not parent_id:
            return []
        items = self._repository.iter_query(
            Key("ws_parent").eq(ws_parent(workspace_id, parent_id)),
            index_name=PARENT_CREATED_INDEX,
            max_items=max_items,
        )
        return [as_issue(item) for item in items]

    def has_children(self, workspace_id: str, parent_id: str) -> bool:
        """Whether one issue has any direct child.

        Read before parenting and before a creator's delete, both of which the
        contract makes conditional on childlessness.
        """
        if not workspace_id or not parent_id:
            return False
        page = self._repository.query(
            Key("ws_parent").eq(ws_parent(workspace_id, parent_id)),
            index_name=PARENT_CREATED_INDEX,
            limit=1,
        )
        return bool(page.items)
