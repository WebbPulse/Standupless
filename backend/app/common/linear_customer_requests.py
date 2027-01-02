"""The Linear importer's last phase: customer requests, which Linear's API calls customer needs.

A Linear request on an imported issue becomes a Standupless request from the same
customer on the same issue, with its text, importance and source link. Every
request lands in exactly one tally, so what was left out shows in the import's
result: `customer_requests` for the ones written, and one tally each for a
request on a project, one whose issue was not imported and one whose customer
was not imported.

The request's id is derived from its Linear id the way every imported row's is,
and the step looks each one up across the whole workspace, so a later import
updates the request it wrote before even after someone moved it to another
customer or issue. Linear's values win, as they do for the rest of the import.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from webbpulse.dynamodb import ConditionFailed

from app.common.api.schemas.customers import QUOTE_MAX
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.customers import CustomerRequest
from app.common.linear_api import CUSTOMER_NEEDS_QUERY, LinearClient, LinearError
from app.common.linear_import import (
    StepResult,
    _email,
    _instant,
    _page,
    _people,
    _ref,
    linear_row_id,
    placeholder_author,
    skippable,
)

if TYPE_CHECKING:
    from app.common.api.dependencies.repositories import Repositories
    from app.common.issue_import import ImportJob

_log = logging.getLogger(__name__)

WRITTEN = "customer_requests"

ON_PROJECTS = "customer_requests_on_projects"

WITHOUT_ISSUE = "customer_requests_without_issue"

WITHOUT_CUSTOMER = "customer_requests_without_customer"

MAX_REQUESTS = 100_000
"""The most stored requests one step reads to find the ones an earlier import wrote."""


def customer_requests_step(repositories: Repositories, job: ImportJob, client: LinearClient) -> StepResult:
    """Write one page of the Linear workspace's customer requests onto the issues the import wrote.

    The phase is fail-soft: a key that may not read customer requests, or a query
    Linear rejects, ends it with a warning and the import still completes.

    Args:
        repositories: The repositories the import writes through.
        job: The running import, whose `after` says which page to read.
        client: The Linear client holding the import's key.

    Returns:
        The step's tallies, problems and the cursor of the next page.

    Raises:
        LinearError: When Linear refused the key itself, or a retry may still succeed.
    """
    result = StepResult()
    try:
        page = _page(client, CUSTOMER_NEEDS_QUERY, ("customerNeeds",), {}, job.after)
    except LinearError as exc:
        if not skippable(exc):
            raise
        _log.warning(
            "Linear rejected the customer requests query, so the import goes on without them.",
            extra={
                "event": "issue.import.linear_customer_requests_skipped",
                "import_id": job.import_id,
                "error_code": exc.code,
            },
        )
        result.warn("customer_requests", f"Linear would not list customer requests ({exc.code}), left out")
        return result
    result.next_after = page.end_cursor if page.has_next else None
    if not page.nodes:
        return result
    workspace_id = job.workspace_id
    issues = repositories.issues.get_many(
        workspace_id, [_row_ref(workspace_id, "issue", node.get("issue")) for node in page.nodes]
    )
    customers = repositories.customers.get_many(
        workspace_id, [_row_ref(workspace_id, "customer", node.get("customer")) for node in page.nodes]
    )
    people = _people(repositories, workspace_id)
    stored = {
        request.request_id: request
        for request in repositories.customers.list_requests(workspace_id, max_items=MAX_REQUESTS)
    }
    for node in page.nodes:
        if _ref(node.get("issue")) is None and _ref(node.get("project")) is not None:
            result.add(ON_PROJECTS)
            continue
        issue = issues.get(_row_ref(workspace_id, "issue", node.get("issue")))
        if issue is None:
            result.add(WITHOUT_ISSUE)
            continue
        customer = customers.get(_row_ref(workspace_id, "customer", node.get("customer")))
        if customer is None:
            result.add(WITHOUT_CUSTOMER)
            continue
        body, cut = request_body(node)
        if cut:
            result.warn("customer_requests", f"{issue.key}: a customer request was longer than {QUOTE_MAX} characters")
        creator = node.get("creator")
        request = CustomerRequest(
            workspace_id=workspace_id,
            request_id=linear_row_id(workspace_id, "customer_request", str(node["id"]), node.get("createdAt")),
            customer_id=customer.customer_id,
            target_kind="issue",
            target_id=issue.issue_id,
            team_ids=[issue.team_id],
            body=body,
            important=_important(node.get("priority")),
            author_id=people.get(_email(creator)) or placeholder_author(creator),
            source=job.source,
            created_at=_instant(node.get("createdAt")) or utc_now(),
            import_batch_id=job.import_id,
        )
        _write(repositories, request, stored.get(request.request_id))
        result.add(WRITTEN)
    return result


def _write(repositories: Repositories, request: CustomerRequest, existing: CustomerRequest | None) -> None:
    """Store a new request, or write Linear's values over the one an earlier import stored.

    An existing request is written even when nothing changed, which restores the
    copy under its issue when an earlier step stopped between the two writes.
    """
    if existing is None:
        try:
            repositories.customers.add_request(request)
        except ConditionFailed:
            _log.info(
                "A customer request was already written by another run of the same step.",
                extra={"event": "issue.import.linear_customer_request_exists", "import_id": request.import_batch_id},
            )
        return
    compared = ("customer_id", "target_kind", "target_id", "team_ids", "body", "important")
    changed = any(getattr(existing, name) != getattr(request, name) for name in compared)
    edited = request.model_copy(update={"updated_at": utc_now() if changed else existing.updated_at})
    repositories.customers.replace_request(existing, edited, keep_import_batch=True)


def _row_ref(workspace_id: str, kind: str, value: Any) -> str:
    """The row id a nested Linear issue or customer was imported under, or empty when the field was null."""
    ref = _ref(value)
    return linear_row_id(workspace_id, kind, str(ref["id"]), ref.get("createdAt")) if ref is not None else ""


def _important(value: Any) -> bool:
    """Whether a Linear request's priority, 0 or 1, marks it important."""
    try:
        return float(value) >= 1
    except (TypeError, ValueError):
        return False


def request_body(node: dict[str, Any]) -> tuple[str, bool]:
    """A Linear request's text with its source link on a last line, held to the size a request takes.

    `content` is the text Linear shows, which falls back to the source attachment
    when nobody typed one. A text too long for the limit is cut before the link,
    so the link always survives whole.

    Args:
        node: The Linear customer need.

    Returns:
        The request's text, and whether any of it was cut.
    """
    text = str(node.get("content") or node.get("body") or "").strip()
    url = str(node.get("url") or "").strip()
    if not url.startswith(("https://", "http://")) or url in text[:QUOTE_MAX]:
        url = ""
    link = f"Source: {url}" if url else ""
    if len(link) > QUOTE_MAX:
        return text[:QUOTE_MAX], True
    gap = "\n\n" if text and link else ""
    room = max(QUOTE_MAX - len(gap) - len(link), 0)
    kept = text[:room].rstrip()
    return f"{kept}{gap if kept else ''}{link}", len(text) > room
