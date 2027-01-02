"""The declarative shape of every Standupless table: keys, indexes, TTL and stream.

The identity tables are not described here. They come from
`webbpulse.identity.storage.TABLES`, which carries the specs
`platform-modules/aws//modules/identity` provisions, so the two cannot disagree.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

KeyType = Literal["S", "N"]
Projection = Literal["ALL", "KEYS_ONLY"]
StreamViewType = Literal["KEYS_ONLY", "NEW_IMAGE", "OLD_IMAGE", "NEW_AND_OLD_IMAGES"]


@dataclass(frozen=True)
class KeyAttribute:
    """One key attribute: its name and its DynamoDB scalar type."""

    name: str
    type: KeyType = "S"


@dataclass(frozen=True)
class IndexSpec:
    """A global secondary index: its name, its keys and its projection."""

    name: str
    hash_key: KeyAttribute
    range_key: KeyAttribute | None = None
    projection: Projection = "ALL"


@dataclass(frozen=True)
class TableSpec:
    """One table's keys, indexes, TTL and stream."""

    suffix: str
    partition_key: KeyAttribute = field(default_factory=lambda: KeyAttribute("id"))
    sort_key: KeyAttribute | None = None
    indexes: tuple[IndexSpec, ...] = ()
    ttl_attribute: str | None = None
    stream_view_type: StreamViewType | None = None
    """What a stream record carries, or None for a table with no stream.

    Declared here rather than only in Terraform so the exporter carries it across
    and a consumer's tests can create the same stream moto reads from.
    """

    @property
    def key_attribute_names(self) -> tuple[str, ...]:
        """The table's own key attribute names, partition first."""
        names = [self.partition_key.name]
        if self.sort_key is not None:
            names.append(self.sort_key.name)
        return tuple(names)

    def _all_key_attributes(self) -> list[KeyAttribute]:
        """Every key attribute of the table and of its indexes, with duplicates."""
        attributes = [self.partition_key]
        if self.sort_key is not None:
            attributes.append(self.sort_key)
        for index in self.indexes:
            attributes.append(index.hash_key)
            if index.range_key is not None:
                attributes.append(index.range_key)
        return attributes

    def attribute_definitions(self) -> list[dict[str, str]]:
        """Every key attribute across the table and its indexes, deduplicated.

        Raises ValueError when one name is declared with two different types, which
        DynamoDB would reject at create time.
        """
        seen: dict[str, str] = {}
        for attribute in self._all_key_attributes():
            existing = seen.get(attribute.name)
            if existing is not None and existing != attribute.type:
                raise ValueError(
                    f"{self.suffix}: attribute {attribute.name!r} declared as both {existing} and {attribute.type}"
                )
            seen[attribute.name] = attribute.type
        return [{"AttributeName": name, "AttributeType": type_} for name, type_ in seen.items()]

    def key_schema(self) -> list[dict[str, str]]:
        """The table's own KeySchema, in the CreateTable shape."""
        schema = [{"AttributeName": self.partition_key.name, "KeyType": "HASH"}]
        if self.sort_key is not None:
            schema.append({"AttributeName": self.sort_key.name, "KeyType": "RANGE"})
        return schema

    def global_secondary_indexes(self) -> list[dict[str, Any]]:
        """Every GSI, in the CreateTable shape."""
        indexes: list[dict[str, Any]] = []
        for index in self.indexes:
            key_schema = [{"AttributeName": index.hash_key.name, "KeyType": "HASH"}]
            if index.range_key is not None:
                key_schema.append({"AttributeName": index.range_key.name, "KeyType": "RANGE"})
            indexes.append(
                {
                    "IndexName": index.name,
                    "KeySchema": key_schema,
                    "Projection": {"ProjectionType": index.projection},
                }
            )
        return indexes

    def create_table_request(self, name: str) -> dict[str, Any]:
        """The full `CreateTable` request for this spec under the deployed `name`."""
        request: dict[str, Any] = {
            "TableName": name,
            "KeySchema": self.key_schema(),
            "AttributeDefinitions": self.attribute_definitions(),
            "BillingMode": "PAY_PER_REQUEST",
        }
        indexes = self.global_secondary_indexes()
        if indexes:
            request["GlobalSecondaryIndexes"] = indexes
        if self.stream_view_type is not None:
            request["StreamSpecification"] = {
                "StreamEnabled": True,
                "StreamViewType": self.stream_view_type,
            }
        return request


USERS = TableSpec(
    suffix="users",
    indexes=(IndexSpec(name="email_lower-index", hash_key=KeyAttribute("email_lower")),),
)

WORKSPACES = TableSpec(
    suffix="workspaces",
    indexes=(IndexSpec(name="slug-index", hash_key=KeyAttribute("slug")),),
)

MEMBERSHIPS = TableSpec(
    suffix="memberships",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("member_key"),
    indexes=(
        IndexSpec(
            name="user_id-workspace_id-index",
            hash_key=KeyAttribute("user_id"),
            range_key=KeyAttribute("workspace_id"),
        ),
    ),
)

INVITES = TableSpec(
    suffix="invites",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("invite_id"),
    indexes=(IndexSpec(name="token_hash-index", hash_key=KeyAttribute("token_hash")),),
    ttl_attribute="expires_at_ttl",
)

TEAMS = TableSpec(
    suffix="teams",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("team_id"),
    indexes=(
        IndexSpec(
            name="workspace_key_prefix-index",
            hash_key=KeyAttribute("workspace_key_prefix"),
        ),
    ),
)

TEAM_CONFIG = TableSpec(
    suffix="team_config",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("config_key"),
    stream_view_type="NEW_AND_OLD_IMAGES",
)
"""A team's statuses, labels and pull request transitions, keyed `team#<tid>#<kind>#<id>`.

The stream carries both images so the outbound webhook consumer can describe a
label that was created, renamed or removed without reading the row back.
"""

ALERTS = TableSpec(
    suffix="alerts",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("alert_key"),
)
"""Alerts sent to a team's integrations, keyed `team#<tid>#alert#<id>`.

Beside each alert sits one `team#<tid>#dedup#<integration>#<digest>` row naming the
alert its dedup key currently points at, so a repeated trigger finds the open alert
with one read and two concurrent first triggers cannot both open one.
"""

COUNTERS = TableSpec(
    suffix="counters",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("counter_key"),
)

ISSUES = TableSpec(
    suffix="issues",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("issue_id"),
    indexes=(
        IndexSpec(
            name="ws_team-status_updated-index",
            hash_key=KeyAttribute("ws_team_status"),
            range_key=KeyAttribute("updated_at"),
        ),
        IndexSpec(
            name="ws_team-key_number-index",
            hash_key=KeyAttribute("ws_team"),
            range_key=KeyAttribute("number", "N"),
        ),
        IndexSpec(
            name="ws_assignee-updated_at-index",
            hash_key=KeyAttribute("ws_assignee"),
            range_key=KeyAttribute("updated_at"),
        ),
        IndexSpec(
            name="ws_team-cycle_id-index",
            hash_key=KeyAttribute("ws_team"),
            range_key=KeyAttribute("cycle_id"),
        ),
        IndexSpec(
            name="ws_team-project_id-index",
            hash_key=KeyAttribute("ws_team"),
            range_key=KeyAttribute("project_id"),
        ),
        IndexSpec(
            name="project_id-workspace_id-index",
            hash_key=KeyAttribute("project_id"),
            range_key=KeyAttribute("workspace_id"),
        ),
        IndexSpec(
            name="ws_parent-created_at-index",
            hash_key=KeyAttribute("ws_parent"),
            range_key=KeyAttribute("created_at"),
        ),
        IndexSpec(
            name="created_by-workspace_id-index",
            hash_key=KeyAttribute("created_by"),
            range_key=KeyAttribute("workspace_id"),
            projection="KEYS_ONLY",
        ),
        IndexSpec(
            name="ws_team-changed_at-index",
            hash_key=KeyAttribute("ws_team"),
            range_key=KeyAttribute("changed_at"),
        ),
        IndexSpec(
            name="ws_team-updated_at-index",
            hash_key=KeyAttribute("ws_team"),
            range_key=KeyAttribute("updated_at"),
        ),
        IndexSpec(
            name="ws_team-status_created-index",
            hash_key=KeyAttribute("ws_team_status"),
            range_key=KeyAttribute("status_created_order"),
        ),
        IndexSpec(
            name="ws_team-status_priority-index",
            hash_key=KeyAttribute("ws_team_status"),
            range_key=KeyAttribute("status_priority_order"),
        ),
        IndexSpec(
            name="ws_team-status_due-index",
            hash_key=KeyAttribute("ws_team_status"),
            range_key=KeyAttribute("status_due_order"),
        ),
    ),
    stream_view_type="NEW_AND_OLD_IMAGES",
)
"""The design section 3 indexes, the creator index, change feed, list order, status sorts and rollup stream.

Each status sort index shares `ws_team_status` with the board column's
`ws_team-status_updated-index`, so each status group of the issue list pages in
created, priority or due order, as well as by update, without reading the whole
group. A GSI has one range key, so each further order is its own index, and
DynamoDB builds one new index per table update, so they land one release apart.
Each is ranged on a composite that ends in the issue id, so its order is total
and matches the list's in-memory sort exactly, ties included. Rows written before
an index existed carry no composite until the status sort backfill stamps them,
and the list waits for its marker.

`ws_team-changed_at-index` is what list delta polling reads. `changed_at` moves on
every write, including the archive and rollup writes that leave `updated_at`
alone, so one key-bounded query per team finds everything a cached list has to
refresh. Rows written before the index existed carry no `changed_at` and stay out
of it until their next write, which is exactly when a delta first needs them.

`ws_team-updated_at-index` holds each team's live and archived issues in the
issue list's default order, so a page of the list reads about one page per team
rather than walking every team. It keys on two attributes every row already
carries, so it fills from existing rows with no stamping; the list waits for the
`team_updated_index` marker only so it never queries the index while it builds.

`project_id-workspace_id-index` holds every issue of one project whatever its team,
so a project's issues are one query rather than one for each team in the workspace.
It is keyed on two attributes a row in a project already carries, so it fills from
existing rows with no backfill, and the workspace as the range key keeps the read to
one tenant. Unlike the indexes keyed on `ws_team`, it also holds deleted issues and
issues of every team, so a reader drops the deleted rows and the teams the caller
may not list. It projects every attribute because the list filters, sorts and answers
from the row.

`created-by-me` is keyed on two attributes every row already carries, so the index
fills from existing rows with no backfill, and the workspace as the range key keeps
the read to one tenant by an equality rather than a filter. It projects keys only:
an issue is rewritten on every patch, and a keys-only index is not rewritten unless
its keys move, which `created_by` and `workspace_id` never do.

`ws_team_status` is the board column's composite `<ws>#<team>#<status>`,
which is what spreads a busy team across partitions instead of concentrating it
on one. `number` is numeric so `ws_team-key_number-index` sorts `ABC-9` before
`ABC-10`. The cycle and project index ranges stay unwritten until M4, which
leaves those two indexes sparse rather than wrong.
"""

RELATIONS = TableSpec(
    suffix="relations",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("relation_key"),
    indexes=(
        IndexSpec(
            name="ws_target-relation_type-index",
            hash_key=KeyAttribute("ws_target"),
            range_key=KeyAttribute("relation_type"),
        ),
    ),
    stream_view_type="NEW_AND_OLD_IMAGES",
)
"""One row per direction, so both issues list a pair without a second write path.

The stream feeds the notify consumer, which tells both sides of a blocking link
when it is added or removed; a removal's actor is stamped on the row just before
it goes, so the old image carries it.
"""

ACTIVITY = TableSpec(
    suffix="activity",
    partition_key=KeyAttribute("ws_issue"),
    sort_key=KeyAttribute("activity_id"),
    indexes=(
        IndexSpec(
            name="ws_team-created_at-index",
            hash_key=KeyAttribute("ws_team"),
            range_key=KeyAttribute("created_at"),
        ),
        IndexSpec(
            name="ws_actor-created_at-index",
            hash_key=KeyAttribute("ws_actor"),
            range_key=KeyAttribute("created_at"),
        ),
    ),
)
"""Partitioned per issue rather than per team, because an issue's history is what
grows without bound and only the newest page is ever read. The actor index is
sparse, carried by a person's own changes only, for the member page."""

COMMENTS = TableSpec(
    suffix="comments",
    partition_key=KeyAttribute("ws_issue"),
    sort_key=KeyAttribute("comment_id"),
    indexes=(
        IndexSpec(
            name="ws_author-created_at-index",
            hash_key=KeyAttribute("ws_author"),
            range_key=KeyAttribute("created_at"),
        ),
    ),
    stream_view_type="NEW_AND_OLD_IMAGES",
)
"""One thread per issue, so reading a thread is one partition in sort-key order.

The stream feeds the notify consumer, which is why a comment write needs no second
call to fan a mention out: the record it leaves is what the notification is built
from. Owned by the `discussion` domain and only read by `views`.
"""

VIEWS = TableSpec(
    suffix="views",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("view_key"),
)
"""Saved views, personal and team, told apart by their sort key prefix.

`user#<uid>#view#<vid>` and `team#<pid>#view#<vid>` share the partition because
the two are the same entity with different visibility, and the prefix is what lets
"my views" and "this team's views" each be one query rather than a filter.
"""

INBOX = TableSpec(
    suffix="inbox",
    partition_key=KeyAttribute("ws_user"),
    sort_key=KeyAttribute("notification_id"),
    indexes=(
        IndexSpec(
            name="ws_user-unread-index",
            hash_key=KeyAttribute("ws_user"),
            range_key=KeyAttribute("unread_at"),
        ),
    ),
    ttl_attribute="expires_at",
)
"""One partition per recipient, and a sparse index holding only what is unread.

`unread_at` is written when a notification lands and removed when it is read, so
the badge counts a short index rather than filtering the whole partition. The
partition is built from the authorization context rather than from a parameter,
which is what leaves no route by which one member reads another's inbox.
"""

SEARCH_INDEX = TableSpec(
    suffix="search_index",
    partition_key=KeyAttribute("ws_team"),
    sort_key=KeyAttribute("term_doc"),
)
"""The term projection the search consumer maintains, one row per term per issue.

A row's whole content is its key, which is what makes the consumer idempotent: a
replayed record puts the same row and deletes the same absent one.
"""

REACTIONS = TableSpec(
    suffix="reactions",
    partition_key=KeyAttribute("ws_target"),
    sort_key=KeyAttribute("reaction_key"),
    stream_view_type="NEW_IMAGE",
)
"""Keyed by `<emoji>#<user_id>`, so the caller already knows the key.

That is what makes a reaction a `PUT` and a `DELETE` on the pair rather than a
create returning an id: there is no id to hand back, and a second `PUT` by the
same user is the same row rather than a duplicate. The stream feeds the notify
consumer, which tells a comment's author about a new reaction on it.
"""

ATTACHMENTS = TableSpec(
    suffix="attachments",
    partition_key=KeyAttribute("ws_issue"),
    sort_key=KeyAttribute("attachment_id"),
)
"""One issue's attachments, both the URL kind and the uploaded kind.

A file attachment stores its S3 key and never a URL: the only way to a byte is the
download route, which mints a presigned GET per request.
"""

SUBSCRIPTIONS = TableSpec(
    suffix="subscriptions",
    partition_key=KeyAttribute("ws_issue"),
    sort_key=KeyAttribute("user_id"),
    indexes=(
        IndexSpec(
            name="user_id-workspace_id-index",
            hash_key=KeyAttribute("user_id"),
            range_key=KeyAttribute("workspace_id"),
            projection="KEYS_ONLY",
        ),
    ),
    stream_view_type="NEW_IMAGE",
)
"""Who follows one issue, one row per subscriber keyed by user id.

The user index answers the other direction, "what do I follow", for the Subscribed
tab of My issues. Both of its keys are on every row already, so existing rows are
indexed without a backfill, and the keys-only projection still carries `ws_issue`,
which names the issue.

Partitioned per issue like `comments`, so the notify consumer reads an issue's
audience in one query. Written by `issues` and `discussion`, which subscribe the
people an issue or a comment touches, and read by `views` for the fan-out. Its
stream carries the new image alone, which is all the notify consumer needs to tell
someone a teammate subscribed them.
"""

PLANNING = TableSpec(
    suffix="planning",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("planning_key"),
    indexes=(
        IndexSpec(
            name="ws_team-target_date-index",
            hash_key=KeyAttribute("ws_team"),
            range_key=KeyAttribute("target_date"),
        ),
        IndexSpec(
            name="workspace_id-project_order-index",
            hash_key=KeyAttribute("workspace_id"),
            range_key=KeyAttribute("project_order"),
        ),
        IndexSpec(
            name="workspace_id-initiative_order-index",
            hash_key=KeyAttribute("workspace_id"),
            range_key=KeyAttribute("initiative_order"),
        ),
        IndexSpec(
            name="parent_initiative_id-workspace_id-index",
            hash_key=KeyAttribute("parent_initiative_id"),
            range_key=KeyAttribute("workspace_id"),
        ),
        IndexSpec(
            name="workspace_id-document_recency-index",
            hash_key=KeyAttribute("workspace_id"),
            range_key=KeyAttribute("document_recency"),
        ),
    ),
    stream_view_type="NEW_AND_OLD_IMAGES",
)
"""Cycles, projects and project milestones in one partition, told apart by their sort key prefix.

`team#<tid>#cycle#<cid>` files a cycle under its team, so "this team's cycles" is
one query rather than a filter. `project#<pid>` files a project under the workspace
alone, because a project belongs to one or more teams and its `team_ids` list is
an attribute rather than part of the key.

`target_date` on a cycle is a denormalised copy of its `end_date`, and only cycles
write `ws_team`, so `ws_team-target_date-index` holds cycles alone and orders each
team's cycles on the date a roadmap draws them at. Projects stay out of it.

`project_order` is written on current project rows alone, so
`workspace_id-project_order-index` holds each workspace's projects in the project
list's order, target date then undated, and a page of the list reads only the rows
it answers, never a stranded `project#<id>#cycle#` row.

`initiative_order` is written on initiative rows alone, so
`workspace_id-initiative_order-index` holds each workspace's initiatives in the
initiative list's order. `parent_initiative_id-workspace_id-index` holds every
sub-initiative under its parent, so a page of the list reads the subtrees of its
own initiatives rather than the whole tree. `initiative_project#<iid>#<pid>` rows
record each project's initiatives, so a page reads the projects of its own
initiatives rather than every project.

`document_recency` is written on document summary rows alone, so
`workspace_id-document_recency-index` holds each workspace's documents by last
edit, and a page of the workspace documents list reads only the rows it answers.

`milestone#<pid>#<mid>` files a project's milestones under their own prefix, so
the project listing never reads one. The stream feeds the issues consumer, which
clears a deleted milestone off its issues, and the outbound webhook consumer, which
needs both images to describe a project or cycle change and what it changed from.
"""

GITHUB = TableSpec(
    suffix="github",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("github_key"),
    indexes=(
        IndexSpec(
            name="installation_id-index",
            hash_key=KeyAttribute("installation_id"),
        ),
        IndexSpec(
            name="ws_issue-link-index",
            hash_key=KeyAttribute("ws_issue"),
            range_key=KeyAttribute("linked_at"),
        ),
    ),
    ttl_attribute="expires_at",
)
"""The installation, its repositories, the pull request links, the outbound
webhook endpoints and their delivery log, told apart by their sort key prefix.

Only the delivery log rows carry `expires_at`, so the table's TTL ages out old
deliveries and touches nothing else.

`installation_id-index` is the one index whose hash key is not workspace scoped,
and it cannot be: a delivery arrives carrying an installation id and nothing else,
so resolving the workspace is exactly what it is for. Every other read of this
table is a query inside one workspace partition, and `ws_issue-link-index` is what
makes an issue's linked pull requests one query rather than a scan.
"""

IDEMPOTENCY = TableSpec(
    suffix="idempotency",
    partition_key=KeyAttribute("scope_key"),
    ttl_attribute="expires_at",
)

AUDIT = TableSpec(
    suffix="audit",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("audit_id"),
    ttl_attribute="expires_at",
)
"""The workspace audit log: one partition per workspace, ULID sort keys so a read is
newest first and a date range is a key condition, aged out a year after each event."""

AGENT_PROFILES = TableSpec(
    suffix="agent_profiles",
    partition_key=KeyAttribute("user_id"),
    sort_key=KeyAttribute("profile_key"),
)
"""Each person's private agent profiles: one partition per user, never per workspace.

A `profile#<name>` head row per profile, a `version#<name>#<number>` row per kept
version, and the sealed manifest of each version split across `chunk#<name>#<number>#<index>`
rows so no item nears the 400 KB limit. No index reaches across users, so no read
can list another person's profiles.
"""

REALTIME_CONNECTIONS = TableSpec(
    suffix="realtime_connections",
    partition_key=KeyAttribute("workspace_id"),
    sort_key=KeyAttribute("connection_key"),
    indexes=(
        IndexSpec(
            name="connection_id-index",
            hash_key=KeyAttribute("connection_id"),
            projection="KEYS_ONLY",
        ),
    ),
    ttl_attribute="expires_at",
)
"""The open WebSocket connections, one partition per workspace.

The sort key is `<user_id>#<connection_id>`, so the fan-out reads a workspace's
connections in one query and a member's count is a `begins_with` on the same
partition. `connection_id-index` resolves the row a `$disconnect` names, which
carries a connection id and nothing else. Rows age out by `expires_at` a little
after API Gateway's two hour connection limit, so a missed disconnect cleans itself.
"""

REALTIME_PRESENCE = TableSpec(
    suffix="realtime_presence",
    partition_key=KeyAttribute("ws_entity"),
    sort_key=KeyAttribute("connection_id"),
    indexes=(
        IndexSpec(
            name="connection_id-index",
            hash_key=KeyAttribute("connection_id"),
        ),
    ),
    ttl_attribute="expires_at",
)
"""Who has an issue or a document open, one partition per entity.

The partition key is `<workspace_id>#<kind>#<entity_id>` and the sort key the
connection id, so the members viewing one entity are one query. `connection_id-index`
lists what one connection has open, for `$disconnect`, and projects every attribute
so the leave fans out without a read per row. Rows age out by `expires_at` about a
minute after the last heartbeat.
"""

RATE_LIMITS = TableSpec(
    suffix="rate-limits",
    partition_key=KeyAttribute("pk"),
    ttl_attribute="expires_at",
)
"""Owned by `webbpulse.ratelimit`, so no repository declares it. Exported so Terraform
provisions the table the rate limiting middleware writes to."""

TABLES: tuple[TableSpec, ...] = (
    USERS,
    WORKSPACES,
    MEMBERSHIPS,
    INVITES,
    TEAMS,
    TEAM_CONFIG,
    ALERTS,
    COUNTERS,
    ISSUES,
    RELATIONS,
    ACTIVITY,
    COMMENTS,
    VIEWS,
    INBOX,
    SEARCH_INDEX,
    REACTIONS,
    ATTACHMENTS,
    SUBSCRIPTIONS,
    PLANNING,
    GITHUB,
    IDEMPOTENCY,
    AUDIT,
    AGENT_PROFILES,
    REALTIME_CONNECTIONS,
    REALTIME_PRESENCE,
)

EXPORTED_TABLES: tuple[TableSpec, ...] = (*TABLES, RATE_LIMITS)
"""Every table Terraform provisions: the product's own plus the rate limiter's."""

TABLES_BY_SUFFIX: dict[str, TableSpec] = {spec.suffix: spec for spec in TABLES}


def export_table_definitions() -> dict[str, dict[str, Any]]:
    """Every exported table's shape keyed by suffix, for Terraform to consume."""
    return {spec.suffix: _table_definition(spec) for spec in EXPORTED_TABLES}


def _table_definition(spec: TableSpec) -> dict[str, Any]:
    """One table's keys, indexes, TTL and stream in the shape Terraform reads."""
    return {
        "hash_key": spec.partition_key.name,
        "range_key": spec.sort_key.name if spec.sort_key is not None else None,
        "attributes": [
            {"name": definition["AttributeName"], "type": definition["AttributeType"]}
            for definition in spec.attribute_definitions()
        ],
        "global_secondary_indexes": [
            {
                "name": index.name,
                "hash_key": index.hash_key.name,
                "range_key": index.range_key.name if index.range_key is not None else None,
                "projection_type": index.projection,
            }
            for index in spec.indexes
        ],
        "ttl_attribute": spec.ttl_attribute,
        "stream_view_type": spec.stream_view_type,
    }
