"""The MCP tools over agent sessions: opening one on an issue, recording its activity, and reading it back.

Each calls `app.common.agent_sessions`, the path the REST routes run, so a tool
meets the rules a route meets: a session is readable exactly when its issue is,
only the session's agent records agent activity or edits the plan, only a person
prompts, and the state is derived from the activities rather than set. The
answers are the routes' own `AgentSessionRead` and `AgentActivityRead` shapes.
"""

from __future__ import annotations

from typing import Any, Optional

from app.common import agent_sessions
from app.common.api.schemas.agent_sessions import AgentActivityRead, AgentSessionRead
from app.common.db.dynamo.agent_sessions import (
    AGENT_ACTIVITY_TYPES,
    AGENT_SESSION_STATES,
    EXTERNAL_URLS_MAX,
    PLAN_MAX_STEPS,
    ActivityContent,
    AgentSession,
    ExternalUrl,
    PlanStep,
)
from app.domains.integrations.mcp.issue_tools import ISSUE_REF
from app.domains.integrations.mcp.toolkit import (
    Tool,
    ToolCall,
    enum,
    issue_ref,
    limit,
    object_schema,
    page_properties,
    resolve_user,
    string,
)

SIGNALS: tuple[str, ...] = ("stop", "continue", "auth", "select")

STATE_RULES = (
    "A session's state is derived from its activities, never set: a thought or an action makes it active, an "
    "elicitation awaiting_input, a response complete, an error error, and a person's prompt sends it back to pending, "
    "reopening a finished session, unless the prompt carries the stop signal, which completes it."
)

SESSION_ID = string("The agent session's id, as list_agent_sessions or create_agent_session answered it")


def _session_json(row: AgentSession) -> dict[str, Any]:
    """One session in the shape the REST routes answer.

    Args:
        row: The stored session.

    Returns:
        The session as JSON.
    """
    return AgentSessionRead.from_row(row).model_dump(mode="json")


def _list_sessions(call: ToolCall) -> Any:
    """One page of the sessions the caller can read, on one issue or across the workspace.

    Args:
        call: The list_agent_sessions call.

    Returns:
        The sessions, most recently updated first, and the cursor for the next page.
    """
    issue_value = call.optional("issue_id")
    issue_id: Optional[str] = issue_ref(call, issue_value).issue_id if issue_value is not None else None
    rows, next_cursor = agent_sessions.session_page(
        call.repositories,
        call.context,
        agent_id=resolve_user(call, call.optional("agent_id")),
        state=call.optional("state"),
        issue_id=issue_id,
        cursor=call.optional("cursor"),
        limit=limit(call.optional("limit")),
    )
    return {"sessions": [_session_json(row) for row in rows], "next_cursor": next_cursor}


def _get_session(call: ToolCall) -> Any:
    """One session with one page of its activities.

    Args:
        call: The get_agent_session call.

    Returns:
        The session, its activities oldest first, and the cursor for the next page of them.
    """
    session_id = str(call.require("session_id"))
    session = agent_sessions.load_session(call.repositories, call.context, session_id)
    rows, next_cursor = agent_sessions.activity_page(
        call.repositories,
        call.context,
        session_id,
        cursor=call.optional("cursor"),
        limit=limit(call.optional("limit")),
    )
    return {
        "session": _session_json(session),
        "activities": [AgentActivityRead.from_row(row).model_dump(mode="json") for row in rows],
        "next_cursor": next_cursor,
    }


def _create_session(call: ToolCall) -> Any:
    """Open a session on an issue, or answer the one the agent already has open there.

    Args:
        call: The create_agent_session call.

    Returns:
        The session, with `created` saying whether this call opened it.
    """
    issue = issue_ref(call, call.require("issue_id"))
    opened = agent_sessions.open_session(
        call.repositories,
        call.context,
        issue.issue_id,
        agent_id=resolve_user(call, call.optional("agent_id")),
        source_comment_id=call.optional("source_comment_id"),
    )
    return {**_session_json(opened.session), "created": opened.created}


def _append_activity(call: ToolCall) -> Any:
    """Record one activity in a session, moving the session to the state the activity leaves it in.

    Args:
        call: The append_agent_activity call.

    Returns:
        The stored activity and the session's new state.
    """
    content = ActivityContent(
        type=call.require("type"),
        body=call.optional("body"),
        action=call.optional("action"),
        parameter=call.optional("parameter"),
        result=call.optional("result"),
    )
    appended = agent_sessions.append_activity(
        call.repositories,
        call.context,
        str(call.require("session_id")),
        content=content,
        signal=call.optional("signal"),
        ephemeral=bool(call.optional("ephemeral", False)),
    )
    return {
        "activity": AgentActivityRead.from_row(appended.activity).model_dump(mode="json"),
        "state": appended.after.state,
        "previous_state": appended.before.state,
    }


def _update_session(call: ToolCall) -> Any:
    """Replace a session's plan or external links, each whole, keeping whichever is left out.

    Args:
        call: The update_agent_session call.

    Returns:
        The updated session.
    """
    plan_value = call.optional("plan")
    urls_value = call.optional("external_urls")
    plan = [PlanStep.model_validate(step) for step in plan_value] if plan_value is not None else None
    urls = [ExternalUrl.model_validate(link) for link in urls_value] if urls_value is not None else None
    updated = agent_sessions.update_session(
        call.repositories, call.context, str(call.require("session_id")), plan=plan, external_urls=urls
    )
    return _session_json(updated)


PLAN_STEP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "content": string("What the step does, one line"),
        "status": enum(("pending", "in_progress", "completed", "canceled"), "Where the step stands"),
    },
    "required": ["content", "status"],
    "additionalProperties": False,
}

EXTERNAL_URL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "label": string("The link's text, such as Pull request or Run log"),
        "url": string("The absolute URL"),
    },
    "required": ["label", "url"],
    "additionalProperties": False,
}

READ = ("agent_sessions:read",)

WRITE = ("agent_sessions:write",)

AGENT_SESSION_TOOLS: tuple[Tool, ...] = (
    Tool(
        name="list_agent_sessions",
        description="Agent sessions the caller can read, most recently updated first: an agent's record of working "
        "an issue, as Linear's AgentSession is. Name an issue for its sessions, or leave it out to list across the "
        "workspace, narrowed by agent_id and state. An agent key sees only its own sessions. Each session carries "
        f"its state, plan and external_urls. {STATE_RULES}",
        scopes=READ,
        schema=object_schema(
            {
                "issue_id": string(f"Only sessions on this issue. {ISSUE_REF}"),
                "agent_id": string("Only this agent's sessions, by user id; 'me' for the calling agent"),
                "state": enum(AGENT_SESSION_STATES, "Only sessions in this state"),
                **page_properties(),
            }
        ),
        handler=_list_sessions,
    ),
    Tool(
        name="get_agent_session",
        description="One agent session with a page of its activities, oldest first. An activity is a thought, an "
        "action (action, parameter, result), an elicitation, a response, an error or a person's prompt. An "
        "ephemeral activity shows only while it is the latest; the next activity replaces it. Page further with "
        "next_cursor.",
        scopes=READ,
        schema=object_schema({"session_id": SESSION_ID, **page_properties()}, ("session_id",)),
        handler=_get_session,
    ),
    Tool(
        name="create_agent_session",
        description="Open an agent session on an issue, or answer the one the agent already has open there "
        "(created says which); an agent has at most one open session per issue. An agent key opens its own and may "
        "leave agent_id out. A person names an active agent of the workspace that can read the issue. The session "
        "starts pending until its agent records activity.",
        scopes=WRITE,
        schema=object_schema(
            {
                "issue_id": string(ISSUE_REF),
                "agent_id": string("The agent the session is for, by user id; required when a person calls"),
                "source_comment_id": string("The comment on this issue that started the session, if any"),
            },
            ("issue_id",),
        ),
        handler=_create_session,
        idempotent=True,
    ),
    Tool(
        name="append_agent_activity",
        description="Record one activity in an agent session and move the session to the state it leaves it in. "
        "Only the session's agent records thought, action, elicitation, response and error; prompts are human-only, "
        "recorded by a person who can read the issue. An action carries action and parameter, and result once it "
        "has one; every other type carries body. Signals: stop or continue on a prompt, auth or select on an "
        "elicitation. Only a thought or an action may be ephemeral, shown until the next activity replaces it. "
        f"{STATE_RULES}",
        scopes=WRITE,
        schema=object_schema(
            {
                "session_id": SESSION_ID,
                "type": enum(AGENT_ACTIVITY_TYPES, "What kind of activity this is"),
                "body": string("The text, markdown; required for every type but action"),
                "action": string("For an action: what was done, such as Searching or Running tests"),
                "parameter": string("For an action: what it was done to, such as a query or a file path"),
                "result": string("For an action: what came of it, once known"),
                "signal": enum(SIGNALS, "stop or continue on a prompt; auth or select on an elicitation"),
                "ephemeral": {
                    "type": "boolean",
                    "description": "A thought or an action shown only until the next activity replaces it",
                },
            },
            ("session_id", "type"),
        ),
        handler=_append_activity,
    ),
    Tool(
        name="update_agent_session",
        description="Replace an agent session's plan or its external links, each whole; a field left out is kept "
        "and an empty list clears it. Only the session's agent may. The plan is the checklist a person sees beside "
        "the session; external_urls link out to the agent's own pages, such as its run log or a pull request.",
        scopes=WRITE,
        schema=object_schema(
            {
                "session_id": SESSION_ID,
                "plan": {
                    "type": "array",
                    "items": PLAN_STEP_SCHEMA,
                    "maxItems": PLAN_MAX_STEPS,
                    "description": "The whole plan, in order",
                },
                "external_urls": {
                    "type": "array",
                    "items": EXTERNAL_URL_SCHEMA,
                    "maxItems": EXTERNAL_URLS_MAX,
                    "description": "Every link out of the session",
                },
            },
            ("session_id",),
        ),
        handler=_update_session,
        idempotent=True,
    ),
)
