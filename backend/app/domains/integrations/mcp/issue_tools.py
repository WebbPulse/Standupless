"""The MCP tools that read and write issues, their comments and their relations.

Every write goes through the same `app.common` paths the issue and comment routes
run, so an agent's issue carries the same key allocation, validation, activity rows
and subscriptions as a person's, and a field the route refuses the tool refuses
too. There is no MCP-shaped write path, which is what keeps the two from drifting.

There is no tool that deletes an issue: an agent that can create and update but
never destroy an issue's history is a different risk from one that can do both.
It can still list a team's deleted issues and restore one from the trash. Editing
and deleting a comment live in `comment_tools`, under the author and team admin
rule the UI holds.
Removing a relation is offered, marked destructive, because the link is all it loses.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Optional, Sequence, cast, get_args

from app.common import agents
from app.common.api.dependencies.authz import missing_scopes
from app.common.api.pagination import digest_scope
from app.common.api.schemas.insights import INSIGHT_DIMENSIONS, INSIGHT_MEASURES
from app.common.api.schemas.issues import (
    BULK_MAX_ISSUES,
    IssueBulkUpdate,
    IssueCreate,
    IssueDescriptionVersionRead,
    IssueUpdate,
    LinkCreate,
    LinkRead,
    SortField,
    SubscribersRead,
)
from app.common.change_source import CHANGE_SOURCES
from app.common.comment_anchors import ANCHOR_QUOTE_MAX, anchor_from_quote
from app.common.comment_drafts import clear_posted_draft
from app.common.comment_writes import COMMENT_ORDERS, CommentOrder, comment_page, create_comment
from app.common.customer_index import require_customer_list_reader
from app.common.cycle_schedule import RELATIVE_CYCLES
from app.common.db.dynamo.comments import Comment, CommentAnchor
from app.common.db.dynamo.github import IssueLink
from app.common.db.dynamo.issues import TRASH_RETENTION_DAYS, Issue
from app.common.db.dynamo.relations import INVERSE_TYPES, Relation
from app.common.db.dynamo.search_index import SearchQuery, parse_query
from app.common.db.dynamo.team_config import Status
from app.common.document_comments import create_document_comment, document_comment_page
from app.common.documents import get_document
from app.common.filter_resolution import resolve_issue_filter, resolve_team_filters
from app.common.insights import insights_for
from app.common.issue_activity import activity_page
from app.common.issue_archive import archive_issue, unarchive_issue
from app.common.issue_conversion import DUPLICATE_SUB_ISSUES_MAX, duplicate_issue
from app.common.issue_descriptions import list_description_versions
from app.common.issue_filters import UnknownStatusCategory, build_issue_filter, subscribed_by_caller
from app.common.issue_keys import current
from app.common.issue_links import create_link, delete_link, delete_link_by_id, list_links
from app.common.issue_move import move_issue
from app.common.issue_outlines import search_attributes
from app.common.issue_privacy import can_see_issue, issue_reader
from app.common.issue_rules import (
    TRIAGE_STATUS_ID,
    TRIAGE_STATUS_NAME,
    match_status,
    require_team_reader,
    visible_team_ids,
)
from app.common.issue_subscribers import list_subscribers, subscribe, unsubscribe
from app.common.issue_trash import list_trash, restore_issue
from app.common.issue_writes import (
    SEARCH_FILL_BUDGET,
    bulk_update_issues,
    create_issue_tree,
    descending,
    list_issues,
    restore_description,
    sort_key,
    status_ranks,
    unset_value,
    update_issue,
    walk_page,
)
from app.common.similar_issues import find_similar
from app.common.text_edits import edited_body
from app.common.thread_resolution import resolve_thread, unresolve_thread
from app.domains.integrations import pr_status, thread_sync
from app.domains.integrations.mcp.attachment_tools import embedded_attachments
from app.domains.integrations.mcp.team_tools import boolean
from app.domains.integrations.mcp.template_tools import template_ref
from app.domains.integrations.mcp.toolkit import (
    EDITS_PROPERTY,
    INCLUDE_BODY_PROPERTY,
    PRIORITIES,
    SUMMARY_FIELDS_PROPERTY,
    Tool,
    ToolCall,
    edits_argument,
    enum,
    filter_values,
    issue_by_key,
    issue_id_ref,
    issue_json,
    issue_ref,
    limit,
    nullable,
    object_schema,
    one_or_many,
    page_properties,
    priority_hints,
    resolve_user,
    string,
    string_list,
    summaries_json,
    summary_fields,
    team_id_ref,
    user_ref,
    wants_body,
)
from app.domains.integrations.mcp.transport import ToolError
from app.domains.integrations.service import link_reads

_log = logging.getLogger(__name__)

ULID_PATTERN = re.compile(r"^[0-9A-Z]{26}$")
"""A row id's shape, so an id the team does not list passes to the write path to be answered there."""

SORTS: tuple[str, ...] = get_args(SortField)

SORT_HELP = (
    "The order, defaulting to updated_desc; sla_asc puts the soonest SLA breach first "
    "and issues without a running SLA last; status_asc follows the board's status order, "
    "start_asc the earliest start date and estimate_desc the largest estimate; "
    "customer_requests_desc puts the most customer requests first, customer_important_desc the most "
    "important ones and customer_revenue_desc the highest summed revenue of the customers asking; "
    "completed_desc puts the latest completed_at "
    "first and issues not completed last; links_desc puts the most linked issues first"
)

REVERSE_HELP = "Turn the sort around, issues without the sorted value still last, default false"

LINK_TYPES: tuple[str, ...] = ("blocks", "blocked_by", "relates_to", "duplicate_of")

STORED_LINK_TYPES: tuple[str, ...] = tuple(INVERSE_TYPES)
"""Every type a stored link row can carry, `duplicated_by` included, as a listing shows them."""

BULK_CLEARABLE: tuple[str, ...] = (
    "assignee_id",
    "project_id",
    "project_milestone_id",
    "cycle_id",
    "estimate",
    "parent_id",
)
"""The bulk patch fields an explicit null clears."""

NULLABLE_FIELDS: tuple[str, ...] = (
    "body",
    "assignee_id",
    "delegate_id",
    "estimate",
    "start_date",
    "due_date",
    "parent_id",
    "cycle_id",
    "project_id",
    "project_milestone_id",
)
"""The patchable fields an explicit null clears."""

PLAIN_FIELDS: tuple[str, ...] = ("title", "status_id", "priority", "label_ids")
"""The patchable fields a null leaves alone, because the row cannot hold one."""

_DAY_BOUND = (
    "exclusive: YYYY-MM-DD, or relative to today as today, -14d, +7d, -2w, -1m or +1y, "
    "which keeps rolling in a saved view"
)
"""How a date bound filter is written, shared by every date field's description."""


def _status_name(call: ToolCall, issue: Issue) -> str:
    """The display name of one issue's status, or empty when it has been deleted."""
    row = call.repositories.team_config.get_status(call.context.workspace_id, issue.team_id, issue.status_id)
    return row.name if row is not None else ""


def _answer(call: ToolCall, issue: Issue, *, include_body: bool = True) -> dict[str, Any]:
    """One written or read issue as the tools answer it, under its current key.

    Args:
        call: The tool call being answered.
        issue: The issue to answer.
        include_body: Whether to carry the body text.

    Returns:
        The issue's tool shape.
    """
    return issue_json(call.repositories.teams, issue, status_name=_status_name(call, issue), include_body=include_body)


FILTER_ARGUMENTS: tuple[str, ...] = (
    "status_id",
    "status_id_not",
    "status_category",
    "status_category_not",
    "assignee_id",
    "assignee_id_not",
    "delegate_id",
    "delegate_id_not",
    "label_id",
    "label_id_not",
    "priority",
    "parent_id",
    "project_id",
    "project_milestone_id",
    "cycle_id",
    "estimate",
    "estimate_not",
    "sla_status",
    "has_relation",
    "team_id_in",
    "team_id_not",
    "creator_id",
    "creator_id_not",
    "subscriber_id",
    "subscriber_id_not",
    "label_id_all",
    "priority_not",
    "parent_id_not",
    "project_id_not",
    "project_milestone_id_not",
    "cycle_id_not",
    "customer_id",
    "customer_id_not",
    "release_id",
    "release_id_not",
    "customer_status_id",
    "customer_status_id_not",
    "customer_tier_id",
    "customer_tier_id_not",
    "cycle_added",
    "cycle_added_not",
)
"""The issue list filter arguments the tools take, by the HTTP list's query parameter names."""

BOOLEAN_FILTER_ARGUMENTS: tuple[str, ...] = (
    "is_blocked",
    "is_blocking",
    "has_sub_issues",
    "customer_important",
    "release_held",
)
"""The filter arguments taken as booleans and passed through as sent, for the filter to check."""

SCALAR_FILTER_ARGUMENTS: tuple[str, ...] = (
    "due_before",
    "due_after",
    "created_after",
    "created_before",
    "updated_after",
    "updated_before",
    "completed_after",
    "completed_before",
    "cycle_added_after",
    "cycle_added_before",
    "content",
    "content_not",
    "match",
    "customer_revenue_min",
    "customer_revenue_max",
    "customer_size_min",
    "customer_size_max",
    "customer_request_count_min",
    "customer_request_count_max",
)
"""The filter arguments taken once as text, passed through for the filter to check."""

PARENT_ARGUMENTS: tuple[str, ...] = ("parent_id", "parent_id_not")
"""The filter arguments naming issues, where an issue key is resolved to its id."""


def _count(description: str) -> dict[str, Any]:
    """A whole number filter of zero or more, which a saved view may also hold as digit text."""
    return {"type": ["integer", "string"], "description": description}


def _filter_properties(*, with_assignee: bool = True) -> dict[str, Any]:
    """The issue list filters, spelled as the HTTP list's query parameters are."""
    properties: dict[str, Any] = {
        "team_id": string("Narrow to one team"),
        "status_id": one_or_many("Any of these statuses; 'triage' is issues awaiting triage"),
        "status_id_not": one_or_many("None of these statuses; 'triage' leaves out issues awaiting triage"),
        "status_category": one_or_many("Any of these categories: backlog, unstarted, started, completed, cancelled"),
        "status_category_not": one_or_many("None of these categories, as a list or comma separated"),
        "label_id": one_or_many("Carrying any of these labels; 'none' is unlabelled"),
        "label_id_not": one_or_many("Carrying none of these labels"),
        "priority": one_or_many("Any of these priorities: none, urgent, high, medium, low"),
        "parent_id": one_or_many("Children of any of these issues, by id or key; 'none' is top level issues"),
        "project_id": one_or_many("In any of these projects; 'none' is no project"),
        "project_milestone_id": one_or_many("In any of these project milestones; 'none' is no milestone"),
        "cycle_id": one_or_many(
            "In any of these cycles; 'none' is no cycle, and current, next or previous follow each team's schedule"
        ),
        "estimate": one_or_many("Any of these estimates, such as M or 3; 'none' is unestimated"),
        "estimate_not": one_or_many("None of these estimates; 'none' leaves out unestimated issues"),
        "sla_status": one_or_many("Any of these SLA states: none, on_track, at_risk, breached"),
        "is_blocked": {
            "type": "boolean",
            "description": "True for issues an open blocker holds up, false for the rest",
        },
        "is_blocking": {
            "type": "boolean",
            "description": "True for open issues that block an open issue, false for the rest",
        },
        "has_relation": one_or_many(
            "Holding a link of any of these types: blocks, blocked_by, relates_to, duplicate_of"
        ),
        "team_id_in": one_or_many(
            "In any of these teams, by id or key such as ENG, among the teams the list already covers; "
            "'my_teams' is the caller's teams; a value naming no team is refused"
        ),
        "team_id_not": one_or_many(
            "In none of these teams, by id or key such as ENG; 'my_teams' is the caller's teams; "
            "a value naming no team is refused"
        ),
        "creator_id": one_or_many("Created by any of these people; 'me' is the caller"),
        "creator_id_not": one_or_many("Created by none of these people"),
        "subscriber_id": one_or_many("Subscribed to by any of these people; 'me' is the caller"),
        "subscriber_id_not": one_or_many("Subscribed to by none of these people"),
        "label_id_all": one_or_many("Carrying every one of these labels"),
        "priority_not": one_or_many("None of these priorities"),
        "parent_id_not": one_or_many("Not a child of any of these issues, by id or key; 'none' is sub-issues only"),
        "has_sub_issues": {
            "type": "boolean",
            "description": "True for issues with at least one sub-issue, false for issues with none",
        },
        "release_held": {
            "type": "boolean",
            "description": (
                "True for open issues whose linked pull requests have all been released but that a `Refs` "
                "keeps open, false for the rest"
            ),
        },
        "project_id_not": one_or_many("In none of these projects"),
        "project_milestone_id_not": one_or_many("In none of these project milestones"),
        "cycle_id_not": one_or_many("In none of these cycles"),
        "customer_id": one_or_many(
            "Requested by any of these customers; 'none' is issues no customer asked for, "
            "'important' issues with an important request"
        ),
        "customer_id_not": one_or_many(
            "Requested by none of these customers; 'none' keeps requested issues only, "
            "'important' drops issues with an important request"
        ),
        "customer_status_id": one_or_many(
            "Requested by a customer in any of these customer statuses; 'none' is issues no customer asked for"
        ),
        "customer_status_id_not": one_or_many(
            "Requested by no customer in these customer statuses; 'none' keeps requested issues only"
        ),
        "customer_tier_id": one_or_many(
            "Requested by a customer in any of these customer tiers; 'none' is issues no customer asked for"
        ),
        "customer_tier_id_not": one_or_many(
            "Requested by no customer in these customer tiers; 'none' keeps requested issues only"
        ),
        "customer_revenue_min": _count("Requested by a customer whose revenue is at least this"),
        "customer_revenue_max": _count("Requested by a customer whose revenue is at most this"),
        "customer_size_min": _count("Requested by a customer whose size is at least this"),
        "customer_size_max": _count("Requested by a customer whose size is at most this"),
        "customer_request_count_min": _count("Carrying at least this many customer requests"),
        "customer_request_count_max": _count("Carrying at most this many customer requests; 0 is unrequested issues"),
        "customer_important": {
            "type": "boolean",
            "description": "True for issues with an important customer request, false for the rest",
        },
        "release_id": one_or_many("Shipped in any of these releases; 'none' is issues in no release"),
        "release_id_not": one_or_many("Shipped in none of these releases; 'none' keeps released issues only"),
        "due_before": string(f"Due before this day, {_DAY_BOUND}"),
        "due_after": string(f"Due after this day, {_DAY_BOUND}"),
        "created_after": string(f"Created after this day, {_DAY_BOUND}"),
        "created_before": string(f"Created before this day, {_DAY_BOUND}"),
        "updated_after": string(f"Updated after this day, {_DAY_BOUND}"),
        "updated_before": string(f"Updated before this day, {_DAY_BOUND}"),
        "completed_after": string(f"Completed after this day, {_DAY_BOUND}; only completed issues match"),
        "completed_before": string(f"Completed before this day, {_DAY_BOUND}; only completed issues match"),
        "cycle_added": one_or_many(
            "When the issue joined its cycle: planned (before the cycle started or within its first day) "
            "or after_start; issues in no cycle never match"
        ),
        "cycle_added_not": one_or_many(
            "Not added to its cycle at this phase, planned or after_start; issues in no cycle never match"
        ),
        "cycle_added_after": string(f"Joined its cycle after this day, {_DAY_BOUND}; issues in no cycle never match"),
        "cycle_added_before": string(f"Joined its cycle before this day, {_DAY_BOUND}; issues in no cycle never match"),
        "content": string("Title or description contains this text, case insensitive"),
        "content_not": string("Neither title nor description contains this text"),
        "match": enum(("all", "any"), "How the conditions combine: all of them (default) or any one"),
        "groups": {
            "type": "array",
            "maxItems": 10,
            "items": {"type": "object"},
            "description": (
                "Condition groups, each an object holding these same filter names plus its own match "
                "(all or any), and each counting as one condition. A group may hold groups of its own, "
                "two levels at most. Example: "
                '[{"match": "any", "label_id": "BUG_LABEL_ID", "priority": "urgent"}] keeps issues '
                "that carry the label or are urgent"
            ),
        },
    }
    properties["delegate_id"] = one_or_many(
        "Delegated to any of these people or agents; 'me' is the caller, 'none' is undelegated"
    )
    properties["delegate_id_not"] = one_or_many("Delegated to none of these")
    if with_assignee:
        properties["assignee_id"] = one_or_many("Any of these assignees; 'me' is the caller, 'none' is unassigned")
        properties["assignee_id_not"] = one_or_many("None of these assignees")
    return properties


def _include_archived(call: ToolCall, default: bool) -> bool:
    """The `include_archived` argument as a boolean, refusing anything else."""
    value = call.optional("include_archived", default)
    if not isinstance(value, bool):
        raise ToolError("include_archived must be true or false")
    return value


def _parent_values(call: ToolCall, values: list[str] | None) -> list[str] | None:
    """The parent filter's values with any issue key resolved to its id.

    A key resolves the way `get_issue` resolves one, retired prefixes included,
    while an id and the `none` sentinel pass through unchanged.
    """
    if values is None:
        return None
    return [issue_by_key(call, value.strip()).issue_id if "-" in value else value for value in values]


def _filter_values(call: ToolCall) -> dict[str, Any]:
    """The filter arguments as the shared filter takes them, parent keys resolved to ids, groups included."""
    values: dict[str, Any] = {name: filter_values(call.optional(name)) for name in FILTER_ARGUMENTS}
    values.update({name: call.optional(name) for name in BOOLEAN_FILTER_ARGUMENTS})
    values.update({name: call.optional(name) for name in SCALAR_FILTER_ARGUMENTS})
    for name in PARENT_ARGUMENTS:
        values[name] = _parent_values(call, values[name])
    values["groups"] = _groups(call)
    return values


def _groups(call: ToolCall, raw: Any = None, *, top: bool = True) -> list[dict[str, Any]] | None:
    """The condition groups argument with each group's parent keys resolved to ids, nested groups included."""
    if top:
        raw = call.optional("groups")
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(group, dict) for group in raw):
        raise ToolError("groups must be a list of condition objects")
    resolved: list[dict[str, Any]] = []
    for group in raw:
        entry = dict(group)
        for name in PARENT_ARGUMENTS:
            if entry.get(name) is not None:
                entry[name] = _parent_values(call, filter_values(entry[name]))
        if entry.get("groups") is not None:
            entry["groups"] = _groups(call, entry["groups"], top=False)
        resolved.append(entry)
    return resolved


def _build_filter(call: ToolCall, *, include_archived: bool = False, **overrides: Any) -> Any:
    """The shared issue filter from a tool's arguments, as the HTTP list builds it.

    Archived issues are left out unless the caller asks for them, the list's own default.
    """
    values = _filter_values(call)
    values.update(overrides)
    values["include_archived"] = _include_archived(call, include_archived)
    try:
        return build_issue_filter(user_id=call.context.user_id, **values)
    except UnknownStatusCategory as exc:
        raise ToolError(str(exc)) from exc


def _sort(call: ToolCall) -> SortField:
    """The requested sort, or the list's default."""
    value = str(call.optional("sort", "updated_desc"))
    if value not in SORTS:
        raise ToolError(f"sort must be one of: {', '.join(SORTS)}")
    return cast(SortField, value)


def _reverse(call: ToolCall) -> bool:
    """Whether the caller asked for the sort turned around, refusing anything but a boolean."""
    value = call.optional("reverse", False)
    if not isinstance(value, bool):
        raise ToolError("reverse must be true or false")
    return value


def _page(call: ToolCall, **overrides: Any) -> dict[str, Any]:
    """One page of the issue list, through the same fan-out the HTTP list runs, each sub-issue naming its parent.

    "Subscribed by me" reads the caller's own subscription index, as the HTTP list does.
    `fields` narrows each summary, and an unknown name is refused before any read.
    """
    fields = summary_fields(call)
    subscribed = subscribed_by_caller(call.optional("subscriber_id"), call.optional("match"), call.context.user_id)
    if subscribed:
        overrides = {**overrides, "subscriber_id": None}
    wanted = _build_filter(call, **overrides)
    team_id = call.optional("team_id")
    rows, next_cursor = list_issues(
        call.repositories,
        call.context,
        wanted,
        team_id=str(team_id) if team_id else None,
        sort=_sort(call),
        cursor=call.optional("cursor"),
        limit=limit(call.optional("limit")),
        include_sub_teams=call.optional("include_sub_teams", False) is True,
        reverse=_reverse(call),
        subscribed=subscribed,
    )
    return {"issues": summaries_json(call, rows, fields), "next_cursor": next_cursor}


def _list_issues(call: ToolCall) -> Any:
    """One page of the issues this credential can see, filtered and sorted."""
    query = call.optional("query")
    return _page(call, q=str(query) if query else None)


def _get_insights(call: ToolCall) -> Any:
    """A breakdown of the issues a team, a filter or a saved view selects, as the insights route answers it."""
    filters = _filter_values(call)
    subscriber_id = filters.pop("subscriber_id", None)
    filters["include_archived"] = _include_archived(call, False)
    team_id = call.optional("team_id")
    view_id = call.optional("view_id")
    segment_by = call.optional("segment_by")
    body = insights_for(
        call.repositories,
        call.context,
        team_id=str(team_id) if team_id else None,
        view_id=str(view_id) if view_id else None,
        subscriber_id=subscriber_id,
        group_by=str(call.optional("group_by", "status")),
        segment_by=str(segment_by) if segment_by else None,
        measure=str(call.optional("measure", "count")),
        filters=filters,
        include_sub_teams=call.optional("include_sub_teams", False) is True,
    )
    return body.model_dump(mode="json")


def _list_my_issues(call: ToolCall) -> Any:
    """One page of the issues assigned to the caller, filtered and sorted."""
    return _page(call, assignee_id=["me"], assignee_id_not=None)


def _query_terms(query: str) -> SearchQuery:
    """The terms a multi-word query also matches by, as the web search reads them, and none for a single word.

    A single word stays a plain substring, which already finds more than its
    prefix would. Splitting it would turn a key such as `ABC-1` into the word `abc`
    and answer every issue that mentions that team.
    """
    return parse_query(query) if len(query.split()) > 1 else SearchQuery(words=frozenset())


SHORT_WORD_LENGTH = 3
"""The longest single word `search_issues` always matches from the start of a word, whatever its case."""


@dataclass(frozen=True)
class _WordStart:
    """A short word or an acronym, matched only where a word starts, so `SES` is not found inside `processes`.

    A word also starts at a capital after a lowercase letter, so `API` is found in `OpenAPI`.
    """

    start: re.Pattern[str]
    whole: re.Pattern[str]

    def found_in(self, issue: Issue) -> bool:
        """Whether a word of the issue's title or body starts with the query."""
        return any(self.start.search(text) for text in (issue.title, issue.body or ""))

    def whole_in(self, issue: Issue) -> bool:
        """Whether the issue's title or body holds the query as a whole word."""
        return any(self.whole.search(text) for text in (issue.title, issue.body or ""))

    def closeness(self, issue: Issue) -> int:
        """How closely one match answers the query: whole in the title, whole in the body, starting a title word."""
        if self.whole.search(issue.title):
            return 3
        if self.whole_in(issue):
            return 2
        return 1 if self.start.search(issue.title) else 0


def _word_start(query: str) -> Optional[_WordStart]:
    """The word-start match a query is read by, or `None` when it stays a plain substring.

    Only a single ASCII word of at most `SHORT_WORD_LENGTH` characters, or one typed
    all in capitals, is read this way. Longer words rarely sit inside unrelated ones,
    and a script written without spaces has no word starts to match at.

    Args:
        query: The query as typed, before it is lowercased.

    Returns:
        The patterns for the word, or `None`.
    """
    if re.fullmatch(r"[A-Za-z0-9]+", query) is None:
        return None
    if len(query) > SHORT_WORD_LENGTH and not query.isupper():
        return None
    start = rf"(?:(?<![^\W_])|(?<=[a-z])(?=[A-Z]))(?i:{query})"
    return _WordStart(start=re.compile(start), whole=re.compile(rf"{start}(?![^\W_])"))


def _text_closeness(issue: Issue, query: str, terms: SearchQuery) -> int:
    """How closely one match's text answers the query: the phrase in the title, its terms there, then the body."""
    if query in issue.title.lower():
        return 3
    if terms.matches_text(issue.title):
        return 2
    return 1 if query in (issue.body or "").lower() else 0


def _search_issues(call: ToolCall) -> Any:
    """Issues whose key is a text or whose title and body hold it or its terms, closest first, in visible teams only.

    A key matches whole and in any case, as Linear's search finds `ABC-12`. The
    rest is a substring over title and body, and a multi-word query also matches
    when its terms all appear, in any order and with stopwords ignored, because an
    agent checking for a duplicate describes the work rather than quoting a title.
    A single short word or acronym matches only from the start of a word, whole words
    first, and the walk then reads on until whole-word matches fill the page.
    Unlike `list_issues`, whose `query` is the HTTP list's key or title prefix.
    An explicit `sort` or `reverse` replaces the closest first order, and closeness
    ranks within one stretch of the walk, not across a cursor's later stretches.
    Filtered after the team read rather than through the search index, because the
    filters read live rows and every body is matched whole, where the index covers
    only each body's opening. The teams are walked stretch after stretch until the
    page holds `limit` matches or `SEARCH_FILL_BUDGET` is spent, so an empty page
    means nothing matched. When the bound stops the walk first, `truncated` is
    true and `next_cursor` resumes it, and a page short of `limit` without it is
    every match there is.
    Archived issues are found too unless `include_archived` is false, as the app's
    search finds them, and so are issues awaiting triage. `fields` narrows each
    summary, and an unknown name is refused before the walk.
    """
    fields = summary_fields(call)
    typed = str(call.optional("query", "") or "").strip()
    query = typed.lower()
    terms = _query_terms(query)
    word = _word_start(typed)
    team_id = call.optional("team_id")
    sort = _sort(call)
    reverse = _reverse(call)
    closest_first = bool(query) and call.optional("sort") is None and not reverse
    wanted = resolve_team_filters(
        call.repositories, call.context, _build_filter(call, include_archived=True, include_triage=True)
    )

    if team_id:
        require_team_reader(call.repositories, call.context, str(team_id))
        teams = [str(team_id)]
    else:
        teams = visible_team_ids(call.repositories, call.context)

    require_customer_list_reader(call.context, wanted.needs_customers, sort)
    wanted = resolve_issue_filter(call.repositories, call.context.workspace_id, teams, wanted, sort=sort)
    categories: dict[str, str] = {}
    if wanted.needs_categories:
        for candidate in teams:
            for row in call.repositories.team_config.list_statuses(call.context.workspace_id, candidate):
                categories[row.status_id] = row.category

    readable = issue_reader(call.repositories, call.context)

    def names_key(issue: Issue) -> bool:
        """Whether the query is the key one issue holds or held."""
        return query in (issue.key.lower(), current(call.repositories.teams, issue).key.lower())

    def holds_text(issue: Issue) -> bool:
        """Whether the issue's title or body holds the query, or all its terms."""
        if word is not None:
            return word.found_in(issue)
        return (
            query in issue.title.lower()
            or query in (issue.body or "").lower()
            or terms.matches_text(issue.title, issue.body)
        )

    def keep(issue: Issue) -> bool:
        """Whether one issue carries the key or holds the text or its terms, and passes the filters."""
        if query and not names_key(issue) and not holds_text(issue):
            return False
        return readable(issue) and wanted.matches(issue, categories)

    def closeness(issue: Issue) -> int:
        """How closely one matching issue answers the query, a key above any text."""
        if names_key(issue):
            return 4
        return word.closeness(issue) if word is not None else _text_closeness(issue, query, terms)

    workspace_id = call.context.workspace_id
    direction = "reverse" if reverse else "forward"
    order = "closest" if closest_first else sort
    matched_by = f"word:{query}" if word is not None else query
    scope = digest_scope(
        f"search:{workspace_id}:{','.join(teams)}:{matched_by}:{order}:{direction}:{wanted.fingerprint()}"
    )
    ranks = status_ranks(call.repositories, workspace_id, teams) if sort == "status_asc" else None
    sorted_by = sort_key(sort, ranks, wanted.customer_index)
    page_limit = limit(call.optional("limit"))
    found, next_cursor = walk_page(
        call.repositories,
        workspace_id,
        teams,
        cursor=call.optional("cursor"),
        scope=scope,
        limit=page_limit,
        keep=keep,
        key=(lambda issue: (closeness(issue), sorted_by(issue))) if closest_first else sorted_by,
        descending=descending(sort) != reverse,
        last=unset_value(sort, wanted.customer_index) if reverse else None,
        fill=SEARCH_FILL_BUDGET,
        fills=word.whole_in if word is not None and closest_first else None,
        outline=search_attributes(wanted, sort, page_limit),
    )
    return {
        "issues": summaries_json(call, found, fields),
        "next_cursor": next_cursor,
        "truncated": next_cursor is not None and len(found) < page_limit,
    }


PULL_REQUEST_LIMIT = 50
"""How many linked pull requests `get_issue` lists, the issue panel's own page size."""


def _pull_requests(call: ToolCall, issue: Issue) -> list[dict[str, Any]]:
    """The issue's linked pull requests with their review, check and stack state, as the API reads them."""
    page = call.repositories.github.list_links_for_issue(
        call.context.workspace_id, issue.issue_id, limit=PULL_REQUEST_LIMIT
    )
    links = [IssueLink.model_validate({**dict(row), "issue_key": issue.key}) for row in page.items]
    pr_status.request_reconcile(call.repositories, call.context.workspace_id, links)
    return [read.model_dump(mode="json") for read in link_reads(links)]


def _get_issue(call: ToolCall) -> Any:
    """One issue by its id or its key, with its linked pull requests and the stacks they form.

    The files its description embeds are listed under `attachments`, so an agent
    knows what `get_attachment` can fetch. A deleted issue still answers, with `deleted_at` set, so an agent can tell it
    sits in the trash and restore it.
    """
    issue = issue_ref(call, call.require("issue_id"), include_deleted=True)
    answer = _answer(call, issue)
    answer["pull_requests"] = _pull_requests(call, current(call.repositories.teams, issue))
    [answer["attachments"]] = embedded_attachments(call, issue, [issue.body])
    return answer


def _possible_duplicates(call: ToolCall, issue: Issue) -> list[dict[str, Any]]:
    """Open issues in the caller's visible teams whose titles look like the new one's, its own team first.

    The same deterministic term match the create dialog shows, so an agent can
    notice a duplicate it just filed and relate or archive it. The issue's own
    parent is never answered, since a sub-issue shares its parent's terms by design,
    and sub-issues are one level deep so there is no further ancestor to leave out.
    """
    hits = find_similar(
        call.repositories,
        call.context,
        issue.title,
        exclude_issue_id=issue.issue_id,
        exclude_issue_ids=[issue.parent_id] if issue.parent_id else [],
        team_id=issue.team_id,
    )
    return [
        {
            "issue_id": hit.issue.issue_id,
            "issue_key": hit.issue.key,
            "title": hit.issue.title,
            "status": TRIAGE_STATUS_NAME if hit.issue.in_triage else hit.status.name if hit.status else "",
        }
        for hit in hits
    ]


def _create_issue(call: ToolCall) -> Any:
    """Create an issue through the route's own create path, naming any possible duplicates.

    A template fills every field the caller left out, so an argument sent always
    wins over the template's value, as it does in the create dialog. A form
    template holds `form_answers` to its questions, a missing required one included.
    The template's sub-issues are created with it, all or none, and listed in the
    answer.
    """
    fields = (
        "team_id",
        "title",
        "body",
        "status_id",
        "priority",
        "label_ids",
        "estimate",
        "start_date",
        "due_date",
        "cycle_id",
        "project_id",
        "project_milestone_id",
    )
    payload: dict[str, Any] = {name: call.arguments[name] for name in fields if call.optional(name) is not None}
    if call.optional("assignee_id") is not None:
        payload["assignee_id"] = resolve_user(call, call.optional("assignee_id"))
    if call.optional("parent_id") is not None:
        payload["parent_id"] = issue_id_ref(call, call.optional("parent_id"))
    if call.optional("template_id") is not None:
        payload["template_id"] = template_ref(call, str(payload["team_id"]), call.optional("template_id")).template_id
    if call.optional("form_answers") is not None:
        payload["form_answers"] = call.arguments["form_answers"]
    if call.optional("template_sub_issue_keys") is not None:
        payload["template_sub_issue_keys"] = call.arguments["template_sub_issue_keys"]
    if payload.get("status_id"):
        payload["status_id"] = _status_ref(call, str(payload["team_id"]), str(payload["status_id"]))
    if payload.get("label_ids"):
        payload["label_ids"] = label_refs(call, str(payload["team_id"]), payload["label_ids"])
    created, sub_issues = create_issue_tree(call.repositories, call.context, IssueCreate.model_validate(payload))
    return {
        **_answer(call, created, include_body=wants_body(call)),
        "sub_issues": [{"issue_id": row.issue_id, "issue_key": row.key, "title": row.title} for row in sub_issues],
        "possible_duplicates": _safe_duplicates(call, created),
        "hints": priority_hints(created),
    }


def _safe_duplicates(call: ToolCall, issue: Issue) -> list[dict[str, Any]]:
    """The possible duplicates of an issue already written, or none when the lookup fails.

    The issue exists by the time this runs, so a failed lookup must not turn the
    call into an error: an agent retrying on that error files the issue twice.
    """
    try:
        return _possible_duplicates(call, issue)
    except Exception:
        _log.exception("possible duplicate lookup failed", extra={"issue_id": issue.issue_id})
        return []


def _update_issue(call: ToolCall) -> Any:
    """Patch an issue through the route's own patch path.

    Only the arguments present are written. A null clears the fields that can be
    unset, such as the parent, cycle, project or assignee, and is ignored on the
    ones that cannot. `base_body_version` guards a new body against overwriting
    a description someone else changed since it was read. `edits` rewrites the
    description in place of `body`, guarded on the description it was applied to.
    """
    issue = issue_ref(call, call.require("issue_id"))
    patch: dict[str, Any] = {}
    for name in PLAIN_FIELDS:
        if call.optional(name) is not None:
            patch[name] = call.arguments[name]
    for name in NULLABLE_FIELDS:
        if call.present(name):
            patch[name] = call.arguments[name]
    if "assignee_id" in patch:
        patch["assignee_id"] = resolve_user(call, patch["assignee_id"])
    if "delegate_id" in patch:
        patch["delegate_id"] = resolve_user(call, patch["delegate_id"])
    if "parent_id" in patch:
        patch["parent_id"] = issue_id_ref(call, patch["parent_id"])
    if patch.get("status_id"):
        patch["status_id"] = _status_ref(call, issue.team_id, str(patch["status_id"]))
    if patch.get("label_ids"):
        patch["label_ids"] = label_refs(call, issue.team_id, patch["label_ids"])
    if call.optional("base_body_version") is not None:
        patch["base_body_version"] = call.arguments["base_body_version"]
    edits = edits_argument(call)
    if edits is not None:
        patch["body"], patch["base_body_version"] = edited_body(issue.body, edits, call.optional("base_body_version"))
    attributes = IssueUpdate.model_validate(patch).model_dump(exclude_unset=True)
    updated = update_issue(call.repositories, call.context, issue, attributes)
    return _answer(call, updated, include_body=wants_body(call))


def _assign_issue(call: ToolCall) -> Any:
    """Assign or unassign an issue, a null assignee unassigning.

    The argument is required but nullable, because omitting it would be ambiguous
    between the two.
    """
    issue = issue_ref(call, call.require("issue_id"))
    assignee = resolve_user(call, call.arguments.get("assignee_id"))
    return _answer(call, update_issue(call.repositories, call.context, issue, {"assignee_id": assignee}))


def _archive_issue(call: ToolCall) -> Any:
    """Archive an issue through the route's own path, idempotently."""
    issue = issue_ref(call, call.require("issue_id"))
    return _answer(call, archive_issue(call.repositories, call.context, issue))


def _move_issue(call: ToolCall) -> Any:
    """Move an issue, and its sub-issues, to another team through the route's own path."""
    issue = issue_ref(call, call.require("issue_id"))
    return _answer(call, move_issue(call.repositories, call.context, issue, str(call.require("team_id"))))


def _duplicate_issue(call: ToolCall) -> Any:
    """Copy an issue into a new one in its team through the route's own path."""
    issue = issue_ref(call, call.require("issue_id"))
    include = call.optional("include_sub_issues") is True
    return _answer(call, duplicate_issue(call.repositories, call.context, issue, include_sub_issues=include))


def _unarchive_issue(call: ToolCall) -> Any:
    """Restore an archived issue through the route's own path, idempotently."""
    issue = issue_ref(call, call.require("issue_id"))
    return _answer(call, unarchive_issue(call.repositories, call.context, issue))


def _restore_issue(call: ToolCall) -> Any:
    """Take a deleted issue back out of its team's trash through the route's own path, idempotently."""
    issue = issue_ref(call, call.require("issue_id"), include_deleted=True)
    return _answer(call, restore_issue(call.repositories, call.context, issue))


def _list_deleted_issues(call: ToolCall) -> Any:
    """One team's deleted issues, the most recently deleted first, with who deleted each and when."""
    rows = list_trash(call.repositories, call.context, str(call.require("team_id")))
    rows.sort(key=lambda row: row.deleted_at.isoformat() if row.deleted_at else "", reverse=True)
    return {"issues": [_answer(call, row) for row in rows], "retention_days": TRASH_RETENTION_DAYS}


def _comment_json(comment: Comment, *, include_body: bool = True) -> dict[str, Any]:
    """One comment as the tools answer it.

    Args:
        comment: The comment to answer.
        include_body: Whether to carry the body text; a write tool leaves it out unless asked.

    Returns:
        The comment's tool shape.
    """
    answer: dict[str, Any] = {
        "comment_id": comment.comment_id,
        "issue_id": None if comment.document_id else comment.issue_id,
        "document_id": comment.document_id,
        "parent_comment_id": comment.parent_comment_id,
        "author_id": comment.author_id,
        "body": comment.body,
        "source": comment.source,
        "created_at": comment.created_at.isoformat(),
        "edited_at": comment.edited_at.isoformat() if comment.edited_at else None,
        "github_thread": comment.github_thread.model_dump(mode="json") if comment.github_thread else None,
        "slack_thread": comment.slack_thread.model_dump(mode="json") if comment.slack_thread else None,
        "resolution": comment.resolution.model_dump(mode="json") if comment.resolution else None,
        "anchor": comment.anchor.model_dump(mode="json") if comment.anchor else None,
    }
    if not include_body:
        del answer["body"]
    return answer


def _sync_root(call: ToolCall, issue: Issue, comment_id: str) -> Comment:
    """Sync one root comment's thread to the target `github_target` names, or the only one there is."""
    target = call.optional("github_target")
    return thread_sync.sync_thread(
        call.repositories, call.context, issue.issue_id, comment_id, reference=str(target) if target else None
    )


def _add_comment(call: ToolCall) -> Any:
    """Add a comment, or a reply to a top level comment, through the route's path.

    With `sync_to_github` the thread is synced too: a reply's thread before the
    reply is written, so the reply is posted, and a new thread once its root is.

    `quote` pins a new thread to the first place the description shows that text,
    with the context either side found here, so an agent names only the words.
    """
    if _document_target(call):
        return _add_document_comment(call)
    issue = issue_ref(call, call.require("issue_id"))
    parent = call.optional("parent_comment_id")
    anchor = _quote_anchor(call, issue.body or "", "the issue description")
    sync = call.optional("sync_to_github") is True
    if sync and parent:
        _sync_root(call, issue, str(parent))
    created = create_comment(
        call.repositories,
        call.context,
        issue.issue_id,
        str(call.require("body")),
        parent_comment_id=str(parent) if parent else None,
        anchor=anchor,
    )
    clear_posted_draft(
        call.repositories,
        created.workspace_id,
        created.author_id,
        created.issue_id,
        created.parent_comment_id,
        created.created_at,
    )
    if sync and not parent:
        created = _sync_root(call, issue, created.comment_id)
    return _comment_json(created, include_body=wants_body(call))


def _sync_comment_thread(call: ToolCall) -> Any:
    """Sync a root comment's thread to a linked pull request or GitHub issue through the route's path."""
    issue = issue_ref(call, call.require("issue_id"))
    return thread_sync.thread_read(_sync_root(call, issue, str(call.require("comment_id"))))


def _unsync_comment_thread(call: ToolCall) -> Any:
    """Stop mirroring a thread to GitHub through the route's path, keeping every comment."""
    issue = issue_ref(call, call.require("issue_id"))
    comment = thread_sync.unsync_thread(
        call.repositories, call.context, issue.issue_id, str(call.require("comment_id"))
    )
    return thread_sync.thread_read(comment)


def _resolve_comment_thread(call: ToolCall) -> Any:
    """Resolve a top level comment's thread through the route's path."""
    issue = issue_ref(call, call.require("issue_id"))
    return _comment_json(
        resolve_thread(call.repositories, call.context, issue.issue_id, str(call.require("comment_id")))
    )


def _unresolve_comment_thread(call: ToolCall) -> Any:
    """Unresolve a top level comment's thread through the route's path."""
    issue = issue_ref(call, call.require("issue_id"))
    return _comment_json(
        unresolve_thread(call.repositories, call.context, issue.issue_id, str(call.require("comment_id")))
    )


def _list_github_thread_targets(call: ToolCall) -> Any:
    """Where an issue's threads may be synced, each with the ref `github_target` takes."""
    issue = issue_ref(call, call.require("issue_id"))
    return {"targets": thread_sync.thread_targets(call.repositories, issue)}


def _document_target(call: ToolCall) -> bool:
    """Whether a comment tool names a document rather than an issue, refusing a call that names both or neither."""
    named_document = bool(call.optional("document_id"))
    named_issue = bool(call.optional("issue_id"))
    if named_document == named_issue:
        raise ToolError(
            "Missing or conflicting target: name either issue_id or issue_key, or document_id, but only one"
        )
    return named_document


def _quote_anchor(call: ToolCall, text: str, where: str) -> CommentAnchor | None:
    """The anchor a call's `quote` names in `text`, `None` without one, or a refusal.

    Refused on a reply, past the cap, or when `text` does not show the quote, with
    `where` naming the text in the refusal.
    """
    quote = call.optional("quote")
    if quote is None:
        return None
    if call.optional("parent_comment_id"):
        raise ToolError("quote pins a new thread, so it cannot go on a reply")
    wanted = str(quote).strip()
    if not wanted or len(wanted) > ANCHOR_QUOTE_MAX:
        raise ToolError(f"quote must be between 1 and {ANCHOR_QUOTE_MAX} characters")
    anchor = anchor_from_quote(text, wanted)
    if anchor is None:
        raise ToolError(f"quote must be text {where} shows")
    return anchor


def _add_document_comment(call: ToolCall) -> Any:
    """Add a comment, or a reply to a top level comment, to a document through the route's path.

    `quote` pins a new thread to the first place the document's body shows that text.
    """
    for name in ("sync_to_github", "github_target"):
        if call.optional(name) is not None:
            raise ToolError(f"{name} is for issue comments only")
    document_id = str(call.require("document_id"))
    anchor = None
    if call.optional("quote") is not None:
        document = get_document(call.repositories, call.context, document_id)
        anchor = _quote_anchor(call, document.body or "", "the document")
    parent = call.optional("parent_comment_id")
    created = create_document_comment(
        call.repositories,
        call.context,
        document_id,
        str(call.require("body")),
        parent_comment_id=str(parent) if parent else None,
        anchor=anchor,
    )
    return _comment_json(created, include_body=wants_body(call))


def _comment_order(call: ToolCall) -> CommentOrder:
    """The order a thread is read in, `oldest` unless the caller asked for `newest`.

    Args:
        call: The tool call carrying the optional `order` argument.

    Returns:
        The order to read the thread in.

    Raises:
        ToolError: When `order` is neither `oldest` nor `newest`.
    """
    order = call.optional("order", "oldest")
    if order == "newest":
        return "newest"
    if order == "oldest":
        return "oldest"
    raise ToolError(f"order must be one of: {', '.join(COMMENT_ORDERS)}")


def _list_document_comments(call: ToolCall) -> Any:
    """One page of a document's comments, in the order asked, for a credential that may read documents."""
    if missing_scopes(call.context.scopes, ("projects:read",)):
        raise ToolError("Missing scope: projects:read")
    rows, next_cursor = document_comment_page(
        call.repositories,
        call.context,
        str(call.require("document_id")),
        cursor=call.optional("cursor"),
        limit=limit(call.optional("limit")),
        order=_comment_order(call),
    )
    return {"comments": [_comment_json(row) for row in rows], "next_cursor": next_cursor}


def _list_comments(call: ToolCall) -> Any:
    """One page of an issue's or a document's comments, oldest or newest first, replies carrying their parent.

    Each issue comment lists the files it embeds under `attachments`.
    """
    if _document_target(call):
        return _list_document_comments(call)
    issue = issue_ref(call, call.require("issue_id"))
    rows, next_cursor = comment_page(
        call.repositories,
        call.context,
        issue.issue_id,
        cursor=call.optional("cursor"),
        limit=limit(call.optional("limit")),
        order=_comment_order(call),
    )
    embedded = embedded_attachments(call, issue, [row.body for row in rows])
    return {
        "comments": [{**_comment_json(row), "attachments": files} for row, files in zip(rows, embedded, strict=True)],
        "next_cursor": next_cursor,
    }


def _list_issue_activity(call: ToolCall) -> Any:
    """One page of an issue's history, newest first, each row naming the client it came through."""
    issue = issue_ref(call, call.require("issue_id"))
    source = call.optional("source")
    rows, next_cursor = activity_page(
        call.repositories,
        call.context,
        issue.issue_id,
        cursor=call.optional("cursor"),
        limit=limit(call.optional("limit")),
        source=str(source) if source else None,
    )
    return {
        "activity": [
            read.model_dump(mode="json", by_alias=True) for read in agents.activity_reads(call.repositories, rows)
        ],
        "next_cursor": next_cursor,
    }


def _list_issue_description_versions(call: ToolCall) -> Any:
    """An issue's saved description versions, newest first, the newest being the current text."""
    issue = issue_ref(call, call.require("issue_id"))
    _, versions = list_description_versions(call.repositories, call.context, issue.issue_id)
    return {"versions": [IssueDescriptionVersionRead.from_row(row).model_dump(mode="json") for row in versions]}


def _restore_issue_description(call: ToolCall) -> Any:
    """Make one earlier description version the issue's current text, as an edit by the caller."""
    issue = issue_ref(call, call.require("issue_id"))
    restored = restore_description(call.repositories, call.context, issue, str(call.require("version_id")))
    return _answer(call, restored)


def _link_json(link: LinkRead) -> dict[str, Any]:
    """One relation as the tools answer it, the far side named by id and key.

    `relation_id` is the name `delete_issue_relation` takes; `link_id` repeats it as
    a deprecated alias for callers written against the earlier shape.
    """
    return {
        "relation_id": link.link_id,
        "link_id": link.link_id,
        "issue_id": link.issue_id,
        "type": link.type,
        "target_issue_id": link.target_issue_id,
        "target_issue_key": link.target_key,
        "target_title": link.target_title,
        "target_status": link.target_status.name if link.target_status else None,
        "target_status_category": link.target_status.category if link.target_status else None,
    }


def _list_issue_relations(call: ToolCall) -> Any:
    """Every relation touching one issue, in both directions."""
    issue = issue_ref(call, call.require("issue_id"))
    links = list_links(call.repositories, call.context, issue.issue_id)
    return {"relations": [_link_json(link) for link in links]}


def _create_issue_relation(call: ToolCall) -> Any:
    """Relate two issues, idempotently on the same pair and type.

    The inverse row is written by the same path the route runs, so `A blocks B`
    reads back from B as `blocked_by A`.
    """
    issue = issue_ref(call, call.require("issue_id"))
    target = issue_ref(call, call.require("target_issue_id"))
    payload = LinkCreate.model_validate({"type": call.require("type"), "target_issue_id": target.issue_id})
    return _link_json(create_link(call.repositories, call.context, issue.issue_id, payload))


def _delete_issue_relation(call: ToolCall) -> Any:
    """Remove a relation, both directions, named by its id or by its issue, type and target.

    A `relation_id` alone is enough: the relation is found by its id and removed
    from the side of an issue the caller can see. With `issue_id` as well, it must
    hang off that issue, or the call is the route's not-found. The type and target
    form needs `issue_id`, and the pair is looked up under the issue's own
    partition only after the issue has resolved. An absent pair reaches the shared
    delete path as an unknown id, so a reader who may not write gets the route's
    403 before learning whether it exists.
    """
    relation_id = call.optional("relation_id") or call.optional("link_id")
    if relation_id and not call.optional("issue_id"):
        return _removed_relation_json(delete_link_by_id(call.repositories, call.context, str(relation_id)))
    if not relation_id and not call.optional("issue_id"):
        raise ToolError(
            "Name either relation_id (the relation_id list_issue_relations answers), "
            "or issue_id with type and target_issue_id"
        )
    issue = issue_ref(call, call.require("issue_id"))
    if relation_id:
        link_id = str(relation_id)
    else:
        relation_type = str(call.optional("type") or "")
        target = call.optional("target_issue_id")
        if not relation_type or not target:
            raise ToolError(
                "Name either relation_id (the relation_id list_issue_relations answers), or type and target_issue_id"
            )
        if relation_type not in STORED_LINK_TYPES:
            raise ToolError(f"type must be one of: {', '.join(STORED_LINK_TYPES)}")
        target_id = issue_id_ref(call, target) or ""
        row = call.repositories.relations.get(call.context.workspace_id, issue.issue_id, relation_type, target_id)
        link_id = row.link_id if row is not None else "none"
    return _removed_relation_json(delete_link(call.repositories, call.context, issue.issue_id, link_id))


def _removed_relation_json(removed: Relation) -> dict[str, Any]:
    """A removed relation as the delete tool answers it.

    Args:
        removed: The row of the side the relation was removed from.

    Returns:
        The removal, naming the relation, its issue, type and target.
    """
    return {
        "deleted": True,
        "relation_id": removed.link_id,
        "issue_id": removed.issue_id,
        "type": removed.relation_type,
        "target_issue_id": removed.target_issue_id,
    }


def _subscribers_json(found: SubscribersRead) -> dict[str, Any]:
    """An issue's subscribers as the tools answer them, and whether the caller is one."""
    return {
        "subscribers": [
            {
                "user_id": row.user_id,
                "display_name": row.display_name,
                "avatar_url": row.avatar_url,
                "reason": row.reason,
                "created_at": row.created_at.isoformat(),
            }
            for row in found.subscribers
        ],
        "subscribed": found.subscribed,
    }


def _list_issue_subscribers(call: ToolCall) -> Any:
    """Everyone following one issue, oldest subscription first."""
    issue = issue_ref(call, call.require("issue_id"))
    return _subscribers_json(list_subscribers(call.repositories, call.context, issue.issue_id))


def _subscriber_target(call: ToolCall) -> str | None:
    """The `user_id` argument as a user id, `me` and an email resolved, or `None` for the caller."""
    value = call.optional("user_id")
    if value is None or not str(value).strip():
        return None
    reference = str(value).strip()
    return user_ref(call, reference) if "@" in reference else resolve_user(call, reference)


def _subscribe_to_issue(call: ToolCall) -> Any:
    """Follow an issue as the caller, or subscribe a teammate who can see it, idempotently."""
    issue = issue_ref(call, call.require("issue_id"))
    return _subscribers_json(subscribe(call.repositories, call.context, issue.issue_id, _subscriber_target(call)))


def _unsubscribe_from_issue(call: ToolCall) -> Any:
    """Stop following an issue as the caller, or unsubscribe a teammate, idempotently."""
    issue = issue_ref(call, call.require("issue_id"))
    return _subscribers_json(unsubscribe(call.repositories, call.context, issue.issue_id, _subscriber_target(call)))


def _status_ref(call: ToolCall, team: str, value: str) -> str:
    """A status id from its id or its name within one team, else the value unchanged.

    `team` may be a team id, key prefix or name. A team the caller cannot see
    leaves the value as given, so the shared write path answers it as it would.
    `triage`, in any case, is the synthetic triage status and wins over a status
    of that name, as the clients' pickers list it first. A name matches in any
    case and under the US or UK spelling, and a category name stands for the
    team's one visible status in it.
    """
    if _is_triage(value):
        return TRIAGE_STATUS_ID
    try:
        team_id = team_id_ref(call, team)
    except ToolError:
        return value
    statuses = call.repositories.team_config.list_statuses(call.context.workspace_id, team_id)
    return _status_id_named(statuses, value)


def label_refs(call: ToolCall, team: str, values: Any) -> Any:
    """Label ids from ids or names within one team, workspace labels included.

    `team` may be a team id, key prefix or name. A value that is a listed id, or
    is shaped like an id, passes through for the write path to answer. A name that
    matches no label, or more than one, is refused with the team's label names, so
    an agent can correct the call without listing labels first. A team the caller
    cannot see, or a value that is not a list, passes through unchanged.
    """
    if not isinstance(values, list):
        return values
    try:
        team_id = team_id_ref(call, team)
    except ToolError:
        return values
    labels = call.repositories.team_config.list_labels(call.context.workspace_id, team_id)
    return [_label_ref(labels, str(value)) for value in values]


def _label_ref(labels: list[Any], value: str) -> str:
    """One label id from its id or its name among a team's labels, refusing an unknown or ambiguous name."""
    if any(row.label_id == value for row in labels) or ULID_PATTERN.match(value):
        return value
    folded = value.strip().casefold()
    named = [row for row in labels if row.name.casefold() == folded]
    if len(named) == 1:
        return str(named[0].label_id)
    choices = ", ".join(sorted({row.name for row in labels if not row.is_group})) or "none"
    problem = "matches more than one label" if named else "is not a label of this team"
    raise ToolError(f"Label {value!r} {problem}. The team's labels are: {choices}")


def _is_triage(value: str) -> bool:
    """Whether a status reference names the synthetic triage status."""
    return value.strip().casefold() == TRIAGE_STATUS_ID


def _status_id_named(statuses: Sequence[Status], value: str) -> str:
    """The id of the one status a reference names, by id, name or category, else the value unchanged.

    Args:
        statuses: One team's statuses.
        value: The status id, name or category name a caller sent.

    Returns:
        The status id, or the value as sent when it names none or several, so the
        shared write path refuses it with the team's statuses listed.
    """
    found = match_status(statuses, value)
    return found.status_id if found is not None else value


def _by_name(rows: list[Any], id_attribute: str, value: str) -> str:
    """The id of the one row whose id or name matches, else the value unchanged.

    An unknown or ambiguous name passes through, so the shared write path refuses it
    with the same message it gives an unknown id.
    """
    if any(getattr(row, id_attribute) == value for row in rows):
        return value
    folded = value.strip().casefold()
    named = [row for row in rows if row.name.casefold() == folded]
    return getattr(named[0], id_attribute) if len(named) == 1 else value


def _bulk_selection(call: ToolCall) -> list[str]:
    """The bulk selection as issue ids, keys resolved, capped as the route caps it."""
    raw = call.require("issue_ids")
    if not isinstance(raw, list):
        raise ToolError("issue_ids must be a list of issue ids or keys")
    if len(raw) > BULK_MAX_ISSUES:
        raise ToolError(f"issue_ids takes at most {BULK_MAX_ISSUES} issues")
    return [issue_id_ref(call, item) or "" for item in raw if item is not None and str(item).strip()]


def _selection_team(call: ToolCall, issue_ids: list[str]) -> str | None:
    """The one team every visible issue of the selection sits in, or `None` when they span teams."""
    rows = call.repositories.issues.get_many(call.context.workspace_id, issue_ids)
    teams = {row.team_id for row in rows.values() if can_see_issue(call.repositories, call.context, row)}
    return teams.pop() if len(teams) == 1 else None


def _selection_projects(call: ToolCall, issue_ids: list[str]) -> set[str | None]:
    """The projects the visible issues of a selection sit in now, `None` for an issue in no project."""
    rows = call.repositories.issues.get_many(call.context.workspace_id, issue_ids)
    return {row.project_id for row in rows.values() if can_see_issue(call.repositories, call.context, row)}


def _bulk_milestone(call: ToolCall, patch: dict[str, Any], issue_ids: list[str]) -> None:
    """Resolve a milestone name in a bulk patch that names no project, in place.

    The name resolves against the one project every issue of the selection is in
    now. Issues spread over several projects are refused, because one name means a
    different milestone in each. An id, or a selection in no project, passes
    through for the write path to answer.
    """
    value = patch.get("project_milestone_id")
    if not value or "project_id" in patch or ULID_PATTERN.match(str(value)):
        return
    projects = _selection_projects(call, issue_ids)
    if len(projects) > 1:
        raise ToolError(
            f"The issues are in different projects, so the milestone {value!r} cannot be resolved by name. "
            "Pass project_id, or the milestone's id."
        )
    project_id = next(iter(projects), None)
    if project_id is None:
        return
    milestones = call.repositories.planning.list_milestones(call.context.workspace_id, project_id)
    patch["project_milestone_id"] = _by_name(milestones, "milestone_id", str(value))


def _bulk_names(call: ToolCall, patch: dict[str, Any], team_id: str | None) -> None:
    """Resolve status, label, cycle, project and milestone names in a bulk patch, in place.

    Names resolve only against the selection's single team and the projects on it,
    because a name means a different row in each team and one patch carries one id.
    A milestone named without a project is resolved by `_bulk_milestone` instead.
    Labels both added and removed are left as sent, for the route to refuse.
    The synthetic triage status resolves in any selection, since every team shares it.
    A cycle, project or milestone sent by id is confirmed with one point read, and
    only a value that is not an id falls back to reading the team's rows by name.

    Args:
        call: The tool call, carrying the repositories and the caller.
        patch: The bulk patch, rewritten in place.
        team_id: The selection's single team, or `None` when it spans teams.
    """
    workspace_id = call.context.workspace_id
    triage = bool(patch.get("status_id")) and _is_triage(str(patch["status_id"]))
    if triage:
        patch["status_id"] = TRIAGE_STATUS_ID
    if team_id is None:
        return
    if patch.get("status_id") and not triage:
        statuses = call.repositories.team_config.list_statuses(workspace_id, team_id)
        patch["status_id"] = _status_id_named(statuses, str(patch["status_id"]))
    labels = None
    overlap = set(map(str, patch.get("add_label_ids") or [])) & set(map(str, patch.get("remove_label_ids") or []))
    for name in ("add_label_ids", "remove_label_ids"):
        if patch.get(name) and not overlap:
            labels = labels or call.repositories.team_config.list_labels(workspace_id, team_id)
            patch[name] = [_label_ref(labels, str(item)) for item in patch[name]]
    planning = call.repositories.planning
    cycle_ref = str(patch.get("cycle_id") or "")
    if cycle_ref and cycle_ref.strip().casefold() not in RELATIVE_CYCLES:
        if planning.get_cycle(workspace_id, team_id, cycle_ref) is None:
            cycles, _ = planning.list_cycles(workspace_id, team_id, limit=500)
            patch["cycle_id"] = _by_name(cycles, "cycle_id", cycle_ref)
    project_ref = str(patch.get("project_id") or "")
    if project_ref:
        found = planning.get_project(workspace_id, project_ref)
        if found is None or team_id not in found.team_ids:
            projects = [row for row in planning.list_projects(workspace_id) if team_id in row.team_ids]
            patch["project_id"] = _by_name(projects, "project_id", project_ref)
    milestone_ref = str(patch.get("project_milestone_id") or "")
    if milestone_ref and patch.get("project_id"):
        project_id = str(patch["project_id"])
        if planning.get_milestone(workspace_id, project_id, milestone_ref) is None:
            milestones = planning.list_milestones(workspace_id, project_id)
            patch["project_milestone_id"] = _by_name(milestones, "milestone_id", milestone_ref)


def _bulk_update_issues(call: ToolCall) -> Any:
    """Apply one patch to many issues through the route's own bulk path.

    All or nothing on validation, exactly as the route: one invisible issue, one
    team the caller cannot write in, or one value an issue's team refuses fails the
    call with nothing changed. `only_if_estimate` writes only the issues still
    holding that estimate and lists the rest under `skipped`, so an agent
    backfilling estimates never overwrites a value a peer set meanwhile.

    `fields` narrows each written issue's summary and `summary_only` answers just
    the count written; either is checked before anything is written, and the two
    cannot be combined.
    """
    fields = summary_fields(call)
    summary_only = call.optional("summary_only") is True
    if summary_only and fields is not None:
        raise ToolError("give fields or summary_only, not both")
    issue_ids = _bulk_selection(call)
    patch: dict[str, Any] = {}
    for name in ("status_id", "priority", "archived", "add_label_ids", "remove_label_ids"):
        if call.optional(name) is not None:
            patch[name] = call.arguments[name]
    for name in BULK_CLEARABLE:
        if call.present(name):
            patch[name] = call.arguments[name]
    if patch.get("assignee_id") is not None:
        assignee = str(patch["assignee_id"])
        patch["assignee_id"] = user_ref(call, assignee) if "@" in assignee else resolve_user(call, assignee)
    if "parent_id" in patch:
        patch["parent_id"] = issue_id_ref(call, patch["parent_id"])
    _bulk_names(call, patch, _selection_team(call, issue_ids))
    _bulk_milestone(call, patch, issue_ids)
    body: dict[str, Any] = {"issue_ids": issue_ids, "patch": patch}
    if call.optional("only_if_estimate") is not None:
        body["only_if_estimate"] = str(call.arguments["only_if_estimate"])
    payload = IssueBulkUpdate.model_validate(body)
    stored, skipped = bulk_update_issues(call.repositories, call.context, payload)
    if summary_only:
        return {"updated": len(stored), "skipped": skipped}
    return {"issues": summaries_json(call, stored, fields), "skipped": skipped}


ISSUE_REF = "The issue's id, or its key such as ABC-123"

ISSUE_TOOLS: tuple[Tool, ...] = (
    Tool(
        name="list_issues",
        description=(
            "One page of issues this credential can see, with the issue list filters, a sort and a cursor. "
            "Every filter takes one value or a list, ORed, and filters are ANDed unless match is any; "
            "groups nest conditions two levels deep with their own match. Answers issue summaries, each with "
            "started_at, completed_at and cancelled_at as ISO 8601 UTC or null, and next_cursor. "
            "fields narrows each summary to the named fields for a compact page."
        ),
        scopes=("issues:read",),
        schema=object_schema(
            {
                **_filter_properties(),
                "query": string("A key or title prefix, such as ABC-12 or 'Fix login'"),
                "include_archived": {"type": "boolean", "description": "Include archived issues, default false"},
                "include_sub_teams": {
                    "type": "boolean",
                    "description": "With team_id, also list the issues of that team's sub-teams, default false",
                },
                "sort": enum(SORTS, SORT_HELP),
                "reverse": {"type": "boolean", "description": REVERSE_HELP},
                "fields": SUMMARY_FIELDS_PROPERTY,
                **page_properties(),
            }
        ),
        handler=_list_issues,
    ),
    Tool(
        name="get_insights",
        description=(
            "Issue count, estimate points, cycle time, lead time, triage time or issue age grouped by one "
            "dimension, optionally segmented by a second, over a team, every visible team, or a saved view with "
            "its filter, plus the list filters. Answers groups with label, value, issue_count and segments, the "
            "total, and truncated when the scope held more issues than row_cap. A time measure also answers "
            "durations (count, average, p25, p50, p75, p95, minimum, maximum in hours) overall and per group, "
            "and points with each measured issue's key, title, group, segment and hours."
        ),
        scopes=("issues:read",),
        schema=object_schema(
            {
                **_filter_properties(),
                "view_id": string("A saved view whose team and filter apply as well"),
                "group_by": enum(INSIGHT_DIMENSIONS, "What each bar is, defaulting to status"),
                "segment_by": enum(INSIGHT_DIMENSIONS, "What splits each bar, optional"),
                "measure": enum(
                    INSIGHT_MEASURES,
                    "count of issues or sum of estimate points, defaulting to count; cycle_time is started to "
                    "completed, lead_time created to completed, triage_time entering to leaving triage, and "
                    "issue_age created to now, each in hours over the issues it applies to",
                ),
                "include_archived": {"type": "boolean", "description": "Include archived issues, default false"},
                "include_sub_teams": {
                    "type": "boolean",
                    "description": "With team_id, also count the issues of that team's sub-teams, default false",
                },
            }
        ),
        handler=_get_insights,
    ),
    Tool(
        name="list_my_issues",
        description="One page of the issues assigned to the caller, with the issue list filters, a sort and a cursor.",
        scopes=("issues:read",),
        schema=object_schema(
            {
                **_filter_properties(with_assignee=False),
                "include_archived": {"type": "boolean", "description": "Include archived issues, default false"},
                "sort": enum(SORTS, SORT_HELP),
                "reverse": {"type": "boolean", "description": REVERSE_HELP},
                **page_properties(),
            }
        ),
        handler=_list_my_issues,
    ),
    Tool(
        name="search_issues",
        description=(
            "Search issues whose key is a text, such as ABC-123, or whose title or body contains it, "
            "or, for several words, contains all of them in any order, common words ignored, "
            "or, for one word of up to three characters or in all capitals such as SES, has a word starting with it, "
            "with the issue list filters. "
            "Answers summaries with the closest matches first and then the most recently updated, "
            "or in the order of an explicit sort or reverse, "
            "and a next_cursor while more issues remain to search. "
            "A page is filled with matches before it answers, so an empty page without truncated means "
            "nothing matched. truncated is true when the scan bound stopped the search before the page filled: "
            "the page is not every match, so follow next_cursor. "
            "fields narrows each summary to the named fields for a compact page."
        ),
        scopes=("issues:read",),
        schema=object_schema(
            {
                "query": string("An issue key such as ABC-123, or words to match against the title and body"),
                **_filter_properties(),
                "include_archived": {"type": "boolean", "description": "Include archived issues, default true"},
                "sort": enum(SORTS, SORT_HELP),
                "reverse": {"type": "boolean", "description": REVERSE_HELP},
                "fields": SUMMARY_FIELDS_PROPERTY,
                **page_properties(),
            }
        ),
        handler=_search_issues,
    ),
    Tool(
        name="get_issue",
        description=(
            "Read one issue in full, by its id or its key such as ABC-123, with its linked pull requests: "
            "each one's review and check state, and its position when it is stacked on another. attachments "
            "lists the files its description embeds; read one with get_attachment."
        ),
        scopes=("issues:read",),
        schema=object_schema({"issue_id": string(ISSUE_REF)}, required=("issue_id",)),
        handler=_get_issue,
    ),
    Tool(
        name="create_issue",
        description=(
            "Create an issue in a team, allocating its key. With no status_id it starts in the team's first status "
            "while the team has triage off. While triage is on, an issue with no status_id waits in triage even "
            "when project_id or cycle_id is passed; a team member skips triage by naming a real status_id such as "
            "Backlog or Todo, and a team member's sub-issue skips it unless asked. Issues from guests, people "
            "outside the team and workspace keys always wait in triage while it is on. "
            "A team with required fields (get_team's required_fields, any of project, labels, estimate, priority, "
            "assignee, cycle) refuses an issue created outside triage without them, with an error naming each "
            "missing argument (project_id, label_ids, estimate, priority, assignee_id, cycle_id); an issue filed "
            "into triage is exempt until it is accepted. "
            "parent_id makes it a sub-issue; cycle_id, project_id and project_milestone_id place it. "
            "A sub-issue left without cycle_id joins the parent's open cycle when it starts in an unstarted or "
            "started status, and one left without assignee_id takes the parent's assignee when the caller is that "
            "assignee or every existing sub-issue shares it. "
            "template_id fills every field not passed from one of the team's templates (see list_templates), "
            "and title may then be omitted when the template has one. A form template (one with form_fields) also "
            "takes form_answers keyed by each field's key: required fields must be answered, a select takes one of "
            "its options, and the answers land in the body and send the issue to triage. A template's sub_issues "
            "are created under the new issue, all or none; template_sub_issue_keys keeps only those keys. "
            "The answer lists the sub_issues created, possible_duplicates: open issues whose titles share its terms, "
            "and hints, naming a priority left unset so it can be set next."
        ),
        scopes=("issues:write",),
        schema=object_schema(
            {
                "team_id": string("The team to create it in"),
                "title": string("The issue title"),
                "body": string("The issue body, in Markdown"),
                "status_id": string(
                    "The starting status, by id or name; a real status skips triage for a team member, "
                    "'triage' files it into triage"
                ),
                "priority": enum(PRIORITIES, "The priority, defaulting to none"),
                "assignee_id": string("Who to assign it to; 'me' is the caller"),
                "label_ids": string_list("Labels of the same team, by id or name"),
                "estimate": string("The estimate, in the team's scale"),
                "start_date": string("Start date, YYYY-MM-DD"),
                "due_date": string("Due date, YYYY-MM-DD"),
                "parent_id": string("The parent issue's id or key, in the same team"),
                "cycle_id": string("A cycle of the same team, or current, next or previous on its schedule"),
                "project_id": string("A project the team is on"),
                "project_milestone_id": string("A milestone of that project"),
                "template_id": string("A template the team offers, by id or name, filling the fields not passed"),
                "include_body": INCLUDE_BODY_PROPERTY,
                "form_answers": {
                    "type": "object",
                    "description": (
                        "For a form template: answers by field key, text for short_text, long_text and select, "
                        "true or false for checkbox"
                    ),
                    "additionalProperties": {"type": ["string", "boolean"]},
                },
                "template_sub_issue_keys": string_list(
                    "The template sub-issues to create, by key (s1, s2, ...); omit for all, [] for none"
                ),
            },
            required=("team_id",),
        ),
        handler=_create_issue,
    ),
    Tool(
        name="update_issue",
        description=(
            "Change fields on an issue. Only the fields named are written; null clears a nullable field, "
            "so parent_id null detaches a sub-issue and cycle_id or project_id null removes it from one. "
            "A team's required_fields hold outside triage: moving an issue out of triage needs them all, set in "
            "the same call, and clearing one on an issue outside triage is refused, naming the missing arguments."
        ),
        scopes=("issues:write",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "title": string("A new title"),
                "body": nullable("A new body, in Markdown"),
                "edits": EDITS_PROPERTY,
                "base_body_version": string(
                    "The body_version the new body or edits were written against; when the description changed "
                    "since, the update is refused with the current body and version instead of overwriting it"
                ),
                "include_body": INCLUDE_BODY_PROPERTY,
                "status_id": string(
                    "A new status of the same team, by id or name; 'triage' sends it to triage, "
                    "and a real status accepts an issue waiting there"
                ),
                "priority": enum(PRIORITIES, "A new priority"),
                "assignee_id": nullable("A new assignee, 'me' for the caller, or null to unassign"),
                "delegate_id": nullable(
                    "Who works the issue on the assignee's behalf, 'me' for the caller, or null to take it back; "
                    "the assignee is unchanged"
                ),
                "label_ids": string_list("The full new label set, by id or name"),
                "estimate": nullable("A new estimate in the team's scale, or null"),
                "start_date": nullable("A new start date, YYYY-MM-DD, or null"),
                "due_date": nullable("A new due date, YYYY-MM-DD, or null"),
                "parent_id": nullable("A parent issue's id or key in the same team, or null to detach"),
                "cycle_id": nullable("A cycle of the same team, current, next or previous on its schedule, or null"),
                "project_id": nullable("A project the team is on, or null; changing it clears the milestone"),
                "project_milestone_id": nullable("A milestone of the issue's project, or null"),
            },
            required=("issue_id",),
        ),
        handler=_update_issue,
    ),
    Tool(
        name="assign_issue",
        description="Assign an issue, or unassign it with a null assignee_id.",
        scopes=("issues:write",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "assignee_id": nullable("Who to assign it to, 'me' for the caller, or null to unassign"),
            },
            required=("issue_id",),
        ),
        handler=_assign_issue,
    ),
    Tool(
        name="archive_issue",
        description=(
            "Archive an issue, hiding it from lists and boards. It stays readable by id or key, "
            "searchable and restorable with unarchive_issue. Idempotent."
        ),
        scopes=("issues:write",),
        schema=object_schema({"issue_id": string(ISSUE_REF)}, required=("issue_id",)),
        handler=_archive_issue,
    ),
    Tool(
        name="move_issue",
        description=(
            "Move an issue to another team. It gets the next key there and the old key keeps resolving. "
            "Sub-issues move with it, a sub-issue moved alone leaves its parent, the cycle is cleared, "
            "and a status or label the target team lacks is mapped or dropped."
        ),
        scopes=("issues:write",),
        schema=object_schema(
            {"issue_id": string(ISSUE_REF), "team_id": string("The team to move it to")},
            required=("issue_id", "team_id"),
        ),
        handler=_move_issue,
    ),
    Tool(
        name="duplicate_issue",
        description=(
            "Copy an issue into a new issue in the same team. The copy keeps the title with a (copy) suffix, "
            "the body, labels, priority, estimate, parent, project and milestone, and starts in the team's "
            "default status, unassigned, outside any cycle and with no dates or relations. With "
            "include_sub_issues every sub-issue is copied under the copy by the same rules, "
            f"keeping its title and order; more than {DUPLICATE_SUB_ISSUES_MAX} sub-issues is refused."
        ),
        scopes=("issues:write",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "include_sub_issues": boolean("Copy the issue's sub-issues under the copy too; default false"),
            },
            required=("issue_id",),
        ),
        handler=_duplicate_issue,
    ),
    Tool(
        name="unarchive_issue",
        description="Restore an archived issue to its lists and board. Idempotent.",
        scopes=("issues:write",),
        schema=object_schema({"issue_id": string(ISSUE_REF)}, required=("issue_id",)),
        handler=_unarchive_issue,
    ),
    Tool(
        name="restore_issue",
        description=(
            "Restore a deleted issue from its team's trash, with its sub-issues, relations, labels and comments. "
            "Deleted issues stay restorable for 30 days. Allowed for a team admin, or the creator of an issue "
            "with no sub-issues. Idempotent."
        ),
        scopes=("issues:write",),
        schema=object_schema({"issue_id": string(ISSUE_REF)}, required=("issue_id",)),
        handler=_restore_issue,
    ),
    Tool(
        name="list_deleted_issues",
        description=(
            "A team's recently deleted issues, the most recently deleted first, each with deleted_at and "
            "deleted_by. They are purged for good 30 days after deletion; restore one with restore_issue."
        ),
        scopes=("issues:read",),
        schema=object_schema({"team_id": string("The team whose trash to list")}, required=("team_id",)),
        handler=_list_deleted_issues,
    ),
    Tool(
        name="list_comments",
        description=(
            "One page of an issue's or a document's comments, oldest first, or newest first with order newest; "
            "name issue_id or document_id. Replies carry parent_comment_id. A document also needs projects:read. "
            "Each issue comment lists the files it embeds under attachments; read one with get_attachment."
        ),
        scopes=("issues:read",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "document_id": string("A document to read the thread of, instead of an issue"),
                "order": enum(
                    COMMENT_ORDERS,
                    "oldest first, the default, or newest first so a small limit reads the latest comments",
                ),
                **page_properties(),
            }
        ),
        handler=_list_comments,
    ),
    Tool(
        name="list_issue_activity",
        description=(
            "One page of an issue's history, newest first. Each row carries source: web, mcp, cli, api, "
            "github or system, or null for rows recorded before sources were."
        ),
        scopes=("issues:read",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "source": enum(CHANGE_SOURCES, "Keep only the changes made through this client"),
                **page_properties(),
            },
            required=("issue_id",),
        ),
        handler=_list_issue_activity,
    ),
    Tool(
        name="list_issue_description_versions",
        description=(
            "An issue's saved description versions, newest first; the newest is the current text. "
            "Rapid edits by one author are kept as one version."
        ),
        scopes=("issues:read",),
        schema=object_schema({"issue_id": string(ISSUE_REF)}, required=("issue_id",)),
        handler=_list_issue_description_versions,
    ),
    Tool(
        name="restore_issue_description",
        description=(
            "Replace an issue's description with one earlier version from list_issue_description_versions. "
            "Recorded as a description edit by the caller."
        ),
        scopes=("issues:write",),
        schema=object_schema(
            {"issue_id": string(ISSUE_REF), "version_id": string("The version_id to restore")},
            required=("issue_id", "version_id"),
        ),
        handler=_restore_issue_description,
    ),
    Tool(
        name="add_comment",
        description=(
            "Add a comment to an issue or a document, naming issue_id or document_id, or a reply to a top "
            "level comment with parent_comment_id. Commenting subscribes you."
        ),
        scopes=("comments:write",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "document_id": string("A document to comment on, instead of an issue"),
                "body": string("The comment body, in Markdown; @mentions notify"),
                "include_body": INCLUDE_BODY_PROPERTY,
                "parent_comment_id": string("A top level comment on the same issue or document to reply to"),
                "quote": string(
                    "Pin a new thread to this passage of the issue description or the document, copied as "
                    "it reads; the page highlights it. Not for replies"
                ),
                "sync_to_github": boolean(
                    "Also sync the thread to a pull request or GitHub issue linked to this issue, so the App "
                    "posts it there and GitHub replies land in the thread. A public repository publishes it"
                ),
                "github_target": string(
                    "Which linked pull request or GitHub issue to sync to, as owner/repo#12 or its URL; "
                    "needed when there is more than one"
                ),
            },
            required=("body",),
        ),
        handler=_add_comment,
    ),
    Tool(
        name="list_github_thread_targets",
        description=(
            "The linked pull requests and one way GitHub issue an issue's comment threads can be synced to, "
            "each with ref, the name github_target takes, and private."
        ),
        scopes=("issues:read",),
        schema=object_schema({"issue_id": string(ISSUE_REF)}, required=("issue_id",)),
        handler=_list_github_thread_targets,
    ),
    Tool(
        name="sync_comment_thread",
        description=(
            "Sync a top level comment's thread to a pull request or GitHub issue linked to the issue. The App "
            "posts an opening comment quoting it, then each new reply, and GitHub comments written there land "
            "in the thread. Idempotent on the same target."
        ),
        scopes=("comments:write",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "comment_id": string("The top level comment whose thread to sync"),
                "github_target": string("owner/repo#12 or its URL; needed when more than one target is linked"),
            },
            required=("issue_id", "comment_id"),
        ),
        handler=_sync_comment_thread,
    ),
    Tool(
        name="unsync_comment_thread",
        description="Stop syncing a comment thread to GitHub. Comments already copied stay on both sides.",
        scopes=("comments:write",),
        schema=object_schema(
            {"issue_id": string(ISSUE_REF), "comment_id": string("The top level comment whose thread to unsync")},
            required=("issue_id", "comment_id"),
        ),
        handler=_unsync_comment_thread,
    ),
    Tool(
        name="resolve_comment_thread",
        description=(
            "Resolve a top level comment's thread, which collapses it to one line in the issue's activity. "
            "Any team member may resolve; a reply to the thread reopens it. Idempotent."
        ),
        scopes=("comments:write",),
        schema=object_schema(
            {"issue_id": string(ISSUE_REF), "comment_id": string("The top level comment whose thread to resolve")},
            required=("issue_id", "comment_id"),
        ),
        handler=_resolve_comment_thread,
    ),
    Tool(
        name="unresolve_comment_thread",
        description="Reopen a resolved comment thread, whoever resolved it. Idempotent.",
        scopes=("comments:write",),
        schema=object_schema(
            {"issue_id": string(ISSUE_REF), "comment_id": string("The top level comment whose thread to reopen")},
            required=("issue_id", "comment_id"),
        ),
        handler=_unresolve_comment_thread,
    ),
    Tool(
        name="list_issue_relations",
        description="Every relation touching an issue, in both directions: blocks, blocked_by, relates_to, "
        "duplicate_of and duplicated_by.",
        scopes=("issues:read",),
        schema=object_schema({"issue_id": string(ISSUE_REF)}, required=("issue_id",)),
        handler=_list_issue_relations,
    ),
    Tool(
        name="create_issue_relation",
        description=(
            "Relate an issue to another: blocks, blocked_by, relates_to or duplicate_of. "
            "Name each issue by id or key. The inverse is recorded on the target. Idempotent on the same pair and type."
        ),
        scopes=("issues:write",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "type": enum(LINK_TYPES, "How issue_id relates to the target"),
                "target_issue_id": string("The other issue's id or key"),
            },
            required=("issue_id", "type", "target_issue_id"),
        ),
        handler=_create_issue_relation,
    ),
    Tool(
        name="delete_issue_relation",
        description=(
            "Remove a relation between two issues, both directions at once. Name it by relation_id alone (as "
            "list_issue_relations answers it), or by issue_id with type and target_issue_id. The link is lost; "
            "the issues are not."
        ),
        scopes=("issues:write",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "relation_id": string("The relation's relation_id, from list_issue_relations"),
                "link_id": string("Deprecated alias for relation_id"),
                "type": enum(STORED_LINK_TYPES, "How issue_id relates to the target, when naming the pair"),
                "target_issue_id": string("The other issue's id or key, when naming the pair"),
            },
        ),
        handler=_delete_issue_relation,
        destructive=True,
    ),
    Tool(
        name="list_issue_subscribers",
        description="Everyone following an issue, oldest first, and whether the caller is one of them.",
        scopes=("issues:read",),
        schema=object_schema({"issue_id": string(ISSUE_REF)}, required=("issue_id",)),
        handler=_list_issue_subscribers,
    ),
    Tool(
        name="subscribe_to_issue",
        description=(
            "Follow an issue to be notified of its changes, as the caller or on behalf of a teammate who can see "
            "it. Subscribing someone else notifies them and records it in the issue's history. Idempotent."
        ),
        scopes=("issues:write",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "user_id": string("Who to subscribe: a user id or email, or 'me' for the caller (the default)"),
            },
            required=("issue_id",),
        ),
        handler=_subscribe_to_issue,
    ),
    Tool(
        name="unsubscribe_from_issue",
        description=(
            "Stop following an issue, as the caller or on behalf of a teammate. Removing someone else is recorded "
            "in the issue's history. Idempotent."
        ),
        scopes=("issues:write",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "user_id": string("Who to unsubscribe: a user id or email, or 'me' for the caller (the default)"),
            },
            required=("issue_id",),
        ),
        handler=_unsubscribe_from_issue,
    ),
    Tool(
        name="bulk_update_issues",
        description=(
            f"Apply one change to up to {BULK_MAX_ISSUES} issues at once: status, assignee, priority, labels added "
            "or removed, project, milestone, cycle, estimate, parent issue, or archived. All or nothing: one refused "
            "issue changes none, and a team's required_fields refusal names every issue and argument missing. "
            "Status, label, cycle, project and milestone accept names when the issues share a "
            "team. Answers the written issues and the ids skipped; fields narrows each written issue's summary, and "
            "summary_only answers only the count updated and the ids skipped."
        ),
        scopes=("issues:write",),
        schema=object_schema(
            {
                "issue_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": BULK_MAX_ISSUES,
                    "description": "The issues, by id or key such as ABC-12",
                },
                "status_id": string("A status of the issues' team, by id or name; 'triage' sends them to triage"),
                "assignee_id": nullable("An assignee: 'me', an email or a user id, or null to unassign"),
                "priority": enum(PRIORITIES, "A new priority"),
                "add_label_ids": string_list("Labels to add, by id or name; other labels are kept"),
                "remove_label_ids": string_list("Labels to remove, by id or name"),
                "project_id": nullable("A project the team is on, by id or name, or null to remove"),
                "project_milestone_id": nullable("A milestone of the project, by id or name, or null"),
                "cycle_id": nullable(
                    "A cycle of each issue's team, by id or name, current, next or previous, or null to remove"
                ),
                "estimate": nullable("An estimate in the team's scale, or null"),
                "parent_id": nullable(
                    "A top level issue of the same team to nest the issues under, by id or key, or null to detach"
                ),
                "archived": {"type": "boolean", "description": "true archives the issues, false restores them"},
                "only_if_estimate": string(
                    "Write only issues whose estimate is this now, 'none' for unestimated; the rest come back "
                    "under skipped"
                ),
                "fields": SUMMARY_FIELDS_PROPERTY,
                "summary_only": {
                    "type": "boolean",
                    "description": "Answer only {updated, skipped}, the count written and the ids skipped, not fields",
                },
            },
            required=("issue_ids",),
        ),
        handler=_bulk_update_issues,
    ),
)
