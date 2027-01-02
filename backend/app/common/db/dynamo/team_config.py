"""The `team_config` table: a team's statuses and labels, in one table.

Both entities share the partition and are told apart by the sort key prefix:
`team#<pid>#status#<sid>`, `team#<pid>#label#<lid>` and, from M5,
`team#<pid>#transition#<tid>`. The key is a prefix rather than a table per entity
because each is read as one prefix query inside one team.

A team's automatic cycle settings are one row at `team#<pid>#cycles`, carrying a
`kind` so the scheduled cycle job can find every enabled team with one filtered
scan of this small table rather than an index of its own.

The auto-archive period is one row at `team#<pid>#archive`, found by the hourly
archive sweep in the same scan as the finished statuses it reads issues from.
The auto-close period and target status are one row at `team#<pid>#autoclose`,
found by the same hourly run with a scan of its own. Whether a parent closes
once its sub-issues are all done, and whether open sub-issues close with their
parent, is one row at `team#<pid>#parentclose`, read by the rollup consumer.

A team's default display options for its issue list, board and projects page
are one row at `team#<pid>#display`, read when a member opens one of those pages
without display options of their own. The workspace's own projects page default
is one row at `workspace#display`, the fallback under every team's.

A team's SLA rules are one row at `team#<pid>#sla`, read when an issue's
priority, status or triage state moves.

A team's triage switch is one row at `triage#<pid>`, outside the `team#` prefix so
one prefix query lists every team of a workspace that has triage on.

A team's standup digest settings are one row at `team#<pid>#standup#settings`
and each member's note for one digest date is a row at
`team#<pid>#standup#note#<date>#<uid>`, so one prefix read returns a day's notes
and the team purge clears both with one prefix.

Workspace statuses and labels live at `workspace#status#<sid>` and
`workspace#label#<lid>` and carry no `team_id`: every team inherits them live.
A team hides or renames one locally with an override row at
`team#<pid>#override#status#<sid>` or `team#<pid>#override#label#<lid>`. A team's
effective set is its own rows plus the workspace rows with its overrides applied,
each tagged with the `scope` it came from.

A sub-team's parent is mirrored here in a pointer row at `team#<pid>#parent`,
written with the team row, so a status or label read resolves the parent without
reaching the `teams` table. A sub-team's effective set is its own rows, the
parent's own rows tagged with the `parent` scope, and the workspace rows with the
parent's overrides applied and then its own. A sub-team hides or renames a
parent row with the same override rows it uses for workspace ones.

A label may be a group, `is_group`, holding child labels that name it in
`parent_id`. Groups nest one level and live in the scope of their children, so a
workspace group holds workspace labels and a team group that team's labels. A
team that hides a workspace group hides its children with it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Any, Callable, Iterable, Literal, Mapping, Sequence

from boto3.dynamodb.conditions import Attr, ConditionBase, Key
from pydantic import BaseModel, Field
from webbpulse.dynamodb import ConditionFailed, Repository, gather_reads, new_ulid

from app.common.db.dynamo.base import as_item, build_repository, delete_partition, utc_now
from app.common.db.dynamo.tables import TEAM_CONFIG
from app.common.db.dynamo.team_alert_integrations import AlertIntegrationRows
from app.common.db.dynamo.team_escalation import EscalationRows
from app.common.db.dynamo.team_oncall import OncallRows
from app.common.db.dynamo.team_recurring import RecurringRows
from app.common.db.dynamo.team_templates import TemplateRows

StatusCategory = Literal["backlog", "unstarted", "started", "completed", "cancelled"]

STATUS_CATEGORIES: tuple[str, ...] = ("backlog", "unstarted", "started", "completed", "cancelled")

CATEGORY_BY_STATE_TYPE: dict[str, str] = {
    "triage": "backlog",
    "backlog": "backlog",
    "unstarted": "unstarted",
    "started": "started",
    "completed": "completed",
    "canceled": "cancelled",
    "cancelled": "cancelled",
}
"""Linear's workflow state types, and the US spelling agents carry over, as the status categories."""

DEFAULT_STATUSES: tuple[tuple[str, str, int], ...] = (
    ("Backlog", "backlog", 0),
    ("Todo", "unstarted", 1),
    ("In Progress", "started", 2),
    ("Done", "completed", 3),
    ("Cancelled", "cancelled", 4),
)
"""The seed every new team gets, per the M1 contract."""


def new_config_id() -> str:
    """A fresh status or label id, time sortable so ties break by creation order."""
    return new_ulid()


RELEASE_HELD_TRIGGER = "release_held"
"""Fires when a release ships an issue's last linked pull request and `Refs` keeps the issue open."""

TRIGGERS: tuple[str, ...] = ("pr_opened", "pr_ready_for_review", "pr_merged", "pr_closed", RELEASE_HELD_TRIGGER)
"""What a transition rule may fire on: the M5 contract's events, then the optional release hold."""

TriggerName = Literal["pr_opened", "pr_ready_for_review", "pr_merged", "pr_closed", "release_held"]

DEFAULT_TRANSITIONS: tuple[tuple[str, str, int], ...] = (
    ("pr_opened", "started", 0),
    ("pr_merged", "completed", 1),
)
"""The design section 4 defaults, as a trigger and the status category it moves to.

Stored as a category rather than a status id because the rule has to mean something
in a team whose statuses were renamed, and because seeding rows at team create
time would leave every team that predates M5 without them and make "uses the
defaults" indistinguishable from "was configured to exactly the defaults".
"""


CYCLE_SETTINGS = "cycle_settings"
"""The `kind` a team's cycle settings row carries."""

DEFAULT_CYCLE_DURATION_WEEKS = 2
"""How long an automatic cycle runs when the team has not chosen, as Linear defaults."""

DEFAULT_CYCLE_COOLDOWN_WEEKS = 0
"""The gap between automatic cycles when the team has not chosen: none."""

DEFAULT_CYCLE_START_WEEKDAY = 0
"""The weekday an automatic cycle starts on, Monday, counted as Python's `weekday()` does."""

DEFAULT_UPCOMING_CYCLES = 2
"""How many upcoming cycles are kept created ahead of the current one by default."""

MAX_UPCOMING_CYCLES = 15
"""The most upcoming cycles a team may keep created, Linear's own ceiling."""


ARCHIVE_SETTINGS = "archive_settings"
"""The `kind` a team's auto-archive settings row carries."""

ARCHIVE_PERIODS: tuple[int, ...] = (1, 3, 6, 9, 12)
"""The months after completion a team may archive issues at, Linear's own choices."""

DEFAULT_ARCHIVE_PERIOD_MONTHS = 6
"""How long a finished issue stays visible before it is archived, when the team has not chosen."""

FINISHED_CATEGORIES: tuple[str, ...] = ("completed", "cancelled")
"""The status categories whose issues auto-archive once the period has passed."""


def archive_settings_key(team_id: str) -> str:
    """The sort key of one team's auto-archive settings row."""
    return f"team#{team_id}#archive"


SLA_SETTINGS = "sla_settings"
"""The `kind` a team's SLA settings row carries."""

SLA_PRIORITIES: tuple[str, ...] = ("urgent", "high", "medium", "low")
"""The priorities an SLA rule may be set for; an issue with no priority has none."""

MAX_SLA_HOURS = 2160
"""The longest SLA a rule may set, ninety days."""

MAX_SLA_PAUSED_STATUSES = 50
"""The most statuses a team may pause its SLA timers in."""

SLA_START_MODES: tuple[str, ...] = ("on_triage_exit", "on_creation")
"""When a team's SLA timers start: once an issue leaves triage, or at the moment it was filed."""

SlaStartMode = Literal["on_triage_exit", "on_creation"]

SLA_CALENDARS: tuple[str, ...] = ("calendar", "business_days")
"""Which clock a team's SLA timers run on: every hour, or Monday to Friday in the team's timezone."""

SlaCalendar = Literal["calendar", "business_days"]

DEFAULT_SLA_HOURS: dict[str, int | None] = {"urgent": 24, "high": 72, "medium": None, "low": None}
"""The rules a team that never saved its SLA settings reads as, ready to switch on."""


def sla_settings_key(team_id: str) -> str:
    """The sort key of one team's SLA settings row."""
    return f"team#{team_id}#sla"


AUTO_CLOSE_SETTINGS = "auto_close_settings"
"""The `kind` a team's auto-close settings row carries."""

AUTO_CLOSE_PERIODS: tuple[int, ...] = (1, 3, 6, 9, 12)
"""The months without an update after which a team may close a stale issue, Linear's own choices."""

STALE_CATEGORIES: tuple[str, ...] = ("backlog",)
"""The status categories whose untouched issues auto-close, besides those waiting in triage."""


def auto_close_settings_key(team_id: str) -> str:
    """The sort key of one team's auto-close settings row."""
    return f"team#{team_id}#autoclose"


PARENT_AUTO_CLOSE_SETTINGS = "parent_auto_close_settings"
"""The `kind` a team's parent and sub-issue auto-close settings row carries."""


def parent_auto_close_settings_key(team_id: str) -> str:
    """The sort key of one team's parent and sub-issue auto-close settings row."""
    return f"team#{team_id}#parentclose"


DISPLAY_DEFAULTS = "display_defaults"
"""The `kind` a team's default display options row carries."""


def display_defaults_key(team_id: str) -> str:
    """The sort key of one team's default display options row."""
    return f"team#{team_id}#display"


WORKSPACE_DISPLAY_DEFAULTS_KEY = "workspace#display"
"""The sort key of the workspace's default display options row."""


TRIAGE_SETTINGS = "triage_settings"
"""The `kind` a team's triage settings row carries."""

TRIAGE_PREFIX = "triage#"


def triage_settings_key(team_id: str) -> str:
    """The sort key of one team's triage settings row."""
    return f"{TRIAGE_PREFIX}{team_id}"


def cycle_settings_key(team_id: str) -> str:
    """The sort key of one team's cycle settings row."""
    return f"team#{team_id}#cycles"


def transition_key(team_id: str, transition_id: str) -> str:
    """The sort key of one transition rule."""
    return f"team#{team_id}#transition#{transition_id}"


def transition_prefix(team_id: str) -> str:
    """The sort key prefix every transition rule of one team shares."""
    return f"team#{team_id}#transition#"


WORKSPACE_STATUS_PREFIX = "workspace#status#"
"""The sort key prefix every workspace status shares."""

WORKSPACE_LABEL_PREFIX = "workspace#label#"
"""The sort key prefix every workspace label shares."""

TEAM_KEY_PREFIX = "team#"
"""The sort key prefix every row of every team shares."""

TEAM_SCOPE = "team"
"""The `scope` of a status or label a team owns."""

WORKSPACE_SCOPE = "workspace"
"""The `scope` of a status or label every team inherits from the workspace."""

PARENT_SCOPE = "parent"
"""The `scope` of a status or label a sub-team inherits from its parent team."""

TEAM_PARENT = "team_parent"
"""The `kind` of a sub-team's pointer row naming its parent team."""


def parent_key(team_id: str) -> str:
    """The sort key of the pointer row naming one sub-team's parent."""
    return f"team#{team_id}#parent"


EFFECTIVE_FIELDS: tuple[str, ...] = ("scope", "hidden", "inherited_name", "inherited_description")
"""Fields resolved at read time, never stored on a status or label row."""

OverrideTarget = Literal["status", "label"]


def workspace_status_key(status_id: str) -> str:
    """The sort key of one workspace status."""
    return f"{WORKSPACE_STATUS_PREFIX}{status_id}"


def workspace_label_key(label_id: str) -> str:
    """The sort key of one workspace label."""
    return f"{WORKSPACE_LABEL_PREFIX}{label_id}"


def override_prefix(team_id: str, target: str = "") -> str:
    """The sort key prefix of a team's overrides, of one target kind when named."""
    return f"team#{team_id}#override#{target}#" if target else f"team#{team_id}#override#"


def override_key(team_id: str, target: str, target_id: str) -> str:
    """The sort key of one team's override of one workspace status or label."""
    return f"{override_prefix(team_id, target)}{target_id}"


def status_key(team_id: str, status_id: str) -> str:
    """The sort key of one status."""
    return f"team#{team_id}#status#{status_id}"


def label_key(team_id: str, label_id: str) -> str:
    """The sort key of one label."""
    return f"team#{team_id}#label#{label_id}"


def label_merge_key(team_id: str | None, label_id: str) -> str:
    """The sort key of the record of one label's merge, a team's or, with no team, the workspace's."""
    return f"team#{team_id}#labelmerge#{label_id}" if team_id else f"workspace#labelmerge#{label_id}"


def label_merge_prefix(team_id: str) -> str:
    """The sort key prefix every label merge record of one team shares."""
    return f"team#{team_id}#labelmerge#"


def status_prefix(team_id: str) -> str:
    """The sort key prefix every status of one team shares."""
    return f"team#{team_id}#status#"


def label_prefix(team_id: str) -> str:
    """The sort key prefix every label of one team shares."""
    return f"team#{team_id}#label#"


class Status(BaseModel):
    """One workflow status of a team or of the workspace, ordered by `position`.

    `color` and `icon` are absent on rows written before statuses could carry them,
    and absent means the category default, so those rows render as they always did.
    A workspace row stores no `team_id`; read through a team it carries that team's
    id, its `scope` is `workspace`, and the team's override sets `hidden` and, for
    a local rename, `name` with the workspace name kept in `inherited_name`. A
    local description sets `description` the same way, the inherited one kept in
    `inherited_description`, empty when the inherited status has none.
    `description` is absent on a status that has none.
    """

    workspace_id: str
    config_key: str
    team_id: str = ""
    status_id: str
    name: str
    category: str
    position: int = 0
    color: str | None = None
    icon: str | None = None
    description: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    scope: str = TEAM_SCOPE
    hidden: bool = False
    inherited_name: str | None = None
    inherited_description: str | None = None
    import_batch_id: str | None = None


class Label(BaseModel):
    """One label of a team or of the workspace, named and coloured.

    Read through a team, a workspace label carries the same resolved fields a
    workspace status does. `is_group` and `parent_id` are absent on rows that are
    neither a group nor in one, which is every row written before groups existed,
    and `description` is absent on a label that has none. `allow_multiple` lets an
    issue carry several labels of a group and is absent on an exclusive one.
    """

    workspace_id: str
    config_key: str
    team_id: str = ""
    label_id: str
    name: str
    color: str
    description: str | None = None
    is_group: bool = False
    allow_multiple: bool = False
    parent_id: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    scope: str = TEAM_SCOPE
    hidden: bool = False
    inherited_name: str | None = None


class LabelMergeRecord(BaseModel):
    """The progress of one label folding into another, kept so a retried merge resumes or replays.

    Written before the first issue moves and marked complete just before the
    merged label is deleted, so a call after the label is gone answers the result
    the finished merge reached rather than a 404.
    """

    workspace_id: str
    config_key: str
    source_label_id: str
    source_name: str
    target_label_id: str
    team_id: str | None = None
    issues_updated: int = 0
    views_updated: int = 0
    templates_updated: int = 0
    complete: bool = False
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class Override(BaseModel):
    """One team's local change to a workspace status or label: hidden, renamed, or both.

    `shown` is a sub-team showing a workspace row its parent team hides. It is
    absent on rows written before it existed, which read as not shown.
    `description` is a status's team-only description, absent when it has none.
    """

    workspace_id: str
    config_key: str
    team_id: str
    target: str
    target_id: str
    hidden: bool = False
    shown: bool = False
    name: str | None = None
    description: str | None = None
    updated_at: datetime = Field(default_factory=utc_now)


class Transition(BaseModel):
    """One rule mapping a pull request event onto a status of the team.

    `branch_pattern` is a glob over the branch the pull request targets, empty for
    a rule that holds on any branch. Rows written before it existed read as empty,
    so they keep meaning what they did.

    `wait_environment` and `wait_check` hold a `pr_merged` move until the merge
    commit's deploy to that GitHub environment finishes and that check passes on
    it. Both empty, as on every older row, moves the issue on the merge itself.
    """

    workspace_id: str
    config_key: str
    team_id: str
    transition_id: str
    trigger: str
    status_id: str
    branch_pattern: str = ""
    wait_environment: str = ""
    wait_check: str = ""
    position: int = 0
    created_at: datetime = Field(default_factory=utc_now)


class CycleSettings(BaseModel):
    """How a team's cycles are created automatically, one row per team.

    A team that never saved the settings reads as the defaults with automatic
    cycles off, so turning the feature on is the only write that ever makes one.
    """

    workspace_id: str
    config_key: str
    team_id: str
    kind: str = CYCLE_SETTINGS
    enabled: bool = False
    duration_weeks: int = DEFAULT_CYCLE_DURATION_WEEKS
    cooldown_weeks: int = DEFAULT_CYCLE_COOLDOWN_WEEKS
    start_weekday: int = DEFAULT_CYCLE_START_WEEKDAY
    upcoming_count: int = DEFAULT_UPCOMING_CYCLES
    auto_add_started: bool = True
    auto_add_completed: bool = False
    move_unfinished: bool = True
    updated_at: datetime | None = None


def default_cycle_settings(workspace_id: str, team_id: str) -> CycleSettings:
    """The settings a team that never configured cycles reads as."""
    return CycleSettings(workspace_id=workspace_id, config_key=cycle_settings_key(team_id), team_id=team_id)


class ArchiveSettings(BaseModel):
    """After how many months a team's finished issues are archived, one row per team.

    A team that never saved the setting reads as the six month default, which
    the sweep applies too, so auto-archive is on for every team as it is in Linear.
    """

    workspace_id: str
    config_key: str
    team_id: str
    kind: str = ARCHIVE_SETTINGS
    period_months: int = DEFAULT_ARCHIVE_PERIOD_MONTHS
    updated_at: datetime | None = None


def default_archive_settings(workspace_id: str, team_id: str) -> ArchiveSettings:
    """The auto-archive setting a team that never chose one reads as."""
    return ArchiveSettings(workspace_id=workspace_id, config_key=archive_settings_key(team_id), team_id=team_id)


class SlaSettings(BaseModel):
    """How long an open issue of each priority may go before it breaches, one row per team.

    Off until a team turns it on. A priority whose hours are `None` has no rule,
    so an issue of that priority carries no SLA. `paused_status_ids` are the
    open statuses whose time does not count toward a breach, the way Linear lets
    a team leave statuses out of its SLAs. `start_mode` picks whether a timer
    starts when an issue leaves triage or counts from when it was created,
    triage included. `calendar` picks whether the hours run around the clock or
    only on Monday to Friday in the team's timezone, the way Linear lets an SLA
    count business days.
    """

    workspace_id: str
    config_key: str
    team_id: str
    kind: str = SLA_SETTINGS
    enabled: bool = False
    urgent_hours: int | None = DEFAULT_SLA_HOURS["urgent"]
    high_hours: int | None = DEFAULT_SLA_HOURS["high"]
    medium_hours: int | None = DEFAULT_SLA_HOURS["medium"]
    low_hours: int | None = DEFAULT_SLA_HOURS["low"]
    paused_status_ids: list[str] = Field(default_factory=list)
    start_mode: SlaStartMode = "on_triage_exit"
    calendar: SlaCalendar = "calendar"
    updated_at: datetime | None = None

    def clock_zone(self, team_timezone: str) -> str | None:
        """The timezone this team's timers skip weekends in, `None` when they count calendar time."""
        return team_timezone if self.calendar == "business_days" else None

    def pauses_in(self, status_id: str) -> bool:
        """Whether an issue's SLA timer stands still while it sits in `status_id`."""
        return bool(status_id) and status_id in self.paused_status_ids

    def hours_for(self, priority: str) -> int | None:
        """The SLA in hours an issue of `priority` gets, or `None` when no rule applies."""
        if not self.enabled or priority not in SLA_PRIORITIES:
            return None
        hours = getattr(self, f"{priority}_hours")
        return int(hours) if hours else None


def default_sla_settings(workspace_id: str, team_id: str) -> SlaSettings:
    """The SLA settings a team that never saved them reads as."""
    return SlaSettings(workspace_id=workspace_id, config_key=sla_settings_key(team_id), team_id=team_id)


class AutoCloseSettings(BaseModel):
    """After how many months without an update a team's backlog and triage issues close, one row per team.

    Off until a team picks a period, unlike auto-archive, because closing an
    open issue is a decision a team should opt into. `status_id` names the
    cancelled status they move to; `None`, or one since deleted, means the
    team's first visible cancelled status.
    """

    workspace_id: str
    config_key: str
    team_id: str
    kind: str = AUTO_CLOSE_SETTINGS
    period_months: int | None = None
    status_id: str | None = None
    updated_at: datetime | None = None


def default_auto_close_settings(workspace_id: str, team_id: str) -> AutoCloseSettings:
    """The auto-close setting a team that never chose one reads as: off."""
    return AutoCloseSettings(workspace_id=workspace_id, config_key=auto_close_settings_key(team_id), team_id=team_id)


class ParentAutoCloseSettings(BaseModel):
    """Whether a team's parents and sub-issues close together, one row per team, both off by default.

    `close_parent` moves a parent to the team's first completed status once every
    sub-issue is completed or cancelled. `close_sub_issues` moves a parent's open
    sub-issues to the first status of the parent's new category once the parent
    is completed or cancelled.
    """

    workspace_id: str
    config_key: str
    team_id: str
    kind: str = PARENT_AUTO_CLOSE_SETTINGS
    close_parent: bool = False
    close_sub_issues: bool = False
    updated_at: datetime | None = None


def default_parent_auto_close_settings(workspace_id: str, team_id: str) -> ParentAutoCloseSettings:
    """The parent and sub-issue auto-close settings a team that never saved them reads as: both off."""
    return ParentAutoCloseSettings(
        workspace_id=workspace_id, config_key=parent_auto_close_settings_key(team_id), team_id=team_id
    )


class DisplayOptions(BaseModel):
    """The display options one team page opens with, each `None` where the page keeps its built-in default.

    The same fields a saved view carries, so a member reads the team default the
    way they read a view: layout, grouping, ordering, the row properties and the
    switches for sub-issues, completed issues, empty groups and archived issues,
    and what group headers read.
    """

    layout: str | None = None
    group_by: str | None = None
    sub_group_by: str | None = None
    ordering: str | None = None
    ordering_reversed: bool | None = None
    order_completed_by_recency: bool | None = None
    visible_properties: list[str] | None = None
    show_sub_issues: bool | None = None
    completed_window: str | None = None
    show_empty_groups: bool | None = None
    show_archived: bool | None = None
    group_header: str | None = None


class TeamDisplayDefaults(BaseModel):
    """What a team's issue list, board and projects page show to a member who has not changed them, one row per team.

    Each page keeps its own options because a team may want its list ungrouped
    and its board by status. `projects_display` is the projects arrangement, as
    the plain strings a person's own arrangement is kept in. `None` for a page
    means its built-in default, or for projects the workspace default.
    """

    workspace_id: str
    config_key: str
    team_id: str
    kind: str = DISPLAY_DEFAULTS
    list_display: DisplayOptions | None = None
    board_display: DisplayOptions | None = None
    projects_display: dict[str, str] | None = None
    insights_display: dict[str, str] | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None


class WorkspaceDisplayDefaults(BaseModel):
    """What the projects page shows to a member who has not arranged it and whose team set no default.

    One row per workspace. `None` means the built-in arrangement.
    """

    workspace_id: str
    config_key: str = WORKSPACE_DISPLAY_DEFAULTS_KEY
    kind: str = DISPLAY_DEFAULTS
    projects_display: dict[str, str] | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None


def default_team_display_defaults(workspace_id: str, team_id: str) -> TeamDisplayDefaults:
    """The display defaults a team that never saved them reads as: every page on its built-in default."""
    return TeamDisplayDefaults(workspace_id=workspace_id, config_key=display_defaults_key(team_id), team_id=team_id)


TriageAction = Literal["notify", "assign"]
"""What triage responsibility does when an issue enters a team's inbox."""

MAX_TRIAGE_RESPONSIBLE = 25
"""The most members one team may put on triage duty."""


MAX_TRIAGE_RULES = 50
"""The most triage rules one team may keep."""

TriageRuleSource = Literal["web", "form", "mcp", "cli", "api", "github", "system"]
"""Where an issue that entered triage came from, as a triage rule filters on it."""


class TriageRuleFilter(BaseModel):
    """What an issue entering triage must match for a rule to apply; every set field must hold.

    A list matches when the issue has any of its values, and `text` matches a
    case-insensitive substring of the title or description. An empty filter
    matches every issue.
    """

    label_ids: list[str] = Field(default_factory=list)
    priorities: list[str] = Field(default_factory=list)
    creator_ids: list[str] = Field(default_factory=list)
    sources: list[TriageRuleSource] = Field(default_factory=list)
    text: str | None = None


class TriageRuleActions(BaseModel):
    """What a matching rule does to the issue; `team_id` moves it to another team."""

    add_label_ids: list[str] = Field(default_factory=list)
    priority: str | None = None
    assignee_id: str | None = None
    project_id: str | None = None
    team_id: str | None = None


class TriageRule(BaseModel):
    """One ordered triage rule: a filter, the actions it takes and whether later rules still run."""

    rule_id: str
    name: str
    enabled: bool = True
    continue_after: bool = False
    filter: TriageRuleFilter = Field(default_factory=TriageRuleFilter)
    actions: TriageRuleActions = Field(default_factory=TriageRuleActions)


class TriageSettings(BaseModel):
    """A team's triage inbox: its switch, who is on duty for it and what accepting needs.

    Off until a team turns it on, so a team that never saved the row behaves as
    it always has. `responsible_user_ids` are notified, or one of them assigned,
    each time an issue enters the inbox, `require_priority` holds an accept
    until the issue has a priority, and `rules` run in order on every issue that
    enters it.
    """

    workspace_id: str
    config_key: str
    team_id: str
    kind: str = TRIAGE_SETTINGS
    enabled: bool = False
    responsible_user_ids: list[str] = Field(default_factory=list)
    responsibility_action: TriageAction = "notify"
    require_priority: bool = False
    rules: list[TriageRule] = Field(default_factory=list)
    updated_at: datetime | None = None


def default_triage_settings(workspace_id: str, team_id: str) -> TriageSettings:
    """The triage setting a team that never chose one reads as."""
    return TriageSettings(workspace_id=workspace_id, config_key=triage_settings_key(team_id), team_id=team_id)


class ArchiveTarget(BaseModel):
    """One team the archive sweep visits: its finished statuses and its period."""

    workspace_id: str
    team_id: str
    status_ids: list[str] = Field(default_factory=list)
    period_months: int = DEFAULT_ARCHIVE_PERIOD_MONTHS


def _stored(item: dict[str, Any]) -> dict[str, Any]:
    """A status or label item without its read-time fields, and without a team on a workspace row."""
    for name in EFFECTIVE_FIELDS:
        item.pop(name, None)
    if str(item.get("config_key", "")).startswith("workspace#") or not item.get("team_id"):
        item.pop("team_id", None)
    return item


def as_status_item(status: Status) -> dict[str, Any]:
    """A status as a stored item, leaving out an unset color, icon or import batch rather than storing null."""
    item = _stored(as_item(status))
    for name in (*STATUS_APPEARANCE_FIELDS, "import_batch_id"):
        if item.get(name) is None:
            item.pop(name, None)
    return item


LABEL_GROUP_FIELDS: tuple[str, ...] = ("is_group", "allow_multiple", "parent_id", "description")
"""The label fields left off a row when unset, so a plain label stores what it always did."""


def as_label_item(label: Label) -> dict[str, Any]:
    """A label as a stored item, leaving out false group flags and an unset `parent_id` or `description`."""
    item = _stored(as_item(label))
    for name in LABEL_GROUP_FIELDS:
        if not item.get(name):
            item.pop(name, None)
    return item


def _hide_children_of_hidden_groups(rows: list[Label]) -> list[Label]:
    """The labels with every child of a hidden group read as hidden too."""
    hidden_groups = {row.label_id for row in rows if row.is_group and row.hidden}
    if not hidden_groups:
        return rows
    return [
        row.model_copy(update={"hidden": True}) if row.parent_id in hidden_groups and not row.hidden else row
        for row in rows
    ]


def _override_item(override: Override) -> dict[str, Any]:
    """An override as a stored item, leaving out an unset name or description."""
    item = as_item(override)
    for name in ("name", "description"):
        if item.get(name) is None:
            item.pop(name, None)
    if not item.get("shown"):
        item.pop("shown", None)
    return item


def _inherit(row: Any, team_id: str, override: Override | None, scope: str = WORKSPACE_SCOPE) -> Any:
    """An inherited status or label as one team sees it, with the team's override applied."""
    update: dict[str, Any] = {"team_id": team_id, "scope": scope}
    if override is not None:
        update["hidden"] = override.hidden
        if override.name:
            update["inherited_name"] = row.name
            update["name"] = override.name
        if override.description and isinstance(row, Status):
            update["inherited_description"] = row.description or ""
            update["description"] = override.description
    return row.model_copy(update=update)


def _layered(parent: Override | None, own: Override | None) -> Override | None:
    """A parent's override of a workspace row with a sub-team's own on top.

    What the parent hides stays hidden in the sub-team unless the sub-team
    shows it, and the sub-team's rename and description win over the parent's.
    """
    if parent is None or own is None:
        return own or parent
    hidden = own.hidden or (parent.hidden and not own.shown)
    return own.model_copy(
        update={
            "hidden": hidden,
            "name": own.name or parent.name,
            "description": own.description or parent.description,
        }
    )


def effective_statuses(
    team_id: str,
    own: list[Status],
    from_parent: list[Status],
    inherited: list[Status],
    overrides: Mapping[str, Override],
    through: Mapping[str, Override],
) -> list[Status]:
    """One team's effective statuses from its rows, hidden ones included and last.

    Args:
        team_id: The team the set is resolved for.
        own: The team's own statuses.
        from_parent: The parent team's own statuses, empty for a top-level team.
        inherited: The workspace statuses.
        overrides: The team's own status overrides, by target id.
        through: The parent team's status overrides, by target id.

    Returns:
        The statuses in board order.
    """
    rows = list(own)
    rows.extend(_inherit(row, team_id, overrides.get(row.status_id), PARENT_SCOPE) for row in from_parent)
    rows.extend(
        _inherit(row, team_id, _layered(through.get(row.status_id), overrides.get(row.status_id))) for row in inherited
    )
    return sorted(rows, key=status_order)


def effective_labels(
    team_id: str,
    own: list[Label],
    from_parent: list[Label],
    inherited: list[Label],
    overrides: Mapping[str, Override],
    through: Mapping[str, Override],
) -> list[Label]:
    """One team's effective labels from its rows, hidden ones included and last.

    Args:
        team_id: The team the set is resolved for.
        own: The team's own labels.
        from_parent: The parent team's own labels, empty for a top-level team.
        inherited: The workspace labels.
        overrides: The team's own label overrides, by target id.
        through: The parent team's label overrides, by target id.

    Returns:
        The labels in name order, each child of a hidden group hidden with it.
    """
    rows = list(own)
    rows.extend(_inherit(row, team_id, overrides.get(row.label_id), PARENT_SCOPE) for row in from_parent)
    rows.extend(
        _inherit(row, team_id, _layered(through.get(row.label_id), overrides.get(row.label_id))) for row in inherited
    )
    return sorted(_hide_children_of_hidden_groups(rows), key=label_order)


class TeamWorkflow(BaseModel):
    """One team's effective statuses and labels, hidden ones included."""

    statuses: list[Status]
    labels: list[Label]


class WorkspaceWorkflows(BaseModel):
    """Several teams' effective statuses and labels beside the workspace's own, from one resolution.

    `workspace` is what a team with no rows of its own and no parent resolves to:
    every workspace status and label as an inheriting team sees it, untouched by
    any override.
    """

    workspace: TeamWorkflow
    teams: dict[str, TeamWorkflow]


@dataclass
class _WorkflowRows:
    """One team's stored workflow rows, grouped out of a workspace read."""

    parent_id: str | None = None
    statuses: list[Status] = field(default_factory=list[Status])
    labels: list[Label] = field(default_factory=list[Label])
    overrides: dict[str, dict[str, Override]] = field(
        default_factory=lambda: {"status": dict[str, Override](), "label": dict[str, Override]()}
    )


def _resolve_workflow(
    team_id: str,
    teams: Mapping[str, _WorkflowRows],
    workspace_statuses: list[Status],
    workspace_labels: list[Label],
    *,
    changed_only: bool,
) -> TeamWorkflow:
    """One team's effective statuses and labels out of a workspace read.

    With `changed_only`, the workspace rows left out are the ones no override of
    the team or its parent names and whose label group none names either, which
    therefore read exactly as the workspace's own.

    Args:
        team_id: The team to resolve.
        teams: Every team's stored rows, by team id.
        workspace_statuses: The workspace statuses.
        workspace_labels: The workspace labels.
        changed_only: Whether to leave out the workspace rows the team reads unchanged.

    Returns:
        The team's rows in the order its lists read.
    """
    own = teams.get(team_id, _WorkflowRows())
    parent = teams.get(own.parent_id, _WorkflowRows()) if own.parent_id else _WorkflowRows()
    if changed_only:
        named = own.overrides["status"].keys() | parent.overrides["status"].keys()
        workspace_statuses = [row for row in workspace_statuses if row.status_id in named]
        named = own.overrides["label"].keys() | parent.overrides["label"].keys()
        workspace_labels = [row for row in workspace_labels if row.label_id in named or row.parent_id in named]
    return TeamWorkflow(
        statuses=effective_statuses(
            team_id,
            own.statuses,
            parent.statuses,
            workspace_statuses,
            own.overrides["status"],
            parent.overrides["status"],
        ),
        labels=effective_labels(
            team_id,
            own.labels,
            parent.labels,
            workspace_labels,
            own.overrides["label"],
            parent.overrides["label"],
        ),
    )


def _group_workflow_rows(items: Iterable[Mapping[str, Any]]) -> dict[str, _WorkflowRows]:
    """The `team#` rows grouped by team, each told apart by the kind its sort key names."""
    teams: dict[str, _WorkflowRows] = {}
    for item in items:
        parts = str(item["config_key"]).split("#", 3)
        if len(parts) < 3:
            continue
        team = teams.setdefault(parts[1], _WorkflowRows())
        kind = parts[2]
        if kind == "status" and len(parts) == 4:
            team.statuses.append(Status.model_validate(dict(item)))
        elif kind == "label" and len(parts) == 4:
            team.labels.append(Label.model_validate(dict(item)))
        elif kind == "override" and len(parts) == 4:
            override = Override.model_validate(dict(item))
            team.overrides.setdefault(override.target, {})[override.target_id] = override
        elif kind == "parent" and len(parts) == 3 and item.get("parent_team_id"):
            team.parent_id = str(item["parent_team_id"])
    return teams


def status_order(row: Status) -> tuple[bool, int, str]:
    """A status's place in a team's list: visible first, then by position."""
    return (row.hidden, row.position, row.status_id)


def label_order(row: Label) -> tuple[bool, str, str]:
    """A label's place in a team's list: visible first, then by name."""
    return (row.hidden, row.name.lower(), row.label_id)


STATUS_APPEARANCE_FIELDS: tuple[str, ...] = ("color", "icon", "description")
"""The status fields a patch may clear, which are removed from the row rather than nulled."""


STANDUP_SETTINGS = "standup_settings"
"""The `kind` of a team's standup digest settings row."""

STANDUP_NOTE = "standup_note"
"""The `kind` of one member's standup note row."""

StandupCadence = Literal["off", "daily", "weekly"]

STANDUP_CADENCES: tuple[str, ...] = ("off", "daily", "weekly")

DEFAULT_STANDUP_SEND_TIME = "09:00"

DEFAULT_STANDUP_TIMEZONE = "UTC"

DEFAULT_STANDUP_WEEKDAY = 0


def standup_prefix(team_id: str) -> str:
    """The sort key prefix every standup row of one team shares."""
    return f"team#{team_id}#standup#"


def standup_settings_key(team_id: str) -> str:
    """The sort key of one team's standup digest settings row."""
    return f"{standup_prefix(team_id)}settings"


def standup_note_prefix(team_id: str, date: str) -> str:
    """The sort key prefix of one team's standup notes for one digest date."""
    return f"{standup_prefix(team_id)}note#{date}#"


def standup_note_key(team_id: str, date: str, user_id: str) -> str:
    """The sort key of one member's standup note for one digest date."""
    return f"{standup_note_prefix(team_id, date)}{user_id}"


class StandupSettings(BaseModel):
    """When a team's standup digest is cut, one row per team.

    `send_time` is a local `HH:MM` in `timezone`, which is also where each
    digest window starts and ends. `weekday` is the day a weekly digest goes
    out, Monday as 0. A team that never saved settings reads as the defaults
    with the digest off; the page still renders any day on demand.
    """

    workspace_id: str
    config_key: str
    team_id: str
    kind: str = STANDUP_SETTINGS
    cadence: str = "off"
    send_time: str = DEFAULT_STANDUP_SEND_TIME
    timezone: str = DEFAULT_STANDUP_TIMEZONE
    weekday: int = DEFAULT_STANDUP_WEEKDAY
    updated_at: datetime | None = None


def default_standup_settings(
    workspace_id: str, team_id: str, timezone: str = DEFAULT_STANDUP_TIMEZONE
) -> StandupSettings:
    """The standup settings a team that never configured them reads as.

    `timezone` is the team's own timezone, so an unconfigured digest lands on
    the team's local clock rather than UTC.
    """
    return StandupSettings(
        workspace_id=workspace_id, config_key=standup_settings_key(team_id), team_id=team_id, timezone=timezone
    )


class StandupNote(BaseModel):
    """One member's free text note for one team's digest of one date."""

    workspace_id: str
    config_key: str
    team_id: str
    kind: str = STANDUP_NOTE
    date: str
    user_id: str
    body: str
    updated_at: datetime = Field(default_factory=utc_now)


class StandupRows:
    """The standup reads and writes of `TeamConfigRepository`, kept in one place."""

    _repository: Repository

    def get_standup_settings(self, workspace_id: str, team_id: str) -> StandupSettings | None:
        """One team's stored standup settings, or `None` when it never saved any."""
        if not workspace_id or not team_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": standup_settings_key(team_id)})
        return StandupSettings.model_validate(dict(item)) if item is not None else None

    def put_standup_settings(self, settings: StandupSettings) -> StandupSettings:
        """Store one team's standup settings whole, stamped with the time of the write."""
        stored = settings.model_copy(update={"updated_at": utc_now()})
        self._repository.put(as_item(stored))
        return stored

    def list_standup_notes(self, workspace_id: str, team_id: str, date: str, *, limit: int = 500) -> list[StandupNote]:
        """Every member's note for one team's digest of one date."""
        if not workspace_id or not team_id or not date:
            return []
        items = self._repository.iter_query(
            Key("workspace_id").eq(workspace_id) & Key("config_key").begins_with(standup_note_prefix(team_id, date)),
            max_items=limit,
        )
        return [StandupNote.model_validate(dict(item)) for item in items]

    def put_standup_note(self, workspace_id: str, team_id: str, date: str, user_id: str, body: str) -> StandupNote:
        """Store one member's note for one digest date, replacing any earlier one."""
        note = StandupNote(
            workspace_id=workspace_id,
            config_key=standup_note_key(team_id, date, user_id),
            team_id=team_id,
            date=date,
            user_id=user_id,
            body=body,
        )
        self._repository.put(as_item(note))
        return note

    def delete_standup_note(self, workspace_id: str, team_id: str, date: str, user_id: str) -> bool:
        """Remove one member's note for one digest date, reporting whether one was there."""
        key = {"workspace_id": workspace_id, "config_key": standup_note_key(team_id, date, user_id)}
        if self._repository.get(key) is None:
            return False
        self._repository.delete(key)
        return True


class TeamConfigRepository(StandupRows, TemplateRows, RecurringRows, OncallRows, EscalationRows, AlertIntegrationRows):
    """Reads and writes `team_config` rows, every method workspace first."""

    def __init__(self, repository: Repository | None = None) -> None:
        """Take an injected package repository, or build this table's own."""
        self._repository = build_repository(TEAM_CONFIG, repository)

    def delete_workspace_rows(self, workspace_id: str) -> int:
        """Delete every row this table holds for one workspace, for the workspace purge."""
        return delete_partition(self._repository, TEAM_CONFIG, workspace_id)

    def get_parent_id(self, workspace_id: str, team_id: str) -> str | None:
        """The parent team one sub-team inherits from, or `None` for a top-level team."""
        if not workspace_id or not team_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": parent_key(team_id)})
        return str(item["parent_team_id"]) if item is not None and item.get("parent_team_id") else None

    def parent_action(self, workspace_id: str, team_id: str, parent_team_id: str | None) -> dict[str, Any]:
        """A transaction Put of one team's parent pointer, or its Delete when `parent_team_id` is `None`."""
        key = {"workspace_id": workspace_id, "config_key": parent_key(team_id)}
        if parent_team_id is None:
            return self._repository.delete_action(key)
        return self._repository.put_action(
            {**key, "team_id": team_id, "kind": TEAM_PARENT, "parent_team_id": parent_team_id}
        )

    def get_status(self, workspace_id: str, team_id: str, status_id: str) -> Status | None:
        """One status as a team sees it, its own or an inherited one, hidden included, or `None`."""
        if not workspace_id or not team_id or not status_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": status_key(team_id, status_id)})
        if item is not None:
            return Status.model_validate(dict(item))
        parent_id = self.get_parent_id(workspace_id, team_id)
        if parent_id is not None:
            item = self._repository.get({"workspace_id": workspace_id, "config_key": status_key(parent_id, status_id)})
            if item is not None:
                override = self.get_override(workspace_id, team_id, "status", status_id)
                return _inherit(Status.model_validate(dict(item)), team_id, override, PARENT_SCOPE)
        inherited = self.get_workspace_status(workspace_id, status_id)
        if inherited is None:
            return None
        override = self._override_through(workspace_id, team_id, parent_id, "status", status_id)
        return _inherit(inherited, team_id, override)

    def _override_through(
        self, workspace_id: str, team_id: str, parent_id: str | None, target: str, target_id: str
    ) -> Override | None:
        """The override a team applies to one workspace row, its parent's layered under its own."""
        own = self.get_override(workspace_id, team_id, target, target_id)
        if parent_id is None:
            return own
        return _layered(self.get_override(workspace_id, parent_id, target, target_id), own)

    def get_label(self, workspace_id: str, team_id: str, label_id: str) -> Label | None:
        """One label as a team sees it, its own or an inherited one, hidden included, or `None`."""
        if not workspace_id or not team_id or not label_id:
            return None
        found = self._own_or_inherited_label(workspace_id, team_id, label_id)
        if found is None or found.hidden or not found.parent_id:
            return found
        group = self._own_or_inherited_label(workspace_id, team_id, found.parent_id)
        return found.model_copy(update={"hidden": True}) if group is not None and group.hidden else found

    def _own_or_inherited_label(self, workspace_id: str, team_id: str, label_id: str) -> Label | None:
        """One label of a team or one it inherits with the team's override, without its group's hiding."""
        item = self._repository.get({"workspace_id": workspace_id, "config_key": label_key(team_id, label_id)})
        if item is not None:
            return Label.model_validate(dict(item))
        parent_id = self.get_parent_id(workspace_id, team_id)
        if parent_id is not None:
            item = self._repository.get({"workspace_id": workspace_id, "config_key": label_key(parent_id, label_id)})
            if item is not None:
                override = self.get_override(workspace_id, team_id, "label", label_id)
                return _inherit(Label.model_validate(dict(item)), team_id, override, PARENT_SCOPE)
        inherited = self.get_workspace_label(workspace_id, label_id)
        if inherited is None:
            return None
        override = self._override_through(workspace_id, team_id, parent_id, "label", label_id)
        return _inherit(inherited, team_id, override)

    def get_workspace_status(self, workspace_id: str, status_id: str) -> Status | None:
        """One workspace status as stored, or `None`."""
        if not workspace_id or not status_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": workspace_status_key(status_id)})
        return Status.model_validate({**item, "scope": WORKSPACE_SCOPE}) if item is not None else None

    def get_workspace_label(self, workspace_id: str, label_id: str) -> Label | None:
        """One workspace label as stored, or `None`."""
        if not workspace_id or not label_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": workspace_label_key(label_id)})
        return Label.model_validate({**item, "scope": WORKSPACE_SCOPE}) if item is not None else None

    def list_workspace_statuses(self, workspace_id: str, *, limit: int = 200) -> list[Status]:
        """Every workspace status, by position."""
        items = self._query(workspace_id, WORKSPACE_STATUS_PREFIX, limit)
        rows = [Status.model_validate({**item, "scope": WORKSPACE_SCOPE}) for item in items]
        return sorted(rows, key=status_order)

    def list_workspace_labels(self, workspace_id: str, *, limit: int = 200) -> list[Label]:
        """Every workspace label, by name."""
        items = self._query(workspace_id, WORKSPACE_LABEL_PREFIX, limit)
        rows = [Label.model_validate({**item, "scope": WORKSPACE_SCOPE}) for item in items]
        return sorted(rows, key=label_order)

    def get_override(self, workspace_id: str, team_id: str, target: str, target_id: str) -> Override | None:
        """One team's override of one workspace status or label, or `None`."""
        if not workspace_id or not team_id or not target_id:
            return None
        item = self._repository.get(
            {"workspace_id": workspace_id, "config_key": override_key(team_id, target, target_id)}
        )
        return Override.model_validate(dict(item)) if item is not None else None

    def list_overrides(self, workspace_id: str, team_id: str, target: str, *, limit: int = 500) -> list[Override]:
        """Every override one team holds of one target kind."""
        items = self._query(workspace_id, override_prefix(team_id, target), limit)
        return [Override.model_validate(dict(item)) for item in items]

    def put_override(self, override: Override) -> Override:
        """Store one override whole, stamped with the time of the write."""
        stored = override.model_copy(update={"updated_at": utc_now()})
        self._repository.put(_override_item(stored))
        return stored

    def delete_override(self, workspace_id: str, team_id: str, target: str, target_id: str) -> bool:
        """Remove one override, reporting whether one was there."""
        if self.get_override(workspace_id, team_id, target, target_id) is None:
            return False
        self._repository.delete({"workspace_id": workspace_id, "config_key": override_key(team_id, target, target_id)})
        return True

    def delete_overrides_of(self, workspace_id: str, team_ids: Iterable[str], target: str, target_id: str) -> int:
        """Remove every named team's override of one workspace status or label."""
        keys = [
            {"workspace_id": workspace_id, "config_key": override_key(team_id, target, target_id)}
            for team_id in dict.fromkeys(team_ids)
        ]
        return self._repository.delete_many(keys) if keys else 0

    def create_status(self, status: Status) -> Status:
        """Store one status, raising `ConditionFailed` on a key collision."""
        self._create(status.workspace_id, status.config_key, as_status_item(status))
        return status

    def create_label(self, label: Label) -> Label:
        """Store one label, raising `ConditionFailed` on a key collision."""
        self._create(label.workspace_id, label.config_key, as_label_item(label))
        return label

    def _create(self, workspace_id: str, config_key: str, item: dict[str, Any]) -> None:
        """Write one config row only when the sort key is free."""
        self._repository.put(item, condition=Attr("config_key").not_exists())

    def default_statuses(
        self, workspace_id: str, team_id: str, *, categories: Iterable[str] = STATUS_CATEGORIES
    ) -> list[Status]:
        """The default status set for a new team, limited to `categories`, built but not written.

        Separated from writing them so the same rows can go into a transaction
        with the team row rather than following it as a second write.
        """
        wanted = set(categories)
        statuses: list[Status] = []
        for name, category, position in DEFAULT_STATUSES:
            if category not in wanted:
                continue
            status_id = new_config_id()
            statuses.append(
                Status(
                    workspace_id=workspace_id,
                    config_key=status_key(team_id, status_id),
                    team_id=team_id,
                    status_id=status_id,
                    name=name,
                    category=category,
                    position=position,
                )
            )
        return statuses

    def default_workspace_statuses(
        self, workspace_id: str, *, categories: Iterable[str] = STATUS_CATEGORIES
    ) -> list[Status]:
        """The default workspace status set, limited to `categories`, built but not written."""
        wanted = set(categories)
        statuses: list[Status] = []
        for name, category, position in DEFAULT_STATUSES:
            if category not in wanted:
                continue
            status_id = new_config_id()
            statuses.append(
                Status(
                    workspace_id=workspace_id,
                    config_key=workspace_status_key(status_id),
                    status_id=status_id,
                    name=name,
                    category=category,
                    position=position,
                    scope=WORKSPACE_SCOPE,
                )
            )
        return statuses

    def create_status_action(self, status: Status) -> dict[str, Any]:
        """A transaction Put for one status, holding the same key-free condition."""
        return self._repository.put_action(as_status_item(status), condition=Attr("config_key").not_exists())

    def put_copied_rows(
        self,
        *,
        statuses: Sequence[Status],
        labels: Sequence[Label],
        overrides: Sequence[Override],
        transitions: Sequence[Transition],
        templates: Sequence[BaseModel],
    ) -> None:
        """Write the rows a team create copies from another team, in batches, before the team row exists."""
        items = [
            *(as_status_item(row) for row in statuses),
            *(as_label_item(row) for row in labels),
            *(_override_item(row) for row in overrides),
            *(as_item(row) for row in transitions),
            *(as_item(row) for row in templates),
        ]
        if items:
            self._repository.put_many(items)

    def copied_settings_action(self, row: BaseModel) -> dict[str, Any]:
        """A transaction Put of one settings row a team create copies from another team, stamped now."""
        return self._repository.put_action(as_item(row.model_copy(update={"updated_at": utc_now()})))

    def seed_statuses(self, workspace_id: str, team_id: str) -> list[Status]:
        """Write the default status set for a new team, in contract order."""
        return [self.create_status(status) for status in self.default_statuses(workspace_id, team_id)]

    def list_statuses(
        self, workspace_id: str, team_id: str, *, include_hidden: bool = True, limit: int = 200
    ) -> list[Status]:
        """A team's effective statuses: its own plus the inherited ones with its overrides applied.

        Hidden statuses come last, so a pick of the first status of a category
        lands on a visible one, and are left out when `include_hidden` is false.
        """
        own = [Status.model_validate(dict(item)) for item in self._query(workspace_id, status_prefix(team_id), limit)]
        parent_id = self.get_parent_id(workspace_id, team_id)
        from_parent = self._query(workspace_id, status_prefix(parent_id), limit) if parent_id else []
        inherited = self._query(workspace_id, WORKSPACE_STATUS_PREFIX, limit) if team_id else []
        overrides, through = self._overrides_for(workspace_id, team_id, parent_id, "status", bool(inherited))
        rows = effective_statuses(
            team_id,
            own,
            [Status.model_validate(dict(item)) for item in from_parent],
            [Status.model_validate(dict(item)) for item in inherited],
            overrides,
            through,
        )
        return [row for row in rows if include_hidden or not row.hidden]

    def list_labels(
        self, workspace_id: str, team_id: str, *, include_hidden: bool = True, limit: int = 200
    ) -> list[Label]:
        """A team's effective labels: its own plus the inherited ones with its overrides applied, by name."""
        own = [Label.model_validate(dict(item)) for item in self._query(workspace_id, label_prefix(team_id), limit)]
        parent_id = self.get_parent_id(workspace_id, team_id)
        from_parent = self._query(workspace_id, label_prefix(parent_id), limit) if parent_id else []
        inherited = self._query(workspace_id, WORKSPACE_LABEL_PREFIX, limit) if team_id else []
        overrides, through = self._overrides_for(workspace_id, team_id, parent_id, "label", bool(inherited))
        rows = effective_labels(
            team_id,
            own,
            [Label.model_validate(dict(item)) for item in from_parent],
            [Label.model_validate(dict(item)) for item in inherited],
            overrides,
            through,
        )
        return [row for row in rows if include_hidden or not row.hidden]

    def list_status_categories(self, workspace_id: str, team_ids: Sequence[str]) -> dict[str, dict[str, str]]:
        """Several teams' status id to category maps, hidden statuses included, from two workspace queries.

        An override never changes a category, so a team's map is the workspace
        statuses, its parent's and its own, with nothing to resolve.

        Args:
            workspace_id: The workspace the teams belong to.
            team_ids: The teams to answer. A team with no rows answers the
                workspace statuses alone.

        Returns:
            Each named team's status ids mapped to their categories, by team id.
        """
        if not workspace_id or not team_ids:
            return {}
        team_items, workspace_items = gather_reads(
            [
                partial(self._query_team_rows, workspace_id, Attr("status_id").exists() | Attr("kind").eq(TEAM_PARENT)),
                partial(self._query, workspace_id, WORKSPACE_STATUS_PREFIX, 200),
            ]
        )
        teams = _group_workflow_rows(team_items)
        shared = {str(item["status_id"]): str(item["category"]) for item in workspace_items}
        categories: dict[str, dict[str, str]] = {}
        for team_id in dict.fromkeys(team_ids):
            own = teams.get(team_id, _WorkflowRows())
            parent = teams.get(own.parent_id, _WorkflowRows()) if own.parent_id else _WorkflowRows()
            categories[team_id] = shared | {row.status_id: row.category for row in (*parent.statuses, *own.statuses)}
        return categories

    def list_workspace_workflows(
        self, workspace_id: str, team_ids: Sequence[str], *, changed_only: bool = False
    ) -> WorkspaceWorkflows:
        """Several teams' effective statuses and labels and the workspace's own, from three workspace queries.

        Every team's rows share the workspace partition, so one query under the
        `team#` prefix reads them all at once, with the workspace statuses and
        labels read beside it. The read count therefore stays the same however
        many teams are named, where `list_statuses` and `list_labels` would cost
        several queries for each. The `team#` query keeps only the rows that can
        be a status, label, override or parent pointer, and the sort key decides
        which each one is, because other rows such as templates carry some of the
        same attributes.

        Args:
            workspace_id: The workspace the teams belong to.
            team_ids: The teams to resolve. A team with no rows resolves to the
                workspace statuses and labels alone.
            changed_only: Whether to leave out of each team the workspace rows it
                reads exactly as the workspace does. Resolving those costs teams
                times workspace rows, which a caller that answers only the
                differences has no use for.

        Returns:
            The workspace's statuses and labels as a team that overrides none of
            them sees them, and each named team's `TeamWorkflow`, keyed by team
            id, in the order each list would read through `list_statuses` and
            `list_labels`. Both are empty when no team is named.
        """
        if not workspace_id or not team_ids:
            return WorkspaceWorkflows(workspace=TeamWorkflow(statuses=[], labels=[]), teams={})
        team_items, workspace_statuses, workspace_labels = gather_reads(
            [
                partial(self._query_workflow_rows, workspace_id),
                partial(self._query, workspace_id, WORKSPACE_STATUS_PREFIX, 200),
                partial(self._query, workspace_id, WORKSPACE_LABEL_PREFIX, 200),
            ]
        )
        teams = _group_workflow_rows(team_items)
        statuses = [Status.model_validate(dict(item)) for item in workspace_statuses]
        labels = [Label.model_validate(dict(item)) for item in workspace_labels]
        return WorkspaceWorkflows(
            workspace=_resolve_workflow("", {}, statuses, labels, changed_only=False),
            teams={
                team_id: _resolve_workflow(team_id, teams, statuses, labels, changed_only=changed_only)
                for team_id in dict.fromkeys(team_ids)
            },
        )

    def _query_workflow_rows(self, workspace_id: str) -> list[Mapping[str, Any]]:
        """Every row under the `team#` prefix that could be a status, label, override or parent pointer."""
        return self._query_team_rows(
            workspace_id,
            Attr("status_id").exists()
            | Attr("label_id").exists()
            | Attr("target_id").exists()
            | Attr("kind").eq(TEAM_PARENT),
        )

    def _query_team_rows(self, workspace_id: str, condition: ConditionBase) -> list[Mapping[str, Any]]:
        """Every row under the `team#` prefix that meets a filter condition."""
        return list(
            self._repository.iter_query(
                Key("workspace_id").eq(workspace_id) & Key("config_key").begins_with(TEAM_KEY_PREFIX),
                filter_expression=condition,
                page_size=None,
            )
        )

    def _overrides_for(
        self, workspace_id: str, team_id: str, parent_id: str | None, target: str, any_inherited: bool
    ) -> tuple[dict[str, Override], dict[str, Override]]:
        """A team's own overrides of one target kind, and its parent's, keyed by target id.

        The parent's are read only when there are workspace rows they could apply to.
        """
        if not team_id:
            return {}, {}
        own = {row.target_id: row for row in self.list_overrides(workspace_id, team_id, target)}
        if parent_id is None or not any_inherited:
            return own, {}
        return own, {row.target_id: row for row in self.list_overrides(workspace_id, parent_id, target)}

    def _query(self, workspace_id: str, prefix: str, limit: int) -> list[Mapping[str, Any]]:
        """Every config row of one team under a sort key prefix."""
        if not workspace_id or not prefix:
            return []
        return list(
            self._repository.iter_query(
                Key("workspace_id").eq(workspace_id) & Key("config_key").begins_with(prefix),
                max_items=limit,
            )
        )

    def update_status(
        self, workspace_id: str, team_id: str, status_id: str, *, clear: Sequence[str] = (), **attributes: Any
    ) -> Status | None:
        """Apply `attributes` to one team status and remove the `clear` ones, or `None` when it does not exist."""
        item = self._patch(workspace_id, status_key(team_id, status_id), attributes, clear, Attr("team_id").exists())
        return Status.model_validate(dict(item)) if item is not None else None

    def update_workspace_status(
        self, workspace_id: str, status_id: str, *, clear: Sequence[str] = (), **attributes: Any
    ) -> Status | None:
        """Apply `attributes` to one workspace status and remove the `clear` ones, or `None` when it does not exist."""
        item = self._patch(workspace_id, workspace_status_key(status_id), attributes, clear, Attr("status_id").exists())
        return Status.model_validate({**item, "scope": WORKSPACE_SCOPE}) if item is not None else None

    def _patch(
        self,
        workspace_id: str,
        config_key: str,
        attributes: Mapping[str, Any],
        clear: Sequence[str],
        condition: Any,
    ) -> Mapping[str, Any] | None:
        """Set and remove attributes of one existing config row, or `None` when it does not exist."""
        if not clear:
            return self._update(workspace_id, config_key, attributes, condition)
        values = {name: value for name, value in attributes.items() if value is not None}
        names = {f"#set{index}": name for index, name in enumerate(values)}
        names.update({f"#rm{index}": name for index, name in enumerate(clear)})
        expression = "REMOVE " + ", ".join(f"#rm{index}" for index in range(len(clear)))
        if values:
            assignments = ", ".join(f"#set{index} = :set{index}" for index in range(len(values)))
            expression = f"SET {assignments} {expression}"
        try:
            return self._repository.update(
                {"workspace_id": workspace_id, "config_key": config_key},
                update_expression=expression,
                expression_values={f":set{index}": value for index, value in enumerate(values.values())} or None,
                expression_names=names,
                condition=condition,
                return_values="ALL_NEW",
            )
        except ConditionFailed:
            return None

    def update_label(
        self, workspace_id: str, team_id: str, label_id: str, *, clear: Sequence[str] = (), **attributes: Any
    ) -> Label | None:
        """Apply `attributes` to one team label and remove the `clear` ones, or `None` when it does not exist."""
        item = self._patch(workspace_id, label_key(team_id, label_id), attributes, clear, Attr("team_id").exists())
        return Label.model_validate(dict(item)) if item is not None else None

    def update_workspace_label(
        self, workspace_id: str, label_id: str, *, clear: Sequence[str] = (), **attributes: Any
    ) -> Label | None:
        """Apply `attributes` to one workspace label and remove the `clear` ones, or `None` when it does not exist."""
        item = self._patch(workspace_id, workspace_label_key(label_id), attributes, clear, Attr("label_id").exists())
        return Label.model_validate({**item, "scope": WORKSPACE_SCOPE}) if item is not None else None

    def _update(
        self, workspace_id: str, config_key: str, attributes: Mapping[str, Any], condition: Any = None
    ) -> Mapping[str, Any] | None:
        """Apply attributes to one config row, or read it back when none were given."""
        values = {name: value for name, value in attributes.items() if value is not None}
        key = {"workspace_id": workspace_id, "config_key": config_key}
        if not values:
            return self._repository.get(key)
        try:
            return self._repository.set_attributes(
                key, values, condition=condition if condition is not None else Attr("team_id").exists()
            )
        except ConditionFailed:
            return None

    def delete_status(self, workspace_id: str, team_id: str, status_id: str) -> bool:
        """Remove one team status, reporting whether one was there."""
        key = {"workspace_id": workspace_id, "config_key": status_key(team_id, status_id)}
        if self._repository.get(key) is None:
            return False
        self._repository.delete(key)
        return True

    def delete_label(self, workspace_id: str, team_id: str, label_id: str) -> bool:
        """Remove one team label, reporting whether one was there."""
        key = {"workspace_id": workspace_id, "config_key": label_key(team_id, label_id)}
        if self._repository.get(key) is None:
            return False
        self._repository.delete(key)
        return True

    def delete_workspace_status(self, workspace_id: str, status_id: str) -> bool:
        """Remove one workspace status, reporting whether one was there."""
        if self.get_workspace_status(workspace_id, status_id) is None:
            return False
        self._repository.delete({"workspace_id": workspace_id, "config_key": workspace_status_key(status_id)})
        return True

    def delete_workspace_label(self, workspace_id: str, label_id: str) -> bool:
        """Remove one workspace label, reporting whether one was there."""
        if self.get_workspace_label(workspace_id, label_id) is None:
            return False
        self._repository.delete({"workspace_id": workspace_id, "config_key": workspace_label_key(label_id)})
        return True

    def get_label_merge(self, workspace_id: str, team_id: str | None, label_id: str) -> LabelMergeRecord | None:
        """The record of one label's merge, a team's or, with no team, the workspace's, or `None`."""
        if not workspace_id or not label_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": label_merge_key(team_id, label_id)})
        return LabelMergeRecord.model_validate(dict(item)) if item is not None else None

    def put_label_merge(self, record: LabelMergeRecord) -> LabelMergeRecord:
        """Store one label merge record whole, moving its `updated_at`."""
        stored = record.model_copy(update={"updated_at": utc_now()})
        item = as_item(stored)
        if not stored.team_id:
            item.pop("team_id", None)
        self._repository.put(item)
        return stored

    def get_transition(self, workspace_id: str, team_id: str, transition_id: str) -> Transition | None:
        """One transition rule of a team, or `None`."""
        if not workspace_id or not team_id or not transition_id:
            return None
        item = self._repository.get(
            {"workspace_id": workspace_id, "config_key": transition_key(team_id, transition_id)}
        )
        return Transition.model_validate(dict(item)) if item is not None else None

    def create_transition(self, transition: Transition) -> Transition:
        """Store one transition rule, raising `ConditionFailed` on a key collision."""
        self._create(transition.workspace_id, transition.config_key, as_item(transition))
        return transition

    def list_transitions(self, workspace_id: str, team_id: str, *, limit: int = 100) -> list[Transition]:
        """Every stored transition rule of one team, ordered by `position`.

        Empty means the team has never been configured, and the caller applies
        `DEFAULT_TRANSITIONS` instead. It deliberately does not fall back here: a
        repository that invented rows would make the CRUD routes unable to tell a
        configured team from an unconfigured one.
        """
        items = self._query(workspace_id, transition_prefix(team_id), limit)
        rows = [Transition.model_validate(dict(item)) for item in items]
        return sorted(rows, key=lambda row: (row.position, row.transition_id))

    def replace_transitions(self, workspace_id: str, team_id: str, rows: list[Transition]) -> list[Transition]:
        """Swap a team's whole rule set for `rows`, which may be empty to restore the defaults."""
        for existing in self.list_transitions(workspace_id, team_id):
            self._repository.delete({"workspace_id": workspace_id, "config_key": existing.config_key})
        return [self.create_transition(row) for row in rows]

    def update_transition(
        self, workspace_id: str, team_id: str, transition_id: str, **attributes: Any
    ) -> Transition | None:
        """Apply `attributes` to one transition rule, or `None` when it does not exist."""
        item = self._update(workspace_id, transition_key(team_id, transition_id), attributes)
        return Transition.model_validate(dict(item)) if item is not None else None

    def delete_transition(self, workspace_id: str, team_id: str, transition_id: str) -> bool:
        """Remove one transition rule, reporting whether one was there."""
        if self.get_transition(workspace_id, team_id, transition_id) is None:
            return False
        self._repository.delete({"workspace_id": workspace_id, "config_key": transition_key(team_id, transition_id)})
        return True

    def get_cycle_settings(self, workspace_id: str, team_id: str) -> CycleSettings | None:
        """One team's stored cycle settings, or `None` when it never saved any."""
        if not workspace_id or not team_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": cycle_settings_key(team_id)})
        return CycleSettings.model_validate(dict(item)) if item is not None else None

    def put_cycle_settings(self, settings: CycleSettings) -> CycleSettings:
        """Store one team's cycle settings whole, stamped with the time of the write.

        A whole-row put rather than a conditional create, because the row is one
        team's single settings document and the last save is the one that stands.
        """
        stored = settings.model_copy(update={"updated_at": utc_now()})
        self._repository.put(as_item(stored))
        return stored

    def iter_enabled_cycle_settings(self, *, page_size: int = 200) -> list[CycleSettings]:
        """Every team's cycle settings with automatic cycles on, across every workspace.

        A filtered scan: the scheduled cycle job has no workspace to start from,
        and this table holds a handful of rows per team, so a scan costs little
        more than an index would while needing none.
        """
        items = self._repository.iter_scan(
            filter_expression=Attr("kind").eq(CYCLE_SETTINGS) & Attr("enabled").eq(True),
            page_size=page_size,
        )
        found = [CycleSettings.model_validate(dict(item)) for item in items]
        return sorted(found, key=lambda row: (row.workspace_id, row.team_id))

    def get_archive_settings(self, workspace_id: str, team_id: str) -> ArchiveSettings | None:
        """One team's stored auto-archive setting, or `None` when it never saved one."""
        if not workspace_id or not team_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": archive_settings_key(team_id)})
        return ArchiveSettings.model_validate(dict(item)) if item is not None else None

    def put_archive_settings(self, settings: ArchiveSettings) -> ArchiveSettings:
        """Store one team's auto-archive setting whole, stamped with the time of the write."""
        stored = settings.model_copy(update={"updated_at": utc_now()})
        self._repository.put(as_item(stored))
        return stored

    def get_sla_settings(self, workspace_id: str, team_id: str) -> SlaSettings | None:
        """One team's stored SLA settings, or `None` when it never saved them."""
        if not workspace_id or not team_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": sla_settings_key(team_id)})
        return SlaSettings.model_validate(dict(item)) if item is not None else None

    def put_sla_settings(self, settings: SlaSettings) -> SlaSettings:
        """Store one team's SLA settings whole, stamped with the time of the write."""
        stored = settings.model_copy(update={"updated_at": utc_now()})
        self._repository.put(as_item(stored))
        return stored

    def get_auto_close_settings(self, workspace_id: str, team_id: str) -> AutoCloseSettings | None:
        """One team's stored auto-close setting, or `None` when it never saved one."""
        if not workspace_id or not team_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": auto_close_settings_key(team_id)})
        return AutoCloseSettings.model_validate(dict(item)) if item is not None else None

    def put_auto_close_settings(self, settings: AutoCloseSettings) -> AutoCloseSettings:
        """Store one team's auto-close setting whole, stamped with the time of the write."""
        stored = settings.model_copy(update={"updated_at": utc_now()})
        self._repository.put(as_item(stored))
        return stored

    def get_parent_auto_close_settings(self, workspace_id: str, team_id: str) -> ParentAutoCloseSettings | None:
        """One team's stored parent and sub-issue auto-close settings, or `None` when it never saved them."""
        if not workspace_id or not team_id:
            return None
        item = self._repository.get(
            {"workspace_id": workspace_id, "config_key": parent_auto_close_settings_key(team_id)}
        )
        return ParentAutoCloseSettings.model_validate(dict(item)) if item is not None else None

    def put_parent_auto_close_settings(self, settings: ParentAutoCloseSettings) -> ParentAutoCloseSettings:
        """Store one team's parent and sub-issue auto-close settings whole, stamped with the time of the write."""
        stored = settings.model_copy(update={"updated_at": utc_now()})
        self._repository.put(as_item(stored))
        return stored

    def get_display_defaults(self, workspace_id: str, team_id: str) -> TeamDisplayDefaults | None:
        """One team's stored display defaults, or `None` when it never saved any."""
        if not workspace_id or not team_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": display_defaults_key(team_id)})
        return TeamDisplayDefaults.model_validate(dict(item)) if item is not None else None

    def put_display_defaults(self, defaults: TeamDisplayDefaults) -> TeamDisplayDefaults:
        """Store one team's display defaults whole, stamped with the time of the write."""
        stored = defaults.model_copy(update={"updated_at": utc_now()})
        self._repository.put(as_item(stored))
        return stored

    def get_workspace_display_defaults(self, workspace_id: str) -> WorkspaceDisplayDefaults | None:
        """The workspace's stored display defaults, or `None` when no admin saved any."""
        if not workspace_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": WORKSPACE_DISPLAY_DEFAULTS_KEY})
        return WorkspaceDisplayDefaults.model_validate(dict(item)) if item is not None else None

    def put_workspace_display_defaults(self, defaults: WorkspaceDisplayDefaults) -> WorkspaceDisplayDefaults:
        """Store the workspace's display defaults whole, stamped with the time of the write."""
        stored = defaults.model_copy(update={"updated_at": utc_now()})
        self._repository.put(as_item(stored))
        return stored

    def iter_auto_close_settings(self, *, page_size: int = 200) -> list[AutoCloseSettings]:
        """Every team's auto-close setting with a period, across every workspace.

        One filtered scan of this small table, as the cycle and archive jobs do,
        so the sweep visits only the teams that turned auto-close on.
        """
        found: list[AutoCloseSettings] = []
        start_key: Mapping[str, Any] | None = None
        while True:
            page = self._repository.scan(
                filter_expression=Attr("kind").eq(AUTO_CLOSE_SETTINGS) & Attr("period_months").gt(0),
                limit=page_size,
                start_key=dict(start_key) if start_key else None,
            )
            found.extend(AutoCloseSettings.model_validate(dict(item)) for item in page.items)
            start_key = page.last_evaluated_key
            if not start_key:
                return sorted(found, key=lambda row: (row.workspace_id, row.team_id))

    def get_triage_settings(self, workspace_id: str, team_id: str) -> TriageSettings | None:
        """One team's stored triage setting, or `None` when it never saved one."""
        if not workspace_id or not team_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": triage_settings_key(team_id)})
        return TriageSettings.model_validate(dict(item)) if item is not None else None

    def put_triage_settings(self, settings: TriageSettings) -> TriageSettings:
        """Store one team's triage setting whole, stamped with the time of the write."""
        stored = settings.model_copy(update={"updated_at": utc_now()})
        self._repository.put(as_item(stored))
        return stored

    def triage_team_ids(self, workspace_id: str) -> list[str]:
        """Every team of one workspace with triage on, from one prefix query."""
        return sorted(
            str(item["team_id"])
            for item in self._query(workspace_id, TRIAGE_PREFIX, 1000)
            if item.get("enabled") and item.get("team_id")
        )

    def iter_archive_targets(
        self, *, teams_of: Callable[[str], Iterable[str]] | None = None, page_size: int = 200
    ) -> list[ArchiveTarget]:
        """Every team with a finished status, with its archive period, across every workspace.

        One filtered scan of this small table picks up both the finished statuses
        and the settings rows, the same cost profile as the cycle job's scan, so
        the sweep never has to enumerate teams or issues to find its work. A team
        with only a settings row and no finished status has nothing to archive
        and is left out. A finished workspace status belongs to every team of its
        workspace, which `teams_of` names; without it those rows are skipped. A
        sub-team also archives from its parent's finished statuses, found through
        the parent pointer rows the same scan returns.
        """
        targets: dict[tuple[str, str], ArchiveTarget] = {}
        inherited: dict[str, list[str]] = {}
        parents: list[tuple[str, str, str]] = []
        wanted = Attr("category").is_in(list(FINISHED_CATEGORIES)) | Attr("kind").is_in([ARCHIVE_SETTINGS, TEAM_PARENT])
        items = self._repository.iter_scan(filter_expression=wanted, page_size=page_size)
        for item in items:
            workspace_id = str(item["workspace_id"])
            if item.get("kind") == TEAM_PARENT:
                if item.get("team_id") and item.get("parent_team_id"):
                    parents.append((workspace_id, str(item["team_id"]), str(item["parent_team_id"])))
                continue
            if not item.get("team_id"):
                if item.get("status_id"):
                    inherited.setdefault(workspace_id, []).append(str(item["status_id"]))
                continue
            team_id = str(item["team_id"])
            target = targets.setdefault(
                (workspace_id, team_id), ArchiveTarget(workspace_id=workspace_id, team_id=team_id)
            )
            if item.get("kind") == ARCHIVE_SETTINGS:
                target.period_months = int(item.get("period_months", DEFAULT_ARCHIVE_PERIOD_MONTHS))
            elif item.get("status_id"):
                target.status_ids.append(str(item["status_id"]))
        for workspace_id, team_id, parent_id in parents:
            source = targets.get((workspace_id, parent_id))
            if source is None:
                continue
            target = targets.setdefault(
                (workspace_id, team_id), ArchiveTarget(workspace_id=workspace_id, team_id=team_id)
            )
            target.status_ids.extend(status_id for status_id in source.status_ids if status_id not in target.status_ids)
        for workspace_id, status_ids in inherited.items():
            for team_id in teams_of(workspace_id) if teams_of is not None else ():
                target = targets.setdefault(
                    (workspace_id, team_id), ArchiveTarget(workspace_id=workspace_id, team_id=team_id)
                )
                target.status_ids.extend(sorted(status_ids))
        return sorted(
            (target for target in targets.values() if target.status_ids),
            key=lambda row: (row.workspace_id, row.team_id),
        )

    def delete_for_team(self, workspace_id: str, team_id: str, *, batch: int = 100) -> int:
        """Remove every status, label, override, transition, standup row, template, schedule and setting of one team.

        Deletes a page at a time until each prefix reads empty, so a team of any
        size is purged and a retry after a crash resumes where the last one stopped.
        The cycle settings go first, so a deleting team stops being stocked with
        cycles by the scheduled job straight away. Alert integrations stay, because
        their rows name the API keys the team purge still has to revoke; its last
        stage removes them with `delete_team_alert_integrations`.
        """
        removed = 0
        if self.get_cycle_settings(workspace_id, team_id) is not None:
            self._repository.delete({"workspace_id": workspace_id, "config_key": cycle_settings_key(team_id)})
            removed += 1
        if self.get_archive_settings(workspace_id, team_id) is not None:
            self._repository.delete({"workspace_id": workspace_id, "config_key": archive_settings_key(team_id)})
            removed += 1
        if self.get_triage_settings(workspace_id, team_id) is not None:
            self._repository.delete({"workspace_id": workspace_id, "config_key": triage_settings_key(team_id)})
            removed += 1
        if self.get_sla_settings(workspace_id, team_id) is not None:
            self._repository.delete({"workspace_id": workspace_id, "config_key": sla_settings_key(team_id)})
            removed += 1
        if self.get_auto_close_settings(workspace_id, team_id) is not None:
            self._repository.delete({"workspace_id": workspace_id, "config_key": auto_close_settings_key(team_id)})
            removed += 1
        if self.get_parent_auto_close_settings(workspace_id, team_id) is not None:
            self._repository.delete(
                {"workspace_id": workspace_id, "config_key": parent_auto_close_settings_key(team_id)}
            )
            removed += 1
        if self.get_display_defaults(workspace_id, team_id) is not None:
            self._repository.delete({"workspace_id": workspace_id, "config_key": display_defaults_key(team_id)})
            removed += 1
        if self.get_parent_id(workspace_id, team_id) is not None:
            self._repository.delete({"workspace_id": workspace_id, "config_key": parent_key(team_id)})
            removed += 1
        removed += self.delete_team_recurring(workspace_id, team_id, batch=batch)
        removed += self.delete_team_oncall(workspace_id, team_id)
        removed += self.delete_team_escalation_policies(workspace_id, team_id)
        removed += self.delete_team_templates(workspace_id, team_id, batch=batch)
        for prefix in (
            status_prefix(team_id),
            label_prefix(team_id),
            label_merge_prefix(team_id),
            override_prefix(team_id),
            transition_prefix(team_id),
            standup_prefix(team_id),
        ):
            while True:
                items = self._query(workspace_id, prefix, batch)
                if not items:
                    break
                removed += self._repository.delete_many(
                    [{"workspace_id": workspace_id, "config_key": item["config_key"]} for item in items]
                )
        return removed
