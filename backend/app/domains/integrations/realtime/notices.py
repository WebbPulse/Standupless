"""The change notice one stream record becomes, if any.

A notice is the kind of thing that changed, its id, its workspace and its team,
and what happened to it. It carries no field of the row, so a connection that
receives it learns nothing it could not already read, and the visibility check
before a send is about the team alone. An issue's notice also says whether the
change touched the team's triage inbox, so a client re-reads that count only when
it may have moved; a client that hears no such word reads it on every change.

Issues, comments, cycles, projects and initiatives are announced, and so is any
team config row, a status, label, override or team setting, as a `config` notice
so a local store re-reads its reference data. Everything else the stream carries,
project and initiative updates, documents and customers among them, stays on
polling. A row a bulk import wrote is skipped, so an
import of thousands of issues does not push thousands of notices, and a comment
on a document is skipped because it belongs to no team the check could use.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Literal, Mapping

from webbpulse.dynamodb import table_name
from webbpulse.events import deserialize_image, source_table

from app.common.bulk_import import from_bulk_import
from app.common.core.config import settings
from app.common.db.dynamo.planning import CYCLE, INITIATIVE, PROJECT
from app.common.db.dynamo.team_config import TEAM_KEY_PREFIX, TRIAGE_PREFIX

WORKSPACE_KEY_PREFIX = "workspace#"
"""The sort key prefix of the `team_config` rows every team in a workspace inherits."""

NoticeKind = Literal["issue", "comment", "cycle", "project", "initiative", "config"]

ACTIONS: dict[str, str] = {"INSERT": "created", "MODIFY": "updated", "REMOVE": "removed"}
"""The word a client reads for each stream event name."""


@dataclass(frozen=True)
class Notice:
    """One change worth telling a client about.

    `team_id` is the team that decides who may read it, or `None` for a project,
    which may sit in several teams named by `team_ids`, for an initiative with no
    lead team, and for a workspace config row every team inherits. `initiative` marks the one kind a guest never sees.
    `triage` says whether an issue waited in this team's triage before or after the
    change, and is `None` for every other kind.
    """

    kind: NoticeKind
    id: str
    workspace_id: str
    team_id: str | None
    action: str
    team_ids: tuple[str, ...] = ()
    triage: bool | None = None

    @property
    def dedupe_key(self) -> tuple[str, str, str, str | None]:
        """What makes two notices in one batch the same message to a client."""
        return (self.workspace_id, self.kind, self.id, self.team_id)

    def message(self) -> dict[str, Any]:
        """The JSON a connection receives: names and ids, never content."""
        message: dict[str, Any] = {
            "type": "change",
            "kind": self.kind,
            "id": self.id,
            "action": self.action,
            "workspace_id": self.workspace_id,
            "team_id": self.team_id,
        }
        if self.triage is not None:
            message["triage"] = self.triage
        return message

    def merged_with(self, earlier: Notice) -> Notice:
        """This notice, still saying triage was touched when an earlier one for the same row did.

        Args:
            earlier: The notice this one replaces in its batch.

        Returns:
            This notice, with `triage` true when either was.
        """
        return replace(self, triage=True) if earlier.triage else self


def _images(record: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The record's new and old images, each empty when absent."""
    return deserialize_image(record, "NewImage") or {}, deserialize_image(record, "OldImage") or {}


def _text(image: Mapping[str, Any], name: str) -> str:
    """One string attribute of an image, or the empty string."""
    value = image.get(name)
    return value if isinstance(value, str) else ""


def _issue_notices(record: Mapping[str, Any], action: str) -> list[Notice]:
    """An issue change, told to its team, and to its old team too when it moved.

    Each team hears only whether the issue waited in its own triage.
    """
    new, old = _images(record)
    image = new or old
    workspace_id, issue_id = _text(image, "workspace_id"), _text(image, "issue_id")
    if not workspace_id or not issue_id:
        return []
    teams = [team for team in (_text(new, "team_id"), _text(old, "team_id")) if team]
    waiting = {_text(row, "team_id") for row in (new, old) if row.get("in_triage") is True}
    return [
        Notice("issue", issue_id, workspace_id, team, action, triage=team in waiting) for team in dict.fromkeys(teams)
    ]


def _comment_notices(record: Mapping[str, Any], action: str) -> list[Notice]:
    """A comment change on an issue, told to the issue's team."""
    new, old = _images(record)
    image = new or old
    if image.get("document_id"):
        return []
    workspace_id, comment_id, team_id = (
        _text(image, "workspace_id"),
        _text(image, "comment_id"),
        _text(image, "team_id"),
    )
    if not workspace_id or not comment_id or not team_id:
        return []
    return [Notice("comment", comment_id, workspace_id, team_id, action)]


def _planning_notices(record: Mapping[str, Any], action: str) -> list[Notice]:
    """A cycle, project or initiative change, and nothing for any other planning row."""
    new, old = _images(record)
    image = new or old
    workspace_id, kind = _text(image, "workspace_id"), _text(image, "kind")
    if not workspace_id:
        return []
    if kind == CYCLE:
        cycle_id, team_id = _text(image, "cycle_id"), _text(image, "team_id")
        return [Notice("cycle", cycle_id, workspace_id, team_id, action)] if cycle_id and team_id else []
    if kind == PROJECT:
        project_id = _text(image, "project_id")
        teams = [*(new.get("team_ids") or ()), *(old.get("team_ids") or ())]
        team_ids = tuple(dict.fromkeys(str(team) for team in teams if team))
        if not project_id or not team_ids:
            return []
        return [Notice("project", project_id, workspace_id, None, action, team_ids)]
    if kind == INITIATIVE:
        initiative_id = _text(image, "initiative_id")
        team_id = _text(image, "team_id") or None
        return [Notice("initiative", initiative_id, workspace_id, team_id, action)] if initiative_id else []
    return []


def _config_audience(image: Mapping[str, Any], config_key: str) -> tuple[bool, str | None]:
    """Who a `team_config` row's notice may reach: `(True, team)` for a team row, `(True, None)` for a workspace row.

    The team is read from the row's own `team_id`, falling back to a `team#<id>#...` or `triage#<id>` key, so a
    team row stored under another key shape is never mistaken for a workspace row. Only the known
    `workspace#...` shapes are workspace-wide; any other key without a team is dropped.

    Args:
        image: The row as the stream recorded it.
        config_key: The row's sort key.

    Returns:
        Whether the row may be told at all, and the team whose readers alone may hear it.
    """
    team_id = _text(image, "team_id")
    for prefix in (TEAM_KEY_PREFIX, TRIAGE_PREFIX):
        if not team_id and config_key.startswith(prefix):
            team_id = config_key[len(prefix) :].split("#", 1)[0]
    if team_id:
        return True, team_id
    return config_key.startswith(WORKSPACE_KEY_PREFIX), None


def _config_notices(record: Mapping[str, Any], action: str) -> list[Notice]:
    """A team config change, told to its team, or to the whole workspace for a known workspace row."""
    new, old = _images(record)
    image = new or old
    workspace_id, config_key = _text(image, "workspace_id"), _text(image, "config_key")
    if not workspace_id or not config_key:
        return []
    tellable, team_id = _config_audience(image, config_key)
    if not tellable:
        return []
    return [Notice("config", config_key, workspace_id, team_id, action)]


def notices_for(record: Mapping[str, Any]) -> list[Notice]:
    """The notices one stream record becomes, empty for a record no client hears."""
    if from_bulk_import(record):
        return []
    action = ACTIONS.get(str(record.get("eventName", "")))
    if action is None:
        return []
    physical = source_table(record)
    prefix = settings.dynamodb_table_prefix
    if physical == table_name("issues", prefix):
        return _issue_notices(record, action)
    if physical == table_name("comments", prefix):
        return _comment_notices(record, action)
    if physical == table_name("planning", prefix):
        return _planning_notices(record, action)
    if physical == table_name("team_config", prefix):
        return _config_notices(record, action)
    return []


def batch_notices(records: list[Mapping[str, Any]]) -> list[Notice]:
    """Every notice a stream batch becomes, each change once, the last action winning."""
    seen: dict[tuple[str, str, str, str | None], Notice] = {}
    for record in records:
        for notice in notices_for(record):
            earlier = seen.pop(notice.dedupe_key, None)
            seen[notice.dedupe_key] = notice if earlier is None else notice.merged_with(earlier)
    return list(seen.values())
