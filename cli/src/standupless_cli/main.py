"""The `standupless` command: issues, teams, cycles and projects from the terminal.

The command surface is curated rather than one command per endpoint, shaped after
`gh` and the Linear CLI: nouns, then verbs, names instead of ids, a table by default
and `--json` for scripts.
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
import webbrowser
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal, cast, get_args, get_type_hints

import typer
from typer.core import TyperGroup

from standupless_cli import __version__, agent, output
from standupless_cli._generated.models import (
    ActivityContent,
    AgentActivityCreate,
    AgentActivityRead,
    AgentApiKeyCreate,
    AgentCreate,
    AgentRead,
    AgentSessionCreate,
    AgentSessionRead,
    AgentSessionUpdate,
    AgentUpdate,
    ApiKeyRead,
    ChannelCreate,
    ChannelRead,
    ChannelUpdate,
    CommentRead,
    CycleSettingsUpdate,
    DocumentCreate,
    DocumentPatch,
    ExternalUrl,
    FormFieldBlueprint,
    InitiativeCreate,
    InitiativeUpdate,
    IssueCreate,
    IssueUpdate,
    LabelCreate,
    LabelRead,
    LabelUpdate,
    OverrideUpdate,
    PipelineStageRead,
    PipelineStageWrite,
    PlanStep,
    ProjectCreate,
    ProjectUpdate,
    ReleaseBackfill,
    ReleaseCreate,
    ReleaseDetailRead,
    ReleaseRead,
    StatusCreate,
    StatusOverrideUpdate,
    StatusRead,
    StatusUpdate,
    TeamCreate,
    TeamRead,
    TeamUpdate,
    TemplateCreate,
    TemplateRead,
    TriageAccept,
    ViewRead,
    WorkspaceExportCreate,
    WorkspaceUpdate,
)
from standupless_cli.branch import DEFAULT_BRANCH_FORMAT, branch_handle, branch_name
from standupless_cli.client import ApiError, Issue, StanduplessClient, download
from standupless_cli.config import (
    ConfigError,
    Settings,
    delete_keyring,
    forget_host,
    read_keyring,
    remember_host,
    resolve_settings,
    write_keyring,
)
from standupless_cli.resolve import OPEN_CATEGORIES, Context, ResolveError, compact, shown_status_id

KEY_PREFIX = "wpk_"

BODY_CHANGED = "BODY_CHANGED"
DEFAULT_LIST_LIMIT = 50
DEFAULT_ACTIVITY_LIMIT = 100
"""The error code of a description save made against a version that has since changed."""


class HandledErrors(TyperGroup):
    """Turns the errors a user can fix into one red line and exit status 1, not a traceback."""

    def invoke(self, ctx: Any) -> Any:
        """Run the command, reporting API, lookup and config errors on stderr."""
        try:
            return super().invoke(ctx)
        except (ApiError, ResolveError, ConfigError) as exc:
            output.error(str(exc))
            raise typer.Exit(1) from exc


app = typer.Typer(
    cls=HandledErrors,
    help="Standupless from the terminal.",
    no_args_is_help=True,
    rich_markup_mode=None,
    pretty_exceptions_enable=False,
)
auth_app = typer.Typer(help="Log in with an API key, log out, and check the current login.", no_args_is_help=True)
issue_app = typer.Typer(help="List, view, create and change issues.", no_args_is_help=True)
team_app = typer.Typer(help="Teams in the workspace.", no_args_is_help=True)
cycle_app = typer.Typer(help="A team's cycles.", no_args_is_help=True)
project_app = typer.Typer(help="Projects in the workspace.", no_args_is_help=True)
initiative_app = typer.Typer(help="Initiatives: groups of projects across teams.", no_args_is_help=True)
document_app = typer.Typer(help="Markdown documents under a project or an initiative.", no_args_is_help=True)
release_app = typer.Typer(help="What shipped where: a team's releases and its release stages.", no_args_is_help=True)
status_app = typer.Typer(
    help="Workflow statuses: the workspace set every team inherits, and each team's own.", no_args_is_help=True
)
triage_app = typer.Typer(
    help="A team's triage inbox: issues filed from outside the team, waiting to be accepted.", no_args_is_help=True
)
standup_app = typer.Typer(
    help="A team's async standup digest, your note for the next one, and its schedule.",
    invoke_without_command=True,
)
label_app = typer.Typer(
    help="Labels: the workspace set every team inherits, and each team's own.", no_args_is_help=True
)
workspace_app = typer.Typer(help="The workspace's own settings.", no_args_is_help=True)
template_app = typer.Typer(
    help="Issue templates: a team's own, its parent team's and the workspace's.", no_args_is_help=True
)
app.add_typer(auth_app, name="auth")
app.add_typer(issue_app, name="issue")
app.add_typer(team_app, name="team")
app.add_typer(cycle_app, name="cycle")
app.add_typer(project_app, name="project")
app.add_typer(initiative_app, name="initiative")
app.add_typer(document_app, name="document")
app.add_typer(release_app, name="release")
app.add_typer(status_app, name="status")
channel_app = typer.Typer(help="Slack and Discord channels a team posts its notifications to.", no_args_is_help=True)
app.add_typer(label_app, name="label")
app.add_typer(workspace_app, name="workspace")
workspace_agent_app = typer.Typer(
    help="The workspace's agents: accounts for automation that take no seat. Changes need workspace admin.",
    no_args_is_help=True,
)
workspace_app.add_typer(workspace_agent_app, name="agents")
app.add_typer(triage_app, name="triage")
app.add_typer(channel_app, name="channel")
app.add_typer(standup_app, name="standup")
app.add_typer(template_app, name="template")
recurring_app = typer.Typer(
    help="Recurring issues: a team's schedules that create an issue from a template.", no_args_is_help=True
)
app.add_typer(recurring_app, name="recurring")
agent_app = typer.Typer(
    help="Your private agent profiles: Claude guidance saved through MCP, restored onto this machine.",
    no_args_is_help=True,
)
app.add_typer(agent_app, name="agent")
session_app = typer.Typer(
    help="Agent sessions: an agent's record of working an issue, its plan and its activity.",
    no_args_is_help=True,
)
app.add_typer(session_app, name="agent-session")


class Source(StrEnum):
    """The clients a change can come through, as the API spells them."""

    web = "web"
    mcp = "mcp"
    cli = "cli"
    api = "api"
    github = "github"
    system = "system"


class Priority(StrEnum):
    """Issue priorities as the API spells them."""

    none = "none"
    urgent = "urgent"
    high = "high"
    medium = "medium"
    low = "low"


class Dimension(StrEnum):
    """What an insights breakdown can group or segment issues by."""

    status = "status"
    status_category = "status_category"
    assignee = "assignee"
    creator = "creator"
    priority = "priority"
    label = "label"
    project = "project"
    cycle = "cycle"
    estimate = "estimate"


MEASURES = ["count", "points"]


class CloseReason(StrEnum):
    """Whether closing means the work was done or dropped."""

    completed = "completed"
    canceled = "canceled"


class InitiativeStatus(StrEnum):
    """Initiative statuses as the API spells them."""

    planned = "planned"
    active = "active"
    completed = "completed"


class Health(StrEnum):
    """Update health as the API spells it."""

    on_track = "on_track"
    at_risk = "at_risk"
    off_track = "off_track"


class CycleStatus(StrEnum):
    """Cycle statuses as the API spells them."""

    upcoming = "upcoming"
    active = "active"
    completed = "completed"
    cancelled = "cancelled"


class ProjectStatus(StrEnum):
    """Project statuses as the API spells them."""

    backlog = "backlog"
    planned = "planned"
    in_progress = "in_progress"
    paused = "paused"
    completed = "completed"
    canceled = "canceled"


class DateResolution(StrEnum):
    """How precise a project's planning date is, as the API spells it."""

    day = "day"
    month = "month"
    quarter = "quarter"
    half = "half"
    year = "year"


class OpenIssueAction(StrEnum):
    """What completing or canceling a project does with the issues still open in it."""

    keep = "keep"
    move = "move"
    cancel = "cancel"


def _choices(field_name: str) -> list[str]:
    """The values a status field allows, read from the generated models so the CLI tracks the API."""
    pending: list[Any] = [get_type_hints(StatusCreate)[field_name]]
    values: list[str] = []
    while pending:
        hint = pending.pop(0)
        if isinstance(hint, str):
            values.append(hint)
        else:
            pending.extend(get_args(hint))
    return values


STATUS_CATEGORIES = _choices("category")
STATUS_COLORS = _choices("color")
STATUS_ICONS = _choices("icon")
RESET = "default"
CATEGORY_HELP = f"One of {', '.join(STATUS_CATEGORIES)}."
COLOR_HELP = f"A palette color: {', '.join(STATUS_COLORS)}."
ICON_HELP = (
    "An icon of the status's category. backlog: dashed, dotted, question; unstarted: circle, circle_dot; "
    "started: progress, quarter, half, three_quarters, paused, blocked; completed: check, check_outline; "
    "cancelled: cross, cross_outline, duplicate."
)


def _one_of(allowed: list[str]) -> Any:
    """An option callback holding a value to a fixed set, naming the set when it is not in it."""

    def check(value: str | None) -> str | None:
        """Pass an allowed or absent value through, or fail the option."""
        if value is not None and value not in allowed:
            raise typer.BadParameter(f"{value!r} is not one of {', '.join(allowed)}.")
        return value

    return check


@dataclass
class State:
    """The global flags, and the connection built from them on first use."""

    env: str | None = None
    base_url: str | None = None
    workspace: str | None = None
    _settings: Settings | None = None
    _context: Context | None = None
    _clients: list[StanduplessClient] = field(default_factory=list)

    def settings(self) -> Settings:
        """Settings resolved from flags, env and config, once."""
        if self._settings is None:
            self._settings = resolve_settings(self.env, self.base_url, self.workspace)
        return self._settings

    def client(self, api_key: str) -> StanduplessClient:
        """A client for the resolved base URL, closed when the command ends."""
        settings = self.settings()
        client = StanduplessClient(settings.base_url, api_key, settings.extra_headers)
        self._clients.append(client)
        return client

    def context(self) -> Context:
        """The workspace context for commands that need a logged in key."""
        if self._context is None:
            settings = self.settings()
            api_key = settings.api_key()
            if not api_key:
                raise ConfigError(
                    f"Not logged in to {settings.base_url}. Run `standupless auth login` or set STANDUPLESS_API_KEY."
                )
            self._context = Context(settings, self.client(api_key))
        return self._context

    def close(self) -> None:
        """Close every client this invocation opened."""
        for client in self._clients:
            client.close()


def _state(ctx: typer.Context) -> State:
    """The invocation's `State`, set by the root callback."""
    return cast(State, ctx.find_root().obj)


def _version(value: bool) -> None:
    """Print the version and stop."""
    if value:
        typer.echo(f"standupless {__version__}")
        raise typer.Exit()


@app.callback()
def root(
    ctx: typer.Context,
    env: Annotated[
        str | None, typer.Option("--env", hidden=True, help="Named environment. Env: STANDUPLESS_ENV.")
    ] = None,
    base_url: Annotated[
        str | None, typer.Option("--base-url", help="API base URL, when not production. Env: STANDUPLESS_BASE_URL.")
    ] = None,
    workspace: Annotated[
        str | None,
        typer.Option("--workspace", "-w", help="Workspace id, slug or name. Env: STANDUPLESS_WORKSPACE."),
    ] = None,
    version: Annotated[
        bool, typer.Option("--version", callback=_version, is_eager=True, help="Show the version and exit.")
    ] = False,
) -> None:
    """Standupless from the terminal. Log in once with `standupless auth login`."""
    state = State(env=env, base_url=base_url, workspace=workspace)
    ctx.obj = state
    ctx.call_on_close(state.close)


JsonFlag = Annotated[bool, typer.Option("--json", help="Print the API's JSON instead of a table.")]


def _read_body(body: str | None, body_file: Path | None) -> str | None:
    """A body from `--body`, or from `--body-file`, where `-` means stdin."""
    if body is not None and body_file is not None:
        raise ConfigError("Pass --body or --body-file, not both.")
    if body_file is None:
        return body
    if str(body_file) == "-":
        return sys.stdin.read()
    return body_file.read_text()


def _open(url: str) -> None:
    """Open a URL in the browser, saying where in case no browser is available."""
    output.success(f"Opening {url} in your browser.")
    webbrowser.open(url)


@auth_app.command("login")
def auth_login(
    ctx: typer.Context,
    with_token: Annotated[bool, typer.Option("--with-token", help="Read the API key from stdin.")] = False,
) -> None:
    """Store an API key in the OS keyring and remember its workspace.

    Create a key in the web app under Settings, API keys. The API named by
    --base-url becomes the default for later commands.
    """
    state = _state(ctx)
    settings = state.settings()
    if with_token:
        api_key = sys.stdin.read().strip()
    else:
        api_key = typer.prompt(f"API key for {settings.base_url}", hide_input=True).strip()
    if not api_key.startswith(KEY_PREFIX):
        raise ConfigError(f"That does not look like a Standupless API key; keys start with {KEY_PREFIX}.")
    context = Context(settings, state.client(api_key))
    workspace = context.workspace if settings.workspace else context.bound_workspace()
    context.use_workspace(workspace)
    values: dict[str, Any] = {"workspace_id": workspace["id"], "workspace_slug": workspace["slug"]}
    try:
        values["user_id"] = context.my_user_id()
    except (ResolveError, ApiError):
        pass
    write_keyring(settings.base_url, api_key)
    path = remember_host(settings.base_url, values)
    output.success(f"Logged in to {workspace['name']} ({workspace['slug']}) on {settings.base_url}.")
    output.success(f"Settings saved to {path}.")


@auth_app.command("logout")
def auth_logout(ctx: typer.Context) -> None:
    """Remove the stored key and remembered workspace for the current environment."""
    settings = _state(ctx).settings()
    removed = delete_keyring(settings.base_url)
    forget_host(settings.base_url)
    output.success(f"Logged out of {settings.base_url}." if removed else f"No stored key for {settings.base_url}.")


@auth_app.command("status")
def auth_status(ctx: typer.Context, as_json: JsonFlag = False) -> None:
    """Show which environment, key and workspace commands will use, and check the key works."""
    state = _state(ctx)
    settings = state.settings()
    source = "STANDUPLESS_API_KEY" if settings.api_key_env else ("keyring" if read_keyring(settings.base_url) else None)
    report: dict[str, Any] = {"base_url": settings.base_url, "web_url": settings.web_url, "key_source": source}
    if source:
        workspace = state.context().workspace
        report["workspace"] = {"id": workspace["id"], "slug": workspace["slug"], "name": workspace["name"]}
    if as_json:
        output.print_json(report)
        return
    output.console.print(f"API       {settings.base_url}", highlight=False)
    output.console.print(f"Web       {settings.web_url}", highlight=False)
    output.console.print(f"Key       {source or 'not logged in'}", highlight=False)
    if "workspace" in report:
        output.console.print(
            f"Workspace {report['workspace']['name']} ({report['workspace']['slug']})", highlight=False
        )
    if not source:
        raise typer.Exit(1)


def _issue_filters(
    context: Context,
    teams: list[TeamRead],
    *,
    team: str | None,
    assignee: str | None,
    creator: str | None,
    status: list[str] | None,
    label: list[str] | None,
    cycle: str | None,
    project: str | None,
    priority: list[Priority] | None,
    search: str | None,
    include_closed: bool,
    estimate: list[str] | None = None,
    estimate_not: list[str] | None = None,
    delegate: str | None = None,
    release_held: bool = False,
) -> dict[str, Any]:
    """The issue list query params for the shared filter options of `issue list` and `issue export`."""
    params: dict[str, Any] = {}
    if team:
        params["team_id"] = teams[0]["id"]
    if assignee:
        params["assignee_id"] = [context.user_filter(assignee)]
    if delegate:
        params["delegate_id"] = [context.user_filter(delegate)]
    if creator:
        params["creator_id"] = [context.user_filter(creator)]
    if status:
        categories, ids = context.status_filter(teams, status)
        if categories:
            params["status_category"] = categories
        if ids:
            params["status_id"] = ids
    elif not include_closed:
        params["status_category"] = list(OPEN_CATEGORIES)
    if label:
        params["label_id"] = context.label_ids(teams, label)
    if cycle:
        params["cycle_id"] = context.cycle_ids(teams, cycle)
    if project:
        params["project_id"] = [context.project_filter(project)]
    if priority:
        params["priority"] = [item.value for item in priority]
    if estimate:
        params["estimate"] = list(estimate)
    if estimate_not:
        params["estimate_not"] = list(estimate_not)
    if search:
        params["q"] = search
    if release_held:
        params["release_held"] = True
    return params


@issue_app.command("list")
def issue_list(
    ctx: typer.Context,
    team: Annotated[str | None, typer.Option("--team", "-t", help="Team key prefix, name or id.")] = None,
    assignee: Annotated[
        str | None, typer.Option("--assignee", "-a", help="`me`, `none`, an email, a name or a user id.")
    ] = None,
    creator: Annotated[str | None, typer.Option("--creator", help="`me`, an email, a name or a user id.")] = None,
    delegate: Annotated[
        str | None, typer.Option("--delegate", help="Who the issue is delegated to: `me`, `none`, an email or an id.")
    ] = None,
    status: Annotated[
        list[str] | None, typer.Option("--status", "-s", help="Status name or category; repeat for several.")
    ] = None,
    label: Annotated[list[str] | None, typer.Option("--label", "-l", help="Label name; repeat for several.")] = None,
    cycle: Annotated[str | None, typer.Option("--cycle", "-c", help="`current`, `none`, a name or an id.")] = None,
    project: Annotated[str | None, typer.Option("--project", "-p", help="Project name, id or `none`.")] = None,
    priority: Annotated[list[Priority] | None, typer.Option("--priority", help="Repeat for several.")] = None,
    estimate: Annotated[
        list[str] | None, typer.Option("--estimate", "-e", help="Estimate such as M or 3, `none` for unestimated.")
    ] = None,
    estimate_not: Annotated[
        list[str] | None, typer.Option("--estimate-not", help="Leave out this estimate, `none` for unestimated.")
    ] = None,
    search: Annotated[str | None, typer.Option("--search", "-q", help="Match text in the key or title.")] = None,
    release_held: Annotated[
        bool, typer.Option("--release-held", help="Only issues fully released but held open by `Refs`.")
    ] = False,
    include_all: Annotated[
        bool, typer.Option("--all", help="Include issues in triage and completed and cancelled issues.")
    ] = False,
    sort: Annotated[
        str,
        typer.Option(
            "--sort",
            help="updated_desc, created_desc, key_asc, priority_desc, due_asc, sla_asc or completed_desc.",
        ),
    ] = "updated_desc",
    limit: Annotated[int, typer.Option("--limit", "-L", min=1, help="Most issues to fetch.")] = 50,
    as_json: JsonFlag = False,
) -> None:
    """List issues. Without --status or --all, only open issues out of triage are shown."""
    context = _state(ctx).context()
    teams = context.scoped_teams(team)
    params = _issue_filters(
        context,
        teams,
        team=team,
        assignee=assignee,
        creator=creator,
        status=status,
        label=label,
        cycle=cycle,
        project=project,
        priority=priority,
        estimate=estimate,
        estimate_not=estimate_not,
        search=search,
        release_held=release_held,
        include_closed=include_all,
        delegate=delegate,
    )
    if include_all:
        params["include_triage"] = True
    params["sort"] = sort
    issues = context.client.list_issues(context.workspace_id, params, limit=limit)
    if as_json:
        output.print_json([output.issue_json(issue) for issue in issues])
        return
    statuses: dict[str, str] = {}
    for team_id in {issue["team_id"] for issue in issues}:
        statuses.update(context.status_names(team_id))
    output.table(
        ["ID", "STATUS", "PRIORITY", "ASSIGNEE", "TITLE"],
        output.issue_rows(issues, statuses, context.member_names() if issues else {}),
        "No issues match.",
    )


@issue_app.command("export")
def issue_export(
    ctx: typer.Context,
    team: Annotated[str | None, typer.Option("--team", "-t", help="Team key prefix, name or id.")] = None,
    view: Annotated[
        str | None, typer.Option("--view", "-V", help="Saved view name or id; exports what it shows.")
    ] = None,
    assignee: Annotated[
        str | None, typer.Option("--assignee", "-a", help="`me`, `none`, an email, a name or a user id.")
    ] = None,
    creator: Annotated[str | None, typer.Option("--creator", help="`me`, an email, a name or a user id.")] = None,
    status: Annotated[
        list[str] | None, typer.Option("--status", "-s", help="Status name or category; repeat for several.")
    ] = None,
    label: Annotated[list[str] | None, typer.Option("--label", "-l", help="Label name; repeat for several.")] = None,
    cycle: Annotated[str | None, typer.Option("--cycle", "-c", help="`current`, `none`, a name or an id.")] = None,
    project: Annotated[str | None, typer.Option("--project", "-p", help="Project name, id or `none`.")] = None,
    priority: Annotated[list[Priority] | None, typer.Option("--priority", help="Repeat for several.")] = None,
    estimate: Annotated[
        list[str] | None, typer.Option("--estimate", "-e", help="Estimate such as M or 3, `none` for unestimated.")
    ] = None,
    estimate_not: Annotated[
        list[str] | None, typer.Option("--estimate-not", help="Leave out this estimate, `none` for unestimated.")
    ] = None,
    search: Annotated[str | None, typer.Option("--search", "-q", help="Match text in the key or title.")] = None,
    release_held: Annotated[
        bool, typer.Option("--release-held", help="Only issues fully released but held open by `Refs`.")
    ] = False,
    open_only: Annotated[bool, typer.Option("--open", help="Only backlog, unstarted and started issues.")] = False,
    archived: Annotated[bool, typer.Option("--archived", help="Include archived issues.")] = False,
    out: Annotated[Path | None, typer.Option("--output", "-o", help="Write the CSV here instead of stdout.")] = None,
) -> None:
    """Export issues as CSV, every status and triage unless --open or --status narrows it.

    Without --team or --view the export spans every team you can see. --view starts
    from the saved view's own filters, its triage setting included, and any other
    option given narrows them further. --status triage exports only the issues
    waiting in triage, and --open leaves them out.
    """
    context = _state(ctx).context()
    params: dict[str, Any] = {}
    if view:
        params.update(_view_params(_find_view(context, view)))
    if team or not params.get("team_id"):
        teams = context.scoped_teams(team)
    else:
        teams = [context.team(str(params["team_id"]))]
    params.update(
        _issue_filters(
            context,
            teams,
            team=team,
            assignee=assignee,
            creator=creator,
            status=status,
            label=label,
            cycle=cycle,
            project=project,
            priority=priority,
            estimate=estimate,
            estimate_not=estimate_not,
            search=search,
            release_held=release_held,
            include_closed=not open_only,
        )
    )
    if archived:
        params["include_archived"] = True
    if open_only:
        params.pop("include_triage", None)
    elif not view:
        params["include_triage"] = True
    pages = context.client.export_issues(context.workspace_id, params)
    if out is None:
        for page in pages:
            sys.stdout.write(page)
        return
    with out.open("w", encoding="utf-8", newline="") as handle:
        for page in pages:
            handle.write(page)
    typer.echo(f"Wrote {out}.", err=True)


def _find_view(context: Context, ref: str) -> ViewRead:
    """One saved view the caller may read, by id or by name."""
    views = context.client.list_views(context.workspace_id)
    for view in views:
        if ref == view["view_id"]:
            return view
    wanted = ref.strip().casefold()
    matches = [view for view in views if view["name"].strip().casefold() == wanted]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ResolveError(f"Several views are named {ref!r}; use the view id.")
    raise ResolveError(f"No saved view matches {ref!r}.")


def _view_params(view: ViewRead) -> dict[str, Any]:
    """The issue list query a saved view runs: its filter, its team and its archive setting."""
    params: dict[str, Any] = {
        key: value for key, value in (view.get("filter") or {}).items() if value not in (None, "", [])
    }
    params.pop("sort", None)
    team_id = view.get("team_id")
    if team_id:
        params["team_id"] = team_id
    if view.get("show_archived"):
        params["include_archived"] = True
    return params


def _describe(context: Context, issue: Issue, comments: list[CommentRead]) -> None:
    """Print one issue with its names resolved."""
    team_id = issue["team_id"]
    labels = {label["id"]: label["name"] for label in context.labels(team_id)}
    cycle_name = None
    cycle_id = issue.get("cycle_id")
    if cycle_id:
        found = context.read_cycle(cycle_id)
        cycle_name = (
            found["name"]
            if found is not None
            else next((c["name"] for c in context.cycles(team_id) if c["cycle_id"] == cycle_id), cycle_id)
        )
    project_id = issue.get("project_id")
    project_name = context.project_name(project_id) if project_id else None
    people = context.member_names()
    assignee_id = issue.get("assignee_id") or ""
    output.issue_detail(
        issue,
        status=context.status_names(team_id).get(shown_status_id(issue), issue["status_id"]),
        assignee=people.get(assignee_id, assignee_id),
        labels=[labels.get(label_id, label_id) for label_id in issue.get("label_ids", [])],
        cycle=cycle_name,
        project=project_name,
        url=context.issue_url(issue["key"]),
        comments=comments,
    )


@issue_app.command("view")
def issue_view(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    web: Annotated[bool, typer.Option("--web", help="Open the issue in the browser.")] = False,
    comments: Annotated[bool, typer.Option("--comments", help="Include the comments.")] = False,
    newest: Annotated[bool, typer.Option("--newest", help="With --comments, list the latest comments first.")] = False,
    comment_limit: Annotated[
        int | None, typer.Option("--comment-limit", min=1, help="With --comments, include at most this many.")
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Show an issue, or open it in the browser with --web."""
    context = _state(ctx).context()
    if web:
        _open(context.issue_url(key))
        return
    issue = context.issue(key)
    thread = (
        context.client.list_comments(
            context.workspace_id, issue["id"], limit=comment_limit, order="newest" if newest else "oldest"
        )
        if comments
        else []
    )
    if as_json:
        output.print_json({**issue, "comments": thread} if comments else issue)
        return
    _describe(context, issue, thread)


def _assignee_id(context: Context, assignee: str) -> str | None:
    """An assignee for a write, where `none` clears it and the server resolves `me`."""
    choice = assignee.strip().casefold()
    if choice == "none":
        return None
    return "me" if choice == "me" else context.user_id(assignee)


@issue_app.command("create")
def issue_create(
    ctx: typer.Context,
    title: Annotated[str | None, typer.Option("--title", help="Issue title; prompted for when left out.")] = None,
    team: Annotated[
        str | None, typer.Option("--team", "-t", help="Team key prefix, name or id; needed with several teams.")
    ] = None,
    body: Annotated[str | None, typer.Option("--body", "-b", help="Description in Markdown.")] = None,
    body_file: Annotated[
        Path | None, typer.Option("--body-file", "-F", help="Read the description from a file, or - for stdin.")
    ] = None,
    assignee: Annotated[str | None, typer.Option("--assignee", "-a", help="`me`, an email, a name or an id.")] = None,
    status: Annotated[str | None, typer.Option("--status", "-s", help="Status name or category, or triage.")] = None,
    label: Annotated[list[str] | None, typer.Option("--label", "-l", help="Label name; repeat for several.")] = None,
    priority: Annotated[Priority | None, typer.Option("--priority")] = None,
    cycle: Annotated[str | None, typer.Option("--cycle", "-c", help="`current`, a name or an id.")] = None,
    project: Annotated[str | None, typer.Option("--project", "-p", help="Project name or id.")] = None,
    estimate: Annotated[str | None, typer.Option("--estimate", help="Estimate on the team's scale.")] = None,
    due: Annotated[str | None, typer.Option("--due", help="Due date, YYYY-MM-DD.")] = None,
    parent: Annotated[str | None, typer.Option("--parent", help="Parent issue key.")] = None,
    template: Annotated[
        str | None,
        typer.Option("--template", help="Template name or id; fills every field not passed, the title included."),
    ] = None,
    answer: Annotated[
        list[str] | None,
        typer.Option(
            "--answer",
            "-A",
            help="A form template's answer as FIELD=VALUE, by field key or question; repeat for several.",
        ),
    ] = None,
    web: Annotated[bool, typer.Option("--web", help="Open the new issue in the browser.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Create an issue and print its key, optionally starting from a template or answering a form template."""
    context = _state(ctx).context()
    if team:
        chosen = context.team(team)
    else:
        teams = [t for t in context.teams() if not t.get("retired_at")]
        if len(teams) != 1:
            raise ConfigError("This workspace has several teams; pass --team.")
        chosen = teams[0]
    text = _read_body(body, body_file)
    team_id = chosen["id"]
    found_template = _find_template(context, team_id, template) if template else None
    form_answers = _form_answers(found_template, answer or [])
    if title is None and not (found_template and found_template.get("title")):
        title = typer.prompt("Title")
    assignee_id = _assignee_id(context, assignee) if assignee else None
    payload = compact(
        {
            "team_id": team_id,
            "title": title,
            "body": text,
            "assignee_id": assignee_id,
            "status_id": context.status_id(team_id, status) if status else None,
            "label_ids": context.label_ids([chosen], label) if label else None,
            "priority": priority.value if priority else None,
            "cycle_id": context.cycle_id(team_id, cycle) if cycle else None,
            "project_id": context.project(project)["project_id"] if project else None,
            "estimate": estimate,
            "due_date": due,
            "parent_id": context.issue(parent)["id"] if parent else None,
            "template_id": found_template["id"] if found_template else None,
            "form_answers": form_answers,
        }
    )
    created = context.client.create_issue(context.workspace_id, cast(IssueCreate, payload))
    if as_json:
        output.print_json(output.issue_json(created))
    else:
        output.success(f"Created {created['key']}: {created['title']}")
        typer.echo(context.issue_url(created["key"]))
    for message in output.priority_hints(created):
        output.hint(message)
    if web:
        _open(context.issue_url(created["key"]))


@issue_app.command("edit")
def issue_edit(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    title: Annotated[str | None, typer.Option("--title", help="New title.")] = None,
    body: Annotated[str | None, typer.Option("--body", "-b", help="New description in Markdown.")] = None,
    body_file: Annotated[
        Path | None, typer.Option("--body-file", "-F", help="Read the description from a file, or - for stdin.")
    ] = None,
    assignee: Annotated[
        str | None, typer.Option("--assignee", "-a", help="`me`, `none`, an email, a name or an id.")
    ] = None,
    delegate: Annotated[
        str | None,
        typer.Option("--delegate", help="Delegate the issue, keeping its assignee: `me`, `none`, an email or an id."),
    ] = None,
    status: Annotated[str | None, typer.Option("--status", "-s", help="Status name or category, or triage.")] = None,
    add_label: Annotated[list[str] | None, typer.Option("--add-label", help="Label to add; repeatable.")] = None,
    remove_label: Annotated[
        list[str] | None, typer.Option("--remove-label", help="Label to remove; repeatable.")
    ] = None,
    priority: Annotated[Priority | None, typer.Option("--priority")] = None,
    cycle: Annotated[str | None, typer.Option("--cycle", "-c", help="`current`, `none`, a name or an id.")] = None,
    project: Annotated[str | None, typer.Option("--project", "-p", help="Project name, id or `none`.")] = None,
    estimate: Annotated[str | None, typer.Option("--estimate", help="Estimate, or `none` to clear.")] = None,
    due: Annotated[str | None, typer.Option("--due", help="Due date YYYY-MM-DD, or `none` to clear.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """Change an issue's fields; only the options given are touched."""
    context = _state(ctx).context()
    issue = context.issue(key)
    team_id = issue["team_id"]
    team = context.team_by_id(team_id) or context.team(key.split("-")[0])
    patch: dict[str, Any] = {}
    if title is not None:
        patch["title"] = title
    text = _read_body(body, body_file)
    if text is not None:
        patch["body"] = text
    if assignee is not None:
        patch["assignee_id"] = _assignee_id(context, assignee)
    if delegate is not None:
        patch["delegate_id"] = _assignee_id(context, delegate)
    if status is not None:
        patch["status_id"] = context.status_id(team_id, status)
    if add_label or remove_label:
        current = list(issue.get("label_ids", []))
        adding = context.label_ids([team], add_label or [])
        removing = set(context.label_ids([team], remove_label or []))
        patch["label_ids"] = [lid for lid in dict.fromkeys([*current, *adding]) if lid not in removing]
    if priority is not None:
        patch["priority"] = priority.value
    if cycle is not None:
        patch["cycle_id"] = None if cycle.strip().casefold() == "none" else context.cycle_id(team_id, cycle)
    if project is not None:
        patch["project_id"] = None if project.strip().casefold() == "none" else context.project(project)["project_id"]
    if estimate is not None:
        patch["estimate"] = None if estimate.strip().casefold() == "none" else estimate
    if due is not None:
        patch["due_date"] = None if due.strip().casefold() == "none" else due
    if not patch:
        raise ConfigError("Nothing to change; pass at least one option. See `standupless issue edit --help`.")
    updated = context.client.update_issue(context.workspace_id, issue["id"], cast(IssueUpdate, patch))
    if as_json:
        output.print_json(updated)
        return
    output.success(f"Updated {updated['key']}.")


def _move_to_category(context: Context, key: str, category: str) -> Issue:
    """Move an issue to the first status, in board order, of a category."""
    issue = context.issue(key)
    team_id = issue["team_id"]
    target = next((s for s in context.statuses(team_id) if s["category"] == category), None)
    if target is None:
        raise ResolveError(f"The team has no {category} status.")
    return context.client.update_issue(context.workspace_id, issue["id"], {"status_id": target["id"]})


@issue_app.command("close")
def issue_close(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    reason: Annotated[
        CloseReason, typer.Option("--reason", "-r", help="completed, or canceled when the work was dropped.")
    ] = CloseReason.completed,
    comment: Annotated[str | None, typer.Option("--comment", "-m", help="Leave a closing comment.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """Close an issue by moving it to the team's first completed or cancelled status."""
    context = _state(ctx).context()
    category = "completed" if reason is CloseReason.completed else "cancelled"
    updated = _move_to_category(context, key, category)
    if comment:
        context.client.create_comment(context.workspace_id, updated["id"], {"body": comment})
    if as_json:
        output.print_json(updated)
        return
    status = context.status_names(updated["team_id"]).get(updated["status_id"], category)
    output.success(f"Closed {updated['key']} as {status}.")


@issue_app.command("reopen")
def issue_reopen(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    as_json: JsonFlag = False,
) -> None:
    """Reopen an issue by moving it to the team's first unstarted status."""
    context = _state(ctx).context()
    updated = _move_to_category(context, key, "unstarted")
    if as_json:
        output.print_json(updated)
        return
    status = context.status_names(updated["team_id"]).get(updated["status_id"], "unstarted")
    output.success(f"Reopened {updated['key']} as {status}.")


@issue_app.command("move")
def issue_move(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    team: Annotated[str, typer.Option("--team", "-t", help="The team to move it to: key prefix, name or id.")],
    as_json: JsonFlag = False,
) -> None:
    """Move an issue to another team. It gets that team's next key, and the old key keeps working."""
    context = _state(ctx).context()
    issue = context.issue(key)
    target = context.team(team)
    moved = context.client.move_issue(context.workspace_id, issue["id"], target["id"])
    if as_json:
        output.print_json(moved)
        return
    if moved["key"] == issue["key"]:
        output.success(f"{issue['key']} is already in {target['name']}.")
        return
    output.success(f"Moved {issue['key']} to {target['name']} as {moved['key']}.")


@issue_app.command("activity")
def issue_activity(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    source: Annotated[Source | None, typer.Option("--source", help="Only changes made through this client.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-L", min=1, help="Most changes to fetch.")] = 50,
    as_json: JsonFlag = False,
) -> None:
    """Show an issue's history, newest first, with the client each change came through."""
    context = _state(ctx).context()
    issue = context.issue(key)
    rows = context.client.list_activity(
        context.workspace_id, issue["id"], source.value if source else None, limit=limit
    )
    if as_json:
        output.print_json(rows)
        return
    output.activity_rows(rows)


def _subscriber(context: Context, user: str | None) -> tuple[str, str]:
    """The path segment and the display name for a `--user` option, `me` when it is absent."""
    if user is None or user.strip().lower() == "me":
        return "me", ""
    user_id = context.user_id(user)
    return user_id, context.member_names().get(user_id, user)


@issue_app.command("subscribe")
def issue_subscribe(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    user: Annotated[
        str | None, typer.Option("--user", "-u", help="Subscribe this teammate instead: me, an id, email or name.")
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Follow an issue, or subscribe a teammate who can see it, who is then notified."""
    context = _state(ctx).context()
    issue = context.issue(key)
    target, name = _subscriber(context, user)
    found = context.client.subscribe(context.workspace_id, issue["id"], target)
    if as_json:
        output.print_json(found)
        return
    output.success(f"Subscribed {name} to {issue['key']}." if name else f"Subscribed to {issue['key']}.")


@issue_app.command("unsubscribe")
def issue_unsubscribe(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    user: Annotated[
        str | None, typer.Option("--user", "-u", help="Unsubscribe this teammate instead: me, an id, email or name.")
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Stop following an issue, or unsubscribe a teammate."""
    context = _state(ctx).context()
    issue = context.issue(key)
    target, name = _subscriber(context, user)
    found = context.client.unsubscribe(context.workspace_id, issue["id"], target)
    if as_json:
        output.print_json(found)
        return
    output.success(f"Unsubscribed {name} from {issue['key']}." if name else f"Unsubscribed from {issue['key']}.")


@issue_app.command("comment")
def issue_comment(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    body: Annotated[str | None, typer.Option("--body", "-b", help="Comment in Markdown.")] = None,
    body_file: Annotated[
        Path | None, typer.Option("--body-file", "-F", help="Read the comment from a file, or - for stdin.")
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Add a comment to an issue."""
    context = _state(ctx).context()
    text = _read_body(body, body_file)
    if text is None:
        text = typer.prompt("Comment")
    if not text.strip():
        raise ConfigError("A comment needs a body.")
    issue = context.issue(key)
    created = context.client.create_comment(context.workspace_id, issue["id"], {"body": text})
    if as_json:
        output.print_json(created)
        return
    output.success(f"Commented on {issue['key']}.")


@issue_app.command("branch")
def issue_branch(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
) -> None:
    """Print the git branch name for an issue, the same one the web app suggests.

    The name follows the workspace's branch format, and a format that leads with
    a username uses the key's own person. Try
    `git switch -c "$(standupless issue branch ENG-12)"`.
    """
    context = _state(ctx).context()
    issue = context.issue(key)
    branch_format = context.workspace.get("branch_format") or DEFAULT_BRANCH_FORMAT
    handle = ""
    if branch_format == "user_key_title":
        try:
            me = context.client.get_me()
        except ApiError as error:
            if error.error_code != "WORKSPACE_KEY_HAS_NO_USER":
                raise
        else:
            handle = branch_handle(me.get("display_name"), me.get("email"))
    typer.echo(branch_name(issue["key"], issue["title"], branch_format, handle))


@team_app.command("list")
def team_list(
    ctx: typer.Context,
    parent: Annotated[
        str | None, typer.Option("--parent", "-p", help="Only this team's sub-teams: key prefix, name or id.")
    ] = None,
    include_retired: Annotated[
        bool, typer.Option("--include-retired", help="Also list retired teams, marked as retired.")
    ] = False,
    as_json: JsonFlag = False,
) -> None:
    """List the workspace's teams, each with the parent team it sits under. Retired teams are hidden by default."""
    context = _state(ctx).context()
    teams = context.teams()
    if not include_retired:
        teams = [t for t in teams if not t.get("retired_at")]
    if parent is not None:
        parent_id = context.team(parent)["id"]
        teams = [t for t in teams if t.get("parent_team_id") == parent_id]
    if as_json:
        output.print_json(teams)
        return
    prefixes = {t["id"]: t["key_prefix"] for t in context.teams()}
    output.table(
        ["KEY", "NAME", "PARENT", "MEMBERS", "PRIVATE", "RETIRED", "ID"],
        [
            [
                t["key_prefix"],
                t["name"],
                prefixes.get(t.get("parent_team_id") or "", ""),
                t.get("member_count", ""),
                "yes" if t.get("private") else "",
                "yes" if t.get("retired_at") else "",
                t["id"],
            ]
            for t in teams
        ],
        "No sub-teams." if parent is not None else "No teams yet.",
    )


TeamOption = Annotated[str, typer.Option("--team", "-t", help="Team key prefix, name or id.")]


class EstimateScaleChoice(StrEnum):
    """The estimate scales a team can use."""

    off = "off"
    exponential = "exponential"
    fibonacci = "fibonacci"
    linear = "linear"
    tshirt = "tshirt"


@team_app.command("create")
def team_create(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="The team's name.")],
    key: Annotated[str, typer.Option("--key", "-k", help="The issue key prefix, 2 to 6 characters such as ENG.")],
    parent: Annotated[
        str | None,
        typer.Option(
            "--parent",
            "-p",
            help="Create the team as a sub-team of this top-level team (key prefix, name or id).",
        ),
    ] = None,
    description: Annotated[str | None, typer.Option("--description", help="What the team works on.")] = None,
    estimate_scale: Annotated[
        EstimateScaleChoice | None,
        typer.Option("--estimate-scale", help="How issues are estimated. A sub-team takes its parent's."),
    ] = None,
    private: Annotated[
        bool, typer.Option("--private", help="Only members see the team. Needs the Business plan.")
    ] = False,
    as_json: JsonFlag = False,
) -> None:
    """Create a team with you as its admin, nested under a parent team with --parent."""
    context = _state(ctx).context()
    body: TeamCreate = {"name": name, "key_prefix": key.strip().upper()}
    if description is not None:
        body["description"] = description
    if estimate_scale is not None:
        body["estimate_scale"] = cast(Any, estimate_scale.value)
    if private:
        body["private"] = True
    if parent is not None:
        body["parent_team_id"] = context.team(parent)["id"]
    created = context.client.create_team(context.workspace_id, body)
    if as_json:
        output.print_json(created)
        return
    parent_id = created.get("parent_team_id")
    above = context.team_by_id(parent_id) if parent_id else None
    where = f" under {above['key_prefix']}" if above else ""
    url = context.team_url(created["key_prefix"])
    output.success(f"Created {created['key_prefix']} {created['name']}{where}: {url}")


@team_app.command("retire")
def team_retire(ctx: typer.Context, team: TeamOption, as_json: JsonFlag = False) -> None:
    """Retire a team: it leaves the sidebar and its issues, projects and cycles turn read-only."""
    context = _state(ctx).context()
    target = context.team(team)
    retired = context.client.retire_team(context.workspace_id, target["id"])
    if as_json:
        output.print_json(retired)
        return
    output.success(f"Retired {retired['key_prefix']} {retired['name']}. Its work is read-only until it is un-retired.")


@team_app.command("unretire")
def team_unretire(ctx: typer.Context, team: TeamOption, as_json: JsonFlag = False) -> None:
    """Un-retire a team so it returns to the sidebar and takes changes again."""
    context = _state(ctx).context()
    target = context.team(team)
    restored = context.client.unretire_team(context.workspace_id, target["id"])
    if as_json:
        output.print_json(restored)
        return
    output.success(f"Un-retired {restored['key_prefix']} {restored['name']}.")


@team_app.command("update")
def team_update(
    ctx: typer.Context,
    team: TeamOption,
    sync_pr_labels: Annotated[
        bool | None,
        typer.Option(
            "--sync-pr-labels/--no-sync-pr-labels",
            help="Whether linked pull requests carry the labels of this team's issues.",
        ),
    ] = None,
    private: Annotated[
        bool | None,
        typer.Option(
            "--private/--public",
            help="Make the team private to its members, or open to the workspace. Private needs the Business plan.",
        ),
    ] = None,
    estimate_scale: Annotated[
        EstimateScaleChoice | None,
        typer.Option("--estimate-scale", help="How issues are estimated, or `off`."),
    ] = None,
    extended: Annotated[
        bool | None,
        typer.Option(
            "--extended/--no-extended",
            help="Offer the scale's larger values: exponential to 64, Fibonacci to 21, linear to 7, T-shirt to XXXL.",
        ),
    ] = None,
    allow_zero: Annotated[
        bool | None,
        typer.Option("--allow-zero/--no-allow-zero", help="Offer 0 as an estimate."),
    ] = None,
    count_unestimated: Annotated[
        bool | None,
        typer.Option(
            "--count-unestimated/--no-count-unestimated",
            help="Count each unestimated issue as 1 point in cycle and project progress, rather than skip it.",
        ),
    ] = None,
    timezone: Annotated[
        str | None,
        typer.Option(
            "--timezone",
            help="IANA timezone such as America/Los_Angeles. Cycles start, end and roll over at midnight in it.",
        ),
    ] = None,
    parent: Annotated[
        str | None,
        typer.Option(
            "--parent",
            help="Put the team under this parent team (key prefix, name or id), or `none` to make it top level.",
        ),
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Change a team's settings. Needs team admin."""
    body: TeamUpdate = {}
    if sync_pr_labels is not None:
        body["sync_pr_labels"] = sync_pr_labels
    if private is not None:
        body["private"] = private
    if estimate_scale is not None:
        body["estimate_scale"] = cast(Any, estimate_scale.value)
    if extended is not None:
        body["estimate_extended"] = extended
    if allow_zero is not None:
        body["estimate_allow_zero"] = allow_zero
    if count_unestimated is not None:
        body["estimate_count_unestimated"] = count_unestimated
    if timezone is not None:
        body["timezone"] = timezone
    if not body and parent is None:
        raise ConfigError(
            "Nothing to change. Pass --sync-pr-labels, --private, --public, --estimate-scale, --extended, "
            "--allow-zero, --count-unestimated, --timezone, --parent or one of their --no- forms."
        )
    context = _state(ctx).context()
    found = context.team(team)
    if parent is not None:
        body["parent_team_id"] = None if parent.strip().casefold() == "none" else context.team(parent)["id"]
    updated = context.client.update_team(context.workspace_id, found["id"], body)
    if as_json:
        output.print_json(updated)
        return
    if sync_pr_labels is not None:
        state = "on" if updated.get("sync_pr_labels", True) else "off"
        output.success(f"Pull request label sync is {state} for {updated['key_prefix']}.")
    if private is not None:
        visibility = "private" if updated.get("private", False) else "open"
        output.success(f"{updated['key_prefix']} is now {visibility}.")
    if any(value is not None for value in (estimate_scale, extended, allow_zero, count_unestimated)):
        output.success(f"Estimates for {updated['key_prefix']}: {_estimate_summary(updated)}.")
    if timezone is not None:
        output.success(f"Cycles for {updated['key_prefix']} turn over at midnight {updated.get('timezone', 'UTC')}.")
    if parent is not None:
        above = context.team_by_id(str(updated.get("parent_team_id") or ""))
        where = f"now sits under {above['key_prefix']}" if above else "is now a top-level team"
        output.success(f"{updated['key_prefix']} {where}.")


def _estimate_summary(team: Mapping[str, Any]) -> str:
    """A team's estimate settings as one phrase."""
    scale = str(team.get("estimate_scale") or "off")
    if scale == "off":
        return "off"
    parts = [scale]
    if team.get("estimate_extended"):
        parts.append("extended")
    if team.get("estimate_allow_zero"):
        parts.append("zero allowed")
    parts.append("unestimated count as 1 point" if team.get("estimate_count_unestimated") else "unestimated skipped")
    return ", ".join(parts)


PUBLIC_TWO_WAY_WARNING = (
    "Two way sync is allowed on a public repository: this team's issues, comments and labels are written "
    "to GitHub where anyone can read them."
)


def _sync_line(link: Mapping[str, Any]) -> str:
    """One team sync link as a sentence."""
    direction = "both ways" if link.get("direction") == "two_way" else "GitHub to Standupless only"
    state = "on" if link.get("enabled", True) else "paused"
    visibility = "private" if link.get("repository_private", True) else "public"
    allowed = ", two way allowed on public" if link.get("allow_public_two_way") else ""
    return f"Syncs {direction} with {link['full_name']} ({visibility}{allowed}), {state}."


@team_app.command("sync")
def team_sync(
    ctx: typer.Context,
    team: TeamOption,
    repository: Annotated[str | None, typer.Option("--repository", "-r", help="Repository id to sync with.")] = None,
    direction: Annotated[
        str | None, typer.Option("--direction", "-d", help="two_way or github_to_standupless.")
    ] = None,
    enabled: Annotated[bool | None, typer.Option("--on/--pause", help="Run or pause the sync.")] = None,
    sync_labels: Annotated[
        bool | None, typer.Option("--sync-labels/--no-sync-labels", help="Whether labels follow between sides.")
    ] = None,
    allow_public_two_way: Annotated[
        bool | None,
        typer.Option(
            "--allow-public-two-way/--no-allow-public-two-way",
            help="Allow two way sync on a public repository, publishing this team's issues there.",
        ),
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Show the team's GitHub issue sync, or change it keeping every setting not given. Needs team admin to change."""
    if direction is not None and direction not in ("two_way", "github_to_standupless"):
        raise ConfigError("--direction is two_way or github_to_standupless.")
    context = _state(ctx).context()
    found = context.team(team)
    current = context.client.get_team_sync(context.workspace_id, found["id"])
    changes: dict[str, Any] = {
        name: value
        for name, value in (
            ("direction", direction),
            ("enabled", enabled),
            ("sync_labels", sync_labels),
            ("allow_public_two_way", allow_public_two_way),
        )
        if value is not None
    }
    if repository is None and not changes:
        if as_json:
            output.print_json(current)
            return
        if current is None:
            output.success(f"{found['key_prefix']} does not sync with GitHub.")
            return
        output.success(_sync_line(current))
        return
    body: dict[str, Any] = {}
    if current is not None:
        body = {
            "repository_id": current["repository_id"],
            "direction": current["direction"],
            "enabled": current["enabled"],
            "sync_labels": current["sync_labels"],
            "allow_public_two_way": current.get("allow_public_two_way", False),
        }
    if repository is not None:
        body["repository_id"] = repository
    if "repository_id" not in body:
        raise ConfigError(f"{found['key_prefix']} does not sync yet. Pass --repository.")
    body.update(changes)
    updated = context.client.put_team_sync(context.workspace_id, found["id"], cast(Any, body))
    if as_json:
        output.print_json(updated)
        return
    if updated.get("allow_public_two_way") and not updated.get("repository_private", True):
        output.error(PUBLIC_TWO_WAY_WARNING)
    output.success(_sync_line(updated))


@workspace_app.command("view")
def workspace_view(ctx: typer.Context, as_json: JsonFlag = False) -> None:
    """Show the workspace's name, slug, plan and accent color."""
    context = _state(ctx).context()
    found = context.client.get_workspace(context.workspace_id)
    if as_json:
        output.print_json(found)
        return
    output.table(
        ["NAME", "SLUG", "PLAN", "ACCENT", "ID"],
        [[found["name"], found["slug"], found["plan"], found.get("accent_color") or "default", found["id"]]],
        "No workspace.",
    )


@workspace_app.command("update")
def workspace_update(
    ctx: typer.Context,
    name: Annotated[str | None, typer.Option("--name", help="A new workspace name.")] = None,
    slug: Annotated[
        str | None,
        typer.Option("--slug", help="A new workspace URL slug. Links with the old slug keep redirecting."),
    ] = None,
    accent_color: Annotated[
        str | None, typer.Option("--accent-color", help="The accent color as #rrggbb, applied for every member.")
    ] = None,
    reset_accent: Annotated[
        bool, typer.Option("--reset-accent", help="Return the accent to the Standupless default.")
    ] = False,
    as_json: JsonFlag = False,
) -> None:
    """Rename the workspace or change its URL slug or accent color. Needs workspace admin."""
    if accent_color is not None and reset_accent:
        raise ConfigError("Pass --accent-color or --reset-accent, not both.")
    patch: dict[str, Any] = {}
    if name is not None:
        patch["name"] = name
    if slug is not None:
        patch["slug"] = slug
    if accent_color is not None:
        patch["accent_color"] = accent_color
    if reset_accent:
        patch["accent_color"] = None
    if not patch:
        raise ConfigError("Nothing to change. Pass --name, --slug, --accent-color or --reset-accent.")
    context = _state(ctx).context()
    updated = context.client.update_workspace(context.workspace_id, cast(WorkspaceUpdate, patch))
    if as_json:
        output.print_json(updated)
        return
    output.success(
        f"Updated {updated['name']} ({updated['slug']}); accent is {updated.get('accent_color') or 'the default'}."
    )


@workspace_app.command("status")
def workspace_status(
    ctx: typer.Context,
    text: Annotated[str | None, typer.Argument(help="What you are up to, such as On vacation.")] = None,
    emoji: Annotated[str, typer.Option("--emoji", help="An emoji shown beside your name.")] = "",
    away: Annotated[bool, typer.Option("--away", help="Mark yourself away, shown as a dot on your avatar.")] = False,
    until: Annotated[
        str | None, typer.Option("--until", help="When the status clears itself, as an ISO 8601 time.")
    ] = None,
    clear: Annotated[bool, typer.Option("--clear", help="Clear your status instead.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Set your own status in the workspace, or clear it with --clear."""
    if clear and (text or emoji or away or until):
        raise ConfigError("Pass --clear on its own.")
    if not clear and not (text or emoji):
        raise ConfigError("Pass the status text or --emoji, or --clear to remove it.")
    context = _state(ctx).context()
    if clear:
        member = context.client.clear_my_status(context.workspace_id)
    else:
        payload: dict[str, Any] = {"emoji": emoji, "text": text or "", "away": away}
        if until:
            payload["until"] = until
        member = context.client.set_my_status(context.workspace_id, cast(Any, payload))
    if as_json:
        output.print_json(member)
        return
    current = member.get("user_status")
    if not current:
        output.success("Cleared your status.")
        return
    shown = " ".join(part for part in (current["emoji"], current["text"]) if part)
    ends = current.get("until")
    ending = f" until {ends}" if ends else ""
    output.success(f"Your status is {shown}{ending}.")


EXPORT_POLL_SECONDS = 3.0

EXPORT_FINISHED = ("ready", "failed")


@workspace_app.command("export")
def workspace_export(
    ctx: typer.Context,
    out: Annotated[
        Path | None, typer.Option("--output", "-o", help="Where to write the zip. Defaults to the export's own name.")
    ] = None,
    mask_emails: Annotated[
        bool, typer.Option("--mask-emails", help="Mask member email addresses in the bundle.")
    ] = False,
    no_wait: Annotated[
        bool, typer.Option("--no-wait", help="Start the export and print its id without waiting for it.")
    ] = False,
    export_id: Annotated[
        str | None, typer.Option("--id", help="Download an export already started instead of starting one.")
    ] = None,
    timeout: Annotated[int, typer.Option("--timeout", help="Seconds to wait for the export to finish.")] = 1800,
    as_json: JsonFlag = False,
) -> None:
    """Export the whole workspace as a zip of NDJSON files and download it. Needs workspace admin.

    The export runs on the server; this waits for it, then saves the bundle. With
    --no-wait it prints the export id, and --id downloads that export later.
    """
    context = _state(ctx).context()
    client = context.client
    workspace_id = context.workspace_id
    if export_id:
        job = client.get_workspace_export(workspace_id, export_id)
    else:
        body = cast(WorkspaceExportCreate, {"include_emails": not mask_emails})
        job = client.start_workspace_export(workspace_id, body)
        if not as_json:
            typer.echo(f"Started export {job['export_id']}.", err=True)
    if no_wait:
        if as_json:
            output.print_json(job)
        else:
            typer.echo(job["export_id"])
        return
    deadline = time.monotonic() + timeout
    while job["status"] not in EXPORT_FINISHED:
        if time.monotonic() > deadline:
            raise ConfigError(f"Export {job['export_id']} is still {job['status']}. Fetch it later with --id.")
        time.sleep(EXPORT_POLL_SECONDS)
        job = client.get_workspace_export(workspace_id, job["export_id"])
    if job["status"] == "failed":
        raise ConfigError(f"Export {job['export_id']} failed. Start a new one.")
    url = job.get("download_url")
    if not url:
        raise ConfigError(f"Export {job['export_id']} has no download link yet.")
    target = out or Path(f"standupless-export-{job['export_id']}.zip")
    with target.open("wb") as handle:
        size = download(url, handle)
    if as_json:
        output.print_json({**job, "download_url": None, "path": str(target)})
        return
    output.success(f"Wrote {target} ({size} bytes).")


def _agent_rows(agents: list[AgentRead]) -> list[list[str]]:
    """Table rows for agents: handle, name, status and id.

    Args:
        agents: The agents to show.

    Returns:
        One row per agent.
    """
    return [
        [agent["name"], agent.get("full_name") or "", agent.get("status") or "active", agent["id"]] for agent in agents
    ]


AGENT_HEADERS = ["HANDLE", "NAME", "STATUS", "ID"]


@workspace_agent_app.command("list")
def workspace_agents_list(ctx: typer.Context, as_json: JsonFlag = False) -> None:
    """List the workspace's agents."""
    context = _state(ctx).context()
    found = context.client.list_agents(context.workspace_id)
    if as_json:
        output.print_json(found)
        return
    output.table(AGENT_HEADERS, _agent_rows(found["agents"]), "No agents.")


@workspace_agent_app.command("view")
def workspace_agents_view(
    ctx: typer.Context,
    agent_id: Annotated[str, typer.Argument(help="The agent's id.")],
    as_json: JsonFlag = False,
) -> None:
    """Show one agent."""
    context = _state(ctx).context()
    found = context.client.get_agent(context.workspace_id, agent_id)
    if as_json:
        output.print_json(found)
        return
    output.table(AGENT_HEADERS, _agent_rows([found]), "No agent.")


@workspace_agent_app.command("create")
def workspace_agents_create(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="The agent's handle, used to mention it.")],
    full_name: Annotated[str, typer.Option("--full-name", help="The name shown beside the handle.")] = "",
    description: Annotated[str, typer.Option("--description", help="What the agent is for.")] = "",
    alias: Annotated[
        list[str] | None, typer.Option("--alias", help="An extra handle a mention names the agent by; repeat.")
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Create an agent. It takes no seat, and the plan caps how many a workspace has."""
    context = _state(ctx).context()
    body: AgentCreate = {"name": name, "full_name": full_name, "description": description}
    if alias:
        body["aliases"] = alias
    created = context.client.create_agent(context.workspace_id, body)
    if as_json:
        output.print_json(created)
        return
    output.success(f"Created agent {created['name']} ({created['id']}).")


@workspace_agent_app.command("update")
def workspace_agents_update(
    ctx: typer.Context,
    agent_id: Annotated[str, typer.Argument(help="The agent's id.")],
    name: Annotated[str | None, typer.Option("--name", help="A new handle.")] = None,
    full_name: Annotated[str | None, typer.Option("--full-name", help="A new display name.")] = None,
    description: Annotated[str | None, typer.Option("--description", help="A new description.")] = None,
    alias: Annotated[
        list[str] | None,
        typer.Option("--alias", help="An extra handle a mention names the agent by; repeat. Replaces them all."),
    ] = None,
    clear_aliases: Annotated[bool, typer.Option("--clear-aliases", help="Remove every alias.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Change an agent's handle, name, description or mention aliases."""
    patch: AgentUpdate = {}
    if name is not None:
        patch["name"] = name
    if full_name is not None:
        patch["full_name"] = full_name
    if description is not None:
        patch["description"] = description
    if alias and clear_aliases:
        raise ConfigError("Pass --alias or --clear-aliases, not both.")
    if alias:
        patch["aliases"] = alias
    if clear_aliases:
        patch["aliases"] = []
    if not patch:
        raise ConfigError("Nothing to change. Pass --name, --full-name, --description, --alias or --clear-aliases.")
    context = _state(ctx).context()
    updated = context.client.update_agent(context.workspace_id, agent_id, patch)
    if as_json:
        output.print_json(updated)
        return
    output.success(f"Updated agent {updated['name']}.")


@workspace_agent_app.command("deactivate")
def workspace_agents_deactivate(
    ctx: typer.Context,
    agent_id: Annotated[str, typer.Argument(help="The agent's id.")],
) -> None:
    """Deactivate an agent. Its keys are revoked, its slot frees up and its past work keeps its name."""
    context = _state(ctx).context()
    context.client.deactivate_agent(context.workspace_id, agent_id)
    output.success(f"Deactivated agent {agent_id}.")


def _agent_key_rows(keys: list[ApiKeyRead]) -> list[list[str]]:
    """Table rows for an agent's keys: name, prefix, scopes, state and id.

    Args:
        keys: The keys to show.

    Returns:
        One row per key.
    """
    return [
        [
            key["name"],
            key["prefix"],
            ",".join(key["scopes"]),
            "revoked" if key.get("revoked_at") else "active",
            key["key_id"],
        ]
        for key in keys
    ]


AGENT_KEY_HEADERS = ["NAME", "PREFIX", "SCOPES", "STATE", "ID"]


@workspace_agent_app.command("key-list")
def workspace_agents_key_list(
    ctx: typer.Context,
    agent_id: Annotated[str, typer.Argument(help="The agent's id.")],
    as_json: JsonFlag = False,
) -> None:
    """List the keys that act as an agent, revoked ones included."""
    context = _state(ctx).context()
    found = context.client.list_agent_api_keys(context.workspace_id, agent_id)
    if as_json:
        output.print_json(found)
        return
    output.table(AGENT_KEY_HEADERS, _agent_key_rows(found["api_keys"]), "No keys.")


@workspace_agent_app.command("key-create")
def workspace_agents_key_create(
    ctx: typer.Context,
    agent_id: Annotated[str, typer.Argument(help="The agent's id.")],
    name: Annotated[str, typer.Option("--name", help="What the key is for.")],
    scope: Annotated[list[str], typer.Option("--scope", help="A scope the key carries; repeat for several.")],
    expires_in_days: Annotated[
        int | None, typer.Option("--expires-in-days", help="Days until the key expires; it never does without this.")
    ] = None,
    team: Annotated[list[str] | None, typer.Option("--team", help="A team id to restrict the key to; repeat.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """Mint a key that acts as the agent. The secret is shown once, here."""
    body: AgentApiKeyCreate = {"name": name, "scopes": scope}
    if expires_in_days is not None:
        body["expires_in_days"] = expires_in_days
    if team:
        body["team_ids"] = team
    context = _state(ctx).context()
    created = context.client.create_agent_api_key(context.workspace_id, agent_id, body)
    if as_json:
        output.print_json(created)
        return
    output.success(f"Created key {created['name']} ({created['key_id']}). Store the secret now; it is not shown again.")
    typer.echo(created["secret"])


@workspace_agent_app.command("key-revoke")
def workspace_agents_key_revoke(
    ctx: typer.Context,
    agent_id: Annotated[str, typer.Argument(help="The agent's id.")],
    key_id: Annotated[str, typer.Argument(help="The key's id.")],
) -> None:
    """Revoke one of the agent's keys."""
    context = _state(ctx).context()
    context.client.revoke_agent_api_key(context.workspace_id, agent_id, key_id)
    output.success(f"Revoked key {key_id}.")


SNOOZE_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


def _snooze_until(duration: str) -> str:
    """The moment a duration such as 30m, 4h, 2d or 1w from now lands on, in ISO 8601."""
    match = re.fullmatch(r"(\d+)([mhdw])", duration.strip().lower())
    if match is None:
        raise ConfigError("A snooze is a number and a unit, such as 30m, 4h, 2d or 1w.")
    amount, unit = int(match.group(1)), SNOOZE_UNITS[match.group(2)]
    return (datetime.now(UTC) + timedelta(**{unit: amount})).isoformat()


@triage_app.command("list")
def triage_list(
    ctx: typer.Context,
    team: TeamOption,
    snoozed: Annotated[bool, typer.Option("--snoozed", help="List only snoozed issues.")] = False,
    limit: Annotated[int, typer.Option("--limit", "-L", min=1, help="Most issues to fetch.")] = 50,
    as_json: JsonFlag = False,
) -> None:
    """List the issues waiting in a team's triage inbox, newest filed first."""
    context = _state(ctx).context()
    found = context.team(team)
    issues = context.client.list_triage(context.workspace_id, found["id"], snoozed=snoozed, limit=limit)
    if as_json:
        output.print_json(issues)
        return
    output.table(
        ["ID", "STATUS", "PRIORITY", "ASSIGNEE", "TITLE"],
        output.issue_rows(issues, context.status_names(found["id"]), context.member_names() if issues else {}),
        "Nothing waiting in triage.",
    )


@triage_app.command("accept")
def triage_accept(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    status: Annotated[
        str | None, typer.Option("--status", "-s", help="Status name or id; defaults to the first unstarted one.")
    ] = None,
    priority: Annotated[
        Priority | None, typer.Option("--priority", "-p", help="The priority the issue takes as it is accepted.")
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Accept a waiting issue into its team, hinting when it is left with no priority."""
    context = _state(ctx).context()
    issue = context.issue(key)
    body: TriageAccept = {"status_id": context.status_id(issue["team_id"], status)} if status else {}
    if priority is not None:
        body["priority"] = priority.value
    accepted = context.client.triage_accept(context.workspace_id, issue["id"], body)
    if as_json:
        output.print_json(accepted)
    else:
        name = context.status_names(accepted["team_id"]).get(accepted["status_id"], accepted["status_id"])
        output.success(f"Accepted {accepted['key']} into {name}.")
    for message in output.priority_hints(accepted):
        output.hint(message)


@triage_app.command("decline")
def triage_decline(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    reason: Annotated[str | None, typer.Option("--reason", "-r", help="Why, kept in the issue's history.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """Decline a waiting issue, moving it to the team's cancelled status."""
    context = _state(ctx).context()
    issue = context.issue(key)
    declined = context.client.triage_decline(context.workspace_id, issue["id"], {"reason": reason} if reason else {})
    if as_json:
        output.print_json(declined)
        return
    output.success(f"Declined {declined['key']}.")


@triage_app.command("duplicate")
def triage_duplicate(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    of: Annotated[str, typer.Option("--of", help="The issue this one duplicates, such as ENG-3.")],
    as_json: JsonFlag = False,
) -> None:
    """Close a waiting issue as a duplicate of another, linking the two."""
    context = _state(ctx).context()
    issue = context.issue(key)
    original = context.issue(of)
    closed = context.client.triage_duplicate(context.workspace_id, issue["id"], original["id"])
    if as_json:
        output.print_json(closed)
        return
    output.success(f"Closed {closed['key']} as a duplicate of {original['key']}.")


@triage_app.command("snooze")
def triage_snooze(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    duration: Annotated[
        str | None, typer.Option("--for", help="How long, such as 30m, 4h, 2d or 1w; up to 90 days.")
    ] = None,
    clear: Annotated[bool, typer.Option("--clear", help="Bring a snoozed issue back now.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Hide a waiting issue from the inbox for a while, or bring it back with --clear."""
    if clear == bool(duration):
        raise ConfigError("Pass either --for or --clear.")
    context = _state(ctx).context()
    issue = context.issue(key)
    until = None if clear else _snooze_until(str(duration))
    snoozed = context.client.triage_snooze(context.workspace_id, issue["id"], {"until": until})
    if as_json:
        output.print_json(snoozed)
        return
    if clear:
        output.success(f"{snoozed['key']} is back in triage.")
        return
    output.success(f"Snoozed {snoozed['key']} until {snoozed.get('snoozed_until')}.")


@triage_app.command("enable")
def triage_enable(ctx: typer.Context, team: TeamOption, as_json: JsonFlag = False) -> None:
    """Turn a team's triage inbox on. Needs team admin."""
    _set_triage(ctx, team, True, as_json)


@triage_app.command("disable")
def triage_disable(ctx: typer.Context, team: TeamOption, as_json: JsonFlag = False) -> None:
    """Turn a team's triage inbox off; issues already waiting stay. Needs team admin."""
    _set_triage(ctx, team, False, as_json)


def _set_triage(ctx: typer.Context, team: str, enabled: bool, as_json: bool) -> None:
    """Save a team's triage switch and report it."""
    context = _state(ctx).context()
    found = context.team(team)
    saved = context.client.update_triage_settings(context.workspace_id, found["id"], {"enabled": enabled})
    if as_json:
        output.print_json(saved)
        return
    output.success(f"Triage is {'on' if saved['enabled'] else 'off'} for {found['key_prefix']}.")


OptionalTeam = Annotated[
    str | None, typer.Option("--team", "-t", help="Team key prefix, name or id. Omit with --shared.")
]
SharedFlag = Annotated[
    bool,
    typer.Option("--shared", help="Act on the workspace set every team inherits. Needs workspace admin to change."),
]
HiddenFlag = Annotated[bool, typer.Option("--include-hidden", help="Also list inherited records the team hides.")]


def _scope_team(context: Context, team: str | None, shared: bool) -> str | None:
    """The team id a command acts on, or None for the workspace set; exactly one of the two must be named."""
    if shared and team:
        raise ConfigError("Pass either --team or --shared, not both.")
    if not shared and not team:
        raise ConfigError("Pass --team for a team, or --shared for the workspace set.")
    return context.team(team)["id"] if team else None


def _display_name(record: StatusRead | LabelRead) -> str:
    """A record's name, with the workspace name beside a team rename."""
    inherited = record.get("inherited_name")
    return f"{record['name']} ({inherited})" if inherited else record["name"]


def _scope_cell(record: StatusRead | LabelRead) -> str:
    """Where a record lives, and whether the team hides it."""
    scope = record.get("scope") or "team"
    return f"{scope}, hidden" if record.get("hidden") else scope


def _status_rows(statuses: list[StatusRead]) -> list[list[Any]]:
    """Table rows for statuses, with `default` where no color or icon was chosen."""
    return [
        [_display_name(s), s["category"], s.get("color") or RESET, s.get("icon") or RESET, _scope_cell(s), s["id"]]
        for s in statuses
    ]


STATUS_COLUMNS = ["NAME", "CATEGORY", "COLOR", "ICON", "SCOPE", "ID"]


def _scoped_statuses(context: Context, team_id: str | None, include_hidden: bool = False) -> list[StatusRead]:
    """A team's effective statuses, or the workspace set, in board order."""
    if team_id is None:
        found = context.client.list_workspace_statuses(context.workspace_id)
    else:
        found = context.client.list_statuses(context.workspace_id, team_id, include_hidden=include_hidden)
    return sorted(found, key=lambda status: status.get("position", 0))


def _find_status(context: Context, team_id: str | None, ref: str) -> StatusRead:
    """One status by id or name, hidden ones included, so a hidden status can be shown again."""
    statuses = _scoped_statuses(context, team_id, include_hidden=True)
    found = next((s for s in statuses if ref == s["id"] or ref.casefold() == s["name"].casefold()), None)
    if found is None:
        found = next((s for s in statuses if ref.casefold() == (s.get("inherited_name") or "").casefold()), None)
    if found is None:
        names = ", ".join(s["name"] for s in statuses)
        raise ResolveError(f"No status matches {ref!r}. Statuses: {names}.")
    return found


@status_app.command("list")
def status_list(
    ctx: typer.Context,
    team: OptionalTeam = None,
    shared: SharedFlag = False,
    include_hidden: HiddenFlag = False,
    as_json: JsonFlag = False,
) -> None:
    """List a team's statuses, inherited and its own, or the workspace set, in board order."""
    context = _state(ctx).context()
    statuses = _scoped_statuses(context, _scope_team(context, team, shared), include_hidden)
    if as_json:
        output.print_json(statuses)
        return
    output.table(STATUS_COLUMNS, _status_rows(statuses), "No statuses.")


@status_app.command("create")
def status_create(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="The status name.")],
    category: Annotated[str, typer.Option("--category", "-c", callback=_one_of(STATUS_CATEGORIES), help=CATEGORY_HELP)],
    team: OptionalTeam = None,
    shared: SharedFlag = False,
    color: Annotated[str | None, typer.Option("--color", callback=_one_of(STATUS_COLORS), help=COLOR_HELP)] = None,
    icon: Annotated[
        str | None,
        typer.Option("--icon", callback=_one_of(STATUS_ICONS), help=ICON_HELP),
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Add a team-only status, or with --shared a workspace status every team inherits."""
    context = _state(ctx).context()
    team_id = _scope_team(context, team, shared)
    body = cast(StatusCreate, compact({"name": name, "category": category, "color": color, "icon": icon}))
    if team_id is None:
        created = context.client.create_workspace_status(context.workspace_id, body)
    else:
        created = context.client.create_status(context.workspace_id, team_id, body)
    if as_json:
        output.print_json(created)
        return
    output.success(f"Created {created['name']} ({created['category']}).")


@status_app.command("edit")
def status_edit(
    ctx: typer.Context,
    status: Annotated[str, typer.Argument(help="Status name or id.")],
    team: OptionalTeam = None,
    shared: SharedFlag = False,
    name: Annotated[str | None, typer.Option("--name", help="A new name.")] = None,
    category: Annotated[
        str | None, typer.Option("--category", "-c", callback=_one_of(STATUS_CATEGORIES), help=CATEGORY_HELP)
    ] = None,
    color: Annotated[
        str | None,
        typer.Option(
            "--color",
            callback=_one_of([*STATUS_COLORS, RESET]),
            help=f"{COLOR_HELP} Or default to reset it.",
        ),
    ] = None,
    icon: Annotated[
        str | None,
        typer.Option(
            "--icon",
            callback=_one_of([*STATUS_ICONS, RESET]),
            help=f"{ICON_HELP} Or default to reset it.",
        ),
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Rename, recategorise, recolor or change the icon of a team-only or, with --shared, a workspace status."""
    context = _state(ctx).context()
    team_id = _scope_team(context, team, shared)
    found = _find_status(context, team_id, status)
    patch: dict[str, Any] = compact({"name": name, "category": category})
    for field_name, value in (("color", color), ("icon", icon)):
        if value is not None:
            patch[field_name] = None if value == RESET else value
    if not patch:
        raise ConfigError("Nothing to change. Pass --name, --category, --color or --icon.")
    if team_id is None:
        updated = context.client.update_workspace_status(context.workspace_id, found["id"], cast(StatusUpdate, patch))
    else:
        updated = context.client.update_status(context.workspace_id, team_id, found["id"], cast(StatusUpdate, patch))
    if as_json:
        output.print_json(updated)
        return
    output.success(f"Updated {updated['name']}.")


@status_app.command("delete")
def status_delete(
    ctx: typer.Context,
    status: Annotated[str, typer.Argument(help="Status name or id.")],
    team: OptionalTeam = None,
    shared: SharedFlag = False,
    move_to: Annotated[
        str | None,
        typer.Option("--move-to", help="Status name or id its issues move to; required while issues use it."),
    ] = None,
) -> None:
    """Delete a team-only status, or with --shared a workspace status, moving its issues with --move-to."""
    context = _state(ctx).context()
    team_id = _scope_team(context, team, shared)
    found = _find_status(context, team_id, status)
    replacement = _find_status(context, team_id, move_to) if move_to else None
    replacement_id = replacement["id"] if replacement else None
    if team_id is None:
        context.client.delete_workspace_status(context.workspace_id, found["id"], replacement_id)
    else:
        context.client.delete_status(context.workspace_id, team_id, found["id"], replacement_id)
    moved = f" Its issues moved to {replacement['name']}." if replacement else ""
    output.success(f"Deleted {found['name']}.{moved}")


def _override_status(ctx: typer.Context, status: str, team: str, body: StatusOverrideUpdate, done: str) -> None:
    """Apply one team override to an inherited workspace status and report it."""
    context = _state(ctx).context()
    team_id = context.team(team)["id"]
    found = _find_status(context, team_id, status)
    updated = context.client.override_status(context.workspace_id, team_id, found["id"], body)
    output.success(f"{done} {updated['name']}.")


@status_app.command("hide")
def status_hide(
    ctx: typer.Context, status: Annotated[str, typer.Argument(help="Status name or id.")], team: TeamOption
) -> None:
    """Hide an inherited workspace status in one team."""
    _override_status(ctx, status, team, {"hidden": True}, "Hid")


@status_app.command("unhide")
def status_unhide(
    ctx: typer.Context, status: Annotated[str, typer.Argument(help="Status name or id.")], team: TeamOption
) -> None:
    """Show a hidden workspace status in one team again."""
    _override_status(ctx, status, team, {"hidden": False}, "Showed")


@status_app.command("rename")
def status_rename(
    ctx: typer.Context,
    status: Annotated[str, typer.Argument(help="Status name or id.")],
    name: Annotated[str, typer.Argument(help="The team's own name for it.")],
    team: TeamOption,
) -> None:
    """Give an inherited workspace status a team-only name."""
    _override_status(ctx, status, team, {"name": name}, "Renamed to")


@status_app.command("clear-rename")
def status_clear_rename(
    ctx: typer.Context, status: Annotated[str, typer.Argument(help="Status name or id.")], team: TeamOption
) -> None:
    """Go back to the workspace name for an inherited status in one team."""
    _override_status(ctx, status, team, {"name": None}, "Back to")


@status_app.command("reset")
def status_reset(
    ctx: typer.Context, status: Annotated[str, typer.Argument(help="Status name or id.")], team: TeamOption
) -> None:
    """Drop every team override on an inherited status: shown again, under its workspace name."""
    context = _state(ctx).context()
    team_id = context.team(team)["id"]
    found = _find_status(context, team_id, status)
    updated = context.client.clear_status_override(context.workspace_id, team_id, found["id"])
    output.success(f"Reset {updated['name']}.")


def _group_cell(label: LabelRead, names: dict[str, str]) -> str:
    """`group` for a label group, the group's name for a label in one, and blank otherwise."""
    if label.get("is_group"):
        return "group"
    parent_id = label.get("parent_id")
    return names.get(parent_id, parent_id) if parent_id else ""


def _label_rows(labels: list[LabelRead]) -> list[list[Any]]:
    """Table rows for labels, each group followed by its labels."""
    names = {label["id"]: label["name"] for label in labels}
    order = {label["id"]: index for index, label in enumerate(labels)}

    def position(label: LabelRead) -> tuple[int, int]:
        """A label's place: right after its group, in list order otherwise."""
        parent_id = label.get("parent_id")
        if parent_id and parent_id in order:
            return order[parent_id], order[label["id"]] + 1
        return order[label["id"]], 0

    return [
        [_display_name(label), _group_cell(label, names), label["color"], _scope_cell(label), label["id"]]
        for label in sorted(labels, key=position)
    ]


LABEL_COLUMNS = ["NAME", "GROUP", "COLOR", "SCOPE", "ID"]


def _scoped_labels(context: Context, team_id: str | None, include_hidden: bool = False) -> list[LabelRead]:
    """A team's effective labels, or the workspace set."""
    if team_id is None:
        return context.client.list_workspace_labels(context.workspace_id)
    return context.client.list_labels(context.workspace_id, team_id, include_hidden=include_hidden)


def _label_path(label: LabelRead, labels: list[LabelRead]) -> str:
    """A label's `Group/Label` name, or its bare name outside a group."""
    parent_id = label.get("parent_id")
    group = next((lb for lb in labels if lb["id"] == parent_id), None) if parent_id else None
    return f"{group['name']}/{label['name']}" if group is not None else label["name"]


def _find_group(context: Context, team_id: str | None, ref: str) -> LabelRead:
    """One label group by id or name, so a label can be moved into it."""
    found = _find_label(context, team_id, ref)
    if not found.get("is_group"):
        raise ResolveError(f"{found['name']} is not a label group.")
    return found


def _find_label(context: Context, team_id: str | None, ref: str) -> LabelRead:
    """One label by id, `Group/Label` path or name, hidden ones included, so a hidden label can be shown again."""
    labels = _scoped_labels(context, team_id, include_hidden=True)
    found = next((lb for lb in labels if ref == lb["id"]), None)
    if found is None:
        found = next((lb for lb in labels if ref.casefold() == _label_path(lb, labels).casefold()), None)
    if found is None:
        found = next((lb for lb in labels if ref.casefold() == lb["name"].casefold()), None)
    if found is None:
        found = next((lb for lb in labels if ref.casefold() == (lb.get("inherited_name") or "").casefold()), None)
    if found is None:
        names = ", ".join(lb["name"] for lb in labels)
        raise ResolveError(f"No label matches {ref!r}. Labels: {names}.")
    return found


@label_app.command("list")
def label_list(
    ctx: typer.Context,
    team: OptionalTeam = None,
    shared: SharedFlag = False,
    include_hidden: HiddenFlag = False,
    as_json: JsonFlag = False,
) -> None:
    """List a team's labels, inherited and its own, or the workspace set."""
    context = _state(ctx).context()
    labels = _scoped_labels(context, _scope_team(context, team, shared), include_hidden)
    if as_json:
        output.print_json(labels)
        return
    output.table(LABEL_COLUMNS, _label_rows(labels), "No labels.")


@label_app.command("create")
def label_create(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="The label name.")],
    color: Annotated[str, typer.Option("--color", help="A hex color such as #5e6ad2.")],
    team: OptionalTeam = None,
    shared: SharedFlag = False,
    group: Annotated[str | None, typer.Option("--group", help="The label group to put it in, by name or id.")] = None,
    is_group: Annotated[
        bool, typer.Option("--is-group", help="Make a label group, which holds labels rather than sitting on issues.")
    ] = False,
    as_json: JsonFlag = False,
) -> None:
    """Add a team-only label, or with --shared a workspace label every team inherits."""
    context = _state(ctx).context()
    team_id = _scope_team(context, team, shared)
    if group and is_group:
        raise ConfigError("A label group cannot sit inside another group. Pass --group or --is-group, not both.")
    body = LabelCreate(name=name, color=color)
    if is_group:
        body["is_group"] = True
    if group:
        body["parent_id"] = _find_group(context, team_id, group)["id"]
    if team_id is None:
        created = context.client.create_workspace_label(context.workspace_id, body)
    else:
        created = context.client.create_label(context.workspace_id, team_id, body)
    if as_json:
        output.print_json(created)
        return
    output.success(f"Created {created['name']}.")


@label_app.command("edit")
def label_edit(
    ctx: typer.Context,
    label: Annotated[str, typer.Argument(help="Label name or id.")],
    team: OptionalTeam = None,
    shared: SharedFlag = False,
    name: Annotated[str | None, typer.Option("--name", help="A new name.")] = None,
    color: Annotated[str | None, typer.Option("--color", help="A new hex color.")] = None,
    group: Annotated[str | None, typer.Option("--group", help="Move it into this label group, by name or id.")] = None,
    no_group: Annotated[bool, typer.Option("--no-group", help="Take it out of its label group.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Rename, recolor or regroup a team-only label, or with --shared a workspace label."""
    context = _state(ctx).context()
    team_id = _scope_team(context, team, shared)
    if group and no_group:
        raise ConfigError("Pass --group or --no-group, not both.")
    found = _find_label(context, team_id, label)
    patch = cast(LabelUpdate, compact({"name": name, "color": color}))
    if group:
        patch["parent_id"] = _find_group(context, team_id, group)["id"]
    if no_group:
        patch["parent_id"] = None
    if not patch:
        raise ConfigError("Nothing to change. Pass --name, --color, --group or --no-group.")
    if team_id is None:
        updated = context.client.update_workspace_label(context.workspace_id, found["id"], patch)
    else:
        updated = context.client.update_label(context.workspace_id, team_id, found["id"], patch)
    if as_json:
        output.print_json(updated)
        return
    output.success(f"Updated {updated['name']}.")


@label_app.command("delete")
def label_delete(
    ctx: typer.Context,
    label: Annotated[str, typer.Argument(help="Label name or id.")],
    team: OptionalTeam = None,
    shared: SharedFlag = False,
) -> None:
    """Delete a team-only label, or with --shared a workspace label, and take it off every issue.

    Deleting a label group keeps its labels, outside any group.
    """
    context = _state(ctx).context()
    team_id = _scope_team(context, team, shared)
    found = _find_label(context, team_id, label)
    if team_id is None:
        context.client.delete_workspace_label(context.workspace_id, found["id"])
    else:
        context.client.delete_label(context.workspace_id, team_id, found["id"])
    output.success(f"Deleted {found['name']}.")


def _override_label(ctx: typer.Context, label: str, team: str, body: OverrideUpdate, done: str) -> None:
    """Apply one team override to an inherited workspace label and report it."""
    context = _state(ctx).context()
    team_id = context.team(team)["id"]
    found = _find_label(context, team_id, label)
    updated = context.client.override_label(context.workspace_id, team_id, found["id"], body)
    output.success(f"{done} {updated['name']}.")


@label_app.command("hide")
def label_hide(
    ctx: typer.Context, label: Annotated[str, typer.Argument(help="Label name or id.")], team: TeamOption
) -> None:
    """Hide an inherited workspace label in one team."""
    _override_label(ctx, label, team, {"hidden": True}, "Hid")


@label_app.command("unhide")
def label_unhide(
    ctx: typer.Context, label: Annotated[str, typer.Argument(help="Label name or id.")], team: TeamOption
) -> None:
    """Show a hidden workspace label in one team again."""
    _override_label(ctx, label, team, {"hidden": False}, "Showed")


@label_app.command("rename")
def label_rename(
    ctx: typer.Context,
    label: Annotated[str, typer.Argument(help="Label name or id.")],
    name: Annotated[str, typer.Argument(help="The team's own name for it.")],
    team: TeamOption,
) -> None:
    """Give an inherited workspace label a team-only name."""
    _override_label(ctx, label, team, {"name": name}, "Renamed to")


@label_app.command("clear-rename")
def label_clear_rename(
    ctx: typer.Context, label: Annotated[str, typer.Argument(help="Label name or id.")], team: TeamOption
) -> None:
    """Go back to the workspace name for an inherited label in one team."""
    _override_label(ctx, label, team, {"name": None}, "Back to")


@label_app.command("reset")
def label_reset(
    ctx: typer.Context, label: Annotated[str, typer.Argument(help="Label name or id.")], team: TeamOption
) -> None:
    """Drop every team override on an inherited label: shown again, under its workspace name."""
    context = _state(ctx).context()
    team_id = context.team(team)["id"]
    found = _find_label(context, team_id, label)
    updated = context.client.clear_label_override(context.workspace_id, team_id, found["id"])
    output.success(f"Reset {updated['name']}.")


def _progress(counts: Any, separator: str = "/") -> str:
    """Done against scope, which leaves cancelled issues out as the web app does."""
    scope = counts.get("total", 0) - counts.get("cancelled", 0)
    return f"{counts.get('done', 0)}{separator}{max(scope, 0)}"


MONTH_ABBREVIATIONS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
"""Month names as a coarse planning date shows them."""

CADENCE_CHOICES: dict[str, int | None] = {"off": 0, "weekly": 7, "biweekly": 14, "monthly": 30, "inherit": None}
"""The project update cadences `project cadence` takes, by name."""


def _date_label(value: Any, resolution: Any) -> str:
    """A planning date at its resolution: `2026-11-15`, `Nov 2026`, `Q3 2026`, `H2 2026` or `2026`."""
    if not value:
        return ""
    text = str(value)
    if not resolution or resolution == "day":
        return text
    year, month = int(text[:4]), int(text[5:7])
    if resolution == "month":
        return f"{MONTH_ABBREVIATIONS[month - 1]} {year}"
    if resolution == "quarter":
        return f"Q{(month - 1) // 3 + 1} {year}"
    if resolution == "half":
        return f"H{1 if month <= 6 else 2} {year}"
    return str(year)


def _update_due(project: Any) -> str:
    """The project's update due state and date, or empty when it never comes due."""
    state = project.get("update_due_state")
    due_at = project.get("next_update_due_at")
    if not state or not due_at:
        return ""
    day = str(due_at)[:10]
    return day if state == "upcoming" else f"{state} {day}"


def _cadence(project: Any) -> str:
    """The project's update cadence in words, saying when it follows the workspace."""
    days = project.get("update_interval_days")
    if days is None:
        return ""
    label = "off" if days == 0 else f"every {days} days"
    return f"{label} (workspace default)" if project.get("update_interval_inherited") else label


def _cycle_rows(context: Context, cycles: list[Any]) -> list[list[Any]]:
    """Table rows for cycles, with the team's key and issue counts."""
    rows = []
    for cycle in cycles:
        team = context.team_by_id(cycle["team_id"])
        counts = cycle.get("counts") or {}
        progress = _progress(counts)
        rows.append(
            [
                team["key_prefix"] if team else "",
                cycle["name"],
                cycle["status"],
                cycle["start_date"],
                cycle["end_date"],
                progress,
            ]
        )
    return rows


CYCLE_COLUMNS = ["TEAM", "NAME", "STATUS", "START", "END", "DONE"]


@cycle_app.command("list")
def cycle_list(
    ctx: typer.Context,
    team: Annotated[str | None, typer.Option("--team", "-t", help="Team key prefix, name or id.")] = None,
    status: Annotated[CycleStatus | None, typer.Option("--status", help="Only cycles in this status.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """List cycles, for one team or every team."""
    context = _state(ctx).context()
    cycles = [
        cycle
        for chosen in context.scoped_teams(team)
        for cycle in context.cycles(chosen["id"], status=status.value if status else None)
    ]
    if as_json:
        output.print_json(cycles)
        return
    output.table(CYCLE_COLUMNS, _cycle_rows(context, cycles), "No cycles.")


@cycle_app.command("current")
def cycle_current(
    ctx: typer.Context,
    team: Annotated[str | None, typer.Option("--team", "-t", help="Team key prefix, name or id.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """Show the active cycle, for one team or every team."""
    context = _state(ctx).context()
    cycles = [cycle for chosen in context.scoped_teams(team) if (cycle := context.current_cycle(chosen["id"]))]
    if as_json:
        output.print_json(cycles[0] if team and cycles else (None if team else cycles))
        return
    output.table(CYCLE_COLUMNS, _cycle_rows(context, cycles), "No active cycle.")


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _on_off(value: bool) -> str:
    """A setting's state as one word."""
    return "on" if value else "off"


@cycle_app.command("settings")
def cycle_settings(
    ctx: typer.Context,
    team: TeamOption,
    enabled: Annotated[
        bool | None,
        typer.Option("--enabled/--disabled", help="Whether cycles are created automatically."),
    ] = None,
    move_unfinished: Annotated[
        bool | None,
        typer.Option(
            "--move-unfinished/--no-move-unfinished",
            help="Whether unfinished issues move to the next cycle when a cycle ends.",
        ),
    ] = None,
    auto_add_started: Annotated[
        bool | None,
        typer.Option(
            "--auto-add-started/--no-auto-add-started",
            help="Whether started issues join the current cycle.",
        ),
    ] = None,
    auto_add_completed: Annotated[
        bool | None,
        typer.Option(
            "--auto-add-completed/--no-auto-add-completed",
            help="Whether completed issues join the current cycle.",
        ),
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Show a team's cycle settings, or change them with a flag. Changing needs team admin."""
    context = _state(ctx).context()
    found = context.team(team)
    changes: CycleSettingsUpdate = {}
    if enabled is not None:
        changes["enabled"] = enabled
    if move_unfinished is not None:
        changes["move_unfinished"] = move_unfinished
    if auto_add_started is not None:
        changes["auto_add_started"] = auto_add_started
    if auto_add_completed is not None:
        changes["auto_add_completed"] = auto_add_completed
    if changes:
        settings = context.client.update_cycle_settings(context.workspace_id, found["id"], changes)
    else:
        settings = context.client.get_cycle_settings(context.workspace_id, found["id"])
    if as_json:
        output.print_json(settings)
        return
    weekday = settings["start_weekday"]
    output.table(
        ["SETTING", "VALUE"],
        [
            ["Automatic cycles", _on_off(settings["enabled"])],
            ["Length", f"{settings['duration_weeks']} weeks"],
            ["Cooldown", f"{settings['cooldown_weeks']} weeks"],
            ["Starts on", WEEKDAYS[weekday] if 0 <= weekday < len(WEEKDAYS) else weekday],
            ["Upcoming cycles", settings["upcoming_count"]],
            ["Add started issues", _on_off(settings["auto_add_started"])],
            ["Add completed issues", _on_off(settings.get("auto_add_completed", False))],
            ["Move unfinished issues", _on_off(settings.get("move_unfinished", True))],
        ],
        "No settings.",
    )


@project_app.command("list")
def project_list(
    ctx: typer.Context,
    team: Annotated[str | None, typer.Option("--team", "-t", help="Team key prefix, name or id.")] = None,
    status: Annotated[ProjectStatus | None, typer.Option("--status", help="Only projects in this status.")] = None,
    initiative: Annotated[
        str | None, typer.Option("--initiative", "-i", help="Only projects in this initiative, by name or id.")
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-L", min=1, help="Most projects to fetch.")] = DEFAULT_LIST_LIMIT,
    fetch_all: Annotated[bool, typer.Option("--all", help="Fetch every project, ignoring --limit.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """List projects in the workspace."""
    context = _state(ctx).context()
    team_id = context.team(team)["id"] if team else None
    initiative_id = context.initiative(initiative)["initiative_id"] if initiative else None
    projects = context.client.list_projects(
        context.workspace_id,
        team_id=team_id,
        status=status.value if status else None,
        initiative_id=initiative_id,
        limit=None if fetch_all else limit,
    )
    if as_json:
        output.print_json(projects)
        return
    people = context.member_names() if projects else {}
    rows = []
    for project in projects:
        counts = project.get("counts") or {}
        lead = project.get("lead_id") or ""
        rows.append(
            [
                project["name"],
                project["status"],
                people.get(lead, lead),
                _date_label(project.get("target_date"), project.get("target_date_resolution")),
                _progress(counts),
                _update_due(project),
                project["project_id"],
            ]
        )
    output.table(["NAME", "STATUS", "LEAD", "TARGET", "DONE", "UPDATE DUE", "ID"], rows, "No projects.")


@project_app.command("view")
def project_view(
    ctx: typer.Context,
    project: Annotated[str, typer.Argument(help="Project name or id.")],
    web: Annotated[bool, typer.Option("--web", help="Open the project in the browser.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Show a project, or open it in the browser with --web."""
    context = _state(ctx).context()
    found = context.project_detail(project)
    url = context.project_url(found["project_id"])
    if web:
        _open(url)
        return
    if as_json:
        output.print_json(found)
        return
    people = context.member_names()
    counts = found.get("counts") or {}
    teams = [t["key_prefix"] for tid in found["team_ids"] if (t := context.team_by_id(tid))]
    lead = found.get("lead_id") or ""
    output.console.print(f"[bold]{found['name']}[/bold]", highlight=False)
    fields = [
        ("Status", found["status"]),
        ("Health", found.get("health") or ""),
        ("Lead", people.get(lead, lead)),
        ("Teams", ", ".join(teams)),
        ("Start", _date_label(found.get("start_date"), found.get("start_date_resolution"))),
        ("Target", _date_label(found.get("target_date"), found.get("target_date_resolution"))),
        ("Progress", _progress(counts, " of ") + " done"),
        ("Updates", _cadence(found)),
        ("Next due", _update_due(found)),
    ]
    for name, value in fields:
        if value:
            output.console.print(f"[dim]{name:<9}[/dim] {value}", highlight=False)
    if found.get("description"):
        output.console.print()
        output.console.print(output.Markdown(found.get("description") or ""))
    output.console.print()
    output.console.print(f"[dim]{url}[/dim]", highlight=False)


@project_app.command("cadence")
def project_cadence(
    ctx: typer.Context,
    project: Annotated[str, typer.Argument(help="Project name or id.")],
    cadence: Annotated[
        str, typer.Argument(help="off, weekly, biweekly, monthly, or inherit for the workspace default.")
    ],
    as_json: JsonFlag = False,
) -> None:
    """Set how often the project lead is reminded to post a project update."""
    choice = cadence.strip().lower()
    if choice not in CADENCE_CHOICES:
        raise typer.BadParameter(f"Choose one of: {', '.join(CADENCE_CHOICES)}", param_hint="CADENCE")
    context = _state(ctx).context()
    project_id = context.project(project)["project_id"]
    updated = context.client.update_project(
        context.workspace_id, project_id, {"update_interval_days": CADENCE_CHOICES[choice]}
    )
    if as_json:
        output.print_json(updated)
        return
    due = _update_due(updated)
    suffix = f", next due {due}" if due else ""
    output.console.print(f"{updated['name']}: updates {_cadence(updated)}{suffix}", highlight=False)


def _iso_date(value: str | None) -> str | None:
    """Pass a `YYYY-MM-DD` calendar date or an absent value through, or fail the option.

    Args:
        value: The option's text, or `None` when it was not given.

    Returns:
        The value unchanged.

    Raises:
        typer.BadParameter: The text is not a real calendar date written as `YYYY-MM-DD`.
    """
    if value is None:
        return None
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError(value)
        date.fromisoformat(value)
    except ValueError as exc:
        raise typer.BadParameter(f"{value!r} is not a date; use YYYY-MM-DD, such as 2026-12-31.") from exc
    return value


StartOption = Annotated[str | None, typer.Option("--start", help="Start date, YYYY-MM-DD.", callback=_iso_date)]
TargetOption = Annotated[str | None, typer.Option("--target", help="Target date, YYYY-MM-DD.", callback=_iso_date)]
StartResolutionOption = Annotated[
    DateResolution | None,
    typer.Option("--start-resolution", help="How precise the start date is: day, month, quarter, half or year."),
]
TargetResolutionOption = Annotated[
    DateResolution | None,
    typer.Option("--target-resolution", help="How precise the target date is: day, month, quarter, half or year."),
]
DescriptionOption = Annotated[str | None, typer.Option("--description", "-d", help="Description in Markdown.")]
DescriptionFileOption = Annotated[
    Path | None,
    typer.Option("--description-file", "-F", help="Read the description from a file, or - for stdin."),
]


def _description(description: str | None, description_file: Path | None) -> str | None:
    """A description from `--description`, or from `--description-file`, where `-` means stdin.

    Args:
        description: The `--description` text.
        description_file: The `--description-file` path.

    Returns:
        The description, or `None` when neither option was given.

    Raises:
        ConfigError: Both options were given.
    """
    if description is not None and description_file is not None:
        raise ConfigError("Pass --description or --description-file, not both.")
    return _read_body(description, description_file)


def _clearable_date(value: str | None, clear: bool, flag: str) -> tuple[bool, str | None]:
    """Whether a date changes, and to what, from its option and its `--clear-` flag.

    Args:
        value: The date option's value.
        clear: Whether the matching `--clear-` flag was given.
        flag: The date option's name, for the error message.

    Returns:
        `(False, None)` when the date is left alone, otherwise `(True, value)`,
        where a cleared date is `None`.

    Raises:
        ConfigError: Both the date and its `--clear-` flag were given.
    """
    if value is not None and clear:
        raise ConfigError(f"Pass --{flag} or --clear-{flag}, not both.")
    if clear:
        return True, None
    return value is not None, value


@project_app.command("create")
def project_create(
    ctx: typer.Context,
    name: Annotated[str, typer.Option("--name", help="Project name.")],
    team: Annotated[
        list[str], typer.Option("--team", "-t", help="Team key prefix, name or id; repeat for several teams.")
    ],
    description: DescriptionOption = None,
    description_file: DescriptionFileOption = None,
    status: Annotated[ProjectStatus | None, typer.Option("--status", help="Defaults to backlog.")] = None,
    priority: Annotated[Priority | None, typer.Option("--priority", help="Project priority.")] = None,
    lead: Annotated[str | None, typer.Option("--lead", help="`me`, an email, a name or a user id.")] = None,
    initiative: Annotated[
        str | None, typer.Option("--initiative", "-i", help="Initiative to put it in, by name or id.")
    ] = None,
    start: StartOption = None,
    target: TargetOption = None,
    start_resolution: StartResolutionOption = None,
    target_resolution: TargetResolutionOption = None,
    as_json: JsonFlag = False,
) -> None:
    """Create a project on one or more teams."""
    text = _description(description, description_file)
    context = _state(ctx).context()
    body: ProjectCreate = {"name": name, "team_ids": [context.team(ref)["id"] for ref in team]}
    if text is not None:
        body["description"] = text
    if status:
        body["status"] = status.value
    if priority:
        body["priority"] = priority.value
    if lead:
        body["lead_id"] = context.user_id(lead)
    if initiative:
        body["initiative_id"] = context.initiative(initiative)["initiative_id"]
    if start is not None:
        body["start_date"] = start
    if target is not None:
        body["target_date"] = target
    if start_resolution:
        body["start_date_resolution"] = start_resolution.value
    if target_resolution:
        body["target_date_resolution"] = target_resolution.value
    created = context.client.create_project(context.workspace_id, body)
    if as_json:
        output.print_json(created)
        return
    output.success(f"Created project {created['name']}")
    output.console.print(context.project_url(created["project_id"]), highlight=False)


@project_app.command("edit")
def project_edit(
    ctx: typer.Context,
    project: Annotated[str, typer.Argument(help="Project name or id.")],
    name: Annotated[str | None, typer.Option("--name", help="New name.")] = None,
    description: DescriptionOption = None,
    description_file: DescriptionFileOption = None,
    base_body_version: Annotated[
        str | None,
        typer.Option(
            "--base-body-version",
            help="The body_version the new description was written against, from `project view --json`; "
            "a description changed since is refused instead of overwritten.",
        ),
    ] = None,
    status: Annotated[ProjectStatus | None, typer.Option("--status", help="New status.")] = None,
    health: Annotated[Health | None, typer.Option("--health", help="on_track, at_risk or off_track.")] = None,
    priority: Annotated[Priority | None, typer.Option("--priority", help="New priority.")] = None,
    lead: Annotated[
        str | None, typer.Option("--lead", help="`me`, an email, a name, a user id, or `none` to clear.")
    ] = None,
    team: Annotated[
        list[str] | None,
        typer.Option("--team", "-t", help="Team key prefix, name or id; repeat for several. Replaces the teams."),
    ] = None,
    initiative: Annotated[
        str | None, typer.Option("--initiative", "-i", help="Initiative name or id, or `none` to clear.")
    ] = None,
    start: StartOption = None,
    target: TargetOption = None,
    clear_start: Annotated[bool, typer.Option("--clear-start", help="Remove the start date.")] = False,
    clear_target: Annotated[bool, typer.Option("--clear-target", help="Remove the target date.")] = False,
    start_resolution: StartResolutionOption = None,
    target_resolution: TargetResolutionOption = None,
    open_issues: Annotated[
        OpenIssueAction | None,
        typer.Option(
            "--open-issues",
            help="When completing or canceling: keep the issues still open, move them (with --move-open-to), "
            "or cancel them. Left out, they are kept.",
        ),
    ] = None,
    move_open_to: Annotated[
        str | None, typer.Option("--move-open-to", help="Project the open issues move to, with --open-issues move.")
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Change a project's fields; only the options given are changed.

    A save against a stale `--base-body-version` is refused with the description
    that is there now and its version, so it can be merged and sent again.
    """
    changes_start, start_value = _clearable_date(start, clear_start, "start")
    changes_target, target_value = _clearable_date(target, clear_target, "target")
    if (open_issues == OpenIssueAction.move) != (move_open_to is not None):
        raise ConfigError("Pass --move-open-to exactly when --open-issues is move.")
    text = _description(description, description_file)
    context = _state(ctx).context()
    body: ProjectUpdate = {}
    if name is not None:
        body["name"] = name
    if text is not None:
        body["description"] = text
    if status:
        body["status"] = status.value
    if health:
        body["health"] = health.value
    if priority:
        body["priority"] = priority.value
    if lead is not None:
        body["lead_id"] = None if lead.strip().casefold() == "none" else context.user_id(lead)
    if team:
        body["team_ids"] = [context.team(ref)["id"] for ref in team]
    if initiative is not None:
        body["initiative_id"] = (
            None if initiative.strip().casefold() == "none" else context.initiative(initiative)["initiative_id"]
        )
    if changes_start:
        body["start_date"] = start_value
    if changes_target:
        body["target_date"] = target_value
    if start_resolution:
        body["start_date_resolution"] = start_resolution.value
    if target_resolution:
        body["target_date_resolution"] = target_resolution.value
    if open_issues == OpenIssueAction.move and move_open_to is not None:
        body["open_issues"] = {"action": open_issues.value, "project_id": context.project(move_open_to)["project_id"]}
    elif open_issues:
        body["open_issues"] = {"action": open_issues.value}
    if not body:
        raise ConfigError("Nothing to change; pass at least one option. See `standupless project edit --help`.")
    if base_body_version is not None:
        body["base_body_version"] = base_body_version
    project_id = context.project(project)["project_id"]
    try:
        updated = context.client.update_project(context.workspace_id, project_id, body)
    except ApiError as exc:
        if exc.error_code != BODY_CHANGED:
            raise
        output.error(str(exc))
        output.err_console.print(
            f"Merge with the current description and retry with --base-body-version "
            f"{exc.details.get('body_version', '')}. The current description:",
            highlight=False,
            soft_wrap=True,
        )
        output.err_console.print(exc.details.get("body") or "", markup=False, highlight=False, soft_wrap=True)
        raise typer.Exit(1) from exc
    if as_json:
        output.print_json(updated)
        return
    output.success(f"Updated {updated['name']}.")


def _health_mix(initiative: Any) -> str:
    """The initiative's projects by health, leaving out the empty buckets."""
    mix = initiative.get("project_health") or {}
    keys = ("on_track", "at_risk", "off_track", "none")
    return ", ".join(f"{mix[key]} {key.replace('_', ' ')}" for key in keys if mix.get(key))


@initiative_app.command("list")
def initiative_list(
    ctx: typer.Context,
    status: Annotated[
        InitiativeStatus | None, typer.Option("--status", help="Only initiatives in this status.")
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-L", min=1, help="Most initiatives to fetch.")] = DEFAULT_LIST_LIMIT,
    fetch_all: Annotated[bool, typer.Option("--all", help="Fetch every initiative, ignoring --limit.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """List the workspace's initiatives by target date."""
    context = _state(ctx).context()
    initiatives = context.client.list_initiatives(
        context.workspace_id, status=status.value if status else None, limit=None if fetch_all else limit
    )
    if as_json:
        output.print_json(initiatives)
        return
    people = context.member_names() if initiatives else {}
    rows = []
    for initiative in initiatives:
        owner = initiative.get("owner_id") or ""
        rows.append(
            [
                initiative["name"],
                initiative["status"],
                initiative.get("health") or "",
                people.get(owner, owner),
                _date_label(initiative.get("target_date"), initiative.get("target_date_resolution")),
                initiative.get("project_count", 0),
                _progress(initiative.get("counts") or {}),
                initiative["initiative_id"],
            ]
        )
    output.table(["NAME", "STATUS", "HEALTH", "OWNER", "TARGET", "PROJECTS", "DONE", "ID"], rows, "No initiatives.")


@initiative_app.command("view")
def initiative_view(
    ctx: typer.Context,
    initiative: Annotated[str, typer.Argument(help="Initiative name or id.")],
    web: Annotated[bool, typer.Option("--web", help="Open the initiative in the browser.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Show an initiative and its projects, or open it in the browser with --web."""
    context = _state(ctx).context()
    found = context.initiative_detail(initiative)
    url = context.initiative_url(found["initiative_id"])
    if web:
        _open(url)
        return
    if as_json:
        output.print_json(found)
        return
    people = context.member_names()
    owner = found.get("owner_id") or ""
    output.console.print(f"[bold]{found['name']}[/bold]", highlight=False)
    fields = [
        ("Status", found["status"]),
        ("Health", found.get("health") or ""),
        ("Owner", people.get(owner, owner)),
        ("Start", _date_label(found.get("start_date"), found.get("start_date_resolution"))),
        ("Target", _date_label(found.get("target_date"), found.get("target_date_resolution"))),
        ("Projects", _health_mix(found)),
        ("Progress", _progress(found.get("counts") or {}, " of ") + " done"),
        ("Updates", _cadence(found)),
        ("Next due", _update_due(found)),
    ]
    for name, value in fields:
        if value:
            output.console.print(f"[dim]{name:<9}[/dim] {value}", highlight=False)
    if found.get("description"):
        output.console.print()
        output.console.print(output.Markdown(found.get("description") or ""))
    members = set(found.get("project_ids") or [])
    listed = context.client.list_projects(context.workspace_id, initiative_id=found["initiative_id"]) if members else []
    projects = [project for project in listed if project["project_id"] in members]
    if projects:
        output.console.print()
        output.table(
            ["PROJECT", "STATUS", "HEALTH", "DONE"],
            [[p["name"], p["status"], p.get("health") or "", _progress(p.get("counts") or {})] for p in projects],
            "",
        )
    output.console.print()
    output.console.print(f"[dim]{url}[/dim]", highlight=False)


@initiative_app.command("create")
def initiative_create(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="Initiative name.")],
    description: Annotated[str | None, typer.Option("--description", "-d", help="Markdown description.")] = None,
    owner: Annotated[str | None, typer.Option("--owner", help="`me`, an email, a name or a user id.")] = None,
    status: Annotated[InitiativeStatus | None, typer.Option("--status", help="Defaults to planned.")] = None,
    start: Annotated[str | None, typer.Option("--start", help="Start date, YYYY-MM-DD.")] = None,
    target: Annotated[str | None, typer.Option("--target", help="Target date, YYYY-MM-DD.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """Create an initiative with no projects yet."""
    context = _state(ctx).context()
    body: InitiativeCreate = {"name": name}
    if description is not None:
        body["description"] = description
    if owner:
        body["owner_id"] = context.user_id(owner)
    if status:
        body["status"] = status.value
    if start:
        body["start_date"] = start
    if target:
        body["target_date"] = target
    created = context.client.create_initiative(context.workspace_id, body)
    if as_json:
        output.print_json(created)
        return
    output.success(f"Created initiative {created['name']}")
    output.console.print(context.initiative_url(created["initiative_id"]), highlight=False)


@initiative_app.command("edit")
def initiative_edit(
    ctx: typer.Context,
    initiative: Annotated[str, typer.Argument(help="Initiative name or id.")],
    name: Annotated[str | None, typer.Option("--name", help="New name.")] = None,
    description: Annotated[str | None, typer.Option("--description", "-d", help="Markdown description.")] = None,
    owner: Annotated[
        str | None, typer.Option("--owner", help="`me`, an email, a name, a user id, or `none` to clear.")
    ] = None,
    status: Annotated[InitiativeStatus | None, typer.Option("--status", help="New status.")] = None,
    start: Annotated[str | None, typer.Option("--start", help="Start date, YYYY-MM-DD, or `none`.")] = None,
    target: Annotated[str | None, typer.Option("--target", help="Target date, YYYY-MM-DD, or `none`.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """Change an initiative; only the options given are changed."""
    context = _state(ctx).context()
    body: InitiativeUpdate = {}
    if name is not None:
        body["name"] = name
    if description is not None:
        body["description"] = description
    if owner is not None:
        body["owner_id"] = None if owner.strip().lower() == "none" else context.user_id(owner)
    if status:
        body["status"] = status.value
    if start is not None:
        body["start_date"] = None if start.strip().lower() == "none" else start
    if target is not None:
        body["target_date"] = None if target.strip().lower() == "none" else target
    if not body:
        raise typer.BadParameter("Give at least one option to change.")
    initiative_id = context.initiative(initiative)["initiative_id"]
    updated = context.client.update_initiative(context.workspace_id, initiative_id, body)
    if as_json:
        output.print_json(updated)
        return
    output.success(f"Updated initiative {updated['name']}")


@initiative_app.command("delete")
def initiative_delete(
    ctx: typer.Context,
    initiative: Annotated[str, typer.Argument(help="Initiative name or id.")],
) -> None:
    """Delete an initiative; its projects stay, outside any initiative."""
    context = _state(ctx).context()
    found = context.initiative(initiative)
    context.client.delete_initiative(context.workspace_id, found["initiative_id"])
    output.success(f"Deleted initiative {found['name']}")


@initiative_app.command("add")
def initiative_add(
    ctx: typer.Context,
    initiative: Annotated[str, typer.Argument(help="Initiative name or id.")],
    project: Annotated[str, typer.Argument(help="Project name or id.")],
) -> None:
    """Put a project in an initiative, moving it out of any other."""
    context = _state(ctx).context()
    found = context.initiative(initiative)
    moved = context.client.add_initiative_project(
        context.workspace_id, found["initiative_id"], context.project(project)["project_id"]
    )
    output.success(f"Added {moved['name']} to {found['name']}")


@initiative_app.command("remove")
def initiative_remove(
    ctx: typer.Context,
    initiative: Annotated[str, typer.Argument(help="Initiative name or id.")],
    project: Annotated[str, typer.Argument(help="Project name or id.")],
) -> None:
    """Take a project out of an initiative."""
    context = _state(ctx).context()
    found = context.initiative(initiative)
    moved = context.client.remove_initiative_project(
        context.workspace_id, found["initiative_id"], context.project(project)["project_id"]
    )
    output.success(f"Removed {moved['name']} from {found['name']}")


@initiative_app.command("updates")
def initiative_updates(
    ctx: typer.Context,
    initiative: Annotated[str, typer.Argument(help="Initiative name or id.")],
    limit: Annotated[int | None, typer.Option("--limit", "-n", help="At most this many.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """List an initiative's updates, newest first."""
    context = _state(ctx).context()
    found = context.initiative(initiative)
    updates = context.client.list_initiative_updates(context.workspace_id, found["initiative_id"], limit=limit)
    if as_json:
        output.print_json(updates)
        return
    people = context.member_names() if updates else {}
    rows = [
        [u["created_at"][:10], u["health"], people.get(u["author_id"], u["author_id"]), u["body"].splitlines()[0]]
        for u in updates
    ]
    output.table(["DATE", "HEALTH", "AUTHOR", "UPDATE"], rows, "No updates.")


@initiative_app.command("post-update")
def initiative_post_update(
    ctx: typer.Context,
    initiative: Annotated[str, typer.Argument(help="Initiative name or id.")],
    body: Annotated[str, typer.Argument(help="Markdown update.")],
    health: Annotated[Health, typer.Option("--health", help="How the initiative is tracking.")] = Health.on_track,
    as_json: JsonFlag = False,
) -> None:
    """Post an update on an initiative, which sets its health."""
    context = _state(ctx).context()
    found = context.initiative(initiative)
    posted = context.client.create_initiative_update(
        context.workspace_id, found["initiative_id"], {"body": body, "health": health.value}
    )
    if as_json:
        output.print_json(posted)
        return
    output.success(f"Posted a {health.value.replace('_', ' ')} update on {found['name']}")


BAR_WIDTH = 24


def _bar(value: int, largest: int) -> str:
    """A text bar scaled to the largest value, so the table reads as a chart."""
    if largest <= 0 or value <= 0:
        return ""
    return "\u2588" * max(1, round(BAR_WIDTH * value / largest))


@app.command("insights")
def insights(
    ctx: typer.Context,
    team: Annotated[str | None, typer.Option("--team", "-t", help="Team key prefix, name or id.")] = None,
    view: Annotated[str | None, typer.Option("--view", help="A saved view id; its team and filter apply too.")] = None,
    group_by: Annotated[Dimension, typer.Option("--group-by", "-g", help="What each bar is.")] = Dimension.status,
    segment_by: Annotated[Dimension | None, typer.Option("--segment-by", help="What splits each bar.")] = None,
    measure: Annotated[
        str, typer.Option("--measure", "-m", help="count or points.", callback=_one_of(MEASURES))
    ] = "count",
    assignee: Annotated[
        str | None, typer.Option("--assignee", "-a", help="`me`, `none`, an email, a name or a user id.")
    ] = None,
    status: Annotated[
        list[str] | None, typer.Option("--status", "-s", help="Status name or category; repeat for several.")
    ] = None,
    label: Annotated[list[str] | None, typer.Option("--label", "-l", help="Label name; repeat for several.")] = None,
    cycle: Annotated[str | None, typer.Option("--cycle", "-c", help="`current`, `none`, a name or an id.")] = None,
    project: Annotated[str | None, typer.Option("--project", "-p", help="Project name, id or `none`.")] = None,
    priority: Annotated[list[Priority] | None, typer.Option("--priority", help="Repeat for several.")] = None,
    open_only: Annotated[bool, typer.Option("--open", help="Leave out completed and cancelled issues.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Break issues down by status, assignee, priority, label, project, cycle or estimate."""
    context = _state(ctx).context()
    teams = context.scoped_teams(team)
    params: dict[str, Any] = {"group_by": group_by.value, "measure": measure}
    if segment_by:
        params["segment_by"] = segment_by.value
    if team:
        params["team_id"] = teams[0]["id"]
    if view:
        params["view_id"] = view
    if assignee:
        params["assignee_id"] = [context.user_filter(assignee)]
    if status:
        categories, ids = context.status_filter(teams, status)
        if categories:
            params["status_category"] = categories
        if ids:
            params["status_id"] = ids
    elif open_only:
        params["status_category"] = list(OPEN_CATEGORIES)
    if label:
        params["label_id"] = context.label_ids(teams, label)
    if cycle:
        params["cycle_id"] = context.cycle_ids(teams, cycle)
    if project:
        params["project_id"] = [context.project_filter(project)]
    if priority:
        params["priority"] = [item.value for item in priority]
    found = context.client.get_insights(context.workspace_id, params)
    if as_json:
        output.print_json(found)
        return
    groups = found["groups"]
    largest = max((group.get("value", 0) for group in groups), default=0)
    rows: list[list[Any]] = []
    for group in groups:
        value = group.get("value", 0)
        rows.append([group["label"], value, group.get("issue_count", 0), _bar(value, largest)])
        for segment in group.get("segments") or []:
            rows.append([f"  {segment['label']}", segment.get("value", 0), segment.get("issue_count", 0), ""])
    unit = "POINTS" if measure == "points" else "COUNT"
    output.table([group_by.value.upper().replace("_", " "), unit, "ISSUES", ""], rows, "No issues match.")
    if groups:
        output.console.print(f"[dim]{found['total']} {unit.lower()} over {found['issue_count']} issues[/dim]")
    if found.get("truncated"):
        output.err_console.print(
            f"Only the first {found.get('row_cap')} issues were counted. Narrow the filter for exact figures.",
            style="yellow",
        )


CHANNEL_EVENTS = (
    "issue_created",
    "issue_status_changed",
    "issue_completed",
    "issue_assigned",
    "comment_created",
    "project_update_posted",
    "project_update_due",
    "standup_digest",
    "initiative_update_posted",
    "cycle_started",
    "cycle_completed",
)

CHANNEL_COLUMNS = ["LABEL", "PROVIDER", "URL", "EVENTS", "STATE", "ID"]

EventsOption = Annotated[
    list[str] | None,
    typer.Option("--event", "-e", help=f"An event to post; repeat for several. One of {', '.join(CHANNEL_EVENTS)}."),
]


def _channel_state(channel: ChannelRead) -> str:
    """On, off, or off because the channel answered gone."""
    if channel["enabled"]:
        return "on"
    return "off (gone)" if channel.get("disabled_reason") else "off"


def _channel_rows(channels: list[ChannelRead]) -> list[list[Any]]:
    """Table rows for channels."""
    return [
        [
            channel["label"],
            channel["provider"],
            channel["url_hint"],
            ", ".join(channel["events"]),
            _channel_state(channel),
            channel["channel_id"],
        ]
        for channel in channels
    ]


def _channel_events(events: list[str] | None) -> list[str] | None:
    """The chosen events, refusing a name the API does not know."""
    if events is None:
        return None
    unknown = [event for event in events if event not in CHANNEL_EVENTS]
    if unknown:
        raise ConfigError(f"Unknown event {unknown[0]!r}. Events: {', '.join(CHANNEL_EVENTS)}.")
    return events


def _find_channel(context: Context, team_id: str, ref: str) -> ChannelRead:
    """One channel by id or label."""
    channels = context.client.list_channels(context.workspace_id, team_id)
    wanted = ref.casefold()
    found = next(
        (ch for ch in channels if ref == ch["channel_id"] or (ch["label"] and wanted == ch["label"].casefold())),
        None,
    )
    if found is None:
        names = ", ".join(ch["label"] or ch["channel_id"] for ch in channels) or "none"
        raise ResolveError(f"No channel matches {ref!r}. Channels: {names}.")
    return found


@channel_app.command("list")
def channel_list(ctx: typer.Context, team: TeamOption, as_json: JsonFlag = False) -> None:
    """List the channels a team posts to, with their events and state. Needs team admin."""
    context = _state(ctx).context()
    channels = context.client.list_channels(context.workspace_id, context.team(team)["id"])
    if as_json:
        output.print_json(channels)
        return
    output.table(CHANNEL_COLUMNS, _channel_rows(channels), "No channels.")


@channel_app.command("add")
def channel_add(
    ctx: typer.Context,
    team: TeamOption,
    events: EventsOption = None,
    label: Annotated[str, typer.Option("--label", help="A name for the channel, such as #eng.")] = "",
    url_stdin: Annotated[bool, typer.Option("--url-stdin", help="Read the webhook URL from stdin.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Post a team's notifications to a Slack or Discord webhook URL. Needs team admin.

    The URL is prompted for without echo, or read from stdin with --url-stdin, so it
    stays out of shell history.
    """
    chosen = _channel_events(events)
    if not chosen:
        raise ConfigError("Pass at least one --event.")
    url = sys.stdin.read().strip() if url_stdin else typer.prompt("Webhook URL", hide_input=True).strip()
    context = _state(ctx).context()
    body = cast(ChannelCreate, {"url": url, "label": label, "events": chosen})
    created = context.client.create_channel(context.workspace_id, context.team(team)["id"], body)
    if as_json:
        output.print_json(created)
        return
    output.success(f"Added {created['label'] or created['url_hint']}.")


@channel_app.command("edit")
def channel_edit(
    ctx: typer.Context,
    channel: Annotated[str, typer.Argument(help="Channel label or id.")],
    team: TeamOption,
    events: EventsOption = None,
    label: Annotated[str | None, typer.Option("--label", help="A new name.")] = None,
    enabled: Annotated[bool | None, typer.Option("--on/--off", help="Turn the channel on or off.")] = None,
    new_url: Annotated[bool, typer.Option("--new-url", help="Prompt for a replacement webhook URL.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Change a channel's events, label, URL or whether it is on. Needs team admin."""
    patch: dict[str, Any] = compact({"label": label, "events": _channel_events(events), "enabled": enabled})
    if new_url:
        patch["url"] = typer.prompt("Webhook URL", hide_input=True).strip()
    if not patch:
        raise ConfigError("Nothing to change. Pass --event, --label, --on, --off or --new-url.")
    context = _state(ctx).context()
    team_id = context.team(team)["id"]
    found = _find_channel(context, team_id, channel)
    updated = context.client.update_channel(
        context.workspace_id, team_id, found["channel_id"], cast(ChannelUpdate, patch)
    )
    if as_json:
        output.print_json(updated)
        return
    output.success(f"Updated {updated['label'] or updated['url_hint']}.")


@channel_app.command("delete")
def channel_delete(
    ctx: typer.Context,
    channel: Annotated[str, typer.Argument(help="Channel label or id.")],
    team: TeamOption,
) -> None:
    """Stop posting to a channel and forget its URL. Needs team admin."""
    context = _state(ctx).context()
    team_id = context.team(team)["id"]
    found = _find_channel(context, team_id, channel)
    context.client.delete_channel(context.workspace_id, team_id, found["channel_id"])
    output.success(f"Deleted {found['label'] or found['url_hint']}.")


@channel_app.command("test")
def channel_test(
    ctx: typer.Context,
    channel: Annotated[str, typer.Argument(help="Channel label or id.")],
    team: TeamOption,
    as_json: JsonFlag = False,
) -> None:
    """Post a test message to a channel now and show what it answered. Needs team admin."""
    context = _state(ctx).context()
    team_id = context.team(team)["id"]
    found = _find_channel(context, team_id, channel)
    result = context.client.test_channel(context.workspace_id, team_id, found["channel_id"])
    if as_json:
        output.print_json(result)
        return
    if result["delivered"]:
        output.success(f"Delivered, HTTP {result['status_code']}.")
        return
    output.error(f"Not delivered: {result.get('error') or result['status_code']}.")
    raise typer.Exit(1)


TeamFlag = Annotated[str, typer.Option("--team", "-t", help="Team key prefix, name or id.")]
SOURCE_NAMES = {"github_deployment": "GitHub", "api": "API", "manual": "Manual"}


def _short_sha(sha: str | None) -> str:
    """The first seven characters of a commit, as git prints it."""
    return (sha or "")[:7]


def _release_rows(releases: list[ReleaseRead]) -> list[list[Any]]:
    """Table rows for releases, newest first as the server returns them."""
    rows = []
    for release in releases:
        stage = release.get("current_stage") or {}
        rows.append(
            [
                release["name"],
                release.get("version") or "",
                stage.get("name", ""),
                release["issue_count"],
                SOURCE_NAMES.get(release["source"], release["source"]),
                _short_sha(release.get("sha")),
                release["created_at"][:10],
            ]
        )
    return rows


def _git_messages(git_range: str) -> list[str]:
    """Each commit message in a git range such as `v1.2.0..HEAD`, read from the working copy."""
    try:
        result = subprocess.run(
            ["git", "log", "--format=%B%x00", git_range],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        raise ResolveError(f"Could not read git log for {git_range}: {detail}") from exc
    return [message.strip() for message in result.stdout.split("\0") if message.strip()]


def _pull_number(number: int | None) -> str:
    """A pull request number as `#n`, or nothing when the release came from no pull request."""
    return f"#{number}" if number else ""


def _print_release(context: Context, team: TeamRead, release: ReleaseDetailRead) -> None:
    """A release's fields, stages, issues and link."""
    output.console.print(f"[bold]{release['name']}[/bold]", highlight=False)
    stage = release.get("current_stage") or {}
    repository = release.get("repository") or ""
    sha = _short_sha(release.get("sha"))
    fields = [
        ("Team", team["key_prefix"]),
        ("Version", release.get("version") or ""),
        ("Stage", stage.get("name", "")),
        ("Source", SOURCE_NAMES.get(release["source"], release["source"])),
        ("Commit", f"{repository}@{sha}" if repository and sha else sha),
        ("Link", release.get("url") or ""),
        ("Pull", release.get("pr_url") or _pull_number(release.get("pr_number"))),
        ("GitHub", release.get("github_release_url") or ""),
        ("Created", release["created_at"]),
    ]
    for name, value in fields:
        if value:
            output.console.print(f"[dim]{name:<9}[/dim] {value}", highlight=False)
    if release["stages"]:
        output.console.print()
        for reached in release["stages"]:
            environment = reached.get("environment")
            where = f" ({environment})" if environment else ""
            output.console.print(f"  {reached['name']}{where}  [dim]{reached['reached_at']}[/dim]", highlight=False)
    if release.get("description"):
        output.console.print()
        output.console.print(output.Markdown(release.get("description") or ""))
    if release["notes"]:
        output.console.print()
        output.console.print(release["notes"], highlight=False)
    parent = release.get("included_in_release")
    if parent:
        output.console.print()
        output.console.print(f"[dim]Included in[/dim] {parent['name']}", highlight=False)
    included = release.get("included_releases") or []
    if included:
        output.console.print()
        output.console.print("[bold]Included releases[/bold]", highlight=False)
        for child in included:
            pull = _pull_number(child.get("pr_number"))
            suffix = f"  [dim]{pull}[/dim]" if pull else ""
            output.console.print(f"  {child['name']}{suffix}", highlight=False)
    skipped = release.get("skipped_issues") or []
    if skipped:
        output.console.print()
        output.console.print(f"[yellow]No issue found for: {', '.join(skipped)}[/yellow]", highlight=False)
    output.console.print()
    output.console.print(f"[dim]{context.release_url(team, release['release_id'])}[/dim]", highlight=False)


ProjectOption = Annotated[str | None, typer.Option("--project", "-p", help="Parent project name or id.")]

InitiativeOption = Annotated[str | None, typer.Option("--initiative", "-i", help="Parent initiative name or id.")]


def _document_parent(context: Context, project: str | None, initiative: str | None) -> tuple[str, str, str]:
    """The parent kind, id and name a document command names, exactly one of the two."""
    if bool(project) == bool(initiative):
        raise typer.BadParameter("Pass exactly one of --project or --initiative.")
    if project:
        found = context.project(project)
        return "project", found["project_id"], found["name"]
    chosen = context.initiative(initiative or "")
    return "initiative", chosen["initiative_id"], chosen["name"]


@document_app.command("list")
def document_list(
    ctx: typer.Context,
    project: ProjectOption = None,
    initiative: InitiativeOption = None,
    as_json: JsonFlag = False,
) -> None:
    """List a project's or an initiative's documents, most recently edited first."""
    context = _state(ctx).context()
    kind, parent_id, _ = _document_parent(context, project, initiative)
    documents = context.client.list_documents(context.workspace_id, kind, parent_id)
    if as_json:
        output.print_json(documents)
        return
    people = context.member_names() if documents else {}
    rows = [
        [
            document["title"],
            people.get(document["updated_by"], document["updated_by"]),
            document["updated_at"][:10],
            document["document_id"],
        ]
        for document in documents
    ]
    output.table(["TITLE", "EDITED BY", "UPDATED", "ID"], rows, "No documents.")


@document_app.command("view")
def document_view(
    ctx: typer.Context,
    document_id: Annotated[str, typer.Argument(help="Document id.")],
    web: Annotated[bool, typer.Option("--web", help="Open the document in the browser.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Show a document's Markdown, or open it in the browser with --web."""
    context = _state(ctx).context()
    if web:
        _open(context.document_url(document_id))
        return
    found = context.client.get_document(context.workspace_id, document_id)
    if as_json:
        output.print_json(found)
        return
    people = context.member_names()
    output.console.print(f"[bold]{found['title']}[/bold]", highlight=False)
    output.console.print(
        f"[dim]{found.get('parent_name') or found['parent_id']}, edited by "
        f"{people.get(found['updated_by'], found['updated_by'])} on {found['updated_at'][:10]}[/dim]",
        highlight=False,
    )
    if found.get("body"):
        output.console.print()
        output.console.print(output.Markdown(found.get("body") or ""))


@document_app.command("create")
def document_create(
    ctx: typer.Context,
    title: Annotated[str, typer.Argument(help="Document title.")],
    project: ProjectOption = None,
    initiative: InitiativeOption = None,
    body: Annotated[str | None, typer.Option("--body", "-b", help="The document in Markdown.")] = None,
    body_file: Annotated[
        Path | None, typer.Option("--body-file", "-F", help="Read the document from a file, or - for stdin.")
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Write a new document under a project or an initiative."""
    context = _state(ctx).context()
    kind, parent_id, parent_name = _document_parent(context, project, initiative)
    payload: DocumentCreate = {"title": title}
    text = _read_body(body, body_file)
    if text is not None:
        payload["body"] = text
    created = context.client.create_document(context.workspace_id, kind, parent_id, payload)
    if as_json:
        output.print_json(created)
        return
    output.success(f"Created {created['title']} in {parent_name}")
    output.console.print(context.document_url(created["document_id"]), highlight=False)


@document_app.command("edit")
def document_edit(
    ctx: typer.Context,
    document_id: Annotated[str, typer.Argument(help="Document id.")],
    title: Annotated[str | None, typer.Option("--title", help="New title.")] = None,
    body: Annotated[str | None, typer.Option("--body", "-b", help="New Markdown body.")] = None,
    body_file: Annotated[
        Path | None, typer.Option("--body-file", "-F", help="Read the new body from a file, or - for stdin.")
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Rename or rewrite a document; the earlier text stays in its history."""
    context = _state(ctx).context()
    payload: DocumentPatch = {}
    if title is not None:
        payload["title"] = title
    text = _read_body(body, body_file)
    if text is not None:
        payload["body"] = text
    if not payload:
        raise typer.BadParameter("Give at least one option to change.")
    updated = context.client.update_document(context.workspace_id, document_id, payload)
    if as_json:
        output.print_json(updated)
        return
    output.success(f"Updated {updated['title']}")


@document_app.command("delete")
def document_delete(
    ctx: typer.Context,
    document_id: Annotated[str, typer.Argument(help="Document id.")],
) -> None:
    """Delete a document and its version history."""
    context = _state(ctx).context()
    context.client.delete_document(context.workspace_id, document_id)
    output.success(f"Deleted document {document_id}")


@release_app.command("list")
def release_list(
    ctx: typer.Context,
    team: TeamFlag,
    limit: Annotated[int, typer.Option("--limit", "-L", help="Most releases to show.")] = 30,
    show_included: Annotated[
        bool, typer.Option("--all", "-a", help="Also list releases a promotion carried to a later stage.")
    ] = False,
    as_json: JsonFlag = False,
) -> None:
    """List a team's releases, newest first, leaving out those a promotion carried unless --all."""
    context = _state(ctx).context()
    chosen = context.team(team)
    releases = context.client.list_releases(
        context.workspace_id, chosen["id"], limit=limit, show_included=show_included
    )
    if as_json:
        output.print_json(releases)
        return
    columns = ["NAME", "VERSION", "STAGE", "ISSUES", "SOURCE", "SHA", "CREATED"]
    output.table(columns, _release_rows(releases), "No releases.")


@release_app.command("view")
def release_view(
    ctx: typer.Context,
    release: Annotated[str, typer.Argument(help="Release name or id.")],
    team: TeamFlag,
    web: Annotated[bool, typer.Option("--web", help="Open the release in the browser.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Show a release with its stages and issues, or open it in the browser with --web."""
    context = _state(ctx).context()
    chosen = context.team(team)
    release_id = context.release_id(chosen, release)
    if web:
        _open(context.release_url(chosen, release_id))
        return
    found = context.client.get_release(context.workspace_id, chosen["id"], release_id)
    if as_json:
        output.print_json(found)
        return
    _print_release(context, chosen, found)


@release_app.command("create")
def release_create(
    ctx: typer.Context,
    team: TeamFlag,
    name: Annotated[str | None, typer.Option("--name", help="Defaults to the date and short sha.")] = None,
    version: Annotated[str | None, typer.Option("--version", help="A version label such as 1.4.0.")] = None,
    stage: Annotated[str | None, typer.Option("--stage", help="Stage reached; defaults to the first.")] = None,
    sha: Annotated[str | None, typer.Option("--sha", help="The commit shipped. One release per sha.")] = None,
    previous_sha: Annotated[str | None, typer.Option("--previous-sha", help="The commit shipped before.")] = None,
    repository: Annotated[str | None, typer.Option("--repository", help="owner/name of the repository.")] = None,
    url: Annotated[str | None, typer.Option("--url", help="A link to the deploy or changelog.")] = None,
    environment: Annotated[str | None, typer.Option("--environment", help="Where it was deployed.")] = None,
    description: Annotated[str | None, typer.Option("--description", "-d", help="Markdown notes.")] = None,
    issues: Annotated[
        list[str] | None, typer.Option("--issue", "-i", help="Issue key to include; repeat for more.")
    ] = None,
    git_range: Annotated[
        str | None,
        typer.Option("--git-range", help="Include issues mentioned in the commits of a range such as v1.2.0..HEAD."),
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Record a release. Recording the same --sha again advances that release instead."""
    context = _state(ctx).context()
    chosen = context.team(team)
    body = cast(
        ReleaseCreate,
        compact(
            {
                "name": name,
                "version": version,
                "stage": stage,
                "sha": sha,
                "previous_sha": previous_sha,
                "repository": repository,
                "url": url,
                "environment": environment,
                "description": description,
                "issues": [ref.upper() for ref in issues] if issues else None,
                "commit_messages": _git_messages(git_range) if git_range else None,
            }
        ),
    )
    found = context.client.create_release(context.workspace_id, chosen["id"], body)
    if as_json:
        output.print_json(found)
        return
    reached = (found.get("current_stage") or {}).get("name", "")
    output.success(f"{found['name']} at {reached} with {found['issue_count']} issues")
    skipped = found.get("skipped_issues") or []
    if skipped:
        output.success(f"No issue found for: {', '.join(skipped)}")
    output.console.print(f"[dim]{context.release_url(chosen, found['release_id'])}[/dim]", highlight=False)


@release_app.command("advance")
def release_advance(
    ctx: typer.Context,
    release: Annotated[str, typer.Argument(help="Release name or id.")],
    stage: Annotated[str, typer.Argument(help="Stage name or id the release reached.")],
    team: TeamFlag,
    environment: Annotated[str | None, typer.Option("--environment", help="Where it was deployed.")] = None,
    url: Annotated[str | None, typer.Option("--url", help="A link to the deploy.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """Mark a release as having reached a stage, such as Production."""
    context = _state(ctx).context()
    chosen = context.team(team)
    release_id = context.release_id(chosen, release)
    body = cast(Any, compact({"stage": stage, "environment": environment, "url": url}))
    found = context.client.advance_release(context.workspace_id, chosen["id"], release_id, body)
    if as_json:
        output.print_json(found)
        return
    reached = (found.get("current_stage") or {}).get("name", stage)
    output.success(f"{found['name']} reached {reached}")


def _stage_settings(specs: list[str], option: str) -> dict[str, str]:
    """`Stage=value` options keyed by the stage name folded, so a setting finds its stage case-insensitively."""
    settings: dict[str, str] = {}
    for spec in specs:
        stage_name, separator, value = spec.partition("=")
        if not separator or not stage_name.strip():
            raise typer.BadParameter(f"{option} takes Stage=value, not {spec!r}")
        settings[stage_name.strip().casefold()] = value.strip()
    return settings


def _stage_names(specs: list[str]) -> set[str]:
    """Stage names given to a repeatable stage option, folded."""
    return {spec.strip().casefold() for spec in specs if spec.strip()}


def _carry_settings(entry: PipelineStageWrite, stage: PipelineStageRead) -> None:
    """Keep a stage's status and publishing settings when its stages are written back."""
    if stage.get("status_id"):
        entry["status_id"] = stage.get("status_id")
    if stage.get("publish_github_release"):
        entry["publish_github_release"] = True


@release_app.command("pipeline")
def release_pipeline(
    ctx: typer.Context,
    team: TeamFlag,
    stages: Annotated[
        list[str] | None,
        typer.Option(
            "--stage",
            help="Replace the stages in order, as Name or Name=env1,env2 for GitHub environments. Needs team admin.",
        ),
    ] = None,
    statuses: Annotated[
        list[str] | None,
        typer.Option(
            "--status",
            help="Stage=Status moves a release's issues forward to that status on reaching the stage; Stage= clears.",
        ),
    ] = None,
    publish: Annotated[
        list[str] | None,
        typer.Option("--publish", help="A stage that publishes a GitHub Release when a deployment reaches it."),
    ] = None,
    no_publish: Annotated[
        list[str] | None,
        typer.Option("--no-publish", help="A stage that stops publishing GitHub Releases."),
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Show a team's release stages, or change them with --stage, --status and --publish."""
    context = _state(ctx).context()
    chosen = context.team(team)
    status_settings = _stage_settings(statuses or [], "--status")
    publishing = _stage_names(publish or [])
    stopping = _stage_names(no_publish or [])
    if publishing & stopping:
        raise typer.BadParameter("a stage cannot be in both --publish and --no-publish")
    if stages or status_settings or publishing or stopping:
        current = context.client.get_release_pipeline(context.workspace_id, chosen["id"])
        existing = {stage["name"].casefold(): stage for stage in current["stages"]}
        written: list[PipelineStageWrite] = []
        if stages:
            for spec in stages:
                stage_name, _, envs = spec.partition("=")
                entry: PipelineStageWrite = {
                    "name": stage_name.strip(),
                    "github_environments": [env.strip() for env in envs.split(",") if env.strip()],
                }
                kept = existing.get(stage_name.strip().casefold())
                if kept:
                    entry["stage_id"] = kept["stage_id"]
                    _carry_settings(entry, kept)
                written.append(entry)
        else:
            for stage in current["stages"]:
                entry = {
                    "stage_id": stage["stage_id"],
                    "name": stage["name"],
                    "github_environments": stage["github_environments"],
                }
                _carry_settings(entry, stage)
                written.append(entry)
        named = {entry["name"].casefold() for entry in written}
        unknown = sorted((set(status_settings) | publishing | stopping) - named)
        if unknown:
            raise typer.BadParameter(f"No stage named {', '.join(unknown)}")
        for entry in written:
            folded = entry["name"].casefold()
            if folded in status_settings:
                entry["status_id"] = status_settings[folded] or None
            if folded in publishing:
                entry["publish_github_release"] = True
            if folded in stopping:
                entry["publish_github_release"] = False
        pipeline = context.client.set_release_pipeline(context.workspace_id, chosen["id"], {"stages": written})
    else:
        pipeline = context.client.get_release_pipeline(context.workspace_id, chosen["id"])
    if as_json:
        output.print_json(pipeline)
        return
    names: dict[str, str] = {}
    if any(stage.get("status_id") for stage in pipeline["stages"]):
        found = context.client.list_statuses(context.workspace_id, chosen["id"])
        names = {status["id"]: status["name"] for status in found}
    rows = [
        [
            stage["name"],
            ", ".join(stage["github_environments"]),
            names.get(stage.get("status_id") or "", stage.get("status_id") or ""),
            "yes" if stage.get("publish_github_release") else "",
            stage["stage_id"],
        ]
        for stage in pipeline["stages"]
    ]
    output.table(["STAGE", "GITHUB ENVIRONMENTS", "MOVES TO", "PUBLISHES", "ID"], rows, "No stages.")
    if not pipeline["configured"]:
        output.console.print("[dim]Using the default pipeline.[/dim]", highlight=False)


@release_app.command("backfill")
def release_backfill(
    ctx: typer.Context,
    team: TeamFlag,
    repository: Annotated[
        str | None,
        typer.Option("--repository", help="owner/name or id; defaults to the team's pinned repositories."),
    ] = None,
    environment: Annotated[str, typer.Option("--environment", help="The GitHub environment to read.")] = "production",
    batch: Annotated[int, typer.Option("--batch", min=1, max=10, help="Deployments per request.")] = 5,
    cursor: Annotated[
        str | None, typer.Option("--cursor", help="Continue from the cursor a stopped backfill printed.")
    ] = None,
    deployment_ids: Annotated[
        list[int] | None,
        typer.Option(
            "--deployment-id",
            min=1,
            help="Retry only this deployment, such as one a page could not read; repeat for more.",
        ),
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Rebuild a team's releases from past successful GitHub deployments, newest first. Needs team admin.

    Stops when the server pauses to keep the GitHub App's API budget for live sync,
    or when a request makes no progress, printing why and the cursor to continue from.
    With --deployment-id it retries only those deployments, in one request. A repository
    that records releases from tags or GitHub Releases is rebuilt from its matching tags,
    counted as deployments read.
    """
    context = _state(ctx).context()
    chosen = context.team(team)
    paused: str | None = None
    created = updated = scanned = 0
    release_ids: list[str] = []
    unreadable: list[int] = []
    while True:
        body = cast(
            ReleaseBackfill,
            compact(
                {
                    "repository": repository,
                    "environment": environment,
                    "limit": batch,
                    "cursor": cursor,
                    "deployment_ids": deployment_ids or None,
                }
            ),
        )
        result = context.client.backfill_releases(context.workspace_id, chosen["id"], body)
        created += result["releases_created"]
        updated += result["releases_updated"]
        scanned += result["deployments_scanned"]
        release_ids.extend(result["release_ids"])
        unreadable.extend(result.get("unreadable_deployment_ids") or [])
        if not as_json:
            output.console.print(
                f"[dim]{scanned} deployments read, {created} releases created, {updated} updated[/dim]",
                highlight=False,
            )
        cursor = result.get("next_cursor")
        if not cursor:
            break
        if result.get("resume_after") or result.get("stalled"):
            paused = result.get("message") or "Paused to keep the GitHub App's API budget for live sync."
            break
    if as_json:
        output.print_json(
            {
                "team_id": chosen["id"],
                "environment": environment,
                "deployments_scanned": scanned,
                "releases_created": created,
                "releases_updated": updated,
                "release_ids": release_ids,
                "next_cursor": cursor if paused else None,
                "unreadable_deployment_ids": unreadable,
                "message": paused,
            }
        )
        return
    if unreadable:
        retry = " ".join(f"--deployment-id {deployment_id}" for deployment_id in dict.fromkeys(unreadable))
        output.console.print(f"Could not read some deployments in time. Retry them with {retry}", highlight=False)
    if paused:
        output.console.print(f"{paused}\nContinue with --cursor {cursor}", highlight=False)
        return
    output.success(f"Backfilled {created + updated} releases from {scanned} {environment} deployments")


STANDUP_SECTIONS: tuple[tuple[str, str], ...] = (
    ("completed", "Completed"),
    ("started", "Started"),
    ("commented", "Commented on"),
    ("blocked", "Blocked"),
    ("overdue", "Overdue"),
    ("due_soon", "Due soon"),
)

STANDUP_WEEKDAYS = tuple(day.lower() for day in WEEKDAYS)

DateOption = Annotated[str | None, typer.Option("--date", "-d", help="Digest date as YYYY-MM-DD.")]


def _print_digest(digest: Mapping[str, Any]) -> None:
    """A digest as people read it: one block per person, issues grouped by project under each section."""
    console = output.console
    console.print(
        f"[bold]{digest['team_name']} standup, {digest['date']}[/bold] [dim]({digest['cadence']}, "
        f"{digest['send_time']} {digest['timezone']})[/dim]",
        highlight=False,
    )
    people = [person for person in digest.get("people") or [] if _has_lines(person)]
    if not people:
        console.print("Nothing happened in this window.", style="dim")
        return
    for person in people:
        console.print()
        console.print(f"[bold]{person['display_name'] or person['user_id']}[/bold]", highlight=False)
        if person.get("note"):
            console.print(f"  [italic]{person['note']}[/italic]", highlight=False)
        for field_name, title in STANDUP_SECTIONS:
            lines = person.get(field_name) or []
            if not lines:
                continue
            console.print(f"  [dim]{title}[/dim]", highlight=False)
            for project, group in _by_project(lines):
                if project:
                    console.print(f"    [dim]{project}[/dim]", highlight=False)
                indent = "      " if project else "    "
                for line in group:
                    extra = f" [dim]due {line['due_date']}[/dim]" if line.get("due_date") else ""
                    console.print(f"{indent}{line['key']}  {line['title']}{extra}", highlight=False)
        for update in person.get("project_updates") or []:
            console.print(
                f"  [dim]Project update[/dim] {update['project_name']} [dim]({update['health']})[/dim]",
                highlight=False,
            )


def _has_lines(person: Mapping[str, Any]) -> bool:
    """Whether a person carries anything worth a block."""
    return bool(person.get("note") or person.get("project_updates")) or any(
        person.get(field_name) for field_name, _ in STANDUP_SECTIONS
    )


def _by_project(lines: list[Any]) -> list[tuple[str, list[Any]]]:
    """Digest lines grouped by project name, issues with no project first."""
    groups: dict[str, list[Any]] = {}
    for line in lines:
        groups.setdefault(line.get("project_name") or "", []).append(line)
    return sorted(groups.items(), key=lambda pair: (pair[0] != "", pair[0].lower()))


@standup_app.callback()
def standup_root(
    ctx: typer.Context,
    team: Annotated[str | None, typer.Option("--team", "-t", help="Team key prefix, name or id.")] = None,
    date: DateOption = None,
    weekly: Annotated[
        bool, typer.Option("--weekly", help="Show the seven day window, whatever the team's cadence.")
    ] = False,
    web: Annotated[bool, typer.Option("--web", help="Open the standup page in the browser.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Show a team's standup digest for a date, today when left out."""
    if ctx.invoked_subcommand is not None:
        return
    if not team:
        raise ConfigError("Pass --team to name the team whose standup to show.")
    context = _state(ctx).context()
    found = context.team(team)
    if web:
        suffix = f"?date={date}" if date else ""
        _open(f"{context.team_url(found['key_prefix'])}/standup{suffix}")
        return
    cadence = "weekly" if weekly else None
    digest = context.client.get_standup(context.workspace_id, found["id"], date=date, cadence=cadence)
    if as_json:
        output.print_json(digest)
        return
    _print_digest(digest)


@standup_app.command("note")
def standup_note(
    ctx: typer.Context,
    team: TeamOption,
    body: Annotated[str | None, typer.Argument(help="What you are on and what blocks you.")] = None,
    date: DateOption = None,
    clear: Annotated[bool, typer.Option("--clear", help="Remove your note instead.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Write your note for the team's next standup digest, or the one on --date."""
    if clear == bool(body):
        raise ConfigError("Pass the note text, or --clear to remove it.")
    context = _state(ctx).context()
    found = context.team(team)
    if clear:
        context.client.delete_standup_note(context.workspace_id, found["id"], date)
        output.success(f"Removed your standup note for {found['key_prefix']}.")
        return
    payload: dict[str, Any] = {"body": body}
    if date:
        payload["date"] = date
    note = context.client.put_standup_note(context.workspace_id, found["id"], cast(Any, payload))
    if as_json:
        output.print_json(note)
        return
    output.success(f"Saved your note for the {found['key_prefix']} standup of {note['date']}.")


@standup_app.command("settings")
def standup_settings(
    ctx: typer.Context,
    team: TeamOption,
    cadence: Annotated[str | None, typer.Option("--cadence", help="off, daily (weekdays) or weekly.")] = None,
    send_time: Annotated[str | None, typer.Option("--send-time", help="Local send time as HH:MM.")] = None,
    timezone: Annotated[str | None, typer.Option("--timezone", help="IANA timezone such as Europe/Berlin.")] = None,
    weekday: Annotated[str | None, typer.Option("--weekday", help="Weekly send day, such as monday.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """Show the team's standup schedule, or change it. Needs team admin to change."""
    if cadence is not None and cadence not in ("off", "daily", "weekly"):
        raise ConfigError("--cadence is off, daily or weekly.")
    if weekday is not None and weekday.lower() not in STANDUP_WEEKDAYS:
        raise ConfigError("--weekday is a day name such as monday.")
    context = _state(ctx).context()
    found = context.team(team)
    changes: dict[str, Any] = {
        name: value
        for name, value in (("cadence", cadence), ("send_time", send_time), ("timezone", timezone))
        if value is not None
    }
    if weekday is not None:
        changes["weekday"] = STANDUP_WEEKDAYS.index(weekday.lower())
    if changes:
        settings = context.client.update_standup_settings(context.workspace_id, found["id"], cast(Any, changes))
    else:
        settings = context.client.get_standup_settings(context.workspace_id, found["id"])
    if as_json:
        output.print_json(settings)
        return
    if settings["cadence"] == "off":
        output.success(
            f"The {found['key_prefix']} standup digest is off. Your next note lands on {settings['next_digest_date']}."
        )
        return
    when = "every weekday" if settings["cadence"] == "daily" else f"every {WEEKDAYS[settings['weekday']]}"
    output.success(
        f"The {found['key_prefix']} standup goes out {when} at {settings['send_time']} {settings['timezone']}. "
        f"Next digest {settings['next_digest_date']}."
    )


TEMPLATE_COLUMNS = ["NAME", "TITLE", "SCOPE", "DEFAULT", "ID"]


CHECKBOX_ANSWERS: dict[str, bool] = {
    "yes": True,
    "y": True,
    "true": True,
    "1": True,
    "on": True,
    "no": False,
    "n": False,
    "false": False,
    "0": False,
    "off": False,
}
"""The words a checkbox answer takes on the command line."""


def _form_field(fields: list[FormFieldBlueprint], ref: str) -> FormFieldBlueprint:
    """One question of a form by its key or its label, or a ConfigError naming the questions."""
    folded = ref.strip().casefold()
    for field_row in fields:
        if field_row["key"].casefold() == folded or field_row["label"].strip().casefold() == folded:
            return field_row
    known = ", ".join(f"{row['key']} ({row['label']})" for row in fields)
    raise ConfigError(f"The form has no question {ref}. Its questions: {known}.")


def _form_answer(field_row: FormFieldBlueprint, value: str) -> str | bool:
    """One answer typed on the command line, a checkbox's as true or false."""
    if field_row.get("type") != "checkbox":
        return value
    choice = CHECKBOX_ANSWERS.get(value.strip().casefold())
    if choice is None:
        raise ConfigError(f"{field_row['label']} is a checkbox; answer yes or no.")
    return choice


def _form_answers(template: TemplateRead | None, answers: list[str]) -> dict[str, str | bool] | None:
    """The `--answer` options as a form's answers by key, or a ConfigError naming what a form still needs.

    A template that is not a form takes no answers, and a form refuses a create
    that leaves a required question unanswered before it is sent.
    """
    fields = list(template.get("form_fields") or []) if template else []
    if not fields:
        if answers:
            name = template["name"] if template else None
            raise ConfigError(
                f"{name} is not a form template, so it takes no --answer."
                if name
                else "--answer needs a form template; pass --template."
            )
        return None
    held: dict[str, str | bool] = {}
    for raw in answers:
        ref, sep, value = raw.partition("=")
        if not sep or not ref.strip():
            raise ConfigError(f"Pass --answer as FIELD=VALUE, not {raw}.")
        field_row = _form_field(fields, ref)
        held[field_row["key"]] = _form_answer(field_row, value)
    missing = [
        row
        for row in fields
        if row.get("required")
        and (
            held.get(row["key"]) is not True
            if row.get("type") == "checkbox"
            else not str(held.get(row["key"], "")).strip()
        )
    ]
    if missing:
        needed = " ".join(f'--answer "{row["key"]}=..."' for row in missing)
        names = ", ".join(row["label"] for row in missing)
        raise ConfigError(f"{template['name'] if template else 'The form'} is a form; answer {names} with {needed}.")
    return held


def _find_template(context: Context, team_id: str | None, ref: str) -> TemplateRead:
    """One template a team offers, or a workspace template with no team, by name or id."""
    templates = context.client.list_templates(context.workspace_id, team_id)["templates"]
    for row in templates:
        if row["id"] == ref:
            return row
    folded = ref.strip().casefold()
    named = [row for row in templates if row["name"].casefold() == folded]
    if len(named) > 1:
        raise ConfigError(f"More than one template is named {ref}; pass its id.")
    if not named:
        raise ConfigError(f"No template named {ref}.")
    return named[0]


@template_app.command("list")
def template_list(
    ctx: typer.Context,
    team: OptionalTeam = None,
    shared: SharedFlag = False,
    as_json: JsonFlag = False,
) -> None:
    """List the templates a team offers, its own, its parent's and the workspace's, or the workspace set."""
    context = _state(ctx).context()
    listed = context.client.list_templates(context.workspace_id, _scope_team(context, team, shared))
    if as_json:
        output.print_json(listed)
        return
    default = listed.get("default_template_id")
    rows = [
        [
            row["name"],
            row.get("title") or "",
            row.get("scope") or "team",
            "yes" if row["id"] == default else "",
            row["id"],
        ]
        for row in listed["templates"]
    ]
    output.table(TEMPLATE_COLUMNS, rows, "No templates.")


@template_app.command("create")
def template_create(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="The template name shown in the picker.")],
    team: OptionalTeam = None,
    shared: SharedFlag = False,
    title: Annotated[str | None, typer.Option("--title", help="The default issue title.")] = None,
    body: Annotated[str | None, typer.Option("--body", "-b", help="The default description in Markdown.")] = None,
    body_file: Annotated[
        Path | None, typer.Option("--body-file", "-F", help="Read the description from a file, or - for stdin.")
    ] = None,
    priority: Annotated[Priority | None, typer.Option("--priority")] = None,
    label: Annotated[list[str] | None, typer.Option("--label", "-l", help="Label name; repeat for several.")] = None,
    as_json: JsonFlag = False,
) -> None:
    """Save a team template, or with --shared a workspace template every team offers."""
    context = _state(ctx).context()
    team_id = _scope_team(context, team, shared)
    payload = compact(
        {
            "name": name,
            "title": title,
            "body": _read_body(body, body_file),
            "priority": priority.value if priority else None,
        }
    )
    if label:
        if team_id is None:
            raise ConfigError("--label needs --team.")
        payload["label_ids"] = context.label_ids([context.team(team_id)], label)
    created = context.client.create_template(context.workspace_id, team_id, cast(TemplateCreate, payload))
    if as_json:
        output.print_json(created)
        return
    output.success(f"Created template {created['name']}.")


@template_app.command("delete")
def template_delete(
    ctx: typer.Context,
    template: Annotated[str, typer.Argument(help="Template name or id.")],
    team: OptionalTeam = None,
    shared: SharedFlag = False,
) -> None:
    """Delete one of a team's own templates, or with --shared a workspace template."""
    context = _state(ctx).context()
    team_id = _scope_team(context, team, shared)
    found = _find_template(context, team_id, template)
    if team_id is not None and found.get("team_id") != team_id:
        raise ConfigError(f"{found['name']} is inherited; delete it where it lives.")
    context.client.delete_template(context.workspace_id, team_id, found["id"])
    output.success(f"Deleted template {found['name']}.")


RECURRING_COLUMNS = ["TEMPLATE", "REPEATS", "AT", "NEXT RUN", "LAST ISSUE", "ID"]

FrequencyOption = Annotated[str | None, typer.Option("--every", help="daily, weekly or monthly.")]
IntervalOption = Annotated[int | None, typer.Option("--interval", help="Every N days, weeks or months.", min=1)]
WeekdayOption = Annotated[
    list[str] | None, typer.Option("--on", help="Weekly: a day name such as monday; repeat for several.")
]
DayOfMonthOption = Annotated[
    int | None, typer.Option("--day", help="Monthly: the day of the month; a short month runs on its last day.")
]
TimeOption = Annotated[str | None, typer.Option("--at", help="Local time as HH:MM, 09:00 by default.")]
ZoneOption = Annotated[
    str | None, typer.Option("--timezone", help="IANA timezone; the team's standup timezone by default.")
]
StartsOption = Annotated[str | None, typer.Option("--starts", help="First local date as YYYY-MM-DD.")]


def _repeats(row: Mapping[str, Any]) -> str:
    """A schedule's rule as people read it, such as every 2 weeks on Mon, Fri."""
    interval = row.get("interval") or 1
    unit = {"daily": "day", "weekly": "week", "monthly": "month"}[row["frequency"]]
    text = f"every {unit}" if interval == 1 else f"every {interval} {unit}s"
    if row["frequency"] == "weekly":
        text += " on " + ", ".join(WEEKDAYS[day][:3] for day in row.get("weekdays") or [])
    if row["frequency"] == "monthly":
        text += f" on day {row.get('day_of_month')}"
    return text


def _recurring_rule(
    frequency: str | None,
    interval: int | None,
    weekdays: list[str] | None,
    day_of_month: int | None,
    at: str | None,
    timezone: str | None,
    starts: str | None,
) -> dict[str, Any]:
    """The rule fields a recurring create or update sends, weekday names read as numbers."""
    if frequency is not None and frequency not in ("daily", "weekly", "monthly"):
        raise ConfigError("--every is daily, weekly or monthly.")
    payload = compact(
        {
            "frequency": frequency,
            "interval": interval,
            "day_of_month": day_of_month,
            "time": at,
            "timezone": timezone,
            "starts_on": starts,
        }
    )
    if weekdays:
        days: list[int] = []
        for name in weekdays:
            folded = name.lower()
            matched = [
                index for index, day in enumerate(STANDUP_WEEKDAYS) if len(folded) >= 3 and day.startswith(folded)
            ]
            if not matched:
                raise ConfigError(f"--on {name} is not a day name such as monday.")
            days.append(matched[0])
        payload["weekdays"] = days
    return payload


def _print_recurring(found: Mapping[str, Any], row: Mapping[str, Any], verb: str) -> None:
    """Confirm a recurring issue change with when it next runs."""
    name = row.get("template_name") or row["template_id"]
    if row.get("paused"):
        output.success(f"{verb} {name} for {found['key_prefix']}, {_repeats(row)}. It is paused.")
        return
    output.success(
        f"{verb} {name} for {found['key_prefix']}, {_repeats(row)} at {row['time']} {row['timezone']}. "
        f"Next run {row['next_run_at']}; the issue is created within the hour after."
    )


@recurring_app.command("list")
def recurring_list(ctx: typer.Context, team: TeamOption, as_json: JsonFlag = False) -> None:
    """List a team's recurring issues and when each next runs."""
    context = _state(ctx).context()
    found = context.team(team)
    listed = context.client.list_recurring(context.workspace_id, found["id"])
    if as_json:
        output.print_json(listed)
        return
    rows = [
        [
            row.get("template_name") or "(deleted template)",
            _repeats(row),
            f"{row['time']} {row['timezone']}",
            "paused" if row.get("paused") else (row.get("next_run_at") or ""),
            row.get("last_issue_key") or "",
            row["id"],
        ]
        for row in listed["recurring_issues"]
    ]
    output.table(RECURRING_COLUMNS, rows, "No recurring issues.")


@recurring_app.command("create")
def recurring_create(
    ctx: typer.Context,
    template: Annotated[str, typer.Argument(help="Template name or id the issue is created from.")],
    team: TeamOption,
    frequency: FrequencyOption = None,
    interval: IntervalOption = None,
    weekdays: WeekdayOption = None,
    day_of_month: DayOfMonthOption = None,
    at: TimeOption = None,
    timezone: ZoneOption = None,
    starts: StartsOption = None,
    paused: Annotated[bool, typer.Option("--paused", help="Save it paused.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Create an issue from a team template on a schedule, such as --every weekly --on monday."""
    if frequency is None:
        raise ConfigError("Pass --every daily, weekly or monthly.")
    context = _state(ctx).context()
    found = context.team(team)
    chosen = _find_template(context, found["id"], template)
    payload = _recurring_rule(frequency, interval, weekdays, day_of_month, at, timezone, starts)
    payload["template_id"] = chosen["id"]
    if paused:
        payload["paused"] = True
    created = context.client.create_recurring(context.workspace_id, found["id"], cast(Any, payload))
    if as_json:
        output.print_json(created)
        return
    _print_recurring(found, created, "Scheduled")


@recurring_app.command("update")
def recurring_update(
    ctx: typer.Context,
    recurring_id: Annotated[str, typer.Argument(help="The recurring issue id, from recurring list.")],
    team: TeamOption,
    template: Annotated[str | None, typer.Option("--template", help="A new template name or id.")] = None,
    frequency: FrequencyOption = None,
    interval: IntervalOption = None,
    weekdays: WeekdayOption = None,
    day_of_month: DayOfMonthOption = None,
    at: TimeOption = None,
    timezone: ZoneOption = None,
    starts: StartsOption = None,
    pause: Annotated[bool, typer.Option("--pause", help="Pause it.")] = False,
    resume: Annotated[
        bool, typer.Option("--resume", help="Resume it from now; skipped runs are not caught up.")
    ] = False,
    as_json: JsonFlag = False,
) -> None:
    """Change, pause or resume one recurring issue."""
    if pause and resume:
        raise ConfigError("Pass either --pause or --resume, not both.")
    context = _state(ctx).context()
    found = context.team(team)
    payload = _recurring_rule(frequency, interval, weekdays, day_of_month, at, timezone, starts)
    if template is not None:
        payload["template_id"] = _find_template(context, found["id"], template)["id"]
    if pause or resume:
        payload["paused"] = pause
    if not payload:
        raise ConfigError("Nothing to change.")
    updated = context.client.update_recurring(context.workspace_id, found["id"], recurring_id, cast(Any, payload))
    if as_json:
        output.print_json(updated)
        return
    _print_recurring(found, updated, "Updated")


@recurring_app.command("delete")
def recurring_delete(
    ctx: typer.Context,
    recurring_id: Annotated[str, typer.Argument(help="The recurring issue id, from recurring list.")],
    team: TeamOption,
) -> None:
    """Delete one recurring issue; the issues it already created stay."""
    context = _state(ctx).context()
    found = context.team(team)
    context.client.delete_recurring(context.workspace_id, found["id"], recurring_id)
    output.success(f"Deleted recurring issue {recurring_id}.")


def _personal_client(ctx: typer.Context) -> StanduplessClient:
    """A client on the logged in key, which has to be a personal key since profiles belong to a person."""
    state = _state(ctx)
    settings = state.settings()
    api_key = settings.api_key()
    if not api_key:
        raise ConfigError(
            f"Not logged in to {settings.base_url}. Run `standupless auth login` with a personal API key "
            "that has settings:read, or set STANDUPLESS_API_KEY."
        )
    return state.client(api_key)


ProfileArgument = Annotated[str, typer.Argument(help="The profile name, from agent list.")]


@agent_app.command("list")
def agent_list(ctx: typer.Context, as_json: JsonFlag = False) -> None:
    """List your agent profiles with each one's latest version."""
    listed = _personal_client(ctx).list_agent_profiles()
    if as_json:
        output.print_json(listed)
        return
    output.table(
        ["Profile", "Latest", "Files", "Bytes", "Updated", "Note"],
        [
            [
                row["name"],
                row["latest_version"],
                row["file_count"],
                row["total_bytes"],
                row["updated_at"],
                row.get("note") or "",
            ]
            for row in listed["profiles"]
        ],
        "No agent profiles yet. Save one from an agent with the save_agent_profile MCP tool.",
    )


@agent_app.command("versions")
def agent_versions(ctx: typer.Context, profile: ProfileArgument, as_json: JsonFlag = False) -> None:
    """List the kept versions of one profile, newest first."""
    listed = _personal_client(ctx).list_agent_profile_versions(profile)
    if as_json:
        output.print_json(listed)
        return
    output.table(
        ["Version", "Saved", "Via", "Files", "Bytes", "Note"],
        [
            [
                row["version"],
                row["created_at"],
                row["source"],
                row["file_count"],
                row["total_bytes"],
                row.get("note") or "",
            ]
            for row in listed["versions"]
        ],
        "No versions kept.",
    )


@agent_app.command("pull")
def agent_pull(
    ctx: typer.Context,
    profile: ProfileArgument,
    version: Annotated[
        str | None, typer.Option("--version", "-V", help="A version number from agent versions; latest by default.")
    ] = None,
    project: Annotated[
        Path | None,
        typer.Option(
            "--project", "-p", help="The project checkout for project and memory files; the current folder by default."
        ),
    ] = None,
    home: Annotated[Path | None, typer.Option("--home", hidden=True, help="The home folder to restore into.")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Write without asking.")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Show what would change and write nothing.")] = False,
) -> None:
    """Restore a profile onto this machine, showing each difference and asking before writing.

    Files under home land in your home folder, project files in the project checkout,
    and memory files in Claude Code's memory folder for that checkout.
    """
    snapshot = _personal_client(ctx).get_agent_profile(profile, version)
    roots = agent.root_dirs(home or Path.home(), project or Path.cwd())
    try:
        changes = agent.plan(snapshot["files"], roots)
    except agent.RestoreError as exc:
        raise ConfigError(str(exc)) from exc
    pending = [change for change in changes if change.kind != "same"]
    output.success(f"{snapshot['name']} version {snapshot['version']}: {len(changes)} files.")
    for change in changes:
        typer.echo(f"  {change.kind:<8} {change.target}")
    if not pending:
        output.success("Everything is already up to date.")
        return
    for change in pending:
        if change.kind == "changed":
            typer.echo(change.diff(), nl=False)
    if dry_run:
        output.success(f"Dry run: {len(pending)} files would be written.")
        return
    changed = sum(1 for change in pending if change.kind == "changed")
    question = f"Write {len(pending)} files, overwriting {changed} that differ?"
    if not yes and not typer.confirm(question, default=False):
        output.error("Nothing written.")
        raise typer.Exit(1)
    for change in pending:
        agent.write(change)
    output.success(f"Restored {len(pending)} files from {snapshot['name']} version {snapshot['version']}.")


ActivityTypeName = Literal["thought", "action", "elicitation", "response", "error", "prompt"]

SignalName = Literal["stop", "auth", "select", "continue"]

PlanStatusName = Literal["pending", "in_progress", "completed", "canceled"]


class SessionState(StrEnum):
    """Agent session states as the API spells them."""

    pending = "pending"
    active = "active"
    awaiting_input = "awaiting_input"
    error = "error"
    complete = "complete"


class ActivityType(StrEnum):
    """Agent activity types as the API spells them."""

    thought = "thought"
    action = "action"
    elicitation = "elicitation"
    response = "response"
    error = "error"
    prompt = "prompt"


class ActivitySignal(StrEnum):
    """The signals an activity can carry: stop or continue on a prompt, auth or select on an elicitation."""

    stop = "stop"
    proceed = "continue"
    auth = "auth"
    select = "select"


ACTIVITY_TYPES: dict[ActivityType, ActivityTypeName] = {
    ActivityType.thought: "thought",
    ActivityType.action: "action",
    ActivityType.elicitation: "elicitation",
    ActivityType.response: "response",
    ActivityType.error: "error",
    ActivityType.prompt: "prompt",
}

ACTIVITY_SIGNALS: dict[ActivitySignal, SignalName] = {
    ActivitySignal.stop: "stop",
    ActivitySignal.proceed: "continue",
    ActivitySignal.auth: "auth",
    ActivitySignal.select: "select",
}

PLAN_STATUSES: dict[str, PlanStatusName] = {
    "pending": "pending",
    "in_progress": "in_progress",
    "completed": "completed",
    "canceled": "canceled",
}

SESSION_HEADERS = ["ID", "ISSUE", "AGENT", "STATE", "UPDATED"]


def _session_rows(context: Context, sessions: list[AgentSessionRead]) -> list[list[str]]:
    """Table rows for agent sessions: id, issue, agent, state and when it last changed.

    Args:
        context: The resolved context, for the agents' names.
        sessions: The sessions to show.

    Returns:
        One row per session.
    """
    names = context.member_names()
    return [
        [
            session["id"],
            session["issue_id"],
            names.get(session["agent_id"], session["agent_id"]),
            session["state"],
            session["updated_at"],
        ]
        for session in sessions
    ]


def _activity_line(activity: AgentActivityRead) -> str:
    """One activity as a line of text: its type, then its body or its action, parameter and result.

    Args:
        activity: The activity.

    Returns:
        The line.
    """
    content = activity["content"]
    if content["type"] == "action":
        text = f"{content.get('action') or ''} {content.get('parameter') or ''}".strip()
        result = content.get("result")
        if result:
            text = f"{text} -> {result}"
    else:
        text = content.get("body") or ""
    signal = activity.get("signal")
    marks = "".join([f" [{signal}]" if signal else "", " (ephemeral)" if activity["ephemeral"] else ""])
    return f"{activity['created_at']}  {content['type']:<11} {text}{marks}"


@issue_app.command("sessions")
def issue_sessions(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    as_json: JsonFlag = False,
) -> None:
    """List the agent sessions on an issue, oldest first."""
    context = _state(ctx).context()
    issue = context.issue(key)
    found = context.client.list_issue_agent_sessions(context.workspace_id, issue["id"])
    if as_json:
        output.print_json(found)
        return
    output.table(SESSION_HEADERS, _session_rows(context, found), f"No agent sessions on {issue['key']}.")


@session_app.command("list")
def agent_session_list(
    ctx: typer.Context,
    agent_ref: Annotated[
        str | None, typer.Option("--agent", help="Only this agent's sessions: `me`, an id, an email or a name.")
    ] = None,
    state: Annotated[SessionState | None, typer.Option("--state", help="Only sessions in this state.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-L", min=1, help="Most sessions to fetch.")] = 50,
    as_json: JsonFlag = False,
) -> None:
    """List the workspace's agent sessions, most recently updated first."""
    context = _state(ctx).context()
    params: dict[str, str] = {}
    if agent_ref is not None:
        params["agent_id"] = context.user_id(agent_ref)
    if state is not None:
        params["state"] = state.value
    found = context.client.list_agent_sessions(context.workspace_id, params, limit=limit)
    if as_json:
        output.print_json(found)
        return
    output.table(SESSION_HEADERS, _session_rows(context, found), "No agent sessions.")


@session_app.command("create")
def agent_session_create(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Issue key, such as ENG-12.")],
    agent_ref: Annotated[
        str | None,
        typer.Option("--agent", help="The agent the session is for; left out, an agent key opens its own."),
    ] = None,
    as_json: JsonFlag = False,
) -> None:
    """Open an agent session on an issue, or show the one the agent already has open there."""
    context = _state(ctx).context()
    issue = context.issue(key)
    body: AgentSessionCreate = {}
    if agent_ref is not None:
        body["agent_id"] = context.user_id(agent_ref)
    created = context.client.create_agent_session(context.workspace_id, issue["id"], body)
    if as_json:
        output.print_json(created)
        return
    output.success(f"Agent session {created['id']} on {issue['key']} is {created['state']}.")


@session_app.command("view")
def agent_session_view(
    ctx: typer.Context,
    session_id: Annotated[str, typer.Argument(help="The agent session's id.")],
    limit: Annotated[
        int, typer.Option("--limit", "-L", min=1, help="Most activities to fetch.")
    ] = DEFAULT_ACTIVITY_LIMIT,
    fetch_all: Annotated[bool, typer.Option("--all", help="Fetch every activity, ignoring --limit.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Show an agent session: its state, plan, links and its latest activities, oldest of those first."""
    context = _state(ctx).context()
    session = context.client.get_agent_session(context.workspace_id, session_id)
    if fetch_all:
        activities = context.client.list_agent_activities(context.workspace_id, session_id)
    else:
        newest = context.client.list_agent_activities(context.workspace_id, session_id, limit=limit, order="newest")
        activities = list(reversed(newest))
    if as_json:
        output.print_json({**session, "activities": activities})
        return
    output.table(SESSION_HEADERS, _session_rows(context, [session]), "No agent session.")
    for step in session["plan"]:
        typer.echo(f"  [{step['status']}] {step['content']}")
    for link in session["external_urls"]:
        typer.echo(f"  {link['label']}: {link['url']}")
    if not activities:
        output.success("No activity yet.")
    for activity in activities:
        typer.echo(_activity_line(activity))
    if not fetch_all and len(activities) >= limit:
        output.console.print(f"[dim]Showing the latest {limit} activities; pass --all for every one.[/dim]")


@session_app.command("activity")
def agent_session_activity(
    ctx: typer.Context,
    session_id: Annotated[str, typer.Argument(help="The agent session's id.")],
    activity_type: Annotated[
        ActivityType,
        typer.Option(
            "--type", help="thought, action, elicitation, response and error are the agent's; prompt a person's."
        ),
    ],
    body: Annotated[str | None, typer.Option("--body", "-b", help="The text, for every type but action.")] = None,
    body_file: Annotated[
        Path | None, typer.Option("--body-file", "-F", help="Read the body from a file, or - for stdin.")
    ] = None,
    action: Annotated[str | None, typer.Option("--action", help="For an action: what was done.")] = None,
    parameter: Annotated[str | None, typer.Option("--parameter", help="For an action: what it was done to.")] = None,
    result: Annotated[str | None, typer.Option("--result", help="For an action: what came of it.")] = None,
    signal: Annotated[
        ActivitySignal | None,
        typer.Option("--signal", help="stop or continue on a prompt; auth or select on an elicitation."),
    ] = None,
    ephemeral: Annotated[
        bool, typer.Option("--ephemeral", help="A thought or action shown only until the next activity.")
    ] = False,
    as_json: JsonFlag = False,
) -> None:
    """Record an activity in an agent session, which moves the session's state."""
    content: ActivityContent = {"type": ACTIVITY_TYPES[activity_type]}
    text = _read_body(body, body_file)
    if text is not None:
        content["body"] = text
    if action is not None:
        content["action"] = action
    if parameter is not None:
        content["parameter"] = parameter
    if result is not None:
        content["result"] = result
    payload: AgentActivityCreate = {"content": content, "ephemeral": ephemeral}
    if signal is not None:
        payload["signal"] = ACTIVITY_SIGNALS[signal]
    context = _state(ctx).context()
    created = context.client.create_agent_activity(context.workspace_id, session_id, payload)
    if as_json:
        output.print_json(created)
        return
    output.success(f"Recorded a {activity_type.value} in agent session {session_id}.")


def _plan_step(raw: str) -> PlanStep:
    """One `--step STATUS:TEXT` option as a plan step.

    Args:
        raw: The option's value.

    Returns:
        The step.

    Raises:
        ConfigError: When the status is not one the API knows or the text is empty.
    """
    name, _, text = raw.partition(":")
    status = PLAN_STATUSES.get(name.strip())
    if status is None or not text.strip():
        raise ConfigError(f"A step looks like STATUS:TEXT, STATUS one of {', '.join(PLAN_STATUSES)}.")
    return {"status": status, "content": text.strip()}


def _external_url(raw: str) -> ExternalUrl:
    """One `--url LABEL=URL` option as an external link.

    Args:
        raw: The option's value.

    Returns:
        The link.

    Raises:
        ConfigError: When either side is empty.
    """
    label, _, url = raw.partition("=")
    if not label.strip() or not url.strip():
        raise ConfigError("A link looks like LABEL=URL.")
    return {"label": label.strip(), "url": url.strip()}


@session_app.command("update")
def agent_session_update(
    ctx: typer.Context,
    session_id: Annotated[str, typer.Argument(help="The agent session's id.")],
    step: Annotated[
        list[str] | None,
        typer.Option("--step", help="A plan step as STATUS:TEXT; repeat in order. Replaces the whole plan."),
    ] = None,
    url: Annotated[
        list[str] | None, typer.Option("--url", help="A link as LABEL=URL; repeat for several. Replaces them all.")
    ] = None,
    clear_plan: Annotated[bool, typer.Option("--clear-plan", help="Remove every plan step.")] = False,
    clear_urls: Annotated[bool, typer.Option("--clear-urls", help="Remove every link.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Replace an agent session's plan or links, as the session's agent."""
    patch: AgentSessionUpdate = {}
    if step or clear_plan:
        patch["plan"] = [_plan_step(raw) for raw in step or []]
    if url or clear_urls:
        patch["external_urls"] = [_external_url(raw) for raw in url or []]
    if not patch:
        raise ConfigError("Nothing to change. Pass --step, --url, --clear-plan or --clear-urls.")
    context = _state(ctx).context()
    updated = context.client.update_agent_session(context.workspace_id, session_id, patch)
    if as_json:
        output.print_json(updated)
        return
    output.success(f"Updated agent session {updated['id']}.")


def run() -> None:
    """Console script entry point."""
    app()
