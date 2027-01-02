"""Document rows in the `planning` table: Markdown pages filed under a project, an initiative or a team.

A document lives in the workspace partition beside its parent, in four row shapes:

- `document#<parent_kind>#<parent_id>#<document>` is the summary: title, author,
  times, search terms and the issues the text mentions. A parent's documents are
  one query, and the workspace's are one query under `document#`.
- `document_body#<document>` holds the Markdown and names the parent, so a
  document is found by its id alone in two reads, and a listing never pays for
  bodies.
- `document_version#<document>#<version>` is a snapshot of an earlier title and
  body, kept for the last `VERSIONS_KEPT` edit sessions.
- `document_mention#<issue>#<document>` is the backlink from one mentioned issue,
  so an issue's documents are one query.

Only the summary passes the planning stream filters, which the integrations
stream consumer reads to send document webhooks. Only the summary carries
`document_recency`, so `workspace_id-document_recency-index` holds each
workspace's documents alone, most recently edited last, and a page of the
workspace listing reads only the rows it answers.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Callable, Iterable, Literal, Mapping

from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel, Field
from webbpulse.dynamodb import ConditionFailed, Repository, new_ulid

from app.common.db.dynamo.base import build_repository, utc_now
from app.common.db.dynamo.planning import MIGRATION_PARTITION, still_reads
from app.common.db.dynamo.tables import PLANNING

DOCUMENT = "document"

DOCUMENT_BODY = "document_body"

DOCUMENT_VERSION = "document_version"

DOCUMENT_MENTION = "document_mention"

DOCUMENT_KEY_PREFIX = "document#"

ParentKind = Literal["project", "initiative", "team"]

PARENT_KINDS: tuple[str, ...] = ("project", "initiative", "team")

VERSIONS_KEPT = 20
"""How many earlier versions one document keeps; the oldest goes when another is taken."""

LIST_MAX = 1000
"""The most documents one parent or one workspace listing reads."""

DOCUMENT_RECENCY_INDEX = "workspace_id-document_recency-index"

DOCUMENT_RECENCY_ATTRIBUTE = "document_recency"

DOCUMENT_RECENCY_READY_KEY = "document_recency_index"
"""The marker the document recency backfill writes once every summary row carries `document_recency`."""

DOCUMENT_INDEX_KEY_ATTRIBUTES: tuple[str, ...] = ("workspace_id", "planning_key", DOCUMENT_RECENCY_ATTRIBUTE)
"""The attributes of a `workspace_id-document_recency-index` key: the index's own and the table's."""


def document_prefix(parent_kind: str, parent_id: str) -> str:
    """The sort key prefix every document of one parent shares."""
    return f"{DOCUMENT_KEY_PREFIX}{parent_kind}#{parent_id}#"


def document_key(parent_kind: str, parent_id: str, document_id: str) -> str:
    """The sort key of one document's summary row."""
    return f"{document_prefix(parent_kind, parent_id)}{document_id}"


def document_body_key(document_id: str) -> str:
    """The sort key of one document's body row."""
    return f"{DOCUMENT_BODY}#{document_id}"


def document_version_prefix(document_id: str) -> str:
    """The sort key prefix every version of one document shares."""
    return f"{DOCUMENT_VERSION}#{document_id}#"


def document_version_key(document_id: str, version_id: str) -> str:
    """The sort key of one version row."""
    return f"{document_version_prefix(document_id)}{version_id}"


def document_mention_prefix(issue_id: str) -> str:
    """The sort key prefix of every backlink to one issue."""
    return f"{DOCUMENT_MENTION}#{issue_id}#"


def document_mention_key(issue_id: str, document_id: str) -> str:
    """The sort key of one backlink row."""
    return f"{document_mention_prefix(issue_id)}{document_id}"


def document_index_key(item: Mapping[str, Any]) -> dict[str, Any]:
    """The `workspace_id-document_recency-index` key of one stored summary row, a page's resume point.

    Args:
        item: The stored summary row.

    Returns:
        The row's index key.
    """
    return {name: item[name] for name in DOCUMENT_INDEX_KEY_ATTRIBUTES}


def new_document_id() -> str:
    """A fresh, time ordered document or version id."""
    return new_ulid()


class DocumentMention(BaseModel):
    """One issue a document's text names, under the key as it was written."""

    key: str
    issue_id: str
    team_id: str


class Document(BaseModel):
    """One document's summary row: everything but the body."""

    workspace_id: str
    planning_key: str = ""
    document_id: str = Field(default_factory=new_document_id)
    kind: str = DOCUMENT
    parent_kind: ParentKind
    parent_id: str
    title: str
    icon: str | None = None
    author_id: str
    updated_by: str
    source: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    terms: list[str] = Field(default_factory=list)
    mention_keys: list[str] = Field(default_factory=list)
    mentions: list[DocumentMention] = Field(default_factory=list)

    def model_post_init(self, _context: Any) -> None:
        """Derive the sort key from the parent and id when none was given."""
        if not self.planning_key:
            self.planning_key = document_key(self.parent_kind, self.parent_id, self.document_id)


def document_recency(document: Document) -> str:
    """The range value a document sorts by in `workspace_id-document_recency-index`.

    The last edit as a fixed width UTC timestamp, so the string order is the time
    order, then the document id to break a tie.

    Args:
        document: The document to order.

    Returns:
        `<updated_at>#<document_id>`, such as `2026-12-16T09:30:00.000000Z#01J...`.
    """
    edited = document.updated_at if document.updated_at.tzinfo else document.updated_at.replace(tzinfo=UTC)
    return f"{recency_bound(edited)}#{document.document_id}"


def recency_bound(moment: datetime) -> str:
    """The least range value a document edited at or after one aware moment sorts at."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def as_document_item(document: Document) -> dict[str, Any]:
    """One document's summary as the stored item, carrying its recency index value.

    Args:
        document: The summary to store.

    Returns:
        The item to write.
    """
    item = document.model_dump(mode="json")
    item[DOCUMENT_RECENCY_ATTRIBUTE] = document_recency(document)
    return item


class DocumentBody(BaseModel):
    """One document's Markdown, with its parent and its kept version ids, newest first."""

    workspace_id: str
    planning_key: str = ""
    document_id: str
    kind: str = DOCUMENT_BODY
    parent_kind: str
    parent_id: str
    body: str = ""
    version_ids: list[str] = Field(default_factory=list)

    def model_post_init(self, _context: Any) -> None:
        """Derive the sort key from the id when none was given."""
        if not self.planning_key:
            self.planning_key = document_body_key(self.document_id)


class DocumentVersion(BaseModel):
    """An earlier title and body of one document, as it stood before an edit session."""

    workspace_id: str
    planning_key: str = ""
    version_id: str = Field(default_factory=new_document_id)
    document_id: str
    kind: str = DOCUMENT_VERSION
    title: str
    body: str
    edited_by: str
    edited_at: datetime

    def model_post_init(self, _context: Any) -> None:
        """Derive the sort key from the document and version ids when none was given."""
        if not self.planning_key:
            self.planning_key = document_version_key(self.document_id, self.version_id)


class DocumentLink(BaseModel):
    """One backlink row: a document that mentions one issue."""

    workspace_id: str
    planning_key: str = ""
    kind: str = DOCUMENT_MENTION
    issue_id: str
    document_id: str
    parent_kind: str
    parent_id: str

    def model_post_init(self, _context: Any) -> None:
        """Derive the sort key from the issue and document when none was given."""
        if not self.planning_key:
            self.planning_key = document_mention_key(self.issue_id, self.document_id)


def _key(workspace_id: str, planning_key: str) -> dict[str, str]:
    """The primary key of one planning row."""
    return {"workspace_id": workspace_id, "planning_key": planning_key}


def _guarded(condition: Any) -> Any:
    """The body row write condition: the row still exists, and meets `condition` when one is given."""
    exists = Attr("planning_key").exists()
    return exists if condition is None else exists & condition


class DocumentRepository:
    """Reads and writes document rows, every method workspace first."""

    def __init__(self, repository: Repository | None = None) -> None:
        """Take an injected package repository, or build the planning table's own."""
        self._repository = build_repository(PLANNING, repository)
        self._recency_ready = False

    def get_body(self, workspace_id: str, document_id: str) -> DocumentBody | None:
        """One document's body row, or `None`."""
        if not workspace_id or not document_id:
            return None
        item = self._repository.get(_key(workspace_id, document_body_key(document_id)))
        if item is None or item.get("kind") != DOCUMENT_BODY:
            return None
        return DocumentBody.model_validate(dict(item))

    def get_summary(self, workspace_id: str, parent_kind: str, parent_id: str, document_id: str) -> Document | None:
        """One document's summary row under its parent, or `None`."""
        if not workspace_id or not document_id:
            return None
        item = self._repository.get(_key(workspace_id, document_key(parent_kind, parent_id, document_id)))
        if item is None or item.get("kind") != DOCUMENT:
            return None
        return Document.model_validate(dict(item))

    def get(self, workspace_id: str, document_id: str) -> tuple[Document, DocumentBody] | None:
        """One document's summary and body by its id alone, or `None`."""
        body = self.get_body(workspace_id, document_id)
        if body is None:
            return None
        summary = self.get_summary(workspace_id, body.parent_kind, body.parent_id, document_id)
        if summary is None:
            return None
        return summary, body

    def get_summaries(self, workspace_id: str, keys: Iterable[str]) -> list[Document]:
        """The summary rows under the given sort keys, in no particular order; absent ones are skipped."""
        wanted = sorted(set(keys))
        if not workspace_id or not wanted:
            return []
        items = self._repository.batch_get([_key(workspace_id, key) for key in wanted])
        return [Document.model_validate(dict(item)) for item in items if item.get("kind") == DOCUMENT]

    def list_for_parent(
        self, workspace_id: str, parent_kind: str, parent_id: str, *, max_items: int = LIST_MAX
    ) -> list[Document]:
        """Every document of one parent, oldest first."""
        if not workspace_id or not parent_id:
            return []
        items = self._repository.iter_query(
            Key("workspace_id").eq(workspace_id)
            & Key("planning_key").begins_with(document_prefix(parent_kind, parent_id)),
            max_items=max_items,
        )
        return [Document.model_validate(dict(item)) for item in items if item.get("kind") == DOCUMENT]

    def list_for_workspace(
        self, workspace_id: str, *, max_items: int | None = LIST_MAX, consistent: bool = False
    ) -> list[Document]:
        """The workspace's documents, grouped by parent, read strongly consistently when `consistent`.

        At most `max_items` are read, which drops documents past it, or every one when it is `None`.
        """
        if not workspace_id:
            return []
        items = self._repository.iter_query(
            Key("workspace_id").eq(workspace_id) & Key("planning_key").begins_with(DOCUMENT_KEY_PREFIX),
            max_items=max_items,
            consistent=consistent,
        )
        return [Document.model_validate(dict(item)) for item in items if item.get("kind") == DOCUMENT]

    def edited_since(self, workspace_id: str, since: datetime, *, limit: int) -> list[Document]:
        """The workspace's documents created or edited since a moment, most recently edited first.

        One query of `workspace_id-document_recency-index` once `recency_ready`
        answers true. Before it, a read of every document, as the listing makes.

        Args:
            workspace_id: The workspace whose documents are read.
            since: The earliest edit to answer.
            limit: The most documents to answer.

        Returns:
            The documents found, at most `limit`.
        """
        if not workspace_id or limit <= 0:
            return []
        if not self.recency_ready():
            rows = self.list_for_workspace(workspace_id)
            recent = [row for row in rows if document_recency(row) >= recency_bound(since)]
            return sorted(recent, key=document_recency, reverse=True)[:limit]
        page = self._repository.query(
            Key("workspace_id").eq(workspace_id) & Key(DOCUMENT_RECENCY_ATTRIBUTE).gte(recency_bound(since)),
            index_name=DOCUMENT_RECENCY_INDEX,
            limit=limit,
            ascending=False,
        )
        return [Document.model_validate(dict(item)) for item in page.items if item.get("kind") == DOCUMENT]

    def page_for_workspace(
        self,
        workspace_id: str,
        *,
        limit: int,
        start_key: Mapping[str, Any] | None,
        keep: Callable[[Document], bool],
    ) -> tuple[list[Document], dict[str, Any] | None]:
        """One page of the workspace's documents that `keep` accepts, most recently edited first.

        Reads `workspace_id-document_recency-index` backwards from `start_key` in
        pages of `limit + 1` rows until `limit` accepted documents are found and one
        more accepted document shows the list goes on, so the rows read grow with the
        page and the rows `keep` turns away, never with the workspace. Only valid once
        `recency_ready` answers true.

        Args:
            workspace_id: The workspace whose documents are read.
            limit: The most documents to answer.
            start_key: The index key the previous page ended on, or `None` for the first page.
            keep: Whether one document belongs on the page.

        Returns:
            The page's documents and the index key of its last one, or `None` for the key
            when no accepted document follows it.
        """
        if not workspace_id or limit <= 0:
            return [], None
        rows: list[Document] = []
        last_key: dict[str, Any] | None = None
        resume = dict(start_key) if start_key else None
        while True:
            page = self._repository.query(
                Key("workspace_id").eq(workspace_id),
                index_name=DOCUMENT_RECENCY_INDEX,
                limit=limit + 1,
                start_key=resume,
                ascending=False,
            )
            for item in page.items:
                if item.get("kind") != DOCUMENT:
                    continue
                row = Document.model_validate(dict(item))
                if not keep(row):
                    continue
                if len(rows) == limit:
                    return rows, last_key
                rows.append(row)
                last_key = document_index_key(item)
            if not page.has_more:
                return rows, None
            resume = page.last_evaluated_key

    def recency_ready(self) -> bool:
        """Whether every summary row carries `document_recency`, so the workspace listing index is whole.

        Read from the marker the backfill writes once it has stamped every row and
        the index is active. Until then the index may be missing rows or still
        building, and the listing falls back to the document prefix. A true answer is
        kept for the life of this repository, since the marker is never removed.
        """
        if self._recency_ready:
            return True
        marker = self._repository.get(_key(MIGRATION_PARTITION, DOCUMENT_RECENCY_READY_KEY))
        self._recency_ready = marker is not None
        return self._recency_ready

    def mark_recency_ready(self) -> None:
        """Record that every summary row carries `document_recency`, switching the listing onto the index."""
        self._repository.put(
            {"workspace_id": MIGRATION_PARTITION, "planning_key": DOCUMENT_RECENCY_READY_KEY, "kind": "migration"}
        )
        self._recency_ready = True

    def stamp_recency(self, item: Mapping[str, Any]) -> bool | None:
        """Write `document_recency` onto one stored summary row, for the backfill.

        Args:
            item: The stored row, as a scan read it.

        Returns:
            True when written, False when the row is not a summary or already carries
            the right value, and `None` when it changed or went since it was read and
            has to be read again.
        """
        if item.get("kind") != DOCUMENT:
            return False
        wanted = document_recency(Document.model_validate(dict(item)))
        if item.get(DOCUMENT_RECENCY_ATTRIBUTE) == wanted:
            return False
        try:
            self._repository.update(
                _key(str(item["workspace_id"]), str(item["planning_key"])),
                update_expression="SET #recency = :recency",
                expression_names={"#recency": DOCUMENT_RECENCY_ATTRIBUTE},
                expression_values={":recency": wanted},
                condition=Attr("kind").eq(DOCUMENT) & still_reads(item, DOCUMENT_RECENCY_ATTRIBUTE),
            )
        except ConditionFailed:
            return None
        return True

    def reread(self, item: Mapping[str, Any]) -> Mapping[str, Any] | None:
        """One stored row as it stands now, read consistently, or `None` once it is gone.

        Args:
            item: The row as it was read before.
        """
        return self._repository.get(_key(str(item["workspace_id"]), str(item["planning_key"])), consistent=True)

    def create(self, document: Document, body: DocumentBody) -> Document:
        """Store a new document's body and summary, raising `ConditionFailed` when the id is taken."""
        self._repository.put(body.model_dump(mode="json"), condition=Attr("planning_key").not_exists())
        self._repository.put(as_document_item(document), condition=Attr("planning_key").not_exists())
        self._write_links(document, added=[mention.issue_id for mention in document.mentions], removed=[])
        return document

    def replace(self, previous: Document, document: Document, body: DocumentBody, *, condition: Any = None) -> Document:
        """Write an edited document over its rows, moving its backlinks to match its mentions.

        The body row goes first, and `condition` is ANDed onto its write, so a
        save guarded on the body it read leaves every row alone when the body
        moved on. Raises `ConditionFailed` when the document went away under the
        edit or the stored body no longer meets `condition`.
        """
        self._repository.put(body.model_dump(mode="json"), condition=_guarded(condition))
        self._repository.put(as_document_item(document), condition=Attr("planning_key").exists())
        before = {mention.issue_id for mention in previous.mentions}
        after = {mention.issue_id for mention in document.mentions}
        self._write_links(document, added=sorted(after - before), removed=sorted(before - after))
        return document

    def set_terms(self, document: Document, terms: list[str]) -> bool:
        """Rewrite one document's search terms alone, answering false when the document went away."""
        try:
            self._repository.update(
                _key(document.workspace_id, document.planning_key),
                update_expression="SET #terms = :terms",
                expression_names={"#terms": "terms"},
                expression_values={":terms": terms},
                condition=Attr("planning_key").exists() & Attr("kind").eq(DOCUMENT),
            )
        except ConditionFailed:
            return False
        return True

    def move(self, previous: Document, document: Document, body: DocumentBody, *, condition: Any = None) -> Document:
        """Refile a document under a new parent: a new summary row, the body and backlinks repointed, the old row gone.

        `condition` is ANDed onto the body write, which goes first, as in
        `replace`. Raises `ConditionFailed` when the document went away under
        the move, already sits under the new parent, or its body no longer
        meets `condition`.
        """
        self._repository.put(body.model_dump(mode="json"), condition=_guarded(condition))
        self._repository.put(as_document_item(document), condition=Attr("planning_key").not_exists())
        self._repository.delete_many([_key(previous.workspace_id, previous.planning_key)])
        before = {mention.issue_id for mention in previous.mentions}
        after = {mention.issue_id for mention in document.mentions}
        self._write_links(document, added=sorted(after), removed=sorted(before - after))
        return document

    def add_version(self, version: DocumentVersion, body: DocumentBody) -> DocumentBody:
        """Store one version and answer the body carrying its id, dropping versions past the cap."""
        self._repository.put(version.model_dump(mode="json"))
        kept = [version.version_id, *[existing for existing in body.version_ids if existing != version.version_id]]
        dropped = kept[VERSIONS_KEPT:]
        if dropped:
            self._repository.delete_many(
                [_key(body.workspace_id, document_version_key(body.document_id, old)) for old in dropped]
            )
        return body.model_copy(update={"version_ids": kept[:VERSIONS_KEPT]})

    def get_version(self, workspace_id: str, document_id: str, version_id: str) -> DocumentVersion | None:
        """One kept version of one document, or `None`."""
        if not workspace_id or not document_id or not version_id:
            return None
        item = self._repository.get(_key(workspace_id, document_version_key(document_id, version_id)))
        if item is None or item.get("kind") != DOCUMENT_VERSION:
            return None
        return DocumentVersion.model_validate(dict(item))

    def list_versions(
        self, workspace_id: str, document_id: str, *, limit: int = VERSIONS_KEPT
    ) -> list[DocumentVersion]:
        """One document's kept versions, newest first."""
        if not workspace_id or not document_id:
            return []
        page = self._repository.query(
            Key("workspace_id").eq(workspace_id)
            & Key("planning_key").begins_with(document_version_prefix(document_id)),
            limit=limit,
            ascending=False,
        )
        return [
            DocumentVersion.model_validate(dict(item)) for item in page.items if item.get("kind") == DOCUMENT_VERSION
        ]

    def list_links(self, workspace_id: str, issue_id: str, *, max_items: int = 200) -> list[DocumentLink]:
        """The backlink rows of one issue, oldest document first."""
        if not workspace_id or not issue_id:
            return []
        items = self._repository.iter_query(
            Key("workspace_id").eq(workspace_id) & Key("planning_key").begins_with(document_mention_prefix(issue_id)),
            max_items=max_items,
        )
        return [DocumentLink.model_validate(dict(item)) for item in items if item.get("kind") == DOCUMENT_MENTION]

    def delete(self, workspace_id: str, document: Document) -> None:
        """Remove one document with its body, its versions and its backlinks."""
        keys = [
            _key(workspace_id, document_mention_key(mention.issue_id, document.document_id))
            for mention in document.mentions
        ]
        keys.extend(
            _key(workspace_id, str(item["planning_key"]))
            for item in self._repository.iter_query(
                Key("workspace_id").eq(workspace_id)
                & Key("planning_key").begins_with(document_version_prefix(document.document_id)),
                projection="planning_key",
                max_items=VERSIONS_KEPT * 5,
            )
        )
        keys.append(_key(workspace_id, document_body_key(document.document_id)))
        keys.append(_key(workspace_id, document.planning_key))
        self._repository.delete_many(keys)

    def delete_for_parent(self, workspace_id: str, parent_kind: str, parent_id: str) -> int:
        """Remove every document of one parent, returning how many went."""
        documents = self.list_for_parent(workspace_id, parent_kind, parent_id)
        for document in documents:
            self.delete(workspace_id, document)
        return len(documents)

    def _write_links(self, document: Document, *, added: list[str], removed: list[str]) -> None:
        """Add and remove the backlink rows one document's mentions changed."""
        for issue_id in added:
            link = DocumentLink(
                workspace_id=document.workspace_id,
                issue_id=issue_id,
                document_id=document.document_id,
                parent_kind=document.parent_kind,
                parent_id=document.parent_id,
            )
            self._repository.put(link.model_dump(mode="json"))
        if removed:
            self._repository.delete_many(
                [
                    _key(document.workspace_id, document_mention_key(issue_id, document.document_id))
                    for issue_id in removed
                ]
            )


def summary_keys(links: Iterable[DocumentLink]) -> list[str]:
    """The summary sort keys a set of backlinks point at."""
    return [document_key(link.parent_kind, link.parent_id, link.document_id) for link in links]
