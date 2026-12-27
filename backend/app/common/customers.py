"""Customers and their requests, shared by the planning routes and the MCP tools.

Held in `common` because the integrations image may not import another domain's
code, and a request an agent files must pass the same rights a person's does.

Customers are workspace data that carry revenue, so every member who is not a
guest reads them and guests reach none of it. Any such member creates, edits and
merges customers; deleting one is its creator's or a workspace admin's.

A request ties a customer to one issue or one project, with an optional quote
and an important flag. It is filed and edited by whoever may write on the issue's
team or on one of the project's teams, moved only by someone who writes on both
the old target and the new, and removed by its author or a workspace admin. A request is shown only
while its issue or project is still there and visible to the caller, so a request
never reveals work in a team the reader is outside, and a request left behind by
a deleted issue simply stops appearing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional, cast

from fastapi import HTTPException, status
from webbpulse.dynamodb import ConditionFailed, encode_start_key

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import resume_key
from app.common.api.schemas.customers import (
    CustomerCreate,
    CustomerMerge,
    CustomerPatch,
    CustomerRead,
    CustomerRequestCreate,
    CustomerRequestPatch,
    CustomerRequestRead,
)
from app.common.api.schemas.planning import DEFAULT_LIMIT, MAX_LIMIT
from app.common.change_source import ChangeSource
from app.common.customer_fields import (
    LABELS,
    STATUS,
    TIER,
    CustomerFields,
    load_customer_fields,
    materialise_customer_fields,
)
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.customers import (
    CUSTOMER_KEY_PREFIX,
    CUSTOMER_REQUEST_KEY_PREFIX,
    TARGET_KINDS,
    Customer,
    CustomerRequest,
    TargetKind,
    new_customer_id,
)
from app.common.issue_privacy import can_see_issue
from app.common.issue_rules import load_visible_issue
from app.common.planning_rules import (
    forbidden,
    load_readable_project,
    not_found,
    require_project_editor,
    require_workspace_member,
    team_role,
    unprocessable,
    visible_project_teams,
    visible_team_ids,
)


def conflict(message: str) -> HTTPException:
    """A 409 carrying the product's error envelope."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"error_code": "CONFLICT", "message": message},
    )


def require_customer_reader(context: AuthzContext) -> None:
    """Hold that the caller is a workspace member who is not a guest, or 403."""
    if context.is_guest:
        raise forbidden()


@dataclass
class Target:
    """The issue or project a request names, as this caller sees it."""

    kind: TargetKind
    target_id: str
    key: str
    title: str
    teams: list[str] = field(default_factory=list)


@dataclass
class Targets:
    """The issues and projects a set of requests names, read once and narrowed to what the caller sees."""

    found: dict[tuple[str, str], Target] = field(default_factory=dict)

    def get(self, request: CustomerRequest) -> Target | None:
        """The visible target of one request, or `None` when it is gone or hidden."""
        return self.found.get((request.target_kind, request.target_id))


def resolve_targets(repositories: Repositories, context: AuthzContext, requests: Iterable[CustomerRequest]) -> Targets:
    """The visible issues and projects the requests name, in one batch read of each."""
    rows = list(requests)
    issue_ids = sorted({row.target_id for row in rows if row.target_kind == "issue"})
    project_ids = {row.target_id for row in rows if row.target_kind == "project"}
    targets = Targets()
    if issue_ids:
        for issue in repositories.issues.get_many(context.workspace_id, issue_ids).values():
            if can_see_issue(repositories, context, issue):
                targets.found[("issue", issue.issue_id)] = Target(
                    kind="issue", target_id=issue.issue_id, key=issue.key, title=issue.title, teams=[issue.team_id]
                )
    if project_ids:
        visible = set(visible_team_ids(repositories, context))
        for project in repositories.planning.get_projects(context.workspace_id, project_ids):
            teams = visible_project_teams(project, visible)
            if teams:
                targets.found[("project", project.project_id)] = Target(
                    kind="project", target_id=project.project_id, key="", title=project.name, teams=teams
                )
    return targets


def _can_delete_customer(context: AuthzContext, customer: Customer) -> bool:
    """Whether the caller may delete one customer."""
    return context.acts_as_workspace_admin or customer.created_by == context.user_id


def _customer_read(
    context: AuthzContext,
    customer: Customer,
    request_count: int,
    important_count: int = 0,
    *,
    fields: CustomerFields,
) -> CustomerRead:
    """One customer's response shape, with its status and tier as the workspace names them and this caller's rights.

    A status or tier the workspace no longer lists reads as none, the way a
    deleted label drops off an issue.
    """
    held_status = fields.status_of(customer)
    held_tier = fields.tier_of(customer)
    return CustomerRead(
        customer_id=customer.customer_id,
        workspace_id=customer.workspace_id,
        name=customer.name,
        domains=customer.domains,
        status_id=held_status.field_id if held_status else None,
        status=held_status.field_id if held_status else None,
        status_name=held_status.name if held_status else None,
        tier_id=held_tier.field_id if held_tier else None,
        tier=held_tier.name if held_tier else None,
        owner_id=customer.owner_id,
        revenue=customer.revenue,
        size=customer.size,
        created_by=customer.created_by,
        created_at=customer.created_at,
        updated_at=customer.updated_at,
        request_count=request_count,
        important_count=important_count,
        can_edit=not context.is_guest,
        can_delete=_can_delete_customer(context, customer),
    )


WriterCheck = Callable[[Target], bool]
"""Whether the caller may write on one request's target."""


def _writer_check(repositories: Repositories, context: AuthzContext) -> WriterCheck:
    """A check of write rights on targets that reads each team's membership at most once."""
    roles: dict[str, bool] = {}

    def writes(team_id: str) -> bool:
        if team_id not in roles:
            roles[team_id] = team_role(repositories, context, team_id) is not None
        return roles[team_id]

    def check(target: Target) -> bool:
        return not context.is_guest and any(writes(team_id) for team_id in target.teams)

    return check


def _request_read(
    context: AuthzContext,
    request: CustomerRequest,
    target: Target,
    customer_name: str,
    can_edit: bool = False,
) -> CustomerRequestRead:
    """One request's response shape, with the names a list draws beside it."""
    return CustomerRequestRead(
        request_id=request.request_id,
        workspace_id=request.workspace_id,
        customer_id=request.customer_id,
        customer_name=customer_name,
        target_kind=request.target_kind,
        target_id=request.target_id,
        target_key=target.key,
        target_title=target.title,
        body=request.body,
        important=request.important,
        author_id=request.author_id,
        source=cast("ChangeSource | None", request.source),
        created_at=request.created_at,
        updated_at=request.updated_at,
        can_edit=can_edit,
        can_delete=context.acts_as_workspace_admin or request.author_id == context.user_id,
    )


def _visible_counts(
    repositories: Repositories, context: AuthzContext, requests: list[CustomerRequest] | None = None
) -> tuple[dict[str, int], dict[str, int]]:
    """How many visible requests, and visible important ones, each customer has, from one query."""
    rows = repositories.customers.list_requests(context.workspace_id) if requests is None else requests
    targets = resolve_targets(repositories, context, rows)
    counts: dict[str, int] = {}
    important: dict[str, int] = {}
    for request in rows:
        if targets.get(request) is not None:
            counts[request.customer_id] = counts.get(request.customer_id, 0) + 1
            if request.important:
                important[request.customer_id] = important.get(request.customer_id, 0) + 1
    return counts, important


FIELD_KEYS: dict[str, tuple[str, str]] = {STATUS: ("status_id", "status"), TIER: ("tier_id", "tier")}
"""The id field and the older name-or-id field a customer body sets each kind through."""


def _resolve_field(fields: CustomerFields, kind: str, given: dict[str, Any]) -> Optional[str]:
    """The entry id a body sets for one kind, None to clear it, or a 422 for one the workspace does not list.

    `status_id` and `tier_id` take an id; `status` and `tier` take an id or a
    name, ignoring case. Given both, they must name the same entry.
    """
    id_key, alias_key = FIELD_KEYS[kind]
    by_id = given.get(id_key)
    by_alias = given.get(alias_key)
    chosen: Optional[str] = None
    if by_id is not None:
        row = fields.find(kind, by_id)
        if row is None:
            raise unprocessable(f"No such {LABELS[kind]}: {by_id}")
        chosen = row.field_id
    if by_alias is not None:
        row = fields.resolve(kind, by_alias)
        if row is None:
            raise unprocessable(f"No such {LABELS[kind]}: {by_alias}")
        if chosen is not None and chosen != row.field_id:
            raise unprocessable(f"{id_key} and {alias_key} name different {LABELS[kind]} entries")
        chosen = row.field_id
    return chosen


def _field_changes(
    repositories: Repositories, context: AuthzContext, given: dict[str, Any], existing: Optional[Customer]
) -> dict[str, Any]:
    """The stored fields a body's status and tier set, by id, with any legacy string cleared.

    A body that names neither leaves both alone. Setting either stores the
    workspace's seeded lists first, so an id a customer points at never depends
    on the legacy strings it was seeded from.
    """
    named = [kind for kind, keys in FIELD_KEYS.items() if keys[0] in given or keys[1] in given]
    if not named:
        return {}
    fields = materialise_customer_fields(repositories, context.workspace_id)
    changes: dict[str, Any] = {}
    for kind in named:
        id_key, alias_key = FIELD_KEYS[kind]
        chosen = _resolve_field(fields, kind, given)
        current = fields.holder_of(kind, existing) if existing is not None else None
        if existing is not None and (current.field_id if current else None) == chosen:
            if getattr(existing, alias_key) is None or chosen is None:
                continue
        changes[id_key] = chosen
        changes[alias_key] = None
    return changes


def _load_customer(repositories: Repositories, context: AuthzContext, customer_id: str) -> Customer:
    """A customer of the caller's workspace, or a 403 for a guest and a 404 when it is not there."""
    require_customer_reader(context)
    customer = repositories.customers.get(context.workspace_id, customer_id)
    if customer is None:
        raise not_found()
    return customer


def _check_owner(repositories: Repositories, context: AuthzContext, owner_id: str | None) -> None:
    """Hold that a named owner is a workspace member, or 422."""
    if owner_id is not None:
        require_workspace_member(repositories, context, owner_id)


def _check_domains_free(
    repositories: Repositories, context: AuthzContext, domains: list[str], *, ignore: Iterable[str] = ()
) -> None:
    """Hold that no other customer already claims one of the domains, or 409."""
    if not domains:
        return
    skipped = set(ignore)
    wanted = set(domains)
    for other in repositories.customers.list_customers(context.workspace_id):
        if other.customer_id in skipped:
            continue
        taken = wanted.intersection(other.domains)
        if taken:
            raise conflict(f"{sorted(taken)[0]} already belongs to {other.name}")


def _customer_cursor_scope(workspace_id: str) -> str:
    """The scope a customer list cursor is minted under, so it only resumes the same list."""
    return f"customers:{workspace_id}"


def _request_cursor_scope(workspace_id: str) -> str:
    """The scope a workspace request list cursor is minted under, so it only resumes the same list."""
    return f"customer_requests:{workspace_id}"


def _start_key(cursor: str | None, scope: str, workspace_id: str, prefix: str) -> Mapping[str, Any] | None:
    """A decoded cursor, or `None` when it would resume outside this workspace's rows under `prefix`.

    The cursor is not signed, so the key it carries is held to this workspace and
    this list's prefix rather than trusted to be the one the list minted.
    """
    start = resume_key(cursor, scope)
    if start is None or start.get("workspace_id") != workspace_id:
        return None
    if not str(start.get("planning_key", "")).startswith(prefix):
        return None
    return start


def _page_size(limit: int | None) -> int:
    """A requested page size clamped to the list bounds."""
    return max(1, min(limit or DEFAULT_LIMIT, MAX_LIMIT))


def _matching_customers(
    repositories: Repositories, context: AuthzContext, needle: str, limit: int
) -> list[CustomerRead]:
    """The first `limit` customers by name whose name or a domain contains `needle`, with their request counts.

    Args:
        repositories: The repository bundle.
        context: The caller.
        needle: The casefolded text a name or a domain must contain.
        limit: The most customers answered.

    Returns:
        The matching customers by name, each with its visible request counts.
    """
    matches = sorted(
        (
            row
            for row in repositories.customers.list_customers(context.workspace_id)
            if needle in row.name.casefold() or any(needle in domain for domain in row.domains)
        ),
        key=lambda row: (row.name.casefold(), row.customer_id),
    )[:limit]
    requests = [
        request
        for row in matches
        for request in repositories.customers.list_for_customer(context.workspace_id, row.customer_id)
    ]
    counts, important = _visible_counts(repositories, context, requests)
    fields = load_customer_fields(repositories, context.workspace_id, matches)
    return [
        _customer_read(context, row, counts.get(row.customer_id, 0), important.get(row.customer_id, 0), fields=fields)
        for row in matches
    ]


def list_customers(
    repositories: Repositories,
    context: AuthzContext,
    *,
    cursor: str | None = None,
    limit: int | None = None,
    query: str | None = None,
) -> tuple[list[CustomerRead], str | None]:
    """One page of the workspace's customers, each with its visible request count, and the cursor for the next.

    A page lists customers in the order they were added, oldest first: its
    request counts come from one key range over just those customers' requests,
    and their targets from batch reads of the issues and projects they name.
    `limit` defaults to the list default, so no call reads every customer.

    `query` instead answers the first `limit` customers by name whose name or a
    domain contains it, case ignored, with no next cursor, so a picker finds a
    customer beyond the first page without holding them all.

    Args:
        repositories: The repository bundle.
        context: The caller.
        cursor: The `next_cursor` a previous page answered, or `None` for the first page.
        limit: The page size, or `None` for the default.
        query: Text a matching customer's name or domain contains, or `None` to page.

    Returns:
        The customers, and the cursor for the next page or `None` at the end.

    Raises:
        HTTPException: 403 for a guest, 422 for a search given a cursor.
    """
    require_customer_reader(context)
    needle = query.strip().casefold() if query is not None else ""
    if needle:
        if cursor is not None:
            raise unprocessable("A customer search takes no cursor")
        return _matching_customers(repositories, context, needle, _page_size(limit)), None
    scope = _customer_cursor_scope(context.workspace_id)
    customers, last_key = repositories.customers.customer_page(
        context.workspace_id,
        limit=_page_size(limit),
        start_key=_start_key(cursor, scope, context.workspace_id, CUSTOMER_KEY_PREFIX),
    )
    if not customers:
        return [], encode_start_key(last_key, scope=scope)
    on_page = {row.customer_id for row in customers}
    requests = [
        request
        for request in repositories.customers.requests_between(
            context.workspace_id, customers[0].customer_id, customers[-1].customer_id
        )
        if request.customer_id in on_page
    ]
    counts, important = _visible_counts(repositories, context, requests)
    fields = load_customer_fields(repositories, context.workspace_id, customers)
    rows = [
        _customer_read(context, row, counts.get(row.customer_id, 0), important.get(row.customer_id, 0), fields=fields)
        for row in customers
    ]
    return rows, encode_start_key(last_key, scope=scope)


def get_customer(repositories: Repositories, context: AuthzContext, customer_id: str) -> CustomerRead:
    """One customer with its visible request count."""
    customer = _load_customer(repositories, context, customer_id)
    requests = repositories.customers.list_for_customer(context.workspace_id, customer.customer_id)
    counts, important = _visible_counts(repositories, context, requests)
    fields = load_customer_fields(repositories, context.workspace_id)
    return _customer_read(
        context,
        customer,
        counts.get(customer.customer_id, 0),
        important.get(customer.customer_id, 0),
        fields=fields,
    )


def find_customer(repositories: Repositories, context: AuthzContext, reference: str) -> Customer:
    """A customer named by its id, its exact name ignoring case, or one of its domains, or a 404.

    The MCP tools take any of the three, so an agent can say `acme.com` rather
    than look the id up first.
    """
    require_customer_reader(context)
    text = reference.strip()
    if not text:
        raise not_found()
    direct = repositories.customers.get(context.workspace_id, text)
    if direct is not None:
        return direct
    folded = text.casefold()
    customers = repositories.customers.list_customers(context.workspace_id)
    for customer in customers:
        if customer.name.casefold() == folded or folded in customer.domains:
            return customer
    raise not_found()


def create_customer(repositories: Repositories, context: AuthzContext, payload: CustomerCreate) -> CustomerRead:
    """Add a customer to the workspace, as a member who is not a guest."""
    require_customer_reader(context)
    _check_owner(repositories, context, payload.owner_id)
    _check_domains_free(repositories, context, payload.domains)
    held = _field_changes(repositories, context, payload.model_dump(exclude_unset=True), None)
    now = utc_now()
    customer = Customer(
        workspace_id=context.workspace_id,
        customer_id=new_customer_id(),
        name=payload.name,
        domains=payload.domains,
        status_id=held.get("status_id"),
        tier_id=held.get("tier_id"),
        owner_id=payload.owner_id,
        revenue=payload.revenue,
        size=payload.size,
        created_by=context.user_id,
        created_at=now,
        updated_at=now,
    )
    try:
        repositories.customers.create(customer)
    except ConditionFailed as exc:
        raise conflict("That customer already exists") from exc
    return _customer_read(context, customer, 0, fields=load_customer_fields(repositories, context.workspace_id))


def update_customer(
    repositories: Repositories, context: AuthzContext, customer_id: str, payload: CustomerPatch
) -> CustomerRead:
    """Edit a customer's fields; a field left out is kept and `null` clears it."""
    existing = _load_customer(repositories, context, customer_id)
    fields = payload.model_dump(exclude_unset=True)
    if "owner_id" in fields:
        _check_owner(repositories, context, fields["owner_id"])
    if "domains" in fields:
        _check_domains_free(repositories, context, fields["domains"], ignore=[existing.customer_id])
    held = _field_changes(repositories, context, fields, existing)
    plain = {name: value for name, value in fields.items() if name not in ("status_id", "status", "tier_id", "tier")}
    changes = {name: value for name, value in plain.items() if getattr(existing, name) != value}
    changes.update(held)
    if not changes:
        return get_customer(repositories, context, existing.customer_id)
    edited = existing.model_copy(update={**changes, "updated_at": utc_now()})
    try:
        repositories.customers.replace(edited)
    except ConditionFailed as exc:
        raise not_found() from exc
    return get_customer(repositories, context, edited.customer_id)


def delete_customer(repositories: Repositories, context: AuthzContext, customer_id: str) -> None:
    """Delete a customer and every request it made, as its creator or a workspace admin."""
    customer = _load_customer(repositories, context, customer_id)
    if not _can_delete_customer(context, customer):
        raise forbidden()
    repositories.customers.delete(context.workspace_id, customer.customer_id)


def merge_customers(
    repositories: Repositories, context: AuthzContext, customer_id: str, payload: CustomerMerge
) -> CustomerRead:
    """Fold one customer into another and delete it.

    The surviving customer gains the other's requests and domains, and takes its
    status, tier, owner, revenue and size only where it has none of its own, so a merge
    never overwrites what the survivor already says about itself. Deleting the
    merged customer is a delete, so it takes the same right.
    """
    source = _load_customer(repositories, context, customer_id)
    if payload.into_customer_id == source.customer_id:
        raise unprocessable("A customer cannot be merged into itself")
    target = repositories.customers.get(context.workspace_id, payload.into_customer_id)
    if target is None:
        raise not_found()
    if not _can_delete_customer(context, source):
        raise forbidden()
    domains = list(dict.fromkeys([*target.domains, *source.domains]))
    fields = materialise_customer_fields(repositories, context.workspace_id)
    held_status = fields.status_of(target) or fields.status_of(source)
    held_tier = fields.tier_of(target) or fields.tier_of(source)
    merged = target.model_copy(
        update={
            "domains": domains[:20],
            "status_id": held_status.field_id if held_status else None,
            "status": None,
            "tier_id": held_tier.field_id if held_tier else None,
            "tier": None,
            "owner_id": target.owner_id if target.owner_id is not None else source.owner_id,
            "revenue": target.revenue if target.revenue is not None else source.revenue,
            "size": target.size if target.size is not None else source.size,
            "updated_at": utc_now(),
        }
    )
    repositories.customers.move_requests(context.workspace_id, source.customer_id, target.customer_id)
    try:
        repositories.customers.replace(merged)
    except ConditionFailed as exc:
        raise not_found() from exc
    repositories.customers.delete(context.workspace_id, source.customer_id)
    return get_customer(repositories, context, merged.customer_id)


def _load_target(repositories: Repositories, context: AuthzContext, target_kind: str, target_id: str) -> Target:
    """An issue or project the caller may read, or the 404 its own loader gives."""
    if target_kind == "issue":
        issue = load_visible_issue(repositories, context, target_id)
        return Target(kind="issue", target_id=issue.issue_id, key=issue.key, title=issue.title, teams=[issue.team_id])
    if target_kind == "project":
        project, teams = load_readable_project(repositories, context, target_id)
        return Target(kind="project", target_id=project.project_id, key="", title=project.name, teams=teams)
    raise unprocessable(f"target_kind must be one of {', '.join(TARGET_KINDS)}")


def _require_target_writer(repositories: Repositories, context: AuthzContext, target: Target) -> None:
    """Hold that the caller may write on the issue's team or one of the project's teams, or 403."""
    if target.kind == "project":
        require_project_editor(repositories, context, target.teams)
        return
    if team_role(repositories, context, target.teams[0]) is None:
        raise forbidden()


def _names(repositories: Repositories, context: AuthzContext, requests: Iterable[CustomerRequest]) -> dict[str, str]:
    """The names of just the customers `requests` name, by id, from a batch read by key.

    Args:
        repositories: The repository bundle.
        context: The caller.
        requests: The requests whose customers to name.

    Returns:
        Each named customer still stored, its name by id.
    """
    customers = repositories.customers.get_many(context.workspace_id, (row.customer_id for row in requests))
    return {customer_id: customer.name for customer_id, customer in customers.items()}


def _newest_first(rows: list[CustomerRequestRead]) -> list[CustomerRequestRead]:
    """Requests newest first, ties broken by id so the order is stable."""
    return sorted(rows, key=lambda row: (row.created_at, row.request_id), reverse=True)


def list_target_requests(
    repositories: Repositories, context: AuthzContext, target_kind: str, target_id: str
) -> list[CustomerRequestRead]:
    """Every request naming one issue or project the caller may read, newest first."""
    require_customer_reader(context)
    target = _load_target(repositories, context, target_kind, target_id)
    requests = repositories.customers.list_for_target(context.workspace_id, target.kind, target.target_id)
    if not requests:
        return []
    names = _names(repositories, context, requests)
    can_edit = _writer_check(repositories, context)(target)
    return _newest_first(
        [
            _request_read(context, request, target, names[request.customer_id], can_edit)
            for request in requests
            if request.customer_id in names
        ]
    )


def list_customer_requests(
    repositories: Repositories, context: AuthzContext, customer_id: str
) -> list[CustomerRequestRead]:
    """Every request of one customer whose issue or project the caller can see, newest first."""
    customer = _load_customer(repositories, context, customer_id)
    requests = repositories.customers.list_for_customer(context.workspace_id, customer.customer_id)
    targets = resolve_targets(repositories, context, requests)
    writes = _writer_check(repositories, context)
    rows: list[CustomerRequestRead] = []
    for request in requests:
        target = targets.get(request)
        if target is not None:
            rows.append(_request_read(context, request, target, customer.name, writes(target)))
    return _newest_first(rows)


def _readable_requests(
    repositories: Repositories, context: AuthzContext, requests: list[CustomerRequest], names: Mapping[str, str]
) -> list[CustomerRequestRead]:
    """The requests whose customer is still there and whose issue or project the caller can see."""
    targets = resolve_targets(repositories, context, requests)
    writes = _writer_check(repositories, context)
    rows: list[CustomerRequestRead] = []
    for request in requests:
        target = targets.get(request)
        if target is not None and request.customer_id in names:
            rows.append(_request_read(context, request, target, names[request.customer_id], writes(target)))
    return rows


def list_workspace_requests(
    repositories: Repositories, context: AuthzContext, *, cursor: str | None = None, limit: int | None = None
) -> tuple[list[CustomerRequestRead], str | None]:
    """The workspace's requests whose issue or project the caller can see, and the cursor for the next page.

    A page groups requests by customer, in the order customers were added,
    each customer's requests oldest first: names come from a batch read of just
    the page's customers, and targets from batch reads of what the page names.
    `limit` defaults to the list default, so no call reads every request. A page
    may hold fewer rows than `limit`, or none, where requests are hidden or
    their customer is gone; the cursor still walks on.

    Args:
        repositories: The repository bundle.
        context: The caller.
        cursor: The `next_cursor` a previous page answered, or `None` for the first page.
        limit: The page size, or `None` for the default.

    Returns:
        The requests, and the cursor for the next page or `None` at the end.

    Raises:
        HTTPException: 403 for a guest.
    """
    require_customer_reader(context)
    scope = _request_cursor_scope(context.workspace_id)
    requests, last_key = repositories.customers.request_page(
        context.workspace_id,
        limit=_page_size(limit),
        start_key=_start_key(cursor, scope, context.workspace_id, CUSTOMER_REQUEST_KEY_PREFIX),
    )
    customers = repositories.customers.get_many(context.workspace_id, (row.customer_id for row in requests))
    names = {customer_id: customer.name for customer_id, customer in customers.items()}
    return _readable_requests(repositories, context, requests, names), encode_start_key(last_key, scope=scope)


def create_request(
    repositories: Repositories,
    context: AuthzContext,
    target_kind: str,
    target_id: str,
    payload: CustomerRequestCreate,
) -> CustomerRequestRead:
    """File a customer's request for an issue or project the caller may write on."""
    require_customer_reader(context)
    target = _load_target(repositories, context, target_kind, target_id)
    _require_target_writer(repositories, context, target)
    customer = repositories.customers.get(context.workspace_id, payload.customer_id)
    if customer is None:
        raise unprocessable(f"No such customer: {payload.customer_id}")
    request = CustomerRequest(
        workspace_id=context.workspace_id,
        request_id=new_customer_id(),
        customer_id=customer.customer_id,
        target_kind=target.kind,
        target_id=target.target_id,
        team_ids=target.teams,
        body=payload.body,
        important=payload.important,
        author_id=context.user_id,
        source=context.source,
        created_at=utc_now(),
    )
    try:
        stored = repositories.customers.add_request(request)
    except ConditionFailed as exc:
        raise conflict("That request already exists") from exc
    return _request_read(context, stored, target, customer.name, True)


def update_request(
    repositories: Repositories,
    context: AuthzContext,
    customer_id: str,
    request_id: str,
    payload: CustomerRequestPatch,
) -> CustomerRequestRead:
    """Edit a request's quote, customer or important flag, or move it to another issue or project.

    The caller must write on the request's current target, and a move also on
    the new one, so a request is never carried into or out of a team the caller
    cannot write in. A target the caller cannot see is the same 404 a read gives.
    """
    customer = _load_customer(repositories, context, customer_id)
    request = repositories.customers.get_request(context.workspace_id, customer.customer_id, request_id)
    if request is None:
        raise not_found()
    current = resolve_targets(repositories, context, [request]).get(request)
    if current is None:
        raise not_found()
    _require_target_writer(repositories, context, current)
    fields = payload.model_dump(exclude_unset=True)
    target = current
    moving = fields.get("target_kind") is not None or fields.get("target_id") is not None
    if moving:
        kind = fields.get("target_kind")
        target_id = fields.get("target_id")
        if kind is None or not target_id:
            raise unprocessable("target_kind and target_id move a request together")
        target = _load_target(repositories, context, kind, target_id)
        if (target.kind, target.target_id) != (current.kind, current.target_id):
            _require_target_writer(repositories, context, target)
    owner = customer
    if fields.get("customer_id") is not None and fields["customer_id"] != customer.customer_id:
        found = repositories.customers.get(context.workspace_id, fields["customer_id"])
        if found is None:
            raise unprocessable(f"No such customer: {fields['customer_id']}")
        owner = found
    changes: dict[str, object] = {}
    if "body" in fields and fields["body"] != request.body:
        changes["body"] = fields["body"]
    if fields.get("important") is not None and fields["important"] != request.important:
        changes["important"] = fields["important"]
    if owner.customer_id != request.customer_id:
        changes["customer_id"] = owner.customer_id
    if (target.kind, target.target_id) != (request.target_kind, request.target_id):
        changes.update({"target_kind": target.kind, "target_id": target.target_id, "team_ids": target.teams})
    if not changes:
        return _request_read(context, request, target, owner.name, True)
    edited = request.model_copy(update={**changes, "updated_at": utc_now()})
    stored = repositories.customers.replace_request(request, edited)
    return _request_read(context, stored, target, owner.name, True)


def delete_request(repositories: Repositories, context: AuthzContext, customer_id: str, request_id: str) -> None:
    """Remove one request, as its author or a workspace admin."""
    customer = _load_customer(repositories, context, customer_id)
    request = repositories.customers.get_request(context.workspace_id, customer.customer_id, request_id)
    if request is None:
        raise not_found()
    targets = resolve_targets(repositories, context, [request])
    if targets.get(request) is None and not context.acts_as_workspace_admin:
        raise not_found()
    if not (context.acts_as_workspace_admin or request.author_id == context.user_id):
        raise forbidden()
    repositories.customers.delete_request(request)
