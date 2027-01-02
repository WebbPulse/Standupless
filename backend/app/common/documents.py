"""Documents under projects, initiatives and teams, shared by the planning routes, search and the MCP tools.

Held in `common` because the integrations image may not import another domain's
code, and a document an agent writes must pass the same rights, keep the same
history and leave the same backlinks a person's does.

A document is read by whoever reads its parent. A project's documents are written
by a writer on any of its visible teams, a team's by a member of that team, and
an initiative's by any workspace member who is not a guest and can see it, which
is who edits the parent itself. Deleting one is its author's, a workspace admin's, an admin of
the team or one of the project's teams, or the initiative's creator or owner.
Moving one to another parent takes the right to edit under both.

History is kept per edit session rather than per keystroke: an editor saving as
they type keeps writing over one version, and the state before the session is
kept once another person edits or the last edit is `SESSION_GAP` old. Restoring
a version is an edit that always keeps the body it replaced, so it can be undone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Iterable, Optional, cast

from fastapi import HTTPException, status
from webbpulse.dynamodb import ConditionFailed, encode_start_key

from app.common import document_templates
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import decode_offset_cursor, digest_scope, encode_offset_cursor, resume_key
from app.common.api.schemas.documents import (
    DocumentCreate,
    DocumentMentionRead,
    DocumentPatch,
    DocumentRead,
    DocumentSummaryRead,
    DocumentVersionRead,
    DocumentVersionRestore,
)
from app.common.body_versions import body_changed, body_condition, body_version, is_stale
from app.common.change_source import ChangeSource
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.documents import (
    DOCUMENT_INDEX_KEY_ATTRIBUTES,
    LIST_MAX,
    PARENT_KINDS,
    Document,
    DocumentBody,
    DocumentMention,
    DocumentVersion,
    ParentKind,
    document_key,
    new_document_id,
    summary_keys,
)
from app.common.db.dynamo.planning import Initiative, Project
from app.common.db.dynamo.search_index import (
    RECENT_ROWS_MAX,
    RECENT_WINDOW,
    SearchQuery,
    ranked_terms,
    split_document_doc,
)
from app.common.db.dynamo.teams import Team
from app.common.initiative_writes import load_initiative
from app.common.issue_key_search import KEY_NUMBER
from app.common.issue_privacy import can_see_issue
from app.common.planning_rules import (
    can_see_initiative,
    forbidden,
    load_readable_project,
    not_found,
    team_role,
    unprocessable,
    visible_project_teams,
)

SESSION_GAP = timedelta(minutes=10)
"""How long one editor may pause before their next edit starts a new version."""

MENTIONS_MAX = 50
"""The most issue keys one document resolves into backlinks."""

TERMS_MAX = 1000
"""The most distinct search terms one document keeps, taken from the title first and then the body."""

MENTION_PATTERN = re.compile(rf"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{{1,5}})-({KEY_NUMBER})")
"""An issue key as a person writes one in prose or a link: an uppercase team prefix and a number."""


@dataclass
class Parent:
    """The project, initiative or team a document sits under, as this caller sees it."""

    kind: ParentKind
    parent_id: str
    name: str
    teams: list[str] = field(default_factory=list)
    owners: tuple[str | None, ...] = ()


@dataclass
class Rights:
    """One caller's edit and delete rights on documents, with team roles read once per team."""

    repositories: Repositories
    context: AuthzContext
    roles: dict[str, str | None] = field(default_factory=dict)

    def role(self, team_id: str) -> str | None:
        """The caller's role on one team, cached for the request."""
        if team_id not in self.roles:
            self.roles[team_id] = team_role(self.repositories, self.context, team_id)
        return self.roles[team_id]

    def can_edit(self, parent: Parent) -> bool:
        """Whether the caller may create and edit documents under one parent."""
        if parent.kind == "initiative":
            return not self.context.is_guest
        return any(self.role(team_id) is not None for team_id in parent.teams)

    def can_delete(self, parent: Parent, document: Document) -> bool:
        """Whether the caller may delete one document."""
        if document.author_id == self.context.user_id or self.context.acts_as_workspace_admin:
            return True
        if parent.kind == "initiative":
            return not self.context.is_guest and self.context.user_id in parent.owners
        return any(self.role(team_id) == "admin" for team_id in parent.teams)


def conflict(message: str) -> HTTPException:
    """A 409 carrying the product's error envelope."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"error_code": "CONFLICT", "message": message},
    )


def load_parent(repositories: Repositories, context: AuthzContext, parent_kind: str, parent_id: str) -> Parent:
    """A parent the caller may read, or the 404 or 403 its own loader gives."""
    if parent_kind == "project":
        project, teams = load_readable_project(repositories, context, parent_id)
        return Parent(kind="project", parent_id=project.project_id, name=project.name, teams=teams)
    if parent_kind == "initiative":
        initiative = load_initiative(repositories, context, parent_id)
        return Parent(
            kind="initiative",
            parent_id=initiative.initiative_id,
            name=initiative.name,
            owners=(initiative.created_by, initiative.owner_id),
        )
    if parent_kind == "team":
        team = repositories.teams.get(context.workspace_id, parent_id)
        if team is None or not context.can_see_team(team.team_id):
            raise not_found()
        return Parent(kind="team", parent_id=team.team_id, name=team.name, teams=[team.team_id])
    raise not_found()


@dataclass
class WorkspaceRows:
    """The workspace's teams, projects and initiatives, each listed at most once and only when first asked for.

    One request that needs the same lists for several purposes, such as a search
    matching projects, initiatives and documents, shares one of these so each
    list costs a single read however many callers use it.

    Attributes:
        repositories: The repositories to read from.
        workspace_id: The workspace whose rows are listed.
    """

    repositories: Repositories
    workspace_id: str
    _teams: Optional[list[Team]] = field(default=None, init=False)
    _projects: Optional[list[Project]] = field(default=None, init=False)
    _initiatives: Optional[list[Initiative]] = field(default=None, init=False)

    def teams(self) -> list[Team]:
        """Every live team of the workspace, read on first use.

        Returns:
            The teams, oldest first.
        """
        listed = self._teams
        if listed is None:
            listed = self.repositories.teams.list_for_workspace(self.workspace_id)
            self._teams = listed
        return listed

    def projects(self) -> list[Project]:
        """Every project of the workspace, read on first use.

        Returns:
            The projects, in the repository's order.
        """
        listed = self._projects
        if listed is None:
            listed = self.repositories.planning.list_projects(self.workspace_id)
            self._projects = listed
        return listed

    def initiatives(self) -> list[Initiative]:
        """Every initiative of the workspace, read on first use.

        Returns:
            The initiatives, in the repository's order.
        """
        listed = self._initiatives
        if listed is None:
            listed = self.repositories.planning.list_initiatives(self.workspace_id, max_items=None)
            self._initiatives = listed
        return listed


def readable_parents(
    repositories: Repositories, context: AuthzContext, rows: Optional[WorkspaceRows] = None
) -> dict[tuple[str, str], Parent]:
    """Every parent the caller may read, keyed by kind and id.

    One read each of the projects, the initiatives and the teams, so a workspace listing
    or a search decides every document's visibility without a read per document.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        rows: Lists already read in this request, shared rather than read again.

    Returns:
        The readable parents by kind and id.
    """
    source = rows if rows is not None else WorkspaceRows(repositories, context.workspace_id)
    teams = [team for team in source.teams() if context.can_see_team(team.team_id)]
    visible = {team.team_id for team in teams}
    parents: dict[tuple[str, str], Parent] = {}
    for project in source.projects():
        project_teams = visible_project_teams(project, visible)
        if project_teams:
            parents[("project", project.project_id)] = Parent(
                kind="project", parent_id=project.project_id, name=project.name, teams=project_teams
            )
    if not context.is_guest:
        for initiative in source.initiatives():
            if not can_see_initiative(context, initiative):
                continue
            parents[("initiative", initiative.initiative_id)] = Parent(
                kind="initiative",
                parent_id=initiative.initiative_id,
                name=initiative.name,
                owners=(initiative.created_by, initiative.owner_id),
            )
    for team in teams:
        parents[("team", team.team_id)] = Parent(
            kind="team", parent_id=team.team_id, name=team.name, teams=[team.team_id]
        )
    return parents


@dataclass
class PageParents:
    """The parents of one page of documents, each read once and only when a document on the page names it.

    The workspace listing decides each document's visibility through this rather
    than through `readable_parents`, so a page reads the parents it shows, never
    every project and initiative in the workspace.

    Attributes:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        resolved: Each parent read so far, `None` when the caller may not read it.
        visible_teams: The names of the teams the caller can see, by id, once read.
    """

    repositories: Repositories
    context: AuthzContext
    resolved: dict[tuple[str, str], Parent | None] = field(default_factory=dict)
    visible_teams: dict[str, str] | None = field(default=None, init=False)

    def teams(self) -> dict[str, str]:
        """The names of the teams the caller can see, by id, read once.

        Returns:
            Each visible team's name, by team id.
        """
        if self.visible_teams is None:
            self.visible_teams = {
                team.team_id: team.name
                for team in self.repositories.teams.list_for_workspace(self.context.workspace_id)
                if self.context.can_see_team(team.team_id)
            }
        return self.visible_teams

    def parent(self, parent_kind: str, parent_id: str) -> Parent | None:
        """One parent as this caller sees it, or `None` when they may not read it.

        Args:
            parent_kind: `project`, `initiative` or `team`.
            parent_id: The parent's id.

        Returns:
            The parent, or `None` when it is gone or hidden from the caller.
        """
        key = (parent_kind, parent_id)
        if key not in self.resolved:
            self.resolved[key] = self._read(parent_kind, parent_id)
        return self.resolved[key]

    def readable(self, document: Document) -> bool:
        """Whether the caller may read one document, which is whether they may read its parent.

        Args:
            document: The document.

        Returns:
            True when its parent is readable.
        """
        return self.parent(document.parent_kind, document.parent_id) is not None

    def load(self, documents: Iterable[Document]) -> None:
        """Read the parents some documents name in batches, so checking each document reads nothing more.

        Args:
            documents: The documents whose parents are about to be asked for.
        """
        wanted = {(document.parent_kind, document.parent_id) for document in documents} - self.resolved.keys()
        project_ids = {parent_id for kind, parent_id in wanted if kind == "project"}
        initiative_ids = {parent_id for kind, parent_id in wanted if kind == "initiative"}
        planning = self.repositories.planning
        workspace_id = self.context.workspace_id
        if project_ids:
            projects = {row.project_id: row for row in planning.get_projects(workspace_id, project_ids)}
            for parent_id in project_ids:
                self.resolved[("project", parent_id)] = self._project_parent(projects.get(parent_id))
        if initiative_ids and not self.context.is_guest:
            initiatives = {row.initiative_id: row for row in planning.get_initiatives(workspace_id, initiative_ids)}
            for parent_id in initiative_ids:
                self.resolved[("initiative", parent_id)] = self._initiative_parent(initiatives.get(parent_id))

    def _project_parent(self, project: Project | None) -> Parent | None:
        """A project as a parent, or `None` when it is gone or on no team the caller sees."""
        if project is None:
            return None
        project_teams = visible_project_teams(project, set(self.teams()))
        if not project_teams:
            return None
        return Parent(kind="project", parent_id=project.project_id, name=project.name, teams=project_teams)

    def _initiative_parent(self, initiative: Initiative | None) -> Parent | None:
        """An initiative as a parent, or `None` when it is gone or hidden from the caller."""
        if self.context.is_guest or initiative is None or not can_see_initiative(self.context, initiative):
            return None
        return Parent(
            kind="initiative",
            parent_id=initiative.initiative_id,
            name=initiative.name,
            owners=(initiative.created_by, initiative.owner_id),
        )

    def _read(self, parent_kind: str, parent_id: str) -> Parent | None:
        """Read one parent and decide whether the caller may read it, as `readable_parents` does.

        Args:
            parent_kind: `project`, `initiative` or `team`.
            parent_id: The parent's id.

        Returns:
            The parent, or `None` when it is gone or hidden from the caller.
        """
        workspace_id = self.context.workspace_id
        if parent_kind == "project":
            return self._project_parent(self.repositories.planning.get_project(workspace_id, parent_id))
        if parent_kind == "initiative":
            if self.context.is_guest:
                return None
            return self._initiative_parent(self.repositories.planning.get_initiative(workspace_id, parent_id))
        if parent_kind == "team":
            name = self.teams().get(parent_id)
            if name is None:
                return None
            return Parent(kind="team", parent_id=parent_id, name=name, teams=[parent_id])
        return None


def mention_keys(*parts: str | None) -> list[str]:
    """The distinct issue keys some text names, in the order written, capped at `MENTIONS_MAX`."""
    keys: dict[str, None] = {}
    for part in parts:
        for match in MENTION_PATTERN.finditer(part or ""):
            keys[f"{match.group(1)}-{int(match.group(2))}"] = None
            if len(keys) >= MENTIONS_MAX:
                return list(keys)
    return list(keys)


def resolve_mentions(repositories: Repositories, context: AuthzContext, keys: Iterable[str]) -> list[DocumentMention]:
    """The issues the keys name that this caller can see, one entry per issue.

    A key in a team the writer cannot see resolves to nothing, so a document never
    records, and never shows its readers, an issue its writer could not open.
    """
    teams: dict[str, str | None] = {}
    found: list[DocumentMention] = []
    seen: set[str] = set()
    for key in keys:
        prefix, _, number = key.rpartition("-")
        if prefix not in teams:
            team = repositories.teams.get_by_key_prefix(context.workspace_id, prefix)
            teams[prefix] = team.team_id if team is not None else None
        team_id = teams[prefix]
        if team_id is None or not context.can_see_team(team_id):
            continue
        issue = repositories.issues.get_by_number(context.workspace_id, team_id, int(number))
        if issue is None or issue.issue_id in seen or not can_see_issue(repositories, context, issue):
            continue
        seen.add(issue.issue_id)
        found.append(DocumentMention(key=key, issue_id=issue.issue_id, team_id=issue.team_id))
    return found


def _summary(rights: Rights, parent: Parent, document: Document) -> DocumentSummaryRead:
    """One document's listing shape, with this caller's rights on it."""
    return DocumentSummaryRead(
        document_id=document.document_id,
        workspace_id=document.workspace_id,
        parent_kind=document.parent_kind,
        parent_id=document.parent_id,
        parent_name=parent.name,
        title=document.title,
        icon=document.icon,
        author_id=document.author_id,
        updated_by=document.updated_by,
        source=cast("ChangeSource | None", document.source),
        created_at=document.created_at,
        updated_at=document.updated_at,
        can_edit=rights.can_edit(parent),
        can_delete=rights.can_delete(parent, document),
    )


def _read(rights: Rights, parent: Parent, document: Document, body: DocumentBody) -> DocumentRead:
    """One document in full, its mentions narrowed to the issues this caller can see."""
    return DocumentRead(
        **_summary(rights, parent, document).model_dump(),
        body=body.body,
        body_version=body_version(body.body),
        mentions=[
            DocumentMentionRead(key=mention.key, issue_id=mention.issue_id, team_id=mention.team_id)
            for mention in document.mentions
            if rights.context.can_see_team(mention.team_id)
        ],
    )


def _by_recency(rows: list[DocumentSummaryRead]) -> list[DocumentSummaryRead]:
    """Documents most recently edited first."""
    return sorted(rows, key=lambda row: row.updated_at, reverse=True)


def list_documents(
    repositories: Repositories, context: AuthzContext, parent_kind: str, parent_id: str
) -> list[DocumentSummaryRead]:
    """Every document of one parent the caller may read, most recently edited first."""
    parent = load_parent(repositories, context, parent_kind, parent_id)
    rights = Rights(repositories, context)
    rows = repositories.documents.list_for_parent(context.workspace_id, parent.kind, parent.parent_id)
    return _by_recency([_summary(rights, parent, row) for row in rows])


def list_workspace_documents(
    repositories: Repositories,
    context: AuthzContext,
    *,
    cursor: Optional[str] = None,
    limit: int = LIST_MAX,
) -> tuple[list[DocumentSummaryRead], Optional[str]]:
    """One page of the documents the caller may read across the workspace, most recently edited first.

    Once the document recency backfill has run, the page is read off
    `workspace_id-document_recency-index` with a keyed cursor, and only the parents
    the page names are read. Before it, the whole document prefix is read and paged
    by offset, as the listing always did.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        cursor: The previous page's cursor, or `None` for the first page.
        limit: The most documents to answer.

    Returns:
        The page's documents and the next page's cursor, or `None` at the end.
    """
    scope = f"documents:{context.workspace_id}"
    rights = Rights(repositories, context)
    if repositories.documents.recency_ready():
        return _keyed_document_page(repositories, context, rights, cursor, limit, digest_scope(f"keyed:{scope}"))
    parents = readable_parents(repositories, context)
    rows = repositories.documents.list_for_workspace(context.workspace_id)
    ordered = _by_recency(
        [
            _summary(rights, parents[(row.parent_kind, row.parent_id)], row)
            for row in rows
            if (row.parent_kind, row.parent_id) in parents
        ]
    )
    offset_scope = digest_scope(scope)
    offset = decode_offset_cursor(cursor, offset_scope)
    end = offset + limit
    return ordered[offset:end], encode_offset_cursor(end, offset_scope) if end < len(ordered) else None


def _keyed_document_page(
    repositories: Repositories,
    context: AuthzContext,
    rights: Rights,
    cursor: Optional[str],
    limit: int,
    scope: str,
) -> tuple[list[DocumentSummaryRead], Optional[str]]:
    """One page of the workspace documents list, read off the document recency index.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        rights: The caller's edit and delete rights, cached for the request.
        cursor: The previous page's cursor, or `None` for the first page.
        limit: The most documents to answer.
        scope: The digest a cursor is bound to.

    Returns:
        The page's documents and the next page's cursor, or `None` at the end.
    """
    parents = PageParents(repositories, context)
    start_key = _document_start_key(resume_key(cursor, scope), context.workspace_id)
    rows, last_key = repositories.documents.page_for_workspace(
        context.workspace_id, limit=limit, start_key=start_key, keep=parents.readable
    )
    window: list[DocumentSummaryRead] = []
    for row in rows:
        parent = parents.parent(row.parent_kind, row.parent_id)
        if parent is not None:
            window.append(_summary(rights, parent, row))
    return window, encode_start_key(last_key, scope=scope) if last_key is not None else None


def _document_start_key(payload: Optional[dict[str, Any]], workspace_id: str) -> Optional[dict[str, Any]]:
    """A decoded cursor as a document recency index key, or `None` to start from the first page.

    Args:
        payload: The cursor's decoded start key, or `None` when it would not decode.
        workspace_id: The workspace being listed, which the key must name.

    Returns:
        The key, when it holds exactly the index's string attributes and this workspace.
    """
    if payload is None or set(payload) != set(DOCUMENT_INDEX_KEY_ATTRIBUTES):
        return None
    if not all(isinstance(value, str) for value in payload.values()) or payload["workspace_id"] != workspace_id:
        return None
    return payload


def document_terms(title: str, body: str) -> list[str]:
    """The search terms one document keeps, title first, sorted as they are stored."""
    return sorted(ranked_terms(title, body, cap=TERMS_MAX))


def _latest_first(rows: Iterable[Document]) -> list[Document]:
    """Documents most recently edited first, the newest id first among equal edit times."""
    return sorted(rows, key=lambda row: (row.updated_at, row.document_id), reverse=True)


def search_documents(
    repositories: Repositories,
    context: AuthzContext,
    query: SearchQuery,
    limit: int,
    rows: Optional[WorkspaceRows] = None,
) -> list[DocumentSummaryRead]:
    """Readable documents whose own terms, or those terms with their parent's name, match the query.

    Documents matching on their own terms come first, then those that need the
    parent's name, each group most recently edited first and the newest id first
    among equal edit times. Parent names are tokenized at query time, so a renamed parent matches straight away.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        query: The parsed search.
        limit: The most documents to answer.
        rows: Lists already read in this request, shared rather than read again.

    Returns:
        The matching documents, at most `limit`.
    """
    if not query:
        return []
    parents = readable_parents(repositories, context, rows)
    rights = Rights(repositories, context)
    parent_terms: dict[tuple[str, str], set[str]] = {}
    own: list[Document] = []
    through_parent: list[Document] = []
    for row in repositories.documents.list_for_workspace(context.workspace_id, max_items=None):
        key = (row.parent_kind, row.parent_id)
        parent = parents.get(key)
        if parent is None:
            continue
        if query.matches(row.terms):
            own.append(row)
            continue
        if key not in parent_terms:
            parent_terms[key] = ranked_terms(parent.name)
        if query.matches([*row.terms, *parent_terms[key]]):
            through_parent.append(row)
    hits = [*_latest_first(own), *_latest_first(through_parent)]
    return [_summary(rights, parents[(row.parent_kind, row.parent_id)], row) for row in hits[:limit]]


def search_posted_documents(
    repositories: Repositories,
    context: AuthzContext,
    query: SearchQuery,
    limit: int,
    docs: list[str],
    parents: PageParents,
) -> list[DocumentSummaryRead]:
    """Readable documents matching the query, answered from their postings rather than a read of every document.

    Every match is fetched and ranked as `search_documents` ranks: documents
    matching on their own terms first, then those that need their parent's name,
    each group most recently edited first and the newest id first among equal edit
    times. Each hit is checked against the current row and its parent's current
    name, so a stale posting never answers. Documents edited in the last
    `RECENT_WINDOW` are matched from their rows as well, so one is found before the
    search consumer has posted it. Such a row must hold one of the query's words
    itself, so its parent is read only when it could be a hit; a document matching
    through its parent's name alone waits for its posting. Reads grow with the
    matches and the parents they name, never with the workspace's documents.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        query: The parsed search.
        limit: The most documents to answer.
        docs: The posting ids of every match.
        parents: The parents read so far in this request, deciding visibility per hit.

    Returns:
        The matching documents, at most `limit`.
    """
    if not query:
        return []
    workspace_id = context.workspace_id
    named = [parts for parts in map(split_document_doc, docs) if parts is not None]
    keys = [document_key(parent_kind, parent_id, document_id) for document_id, parent_kind, parent_id in named]
    recent = repositories.documents.edited_since(workspace_id, utc_now() - RECENT_WINDOW, limit=RECENT_ROWS_MAX)
    found = {row.document_id: row for row in recent if query.matches_some(row.terms)}
    found.update((row.document_id, row) for row in repositories.documents.get_summaries(workspace_id, keys))
    parents.load(found.values())
    own: list[Document] = []
    through_parent: list[Document] = []
    for row in found.values():
        parent = parents.parent(row.parent_kind, row.parent_id)
        if parent is None:
            continue
        if query.matches(row.terms):
            own.append(row)
        elif query.matches([*row.terms, *ranked_terms(parent.name)]):
            through_parent.append(row)
    rights = Rights(repositories, context)
    hits: list[DocumentSummaryRead] = []
    for row in [*_latest_first(own), *_latest_first(through_parent)][:limit]:
        parent = parents.parent(row.parent_kind, row.parent_id)
        if parent is not None:
            hits.append(_summary(rights, parent, row))
    return hits


def _load(repositories: Repositories, context: AuthzContext, document_id: str) -> tuple[Parent, Document, DocumentBody]:
    """A document the caller may read, with its parent, or a 404."""
    found = repositories.documents.get(context.workspace_id, document_id)
    if found is None:
        raise not_found()
    document, body = found
    try:
        parent = load_parent(repositories, context, document.parent_kind, document.parent_id)
    except HTTPException as exc:
        raise not_found() from exc
    return parent, document, body


def load_readable_document(
    repositories: Repositories, context: AuthzContext, document_id: str
) -> tuple[Parent, Document]:
    """A document the caller may read, with its parent, or a 404."""
    parent, document, _ = _load(repositories, context, document_id)
    return parent, document


def get_document(repositories: Repositories, context: AuthzContext, document_id: str) -> DocumentRead:
    """One document the caller may read, with its body."""
    parent, document, body = _load(repositories, context, document_id)
    return _read(Rights(repositories, context), parent, document, body)


def create_document(
    repositories: Repositories,
    context: AuthzContext,
    parent_kind: str,
    parent_id: str,
    payload: DocumentCreate,
) -> DocumentRead:
    """Write a new document under a parent the caller may edit, from a document template when one is named."""
    if parent_kind not in PARENT_KINDS:
        raise unprocessable(f"parent_kind must be one of {', '.join(PARENT_KINDS)}")
    parent = load_parent(repositories, context, parent_kind, parent_id)
    rights = Rights(repositories, context)
    if not rights.can_edit(parent):
        raise forbidden()
    payload = document_templates.fill_document(repositories, context, parent.teams, payload)
    title = payload.title or document_templates.UNTITLED
    text = payload.body or ""
    keys = mention_keys(title, text)
    now = utc_now()
    document_id = new_document_id()
    document = Document(
        workspace_id=context.workspace_id,
        document_id=document_id,
        parent_kind=parent.kind,
        parent_id=parent.parent_id,
        title=title,
        icon=payload.icon,
        author_id=context.user_id,
        updated_by=context.user_id,
        source=context.source,
        created_at=now,
        updated_at=now,
        terms=document_terms(title, text),
        mention_keys=keys,
        mentions=resolve_mentions(repositories, context, keys),
    )
    body = DocumentBody(
        workspace_id=context.workspace_id,
        document_id=document_id,
        parent_kind=parent.kind,
        parent_id=parent.parent_id,
        body=text,
    )
    try:
        repositories.documents.create(document, body)
    except ConditionFailed as exc:
        raise conflict("That document already exists") from exc
    repositories.subscriptions.subscribe(context.workspace_id, document_id, "", context.user_id, "creator")
    return _read(rights, parent, document, body)


def _destination(
    repositories: Repositories, context: AuthzContext, rights: Rights, parent: Parent, fields: dict[str, object]
) -> Parent:
    """The parent a patch files the document under: its own, or a new one the caller may write under."""
    kind = fields.get("parent_kind")
    parent_id = fields.get("parent_id")
    if kind is None and parent_id is None:
        return parent
    if not isinstance(kind, str) or not isinstance(parent_id, str) or not parent_id:
        raise unprocessable("parent_kind and parent_id move a document together")
    if kind == parent.kind and parent_id == parent.parent_id:
        return parent
    try:
        destination = load_parent(repositories, context, kind, parent_id)
    except HTTPException as exc:
        raise unprocessable(f"No such {kind}") from exc
    if not rights.can_edit(destination):
        raise forbidden()
    return destination


def update_document(
    repositories: Repositories,
    context: AuthzContext,
    document_id: str,
    payload: DocumentPatch,
    *,
    keep_version: bool = False,
) -> DocumentRead:
    """Rename, rewrite, restyle or move a document, keeping the state before a new edit session as a version.

    `keep_version` keeps the state before this edit as a version even inside
    the caller's own edit session, so a restore never folds away the text it
    replaced.
    """
    parent, existing, body = _load(repositories, context, document_id)
    rights = Rights(repositories, context)
    if not rights.can_edit(parent):
        raise forbidden()
    fields = payload.model_dump(exclude_unset=True)
    for name in ("title", "body"):
        if name in fields and fields[name] is None:
            raise unprocessable(f"{name} must not be null")
    if payload.base_updated_at is not None and payload.base_updated_at != existing.updated_at:
        raise conflict("The document changed since you opened it")
    guarded = payload.base_body_version is not None and fields.get("body", body.body) != body.body
    if guarded and is_stale(payload.base_body_version, body.body):
        raise body_changed(body.body)
    destination = _destination(repositories, context, rights, parent, fields)
    moved = destination is not parent
    title = fields.get("title", existing.title)
    text = fields.get("body", body.body)
    icon = fields.get("icon", existing.icon)
    rewritten = title != existing.title or text != body.body
    if not rewritten and icon == existing.icon and not moved:
        return _read(rights, parent, existing, body)
    now = utc_now()
    new_session = existing.updated_by != context.user_id or now - existing.updated_at > SESSION_GAP
    if rewritten and (keep_version or new_session):
        body = repositories.documents.add_version(
            DocumentVersion(
                workspace_id=context.workspace_id,
                document_id=existing.document_id,
                title=existing.title,
                body=body.body,
                edited_by=existing.updated_by,
                edited_at=existing.updated_at,
            ),
            body,
        )
    keys = mention_keys(title, text)
    mentions = existing.mentions if keys == existing.mention_keys else resolve_mentions(repositories, context, keys)
    edited = existing.model_copy(
        update={
            "planning_key": document_key(destination.kind, destination.parent_id, existing.document_id),
            "parent_kind": destination.kind,
            "parent_id": destination.parent_id,
            "title": title,
            "icon": icon,
            "updated_by": context.user_id,
            "source": context.source,
            "updated_at": now,
            "terms": document_terms(title, text),
            "mention_keys": keys,
            "mentions": mentions,
        }
    )
    stored_body = body.model_copy(
        update={"body": text, "parent_kind": destination.kind, "parent_id": destination.parent_id}
    )
    condition = body_condition(body.body) if guarded else None
    try:
        if moved:
            repositories.documents.move(existing, edited, stored_body, condition=condition)
        else:
            repositories.documents.replace(existing, edited, stored_body, condition=condition)
    except ConditionFailed as exc:
        current = repositories.documents.get_body(context.workspace_id, existing.document_id) if guarded else None
        if current is not None and is_stale(payload.base_body_version, current.body):
            raise body_changed(current.body) from exc
        raise not_found() from exc
    return _read(rights, destination, edited, stored_body)


def delete_document(repositories: Repositories, context: AuthzContext, document_id: str) -> None:
    """Delete a document with its history, backlinks and subscribers, as its author or an admin."""
    parent, document, _ = _load(repositories, context, document_id)
    if not Rights(repositories, context).can_delete(parent, document):
        raise forbidden()
    repositories.documents.delete(context.workspace_id, document)
    repositories.subscriptions.delete_for_issue(context.workspace_id, document.document_id)


def list_document_versions(
    repositories: Repositories, context: AuthzContext, document_id: str
) -> list[DocumentVersionRead]:
    """A readable document's kept versions, newest first."""
    _, document, _ = _load(repositories, context, document_id)
    return [
        DocumentVersionRead(
            version_id=version.version_id,
            document_id=version.document_id,
            title=version.title,
            body=version.body,
            edited_by=version.edited_by,
            edited_at=version.edited_at,
        )
        for version in repositories.documents.list_versions(context.workspace_id, document.document_id)
    ]


def restore_document_version(
    repositories: Repositories,
    context: AuthzContext,
    document_id: str,
    version_id: str,
    payload: DocumentVersionRestore | None = None,
) -> DocumentRead:
    """Put one kept version's body back as the document's current body, as an edit by the caller.

    Runs the ordinary document edit, so it takes the right to edit the
    document, is held to the stale body guard, and leaves the body it replaced
    as a version of its own, which makes the restore itself restorable. A
    restore with no `base_body_version` is guarded on the body read here. The
    title is left as it stands, as a restore of an issue description leaves
    the issue's title.
    """
    parent, document, body = _load(repositories, context, document_id)
    if not Rights(repositories, context).can_edit(parent):
        raise forbidden()
    version = repositories.documents.get_version(context.workspace_id, document.document_id, version_id)
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error_code": "NOT_FOUND", "message": "That document version does not exist"},
        )
    base = payload.base_body_version if payload is not None else None
    if is_stale(base, body.body):
        raise body_changed(body.body)
    patch = DocumentPatch(body=version.body, base_body_version=base or body_version(body.body))
    return update_document(repositories, context, document.document_id, patch, keep_version=True)


def list_issue_documents(repositories: Repositories, context: AuthzContext, issue_id: str) -> list[DocumentSummaryRead]:
    """The readable documents that mention one visible issue, most recently edited first."""
    issue = repositories.issues.get(context.workspace_id, issue_id)
    if issue is None or not can_see_issue(repositories, context, issue):
        raise not_found()
    links = repositories.documents.list_links(context.workspace_id, issue.issue_id)
    if not links:
        return []
    parents = readable_parents(repositories, context)
    readable = [link for link in links if (link.parent_kind, link.parent_id) in parents]
    rights = Rights(repositories, context)
    rows = repositories.documents.get_summaries(context.workspace_id, summary_keys(readable))
    return _by_recency([_summary(rights, parents[(row.parent_kind, row.parent_id)], row) for row in rows])
