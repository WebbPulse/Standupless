"""A team's required issue fields: what an issue outside triage must carry, and the refusal when it does not.

A team names a subset of project, labels, estimate, priority, assignee and
cycle. Issues in triage are exempt, so intake keeps working. The rule holds when
an issue is created outside triage, when it leaves triage into anything but a
cancelled status, and when a patch would clear a field the issue already had.
An estimate is only required while the team's estimate scale is on, since a
team without one could never meet it. Imports and integration syncs write rows
directly and so pass through untouched.

The refusal is a 422 with the `REQUIRED_FIELDS_MISSING` code. Its message names
each issue and the request fields to set, so an agent can fix every issue in one
retry, and its `details` carry the same as data for the web app.
"""

from __future__ import annotations

from typing import Mapping, Optional, Sequence, TypedDict

from fastapi import HTTPException, status

from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.teams import REQUIRED_ISSUE_FIELDS, RequiredIssueField, Team

REQUIRED_FIELDS_MISSING = "REQUIRED_FIELDS_MISSING"
"""The error code of a refusal for missing required fields."""

FIELD_ARGUMENTS: dict[RequiredIssueField, str] = {
    "project": "project_id",
    "labels": "label_ids",
    "estimate": "estimate",
    "priority": "priority",
    "assignee": "assignee_id",
    "cycle": "cycle_id",
}
"""The request field that sets each required field."""

FIELD_NOUNS: dict[RequiredIssueField, str] = {
    "project": "a project",
    "labels": "a label",
    "estimate": "an estimate",
    "priority": "a priority",
    "assignee": "an assignee",
    "cycle": "a cycle",
}
"""How a refusal names each required field to a person."""


class MissingOnIssue(TypedDict):
    """One issue a refusal names, with the required fields it lacks.

    `key` is empty for an issue being created, which has no key yet.
    """

    issue_id: str
    key: str
    missing_fields: list[RequiredIssueField]


class RequiredFieldsMissing(HTTPException):
    """The 422 refusing issues that would sit outside triage without their required fields.

    Carries the refusing team, each refused issue and whether the patch cleared
    the fields, so a bulk patch can gather every issue's refusal into one.

    Attributes:
        team: The team whose rule refused.
        entries: Each refused issue with the fields it lacks.
        clearing: True when a patch would clear the fields.
    """

    def __init__(self, team: Team, entries: Sequence[MissingOnIssue], *, clearing: bool, detail: dict[str, object]):
        """Build the 422 from the refusal and its rendered detail.

        Args:
            team: The team whose rule refused.
            entries: Each refused issue with the fields it lacks.
            clearing: True when a patch would clear the fields.
            detail: The response body's detail.
        """
        super().__init__(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)
        self.team: Team = team
        self.entries: list[MissingOnIssue] = list(entries)
        self.clearing: bool = clearing


def touches_required_field(attributes: Mapping[str, object]) -> bool:
    """Whether a patch names any request field that sets a required field.

    Args:
        attributes: The patch's fields.

    Returns:
        True when the patch could clear a required field.
    """
    return any(argument in attributes for argument in FIELD_ARGUMENTS.values())


def is_missing(issue: Issue, field: RequiredIssueField) -> bool:
    """Whether `issue` lacks a value for one required field.

    Args:
        issue: The issue as it would be stored.
        field: The required field to look at.

    Returns:
        True when the field is unset: no project, no labels, no estimate,
        priority none, no assignee or no cycle.
    """
    if field == "project":
        return issue.project_id is None
    if field == "labels":
        return not issue.label_ids
    if field == "estimate":
        return issue.estimate is None
    if field == "priority":
        return issue.priority == "none"
    if field == "assignee":
        return issue.assignee_id is None
    return issue.cycle_id is None


def enforced_fields(team: Team) -> list[RequiredIssueField]:
    """The fields the team's issues are actually held to.

    Args:
        team: The issue's team.

    Returns:
        The team's required fields in refusal order, without the estimate while
        the team's estimate scale is off.
    """
    chosen = set(team.required_fields)
    return [
        name
        for name in REQUIRED_ISSUE_FIELDS
        if name in chosen and not (name == "estimate" and team.estimate_scale == "off")
    ]


def missing_fields(team: Team, issue: Issue) -> list[RequiredIssueField]:
    """Every field the team requires that `issue` lacks, in refusal order.

    Args:
        team: The issue's team.
        issue: The issue as it would be stored.

    Returns:
        The missing required fields, empty when the issue meets the rule.
    """
    return [name for name in enforced_fields(team) if is_missing(issue, name)]


def cleared_fields(team: Team, before: Issue, after: Issue) -> list[RequiredIssueField]:
    """The required fields a patch would clear: set on `before`, unset on `after`.

    Args:
        team: The issue's team.
        before: The issue as stored.
        after: The issue as the patch would leave it.

    Returns:
        The required fields the patch empties, in refusal order.
    """
    return [name for name in enforced_fields(team) if not is_missing(before, name) and is_missing(after, name)]


def _field_list(names: Sequence[str]) -> str:
    """Names joined as a sentence list: `a`, `a and b`, `a, b and c`."""
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _arguments(names: Sequence[RequiredIssueField]) -> str:
    """The request fields that set `names`, comma separated."""
    return ", ".join(FIELD_ARGUMENTS[name] for name in names)


def required_fields_error(
    team: Team, issues: Sequence[MissingOnIssue], *, clearing: bool = False
) -> RequiredFieldsMissing:
    """The 422 refusing issues that would sit outside triage without their required fields.

    Args:
        team: The team whose rule refuses, for the message's first sentence.
        issues: Each refused issue with the fields it lacks.
        clearing: True when the patch would clear the fields rather than leave
            them unset as the issue leaves triage or is created.

    Returns:
        The exception to raise. Its `details` carry `missing_fields`, the union
        of every issue's missing fields, and `issues`, naming each one.
    """
    union: set[RequiredIssueField] = {name for entry in issues for name in entry["missing_fields"]}
    ordered = [name for name in REQUIRED_ISSUE_FIELDS if name in union]
    rule = _field_list([FIELD_NOUNS[name] for name in enforced_fields(team)])
    verb = "cannot clear" if clearing else "needs"
    parts = [f"{entry['key'] or 'The new issue'} {verb} {_arguments(entry['missing_fields'])}" for entry in issues]
    action = (
        "Keep these fields set, or send the issue back to triage first."
        if clearing
        else "Set them in the same request, or leave the issue in triage."
    )
    message = f"Team {team.key_prefix} requires {rule} on every issue outside triage. {'; '.join(parts)}. {action}"
    return RequiredFieldsMissing(
        team,
        issues,
        clearing=clearing,
        detail={
            "error_code": REQUIRED_FIELDS_MISSING,
            "message": message,
            "details": {"missing_fields": ordered, "issues": [dict(entry) for entry in issues]},
        },
    )


def check_outside_triage(team: Optional[Team], issue: Issue) -> None:
    """Refuse an issue that would sit outside triage without every field its team requires.

    Args:
        team: The issue's team, or None when it could not be read.
        issue: The issue as it would be stored outside triage.

    Raises:
        HTTPException: The `REQUIRED_FIELDS_MISSING` 422 naming what is missing.
    """
    if team is None:
        return
    missing = missing_fields(team, issue)
    if missing:
        raise required_fields_error(team, [{"issue_id": issue.issue_id, "key": issue.key, "missing_fields": missing}])


def check_not_cleared(team: Optional[Team], before: Issue, after: Issue) -> None:
    """Refuse a patch that would clear a required field on an issue outside triage.

    Args:
        team: The issue's team, or None when it could not be read.
        before: The issue as stored.
        after: The issue as the patch would leave it.

    Raises:
        HTTPException: The `REQUIRED_FIELDS_MISSING` 422 naming what would be cleared.
    """
    if team is None:
        return
    cleared = cleared_fields(team, before, after)
    if cleared:
        raise required_fields_error(
            team, [{"issue_id": after.issue_id, "key": after.key, "missing_fields": cleared}], clearing=True
        )
