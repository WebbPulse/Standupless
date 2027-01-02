"""Which stored attributes weighing and ordering an issue list needs.

A list that walks a team reads thousands of issues to answer a page of them, and
an issue's description, pull requests and history are most of what each costs to
read. The walk therefore reads outlines: issues carrying only what the caller's
access, the filter and the sort look at. The page's own issues are then read in
full and weighed again, so nothing is answered on the word of an outline.

A filter is outlined only when every condition it sets is named here. One that is
not, such as a search of the description, makes the list read whole issues.
"""

from __future__ import annotations

from dataclasses import MISSING, Field, fields
from typing import Any, Mapping, Optional

from app.common.issue_filters import IssueFilter

OUTLINE_PAGE_LIMIT = 100
"""The largest page read from outlines: its issues are one `BatchGetItem`, where a larger page takes several."""

OUTLINE_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "workspace_id",
        "issue_id",
        "team_id",
        "key",
        "number",
        "title",
        "status_id",
        "created_by",
        "created_at",
        "updated_at",
        "completed_at",
        "cancelled_at",
        "archived_at",
        "deleted_at",
        "in_triage",
        "priority",
        "private",
        "assignee_id",
        "requester",
    }
)
"""What every outline carries: what makes a valid issue, decides who may read it and whether lists show it."""

_NOTHING: frozenset[str] = frozenset()

_SLA: frozenset[str] = frozenset({"sla_started_at", "sla_breaches_at", "sla_paused_at", "sla_timezone"})

CONDITION_ATTRIBUTES: Mapping[str, frozenset[str]] = {
    "team_ids": _NOTHING,
    "team_ids_not": _NOTHING,
    "issue_ids": _NOTHING,
    "status_ids": _NOTHING,
    "status_ids_not": _NOTHING,
    "status_categories": _NOTHING,
    "status_categories_not": _NOTHING,
    "assignee_ids": _NOTHING,
    "assignee_ids_not": _NOTHING,
    "delegate_ids": frozenset({"delegate_id"}),
    "delegate_ids_not": frozenset({"delegate_id"}),
    "creator_ids": _NOTHING,
    "creator_ids_not": _NOTHING,
    "label_ids": frozenset({"label_ids"}),
    "label_ids_not": frozenset({"label_ids"}),
    "label_ids_all": frozenset({"label_ids"}),
    "priorities": _NOTHING,
    "priorities_not": _NOTHING,
    "parent_ids": frozenset({"parent_id"}),
    "parent_ids_not": frozenset({"parent_id"}),
    "has_sub_issues": frozenset({"progress"}),
    "release_held": frozenset({"release_held_at"}),
    "subscriber_ids": _NOTHING,
    "subscriber_ids_not": _NOTHING,
    "cycle_ids": frozenset({"cycle_id"}),
    "cycle_ids_not": frozenset({"cycle_id"}),
    "project_ids": frozenset({"project_id"}),
    "project_ids_not": frozenset({"project_id"}),
    "project_milestone_ids": frozenset({"project_milestone_id"}),
    "project_milestone_ids_not": frozenset({"project_milestone_id"}),
    "estimates": frozenset({"estimate"}),
    "estimates_not": frozenset({"estimate"}),
    "sla_statuses": _SLA,
    "due_before": frozenset({"due_date"}),
    "due_after": frozenset({"due_date"}),
    "created_before": _NOTHING,
    "created_after": _NOTHING,
    "updated_before": _NOTHING,
    "updated_after": _NOTHING,
    "completed_before": _NOTHING,
    "completed_after": _NOTHING,
    "cycle_added": frozenset({"cycle_id", "cycle_added_at"}),
    "cycle_added_not": frozenset({"cycle_id", "cycle_added_at"}),
    "cycle_added_before": frozenset({"cycle_id", "cycle_added_at"}),
    "cycle_added_after": frozenset({"cycle_id", "cycle_added_at"}),
    "query": _NOTHING,
    "include_archived": _NOTHING,
    "archived_only": _NOTHING,
    "include_triage": _NOTHING,
    "triage_only": _NOTHING,
    "is_blocked": frozenset({"blocked_by_open_count"}),
    "is_blocking": frozenset({"blocking_count"}),
    "match": _NOTHING,
    "groups": _NOTHING,
    "relation_ids": _NOTHING,
    "subscribed_issue_ids": _NOTHING,
    "cycle_starts": _NOTHING,
    "viewer_id": _NOTHING,
}
"""What each `IssueFilter` field reads beyond `OUTLINE_ATTRIBUTES`; a field left out is not outlined."""

SORT_ATTRIBUTES: Mapping[str, frozenset[str]] = {
    "updated_desc": _NOTHING,
    "created_desc": _NOTHING,
    "key_asc": _NOTHING,
    "priority_desc": _NOTHING,
    "status_asc": _NOTHING,
    "completed_desc": _NOTHING,
    "due_asc": frozenset({"due_date"}),
    "start_asc": frozenset({"start_date"}),
    "sla_asc": _SLA,
    "manual": frozenset({"sort_order"}),
    "estimate_desc": frozenset({"estimate"}),
    "links_desc": frozenset({"relation_count"}),
}
"""What each sort reads beyond `OUTLINE_ATTRIBUTES`; a sort left out is not outlined."""

SPARE_ATTRIBUTES: frozenset[str] = frozenset({"priority", "updated_at", "completed_at", "cancelled_at"})
"""What a text search leaves out of its outlines unless its own filter or sort reads it."""

_SEARCH_CONDITIONS: Mapping[str, frozenset[str]] = CONDITION_ATTRIBUTES | {
    "priorities": frozenset({"priority"}),
    "priorities_not": frozenset({"priority"}),
    "updated_before": frozenset({"updated_at"}),
    "updated_after": frozenset({"updated_at"}),
    "completed_before": frozenset({"completed_at", "updated_at"}),
    "completed_after": frozenset({"completed_at", "updated_at"}),
}

_SEARCH_SORTS: Mapping[str, frozenset[str]] = SORT_ATTRIBUTES | {
    "updated_desc": frozenset({"updated_at"}),
    "priority_desc": frozenset({"priority"}),
    "completed_desc": frozenset({"completed_at"}),
    "status_asc": frozenset({"priority"}),
    "links_desc": SORT_ATTRIBUTES["links_desc"] | {"updated_at"},
}


def _unset(field: Field[Any], value: object) -> bool:
    """Whether one filter field holds its default, and so sets no condition."""
    default = field.default_factory() if field.default_factory is not MISSING else field.default
    return value == default


def _condition_attributes(
    wanted: IssueFilter, table: Mapping[str, frozenset[str]] = CONDITION_ATTRIBUTES
) -> Optional[frozenset[str]]:
    """What a filter and its groups read by `table`, or `None` when it does not name one of their conditions."""
    needed: set[str] = set()
    for field in fields(wanted):
        if _unset(field, getattr(wanted, field.name)):
            continue
        attributes = table.get(field.name)
        if attributes is None:
            return None
        needed |= attributes
    for group in wanted.groups:
        attributes = _condition_attributes(group, table)
        if attributes is None:
            return None
        needed |= attributes
    return frozenset(needed)


def outline_attributes(wanted: IssueFilter, sort: str, limit: int) -> Optional[frozenset[str]]:
    """The attributes a list's walk needs to read of each issue, or `None` when it needs whole issues.

    Args:
        wanted: The resolved filter.
        sort: The list's sort.
        limit: The page size asked for.

    Returns:
        The attribute names, or `None` when a condition or the sort is not one
        this module names, or the page is larger than `OUTLINE_PAGE_LIMIT`.
    """
    ordering = SORT_ATTRIBUTES.get(sort)
    conditions = _condition_attributes(wanted)
    if limit > OUTLINE_PAGE_LIMIT or ordering is None or conditions is None:
        return None
    return OUTLINE_ATTRIBUTES | ordering | conditions


def search_attributes(wanted: IssueFilter, sort: str, limit: int) -> Optional[frozenset[str]]:
    """The attributes a text search's walk needs to read of each issue, or `None` when it needs whole issues.

    An outline with the description, which a search matches whole, and without the
    `SPARE_ATTRIBUTES` the filter and sort do not read: a search weighs every issue
    of every team, so each attribute it decodes for nothing is paid thousands of times.

    Args:
        wanted: The resolved filter.
        sort: The search's sort, which also breaks ties when the closest match leads.
        limit: The page size asked for.

    Returns:
        The attribute names, or `None` wherever `outline_attributes` answers it.
    """
    outline = outline_attributes(wanted, sort, limit)
    conditions = _condition_attributes(wanted, _SEARCH_CONDITIONS)
    if outline is None or conditions is None:
        return None
    return (outline - SPARE_ATTRIBUTES) | conditions | _SEARCH_SORTS[sort] | {"body"}
