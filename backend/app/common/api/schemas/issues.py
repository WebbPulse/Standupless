"""Request and response schemas for the issues domain.

Every list body is an object with one plural key beside `next_cursor`, matching the
M1 domains and the contract, which is what `webbpulse.http.cursor_page` builds.
Validation that needs no table read happens here, so a malformed body is a 422
naming the field; anything needing the team's estimate scale or its label set is
decided in the route, because the schema cannot read.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, StrictBool, StrictStr, field_validator, model_validator
from webbpulse.http import cursor_page

from app.common.api.schemas.planning import ProjectRead
from app.common.body_versions import body_version
from app.common.change_source import ChangeSource
from app.common.core.constants import ISSUE_BODY_MAX_BYTES
from app.common.db.dynamo.activity import Activity, DescriptionVersion
from app.common.db.dynamo.api_keys import is_service_subject
from app.common.db.dynamo.issues import Issue, IssueRequester, PullRequestSummary
from app.common.db.dynamo.relations import Relation
from app.common.db.dynamo.team_config import SlaCalendar
from app.common.issue_key_search import KEY_NUMBER
from app.common.sla import sla_status
from app.common.sla_clock import calendar_of

PriorityField = Literal["none", "urgent", "high", "medium", "low"]

LinkTypeField = Literal["blocks", "blocked_by", "relates_to", "duplicate_of"]

ActorKindField = Literal["user", "system", "github", "app"]

SlaStatusField = Literal["none", "on_track", "at_risk", "breached"]

ActivityKindField = Literal[
    "created",
    "field_changed",
    "link_added",
    "link_removed",
    "child_added",
    "child_removed",
    "archived",
    "unarchived",
    "deleted",
    "restored",
    "subscriber_added",
    "subscriber_removed",
    "mentioned",
    "thread_resolved",
    "thread_unresolved",
    "attachment_added",
]

SortField = Literal[
    "updated_desc",
    "created_desc",
    "key_asc",
    "priority_desc",
    "due_asc",
    "sla_asc",
    "manual",
    "status_asc",
    "start_asc",
    "estimate_desc",
    "customer_requests_desc",
    "customer_important_desc",
    "customer_revenue_desc",
    "completed_desc",
    "links_desc",
]

ISSUE_KEY_PATTERN = re.compile(rf"^([A-Za-z][A-Za-z0-9]{{1,5}})-({KEY_NUMBER})$")

TITLE_MAX = 200

DEFAULT_LIMIT = 50

MAX_LIMIT = 100

BULK_MAX_ISSUES = 50
"""The most issues one bulk patch may name.

Every issue is validated before any is written, and each validation reads the
issue's team config, so the cap bounds one request's reads as well as its writes.
"""

SORT_ORDER_PATTERN = re.compile(r"^[0-9A-Za-z]{1,64}$")
"""A manual position: a short base 62 string, compared bytewise.

Fractional keys of this alphabet sort the same as strings in Python, in DynamoDB
and in JavaScript, which is what lets a client pick a key between two neighbours
and write one row rather than renumbering the list.
"""


def parse_issue_key(key: str) -> tuple[str, int] | None:
    """`ABC-123` as its prefix and number, or `None` when it is not a key.

    Case insensitive per the contract, and the prefix comes back uppercased so the
    lookup matches however the caller typed it.
    """
    match = ISSUE_KEY_PATTERN.match(key.strip())
    if match is None:
        return None
    return match.group(1).upper(), int(match.group(2))


def _check_body(value: Optional[str]) -> Optional[str]:
    """Hold a markdown body to the shared byte cap.

    Measured in UTF-8 bytes rather than characters, because the cap exists to keep
    the item well under DynamoDB's limit and it is the encoded length that counts.
    """
    if value is None:
        return None
    if len(value.encode("utf-8")) > ISSUE_BODY_MAX_BYTES:
        raise ValueError(f"body must be at most {ISSUE_BODY_MAX_BYTES} bytes")
    return value


def _check_date(value: Optional[str]) -> Optional[str]:
    """Hold a date field to `YYYY-MM-DD`, which is what the contract states."""
    if value is None:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    try:
        date.fromisoformat(candidate)
    except ValueError as exc:
        raise ValueError("must be a YYYY-MM-DD date") from exc
    return candidate


def _check_sort_order(value: Optional[str]) -> Optional[str]:
    """Hold a manual position to the base 62 alphabet and its length cap."""
    if value is None:
        return None
    if not SORT_ORDER_PATTERN.match(value):
        raise ValueError("sort_order must be 1 to 64 characters of 0-9, A-Z and a-z")
    return value


def _check_order(start_date: Optional[str], due_date: Optional[str]) -> None:
    """Refuse a due date before the start date, when both are present."""
    if start_date and due_date and due_date < start_date:
        raise ValueError("due_date must not be before start_date")


FORM_ANSWERS_MAX = 50
"""How many answers one create may carry, comfortably above the most questions a form asks."""

TEMPLATE_SUB_ISSUE_KEYS_MAX = 50
"""How many template sub-issue keys one create may name, above the most sub-issues a template holds."""


class IssueCreate(BaseModel):
    """The body `POST /api/workspaces/{workspace_id}/issues` takes.

    `team_id` is a field rather than a path segment because issues are workspace
    scoped, which is what lets a link and a "my issues" read cross teams.
    `template_id` fills every field the body leaves out from a template the team
    offers, so `title` may be left out only when a template is named.
    `form_answers` answers a form template's fields by key: text for a text or
    select field and a boolean for a checkbox. `template_sub_issue_keys` keeps
    only the template sub-issues it names; left out, every one is created.
    A sub-issue that leaves out `cycle_id` joins its parent's open cycle when it
    starts in an unstarted or started status, and one that leaves out
    `assignee_id` takes the parent's assignee when the creator is that assignee
    or every existing sub-issue shares it. Sending either, null included, wins.
    """

    team_id: str = Field(min_length=1)
    title: str = Field(default="", max_length=TITLE_MAX)
    template_id: Optional[str] = None
    body: Optional[str] = None
    status_id: Optional[str] = None
    priority: PriorityField = "none"
    assignee_id: Optional[str] = None
    label_ids: list[str] = Field(default_factory=list)
    estimate: Optional[str] = None
    start_date: Optional[str] = None
    due_date: Optional[str] = None
    parent_id: Optional[str] = None
    cycle_id: Optional[str] = None
    project_id: Optional[str] = None
    project_milestone_id: Optional[str] = None
    sort_order: Optional[str] = None
    triage: StrictBool = False
    form_answers: Optional[dict[str, StrictStr | StrictBool]] = Field(default=None, max_length=FORM_ANSWERS_MAX)
    template_sub_issue_keys: Optional[list[str]] = Field(default=None, max_length=TEMPLATE_SUB_ISSUE_KEYS_MAX)

    @field_validator("title")
    @classmethod
    def check_title(cls, value: str) -> str:
        """Strip the title; a blank one is refused below unless a template supplies it."""
        return value.strip()

    @field_validator("template_id")
    @classmethod
    def check_template_id(cls, value: Optional[str]) -> Optional[str]:
        """Read a blank template id as none."""
        return (value or "").strip() or None

    @field_validator("body")
    @classmethod
    def check_body(cls, value: Optional[str]) -> Optional[str]:
        """Hold the body to the shared byte cap."""
        return _check_body(value)

    @field_validator("start_date", "due_date")
    @classmethod
    def check_dates(cls, value: Optional[str]) -> Optional[str]:
        """Hold both date fields to the contract's format."""
        return _check_date(value)

    @field_validator("sort_order")
    @classmethod
    def check_sort_order(cls, value: Optional[str]) -> Optional[str]:
        """Hold a manual position to the alphabet every client sorts the same way."""
        return _check_sort_order(value)

    @model_validator(mode="after")
    def check_date_order(self) -> "IssueCreate":
        """Refuse a due date before the start date, and a blank title with no template to fill it."""
        _check_order(self.start_date, self.due_date)
        if not self.title and not self.template_id:
            raise ValueError("title must not be blank")
        if self.form_answers is not None and not self.template_id:
            raise ValueError("form_answers needs a form template_id")
        if self.template_sub_issue_keys is not None and not self.template_id:
            raise ValueError("template_sub_issue_keys needs a template_id")
        return self


class IssueUpdate(BaseModel):
    """The body an issue patch takes.

    `team_id` is absent by design: an issue's key, counter and every index
    composite are derived from it, so changing it is the move route's job.
    `base_body_version` is the `body_version` the editor loaded. Sent with a new
    `body`, the patch is a `BODY_CHANGED` 409 carrying the current description
    and its version when someone else changed the description since, rather
    than overwriting their edit. Left out, the patch writes as it always has.
    """

    title: Optional[str] = Field(default=None, min_length=1, max_length=TITLE_MAX)
    body: Optional[str] = None
    base_body_version: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="The body_version the description edit started from; a stale one is a 409.",
    )
    status_id: Optional[str] = None
    priority: Optional[PriorityField] = None
    assignee_id: Optional[str] = None
    delegate_id: Optional[str] = Field(
        default=None,
        description="Who works the issue on the assignee's behalf, or null to take the delegation back.",
    )
    label_ids: Optional[list[str]] = None
    estimate: Optional[str] = None
    start_date: Optional[str] = None
    due_date: Optional[str] = None
    parent_id: Optional[str] = None
    cycle_id: Optional[str] = None
    project_id: Optional[str] = None
    project_milestone_id: Optional[str] = None
    sort_order: Optional[str] = None

    @field_validator("title")
    @classmethod
    def check_title(cls, value: Optional[str]) -> Optional[str]:
        """Reject a title that is only whitespace."""
        if value is None:
            return None
        candidate = value.strip()
        if not candidate:
            raise ValueError("title must not be blank")
        return candidate

    @field_validator("body")
    @classmethod
    def check_body(cls, value: Optional[str]) -> Optional[str]:
        """Hold the body to the shared byte cap."""
        return _check_body(value)

    @field_validator("start_date", "due_date")
    @classmethod
    def check_dates(cls, value: Optional[str]) -> Optional[str]:
        """Hold both date fields to the contract's format."""
        return _check_date(value)

    @field_validator("sort_order")
    @classmethod
    def check_sort_order(cls, value: Optional[str]) -> Optional[str]:
        """Hold a manual position to the alphabet every client sorts the same way."""
        return _check_sort_order(value)


class IssueDuplicate(BaseModel):
    """The optional body a duplicate takes: whether the sub-issue tree is copied too."""

    include_sub_issues: StrictBool = False


class IssueMove(BaseModel):
    """The body a move to another team takes: the team the issue lands in."""

    team_id: str = Field(min_length=1)


class ProgressRead(BaseModel):
    """An issue's direct-child rollup as the API returns it."""

    total: int = 0
    completed: int = 0


PullRequestSummaryState = Literal["open", "closed", "merged", "draft"]

PullRequestSummaryReviewState = Literal["none", "pending", "approved", "changes_requested"]

PullRequestSummaryCiState = Literal["none", "pending", "success", "failure"]


def _pick(value: str, allowed: tuple[str, ...], default: str) -> Any:
    """A stored state when it is one the API names, else the default, so an odd row never fails a list."""
    return value if value in allowed else default


class PullRequestSummaryEntryRead(BaseModel):
    """One linked pull request as an issue row's chip shows it."""

    repository_full_name: str
    number: int
    title: str
    url: str
    state: PullRequestSummaryState
    review_state: PullRequestSummaryReviewState
    ci_state: PullRequestSummaryCiState


class PullRequestSummaryRead(BaseModel):
    """The pull requests linked to an issue, most advanced first, with the full count."""

    count: int
    pull_requests: list[PullRequestSummaryEntryRead]

    @classmethod
    def from_summary(cls, summary: PullRequestSummary | None) -> Optional["PullRequestSummaryRead"]:
        """The response shape of a stored summary, or `None` when the issue links nothing."""
        if summary is None or summary.count <= 0:
            return None
        return cls(
            count=summary.count,
            pull_requests=[
                PullRequestSummaryEntryRead(
                    repository_full_name=entry.repository_full_name,
                    number=entry.number,
                    title=entry.title,
                    url=entry.url,
                    state=_pick(entry.state, ("open", "closed", "merged", "draft"), "open"),
                    review_state=_pick(
                        entry.review_state, ("none", "pending", "approved", "changes_requested"), "none"
                    ),
                    ci_state=_pick(entry.ci_state, ("none", "pending", "success", "failure"), "none"),
                )
                for entry in summary.pull_requests
            ],
        )


class IssueRequesterRead(BaseModel):
    """Who asked for an issue Slack or email intake filed, shown even when they hold no seat."""

    source: Literal["slack", "email"] = Field(description="The intake the request came through.")
    name: str = Field(default="", description="The requester's name, empty when the intake knew none.")
    handle: Optional[str] = Field(default=None, description="The requester's Slack display name.")
    masked_email: Optional[str] = Field(
        default=None, description="The sender's address, masked as `j***@example.com`; the full address is never kept."
    )
    avatar_url: Optional[str] = Field(default=None, description="The requester's Slack avatar.")
    external_id: Optional[str] = Field(default=None, description="The requester's Slack user id.")
    user_id: Optional[str] = Field(
        default=None, description="The workspace member behind the requester, when one matched."
    )

    @classmethod
    def from_requester(cls, requester: Optional[IssueRequester]) -> Optional["IssueRequesterRead"]:
        """The response shape of a stored requester, or `None` for an issue nobody asked for through an intake."""
        if requester is None or requester.source not in ("slack", "email"):
            return None
        return cls(
            source="slack" if requester.source == "slack" else "email",
            name=requester.name,
            handle=requester.handle,
            masked_email=requester.masked_email,
            avatar_url=requester.avatar_url,
            external_id=requester.external_id,
            user_id=requester.user_id,
        )


class IssueRead(BaseModel):
    """One issue as the API returns it."""

    id: str
    workspace_id: str
    team_id: str
    key: str
    number: int
    title: str
    body: Optional[str] = None
    body_version: str = Field(
        default="", description="The description's version, sent back as base_body_version when editing it."
    )
    status_id: str
    priority: PriorityField
    assignee_id: Optional[str] = None
    delegate_id: Optional[str] = Field(
        default=None, description="Who works the issue on the assignee's behalf; the assignee stays accountable."
    )
    label_ids: list[str] = Field(default_factory=list)
    estimate: Optional[str] = None
    start_date: Optional[str] = None
    due_date: Optional[str] = None
    parent_id: Optional[str] = None
    parent_key: Optional[str] = None
    parent_title: Optional[str] = None
    cycle_id: Optional[str] = None
    project_id: Optional[str] = None
    project_milestone_id: Optional[str] = None
    sort_order: Optional[str] = None
    progress: ProgressRead
    blocked_by_open_count: int = 0
    blocking_count: int = 0
    relation_count: int = 0
    pull_request_summary: Optional[PullRequestSummaryRead] = None
    created_by: str
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime] = None
    deleted_at: Optional[datetime] = Field(
        default=None, description="When the issue was moved to its team's trash, null while it is live."
    )
    deleted_by: Optional[str] = Field(default=None, description="The user who moved the issue to the trash.")
    in_triage: bool = False
    snoozed_until: Optional[datetime] = None
    sla_started_at: Optional[datetime] = None
    sla_breaches_at: Optional[datetime] = None
    sla_paused_at: Optional[datetime] = None
    sla_calendar: SlaCalendar = Field(
        default="calendar", description="The clock the SLA timer runs on: every hour, or business days only."
    )
    sla_timezone: Optional[str] = Field(
        default=None, description="The timezone whose Saturdays and Sundays a business-days timer skips."
    )
    sla_status: SlaStatusField = "none"
    started_at: Optional[datetime] = Field(
        default=None, description="When the issue first landed in a started status, null until then."
    )
    completed_at: Optional[datetime] = Field(
        default=None, description="When the issue landed in a completed status, null while it is anywhere else."
    )
    cancelled_at: Optional[datetime] = Field(
        default=None, description="When the issue landed in a cancelled status, null while it is anywhere else."
    )
    status_changed_at: Optional[datetime] = Field(
        default=None, description="When the issue entered its current status, for time in status."
    )
    cycle_added_at: Optional[datetime] = Field(
        default=None,
        description="When the issue joined its current cycle, null with no cycle or when the moment is unknown.",
    )
    release_held_at: Optional[datetime] = Field(
        default=None,
        description=(
            "When a release shipped every linked pull request while a `Refs` kept the issue open, null otherwise and"
            " once the issue moves or new unreleased work is linked."
        ),
    )
    release_held_by: Optional[str] = Field(
        default=None, description="The pull request that made that release, as `owner/repo#number`."
    )
    external_ref: Optional[str] = None
    requester: Optional[IssueRequesterRead] = Field(
        default=None,
        description="Who asked, for an issue Slack or email intake filed on someone's behalf, seat or no seat.",
    )
    private: bool = Field(
        default=False,
        description=(
            "A private ask from a Slack DM or private channel, read only by its requester, its creator and assignee,"
            " and the team's explicit members."
        ),
    )

    @classmethod
    def from_row(cls, issue: Issue, parent: Optional[Issue] = None) -> "IssueRead":
        """Build the response shape from a stored issue row.

        `parent` fills `parent_key` and `parent_title`, which only the list routes
        look up, so a sub-issue shown apart from its parent can still name it.
        """
        named = parent if parent is not None and parent.issue_id == issue.parent_id else None
        return cls(
            id=issue.issue_id,
            workspace_id=issue.workspace_id,
            team_id=issue.team_id,
            key=issue.key,
            number=issue.number,
            title=issue.title,
            body=issue.body,
            body_version=body_version(issue.body),
            status_id=issue.status_id,
            priority=issue.priority,  # pyright: ignore[reportArgumentType]
            assignee_id=issue.assignee_id,
            delegate_id=issue.delegate_id,
            label_ids=list(issue.label_ids),
            estimate=issue.estimate,
            start_date=issue.start_date,
            due_date=issue.due_date,
            parent_id=issue.parent_id,
            parent_key=named.key if named is not None else None,
            parent_title=named.title if named is not None else None,
            cycle_id=issue.cycle_id,
            project_id=issue.project_id,
            project_milestone_id=issue.project_milestone_id,
            sort_order=issue.sort_order,
            progress=ProgressRead(total=issue.progress.total, completed=issue.progress.completed),
            blocked_by_open_count=issue.blocked_by_open_count,
            blocking_count=issue.blocking_count,
            relation_count=issue.relation_count,
            pull_request_summary=PullRequestSummaryRead.from_summary(issue.pull_request_summary),
            created_by=issue.created_by,
            created_at=issue.created_at,
            updated_at=issue.updated_at,
            archived_at=issue.archived_at,
            deleted_at=issue.deleted_at,
            deleted_by=issue.deleted_by,
            in_triage=issue.in_triage,
            snoozed_until=issue.snoozed_until,
            sla_started_at=issue.sla_started_at,
            sla_breaches_at=issue.sla_breaches_at,
            sla_paused_at=issue.sla_paused_at,
            sla_calendar=calendar_of(issue.sla_timezone),
            sla_timezone=issue.sla_timezone,
            sla_status=sla_status(issue),
            started_at=issue.started_at,
            completed_at=issue.completed_at,
            cancelled_at=issue.cancelled_at,
            status_changed_at=issue.entered_status_at(),
            cycle_added_at=issue.cycle_added_at if issue.cycle_id else None,
            release_held_at=issue.release_held_at,
            release_held_by=issue.release_held_by,
            external_ref=issue.external_ref,
            requester=IssueRequesterRead.from_requester(issue.requester),
            private=issue.private,
        )


IssueListRead = cursor_page(IssueRead, "issues", model_name="IssueListRead")
"""The body every issue list route answers with, items under `issues`."""


MAX_LOOKUP_KEYS = 100
"""How many issue keys one batch lookup may name."""


class IssueLookupRead(BaseModel):
    """The issues a batch of keys names, each once, leaving out any the caller cannot see."""

    issues: list[IssueRead] = Field(default_factory=list)
    resolved: dict[str, str] = Field(
        default_factory=dict,
        description="Each requested key, uppercased, to the id of the issue it names, even under a retired prefix.",
    )


class DeletedIssueListRead(BaseModel):
    """One team's trash: its deleted issues, newest number first, and when each is purged."""

    issues: list[IssueRead] = Field(default_factory=list)
    retention_days: int = Field(description="How many days a deleted issue stays restorable before it is purged.")


TRIAGE_REASON_MAX = 500


class TriageAccept(BaseModel):
    """The body an accept takes: the status the issue moves to, or the team's first unstarted one.

    `comment` is posted on the issue by the person accepting, in the same request,
    so a note such as why it was taken in lands beside the accept in the thread.
    `priority` is set in the same write, which is how an accept meets a team's
    rule that an issue leaves triage only with a priority. `project_id`,
    `label_ids` and `estimate` are set in the same write too, so an accept can
    meet a team's required fields in one request; left out, the issue keeps its own.
    """

    status_id: Optional[str] = None
    comment: Optional[str] = None
    priority: Optional[PriorityField] = None
    project_id: Optional[str] = None
    label_ids: Optional[list[str]] = None
    estimate: Optional[str] = None

    @field_validator("comment")
    @classmethod
    def check_comment(cls, value: Optional[str]) -> Optional[str]:
        """Treat a blank comment as none and hold a real one to the comment byte cap."""
        if value is None or not value.strip():
            return None
        if len(value.encode("utf-8")) > ISSUE_BODY_MAX_BYTES:
            raise ValueError(f"comment must be at most {ISSUE_BODY_MAX_BYTES} bytes")
        return value


class TriageDecline(BaseModel):
    """The body a decline takes: an optional reason, kept in the issue's history."""

    reason: Optional[str] = Field(default=None, max_length=TRIAGE_REASON_MAX)


class TriageDuplicate(BaseModel):
    """The body a mark as duplicate takes: the issue this one duplicates."""

    duplicate_of_id: str = Field(min_length=1)


class TriageSnooze(BaseModel):
    """The body a snooze takes: when the issue comes back, or `null` to bring it back now."""

    until: Optional[datetime] = None


class TriageTeamCount(BaseModel):
    """How many issues wait in one team's triage inbox, snoozed ones excluded."""

    team_id: str
    count: int


class TriageSummaryRead(BaseModel):
    """Every visible team with triage on and its waiting count."""

    teams: list[TriageTeamCount] = Field(default_factory=list)


class IssueSyncListRead(IssueListRead):
    """The issue list route's body: a page, plus the cursor a polling client resumes from.

    `synced_at` is the cursor to send back as `updated_since`. A delta read answers
    the changed issues that match under `issues`, the ids to drop from the cached
    list under `removed_ids`, and `resync_required` when the client must read the
    list in full instead. A full read carries `synced_at` alone, so every existing
    caller reads the same body it always did.

    The first page of a full read also carries `total` and `total_is_lower_bound`
    for the whole list, and `status_totals` when the total is exact and known per
    status, so group headers show real counts rather than the loaded page's.
    `group_totals` does the same per assignee or project when the read names a
    `totals_by`, or per Focus section with `totals_by=focus`, when every page also
    carries `focus_sections`, the section of each issue it answers.
    """

    total: Optional[int] = Field(
        default=None,
        description="How many items the whole list holds, on the first page only; null when unknown.",
    )
    total_is_lower_bound: bool = Field(
        default=False,
        description='Whether `total` is a floor, shown as "N+", rather than the exact count.',
    )
    synced_at: Optional[datetime] = None
    removed_ids: list[str] = Field(default_factory=list)
    resync_required: bool = False
    status_totals: Optional[dict[str, int]] = Field(
        default=None,
        description="The whole list's count per status id, on the first page when known exactly; null otherwise.",
    )
    group_totals: Optional[dict[str, int]] = Field(
        default=None,
        description=(
            "The whole list's count per assignee or project id named by `totals_by`, `none` for issues with "
            "neither, on the first page when known exactly; null otherwise. With `totals_by=focus`, the count per "
            "Focus section."
        ),
    )
    focus_sections: Optional[dict[str, str]] = Field(
        default=None,
        description=(
            "With `totals_by=focus`, the Focus section each issue on this page landed in, by issue id; null otherwise."
        ),
    )


class IssueBulkPatch(BaseModel):
    """The fields one bulk patch sets on every named issue.

    The triage fields and the parent: a title, body or date is per issue by nature,
    so a bulk write of one would be a mistake rather than a shortcut. Labels are an
    add and a remove rather than a replacement, so tagging a selection keeps each
    issue's other labels. `parent_id` nests every named issue under one parent, or
    detaches them when null, under the single patch's same team and one level rules.

    `archived` archives the selection when true and restores it when false, after
    any field change in the same patch, so a selection is archived in one request
    rather than one per issue.
    """

    status_id: Optional[str] = None
    assignee_id: Optional[str] = None
    priority: Optional[PriorityField] = None
    add_label_ids: list[str] = Field(default_factory=list)
    remove_label_ids: list[str] = Field(default_factory=list)
    project_id: Optional[str] = None
    project_milestone_id: Optional[str] = None
    cycle_id: Optional[str] = None
    estimate: Optional[str] = None
    parent_id: Optional[str] = None
    archived: Optional[StrictBool] = None

    @model_validator(mode="after")
    def check_labels_disjoint(self) -> "IssueBulkPatch":
        """Refuse a label both added and removed, which has no single meaning."""
        overlap = set(self.add_label_ids) & set(self.remove_label_ids)
        if overlap:
            raise ValueError("a label cannot be both added and removed")
        return self


class IssueBulkUpdate(BaseModel):
    """The body `PATCH /api/workspaces/{workspace_id}/issues` takes.

    `only_if_estimate` writes only the issues whose estimate is that value right
    now, `none` meaning unestimated, and reports the rest as skipped. It is checked
    on the read and again as a condition on each write, so a peer setting an
    estimate in between keeps their value rather than having it overwritten.
    """

    issue_ids: list[str] = Field(min_length=1, max_length=BULK_MAX_ISSUES)
    patch: IssueBulkPatch
    only_if_estimate: Optional[str] = Field(default=None, min_length=1, max_length=16)

    @field_validator("issue_ids")
    @classmethod
    def check_issue_ids(cls, value: list[str]) -> list[str]:
        """Drop repeats and blanks, keeping first-seen order.

        A repeat would otherwise be patched twice and record its activity twice.
        """
        kept = [issue_id for issue_id in dict.fromkeys(item.strip() for item in value) if issue_id]
        if not kept:
            raise ValueError("issue_ids must name at least one issue")
        return kept


class IssueBulkRead(BaseModel):
    """What a bulk patch answers with.

    `issues` is every written issue after the write, in request order. `skipped`
    names any issue deleted between validation and its write, and any issue whose
    estimate did not match `only_if_estimate`: validation is all or nothing, but
    the writes are separate puts, and a concurrent delete or estimate change is
    the one failure that can land between them.
    """

    issues: list[IssueRead] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)


class IssueConversionRead(BaseModel):
    """What converting an issue into a project answers with.

    `project` is the new project, `issue` the original issue after it was closed
    and pointed at the project, and `moved_issue_ids` the former sub-issues now in
    the project, in creation order.
    """

    project: ProjectRead
    issue: IssueRead
    moved_issue_ids: list[str] = Field(default_factory=list)


class LinkCreate(BaseModel):
    """The body a link create takes."""

    type: LinkTypeField
    target_issue_id: str = Field(min_length=1)


class LinkStatusRead(BaseModel):
    """The far side's status on a link, so a row can draw its glyph.

    Carried on the link because the far side may sit in another team, whose
    statuses the page showing this issue never loads.
    """

    id: str
    name: str
    category: str
    color: Optional[str] = None
    icon: Optional[str] = None


class LinkRead(BaseModel):
    """One link as the API returns it, joined with the far side for display."""

    link_id: str
    issue_id: str
    type: str
    target_issue_id: str
    target_key: str
    target_title: str
    target_status: Optional[LinkStatusRead] = None
    created_by: str
    created_at: datetime

    @classmethod
    def from_row(
        cls, relation: Relation, target: Optional[Issue], status: Optional[LinkStatusRead] = None
    ) -> "LinkRead":
        """Build the response from a stored relation and the issue it points at.

        A target that has gone renders as blanks rather than dropping the link,
        because the row is the fact and a missing far side is worth seeing.
        """
        return cls(
            link_id=relation.link_id,
            issue_id=relation.issue_id,
            type=relation.relation_type,
            target_issue_id=relation.target_issue_id,
            target_key=target.key if target is not None else "",
            target_title=target.title if target is not None else "",
            target_status=status,
            created_by=relation.created_by,
            created_at=relation.created_at,
        )


class LinkListRead(BaseModel):
    """The body the links list route answers with, both directions together."""

    links: list[LinkRead]


class ActivityRead(BaseModel):
    """One activity row as the API returns it.

    `from` and `to` are the wire names the contract fixes, and `from` is a Python
    keyword, so both are aliased off the stored `from_value` and `to_value`.
    """

    activity_id: str
    issue_id: str
    actor_id: str
    actor_kind: ActorKindField
    kind: ActivityKindField
    field: Optional[str] = None
    from_: Any = Field(default=None, alias="from")
    to: Any = None
    source: Optional[ChangeSource] = None
    release_id: Optional[str] = None
    created_at: datetime

    model_config = {"populate_by_name": True}

    @classmethod
    def from_row(cls, activity: Activity, app_actors: frozenset[str] = frozenset()) -> "ActivityRead":
        """Build the response shape from a stored activity row.

        A change is stored with the `user` actor kind whoever made it. It reads as
        `app` when its actor is a workspace API key's `svc#` principal or an agent,
        so a client can tell automated work from a person's without resolving the
        id or rewriting the history already stored.

        Args:
            activity: The stored row.
            app_actors: The ids among the rows' actors that are agents.

        Returns:
            The row in the response shape.
        """
        actor_kind = activity.actor_kind
        if is_service_subject(activity.actor_id) or (actor_kind == "user" and activity.actor_id in app_actors):
            actor_kind = "app"
        return cls(
            activity_id=activity.activity_id,
            issue_id=activity.issue_id,
            actor_id=activity.actor_id,
            actor_kind=actor_kind,  # pyright: ignore[reportArgumentType]
            kind=activity.kind,  # pyright: ignore[reportArgumentType]
            field=activity.field,
            **{"from": activity.from_value},
            to=activity.to_value,
            source=activity.source,  # pyright: ignore[reportArgumentType]
            release_id=activity.release_id,
            created_at=activity.created_at,
        )


ActivityListRead = cursor_page(ActivityRead, "activity", model_name="ActivityListRead")
"""The body the activity list route answers with, newest first, items under `activity`."""


class IssueDescriptionVersionRead(BaseModel):
    """One saved version of an issue's description: the text, who wrote it and when."""

    version_id: str
    issue_id: str
    body: str
    edited_by: str
    edited_at: datetime
    source: Optional[ChangeSource] = None

    @classmethod
    def from_row(cls, version: DescriptionVersion) -> "IssueDescriptionVersionRead":
        """Build the response shape from a stored version."""
        return cls(
            version_id=version.version_id,
            issue_id=version.issue_id,
            body=version.body,
            edited_by=version.edited_by,
            edited_at=version.edited_at,
            source=version.source,  # pyright: ignore[reportArgumentType]
        )


class IssueDescriptionVersionListRead(BaseModel):
    """An issue's description versions, newest first, the newest being the current text."""

    versions: list[IssueDescriptionVersionRead]


class SubscriberRead(BaseModel):
    """One person following the issue, named so the rail needs no second read."""

    user_id: str
    display_name: str
    avatar_url: Optional[str] = None
    reason: str
    created_at: datetime


class SubscribersRead(BaseModel):
    """Everyone following the issue, and whether the caller is one of them."""

    subscribers: list[SubscriberRead]
    subscribed: bool
