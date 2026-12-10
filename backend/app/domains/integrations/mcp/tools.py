"""The MCP tool registry: every tool, in the order `tools/list` answers them.

The tools live one module per area on the shared record in `toolkit`. Each one
reads and writes through the same `app.common` paths the HTTP routes run, checks
the same role, and needs the same scope its route does, so MCP is not a second
authorization system and never exceeds the signed-in user's role.

Destructive tools carry `destructiveHint`. The one irreversible tool is
`delete_team`, held to a workspace owner or admin as its route is. Nothing here
deletes a workspace, touches billing, mints API keys or OAuth clients, or manages
the GitHub App. The agent profile tools reach only the caller's own profiles,
whatever workspace the credential is bound to.
"""

from __future__ import annotations

import json
from typing import Any

from app.common.db.dynamo.workspaces import WorkspaceFeature
from app.domains.integrations.mcp.agent_profile_tools import AGENT_PROFILE_TOOLS
from app.domains.integrations.mcp.asana_import_tools import ASANA_IMPORT_TOOLS
from app.domains.integrations.mcp.attachment_tools import ATTACHMENT_TOOLS
from app.domains.integrations.mcp.audit_tools import AUDIT_TOOLS
from app.domains.integrations.mcp.channel_tools import CHANNEL_TOOLS
from app.domains.integrations.mcp.comment_tools import COMMENT_TOOLS
from app.domains.integrations.mcp.customer_tools import CUSTOMER_TOOLS
from app.domains.integrations.mcp.dashboard_tools import DASHBOARD_TOOLS
from app.domains.integrations.mcp.document_tools import DOCUMENT_TOOLS
from app.domains.integrations.mcp.draft_tools import DRAFT_TOOLS
from app.domains.integrations.mcp.email_intake_tools import EMAIL_INTAKE_TOOLS
from app.domains.integrations.mcp.export_tools import EXPORT_TOOLS
from app.domains.integrations.mcp.favorite_tools import FAVORITE_TOOLS
from app.domains.integrations.mcp.import_tools import IMPORT_TOOLS
from app.domains.integrations.mcp.initiative_tools import INITIATIVE_TOOLS
from app.domains.integrations.mcp.issue_link_tools import ISSUE_LINK_TOOLS
from app.domains.integrations.mcp.issue_tools import ISSUE_TOOLS
from app.domains.integrations.mcp.jira_import_tools import JIRA_IMPORT_TOOLS
from app.domains.integrations.mcp.member_status_tools import MEMBER_STATUS_TOOLS
from app.domains.integrations.mcp.planning_tools import PLANNING_TOOLS
from app.domains.integrations.mcp.project_label_tools import PROJECT_LABEL_TOOLS
from app.domains.integrations.mcp.project_status_tools import PROJECT_STATUS_TOOLS
from app.domains.integrations.mcp.pull_request_link_tools import PULL_REQUEST_LINK_TOOLS
from app.domains.integrations.mcp.pulse_tools import PULSE_TOOLS
from app.domains.integrations.mcp.recurring_tools import RECURRING_TOOLS
from app.domains.integrations.mcp.release_tools import RELEASE_TOOLS
from app.domains.integrations.mcp.review_tools import REVIEW_TOOLS
from app.domains.integrations.mcp.standup_tools import STANDUP_TOOLS
from app.domains.integrations.mcp.sync_tools import SYNC_TOOLS
from app.domains.integrations.mcp.team_tools import TEAM_TOOLS
from app.domains.integrations.mcp.template_tools import TEMPLATE_TOOLS
from app.domains.integrations.mcp.toolkit import Tool, ToolCall
from app.domains.integrations.mcp.transition_tools import TRANSITION_TOOLS
from app.domains.integrations.mcp.triage_tools import TRIAGE_TOOLS
from app.domains.integrations.mcp.update_thread_tools import UPDATE_THREAD_TOOLS
from app.domains.integrations.mcp.view_tools import VIEW_TOOLS
from app.domains.integrations.mcp.workflow_tools import WORKFLOW_TOOLS
from app.domains.integrations.mcp.workspace_tools import WORKSPACE_TOOLS

TOOLS: tuple[Tool, ...] = (
    *ISSUE_TOOLS,
    *REVIEW_TOOLS,
    *TEAM_TOOLS,
    *WORKFLOW_TOOLS,
    *TEMPLATE_TOOLS,
    *RECURRING_TOOLS,
    *TRANSITION_TOOLS,
    *SYNC_TOOLS,
    *EMAIL_INTAKE_TOOLS,
    *CHANNEL_TOOLS,
    *STANDUP_TOOLS,
    *PLANNING_TOOLS,
    *UPDATE_THREAD_TOOLS,
    *PROJECT_LABEL_TOOLS,
    *PROJECT_STATUS_TOOLS,
    *INITIATIVE_TOOLS,
    *PULSE_TOOLS,
    *DOCUMENT_TOOLS,
    *CUSTOMER_TOOLS,
    *RELEASE_TOOLS,
    *VIEW_TOOLS,
    *DASHBOARD_TOOLS,
    *FAVORITE_TOOLS,
    *DRAFT_TOOLS,
    *WORKSPACE_TOOLS,
    *EXPORT_TOOLS,
    *IMPORT_TOOLS,
    *ASANA_IMPORT_TOOLS,
    *JIRA_IMPORT_TOOLS,
    *AUDIT_TOOLS,
    *TRIAGE_TOOLS,
    *AGENT_PROFILE_TOOLS,
    *COMMENT_TOOLS,
    *ISSUE_LINK_TOOLS,
    *PULL_REQUEST_LINK_TOOLS,
    *ATTACHMENT_TOOLS,
    *MEMBER_STATUS_TOOLS,
)

TOOLS_BY_NAME: dict[str, Tool] = {tool.name: tool for tool in TOOLS}

FEATURE_OF_TOOL: dict[str, WorkspaceFeature] = {
    tool.name: feature
    for tools, feature in (
        (INITIATIVE_TOOLS, WorkspaceFeature.INITIATIVES),
        (PULSE_TOOLS, WorkspaceFeature.PULSE),
        (DOCUMENT_TOOLS, WorkspaceFeature.DOCUMENTS),
        (CUSTOMER_TOOLS, WorkspaceFeature.CUSTOMERS),
        (RELEASE_TOOLS, WorkspaceFeature.RELEASES),
    )
    for tool in tools
}
"""The area each tool belongs to, so a write tool is refused while its area is turned off."""

__all__ = ["FEATURE_OF_TOOL", "TOOLS", "TOOLS_BY_NAME", "Tool", "ToolCall", "render"]


def render(value: Any) -> str:
    """One tool's answer as the text content MCP carries.

    JSON rather than prose, because every consumer is a language model reading a
    structure it will chain further calls from, and indentation costs tokens for
    nothing a model needs.
    """
    return json.dumps(value, default=str, sort_keys=True)
