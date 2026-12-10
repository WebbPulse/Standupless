"""The MCP tool that unlinks a pull request a delivery linked to the wrong issue.

Linking is decided by the events consumer from the keys a pull request names, so
there is no tool to add one. Unlinking runs the same path as the REST route: it
leaves a tombstone so no later delivery, resync or backfill relinks the issue or
moves it, records the unlink in the issue's history, and on request puts back the
status the link moved the issue from.
"""

from __future__ import annotations

from typing import Any

from app.domains.integrations.mcp.issue_tools import ISSUE_REF
from app.domains.integrations.mcp.toolkit import Tool, ToolCall, issue_ref, object_schema, string
from app.domains.integrations.mcp.transport import ToolError
from app.domains.integrations.pr_unlink import unlink_pull_request, unlinked_read

PULL_REQUEST_LINK_HELP = (
    "The pull request link's link_id, as get_issue lists it under pull_requests, "
    "for example PR_kwDOUfr-jM8AAAABVYUfgA#01M951BKZGGG666E0Q1F3WBEJ6"
)


def _unlink_pull_request(call: ToolCall) -> Any:
    """Unlink one pull request from one issue and keep it unlinked.

    Args:
        call: The tool call, naming the issue, the link and whether to revert the status.

    Returns:
        The removed link, the issue's status after the unlink and what became of the revert.

    Raises:
        ToolError: When `revert_status` is not a boolean.
    """
    issue = issue_ref(call, call.require("issue_id"))
    revert = call.optional("revert_status", False)
    if not isinstance(revert, bool):
        raise ToolError("revert_status must be true or false")
    outcome = unlink_pull_request(
        call.repositories, call.context, issue.issue_id, str(call.require("link_id")), revert_status=revert
    )
    return unlinked_read(call.repositories, outcome).model_dump(mode="json")


PULL_REQUEST_LINK_TOOLS: tuple[Tool, ...] = (
    Tool(
        name="unlink_pull_request",
        description=(
            "Unlink a pull request that was linked to the wrong issue. Any member of the issue's team may unlink "
            "one. It stays unlinked: later edits, merges and resyncs of the pull request neither link it again "
            "nor move the issue. The unlink is recorded in the issue's history. With revert_status true, an "
            "issue the link moved goes back to the status it had before, and out of a cycle an automatic add "
            "put it in, unless someone changed its status since; the answer's revert says which happened."
        ),
        scopes=("issues:write",),
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "link_id": string(PULL_REQUEST_LINK_HELP),
                "revert_status": {
                    "type": "boolean",
                    "description": "Put back the status the link moved the issue from, false by default",
                },
            },
            required=("issue_id", "link_id"),
        ),
        handler=_unlink_pull_request,
        destructive=True,
    ),
)
